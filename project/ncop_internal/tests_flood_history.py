# project/ncop_internal/tests_flood_history.py
# ---------------------------------------------------------------------------
# Guards for the observed flood history (flood_history.py).
#
# The point of most of these is not that the arithmetic runs - it is that the
# honest limits stay attached to the numbers. A historical observation that
# loses its caveats quietly becomes a forecast in someone's head.
import json
import os
import pathlib

import numpy as np
from django.test import SimpleTestCase

from . import flood_history as fh


class SettingsTests(SimpleTestCase):
    """The constants the published numbers depend on."""

    def test_collection_is_the_global_flood_database(self):
        self.assertEqual(fh.GFD, "GLOBAL_FLOOD_DB/MODIS_EVENTS/V1")
        self.assertEqual(fh.GFD_SCALE_M, 250)

    def test_grid_matches_the_district_raster(self):
        # The per-district reduction is a bincount over dr.raster()'s pixels, so
        # the fetched grid must be that grid exactly - not merely a similar one.
        from . import district_reports as dr
        src = pathlib.Path(__file__).with_name("flood_history.py").read_text(encoding="utf-8")
        self.assertIn('dr._WIN["west"]', src)
        self.assertIn('dr._WIN["north"]', src)
        self.assertIn("dr._FINE", src)
        self.assertAlmostEqual(dr._FINE, 0.025)

    def test_small_border_events_are_excluded(self):
        # 95 GFD footprints touch Pakistan but most are Indian or Afghan floods
        # whose basin-wide footprint clips the border. 50 km2 is the measured
        # cut that leaves 44 real events.
        self.assertGreaterEqual(fh.MIN_KM2, 50.0)

    def test_repeat_rule_matches_the_atlas(self):
        # flood_atlas.py calls land "repeatedly flooded" at three or more years;
        # if these drift apart the two products stop being comparable.
        self.assertEqual(fh.REPEAT, 3)

    def test_border_is_clipped_to_pakistan(self):
        # Without this the totals silently include Indian and Afghan flooding.
        self.assertEqual(fh.BORDER, "USDOS/LSIB_SIMPLE/2017")


class GridMappingTests(SimpleTestCase):
    """_to_pixels must place values on the right districts."""

    def test_round_trip_puts_each_cell_on_its_own_pixel(self):
        from . import district_reports as dr
        R = dr.raster()
        h, w = R["shape"]
        grid = np.arange(h * w, dtype=np.float32).reshape(h, w)
        out = fh._to_pixels(grid)
        self.assertEqual(len(out), len(R["d"]))
        # Every land pixel should carry its own flat index back.
        pos, inside = R["pos"], R["pos"] >= 0
        want = grid.ravel()[inside]
        np.testing.assert_allclose(out[pos[inside]], want)

    def test_cells_outside_every_district_are_dropped(self):
        from . import district_reports as dr
        R = dr.raster()
        h, w = R["shape"]
        out = fh._to_pixels(np.zeros((h, w), np.float32))
        self.assertEqual(float(out.sum()), 0.0)


_DOC = fh.load()
_SKIP = "flood history has not been built (manage.py build_flood_history)"


class BuiltArtefactTests(SimpleTestCase):
    """Checks against the artefact that is actually shipped."""

    def setUp(self):
        if not _DOC:
            self.skipTest(_SKIP)

    def test_every_district_array_is_the_same_length(self):
        D = _DOC["districts"]
        n = len(D["names"])
        self.assertGreater(n, 100)
        for key in ("area_km2", "ever_flooded_km2", "repeatedly_flooded_km2",
                    "share_ever_flooded", "most_events_worst_cell"):
            self.assertEqual(len(D[key]), n, key)

    def test_flooded_area_never_exceeds_the_district(self):
        D = _DOC["districts"]
        for name, ever, area in zip(D["names"], D["ever_flooded_km2"], D["area_km2"]):
            self.assertLessEqual(ever, area + 1.0, name)

    def test_repeat_area_is_inside_the_ever_area(self):
        D = _DOC["districts"]
        for name, rep, ever in zip(D["names"], D["repeatedly_flooded_km2"],
                                   D["ever_flooded_km2"]):
            self.assertLessEqual(rep, ever + 1e-6, name)

    def test_share_is_a_share(self):
        for s in _DOC["districts"]["share_ever_flooded"]:
            self.assertGreaterEqual(s, 0.0)
            self.assertLessEqual(s, 1.0)

    def test_events_are_dated_and_inside_the_collections_years(self):
        self.assertGreaterEqual(_DOC["event_count"], 20)
        for e in _DOC["events"]:
            self.assertIsNotNone(e["date"], e)
            self.assertGreaterEqual(e["year"], 2000)
            self.assertLessEqual(e["year"], 2018)
            self.assertGreater(e["km2_in_pakistan"], fh.MIN_KM2)

    def test_events_are_newest_first(self):
        dates = [e["date"] for e in _DOC["events"]]
        self.assertEqual(dates, sorted(dates, reverse=True))

    def test_the_2022_flood_is_absent_and_said_to_be(self):
        # The largest flood in Pakistan's recorded history is not in this
        # collection. Anyone reading a district's history must be told.
        self.assertNotIn(2022, _DOC["years_covered"])
        self.assertTrue(any("2022" in c for c in _DOC["caveats"]),
                        "the missing 2022 flood must stay in the caveats")

    def test_the_cloud_limitation_stays_documented(self):
        # MODIS is optical: the measured 2010 footprint is a seventh of NCOP's
        # own. Dropping this note would make the numbers look authoritative.
        blob = " ".join(_DOC["caveats"]).lower()
        self.assertIn("optical", blob)
        self.assertIn("2010", blob)

    def test_it_is_labelled_as_observation_not_forecast(self):
        self.assertTrue(any("forecast" in c.lower() for c in _DOC["caveats"]))

    def test_bigger_severity_means_a_bigger_envelope(self):
        # Structural: a High flood must cover at least as much ground as a Low
        # one on the same river. If this breaks, an extent has been mis-keyed.
        by_river = {}
        for rec in _DOC["extents"].values():
            by_river.setdefault(rec["river"], {})[rec["severity"]] = rec["envelope_km2"]
        order = ["Low", "Medium", "High"]
        for river, sev in by_river.items():
            got = [sev[s] for s in order if s in sev]
            self.assertEqual(got, sorted(got), f"{river}: {sev}")

    def test_tighter_envelopes_are_better_observed(self):
        # Measured, not assumed: a Low envelope hugs the channel, so a larger
        # share of it has actually been seen under water. Held on all seven
        # rivers when built (Upper Indus 64/62/58%, Sutlej 12/10/8%). A break
        # here means the extents or the recurrence grid have shifted.
        by_river = {}
        for rec in _DOC["extents"].values():
            by_river.setdefault(rec["river"], {})[rec["severity"]] = \
                rec["share_of_envelope_observed"]
        for river, sev in by_river.items():
            got = [sev[s] for s in ["High", "Medium", "Low"] if s in sev]
            self.assertEqual(got, sorted(got), f"{river}: {sev}")

    def test_most_observed_flooding_is_outside_the_river_envelopes(self):
        # The headline finding, pinned so it cannot be lost silently: the seven
        # river envelopes cover less ground than Pakistan has actually been seen
        # to flood, so a flood lane built only on them is blind to most of it.
        nat = _DOC["national"]
        self.assertLess(nat["share_of_observed_inside_an_envelope"], 0.5)
        self.assertLess(nat["union_of_envelopes_km2"], nat["observed_flooded_km2"])

    def test_overlap_cannot_exceed_either_side(self):
        nat = _DOC["national"]
        self.assertLessEqual(nat["inside_any_envelope_km2"], nat["observed_flooded_km2"] + 1)
        self.assertLessEqual(nat["inside_any_envelope_km2"], nat["union_of_envelopes_km2"] + 1)

    def test_every_extent_is_compared(self):
        from . import flood_extent_exposure as fx
        self.assertEqual(set(_DOC["extents"]), set(fx.EXTENTS))

    def test_known_flood_districts_rank_at_the_top(self):
        # A sanity check on the whole chain. If the grid were misaligned, or the
        # border clip wrong, the worst-flooded districts would not be the ones
        # every flood report in Pakistan names.
        D = _DOC["districts"]
        top = {n for n, _ in sorted(zip(D["names"], D["ever_flooded_km2"]),
                                    key=lambda r: -r[1])[:12]}
        for name in ("Sujawal", "Badin", "Muzaffargarh", "Rajanpur"):
            self.assertIn(name, top)

    def test_the_file_stays_small_enough_to_load_in_a_request(self):
        size = os.path.getsize(fh._path())
        self.assertLess(size, 512 * 1024, "flood history should stay well under 512 KB")


class ReadingTests(SimpleTestCase):
    def setUp(self):
        if not _DOC:
            self.skipTest(_SKIP)

    def test_for_district_returns_a_whole_record(self):
        rec = fh.for_district(0)
        self.assertIsNotNone(rec)
        for key in ("district", "ever_flooded_km2", "repeatedly_flooded_km2",
                    "share_ever_flooded", "most_events_worst_cell", "years_covered"):
            self.assertIn(key, rec)

    def test_for_district_rejects_an_index_that_is_not_there(self):
        self.assertIsNone(fh.for_district(10_000))
        self.assertIsNone(fh.for_district(-1))

    def test_worst_events_are_the_biggest_first(self):
        got = fh.worst_events(5)
        self.assertEqual(len(got), 5)
        areas = [e["km2_in_pakistan"] for e in got]
        self.assertEqual(areas, sorted(areas, reverse=True))

    def test_load_is_cached_by_modification_time(self):
        a, b = fh.load(), fh.load()
        self.assertIs(a, b)


class NoEarthEngineInRequestsTests(SimpleTestCase):
    """Reading the history must never reach Earth Engine."""

    def test_reading_helpers_do_not_import_earth_engine(self):
        src = pathlib.Path(__file__).with_name("flood_history.py").read_text(encoding="utf-8")
        tail = src[src.index("# ------------------------------------------------------------------ reading"):]
        for bad in ("ee.", "_ee(", "ews_layers"):
            self.assertNotIn(bad, tail, f"{bad} must not appear in the read path")

    def test_the_artefact_is_plain_json(self):
        if not _DOC:
            self.skipTest(_SKIP)
        with open(fh._path(), encoding="utf-8") as f:
            json.load(f)


class ContextGateTests(SimpleTestCase):
    """The gate that keeps the board quiet in normal conditions."""

    def setUp(self):
        if not _DOC:
            self.skipTest(_SKIP)

    def test_normal_conditions_show_nothing(self):
        # The whole point: FFD, GloFAS and the rest reading normal is exactly
        # when there is nothing to put in context.
        self.assertIsNone(fh.context(0, 0))

    def test_watch_and_above_show_the_history(self):
        for level in (1, 2, 3, 4):
            self.assertIsNotNone(fh.context(0, level), f"level {level}")

    def test_the_gate_is_the_condition_not_the_calendar(self):
        # Being out of season must NOT suppress a raised hazard: the 2022 floods
        # began in mid-June, ahead of the monsoon's mean 1 July onset, and the
        # board's standing rule is that a hazard is never hidden for being early.
        out = fh.context(0, 3, in_season=False)
        self.assertIsNotNone(out)
        self.assertFalse(out["prominent"])
        self.assertTrue(fh.context(0, 3, in_season=True)["prominent"])

    def test_a_bad_level_is_refused_rather_than_guessed(self):
        for bad in (None, "", "high", float("nan")):
            self.assertIsNone(fh.context(0, bad), repr(bad))

    def test_the_sentence_carries_units_and_a_caveat(self):
        out = fh.context(0, 2)
        self.assertIn("km\u00b2", out["sentence"])
        self.assertIn("not a forecast", out["caveat"])
        self.assertIn("2022", out["caveat"])

    def test_a_district_with_no_observed_flooding_says_so_without_implying_safety(self):
        D = _DOC["districts"]
        dry = [i for i, v in enumerate(D["ever_flooded_km2"]) if v < 1.0]
        if not dry:
            self.skipTest("every district has observed flooding")
        out = fh.context(dry[0], 2)
        self.assertIn("No floodwater", out["sentence"])
        self.assertIn("does not mean", out["sentence"],
                      "an unobserved district must not be implied to be safe")

    def test_an_unknown_district_is_refused(self):
        self.assertIsNone(fh.context(10_000, 4))

    def test_the_payload_stays_small(self):
        # It rides on every raised flood entry in the board document.
        import json as _json
        self.assertLess(len(_json.dumps(fh.context(0, 4))), 900)


class BoardWiringTests(SimpleTestCase):
    """The board must attach the history through the gate, not around it."""

    def test_the_board_calls_context_and_passes_the_season(self):
        src = pathlib.Path(__file__).with_name("decision_board.py").read_text(encoding="utf-8")
        self.assertIn("fh.context(i, int(d[\"level\"]), in_season=flood_season)", src)
        self.assertIn("hseason.in_season(\"flood\")", src)

    def test_the_board_does_not_reach_past_the_gate(self):
        # for_district() has no gate, so the board must not call it directly.
        src = pathlib.Path(__file__).with_name("decision_board.py").read_text(encoding="utf-8")
        self.assertNotIn("fh.for_district(", src)
        self.assertNotIn("fh.load()", src)

    def test_the_frontend_renders_the_history_and_its_source(self):
        root = pathlib.Path(__file__).resolve().parents[2] / "frontend" / "src"
        js = (root / "modules" / "decision-board.js").read_text(encoding="utf-8")
        self.assertIn("e.hist", js)
        self.assertIn("hist.sentence", js)
        self.assertIn("hist.caveat", js, "the caveat must travel with the number")
        self.assertIn("hist.src", js)
        css = (root / "styles" / "dashboard" / "_decision-board.css").read_text(encoding="utf-8")
        self.assertIn("db-hzhist", css)
