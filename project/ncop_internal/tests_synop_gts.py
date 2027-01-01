# project/ncop_internal/tests_synop_gts.py
# PMD's station reports by three routes. The bulletins below are real traffic from 31 Dec 2026
# and 1 Jan 2027; nothing here touches the network.
import threading
import time
from datetime import datetime, timedelta, timezone
from unittest import mock

from django.test import SimpleTestCase

from . import pmd_live as pl
from . import synop_gts as sg

U = timezone.utc
REF = datetime(2027, 1, 1, 6, 40, tzinfo=U)
T18 = datetime(2026, 12, 31, 18, tzinfo=U)
BARKHAN_ETC = ("\x01\r\r\n038\r\r\nSMPK01 OPKC 311800\r\r\nAAXX 31184\r\r\n41756 01996 00000 10185 20132 30124 40191 60003 70500\r\r\n"
               "    333 59027 60007=\r\r\n41710 12996 21302 10130 21027 39380 40163 60003 80001\r\r\n    333 56009 59015 82070=\r\r\n\x03")
SHIPS = "\x01\r\r\nSIPK23 OPKC 310900\r\r\nBBXX\r\r\nC6MN7   31094 99340 11279\r\r\n41598 83012 10130 20068 40095 58001 70222 85777=\r\r\n\x03"
MALDIVES = "\x01\r\r\nSIMV20 VRMM 010600\r\r\nAAXX 01064\r\r\n43533 41430 70209 10311 20266 30093 40095 70544 82248=\r\r\n\x03"


def sids(text, ref=REF):
    return [(p[0], p[1]) for p in sg.parse_bulletins(text, ref)]


class BulletinTests(SimpleTestCase):
    def test_reports_over_several_lines_are_read_whole(self):
        by = sg.collect(sg.parse_bulletins(BARKHAN_ETC, REF))
        d = by["41756"][0]
        self.assertEqual((d["time"], d["temperature"], d["wind_speed"], d["rain"]), (T18, 18.5, 0.0, [(18, 0.0), (3, 0.0)]))
        self.assertEqual(by["41710"][0]["wind_speed"], 1.0, "2 knots, not 2 m/s")

    def test_a_ships_position_is_not_a_station(self):
        self.assertEqual(sids(SHIPS), [])

    def test_the_maldives_are_not_azad_kashmir(self):
        self.assertEqual(sids(MALDIVES), [])
        by = sg.merge([("ogimet", {"43533": [{"time": T18}], "41532": [{"time": T18}]})])
        self.assertEqual(list(by), ["41532"], "Ogimet files it under Pakistan, so the merge must refuse it too")

    def test_a_bulletin_stops_where_the_next_begins(self):
        self.assertEqual({s for s, _ in sids(BARKHAN_ETC + MALDIVES.replace("43533", "41999"))}, {"41756", "41710"})
        glued = BARKHAN_ETC.strip("\x03") + "SAPK31 OPKC 010600\r\r\nAAXX 01064\r\r\n41640 32960 00000 10100="
        self.assertEqual({s for s, _ in sids(glued)}, {"41756", "41710"})

    def test_a_dead_bulletin_is_dropped(self):
        """NOAA still serves one from 2 Nov 2016. Dated by its own file it is simply old; what must
        never happen is reading its day number as this month's."""
        text = "SIPK01 OPKC 020300\nAAXX 02034\n41675 21994 00000 10195 20134=\n"
        self.assertEqual(sids(text), [])
        self.assertEqual(sids(text, datetime(2016, 11, 2, 7, 12, tzinfo=U))[0][1].year, 2016)

    def test_the_month_and_year_roll_over(self):
        self.assertEqual(sg._when(31, 18, REF), T18)
        self.assertEqual(sg._when(1, 6, REF), datetime(2027, 1, 1, 6, tzinfo=U))
        self.assertIsNone(sg._when(1, 12, REF), "a report from six hours in the future")
        self.assertIsNone(sg._when(1, 99, REF))
        self.assertIsNone(sg._when(30, 18, REF), "36 hours old: too late to be a current report")

    def test_a_correction_wins_and_a_nil_never_does(self):
        one = lambda head, body: f"SMPK01 OPKC 010600{head}\r\r\nAAXX 01064\r\r\n41640 {body}=\r\r\n\x03"
        good, fixed, nil = one("", "32960 00000 10100 20050"), one(" CCA", "32960 00000 10120 20050"), one(" RRB", "NIL")
        for text in (good + fixed, fixed + good, fixed + nil):
            self.assertEqual(sg.collect(sg.parse_bulletins(text, REF))["41640"][0]["temperature"], 12.0)


class Reply:
    def __init__(self, text="", code=200, **h):
        self.text, self.content, self.status_code, self.headers = text, text.encode("latin-1"), code, h

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class DwdTests(SimpleTestCase):
    def setUp(self):
        # Other tests can leave a live station refresh running in the background, writing to the same
        # cache; holding its lock out of the way and asking only about our own names keeps these exact.
        for p in (mock.patch.object(sg, "_files", {}), mock.patch.object(sg, "_files_lock", threading.Lock())):
            p.start()
            self.addCleanup(p.stop)
        self.got = []

    def session(self, names, body=BARKHAN_ETC):
        s = mock.Mock()

        def get(url, **k):
            if url == sg.DWD:
                return Reply("".join(f'<a href="{n}">{n}</a>' for n in names))
            self.got.append(url.rsplit("/", 1)[1])
            return body if isinstance(body, Reply) else Reply(body)
        s.get.side_effect = get
        return mock.patch.object(sg.requests, "Session", return_value=s)

    def test_a_file_is_read_once_and_forgotten_when_it_ages_out(self):
        a, b, old = "gda01-synop-202701010600.txt", "gda01-synop-202701010636.txt", "gda01-synop-202612300000.txt"
        with self.session([a, old]):
            sg.dwd(REF)
        with self.session([a, b]):
            by = sg.dwd(REF)
        self.assertEqual(self.got, [a, b])
        self.assertIn("41756", by)
        with self.session([b]):
            sg.dwd(REF)
        self.assertIn(b, sg._files)
        self.assertNotIn(a, sg._files)

    def test_a_file_that_vanished_is_not_a_failure(self):
        with self.session(["gda01-synop-202701010600.txt"], Reply("", 404)):
            self.assertEqual(sg.dwd(REF), {})

    def test_a_failed_file_is_not_remembered_as_empty(self):
        name = "gda01-synop-202701010601.txt"
        with self.session([name], Reply("", 503)), self.assertRaises(RuntimeError):
            sg.dwd(REF)
        self.assertNotIn(name, sg._files)


class NoaaTests(SimpleTestCase):
    def test_each_file_is_dated_by_its_own_timestamp(self):
        fresh = Reply("SMPK01 OPKC 010600\nAAXX 01064\n41640 32960 00000 10100=\n", **{"Last-Modified": "Fri, 01 Jan 2027 06:27:45 GMT"})
        dead = Reply("SMPK01 OPKC 010600\nAAXX 01064\n41675 32960 00000 10350=\n", **{"Last-Modified": "Mon, 01 Jun 2022 06:27:45 GMT"})
        with mock.patch.object(sg.requests, "get", side_effect=lambda u, **k: fresh if "smpk01" in u else dead):
            self.assertEqual(list(sg.noaa(REF)), ["41640"])


class RouteTests(SimpleTestCase):
    def rep(self, h=0, **k):
        return {"time": T18 + timedelta(hours=h), "temperature": 1.0, **k}

    def go(self, dwd, ogi, noaa=None):
        f = lambda x: mock.Mock(side_effect=x) if isinstance(x, Exception) else mock.Mock(return_value=x)
        self.noaa = f(noaa)
        with mock.patch.object(sg, "dwd", f(dwd)), mock.patch.object(sg, "_ogimet", f(ogi)), mock.patch.object(sg, "noaa", self.noaa):
            return sg.reports()

    def test_dwd_wins_report_by_report_and_ogimet_fills_the_gaps(self):
        by = self.go({"41640": [self.rep(wind_speed=0.0)]},
                     {"41640": [self.rep(3), self.rep(wind_speed=None)], "41504": [self.rep()]})
        self.assertEqual([(d["via"], d.get("wind_speed")) for d in by["41640"]], [("ogimet", None), ("dwd", 0.0)])
        self.assertEqual(by["41504"][0]["via"], "ogimet")
        self.noaa.assert_not_called()

    def test_either_one_alone_keeps_the_stations_up(self):
        for d, o in ((RuntimeError("x"), {"41640": [self.rep()]}), ({"41640": [self.rep()]}, RuntimeError("x"))):
            self.assertIn("41640", self.go(d, o))
            self.noaa.assert_not_called()

    def test_noaa_answers_when_both_are_down(self):
        self.assertEqual(self.go(RuntimeError("a"), {}, {"41640": [self.rep()]})["41640"][0]["via"], "noaa")

    def test_all_down_says_what_failed(self):
        with self.assertRaisesRegex(RuntimeError, "dwd.*ogimet.*noaa"):
            self.go(RuntimeError("a"), RuntimeError("b"), RuntimeError("c"))

    def test_ogimet_is_asked_once_an_hour_even_when_it_fails(self):
        with mock.patch.dict(sg._ogi, {"at": 0.0, "by": None}), mock.patch.object(pl, "_fetch_ogimet", return_value={"41640": []}) as f:
            sg._ogimet(), sg._ogimet()
            self.assertEqual(f.call_count, 1)
            sg._ogi["at"] = time.time() - 3700
            f.side_effect = RuntimeError("down")
            self.assertEqual([sg._ogimet() for _ in range(3)], [{"41640": []}] * 3, "the last good copy is kept")
            self.assertEqual(f.call_count, 2)
            sg._ogi.update(at=0.0, by=None)
            for _ in range(3):
                with self.assertRaises(RuntimeError):
                    sg._ogimet()
            self.assertEqual(f.call_count, 3)

    def test_the_station_says_which_route_its_reading_took(self):
        d = {**pl.decode_synop("AAXX 31184 41532 32960 00000 10100", T18), "via": "dwd"}
        with mock.patch.object(pl, "_meta", return_value={}):
            feats, missing = pl._synop_features({"41532": [d]})
        self.assertEqual(missing, 0, "Muzaffarabad is not in PMD Monitor's list and needs its own position")
        self.assertIn("DWD", feats[0]["properties"]["source"])


class FreshnessTests(SimpleTestCase):
    def doc(self, age_min, typ="synop", vis=0.1):
        when = datetime.now(U) - timedelta(minutes=age_min)
        f = pl._feature(74.3, 31.5, {**pl._base("41640", "LAHORE", typ, when, "s"), "visibility": vis, "humidity": 99, "weather": "Fog"})
        with mock.patch.object(pl, "_ensure", return_value=None), mock.patch.object(pl, "_monitor_features", return_value=[f]), \
             mock.patch.dict(pl._OUT, {"doc": None, "key": None}):
            return pl.stations()

    def test_the_network_does_not_expire_between_two_rounds(self):
        """3 h to the next round plus the 43 min it takes to arrive."""
        self.assertTrue(self.doc(180 + 43)["features"][0]["properties"]["fresh"])
        self.assertFalse(self.doc(245)["features"][0]["properties"]["fresh"])

    def test_an_airport_still_has_three_hours(self):
        self.assertFalse(self.doc(190, "metar")["features"][0]["properties"]["fresh"])

    def test_last_nights_fog_is_not_fog_now(self):
        from . import hazard_fog as hf
        for age, n in ((30, 1), (600, 0)):
            with mock.patch.object(pl, "stations", return_value=self.doc(age)), mock.patch.object(hf, "_district_of_point", return_value=5):
                self.assertEqual(len(hf.observed()["by_district"]), n)
