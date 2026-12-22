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
        self.assertEqual(bh.ROLL_H, 24, "the rolling window must be the window the bands are "
                                        "published for, or the bands stop meaning what they say")

    def test_every_lane_grades_on_the_boards_own_published_bounds(self):
        """Nothing new is calibrated here. Each lane names a spec that already exists in
        district_reports, and takes its bounds from it unchanged."""
        for h, cfg in bh.LANES.items():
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
