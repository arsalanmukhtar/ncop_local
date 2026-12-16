# project/ncop_internal/tests_board_more_models.py
# ---------------------------------------------------------------------------
# PMD WRF and NOAA GEFS on the Decision Board's temperature lanes, the richer
# meteogram, and the NASA POWER normal.
#
# These tests exist because every one of them corresponds to a mistake that was
# either made and measured on 11 Dec 2026, or was one step away from being made:
# reading a rain-clamped GeoTIFF for sub-zero temperatures, reporting a WRF day
# from only its morning hours, letting a ten-day-old run move a confidence
# figure, giving a model with no measured warm bias the lenience that only a
# warm model has earned, multiplying three model factors instead of adding them,
# and drawing a MERRA-2 grid normal over a mountain district it is 18 degC wrong
# about.
# ---------------------------------------------------------------------------

import os
from datetime import date, timedelta
from unittest import mock

import numpy as np
from django.test import SimpleTestCase

from . import board_models as bmo
from . import board_temp_models as btm
from . import district_reports as dr


def _src(mod):
    with open(mod.__file__, encoding="utf-8") as f:
        return f.read()


class TemperaturesAreNotRainfall(SimpleTestCase):
    """model_consensus._read_tif erases everything below zero, because rain totals are never
    negative. Using it for 2 m temperature would have deleted every frost in the country."""

    def test_this_module_has_its_own_reader(self):
        self.assertTrue(hasattr(btm, "read_temp_tif"))
        self.assertIn("def read_temp_tif", _src(btm))

    def test_it_does_not_borrow_the_rain_reader(self):
        text = _src(btm)
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            self.assertNotIn("mc._read_tif", stripped,
                             "the rain reader clamps negatives to NaN - it must not read temperatures")

    def test_it_really_reads_a_sub_zero_grid_back(self):
        """Behavioural, not a reading of the source: a -27 degC Skardu night must survive."""
        import tempfile
        try:
            from osgeo import gdal
        except ImportError:                             # pragma: no cover - GDAL is installed here
            self.skipTest("GDAL is not available")
        vals = np.array([[-27.5, -4.0], [0.0, 18.25]], np.float32)
        path = os.path.join(tempfile.mkdtemp(), "t.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, 2, 2, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((0.0, 1.0, 0.0, 0.0, 0.0, -1.0))
        # WriteRaster, not WriteArray: GDAL here is built against NumPy 1.x and its numpy
        # bridge raises on import, which is the same reason the readers use ReadRaster.
        ds.GetRasterBand(1).WriteRaster(0, 0, 2, 2, vals.tobytes(), buf_type=gdal.GDT_Float32)
        ds = None
        got, _gt = btm.read_temp_tif(path)
        self.assertAlmostEqual(float(got[0][0]), -27.5, places=2,
                               msg="a rain-style clamp at zero would have erased this")
        self.assertAlmostEqual(float(got[0][1]), -4.0, places=2)
        self.assertAlmostEqual(float(got[1][1]), 18.25, places=2)
        self.assertEqual(int(np.isnan(got).sum()), 0)

    def test_a_fill_value_is_still_thrown_away(self):
        import tempfile
        try:
            from osgeo import gdal
        except ImportError:                             # pragma: no cover
            self.skipTest("GDAL is not available")
        vals = np.array([[-9999.0, -5.0]], np.float32)
        path = os.path.join(tempfile.mkdtemp(), "f.tif")
        ds = gdal.GetDriverByName("GTiff").Create(path, 2, 1, 1, gdal.GDT_Float32)
        ds.SetGeoTransform((0.0, 1.0, 0.0, 0.0, 0.0, -1.0))
        ds.GetRasterBand(1).WriteRaster(0, 0, 2, 1, vals.tobytes(), buf_type=gdal.GDT_Float32)
        ds = None
        got, _gt = btm.read_temp_tif(path)
        self.assertTrue(np.isnan(got[0][0]))
        self.assertAlmostEqual(float(got[0][1]), -5.0, places=2)

    def test_its_plausible_range_keeps_sub_zero_values(self):
        lo, hi = btm.WRF_PLAUSIBLE
        self.assertLess(lo, -30.0, "Pakistan's north reaches below -30 degC")
        self.assertGreater(hi, 50.0, "Sindh reaches above 50 degC")
        self.assertLess(lo, 0.0)


class AWrfDayNeedsItsWholeDay(SimpleTestCase):
    """Measured 11 Dec 2026: a minimum taken from 00-06 UTC alone ran +2.35 degC warm on one
    day and +0.90 on the next, and up to +6.1 degC warm in a single district."""

    def test_a_partly_covered_day_is_dropped(self):
        self.assertGreaterEqual(btm.WRF_MIN_HOURS, 20)

    def test_the_measurement_is_written_down(self):
        text = _src(btm)
        self.assertIn("2.35", text)
        self.assertIn("6.1", text)

    def test_the_dawn_only_shortcut_is_gone(self):
        self.assertFalse(hasattr(btm, "WRF_DAWN_HOURS"),
                         "the dawn-hours shortcut was measured warm and removed")


class OnlyAFreshRunMaySpeak(SimpleTestCase):
    """GEFS's cached run was 10 days old on 11 Dec 2026. A stale forecast may be reported;
    it may not move a confidence figure or draw a line on a chart."""

    def test_values_refuses_a_stale_grid(self):
        grid = {"state": "stale", "doc": {"cold": {"2026-12-11": [1.0, 2.0]}}}
        self.assertIsNone(btm.values(grid, "cold", "2026-12-11"))

    def test_values_accepts_a_fresh_one(self):
        grid = {"state": "ok", "doc": {"cold": {"2026-12-11": [1.0, 2.0]}}}
        self.assertEqual(btm.values(grid, "cold", "2026-12-11"), [1.0, 2.0])

    def test_a_stale_model_is_still_reported(self):
        rows = bmo.extra_status_rows({"NOAA GEFS": {"state": "stale", "doc": {"stale_days": 10}},
                                      "PMD WRF": {"state": "ok", "doc": {"cold": {}, "temp": {}}}})
        gefs = next(r for r in rows if "GEFS" in r["label"])
        self.assertEqual(gefs["state"], "stale")
        self.assertIn("10 days old", gefs["detail"])
        self.assertIn("not used", gefs["detail"])

    def test_a_stale_extra_model_never_reaches_the_columns(self):
        # The ECMWF side must be AVAILABLE, or this passes because nothing was available and
        # says nothing about the staleness check. (Measured escape, 11 Dec 2026.)
        ec = (200, {"spec": dr.MINTEMP, "frames": [{"date": "2026-12-11"}],
                    "records": [{"mean": [2.0]}]})
        with mock.patch.object(bmo.dr, "report", return_value=ec):
            stale = bmo._extra_columns(
                {"NOAA GEFS": {"state": "stale", "doc": {"cold": {"2026-12-11": [1.0]}}}}, {"cold"})
            fresh = bmo._extra_columns(
                {"NOAA GEFS": {"state": "ok", "doc": {"cold": {"2026-12-11": [1.0]}}}}, {"cold"})
        self.assertEqual(stale, {}, "a stale run must not reach the charts or the confidence")
        self.assertEqual([n for n, *_ in fresh["cold"]], ["NOAA GEFS"],
                         "a fresh run must reach them, or the test above proves nothing")


class TheColdLenienceIsEarnedPerModel(SimpleTestCase):
    """GFS runs +2.47 degC and GEFS +2.85 degC warm on the lowest temperature, so their
    silence about a frost has an innocent explanation. PMD WRF runs +0.35 degC - it has no
    such excuse, and must not be given one."""

    def test_the_warm_models_are_warm_and_wrf_is_not(self):
        self.assertGreater(bmo.AGREE["cold"]["bias"], bmo.WARM_ON_FROST_DEGC)
        self.assertGreater(bmo.EXTRA_AGREE[("cold", "NOAA GEFS")]["bias"], bmo.WARM_ON_FROST_DEGC)
        self.assertLess(bmo.EXTRA_AGREE[("cold", "PMD WRF")]["bias"], bmo.WARM_ON_FROST_DEGC)

    def test_a_warm_model_going_quiet_costs_little(self):
        d, why = bmo._verdict("cold", "GFS", 0, 3)
        self.assertEqual(d, bmo.DOWN_QUIET_WARM)
        self.assertIn("measured habit", why)

    def test_wrf_going_quiet_costs_the_full_amount(self):
        d, why = bmo._verdict("cold", "PMD WRF", 0, 3)
        self.assertEqual(d, bmo.DOWN_QUIET)
        self.assertIn("sees nothing", why)

    def test_the_quiet_discount_is_smaller_than_the_full_penalty(self):
        self.assertGreater(bmo.DOWN_QUIET_WARM, bmo.DOWN_QUIET)
        self.assertLess(bmo.DOWN_QUIET, 0.0)
        self.assertLess(bmo.DOWN_QUIET_WARM, 0.0)

    def test_a_warm_model_colder_than_ecmwf_counts_for_more_than_a_match(self):
        d, why = bmo._verdict("cold", "GFS", 3, 1)
        self.assertEqual(d, bmo.UP_COLDER)
        self.assertGreater(bmo.UP_COLDER, bmo.UP_SAME)
        self.assertIn("own measured warm bias", why)

    def test_wrf_colder_than_ecmwf_is_judged_on_the_plain_rules(self):
        d, _why = bmo._verdict("cold", "PMD WRF", 3, 1)
        self.assertNotEqual(d, bmo.UP_COLDER)

    def test_heat_and_wind_have_no_cold_asymmetry(self):
        for hazard in ("heat", "wind"):
            d, _ = bmo._verdict(hazard, "GFS", 3, 1)
            self.assertNotEqual(d, bmo.UP_COLDER)


class ModelsAddUpRatherThanCompound(SimpleTestCase):
    """Three models agreeing must count for more than one, and must do it on the same scale
    the rain consensus already uses: +0.08 each, not 1.08 multiplied three times."""

    def test_the_terms_are_additive_offsets_not_factors(self):
        for name in ("UP_SAME", "UP_WITHIN1", "UP_COLDER"):
            self.assertLess(getattr(bmo, name), 1.0, f"{name} should be an offset, not a factor")
            self.assertGreater(getattr(bmo, name), 0.0)

    def test_it_matches_the_rain_consensus_scale(self):
        self.assertAlmostEqual(bmo.UP_SAME, 0.08)
        self.assertAlmostEqual(bmo.DOWN_QUIET, -0.12)

    def test_two_agreeing_models_move_confidence_further_than_one(self):
        self.assertGreater(2 * bmo.UP_SAME, bmo.UP_SAME)

    def test_the_sum_is_applied_once_and_clamped(self):
        text = _src(bmo)
        self.assertIn("(1.0 + delta)", text)
        self.assertIn("CONF_MAX", text)
        self.assertIn("CONF_MIN", text)

    def test_confidence_really_cannot_pass_the_clamp(self):
        """Behavioural, not a reading of the source: CONF_MAX appears elsewhere in the module,
        so asserting on the text let an unclamped build through. (Measured escape, 11 Dec 2026.)"""
        docs = {k: None for k in bmo.ALL_KEYS}
        docs["gfs_min_temp"] = {"spec": dr.MINTEMP, "frames": [{"date": "2026-12-11"}],
                                "records": [{"level": [3], "mean": [-6.0]}]}
        extra = {"PMD WRF": {"state": "ok", "doc": {"cold": {"2026-12-11": [-6.0]}}}}
        ec = (200, {"spec": dr.MINTEMP, "frames": [{"date": "2026-12-11"}],
                    "records": [{"mean": [-6.0]}]})
        e = {"h": "cold", "lvl": 3, "day": 0, "src": "ECMWF IFS", "conf": 0.95}
        with mock.patch.object(bmo.dr, "report", return_value=ec):
            bmo.second_opinion([(0, e)], [], date(2026, 12, 11), lambda _e, _t: None,
                               docs=docs, extra=extra)
        self.assertLessEqual(e["conf"], bmo.CONF_MAX)
        self.assertGreater(e["conf"], 0.9, "two agreeing models should still have pushed it up")

    def test_confidence_really_cannot_fall_below_the_floor(self):
        docs = {k: None for k in bmo.ALL_KEYS}
        docs["gfs_min_temp"] = {"spec": dr.MINTEMP, "frames": [{"date": "2026-12-11"}],
                                "records": [{"level": [0], "mean": [25.0]}]}
        extra = {"PMD WRF": {"state": "ok", "doc": {"cold": {"2026-12-11": [25.0]}}}}
        ec = (200, {"spec": dr.MINTEMP, "frames": [{"date": "2026-12-11"}],
                    "records": [{"mean": [-6.0]}]})
        e = {"h": "cold", "lvl": 3, "day": 0, "src": "ECMWF IFS", "conf": 0.31}
        with mock.patch.object(bmo.dr, "report", return_value=ec):
            bmo.second_opinion([(0, e)], [], date(2026, 12, 11), lambda _e, _t: None,
                               docs=docs, extra=extra)
        self.assertGreaterEqual(e["conf"], bmo.CONF_MIN)

    def test_two_agreeing_models_really_move_it_further_than_one(self):
        def run(extra):
            docs = {k: None for k in bmo.ALL_KEYS}
            docs["gfs_min_temp"] = {"spec": dr.MINTEMP, "frames": [{"date": "2026-12-11"}],
                                    "records": [{"level": [3], "mean": [-6.0]}]}
            ec = (200, {"spec": dr.MINTEMP, "frames": [{"date": "2026-12-11"}],
                        "records": [{"mean": [-6.0]}]})
            e = {"h": "cold", "lvl": 3, "day": 0, "src": "ECMWF IFS", "conf": 0.6}
            with mock.patch.object(bmo.dr, "report", return_value=ec):
                bmo.second_opinion([(0, e)], [], date(2026, 12, 11), lambda _e, _t: None,
                                   docs=docs, extra=extra)
            return e["conf"]
        one = run({})
        two = run({"PMD WRF": {"state": "ok", "doc": {"cold": {"2026-12-11": [-6.0]}}}})
        self.assertGreater(two, one, "a second agreeing model must count for something")

    def test_the_clamp_is_below_certainty(self):
        self.assertLess(bmo.CONF_MAX, 1.0)
        self.assertGreater(bmo.CONF_MIN, 0.0)


class TheExtraModelsAreComparedLikeForLike(SimpleTestCase):
    """WRF and GEFS publish a district MEAN, not a grid the 10%-of-area rule can be re-run
    over. Banding their mean against the chip's area level would compare two different rules
    and call the difference a disagreement."""

    def test_both_sides_are_banded_the_same_way(self):
        text = _src(bmo)
        self.assertIn("Band BOTH means", text)
        self.assertIn("_level_of(mv[i], spec), _level_of(ev[i], spec)", text)

    def test_the_caveat_is_published(self):
        self.assertIn("district MEAN", bmo.MEASURED_HOW_EXTRA)
        self.assertIn("not directly comparable", bmo.MEASURED_HOW_EXTRA)
        self.assertIn(bmo.MEASURED_HOW_EXTRA, bmo.report()["how_extra"])

    def test_cold_bounds_are_negated_before_banding(self):
        # dr.MINTEMP bounds are held negated: +4 degC or below is a cold night.
        self.assertTrue(dr.MINTEMP.get("cold"))
        self.assertEqual(bmo._level_of(10.0, dr.MINTEMP), 0, "+10 degC is not a frost")
        self.assertGreater(bmo._level_of(-20.0, dr.MINTEMP), 2, "-20 degC is severe")

    def test_a_mild_night_never_bands_as_frost(self):
        for t in (5.0, 8.0, 15.0, 25.0):
            self.assertEqual(bmo._level_of(t, dr.MINTEMP), 0)

    def test_the_extra_models_read_the_board_s_own_specs(self):
        self.assertIs(btm.SPEC_OF["cold"], dr.MINTEMP)
        self.assertIs(btm.SPEC_OF["temp"], dr.TEMP2M)


class TheyNeverSetALevel(SimpleTestCase):
    def test_the_lane_does_not_write_a_level_or_add_an_entry(self):
        text = _src(bmo)
        start = text.index("def second_opinion(")
        end = text.index("def _warm_on_frost(")
        body = text[start:end]
        self.assertNotIn('e["lvl"] =', body)
        self.assertNotIn("entries.append", body)
        self.assertNotIn('e["h"] =', body)

    def test_the_temperature_module_says_so_out_loud(self):
        self.assertIn("never sets a level", _src(btm))

    def test_the_envelope_carries_values_only(self):
        cols = {"cold": [("PMD WRF", dr.MINTEMP, {}, {"2026-12-11": [-3.0]})]}
        got = bmo.envelope("cold", 0, ["2026-12-11", "2026-12-12"], docs={}, extra_cols=cols)
        self.assertEqual(got, [{"m": "PMD WRF", "v": [-3.0, None]}])
        self.assertNotIn("l", got[0], "a level array would repeat what the note already says")


class TheEnvelopeHoldsEveryModel(SimpleTestCase):
    def test_a_chart_can_carry_more_than_one_second_model(self):
        docs = {"gfs_min_temp": {"spec": dr.MINTEMP,
                                 "frames": [{"date": "2026-12-11"}],
                                 "records": [{"level": [1], "mean": [2.0]}]}}
        cols = {"cold": [("PMD WRF", dr.MINTEMP, {}, {"2026-12-11": [-1.0]})]}
        got = bmo.envelope("cold", 0, ["2026-12-11"], docs=docs, extra_cols=cols)
        self.assertEqual([g["m"] for g in got], ["GFS", "PMD WRF"])

    def test_a_model_with_nothing_to_say_is_left_out(self):
        cols = {"cold": [("PMD WRF", dr.MINTEMP, {}, {"2026-12-09": [-1.0]})]}
        self.assertIsNone(bmo.envelope("cold", 0, ["2026-12-11"], docs={}, extra_cols=cols))

    def test_the_frontend_draws_a_list(self):
        here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        js = os.path.join(here, "frontend", "src", "modules", "decision-board.js")
        with open(js, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("Array.isArray(s?.o)", text)
        self.assertIn("MODEL_DASH", text)
        self.assertIn("others.forEach", text)
        self.assertIn("db-chart2nd", text)


class TheAgreementTableIsHonest(SimpleTestCase):
    def test_every_row_names_its_model(self):
        for r in bmo.report()["rows"]:
            self.assertIn("m", r)
            self.assertTrue(r["m"])

    def test_every_row_carries_its_base_rate(self):
        for r in bmo.report()["rows"]:
            self.assertIn("base", r)
            self.assertGreater(r["base"], 0.0)

    def test_the_conditional_figure_is_not_the_raw_one(self):
        for r in bmo.report()["rows"]:
            self.assertLessEqual(r["cond"], r["all"],
                                 "conditioning on something happening cannot raise agreement here")

    def test_the_base_rate_warning_survives(self):
        self.assertIn("99.97", bmo.report()["note"])

    def test_the_wind_finding_is_not_talked_up(self):
        self.assertLess(bmo.AGREE["wind"]["cond"], 20.0)
        self.assertIn("one model's opinion", bmo.AGREE["wind"]["says"])

    def test_wrf_s_unbiased_cold_is_stated_with_the_others_for_contrast(self):
        says = bmo.EXTRA_AGREE[("cold", "PMD WRF")]["says"]
        self.assertIn("+2.47", says)
        self.assertIn("2.85", says)

    def test_the_ten_day_old_gefs_run_is_admitted(self):
        for key in (("cold", "NOAA GEFS"), ("temp", "NOAA GEFS")):
            says = bmo.EXTRA_AGREE[key]["says"]
            self.assertTrue("10 days old" in says or "10-day-old" in says,
                            f"{key} must admit the age of the run it was measured against: {says}")

    def test_the_remaining_gaps_are_published(self):
        gaps = " ".join(bmo.report()["gaps"])
        # Superseded 11 Dec 2026: snow gained a second model for its FORM and for WHETHER IT
        # SNOWS AT ALL (board_snow_models). What is still missing is the AMOUNT, and that is
        # now a measured refusal rather than an absence - see tests_board_snow_models.
        self.assertIn("snow AMOUNT has no second model", gaps)
        self.assertIn("0.164", gaps, "the refusal has to carry the numbers behind it")
        self.assertIn("CAPE", gaps)
        self.assertIn("TMIN2M", gaps)
        self.assertIn("two days", gaps)


class TheRejectedLayersStayRejected(SimpleTestCase):
    """GDFS TMIN2M / TMAX2M / RHU were measured on 11 Dec 2026 and rejected: 13, 17 and 11
    frames over nine days at irregular hours, with nothing at all for 14 or 15 December."""

    def test_the_measurement_is_recorded_where_it_would_be_undone(self):
        text = _src(btm)
        self.assertIn("NOT INTEGRATED", text)
        self.assertIn("TMIN2M", text)
        self.assertIn("14 or 15 Dec", text)

    def test_no_gdfs_extreme_is_wired_in(self):
        for elem in ("ext_low_temp", "ext_high_temp", "rel_humidity"):
            self.assertNotEqual(btm.WRF_ELEMENT, elem)
        self.assertEqual(btm.WRF_ELEMENT, "temp2m")

    def test_the_element_it_does_use_is_the_pakistan_tuned_one(self):
        from . import views
        self.assertEqual(views._MON_PRED_ELEMENTS[btm.WRF_ELEMENT]["data_type"], "WRFPRS")


class ChanceOfSnowComesFromTheModelsOnThePage(SimpleTestCase):
    def test_it_is_the_share_of_centres_forecasting_snow(self):
        doc = {"days": ["d1", "d2"], "first_forecast": 0,
               "series": {"snow": {"A": [1.0, 0.0], "B": [0.0, 0.0], "C": [2.0, 0.0],
                                   "D": [0.0, 0.0]},
                          "tmin": {"A": [-5.0, 10.0]}, "tmax": {"A": [-1.0, 20.0]}}}
        got = bmo._snow_chance(doc)
        self.assertEqual(got["snow"], [50, 0])
        self.assertEqual(got["counts"][0], [2, 4])

    def test_the_share_is_of_the_centres_that_actually_reported_that_day(self):
        """A centre with no value for a day must not be counted as a centre saying no.
        (Measured escape, 11 Dec 2026: every centre reported, so the two denominators
        were the same and the test proved nothing.)"""
        doc = {"days": ["d1"], "first_forecast": 0,
               "series": {"snow": {"A": [2.0], "B": [None], "C": [None], "D": [None]},
                          "tmin": {}, "tmax": {}}}
        got = bmo._snow_chance(doc)
        self.assertEqual(got["snow"], [100], "one of one reporting centre expects snow")
        self.assertEqual(got["counts"][0], [1, 1])

    def test_a_trace_is_not_snow(self):
        self.assertGreater(bmo.SNOW_TRACE_CM, 0.0)

    def test_a_quiet_week_says_so_once(self):
        doc = {"days": ["d1"], "first_forecast": 0,
               "series": {"snow": {"A": [0.0], "B": [0.0]}, "tmin": {}, "tmax": {}}}
        self.assertTrue(bmo._snow_chance(doc)["quiet"])

    def test_the_temperature_cross_check_uses_the_published_threshold(self):
        self.assertAlmostEqual(bmo.RAIN_SNOW_C, 1.0)
        self.assertIn("Jennings", bmo.SNOW_CHANCE_NOTE)

    def test_the_cross_check_counts_the_centres_below_the_threshold(self):
        doc = {"days": ["d1"], "first_forecast": 0,
               "series": {"snow": {"A": [1.0]},
                          "tmin": {"A": [-5.0], "B": [5.0]},
                          "tmax": {"A": [-1.0], "B": [15.0]}}}
        self.assertEqual(bmo._snow_chance(doc)["cold"], [50])

    def test_it_asks_nothing_extra_of_the_service(self):
        text = _src(bmo)
        start = text.index("def _snow_chance(")
        end = text.index("def _detail(")
        self.assertNotIn("requests", text[start:end])
        self.assertNotIn("METEO_URL", text[start:end])


class TheDetailIsOneCentreAndSaysSo(SimpleTestCase):
    def test_it_is_asked_of_a_single_model(self):
        self.assertIsInstance(bmo.DETAIL_MODEL, str)
        self.assertNotIn(",", bmo.DETAIL_MODEL)

    def test_it_asks_the_model_the_board_s_own_levels_come_from(self):
        self.assertEqual(bmo.DETAIL_MODEL, bmo.CENTRES[0][0])

    def test_it_covers_what_was_asked_for(self):
        keys = {v[0] for v in bmo.DETAIL_VARS}
        for want in ("rh", "pop", "wind10", "dir", "cloud"):
            self.assertIn(want, keys)

    def test_every_detail_row_carries_its_unit(self):
        for _k, _field, label, unit, about in bmo.DETAIL_VARS:
            self.assertTrue(unit, f"{label} has no unit")
            self.assertTrue(about.endswith("."), f"{label} has no plain-words explanation")

    def test_the_rows_are_lined_up_by_date_not_by_position(self):
        text = _src(bmo)
        start = text.index("def _detail(")
        self.assertIn("Line the days up by date", text[start:start + 2600])

    def test_a_failed_detail_request_does_not_take_the_page_down(self):
        with mock.patch.object(bmo.requests, "get", side_effect=OSError("down")):
            self.assertIsNone(bmo._detail(31.5, 74.3, ["2026-12-11"]))


class TheNormalIsCheckedAgainstItsOwnDistrict(SimpleTestCase):
    """Measured 11 Dec 2026: POWER's grid is +0.4 to +2.0 degC at Karachi, Lahore, Multan and
    Quetta, but -16.6 at Gilgit, -18.3 at Chitral, -13.6 at Skardu and +8.1 at Murree."""

    def test_the_measurement_is_written_where_the_gate_is(self):
        text = _src(bmo)
        for n in ("16.6", "18.3", "13.6", "8.1", "Quetta", "Chitral"):
            self.assertIn(n, text)

    def test_the_gate_is_wider_than_weather_noise_and_tighter_than_the_artefact(self):
        self.assertGreater(bmo.NORMAL_MAX_OFFSET_C, 3.0)
        self.assertLess(bmo.NORMAL_MAX_OFFSET_C, 8.0)

    def test_height_alone_is_not_used_as_the_rule(self):
        text = _src(bmo)
        # The comment wraps, so match the phrase rather than the line.
        self.assertIn("height alone does not", text)
        self.assertIn("predict it", text)

    def test_a_bad_cell_is_dropped_with_its_reason(self):
        with mock.patch.object(bmo, "_power_offset", return_value=-17.5), \
             mock.patch.dict(bmo._POWER, {(31.5, 74.3): (9e18, {"T2M": {"DEC": 14.6}})}, clear=True):
            got = bmo.normals(31.5, 74.3, month=12, observed={})
        self.assertFalse(got["usable"])
        self.assertEqual(got["values"], {})
        self.assertIn("-17.5", got["note"])
        self.assertIn("worse than none", got["note"])

    def test_a_good_cell_is_kept(self):
        with mock.patch.object(bmo, "_power_offset", return_value=1.2), \
             mock.patch.dict(bmo._POWER, {(31.5, 74.3): (9e18, {"T2M": {"DEC": 14.6}})}, clear=True):
            got = bmo.normals(31.5, 74.3, month=12, observed={})
        self.assertTrue(got["usable"])
        self.assertEqual(got["values"]["t2m"]["v"], 14.6)

    def test_the_record_extremes_are_not_requested(self):
        asked = {v[1] for v in bmo.POWER_VARS}
        self.assertNotIn("T2M_MAX", asked)
        self.assertNotIn("T2M_MIN", asked)
        self.assertIn("29.63", _src(bmo), "the reason they are refused must stay written down")

    def test_wind_is_converted_from_metres_per_second(self):
        with mock.patch.object(bmo, "_power_offset", return_value=0.0), \
             mock.patch.dict(bmo._POWER, {(31.5, 74.3): (9e18, {"WS10M": {"DEC": 2.27}})},
                             clear=True):
            got = bmo.normals(31.5, 74.3, month=12, observed={})
        self.assertEqual(got["values"]["wind"]["unit"], "km/h")
        self.assertAlmostEqual(got["values"]["wind"]["v"], 8.2, places=1)

    def test_it_is_never_called_a_forecast(self):
        self.assertIn("not a forecast", bmo.POWER_NOTE)
        self.assertIn("MERRA-2", bmo.POWER_NOTE)

    def test_power_s_fill_value_is_not_drawn_as_a_normal(self):
        with mock.patch.object(bmo, "_power_offset", return_value=0.0), \
             mock.patch.dict(bmo._POWER, {(31.5, 74.3): (9e18, {"T2M": {"DEC": -999.0}})},
                             clear=True):
            self.assertIsNone(bmo.normals(31.5, 74.3, month=12, observed={}))

    def test_a_failed_normal_does_not_take_the_page_down(self):
        with mock.patch.object(bmo.requests, "get", side_effect=OSError("down")), \
             mock.patch.dict(bmo._POWER, {}, clear=True):
            self.assertIsNone(bmo.normals(31.5, 74.3, month=12, observed={}))

    def test_the_offset_pairs_each_day_with_its_own_day(self):
        """Behavioural: POWER returns YYYYMMDD keys and may skip a day. Pairing by POSITION
        instead of by date would compare Monday's grid with Tuesday's analysis."""
        payload = {"properties": {"parameter": {"T2M": {
            "20261204": 5.0, "20261205": -999.0, "20261206": 7.0, "20261207": 9.0,
            "20261208": 11.0}}}}

        class R:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return payload

        observed = {"2026-12-04": 1.0, "2026-12-06": 2.0, "2026-12-07": 3.0, "2026-12-08": 4.0}
        with mock.patch.object(bmo.requests, "get", return_value=R()), \
             mock.patch.dict(bmo._POFF, {}, clear=True):
            off = bmo._power_offset(31.5, 74.3, observed)
        # (5-1) + (7-2) + (9-3) + (11-4) = 22 over 4 days; the -999 day is dropped entirely.
        self.assertAlmostEqual(off, 5.5, places=3)

    def test_the_offset_ignores_a_power_day_the_page_has_no_analysis_for(self):
        payload = {"properties": {"parameter": {"T2M": {
            "20261204": 5.0, "20261205": 100.0, "20261206": 7.0, "20261207": 9.0,
            "20261208": 11.0}}}}

        class R:
            status_code = 200

            def raise_for_status(self):
                pass

            def json(self):
                return payload

        observed = {"2026-12-04": 1.0, "2026-12-06": 2.0, "2026-12-07": 3.0, "2026-12-08": 4.0}
        with mock.patch.object(bmo.requests, "get", return_value=R()), \
             mock.patch.dict(bmo._POFF, {}, clear=True):
            off = bmo._power_offset(31.5, 74.3, observed)
        self.assertAlmostEqual(off, 5.5, places=3,
                               msg="a POWER day with no analysis beside it must not be averaged in")

    def test_too_few_days_means_no_check_rather_than_a_guess(self):
        self.assertGreaterEqual(bmo.NORMAL_MIN_DAYS, 3)
        with mock.patch.object(bmo.requests, "get", side_effect=AssertionError("must not ask")):
            self.assertIsNone(bmo._power_offset(31.5, 74.3, {"2026-12-10": 15.0}))


class TheObservedWeekIsReadFromThePage(SimpleTestCase):
    def test_only_the_analysed_days_are_used(self):
        doc = {"days": ["d1", "d2", "d3"], "first_forecast": 2,
               "series": {"tmin": {"A": [0.0, 2.0, 4.0]}, "tmax": {"A": [10.0, 12.0, 14.0]}}}
        got = bmo._observed_means(doc)
        self.assertEqual(sorted(got), ["d1", "d2"])
        self.assertAlmostEqual(got["d1"], 5.0)

    def test_it_averages_over_the_centres(self):
        doc = {"days": ["d1"], "first_forecast": 1,
               "series": {"tmin": {"A": [0.0], "B": [10.0]}, "tmax": {"A": [0.0], "B": [10.0]}}}
        self.assertAlmostEqual(bmo._observed_means(doc)["d1"], 5.0)


class MemoryStaysBounded(SimpleTestCase):
    def test_every_cache_on_this_page_has_a_ceiling(self):
        for name in ("METEO_MAX_CACHE", "POWER_MAX_CACHE"):
            self.assertGreater(getattr(bmo, name), 0)

    def test_the_bound_is_actually_applied(self):
        cache = {i: (float(i), i) for i in range(10)}
        bmo._bounded(cache, 10)
        self.assertLess(len(cache), 10)
        self.assertIn(9, cache, "the newest entries must survive")
        self.assertNotIn(0, cache, "the oldest go first")

    def test_wrf_keeps_only_a_few_run_files(self):
        self.assertLessEqual(btm.WRF_KEEP_FILES, 5)
        self.assertIn("os.remove", _src(btm))

    def test_the_wrf_builder_holds_one_day_at_a_time(self):
        text = _src(btm)
        start = text.index("def _build_wrf(")
        body = text[start:text.index("def _round(")]
        self.assertIn("One accumulator set", body)
        self.assertIn("del lo, total, count", body)
        self.assertIn("del arr", body)

    def test_the_extra_columns_are_fetched_once_per_build(self):
        with open(dr.__file__.replace("district_reports.py", "decision_board.py"),
                  encoding="utf-8") as f:
            text = f.read()
        self.assertIn("extra_cols = bmo.chart_columns()", text)
        self.assertEqual(text.count("bmo.chart_columns()"), 1,
                         "once per build, not once per district")

    def test_only_the_hazards_with_chips_are_worked_out(self):
        text = _src(bmo)
        self.assertIn('_extra_columns(extra, {e["h"] for _i, e in entries})', text)


class ADayMeanAndADayMinimum(SimpleTestCase):
    def test_the_district_mean_ignores_pixels_with_no_data(self):
        vals = np.array([1.0, np.nan, 3.0, 10.0], np.float32)
        d = np.array([0, 0, 0, 1])
        got = btm.district_mean(vals, None, None, d, 2, lambda _lon, _lat: vals)
        self.assertAlmostEqual(float(got[0]), 2.0)
        self.assertAlmostEqual(float(got[1]), 10.0)

    def test_a_district_with_no_pixels_is_not_zero(self):
        vals = np.array([np.nan, np.nan], np.float32)
        d = np.array([0, 0])
        got = btm.district_mean(vals, None, None, d, 2, lambda _lon, _lat: vals)
        self.assertTrue(np.isnan(got[0]))
        self.assertTrue(np.isnan(got[1]))

    def test_both_lanes_are_built_from_the_same_frames(self):
        text = _src(btm)
        start = text.index("def _build_wrf(")
        body = text[start:text.index("def _round(")]
        self.assertIn("cold[day]", body)
        self.assertIn("temp[day]", body)
        self.assertEqual(body.count("_mon_pred_ensure_warped"), 1,
                         "one fetch should serve both the minimum and the mean")


class TheBoardWiresItIn(SimpleTestCase):
    def test_the_lane_runs(self):
        with open(dr.__file__.replace("district_reports.py", "decision_board.py"),
                  encoding="utf-8") as f:
            text = f.read()
        calls = [ln for ln in text.splitlines()
                 if "_second_model" in ln and not ln.strip().startswith("def ")]
        self.assertTrue(calls, "the second-model lane must actually be run")
        self.assertIn("second_model", text)

    def test_the_task_names_every_model(self):
        with open(dr.__file__.replace("district_reports.py", "decision_board.py"),
                  encoding="utf-8") as f:
            text = f.read()
        line = next(ln for ln in text.splitlines() if '("second_model",' in ln)
        for m in ("GFS", "WRF", "GEFS"):
            self.assertIn(m, line)

    def test_the_sources_tab_lists_the_extra_models(self):
        rows = bmo.extra_status_rows({})
        self.assertEqual(len(rows), len(btm.MODELS))
        for r in rows:
            self.assertIn("second model", r["label"])
            self.assertTrue(r["detail"])
