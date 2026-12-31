"""
Tests for the hazards added after the Meteoblue work: seasons and dense fog.

These avoid the network entirely. The Earth Engine side of fog is exercised against the live
IFS run during development; what is pinned here is the logic that decides a level, the rule
that tells fog apart from smog, and the agreement between the thresholds in the code and the
numbers quoted in the method catalogue.
"""

from datetime import date
from unittest import mock

import numpy as np
from django.test import SimpleTestCase

from . import board_method
from . import hazard_fog as hf
from . import hazard_season as hs


# ------------------------------------------------------------------ seasons
class SeasonWindowTests(SimpleTestCase):
    def test_fog_and_air_are_in_season_in_december_and_out_in_july(self):
        for h in ("fog", "air"):
            self.assertTrue(hs.in_season(h, date(2026, 12, 7)), h)
            self.assertFalse(hs.in_season(h, date(2026, 7, 7)), h)

    def test_flood_and_fire_are_out_of_season_in_december(self):
        self.assertFalse(hs.in_season("flood", date(2026, 12, 7)))
        self.assertTrue(hs.in_season("flood", date(2026, 7, 15)))
        self.assertFalse(hs.in_season("fire", date(2026, 12, 7)))
        self.assertTrue(hs.in_season("fire", date(2026, 5, 15)))

    def test_a_window_that_wraps_the_year_end_reads_as_one_run(self):
        # Fog runs November to February; it must not read as "January, February and November".
        self.assertEqual(hs.months_txt("fog"), "November to February")
        self.assertEqual(hs.months_txt("air"), "October to February")

    def test_a_split_window_names_both_halves(self):
        self.assertEqual(hs.months_txt("cyclone"), "May to June and October to November")

    def test_an_unknown_hazard_is_always_in_season(self):
        """Fail open. A hazard nobody gave a window to must never be annotated away."""
        self.assertTrue(hs.in_season("rain", date(2026, 12, 7)))
        self.assertTrue(hs.in_season("not_a_hazard", date(2026, 12, 7)))
        self.assertFalse(hs.status("rain")["known"])
        self.assertTrue(hs.status("rain")["in_season"])

    def test_next_start_counts_forward_to_the_next_season(self):
        start, days = hs.next_start("fire", date(2026, 12, 7))
        self.assertEqual(start, date(2027, 4, 1))
        self.assertEqual(days, (date(2027, 4, 1) - date(2026, 12, 7)).days)

    def test_an_in_season_hazard_has_no_next_start(self):
        self.assertEqual(hs.next_start("fog", date(2026, 12, 7)), (None, None))

    def test_year_round_hazards_are_never_out_of_season(self):
        for h in ("drought", "food"):
            self.assertTrue(hs.year_round(h), h)
            for m in range(1, 13):
                self.assertTrue(hs.in_season(h, date(2026, m, 1)), (h, m))

    def test_status_says_when_the_season_returns(self):
        st = hs.status("flood", date(2026, 12, 7))
        self.assertFalse(st["in_season"])
        self.assertIn("June to September", st["note"])
        self.assertIn("2027", st["note"])
        self.assertTrue(st["cites"])

    def test_readiness_puts_in_season_hazards_first_then_the_soonest(self):
        rows = hs.readiness(date(2026, 12, 7))
        states = [r["state"] for r in rows]
        self.assertEqual(states, sorted(states, key=lambda s: s != "in_season"))
        opening = [r for r in rows if r["state"] == "opening"]
        self.assertEqual([r["days"] for r in opening], sorted(r["days"] for r in opening))
        self.assertIn("fog", [r["hazard"] for r in rows if r["state"] == "in_season"])

    def test_readiness_does_not_look_further_than_its_horizon(self):
        rows = hs.readiness(date(2026, 12, 7), horizon_days=30)
        self.assertTrue(all(r["days"] <= 30 for r in rows), rows)

    def test_every_season_carries_a_reason_and_a_citation(self):
        for h, w in hs.SEASONS.items():
            self.assertTrue(w["why"].strip(), h)
            self.assertTrue(w["cites"], h)
            self.assertTrue(set(w["months"]) <= set(range(1, 13)), h)
            self.assertTrue(set(w.get("peak") or ()) <= set(w["months"]), h)

    def test_the_flood_window_opens_in_june_not_july(self):
        """The monsoon's mean onset is 1 July, but it varies by 11-12 days and 2022 began in
        mid-June. The window has to open before the mean or it argues with the water."""
        self.assertIn(6, hs.SEASONS["flood"]["months"])


# ------------------------------------------------------------------ fog: the level rule
class FogPixelLevelTests(SimpleTestCase):
    def test_saturated_and_stable_air_is_a_high_chance(self):
        lv = hf.pixel_levels([10.0], [96.0])
        self.assertEqual(int(lv[0]), 2)

    def test_the_moderate_class_sits_between_the_two_published_edges(self):
        lv = hf.pixel_levels([40.0], [96.0])
        self.assertEqual(int(lv[0]), 1)

    def test_a_stable_column_in_dry_air_gets_no_fog_level(self):
        """The whole reason the humidity gate exists: FSI goes low on a winter inversion alone."""
        lv = hf.pixel_levels([2.0], [70.0])
        self.assertEqual(int(lv[0]), 0)

    def test_saturated_air_with_a_high_index_gets_no_level(self):
        lv = hf.pixel_levels([80.0], [99.0])
        self.assertEqual(int(lv[0]), 0)

    def test_the_gate_is_inclusive_at_its_threshold(self):
        self.assertEqual(int(hf.pixel_levels([10.0], [hf.RH_GATE])[0]), 2)
        self.assertEqual(int(hf.pixel_levels([10.0], [hf.RH_GATE - 0.1])[0]), 0)

    def test_missing_index_is_no_data_not_zero(self):
        """A masked pixel must never read as a fog level. computePixels returns 0 for masked
        pixels, and 0 is a perfectly good FSI, which once flagged the whole Karakoram."""
        lv = hf.pixel_levels([np.nan], [99.0])
        self.assertEqual(int(lv[0]), -1)

    def test_missing_humidity_cannot_pass_the_gate(self):
        lv = hf.pixel_levels([10.0], [np.nan])
        self.assertEqual(int(lv[0]), 0)


class FogVisibilityBandTests(SimpleTestCase):
    def test_the_bands_follow_the_published_categories(self):
        for vis, want in ((0.0, 4), (0.1, 4), (0.19, 4), (0.2, 3), (0.4, 3),
                          (0.5, 2), (0.9, 2), (1.0, 1), (1.9, 1), (2.0, 0), (5.0, 0)):
            self.assertEqual(hf._vis_level(vis), want, vis)

    def test_wmo_fog_is_below_one_kilometre(self):
        """Anything WMO would call fog must reach at least Advisory."""
        self.assertGreaterEqual(hf._vis_level(0.99), 2)
        self.assertLess(hf._vis_level(1.0), 2)


# ------------------------------------------------------------------ fog: observations
def _station(name, vis, rh=None, word=None, lon=74.3, lat=31.5, source="PMD SYNOP"):
    return {"geometry": {"coordinates": [lon, lat]},
            "properties": {"name": name, "visibility": vis, "humidity": rh, "weather": word,
                           "date_time": "2026-12-07 08:00:00", "source": source}}


class FogObservedTests(SimpleTestCase):
    def _observed(self, feats, district=7):
        with mock.patch.object(hf, "_district_of_point", return_value=district), \
             mock.patch("ncop_internal.pmd_live.stations", return_value={"features": feats}):
            return hf.observed(wait=False)

    def test_measured_fog_becomes_a_level(self):
        out = self._observed([_station("BAHAWALPUR", 0.0, 100, "Fog")])
        self.assertEqual(out["by_district"][7]["lvl"], 4)
        self.assertEqual(out["by_district"][7]["station"], "BAHAWALPUR")

    def test_smoke_in_dry_air_is_smog_and_is_not_fog(self):
        """Lahore reporting 3 km in smoke at 59% humidity is an air-pollution event. Counting it
        as fog would double count the same morning and send the wrong advice with it."""
        out = self._observed([_station("LAHORE/IQBAL INTL", 3.0, 59, "Smoke")])
        self.assertEqual(out["by_district"], {})
        self.assertEqual(out["smog_skipped"], 1)

    def test_mist_in_dry_air_is_not_fog_either(self):
        """Karachi airport, 1.3 km in 'mist' at 50% humidity, 7 December 2026."""
        out = self._observed([_station("KARACHI/JINNAH INTL", 1.3, 50, "Mist")])
        self.assertEqual(out["by_district"], {})

    def test_haze_in_humid_air_still_counts_because_fog_is_present_too(self):
        out = self._observed([_station("SOMEWHERE", 0.4, 96, "Haze")])
        self.assertEqual(out["by_district"][7]["lvl"], 3)

    def test_low_visibility_without_a_weather_word_counts_when_the_air_is_humid(self):
        """Faisalabad reported 0.5 km at 86% humidity with no present-weather group."""
        out = self._observed([_station("FAISALABAD", 0.5, 86, "Partly cloudy")])
        self.assertEqual(out["by_district"][7]["lvl"], 2)

    def test_a_station_with_no_visibility_is_skipped_silently(self):
        out = self._observed([_station("NO VIS", None, 99, "Fog")])
        self.assertEqual(out["by_district"], {})
        self.assertEqual(out["n"], 0)

    def test_clear_air_produces_no_entry(self):
        out = self._observed([_station("CLEAR", 8.0, 55, None)])
        self.assertEqual(out["by_district"], {})
        self.assertEqual(out["n"], 1)

    def test_the_worst_station_wins_within_a_district(self):
        out = self._observed([_station("A", 1.5, 95, "Mist"), _station("B", 0.1, 99, "Fog"),
                              _station("C", 0.8, 95, "Fog")])
        self.assertEqual(out["by_district"][7]["lvl"], 4)
        self.assertEqual(out["by_district"][7]["station"], "B")

    def test_the_lowest_visibility_wins_a_tie_on_level(self):
        out = self._observed([_station("A", 0.9, 95, "Fog"), _station("B", 0.6, 95, "Fog")])
        self.assertEqual(out["by_district"][7]["station"], "B")

    def test_a_station_outside_every_district_is_ignored(self):
        out = self._observed([_station("OFFSHORE", 0.1, 99, "Fog")], district=None)
        self.assertEqual(out["by_district"], {})

    def test_a_station_feed_failure_is_reported_not_raised(self):
        with mock.patch("ncop_internal.pmd_live.stations", side_effect=RuntimeError("Ogimet down")):
            out = hf.observed(wait=False)
        self.assertIn("Ogimet down", out["error"])
        self.assertEqual(out["by_district"], {})


# ------------------------------------------------------------------ catalogue parity
class FogCatalogueTests(SimpleTestCase):
    def setUp(self):
        self.rows = {r["what"]: r for g in board_method.CATALOG for r in g["rows"]}

    def test_the_fog_rows_exist(self):
        self.assertIn("Fog happening now", self.rows)
        self.assertIn("Fog in the days ahead", self.rows)

    def test_the_quoted_index_thresholds_match_the_code(self):
        f = self.rows["Fog in the days ahead"]["formula"]
        self.assertIn(f"{hf.FSI_MODERATE:g}", f)
        self.assertIn(f"{hf.FSI_HIGH:g}", f)
        self.assertIn(f"{hf.RH_GATE:g}%", f)
        self.assertIn(f"{hf.RH_GATE_DD_C:g} °C", f)

    def test_the_quoted_visibility_bands_match_the_code(self):
        f = self.rows["Fog happening now"]["formula"]
        self.assertIn("1-2 km", f)
        self.assertIn("500 m-1 km", f)
        self.assertIn("200-500 m", f)
        self.assertIn("under 200 m", f)
        self.assertIn(f"{hf.OBS_MIN_RH:g}%", f)

    def test_the_limits_record_that_the_index_alone_does_not_discriminate(self):
        """The measured finding must survive in the catalogue, not just in a commit message."""
        lim = self.rows["Fog in the days ahead"]["limits"]
        self.assertIn("138", lim)
        self.assertIn("8 of the 9", lim)
        self.assertIn("radiation fog", lim.lower())
        self.assertIn("850 hPa", lim)

    def test_the_limits_record_the_gfs_dry_bias(self):
        lim = self.rows["Fog in the days ahead"]["limits"]
        self.assertIn("dry-biased", lim)
        self.assertIn("cloud cover only", lim)

    def test_the_limits_refuse_to_claim_a_false_alarm_rate(self):
        lim = self.rows["Fog in the days ahead"]["limits"]
        self.assertIn("recall", lim.lower())
        self.assertIn("no false-alarm rate", lim.lower())

    def test_the_season_row_states_that_it_never_suppresses(self):
        lim = self.rows["Whether a quiet hazard is quiet or just out of season"]["limits"]
        self.assertIn("NEVER", lim)
        self.assertIn("2022", lim)

    def test_the_fog_mapping_is_shown_to_the_room(self):
        from . import decision_board as db
        self.assertIn("fog", db.HAZARDS)
        self.assertIn("fog", db.MAPPINGS)
        self.assertIn(f"{hf.RH_GATE:g}%", db.MAPPINGS["fog"])


# ------------------------------------------------------------------ MHVRA seismic honesty
class MhvraSeismicTermTests(SimpleTestCase):
    """The static risk index carries GEM 475-year shaking, and two things about it bite.

    It is ON ROCK, so it misses the amplification soft alluvium adds - which is what most
    Pakistani cities sit on. And it is NOT the Building Code of Pakistan: published hazard
    analyses find the code understates the hazard, so an operator who reads this layer as a
    design check gets the wrong answer in the safe-looking direction.
    """

    def setUp(self):
        self.rows = {r["what"]: r for g in board_method.CATALOG for r in g["rows"]}
        self.row = self.rows["Static risk index for every district"]

    def test_the_row_exists_and_names_gem(self):
        self.assertIn("GEM 475-year shaking", self.row["formula"])

    def test_the_rock_site_limit_is_stated(self):
        """Rock PGA without a site term reads LOW on soft ground, which is the dangerous way."""
        lim = self.row["limits"].lower()
        self.assertIn("rock", lim)
        for word in ("amplification", "alluvium"):
            self.assertIn(word, lim)
        self.assertIn("harder than this layer says", lim)

    def test_it_refuses_to_be_read_as_a_building_code_check(self):
        lim = self.row["limits"]
        self.assertIn("Building Code of Pakistan", lim)
        self.assertIn("UNDERSTATE", lim)
        self.assertIn("not be read as a design check", lim.lower())

    def test_the_two_hazard_analyses_are_cited(self):
        """Per the project citation rule a load-bearing claim needs a checkable source."""
        joined = " ".join(self.row["cites"])
        self.assertIn("Peshawar", joined)
        self.assertIn("Hazara-Kashmir", joined)

    def test_it_does_not_claim_ncop_uses_the_code_values(self):
        """The earlier draft of this note said NCOP carried BCP-2007 PGA. It does not."""
        lim = self.row["limits"]
        self.assertNotIn("BCP-2007", lim)
        self.assertNotRegex(lim, r"NCOP (carries|uses) the code")


class WetBulbIsASecondReadingNotALaneTests(SimpleTestCase):
    """The wet bulb must stay a second opinion on the heat card: no level, no ladder, and",
    every limit stated - above all the DRY-heat one, which points the dangerous way."""

    def setUp(self):
        self.rows = {r["what"]: r for g in board_method.CATALOG for r in g["rows"]}
        self.row = self.rows["Wet-bulb temperature (second reading on the heat card)"]

    def test_the_row_exists_and_costs_no_extra_request(self):
        self.assertIn("SAME ECMWF", self.row["data"])
        self.assertIn("no extra request", self.row["data"].lower())

    def test_it_assigns_no_level(self):
        self.assertIn("NO level", self.row["formula"])

    def test_the_band_is_two_limits_that_disagree(self):
        f = self.row["formula"]
        self.assertIn("31-35", f)
        self.assertIn("disagree", f)

    def test_the_dry_heat_limit_is_stated_and_points_the_dangerous_way(self):
        lim = self.row["limits"].lower()
        self.assertIn("lower", lim)
        self.assertIn("25-28", lim)
        self.assertIn("under-warns", lim)
        self.assertIn("sindh and balochistan", lim)

    def test_the_extrapolation_above_fifty_is_stated(self):
        lim = self.row["limits"].lower()
        self.assertIn("50 \u00b0c", lim)
        self.assertIn("extrapolation", lim)

    def test_it_refuses_to_be_read_as_a_trigger(self):
        self.assertIn("never be read as a trigger", self.row["limits"].lower())

    def test_all_three_citations_are_checkable(self):
        joined = " ".join(self.row["cites"])
        self.assertIn("10.1175/JAMC-D-11-0143.1", joined)        # Stull 2011
        self.assertIn("PNAS 107:9552", joined)                   # Sherwood & Huber 2010
        self.assertIn("10.1152/japplphysiol.00738.2021", joined)  # Vecellio et al. 2022

    def test_the_accuracy_lane_no_longer_claims_humidity_is_unanswered(self):
        """The heat lane's gap USED to end "it says nothing about humidity extremes". The wet
        bulb answers that, so leaving the old sentence would understate what the board now
        carries - and dropping it without naming the new gaps would overstate it."""
        from . import board_accuracy as ba
        lane = next(x for x in ba.LANES if x["h"] == "heat")
        self.assertNotIn("says nothing about humidity", lane["gap"])
        self.assertIn("wet bulb", lane["gap"].lower())
        self.assertIn("under-warns", lane["gap"].lower())
        self.assertIn("extrapolation", lane["gap"].lower())
        self.assertIn("not scored the wet bulb", lane["says"].lower())

    def test_the_card_actually_draws_it(self):
        """Both halves - the guard and the value - for the reason the accuracy tab's
        trade-off test had to be strengthened: the field name survives inside a dead branch."""
        import os
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(board_method.__file__))))
        js = os.path.join(root, "frontend", "src", "modules", "decision-board.js")
        with open(js, encoding="utf-8") as f:
            body = f.read()
        self.assertIn("function wetBulbLine(", body)
        self.assertIn("wetBulbLine(e, doc.wetbulb)", body)
        self.assertIn("e.wb == null", body)
        self.assertIn("Wet-bulb ${e.wb.toFixed(1)}", body)
        # the dry-heat warning must survive on the card itself, not only in the tooltip
        self.assertIn("in DRY heat the measured limit is lower", body)

    def test_the_note_is_published_once_for_the_document_not_per_entry(self):
        """~1.1 kB of explanation. Repeated per heat entry it would be 163 districts x 15 days
        of the same paragraph, which is the mistake the hourly windows already had to undo."""
        import inspect
        from . import decision_board as db
        src = inspect.getsource(db)
        self.assertIn('"wetbulb": {"band": list(dr.WETBULB_BAND)', src)
        self.assertEqual(src.count("dr.WETBULB_NOTE"), 1)
        self.assertIn('if code == "heat":', src)
        self.assertIn("w >= WETBULB_FLOOR", src)
