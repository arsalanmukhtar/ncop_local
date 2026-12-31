"""The dust lane: the bands, why they are absolute, and what the feed cannot reach."""
from datetime import date, timedelta

from django.test import SimpleTestCase

from . import board_dust as bd
from . import decision_board as db


def doc(values_by_district, start=None):
    """A forecast doc shaped like board_dust.forecast()'s, from {district: [day means]}."""
    d0 = start or date(2026, 12, 21)
    return {"by_district": {i: {(d0 + timedelta(days=k)).isoformat(): v
                                for k, v in enumerate(vals)}
                            for i, vals in values_by_district.items()},
            "n": len(values_by_district), "fetched_at": "2026-12-21T00:00:00+00:00"}


class TheBandsAreTheWhoFiguresWhereWhoHasThem(SimpleTestCase):
    def test_the_first_two_edges_are_whos_own_pm10_numbers(self):
        self.assertEqual(bd.BOUNDS[0], 45.0, "WHO 2021 PM10 24-hour AQG level")
        self.assertEqual(bd.BOUNDS[1], 150.0, "WHO 2021 PM10 24-hour Interim Target 1")

    def test_the_bands_only_ever_go_up(self):
        self.assertEqual(bd.BOUNDS, sorted(bd.BOUNDS))

    def test_each_band_gives_the_level_it_should(self):
        self.assertEqual(bd.level_of(10), 0)
        self.assertEqual(bd.level_of(44.9), 0)
        self.assertEqual(bd.level_of(45), 1)
        self.assertEqual(bd.level_of(149), 1)
        self.assertEqual(bd.level_of(150), 2)
        self.assertEqual(bd.level_of(349), 2)
        self.assertEqual(bd.level_of(350), 3)
        self.assertEqual(bd.level_of(700), 4)
        self.assertEqual(bd.level_of(2400), 4)

    def test_clean_air_raises_nothing(self):
        out, _rows = bd.entries("ok", doc({0: [5, 10, 20]}), today=date(2026, 12, 21))
        self.assertEqual(out, [])


class TheDayMeanIsTheStatisticTheGuidelineUses(SimpleTestCase):
    def test_a_part_day_is_dropped_rather_than_averaged_up(self):
        """Measured: CAMS dust leaves the fifth day part-filled. Averaging 18 hours and calling it
        a day would read whatever those 18 hours happened to be."""
        block = {"hourly": {"time": [f"2026-12-21T{h:02d}:00" for h in range(24)]
                                    + [f"2026-12-22T{h:02d}:00" for h in range(10)],
                            "dust": [100] * 24 + [900] * 10}}
        means = bd._day_means(block)
        self.assertIn("2026-12-21", means)
        self.assertNotIn("2026-12-22", means, "10 hours is not a day")
        self.assertAlmostEqual(means["2026-12-21"], 100.0)

    def test_missing_hours_do_not_count_as_zero(self):
        block = {"hourly": {"time": [f"2026-12-21T{h:02d}:00" for h in range(24)],
                            "dust": [200] * 20 + [None] * 4}}
        means = bd._day_means(block)
        self.assertAlmostEqual(means["2026-12-21"], 200.0,
                               msg="a null hour is absent, not clean air")

    def test_the_whole_day_threshold_is_stated(self):
        self.assertGreaterEqual(bd.MIN_HOURS_FOR_A_DAY, 20)
        self.assertLessEqual(bd.MIN_HOURS_FOR_A_DAY, 24)


class TheLeadIsCountedFromTheBoardsOwnToday(SimpleTestCase):
    def test_days_become_leads(self):
        out, _rows = bd.entries("ok", doc({3: [500, 500, 500]}), today=date(2026, 12, 21))
        self.assertEqual(sorted(e["day"] for _i, e in out), [0, 1, 2])

    def test_a_day_already_past_is_dropped(self):
        out, _rows = bd.entries("ok", doc({3: [500, 500]}, start=date(2026, 12, 19)),
                                today=date(2026, 12, 21))
        self.assertEqual(out, [], "yesterday's dust is not a forecast")

    def test_the_district_index_is_carried_through(self):
        out, _rows = bd.entries("ok", doc({7: [800]}), today=date(2026, 12, 21))
        self.assertEqual([i for i, _e in out], [7])


class ItFailsWithoutTakingTheBoardWithIt(SimpleTestCase):
    def test_an_unavailable_feed_raises_nothing_but_still_reports(self):
        out, rows = bd.entries("unavailable", {"error": "timed out"})
        self.assertEqual(out, [])
        self.assertEqual(rows[0]["state"], "unavailable")
        self.assertIn("timed out", rows[0]["detail"])

    def test_the_source_row_is_always_present(self):
        for state in ("ok", "unavailable", "preparing"):
            _out, rows = bd.entries(state, doc({0: [500]}))
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["id"], "dust")

    def test_the_declared_source_ids_are_the_ones_emitted(self):
        _out, rows = bd.entries("ok", doc({0: [500]}), today=date(2026, 12, 21))
        self.assertEqual({r["id"] for r in rows}, set(bd.SOURCE_IDS))


class TheLaneIsWiredInHonestly(SimpleTestCase):
    def test_it_is_declared_everywhere_it_has_to_be(self):
        self.assertIn("dust", db.HAZARDS)
        self.assertIn("dust", db.HAZARD_SOURCES)
        self.assertIn("dust", db.MAPPINGS)

    def test_no_cap_is_invented_for_it(self):
        """CAMS dust carries about four whole days. A published cap of six or seven would claim a
        reach the feed does not have, so the lane is left unlisted and keeps the default week."""
        self.assertNotIn("dust", db.HAZARD_HORIZON)
        self.assertEqual(db.hazard_horizon("dust"), db.LEVEL_HORIZON_DEFAULT)

    def test_it_is_not_threaded_through_the_aqi_pollutant_dict(self):
        """Dust has no AQI breakpoint; putting it in aqi_watch's pollutant dictionary would feed
        the AQI calculation something it cannot grade."""
        from . import aqi_watch
        self.assertNotIn("dust", aqi_watch._CAMS_VARS)

    def test_it_asks_for_one_variable_only(self):
        self.assertEqual(bd.VAR, "dust")


class TheGriddedDustForecastWasAuditedAndNotAdoptedTests(SimpleTestCase):
    """Item 11 asked for WMO SDS-WAS dust optical depth to 72 h. It was measured and refused.

    Not because a gridded dust forecast is a bad idea - because the board already has one, with a
    longer published reach than SDS-WAS offers, on the stack it already runs on. What it does NOT
    have is any reason to put a column-integral quantity on the same ladder as a surface
    concentration, and this pins the statement so it cannot be quietly softened into adoption.
    """

    def _limits(self):
        from ncop_internal import board_method as bm
        for g in bm.CATALOG:
            if g.get("group") == "Blowing dust":
                return " ".join(r.get("limits", "") for r in g["rows"])
        self.fail("no Blowing dust group in the method table")

    def test_the_existing_gridded_dust_layer_is_named(self):
        from ncop_internal import ews_layers as ews
        self.assertIn("dust", ews.CAMS)
        self.assertEqual(ews.CAMS["dust"]["bands"],
                         ["dust_aerosol_optical_depth_at_550nm_surface"])
        self.assertEqual(ews.CAMS["dust"]["unit"], "AOD")

    def test_the_method_row_says_the_board_already_had_one(self):
        self.assertIn("the board already had one", self._limits())

    def test_it_states_why_the_grid_is_not_on_the_ladder(self):
        t = self._limits()
        self.assertIn("COLUMN", t)
        self.assertIn("SURFACE", t)
        self.assertIn("passing overhead", t)

    def test_it_publishes_the_measured_run_age_rather_than_a_claimed_horizon(self):
        t = self._limits()
        self.assertIn("2026-12-29", t)
        self.assertIn("50 hours old", t)
        self.assertIn("three frames", t)

    def test_the_lane_still_reaches_further_than_the_grid(self):
        from ncop_internal import board_dust as bd
        from ncop_internal import ews_layers as ews
        self.assertGreater(bd.DAYS, ews.CAMS_DAYS,
                           "if the grid ever outreaches the lane, this audit needs redoing")

    def test_the_lane_takes_no_earth_engine_call(self):
        """The dust lane costs one keyless HTTP request. Reading the grid would add an EE call."""
        import inspect
        from ncop_internal import board_dust as bd
        src = inspect.getsource(bd)
        for marker in ("ee.Image", "ee.ImageCollection", "computePixels", "_ee("):
            self.assertNotIn(marker, src)
