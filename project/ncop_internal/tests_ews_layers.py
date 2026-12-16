"""Tests for the early-warning data layers (ews_layers.py). No network: builders are replaced."""
import re
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase

from . import ews_layers as L

FRONT = Path(settings.BASE_DIR).parent / "frontend" / "src"
JS = (FRONT / "modules" / "ews-data-layers.js").read_text(encoding="utf-8")


class HeatIndexTests(SimpleTestCase):
    def test_matches_noaa_table(self):
        # NOAA table: 90 F at 60% RH feels like 100 F; 100 F at 40% feels like 109 F.
        self.assertAlmostEqual(L.heat_index_c(32.22, 60), 37.8, delta=0.6)
        self.assertAlmostEqual(L.heat_index_c(37.78, 40), 42.8, delta=0.6)

    def test_mild_weather_uses_simple_formula(self):
        self.assertAlmostEqual(L.heat_index_c(20, 50), 19.7, delta=0.7)

    def test_humidity_from_dew_point(self):
        self.assertAlmostEqual(L.rh_from_dewpoint(30, 30), 100, places=6)
        self.assertAlmostEqual(L.rh_from_dewpoint(35, 20), 41.4, delta=1.0)


class CatalogueTests(SimpleTestCase):
    def test_every_layer_has_a_thumbnail_and_a_sidebar_entry(self):
        for key in (k for k, v in L.LAYERS.items() if not v.get("own_entry")):
            self.assertTrue((FRONT / "assets" / "images" / "layer_thumbnails" / f"ews_{key}.webp").exists(), key)
            self.assertIn(f"{key}:", JS, key)

    def test_slider_layers_are_the_ones_registered_for_the_slider(self):
        # The list spans several lines now, so strip all whitespace, not just spaces.
        registered = {k.strip() for k in re.search(r'for \(const key of \[([^\]]+)\]\) window\[key\]', JS)
                      .group(1).replace('"', "").split(",") if k.strip()}
        registered |= set(re.findall(r'window\.(\w+) = makeLoader\(', JS))
        if "for (const key of CAMS_KEYS) window[key] = makeLoader(key)" in JS:
            registered |= set(re.search(r"export const CAMS_KEYS = \[([^\]]+)\]", JS).group(1).replace('"', "").replace(" ", "").split(","))
        self.assertEqual(registered, {k for k, v in L.LAYERS.items() if v["temporal"]})

    def test_colours_match_the_frontend(self):
        for name, colours in (("heat", L.HEAT_COLORS), ("fire", L.FIRE_COLORS), ("no2", L.NO2_COLORS), ("aerosol", L.AER_COLORS)):
            js = re.search(rf"\b{name}: \[([^\]]+)\]", JS).group(1)
            self.assertEqual([c.strip().strip('"') for c in js.split(",")], colours, name)


def _payload(n=1):
    return {"frames": [{"date": f"2026-11-{20 + i}", "tile_url": "https://ee.example/maps/abc/tiles/{z}/{x}/{y}", "note": None} for i in range(n)],
            "source": "test"}


class ViewTests(SimpleTestCase):
    def setUp(self):
        L._cache.clear()
        L._failed.clear()
        self.rf = RequestFactory()
        for p in (mock.patch.object(L, "_ee", return_value=None), mock.patch.object(L, "render")):
            p.start()
            self.addCleanup(p.stop)

    def _swap(self, key, fn):
        p = mock.patch.dict(L.LAYERS, {key: {**L.LAYERS[key], "build": fn}})
        p.start()
        self.addCleanup(p.stop)

    def test_unknown_layer(self):
        r = L.EwsLayerFramesView.as_view()(self.rf.get("/"), key="nope")
        self.assertEqual(r.status_code, 404)

    def test_frames_are_built_once_and_cached(self):
        calls = []
        self._swap("viirs_fires", lambda ee: calls.append(1) or _payload(3))
        for _ in range(3):
            r = L.EwsLayerFramesView.as_view()(self.rf.get("/"), key="viirs_fires")
            self.assertEqual(r.status_code, 200)
        self.assertEqual(len(calls), 1)
        self.assertIn(b'"temporal": true', r.content)

    def test_failure_without_a_good_copy_is_503(self):
        self._swap("s5p_no2", lambda ee: (_ for _ in ()).throw(RuntimeError("down")))
        r = L.EwsLayerFramesView.as_view()(self.rf.get("/"), key="s5p_no2")
        self.assertEqual(r.status_code, 503)

    def test_failure_after_success_serves_last_good_copy_marked_stale(self):
        self._swap("s5p_no2", lambda ee: _payload(2))
        L.get("s5p_no2")
        L._cache["s5p_no2"] = (0, L._cache["s5p_no2"][1])          # expire it
        self._swap("s5p_no2", lambda ee: (_ for _ in ()).throw(RuntimeError("down")))
        out = L.get("s5p_no2")
        self.assertTrue(out["stale"])
        self.assertEqual(len(out["frames"]), 2)

    def test_tile_redirects_to_earth_engine(self):
        self._swap("open_buildings", lambda ee: _payload())
        r = L.EwsLayerTileView.as_view()(self.rf.get("/"), key="open_buildings", z=12, x=2913, y=1662)
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r["Location"], "https://ee.example/maps/abc/tiles/12/2913/1662")

    def test_slider_layers_have_no_tile_route(self):
        r = L.EwsLayerTileView.as_view()(self.rf.get("/"), key="heat_index_fc", z=1, x=1, y=1)
        self.assertEqual(r.status_code, 404)


class FrameTests(SimpleTestCase):
    def test_corners_are_in_mapbox_order(self):
        self.assertEqual(L.corners([60, 23, 80, 37.5]), [[60, 37.5], [80, 37.5], [80, 23], [60, 23]])


class CamsTests(SimpleTestCase):
    def test_every_cams_layer_has_a_loader_and_matching_legend_colours(self):
        for key, spec in L.CAMS.items():
            self.assertIn(f'"{key}"', JS, key)
            m = re.search(rf"\b{key}: \{{ (stepped|gradient): (AQI6|\[[^\]]+\])", JS)
            self.assertIsNotNone(m, key)
            colours = (spec["classes"][1] if "classes" in spec else spec["palette"])
            js = m.group(2)
            js_list = re.search(r"const AQI6 = \[([^\]]+)\]", JS).group(1) if js == "AQI6" else js.strip("[]")
            self.assertEqual([c.strip().strip('"') for c in js_list.split(",")], colours, key)

    def test_steps_use_the_newest_run(self):
        from datetime import datetime, timezone
        fake = mock.MagicMock()
        fake.Dictionary.return_value.getInfo.return_value = {
            "i": ["a", "b"], "r": ["2026-11-28T00:00:00", "2026-11-28T12:00:00"], "h": [36, 24]}   # same valid time
        L._cams_plan.update(at=0, plan=None)
        plan = L.cams_plan(fake)
        self.assertEqual(plan[datetime(2026, 11, 29, 12, tzinfo=timezone.utc)][0], "b")
        L._cams_plan.update(at=0, plan=None)


class EcmwfLayerTests(SimpleTestCase):
    def test_new_weather_layer_colours_match_the_frontend(self):
        def js_list(name, field):
            body = re.search(rf"export const {name} = \{{(.*?)\}};", JS, re.S).group(1)
            return [c.strip().strip('"') for c in re.search(rf"{field}: \[([^\]]+)\]", body).group(1).split(",")]
        self.assertEqual(js_list("PTYPE_LEGEND", "colors"), [c for _, _, c in L.PTYPE])
        self.assertEqual(js_list("CLOUD_LEGEND", "colors"), [c for _, _, c in L.CLOUD_TYPES])
        self.assertEqual(js_list("SNOW_LEGEND", "colors"), L.SNOW_COLORS)
        self.assertEqual([float(x) for x in js_list("SNOW_LEGEND", "bounds")], L.SNOW_BOUNDS[1:])
        self.assertEqual(js_list("STORM_LEGEND", "colors"), L.STORM_COLORS)
        self.assertEqual([float(x) for x in js_list("STORM_LEGEND", "bounds")], L.STORM_BOUNDS[1:])
