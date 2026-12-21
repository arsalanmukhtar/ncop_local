"""Tests for district_reports.py: the district maths on a tiny synthetic raster (no network)."""
from unittest import mock

import numpy as np
from django.test import SimpleTestCase

from . import district_reports as dr


def _fake_raster():
    # 2 districts on a 2 x 4 window: district 0 = left half, district 1 = right half.
    d = np.array([0, 0, 0, 0, 1, 1, 1, 1], np.int32)            # pixels sorted by district
    return {"meta": [{"name": "A", "province": "P", "division": "", "bbox": [0, 0, 1, 1], "centroid": [0, 0]},
                     {"name": "B", "province": "P", "division": "", "bbox": [1, 0, 2, 1], "centroid": [1, 0]}],
            "d": d, "n": 2, "counts": np.array([4, 4]), "starts": np.array([0, 4]),
            "pos": np.arange(8, dtype=np.int32), "shape": (2, 4),
            "lon": np.zeros(8, np.float32), "lat": np.zeros(8, np.float32)}


class DistrictMathTests(SimpleTestCase):
    def setUp(self):
        p = mock.patch.dict(dr._R, {"data": _fake_raster()})
        p.start()
        self.addCleanup(p.stop)

    def test_mean_max_ignore_missing(self):
        v = np.array([1, 3, np.nan, 2, 10, 10, 10, 50], np.float32)
        mean, mx, cover = dr.district_mean_max(v)
        self.assertAlmostEqual(mean[0], 2.0)
        self.assertAlmostEqual(mx[1], 50.0)
        self.assertAlmostEqual(cover[0], 0.75)

    def test_levels_from_bounds(self):
        lv = dr._level_of(np.array([0, 10, 25, 99, np.nan], np.float32), [10, 25, 50])
        self.assertEqual(lv.tolist(), [0, 1, 2, 3, -1])

    def test_district_level_needs_ten_percent_of_area(self):
        spec = {"bounds": [10, 50], "labels": ["a", "b", "c"], "exposure_from": 1}
        # A: one pixel of four reaches 50 (25% >= 10%) -> level 2; B: nothing reaches 10 -> level 0
        v = np.array([60, 0, 0, 0, 1, 1, 1, 1], np.float32)
        with mock.patch.object(dr, "exposure", return_value={"population": (np.array([0, 1, 4]), np.array([100, 50, 7], np.float32))}):
            rec = dr.frame_record(v, spec)
        self.assertEqual(rec["level"], [2, 0])
        self.assertEqual(rec["area_pct"], [25, 0])
        self.assertEqual(rec["exposed"]["population"], {"0": 100})        # only the pixel at >= level 1
        self.assertEqual(rec["national"]["population"], [57.0, 0.0, 100.0])

    def test_grid_sampling_nearest_cell(self):
        R = dr._R["data"]
        R["lon"][:] = [0.1, 0.9, 1.1, 1.9, 0.1, 0.9, 1.1, 1.9]
        R["lat"][:] = 0.0
        dr._cell_cache.clear()
        idx = dr.cell_index(0.0, 0.0, 1.0, -1.0, 2, 1)                 # cells centred on lon 0 and 1
        self.assertEqual(idx.tolist(), [0, 1, 1, -1, 0, 1, 1, -1])
        dr._cell_cache.clear()


class RoadImpactTests(SimpleTestCase):
    """road_impacts() on 5 synthetic road points, each in its own ECMWF cell."""

    def setUp(self):
        g = dr._EC
        # five cells along the first row: lon = 60.25, 60.5, ... ; lat = 37.75
        self.lon = np.array([g["west"] + g["res"] * k for k in range(5)], np.float32)
        self.lat = np.full(5, g["north"], np.float32)
        self.P = {"lon": self.lon, "lat": self.lat, "km": np.ones(5, np.float32), "road": np.array([0, 0, 0, 1, 1], np.int32),
                  "elev": np.array([2500, 1000, 3000, 500, 500], np.float32), "slope": np.full(5, 30, np.float32),
                  "ls_class": np.array([3, 1, 3, 2, 1], np.int8), "ls_src": np.full(5, 2, np.int8),
                  "av_class": np.array([3, 0, 1, 0, 0], np.int8), "av_src": np.full(5, 2, np.int8),
                  "rockfall": np.array([1, 0, 0, 0, 0], np.int8), "fs": np.array([0.8, 2, 2, 2, 2], np.float32),
                  "district": np.array([0, 0, 1, 1, 1], np.int32),
                  "roads": [{"code": "N-1", "name": "A", "kind": "highway", "km": 3.0}, {"code": "N-2", "name": "B", "kind": "highway", "km": 2.0}]}
        p1 = mock.patch.object(dr, "road_points", return_value=self.P)
        p2 = mock.patch.dict(dr._R, {"data": _fake_raster()})
        p1.start(); p2.start()
        self.addCleanup(p1.stop); self.addCleanup(p2.stop)

    def grid(self, vals):
        g = np.zeros((dr._EC["rows"], dr._EC["cols"]), np.float32)
        g[0, :5] = vals
        return g

    def test_rain_levels_and_ncop_landslide_matrix(self):
        # day 1: 150 mm (> 144 mm/24 h) on high, low ; 30 mm on high ; 30 on medium ; 5 on low
        recs, levels, spec, roads = dr.road_impacts("ecmwf_total_precip", [self.grid([150, 150, 30, 30, 5])])
        lv, adv = levels[0]
        self.assertEqual(lv.tolist(), [4, 4, 2, 2, 0])
        self.assertEqual(adv.tolist(), [2, 1, 1, 0, 0])       # Warning (high+exceeded), Watch (low+exceeded), Watch (high+rainy), Normal x2
        r0 = recs[0]["roads"]["0"]
        self.assertEqual(r0["km_ls_warning"], 1.0)
        self.assertEqual(r0["km_ls_watch"], 2.0)
        self.assertEqual(r0["km_rockfall"], 1.0)               # rockfall-prone point under an advisory
        self.assertEqual(r0["km_unstable"], 1.0)               # FS < 1 under an advisory
        self.assertAlmostEqual(r0["id_ratio"], round(150 / dr._id_thresholds_mm()[24], 2))
        self.assertEqual(recs[0]["national"]["km"], [1.0, 0.0, 2.0, 0.0, 2.0])

    def test_two_day_total_crosses_ncop_curve(self):
        # 90 + 90 mm = 180 mm in 48 h > 166.6 mm, though no single day reaches 144 mm
        recs, levels, _, _ = dr.road_impacts("ecmwf_total_precip", [self.grid([90, 0, 0, 0, 0]), self.grid([90, 0, 0, 0, 0])])
        self.assertEqual(levels[0][1][0], 1)                   # day 1: 90 mm on high susceptibility -> Watch (rainy)
        self.assertEqual(levels[1][1][0], 2)                   # day 2: 48 h total exceeds -> Warning

    def test_snow_levels_high_sections_and_avalanche_load(self):
        days = [self.grid([12, 12, 12, 0, 0]), self.grid([12, 0, 12, 0, 0]), self.grid([8, 0, 8, 0, 0])]
        recs, levels, _, _ = dr.road_impacts("ecmwf_snowfall", days)
        self.assertEqual(levels[0][0].tolist(), [3, 3, 3, 0, 0])
        self.assertEqual(recs[0]["roads"]["0"]["km_high"], 2.0)          # points at 2,500 and 3,000 m (not the 1,000 m one)
        # 3-day load: point 0 = 32 mm on high avalanche terrain -> Warning on day 3; point 2 = 32 mm on low terrain -> Watch
        self.assertEqual(levels[2][1].tolist()[:3], [2, 0, 1])
        # day 1: 12 mm on high terrain -> Watch (poor-conditions load); not yet critical
        self.assertEqual(levels[0][1][0], 1)

    def test_precip_type_severity(self):
        # categories: 1 rain, 2 freezing rain, 3 snow, 4 wet snow, 0 none
        recs, levels, _, _ = dr.road_impacts("ecmwf_precip_type", [self.grid([1, 2, 3, 4, 0])])
        self.assertEqual(levels[0][0].tolist(), [1, 4, 3, 2, 0])

    def test_not_applicable_layers(self):
        self.assertIsNone(dr.road_impacts("heat_index_fc", [self.grid([0, 0, 0, 0, 0])]))


class AreaHazardTests(SimpleTestCase):
    """Bilinear sampling of ECMWF points and the area-wide landslide / snow-slide rules on a 1 x 3 grid."""

    def setUp(self):
        g = dr._EC
        lon = np.array([[g["west"], g["west"] + 0.125, g["west"] + 0.25]], np.float32)   # on a point, halfway, next point
        lat = np.full((1, 3), g["north"], np.float32)
        self.cls = {"ls": np.array([[3, 1, 3]], np.int8), "av": np.array([[3, 0, 1]], np.int8),
                    "inside": np.ones((1, 3), bool), "district": np.zeros((1, 3), np.int32), "lon": lon, "lat": lat}
        p1 = mock.patch.object(dr, "area_classes", return_value=self.cls)
        p2 = mock.patch.dict(dr._R, {"data": _fake_raster()})
        p3 = mock.patch.object(dr, "landslide_check", return_value={})
        for p_ in (p1, p2, p3):
            p_.start()
            self.addCleanup(p_.stop)

    def grid(self, a, b):
        g = np.zeros((dr._EC["rows"], dr._EC["cols"]), np.float32)
        g[0, 0], g[0, 1] = a, b
        return g

    def test_bilinear_between_points(self):
        v = dr._cell_values([self.grid(100, 200)])[0]
        self.assertAlmostEqual(float(v[0, 0]), 100, places=3)
        self.assertAlmostEqual(float(v[0, 1]), 150, places=3)        # halfway between the two points
        self.assertAlmostEqual(float(v[0, 2]), 200, places=3)

    def test_area_landslide_rule(self):
        # 150 mm everywhere: exceeds 144 mm/24 h -> high on high-susceptibility cells, possible elsewhere
        out = dr.area_hazard("ecmwf_total_precip", [self.grid(150, 150)])
        self.assertEqual(out["_area_worst"].tolist(), [[2, 1, 2]])
        self.assertTrue(out["_has_landslide_area"])

    def test_area_snow_slide_rule(self):
        with mock.patch.object(dr, "snow_cover_modis", side_effect=RuntimeError("offline")):
            out = dr.area_hazard("ecmwf_snowfall", [self.grid(12, 12), self.grid(12, 12), self.grid(12, 12)])
        # 36 mm in 3 days: high on high snow-slide ground, nothing off snow-slide ground, possible on low ground
        self.assertEqual(out["_area_worst"].tolist(), [[2, 0, 1]])
        self.assertTrue(out["_has_snowcover"])


class OutlookFallbackTests(SimpleTestCase):
    """The PMD-shaped outlook written from ECMWF: rain is total minus snow; wording the story recognises."""

    def setUp(self):
        R = _fake_raster()
        R["meta"][0].update(name="Swat", province="Khyber Pakhtunkhwa")
        R["meta"][1].update(name="Astore", province="Gilgit Baltistan")
        p1 = mock.patch.dict(dr._R, {"data": R})
        today = dr.datetime.now(dr.timezone(dr.timedelta(hours=5))).date().isoformat()
        fr = [{"date": today, "key": today}]
        docs = {
            # Swat: 40 mm total, no snow -> heavy rain. Astore: 15 mm total, all snow -> snowfall only, no rain.
            "ecmwf_total_precip": {"frames": fr, "records": [{"mean": [40.0, 15.0], "max": [45, 16], "level": [2, 1]}], "run": "2026-12-02T00:00:00+00:00"},
            "ecmwf_snowfall": {"frames": fr, "records": [{"mean": [0.0, 15.0], "max": [0, 16], "level": [0, 3]}]},
            "heat_index_fc": {"frames": fr, "records": [{"mean": [10, 0], "max": [12, 0], "level": [0, 0]}]},
            "ecmwf_cyclone": {"frames": fr, "records": [{"mean": [30, 70], "max": [40, 75], "level": [0, 1]}]},
        }
        p2 = mock.patch.object(dr, "_outlook_docs", return_value=docs)
        for p_ in (p1, p2):
            p_.start()
            self.addCleanup(p_.stop)

    def test_text(self):
        o = dr.ecmwf_outlook()
        self.assertTrue(o["fallback"])
        self.assertIn("PMD outlook unavailable", o["issue_date"])
        day = o["days"][0]
        self.assertRegex(day["date"], r"^\d{1,2} \w+, \d{4} \w+day$")          # "2 December, 2026 Wednesday"
        t = day["outlook"]
        self.assertIn("Rain is expected in Khyber Pakhtunkhwa (Swat)", t)
        self.assertIn("Heavy rain (25 mm or more on average) is likely in Swat", t)
        self.assertNotIn("Astore)", t.split("Snowfall")[0])                     # snow is not reported as rain
        self.assertIn("Snowfall is expected over the hills of Gilgit-Baltistan (Astore)", t)
        self.assertIn("Heavy snowfall (10 cm or more) is likely in Astore", t)
        self.assertIn("Strong gusty winds (62 km/h or more) are expected in Astore", t)


class BareSnapshotTests(SimpleTestCase):
    """The Weekly Weather Watch puts six rain maps in one 3x2 grid. A full snapshot carries its
    own title band and its own legend block, and six copies of those at a sixth of the size are
    six unreadable duplicates, so the sheet asks for BARE panels and prints one key itself.

    What has to stay true is that 'bare' takes away ONLY the furniture around the map. The
    things drawn ON the map - roads, place names, the scale bar, the north arrow - are all
    positioned from `title_h`, so dropping the title band without moving them would slide every
    label 64 px off the ground it describes. The map must also be byte-for-byte the same height
    it is inside a full snapshot, and the two must not share a cache file.

    These render for real against the frames already on disk. Where a machine has none (a fresh
    clone, CI without media) there is nothing to render and the test says so rather than
    inventing a picture to pass against."""

    KEY = "ecmwf_total_precip"

    def _have_frames(self):
        try:
            from . import ews_layers as ews
            return bool((ews.get(self.KEY) or {}).get("frames"))
        except Exception:
            return False

    def setUp(self):
        if not self._have_frames():
            self.skipTest("no rendered ECMWF frames on this machine: nothing to snapshot")

    def test_bare_drops_the_furniture_and_keeps_the_map(self):
        from PIL import Image
        import io as _io
        bare = Image.open(_io.BytesIO(dr.snapshot_png(self.KEY, 0, bare=True)))
        full = Image.open(_io.BytesIO(dr.snapshot_png(self.KEY, 0, bare=False)))
        self.assertEqual(bare.size[0], full.size[0], "bare must not change the width")
        self.assertLess(bare.size[1], full.size[1], "bare still carries the title band or a legend")
        # the map itself is untouched: a bare panel is exactly the map, nothing above or below
        self.assertEqual(bare.size[1], dr._snap_grid()["H"],
                         "a bare panel is the map and only the map")

    def test_the_scale_bar_moves_up_with_the_map(self):
        """Everything drawn on the map is placed from `title_h`. If that offset were dropped for
        the canvas but not for the drawing, the furniture would land off the map entirely."""
        from PIL import Image
        import io as _io
        bare = Image.open(_io.BytesIO(dr.snapshot_png(self.KEY, 0, bare=True))).convert("RGB")
        H = bare.size[1]
        # The scale bar is dark ink in a white box at the foot of the map, bottom left. The PNG
        # is written through a 256-colour quantiser, so the white is near-white, not exact.
        px = list(bare.crop((10, H - 44, 190, H - 10)).getdata())
        self.assertGreater(sum(1 for p in px if min(p) > 240), 2000,
                           "no white scale-bar box at the foot of the bare map")
        self.assertGreater(sum(1 for p in px if max(p) < 60), 100,
                           "the box is there but the bar and its numbers are not")

    def test_no_two_variants_share_a_cache_file(self):
        """Each is a different picture of the same frame, so one cache name for two of them
        would serve whichever was asked for first for the rest of the run."""
        import inspect, itertools
        combos = list(itertools.product((False, True), repeat=4))
        names = [dr._snap_suffix(*c) for c in combos]
        self.assertEqual(len(set(names)), len(combos), "two variants share a cache name")
        self.assertIn("_snap_suffix(", inspect.getsource(dr.snapshot_png))
        # and the prune must keep them all, or each render would delete the others
        self.assertIn("_snap_all_suffixes()", inspect.getsource(dr._snap_encode))


class TheWatchPanelsAreDark(SimpleTestCase):
    """The Weekly Watch is printed on a navy sheet, so a white map panel sits on it like a
    hole. The panels are rendered in the Alidade Smooth Dark palette the board already offers
    as a basemap, and they carry district names, because the panels are the only place on the
    sheet that names a district on a map."""

    def test_both_palettes_are_complete_and_different(self):
        light, dark = dr.SNAP_PALETTE["light"], dr.SNAP_PALETTE["dark"]
        self.assertEqual(set(light), set(dark))            # no key readable in one theme only
        for k in light:
            self.assertNotEqual(light[k], dark[k], "%s is the same in both palettes" % k)

    def test_dark_land_is_darker_than_its_ink(self):
        # the whole point: if the fill were lighter than the text the panel would be unreadable
        P = dr.SNAP_PALETTE["dark"]
        for band in ("land_in", "land_out", "halo"):
            self.assertLess(sum(P[band]), sum(P["ink"]), "%s is not darker than the ink" % band)
        self.assertLess(sum(P["land_out"]), sum(P["land_in"]))      # outside Pakistan recedes

    def test_district_names_sit_below_the_cities_in_the_hierarchy(self):
        # cities and province names are drawn at 12 px; district names must not shout over them
        self.assertLess(dr.DLABEL_PX, 12)

    def test_no_label_overlaps_another_or_anything_already_placed(self):
        from PIL import Image, ImageDraw
        H = 1033
        # something already on the map, the way the scale bar and the cities are
        taken = [(0.0, H - 40.0, 260.0, float(H)), (900.0, 0.0, 1100.0, 60.0)]
        before = list(taken)
        im = Image.new("RGB", (dr.SNAP_W, H))
        n = dr._district_labels(ImageDraw.Draw(im), taken, 0, H, dr.SNAP_PALETTE["dark"])
        self.assertGreater(n, 50)                          # it must actually label the map
        self.assertEqual(len(taken), len(before) + n)      # every name placed was recorded
        for i, a in enumerate(taken):                      # nothing touches anything else
            for b in taken[i + 1:]:
                self.assertFalse(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3],
                                 "two labels overlap: %s %s" % (a, b))
        for box in taken[len(before):]:                    # and all of it is on the canvas
            self.assertGreaterEqual(box[0], 0)
            self.assertLessEqual(box[2], dr.SNAP_W)
            self.assertGreaterEqual(box[1], 0)
            self.assertLessEqual(box[3], H)

    def test_a_crowded_map_simply_drops_the_names_that_do_not_fit(self):
        from PIL import Image, ImageDraw
        H = 1033
        im = Image.new("RGB", (dr.SNAP_W, H))
        full = [(0.0, 0.0, float(dr.SNAP_W), float(H))]    # every pixel already spoken for
        self.assertEqual(dr._district_labels(ImageDraw.Draw(im), full, 0, H,
                                             dr.SNAP_PALETTE["dark"]), 0)


class TheSnapshotCacheKeepsEveryVariant(SimpleTestCase):
    """A suffix the prune does not know about is deleted by the next ordinary render, so the
    variant is never cached and is rebuilt on every export. That is what happened to the dark
    Watch panels on 21 Dec 2026, and it is silent - the only symptom is that it is slow."""

    def test_the_suffix_is_ordered_and_empty_when_nothing_is_on(self):
        self.assertEqual(dr._snap_suffix(False, False, False, False), "")
        self.assertEqual(dr._snap_suffix(True, True, False, False), "_roads_bare")
        self.assertEqual(dr._snap_suffix(True, True, True, True), "_roads_bare_dark_dl")

    def test_the_prune_keeps_every_suffix_the_cache_key_can_produce(self):
        import itertools
        every = set(dr._snap_all_suffixes())
        for combo in itertools.product((False, True), repeat=4):
            self.assertIn(dr._snap_suffix(*combo), every,
                          "the prune would delete %r" % (combo,))

    def test_the_variants_that_were_cached_before_are_still_cached(self):
        # renaming a suffix would silently throw away every snapshot on every server
        every = set(dr._snap_all_suffixes())
        for old in ("", "_roads", "_bare", "_roads_bare"):
            self.assertIn(old, every)

    def test_the_weekly_watch_panel_is_one_of_them(self):
        self.assertIn(dr._snap_suffix(True, True, True, True), dr._snap_all_suffixes())


class TheSnapshotViewTakesTheWatchFlags(SimpleTestCase):
    def test_dark_and_dlabels_reach_the_renderer(self):
        import inspect
        src = inspect.getsource(dr.DistrictReportSnapshotView)
        for flag in ("bare", "dark", "dlabels"):
            self.assertIn('request.GET.get("%s")' % flag, src)
        self.assertIn("bare=bare, dark=dark, dlabels=dlabels", src)
