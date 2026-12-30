# project/ncop_internal/tests_assistant_tool_retrieval.py
# ---------------------------------------------------------------------------
# The tools a turn puts on the wire (assistant_tools.tools_for).
#
# The schemas were the largest line item in the prompt - MEASURED at ~3,064
# tokens for 21 tools, on EVERY call, which is 38% of Groq's free-tier
# 8,000-tokens-per-minute allowance before the question is even read. These
# tests pin the three properties that make narrowing safe:
#
#   1. Every tool stays REGISTERED and callable; only the wire narrows.
#   2. A failure binds EVERYTHING (today's behaviour), never nothing - a turn
#      that binds too many tools is merely expensive, one that binds none
#      cannot answer.
#   3. The right tool is actually found, measured against hand-written
#      operator questions rather than text lifted from the descriptions.
# ---------------------------------------------------------------------------
import unittest
from unittest import mock

from django.test import SimpleTestCase

from . import assistant_tools as at


def _embedder_ready():
    """The CPU ONNX embedder, or None. Skipped rather than failed when the
    model cannot be loaded at all (no network on a fresh checkout)."""
    try:
        from . import chat_engine
        chat_engine.get_embedding_function()(["probe"])
        return True
    except Exception:
        return False


EMBEDDER = _embedder_ready()


def _names(tools):
    return [(t.get("function", t)).get("name") for t in tools]


class EveryToolStaysRegisteredOnlyTheWireNarrows(SimpleTestCase):
    def setUp(self):
        at._tool_index = None

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_the_registry_is_untouched_by_retrieval(self):
        before = _names(at.all_tools())
        at.tools_for("which districts are under a cold warning")
        self.assertEqual(_names(at.all_tools()), before)

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_the_selection_never_exceeds_top_k(self):
        self.assertLessEqual(len(at.tools_for("rain", top_k=5)), 5)
        self.assertLessEqual(len(at.tools_for("rain", top_k=8)), 8)

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_the_selection_is_a_subset_of_the_registry(self):
        registry = set(_names(at.all_tools()))
        self.assertTrue(set(_names(at.tools_for("river levels"))) <= registry)

    def test_asking_for_more_tools_than_exist_returns_every_tool(self):
        """No embedding work at all in this case - and so no reason to risk it."""
        everything = at.all_tools()
        self.assertEqual(_names(at.tools_for("anything", top_k=len(everything) + 5)),
                         _names(everything))

    def test_top_k_none_returns_every_tool(self):
        self.assertEqual(_names(at.tools_for("anything", top_k=None)),
                         _names(at.all_tools()))

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_a_narrowed_turn_still_binds_a_useful_number(self):
        """Not an empty list on a real question - the failure that would matter."""
        self.assertEqual(len(at.tools_for("is it a heatwave right now")), at.TOOL_TOP_K)


class ItDegradesToEveryToolRatherThanToNone(SimpleTestCase):
    """A turn that binds too many tools is expensive. One that binds none cannot
    answer. Expense is the failure we can afford, so every error path widens."""

    def setUp(self):
        at._tool_index = None

    def test_a_broken_embedder_binds_every_tool(self):
        from . import chat_engine
        with mock.patch.object(chat_engine, "get_embedding_function",
                               side_effect=RuntimeError("no onnx")):
            got = at.tools_for("which districts are under a cold warning")
        self.assertEqual(_names(got), _names(at.all_tools()))

    def test_an_embedder_returning_nonsense_binds_every_tool(self):
        from . import chat_engine
        with mock.patch.object(chat_engine, "get_embedding_function",
                               return_value=lambda texts: None):
            got = at.tools_for("anything")
        self.assertEqual(_names(got), _names(at.all_tools()))

    def test_it_never_raises_into_the_turn(self):
        from . import chat_engine
        with mock.patch.object(chat_engine, "get_embedding_function",
                               side_effect=MemoryError("out of RAM")):
            at.tools_for("anything")          # must not propagate


class TheIndexIsBuiltOnceAndRebuiltOnlyWhenTheRegistryChanges(SimpleTestCase):
    """Embedding 21 tools costs ~0.9 s. Paying it per turn would hand back
    more latency than the saved tokens are worth."""

    def setUp(self):
        at._tool_index = None

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_a_second_question_does_not_re_embed_the_tools(self):
        from . import chat_engine
        real = chat_engine.get_embedding_function()
        batches = []

        def counting(texts):
            batches.append(len(texts))
            return real(texts)

        with mock.patch.object(chat_engine, "get_embedding_function", return_value=counting):
            at.tools_for("first question")
            at.tools_for("second question")
        # One batch of 21 (the index) + one batch of 1 per query.
        self.assertEqual(batches.count(len(at.all_tools())), 1,
                         f"the tool index was embedded more than once: {batches}")

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_a_registry_that_gains_a_tool_rebuilds_the_index(self):
        at.tools_for("warm the index")
        first = at._tool_index[0]
        extra = {"type": "function", "function": {"name": "get_invented_tool",
                                                  "description": "A tool added after the index was built.",
                                                  "parameters": {"type": "object", "properties": {}}}}
        with mock.patch.object(at, "all_tools", return_value=at.ALL_TOOLS + [extra]):
            at.tools_for("warm it again")
            self.assertNotEqual(at._tool_index[0], first,
                                "a changed registry served a stale index")
            self.assertIn("get_invented_tool", at._tool_index[0])


class TheRightToolIsActuallyFound(SimpleTestCase):
    """Hand-written operator questions, NOT text lifted from the tool
    descriptions. A golden set extracted from the descriptions would score
    ~1.0 by construction - the same artefact assistant_eval.py already warns
    about for chunk retrieval, and worth repeating here because it is the
    easy mistake to make twice."""

    GOLD = [
        ("which districts are under a cold warning", "get_board_hazard_districts"),
        ("how many districts raised a warning today", "get_board_overview"),
        ("what is the situation in Hunza", "get_board_district"),
        ("why is the fire hazard not showing any districts", "get_board_hazard_readiness"),
        ("how accurate is the board at predicting rain", "get_board_accuracy"),
        ("is the board still building", "get_system_health"),
        ("what is the weather in Islamabad for the next 5 days", "get_weather_forecast"),
        ("how bad is the air in Lahore", "get_air_quality"),
        ("what are the current river levels at Guddu barrage", "get_ffd_waterlevels"),
        ("how much rain fell yesterday", "get_rainfall_report"),
        ("is it a heatwave right now", "get_heatwave_monitoring"),
    ]

    def setUp(self):
        at._tool_index = None

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_every_hand_written_question_finds_its_tool(self):
        missed = []
        for question, want in self.GOLD:
            if want not in _names(at.tools_for(question)):
                missed.append((question, want))
        self.assertEqual(missed, [], f"{len(missed)}/{len(self.GOLD)} questions lost their tool")

    @unittest.skipUnless(EMBEDDER, "embedder unavailable")
    def test_the_meteogram_is_findable_from_its_own_docstring(self):
        """A REGRESSION GUARD, and the reason the derived-tool design is worth
        having. This question originally ranked the meteogram 6th - outside a
        top-5 - because its description was the terse auto-derived first line of
        DecisionBoardMeteogramView's docstring. Rewriting that one docstring
        took recall@5 from 0.952 to 1.000. The description IS the docstring, so
        if someone shortens it again this test fails rather than the assistant
        quietly losing the tool."""
        got = _names(at.tools_for("show me every centre's forecast week for Chitral"))
        self.assertIn("get_decision_board_meteogram", got)
