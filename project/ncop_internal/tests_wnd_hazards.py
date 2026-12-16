"""Tests for the World Natural Disasters proxy (wnd_hazards.py) — no network."""
from unittest import mock

from django.test import SimpleTestCase

from . import wnd_hazards as w


class CleanSvgTests(SimpleTestCase):
    def test_keeps_drawing(self):
        svg = '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6"><path d="M2 12h3l2.5-7"/></svg>'
        out = w.clean_svg(svg)
        self.assertIn('d="M2 12h3l2.5-7"', out)
        self.assertIn('stroke="currentColor"', out)
        self.assertNotIn("class=", out)

    def test_strips_scripts_handlers_and_links(self):
        svg = ('<svg viewBox="0 0 24 24" onload="alert(1)"><script>x()</script>'
               '<path d="M1 1" onclick="y()"/><a href="javascript:z()"><path d="M2 2"/></a>'
               '<path d="M3 3" style="background:url(javascript:1)"/></svg>')
        out = w.clean_svg(svg)
        for bad in ("onload", "script", "onclick", "javascript", "href", "style"):
            self.assertNotIn(bad, out)
        self.assertIn('d="M1 1"', out)

    def test_rejects_non_svg(self):
        self.assertEqual(w.clean_svg("<div>hi</div>"), "")
        self.assertEqual(w.clean_svg("not xml <"), "")

    def test_fallback_types_complete(self):
        self.assertEqual(len(w.FALLBACK_TYPES), 17)
        for k, v in w.FALLBACK_TYPES.items():
            self.assertTrue(v["svg"].startswith("<svg"), k)
            self.assertRegex(v["color"], r"^#[0-9a-f]{6}$")


class RegionTests(SimpleTestCase):
    names = {"pakistan", "saudi arabia", "greece"}
    known = {"pakistan", "saudi arabia", "greece", "united states", "argentina"}

    def test_country_inside(self):
        self.assertTrue(w._in_region({"country": "Pakistan"}, 70, 30, self.names, self.known))
        self.assertTrue(w._in_region({"country": "Greece"}, 22, 39, self.names, self.known))

    def test_country_outside(self):
        self.assertFalse(w._in_region({"country": "United States"}, -100, 40, self.names, self.known))

    def test_offshore_uses_sea_box(self):
        self.assertTrue(w._in_region({"country": None}, 65, 20, self.names, self.known))      # Arabian Sea
        self.assertFalse(w._in_region({"country": None}, 177, 51, self.names, self.known))    # Aleutians


class ViewTests(SimpleTestCase):
    def test_filter_by_type(self):
        fake = {"type": "FeatureCollection", "meta": {"days": 3, "count": 2},
                "features": [{"properties": {"type": "flood"}}, {"properties": {"type": "earthquake"}}]}
        with mock.patch.object(w, "latest", return_value=(fake, False)):
            r = self.client.get("/get-wnd-hazards/?type=flood")
        self.assertEqual(r.status_code, 200)
        self.assertEqual([f["properties"]["type"] for f in r.json()["features"]], ["flood"])

    def test_bad_slug_rejected(self):
        r = self.client.get("/get-wnd-hazards/event/Bad_Slug!/")
        self.assertIn(r.status_code, (400, 404))
