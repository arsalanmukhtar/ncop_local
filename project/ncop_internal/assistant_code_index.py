"""NCOP's own code, as knowledge the assistant can cite - Phase 7 of
NCOP_ASSISTANT_UPGRADE_PLAN.md.

WHY NOT tree-sitter, WHICH THE PLAN NAMED. tree-sitter IS importable on this
machine - but only because `graphifyy` pulls it in, and requirements.txt files
graphifyy under "DEV TOOLING (not required in prod)". An ingest that depends on a
dev-only transitive dependency is an ingest that works here and fails on the
production box, which is the exact class of failure this project keeps paying
for. Python's stdlib `ast` gives everything cAST needs for Python - nodes, line
ranges, docstrings - and is always there. tree-sitter's real advantage is other
languages; see FRONTEND, below.

WHAT cAST ACTUALLY CONTRIBUTES, and it is kept. cAST (EMNLP 2025 Findings) is a
chunking ALGORITHM, not a parser: split recursively at AST boundaries, merge
consecutive siblings greedily while they fit, and measure size in NON-WHITESPACE
characters so indentation does not eat the budget. Reported +4.3 Recall@5 on
RepoEval and +2.67 Pass@1 on SWE-bench. All three ideas are implemented here;
only the parser underneath differs.

WHAT IS INDEXED, AND WHY NOT THE WHOLE BODY. Measured over the 112 non-test
modules in this app on 23 December 2026:

    functions + classes          2,316   (1,254 of them documented, 54%)
    non-whitespace in all bodies 2,198,001  ->  ~2,198 chunks at this budget
    non-whitespace in docstrings   342,261  ->    ~342 chunks

The knowledge base holds about 2,377 chunks in total. Indexing every function
body would therefore very nearly DOUBLE it with numpy and Earth Engine plumbing
that answers no question an operator asks, and the plumbing would then compete
with the layer and control descriptions for the same eight retrieval slots. So a
chunk is a documented unit: its signature, its docstring, and the comment block
written directly above it - which in this codebase is where much of the real
rationale lives ("Measured 21 Dec 2026 at a Pakistani point ... and NO
wind_speed_of_gust at all"). Every chunk carries file and line numbers, so the
assistant can cite the function rather than paraphrase it.

HOW THIS DIFFERS FROM THE GRAPH REPORT ALREADY IN THE INGEST. graphify-out/
GRAPH_REPORT.md is already ingested as source_type="graph_report": 10,548 nodes
and 22,228 edges, i.e. WHICH things exist and HOW they connect. It carries no
code and no prose, so it cannot answer "why does the board answer 202" or
"what does area share mean". This index carries the content; the graph carries
the topology. They are complementary and both are kept.

FRONTEND. The 80 modules under frontend/src/modules are deliberately NOT parsed
here. JavaScript needs a JS parser, the only one available is the dev-only
tree-sitter above, and a brace-counting substitute would mis-chunk exactly the
template literals these modules are full of. The layer catalogue
(layer_catalog_parser.py) already derives the frontend knowledge that answers
operator questions.
"""
import ast
import io
import logging
import os

logger = logging.getLogger(__name__)

HERE = os.path.dirname(os.path.abspath(__file__))

# cAST measures size in NON-WHITESPACE characters, which is the point: a deeply
# indented method must not be charged for its indentation. Matched to the
# ingest's own CHUNK_CHAR_BUDGET so code chunks and doc chunks compete fairly in
# the same embedding space rather than one being systematically longer.
BUDGET = 1000

# A comment block directly above a definition is rationale; one far above it
# belongs to something else. Eight lines is enough for the banner comments this
# codebase uses and short enough not to drag in an unrelated section header.
MAX_LEAD_COMMENT_LINES = 8

# Test modules are excluded. 58 of them would add their own fixtures and
# assertions to the index, and an operator never asks what a test asserts.
# The modules that ARE indexed are the ones a question can be about.
EXCLUDE_PREFIXES = ("tests_",)
EXCLUDE_NAMES = {"__init__.py", "admin.py", "apps.py"}


def _nonws(text):
    return len("".join(text.split()))


def _signature(node):
    """A readable one-line signature, from the AST rather than the source text."""
    if isinstance(node, ast.ClassDef):
        bases = ", ".join(ast.unparse(b) for b in node.bases)
        return f"class {node.name}({bases})" if bases else f"class {node.name}"
    try:
        args = ast.unparse(node.args)
    except Exception:                                    # noqa: BLE001
        args = "..."
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return f"{prefix} {node.name}({args})"


def _lead_comment(lines, node):
    """The contiguous comment block written directly above a definition.

    Much of this codebase's reasoning is in comments rather than docstrings - the
    MET Norway fallback's measurement, the UTC-to-PKT trap, why a threshold is
    what it is. Dropping them would index the what and lose the why.
    """
    start = (node.decorator_list[0].lineno if node.decorator_list else node.lineno) - 1
    out = []
    i = start - 1
    while i >= 0 and len(out) < MAX_LEAD_COMMENT_LINES:
        stripped = lines[i].strip()
        if not stripped.startswith("#"):
            break
        # This codebase writes section banners as a rule of dashes with the heading
        # at the END of the same line:
        #     # ---------------------------------------- what is inside the zone
        # so the rule is stripped and the heading kept. A line that is NOTHING but
        # rule is a divider and is dropped entirely.
        text = stripped.lstrip("#").strip(" -=").strip()
        if text:
            out.append(text)
        i -= 1
    return " ".join(reversed(out))


def _units(tree, lines, module):
    """Every documented class and function, innermost first within its parent.

    A unit with no docstring AND no leading comment is skipped: it has nothing to
    say that its name does not already say, and indexing it would spend a
    retrieval slot on a signature.
    """
    out = []

    def visit(node, qual):
        for child in node.body if hasattr(node, "body") else []:
            if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            name = f"{qual}.{child.name}" if qual else child.name
            doc = (ast.get_docstring(child) or "").strip()
            lead = _lead_comment(lines, child)
            if doc or lead:
                out.append({
                    "module": module,
                    "qualname": name,
                    "signature": _signature(child),
                    "doc": doc,
                    "lead": lead,
                    "line": child.lineno,
                    "end_line": getattr(child, "end_lineno", child.lineno),
                })
            visit(child, name)

    visit(tree, "")
    return out


def _head(unit):
    """The locating line every chunk starts with.

    The QUALIFIED name, not the bare one: this app has many methods called get,
    build and run, and a chunk that says only "def get(self, request)" cannot be
    cited and cannot be told apart from forty others. Caught by
    tests_assistant_code_index.test_a_method_is_indexed_under_its_class.
    """
    sig = unit["signature"]
    qual = unit.get("qualname") or ""
    if "." in qual:
        # Rewrite "def method(self, x)" as "def Thing.method(self, x)".
        bare = qual.rsplit(".", 1)[1]
        sig = sig.replace(f" {bare}(", f" {qual}(", 1)
    return f"{unit['module']}:{unit['line']} - {sig}"


def _render(unit):
    """One unit as the text that gets embedded.

    Front-loaded with where it lives, because that is what makes a retrieved
    chunk citable: the assistant can say "decision_board.py:2634" instead of
    "somewhere in the board code".
    """
    parts = [_head(unit)]
    if unit["lead"]:
        parts.append(f"Note: {unit['lead']}")
    if unit["doc"]:
        parts.append(unit["doc"])
    return "\n".join(parts)


def _split_oversized(unit, text):
    """cAST's recursive split, for a unit bigger than the budget on its own.

    Split at paragraph boundaries, which in a docstring are the author's own
    structural units, and keep the locating header on every piece so a fragment
    is still citable.
    """
    head = _head(unit)
    paras = []
    for p in text.split("\n\n"):
        p = p.strip()
        if not p:
            continue
        if _nonws(p) <= BUDGET:
            paras.append(p)
            continue
        # The recursion bottoms out at a paragraph bigger than the whole budget -
        # this codebase has several, the longest measured at 3,067 non-whitespace
        # characters. Fall back to splitting it by line, which is still a boundary
        # the author wrote, rather than cutting mid-sentence at a character count.
        run = []
        for line in p.splitlines():
            if run and _nonws("\n".join(run + [line])) > BUDGET:
                paras.append("\n".join(run))
                run = []
            run.append(line)
        if run:
            paras.append("\n".join(run))

    chunks, cur = [], []
    for p in paras:
        trial = cur + [p]
        if cur and _nonws("\n\n".join(trial)) > BUDGET:
            chunks.append("\n\n".join(cur))
            cur = [p]
        else:
            cur = trial
    if cur:
        chunks.append("\n\n".join(cur))
    out = []
    for i, c in enumerate(chunks):
        out.append(c if c.startswith(head) else f"{head} (part {i + 1})\n{c}")
    return out


def chunk_module(path):
    """cAST chunks for one module: split at AST boundaries, merge greedily."""
    try:
        src = io.open(path, encoding="utf-8").read()
    except OSError:
        return []
    try:
        tree = ast.parse(src)
    except SyntaxError as exc:
        logger.warning("assistant_code_index: %s does not parse: %s", path, exc)
        return []

    module = "ncop_internal/" + os.path.basename(path)
    lines = src.splitlines()
    out = []

    # The module's own docstring is its summary and stands alone.
    mdoc = (ast.get_docstring(tree) or "").strip()
    if mdoc:
        text = f"{module} - module overview\n{mdoc}"
        out.extend(_split_oversized({"module": module, "line": 1,
                                     "signature": "module overview"}, text)
                   if _nonws(text) > BUDGET else [text])

    units = _units(tree, lines, module)

    # GREEDY MERGE, cAST's second idea. Consecutive units from the same module go
    # into one chunk while they fit, so a retrieval hit on a small helper brings
    # its neighbours - which is usually what a troubleshooting question needs.
    cur, cur_size = [], 0
    for u in units:
        text = _render(u)
        size = _nonws(text)
        if size > BUDGET:
            if cur:
                out.append("\n\n".join(cur))
                cur, cur_size = [], 0
            out.extend(_split_oversized(u, text))
            continue
        if cur and cur_size + size > BUDGET:
            out.append("\n\n".join(cur))
            cur, cur_size = [], 0
        cur.append(text)
        cur_size += size
    if cur:
        out.append("\n\n".join(cur))
    return out


def modules():
    """Every module this index covers, in a stable order."""
    out = []
    for name in sorted(os.listdir(HERE)):
        if not name.endswith(".py") or name in EXCLUDE_NAMES:
            continue
        if any(name.startswith(p) for p in EXCLUDE_PREFIXES):
            continue
        out.append(os.path.join(HERE, name))
    return out


def build():
    """Every code chunk, with the metadata the ingest needs.

    Ids are deterministic (module + index) so a re-ingest upserts cleanly over
    the previous run rather than growing the collection, which is the same
    contract every other source in ingest_chat_knowledge keeps.
    """
    out = []
    for path in modules():
        name = os.path.basename(path)
        for i, text in enumerate(chunk_module(path)):
            out.append({
                "id": f"code:{name}:{i}",
                "text": text,
                "metadata": {"source_type": "code", "source_file": f"ncop_internal/{name}",
                             "chunk_index": i},
            })
    return out
