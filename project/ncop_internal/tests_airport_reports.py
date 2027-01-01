# project/ncop_internal/tests_airport_reports.py
# The METAR backup route and PMD's airport forecasts (TAF). Nothing here touches the network.
import time
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import requests
from django.test import SimpleTestCase

from . import airport_reports as ar
from . import decision_board as db
from . import pmd_live as pl
from . import pmd_nwfc as nw

U = timezone.utc


class Reply:
    def __init__(self, body, code=200):
        self.body, self.status_code = body, code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")

    def json(self):
        if self.body is None:
            raise ValueError("empty body")
        return self.body


def awc(icao="OPLA", **k):
    return {"icaoId": icao, "obsTime": int(time.time()) - 600, "temp": 19, "dewp": 7, "wspd": 7, "wdir": 330, "visib": 2.17,
            "altim": 1019, "lat": 31.5, "lon": 74.4, "name": "Lahore", "wxString": "HZ", "clouds": [{"cover": "SCT"}], **k}


def iem(station="OPLA", age=600, **k):
    t = datetime.fromtimestamp(time.time() - age, U)
    return {"station": station, "name": "Lahore", "utc_valid": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "tmpf": 66.2, "dwpf": 44.6,
            "sknt": 7.0, "drct": 330.0, "vsby": 2.1748, "alti": 30.09097, "wxcodes": "HZ", "skyc1": "SCT",
            "lat": 31.52, "lon": 74.40, "raw": "OPLA ...", **k}


def route(awc_reply, iem_reply=None):
    """requests.get that answers by host and records who was asked."""
    asked = []

    def get(url, **k):
        host = "awc" if "aviationweather" in url else url.split("/")[2]
        asked.append(host)
        r = awc_reply if host == "awc" else iem_reply(host) if callable(iem_reply) else iem_reply
        if isinstance(r, Exception):
            raise r
        return r
    return mock.patch.object(ar.requests, "get", get), asked


class MetarRouteTests(SimpleTestCase):
    def test_the_backup_is_not_asked_while_the_primary_answers(self):
        p, asked = route(Reply([awc(), awc("VIAR")]))
        with p:
            rows, src = ar.metars()
        self.assertEqual(([r["icaoId"] for r in rows], src, asked), (["OPLA"], ar.SRC_AWC, ["awc"]))

    def test_every_way_the_primary_can_fail_reaches_the_backup(self):
        for bad in (requests.ConnectionError("down"), Reply([], 503), Reply(None), Reply([]), Reply([awc("VIAR")])):
            p, _ = route(bad, Reply({"data": [iem()]}))
            with p:
                rows, src = ar.metars()
            self.assertEqual((len(rows), src), (1, ar.SRC_IEM))

    def test_the_second_address_is_tried_when_the_first_is_down(self):
        p, asked = route(requests.ConnectionError("x"),
                         lambda h: requests.ConnectTimeout("x") if h == "iem.weather.im" else Reply({"data": [iem()]}))
        with p:
            self.assertEqual(len(ar.metars()[0]), 1)
        self.assertEqual(asked, ["awc", "iem.weather.im", "mesonet.agron.iastate.edu"])

    def test_with_both_down_the_primary_failure_is_the_one_reported(self):
        p, _ = route(requests.ConnectionError("primary down"), requests.ConnectionError("backup down"))
        with p, self.assertRaisesRegex(requests.ConnectionError, "primary down"):
            ar.metars()

    def test_an_old_backup_report_is_not_passed_off_as_current(self):
        """IEM lists an airport's last report however old it is; OPGD's is from 2022."""
        p, _ = route(requests.ConnectionError("x"), Reply({"data": [iem(), iem("OPGD", 86400)]}))
        with p:
            self.assertEqual([r["icaoId"] for r in ar.metars()[0]], ["OPLA"])

    def test_both_routes_give_the_same_station_reading(self):
        a = pl._metar_features([awc()])[0]["properties"]
        b = pl._metar_features([ar.from_iem(iem())])[0]["properties"]
        for k in ("code", "temperature", "dew_point", "humidity", "pressure", "wind_speed", "wind_direction", "visibility", "weather"):
            self.assertEqual(a[k], b[k], k)
        self.assertNotEqual(a["source"], b["source"], "a backup reading must say where it came from")

    def test_a_report_with_gaps_does_not_break_the_reader(self):
        r = ar.from_iem(iem(tmpf=None, dwpf=None, alti=None, vsby=None, sknt=None, drct=None, wxcodes=None, skyc1=None))
        p = pl._metar_features([r])[0]["properties"]
        self.assertIsNone(p["temperature"])
        self.assertIsNone(p["visibility"])

    def test_one_backup_reading_is_not_a_days_range(self):
        with mock.patch.object(ar, "metars", return_value=([ar.from_iem(iem())], ar.SRC_IEM)), \
             mock.patch.object(nw, "_imerg_rain_24h", return_value=({}, None)):
            p = nw.open_fallback()["features"][0]["properties"]
        self.assertEqual((p["temperature"], p["max_temperature"], p["min_temperature"]), (19.0, None, None))
        self.assertEqual(p["obs_source"], ar.SRC_IEM)


DAY = date(2027, 1, 2)


def ts(d, h):
    return int(datetime(2027, 1, d, h, tzinfo=U).timestamp())


def taf(groups, start=(1, 6), end=(2, 12), icao="OPMT", name="Multan Intl, PB, PK"):
    fc = [{"timeFrom": ts(*a), "timeTo": ts(*b), "visib": v, "wxString": wx, "fcstChange": ch, "probability": pr}
          for a, b, v, wx, ch, pr in groups]
    return {"icaoId": icao, "name": name, "lat": 30.2, "lon": 71.4, "validTimeFrom": ts(*start), "validTimeTo": ts(*end),
            "issueTime": "2027-01-01T05:00:00.000Z", "rawTAF": "TAF <b>OPMT", "fcsts": fc}


MULTAN = taf([((1, 6), (1, 18), 2.49, "HZ", None, None), ((1, 18), (2, 12), 0.93, "BR", "FM", None),
              ((2, 1), (2, 5), 0.31, "FG", "TEMPO", 30)])


class FogRuleTests(SimpleTestCase):
    def test_miles_become_kilometres(self):
        self.assertEqual([ar._vis_km(v) for v in (0.31, 0.62, 0.93, "6+", None, "")], [0.5, 1.0, 1.5, 9.7, None, None])

    def test_fog_is_water_and_smoke_is_not(self):
        self.assertTrue(ar.is_fog(0.5, "FG"))
        self.assertTrue(ar.is_fog(0.8, "BR"))
        self.assertTrue(ar.is_fog(0.3, "FU FG"))
        self.assertFalse(ar.is_fog(0.5, "FU"))
        self.assertFalse(ar.is_fog(0.4, "DS"))
        self.assertFalse(ar.is_fog(1.0, "BR"), "1 km is mist; fog is under 1 km")

    def test_shallow_fog_counts_only_if_visibility_is_really_cut(self):
        self.assertFalse(ar.is_fog(3, "MIFG"))
        self.assertTrue(ar.is_fog(0.8, "BCFG"))


class NoteTests(SimpleTestCase):
    def test_it_gives_the_depth_the_hours_in_pkt_and_the_chance(self):
        self.assertEqual(ar.fog_note(MULTAN, DAY), "PMD's forecast for Multan airport also has fog down to 500 m, "
                                                   "06:00 to 10:00 PKT (30% chance, for short spells)")

    def test_a_forecast_that_covers_the_dawn_can_say_no(self):
        t = taf([((1, 6), (2, 12), 2.49, "HZ", None, None)])
        self.assertEqual(ar.fog_note(t, DAY), "PMD's forecast for Multan airport has no fog that day (lowest visibility 4 km)")

    def test_a_forecast_that_starts_after_dawn_says_nothing(self):
        """Issued at 11:00, it cannot be quoted as 'no fog' for that same morning."""
        self.assertIsNone(ar.fog_note(MULTAN, date(2027, 1, 1)))

    def test_a_forecast_that_ends_before_dawn_is_over_says_nothing(self):
        self.assertIsNone(ar.fog_note(taf([((1, 6), (1, 23), 5, None, None, None)], end=(1, 23)), DAY))

    def test_a_day_beyond_the_forecast_says_nothing(self):
        self.assertIsNone(ar.fog_note(MULTAN, date(2027, 1, 4)))

    def test_it_annotates_fog_only_and_changes_no_number(self):
        mk = lambda: [(7, {"h": "fog", "day": 1, "lvl": 2, "conf": .6, "note": "GFS clear"}), (7, {"h": "rain", "day": 1, "lvl": 2, "conf": .6}),
                      (8, {"h": "fog", "day": 1, "lvl": 1, "conf": .5})]
        e = mk()
        with mock.patch.object(ar, "tafs", lambda wait=False: [MULTAN]):
            n = ar.annotate_fog(e, date(2027, 1, 1), lambda lon, lat: 7, db._note)
        self.assertEqual((n, len(e)), (1, 3))
        self.assertTrue(e[0][1]["note"].startswith("GFS clear · PMD's forecast"))
        self.assertEqual(e[1:], mk()[1:])
        self.assertEqual((e[0][1]["lvl"], e[0][1]["conf"]), (2, .6))

    def test_an_airport_outside_every_district_is_ignored(self):
        with mock.patch.object(ar, "tafs", lambda wait=False: [MULTAN]):
            self.assertEqual(ar.annotate_fog([(7, {"h": "fog", "day": 1})], date(2027, 1, 1), lambda a, b: None, db._note), 0)


class FeedTests(SimpleTestCase):
    def setUp(self):
        for p in (mock.patch.dict(ar._T, {"rows": None, "at": 0.0, "fail_at": 0.0, "busy": False, "error": None}),
                  mock.patch.object(ar, "_load"), mock.patch.object(pl, "_atomic_json")):
            p.start()
            self.addCleanup(p.stop)

    def live(self):
        now = int(time.time())
        return {**MULTAN, "validTimeTo": now + 9000, "fcsts": [{"timeFrom": now - 60, "timeTo": now + 9000, "visib": .31, "wxString": "FG"}]}

    def test_the_layer_answers_with_pakistans_airports(self):
        with mock.patch.object(ar.requests, "get", return_value=Reply([self.live(), {**self.live(), "icaoId": "VIAR"}])):
            r = self.client.get("/api/pmd/airport-forecast/")
        d = r.json()
        self.assertEqual((r.status_code, d["count"]), (200, 1))
        p = d["features"][0]["properties"]
        self.assertEqual((p["name"], p["colour_visibility_km"], p["cause"]), ("Multan (OPMT)", 0.5, "fog"))
        self.assertNotIn("<", p["raw_forecast"], "the popup writes values straight into the page")
        self.assertNotIn(None, p.values())

    def test_an_outage_is_an_empty_layer_and_is_not_cached(self):
        with mock.patch.object(ar.requests, "get", side_effect=requests.ConnectionError("x")) as g:
            r = self.client.get("/api/pmd/airport-forecast/")
            self.client.get("/api/pmd/airport-forecast/")
        self.assertEqual((r.status_code, r.json()["count"], r["Cache-Control"]), (200, 0, "no-store"))
        self.assertEqual(g.call_count, 1, "a failure is not retried on every request")
        self.assertEqual(ar.status_row()["state"], "unavailable")

    def test_an_expired_forecast_is_never_shown(self):
        ar._T.update(rows=[{**self.live(), "validTimeTo": time.time() - 1}], at=time.time())
        self.assertEqual(ar.tafs(), [])

    def test_a_held_forecast_survives_an_outage_and_reads_stale(self):
        ar._T.update(rows=[self.live()], at=time.time(), error="ConnectionError: x")
        row = ar.status_row()
        self.assertEqual(row["state"], "stale")
        self.assertIn("fog forecast at Multan", row["detail"])

    def test_the_board_lists_the_source_even_when_the_fog_index_is_missing(self):
        from . import hazard_fog as hf
        ar._T.update(rows=[self.live()], at=time.time())
        status = []
        with mock.patch.object(hf, "observed", return_value={"by_district": {}, "n": 0, "stations": 0}), \
             mock.patch.object(hf, "get", return_value=("unavailable", {"error": "off"})):
            db._fog([], status)
        self.assertIn("airport_taf", [s["id"] for s in status])


class MapLayerTests(SimpleTestCase):
    def test_a_missing_visibility_is_not_painted_as_fog(self):
        """Mapbox's to-number turns null into 0, and 0 km is the 'under 1 km' colour."""
        from pathlib import Path
        from django.conf import settings
        src = Path(settings.BASE_DIR).resolve()
        js = next(p for p in (src / "frontend", src.parent / "frontend", src.parent.parent / "frontend")
                  if p.exists()) / "src" / "modules" / "map-layers.js"
        text = js.read_text(encoding="utf-8")
        self.assertIn('["coalesce", ["get", "colour_visibility_km"], 99]', text)
        self.assertNotIn('["to-number", ["get", "colour_visibility_km"]]', text)
