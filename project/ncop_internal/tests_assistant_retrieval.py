# project/ncop_internal/tests_assistant_retrieval.py
# ---------------------------------------------------------------------------
# Tests for the assistant's hybrid retrieval (assistant_retrieval.py) and its
# measurement harness (assistant_eval.py), Phases 0 and 3 of
# NCOP_ASSISTANT_UPGRADE_PLAN.md.
#
# Two tiers, deliberately separated:
#
#   UNIT        Pure logic - tokenisation, BM25 scoring, RRF fusion. No
#               Chroma, no ONNX model, no network. These run everywhere,
#               including a fresh clone that has never ingested anything,
#               and they are what actually pin the behaviour.
#
#   INTEGRATION Scores the real retrievers against the real knowledge base.
#               SKIPPED when the collection is empty, because
#               `project/cache/` is gitignored - a fresh checkout has no KB
#               until somebody runs ingest_chat_knowledge, and a missing KB
#               is an un-run command, not a broken build.
# ---------------------------------------------------------------------------

import unittest
import unittest.mock   # explicit: unittest alone does not guarantee the submodule

from django.test import SimpleTestCase

from . import assistant_eval
from . import assistant_retrieval as ar


def _kb_ready():
    ids, _, _ = assistant_eval.collection_snapshot()
    return len(ids) > 100


class TheTokenizerKeepsNcopsIdentifiersFindable(SimpleTestCase):
    """The whole point of the lexical channel is exact tokens, so the
    tokeniser is the part most worth pinning."""

    def test_an_identifier_survives_whole(self):
        self.assertIn("ecmwf_min_temp", ar._tokenize("the ecmwf_min_temp report"))

    def test_an_identifier_is_also_indexed_in_parts(self):
        # So that "minimum temperature" can still reach a chunk that only
        # ever spells it ecmwf_min_temp.
        tokens = ar._tokenize("ecmwf_min_temp")
        for part in ("ecmwf", "min", "temp"):
            self.assertIn(part, tokens)

    def test_an_upper_snake_constant_is_lowercased_but_kept_whole(self):
        self.assertIn("stale_retry_s", ar._tokenize("STALE_RETRY_S is one hour"))

    def test_stopwords_and_single_characters_are_dropped(self):
        tokens = ar._tokenize("the a of and x")
        self.assertEqual(tokens, [])

    def test_camel_case_is_not_split(self):
        # NCOP's own identifiers are snake_case; splitting camel case would
        # shred real words in prose ("GeoServer" -> "geo", "server").
        self.assertIn("geoserver", ar._tokenize("GeoServer"))
        self.assertNotIn("geo", ar._tokenize("GeoServer"))


class TheBm25IndexScoresSensibly(SimpleTestCase):
    def setUp(self):
        self.index = ar._Bm25Index(
            ids=["a", "b", "c"],
            documents=[
                "the ecmwf_min_temp report gives the lowest air temperature of the day",
                "the ecmwf_snowfall report gives snow depth",
                "district boundaries are static and never refetched",
            ],
            metadatas=[{}, {}, {}],
        )

    def test_an_exact_identifier_finds_only_its_own_document(self):
        hits = self.index.search("ecmwf_min_temp", top_k=3)
        self.assertEqual(self.index.ids[hits[0][0]], "a")

    def test_a_term_absent_from_the_corpus_returns_nothing_rather_than_erroring(self):
        self.assertEqual(self.index.search("kerblamo_zzz", top_k=3), [])

    def test_idf_is_never_negative_even_for_a_term_in_most_documents(self):
        # The classic BM25 pitfall: a bare idf goes negative for a term in
        # more than half the corpus and starts PENALISING documents for
        # containing it. "the" is in 2 of 3 documents here.
        for term, value in self.index.idf.items():
            self.assertGreaterEqual(value, 0.0, term)

    def test_scores_are_returned_best_first(self):
        hits = self.index.search("report", top_k=3)
        self.assertEqual([s for _, s in hits], sorted((s for _, s in hits), reverse=True))

    def test_an_empty_query_returns_nothing(self):
        self.assertEqual(self.index.search("", top_k=3), [])


class RrfFusesOnRankNotOnScore(SimpleTestCase):
    """RRF's job is to combine two channels whose scores are not comparable.
    These pin the properties that matter, with both channels stubbed so the
    fusion is tested and nothing else is."""

    def _fuse(self, dense, lexical, top_k=3):
        def fake_dense(query, top_k):
            return [{"id": i, "text": i, "metadata": {}, "distance": 0.1} for i in dense]

        def fake_lexical(query, top_k):
            return [{"id": i, "text": i, "metadata": {}, "distance": None} for i in lexical]

        with unittest.mock.patch.object(ar.chat_engine, "retrieve", fake_dense), \
             unittest.mock.patch.object(ar, "lexical_retrieve", fake_lexical):
            return [c["id"] for c in ar.hybrid_retrieve("q", top_k=top_k)]

    def test_a_document_both_channels_found_beats_one_only_one_found(self):
        # "both" is 2nd in each list; "solo" is 1st in dense alone. Agreement
        # wins, which is the entire reason for fusing.
        order = self._fuse(dense=["solo", "both"], lexical=["other", "both"])
        self.assertEqual(order[0], "both")

    def test_losing_the_lexical_channel_degrades_to_dense_only(self):
        self.assertEqual(self._fuse(dense=["a", "b"], lexical=[]), ["a", "b"])

    def test_losing_the_dense_channel_degrades_to_lexical_only(self):
        self.assertEqual(self._fuse(dense=[], lexical=["x", "y"]), ["x", "y"])

    def test_the_result_is_capped_at_top_k(self):
        self.assertEqual(len(self._fuse(dense=list("abcdef"), lexical=list("ghijkl"), top_k=3)), 3)

    def test_each_result_records_which_channel_found_it(self):
        def fake_dense(query, top_k):
            return [{"id": "both", "text": "t", "metadata": {}, "distance": 0.1}]

        def fake_lexical(query, top_k):
            return [{"id": "both", "text": "t", "metadata": {}, "distance": None}]

        with unittest.mock.patch.object(ar.chat_engine, "retrieve", fake_dense), \
             unittest.mock.patch.object(ar, "lexical_retrieve", fake_lexical):
            chunk = ar.hybrid_retrieve("q", top_k=1)[0]
        self.assertEqual(chunk["ranks"], {"dense": 1, "lexical": 1})

    def test_retrieval_never_raises_when_the_dense_channel_explodes(self):
        def boom(query, top_k):
            raise RuntimeError("Chroma is unreadable")

        with unittest.mock.patch.object(ar.chat_engine, "retrieve", boom), \
             unittest.mock.patch.object(ar, "lexical_retrieve", lambda q, top_k: []):
            self.assertEqual(ar.hybrid_retrieve("q", top_k=3), [])


class TheHarnessBuildsItsOwnQuestions(SimpleTestCase):
    """The golden set is derived, so these check the derivation rather than
    any particular question."""

    def test_a_layer_label_is_extracted_from_its_chunk(self):
        self.assertEqual(
            assistant_eval._label_of("Layer: National Boundary. The National Boundary layer outlines..."),
            "National Boundary",
        )

    def test_a_control_label_is_extracted_the_same_way(self):
        self.assertEqual(
            assistant_eval._label_of("Control: Sidebar Menu. Opens the main sidebar."),
            "Sidebar Menu",
        )

    def test_ordinary_prose_yields_no_label(self):
        self.assertIsNone(assistant_eval._label_of("The board colours a district by area share."))

    def test_identifier_extraction_requires_an_underscore_and_some_length(self):
        found = assistant_eval._identifiers_in("rain and ecmwf_min_temp and STALE_RETRY_S and a_b")
        self.assertIn("ecmwf_min_temp", found)
        self.assertIn("STALE_RETRY_S", found)
        self.assertNotIn("rain", found)   # no underscore
        self.assertNotIn("a_b", found)    # too short to be a real identifier

    def test_our_own_metadata_keys_are_not_treated_as_ncop_identifiers(self):
        # source_type/item_key etc. are the harness's own plumbing; matching
        # them would measure nothing about NCOP.
        found = assistant_eval._identifiers_in("source_type and item_key and section_heading")
        self.assertEqual(found, set())


@unittest.skipUnless(_kb_ready(), "knowledge base not ingested (project/cache/ is gitignored)")
class AgainstTheRealKnowledgeBase(SimpleTestCase):
    """The integration tier. These are the numbers Phase 3 was accepted on.

    Thresholds are set BELOW the measured values, not at them, so ordinary
    drift from re-ingesting does not turn into a red build - the point is to
    catch a collapse, not to freeze a decimal."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.cases = assistant_eval.build_golden_set()
        cls.identifier_cases = [c for c in cls.cases if c["kind"] == "identifier"]

    def test_the_golden_set_covers_all_three_kinds(self):
        kinds = {c["kind"] for c in self.cases}
        self.assertEqual(kinds, {"label", "heading", "identifier"})

    def test_the_golden_set_is_deterministic_for_a_given_seed(self):
        again = assistant_eval.build_golden_set()
        self.assertEqual([c["query"] for c in self.cases], [c["query"] for c in again])

    def test_every_expected_chunk_id_really_exists(self):
        ids, _, _ = assistant_eval.collection_snapshot()
        known = set(ids)
        for case in self.cases:
            self.assertTrue(case["expect"] <= known, case["query"])

    def test_hybrid_beats_dense_on_exact_identifiers(self):
        """The measured justification for this phase: dense-only found 0.375
        of NCOP's own identifiers; hybrid found 0.900 (2026-12-23)."""
        from . import chat_engine

        dense = assistant_eval.evaluate(chat_engine.retrieve, self.identifier_cases, k=8)
        hybrid = assistant_eval.evaluate(ar.hybrid_retrieve, self.identifier_cases, k=8)
        self.assertGreater(hybrid["overall"]["recall"], dense["overall"]["recall"])
        self.assertGreaterEqual(hybrid["overall"]["recall"], 0.75)

    def test_hybrid_does_not_regress_on_ordinary_labels(self):
        """A change that fixed identifiers by breaking normal questions
        would be a bad trade. Dense-only scored 0.975 on labels."""
        label_cases = [c for c in self.cases if c["kind"] == "label"]
        hybrid = assistant_eval.evaluate(ar.hybrid_retrieve, label_cases, k=8)
        self.assertGreaterEqual(hybrid["overall"]["recall"], 0.95)

    def test_the_lexical_channel_is_effectively_free(self):
        """Measured at well under 1 ms/query. The budget here is generous
        (25 ms) because the assertion that matters is 'this is not where the
        time goes' - the ONNX embedding dominates retrieval latency by
        roughly two orders of magnitude."""
        import time

        queries = [c["query"] for c in self.identifier_cases[:20]] or ["rain"]
        ar.get_index()  # build cost is once per process, not per query
        start = time.time()
        for query in queries:
            ar.lexical_retrieve(query, top_k=8)
        per_query_ms = (time.time() - start) / len(queries) * 1000
        self.assertLess(per_query_ms, 25.0, f"{per_query_ms:.2f} ms/query")

class GradingTheRetrieval(SimpleTestCase):
    """Phase 8's CRAG step, reduced to what measurement actually supports.

    The important content here is the NEGATIVE result: the fused RRF score cannot
    grade retrieval, and neither can BM25 alone. Both were measured and both were
    rejected. Without these tests somebody reads "we already have a score" and
    reaches for the wrong one.
    """

    def test_a_close_match_is_strong(self):
        grade, best = ar.grade_context([{"distance": 0.53}, {"distance": 0.9}])
        self.assertEqual(grade, "strong")
        self.assertAlmostEqual(best, 0.53)

    def test_a_distant_match_is_weak(self):
        grade, best = ar.grade_context([{"distance": 1.45}, {"distance": 1.6}])
        self.assertEqual(grade, "weak")
        self.assertAlmostEqual(best, 1.45)

    def test_the_best_chunk_decides_not_the_first_one(self):
        """Fusion reorders by rank, so the nearest chunk is not always at index 0."""
        grade, best = ar.grade_context([{"distance": 1.6}, {"distance": 0.6}])
        self.assertEqual(grade, "strong")
        self.assertAlmostEqual(best, 0.6)

    def test_nothing_retrieved_is_weak_not_strong(self):
        """Unknown is not the same as good. An empty retrieval must never be graded
        as solid context."""
        self.assertEqual(ar.grade_context([])[0], "weak")
        self.assertEqual(ar.grade_context(None)[0], "weak")

    def test_chunks_with_no_distance_are_weak_not_strong(self):
        """The lexical channel alone returns chunks carrying no distance."""
        grade, best = ar.grade_context([{"rrf": 0.0328}, {"rrf": 0.03}])
        self.assertEqual(grade, "weak")
        self.assertIsNone(best)

    def test_the_threshold_sits_inside_the_measured_gap(self):
        """Measured 23 Dec 2026 on the live collection: in-domain questions topped
        out at 1.1663 and out-of-domain ones started at 1.3271. A threshold outside
        that gap is not supported by the measurement."""
        self.assertGreater(ar.CONTEXT_WEAK_DISTANCE, 1.1663)
        self.assertLess(ar.CONTEXT_WEAK_DISTANCE, 1.3271)

    def test_the_threshold_errs_toward_hedging(self):
        """A false "strong" means an answer confabulated from eight irrelevant
        chunks, in an operational system, during an event. A false "weak" only
        means a hedged answer. The threshold is placed accordingly - toward the
        in-domain side of the gap, not its midpoint."""
        midpoint = (1.1663 + 1.3271) / 2
        self.assertLessEqual(ar.CONTEXT_WEAK_DISTANCE, midpoint + 0.01)

    def test_the_weak_note_tells_the_model_what_to_do_not_what_the_score_was(self):
        """The model does not need to know about cosine distance to act correctly,
        and a number in a prompt invites it to reason about the number."""
        note = ar.WEAK_CONTEXT_NOTE
        self.assertNotIn("distance", note.lower())
        self.assertNotIn("1.25", note)
        self.assertIn("does not cover", note)

    def test_rrf_cannot_grade_retrieval_and_this_is_structural(self):
        """THE NEGATIVE RESULT. RRF scores rank, not similarity: a chunk ranked
        first in both channels scores 2/(RRF_K+1) whatever the match is worth. A
        perfect-looking fused score is therefore reachable by a query with nothing
        to do with NCOP - measured: "translate hello into Japanese" scored 0.03279,
        above every in-domain question."""
        perfect = 2.0 / (ar.RRF_K + 1)
        self.assertAlmostEqual(perfect, 0.032786, places=5)
        # The same perfect score, from a chunk that is nowhere near the query.
        far = {"rrf": perfect, "distance": 1.67, "ranks": {"dense": 1, "lexical": 1}}
        self.assertEqual(ar.grade_context([far])[0], "weak")

    def test_the_grade_is_read_from_the_distance_not_the_fused_score(self):
        """A chunk with a top fused score and a far distance must grade weak; one
        with a poor fused score and a near distance must grade strong."""
        self.assertEqual(ar.grade_context([{"rrf": 0.9, "distance": 1.9}])[0], "weak")
        self.assertEqual(ar.grade_context([{"rrf": 0.0001, "distance": 0.4}])[0], "strong")
