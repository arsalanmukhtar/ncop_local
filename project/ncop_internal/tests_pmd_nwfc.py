"""Tests for NCOP's PMD NWFC scraper (pmd_nwfc.py) — no network."""
from unittest import mock

from django.test import SimpleTestCase

from . import pmd_nwfc as n

PAGE = """<html><script>
var stations = [
 {"id": 1, "code": "41571", "name": "ISLAMABAD", "province_id": 7, "latitude": "33.72", "longitude": "73.07",
  "latest_verified_data": {"temperature": "18", "humidity": "61", "rain_24hourly": "000", "weather": "Haze", "date_time": "2026-12-01 09:00"},
  "latest_synop_data": {"rain_24hourly": "4", "sea_level_pressure": "1018.2"},
  "maximum_synop_data": {"temperature": "24"}, "minimum_synop_data": {"temperature": "9"}},
 {"id": 2, "code": "41530", "name": "PESHAWAR", "latitude": "34.01", "longitude": "71.58",
  "latest_verified_data": {"temperature": "20", "rain_24hourly": "000"}, "latest_synop_data": {}},
 {"id": 3, "code": "X", "name": "NOWHERE", "latitude": "0", "longitude": "0", "latest_verified_data": {}}
];
var other = 1;
</script></html>"""


class ParseTests(SimpleTestCase):
    def test_parses_stations(self):
        fc = n.parse_observations(PAGE)
        self.assertEqual(fc["count"], 2)                          # 0,0 station dropped
        isb = fc["features"][0]["properties"]
        self.assertEqual(isb["name"], "ISLAMABAD")
        self.assertEqual(isb["temperature"], 18.0)
        self.assertEqual(isb["rain_24h"], 4.0)                     # non-zero SYNOP beats METAR "000"
        self.assertEqual(isb["max_temperature"], 24.0)
        self.assertEqual(fc["features"][0]["geometry"]["coordinates"], [73.07, 33.72])

    def test_lone_metar_zero_is_no_data(self):
        pes = n.parse_observations(PAGE)["features"][1]["properties"]
        self.assertIsNone(pes["rain_24h"])

    def test_missing_array_raises(self):
        with self.assertRaises(ValueError):
            n.parse_observations("<html>nothing</html>")


class FetchTests(SimpleTestCase):
    def test_cloudflare_challenge_is_reported_not_bypassed(self):
        resp = mock.Mock(status_code=403, headers={"Cf-Mitigated": "challenge", "Server": "cloudflare"})
        with mock.patch.object(n.requests, "get", return_value=resp):
            with self.assertRaises(n.NwfcBlocked):
                n.fetch_page("weather-observations")

    def test_extra_header_from_env(self):
        with mock.patch.dict(n.os.environ, {"NWFC_REQUEST_HEADERS": '{"X-PMD-Access": "abc"}'}):
            self.assertEqual(n._extra_headers(), {"X-PMD-Access": "abc"})
        with mock.patch.dict(n.os.environ, {"NWFC_REQUEST_HEADERS": "not json"}):
            self.assertEqual(n._extra_headers(), {})


class RainfallReportFallbackTests(SimpleTestCase):
    """Order when PMD's rainfall report cannot be fetched: last official copy, then IMERG, then 502."""

    def setUp(self):
        from django.core.cache import cache
        from django.test import RequestFactory
        from .views import NwfcRainfallReportAPIView as V
        self.V, self.cache, self.rf = V, cache, RequestFactory()
        for k in (V.CACHE_KEY, V.STALE_KEY, V.FALLBACK_KEY, V.FALLBACK_FAIL_KEY):
            cache.delete(k)
        self.addCleanup(lambda: [cache.delete(k) for k in (V.CACHE_KEY, V.STALE_KEY, V.FALLBACK_KEY, V.FALLBACK_FAIL_KEY)])
        p = mock.patch.object(V, "_fetch_recent_daily_payloads", side_effect=RuntimeError("blocked"))
        p.start()
        self.addCleanup(p.stop)

    def day(self, date, mm):
        return {"date": date, "source_url": None, "generated_at": 0, "total_mm": mm, "trace_stations": [], "nil_provinces": [],
                "top_stations": [{"name": "Ziarat", "mm": mm, "trace": False}], "wind": [], "water_level": {"normal": None, "observations": []},
                "provinces": {"Balochistan": {"stations": [{"name": "Ziarat", "mm": mm, "trace": False}], "summary_mm": mm, "nil": False}},
                "period_utc": "x", "fallback": True, "source": "IMERG"}

    def get(self):
        import json
        r = self.V.as_view()(self.rf.get("/api/pmd/nwfc/rainfall-report/"))
        return r.status_code, json.loads(r.content)

    def test_last_official_copy_wins(self):
        self.cache.set(self.V.STALE_KEY, {"date": "01-12-2026", "total_mm": 3}, 60)
        with mock.patch("ncop_internal.rain_obs.imerg_daily_payloads") as imerg:
            code, d = self.get()
        self.assertEqual(code, 200)
        self.assertTrue(d["_stale"])
        imerg.assert_not_called()

    def test_imerg_when_nothing_official(self):
        with mock.patch("ncop_internal.rain_obs.imerg_daily_payloads", return_value=[self.day("01-12-2026", 2.0), self.day("30-11-2026", 1.5)]):
            code, d = self.get()
        self.assertEqual(code, 200)
        self.assertTrue(d["fallback"])
        self.assertEqual(d["window_hours"], 48)
        self.assertEqual(d["districts_multiday"][0], {"name": "Ziarat", "province": "Balochistan", "mm_total": 3.5})

    def test_502_when_everything_fails(self):
        with mock.patch("ncop_internal.rain_obs.imerg_daily_payloads", side_effect=RuntimeError("ee down")):
            code, d = self.get()
            self.assertEqual(code, 502)
            code2, _ = self.get()                     # recent failure: Earth Engine not asked again
        self.assertEqual(code2, 502)
