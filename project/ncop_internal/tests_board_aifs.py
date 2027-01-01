# project/ncop_internal/tests_board_aifs.py
# AIFS as one more voice on rain. Every test here guards something that was MEASURED on
# 1 Jan 2027 (see aifs_open_data.py), or a way the feed could fail without anyone noticing.
import json
import sys
from datetime import date, datetime, timedelta, timezone
from unittest import mock

import numpy as np
from django.test import SimpleTestCase

from . import aifs_open_data as ao
from . import decision_board as db
from . import district_reports as dr
from . import model_consensus as mc

TODAY = db._today()
U = timezone.utc


class VoteTests(SimpleTestCase):
    def test_the_weights_are_half_the_measured_effect(self):
        self.assertEqual((db.AIFS_UP, db.AIFS_DOWN), (0.19, -0.18))

    def test_same_band_or_higher_agrees(self):
        self.assertEqual(db._aifs_vote(2, 2)[0], db.AIFS_UP)
        self.assertEqual(db._aifs_vote(2, 3)[0], db.AIFS_UP)

    def test_one_band_lower_is_not_support(self):
        """At Advisory a one-band-lower AIFS verified 22% of the time, against 59% for a match."""
        self.assertEqual(db._aifs_vote(2, 1), (0.0, ""))

    def test_silence_counts_from_the_first_band(self):
        self.assertEqual(db._aifs_vote(1, 0)[0], db.AIFS_DOWN)


class BoardTests(SimpleTestCase):
    """District 0 carries an ECMWF rain entry. District 1: ECMWF quiet."""

    def run_models(self, aifs, others=None, ecmwf=(1, 0), run_at=None, h="rain"):
        day = TODAY.isoformat()
        tp = {"frames": [{"date": day}], "records": [{"level": list(ecmwf)}]}
        mk = lambda lv, **k: {"run": "r", "dates": {day: {"level": lv, "mean": [0, 0]}}, **k}
        docs = {k: mk(v) for k, v in (others or {}).items()}
        if aifs is not None:
            docs["aifs"] = mk(aifs, run_at=run_at or datetime.now(U).isoformat())
        entries, status = [(0, {"h": h, "lvl": ecmwf[0], "day": 0, "src": "ECMWF IFS", "conf": 0.6, "v": "x"})], []

        def get(k):
            return ("ok", docs[k]) if k in docs else ("unavailable", {"error": "off"})
        with mock.patch.object(db.dr, "report", return_value=(200, tp)), \
             mock.patch.object(db.dr, "raster", lambda: {"n": 2}), \
             mock.patch("ncop_internal.meteoblue_board.consensus_doc", lambda: get("meteoblue")), \
             mock.patch.object(mc, "gefs", lambda: get("gefs")), mock.patch.object(mc, "get", side_effect=get):
            db._models(entries, status)
        return entries, {s["id"]: s for s in status}

    def test_agreement_raises_and_silence_lowers(self):
        up, _ = self.run_models([1, 0])
        down, _ = self.run_models([0, 0])
        self.assertAlmostEqual(up[0][1]["conf"], round(0.6 * 1.19, 2))
        self.assertAlmostEqual(down[0][1]["conf"], round(0.6 * 0.82, 2))
        self.assertIn("AIFS 10-25 mm (agrees)", up[0][1]["note"])
        self.assertIn("AIFS under 10 mm (does not)", down[0][1]["note"])

    def test_it_never_changes_a_level(self):
        for lv in range(5):
            e, _ = self.run_models([lv, lv], ecmwf=(2, 0))
            self.assertEqual(e[0][1]["lvl"], 2)
            self.assertEqual(len(e), 1, "AIFS alone added an entry")

    def test_it_cannot_be_one_of_the_two_models_that_add_a_level(self):
        """GDPS plus AIFS is one independent model, not two: both ECMWF models share an analysis."""
        e, _ = self.run_models([0, 4], {"gdps": [0, 3]})
        self.assertEqual([x for i, x in e if i == 1], [])
        e, _ = self.run_models([0, 0], {"gdps": [0, 3], "wrf": [0, 2]})
        self.assertEqual([x["lvl"] for i, x in e if i == 1], [2], "the existing rule must still work")

    def test_the_other_models_vote_exactly_as_before(self):
        o = {"gdps": [3, 0], "wrf": [0, 0], "gefs": [2, 0]}
        without, _ = self.run_models(None, o, ecmwf=(3, 0))
        neutral, _ = self.run_models([1, 0], o, ecmwf=(3, 0))        # AIFS between: no vote
        self.assertEqual(without[0][1]["conf"], neutral[0][1]["conf"])
        self.assertAlmostEqual(without[0][1]["conf"], round(0.6 * (1 + 0.16 - 0.12), 2))

    def test_an_old_run_is_reported_and_not_used(self):
        old = (datetime.now(U) - timedelta(days=5)).isoformat()
        e, st = self.run_models([1, 0], run_at=old)
        self.assertEqual(e[0][1]["conf"], 0.6)
        self.assertEqual(st["model_aifs"]["state"], "stale")
        self.assertIn("5 days old", st["model_aifs"]["detail"])

    def test_a_missing_feed_leaves_the_board_alone_and_says_so(self):
        e, st = self.run_models(None)
        self.assertEqual(e[0][1]["conf"], 0.6)
        self.assertEqual(st["model_aifs"]["state"], "unavailable")

    def test_confidence_stays_inside_its_limits(self):
        e, _ = self.run_models([4, 0], {"gdps": [4, 0], "wrf": [4, 0], "gefs": [4, 0], "meteoblue": [4, 0]}, ecmwf=(4, 0))
        self.assertLessEqual(e[0][1]["conf"], 0.95)

    def test_it_says_nothing_about_heat(self):
        e, _ = self.run_models([0, 0], h="heat")
        self.assertEqual(e[0][1]["conf"], 0.6)


class Reply:
    def __init__(self, code=200, text="", content=b""):
        self.status_code, self.text, self.content = code, text, content

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def close(self):
        pass


class ReaderTests(SimpleTestCase):
    def test_the_grid_is_the_boards_own(self):
        self.assertEqual({k: dr._EC[k] for k in ao.GRID}, ao.GRID)

    def test_a_cell_is_centred_on_its_grid_point(self):
        """Half a cell out would be a 14 km shift that no total would ever reveal."""
        g = np.zeros((ao.GRID["rows"], ao.GRID["cols"]), np.float32)
        g[25, 56] = 7                                          # 31.5 N, 74.25 E: Lahore
        s = mc._sampler_lonlat(g, ao.geotransform())
        self.assertEqual(s(np.array([74.25, 74.36, 74.39]), np.array([31.5, 31.6, 31.5])).tolist(), [7, 7, 0])

    def test_a_day_is_the_difference_of_its_two_midnights(self):
        run = datetime(2026, 12, 31, 12, tzinfo=U)
        seen = []

        def msg(r, step, par, s):
            seen.append(step)
            return step
        shape = (ao.GRID["rows"], ao.GRID["cols"])
        with mock.patch.object(ao, "_message", msg), \
             mock.patch.object(ao, "decode", lambda h: np.full(shape, float(h), np.float32)):
            out = ao.daily_rain(run, date(2027, 1, 1), 3, None)
        self.assertEqual(seen, [12, 36, 60, 84], "each midnight is fetched once")
        self.assertEqual([float(v[0, 0]) for v in out.values()], [24.0, 24.0, 24.0])
        self.assertEqual(list(out)[0], date(2027, 1, 1))

    def test_a_00z_run_needs_no_field_for_its_own_start(self):
        with mock.patch.object(ao, "_message", lambda r, h, p, s: h), \
             mock.patch.object(ao, "decode", lambda h: np.full((59, 73), h / 24, np.float32)):
            out = ao.daily_rain(datetime(2027, 1, 1, tzinfo=U), date(2027, 1, 1), 1, None)
        self.assertEqual(float(out[date(2027, 1, 1)][0, 0]), 1.0)

    def test_packing_noise_is_not_negative_rain_and_a_fault_is_not_a_flood(self):
        f = {24: -0.01, 48: 9e6}
        with mock.patch.object(ao, "_message", lambda r, h, p, s: h), \
             mock.patch.object(ao, "decode", lambda h: np.full((59, 73), f[h], np.float32)):
            out = list(ao.daily_rain(datetime(2027, 1, 1, tzinfo=U), date(2027, 1, 1), 2, None).values())
        self.assertEqual(float(out[0].min()), 0.0)
        self.assertTrue(np.isnan(out[1]).all())

    def test_a_half_uploaded_run_is_passed_over(self):
        s = mock.Mock()
        s.head.side_effect = lambda u, timeout: Reply(404 if "/20270101/00z/" in u else 200)
        self.assertEqual(ao.latest_run(date(2027, 1, 1), 7, s), datetime(2026, 12, 31, 12, tzinfo=U))
        self.assertIn("-168h-", s.head.call_args_list[0][0][0])       # its LAST step is what is tested
        self.assertIn("-180h-", s.head.call_args_list[1][0][0])

    def test_every_candidate_covers_today_whole(self):
        self.assertTrue(all(r <= datetime(2027, 1, 1, tzinfo=U) for r in ao.candidate_runs(date(2027, 1, 1))))

    def test_an_outage_is_not_mistaken_for_an_unpublished_run(self):
        s = mock.Mock()
        s.head.return_value = Reply(503)
        with self.assertRaisesRegex(RuntimeError, "503"):
            ao.latest_run(date(2027, 1, 1), 7, s)

    def test_only_the_field_asked_for_is_downloaded(self):
        idx = "\n".join(json.dumps(x) for x in (
            {"param": "tp", "levtype": "pl", "_offset": 1, "_length": 1},
            {"param": "tp", "levtype": "sfc", "_offset": 100, "_length": 50}))
        s = mock.Mock()
        s.get.side_effect = [Reply(200, idx), Reply(206, content=b"GRIB")]
        self.assertEqual(ao._message(datetime(2027, 1, 1, tzinfo=U), 24, "tp", s), b"GRIB")
        self.assertEqual(s.get.call_args_list[1][1]["headers"]["Range"], "bytes=100-149")

    def test_a_server_that_ignores_the_range_is_refused(self):
        s = mock.Mock()
        s.get.side_effect = [Reply(200, '{"param":"tp","levtype":"sfc","_offset":0,"_length":5}'), Reply(200, content=b"x")]
        with self.assertRaisesRegex(RuntimeError, "byte range"):
            ao._message(datetime(2027, 1, 1, tzinfo=U), 24, "tp", s)

    def test_decode_cuts_the_right_window(self):
        """Through the real decoder: each point's value is its own latitude or longitude."""
        import eccodes
        for what in ("lat", "lon"):
            h = eccodes.codes_grib_new_from_samples("regular_ll_sfc_grib2")
            try:
                for k, v in (("Ni", 1440), ("Nj", 721), ("latitudeOfFirstGridPointInDegrees", 90),
                             ("longitudeOfFirstGridPointInDegrees", 180), ("latitudeOfLastGridPointInDegrees", -90),
                             ("longitudeOfLastGridPointInDegrees", 179.75), ("iDirectionIncrementInDegrees", 0.25),
                             ("jDirectionIncrementInDegrees", 0.25), ("bitsPerValue", 24)):
                    eccodes.codes_set(h, k, v)
                lat = np.repeat(90 - 0.25 * np.arange(721), 1440)
                lon = np.tile((180 + 0.25 * np.arange(1440)) % 360, 721)
                eccodes.codes_set_values(h, (lat if what == "lat" else lon).astype(float))
                g = ao.decode(eccodes.codes_get_message(h))
            finally:
                eccodes.codes_release(h)
            self.assertEqual(g.shape, (59, 73))
            want = (37.75, 37.75 - 58 * .25) if what == "lat" else (60.25, 60.25 + 72 * .25)
            self.assertAlmostEqual(float(g[0, 0]), want[0], places=2)
            self.assertAlmostEqual(float(g[-1, -1]), want[1], places=2)


class BuildTests(SimpleTestCase):
    def setUp(self):
        self.today = mc._utc_today()
        self.run_dt = datetime(self.today.year, self.today.month, self.today.day, tzinfo=U)
        p = mock.patch.dict(mc._S["aifs"], {"doc": None})
        p.start()
        self.addCleanup(p.stop)

    def test_an_unchanged_run_is_not_fetched_again(self):
        days = [(self.today + timedelta(days=k)).isoformat() for k in range(mc.DAYS_AHEAD)]
        mc._S["aifs"]["doc"] = {"run_at": self.run_dt.isoformat(), "dates": {d: {} for d in days}, "built_at": 0}
        with mock.patch.object(ao, "latest_run", return_value=self.run_dt), mock.patch.object(ao, "daily_rain") as dl:
            doc = mc._build_aifs()
        dl.assert_not_called()
        self.assertGreater(doc["built_at"], 0)

    def test_the_same_run_is_read_again_once_the_days_have_moved_on(self):
        mc._S["aifs"]["doc"] = {"run_at": self.run_dt.isoformat(), "dates": {"2020-01-01": {}}, "built_at": 0}
        with mock.patch.object(ao, "latest_run", return_value=self.run_dt), \
             mock.patch.object(ao, "daily_rain", side_effect=RuntimeError("fetched")), self.assertRaisesRegex(RuntimeError, "fetched"):
            mc._build_aifs()

    def test_the_age_is_measured_now(self):
        self.assertEqual(mc.aifs_run_age_days({"run_at": (self.run_dt - timedelta(days=3)).isoformat()}), 3)
        self.assertIsNone(mc.aifs_run_age_days({}))

    def test_without_the_decoder_the_site_still_loads(self):
        """eccodes is imported only inside decode(), so a server without it loses this source alone."""
        self.assertNotIn("eccodes", vars(ao))
        with mock.patch.dict(sys.modules, {"eccodes": None}), self.assertRaises(ImportError):
            ao.decode(b"")
