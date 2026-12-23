"""Tools nobody wrote a schema for - Phase 6 of NCOP_ASSISTANT_UPGRADE_PLAN.md.

The gate the plan set for this phase: "a new board endpoint added to urls.py with
the flag set becomes a working assistant tool with no hand-written schema, proven
by a test that adds a throwaway route." That is
TheGateANewRouteBecomesAToolByItself, below.

Everything else here pins a guard, because the risk of deriving a tool surface is
not that it fails loudly - it is that it quietly exposes something it should not,
or describes something inaccurately and the model believes it.
"""
import json
import unittest.mock

from django.http import HttpResponse, JsonResponse
from django.test import SimpleTestCase, override_settings
from django.urls import path
from django.views import View

from . import assistant_route_tools as art


# --------------------------------------------------------------------------
# A throwaway app, registered only for the gate test's own URLconf.
# --------------------------------------------------------------------------

class ThrowawayFlaggedView(View):
    """GET /api/throwaway/ - a made-up endpoint that exists only in this test.

    A second paragraph, which must NOT reach the schema - later paragraphs are
    rationale and deployment notes, and the schema is re-sent on every turn.
    """

    assistant_tool = True

    def get(self, request, slug):
        district = (request.GET.get("district") or "").strip()
        if not district:
            return JsonResponse({"detail": "district is required"}, status=400)
        day = int(request.GET.get("day") or 0)
        # Not a query parameter, and must never be read as one.
        request.headers.get("If-None-Match")
        return JsonResponse({"slug": slug, "district": district, "day": day})


class ThrowawayUnflaggedView(View):
    """GET /api/throwaway-unflagged/ - deliberately not flagged."""

    def get(self, request):
        return JsonResponse({"never": "offered"})


class ThrowawayWriteView(View):
    """POST /api/throwaway-write/ - flagged by mistake, and has no get()."""

    assistant_tool = True

    def post(self, request):                             # pragma: no cover
        raise AssertionError("a derived tool must never be able to reach a write")


class ThrowawayImageView(View):
    """GET /api/throwaway-image/ - a real route whose body is an image."""

    assistant_tool = True

    def get(self, request):
        return HttpResponse(b"\x89PNG\r\n", content_type="image/png")


class ThrowawayHugeView(View):
    """GET /api/throwaway-huge/ - a map payload, not an answer."""

    assistant_tool = True

    def get(self, request):
        return JsonResponse({"rows": ["x" * 80 for _ in range(500)]})


urlpatterns = [
    path("api/throwaway/<slug:slug>/", ThrowawayFlaggedView.as_view(), name="throwaway"),
    path("api/throwaway-unflagged/", ThrowawayUnflaggedView.as_view(), name="throwaway-unflagged"),
    path("api/throwaway-write/", ThrowawayWriteView.as_view(), name="throwaway-write"),
    path("api/throwaway-image/", ThrowawayImageView.as_view(), name="throwaway-image"),
    path("api/throwaway-huge/", ThrowawayHugeView.as_view(), name="throwaway-huge"),
]


class _Derived(SimpleTestCase):
    """Derives against the throwaway URLconf above instead of NCOP's real one."""

    def setUp(self):
        self._ctx = override_settings(ROOT_URLCONF=__name__)
        self._ctx.enable()
        art.derive(force=True)
        self.addCleanup(lambda: (self._ctx.disable(), art.derive(force=True)))

    def tool(self, name):
        return next(r for r in art.derive() if r["tool"] == name)


class TheGateANewRouteBecomesAToolByItself(_Derived):
    """THE PHASE GATE. Nothing below was written for ThrowawayFlaggedView: no
    schema, no executor, no entry in any list. It is a tool because a view set one
    attribute next to its own code."""

    def test_the_route_became_a_tool(self):
        self.assertEqual(self.tool("get_throwaway")["path"], "/api/throwaway/<slug:slug>/")

    def test_the_name_came_from_the_route_name(self):
        names = [r["tool"] for r in art.derive()]
        self.assertIn("get_throwaway", names)

    def test_the_description_came_from_the_views_own_docstring(self):
        desc = self.tool("get_throwaway")["description"]
        self.assertIn("a made-up endpoint that exists only in this test", desc)

    def test_only_the_first_paragraph_reaches_the_schema(self):
        """Later paragraphs are rationale. They belong in the knowledge base, not in
        a schema that is re-sent on every single turn."""
        self.assertNotIn("must NOT reach the schema",
                         self.tool("get_throwaway")["description"])

    def test_the_query_parameters_came_from_the_views_own_code(self):
        params = self.tool("get_throwaway")["params"]
        self.assertIn("district", params)
        self.assertIn("day", params)

    def test_a_cast_is_the_only_honest_signal_of_a_parameters_type(self):
        """`int(request.GET.get("day") or 0)` says day is a number. Nothing else in
        the view does, so nothing else is guessed."""
        params = self.tool("get_throwaway")["params"]
        self.assertEqual(params["day"]["type"], "integer")
        self.assertEqual(params["district"]["type"], "string")

    def test_a_header_read_is_not_a_query_parameter(self):
        """DecisionBoardView really does read request.headers.get("If-None-Match").
        A looser walker would offer the model an ETag to fill in."""
        self.assertNotIn("If-None-Match", self.tool("get_throwaway")["params"])

    def test_the_path_parameter_came_from_the_url_pattern_and_is_required(self):
        t = self.tool("get_throwaway")
        self.assertIn("slug", t["params"])
        self.assertEqual(t["required"], ["slug"])

    def test_the_schema_is_well_formed_function_calling_json(self):
        schema = next(s for s in art.schemas()
                      if s["function"]["name"] == "get_throwaway")
        self.assertEqual(schema["type"], "function")
        fn = schema["function"]
        self.assertTrue(fn["description"])
        self.assertEqual(fn["parameters"]["type"], "object")
        self.assertEqual(fn["parameters"]["required"], ["slug"])
        self.assertIn("district", fn["parameters"]["properties"])

    def test_it_actually_runs_and_returns_the_endpoints_own_answer(self):
        out = art.executors()["get_throwaway"]({"slug": "swat", "district": "Swat", "day": 2})
        self.assertEqual(out, {"slug": "swat", "district": "Swat", "day": 2})


class GetOnlyByConstruction(_Derived):
    """The model must not be handed a write endpoint even if somebody flags one."""

    def test_a_flagged_view_with_no_get_never_becomes_a_tool(self):
        self.assertNotIn("get_throwaway_write", [r["tool"] for r in art.derive()])

    def test_an_unflagged_view_never_becomes_a_tool(self):
        self.assertNotIn("get_throwaway_unflagged", [r["tool"] for r in art.derive()])

    def test_every_derived_tool_resolves_to_a_view_with_a_get(self):
        for r in art.derive():
            self.assertTrue(callable(getattr(r["view"], "get", None)), r["tool"])

    def test_the_executor_only_ever_issues_a_get(self):
        """Proven by watching the request that is built, not by reading the code."""
        seen = {}
        real = art.RequestFactory.get

        def spy(self, *a, **k):
            seen["called"] = True
            return real(self, *a, **k)

        with unittest.mock.patch.object(art.RequestFactory, "get", spy):
            art.executors()["get_throwaway"]({"slug": "a", "district": "Swat"})
        self.assertTrue(seen.get("called"))


class APayloadThatCannotGoInAPromptIsRefusedNotMangled(_Derived):
    def test_an_image_is_refused_rather_than_handed_over_as_bytes(self):
        out = art.executors()["get_throwaway_image"]({})
        self.assertIn("error", out)
        self.assertIn("image/png", out["error"])

    def test_an_oversized_payload_is_truncated_and_says_so(self):
        """A map payload silently cut in half is worse than no answer: the model
        reasons about it as though it were whole. Measured on the real board:
        tehsils 133 kB, hourly 210 kB, district-report's districts_meta 68 kB -
        which is why none of those three is flagged."""
        out = art.executors()["get_throwaway_huge"]({})
        self.assertTrue(out["truncated"])
        self.assertIn("narrower", out["note"])
        self.assertLessEqual(len(out["partial"]), art.MAX_RESULT_CHARS)

    def test_the_endpoints_own_refusal_is_relayed_verbatim(self):
        """Query parameters are optional in the schema on purpose - the ENDPOINT is
        the source of truth for what it requires, and its 400 tells the model what
        to ask for next. See assistant_route_tools._REQUIRED_NOTE."""
        out = art.executors()["get_throwaway"]({"slug": "swat"})
        self.assertEqual(out["status"], 400)
        self.assertEqual(out["error"], "district is required")

    def test_a_missing_path_parameter_is_caught_before_any_call(self):
        out = art.executors()["get_throwaway"]({})
        self.assertIn("needs slug", out["error"])


class TheRealRoutesNcopActuallyFlags(SimpleTestCase):
    """Against NCOP's own URLconf, not the throwaway one."""

    def test_every_flagged_route_has_a_docstring_to_describe_itself(self):
        """The docstring IS the description, so a flagged view without one ships a
        tool the model cannot understand. This caught a real mistake: the flag was
        first inserted ABOVE DistrictReportLegendView's docstring, which turned the
        docstring into a plain expression statement and emptied __doc__."""
        for r in art.derive():
            self.assertTrue((r["view"].__doc__ or "").strip(),
                            f"{r['tool']} is flagged but its view has no docstring")
            self.assertNotIn("no description of its own", r["description"])

    def test_the_flagged_routes_are_the_ones_that_were_measured(self):
        """Not a list to keep in step - an assertion that flagging stayed deliberate.
        Measured 23 Dec 2026: meteogram 2,383 B / 5.3 s and the report legend 381 B
        are answer-shaped; tehsils (133 kB), hourly (210 kB / 14.4 s) and
        district-report (68 kB of districts_meta alone) are map payloads and are
        deliberately NOT flagged."""
        self.assertEqual(sorted(r["tool"] for r in art.derive()),
                         ["get_decision_board_meteogram", "get_district_report_legend"])

    def test_no_derived_tool_shadows_a_hand_written_one(self):
        from .assistant_tools import ALL_TOOLS
        names = [t["function"]["name"] for t in ALL_TOOLS]
        self.assertEqual(len(names), len(set(names)))

    def test_the_bound_tool_count_stays_under_the_degradation_ceiling(self):
        """Several sources report tool selection degrading past roughly 30 tools.
        The allow-list is the mechanism that keeps us under it, which is exactly why
        it is an opt-in flag and not an opt-out one."""
        from .assistant_tools import ALL_TOOLS
        self.assertLessEqual(len(ALL_TOOLS) + 2, 30)

    def test_a_derived_schema_is_no_more_expensive_than_a_hand_written_one(self):
        for s in art.schemas():
            self.assertLess(len(json.dumps(s)) // 4, 260, s["function"]["name"])

class TheRouteTableIsKnowledgeEvenWhereItIsNotATool(SimpleTestCase):
    """Phase 7's first row. Only flagged routes become TOOLS; every route becomes
    knowledge, because "which endpoint serves the tehsil profiles" is a real
    troubleshooting question and nothing else in the collection can answer it - a
    view docstring does not know its own URL, and the graph report knows the class
    name but not the path."""

    def test_it_covers_every_registered_route(self):
        from django.urls import get_resolver
        routes = len(list(art._walk(get_resolver().url_patterns)))
        listed = sum(len(c["text"].splitlines()) - 1 for c in art.catalogue())
        self.assertEqual(listed, routes)

    def test_routes_are_grouped_rather_than_one_chunk_each(self):
        """150 single-line chunks would each be too small to embed usefully and
        would crowd out everything else in the collection."""
        chunks = art.catalogue()
        self.assertLess(len(chunks), 30)
        self.assertGreater(len(chunks), 5)

    def test_every_chunk_carries_the_path_and_the_route_name(self):
        for c in art.catalogue():
            for line in c["text"].splitlines()[1:]:
                self.assertIn("(name=", line)
                self.assertTrue(line.startswith("/"), line)

    def test_a_flagged_route_says_so(self):
        text = "\n".join(c["text"] for c in art.catalogue())
        self.assertIn("[assistant tool]", text)

    def test_ids_are_deterministic_so_a_re_ingest_upserts_rather_than_grows(self):
        self.assertEqual([c["id"] for c in art.catalogue()],
                         [c["id"] for c in art.catalogue()])

    def test_it_is_tagged_as_its_own_source(self):
        for c in art.catalogue():
            self.assertEqual(c["metadata"]["source_type"], "route_catalogue")
            self.assertEqual(c["metadata"]["source_file"], "urls.py")
