# project/ncop_internal/tests_board_calibration.py
from datetime import date, datetime, timedelta, timezone
import inspect
from pathlib import Path
from unittest import mock

nl = "\n"

import numpy as np
from django.test import SimpleTestCase

from ncop_internal import board_archive as bar
from ncop_internal import board_calibration as bc
from ncop_internal import district_reports as dr


class TheArchiveNeverRebuildsTheBoardsField(SimpleTestCase):
    """The bug this guards against was real and it invented a result.

    An earlier board_archive rebuilt the cold field itself as a single step's
    min_2m_temperature. The IFS publishes a minimum per step WINDOW, so the day's minimum is the
    smallest across the day's steps, which is what district_reports takes. Scoring one 3-6 h
    window against ERA5-Land's 24 h minimum manufactured a +2.55 degC warm bias and would have
    been published as a calibration win.
    """

    def test_the_forecast_comes_from_district_reports_own_builder(self):
        src = inspect.getsource(bar.forecast_images)
        self.assertIn("dr._ecmwf_images", src)

    def test_it_names_no_raw_band_of_its_own_for_the_forecast(self):
        """Checked on CODE only - the comment above REPORT_KEY names the band to explain the bug."""
        src = inspect.getsource(bar)
        head = src[:src.index("def truth(")]
        code = nl.join(l for l in head.splitlines() if not l.lstrip().startswith("#"))
        for band in ("min_2m_temperature", "total_precipitation_sfc", "forecast_hours"):
            self.assertNotIn(band, code,
                             f"board_archive names {band} itself instead of asking the board")

    def test_every_report_key_is_one_district_reports_actually_serves(self):
        for hazard, key in bar.REPORT_KEY.items():
            self.assertIn(hazard, bar.SPECS)
            self.assertIn(key, dr.DAILY_KEYS)

    def test_a_run_paired_with_the_wrong_timestamp_is_caught(self):
        with self.assertRaises(AssertionError):
            bar.grids_for_run(None, "cold", 1, _FakeRun(), 1)


class _FakeRun:
    def timestamp(self):
        return 1.0            # * 1000 = 1000, which is not the ms of 1 passed above

    def date(self):
        return date(2026, 12, 1)


class TheNationalOffsetBehaves(SimpleTestCase):
    def test_it_is_the_mean_error_per_lead(self):
        pairs = {1: [(np.array([10.0, 12.0]), np.array([8.0, 8.0]))]}
        self.assertAlmostEqual(bc.fit_bias(pairs, min_samples=1)[1], 3.0)

    def test_a_lead_with_too_few_samples_is_absent_not_zero(self):
        pairs = {1: [(np.array([10.0]), np.array([8.0]))]}
        self.assertNotIn(1, bc.fit_bias(pairs, min_samples=5))

    def test_correcting_a_warm_field_makes_it_colder(self):
        self.assertAlmostEqual(float(bc.apply_bias(np.array([5.0]), 2.0)[0]), 3.0)

    def test_no_bias_leaves_the_field_untouched(self):
        v = np.array([5.0, -1.0])
        self.assertTrue(np.array_equal(bc.apply_bias(v, None), v))


class TheTrainTestSplitCannotOverlap(SimpleTestCase):
    def test_train_is_the_oldest_window_and_test_is_later(self):
        days = [date(2026, 1, d) for d in range(1, 11)]
        train, test = bc.split(days, window_days=6)
        self.assertEqual(train, days[:6])
        self.assertEqual(test, days[6:])

    def test_they_share_no_day(self):
        days = [date(2026, 1, d) for d in range(1, 11)]
        train, test = bc.split(days, window_days=4)
        self.assertFalse(set(train) & set(test))

    def test_it_sorts_before_splitting_so_input_order_cannot_leak_a_later_day(self):
        days = [date(2026, 1, 9), date(2026, 1, 1), date(2026, 1, 5)]
        train, test = bc.split(days, window_days=2)
        self.assertEqual(train, [date(2026, 1, 1), date(2026, 1, 5)])
        self.assertEqual(test, [date(2026, 1, 9)])


class ThePerCellCorrectionIsPerCell(SimpleTestCase):
    def _pairs(self, n=25):
        fc = np.array([[10.0, 20.0], [30.0, 40.0]])
        ob = np.array([[8.0, 20.0], [25.0, 41.0]])
        return {1: [(fc, ob)] * n}

    def test_each_cell_gets_its_own_error(self):
        b = bc.fit_cell_bias(self._pairs(), min_days=20)[1]
        self.assertTrue(np.allclose(b, [[2.0, 0.0], [5.0, -1.0]]))

    def test_a_cell_with_too_few_days_is_left_unfitted(self):
        b = bc.fit_cell_bias(self._pairs(n=5), min_days=20)[1]
        self.assertTrue(np.all(np.isnan(b)))

    def test_an_unfitted_cell_passes_through_uncorrected(self):
        grid = np.array([[10.0, 20.0]])
        out = bc.apply_cell_bias(grid, np.array([[np.nan, 4.0]]))
        self.assertEqual(out[0, 0], 10.0)
        self.assertEqual(out[0, 1], 16.0)

    def test_it_reports_how_much_of_the_grid_it_actually_fitted(self):
        cov = bc.cell_coverage(np.array([[1.0, np.nan], [2.0, 3.0]]))
        self.assertEqual((cov["fitted"], cov["cells"], cov["share"]), (3, 4, 0.75))

    def test_a_national_offset_would_not_reproduce_it(self):
        """The measurement's whole point: one number cannot stand in for the field."""
        b = bc.fit_cell_bias(self._pairs(), min_days=20)[1]
        self.assertGreater(float(np.nanmax(b) - np.nanmin(b)), 1.0)


class RainIsScaledNotShifted(SimpleTestCase):
    def _pairs(self, fc, ob, n=25):
        return {1: [(np.array(fc, float), np.array(ob, float))] * n}

    def test_the_multiplier_is_observed_over_forecast(self):
        r = bc.fit_cell_ratio(self._pairs([[10.0]], [[5.0]]), min_days=20)[1]
        self.assertAlmostEqual(float(r[0, 0]), 0.5)

    def test_a_dry_day_stays_dry(self):
        out = bc.apply_cell_ratio(np.array([[0.0]]), np.array([[0.5]]))
        self.assertEqual(float(out[0, 0]), 0.0)

    def test_a_cell_the_model_never_wet_gives_no_multiplier_at_all(self):
        r = bc.fit_cell_ratio(self._pairs([[0.0]], [[7.0]]), min_days=20)[1]
        self.assertTrue(np.isnan(r[0, 0]), "a ratio of zero is a different claim from no ratio")

    def test_an_extreme_ratio_is_clipped_both_ways(self):
        hi = bc.fit_cell_ratio(self._pairs([[0.1]], [[100.0]]), min_days=20)[1]
        lo = bc.fit_cell_ratio(self._pairs([[100.0]], [[0.1]]), min_days=20)[1]
        self.assertAlmostEqual(float(hi[0, 0]), bc.RATIO_CAP)
        self.assertAlmostEqual(float(lo[0, 0]), 1.0 / bc.RATIO_CAP)

    def test_only_non_negative_fields_are_offered_a_multiplier(self):
        self.assertEqual(bar.RATIO_OK, {"rain"})
        self.assertTrue(bar.RATIO_OK <= set(bar.SPECS))

    def test_subtraction_is_not_what_rain_gets(self):
        """Documented because the additive correction measurably hurt rain: MAE 0.730 -> 1.081."""
        self.assertIn("cannot be corrected by subtraction", inspect.getdoc(bc.fit_cell_ratio))

class TheLeadConventionHasOneHome(SimpleTestCase):
    def test_lead_one_is_a_00z_runs_own_date(self):
        run = datetime(2026, 12, 1, 0, tzinfo=timezone.utc)
        self.assertEqual(dr.frame_lead(date(2026, 12, 1), run), 1)
        self.assertEqual(dr.frame_lead(date(2026, 12, 7), run), 7)

    def test_a_12z_runs_first_whole_day_is_the_next_one(self):
        run = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
        self.assertEqual(dr.frame_lead(date(2026, 12, 2), run), 1)
        self.assertEqual(dr.frame_lead(date(2026, 12, 1), run), 0)

    def test_the_refactor_matches_the_expression_it_replaced(self):
        """build_ecmwf now picks a calibration grid by the same lead _ecmwf_images picks hours by."""
        for hour in (0, 12):
            run = datetime(2026, 11, 20, hour, tzinfo=timezone.utc)
            first = run if run.hour == 0 else run + timedelta(hours=12)
            for off in range(-1, 16):
                day = (first + timedelta(days=off)).date()
                was = 24 * (day - first.date()).days
                now = 24 * (dr.frame_lead(day, run) - 1)
                self.assertEqual(was, now, f"hour {hour} offset {off}")


class TheBoardAppliesTheCorrectionSafely(SimpleTestCase):
    def _frames(self, n=3, start="2026-12-01"):
        d0 = date.fromisoformat(start)
        return [{"date": str(d0 + timedelta(days=i)), "time": None} for i in range(n)]

    def _grids(self, n=3):
        return [np.zeros((2, 2)) for _ in range(n)]

    def test_a_key_with_no_fitted_correction_is_passed_straight_through(self):
        g = self._grids()
        out, note = dr._calibrated("ecmwf_snowfall", g, self._frames(),
                                   datetime(2026, 12, 1, tzinfo=timezone.utc))
        self.assertIs(out, g)
        self.assertIsNone(note)

    def test_every_calibrated_key_is_a_real_daily_key_and_a_known_hazard(self):
        for key, hazard in dr.CALIBRATED_KEYS.items():
            self.assertIn(key, dr.DAILY_KEYS)
            self.assertIn(hazard, bar.SPECS)
        self.assertEqual(set(dr.CALIBRATED_KEYS.values()), set(bar.REPORT_KEY))
        self.assertEqual({v: k for k, v in dr.CALIBRATED_KEYS.items()}, dict(bar.REPORT_KEY))

    def test_it_reports_what_it_actually_touched(self):
        run = datetime(2026, 12, 1, tzinfo=timezone.utc)
        with mock.patch.object(bc, "ENABLED", ("cold",)), \
             mock.patch.object(bc, "load_cells",
                               return_value=({1: np.full((2, 2), 2.0), 2: np.full((2, 2), 3.0)},
                                             {"how": "bias", "runs": ["2026-11-01", "2026-11-30"]})), \
             mock.patch.object(bc, "age_s", return_value=3600.0):
            out, note = dr._calibrated("ecmwf_min_temp", self._grids(3), self._frames(3), run)
        self.assertEqual((note["frames"], note["of"]), (2, 3), "lead 3 was never fitted")
        self.assertEqual(note["leads"], [1, 2])
        self.assertEqual(note["hazard"], "cold")
        self.assertEqual(note["fitted_on"], ["2026-11-01", "2026-11-30"])
        self.assertFalse(note["stale"])
        self.assertEqual(float(out[0][0, 0]), -2.0)
        self.assertEqual(float(out[1][0, 0]), -3.0)
        self.assertEqual(float(out[2][0, 0]), 0.0, "an unfitted lead must be untouched")

    def test_an_old_correction_is_still_applied_but_flagged(self):
        run = datetime(2026, 12, 1, tzinfo=timezone.utc)
        with mock.patch.object(bc, "ENABLED", ("cold",)), \
             mock.patch.object(bc, "load_cells",
                               return_value=({1: np.full((2, 2), 2.0)}, {"how": "bias", "runs": []})), \
             mock.patch.object(bc, "age_s", return_value=bc.MAX_AGE_S * 3.0):
            out, note = dr._calibrated("ecmwf_min_temp", self._grids(1), self._frames(1), run)
        self.assertTrue(note["stale"])
        self.assertEqual(note["frames"], 1, "stale is a warning, not a refusal")

    def test_a_broken_correction_never_costs_the_forecast(self):
        run = datetime(2026, 12, 1, tzinfo=timezone.utc)
        g = self._grids(2)
        with mock.patch.object(bc, "ENABLED", ("cold",)), \
             mock.patch.object(bc, "load_cells", side_effect=RuntimeError("corrupt")):
            out, note = dr._calibrated("ecmwf_min_temp", g, self._frames(2), run)
        self.assertIs(out, g)
        self.assertIsNone(note)

    def test_a_correction_of_the_wrong_shape_is_refused(self):
        with mock.patch.object(bc, "ENABLED", ("cold",)), \
             mock.patch.object(bc, "load_cells",
                               return_value=({1: np.full((9, 9), 2.0)}, {"how": "bias"})):
            out, applied = bc.correct("cold", 1, np.zeros((2, 2)))
        self.assertFalse(applied)
        self.assertEqual(float(out[0, 0]), 0.0)


class ItIsOffUntilTheMapAgreesWithIt(SimpleTestCase):
    """Switching this on is a decision, so the reason it is off is in the code, not just in a note."""

    def test_nothing_is_corrected_by_default(self):
        self.assertEqual(bc.ENABLED, ())

    def test_a_disabled_hazard_is_not_corrected_even_with_a_file_present(self):
        with mock.patch.object(bc, "load_cells",
                               return_value=({1: np.full((2, 2), 2.0)}, {"how": "bias"})):
            out, applied = bc.correct("cold", 1, np.zeros((2, 2)))
        self.assertFalse(applied, "ENABLED must gate before the file is even read")
        self.assertEqual(float(out[0, 0]), 0.0)

    def test_the_reason_names_the_second_rendering(self):
        src = inspect.getsource(bc)
        self.assertIn("build_cold", src)
        self.assertIn("ENABLED IS EMPTY", src)
        self.assertIn("build_cold", inspect.getdoc(dr._calibrated))

class TheAccuracyTabPublishesIt(SimpleTestCase):
    def setUp(self):
        from ncop_internal import board_accuracy as ba
        self.ba = ba
        self.sec = ba.calibration()

    def test_the_report_carries_it_beside_the_area_rule(self):
        r = self.ba.report()
        self.assertIsNotNone(r["calibration"])
        self.assertIsNotNone(r["area_rule"], "the area-rule section must not have been displaced")

    def test_it_says_whether_the_correction_is_actually_applied(self):
        self.assertEqual(self.sec["enabled"], list(bc.ENABLED))

    def test_it_carries_both_fields_and_every_variant(self):
        self.assertEqual(set(self.sec["cold"]), {"raw", "national", "per_cell"})
        self.assertEqual(set(self.sec["rain"]), {"raw", "per_cell", "per_cell_x"})

    def test_the_base_rate_never_moves_between_variants(self):
        """If it did, something other than the forecast was corrected."""
        for field in ("cold", "rain"):
            bases = {v["base"] for v in self.sec[field].values()}
            self.assertEqual(len(bases), 1, f"{field} base rate moved: {bases}")

    def test_the_national_offset_is_published_as_having_made_the_error_worse(self):
        cold = self.sec["cold"]
        self.assertGreater(cold["national"]["mae"], cold["raw"]["mae"])
        self.assertGreater(cold["national"]["csi"], cold["raw"]["csi"],
                           "and better on CSI at the same time - that is the whole trap")

    def test_the_per_cell_correction_improves_every_cold_reading_together(self):
        raw, cal = self.sec["cold"]["raw"], self.sec["cold"]["per_cell"]
        self.assertLess(cal["mae"], raw["mae"])
        self.assertLess(abs(cal["bias"]), abs(raw["bias"]))
        self.assertGreater(cal["pod"], raw["pod"])
        self.assertGreater(cal["csi"], raw["csi"])
        self.assertGreater(cal["pss"], raw["pss"])

    def test_rain_is_published_as_a_trade_and_not_as_a_repair(self):
        raw, x = self.sec["rain"]["raw"], self.sec["rain"]["per_cell_x"]
        self.assertLess(x["far"], raw["far"], "false alarms fall")
        self.assertLess(x["mae"], raw["mae"], "and so does the error")
        self.assertLess(x["pod"], raw["pod"], "but detection falls too - that is the trade")
        self.assertLess(x["pss"], raw["pss"])

    def test_additive_rain_is_published_as_having_hurt(self):
        raw, add = self.sec["rain"]["raw"], self.sec["rain"]["per_cell"]
        self.assertGreater(add["mae"], raw["mae"])

    def test_the_cold_error_is_published_as_living_in_the_cold_tail(self):
        rows = {b["band"]: b["bias"] for b in self.sec["bias_by_observed"]}
        self.assertGreater(rows["below -10 degC"], 3.0)
        self.assertLess(rows["10 to 20"], 0.5)

    def test_a_stale_correction_is_published_as_still_useful(self):
        oldest = max(self.sec["decay"], key=lambda d: d["age_days"])
        self.assertLess(oldest["mae"], self.sec["cold"]["raw"]["mae"],
                        "a month-old correction must still beat none, or MAX_AGE_S is a use-by date")

    def test_it_never_raises_even_if_the_module_is_unreadable(self):
        """A board build must not fail because an accuracy footnote could not be assembled."""
        import ncop_internal
        with mock.patch.object(ncop_internal, "board_calibration", object()):
            self.assertIsNone(self.ba.calibration())
            self.assertIsNotNone(self.ba.report(), "the rest of the report must still be served")

    def test_the_tab_actually_draws_it(self):
        src = (Path(__file__).resolve().parents[2]
               / "frontend" / "src" / "modules" / "decision-board.js").read_text(encoding="utf-8")
        self.assertIn("#calibration() {", src)
        self.assertIn("${this.#calibration()}", src, "defined but never rendered")
        self.assertIn("accuracy?.calibration", src)
        self.assertIn("Would correcting the forecast against its own errors help?", src)

    def test_every_class_it_draws_with_is_styled(self):
        css = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "styles"
               / "dashboard" / "_decision-board.css").read_text(encoding="utf-8")
        for cls in ("db-acc-note", "db-badnum", "db-tablewrap", "db-acc-read", "db-cites"):
            self.assertIn(f".{cls}", css, f"{cls} is drawn but never styled")
