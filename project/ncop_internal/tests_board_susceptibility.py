"""Road susceptibility on the Decision Board's map: a SLICE of the Snowfall report, not a model.

The whole point of board_susceptibility is that it adds no science. Every threshold, every
class and every colour comes from district_reports.ROAD_SPECS and road_impacts - the model the
Snowfall report PDF already prints - and this module only cuts those arrays down to one
district and one forecast day. So most of these tests exist to stop that being quietly undone:
by someone who adds a "better" threshold here, or who lets a static terrain class and a
forecast class blur into one number, or who writes "road closed" where the data says "likely".
"""
import base64
import io
import os
import json
import threading
from unittest import mock

import numpy as np

# The board module the card is rendered by, read as text the way the report tests read theirs.
_JS_BOARD = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                         "frontend", "src", "modules", "decision-board.js")
from django.test import SimpleTestCase
from django.test.client import RequestFactory

from . import board_susceptibility as bs
from . import decision_board as db
from . import district_reports as dr

# Two districts, two roads. Road 0 runs through district 7 at one class; road 1 crosses
# district 7 then district 9 and changes class halfway.
N = 12


def points():
    """A tiny stand-in for _road_points_v4.npz with the keys road_points() really returns."""
    return {
        "road": np.array([0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1], np.int32),
        "district": np.array([7, 7, 7, 7, 7, 7, 7, 7, 9, 9, 9, 9], np.int32),
        "km": np.full(N, 0.5, np.float32),
        "elev": np.array([500, 520, 2400, 2600, 900, 950, 3000, 3100, 3200, 3300, 100, 120], np.float32),
        "slope": np.full(N, 20.0, np.float32),
        "av_class": np.array([0, 0, 0, 0, 0, 0, 2, 3, 3, 3, 0, 0], np.int8),
        "lon": np.linspace(72.0, 72.11, N).astype(np.float32),
        "lat": np.linspace(35.0, 35.11, N).astype(np.float32),
        "place": np.array([0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5], np.int32),
        "places": ["Aulia", "Bidok", "Chamuz", "Dasu", "Eidgah", "Fatehpur"],
        "roads": [{"code": "N-95", "name": "Chakdara-Chitral", "kind": "highway", "km": 2.0},
                  {"code": "M-1", "name": "Peshawar-Islamabad", "kind": "motorway", "km": 4.0}],
    }


def levels(lv=None, adv=None):
    lv = np.array(lv if lv is not None else [0, 0, 0, 0, 3, 3, 3, 3, 1, 1, 0, 0], np.int8)
    adv = np.array(adv if adv is not None else [0, 0, 0, 0, 0, 0, 2, 2, 1, 0, 0, 0], np.int8)
    return (lv, adv)


def doc(frames=3, run="20261211000000", lv=None, adv=None, exposed=None):
    f = [{"key": f"2026121{i + 1}", "date": f"2026-12-1{i + 1}", "time": None} for i in range(frames)]
    ex = exposed if exposed is not None else {
        "population": {"7": 72911, "9": 1200}, "schools": {"7": 36},
        "health": {"7": 4}, "settlements": {"7": 107}, "highways_km": {"7": 13.7}}
    return {
        "source": run, "built_at": "2026-12-11T06:00:00Z", "frames": f,
        "_road_levels": [levels(lv, adv) for _ in range(frames)],
        "records": [{"exposed": ex} for _ in range(frames)],
        "road_spec": dict(dr.ROAD_SPECS["ecmwf_snowfall"], colors=list(dr.ROAD_COLORS)),
    }


class Fake:
    """district_reports with a report and a network of our own, and nothing else touched."""

    def __init__(self, test, d=None, p=None, code=200, meta=None):
        self.t, self.d, self.p, self.code = test, d if d is not None else doc(), p, code
        self.meta = meta or [{"name": f"D{i}"} for i in range(12)]
        self.meta[7]["name"] = "Swat"
        self.meta[9]["name"] = "Diamir"

    def __enter__(self):
        self._r, self._pts, self._ras = dr.report, dr.road_points, dr.raster
        dr.report = lambda key: (self.code, self.d if self.code == 200 else "building")
        dr.road_points = lambda: (self.p if self.p is not None else points())
        dr.raster = lambda: {"meta": self.meta}
        bs._CACHE.clear()
        return self

    def __exit__(self, *a):
        dr.report, dr.road_points, dr.raster = self._r, self._pts, self._ras
        bs._CACHE.clear()


class ItAddsNoModelOfItsOwn(SimpleTestCase):
    """If this module ever grows its own thresholds, the report and the map disagree."""

    def test_the_module_defines_no_snow_thresholds(self):
        src = open(bs.__file__, encoding="utf-8").read()
        body = src.split('_CACHE = {}')[1]
        for bad in ("mm_3day", "searchsorted", "bounds =", "AV_CRITICAL", "> 20", ">= 20"):
            self.assertNotIn(bad, body, f"{bad} looks like a threshold of its own")

    def test_the_classes_served_are_the_reports_own(self):
        with Fake(self):
            st, out = bs.build("Swat", 0)
        self.assertEqual(st, "ok")
        self.assertEqual([c["label"] for c in out["classes"]], dr.ROAD_SPECS["ecmwf_snowfall"]["labels"])
        self.assertEqual([c["color"] for c in out["classes"]], dr.ROAD_COLORS)

    def test_the_advisory_steps_are_the_reports_own(self):
        with Fake(self):
            st, out = bs.build("Swat", 0)
        self.assertEqual([a["label"] for a in out["advisory"]], dr.ADVISORY)
        self.assertEqual([g["label"] for g in out["ground"]], dr.AV_LABELS)

    def test_it_never_writes_to_the_report_module(self):
        before = (list(dr.ROAD_SPECS["ecmwf_snowfall"]["bounds"]), list(dr.ROAD_COLORS),
                  dr.VERSION, dr.AV_CRITICAL_MM, dr.AV_POOR_MM)
        with Fake(self):
            bs.build("Swat", 0)
            bs.build("Diamir", 1)
        self.assertEqual(before, (list(dr.ROAD_SPECS["ecmwf_snowfall"]["bounds"]), list(dr.ROAD_COLORS),
                                  dr.VERSION, dr.AV_CRITICAL_MM, dr.AV_POOR_MM))


class TheRightDay(SimpleTestCase):
    """1 January 2027: Gilgit's snow Warning was for Sunday; the card read Friday and said 0 km."""

    JS = open(_JS_BOARD, encoding="utf-8").read()

    def quiet_then_snow(self):
        d = doc(frames=3)
        d["_road_levels"] = [levels([0] * N, [0] * N), levels(), levels([4] * N)]
        return d

    def test_every_day_is_reported_beside_the_one_shown(self):
        with Fake(self, self.quiet_then_snow()), mock.patch.object(bs, "_local_points", lambda: None):
            _, out = bs.build("Swat", 0)
        self.assertEqual(out["stats"]["km_affected"], 0.0)
        self.assertEqual([(r["day"], r["date"], r["national"], r["osm"]) for r in out["by_day"]],
                         [(0, "2026-12-11", 0.0, None), (1, "2026-12-12", 2.0, None), (2, "2026-12-13", 4.0, None)])

    def test_each_days_figure_is_that_days_own_answer(self):
        d = self.quiet_then_snow()
        Q = dict(points(), cls=np.zeros(N, np.int8), meta={})
        d["_osm_road_levels"] = d["_road_levels"][::-1]
        for hazard in ("snow", "avalanche"):
            with Fake(self, d), mock.patch.object(bs, "_local_points", lambda: Q):
                outs = [bs.build("Swat", k, hazard)[1] for k in range(3)]
            for k, o in enumerate(outs):
                self.assertEqual(o["by_day"], outs[0]["by_day"])
                self.assertEqual(o["by_day"][k]["national"], o["stats"]["km_affected"], (hazard, k))
                self.assertEqual(o["by_day"][k]["osm"], o["local"]["stats"]["km_affected"], (hazard, k))

    def test_the_mildest_class_counts_as_affected(self):
        d = doc(frames=1)
        d["_road_levels"] = [levels([1] * N, [0] * N)]
        with Fake(self, d), mock.patch.object(bs, "_local_points", lambda: None):
            _, out = bs.build("Swat", 0)
        self.assertEqual((out["by_day"][0]["national"], out["stats"]["km_affected"]), (4.0, 4.0))

    def test_fog_by_day_counts_fog_only_and_stops_where_its_run_does(self):
        """Forecast cells: 0 clear, 1 moderate, 2 high, and -1 where the index gives no figure."""
        runs = {0: [0, 1, 2, -1], 1: [0, 0, 0, 0]}

        def fog(k):
            return ("ok", {"level_px": runs[k], "date": f"d{k}"}) if k in runs else ("beyond", {})
        # Swat's eight 0.5 km points: two in each cell, except that one is off the grid entirely.
        pix = np.array([0, 0, 1, 1, 2, 2, 3, -1])
        with mock.patch.object(bs, "_fog", fog), mock.patch.object(dr, "pixel_of", lambda lon, lat: pix):
            out = bs._fog_by_day(7, points(), None)
        self.assertEqual([(r["day"], r["date"], r["national"], r["osm"]) for r in out],
                         [(0, "d0", 2.0, None), (1, "d1", 0.0, None)])

    def test_a_day_past_the_report_is_not_answered_with_its_last_day(self):
        with Fake(self, doc(frames=3)):
            self.assertEqual(bs.build("Swat", 2)[0], "ok")
            st, out = bs.build("Swat", 3)
        self.assertEqual(st, "beyond")
        self.assertIn("2026-12-13", out["error"])

    def test_it_reaches_as_far_as_the_board_does(self):
        self.assertEqual(bs.DAYS, db.HORIZON_DAYS)

    def test_a_quiet_day_does_not_mean_there_is_no_road(self):
        d = self.quiet_then_snow()
        d["_osm_road_levels"] = d["_road_levels"]
        with Fake(self, d), mock.patch.object(bs, "_local_points", lambda: dict(points(), cls=np.zeros(N, np.int8), meta={})):
            _, out = bs.build("Swat", 0)
        self.assertEqual((out["local"]["roads"]["features"], out["local"]["stats"]["km_network"]), ([], 4.0))
        body = self.JS.split("  #susLocal(d, doc) {")[1].split("runs through")[0]
        self.assertIn("!(sv.km_network > 0)", body)
        self.assertNotIn("features", body.replace("never the features", ""))

    def test_worst_in_window_reads_the_day_the_ranking_quotes(self):
        pick = self.JS.split("  #susDay(h, name = this.#ui.sel) {")[1].split("\n  }")[0]
        self.assertIn("e.lvl > best.lvl || (e.lvl === best.lvl && k < best.k)", pick)
        self.assertIn("k > this.#ui.win", pick)
        self.assertNotIn("so this is <b>today</b>", self.JS)

    def test_stepping_the_day_brings_the_road_block_along(self):
        step = self.JS.split("  #setMapDay(v, light = false) {")[1].split("\n  }")[0]
        self.assertIn("this.#paintPlayer(); this.#refreshSus();", step)


class OnlyThisDistrictsRoads(SimpleTestCase):
    def test_a_district_gets_only_its_own_points(self):
        with Fake(self):
            _, swat = bs.build("Swat", 0)
            _, dia = bs.build("Diamir", 0)
        # Swat holds 8 of the 12 points (4.0 km), Diamir the other 4 (2.0 km).
        self.assertAlmostEqual(swat["stats"]["km_network"], 4.0, places=3)
        self.assertAlmostEqual(dia["stats"]["km_network"], 2.0, places=3)

    def test_a_district_with_no_national_road_is_ok_and_empty(self):
        with Fake(self):
            st, out = bs.build("D3", 0)
        self.assertEqual(st, "ok")
        self.assertEqual(out["roads"]["features"], [])
        self.assertIsNone(out["stats"])
        # It still carries the legend and the method, so the card can explain itself.
        self.assertTrue(out["classes"] and out["method"] and out["limits"])

    def test_an_unknown_district_is_refused_not_guessed(self):
        with Fake(self):
            st, out = bs.build("Karachi East", 0)
        self.assertEqual(st, "unknown")
        self.assertIn("Karachi East", out["error"])

    def test_the_name_match_ignores_case_and_space(self):
        with Fake(self):
            self.assertEqual(bs.build("  swat ", 0)[0], "ok")


class ARunIsOneRoadAtOneClass(SimpleTestCase):
    def test_equal_neighbours_merge_and_a_class_change_cuts(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        f = out["roads"]["features"]
        # road 0: 4 points, all class 0 -> one line. road 1 in Swat: 4 points, class 3,
        # advisory changing 0,0,2,2 -> two lines.
        self.assertEqual(len(f), 3)
        self.assertEqual([p["properties"]["code"] for p in f], ["N-95", "M-1", "M-1"])
        self.assertEqual([p["properties"]["av"] for p in f], [0, 0, 2])

    def test_two_roads_never_merge_even_at_the_same_class(self):
        with Fake(self, d=doc(lv=[0] * 12, adv=[0] * 12)):
            _, out = bs.build("Swat", 0)
        codes = [p["properties"]["code"] for p in out["roads"]["features"]]
        self.assertEqual(codes, ["N-95", "M-1"])

    def test_a_single_point_is_not_a_line(self):
        # One point of class 4 wedged between class 0 neighbours cannot be drawn as a line.
        with Fake(self, d=doc(lv=[0, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0, 0], adv=[0] * 12)):
            _, out = bs.build("Swat", 0)
        for ft in out["roads"]["features"]:
            self.assertGreaterEqual(len(ft["geometry"]["coordinates"]), 2)
        self.assertNotIn(4, [ft["properties"]["lv"] for ft in out["roads"]["features"]])

    def test_a_long_gap_cuts_the_line(self):
        p = points()
        p["lon"] = p["lon"].copy()
        p["lon"][2:] += 1.0                      # ~90 km jump between point 1 and 2
        with Fake(self, p=p, d=doc(lv=[0] * 12, adv=[0] * 12)):
            _, out = bs.build("Swat", 0)
        # road 0 is now two pieces, so no line is drawn across ground that was not sampled
        self.assertEqual(sum(1 for f in out["roads"]["features"] if f["properties"]["code"] == "N-95"), 2)

    def test_points_are_followed_along_the_road_not_along_the_file(self):
        """The network's points are not grouped by road on disk everywhere. If the slice is
        not sorted by road first, two roads alternating along a valley would be cut into one
        tiny feature per point and the map would draw dots instead of roads."""
        n = 12
        p = {"road": np.array([0, 1] * 6, np.int32), "district": np.full(n, 7, np.int32),
             "km": np.full(n, 0.5, np.float32), "elev": np.full(n, 900.0, np.float32),
             "slope": np.full(n, 20.0, np.float32), "av_class": np.zeros(n, np.int8),
             "lon": np.array([72.0 + 0.004 * (i // 2) for i in range(n)], np.float32),
             "lat": np.full(n, 35.0, np.float32),
             "place": np.zeros(n, np.int32), "places": ["Aulia"],
             "roads": [{"code": "N-95", "name": "a", "kind": "highway", "km": 3.0},
                       {"code": "M-1", "name": "b", "kind": "motorway", "km": 3.0}]}
        d = doc()
        d["_road_levels"] = [(np.zeros(n, np.int8), np.zeros(n, np.int8))] * 3
        with Fake(self, p=p, d=d):
            _, out = bs.build("Swat", 0)
        f = out["roads"]["features"]
        self.assertEqual(len(f), 2)                       # one line per road, not six
        self.assertEqual(sorted(x["properties"]["code"] for x in f), ["M-1", "N-95"])
        for ft in f:
            self.assertEqual(len(ft["geometry"]["coordinates"]), 6)

    def test_every_feature_is_a_linestring_with_four_decimal_places(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        for ft in out["roads"]["features"]:
            self.assertEqual(ft["geometry"]["type"], "LineString")
            for lon, lat in ft["geometry"]["coordinates"]:
                self.assertEqual(round(lon, 4), lon)
                self.assertEqual(round(lat, 4), lat)


class StaticDynamicAndExposureStayApart(SimpleTestCase):
    """The ground, the day, and what is on it are three different questions."""

    def test_a_feature_carries_the_ground_and_the_day_separately(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        pr = next(f["properties"] for f in out["roads"]["features"] if f["properties"]["av"] == 2)
        self.assertIn("avc", pr)                 # static: the ground
        self.assertIn("av", pr)                  # dynamic: this day's advisory
        self.assertIn("lv", pr)                  # dynamic: this day's road class
        self.assertGreaterEqual(pr["avc"], 2)
        self.assertEqual(pr["avcl"], dr.AV_LABELS[pr["avc"]])

    def test_release_ground_is_reported_even_where_no_snow_falls(self):
        with Fake(self, d=doc(lv=[0] * 12, adv=[0] * 12)):
            _, out = bs.build("Swat", 0)
        s = out["stats"]
        self.assertEqual(s["km_affected"], 0.0)
        self.assertEqual(s["km_av_warning"], 0.0)
        self.assertGreater(s["km_av_ground"], 0.0)   # the ground does not go away in dry weather

    def test_the_area_counts_are_a_separate_block(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        self.assertEqual(out["band"]["counts"]["people"], 72911)
        self.assertEqual(out["band"]["counts"]["schools"], 36)
        self.assertNotIn("area", out["stats"], "the band is not a road figure and must not sit in stats")

    def test_a_missing_area_count_is_none_not_zero(self):
        # The band counts are keyed by the plain-language label the card prints, so that nobody
        # has to translate roads_km into "km of road, all of it" twice.
        with Fake(self):
            _, out = bs.build("Swat", 0)
        a = out["band"]["counts"]
        self.assertIsNone(a["airports"])
        self.assertIsNone(a["km motorway"])
        self.assertEqual(a["people"], 72911)

    def test_every_exposure_class_is_offered_not_a_chosen_few(self):
        """The whole point of the band block: snow has no zone, so this is where its all-roads
        kilometres come from. Dropping a class here silently drops it from the snow card."""
        with Fake(self):
            _, out = bs.build("Swat", 0)
        labels = [l for _k, l in out["band"]["keys"]]
        for want in ("people", "km of road, all of it", "km known to be unpaved", "road bridges",
                     "settlements", "schools", "health centres"):
            self.assertIn(want, labels)
        self.assertEqual(set(labels), set(out["band"]["counts"]))

    def test_the_band_survives_a_district_with_no_national_road(self):
        """45 districts carry no national road point. For those the band is the ONLY figure there
        is, so hanging it off the road network - as it used to be - left their card empty while it
        promised "the figures below cover every road"."""
        ex = {"population": {"3": 1234567}, "roads_km": {"3": 4321.5}}
        with Fake(self, d=doc(exposed=ex), meta=[{"name": f"D{i}"} for i in range(12)]) as f:
            f.meta[3]["name"] = "Shigar"
            _, out = bs.build("Shigar", 0)
        self.assertFalse(out["roads"]["features"], "this district has no national road")
        self.assertIsNone(out["stats"])
        self.assertEqual(out["band"]["counts"]["people"], 1234567)
        self.assertEqual(out["band"]["counts"]["km of road, all of it"], 4321.5)

    def test_a_report_with_no_exposure_at_all_says_none_not_a_row_of_zeros(self):
        with Fake(self, d=doc(exposed={})):
            _, out = bs.build("Swat", 0)
        self.assertIsNone(out["band"])

    def test_the_method_names_all_three(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        for k in ("static", "dynamic", "exposure", "network"):
            self.assertIn(k, out["method"])
        self.assertIn("changes with the weather", out["method"]["static"])
        self.assertIn("DIFFERENT method", out["method"]["exposure"])
        self.assertIn("SHARE of its own area", out["method"]["exposure"])


class TheKilometresAddUp(SimpleTestCase):
    def test_the_classes_sum_to_the_network(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        s = out["stats"]
        self.assertAlmostEqual(sum(c["km"] for c in s["by_class"]), s["km_network"], places=3)

    def test_affected_is_everything_above_clear(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        s = out["stats"]
        above = sum(c["km"] for c in s["by_class"] if c["k"] >= 1)
        self.assertAlmostEqual(s["km_affected"], above, places=3)

    def test_motorway_and_highway_split_the_affected_kilometres(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        s = out["stats"]
        self.assertAlmostEqual(s["km_motorway"] + s["km_highway"], s["km_affected"], places=3)
        self.assertAlmostEqual(s["km_motorway"], 2.0, places=3)   # all of M-1 in Swat is class 3
        self.assertAlmostEqual(s["km_highway"], 0.0, places=3)

    def test_high_ground_uses_the_published_gate(self):
        self.assertEqual(bs.HIGH_M, 2000)
        with Fake(self):
            _, out = bs.build("Swat", 0)
        # In Swat only M-1's four points are class >= 2, and two of them are above 2,000 m.
        self.assertAlmostEqual(out["stats"]["km_high"], 1.0, places=3)

    def test_the_segment_count_counts_roads_not_points(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        self.assertEqual(out["stats"]["segments"], 1)


class PlacesComeOnlyFromAffectedStretches(SimpleTestCase):
    def test_a_quiet_day_names_nobody(self):
        with Fake(self, d=doc(lv=[0] * 12, adv=[0] * 12)):
            _, out = bs.build("Swat", 0)
        self.assertEqual(out["places"], [])

    def test_the_names_are_the_ones_on_the_affected_points(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        self.assertEqual(out["places"], ["Chamuz", "Dasu"])

    def test_the_list_is_capped(self):
        # A card cannot carry a hundred place names, so the list is cut. 20 distinct names
        # sit on affected points here, so a missing cap would show every one of them.
        n = 40
        p = {"road": np.zeros(n, np.int32), "district": np.full(n, 7, np.int32),
             "km": np.full(n, 0.5, np.float32), "elev": np.full(n, 900.0, np.float32),
             "slope": np.full(n, 20.0, np.float32), "av_class": np.zeros(n, np.int8),
             "lon": np.linspace(72.0, 72.2, n).astype(np.float32),
             "lat": np.full(n, 35.0, np.float32),
             "place": (np.arange(n, dtype=np.int32) // 2),
             "places": [f"P{i}" for i in range(n)],
             "roads": [{"code": "N-95", "name": "x", "kind": "highway", "km": 20.0}]}
        d = doc(lv=None, adv=None)
        d["_road_levels"] = [(np.full(n, 3, np.int8), np.zeros(n, np.int8))] * 3
        with Fake(self, p=p, d=d):
            _, out = bs.build("Swat", 0)
        self.assertEqual(len(out["places"]), 12)
        self.assertEqual(len(set(out["places"])), 12)


class TheDayIsTheForecastDay(SimpleTestCase):
    def test_the_day_names_the_frame(self):
        with Fake(self):
            _, out = bs.build("Swat", 2)
        self.assertEqual(out["day"], 2)
        self.assertEqual(out["date"], "2026-12-13")
        self.assertEqual(out["frame"], "20261213")

    def test_a_day_past_the_forecast_is_not_an_error(self):
        with Fake(self):
            st, out = bs.build("Swat", 99)
        self.assertEqual(st, "beyond")
        self.assertNotIn("roads", out)

    def test_a_negative_day_is_clamped_to_today(self):
        with Fake(self):
            self.assertEqual(bs.build("Swat", -5)[1]["day"], 0)


class ItNeverBlocksOnTheReport(SimpleTestCase):
    def test_a_building_report_says_preparing(self):
        with Fake(self, code=202):
            st, out = bs.build("Swat", 0)
        self.assertEqual(st, "preparing")
        self.assertIn("error", out)

    def test_an_unavailable_report_says_so(self):
        with Fake(self, code=503):
            self.assertEqual(bs.build("Swat", 0)[0], "unavailable")

    def test_a_report_with_no_road_levels_is_unavailable_not_a_crash(self):
        d = doc()
        d["_road_levels"] = []
        with Fake(self, d=d):
            self.assertEqual(bs.build("Swat", 0)[0], "unavailable")

    def test_a_network_not_yet_built_says_preparing(self):
        with Fake(self) as f:
            dr.road_points = lambda: None
            self.assertEqual(bs.build("Swat", 0)[0], "preparing")


class TheCacheFollowsTheForecastRun(SimpleTestCase):
    def test_the_same_district_day_is_served_from_cache(self):
        with Fake(self):
            bs.build("Swat", 0)
            n = len(bs._CACHE)
            bs.build("Swat", 0)
            self.assertEqual(len(bs._CACHE), n)

    def test_a_new_run_is_not_served_from_the_old_cache(self):
        with Fake(self) as f:
            _, a = bs.build("Swat", 0)
            f.d = doc(run="20261211120000", lv=[4] * 12, adv=[0] * 12)
            dr.report = lambda key: (200, f.d)
            _, b = bs.build("Swat", 0)
        self.assertNotEqual(a["run"], b["run"])
        self.assertNotEqual(a["stats"]["km_affected"], b["stats"]["km_affected"])

    def test_the_cache_is_bounded(self):
        # Districts x days is 163 x 10 and each slice is tens of kilobytes, so an unbounded
        # cache would hold the whole national network in memory twice over.
        self.assertLessEqual(bs.MAX_CACHE, 200)
        with Fake(self):
            for i in range(400):
                bs._CACHE[("run", i, 0)] = {}
                bs._bounded(bs._CACHE, bs.MAX_CACHE)
            self.assertLessEqual(len(bs._CACHE), 200)
            self.assertGreater(len(bs._CACHE), 0)

    def test_the_oldest_entry_is_the_one_dropped(self):
        with Fake(self):
            for i in range(bs.MAX_CACHE + 5):
                bs._CACHE[("run", i, 0)] = {"i": i}
                bs._bounded(bs._CACHE, bs.MAX_CACHE)
            keys = [k[1] for k in bs._CACHE]
            self.assertEqual(keys[-1], bs.MAX_CACHE + 4)
            self.assertNotIn(0, keys)


class ItNeverClaimsAClosure(SimpleTestCase):
    """Forecast is not observation, and susceptibility is not damage."""

    def test_the_limits_say_screening_and_not_observed(self):
        for word in ("screening", "no live road-closure feed", "not a closed road",
                     "never that an avalanche will run"):
            self.assertIn(word, bs.LIMITS)

    def test_the_wording_is_conditional(self):
        src = open(bs.__file__, encoding="utf-8").read()
        # "Blocked by snow" is the report's own class label and may be quoted; a bare
        # assertion that a road IS closed may not be written here.
        for bad in ("Road is closed", "Road closed", "is blocked", "has closed"):
            self.assertNotIn(bad, src)

    def test_a_snow_slide_needs_the_ground_and_the_load(self):
        self.assertIn("New snow alone is never enough", bs.METHOD["dynamic"])
        self.assertIn("steep ground alone is never enough", bs.METHOD["dynamic"])


class TheLiteratureIsPublished(SimpleTestCase):
    def test_every_rule_carries_a_citation(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        blob = " ".join(out["sources"])
        for cite in ("FHWA", "EAWS", "Judson", "Schweizer", "McClung", "WMO"):
            self.assertIn(cite, blob)

    def test_the_fresh_snow_conversion_is_cited_where_it_is_used(self):
        # 30 mm w.e. standing for ~30 cm of new snow is the weakest link in the chain,
        # so the density it rests on is named in the method text itself.
        self.assertIn("Judson & Doesken 2000", bs.METHOD["dynamic"])
        self.assertIn("100 kg/m3", bs.METHOD["dynamic"])

    def test_the_reports_own_sources_come_through(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        for s in dr.ROAD_SOURCES:
            self.assertIn(s, out["sources"])


class TheViewIsReadOnly(SimpleTestCase):
    def setUp(self):
        self.rf = RequestFactory()

    def get(self, **q):
        return db.DecisionBoardSusceptibilityView().get(self.rf.get("/api/decision-board/susceptibility/", q))

    def test_a_missing_district_is_a_bad_request(self):
        self.assertEqual(self.get().status_code, 400)

    def test_a_district_and_day_come_back_as_json(self):
        with Fake(self):
            r = self.get(district="Swat", day="1")
        self.assertEqual(r.status_code, 200)
        body = json.loads(r.content)
        self.assertEqual(body["district"], "Swat")
        self.assertEqual(body["day"], 1)
        self.assertTrue(r["Cache-Control"].startswith("private"))

    def test_an_unknown_district_is_a_404(self):
        with Fake(self):
            self.assertEqual(self.get(district="Nowhere").status_code, 404)

    def test_a_building_report_is_a_202_so_the_card_can_wait(self):
        with Fake(self, code=202):
            self.assertEqual(self.get(district="Swat").status_code, 202)

    def test_a_broken_day_is_a_bad_request_not_a_crash(self):
        with Fake(self):
            self.assertEqual(self.get(district="Swat", day="soon").status_code, 400)

    def test_no_day_means_today(self):
        with Fake(self):
            self.assertEqual(json.loads(self.get(district="Swat").content)["day"], 0)

    def test_the_route_is_wired(self):
        from django.urls import reverse
        self.assertEqual(reverse("decision-board-susceptibility"),
                         "/api/decision-board/susceptibility/")


class TheBoardItselfIsUntouched(SimpleTestCase):
    """The spec's first constraint: do not change the board, its ranking or its lanes."""

    def test_the_board_build_does_not_call_this_module(self):
        src = open(db.__file__, encoding="utf-8").read()
        build = src[src.index("def build("):src.index("class DecisionBoardProgressView")]
        self.assertNotIn("board_susceptibility", build)
        self.assertNotIn("susceptibility", build.lower().replace("susceptibility_", ""))

    def test_the_snow_and_snow_slide_lanes_still_read_the_same_report(self):
        self.assertIn("ecmwf_snowfall", db.HAZARD_SOURCES["snow"][0])
        self.assertIn("ecmwf_snowfall", db.HAZARD_SOURCES["avalanche"][0])

    def test_the_module_only_reads_the_one_report_the_board_already_fetches(self):
        self.assertEqual(bs.KEY, "ecmwf_snowfall")


# ---------------------------------------------------------------------------------------------
# A whole synthetic country, so the zone maths can be checked against answers worked out by hand.
# The real constants are used throughout - the same window, the same 0.025 deg exposure grid and
# the same 0.015 deg hazard grid - because getting the two grids to line up IS the thing under
# test. Only the contents are invented.
R0, R1, C0, C1 = 100, 110, 200, 220          # the test district, in fine-grid rows and columns
IDX = 0


def fine_raster(names=("Testistan", "Elsewhere")):
    h = int(round((dr._WIN["north"] - dr._WIN["south"]) / dr._FINE))
    w = int(round((dr._WIN["east"] - dr._WIN["west"]) / dr._FINE))
    rows, cols = np.mgrid[R0:R1, C0:C1]
    flat = (rows * w + cols).ravel().astype(np.int32)
    pos = np.full(h * w, -1, np.int32)
    pos[flat] = np.arange(len(flat), dtype=np.int32)
    d = np.zeros(len(flat), np.int32)
    counts = np.bincount(d, minlength=len(names))
    return {
        "meta": [{"name": n} for n in names], "d": d, "n": len(names), "counts": counts,
        "starts": np.concatenate([[0], np.cumsum(counts)[:-1]]).astype(np.int64),
        "pos": pos, "shape": (h, w),
        "lon": (dr._WIN["west"] + (cols.ravel() + 0.5) * dr._FINE).astype(np.float32),
        "lat": (dr._WIN["north"] - (rows.ravel() + 0.5) * dr._FINE).astype(np.float32),
    }


def area_cls(left=3, right=1):
    """The hazard grid, with the district's WEST half one class and its east half another."""
    h = int(round((dr._WIN["north"] - dr._WIN["south"]) / dr.AREA_RES))
    w = int(round((dr._WIN["east"] - dr._WIN["west"]) / dr.AREA_RES))
    rows, cols = np.mgrid[0:h, 0:w]
    lon = (dr._WIN["west"] + (cols + 0.5) * dr.AREA_RES).astype(np.float32)
    lat = (dr._WIN["north"] - (rows + 0.5) * dr.AREA_RES).astype(np.float32)
    north = dr._WIN["north"] - R0 * dr._FINE
    south = dr._WIN["north"] - R1 * dr._FINE
    west = dr._WIN["west"] + C0 * dr._FINE
    east = dr._WIN["west"] + C1 * dr._FINE
    box = (lon >= west) & (lon < east) & (lat <= north) & (lat > south)
    district = np.where(box, 0, -1).astype(np.int32)
    mid = dr._WIN["west"] + (C0 + (C1 - C0) / 2 + 1 / 3) * dr._FINE
    west_half = lon < mid
    g = np.where(district < 0, 0, np.where(west_half, left, right)).astype(np.int8)
    return {"ls": g, "av": g.copy(), "inside": district >= 0, "district": district,
            "lon": lon, "lat": lat}


def world_points():
    """Four road points inside the test district, on one road."""
    n = 4
    lon = np.linspace(dr._WIN["west"] + (C0 + 2) * dr._FINE,
                      dr._WIN["west"] + (C1 - 2) * dr._FINE, n).astype(np.float32)
    lat = np.full(n, dr._WIN["north"] - (R0 + 5) * dr._FINE, np.float32)
    return {
        "road": np.zeros(n, np.int32), "district": np.zeros(n, np.int32),
        "km": np.full(n, 0.5, np.float32), "elev": np.full(n, 2600.0, np.float32),
        "slope": np.full(n, 30.0, np.float32), "av_class": np.full(n, 3, np.int8),
        "ls_class": np.full(n, 3, np.int8), "lon": lon, "lat": lat,
        "place": np.zeros(n, np.int32), "places": ["Testville"],
        "roads": [{"code": "N-1", "name": "Test Road", "kind": "highway", "km": 2.0}],
    }


class World:
    """district_reports with a whole invented country: raster, hazard grid and exposure."""

    def __init__(self, test, adv_by_day=None, exposure=None, cls=None, points_=None, doc_=None):
        self.t = test
        self.R = fine_raster()
        self.cls = cls if cls is not None else area_cls()
        self.adv_by_day = adv_by_day
        self.exposure = exposure
        self.points_ = world_points() if points_ is None else points_
        self.doc_ = doc_

    def __enter__(self):
        self._old = {k: getattr(dr, k) for k in
                     ("raster", "area_classes", "exposure", "report", "road_points")}
        dr.raster = lambda: self.R
        dr.area_classes = lambda: self.cls
        dr.exposure = lambda block=False: (self.exposure or {})
        d = self.doc_ if self.doc_ is not None else doc()
        if self.adv_by_day is not None:
            d = dict(d, _area_levels=[dr._pack_adv(a, self.cls["inside"]) for a in self.adv_by_day])
        dr.report = lambda key: (200, d)
        dr.road_points = lambda: self.points_
        bs._CACHE.clear()
        return self

    def __exit__(self, *a):
        for k, v in self._old.items():
            setattr(dr, k, v)
        bs._CACHE.clear()


def adv_grid(cls, value=2, west=True):
    """An advisory grid over one half of the district, zero everywhere else."""
    mid = dr._WIN["west"] + (C0 + (C1 - C0) / 2 + 1 / 3) * dr._FINE
    half = (cls["lon"] < mid) if west else (cls["lon"] >= mid)
    return np.where(cls["inside"] & half, value, 0).astype(np.int8)


class TheTwoGridsLineUp(SimpleTestCase):
    """The exposure grid is 2.8 km and the hazard grid is 1.7 km. Everything in this block exists
    because mapping one onto the other is where a silent factor-of-three error would live."""

    def test_the_zone_area_adds_up_to_the_district(self):
        with World(self) as w:
            whole = bs._area_km2(np.where(w.cls["inside"], 1, 0).astype(np.int8), IDX, 2)
            split = bs._area_km2(w.cls["ls"], IDX, 4)
        self.assertAlmostEqual(sum(split), whole[1], delta=0.5)
        self.assertEqual(split[0], 0.0)          # nothing in the district is unrated
        self.assertGreater(split[3], 0)
        self.assertGreater(split[1], 0)

    def test_no_exposure_is_created_or_lost_in_the_split(self):
        """The accuracy property that matters: splitting a pixel by area share must conserve it."""
        pix = np.arange(60, dtype=np.int32)
        wts = np.linspace(1.0, 60.0, 60).astype(np.float32)
        with World(self, exposure={"population": (pix, wts), "roads_km": (pix, wts / 2)}) as w:
            out = bs._area_exposure(w.cls["ls"], IDX, 4)
        self.assertIsNotNone(out)
        self.assertAlmostEqual(sum(out["population"]), round(float(wts.sum())), delta=1)
        self.assertAlmostEqual(sum(out["roads_km"]), round(float(wts.sum() / 2), 1), delta=0.5)

    def test_a_pixel_that_straddles_two_classes_is_shared_not_given_to_one(self):
        """A 2.8 km pixel on the boundary holds cells of both classes, and the honest answer is a
        fraction of it in each - which is exactly what reading the nearest cell cannot do."""
        pix = np.arange(200, dtype=np.int32)
        with World(self, exposure={"population": (pix, np.ones(200, np.float32) * 100)}) as w:
            out = bs._area_exposure(w.cls["ls"], IDX, 4)
        self.assertGreater(out["population"][3], 0)
        self.assertGreater(out["population"][1], 0)
        self.assertAlmostEqual(sum(out["population"]), 20000, delta=2)
        # Both halves are about 10 fine columns wide, so neither may run away with the district.
        self.assertGreater(min(out["population"][1], out["population"][3]), 6000)

    def test_a_straddling_pixel_gives_a_fraction_to_each_class(self):
        """The class edge deliberately falls INSIDE an exposure pixel. A nearest-cell lookup would
        hand that pixel's whole weight to one class; an area share hands over part of it, so the
        two classes must not both come out as whole multiples of the pixel weight."""
        pix = np.arange(200, dtype=np.int32)
        with World(self, exposure={"roads_km": (pix, np.full(200, 3.0, np.float32))}) as w:
            out = bs._area_exposure(w.cls["ls"], IDX, 4)
        got = [out["roads_km"][1], out["roads_km"][3]]
        self.assertAlmostEqual(sum(got), 600.0, delta=0.5)
        # The answer a nearest-cell lookup would have given, worked out here the simple way.
        with World(self, exposure={"roads_km": (pix, np.full(200, 3.0, np.float32))}) as w:
            R, cls = dr.raster(), w.cls
            near = np.zeros(4)
            for q in range(200):
                lo, la = float(R["lon"][q]), float(R["lat"][q])
                r = int(round((dr._WIN["north"] - la) / dr.AREA_RES - 0.5))
                c = int(round((lo - dr._WIN["west"]) / dr.AREA_RES - 0.5))
                near[int(cls["ls"][r, c])] += 3.0
        self.assertNotEqual([round(v, 1) for v in got], [round(near[1], 1), round(near[3], 1)],
                            "the area share came out identical to a nearest-cell lookup")
        self.assertAlmostEqual(sum(near[1:]), 600.0, delta=0.5)

    def test_kilometres_keep_a_decimal_and_counts_do_not(self):
        pix = np.arange(200, dtype=np.int32)
        w_ = np.ones(200, np.float32) * 1.5
        with World(self, exposure={"roads_km": (pix, w_), "schools": (pix, w_)}) as w:
            out = bs._area_exposure(w.cls["ls"], IDX, 4)
        self.assertTrue(any(isinstance(v, float) for v in out["roads_km"]))
        self.assertTrue(all(isinstance(v, int) for v in out["schools"]))

    def test_another_districts_exposure_is_not_counted(self):
        pix = np.arange(200, dtype=np.int32)
        with World(self, exposure={"population": (pix, np.ones(200, np.float32))}) as w:
            w.R["d"] = np.full(len(w.R["d"]), 1, np.int32)      # it all belongs to Elsewhere now
            self.assertIsNone(bs._area_exposure(w.cls["ls"], IDX, 4))


class TheZoneIsThisDayNotTheWindow(SimpleTestCase):
    def test_each_day_reads_its_own_plane(self):
        cls = area_cls()
        days = [adv_grid(cls, 0), adv_grid(cls, 1), adv_grid(cls, 2)]
        with World(self, adv_by_day=days, cls=cls) as w:
            d = dr.report("x")[1]
            for k, want in enumerate([0, 1, 2]):
                got = bs._frame_adv(d, k, cls["inside"])
                self.assertEqual(int(got.max()), want, f"day {k}")

    def test_a_report_without_planes_falls_back_and_says_so(self):
        cls = area_cls()
        worst = adv_grid(cls, 2)
        with World(self, cls=cls, doc_=dict(doc(), _area_worst=worst)) as w:
            got = bs._frame_adv(dr.report("x")[1], 0, cls["inside"])
        self.assertEqual(int(got.max()), 2)
        with World(self, adv_by_day=[adv_grid(cls, 1)], cls=cls):
            _, out = bs.build("Testistan", 0, "avalanche")
        self.assertTrue(out["area"]["per_day"])
        with World(self, cls=cls, doc_=dict(doc(), _area_worst=worst)):
            _, out = bs.build("Testistan", 0, "avalanche")
        self.assertFalse(out["area"]["per_day"], "a window-worst zone must be labelled as one")

    def test_the_packed_planes_survive_a_round_trip(self):
        cls = area_cls()
        g = np.where(cls["inside"], np.random.default_rng(7).integers(0, 3, cls["ls"].shape), 0)
        g = g.astype(np.int8)
        back = dr.unpack_adv(dr._pack_adv(g, cls["inside"]), cls["inside"])
        self.assertTrue(np.array_equal(back, g))


class TheOverlayIsDrawnWhereTheGroundIs(SimpleTestCase):
    def setUp(self):
        try:
            import PIL  # noqa: F401
        except ImportError:                      # pragma: no cover
            self.skipTest("Pillow not installed")

    def test_the_image_corners_box_the_district(self):
        with World(self) as w:
            img = bs._zone_png(w.cls["ls"], IDX, bs.LS_COLORS, w.cls["district"])
        self.assertIsNotNone(img)
        (wn, nn), (en, n2), (e2, s2), (w2, s3) = img["coordinates"]
        self.assertEqual([wn, nn], [w2, n2])     # top-left and bottom-left share a longitude
        self.assertEqual([en, s2], [e2, s2])
        self.assertLess(wn, en, "west must be west of east")
        self.assertGreater(nn, s2, "north must be north of south")
        self.assertAlmostEqual(wn, dr._WIN["west"] + C0 * dr._FINE, delta=dr.AREA_RES * 2)
        self.assertAlmostEqual(nn, dr._WIN["north"] - R0 * dr._FINE, delta=dr.AREA_RES * 2)

    def test_the_drawn_rows_are_stretched_for_mercator(self):
        """A Mapbox image source interpolates linearly between its corners in WEB MERCATOR, where
        a degree of latitude covers more ground the further north it is. Split a tall band at its
        middle latitude: the northern half must therefore be drawn in MORE image rows than the
        southern one. Pasting the lat/lon grid on unchanged would give the two exactly equal.
        """
        from PIL import Image
        h = int(round(10.0 / dr.AREA_RES))               # a 10 deg band, 37.75 N down to 27.75 N
        w = 20
        grid = np.zeros((h, w), np.int8)
        grid[:h // 2] = 3
        grid[h // 2:] = 1
        dist = np.zeros((h, w), np.int32)
        img = bs._zone_png(grid, IDX, list(dr.SUS_COLORS), dist)
        raw = base64.b64decode(img["url"].split(",", 1)[1])
        a = np.array(Image.open(io.BytesIO(raw)).convert("RGBA"))
        top = np.array(bs._rgb(dr.SUS_COLORS[3]) + (bs.ZONE_ALPHA[3],), np.uint8)
        bot = np.array(bs._rgb(dr.SUS_COLORS[1]) + (bs.ZONE_ALPHA[1],), np.uint8)
        n_top = int(((a == top).all(2)).any(1).sum())
        n_bot = int(((a == bot).all(2)).any(1).sum())
        self.assertEqual(n_top + n_bot, a.shape[0], "every row must be drawn exactly once")
        self.assertGreater(n_top, n_bot,
                           f"the northern half must take more rows ({n_top} vs {n_bot})")
        # Measured against the projection itself, not against a guess.
        n, m, s_ = 37.75, 32.75, 27.75
        want = (bs._merc(n) - bs._merc(m)) / (bs._merc(n) - bs._merc(s_))
        self.assertAlmostEqual(n_top / (n_top + n_bot), float(want), places=2)

    def test_the_mercator_formula_keeps_the_rows_in_order(self):
        """A Mapbox image source interpolates linearly between its corners, so a lat/lon grid laid
        on unchanged sits hundreds of metres out. The row lookup must therefore not be the
        identity: at 35 N over a degree of latitude it has to repeat and skip rows."""
        n, s = 36.0, 35.0
        ys = np.linspace(bs._merc(n), bs._merc(s), 101)
        lat = np.degrees(2 * np.arctan(np.exp((ys[:-1] + ys[1:]) / 2)) - np.pi / 2)
        src = np.clip(((n - lat) / dr.AREA_RES).astype(np.int32), 0, 66)
        self.assertFalse(np.array_equal(src, np.arange(len(src)) * len(src) // len(src)))
        self.assertTrue((np.diff(src) >= 0).all(), "rows must stay in order north to south")

    def test_an_empty_class_grid_draws_nothing_rather_than_a_blank_tile(self):
        with World(self) as w:
            flat = np.zeros_like(w.cls["ls"])
            self.assertIsNone(bs._zone_png(flat, IDX, bs.LS_COLORS, w.cls["district"]))

    def test_a_district_off_the_grid_draws_nothing(self):
        with World(self) as w:
            self.assertIsNone(bs._zone_png(w.cls["ls"], 1, bs.LS_COLORS, w.cls["district"]))

    def test_the_landslide_zone_is_labelled_in_slope_words(self):
        cls = area_cls()
        with World(self, adv_by_day=[adv_grid(cls, 2)], cls=cls):
            _, out = bs.build("Testistan", 0, "landslide")
        self.assertEqual(out["ground_area"]["labels"], list(bs.LS_GROUND_LABELS))
        self.assertEqual([g["label"] for g in out["ground"]], list(bs.LS_GROUND_LABELS))
        with World(self, adv_by_day=[adv_grid(cls, 2)], cls=cls):
            _, av = bs.build("Testistan", 0, "avalanche")
        self.assertEqual(av["ground_area"]["labels"], list(dr.AV_LABELS))
        self.assertNotEqual(out["ground_area"]["labels"], av["ground_area"]["labels"])

    def test_class_zero_is_transparent(self):
        self.assertEqual(bs.ZONE_ALPHA[0], 0)
        self.assertTrue(all(0 < a < 255 for a in bs.ZONE_ALPHA[1:]),
                        "a zone must never be opaque: the roads under it have to stay readable")


class EveryHazardKnowsItsOwnSource(SimpleTestCase):
    def test_the_lanes_are_the_ones_the_board_asks_for(self):
        self.assertEqual(set(bs.HAZARDS),
                         {"snow", "avalanche", "landslide", "fog", "flood", "rain", "cold"})

    def test_landslide_reads_the_rain_report_not_the_snow_one(self):
        self.assertEqual(bs.LANES["landslide"]["key"], "ecmwf_total_precip")
        self.assertEqual(bs.LANES["avalanche"]["key"], "ecmwf_snowfall")
        self.assertEqual(bs.LANES["snow"]["key"], "ecmwf_snowfall")
        for k in ("ecmwf_snowfall", "ecmwf_total_precip"):
            self.assertIn(k, dr.ROAD_SPECS, "the lane must name a report that exists")

    def test_fog_needs_no_report_at_all(self):
        self.assertIsNone(bs.LANES["fog"]["key"])

    def test_the_river_lane_reads_no_report_and_draws_no_lines(self):
        """A flood swath is a property of the river, not of a forecast day. The lane must declare
        that by carrying neither a report key nor a line recipe - anything else would let the
        board's day picker imply a forecast this lane does not make."""
        self.assertIsNone(bs.LANES["flood"]["key"])
        self.assertIsNone(bs.LANES["flood"]["lines"])
        self.assertEqual(bs.LANES["flood"]["zone"], "river")

    def test_only_snow_has_no_zone_and_says_why(self):
        self.assertIsNone(bs.LANES["snow"]["zone"])
        for h in ("avalanche", "landslide", "fog", "flood"):
            self.assertTrue(bs.LANES[h]["zone"])
        with Fake(self):
            _, out = bs.build("Swat", 0, "snow")
        self.assertIn("not a property of", out["zone_note"])

    def test_an_unknown_hazard_is_refused_not_guessed(self):
        with Fake(self):
            state, out = bs.build("Swat", 0, "mudflow")
        self.assertEqual(state, "unknown")
        self.assertIn("mudflow", out["error"])

    def test_the_ground_labels_follow_the_hazard(self):
        with Fake(self) as f:
            _, snow = bs.build("Swat", 0, "snow")
            _, slide = bs.build("Swat", 0, "avalanche")
        self.assertEqual([g["label"] for g in snow["ground"]], list(dr.AV_LABELS))
        self.assertEqual([g["label"] for g in slide["ground"]], list(dr.AV_LABELS))
        self.assertEqual(bs.LS_GROUND_LABELS[3], "Steep slopes - slides easily")
        self.assertNotIn("snow", " ".join(bs.LS_GROUND_LABELS).lower(),
                         "landslide ground must not be described in snow words")

    def test_each_hazard_carries_its_own_method_and_limits(self):
        seen = set()
        for h in bs.HAZARDS:
            m, l = bs._method(h), bs._limits(h)
            # Every lane must refuse to assert an observed state. They say it in their own
            # words, because a fog overlay is not a slide screen.
            self.assertTrue(any(w in l.lower() for w in
                                ("screening", "not a visibility measurement",
                                 "not a forecast and not an observation")),
                            f"{h} limits must not read as an observation")
            if h != "flood":
                self.assertIn("no live road-closure feed" if h != "fog" else "not a closure", l)
                self.assertTrue(m["dynamic"])
            else:
                # The river lane says what it does NOT read, in the same slot.
                self.assertIn("None.", m["forecast"])
            seen.add(l)
        self.assertEqual(len(seen), 6,
                         "snow and slides share one; landslide, fog, rivers, water and ice "
                         "each have their own")
        self.assertIn("Dahal", bs.LANDSLIDE_METHOD["dynamic"])
        self.assertIn("94%", bs.FOG_METHOD["dynamic"])
        self.assertIn("None.", bs.FOG_METHOD["static"])

    def test_the_rain_method_never_claims_a_pakistani_threshold(self):
        self.assertIn("transferred", bs.LANDSLIDE_LIMITS)
        self.assertIn("no Pakistani", bs.LANDSLIDE_LIMITS)

    def test_the_fog_limits_point_at_the_measurement_first(self):
        self.assertIn("not a visibility measurement", bs.FOG_LIMITS)
        self.assertIn("trusted over this overlay", bs.FOG_LIMITS)


class FogNeverBlocksAndNeverPretends(SimpleTestCase):
    def _fog_state(self, doc=None, building=False, at=0.0):
        from . import hazard_fog as hfog
        return hfog, dict(hfog._S)

    def test_a_cold_cache_warms_in_the_background_and_says_preparing(self):
        """hazard_fog.get() builds inline when nothing else is building, which measured 3.7 s.
        A card must never pay that: it is told "preparing" and fills in by itself."""
        from . import hazard_fog as hfog
        old, started = dict(hfog._S), []
        try:
            hfog._S.update({"doc": None, "at": 0.0, "building": False, "error": None})
            real = threading.Thread
            class Spy(real):
                def start(self):
                    started.append(self.name)
            threading.Thread = Spy
            try:
                state, out = bs._fog(0)
            finally:
                threading.Thread = real
        finally:
            hfog._S.update(old)
        self.assertEqual(state, "preparing")
        self.assertEqual(started, ["board-fog-warm"])
        self.assertIn("prepared", out["error"])

    def test_a_day_past_the_run_is_beyond_not_a_zero(self):
        from . import hazard_fog as hfog
        import time as _time
        old = dict(hfog._S)
        try:
            hfog._S.update({"doc": {"dates": {"2026-01-01": {}}, "run": "r", "_level_px": {}},
                            "at": _time.time(), "building": False, "error": None})
            state, out = bs._fog(3)
        finally:
            hfog._S.update(old)
        self.assertEqual(state, "beyond")
        self.assertIn("past it", out["error"])

    def test_the_view_answers_beyond_with_a_200_so_the_card_can_explain(self):
        from . import hazard_fog as hfog
        import time as _time
        old = dict(hfog._S)
        try:
            hfog._S.update({"doc": {"dates": {"2026-01-01": {}}, "run": "r", "_level_px": {}},
                            "at": _time.time(), "building": False, "error": None})
            with Fake(self):
                r = db.DecisionBoardSusceptibilityView.as_view()(
                    RequestFactory().get("/x", {"district": "Swat", "day": "9", "hazard": "fog"}))
        finally:
            hfog._S.update(old)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(json.loads(r.content)["state"], "beyond")

    def test_the_card_publishes_how_much_of_the_district_can_be_assessed(self):
        """Fog level 0 means two things - assessed and clear, or no figure at all because the
        ground is above 850 hPa. The share that CAN be assessed has to travel with it."""
        from . import hazard_fog as hfog
        import time as _time
        R = fine_raster()
        n = len(R["lon"])
        lp = np.zeros(n, np.int8)
        lp[:50] = 2
        old = dict(hfog._S)
        try:
            hfog._S.update({"doc": {"dates": {bs._fog_day(0): {"low_ground": [0.12, 1.0]}},
                                    "run": "r20261214", "model": "ECMWF IFS",
                                    "_level_px": {bs._fog_day(0): hfog._pack_px(lp)}},
                            "at": _time.time(), "building": False, "error": None})
            with World(self):
                state, out = bs.build("Testistan", 0, "fog")
        finally:
            hfog._S.update(old)
        self.assertEqual(state, "ok")
        self.assertEqual(out["low_ground"], 0.12)
        self.assertEqual(out["area"]["low_ground"], 0.12)
        self.assertEqual(out["hazard"], "fog")
        self.assertEqual([c["label"] for c in out["classes"]], list(bs.FOG_LABELS))
        self.assertEqual(out["area"]["km2"][2], out["area"]["km2"][2])
        self.assertGreater(out["area"]["km2"][2], 0, "50 pixels of high chance must have an area")

    def test_fog_exposure_needs_no_area_mapping(self):
        """The fog levels are already on the exposure grid's own pixels, so counting what is under
        them must not go through the hazard grid at all - and must not lose anybody."""
        pix = np.arange(200, dtype=np.int32)
        wts = np.ones(200, np.float32) * 10
        with World(self, exposure={"population": (pix, wts)}):
            lp = np.zeros(200, np.int8)
            lp[:80] = 2
            out = bs._fog_exposure(lp, IDX)
        self.assertEqual(out["population"], [1200, 0, 800])
        self.assertEqual(sum(out["population"]), 2000)


class TheZoneNeverCostsTheRoads(SimpleTestCase):
    def test_a_missing_terrain_grid_still_serves_the_lines(self):
        """The terrain grid is sampled from Earth Engine the first time it is wanted and is the one
        part of this that can be absent. The named stretches are what an operator reads first."""
        with Fake(self):                         # Fake's raster has no area grid at all
            state, out = bs.build("Swat", 0, "avalanche")
        self.assertEqual(state, "ok")
        self.assertTrue(out["roads"]["features"], "the roads must survive a missing zone")
        self.assertIn("terrain grid", out["zone_error"])
        self.assertIsNone(out["zone"])

    def test_the_cache_key_separates_the_hazards(self):
        with Fake(self):
            bs.build("Swat", 0, "snow")
            bs.build("Swat", 0, "avalanche")
            keys = list(bs._CACHE)
        self.assertEqual(len({k[3] for k in keys}), 2, "two hazards may not share one entry")


class EachLaneIsColouredByItsOwnQuestion(SimpleTestCase):
    """A second toggle has to show something the first one did not. The snow lane draws the amount
    on the road; the snow-slide lane draws the SCREENING ADVISORY on the road. Drawing both from
    the snow amount would make the second layer the first one under another name."""

    def test_snow_draws_the_amount_and_snow_slides_draw_the_advisory(self):
        with Fake(self):
            _, snow = bs.build("Swat", 0, "snow")
            _, slide = bs.build("Swat", 0, "avalanche")
        self.assertEqual([c["label"] for c in snow["classes"]],
                         list(dr.ROAD_SPECS["ecmwf_snowfall"]["labels"]))
        self.assertEqual([c["label"] for c in slide["classes"]], list(dr.ADVISORY))
        # The fixture has snow class 3 where the advisory is 2, so the two must disagree.
        s_lv = sorted({f["properties"]["lv"] for f in snow["roads"]["features"]})
        a_lv = sorted({f["properties"]["lv"] for f in slide["roads"]["features"]})
        self.assertNotEqual(s_lv, a_lv)
        self.assertLessEqual(max(a_lv), 2, "an advisory has three steps, not five")
        for f in slide["roads"]["features"]:
            self.assertEqual(f["properties"]["lvl"], dr.ADVISORY[f["properties"]["lv"]])

    def test_the_amount_is_still_published_beside_the_advisory(self):
        """Losing the snowfall bands from the snow-slide card would be losing information."""
        with Fake(self):
            _, slide = bs.build("Swat", 0, "avalanche")
        self.assertEqual([c["label"] for c in slide["amount_classes"]],
                         list(dr.ROAD_SPECS["ecmwf_snowfall"]["labels"]))
        # ... and each stretch carries the amount it stands under, so the popup can say both.
        amts = [(f["properties"]["amt"], f["properties"]["amtl"]) for f in slide["roads"]["features"]]
        self.assertTrue(any(a and a > 0 for a, _ in amts), amts)
        for a_, l in amts:
            self.assertEqual(l, dr.ROAD_SPECS["ecmwf_snowfall"]["labels"][a_])
        with Fake(self):
            _, snow = bs.build("Swat", 0, "snow")
        self.assertTrue(all(f["properties"]["amt"] is None for f in snow["roads"]["features"]),
                        "the snow lane's line IS the amount; repeating it would be noise")

    def test_rain_draws_the_amount_because_its_advisory_is_the_zone(self):
        self.assertEqual(bs.LANES["landslide"]["lines"], "both")
        with Fake(self):
            _, ls = bs.build("Swat", 0, "landslide")
        self.assertEqual(len(ls["classes"]), len(dr.ROAD_SPECS["ecmwf_snowfall"]["labels"]))

    def test_every_lane_declares_what_colours_its_lines(self):
        for h, lane in bs.LANES.items():
            # None is the river lane: it draws no road line at all, because NCOP has no flood
            # depth along the network and colouring a road here would be inventing a number.
            self.assertIn(lane["lines"], ("class", "adv", "both", "fog", None), h)
        self.assertIsNone(bs.LANES["flood"]["lines"])


# --------------------------------------------------------------------------- river flood swaths
# The river lane is the one that reads NO forecast. It answers the susceptibility question only -
# which published envelopes reach this district, how wide here, what is inside - and reports the
# observed satellite record BESIDE it rather than reconciled with it. These tests exist to stop
# three specific things being quietly undone: a day creeping into a lane that has none, the
# modelled swath and the observed record being merged into one number, and the nesting of the three
# severities being lost - because losing it inverts what the colours mean.

def extents(d7=(1800.0, 1600.0, 600.0), d9=(0.0, 0.0, 0.0)):
    """A stand-in for extent_exposure_v1.json: Lower Indus (3 bands) and Jhelum (High and Low)."""
    def band(a7, a9, ppl7, road7):
        area = [0.0] * N
        area[7], area[9] = a7, a9
        return {"area_km2": [round(x, 1) for x in area],
                "total_area_km2": round(a7 + a9 + 9000.0, 1), "districts_touched": 20,
                "exposed": {"population": [0] * N, "roads_km": [0.0] * N,
                            "highways_km": [0.0] * N, "bridges": [0] * N}}
    out = {}
    for key, (a7, a9) in (("lihfex", (d7[0], d9[0])), ("limfex", (d7[1], d9[1])),
                          ("lilfex", (d7[2], d9[2]))):
        out[key] = band(a7, a9, 0, 0.0)
    out["jhfex"] = band(400.0, 0.0, 0, 0.0)
    out["jlfex"] = band(150.0, 0.0, 0, 0.0)
    # People and roads scale with the swath, so the High band is always the larger count.
    for key, ppl, km in (("lihfex", 500000, 600.0), ("limfex", 400000, 500.0),
                         ("lilfex", 70000, 70.0), ("jhfex", 30000, 40.0), ("jlfex", 9000, 12.0)):
        out[key]["exposed"]["population"][7] = ppl
        out[key]["exposed"]["roads_km"][7] = km
    return {"version": 1, "built": "2026-12-14T05:00:00Z", "seconds": 9.6, "sub": 10,
            "sources_used": ["hydrological_global"],
            "districts": [f"D{i}" for i in range(N)],
            "classes": list(bs_fee().CLASSES), "extents": out}


def history(ever=2000.0, share=0.27):
    sh = [0.0] * N
    sh[7] = share
    ev = [0.0] * N
    ev[7] = ever
    rp = [0.0] * N
    rp[7] = ever / 3
    me = [0.0] * N
    me[7] = 11.0
    ar = [7729.3] * N
    return {"version": 1, "built": "2026-12-08T00:00:00Z", "event_count": 44,
            "years_covered": [2003, 2010, 2014, 2018],
            "caveats": ["Observed history, not a forecast and not an extent product.",
                        "The collection ends in 2018, so the 2022 flood is not in it."],
            "districts": {"names": [f"D{i}" for i in range(N)], "area_km2": ar,
                          "ever_flooded_km2": ev, "repeatedly_flooded_km2": rp,
                          "share_ever_flooded": sh, "most_events_worst_cell": me},
            "extents": {"lihfex": {"river": "Lower Indus", "severity": "High",
                                   "envelope_km2": 11996.0, "observed_flooded_km2": 7114.0,
                                   "share_of_envelope_observed": 0.593},
                        "limfex": {"share_of_envelope_observed": 0.593},
                        "lilfex": {"share_of_envelope_observed": 0.593},
                        "jhfex": {"share_of_envelope_observed": 0.12},
                        "jlfex": {"share_of_envelope_observed": 0.12}},
            "national": {"observed_flooded_km2": 50945.5, "inside_any_envelope_km2": 13886.5,
                         "share_of_observed_inside_an_envelope": 0.273,
                         "union_of_envelopes_km2": 29839.4}}


def bs_fee():
    from . import flood_extent_exposure as fee
    return fee


class Rivers:
    """The two flood artefacts replaced by fixtures. Nothing else is touched, and in particular
    no GeoServer request and no Earth Engine call can happen: this lane reads files only."""

    def __init__(self, test, ext=None, hist=None, meta=None):
        from . import flood_extent_exposure as fee
        from . import flood_history as fhi
        self.fee, self.fhi = fee, fhi
        self.ext = extents() if ext is None else ext
        self.hist = history() if hist is None else hist
        self.meta = meta or [{"name": f"D{i}"} for i in range(N)]
        self.meta[7]["name"] = "Swat"
        self.meta[9]["name"] = "Diamir"

    def __enter__(self):
        self._e, self._h, self._r = self.fee.load, self.fhi.load, dr.raster
        self.fee.load = lambda: self.ext
        self.fhi.load = lambda: self.hist
        dr.raster = lambda: {"meta": self.meta}
        bs._CACHE.clear()
        return self

    def __exit__(self, *a):
        self.fee.load, self.fhi.load, dr.raster = self._e, self._h, self._r
        bs._CACHE.clear()


class RiverSwathsCarryNoDay(SimpleTestCase):
    def test_every_day_returns_the_same_answer_and_says_it_is_not_a_forecast(self):
        with Rivers(self):
            out = [bs.build("Swat", d, "flood")[1] for d in (0, 3, 6)]
        for o in out:
            self.assertTrue(o["static_only"])
            self.assertEqual(o["day"], 0, "a swath has no day; the payload must not pretend one")
        self.assertEqual(json.dumps(out[0], sort_keys=True), json.dumps(out[2], sort_keys=True))

    def test_the_method_says_in_words_that_it_reads_no_forecast(self):
        m = bs._method("flood")
        self.assertIn("None.", m["forecast"])
        self.assertIn("Flood Forecasting Division", m["forecast"])
        self.assertNotIn("dynamic", m, "there is nothing dynamic in this lane to describe")

    def test_a_second_call_is_served_from_cache(self):
        with Rivers(self):
            a = bs.build("Swat", 0, "flood")[1]
            b = bs.build("Swat", 0, "flood")[1]
        self.assertIs(a, b)


class RiverSwathsReportWhatReachesTheDistrict(SimpleTestCase):
    def test_only_rivers_that_reach_it_are_listed_widest_first(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        self.assertEqual([r["river"] for r in out["rivers"]], ["Lower Indus", "Jhelum"])
        self.assertEqual(out["reach_km2"], 1800.0)
        self.assertTrue(out["any_river"])

    def test_a_district_no_envelope_reaches_says_so_rather_than_zero(self):
        with Rivers(self):
            _, out = bs.build("D3", 0, "flood")
        self.assertEqual(out["rivers"], [])
        self.assertFalse(out["any_river"])
        self.assertEqual(out["reach_km2"], 0.0)
        # ... and it still gets the limits that say why that is not the same as no flood risk.
        self.assertIn("urban drainage", out["limits"])

    def test_the_severities_come_back_in_magnitude_order(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        li = out["rivers"][0]
        self.assertEqual([s["severity"] for s in li["severities"]], ["High", "Medium", "Low"])
        self.assertEqual([s["km2"] for s in li["severities"]], [1800.0, 1600.0, 600.0])

    def test_jhelums_missing_medium_is_reported_not_invented(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        jh = [r for r in out["rivers"] if r["river"] == "Jhelum"][0]
        self.assertEqual(jh["has"], ["High", "Low"])
        self.assertEqual(len(jh["severities"]), 2,
                         "the source publishes two bands for the Jhelum; a third would be invented")

    def test_the_colours_are_the_sidebars_own_and_never_rechosen(self):
        self.assertEqual(bs.RIVER_COLORS, {"High": "#C70039", "Medium": "#FF5733", "Low": "#FFC300"})
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        for r in out["rivers"]:
            for sv in r["severities"]:
                self.assertEqual(sv["color"], bs.RIVER_COLORS[sv["severity"]])
        self.assertEqual(out["severity_colors"], bs.RIVER_COLORS)

    def test_the_tiles_are_the_same_published_layers_the_sidebar_draws(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        self.assertEqual(out["tiles"]["workspace"], "hydrological_global")
        self.assertIn("hydrological_global:{key}", out["tiles"]["url"])
        self.assertIn("EPSG:900913@pbf", out["tiles"]["url"])
        keys = {s["key"] for r in out["rivers"] for s in r["severities"]}
        for k in keys:
            self.assertIn(k, bs_fee().EXTENTS, "a drawn layer must be one of the published 20")

    def test_exposure_is_only_what_the_artefact_actually_carries(self):
        """The road lanes count thirteen classes. This artefact carries nine, and the card must
        not offer the other four as blanks - an empty 'airports' row reads as 'no airports'."""
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        offered = {k for k, _ in out["exposure_order"]}
        self.assertEqual(offered, set(bs_fee().CLASSES) & {k for k, _ in bs.EXPOSURE_ORDER})
        self.assertNotIn("airports", offered)
        self.assertNotIn("roads_unpaved_km", offered)
        for r in out["rivers"]:
            for sv in r["severities"]:
                for k in sv["exposed"]:
                    self.assertIn(k, bs_fee().CLASSES)

    def test_the_bigger_swath_always_carries_the_bigger_count(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        for r in out["rivers"]:
            ppl = [s["exposed"].get("population", 0) for s in r["severities"]]
            self.assertEqual(ppl, sorted(ppl, reverse=True), r["river"])


class TheSwathsNestAndTheCardSaysWhatThatMeans(SimpleTestCase):
    def test_the_nesting_is_published_so_the_colour_reading_can_be_inverted(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        self.assertTrue(out["nested"])
        note = out["swath_note"].lower()
        self.assertIn("inside", note)
        self.assertIn("modest", note, "the smallest swath is the most often flooded ground")

    def test_the_limits_refuse_to_let_low_be_read_as_safe(self):
        l = bs._limits("flood")
        self.assertIn("not probabilities", l)
        self.assertIn("floods most often, not the safest", l)
        self.assertIn("27%", l)
        self.assertIn("2022", l)
        for word in ("Ravi", "Sutlej", "Jhelum"):
            self.assertIn(word, l)
        self.assertIn("not a forecast and not an observation", l)


class ObservedFloodingIsReportedApartFromTheModelledSwath(SimpleTestCase):
    def test_the_record_is_its_own_block_and_never_folded_in(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        h = out["history"]
        self.assertEqual(h["ever_km2"], 2000.0)
        self.assertEqual(h["share"], 0.27)
        self.assertEqual(h["events"], 44)
        self.assertEqual(h["national"]["share_of_observed_inside_an_envelope"], 0.273)
        # The two must not be summed, averaged or reconciled anywhere in the payload.
        for r in out["rivers"]:
            self.assertNotIn("ever_km2", r)
            for sv in r["severities"]:
                self.assertNotIn("ever_km2", sv)

    def test_each_rivers_own_swath_carries_how_much_was_ever_seen_wet(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        li = [r for r in out["rivers"] if r["river"] == "Lower Indus"][0]
        jh = [r for r in out["rivers"] if r["river"] == "Jhelum"][0]
        self.assertEqual(li["observed_share"], 0.593)
        self.assertEqual(jh["observed_share"], 0.12)
        self.assertLess(jh["observed_share"], li["observed_share"],
                        "a weakly observed swath must read as less tested, not as safer")

    def test_the_caveats_travel_with_the_record(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        text = " ".join(out["history"]["caveats"])
        self.assertIn("2022", text)
        self.assertIn("not a forecast", text)

    def test_the_card_still_works_when_the_history_was_never_built(self):
        with Rivers(self, hist=None) as r:
            r.fhi.load = lambda: None
            bs._CACHE.clear()
            _, out = bs.build("Swat", 0, "flood")
        self.assertIsNone(out["history"])
        self.assertTrue(out["rivers"], "the swaths do not depend on the observed record")
        self.assertIsNone([s for rr in out["rivers"] for s in rr["severities"]][0]["observed_share"])


class TheRiverLaneRefusesRatherThanGuesses(SimpleTestCase):
    def test_an_unbuilt_artefact_says_which_command_builds_it(self):
        with Rivers(self) as r:
            r.fee.load = lambda: None
            bs._CACHE.clear()
            state, out = bs.build("Swat", 0, "flood")
        self.assertEqual(state, "unavailable")
        self.assertIn("build_flood_extent_exposure", out["error"])

    def test_it_draws_no_road_line_and_claims_no_band(self):
        """NCOP has no flood depth along the road network, so a coloured road here would be a
        number this lane does not have. It must publish empty, not absent, so the card's road
        and band blocks render nothing rather than crash."""
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        self.assertEqual(out["roads"]["features"], [])
        self.assertIsNone(out["stats"])
        self.assertIsNone(out["band"])
        self.assertIsNone(out["zone"])
        self.assertIsNone(out["ground_zone"])
        self.assertEqual(out["classes"], [])

    def test_the_sources_name_both_artefacts_and_the_literature(self):
        with Rivers(self):
            _, out = bs.build("Swat", 0, "flood")
        text = " ".join(out["sources"])
        self.assertIn("hydrological_global", text)
        self.assertIn("Global Flood Database", text)
        self.assertIn("WorldPop", text)
        self.assertIn("2007/60/EC", text)
        self.assertIn("Tellman", text)
        self.assertIn("Rentschler", text)
        for c in bs.RIVER_CITES:
            self.assertGreater(len(c), 60, c)


class FogOnEveryRoadAtOnce(SimpleTestCase):
    """fog_road_summary(): the same slice as the card, for the whole country, cheap enough to run
    inside the board build so the outlook and the alert sheets can name the roads fog lands on.

    The two properties that matter are that it NEVER builds the fog run - it is called from inside
    the board build, which must not wait on a 10 s Earth Engine job - and that it reads BOTH
    networks, because 46 districts carry no national road point and the winter fog belt is where
    the national table is thinnest."""

    class FakeFog:
        """hazard_fog with one run of our own, and `get` that records how it was called."""

        def __init__(self, dates=None, warm=True, packed=None):
            self.dates = dates or {}
            self.warm, self.packed, self.waited = warm, packed or {}, []

        def __enter__(self):
            from . import hazard_fog as hfog
            self.mod = hfog
            self.saved = (hfog._S.get("doc"), hfog.get, hfog.unpack_px)
            hfog._S["doc"] = {"x": 1} if self.warm else None

            def get(wait=False):
                self.waited.append(wait)
                return "ok", {"run": "2026-12-28T12:00:00Z", "dates": self.dates,
                              "_level_px": self.packed}

            hfog.get = get
            hfog.unpack_px = lambda packed, n: packed
            bs._FOG_ROADS_CACHE.clear()
            bs._FOG_PIX.clear()
            return self

        def __exit__(self, *a):
            doc_, get_, unpack_ = self.saved
            self.mod._S["doc"], self.mod.get, self.mod.unpack_px = doc_, get_, unpack_
            bs._FOG_ROADS_CACHE.clear()
            bs._FOG_PIX.clear()

    def _grid(self, levels):
        """A per-pixel level array covering the 12 fixture road points' own pixels."""
        return np.array(levels, np.int16)

    def _fake_dr(self, npix=12):
        """district_reports with the fixture network, every road point on its own pixel."""
        saved = (dr.road_points, dr.raster, dr.pixel_of, bs._local_points)
        meta = [{"name": f"D{i}"} for i in range(12)]
        meta[7]["name"] = "Swat"
        meta[9]["name"] = "Diamir"
        dr.road_points = lambda: points()
        dr.raster = lambda: {"meta": meta, "lon": np.zeros(npix, np.float32)}
        dr.pixel_of = lambda lon, lat: np.arange(len(lon)) % npix
        # The LOCAL network is stubbed away here so these exercise the national read on a fixture
        # small enough to count by hand. That it is read at all is asserted separately, because it
        # is the half that answers in the fog belt.
        bs._local_points = lambda: None
        return saved, meta

    def _restore(self, saved):
        dr.road_points, dr.raster, dr.pixel_of, bs._local_points = saved

    def test_it_never_builds_and_never_warms_the_fog_run(self):
        """A cold cache costs the board nothing: it gets no fog road rows this time and the fog
        lane's own warm-up fills them in on the next build. Blocking here would add ten seconds
        to every cold board."""
        saved, _ = self._fake_dr()
        try:
            with self.FakeFog(warm=False) as f, mock.patch.object(threading, "Thread") as T:
                self.assertEqual(bs.fog_road_summary(lambda iso: 0), [])
                T.assert_not_called()
                self.assertEqual(f.waited, [], "it asked hazard_fog for a run")
        finally:
            self._restore(saved)

    def test_it_only_ever_asks_without_waiting(self):
        saved, _ = self._fake_dr()
        try:
            with self.FakeFog(dates={"2026-12-29": {}}, packed={"2026-12-29": self._grid([0] * 12)}) as f:
                bs.fog_road_summary(lambda iso: 0)
                self.assertEqual(f.waited, [False])
        finally:
            self._restore(saved)

    def test_it_counts_the_kilometres_of_each_class_and_names_the_roads(self):
        saved, _ = self._fake_dr()
        try:
            # Points 0-3 are road 0 in Swat, 4-7 road 1 in Swat, 8-11 road 1 in Diamir (fixture).
            grid = self._grid([2, 2, 2, 0, 1, 1, 0, 0, 2, 2, 2, 2])
            with self.FakeFog(dates={"2026-12-29": {}}, packed={"2026-12-29": grid}):
                rows = bs.fog_road_summary(lambda iso: 0)
            by = {(r["district"], r["cls"]): r for r in rows}
            self.assertEqual(by[("Swat", 2)]["national_km"], 1.5)          # 3 points x 0.5 km
            self.assertEqual(by[("Swat", 1)]["national_km"], 1.0)
            self.assertEqual(by[("Diamir", 2)]["national_km"], 2.0)
            self.assertIn("Chakdara-Chitral (highway)", by[("Swat", 2)]["national_roads"])
            self.assertIn("Peshawar-Islamabad (motorway)", by[("Diamir", 2)]["national_roads"])
        finally:
            self._restore(saved)

    def test_no_figure_is_not_a_class_and_never_reads_as_no_fog(self):
        """-1 is "the ground is above 850 hPa and the index cannot be computed". A mountain road
        on one of those pixels must not be counted into any class - which is also why it is not
        counted as clear."""
        saved, _ = self._fake_dr()
        try:
            grid = self._grid([-1] * 12)
            with self.FakeFog(dates={"2026-12-29": {}}, packed={"2026-12-29": grid}):
                self.assertEqual(bs.fog_road_summary(lambda iso: 0), [])
        finally:
            self._restore(saved)

    def test_a_road_point_off_the_grid_takes_no_level_at_all(self):
        """pixel_of returns -1 outside the grid, and -1 indexes the LAST element of a numpy
        array. Without the trailing zero slot in the lookup table such a point would quietly
        take the level of whatever pixel happens to sit at the end of the country."""
        saved, _ = self._fake_dr()
        try:
            dr.pixel_of = lambda lon, lat: np.full(len(lon), -1, np.int64)
            grid = self._grid([2] * 12)
            with self.FakeFog(dates={"2026-12-29": {}}, packed={"2026-12-29": grid}):
                self.assertEqual(bs.fog_road_summary(lambda iso: 0), [])
        finally:
            self._restore(saved)

    def test_a_day_the_board_is_not_showing_is_skipped(self):
        saved, _ = self._fake_dr()
        try:
            grid = self._grid([2] * 12)
            with self.FakeFog(dates={"2026-12-29": {}}, packed={"2026-12-29": grid}):
                self.assertEqual(bs.fog_road_summary(lambda iso: -1), [], "a past day was counted")
                bs._FOG_ROADS_CACHE.clear()
                self.assertEqual(bs.fog_road_summary(lambda iso: None), [], "an unreadable date was counted")
        finally:
            self._restore(saved)

    def test_the_run_is_computed_once_and_then_handed_back(self):
        saved, _ = self._fake_dr()
        try:
            grid = self._grid([2] * 12)
            with self.FakeFog(dates={"2026-12-29": {}}, packed={"2026-12-29": grid}):
                a = bs.fog_road_summary(lambda iso: 0)
                b = bs.fog_road_summary(lambda iso: 0)
            self.assertIs(a, b, "the pass ran twice for one run")
        finally:
            self._restore(saved)

    def test_a_road_with_no_real_name_still_counts_but_is_never_named(self):
        """2,637 of the 5,999 local ways are grouped by cell and carry a class label as their
        name ("Secondary road"). Their kilometres are real; the name is not a route."""
        self.assertIsNone(bs._road_label({"name": "Secondary road", "kind": "secondary", "named": "cell"}))
        self.assertEqual(bs._road_label({"name": "Narowal Road", "kind": "primary", "named": "name"}),
                         "Narowal Road (primary)")
        self.assertEqual(bs._road_label({"name": "Islamabad Expressway", "kind": "trunk", "named": "ref"}),
                         "Islamabad Expressway (trunk)")
        # A road named by its OSM `ref` is a real route and is named; and the class is left off
        # when the name already carries it, the same rule _road_name uses for the national table,
        # so the Grand Trunk Road is not written "Grand Trunk Road (trunk)".
        self.assertEqual(bs._road_label({"name": "Grand Trunk Road", "kind": "trunk", "named": "ref"}),
                         "Grand Trunk Road")
        self.assertIsNone(bs._road_label(None))
        self.assertIsNone(bs._road_label({"name": "", "kind": "primary", "named": "name"}))

    def test_it_reads_both_networks(self):
        """46 of 163 districts carry no national road point, and Narowal, Sialkot, Mandi Bahauddin
        and Bhimber - the heart of the winter fog belt - are among them. Measured on the 28 Dec
        12Z run the national table carried NOTHING on days 3 and 4 while the local network carried
        333 km and 953 km, so dropping the local read would silence the statement on exactly the
        days the fog is forecast."""
        src = io.open(bs.__file__, encoding="utf-8").read()
        body = src[src.index("def fog_road_summary"):]
        self.assertIn('nets.append(("national", P))', body)
        self.assertIn('nets.append(("local", Q))', body)
        self.assertIn("_local_points()", body)


class TwoHazardsThatWereModelledButNeverDrawn(SimpleTestCase):
    """Rain and cold already rated every road point; neither had a card to draw it on.

    These two lanes add no model and no fetch - they point at report layers that are already
    built for every district, which is why they cost 11-20 ms rather than a forecast read.
    The test that matters here is that they are READ-ONLY views of the report's own classes.
    """

    def test_water_and_ice_are_lanes_now(self):
        self.assertIn("rain", bs.LANES)
        self.assertIn("cold", bs.LANES)

    def test_each_points_at_a_layer_the_district_report_already_carries(self):
        for hz in ("rain", "cold"):
            key = bs.LANES[hz]["key"]
            self.assertIn(key, dr.ROAD_SPECS, f"{hz} names a layer the report does not build")

    def test_neither_invents_a_threshold_of_its_own(self):
        # The bounds live in ROAD_SPECS. A lane that carried its own numbers could drift from
        # the map, which is the whole reason this module holds no model.
        for hz in ("rain", "cold"):
            lane = bs.LANES[hz]
            self.assertEqual(lane["lines"], "class")
            self.assertNotIn("bounds", lane)
            self.assertNotIn("labels", lane)

    def test_water_is_rated_on_the_rain_that_falls_and_ice_on_the_form_it_falls_in(self):
        self.assertEqual(bs.LANES["rain"]["key"], "ecmwf_total_precip")
        self.assertEqual(bs.LANES["cold"]["key"], "ecmwf_precip_type")

    def test_neither_claims_a_zone(self):
        # Zones are the snow-slide release-ground overlay. Water and ice have no such ground.
        self.assertIsNone(bs.LANES["rain"]["zone"])
        self.assertIsNone(bs.LANES["cold"]["zone"])

    def test_the_titles_say_what_happens_to_the_road_not_what_the_weather_is(self):
        self.assertEqual(bs.LANES["rain"]["title"], "Water over roads")
        self.assertEqual(bs.LANES["cold"]["title"], "Ice on roads")


class EachLaneIsCaveatedInItsOwnTerms(SimpleTestCase):
    """The generic LIMITS text is written about snow. Printing it under a rain card is a lie."""

    def test_water_and_ice_do_not_fall_back_to_the_snow_text(self):
        self.assertIsNot(bs._limits("rain"), bs.LIMITS)
        self.assertIsNot(bs._limits("cold"), bs.LIMITS)

    def test_no_lanes_caveat_mentions_a_hazard_it_is_not_about(self):
        wrong = {"rain": ("snow-slide", "avalanche", "release ground"),
                 "cold": ("snow-slide", "avalanche", "release ground"),
                 "fog": ("snow-slide", "avalanche", "release ground")}
        for hz, banned in wrong.items():
            text = bs._limits(hz).lower()
            for word in banned:
                self.assertNotIn(word, text, f"{hz} caveat talks about {word}")

    def test_every_road_caveat_still_refuses_to_claim_a_closure(self):
        # Each says it in its own words - fog leads with "not a visibility measurement" because
        # the thing it is most often mistaken for is a reading, not a closure report.
        for hz in ("snow", "avalanche", "landslide", "fog", "rain", "cold"):
            text = bs._limits(hz).lower()
            self.assertTrue("road-closure feed" in text or "not a closure" in text,
                            f"{hz} forgets to say it is not a closure")
            self.assertTrue("not an observation" in text or "not a visibility measurement" in text,
                            f"{hz} does not say it is a screening rather than a reading")

    def test_the_ice_caveat_admits_the_thing_it_cannot_know(self):
        # A glaze needs the PAVEMENT below freezing. NCOP models air. Saying so is the point.
        text = bs._limits("cold").lower()
        self.assertIn("road surface", text)
        self.assertIn("air temperature", text)

    def test_the_water_caveat_admits_it_has_no_drainage_model(self):
        text = bs._limits("rain").lower()
        self.assertTrue(any(w in text for w in ("culvert", "drainage")),
                        "the water caveat does not say ponding depends on drainage")


class TheCardDescribesTheNetworkOnTHISBoxsDisk(SimpleTestCase):
    """Production gets its CODE from git and its road network from a separate copy, because
    project/media/gefs is gitignored. The two can therefore be out of step for as long as it
    takes someone to copy a file - so the sentence about the network has to be generated from
    the file that is actually loaded, never from a constant typed beside the code.

    This was wrong in the other direction until 29 December 2026: the text named tertiary while
    the sampled set excluded it."""

    def _say(self, info):
        with mock.patch.object(bs, "_local_info", lambda: info):
            return bs._method("snow")["network"]

    def test_it_names_the_classes_the_stored_file_holds(self):
        say = self._say({"ready": True, "classes": ["trunk", "primary", "secondary"],
                         "total_km": 67020.6, "roads": 5999, "points": 155163, "step_km": 0.5})
        self.assertIn("trunk, primary and secondary network", say)
        self.assertNotIn("tertiary network", say)
        self.assertIn("67,021 km", say)
        self.assertIn("155,163 points", say)

    def test_the_same_code_says_tertiary_once_the_file_has_it(self):
        say = self._say({"ready": True, "classes": ["trunk", "primary", "secondary", "tertiary"],
                         "total_km": 161159.0, "roads": 13521, "points": 361953, "step_km": 0.5})
        self.assertIn("trunk, primary, secondary and tertiary network", say)
        self.assertIn("161,159 km", say)
        self.assertIn("361,953 points", say)

    def test_a_network_that_is_not_there_is_not_described_at_all(self):
        say = self._say({"ready": False})
        self.assertNotIn("Beyond the national table", say)

    def test_a_file_with_no_class_list_does_not_print_an_empty_phrase(self):
        # An older meta, or one written by a future version that renamed the field.
        say = self._say({"ready": True, "classes": None, "total_km": 1.0, "roads": 1,
                         "points": 2, "step_km": 0.5})
        self.assertIn("through-traffic network", say)
        self.assertNotIn("'s  network", say)

    def test_the_list_reads_like_an_operator_wrote_it(self):
        self.assertEqual(bs._listed(["trunk"]), "trunk")
        self.assertEqual(bs._listed(["trunk", "primary"]), "trunk and primary")
        self.assertEqual(bs._listed(["a", "b", "c"]), "a, b and c")


class TheFeatureCapShedsBytesNotRoads(SimpleTestCase):
    """The cap sorts LONGEST first and then truncates, so the stretches it sheds are always the
    shortest - two or three coordinates each. Measured 29 December 2026 across all 163 districts
    with the tertiary network: capping Lahore's 1,115 affected stretches at 400 removed 64% of
    its roads from the map and saved 5.8 kB gzipped. The payload is bounded by a district's
    POINT count, not by its stretch count, which is why this is a sanity ceiling and not a budget.
    """

    def test_the_cap_clears_the_densest_district_in_the_country(self):
        self.assertGreater(bs.LOCAL_MAX_FEATURES, 1_115,
                           "Lahore's rated stretches must fit, or its map is missing roads")

    def test_it_is_still_a_ceiling_and_not_a_blank_cheque(self):
        self.assertLess(bs.LOCAL_MAX_FEATURES, 20_000)

    def _local_body(self):
        src = io.open(bs.__file__, encoding="utf-8").read()
        i = src.index("def _local(")
        return src[i:src.index("\ndef ", i + 10)]

    def test_the_longest_stretches_are_the_ones_kept(self):
        body = self._local_body()
        self.assertIn('feats.sort(key=lambda f: -(f["properties"].get("km") or 0))', body)
        self.assertIn("feats[:LOCAL_MAX_FEATURES]", body)
        self.assertIn("dropped", body, "what was left out has to be reported, not hidden")

    def test_only_rated_stretches_are_sent_at_all(self):
        """A level-0 local road is already drawn underneath from vector tiles, so a grey copy of
        it would be payload for nothing - and that, not the cap, is what keeps a card small."""
        self.assertIn('int(f["properties"].get("lv") or 0) >= 1', self._local_body())


class NoFigureIsNotTheWorstClass(SimpleTestCase):
    """Fog is the only lane that can decline to answer. The stability term is read at 850 hPa, so
    where the ground rises above that level the pixel level is -1, meaning NO FIGURE - which is a
    different statement from "no fog" and the opposite of "high chance".

    Passed through to the drawing as -1 it indexes FOG_LABELS[-1], which IS "High chance", so a
    road too high to assess would have been painted the most severe colour on the map. Measured
    29 December 2026 it was 0 km on both networks nationwide, because roads follow valley floors -
    but the local network now reaches further up the valleys, and a run with a lower 850 hPa
    surface would reach it."""

    def test_the_label_list_really_does_wrap(self):
        # The premise of this whole class. If FOG_LABELS ever grows a "no figure" entry at the
        # end, this test fails and the guard below should be revisited rather than kept blindly.
        self.assertEqual(bs.FOG_LABELS[-1], "High chance")
        self.assertEqual(len(bs.FOG_LABELS), 3)

    def test_a_negative_level_is_folded_to_clear_before_it_is_drawn(self):
        src = io.open(bs.__file__, encoding="utf-8").read()
        i = src.index('out.update(_lines(P, sel, full_lv, zero, FOG_LABELS')
        head = src[max(0, i - 1400):i]
        self.assertIn("unknown = fog_lv < 0", head)
        self.assertIn("np.where(unknown, 0, fog_lv)", head)

    def test_the_kilometres_it_could_not_assess_are_reported_not_discarded(self):
        """Folding -1 into "clear" for the DRAWING is only honest if the kilometres are still
        counted somewhere - otherwise the card calls unassessable road clear."""
        src = io.open(bs.__file__, encoding="utf-8").read()
        self.assertIn('out["no_figure_km"] = no_fig_nat', src)
        self.assertIn('out["local"]["no_figure_km"] = no_fig_loc', src)

    def test_the_local_block_names_the_classes_the_file_holds(self):
        src = io.open(bs.__file__, encoding="utf-8").read()
        self.assertIn('block["classes"] = [c for c in (meta.get("classes") or []) if c]', src)


class TheCardExplainsAZeroInsteadOfJustPrintingIt(SimpleTestCase):
    """Measured on Mansehra, 29 December 2026: 31% of the DISTRICT is low enough for the index,
    and 100% of its 248 km of national road was assessed - all of it clear. An operator reading
    "the index applies to 31% of this district" directly above "potentially susceptible 0 km"
    naturally applies the first number to the second, and for roads that is usually wrong."""

    def setUp(self):
        self.js = io.open(_JS_BOARD, encoding="utf-8").read()
        # The DEFINITION, not the call site - the call is written earlier in the file.
        i = self.js.index("  #noFigureRow(doc, sv, L) {")
        self.fn = self.js[i:self.js.index("\n  }\n", i)]

    def test_both_networks_ask_the_same_question(self):
        self.assertIn("${this.#noFigureRow(doc, sv)}", self.js)
        self.assertIn("${this.#noFigureRow(doc, sv, L)}", self.js)

    def test_only_fog_can_decline_to_answer(self):
        self.assertIn('doc.hazard !== "fog"', self.fn)

    def test_unassessed_kilometres_are_named_as_such(self):
        self.assertIn("No figure", self.fn)
        self.assertIn("850 hPa", self.fn)

    def test_a_measured_zero_says_it_is_measured(self):
        self.assertIn("measured zero, not a gap", self.fn)
        self.assertIn("AREA", self.fn, "it must say which quantity the share above is of")

    def test_it_stays_silent_when_there_is_something_to_report(self):
        # A district WITH affected kilometres does not need the explanation; the figure speaks.
        self.assertIn('if (Number(sv?.km_affected || 0) > 0) return "";', self.fn)

    def test_a_district_with_no_network_at_all_gets_no_row(self):
        self.assertIn("if (!net) return \"\";", self.fn)

    def test_the_local_subtitle_no_longer_hard_codes_four_classes(self):
        self.assertNotIn("trunk / primary / secondary / tertiary", self.js)
        self.assertIn('(L.classes || []).join(" / ")', self.js)
