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


def _psychrometric_tw(T, rh, P=101.325):
    """An INDEPENDENT wet bulb: bisection on the psychrometer equation, not Stull's fit.

    This exists so the test does not merely check wet_bulb_c against itself. Saturation
    vapour pressure is Magnus/Tetens; A = 6.6e-4 /degC is the standard ventilated
    psychrometer constant at sea level.
    """
    import math

    def es(t):
        return 0.61094 * math.exp(17.625 * t / (t + 243.04))

    e = rh / 100.0 * es(T)
    lo, hi = -60.0, T
    for _ in range(200):
        mid = (lo + hi) / 2
        if es(mid) - 6.6e-4 * P * (T - mid) < e:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


class WetBulbTests(SimpleTestCase):
    """Stull (2011). The wet bulb is the second heat metric, and the one the South Asian
    mortality literature is actually built on - see district_reports.WETBULB_NOTE."""

    def test_the_papers_own_worked_value(self):
        # Stull (2011) Fig. 1 / Table 1: 20 degC air at 50% RH gives a 13.7 degC wet bulb.
        self.assertAlmostEqual(L.wet_bulb_c(20, 50), 13.7, delta=0.1)

    def test_it_agrees_with_an_independent_psychrometric_solution_where_it_matters(self):
        # The warm half is the half Pakistan's heat season lives in. Measured 31 Dec 2026, the
        # two methods part company by at most 0.92 degC, at 50 degC and 20% RH - hot and very
        # dry. That is two APPROXIMATIONS disagreeing (Stull's fit against a bisection on the
        # psychrometer equation with a fixed constant), not a measured error of either, so the
        # tolerance is set just above it rather than tuned to hide it.
        for t in range(20, 51, 5):
            for rh in range(10, 100, 10):
                self.assertAlmostEqual(
                    L.wet_bulb_c(t, rh), _psychrometric_tw(t, rh), delta=1.0,
                    msg=f"Stull drifts from the psychrometric solution at {t} degC / {rh}% RH")

    def test_the_wet_bulb_never_exceeds_the_dry_bulb(self):
        """The one hard physical law here. Measured 31 Dec 2026 over all 4,307 ECMWF cells
        of a live run: zero violations. A fit left unguarded breaks this near saturation."""
        for t in range(-20, 51, 5):
            for rh in (5, 25, 50, 75, 95, 99, 100):
                self.assertLessEqual(
                    L.wet_bulb_c(t, rh), t + 1e-9,
                    msg=f"wet bulb above dry bulb at {t} degC / {rh}% RH - physically impossible")

    def test_saturated_air_returns_the_dry_bulb(self):
        """Closely, not exactly, because RH is clamped at 99 first - and the gap depends on
        temperature, which an earlier version of this test got wrong by checking only 35 degC.
        Measured 31 Dec 2026: 0.09 degC or less from 25 to 50 degC, widening to 0.32 degC at
        -20 degC. Both bounds are asserted so neither can drift unnoticed."""
        for t in (25, 30, 35, 40, 45, 50):
            self.assertAlmostEqual(L.wet_bulb_c(t, 100), t, delta=0.09,
                                   msg=f"saturated gap too wide in the heat range at {t} degC")
        for t in (-20, -10, 0, 15):
            self.assertAlmostEqual(L.wet_bulb_c(t, 100), t, delta=0.32)
        # and it must err COOL, never warm, wherever it is not exact
        for t in range(-20, 51, 5):
            self.assertLessEqual(L.wet_bulb_c(t, 100), t + 1e-9)

    def test_humidity_outside_the_fitted_range_is_clamped_not_extrapolated(self):
        self.assertEqual(L.wet_bulb_c(30, 1), L.wet_bulb_c(30, L.STULL_RH[0]))
        self.assertEqual(L.wet_bulb_c(30, 140), L.wet_bulb_c(30, L.STULL_RH[1]))

    def test_it_rises_with_humidity_and_with_temperature(self):
        self.assertLess(L.wet_bulb_c(35, 30), L.wet_bulb_c(35, 60))
        self.assertLess(L.wet_bulb_c(30, 50), L.wet_bulb_c(38, 50))

    def test_dry_heat_is_far_cooler_than_the_air_and_humid_heat_is_not(self):
        """Why the metric earns its place: 45 degC dry air is survivable and 35 degC humid
        air can be worse. An operator reading only the air temperature gets this backwards."""
        dry = L.wet_bulb_c(45, 15)
        humid = L.wet_bulb_c(35, 80)
        self.assertLess(dry, humid)
        self.assertGreater(45 - dry, 15)        # a huge wet-bulb depression in dry heat
        self.assertLess(35 - humid, 5)          # almost none in humid heat

    def test_the_fitted_range_is_published_not_hidden(self):
        self.assertEqual(L.STULL_LIMIT, (-20.0, 50.0))
        self.assertEqual(L.STULL_RH, (5.0, 99.0))

    def test_the_citation_is_checkable(self):
        doc = L.wet_bulb_c.__doc__
        self.assertIn("Stull (2011)", doc)
        self.assertIn("10.1175/JAMC-D-11-0143.1", doc)
