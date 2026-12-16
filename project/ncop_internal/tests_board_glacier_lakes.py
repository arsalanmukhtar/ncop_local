"""The glacier-lake inventory as a GLOF monitoring-gap check.

The board already reads the glacier-lake GAUGES live. This adds the thing the board's
own published limit says it cannot see - "a lake can burst above a gauge that never sees
it coming" - by naming the districts that hold lakes and have no gauge.

Two measured facts shape what it is allowed to say, and both are pinned here:

  * the feed is truncated at exactly 5000 features and ignores every paging and
    bounding-box parameter, and 3444 of those lakes are outside Pakistan, so every
    count is a LOWER BOUND and must be worded as one;
  * it is a 2018-21 survey, so it may not put a number on a 0-4 ladder of the coming
    week however many lakes it shows.

What survives both limits is the gap list: a district this partial inventory already
shows holding lakes, with no gauge, is a real gap, and more data could only lengthen
that list. Nothing here touches the network.
"""
from django.test import SimpleTestCase

from . import board_glacier_lakes as gl


def _lake(lon, lat, area=0.5, elev=4000):
    """A square lake, as a MultiPolygon - which is what the feed actually serves."""
    d = 0.002
    return {"type": "Feature",
            "geometry": {"type": "MultiPolygon", "coordinates": [[[
                [lon - d, lat - d], [lon + d, lat - d], [lon + d, lat + d],
                [lon - d, lat + d], [lon - d, lat - d]]]]},
            "properties": {"area_km2": area, "elevation_m": elev,
                           "region": "Karakoram", "lake_type": "Pro-glacial lakes",
                           "survey_date": "2020/08/14"}}


def _gauge(lon, lat):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {"name": "X_DG_1", "alert_label": "WARNING"}}


def _fc(feats):
    return {"type": "FeatureCollection", "features": feats}


# District 1 = Ghizer-like (lakes, no gauge); 2 = Hunza-like (lakes and gauges);
# 3 = occupied territory the board does not act on; None = outside Pakistan.
PLACES = {(74.0, 36.0): 1, (74.5, 36.5): 2, (75.0, 34.0): 3}
PROV = {1: "Gilgit_Baltistan", 2: "Gilgit_Baltistan", 3: "Indian_Illegally_Occupied_Jammu_Kashmir"}
NAME = {1: "Ghizer", 2: "Hunza", 3: "Occupied"}


def _locate(lon, lat):
    """Nearest known place within a tolerance, like the real `_district_of_point`
    (which accepts a district-raster cell within 0.05 degrees)."""
    for (plon, plat), i in PLACES.items():
        if abs(lon - plon) < 0.02 and abs(lat - plat) < 0.02:
            return i
    return None


def _prov(i):
    return PROV.get(i)


def _name(i):
    return NAME.get(i, f"district {i}")


def _run(lakes, gauges=()):
    return gl.summarise(_fc(list(lakes)), _fc(list(gauges)), _locate, _prov)


class GaugeFeeds(SimpleTestCase):
    """Positions now come from two feeds unioned, so the join needs its own tests."""

    def test_it_accepts_a_list_of_feeds_and_unions_their_positions(self):
        by, s = gl.summarise(_fc([_lake(74.0, 36.0)]),
                             [_fc([_gauge(74.5, 36.5)]), _fc([_gauge(74.0, 36.0)])],
                             _locate, _prov)
        self.assertEqual(s["gauges"], 2, "both feeds must be read")
        self.assertEqual(by[1]["gauges"], 1, "the second feed's gauge must close district 1")
        self.assertEqual(s["blind"], [], "a district with a gauge is not a gap")

    def test_one_feed_alone_still_works(self):
        by, s = gl.summarise(_fc([_lake(74.0, 36.0)]), _fc([_gauge(74.5, 36.5)]), _locate, _prov)
        self.assertEqual(s["gauges"], 1)
        self.assertEqual(s["blind"], [1], "district 1 has a lake and no gauge")

    def test_the_same_gauge_in_both_feeds_is_counted_once(self):
        """The live list and the GCOP relay overlap; a double count would inflate the row."""
        _, s = gl.summarise(_fc([_lake(74.0, 36.0)]),
                            [_fc([_gauge(74.5, 36.5)]), _fc([_gauge(74.5, 36.5)])],
                            _locate, _prov)
        self.assertEqual(s["gauges"], 1, "one physical gauge, listed twice")

    def test_feeds_that_disagree_slightly_about_one_gauge_are_still_one_gauge(self):
        """~110 m apart is the same gauge rounded differently, not two gauges."""
        _, s = gl.summarise(_fc([_lake(74.0, 36.0)]),
                            [_fc([_gauge(74.5, 36.5)]), _fc([_gauge(74.50002, 36.50003)])],
                            _locate, _prov)
        self.assertEqual(s["gauges"], 1)

    def test_two_real_gauges_in_one_district_are_two(self):
        """The dedupe must not swallow genuinely distinct gauges."""
        by, s = gl.summarise(_fc([_lake(74.5, 36.5)]),
                             [_fc([_gauge(74.5, 36.5), _gauge(74.0, 36.0)])], _locate, _prov)
        self.assertEqual(s["gauges"], 2)

    def test_a_missing_feed_in_the_list_is_survivable(self):
        """If the live list fails, _gauge_positions passes a shorter list - never a crash."""
        _, s = gl.summarise(_fc([_lake(74.0, 36.0)]), [None, _fc([_gauge(74.5, 36.5)])],
                            _locate, _prov)
        self.assertEqual(s["gauges"], 1)


class Placing(SimpleTestCase):

    def test_a_multipolygon_lake_is_placed_by_its_centroid(self):
        by, s = _run([_lake(74.0, 36.0)])
        self.assertEqual(s["placed"], 1)
        self.assertEqual(by[1]["lakes"], 1)

    def test_the_centroid_is_the_true_centre_of_a_closed_ring(self):
        """A GeoJSON ring repeats its first vertex. Counting it twice pulls the mean towards
        that corner - only tens of metres on a lake this size, far too little to change which
        district it lands in, but the centre of a square should be the centre of the square."""
        lake = _lake(74.0, 36.0)
        cx, cy = gl._centroid(lake["geometry"])
        self.assertAlmostEqual(cx, 74.0, places=9)
        self.assertAlmostEqual(cy, 36.0, places=9)

    def test_lakes_outside_every_district_are_counted_separately_not_dropped_silently(self):
        by, s = _run([_lake(74.0, 36.0), _lake(90.0, 29.0), _lake(95.0, 28.0)])
        self.assertEqual((s["placed"], s["outside_pakistan"]), (1, 2),
                         "lakes in Nepal and Tibet must be counted and reported, because they "
                         "are what the 5000-feature cap is being spent on")

    def test_the_occupied_territory_is_skipped_however_its_province_is_spelt(self):
        """The grid stores provinces with underscores; matching the plain words alone silently
        let 378 lakes and the whole territory back into the gap list."""
        by, s = _run([_lake(75.0, 34.0), _lake(75.0, 34.0), _lake(74.0, 36.0)])
        self.assertEqual(s["skipped_not_ours"], 2)
        self.assertEqual(s["placed"], 1)
        self.assertNotIn(3, s["blind"], "the board does not act there, so it is not a gap of ours")

    def test_a_gauge_in_the_occupied_territory_is_not_counted_either(self):
        by, s = _run([_lake(74.0, 36.0)], [_gauge(75.0, 34.0)])
        self.assertEqual(s["gauges"], 0)

    def test_totals_add_up_per_district(self):
        by, _ = _run([_lake(74.0, 36.0, area=0.25, elev=4100),
                      _lake(74.0, 36.0, area=1.75, elev=4900)])
        d = by[1]
        self.assertEqual(d["lakes"], 2)
        self.assertAlmostEqual(d["area_km2"], 2.0, places=6)
        self.assertAlmostEqual(d["biggest_km2"], 1.75, places=6)
        self.assertEqual(d["highest_m"], 4900)
        self.assertEqual(d["big"], 1, "one lake is over the 1 km² naming threshold")


class TheGapList(SimpleTestCase):

    def test_lakes_with_no_gauge_is_a_gap_and_lakes_with_a_gauge_is_not(self):
        by, s = _run([_lake(74.0, 36.0), _lake(74.5, 36.5)], [_gauge(74.5, 36.5)])
        self.assertEqual(s["blind"], [1])
        self.assertEqual(by[2]["gauges"], 1)

    def test_a_gauge_where_this_partial_survey_shows_no_lake_is_not_a_gap(self):
        by, s = _run([_lake(74.0, 36.0)], [_gauge(74.5, 36.5)])
        self.assertEqual(s["blind"], [1])
        self.assertIn(2, by, "the gauge is recorded, so the row cannot imply it is absent")
        self.assertEqual(by[2]["lakes"], 0)

    def test_the_gap_list_is_worst_first(self):
        lakes = [_lake(74.0, 36.0)] * 1 + [_lake(74.5, 36.5)] * 3
        by, s = _run(lakes)
        self.assertEqual(s["blind"], [2, 1], "the district with more lakes comes first")


class WhatItIsAllowedToSay(SimpleTestCase):

    def test_truncation_is_detected_and_said_out_loud(self):
        by, s = _run([_lake(74.0, 36.0)] * 5000)
        self.assertTrue(s["truncated"])
        r = gl.row(s, by, _name)
        for bit in ("lower bounds", "5000"):
            self.assertIn(bit, r["detail"])

    def test_a_short_feed_is_not_called_truncated(self):
        by, s = _run([_lake(74.0, 36.0)] * 10)
        self.assertFalse(s["truncated"])
        self.assertNotIn("lower bounds", gl.row(s, by, _name)["detail"])

    def test_the_row_never_reads_as_a_healthy_live_source(self):
        by, s = _run([_lake(74.0, 36.0)])
        self.assertNotEqual(gl.row(s, by, _name)["state"], "ok",
                            "a truncated 2018-21 survey must not sit on the board looking green")

    def test_the_row_says_it_raises_no_level(self):
        by, s = _run([_lake(74.0, 36.0)])
        self.assertIn("Raises no level", gl.row(s, by, _name)["detail"])

    def test_an_empty_result_is_unavailable_not_a_clean_bill(self):
        by, s = _run([_lake(90.0, 29.0)])
        self.assertEqual(gl.row(s, by, _name)["state"], "unavailable")


class Annotation(SimpleTestCase):

    def _glof(self, **kw):
        e = {"h": "glof", "lvl": 2, "day": 0, "v": "a gauge is in its Warning band",
             "src": "PMD Parameters API", "conf": 0.9, "people": None}
        e.update(kw)
        return e

    def test_it_adds_the_count_as_a_lower_bound_and_names_the_gauge_gap(self):
        by, _ = _run([_lake(74.0, 36.0, area=1.4, elev=4598)])
        e = self._glof()
        self.assertEqual(gl.annotate([(1, e)], by, _name), 1)
        for bit in ("at least 1 glacial lakes above Ghizer", "4598 m", "lower bound",
                    "NO PMD gauge we know of stands in this district"):
            self.assertIn(bit, e["note"])

    def test_where_there_are_gauges_it_says_how_many(self):
        by, _ = _run([_lake(74.5, 36.5)], [_gauge(74.5, 36.5)])
        e = self._glof()
        gl.annotate([(2, e)], by, _name)
        self.assertIn("1 PMD gauge(s) stand in this district", e["note"])

    def test_it_never_changes_a_level_or_adds_an_entry(self):
        by, _ = _run([_lake(74.0, 36.0)] * 40)
        e = self._glof(lvl=1)
        entries = [(1, e)]
        gl.annotate(entries, by, _name)
        self.assertEqual(len(entries), 1, "a static survey must not add a reading")
        self.assertEqual(e["lvl"], 1, "forty lakes are not a reason to move the ladder")

    def test_it_touches_no_hazard_but_glof(self):
        by, _ = _run([_lake(74.0, 36.0)])
        other = self._glof(h="flood")
        gl.annotate([(1, other)], by, _name)
        self.assertIsNone(other.get("note"), "glacial lakes speak to the GLOF lane only")

    def test_it_keeps_an_existing_note_and_does_not_repeat_itself(self):
        by, _ = _run([_lake(74.0, 36.0)])
        e = self._glof(note="melt is forecast")
        for _ in range(3):
            gl.annotate([(1, e)], by, _name)
        self.assertIn("melt is forecast", e["note"])
        self.assertEqual(e["note"].count("glacial lakes above"), 1)

    def test_a_district_the_survey_shows_no_lake_in_gets_no_note(self):
        by, _ = _run([_lake(74.0, 36.0)], [_gauge(74.5, 36.5)])
        e = self._glof()
        self.assertEqual(gl.annotate([(2, e)], by, _name), 0)
        self.assertIsNone(e.get("note"))
