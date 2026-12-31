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


class ThePmdPanelPath(SimpleTestCase):
    """ECMWF publishes its open precipitation raster once a day, so an hour sheet drawn from
    it can only ever show whole days. PMD WRF publishes rolling 3/6/12/24-hour totals at
    hourly steps, and those are what the 24 and 48-hour Watch sheets draw. This renders them
    through the SAME code as an ECMWF panel, so two models' maps can sit on one sheet and
    differ only in the weather they show."""

    def test_the_accumulations_offered_are_the_ones_the_api_serves(self):
        self.assertEqual(sorted(dr.PMD_PRED_ELEMENTS), ["daytpe", "hourtpe", "sixtpe", "twelvetpe"])
        self.assertEqual(dr.PMD_PRED_ELEMENTS["sixtpe"], 6)
        self.assertEqual(dr.PMD_PRED_ELEMENTS["daytpe"], 24)

    def test_an_unknown_element_never_reaches_a_path(self):
        with self.assertRaises(KeyError):
            dr.snapshot_pmd_png("../../etc", "20261221000000_20261221060000")

    def test_a_stamp_that_is_not_two_timestamps_is_refused(self):
        """It arrives from a query string, so `..` in it would walk out of the media folder."""
        for bad in ("", "..", "../../secret", "20261221000000", "2026_2026",
                    "20261221000000_20261221060000.png", "../20261221000000_20261221060000"):
            with self.assertRaises(ValueError, msg="accepted %r" % bad):
                dr.snapshot_pmd_png("sixtpe", bad)

    def test_a_frame_that_was_never_rendered_is_not_an_error_page(self):
        # the sheet falls back to an ECMWF day panel, so this is a normal answer
        with self.assertRaises(FileNotFoundError):
            dr.snapshot_pmd_png("sixtpe", "19990101000000_19990101060000")

    def test_an_external_frame_is_always_bare_and_carries_no_road_impacts(self):
        import inspect
        src = inspect.getsource(dr.snapshot_png)
        self.assertIn('bare, layer, frames, f = True,', src)      # bare is forced, not requested
        self.assertIn("if ext is None and key in ROAD_SPECS:", src)
        self.assertIn("legend = [] if ext is not None else _snap_legend(key)", src)

    def test_the_title_block_is_not_computed_for_a_frame_that_has_no_layer(self):
        """It reads f["date"] and ews.LAYERS[key], and an external frame has neither. Computing
        it unconditionally is what made the first PMD panel raise KeyError."""
        import inspect
        src = inspect.getsource(dr.snapshot_png)
        i = src.index('title = unit = when_txt = ""')
        self.assertLess(i, src.index('when = f.get("time")'), "the title block is outside the guard")

    def test_an_external_folder_is_pruned_by_run_not_by_a_frame_list(self):
        """Its frame list is empty, so the ordinary prune would delete every panel but the one
        it had just written and each export would re-render all of them."""
        import inspect
        self.assertIn('keep_prefix = None if ext is None else "_".join(stem.split("_")[:2]) + "_"',
                      inspect.getsource(dr.snapshot_png))
        enc = inspect.getsource(dr._snap_encode)
        self.assertIn("if keep_prefix is not None and old.startswith(keep_prefix):", enc)

    def test_the_keep_prefix_is_the_run_so_one_run_survives_whole(self):
        stem = "sixtpe_20261221000000_20261222050000"
        self.assertEqual("_".join(stem.split("_")[:2]) + "_", "sixtpe_20261221000000_")


class ThePmdSnapshotEndpoint(SimpleTestCase):
    def test_bad_input_is_404_and_never_a_traceback(self):
        from django.test import Client
        c = Client()
        for url in ("/api/district-reports/pmd/nosuch/snapshot/20261221000000_20261221060000.png",
                    "/api/district-reports/pmd/sixtpe/snapshot/19990101000000_19990101060000.png"):
            r = c.get(url, HTTP_HOST="127.0.0.1")
            self.assertEqual(r.status_code, 404, url)

    def test_the_predictions_api_publishes_the_ramp_its_pngs_were_coloured_with(self):
        """The Watch prints a colour key under PMD panels. A second copy of these stops would
        drift from the maps with nothing on the page revealing it."""
        import inspect
        from . import views
        src = inspect.getsource(views.PmdMonitorPredictionsAPIView)
        self.assertIn('"stops":   [[v, list(rgb)] for v, rgb in cfg.get("stops", [])]', src)


class TheSnapshotCanBeFramedOnPartOfTheCountry(SimpleTestCase):
    """`?bbox=` re-renders a map over one region instead of cropping the national one.

    It is a RE-RENDER on purpose. A Gilgit-Baltistan alert on a map of Pakistan shows the
    hazard at a sixth of the page, and a crop of that map would be the same few hundred
    pixels blown up. Rebuilding the grid for the region gives the full 1,100 px to that
    region, so the district names, the roads and the scale bar are drawn to the frame rather
    than scaled with it.

    The cache is the thing worth pinning. Boxes are quantised, so one province always reuses
    one folder rather than rendering afresh on every pixel of difference in a bbox; and a
    boxed render lives in its OWN folder, because the prune inside a folder deletes anything
    that is not a current frame and a national render must not be able to delete the alert
    sheet's province maps - exactly the bug the dark Weekly Watch panels hit.
    """

    def test_a_box_is_rounded_outwards_so_quantising_never_clips(self):
        w, e, s, n = dr._box_from_token(dr._box_token((70.61, 74.19, 33.31, 36.92)))
        self.assertLessEqual(w, 70.61)
        self.assertLessEqual(s, 33.31)
        self.assertGreaterEqual(e, 74.19)
        self.assertGreaterEqual(n, 36.92)

    def test_two_nearby_boxes_share_one_cache_folder(self):
        """Otherwise every rebuild of the district boundaries is a fresh render of every map."""
        self.assertEqual(dr._box_token((70.61, 74.19, 33.31, 36.92)),
                         dr._box_token((70.70, 74.11, 33.40, 36.88)))

    def test_a_box_is_never_allowed_outside_the_district_window(self):
        w, e, s, n = dr._box_from_token(dr._box_token((-10, 400, -90, 90)))
        self.assertGreaterEqual(w, dr._WIN["west"])
        self.assertLessEqual(e, dr._WIN["east"])
        self.assertGreaterEqual(s, dr._WIN["south"])
        self.assertLessEqual(n, dr._WIN["north"])

    def test_a_boxed_render_keeps_its_own_cache_folder(self):
        """A national render prunes its folder down to the current frames. If a boxed map sat
        in the same folder it would be deleted the next time anyone opened the layer."""
        import inspect
        src = inspect.getsource(dr.snapshot_png)
        self.assertIn('folder = os.path.join(_root(), "snapshots", key, *( [_box_token(box)] if box else []))', src)

    def test_the_grid_the_roads_and_the_scale_bar_all_follow_the_box(self):
        """A map drawn for one window with roads projected for another is not a map."""
        import inspect
        src = inspect.getsource(dr.snapshot_png)
        self.assertIn("g = _snap_grid(box)", src)
        self.assertIn('rx, ry = _xy(P["lon"], P["lat"], title_h, H, box)', src)
        self.assertIn('w_deg = (box[1] - box[0]) if box else (_WIN["east"] - _WIN["west"])', src)
        self.assertIn("_district_labels(d, taken, title_h, H, PAL, view=box)", src)

    def test_the_scale_bar_is_a_round_number_chosen_from_the_view(self):
        """A fixed 200 km bar spans the whole width of a one-province frame and reads as a
        border rather than a scale."""
        import inspect
        self.assertIn("bar_km = next((v for v in (10, 20, 25, 50, 100, 150, 200, 250, 300, 500)",
                      inspect.getsource(dr.snapshot_png))

    def test_district_names_grow_with_a_tighter_frame(self):
        """11 px was measured for the NATIONAL map, where 163 names compete for 1,100 px. The
        same 11 px on a one-province frame wastes the room the frame bought."""
        import inspect
        self.assertIn("min(2.0, max(1.0, ((_WIN[\"east\"] - _WIN[\"west\"]) / (view[1] - view[0])) ** 0.5))",
                      inspect.getsource(dr._district_labels))

    def test_the_view_box_does_not_shadow_the_label_box(self):
        """Both were called `box`, so the second label placed fed its own text rectangle back
        in as the map window and every coordinate after it came out NaN."""
        import inspect
        sig = inspect.signature(dr._district_labels)
        self.assertIn("view", sig.parameters)
        self.assertNotIn("box", sig.parameters)


class TheSnapshotViewTakesABox(SimpleTestCase):
    def setUp(self):
        from django.test import Client
        self.c = Client()

    def _get(self, q):
        return self.c.get(f"/api/district-reports/ecmwf_total_precip/snapshot/0.png?{q}", HTTP_HOST="127.0.0.1")

    def test_a_malformed_box_is_refused_rather_than_ignored(self):
        """Ignoring it would quietly send a national map where a province was asked for."""
        for q in ("bbox=1,2,3", "bbox=a,b,c,d", "bbox=70,34,x,37"):
            self.assertEqual(self._get(q).status_code, 400, q)
        # An EMPTY bbox is "not asked for", not "asked for badly": the national map is right.
        self.assertIn(self._get("bbox=").status_code, (200, 503))

    def test_a_box_too_small_to_draw_is_refused(self):
        """Below about half a degree the relief and the district raster have nothing left."""
        self.assertEqual(self._get("bbox=70.0,34.0,70.2,34.1").status_code, 400)


class TheMapLegendIsAvailableAsData(SimpleTestCase):
    """A sheet that prints the map small cannot use the legend drawn on it: scaled to a
    quarter, 12 px legend text is a grey line. The alert sheet sets the key in its own type,
    which means it needs the colours as data - from the same function the renderer draws
    from, so the printed key and the drawn one cannot disagree."""

    def test_every_renderable_layer_has_a_colour_key(self):
        """Five of them had none, so their maps printed a coloured field with nothing to read
        it by - in the district reports as well as on the alert sheet."""
        for key in dr.ECMWF:
            self.assertTrue(dr._snap_legend(key), f"{key} has no legend")

    def test_the_cold_key_is_written_in_the_temperatures_a_reader_sees(self):
        """The layer is banded on the NEGATED temperature so the class counter can count up
        (ews_layers.build_cold). Printing those numbers would put +15 °C on the coldest band."""
        labs = [lab for _, lab in dr._snap_legend("ecmwf_min_temp")]
        self.assertEqual(labs[0], "0 to 4 \u00b0C")
        self.assertEqual(labs[-1], "-15 \u00b0C or below")

    def test_every_band_of_a_layer_gets_one_colour_and_one_label(self):
        from . import ews_layers as ews
        self.assertEqual(len(dr._snap_legend("ecmwf_runoff")), len(ews.RUNOFF_COLORS))
        self.assertEqual(len(dr._snap_legend("ecmwf_soil_moisture")), len(ews.SOIL_COLORS))
        self.assertEqual(len(dr._snap_legend("ecmwf_cape")), len(ews.CAPE_COLORS))
        self.assertEqual(len(dr._snap_legend("ecmwf_temp_2m")), len(ews.TEMP_COLORS))

    def test_the_lowest_temperature_layer_has_a_title_and_a_unit(self):
        """It was the one ECMWF key with no entry, and the unit in the legend labels is read
        from that table - so its bands came out as bare numbers."""
        self.assertEqual(dr.SNAP_TITLES["ecmwf_min_temp"], ("Lowest air temperature of the day", "\u00b0C"))

    def test_the_endpoint_serves_the_key_and_refuses_an_unknown_layer(self):
        import json
        from django.test import Client
        c = Client()
        r = c.get("/api/district-reports/ecmwf_total_precip/legend.json", HTTP_HOST="127.0.0.1")
        self.assertEqual(r.status_code, 200)
        body = json.loads(r.content)
        self.assertEqual(body["unit"], "mm")
        self.assertTrue(all(len(x) == 2 and x[0].startswith("#") for x in body["legend"]))
        self.assertEqual(c.get("/api/district-reports/nosuch/legend.json", HTTP_HOST="127.0.0.1").status_code, 404)

class AMonthOldExposureFileIsStillUsed(SimpleTestCase):
    """The outage this prevents, written down.

    Most of the exposure classes - schools, health facilities, bridges, roads, built-up
    land - come from the GeoServer at 172.18.7.35, which was unreachable through December
    2026. The exposure file on this machine and on production was written on 3 December
    2026, and EXPOSURE_MAX_AGE_S is thirty days, so on 2 January 2027 it goes stale.

    The old code read NOTHING once it was stale: it started a rebuild that could not
    finish without that host and returned None, so exposed() returned {} and
    exposure_totals() returned None, and every "people affected", every school and every
    kilometre of road fell off the board and out of every report - while a usable file
    sat on disk. These tests pin the rule that replaced it: a file that exists is served,
    however old, and the rebuild happens underneath it.
    """

    def setUp(self):
        import os, tempfile
        d = tempfile.mkdtemp()
        self.path = os.path.join(d, "_district_exposure_test.npz")
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        p = mock.patch.object(dr, "_exposure_path", lambda: self.path)
        p.start(); self.addCleanup(p.stop)
        r = mock.patch.dict(dr._E, {"data": None, "building": False, "failed_at": 0.0,
                                    "error": None, "stale": False, "mtime": None}, clear=False)
        r.start(); self.addCleanup(r.stop)

    def _file(self, age_days):
        """A file on disk, aged by moving its mtime back."""
        import os, time
        open(self.path, "wb").write(b"not really an npz")
        t = time.time() - age_days * 86400
        os.utime(self.path, (t, t))

    @staticmethod
    def _reads(payload):
        return mock.patch.object(dr, "_read_exposure", lambda _p: payload)

    # ------------------------------------------------------------ the regression
    def test_a_stale_file_is_served_rather_than_withheld(self):
        self._file(40)
        payload = {"population": (np.array([0]), np.array([1.0]))}
        with self._reads(payload), mock.patch.object(dr, "_build_exposure",
                                                     side_effect=OSError("172.18.7.35 unreachable")):
            got = dr.exposure(block=True)
        self.assertEqual(got, payload, "a 40-day-old exposure file must still be served")
        self.assertTrue(dr._E["stale"])

    def test_it_is_still_served_after_the_rebuild_has_failed(self):
        """The second call is the one that used to matter: the board asks per layer."""
        self._file(40)
        payload = {"population": (np.array([0]), np.array([1.0]))}
        with self._reads(payload), mock.patch.object(dr, "_build_exposure",
                                                     side_effect=OSError("down")):
            dr.exposure(block=True)
            for _ in range(5):
                self.assertEqual(dr.exposure(block=True), payload)
        self.assertIsNotNone(dr._E["error"])

    def test_exposed_and_totals_do_not_go_empty_on_a_stale_file(self):
        """The symptom an operator would actually see: people and schools off the board."""
        self._file(40)
        payload = {"population": (np.array([0, 4]), np.array([10.0, 20.0]))}
        with mock.patch.dict(dr._R, {"data": _fake_raster()}), self._reads(payload), \
             mock.patch.object(dr, "_build_exposure", side_effect=OSError("down")):
            level = np.full(8, 3)
            out = dr.exposed(level, 2)
            tot = dr.exposure_totals()
        self.assertIn("population", out)
        self.assertEqual(list(out["population"]), [10.0, 20.0])
        self.assertIsNotNone(tot)

    # ------------------------------------------------------------ still rebuilds
    def test_a_stale_file_still_asks_for_a_new_one(self):
        """Serving stale must not mean giving up on fresh."""
        self._file(40)
        with self._reads({"population": (np.array([0]), np.array([1.0]))}) , \
             mock.patch.object(dr, "_build_exposure", side_effect=OSError("down")) as b:
            dr.exposure(block=True)
        self.assertEqual(b.call_count, 1)

    def test_a_rebuild_that_succeeds_replaces_the_stale_data(self):
        self._file(40)
        old = {"population": (np.array([0]), np.array([1.0]))}
        new = {"population": (np.array([1]), np.array([2.0]))}
        seq = [old, new]

        def build(_p):
            import os, time
            os.utime(self.path, None)              # a real build rewrites the file

        with mock.patch.object(dr, "_read_exposure", lambda _p: seq.pop(0)), \
             mock.patch.object(dr, "_build_exposure", build):
            self.assertEqual(dr.exposure(block=True), new)
        self.assertFalse(dr._E["stale"])
        self.assertIsNone(dr._E["error"])

    # ------------------------------------------------------------ unchanged behaviour
    def test_a_fresh_file_is_served_and_nothing_is_rebuilt(self):
        self._file(1)
        payload = {"population": (np.array([0]), np.array([1.0]))}
        with self._reads(payload), mock.patch.object(dr, "_build_exposure") as b:
            self.assertEqual(dr.exposure(block=True), payload)
            dr.exposure(block=True)
        b.assert_not_called()
        self.assertFalse(dr._E["stale"])

    def test_with_no_file_at_all_it_still_returns_none_and_builds(self):
        """Nothing on disk is a different situation from something old on disk."""
        with mock.patch.object(dr, "_build_exposure", side_effect=OSError("down")) as b:
            self.assertIsNone(dr.exposure(block=True))
        self.assertEqual(b.call_count, 1)

    def test_an_unreadable_file_does_not_raise_into_the_board_build(self):
        """exposure() is called in the middle of building a report; it must not throw."""
        self._file(1)
        with mock.patch.object(dr, "_read_exposure", side_effect=ValueError("truncated npz")), \
             mock.patch.object(dr, "_build_exposure", side_effect=OSError("down")):
            self.assertIsNone(dr.exposure(block=True))

    # ------------------------------------------------------------ it says so
    def test_the_age_is_published_rather_than_hidden(self):
        self._file(40)
        with self._reads({"population": (np.array([0]), np.array([1.0]))}), \
             mock.patch.object(dr, "_build_exposure", side_effect=OSError("down")):
            info = dr.exposure_info()
        self.assertTrue(info["ready"])
        self.assertTrue(info["stale"])
        self.assertAlmostEqual(info["age_days"], 40.0, delta=0.2)
        self.assertEqual(info["max_age_days"], 30)

    def test_a_fresh_store_reports_itself_fresh(self):
        self._file(1)
        with self._reads({"population": (np.array([0]), np.array([1.0]))}):
            info = dr.exposure_info()
        self.assertFalse(info["stale"])
        self.assertAlmostEqual(info["age_days"], 1.0, delta=0.2)

    # ------------------------------------------------------------ the knobs
    def test_a_failed_rebuild_is_retried_less_often_when_we_already_have_data(self):
        """With usable data in hand nothing is broken, so do not sit on a dead host's
        timeout every five minutes for weeks."""
        self.assertGreater(dr.STALE_RETRY_S, dr.FAIL_S)
        self._file(40)
        payload = {"population": (np.array([0]), np.array([1.0]))}
        with self._reads(payload), mock.patch.object(dr, "_build_exposure",
                                                     side_effect=OSError("down")) as b:
            dr.exposure(block=True)
            dr._E["failed_at"] = __import__("time").time() - (dr.FAIL_S + 30)
            dr.exposure(block=True)                 # past FAIL_S, inside STALE_RETRY_S
        self.assertEqual(b.call_count, 1, "a stale-but-usable store must not retry on the FAIL_S clock")

    def test_the_thirty_day_clock_itself_is_unchanged(self):
        """The fix is what is SERVED past the deadline, not moving the deadline. Stretching
        the window would only hide how old the file is."""
        self.assertEqual(dr.EXPOSURE_MAX_AGE_S, 30 * 86400)


class WetBulbReportTests(SimpleTestCase):
    """The wet bulb rides the heat report: same Earth Engine call, no level of its own."""

    def setUp(self):
        p = mock.patch.dict(dr._R, {"data": _fake_raster()})
        p.start()
        self.addCleanup(p.stop)

    def test_it_reports_a_mean_and_a_peak_per_district_per_frame(self):
        grid = np.array([[20, 22, 24, 26], [30, 30, 30, 36]], np.float32)
        recs = dr._wetbulb_records([grid, grid], np.arange(8))
        self.assertEqual(len(recs), 2)
        self.assertEqual(recs[0]["mean"], [23.0, 31.5])
        self.assertEqual(recs[0]["max"], [26.0, 36.0])

    def test_it_assigns_no_level_and_no_area_share(self):
        """The whole point. Two laboratories disagree about where the human limit is, so a
        level here would be an invented threshold - see WETBULB_NOTE. If a future edit routes
        this through frame_record, a `bounds` key would silently start producing levels."""
        recs = dr._wetbulb_records([np.full((2, 4), 33.0, np.float32)], np.arange(8))
        self.assertEqual(set(recs[0]), {"mean", "max"})
        for banned in ("level", "area_pct", "share", "bounds"):
            self.assertNotIn(banned, recs[0])

    def test_cells_outside_the_grid_become_missing_not_zero(self):
        idx = np.array([0, 1, 2, 3, -1, -1, -1, -1])
        recs = dr._wetbulb_records([np.array([[5, 5, 5, 5], [9, 9, 9, 9]], np.float32)], idx)
        self.assertEqual(recs[0]["mean"][0], 5.0)
        self.assertIsNone(recs[0]["mean"][1])

    def test_the_band_is_the_two_published_limits(self):
        self.assertEqual(dr.WETBULB_BAND, (31.0, 35.0))

    def test_the_note_names_both_studies_that_disagree(self):
        n = dr.WETBULB_NOTE
        self.assertIn("Sherwood & Huber 2010", n)
        self.assertIn("Vecellio et al. 2022", n)
        self.assertIn("Stull 2011", n)

    def test_the_note_states_the_two_limits_that_point_the_dangerous_way(self):
        n = dr.WETBULB_NOTE.lower()
        # Dry heat: the measured limit is LOWER, so this band under-warns in Sindh/Balochistan.
        self.assertIn("under-warns", n)
        self.assertIn("sindh and balochistan", n)
        # And the formula is fitted only to 50 degC, which Pakistan exceeds.
        self.assertIn("50 degc", n)
        self.assertIn("extrapolation", n)

    def test_the_note_refuses_to_be_read_as_a_trigger(self):
        n = dr.WETBULB_NOTE.lower()
        self.assertIn("no level", n)
        self.assertIn("never a trigger", n)
        for soft in ("is safe", "guarantees", "proven threshold", "definitive"):
            self.assertNotIn(soft, n, f"the note has been softened with {soft!r}")


class WetBulbCostsNoExtraEarthEngineCallTests(SimpleTestCase):
    """The optimisation claim, pinned in source.

    Wet bulb is a function of the two bands the heat index already pulls, so it must ride the
    SAME computePixels request. Measured 31 Dec 2026: 3 bands 0.7 s, 6 bands 1.3 s, one round
    trip either way - and Earth Engine was returning 429s that day, so a second request on the
    most expensive key is exactly what must not be added.
    """

    def _src(self):
        import inspect
        return inspect.getsource(dr.build_ecmwf)

    def test_both_metrics_go_into_one_compute_stack(self):
        src = self._src()
        self.assertIn("_compute_stack(ee, imgs + wb_imgs)", src)
        self.assertEqual(src.count("_compute_stack("), 1,
                         "a second _compute_stack would be a second Earth Engine round trip")

    def test_the_prose_is_not_repeated_on_every_report_response(self):
        """DistrictReportView passes through every key that does not start with "_", so a note
        left in `extra` would ship ~1.1 kB of unchanging text on every heat district-report
        response in addition to the board document that already carries it once."""
        src = self._src()
        self.assertIn('extra["wetbulb"] = _wetbulb_records(wb_grids, idx)', src)
        self.assertNotIn('extra["wetbulb_note"]', src)
        self.assertNotIn('extra["wetbulb_band"]', src)

    def test_wet_bulb_is_only_computed_for_the_heat_key(self):
        self.assertIn('if key == "heat_index_fc" else []', self._src())

    def test_the_wet_bulb_reuses_the_heat_windowing_rule(self):
        """It passes heat_fn rather than copying the measured 144 h rule, which is the one
        piece of this pipeline most likely to drift if transcribed twice."""
        import inspect
        self.assertIn("heat_fn=ews._wet_bulb_image", self._src())
        img_src = inspect.getsource(dr._ecmwf_images)
        self.assertIn("heat_fn = heat_fn or ews._heat_index_image", img_src)
        # and the heat index must still be what you get when nobody asks for anything
        self.assertNotIn("ews._heat_index_image(ee, i)", img_src)
        self.assertIn("heat_fn(ee, i)", img_src)
