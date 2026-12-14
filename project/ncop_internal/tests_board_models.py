"""The second model, and the multi-centre meteogram.

WHY THIS EXISTS
---------------
The board's Accuracy page listed cold, heat and wind as carried on ECMWF IFS alone, and wind
as never scored at all. A second opinion fixes that only if it is honest about four things,
each of which these tests pin:

  1. IT MUST BE COMPARABLE. GFS is read through district_reports, on NCOP's own bands, by the
     same area rule, with the same Rothfusz heat-index regression. The alternative - a point
     forecast API - samples the district CENTROID while NCOP grades a tenth of its AREA.
     Running the same model (ecmwf_ifs025) through both samplings measured that gap over
     1,304 district-days on 10 Dec 2026: 2.12 degC on the night minimum, as wide as a whole
     cold band, and 8.00 km/h on gusts. A cross-check with a floor that wide cannot speak
     about a one-band difference, which is why the board-wide tier is not built on it.

  2. IT MUST NEVER SET A LEVEL. Two models agreeing is not an observation. The lane may move
     confidence and explain itself, and that is all.

  3. AGREEMENT MUST BE CONDITIONAL. Unconditional agreement over a dry Pakistan is the trap
     that once scored rain at 99.97% (board_accuracy). Gusts agree on 97.8% of all
     district-days and on 9.4% of the days when either model actually raises a gale. The
     second number is the true one and the tests refuse a table that loses it.

  4. COLD MUST STAY ASYMMETRIC. GFS runs +2.47 degC WARMER than IFS on the night minimum,
     and IFS already has a measured warm bias against ERA5-Land. So a quieter, warmer GFS is
     the expected outcome and must barely move confidence, while a colder GFS is real
     evidence. Treating both directions alike would quietly talk the board out of frost
     warnings - which is the one failure mode that kills people.
"""

import json
import time
from datetime import date, timedelta
from unittest import mock

from django.test import SimpleTestCase

from . import board_models as bm
from . import decision_board as db
from . import district_reports as dr


class TheSecondModelIsComparable(SimpleTestCase):
    """Point 1: same bands, same rule, same district machinery."""

    def test_every_pair_names_a_real_report_on_both_sides(self):
        for hazard, (gkey, _short, _what) in bm.PAIRS.items():
            self.assertIn(gkey, dr.GFS, f"{hazard} cross-checks {gkey}, which is not a GFS report")
            self.assertIn(gkey, dr.GFS_PAIR, f"{gkey} does not say which ECMWF report it answers")
            self.assertIn(dr.GFS_PAIR[gkey], dr.ECMWF,
                          f"{gkey} claims to be a second opinion on a report that does not exist")

    def test_both_models_are_graded_on_the_very_same_spec_object(self):
        """Not an equal copy - the same object, so the two can never drift apart."""
        for gkey, ekey in dr.GFS_PAIR.items():
            self.assertIs(dr.GFS[gkey], dr.ECMWF[ekey],
                          f"{gkey} and {ekey} must share one band spec, or the chart lies")

    def test_every_cross_checked_hazard_is_one_the_board_can_raise(self):
        for hazard in bm.PAIRS:
            self.assertIn(hazard, db.HAZARDS)

    def test_the_lanes_that_had_no_second_opinion_now_have_one(self):
        for hazard in ("cold", "heat", "wind"):
            self.assertIn(hazard, bm.PAIRS, f"{hazard} was the point of this module")

    def test_gfs_is_registered_so_report_can_build_it(self):
        for key in dr.GFS:
            self.assertIn(key, dr.LAYERS, f"{key} has no builder; report() would raise KeyError")
            self.assertIs(dr.LAYERS[key], dr.build_gfs)


class ItNeverSetsALevel(SimpleTestCase):
    """Point 2: confidence only. A second model is not a measurement."""

    def test_the_lane_does_not_append_entries(self):
        entries = []
        status = []
        bm.second_opinion(entries, status, date(2026, 12, 10), lambda e, t: None,
                          docs={k: None for k in bm.ALL_KEYS})
        self.assertEqual(entries, [], "the second opinion must not raise a hazard of its own")

    def test_confidence_can_never_leave_its_bounds(self):
        # The terms became ADDITIVE offsets when a second and third model joined, so that
        # three models agreeing counts for more than one instead of compounding. They are
        # now on the same scale the rain consensus has always used: +0.08 each, not x1.08.
        self.assertGreater(bm.CONF_MIN, 0.0)
        self.assertLessEqual(bm.CONF_MAX, 1.0)
        for f in (bm.UP_SAME, bm.UP_WITHIN1, bm.UP_COLDER):
            self.assertGreater(f, 0.0)
            self.assertLess(f, 1.0)
        for f in (bm.DOWN_QUIET, bm.DOWN_QUIET_WARM):
            self.assertLess(f, 0.0)

    def test_the_nudge_is_small(self):
        """A cross-check that can halve or double confidence is setting the level in all but name."""
        for f in (bm.UP_SAME, bm.UP_WITHIN1, bm.UP_COLDER, bm.DOWN_QUIET, bm.DOWN_QUIET_WARM):
            self.assertLess(abs(f), 0.2, f"term {f} moves confidence too far for a cross-check")

    def test_a_missing_second_model_changes_nothing(self):
        e = {"h": "cold", "lvl": 3, "day": 0, "src": "ECMWF IFS", "conf": 0.8}
        entries = [(0, e)]
        status = []
        bm.second_opinion(entries, status, date(2026, 12, 10), lambda x, t: None,
                          docs={k: None for k in bm.ALL_KEYS})
        self.assertEqual(e["conf"], 0.8, "no second model must mean no change, not a penalty")
        self.assertTrue(status, "a missing second model must still be reported as a source row")


class AgreementIsConditional(SimpleTestCase):
    """Point 3: the base rate travels with every rate, or the rate is a lie."""

    def test_every_row_carries_its_base_rate(self):
        for row in bm.report()["rows"]:
            self.assertIn("base", row, f"{row['h']} quotes an agreement rate with no base rate")
            self.assertGreater(row["base"], 0.0)

    def test_every_row_carries_both_the_raw_and_the_conditional_figure(self):
        for row in bm.report()["rows"]:
            self.assertIn("all", row)
            self.assertIn("cond", row)

    def test_the_conditional_figure_is_never_the_flattering_one(self):
        """If a row ever shows conditional >= unconditional, the conditioning has been lost."""
        for row in bm.report()["rows"]:
            self.assertLessEqual(row["cond"], row["all"],
                                 f"{row['h']}: conditional agreement cannot beat unconditional")

    def test_the_wind_finding_is_still_on_the_page(self):
        """The single most important number here: a gale is one model's opinion."""
        wind = next(r for r in bm.report()["rows"] if r["h"] == "wind")
        self.assertLess(wind["cond"], 20.0,
                        "if wind agreement has risen above 20% the figure must be re-measured, "
                        "not quietly left at the old value")
        self.assertLess(wind["r"], 0.7, "two models correlating well on gusts would be news")

    def test_the_note_warns_against_the_unconditional_column(self):
        note = bm.report()["note"].lower()
        self.assertIn("conditional", note)
        self.assertIn("99.97", note, "the rain lesson is what makes this warning credible")

    def test_the_table_is_cited(self):
        cites = bm.report()["cites"]
        self.assertGreaterEqual(len(cites), 3)
        for c in cites:
            self.assertRegex(c, r"\(\d{4}\)|WMO-No", f"citation without a year or a number: {c}")
        joined = " ".join(cites).lower()
        for who in ("hagedorn", "tigge", "wmo"):
            self.assertIn(who, joined)

    def test_how_it_was_measured_is_stated(self):
        how = bm.MEASURED_HOW.lower()
        self.assertIn("district-days", how)
        self.assertIn("conditioned", how)
        self.assertRegex(bm.MEASURED_ON, r"^\d{4}-\d{2}-\d{2}$")


class ColdStaysAsymmetric(SimpleTestCase):
    """Point 4: the failure mode that matters is under-calling frost."""

    def test_a_quiet_gfs_is_forgiven_for_cold_and_not_for_the_others(self):
        self.assertGreater(bm.DOWN_QUIET_WARM, bm.DOWN_QUIET,
                           "GFS is the warmer model, so a quiet GFS says less about frost than "
                           "about heat or wind")
        # And the forgiveness is earned by the measurement, not by the hazard's name: PMD WRF
        # runs +0.35 degC on frost, so it gets the full penalty for going quiet.
        self.assertEqual(bm._verdict("cold", "GFS", 0, 3)[0], bm.DOWN_QUIET_WARM)
        self.assertEqual(bm._verdict("cold", "PMD WRF", 0, 3)[0], bm.DOWN_QUIET)
        self.assertEqual(bm._verdict("heat", "GFS", 0, 3)[0], bm.DOWN_QUIET)

    def test_a_colder_gfs_counts_for_more_than_a_matching_one(self):
        self.assertGreater(bm.UP_COLDER, bm.UP_SAME,
                           "a GFS colder than ECMWF is arguing against its own measured warm bias")

    def test_the_measured_warm_bias_is_recorded(self):
        self.assertGreater(bm.AGREE["cold"]["bias"], 0.0,
                           "the cold asymmetry only makes sense while GFS is the warmer model; "
                           "if this ever goes negative the rule must be re-derived")

    def test_the_cold_row_says_which_way_the_error_points(self):
        self.assertIn("under-call", bm.AGREE["cold"]["says"].lower())


class TheMeteogramIsHonestAboutWhatItIs(SimpleTestCase):
    """Tier 2: six centres at a point, which is not what the board grades."""

    def test_the_board_model_is_the_first_centre(self):
        self.assertEqual(bm.CENTRES[0][1], "ECMWF",
                         "the reference line must be the model the board's own levels come from")

    def test_several_independent_centres(self):
        self.assertGreaterEqual(len(bm.CENTRES), 4)
        self.assertEqual(len({c[1] for c in bm.CENTRES}), len(bm.CENTRES), "duplicate centre name")

    def test_a_centre_missing_a_variable_is_declared_not_assumed(self):
        """Measured: JMA returned no gusts and no CAPE. Reading that as zero would be a lie."""
        self.assertIn("wind", bm.NO_VARIABLE["jma_seamless"])
        self.assertIn("cape", bm.NO_VARIABLE["jma_seamless"])

    def test_every_variable_has_a_measured_sampling_floor_or_is_marked_uncomparable(self):
        for name, _field, _h, which in bm.METEO_VARS:
            if which is None:
                continue
            self.assertIn(name, bm.SAMPLING_FLOOR,
                          f"{name} is read on a band spec but has no measured sampling floor, so "
                          f"nothing can say whether a difference between centres is real")

    def test_cape_carries_its_definition_caveat(self):
        """Measured: the two medians were 56 and 10 J/kg, too far apart to be sampling alone."""
        self.assertIn("cape", bm.SAMPLING_FLOOR)
        caveat = bm.CAPE_CAVEAT.lower()
        self.assertIn("most-unstable", caveat)
        self.assertIn("same cape", caveat)

    def test_the_caveats_are_actually_attached_to_their_panels(self):
        """Content tests passed while the caveat was wired to nothing - a note nobody reads."""
        with open(bm.__file__, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('CAPE_CAVEAT if vname == "cape"', text,
                      "the CAPE caveat is defined but never attached to the CAPE panel")
        self.assertIn('SNOW_NOTE if vname == "snow"', text,
                      "the snow unit assumption is defined but never attached to the snow panel")

    def test_the_floor_is_wide_enough_to_matter_for_cold_and_wind(self):
        """The two findings that constrain how the meteogram may be read."""
        self.assertGreaterEqual(bm.SAMPLING_FLOOR["tmin"], 2.0)
        self.assertGreaterEqual(bm.SAMPLING_FLOOR["wind"], 5.0)

    def test_the_past_is_not_called_an_observation(self):
        note = bm.PAST_NOTE.lower()
        self.assertIn("analysis", note)
        self.assertIn("not a gauge", note)

    def test_the_point_sampling_is_declared(self):
        note = bm.POINT_NOTE.lower()
        self.assertIn("centroid", note)
        self.assertIn("area", note)

    def test_the_snow_unit_assumption_is_stated_with_its_measurement(self):
        self.assertIn("centimetres", bm.SNOW_NOTE)
        self.assertIn("0.26", bm.SNOW_NOTE, "the assumption must carry the number that supports it")

    def test_total_precipitation_is_not_called_rain(self):
        """It includes melted snow, while the board's rain lane takes the snow out."""
        self.assertIn("total precipitation", bm.METEO_LABEL["rain"].lower())

    def test_the_cache_is_bounded(self):
        self.assertLess(bm.METEO_MAX_CACHE, 163,
                        "an unbounded cache would hold every district's meteogram for ever")

    def test_one_district_at_a_time(self):
        self.assertEqual(bm.METEO_PAST_DAYS + bm.METEO_FCST_DAYS, 15)
        self.assertGreater(bm.METEO_CACHE_S, 3000, "these centres publish four runs a day at most")


class TheBoardWiresItIn(SimpleTestCase):
    def test_the_lane_runs_in_the_build(self):
        with open(db.__file__, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn("_second_model", text)
        calls = [l for l in text.splitlines()
                 if "_second_model" in l and "for part in" in l]
        self.assertTrue(calls, "the second-model lane is defined but never run")

    def test_it_has_a_loader_task(self):
        self.assertIn("second_model", [t[0] for t in db.TASKS])

    def test_rain_and_snow_get_no_second_curve(self):
        """GFS has no snowfall band, and its precipitation includes the snow the rain lane removed."""
        self.assertNotIn("snow", db._SECOND_OF)
        self.assertNotIn("rain", db._SECOND_OF)

    def test_every_second_curve_maps_to_a_quantity_board_models_serves(self):
        for name, key in db._SECOND_KEY.items():
            self.assertIn(name, db._SECOND_OF, f"{name} has a key but no legend")
            self.assertTrue(key in bm.PAIRS or key in bm.ALSO,
                            f"{name} asks board_models for {key!r}, which it does not serve")

    def test_the_agreement_table_reaches_the_board(self):
        rep = db._model_agreement()
        self.assertTrue(rep and rep.get("rows"), "the Accuracy tab would have no model table")


class RunningOutOfFreeAllowanceIsNotAnError(SimpleTestCase):
    """Open-Meteo's free allowance is 10,000 units a day and one meteogram is about 70, so a busy
    day reaches it. That is a known condition, not a fault, and it must not reach the browser as a
    bare HTTP 503 with a Python exception in the body."""

    def setUp(self):
        bm._METEO.clear()
        self.addCleanup(bm._METEO.clear)
        # The quota gate is a PROCESS-WIDE fact (every Open-Meteo caller in NCOP shares one
        # allowance), so a test that provokes a 429 would otherwise leak into the next one.
        from .views import _om_quota_clear
        _om_quota_clear()
        self.addCleanup(_om_quota_clear)

    def _r(self, status, body=None, headers=None):
        class R:
            status_code = status
            text = ""

            def __init__(self):
                self.headers = headers or {}

            def json(self):
                return body or {}

            def raise_for_status(self):
                if status >= 400:
                    raise AssertionError("raise_for_status must not be reached for 429")
        return R()

    def test_a_429_raises_its_own_type_and_says_when_it_clears(self):
        ses = mock.Mock()
        ses.get.return_value = self._r(429)
        with self.assertRaises(bm.MeteoQuotaExceeded) as cm:
            bm.meteogram(34.0, 73.0, name="Mansehra", session=ses)
        self.assertGreater(cm.exception.retry_after, 0)
        self.assertLessEqual(cm.exception.retry_after, 86400)

    def test_an_explicit_retry_after_header_is_honoured(self):
        ses = mock.Mock()
        ses.get.return_value = self._r(429, headers={"Retry-After": "120"})
        with self.assertRaises(bm.MeteoQuotaExceeded) as cm:
            bm.meteogram(34.0, 73.0, session=ses)
        self.assertEqual(cm.exception.retry_after, 120)

    def test_an_expired_reading_is_served_rather_than_nothing(self):
        """A meteogram from this morning is still a true record of what the centres published."""
        key = (34.0, 73.0)
        bm._METEO[key] = (time.time() - bm.METEO_CACHE_S - 7200, {"days": ["2026-12-14"], "vars": []})
        ses = mock.Mock()
        ses.get.return_value = self._r(429)
        doc = bm.meteogram(34.0, 73.0, session=ses)
        self.assertEqual(doc["days"], ["2026-12-14"])
        self.assertGreaterEqual(doc["stale_seconds"], bm.METEO_CACHE_S)
        self.assertIn("out of free allowance", doc["stale_note"])
        # The cached doc itself must not be rewritten: the next fresh build replaces it cleanly.
        self.assertNotIn("stale_note", bm._METEO[key][1])

    def test_a_fresh_reading_is_never_labelled_stale(self):
        bm._METEO[(34.0, 73.0)] = (time.time(), {"days": ["2026-12-14"], "vars": []})
        ses = mock.Mock()
        ses.get.side_effect = AssertionError("a warm cache must not be re-fetched")
        self.assertNotIn("stale_note", bm.meteogram(34.0, 73.0, session=ses))

    def test_the_view_answers_with_a_plain_reason_and_a_retry_time(self):
        from django.test.client import RequestFactory
        with mock.patch.object(bm, "meteogram", side_effect=bm.MeteoQuotaExceeded(retry_after=3600)):
            r = db.DecisionBoardMeteogramView.as_view()(
                RequestFactory().get("/x", {"district": "Mansehra"}))
        self.assertEqual(r.status_code, 503)
        body = json.loads(r.content)
        self.assertEqual(body["state"], "quota")
        self.assertEqual(r["Retry-After"], "3600")
        self.assertEqual(r["Cache-Control"], "no-store")
        self.assertIn("00:00 UTC", body["detail"])
        self.assertNotIn("Error", body["detail"], "no exception type in anything a user reads")
        self.assertNotIn("HTTP", body["detail"])
