"""Pakistan's coast: rough seas, and the sea pushing up into the Indus delta.

WHY THIS EXISTS
---------------
The Decision Board watched sixteen hazards and not one of them was coastal, although
Pakistan has about 1,050 km of coastline and the Karachi divisions alone hold roughly
24 million people. Two conditions were added because they can be measured today, from
feeds NCOP already has or that cost nothing:

  ROUGH SEAS   Open-Meteo Marine wave forecast. All eight offshore points come back in
               ONE request (measured 9 Dec 2026), so the whole lane costs one HTTP call.
  INTRUSION    Kotri barrage outflow, already fetched twice a day for the flood lane.
               Measured 9 Dec 2026 06:00 PKT: inflow 7,755 cusecs falling, OUTFLOW ZERO.

THE SEA STATE BANDS ARE NOT INVENTED
------------------------------------
They are the WMO sea state code, WMO-No. 306 Manual on Codes Vol. I.1, Code table 3700 -
the same manual NCOP already cites for the precipitation-type table:
    slight 0.5-1.25 m · moderate 1.25-2.5 · rough 2.5-4 · very rough 4-6 · high 6-9
NCOP's ladder is pinned straight onto those boundaries. Sea state 4 upward is where small
craft are at risk, and most of Pakistan's fishing fleet is small craft.

THE DELTA REQUIREMENT IS DISPUTED, AND THE CODE HAS TO SAY SO
-------------------------------------------------------------
The 1991 Water Apportionment Accord recognises a need for minimum escapages below Kotri
but FIXES NO NUMBER. The widely-quoted "10 MAF" is the Sindh position, not Accord text.
Published estimates of what the delta needs run from 8.7 MAF/yr (the 2005 escapages study)
through 10 (Sindh / IPOE) to 35 (IUCN Pakistan). So the module uses 10 MAF as a BENCHMARK
and names it as disputed in its own wording; these tests pin that wording, because quietly
presenting a contested figure as an approved limit is the failure mode that matters here.

WHAT WAS MEASURED AND DELIBERATELY NOT BUILT
--------------------------------------------
  CYCLONE GENESIS FROM SST. Sea-surface temperature off Pakistan measured 26.91 deg C on
    6 Dec 2026 - already above the ~26.5 deg C genesis threshold, in midwinter. A level
    driven by SST would read Warning nearly every day of the year and warn of nothing, so
    SST is shown on the map and given no chip.
  HYCOM SALINITY. Newest image 2024-09-05: 825 days stale. Rejected.
  SEA LEVEL RISE AS A CHIP. ~1.1 mm/yr long-term at Karachi, 3.6 mm/yr by satellite. A
    decades-long trend cannot be said on a twice-daily 0-4 ladder; it is on the map instead.
"""

from datetime import date
from unittest import mock

from django.test import SimpleTestCase

from . import board_coastal as bc


class TheSeaStateBands(SimpleTestCase):
    """The ladder is the WMO code, not a local invention."""

    def test_the_bounds_are_the_wmo_sea_state_boundaries(self):
        self.assertEqual(bc.SEA_STATE_BOUNDS, [1.25, 2.5, 4.0, 6.0])

    def test_there_is_one_band_name_and_one_meaning_for_every_level(self):
        self.assertEqual(len(bc.SEA_STATE_WORD), 5)
        self.assertEqual(len(bc.SEA_STATE_WHAT), 5)

    def test_normal_carries_no_advice_because_nothing_is_wrong(self):
        self.assertEqual(bc.SEA_STATE_WHAT[0], "")

    def test_every_level_that_fires_names_its_wmo_sea_state_number(self):
        for lvl in range(1, 5):
            self.assertIn("WMO sea state", bc.SEA_STATE_WHAT[lvl])

    def test_every_level_that_fires_says_who_should_do_what(self):
        for lvl in range(1, 5):
            self.assertRegex(bc.SEA_STATE_WHAT[lvl].lower(),
                             r"boat|craft|vessel|harbour|shore|fleet|jetty")

    def test_small_craft_are_named_because_that_is_pakistans_fleet(self):
        self.assertIn("small craft", bc.SEA_STATE_WHAT[2].lower())


class LevelFromWaveHeight(SimpleTestCase):
    """Wave height in metres -> 0-4, on the WMO boundaries."""

    def test_a_calm_sea_is_normal(self):
        self.assertEqual(bc.sea_state_level(0.3), 0)

    def test_a_slight_sea_is_still_normal(self):
        self.assertEqual(bc.sea_state_level(1.2), 0)

    def test_moderate_opens_at_exactly_1_25_m(self):
        self.assertEqual(bc.sea_state_level(1.25), 1)
        self.assertEqual(bc.sea_state_level(1.24), 0)

    def test_rough_opens_at_exactly_2_5_m(self):
        self.assertEqual(bc.sea_state_level(2.5), 2)
        self.assertEqual(bc.sea_state_level(2.49), 1)

    def test_very_rough_opens_at_exactly_4_m(self):
        self.assertEqual(bc.sea_state_level(4.0), 3)
        self.assertEqual(bc.sea_state_level(3.99), 2)

    def test_high_sea_opens_at_exactly_6_m(self):
        self.assertEqual(bc.sea_state_level(6.0), 4)
        self.assertEqual(bc.sea_state_level(5.99), 3)

    def test_a_cyclone_sea_cannot_go_past_the_top_of_the_ladder(self):
        self.assertEqual(bc.sea_state_level(14.0), 4)

    def test_no_reading_is_not_a_calm_sea(self):
        self.assertIsNone(bc.sea_state_level(None))

    def test_the_december_readings_measured_offshore_all_sit_at_normal_or_watch(self):
        # Every value returned on 9 Dec 2026 across the eight points.
        for h in (0.2, 0.34, 0.44, 0.54, 0.7, 0.98, 1.1, 1.16, 1.3, 1.32):
            self.assertLessEqual(bc.sea_state_level(h), 1)


class LevelFromKotriOutflow(SimpleTestCase):
    """How much the Indus is passing to the sea -> 0-4."""

    WET, DRY = 8, 12                       # a monsoon month and a dry-season month

    def test_the_benchmark_is_ten_maf_a_year_expressed_as_a_steady_flow(self):
        # 10e6 acre-feet x 43,560 ft3 / 31,536,000 s
        self.assertEqual(bc.KOTRI_BENCHMARK_CUSECS, 13_813)

    def test_meeting_the_benchmark_is_normal(self):
        self.assertEqual(bc.intrusion_level(20_000, self.WET), 0)

    def test_below_the_benchmark_opens_a_watch(self):
        self.assertEqual(bc.intrusion_level(13_000, self.WET), 1)

    def test_under_five_thousand_cusecs_is_an_advisory(self):
        self.assertEqual(bc.intrusion_level(4_000, self.WET), 2)

    def test_under_a_thousand_cusecs_is_a_warning(self):
        self.assertEqual(bc.intrusion_level(500, self.WET), 3)

    def test_passing_nothing_in_the_monsoon_is_severe(self):
        self.assertEqual(bc.intrusion_level(0, self.WET), 4)

    def test_passing_nothing_in_the_dry_season_is_held_at_advisory(self):
        # Barrages routinely pass nothing downstream in winter; flood_ews says so in as many
        # words. That is a real driver of intrusion but not an emergency of that day.
        self.assertEqual(bc.intrusion_level(0, self.DRY), bc.DRY_CAP)

    def test_the_dry_season_cap_never_invents_a_level_where_there_was_none(self):
        self.assertEqual(bc.intrusion_level(20_000, self.DRY), 0)

    def test_the_cap_only_lowers_and_never_raises(self):
        for flow in (0, 500, 4_000, 13_000, 20_000):
            self.assertLessEqual(bc.intrusion_level(flow, self.DRY),
                                 bc.intrusion_level(flow, self.WET))

    def test_a_barrage_that_did_not_report_is_not_a_full_river(self):
        self.assertIsNone(bc.intrusion_level(None, self.WET))

    def test_the_whole_dry_season_is_capped_not_just_one_month(self):
        for m in bc.DRY_MONTHS:
            self.assertEqual(bc.intrusion_level(0, m), bc.DRY_CAP)

    def test_the_monsoon_months_are_not_capped(self):
        for m in (6, 7, 8, 9, 10):
            self.assertNotIn(m, bc.DRY_MONTHS)
            self.assertEqual(bc.intrusion_level(0, m), 4)


class TheOffshorePoints(SimpleTestCase):
    """Eight points, each checked against the real feed before being written down."""

    def test_there_are_eight_of_them(self):
        self.assertEqual(len(bc.COAST), 8)

    def test_every_point_lies_in_pakistans_coastal_water(self):
        for place, lon, lat, names in bc.COAST:
            self.assertTrue(61.0 <= lon <= 69.0, f"{place} longitude {lon} is off Pakistan")
            self.assertTrue(23.5 <= lat <= 25.5, f"{place} latitude {lat} is off Pakistan")

    def test_every_point_speaks_for_at_least_one_district(self):
        for place, lon, lat, names in bc.COAST:
            self.assertTrue(names, f"{place} serves no district")

    def test_the_districts_named_are_the_ones_that_front_the_sea(self):
        served = {n for _, _, _, names in bc.COAST for n in names}
        self.assertEqual(served, {"Gwadar", "Lasbela", "Hub", "Keamari", "West Karachi",
                                  "South Karachi", "Korangi", "Malir", "Thatta", "Sujawal", "Badin"})

    def test_districts_that_do_not_touch_the_sea_are_left_out(self):
        # These appear south of 25.6 N in a bounding-box test but do not reach water.
        served = {n for _, _, _, names in bc.COAST for n in names}
        for inland in ("Central Karachi", "East Karachi", "Kech", "Awaran", "Hyderabad",
                       "Mirpur Khas", "Umer Kot", "Sanghar", "Matiari", "Tando Allahyar",
                       "Tando Muhammad Khan", "Jamshoro"):
            self.assertNotIn(inland, served)


class TheDeltaDistricts(SimpleTestCase):

    def test_intrusion_is_reported_for_the_three_delta_districts(self):
        self.assertEqual(bc.DELTA, ["Thatta", "Sujawal", "Badin"])

    def test_districts_upstream_of_the_delta_are_not_included(self):
        # flood_ews.REACH["kotri"] lists Hyderabad and Jamshoro, but that list is about flood
        # ROUTING - a different question - and the sea does not reach them.
        for upstream in ("Hyderabad", "Jamshoro", "Tando Muhammad Khan"):
            self.assertNotIn(upstream, bc.DELTA)


class ReadingTheWaveForecast(SimpleTestCase):
    """sea_state() turns the marine feed into board entries."""

    def _feed(self, heights):
        day = ["2026-12-09", "2026-12-10", "2026-12-11", "2026-12-12",
               "2026-12-13", "2026-12-14", "2026-12-15"]
        return [{"daily": {"time": day, "wave_height_max": heights,
                           "swell_wave_height_max": [None if h is None else h * 0.8 for h in heights],
                           "wave_period_max": [9.0] * len(day)}} for _ in bc.COAST]

    def _run(self, heights, lead=lambda d: {"2026-12-09": 0, "2026-12-10": 1, "2026-12-11": 2,
                                            "2026-12-12": 3, "2026-12-13": 4, "2026-12-14": 5,
                                            "2026-12-15": 6}.get(d)):
        with mock.patch.object(bc, "_fetch", return_value=(self._feed(heights), None)):
            return bc.sea_state(lambda n: 7, lead)

    def test_a_calm_week_raises_nothing(self):
        got, row = self._run([0.4] * 7)
        self.assertEqual(got, [])
        self.assertEqual(row["state"], "ok")

    def test_a_rough_day_raises_an_entry_for_every_district_the_point_serves(self):
        got, row = self._run([3.0] + [0.4] * 6)
        served = sum(len(names) for _, _, _, names in bc.COAST)
        self.assertEqual(len(got), served)
        self.assertTrue(all(e["lvl"] == 2 for _, e in got))

    def test_entries_are_tagged_as_the_coastal_hazard(self):
        got, _ = self._run([3.0] + [0.4] * 6)
        self.assertTrue(all(e["h"] == "coastal" for _, e in got))

    def test_the_wave_height_and_its_unit_are_in_the_words(self):
        got, _ = self._run([3.0] + [0.4] * 6)
        self.assertIn("3.0 m", got[0][1]["v"])

    def test_the_words_say_where_the_waves_are(self):
        got, _ = self._run([3.0] + [0.4] * 6)
        self.assertIn("offshore at", got[0][1]["v"])

    def test_confidence_falls_as_the_forecast_reaches_further_out(self):
        near, _ = self._run([3.0] + [0.4] * 6)
        far, _ = self._run([0.4] * 6 + [3.0])
        self.assertGreater(near[0][1]["conf"], far[0][1]["conf"])

    def test_a_district_the_grid_does_not_know_is_skipped_not_guessed(self):
        with mock.patch.object(bc, "_fetch", return_value=(self._feed([3.0] * 7), None)):
            got, row = bc.sea_state(lambda n: None, lambda d: 0)
        self.assertEqual(got, [])
        self.assertEqual(row["state"], "ok")        # the feed was fine; placement was not

    def test_a_day_outside_the_window_is_dropped(self):
        got, _ = self._run([3.0] * 7, lead=lambda d: 99)
        self.assertEqual(got, [])

    def test_a_day_already_past_is_dropped(self):
        got, _ = self._run([3.0] * 7, lead=lambda d: -1)
        self.assertEqual(got, [])

    def test_a_missing_wave_height_is_skipped_rather_than_read_as_calm(self):
        got, _ = self._run([None] * 7)
        self.assertEqual(got, [])

    def test_the_status_row_says_it_was_one_request(self):
        _, row = self._run([0.4] * 7)
        self.assertIn("one request", row["detail"])

    def test_the_status_row_cites_the_wmo_code(self):
        _, row = self._run([0.4] * 7)
        self.assertIn("WMO", row["detail"])

    def test_a_feed_that_fails_is_unavailable_and_raises_nothing(self):
        with mock.patch.object(bc, "_fetch", return_value=(None, "Timeout: took too long")):
            got, row = bc.sea_state(lambda n: 7, lambda d: 0)
        self.assertEqual(got, [])
        self.assertEqual(row["state"], "unavailable")
        self.assertIn("Timeout", row["detail"])

    def test_a_short_reply_is_refused_rather_than_misaligned(self):
        # Points are matched to replies by position, so a reply with the wrong number of
        # blocks would put Gwadar's waves on Badin. It must be refused outright.
        with mock.patch.object(bc, "requests") as rq:
            rq.get.return_value = mock.Mock(raise_for_status=lambda: None,
                                            json=lambda: [{"daily": {}}] * 3)
            blocks, err = bc._fetch()
        self.assertIsNone(blocks)
        self.assertIn("got 3", err)


class ReadingTheBarrage(SimpleTestCase):
    """intrusion() turns the Kotri row into board entries."""

    def _row(self, outflow, inflow=7755.0, when="2026-12-09T06:00:00+05:00"):
        return {"kotri": {"outflow": outflow, "inflow": inflow, "trend": "Falling", "time": when}}

    def test_a_river_meeting_the_benchmark_raises_nothing(self):
        got, row = bc.intrusion(lambda n: 7, self._row(20_000), today=date(2026, 8, 1))
        self.assertEqual(got, [])
        self.assertEqual(row["state"], "ok")

    def test_zero_outflow_raises_all_three_delta_districts(self):
        got, row = bc.intrusion(lambda n: 7, self._row(0.0), today=date(2026, 12, 9))
        self.assertEqual(len(got), len(bc.DELTA))
        self.assertTrue(all(e["h"] == "intrusion" for _, e in got))

    def test_the_measured_december_reading_lands_on_advisory(self):
        got, _ = bc.intrusion(lambda n: 7, self._row(0.0), today=date(2026, 12, 9))
        self.assertTrue(all(e["lvl"] == 2 for _, e in got))

    def test_it_uses_the_barrages_own_reading_time_not_the_feeds_name(self):
        _, row = bc.intrusion(lambda n: 7, self._row(0.0), as_of="NCOP FFD feed",
                              today=date(2026, 12, 9))
        self.assertEqual(row["as_of"], "2026-12-09T06:00:00+05:00")

    def test_a_barrage_with_no_time_falls_back_to_the_feeds_stamp(self):
        rows = {"kotri": {"outflow": 0.0, "inflow": 1.0, "trend": "Falling"}}
        _, row = bc.intrusion(lambda n: 7, rows, as_of="2026-12-09", today=date(2026, 12, 9))
        self.assertEqual(row["as_of"], "2026-12-09")

    def test_a_barrage_that_did_not_report_is_unavailable_not_severe(self):
        got, row = bc.intrusion(lambda n: 7, {"kotri": {"inflow": 1.0}}, today=date(2026, 8, 1))
        self.assertEqual(got, [])
        self.assertEqual(row["state"], "unavailable")

    def test_a_missing_barrage_altogether_is_unavailable(self):
        got, row = bc.intrusion(lambda n: 7, {}, today=date(2026, 8, 1))
        self.assertEqual(got, [])
        self.assertEqual(row["state"], "unavailable")

    def test_zero_flow_is_described_in_plain_words(self):
        got, _ = bc.intrusion(lambda n: 7, self._row(0.0), today=date(2026, 12, 9))
        self.assertIn("passing nothing to the sea", got[0][1]["v"])

    def test_a_partial_flow_gives_the_number_and_the_share(self):
        got, _ = bc.intrusion(lambda n: 7, self._row(6_906.0), today=date(2026, 8, 1))
        self.assertIn("6,906 cusecs", got[0][1]["v"])
        self.assertIn("50%", got[0][1]["v"])

    def test_it_explains_what_intrusion_actually_does_to_people(self):
        got, _ = bc.intrusion(lambda n: 7, self._row(0.0), today=date(2026, 12, 9))
        self.assertRegex(got[0][1]["v"], r"salt water|farmland|drinking")


class TheDisputedRequirementIsNeverPresentedAsSettled(SimpleTestCase):
    """The failure mode that matters: quietly turning a contested figure into an approved limit."""

    def _text(self):
        got, row = bc.intrusion(lambda n: 7, {"kotri": {"outflow": 0.0, "inflow": 1.0,
                                                        "trend": "Falling"}}, today=date(2026, 12, 9))
        return got[0][1]["v"]

    def test_the_entry_says_the_studies_disagree(self):
        self.assertRegex(self._text().lower(), r"disagree|disputed")

    def test_it_gives_the_real_spread_of_published_estimates(self):
        txt = self._text()
        self.assertIn("8.7", txt)
        self.assertIn("35", txt)

    def test_it_says_the_accord_fixes_no_figure(self):
        self.assertIn("sets no figure", self._text())

    def test_it_calls_ten_maf_a_benchmark_rather_than_a_limit(self):
        self.assertIn("benchmark and not an approved limit", self._text())

    def test_the_dry_season_wording_explains_why_the_level_is_held_down(self):
        self.assertIn("dry season", self._text())

    def test_the_module_records_all_three_published_estimates(self):
        doc = bc.__doc__
        for figure in ("8.7", "10 MAF", "35 MAF"):
            self.assertIn(figure, doc)


class WhatWasDeliberatelyNotBuilt(SimpleTestCase):
    """Measurements that decided against a feature have to survive in the code."""

    def test_the_sst_rejection_is_recorded_with_its_measurement(self):
        self.assertIn("26.91", bc.__doc__)
        self.assertIn("26.5", bc.__doc__)

    def test_the_hycom_rejection_is_recorded_with_how_stale_it_was(self):
        self.assertIn("825 days stale", bc.__doc__)

    def test_sea_level_rise_is_explained_as_a_trend_not_a_chip(self):
        self.assertRegex(bc.__doc__, r"mm/yr")

    def test_there_is_no_cyclone_hazard_pretending_to_detect_genesis(self):
        self.assertFalse(hasattr(bc, "cyclone_level"))
