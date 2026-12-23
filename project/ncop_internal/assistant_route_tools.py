"""Assistant tools derived from NCOP's own route table - Phase 6 of
NCOP_ASSISTANT_UPGRADE_PLAN.md.

WHY THIS IS NOT drf-spectacular. The plan proposed introspecting DRF into OpenAPI
and converting operations to function schemas. Measured on this repo first
(23 December 2026), across all 150 registered routes:

    DRF APIView            48
    plain django View      72
    function / other       30
    serializers             0   (the only Serializer mention in the app is a
                                 commented-out import in views.py)

drf-spectacular introspects DRF. It cannot see the 72 plain `View` subclasses at
all - which is the entire Decision Board, the district reports, the boundary
tiles, the EWS layers and the PMD feeds, i.e. the part of NCOP an operator
actually asks about. And with no serializer anywhere, even for the 48 it can see
it has nothing to infer a parameter or response schema FROM; it would emit
near-empty operations and a wall of warnings.

Meanwhile 68 of the class-based views carry a docstring, and they are good ones:
DecisionBoardSusceptibilityView documents its parameters, their allowed values,
the payload, the cost in milliseconds and what the endpoint deliberately refuses
to do. That is better material than any OpenAPI stub, and it is already written.

So the derivation reads the VIEW, not an OpenAPI document generated from part of
it: the docstring for the description, and the view's own `get()` for the
parameters. No new dependency, and it covers plain Views and APIViews alike.

THE TWO GUARDS THE PLAN ASKED FOR, BOTH KEPT
  * The allow-list is a flag ON THE VIEW CLASS (`assistant_tool = True`), never a
    second list in another file. That is the whole lesson of controls_catalog.py,
    whose own header admits its ids must be kept matching by hand.
  * GET only, by construction. Only `get` is ever looked up and only `get` is ever
    called; there is no code path here that can reach post/put/patch/delete, so
    the model cannot be handed a write endpoint even by mis-flagging one.

WHAT IS DERIVED, AND FROM WHERE
  * tool name      <- the route's name in urls.py ("decision-board-meteogram")
  * description    <- the view docstring's first paragraph
  * query params   <- an AST read of the view's own get() for request.GET.get(...)
  * param types    <- int(...) / float(...) wrapped around that read
  * path params    <- the URL pattern's own converters (<slug:key>, <int:index>)
  * required       <- path parameters only; see _REQUIRED_NOTE below

Add a flagged route to urls.py and the assistant gains a working tool with no
hand-written schema anywhere. tests_assistant_route_tools proves exactly that by
registering a throwaway route inside the test.
"""
import ast
import inspect
import json
import logging
import textwrap
import threading

from django.test import RequestFactory
from django.urls import get_resolver
from django.urls.resolvers import RoutePattern

logger = logging.getLogger(__name__)

# The attribute a view sets to opt in. One word, on the view, next to the code it
# describes - so it cannot drift from the thing it is describing.
FLAG = "assistant_tool"

# Tool results are concatenated into the prompt, so a payload that is fine over
# HTTP can be ruinous here: the board document alone is megabytes. A derived tool
# truncates and SAYS it truncated, rather than silently handing the model half a
# JSON document that it will then reason about as if it were whole.
MAX_RESULT_CHARS = 6000

# Derived descriptions are capped for the same reason the hand-written schemas
# are: every schema is sent on every turn. Measured budget for the 7 board tools
# is 1,127 tokens; this keeps the derived ones in the same order.
MAX_DESCRIPTION_CHARS = 420

# Only these converters become parameters. A route whose converter is not here
# (a regex path, say) is still callable, but its path parameter is not described,
# so it is skipped rather than guessed at.
_CONVERTER_TYPES = {"int": "integer", "str": "string", "slug": "string",
                    "uuid": "string", "path": "string"}

# WHY QUERY PARAMETERS ARE NOT MARKED REQUIRED. Whether a view needs one is
# expressed in Python - `if not name: return JsonResponse(..., status=400)` - and
# inferring that from an AST means guessing at control flow. Rather than guess,
# every query parameter is optional in the schema and the view's OWN 400 message
# is handed back to the model verbatim, which then asks again with the parameter.
# The endpoint stays the single source of truth for what it requires, and the
# failure mode is one extra turn rather than a schema that quietly disagrees with
# the code. Path parameters ARE required: a URL without one does not resolve.
_REQUIRED_NOTE = "path parameters only"

_lock = threading.Lock()
_cache = None


# ---------------------------------------------------------------------------
# Derivation
# ---------------------------------------------------------------------------

def _view_class(callback):
    """The class behind a route, for plain Views (view_class) and DRF (cls)."""
    return getattr(callback, "view_class", None) or getattr(callback, "cls", None)


def _query_params(view):
    """Every request.GET.get("x") the view's own get() reads, with a type guess.

    Deliberately narrow: it matches `<something>.GET.get("literal")` and nothing
    else, so `request.headers.get("If-None-Match")` - which DecisionBoardView
    really does read - is not mistaken for a query parameter. A non-literal key
    cannot be described, so it is skipped rather than invented.
    """
    try:
        src = textwrap.dedent(inspect.getsource(view.get))
    except (OSError, TypeError, AttributeError):
        return {}
    try:
        tree = ast.parse(src)
    except SyntaxError:                                  # pragma: no cover
        return {}

    def get_reads(node):
        for n in ast.walk(node):
            if (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr == "get"
                    and isinstance(n.func.value, ast.Attribute)
                    and n.func.value.attr == "GET"
                    and n.args and isinstance(n.args[0], ast.Constant)
                    and isinstance(n.args[0].value, str)):
                yield n

    # A cast around the read is the only honest signal of the type the view wants.
    casts = {}
    for n in ast.walk(tree):
        if (isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id in ("int", "float")):
            for inner in get_reads(n):
                casts[inner.args[0].value] = ("integer" if n.func.id == "int"
                                              else "number")

    found = {}
    for n in get_reads(tree):
        name = n.args[0].value
        spec = {"type": casts.get(name, "string")}
        if len(n.args) > 1 and isinstance(n.args[1], ast.Constant):
            if n.args[1].value not in (None, ""):
                spec["description"] = f"Defaults to {n.args[1].value!r}."
        found.setdefault(name, spec)
    return found


def _path_params(pattern):
    """Path parameters from the URL pattern's own converters."""
    if not isinstance(pattern, RoutePattern):
        return {}
    out = {}
    for name, conv in (pattern.converters or {}).items():
        kind = _CONVERTER_TYPES.get(type(conv).__name__.replace("Converter", "").lower())
        if kind is None:
            # Unknown converter: describe it as text rather than drop the
            # parameter, or the tool would be uncallable.
            kind = "string"
        out[name] = {"type": kind}
    return out


def _description(view, path):
    """The view's docstring, trimmed to something a schema can carry.

    The first paragraph is the summary by convention throughout this app - every
    one of these views opens with `GET /api/... - what it is`. Later paragraphs
    are deployment notes and rationale, which belong in the knowledge base (P7),
    not in a schema that is re-sent on every turn.
    """
    doc = inspect.cleandoc(view.__doc__ or "").strip()
    if not doc:
        return f"Calls {path}. This endpoint has no description of its own."
    first = doc.split("\n\n")[0].strip().replace("\n", " ")
    first = " ".join(first.split())
    if len(first) > MAX_DESCRIPTION_CHARS:
        first = first[: MAX_DESCRIPTION_CHARS - 1].rstrip() + "\u2026"
    return first


def _tool_name(route_name):
    return "get_" + route_name.replace("-", "_").replace(".", "_")


def _walk(patterns, prefix=""):
    for p in patterns:
        if hasattr(p, "url_patterns"):
            yield from _walk(p.url_patterns, prefix + str(p.pattern))
            continue
        yield prefix + str(p.pattern), p


def derive(force=False):
    """Every flagged route, as a derived tool. Cached; the route table is static."""
    global _cache
    with _lock:
        if _cache is not None and not force:
            return _cache
        out = []
        for path, entry in _walk(get_resolver().url_patterns):
            view = _view_class(entry.callback)
            if view is None or not getattr(view, FLAG, False):
                continue
            if not entry.name:
                logger.warning("assistant_route_tools: %s is flagged but has no "
                               "name= in urls.py, so it cannot be reversed", path)
                continue
            # GET ONLY, BY CONSTRUCTION. No get(), no tool - and nothing else is
            # ever looked up, so a flagged write endpoint simply does not appear.
            if not callable(getattr(view, "get", None)):
                logger.warning("assistant_route_tools: %s is flagged but has no "
                               "get(); only GET endpoints become tools", path)
                continue
            params = dict(_query_params(view))
            pathp = _path_params(entry.pattern)
            params.update(pathp)
            out.append({
                "tool": _tool_name(entry.name),
                "route": entry.name,
                "path": "/" + path.lstrip("/"),
                "view": view,
                "description": _description(view, "/" + path.lstrip("/")),
                "params": params,
                "required": sorted(pathp),
            })
        out.sort(key=lambda r: r["tool"])
        _cache = out
        return out


def schemas():
    """The derived routes as function-calling schemas."""
    out = []
    for r in derive():
        props = {}
        for name, spec in sorted(r["params"].items()):
            prop = {"type": spec["type"]}
            if spec.get("description"):
                prop["description"] = spec["description"]
            props[name] = prop
        out.append({
            "type": "function",
            "function": {
                "name": r["tool"],
                "description": r["description"],
                "parameters": {"type": "object", "properties": props,
                               "required": r["required"]},
            },
        })
    return out


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------

def _call(route, args):
    """Call one flagged view in-process, GET only, and return parsed JSON."""
    from django.urls import reverse

    args = args or {}
    path_kwargs = {k: args[k] for k in route["required"] if k in args}
    missing = [k for k in route["required"] if k not in path_kwargs]
    if missing:
        return {"error": f"{route['tool']} needs {', '.join(missing)}."}
    try:
        url = reverse(route["route"], kwargs=path_kwargs)
    except Exception as exc:                             # noqa: BLE001
        return {"error": f"Could not build a URL for {route['route']}: {exc}"}

    query = {k: v for k, v in args.items()
             if k not in path_kwargs and v is not None and v != ""}
    request = RequestFactory().get(url, query)
    try:
        response = route["view"].as_view()(request, **path_kwargs)
    except Exception:
        logger.exception("assistant_route_tools: %s failed", route["tool"])
        return {"error": f"{route['path']} could not be read just now."}

    if getattr(response, "streaming", False):
        # Nothing flagged streams today; if something ever does, do not try to
        # drain it into a prompt.
        return {"error": f"{route['path']} streams its response and cannot be "
                         "read as a tool result."}

    ctype = (response.get("Content-Type") or "").lower()
    if "json" not in ctype:
        # Tiles and PNGs are real routes but not answers: their content is an
        # image. Say so rather than handing the model base64.
        return {"error": f"{route['path']} returns {ctype or 'a non-JSON body'}, "
                         "which cannot be read as a tool result.",
                "status": response.status_code}

    try:
        body = json.loads(response.content)
    except (ValueError, UnicodeDecodeError):
        return {"error": f"{route['path']} did not return readable JSON.",
                "status": response.status_code}

    if response.status_code >= 400:
        # The endpoint is the source of truth for what it requires, so its own
        # message goes back verbatim - see _REQUIRED_NOTE. The model reads it and
        # asks again with the parameter it was missing.
        return {"error": body.get("detail") or body.get("error") or
                         f"{route['path']} answered {response.status_code}.",
                "status": response.status_code, "endpoint": route["path"]}

    text = json.dumps(body, default=str)
    if len(text) > MAX_RESULT_CHARS:
        return {"endpoint": route["path"], "truncated": True,
                "note": (f"This payload is {len(text):,} characters; only the start "
                         "is shown. Ask a narrower question - most of these "
                         "endpoints take a district or a day."),
                "partial": text[:MAX_RESULT_CHARS]}
    return body


def executors():
    return {r["tool"]: (lambda args, _r=r: _call(_r, args)) for r in derive()}


# ---------------------------------------------------------------------------
# The route table as knowledge (Phase 7's first row)
# ---------------------------------------------------------------------------

# One chunk per group of routes rather than one per route: 150 single-line chunks
# would each be far too small to embed usefully and would crowd the collection,
# while the grouping - by URL prefix - is itself the answer to "what does NCOP
# expose for floods".
CATALOGUE_GROUP_SIZE = 12


def catalogue():
    """Every registered route as ingestable knowledge, flagged or not.

    This is NOT the tool surface - only flagged routes become tools. It is the
    answer to "which endpoint serves X", which is a troubleshooting question an
    operator really asks and which nothing else in the knowledge base answers:
    assistant_code_index indexes the same views' docstrings, but a view docstring
    does not know its own URL, and GRAPH_REPORT.md knows the class name but not
    the path. The mapping from path to view lives only in urls.py.

    Nothing is disclosed here that the app does not already serve: every one of
    these endpoints is open and unauthenticated by design (see
    NcopAssistantChatView's comment on why), and /docs/ already documents most of
    them in prose.
    """
    rows = []
    for path, entry in _walk(get_resolver().url_patterns):
        view = _view_class(entry.callback)
        doc = ""
        if view is not None:
            doc = inspect.cleandoc(view.__doc__ or "").split("\n\n")[0].strip()
        elif entry.callback is not None:
            doc = inspect.cleandoc(entry.callback.__doc__ or "").split("\n\n")[0].strip()
        doc = " ".join(doc.split())
        if len(doc) > 200:
            doc = doc[:199].rstrip() + "\u2026"
        name = entry.name or "(unnamed)"
        methods = "GET" if (view is not None and callable(getattr(view, "get", None))) else ""
        flagged = " [assistant tool]" if (view is not None and getattr(view, FLAG, False)) else ""
        rows.append({
            "path": "/" + path.lstrip("/"),
            "name": name,
            "line": f"/{path.lstrip('/')} (name={name}){' ' + methods if methods else ''}"
                    f"{flagged}" + (f" - {doc}" if doc else ""),
        })

    rows.sort(key=lambda r: r["path"])
    out = []
    for i in range(0, len(rows), CATALOGUE_GROUP_SIZE):
        group = rows[i:i + CATALOGUE_GROUP_SIZE]
        head = (f"NCOP route table, part {i // CATALOGUE_GROUP_SIZE + 1} - "
                f"endpoints {group[0]['path']} to {group[-1]['path']}")
        out.append({
            "id": f"route:{i // CATALOGUE_GROUP_SIZE}",
            "text": head + "\n" + "\n".join(r["line"] for r in group),
            "metadata": {"source_type": "route_catalogue", "source_file": "urls.py",
                         "chunk_index": i // CATALOGUE_GROUP_SIZE},
        })
    return out


# NOTHING IS DERIVED AT IMPORT TIME, AND THAT IS NOT AN OPTIMISATION.
# derive() reads the URL table. Loading the URL table imports urls.py, which
# imports chatbot, which imports assistant_tools, which imports this module - so
# deriving while this module is still being imported raised
#
#   ImproperlyConfigured: The included URLconf 'ncop_project.urls' does not
#   appear to have any patterns in it ... probably caused by a circular import
#
# which is Django's way of saying the URLconf is already half-loaded. Derivation
# therefore happens on FIRST USE, by which time the URL table is built, and the
# result is cached because the route table cannot change afterwards.
