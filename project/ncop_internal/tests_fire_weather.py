"""
Tests for the fire-danger engine.

The important test in this file is REFERENCE: the Canadian Forest Fire Weather Index System is
an intricate chain of eight equations with stateful moisture codes, and a transcription slip in
any coefficient produces numbers that still look plausible. So the implementation is run against
48 consecutive days of published reference output - the test dataset traceable to Van Wagner and
Pickett (1985) that ships with Natural Resources Canada's own `cffdrs` packages - and has to
reproduce every one of FFMC, DMC, DC, ISI, BUI and FWI to the precision the reference is printed
at. This caught nothing on the way in, because the equations were taken from the official
implementation rather than from a textbook restatement, but it is what will catch the next edit.
"""

from datetime import date

import numpy as np
from django.test import SimpleTestCase

from . import board_method
from . import fire_weather as fw

# mon, day, temp C, rh %, wind km/h, rain mm, then the published FFMC, DMC, DC, ISI, BUI, FWI.
# Initial codes for the run: FFMC 85, DMC 6, DC 15, at latitude 40 N.
REFERENCE = (
    (4, 13, 17, 42, 25, 0, 87.6, 8.5, 19, 10.8, 8.5, 10),
    (4, 14, 20, 21, 25, 2.4, 86.2, 10.4, 23.6, 8.8, 10.4, 9.2),
    (4, 15, 8.5, 40, 17, 0, 86.9, 11.8, 26.1, 6.5, 11.7, 7.5),
    (4, 16, 6.5, 25, 6, 0, 88.8, 13.2, 28.2, 4.9, 13.1, 6.1),
    (4, 17, 13, 34, 24, 0, 89, 15.4, 31.5, 12.5, 15.3, 14.7),
    (4, 18, 6, 40, 22, 0.4, 88.6, 16.5, 33.5, 10.6, 16.4, 13.4),
    (4, 19, 5.5, 52, 6, 0, 87.3, 17.2, 35.4, 3.9, 17.1, 5.8),
    (4, 20, 8.5, 46, 16, 0, 87.3, 18.5, 37.9, 6.5, 18.4, 9.5),
    (4, 21, 9.5, 54, 20, 0, 86.7, 19.7, 40.6, 7.3, 19.6, 10.9),
    (4, 22, 7, 93, 14, 9, 29.8, 10.1, 29.5, 0, 10.9, 0),
    (4, 23, 6.5, 71, 17, 1, 49.4, 10.7, 31.6, 0.4, 11.6, 0.2),
    (4, 24, 6, 59, 17, 0, 67.2, 11.4, 33.7, 1.3, 12.3, 0.9),
    (4, 25, 13, 52, 4, 0, 77.7, 13, 37, 1.1, 13.9, 0.8),
    (4, 26, 15.5, 40, 11, 0, 85.4, 15.4, 40.7, 3.9, 15.9, 5.5),
    (4, 27, 23, 25, 9, 0, 91.5, 19.8, 45.8, 8.3, 19.8, 12.1),
    (4, 28, 19, 46, 16, 0, 89.9, 22.5, 50.2, 9.4, 22.4, 14.2),
    (4, 29, 18, 41, 20, 0, 89.9, 25.2, 54.4, 11.5, 25.1, 17.5),
    (4, 30, 14.5, 51, 16, 0, 88.4, 27, 57.9, 7.6, 27, 13.2),
    (5, 1, 14.5, 69, 11, 0, 85.6, 28.3, 63, 4, 28.2, 7.9),
    (5, 2, 15.5, 42, 8, 0, 87.3, 30.8, 68.2, 4.4, 30.8, 9),
    (5, 3, 21, 37, 8, 0, 89.3, 34.5, 74.3, 5.8, 34.4, 12.2),
    (5, 4, 23, 32, 16, 0, 90.9, 38.8, 80.9, 11, 38.7, 20.9),
    (5, 5, 23, 32, 14, 0, 91.2, 43.1, 87.4, 10.2, 43, 20.9),
    (5, 6, 27, 33, 12, 0, 91.6, 48.1, 94.7, 9.9, 47.9, 21.6),
    (5, 7, 28, 17, 27, 0, 95.1, 54.5, 102.1, 34.3, 54.3, 52.3),
    (5, 8, 23.5, 54, 20, 0, 89.7, 57.4, 108.8, 11.2, 57.2, 25.7),
    (5, 9, 16, 50, 22, 12.2, 62.2, 29.9, 91.8, 1.4, 33, 3),
    (5, 10, 11, 58, 20, 0, 76.4, 31.3, 96.2, 2.3, 34.5, 5.3),
    (5, 11, 16, 54, 16, 0, 83.3, 33.3, 101.5, 3.8, 36.6, 8.8),
    (5, 12, 21.5, 37, 9, 0, 88.6, 37.1, 107.7, 5.5, 39.9, 12.6),
    (5, 13, 14, 61, 22, 0.2, 86.6, 38.6, 112.7, 8, 41.6, 17.2),
    (5, 14, 15, 30, 27, 0, 89.6, 41.6, 117.8, 15.7, 44.2, 28.7),
    (5, 15, 20, 23, 11, 0, 92.1, 45.9, 123.8, 10, 47.6, 21.7),
    (5, 16, 14, 95, 3, 16.4, 21.3, 20.1, 96.9, 0, 26.5, 0),
    (5, 17, 20, 53, 4, 2.8, 51, 18.2, 102.9, 0.2, 25.3, 0.2),
    (5, 18, 19.5, 30, 16, 0, 82.2, 22, 108.8, 3.3, 29.3, 6.8),
    (5, 19, 25.5, 51, 20, 6, 75.3, 16.4, 106.3, 2.1, 23.6, 3.8),
    (5, 20, 10, 38, 24, 0, 84.3, 18.2, 110.5, 6.4, 25.8, 11.2),
    (5, 21, 19, 27, 16, 0, 90.3, 22, 116.4, 9.9, 29.9, 17.1),
    (5, 22, 26, 46, 11, 4.2, 77.5, 18.7, 117.7, 1.6, 26.7, 2.9),
    (5, 23, 30, 38, 22, 0, 90.2, 23.7, 125.5, 13.3, 32.2, 21.9),
    (5, 24, 25.5, 67, 19, 12.6, 65.3, 13.1, 108.4, 1.4, 20.2, 1.9),
    (5, 25, 12, 53, 28, 11.8, 55.4, 7.7, 91.6, 1.2, 12.8, 0.8),
    (5, 26, 21, 38, 8, 0, 80.8, 11.3, 97.8, 1.9, 17.6, 2.5),
    (5, 27, 13, 70, 20, 3.8, 61.7, 8.4, 97.8, 1.2, 13.8, 0.9),
    (5, 28, 9, 78, 24, 1.4, 64.4, 9, 101.8, 1.7, 14.7, 1.9),
    (5, 29, 11, 54, 16, 0, 77.6, 10.5, 106.2, 2, 16.8, 2.8),
    (5, 30, 15.5, 39, 9, 0, 85.4, 13.1, 111.4, 3.5, 20.3, 5.7),
)
REF_INIT = {"ffmc": 85.0, "dmc": 6.0, "dc": 15.0}
REF_LAT = 40.0


class ReferenceSeriesTests(SimpleTestCase):
    """The whole system, 48 days, against published output."""

    def _run(self):
        prev = {k: np.array([v]) for k, v in REF_INIT.items()}
        out = []
        for mon, day, t, rh, ws, pr, *_ in REFERENCE:
            got = fw.step(prev, np.array([t]), np.array([rh]), np.array([ws]), np.array([pr]),
                          np.array([REF_LAT]), np.array([mon]))
            out.append(got)
            prev = {k: got[k] for k in ("ffmc", "dmc", "dc")}
        return out

    def test_every_component_matches_the_published_series(self):
        got = self._run()
        for row, g in zip(REFERENCE, got):
            mon, day = row[0], row[1]
            for k, want in zip(("ffmc", "dmc", "dc", "isi", "bui", "fwi"), row[6:]):
                self.assertAlmostEqual(
                    round(float(g[k][0]), 1), want, delta=0.051,
                    msg=f"{k.upper()} on {mon}/{day}: ours {float(g[k][0]):.3f} vs published {want}")

    def test_the_series_is_long_enough_to_exercise_the_slow_codes(self):
        """The Drought Code has roughly a 52-day time constant, so a short series would not
        test it at all. The reference run must actually move it a long way."""
        got = self._run()
        self.assertGreaterEqual(len(REFERENCE), 40)
        self.assertGreater(float(got[-1]["dc"][0]), 100.0)
        self.assertLess(float(got[0]["dc"][0]), 25.0)


class CoefficientTests(SimpleTestCase):
    def test_the_ffmc_coefficient_is_exact_not_the_rounded_one(self):
        """147.2 appears in older code; the exact value is what makes the moisture scale reach
        exactly 250 percent at FFMC 0."""
        self.assertAlmostEqual(fw.FFMC_COEFFICIENT, 147.27722772277228, places=10)
        at_zero = fw.FFMC_COEFFICIENT * (101.0 - 0.0) / (59.5 + 0.0)
        self.assertAlmostEqual(at_zero, 250.0, places=9)

    def test_ffmc_is_clamped_to_its_published_range(self):
        hot = fw.fine_fuel_moisture_code([101.0], [40.0], [1.0], [50.0], [0.0])
        self.assertLessEqual(float(hot[0]), 101.0)
        self.assertGreaterEqual(float(hot[0]), 0.0)

    def test_the_moisture_codes_never_go_negative(self):
        for fn, args in ((fw.duff_moisture_code, ([0.0], [-30.0], [100.0], [0.0], [33.0], [1])),
                         (fw.drought_code, ([0.0], [-30.0], [0.0], [33.0], [1]))):
            self.assertGreaterEqual(float(fn(*args)[0]), 0.0)


class DayLengthTests(SimpleTestCase):
    """Pakistan straddles a latitude band boundary, so this is not academic."""

    def test_pakistan_spans_two_dmc_bands(self):
        karachi, islamabad = 24.86, 33.68
        for mon in range(1, 13):
            south = float(fw.dmc_day_length([karachi], [mon])[0])
            north = float(fw.dmc_day_length([islamabad], [mon])[0])
            self.assertAlmostEqual(south, fw.DMC_DAY_LENGTH["20N"][mon - 1], places=6)
            self.assertAlmostEqual(north, fw.DMC_DAY_LENGTH["46N"][mon - 1], places=6)

    def test_the_band_edge_is_at_thirty_degrees(self):
        self.assertAlmostEqual(float(fw.dmc_day_length([30.0], [6])[0]), fw.DMC_DAY_LENGTH["20N"][5])
        self.assertAlmostEqual(float(fw.dmc_day_length([30.01], [6])[0]), fw.DMC_DAY_LENGTH["46N"][5])

    def test_all_of_pakistan_uses_the_northern_dc_factors(self):
        """DC's bands split at 20 degrees, and Pakistan's southern tip is about 23.5 N."""
        for lat in (23.5, 24.86, 30.0, 33.68, 37.0):
            for mon in range(1, 13):
                self.assertAlmostEqual(float(fw.dc_day_factor([lat], [mon])[0]),
                                       fw.DC_DAY_FACTOR["20N"][mon - 1], places=6)

    def test_the_equatorial_flats_are_used_near_the_equator(self):
        self.assertAlmostEqual(float(fw.dmc_day_length([5.0], [1])[0]), fw.DMC_EQUATOR)
        self.assertAlmostEqual(float(fw.dc_day_factor([5.0], [1])[0]), fw.DC_EQUATOR)

    def test_a_southern_hemisphere_latitude_still_resolves(self):
        self.assertAlmostEqual(float(fw.dmc_day_length([-40.0], [1])[0]), fw.DMC_DAY_LENGTH["40S"][0])
        self.assertAlmostEqual(float(fw.dc_day_factor([-40.0], [1])[0]), fw.DC_DAY_FACTOR["20S"][0])


class DangerClassTests(SimpleTestCase):
    def test_the_effis_breakpoints_are_used(self):
        for v, want in ((0.0, "very low"), (5.1, "very low"), (5.2, "low"), (11.1, "low"),
                        (11.2, "moderate"), (21.2, "moderate"), (21.3, "high"), (37.9, "high"),
                        (38.0, "very high"), (49.9, "very high"), (50.0, "extreme"),
                        (69.9, "extreme"), (70.0, "very extreme"), (150.0, "very extreme")):
            self.assertEqual(fw.danger_class(v), want, v)

    def test_the_ladder_mapping_collapses_seven_classes_into_five_rungs(self):
        self.assertEqual([fw.danger_level(v) for v in (0, 8, 15, 25, 45, 60, 90)],
                         [0, 0, 1, 2, 3, 4, 4])

    def test_vectorised_levels_match_the_scalar_version(self):
        vals = [0.0, 5.2, 11.2, 21.3, 38.0, 50.0, 70.0, 123.4]
        self.assertEqual(list(fw.danger_levels(vals)), [fw.danger_level(v) for v in vals])

    def test_missing_values_are_no_data_not_quiet(self):
        """A district with no weather must not read as "no fire danger"."""
        self.assertEqual(list(fw.danger_levels([np.nan, 25.0])), [-1, 2])

    def test_canadian_class_edges_are_not_used(self):
        """Guard against a well-meaning edit swapping in Canada's own thresholds, which would
        put Pakistan near the top of the scale for most of the fire season."""
        self.assertEqual(fw.EFFIS_CLASSES[0][0], 5.2)
        self.assertEqual(fw.EFFIS_CLASSES[-1][0], 70.0)
        self.assertEqual(fw.danger_level(30.0), 2)


class SeasonalityTests(SimpleTestCase):
    def test_fire_is_out_of_season_in_december_and_in_season_in_may(self):
        from . import hazard_season as hs
        self.assertFalse(hs.in_season("fire", date(2026, 12, 7)))
        self.assertTrue(hs.in_season("fire", date(2027, 5, 15)))
        self.assertTrue(hs.is_peak("fire", date(2027, 5, 15)))


class FireCatalogueTests(SimpleTestCase):
    def setUp(self):
        self.rows = {r["what"]: r for g in board_method.CATALOG for r in g["rows"]}

    def test_the_fire_rows_exist(self):
        for what in ("How dry the fuel is and how fast a fire would spread",
                     "Whether the fire-danger number has been checked",
                     "Whether there is anything to burn",
                     "Turning the index into a danger level",
                     "Whether the index actually predicts fire in Pakistan"):
            self.assertIn(what, self.rows)

    def test_the_quoted_percentiles_match_the_code(self):
        from . import fire_danger as fd
        f = self.rows["Turning the index into a danger level"]["formula"]
        self.assertIn("median", f)
        for p in (75, 90, 95):
            self.assertIn(str(p), f, f"percentile {p} is not quoted")
        self.assertEqual(list(fd.CLIM_PCT)[:4], [50.0, 75.0, 90.0, 95.0])

    def test_the_quoted_gate_matches_the_code(self):
        from . import fire_danger as fd
        f = self.rows["Turning the index into a danger level"]["formula"]
        self.assertIn(f"{fd.REL_GATE_FWI:g}", f)
        self.assertEqual(fd.REL_GATE_FWI, fw.EFFIS_CLASSES[2][0])

    def test_the_quoted_climatology_span_matches_the_code(self):
        from . import fire_danger as fd
        d = self.rows["Turning the index into a danger level"]["data"]
        self.assertIn(f"{fd.CLIM_YEARS[0]}-{fd.CLIM_YEARS[1]}", d)
        self.assertIn(str(fd.CLIM_HOLDOUT[0]), d, "the held-out year must be stated")

    def test_the_validation_row_states_the_measured_numbers(self):
        """These are measurements. If the classing changes they must be re-measured, not edited."""
        lim = self.rows["Whether the index actually predicts fire in Pakistan"]["limits"]
        for n in ("0.754", "0.724", "0.791", "66%", "36%", "62%", "83%"):
            self.assertIn(n, lim, f"the measured figure {n} is missing")
        self.assertIn("monotonic", lim)

    def test_the_validation_row_admits_what_a_detection_is_not(self):
        lim = self.rows["Whether the index actually predicts fire in Pakistan"]["limits"]
        self.assertIn("stubble", lim)
        self.assertIn("one season is one season", lim)

    def test_the_limits_record_the_coefficient_that_differs_from_the_textbooks(self):
        """If someone later 'corrects' 1e-04 to 10^-6 from a paper, this is the breadcrumb."""
        lim = self.rows["Whether the fire-danger number has been checked"]["limits"]
        self.assertIn("1e-04", lim)
        self.assertIn("10^-6", lim)

    def test_the_limits_say_it_is_weather_not_ignition(self):
        lim = self.rows["How dry the fuel is and how fast a fire would spread"]["limits"]
        self.assertIn("human-lit", lim)
        self.assertIn("0.69", lim)

    def test_the_day_length_rows_quote_the_band_edges_used_in_code(self):
        f = self.rows["How dry the fuel is and how fast a fire would spread"]["formula"]
        self.assertIn("30 °N", f)
        self.assertIn("46 °N", f)
        self.assertIn("20 °N", f)

    def test_the_fuel_row_quotes_the_threshold_in_code(self):
        from . import fire_danger as fd
        f = self.rows["Whether there is anything to burn"]["formula"]
        self.assertIn(f"{round(100 * fd.FUEL_MIN)}%", f)

    def test_the_mapping_shown_to_the_room_matches_the_code(self):
        from . import decision_board as db
        from . import fire_danger as fd
        self.assertIn("fire", db.HAZARDS)
        self.assertIn("fire", db.MAPPINGS)
        m = db.MAPPINGS["fire"]
        self.assertIn("median", m)
        self.assertIn("75th", m)
        self.assertIn("90th", m)
        self.assertIn("95th", m)
        self.assertIn(f"{fd.REL_GATE_FWI:g}", m)
        self.assertIn("human-lit", m)

    def test_the_mapping_does_not_claim_the_absolute_edges_set_the_level(self):
        """It did once, and that was the bug the 2022 validation caught."""
        from . import decision_board as db
        self.assertIn("NOT used to set the level", db.MAPPINGS["fire"])

class StepSnappingTests(SimpleTestCase):
    """Local noon does not land on an IFS step, and asking for one that does not exist fails
    the whole Earth Engine batch rather than returning a gap."""

    def test_noon_from_each_run_snaps_onto_the_published_grid(self):
        from . import fire_danger as fd
        for h in (7, 19, 31, 43, 55, 67):
            snapped = fd._snap_step(h)
            self.assertEqual(snapped % fd.IFS_FINE_STEP_H, 0, h)
            self.assertLessEqual(abs(snapped - h), fd.IFS_FINE_STEP_H / 2 + 0.001, h)

    def test_beyond_six_days_the_steps_are_six_hourly(self):
        from . import fire_danger as fd
        for h in (150, 160, 200):
            snapped = fd._snap_step(h)
            self.assertEqual(snapped % fd.IFS_COARSE_STEP_H, 0, h)

    def test_a_step_at_or_before_the_run_start_is_refused(self):
        from . import fire_danger as fd
        self.assertEqual(fd._snap_step(0), 0)
        self.assertLessEqual(fd._snap_step(1), fd.IFS_FINE_STEP_H)


class GridLatitudeTests(SimpleTestCase):
    def test_the_grid_covers_pakistan_and_splits_across_the_dmc_band_edge(self):
        from . import fire_danger as fd
        from . import district_reports as dr
        lat = fd._grid_latitudes()
        g = dr._EC
        self.assertEqual(len(lat), g["rows"] * g["cols"])
        self.assertAlmostEqual(lat.max(), g["north"], places=6)
        self.assertAlmostEqual(lat.min(), g["north"] - g["res"] * (g["rows"] - 1), places=6)
        # Both DMC day-length bands are genuinely in play inside Pakistan.
        self.assertGreater((lat > 30).sum(), 0)
        self.assertGreater(((lat <= 30) & (lat > 10)).sum(), 0)

    def test_latitude_varies_down_the_grid_not_across_it(self):
        from . import fire_danger as fd
        from . import district_reports as dr
        g = dr._EC
        lat = fd._grid_latitudes().reshape(g["rows"], g["cols"])
        self.assertTrue(np.allclose(lat[0], lat[0][0]))          # one row, one latitude
        self.assertGreater(lat[0][0], lat[-1][0])                # north at the top


class StatePersistenceTests(SimpleTestCase):
    def test_the_state_survives_a_round_trip(self):
        import os
        import tempfile
        from datetime import date as _date
        from . import fire_danger as fd
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.npz")
            real = fd._state_path
            fd._state_path = lambda: path
            try:
                n = 25
                state = {"ffmc": np.linspace(70, 95, n), "dmc": np.linspace(5, 60, n),
                         "dc": np.linspace(10, 400, n)}
                fd._save_state(state, _date(2026, 11, 30), _date(2026, 9, 16))
                back = fd._load_state()
                self.assertEqual(back["through"], _date(2026, 11, 30))
                self.assertEqual(back["started"], _date(2026, 9, 16))
                self.assertEqual(back["cells"], n)
                for k in ("ffmc", "dmc", "dc"):
                    self.assertTrue(np.allclose(back[k], state[k]), k)
            finally:
                fd._state_path = real

    def test_a_corrupt_state_file_rebuilds_rather_than_raising(self):
        """A half-written state must never take the hazard down."""
        import os
        import tempfile
        from . import fire_danger as fd
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.npz")
            with open(path, "wb") as f:
                f.write(b"not an npz at all")
            real = fd._state_path
            fd._state_path = lambda: path
            try:
                self.assertIsNone(fd._load_state())
            finally:
                fd._state_path = real

    def test_a_missing_state_file_is_not_an_error(self):
        from . import fire_danger as fd
        real = fd._state_path
        fd._state_path = lambda: "/definitely/not/a/path/state.npz"
        try:
            self.assertIsNone(fd._load_state())
        finally:
            fd._state_path = real

    def test_spin_up_is_long_enough_for_the_drought_code(self):
        """The DC has roughly a 52-day time constant, so a short spin-up leaves it wrong."""
        from . import fire_danger as fd
        self.assertGreaterEqual(fd.SPIN_UP_DAYS, 60)


class ClimatologyCalibrationTests(SimpleTestCase):
    """The percentile classing, which is what sets the danger level.

    It exists because the absolute EFFIS class edges did not transfer to Pakistan: measured over
    May and June 2022 against MODIS fire detections they separated fire days from quiet days at
    an AUC of 0.551, with 54% of reported district-days piled into the top class. Ranking each
    cell against its own record for the month scored 0.640 on the same days.
    """

    def _breaks(self, n=4):
        from . import fire_danger as fd
        # p50, p75, p90, p95, p98 for every month, same everywhere, easy to reason about
        br = np.zeros((12, len(fd.CLIM_PCT), n), np.float32)
        for m in range(12):
            for k, v in enumerate((10.0, 20.0, 30.0, 40.0, 50.0)):
                br[m, k, :] = v
        return br

    def test_a_cell_below_its_own_median_is_level_zero(self):
        from . import fire_danger as fd
        lv = fd.relative_levels(np.array([0.0, 9.9]), 3, self._breaks(2))
        self.assertEqual(list(lv), [0, 0])

    def test_each_breakpoint_raises_the_level_by_one(self):
        from . import fire_danger as fd
        lv = fd.relative_levels(np.array([10.0, 20.0, 30.0, 40.0]), 6, self._breaks())
        self.assertEqual(list(lv), [1, 2, 3, 4])

    def test_the_top_breakpoint_adds_no_sixth_level(self):
        """p98 is reported, not ranked: the board has five levels and five colours."""
        from . import fire_danger as fd
        lv = fd.relative_levels(np.array([50.0, 400.0]), 6, self._breaks(2))
        self.assertEqual(list(lv), [4, 4])

    def test_an_uncalibrated_cell_reports_nothing(self):
        from . import fire_danger as fd
        br = self._breaks(2)
        br[:, :, 1] = np.nan
        lv = fd.relative_levels(np.array([99.0, 99.0]), 1, br)
        self.assertEqual(lv[0], 4)
        self.assertEqual(lv[1], -1, "a cell with no climatology must not be given a level")

    def test_a_missing_index_value_reports_nothing(self):
        from . import fire_danger as fd
        lv = fd.relative_levels(np.array([np.nan]), 1, self._breaks(1))
        self.assertEqual(lv[0], -1)

    def test_the_month_is_one_based(self):
        from . import fire_danger as fd
        br = self._breaks(1)
        br[0, :, 0] = 1000.0            # January alone is impossible to reach
        self.assertEqual(fd.relative_levels(np.array([100.0]), 1, br)[0], 0)
        self.assertEqual(fd.relative_levels(np.array([100.0]), 2, br)[0], 4)

    def test_the_shipped_climatology_holds_the_validation_year_back(self):
        """So the calibration in production is exactly the one the measured scores describe."""
        from . import fire_danger as fd
        import inspect
        sig = inspect.signature(fd.build_climatology)
        self.assertEqual(sig.parameters["exclude_years"].default, fd.CLIM_HOLDOUT)
        self.assertEqual(fd.CLIM_HOLDOUT, (2022,))

    def test_the_gate_holds_a_damp_month_at_watch_however_rare_it_is(self):
        """An unusually dry January in a wet valley is worth noting, not worth the top of the scale."""
        from . import fire_danger as fd
        br = self._breaks(2)
        br[:, :, :] = 1.0                       # every percentile is trivially cleared
        lv = fd.level_cells(np.array([1.0, 500.0]), 1, br)
        self.assertEqual(lv[0], 1, "below the moderate edge nothing may exceed Watch")
        self.assertEqual(lv[1], 4, "above it the percentile stands")

    def test_the_gate_is_the_effis_moderate_edge(self):
        from . import fire_danger as fd
        br = self._breaks(2)
        br[:, :, :] = 1.0
        just_under = fd.level_cells(np.array([fd.REL_GATE_FWI - 0.01]), 5, br)[0]
        just_over = fd.level_cells(np.array([fd.REL_GATE_FWI]), 5, br)[0]
        self.assertEqual(just_under, 1)
        self.assertEqual(just_over, 4)

    def test_without_a_climatology_it_falls_back_to_the_absolute_classes(self):
        from . import fire_danger as fd
        v = np.array([0.0, 15.0, 30.0, 45.0, 60.0, 90.0])
        self.assertEqual(list(fd.level_cells(v, 5, None)), list(fw.danger_levels(v)))

    def test_an_uncalibrated_cell_stays_unreported_after_gating(self):
        from . import fire_danger as fd
        br = self._breaks(2)
        br[:, :, 1] = np.nan
        self.assertEqual(fd.level_cells(np.array([99.0, 99.0]), 5, br)[1], -1)

    def test_the_calibration_document_says_which_kind_it_is(self):
        from . import fire_danger as fd
        self.assertEqual(fd._calibration_doc(None)["kind"], "absolute")
        d = fd._calibration_doc(self._breaks(2))
        self.assertEqual(d["kind"], "climatological")
        self.assertEqual(d["gate_fwi"], fd.REL_GATE_FWI)
        self.assertEqual(d["held_out"], list(fd.CLIM_HOLDOUT))

    def test_a_decade_is_asked_for(self):
        from . import fire_danger as fd
        lo, hi = fd.CLIM_YEARS
        self.assertGreaterEqual(hi - lo + 1, 10,
                                "a monthly 95th percentile needs years, not seasons")
