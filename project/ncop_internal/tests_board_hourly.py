"""The 3-hourly series behind the board's rolling 24 / 48 / 72 hour windows.

A day is the wrong unit inside a window that may be shorter than one, so those windows are
played three hours at a time. Three things about that are worth failing a build over.

THE STEP IS THE MODEL'S, NOT A PREFERENCE. ECMWF publishes the open IFS at steps 0-144 h by 3,
then by 6. Every rolling window ends at or before 72 h, so the whole series sits inside the
3-hourly part. Anything finer would interpolate between published steps and draw a curve ECMWF
never issued - which for a warning system is inventing a forecast.

NO THRESHOLD IS INVENTED. Each lane keeps the bounds and the area-share rule it already uses on
the daily board; only the window the value is read over changes. That is sound for a lane whose
bands are an intensity (a gale is 62 km/h over three hours as over a day) and NOT sound for a
lane whose bands are millimetres in a DAY, so rain and snow are graded on a rolling 24 hour
total instead. The test below checks the split is still drawn in the right place.

THE SERIES REACHES THE WHOLE WINDOW. The window is 72 h FROM NOW and the run is already hours
old when the board is read, so a series that stopped at lead 72 would stop short of its own
window.
"""
import io
import os
from datetime import datetime, timedelta, timezone
from unittest import mock

import numpy as np

from django.test import SimpleTestCase

from . import board_hourly as bh
from . import district_reports as dr

_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                   "frontend", "src", "modules", "decision-board.js")


class TheThreeHourlySeries(SimpleTestCase):

    def test_the_step_is_the_runs_own_publishing_step(self):
        self.assertEqual(bh.STEP_H, 3, "the IFS publishes 3-hourly to 144 h; a finer step is "
                                       "interpolation, not forecast")
        self.assertTrue(all(h % 3 == 0 for h in bh.STEPS))
        self.assertEqual(bh.STEPS[0], 3)

    def test_the_series_outlasts_the_longest_window_plus_the_age_of_a_run(self):
        """72 h from NOW, read off a run that may be 12 h old, needs 84 h of series. The whole
        series must also stay inside the 3-hourly part of the forecast, which ends at 144 h."""
        self.assertGreaterEqual(bh.MAX_H, 72 + 12)
        self.assertLessEqual(bh.MAX_H, 144)
        self.assertEqual(bh.STEPS[-1], bh.MAX_H)

    def test_intensity_lanes_are_read_at_the_step_and_accumulation_lanes_are_rolled(self):
        """The split is the whole honesty argument: a band in km/h or degC carries no duration
        and transfers to a 3 hour window unchanged; a band in mm PER DAY does not."""
        self.assertEqual({h for h, c in bh.LANES.items() if c["kind"] == "step"},
                         {"cold", "wind", "storm", "heat"})
        self.assertEqual({h for h, c in bh.LANES.items() if c["kind"] == "roll"},
                         {"rain", "snow"})
        self.assertEqual({h for h, c in bh.LANES.items() if c["kind"] == "gate"},
                         {"fog"}, "a gate lane is graded by its hazard module, not by a band")
        self.assertEqual({h for h, c in bh.LANES.items() if c["kind"] == "series"},
                         {"dust"}, "a series lane is an already-fetched feed, not Earth Engine")
        self.assertEqual(bh.ROLL_H, 24, "the rolling window must be the window the bands are "
                                        "published for, or the bands stop meaning what they say")

    def test_every_lane_grades_on_the_boards_own_published_bounds(self):
        """Nothing new is calibrated here. Each lane names a spec that already exists in
        district_reports, and takes its bounds from it unchanged."""
        for h, cfg in bh.LANES.items():
            if cfg["kind"] in ("gate", "series"):
                # A gate lane grades on a humidity gate plus published index classes, not on a
                # sequence of edges over one number, so it names no district_reports spec. Its
                # own "nothing new is calibrated" guarantee is asserted in TheFogLane below.
                self.assertIsNone(cfg["spec"], f"{h}: this kind must not claim a band spec")
                continue
            spec = getattr(dr, cfg["spec"], None)
            self.assertIsNotNone(spec, f"{h}: {cfg['spec']} is not a district_reports spec")
            self.assertTrue(spec.get("bounds"), f"{h}: no bounds to grade on")
            self.assertEqual(bh._spec(cfg["spec"])["bounds"], spec["bounds"],
                             f"{h}: the sub-daily read has drifted off the published bounds")
            self.assertEqual(bh._spec(cfg["spec"]).get("cold"), spec.get("cold"))

    def test_the_exposure_rollups_are_dropped_and_only_those(self):
        """`frame_record` counts people and assets per level when a spec asks it to. That is
        worth doing once a day and not 32 times over for a slider; everything that decides a
        LEVEL has to survive."""
        s = bh._spec("RAIN")
        self.assertIsNone(s["exposure_from"])
        for k in ("bounds", "unit", "value"):
            self.assertEqual(s[k], dr.RAIN[k])

    def test_it_publishes_no_hazard_of_its_own(self):
        """It is the board's existing lanes on a shorter window, from the same run and the same
        bands. A SOURCE_IDS here would claim a lane the board does not report."""
        self.assertFalse(hasattr(bh, "SOURCE_IDS"))

    def test_a_rolling_window_that_predates_the_run_is_marked_not_guessed(self):
        inc_cur = [__import__("numpy").full((2, 2), 1.0) for _ in range(4)]
        inc_prev = [__import__("numpy").full((2, 2), 10.0) for _ in range(8)]
        vals, blended = bh._roll(inc_cur, inc_prev)
        # 8 chunks make a 24 h window; only the 8th step is wholly inside this run
        self.assertEqual(blended, [True, True, True, True])
        # step 0 takes 1 chunk of this run and the last 7 of the previous one
        self.assertAlmostEqual(float(vals[0][0, 0]), 1 * 1.0 + 7 * 10.0)
        self.assertAlmostEqual(float(vals[3][0, 0]), 4 * 1.0 + 4 * 10.0)

    def test_a_window_wholly_inside_the_run_borrows_nothing(self):
        import numpy as np
        inc_cur = [np.full((2, 2), 2.0) for _ in range(12)]
        inc_prev = [np.full((2, 2), 99.0) for _ in range(8)]
        vals, blended = bh._roll(inc_cur, inc_prev)
        self.assertFalse(any(blended[7:]), "a full 24 h of this run must not reach for another")
        self.assertAlmostEqual(float(vals[11][0, 0]), 8 * 2.0)


class TheBoardPlaysTheHourWindowsInSteps(SimpleTestCase):
    """The browser half: the rolling windows walk steps, the calendar windows still walk days."""

    def setUp(self):
        self.js = io.open(_JS, encoding="utf-8").read()

    def test_only_a_rolling_window_switches_to_steps(self):
        self.assertIn("#hourMode() { return !!(this.#ui.winH && this.#hourly && this.#hourSteps().length > 1); }",
                      self.js)

    def test_the_series_is_fetched_only_when_an_hour_window_is_picked(self):
        """About 260 kB and ~10 s of Earth Engine. The calendar windows must not pay for it."""
        self.assertIn('if (this.#hourState === "idle") this.#loadHourly();', self.js)
        self.assertIn("async #loadHourly() {", self.js)
        self.assertIn("hourly/`, { credentials: \"same-origin\" }", self.js)

    def test_a_step_only_colours_the_map_through_the_lanes_that_have_one(self):
        """Lanes with no sub-daily series keep the level of the DAY the step falls in, rather
        than vanishing from the map or repeating a day's level as if it were sub-daily."""
        self.assertIn("if (H.lanes[e.h]) continue;", self.js)
        self.assertIn("(e.day ?? 0) === dayK", self.js)

    def test_the_levels_are_matched_by_district_name(self):
        """The series carries its own district list; matching by position would shift every
        level by one district the day either order changed."""
        self.assertIn("#hourIdx() {", self.js)
        self.assertIn("(this.#hourly?.districts || []).map((n, i) => [n, i])", self.js)

    def test_leaving_an_hour_window_puts_the_board_back_on_days(self):
        self.assertIn('{ this.#ui.winH = null; this.#ui.win = Number(v); this.#ui.mapStep = null; }',
                      self.js)


class TheFogLane(SimpleTestCase):
    """Fog is the lane that gains most from a step, because its DAILY value is already only
    two steps: the daily lane reads the index at 00 and 03 UTC - local dawn - and keeps the
    lowest, since radiation fog forms overnight. A three-hourly series shows fog forming,
    holding and clearing, which is the question a control room actually asks (when does the
    M-2 reopen), not whether the day was foggy."""

    def _fake_grids(self, n, fsi, rh):
        return [object()] * n * 0 + [fsi] * n + [rh] * n

    def test_the_lane_is_graded_by_hazard_fogs_own_rule_not_a_second_copy(self):
        """The whole point of the gate kind. If this ever stops delegating, the hourly fog
        level and the daily fog level can disagree about the same air."""
        from . import hazard_fog as hfog
        seen = []

        def spy(fsi_px, rh_px):
            seen.append((fsi_px, rh_px))
            return (np.zeros(1, np.int16), None, None, np.array([40.0], np.float32), None)

        with mock.patch.object(hfog, "district_levels", side_effect=spy), \
             mock.patch.object(dr, "pixel_values", lambda g, idx: g), \
             mock.patch.object(dr, "raster", lambda: {"starts": np.array([0])}):
            out = bh._fog_lane(bh.LANES["fog"], self._fake_grids(len(bh.STEPS),
                                                                 np.array([40.0], np.float32),
                                                                 np.array([96.0], np.float32)),
                               None, [False] * len(bh.STEPS))
        self.assertEqual(len(seen), len(bh.STEPS), "one grading call per step")
        self.assertEqual(len(out["levels"]), len(bh.STEPS))

    def test_the_published_thresholds_are_hazard_fogs_constants(self):
        """Nothing new is calibrated here either - the gate and the class edges are read from
        hazard_fog at call time, never restated as literals in this module."""
        from . import hazard_fog as hfog
        with mock.patch.object(hfog, "district_levels",
                               return_value=(np.zeros(1, np.int16), None, None,
                                             np.array([40.0], np.float32), None)), \
             mock.patch.object(dr, "pixel_values", lambda g, idx: g), \
             mock.patch.object(dr, "raster", lambda: {"starts": np.array([0])}):
            out = bh._fog_lane(bh.LANES["fog"], self._fake_grids(len(bh.STEPS),
                                                                 np.array([40.0], np.float32),
                                                                 np.array([96.0], np.float32)),
                               None, [False] * len(bh.STEPS))
        self.assertEqual(out["thresholds"], {"high": hfog.FSI_HIGH,
                                             "moderate": hfog.FSI_MODERATE,
                                             "rh_gate": hfog.RH_GATE})

    def test_lower_is_worse_is_declared(self):
        """A low FSI is the dangerous end. A board that read this lane like rain would colour
        the clearest air as the worst."""
        from . import hazard_fog as hfog
        with mock.patch.object(hfog, "district_levels",
                               return_value=(np.zeros(1, np.int16), None, None,
                                             np.array([40.0], np.float32), None)), \
             mock.patch.object(dr, "pixel_values", lambda g, idx: g), \
             mock.patch.object(dr, "raster", lambda: {"starts": np.array([0])}):
            out = bh._fog_lane(bh.LANES["fog"], self._fake_grids(len(bh.STEPS),
                                                                 np.array([40.0], np.float32),
                                                                 np.array([96.0], np.float32)),
                               None, [False] * len(bh.STEPS))
        self.assertIs(out["cold"], True)
        self.assertEqual(out["unit"], "FSI")
        self.assertIsNone(out["bounds"], "a gate lane has no band edges to publish")

    def test_the_index_is_built_from_instantaneous_fields_only(self):
        """Why fog CAN be stepped at all: every term of FSI = 4*T_sfc - 2*(T_850 + Td_sfc) +
        W_850 is an instantaneous field, so the dawn restriction on the daily lane is a
        meteorological choice about when radiation fog forms, not a limit of the data."""
        from . import hazard_fog as hfog
        import inspect
        src = inspect.getsource(hfog.step_fsi_rh)
        for band in ("temperature_2m_sfc", "dewpoint_temperature_2m_sfc", "temperature_pl850",
                     "u_component_of_wind_pl850", "v_component_of_wind_pl850"):
            self.assertIn(band, src)
        for accumulated in ("total_precipitation", "_last_3h", "_last_6h"):
            self.assertNotIn(accumulated, src,
                             "an accumulated field cannot be read at an instant")

    def test_observations_are_not_spliced_into_the_forecast_series(self):
        """Station visibility is a measurement of the PAST; the series is one run's forecast.
        Splicing them would present a seam as a single curve."""
        import inspect
        src = inspect.getsource(bh._fog_lane) + inspect.getsource(bh._bands)
        self.assertNotIn("observed", src)
        self.assertNotIn("station", src)


class TheDustLane(SimpleTestCase):
    """Dust is the only lane that touches Earth Engine not at all. CAMS already arrives from
    Open-Meteo as an hourly series per district centroid - NCOP was fetching it and then
    averaging it into whole days. Nothing new is requested."""

    def test_the_bounds_are_board_dusts_own(self):
        """Nothing new is calibrated here: the WHO-derived edges are read from board_dust."""
        from . import board_dust as bd
        self.assertEqual(bh.LANES["dust"]["kind"], "series")
        self.assertIsNone(bh.LANES["dust"]["spec"])
        with mock.patch.object(bd, "forecast", return_value=("ok", {"rolling": {}})):
            out = bh._series_lane(bh.LANES["dust"], datetime(2026, 12, 28, 12, tzinfo=timezone.utc), 3)
        self.assertEqual(out["bounds"], list(bd.BOUNDS))
        self.assertEqual(out["roll_h"], bd.ROLL_H)

    def test_the_window_is_the_one_the_bounds_are_published_over(self):
        """WHO's PM10 figures are 24-HOUR guidelines. A single hour graded against them would
        over-read a passing dust front by a wide margin."""
        from . import board_dust as bd
        self.assertEqual(bd.ROLL_H, 24)

    def test_a_rolling_mean_needs_a_full_window_and_a_gap_breaks_it(self):
        """A short window is not published at all rather than averaged up from fewer hours -
        the same rule MIN_HOURS_FOR_A_DAY already applies to whole days."""
        from . import board_dust as bd
        times = [f"2026-12-28T{h:02d}:00" for h in range(24)] + ["2026-12-29T00:00"]
        vals = [100.0] * 25
        got = bd.rolling_means({"hourly": {"time": times, "dust": vals}})
        self.assertNotIn("2026-12-28T22:00", got, "a window of 23 hours must not be published")
        self.assertIn("2026-12-28T23:00", got)
        self.assertAlmostEqual(got["2026-12-28T23:00"], 100.0)
        # A hole in the series breaks the window instead of bridging it.
        vals2 = list(vals)
        vals2[5] = None
        got2 = bd.rolling_means({"hourly": {"time": times, "dust": vals2}})
        self.assertNotIn("2026-12-28T23:00", got2)

    def test_the_rolling_mean_is_actually_a_mean_of_the_window(self):
        from . import board_dust as bd
        times = [f"2026-12-28T{h:02d}:00" for h in range(24)]
        vals = [0.0] * 12 + [200.0] * 12
        got = bd.rolling_means({"hourly": {"time": times, "dust": vals}})
        self.assertAlmostEqual(got["2026-12-28T23:00"], 100.0)

    def test_steps_are_matched_on_pakistan_local_time(self):
        """Open-Meteo returns this feed in Asia/Karachi (timezone=Asia/Karachi), so a step's
        UTC wall clock has to be converted before it can be looked up."""
        from . import board_dust as bd
        run = datetime(2026, 12, 28, 12, tzinfo=timezone.utc)        # 17:00 PKT
        want = (run + timedelta(hours=bh.STEPS[0])).astimezone(bd.PKT).strftime("%Y-%m-%dT%H:00")
        with mock.patch.object(bd, "forecast",
                               return_value=("ok", {"rolling": {0: {want: 500.0}}})):
            out = bh._series_lane(bh.LANES["dust"], run, 2)
        self.assertEqual(out["values"][0][0], 500.0)
        self.assertEqual(out["levels"][0][0], bd.level_of(500.0))

    def test_a_step_past_the_end_of_the_feed_is_missing_not_carried_forward(self):
        """CAMS dust reaches about four days. A later step is reported empty rather than
        repeating the last hour that had a value, which would invent a forecast."""
        from . import board_dust as bd
        with mock.patch.object(bd, "forecast", return_value=("ok", {"rolling": {0: {}}})):
            out = bh._series_lane(bh.LANES["dust"], datetime(2026, 12, 28, 12, tzinfo=timezone.utc), 2)
        self.assertTrue(all(v is None for step in out["values"] for v in step))
        self.assertTrue(all(l == 0 for step in out["levels"] for l in step))

    def test_a_dead_feed_raises_so_the_lane_is_marked_not_silently_zero(self):
        from . import board_dust as bd
        with mock.patch.object(bd, "forecast", return_value=("unavailable", {"error": "no"})):
            with self.assertRaises(RuntimeError):
                bh._series_lane(bh.LANES["dust"], datetime(2026, 12, 28, 12, tzinfo=timezone.utc), 2)


class TheSeriesOnlySendsWhatTheBoardReads(SimpleTestCase):
    """MEASURED 29 December 2026 on the live run: `values` was 183,974 bytes of a 275,788 byte
    payload - 66.7% - and no consumer in frontend/ reads it. Every one of them reads `levels`
    only (decision-board.js's player and #hourSplit, board-reports.js's hourRanges). This
    endpoint is polled every ten minutes by every operator, which is the same reason the series
    is kept off the board document in the first place."""

    DOC = {"run": "r", "step_h": 3,
           "lanes": {"cold": {"basis": "b", "unit": "C", "levels": [[1, 2]], "values": [[3.5, 4.5]]},
                     "fog": {"basis": "b", "unit": "FSI", "levels": [[0, 1]], "values": [[40.0, 20.0]]}}}

    def test_the_values_come_off(self):
        slim = bh.without_values(self.DOC)
        for lane in slim["lanes"].values():
            self.assertNotIn("values", lane)

    def test_everything_that_is_read_stays(self):
        slim = bh.without_values(self.DOC)
        self.assertEqual(slim["lanes"]["cold"]["levels"], [[1, 2]])
        self.assertEqual(slim["lanes"]["fog"]["unit"], "FSI")
        self.assertEqual(slim["run"], "r")
        self.assertEqual(set(slim["lanes"]), set(self.DOC["lanes"]))

    def test_the_cache_is_not_mutated(self):
        """The doc handed in is the CACHED one. Stripping it in place would empty the cache for
        every later request, including one that asked for the values."""
        bh.without_values(self.DOC)
        self.assertIn("values", self.DOC["lanes"]["cold"])

    def test_the_levels_are_shared_not_copied(self):
        """A deep copy would hand back the memory the strip just saved."""
        slim = bh.without_values(self.DOC)
        self.assertIs(slim["lanes"]["cold"]["levels"], self.DOC["lanes"]["cold"]["levels"])

    def test_it_survives_a_doc_with_no_lanes_at_all(self):
        self.assertEqual(bh.without_values({"run": "r"})["lanes"], {})
