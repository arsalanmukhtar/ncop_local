"""Road susceptibility on the Decision Board's map: a SLICE of the Snowfall report, not a model.

The whole point of board_susceptibility is that it adds no science. Every threshold, every
class and every colour comes from district_reports.ROAD_SPECS and road_impacts - the model the
Snowfall report PDF already prints - and this module only cuts those arrays down to one
district and one forecast day. So most of these tests exist to stop that being quietly undone:
by someone who adds a "better" threshold here, or who lets a static terrain class and a
forecast class blur into one number, or who writes "road closed" where the data says "likely".
"""
import json

import numpy as np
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
        a = out["stats"]["area"]
        self.assertEqual(a["people"], 72911)
        self.assertEqual(a["schools"], 36)
        # Never mixed into the road totals.
        for k in ("km_affected", "km_motorway", "by_class"):
            self.assertNotIn("people", json.dumps(out["stats"][k]))

    def test_a_missing_area_count_is_none_not_zero(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        self.assertIsNone(out["stats"]["area"]["airports"])
        self.assertIsNone(out["stats"]["area"]["motorways_km"])

    def test_the_method_names_all_three(self):
        with Fake(self):
            _, out = bs.build("Swat", 0)
        for k in ("static", "dynamic", "exposure", "network"):
            self.assertIn(k, out["method"])
        self.assertIn("changes with the weather", out["method"]["static"])
        self.assertIn("DIFFERENT method", out["method"]["exposure"])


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

    def test_a_day_past_the_forecast_is_clamped_not_an_error(self):
        with Fake(self):
            st, out = bs.build("Swat", 99)
        self.assertEqual(st, "ok")
        self.assertEqual(out["day"], 2)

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
