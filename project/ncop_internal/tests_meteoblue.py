"""
Tests for the Meteoblue client, the tile proxy and the Decision Board's Meteoblue lane.

Nothing here touches the network, and nothing touches the real ledger or tile cache: every
test redirects `meteoblue._DIR`, `_TILES` and `_LEDGER` into a temporary directory first.
That isolation is not politeness. A test in this project once mocked `requests.get`
globally while a background thread was writing, and its fixture ended up in the production
disk cache standing in for a whole sensor network. The same mistake here would be worse,
because this cache holds tiles bought with real credits.
"""
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from django.test import Client, TestCase

from . import district_reports as dr
from . import meteoblue as mb
from . import meteoblue_board as mbb


def _png(rgba_rows, size=256):
    """A PNG of one flat colour, or a 2-band half/half tile, as bytes."""
    from PIL import Image
    a = np.zeros((size, size, 4), np.uint8)
    for frm, to, rgba in rgba_rows:
        a[frm:to, :, :] = rgba
    buf = io.BytesIO()
    Image.fromarray(a, "RGBA").save(buf, format="PNG")
    return buf.getvalue()


class _Isolated(TestCase):
    """Redirects the client's whole on-disk footprint into a temp directory."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ncop-mb-test-"))
        self._saved = (mb._DIR, mb._TILES, mb._LEDGER, dict(mb._L))
        mb._DIR, mb._TILES, mb._LEDGER = self.tmp, self.tmp / "tiles", self.tmp / "ledger.json"
        mb._L["doc"] = None
        mb._T.clear()
        mb._W.clear()
        mb._H.clear()
        self.addCleanup(self._restore)

    def _restore(self):
        mb._DIR, mb._TILES, mb._LEDGER, saved_L = self._saved
        mb._L.clear()
        mb._L.update(saved_L)
        mb._T.clear()
        mb._W.clear()
        mb._H.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)


class RedactTests(unittest.TestCase):
    def test_key_is_never_printed(self):
        for param in ("apikey", "t", "token", "access_token"):
            url = f"https://maps-api.meteoblue.com/v1/map/vector/X/1/2/3?{param}=SECRETVALUE123&lang=en"
            out = mb.redact(url)
            self.assertNotIn("SECRETVALUE123", out, param)
            self.assertIn("lang=en", out, f"{param}: redaction ate the rest of the query")


class PathValidationTests(unittest.TestCase):
    """The proxy must accept exactly what the sidebar sends, and nothing else."""

    REAL = [
        ("map", "vector/NEMSIN/2026-12-11T00:00:00Z/cloudsLow~73~low cld lay~daily~mean~"
                "contourSteps~20.0~40.0~60.0~80.0~95.0_precip~61~sfc~daily~sum~contourSteps~1~2~3/5/23/12"),
        ("map", "raster/LHASA2/2026-12-03TZ/963~sfc~daily~none~contourSteps~-0.1~rgba(251,251,242,1.0)/6/44/26"),
        ("map", "vector/CAMSGLOBAL/2026-12-04TZ/aod~703~atmos col~daily~mean~contourSteps~-10.0~0.05/5/23/12"),
        ("tiles", "precipitation_global/20261203/20261203_2345/5/23/12.png"),
        ("tiles", "satellite_global/20261203/20261203_2345/5/23/12.jpg"),
        ("time", "daily/LHASA2"),
        ("warn", "meteoalarm/5/23/12.pbf"),
    ]

    def test_real_frontend_paths_pass(self):
        for kind, path in self.REAL:
            mb._validate(kind, path)          # must not raise

    def test_dangerous_paths_are_refused(self):
        bad = [("map", "vector/../../etc/passwd/5/23/12"),
               ("map", "vector/X/t/spec/99/1/1"),            # zoom out of range
               ("map", "notvector/X/t/spec/5/1/1"),
               ("map", "vector/X/t/spec/5/1"),               # no y
               ("time", "daily/LHASA2/../../map/raster/X"),
               ("tiles", "precipitation_global/20261203/20261203_2345/5/23/12.exe"),
               ("warn", "meteoalarm/5/23/12.png"),
               ("map", "vector/X/t/spec<script>/5/1/1"),
               ("nope", "vector/X/t/spec/5/1/1")]
        for kind, path in bad:
            with self.assertRaises(ValueError, msg=f"{kind} {path} should be refused"):
                mb._validate(kind, path)

    def test_map_path_yields_the_domain_for_the_run_stamp(self):
        self.assertEqual(mb._validate("map", "vector/NEMSGLOBAL/t/spec/5/1/1"), "NEMSGLOBAL")


class CacheStemTests(_Isolated):
    """
    Pins the bug that mattered most.

    `_cache_path` used to derive the extension from the request URL. A map tile path ends
    in `/{y}` with no extension, so it guessed `.bin`, while the response was WebP and was
    saved as `.webp`. Every later lookup probed `.bin`, missed, and bought the tile again -
    at 200 credits a time, that is the entire daily budget gone to one operator panning
    around one map.
    """

    def test_a_tile_saved_as_webp_is_found_again(self):
        stem = mb._cache_stem("map", "vector/X/t/spec/5/1/1", "run-1")
        self.assertIsNone(mb._cached_file(stem))
        stem.parent.mkdir(parents=True, exist_ok=True)
        stem.with_suffix(".webp").write_bytes(b"tile")
        found = mb._cached_file(stem)
        self.assertIsNotNone(found, "a .webp tile must be found by a stem with no extension")
        self.assertEqual(found.read_bytes(), b"tile")

    def test_every_type_meteoblue_answers_with_is_probed(self):
        for ext in (".webp", ".png", ".jpg", ".jpeg", ".pbf"):
            stem = mb._cache_stem("map", f"vector/X/t/spec{ext}/5/1/1", "run-1")
            stem.parent.mkdir(parents=True, exist_ok=True)
            stem.with_suffix(ext).write_bytes(b"x")
            self.assertIsNotNone(mb._cached_file(stem), ext)

    def test_the_run_is_part_of_the_key(self):
        a = mb._cache_stem("map", "vector/X/t/spec/5/1/1", "run-1")
        b = mb._cache_stem("map", "vector/X/t/spec/5/1/1", "run-2")
        self.assertNotEqual(a, b, "a new model run must not be served yesterday's tile")

    def test_extra_params_change_the_key(self):
        """The LHASA2 scan passes unit flags; two different unit sets are two different tiles."""
        p = "raster/LHASA2/t/spec/6/1/1"
        a = mb._cache_stem("map", p + json.dumps({"lengthUnit": "metric"}, sort_keys=True), "r")
        b = mb._cache_stem("map", p + json.dumps({"lengthUnit": "imperial"}, sort_keys=True), "r")
        self.assertNotEqual(a, b)


class LedgerTests(_Isolated):
    def test_a_call_is_charged_what_meteoblue_says_it_cost(self):
        resp = mock.Mock(headers={"MB-Credits-Accounted": "200"})
        mb._charge(resp, board=False)
        self.assertEqual(mb.spend_report()["credits"], 200)
        self.assertEqual(mb.spend_report()["calls"], 1)

    def test_a_missing_credit_header_falls_back_to_the_documented_price(self):
        mb._charge(mock.Mock(headers={}), board=False)
        self.assertEqual(mb.spend_report()["credits"], mb.CREDITS_PER_CALL)

    def test_the_budget_is_enforced(self):
        d = mb._ledger()
        d["credits"] = mb.DAILY_CREDITS
        with self.assertRaises(mb.Refused):
            mb._may_call(board=False)

    def test_background_jobs_cannot_spend_the_whole_budget(self):
        """A board build must leave credits for an operator looking at the map."""
        d = mb._ledger()
        d["board_credits"] = int(mb.DAILY_CREDITS * mb.BOARD_CREDIT_SHARE)
        d["credits"] = d["board_credits"]
        with self.assertRaises(mb.Refused):
            mb._may_call(board=True)
        mb._may_call(board=False)          # the interactive share is still there

    def test_a_429_stops_every_host_not_just_the_one_that_sent_it(self):
        mb._cool_down(600)
        self.assertTrue(mb._cooling())
        with self.assertRaises(mb.Refused):
            mb._may_call()
        self.assertEqual(mb.warnings_active()["error"], "in cooldown after a Meteoblue 429")
        self.assertEqual(mb.time_history("satellite_global", "20261120", "20261204")["frames"], [])

    def test_the_rate_window_is_per_minute(self):
        d = mb._ledger()
        d["minute"] = [time.time()] * mb.MAX_CALLS_PER_MIN
        with self.assertRaises(mb.Refused):
            mb._may_call()
        d["minute"] = [time.time() - 61] * mb.MAX_CALLS_PER_MIN     # all expired
        mb._may_call()

    def test_a_new_utc_day_resets_the_count(self):
        mb._charge(mock.Mock(headers={}), board=False)
        mb._ledger()["date"] = "1999-01-01"
        self.assertEqual(mb.spend_report()["credits"], 0)


class TileBytesTests(_Isolated):
    """The whole point: a tile is bought once per run, then read from disk."""

    def _resp(self, body, ctype="image/webp", status=200, credits="200"):
        r = mock.Mock()
        r.status_code = status
        r.content = body
        r.headers = {"Content-Type": ctype, "MB-Credits-Accounted": credits}
        return r

    def test_the_second_request_for_the_same_tile_is_free(self):
        body = _png([(0, 256, (60, 0, 0, 255))])
        with mock.patch.object(mb, "run_stamp", return_value="run-1"), \
             mock.patch.object(mb.requests, "get", return_value=self._resp(body)) as get:
            a = mb.tile_bytes("map", "vector/X/t/spec/5/1/1")
            b = mb.tile_bytes("map", "vector/X/t/spec/5/1/1")
            c = mb.tile_bytes("map", "vector/X/t/spec/5/1/1")
        self.assertEqual(a[2], "upstream")
        self.assertEqual((b[2], c[2]), ("cache", "cache"))
        self.assertEqual(get.call_count, 1, "the tile was bought more than once")
        self.assertEqual(mb.spend_report()["credits"], 200)
        self.assertEqual(mb.spend_report()["from_cache"], 2)

    def test_a_webp_response_to_an_extensionless_path_is_cached_and_reused(self):
        """The regression test for the extension bug, end to end rather than on the stem."""
        with mock.patch.object(mb, "run_stamp", return_value="run-1"), \
             mock.patch.object(mb.requests, "get", return_value=self._resp(b"webpbytes", "image/webp")) as get:
            mb.tile_bytes("map", "vector/X/t/spec/5/9/9")
            body, ctype, src = mb.tile_bytes("map", "vector/X/t/spec/5/9/9")
        self.assertEqual((src, ctype, body), ("cache", "image/webp", b"webpbytes"))
        self.assertEqual(get.call_count, 1)

    def test_the_run_stamp_is_sent_upstream_as_meteoblues_own_cache_buster(self):
        with mock.patch.object(mb, "run_stamp", return_value="2026-12-03T16:37:19"), \
             mock.patch.object(mb.requests, "get", return_value=self._resp(b"x")) as get:
            mb.tile_bytes("map", "vector/X/t/spec/5/1/1")
        self.assertEqual(get.call_args.kwargs["params"]["lastUpdate"], "2026-12-03T16:37:19")

    def test_a_429_is_not_charged_and_starts_a_cooldown(self):
        with mock.patch.object(mb, "run_stamp", return_value="r"), \
             mock.patch.object(mb.requests, "get", return_value=self._resp(b"", status=429)):
            with self.assertRaises(mb.Refused):
                mb.tile_bytes("map", "vector/X/t/spec/5/1/1")
        self.assertEqual(mb.spend_report()["credits"], 0)
        self.assertTrue(mb.spend_report()["cooling_down"])

    def test_a_rejected_key_stops_asking(self):
        with mock.patch.object(mb, "run_stamp", return_value="r"), \
             mock.patch.object(mb.requests, "get", return_value=self._resp(b"", status=403)):
            with self.assertRaises(mb.Refused):
                mb.tile_bytes("map", "vector/X/t/spec/5/1/1")
        self.assertTrue(mb.spend_report()["cooling_down"],
                        "a 403 must not be retried on every tile of every pan")

    def test_a_caller_that_may_not_spend_gets_nothing_rather_than_a_call(self):
        with mock.patch.object(mb, "run_stamp", return_value="r"), \
             mock.patch.object(mb.requests, "get") as get:
            with self.assertRaises(mb.Refused):
                mb.tile_bytes("map", "vector/X/t/spec/5/1/1", allow_fetch=False)
        get.assert_not_called()

    def test_a_free_endpoint_is_not_charged(self):
        with mock.patch.object(mb.requests, "get", return_value=self._resp(b"{}", "application/json")):
            mb.tile_bytes("time", "daily/LHASA2")
        self.assertEqual(mb.spend_report()["credits"], 0)


class DecodeTests(unittest.TestCase):
    """
    The ramp is the encoding, so decoding must be exact - and must refuse anything else.

    A wrong band here becomes a wrong warning, which is the one failure mode this whole
    approach has to be safe against.
    """

    def test_our_own_palette_decodes_exactly(self):
        body = _png([(0, 64, (0, 0, 0, 255)), (64, 128, (60, 0, 0, 255)),
                     (128, 192, (120, 0, 0, 255)), (192, 256, (240, 0, 0, 255))])
        g = mbb._decode(body)
        self.assertEqual(g.shape, (256, 256))
        self.assertEqual(sorted(np.unique(g).tolist()), [0, 1, 2, 4])

    def test_a_transparent_pixel_is_no_reading_rather_than_zero(self):
        g = mbb._decode(_png([(0, 256, (0, 0, 0, 0))]))
        self.assertTrue((g == -1).all(), "transparent must mean 'not known', never 'nothing forecast'")

    def test_a_colour_we_did_not_ask_for_is_dropped_not_guessed(self):
        """If Meteoblue ignored the requested ramp, the honest answer is no answer."""
        for rgba in ((60, 200, 0, 255), (60, 0, 200, 255), (37, 0, 0, 255)):
            g = mbb._decode(_png([(0, 256, rgba)]))
            self.assertTrue((g == -1).all(), f"{rgba} should not decode to a band")

    def test_a_tile_of_the_wrong_size_is_an_error(self):
        with self.assertRaises(ValueError):
            mbb._decode(_png([(0, 128, (60, 0, 0, 255))], size=128))

    def test_the_spec_we_send_matches_what_we_decode(self):
        spec = mbb.layer_spec("rain")
        self.assertTrue(spec.startswith("61~sfc~daily~sum~contourSteps~"))
        for k, b in enumerate(mbb.VARS["rain"]["bounds"], start=1):
            self.assertIn(f"{b}~rgb({mbb.STEP * k},0,0)", spec)


class ThresholdParityTests(unittest.TestCase):
    """
    Meteoblue has to be judged on the board's own ladder, or the cross-check means nothing.
    These assertions are what stops the two drifting apart in a later edit.
    """

    def test_rain_bands_are_the_boards_rain_bands(self):
        self.assertEqual([float(b) for b in dr.RAIN["bounds"]], mbb.VARS["rain"]["bounds"])

    def test_cape_bands_are_the_boards_cape_bands(self):
        self.assertEqual([float(b) for b in dr.CAPE["bounds"]], mbb.VARS["cape"]["bounds"])

    def test_snow_bands_line_up_with_the_boards_water_equivalent_ladder(self):
        """1 mm w.e. ~ 1 cm of fresh snow, the ratio district_reports.SNOW states."""
        self.assertEqual([float(b) for b in dr.SNOW["bounds"]], mbb.VARS["snow"]["bounds"])
        self.assertEqual(mbb.VARS["snow"]["unit"], "cm")

    def test_aqi_bands_land_on_the_boards_air_ladder(self):
        """EPA category edges: 100 USG -> Watch, 150 Unhealthy, 200 Very unhealthy, 300 Hazardous."""
        self.assertEqual(mbb.VARS["aqi"]["bounds"], [100.0, 150.0, 200.0, 300.0])

    def test_the_area_rule_is_the_same_tenth_of_a_district(self):
        from . import decision_board as db
        self.assertEqual(mbb.AREA_SHARE, db.AREA_SHARE)

    def test_every_variable_declares_four_bounds_so_a_band_is_0_to_4(self):
        for var, spec in mbb.VARS.items():
            self.assertEqual(len(spec["bounds"]), 4, var)
            self.assertEqual(spec["bounds"], sorted(spec["bounds"]), f"{var} bounds not ascending")


class GeometryTests(unittest.TestCase):
    def test_pakistan_fits_in_two_tiles_at_zoom_four(self):
        self.assertEqual(sorted(mbb.tiles_covering_pakistan()), [(10, 6), (11, 6)])

    def test_the_whole_district_window_lands_inside_those_tiles(self):
        w = dr._WIN
        covered = set(mbb.tiles_covering_pakistan())
        for lon in (w["west"], w["east"]):
            for lat in (w["south"], w["north"]):
                x, y = mbb._tile_of([lon], [lat])
                self.assertIn((int(x[0]), int(y[0])), covered, f"{lon},{lat} outside the fetched tiles")


class LevelsTests(TestCase):
    """The 10 % area rule, driven by synthetic tiles rather than the network."""

    def _run(self, grid_for):
        with mock.patch.object(mbb, "_grid", side_effect=lambda v, d, allow_fetch=True: (grid_for(), [])):
            return mbb.levels("rain", "2026-12-04TZ")

    def test_an_empty_tile_set_is_no_coverage_not_a_quiet_day(self):
        level, cov, _ = self._run(lambda: {})
        self.assertTrue((level == 0).all())
        self.assertTrue((cov == 0).all(), "no tiles must read as 'not known', not as level 0 everywhere")

    def test_a_uniform_band_three_tile_puts_every_district_at_three(self):
        g = np.full((256, 256), 3, np.int8)
        level, cov, _ = self._run(lambda: {t: g for t in mbb.tiles_covering_pakistan()})
        self.assertTrue((level == 3).all())
        self.assertTrue(np.allclose(cov, 1.0))

    def test_unreadable_pixels_do_not_dilute_the_share(self):
        """Coverage is the share of pixels that could be read; the level is judged on those."""
        g = np.full((256, 256), -1, np.int8)
        g[:, :128] = 4
        level, cov, _ = self._run(lambda: {t: g for t in mbb.tiles_covering_pakistan()})
        self.assertTrue((cov <= 1.0).all())
        self.assertTrue((cov < 1.0).any(), "districts straddling the blank half should show partial coverage")
        self.assertTrue((cov == 0).any(), "districts wholly in the blank half should show no coverage")
        self.assertTrue((level[cov > 0] == 4).all(),
                        "where some pixels are blank, the readable ones still decide the band")
        self.assertTrue((level[cov == 0] == 0).all(),
                        "a district with no readable pixel must not be given a band")


class CapMatchTests(TestCase):
    """
    Reading districts out of PMD's prose. The text in these tests is PMD's own wording from
    the bulletin live on 4 Dec 2026, because that is the vocabulary that has to work.
    """

    REAL = ("Khyber-Pakhtunkhwa: Rain-wind/thunderstorm (snowfall over the mountain) is expected in "
            "Dir, Chitral, Swat, Kohistan, Shangla, Battagram, Mansehra, Abbottabad, Haripur, Buner, "
            "Malakand, Bajaur, Mohmand, Kohat, Peshawar, Charsadda, Nowshera, Mardan, Swabi, Khyber, "
            "Orakzai, Kurram, Hangu, Lakki Marwat, Karak, Bannu, D.I Khan and Waziristan from Thursday "
            "(night) to Saturday (night) with occasional gaps. "
            "Punjab/Islamabad: Rain-wind/thunderstorm is expected in Islamabad, Potohar region, Mianwali, "
            "Khushab, Layyah, Bhakkar, Sargodha, Murree and surroundings on Friday and Saturday. "
            "Kashmir/Gilgit-Baltistan: Intermittent Rain/wind (snow over the hills) is expected in "
            "Gilgit-Baltistan (Diamir, Astore, Ghizer, Skardu, Hunza, Gilgit, Ghanche and Shigar), "
            "Kashmir (Neelum valley, Muzaffarabad, Rawalakot, Poonch, Hattian, Bagh, Haveli, Sudhanoti, "
            "Kotli, Bhimber and Mirpur) from Friday to Sunday (Morning). "
            "Balochistan: Isolated rain-wind/thunderstorm is expected in Quetta, Qila Abdullah, "
            "Qila Saifullah, Chaman, Pishin, Ziarat, Zhob, Musakhel and surroundings on Friday and Saturday.")

    def setUp(self):
        self.idx = {m["name"].strip().lower(): i for i, m in enumerate(dr.raster()["meta"])}
        self.name = {i: m["name"] for i, m in enumerate(dr.raster()["meta"])}

    def _names(self, text):
        found, unmatched = mbb.cap_districts(text, self.idx)
        return {self.name[i] for i in found}, unmatched

    def test_pmds_real_bulletin_matches_every_name_it_writes(self):
        got, unmatched = self._names(self.REAL)
        self.assertEqual(unmatched, [], "an alias points at a district name that does not exist")
        self.assertGreater(len(got), 60)
        for expect in ("Peshawar", "Chitral", "Swat", "Mansehra", "Quetta", "Skardu", "Hunza", "Mirpur"):
            self.assertIn(expect, got)

    def test_a_province_heading_is_not_read_as_the_district_of_a_similar_name(self):
        got, _ = self._names("Khyber-Pakhtunkhwa: dry weather over the province.")
        self.assertNotIn("Khyber", got, "the KP heading must not raise Khyber district")

    def test_pmds_spellings_reach_the_right_district(self):
        for wrote, expect in [("Battagram", "Batagram"), ("D.I Khan", "Dera Ismail Khan"),
                              ("Qila Abdullah", "Killa Abdullah"), ("Sudhanoti", "Sudhnoti"),
                              ("Neelum valley", "Neelam Valley"), ("Mandi Bahuddin", "Mandi Bahauddin"),
                              ("Nawabshah", "Shaheed Benazir Abad"), ("Turbat", "Kech"),
                              ("Umerkot", "Umer Kot"), ("Torghar", "Tor Ghar")]:
            got, _ = self._names(f"Rain is expected in {wrote} tomorrow.")
            self.assertIn(expect, got, f"PMD's {wrote!r} did not reach {expect!r}")

    def test_one_pmd_name_can_mean_several_districts(self):
        got, _ = self._names("Snow is expected in Dir, Kohistan and Waziristan.")
        self.assertEqual(got, {"Lower Dir", "Upper Dir", "Lower Kohistan", "Upper Kohistan",
                               "Kolai Palas", "North Waziristan", "South Waziristan"})

    def test_an_area_pmd_names_instead_of_a_district_resolves_to_its_districts(self):
        got, _ = self._names("Rain in the Potohar region and in Galliyat.")
        self.assertEqual(got, {"Rawalpindi", "Attock", "Chakwal", "Jhelum", "Islamabad", "Abbottabad"})

    def test_an_ordinary_english_word_is_not_a_district(self):
        got, _ = self._names("Travellers should use the transport hub and fill the water tank, "
                             "and follow the dir ections given.")
        self.assertEqual(got, set(), "lower-case common words must not be read as place names")
        got, _ = self._names("Rain is expected in Hub and Tank.")
        self.assertEqual(got, {"Hub", "Tank"}, "capitalised, these are real districts")

    def test_each_district_carries_pmds_own_sentence(self):
        found, _ = mbb.cap_districts(self.REAL, self.idx)
        i = self.idx["quetta"]
        self.assertIn("Quetta", found[i]["quote"])
        self.assertIn("Isolated rain-wind/thunderstorm", found[i]["quote"])
        self.assertNotIn("Khyber-Pakhtunkhwa", found[i]["quote"],
                         "the quote must be Quetta's own sentence, not the whole bulletin")

    def test_no_district_is_raised_from_a_bulletin_that_names_none(self):
        got, _ = self._names("Mainly dry weather is expected over most districts of the province.")
        self.assertEqual(got, set())

    def test_cap_severity_and_certainty_map_onto_the_boards_ladder(self):
        self.assertEqual([mbb.CAP_LEVEL[k] for k in ("minor", "moderate", "severe", "extreme")], [1, 2, 3, 4])
        self.assertEqual(mbb.CAP_LEVEL["unknown"], 0, "an unknown severity must not invent a level")
        self.assertGreater(mbb.CAP_CONF["observed"], mbb.CAP_CONF["possible"])
        self.assertGreater(mbb.CAP_CONF["possible"], mbb.CAP_CONF["unlikely"])


def _var_doc(var, iso, levels, coverage=None):
    n = dr.raster()["n"]
    return {"model": "meteoblue", "var": var, "run": "run-1", "built_at": time.time(),
            "bounds": mbb.VARS[var]["bounds"], "unit": mbb.VARS[var]["unit"],
            "what": mbb.VARS[var]["what"], "domain": mbb._domain(var), "misses": [],
            "dates": {iso: {"level": list(levels), "coverage": list(coverage if coverage is not None else [1.0] * n)}}}


class BoardLaneTests(TestCase):
    """The Decision Board lane: what it spends, and what it is allowed to conclude."""

    def setUp(self):
        from . import decision_board as db
        self.db = db
        self.today = db._today().isoformat()
        self.n = dr.raster()["n"]

    def _quiet_free_routes(self):
        """CAP and the observed-imagery listing stubbed out; both are free and tested elsewhere."""
        return [mock.patch.object(mbb, "cap_warnings", return_value={"alerts": [], "at": time.time(),
                                                                     "calls": 0, "error": None}),
                mock.patch.object(mbb, "past_outlook", return_value={})]

    def test_no_thunderstorm_entries_means_no_cape_or_helicity_tiles_are_bought(self):
        """
        The single biggest saving in the lane. In a Pakistani winter the board usually has no
        thunderstorm entries at all, and CAPE plus helicity would cost 2,400 credits - a tenth
        of the day's budget - for an answer nothing would read.
        """
        entries, status = [], []
        with mock.patch.object(mbb, "storm_support") as storm, \
             mock.patch.object(mbb, "variable") as var, \
             mock.patch.object(mbb, "air_support", return_value={"dates": {}}):
            for p in self._quiet_free_routes():
                self.enterContext(p)
            self.db._meteoblue(entries, status)
        storm.assert_not_called()
        var.assert_not_called()
        detail = next(r for r in status if r["id"] == "meteoblue")["detail"]
        self.assertIn("no thunderstorm entries in range", detail)
        self.assertIn("no snow entries in range", detail)

    def test_a_thunderstorm_entry_is_what_buys_the_shear_check(self):
        entries = [(0, {"h": "storm", "lvl": 1, "day": 0, "conf": 0.7, "src": "ECMWF IFS", "v": "x"})]
        status = []
        heli = _var_doc("helicity", self.today, [0] * self.n)
        with mock.patch.object(mbb, "storm_support", return_value={"helicity": heli, "cape": {}}) as storm, \
             mock.patch.object(mbb, "air_support", return_value={"dates": {}}):
            for p in self._quiet_free_routes():
                self.enterContext(p)
            self.db._meteoblue(entries, status)
        storm.assert_called_once()

    def test_absent_shear_lowers_confidence(self):
        entries = [(0, {"h": "storm", "lvl": 2, "day": 0, "conf": 0.70, "src": "ECMWF IFS", "v": "x"})]
        heli = _var_doc("helicity", self.today, [0] * self.n)       # band 0: never reached 100 m2/s2
        self.db._mb_storm(entries, {"helicity": heli, "cape": {}})
        e = entries[0][1]
        self.assertLess(e["conf"], 0.70)
        self.assertEqual(e["lvl"], 2, "shear must never change the level")
        self.assertIn("no wind shear to organise it", e["note"])

    def test_high_shear_does_not_raise_confidence(self):
        """
        One-directional on purpose. A raster tile is one day, so the only helicity on offer is
        the day's maximum, and on 4 Dec 2026 - a day with almost no instability anywhere - that
        maximum still put 76 districts in the 300-450 m2/s2 band. A high reading cannot be told
        apart from shear at 3 a.m., so it is reported and nothing more.
        """
        entries = [(0, {"h": "storm", "lvl": 2, "day": 0, "conf": 0.70, "src": "ECMWF IFS", "v": "x"})]
        heli = _var_doc("helicity", self.today, [4] * self.n)
        self.db._mb_storm(entries, {"helicity": heli, "cape": {}})
        e = entries[0][1]
        self.assertEqual(e["conf"], 0.70, "a 24-hour maximum must not buy confidence")
        self.assertEqual(e["lvl"], 2)
        self.assertIn("not necessarily shear at storm time", e["note"])

    def test_shear_is_not_read_where_there_is_no_coverage(self):
        entries = [(0, {"h": "storm", "lvl": 2, "day": 0, "conf": 0.70, "src": "ECMWF IFS", "v": "x"})]
        heli = _var_doc("helicity", self.today, [0] * self.n, coverage=[0.0] * self.n)
        self.assertEqual(self.db._mb_storm(entries, {"helicity": heli, "cape": {}}), 0)
        self.assertEqual(entries[0][1]["conf"], 0.70)

    def test_only_ecmwfs_own_storm_entries_are_touched(self):
        """Another model's entry already carries its own reasoning; this must not double-count."""
        entries = [(0, {"h": "storm", "lvl": 2, "day": 0, "conf": 0.70,
                        "src": "Other models (GEFS, GDPS)", "v": "x"})]
        heli = _var_doc("helicity", self.today, [0] * self.n)
        self.assertEqual(self.db._mb_storm(entries, {"helicity": heli, "cape": {}}), 0)

    def test_snow_that_meteoblue_does_not_see_as_snow_costs_nothing(self):
        """This test used to assert the opposite, and the measurement is why it changed.

        Meteoblue's tile-read snow band was measured on 11 Dec 2026 over 489 district-days:
        0 agreements against 36 misses, a detection rate of 0.0%, while ECMWF crossed the
        same 2 cm threshold under the same area rule on 7.4% of them. The branch therefore
        fired on every snow entry in range and took 15% off all of them without ever
        carrying information - and contradicted PMD WRF and all five other centres in the
        same sentence once board_snow_models started asking the same question properly.
        A check with zero detection is not evidence against snow.
        """
        entries = [(0, {"h": "snow", "lvl": 2, "day": 0, "conf": 0.80, "src": "ECMWF IFS", "v": "x"})]
        touched, quiet = self.db._mb_snow(entries, _var_doc("snow", self.today, [0] * self.n))
        e = entries[0][1]
        self.assertEqual(e["conf"], 0.80)
        self.assertIsNone(e.get("note"))
        self.assertEqual(e["lvl"], 2)
        self.assertEqual((touched, quiet), (0, 1), "it is still counted and still reported")

    def test_snow_that_meteoblue_confirms_raises_confidence(self):
        entries = [(0, {"h": "snow", "lvl": 2, "day": 0, "conf": 0.80, "src": "ECMWF IFS", "v": "x"})]
        self.db._mb_snow(entries, _var_doc("snow", self.today, [2] * self.n))
        self.assertGreater(entries[0][1]["conf"], 0.80)
        self.assertIn("agrees it falls as snow", entries[0][1]["note"])

    def test_cams_air_quality_only_fills_gaps(self):
        """NCOP's own stations and forecast come first; CAMS is for districts they do not cover."""
        aq = _var_doc("aqi", self.today, [2] * self.n)
        entries = [(0, {"h": "air", "lvl": 1, "day": 0, "conf": 0.9,
                        "src": "National Air Quality Watch", "v": "x"})]
        added = self.db._mb_air(entries, aq)
        self.assertEqual(added, self.n - 1, "every district but the covered one should be filled")
        self.assertFalse(any(e["src"].startswith("Copernicus") for i, e in entries if i == 0),
                         "district 0 already had an air entry and must not get a second")

    def test_cams_air_quality_is_marked_beta_and_not_over_confident(self):
        entries = []
        self.db._mb_air(entries, _var_doc("aqi", self.today, [3] * self.n))
        e = entries[0][1]
        self.assertTrue(e["beta"])
        self.assertLessEqual(e["conf"], 0.6)
        self.assertEqual(e["lvl"], 3)
        self.assertIn("very unhealthy", e["v"])

    def test_cap_alerts_become_pmd_entries_over_their_own_validity_window(self):
        from datetime import timedelta
        d0 = self.db._today()
        alert = {"id": 1, "severity": "Severe", "certainty": "Likely", "urgency": "Expected",
                 "level": 3, "conf": 0.8, "event": "Press Release", "headline": "Heavy rain",
                 "sender": "PMD/NWFC", "onset": d0.isoformat() + "T06:00:00",
                 "expires": (d0 + timedelta(days=6)).isoformat() + "T18:00:00",
                 "sent": d0.isoformat() + "T05:00:00", "categories": ["Met"], "response": ["Prepare"],
                 "cap_urls": [], "districts": {5: ["Swat"]}, "quotes": {5: "Heavy rain is expected in Swat"},
                 "named": 1, "unmatched": [], "regions": ["Khyber Pakhtunkhwa"]}
        entries, status = [], []
        self.db._mb_cap(entries, status, {"alerts": [alert], "at": time.time(), "calls": 1, "error": None})
        days = sorted(e["day"] for i, e in entries)
        self.assertEqual(days, [0, 1, 2, 3, 4, 5, 6], "the alert should cover onset to expiry, and no further")
        self.assertTrue(all(e["lvl"] == 3 for i, e in entries))
        self.assertTrue(all(e["h"] == "pmd" for i, e in entries))
        self.assertIn("Heavy rain is expected in Swat", entries[0][1]["v"])
        # The board's own lead-time decay (`_conf_forecast`) is a step function, flat to day 2
        # and again to day 5, so the test spans a step rather than assuming a smooth slope.
        confs = [e["conf"] for i, e in sorted(entries, key=lambda t: t[1]["day"])]
        self.assertEqual(confs, sorted(confs, reverse=True), "confidence must never rise with lead")
        self.assertGreater(confs[0], confs[-1], "a bulletin six days out must not be as firm as today's")

    def test_an_alert_naming_no_district_raises_nothing(self):
        alert = {"id": 2, "severity": "Extreme", "certainty": "Observed", "level": 4, "conf": 0.9,
                 "event": "x", "headline": "h", "sender": "s", "onset": None, "expires": None,
                 "sent": None, "categories": [], "response": [], "cap_urls": [],
                 "districts": {}, "quotes": {}, "named": 0, "unmatched": [], "regions": []}
        entries, status = [], []
        self.db._mb_cap(entries, status, {"alerts": [alert], "at": time.time(), "calls": 1, "error": None})
        self.assertEqual(entries, [], "a nationwide escalation must not be invented from an unnamed alert")

    def test_no_pmd_alert_is_not_reported_as_all_clear(self):
        entries, status = [], []
        self.db._mb_cap(entries, status, {"alerts": [], "at": time.time(), "calls": 1, "error": None})
        row = status[0]
        self.assertEqual(row["state"], "check")
        self.assertIn("not the same as all clear", row["detail"])

    def test_meteoblue_is_registered_as_a_cross_check_model(self):
        keys = [k for k, _l, _s in self.db.MODEL_SOURCES]
        self.assertIn("meteoblue", keys)

    def test_the_lane_has_a_loader_task_of_its_own(self):
        self.assertIn("meteoblue", [t for t, _ in self.db.TASKS])
        self.assertEqual(self.db._TASK_OF["_meteoblue"], "meteoblue")

    def test_a_refusal_is_reported_rather_than_raised(self):
        """A spent budget must degrade the lane, never fail the board build."""
        entries = [(0, {"h": "storm", "lvl": 1, "day": 0, "conf": 0.7, "src": "ECMWF IFS", "v": "x"})]
        status = []
        with mock.patch.object(mbb, "storm_support", side_effect=mb.Refused("budget spent", 3600)), \
             mock.patch.object(mbb, "air_support", side_effect=mb.Refused("budget spent", 3600)):
            for p in self._quiet_free_routes():
                self.enterContext(p)
            self.db._meteoblue(entries, status)       # must not raise
        detail = next(r for r in status if r["id"] == "meteoblue")["detail"]
        self.assertIn("budget spent", detail)


class ConsensusDocTests(TestCase):
    def test_the_document_matches_what_the_consensus_consumes(self):
        n = dr.raster()["n"]
        doc = _var_doc("rain", "2026-12-04", [2] * n)
        with mock.patch.object(mbb, "variable", return_value=doc):
            state, out = mbb.consensus_doc()
        self.assertEqual(state, "ok")
        self.assertEqual(set(out["dates"]["2026-12-04"]), {"level", "mean"})
        self.assertEqual(len(out["dates"]["2026-12-04"]["level"]), n)

    def test_the_district_mean_is_reported_as_unknown_not_invented(self):
        """The Maps API serves pictures. A mean would be a number nobody sent us."""
        n = dr.raster()["n"]
        with mock.patch.object(mbb, "variable", return_value=_var_doc("rain", "2026-12-04", [2] * n)):
            _state, out = mbb.consensus_doc()
        self.assertTrue(all(v is None for v in out["dates"]["2026-12-04"]["mean"]))

    def test_no_days_means_unavailable_rather_than_a_quiet_forecast(self):
        with mock.patch.object(mbb, "variable", return_value=_var_doc("rain", "x", [])
                               | {"dates": {}}):
            state, out = mbb.consensus_doc()
        self.assertEqual(state, "unavailable")
        self.assertEqual(out["dates"], {})


class ProxyViewTests(_Isolated):
    """The browser's only route to Meteoblue."""

    def setUp(self):
        super().setUp()
        self.c = Client()

    def test_a_tile_is_served_and_the_key_is_not_in_the_response(self):
        with mock.patch.object(mb, "tile_bytes", return_value=(b"PBFBYTES", "application/x-protobuf", "cache")):
            r = self.c.get("/api/meteoblue/map/vector/NEMSGLOBAL/2026-12-04TZ/61~sfc~daily~sum/5/23/12")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"PBFBYTES")
        self.assertEqual(r["X-NCOP-Tile-Source"], "cache")
        body = r.content + b"".join(f"{k}{v}".encode() for k, v in r.items())
        self.assertNotIn(mb._key().encode(), body) if mb._key() else None

    def test_an_unknown_endpoint_is_a_400_not_a_proxied_call(self):
        with mock.patch.object(mb, "tile_bytes", side_effect=ValueError("not a tile path")) as tb:
            r = self.c.get("/api/meteoblue/map/vector/../../secret/5/1/1")
        self.assertEqual(r.status_code, 400)

    def test_a_spent_budget_answers_503_with_a_retry_after(self):
        with mock.patch.object(mb, "tile_bytes", side_effect=mb.Refused("today's budget is spent", 3600)):
            r = self.c.get("/api/meteoblue/map/vector/X/t/spec/5/1/1")
        self.assertEqual(r.status_code, 503)
        self.assertEqual(r["Retry-After"], "3600")
        self.assertIn("budget", json.loads(r.content)["detail"])

    def test_only_an_allowlisted_query_parameter_is_passed_upstream(self):
        with mock.patch.object(mb, "tile_bytes", return_value=(b"x", "image/png", "cache")) as tb:
            self.c.get("/api/meteoblue/time/daily/LHASA2?lang=en&apikey=INJECTED&internal=true")
        self.assertEqual(tb.call_args.kwargs["extra"], {"lang": "en"},
                         "a page must not be able to add its own apikey or cost-changing parameter")

    def test_an_unchanged_tile_answers_304(self):
        with mock.patch.object(mb, "tile_bytes", return_value=(b"TILE", "image/png", "cache")):
            first = self.c.get("/api/meteoblue/map/vector/X/t/spec/5/1/1")
            again = self.c.get("/api/meteoblue/map/vector/X/t/spec/5/1/1",
                               HTTP_IF_NONE_MATCH=first["ETag"])
        self.assertEqual(again.status_code, 304)

    def test_the_spend_report_is_never_cached(self):
        r = self.c.get("/api/meteoblue/spend/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Cache-Control"], "no-store")
        self.assertIn("credits", json.loads(r.content))


class MethodCatalogueTests(TestCase):
    """
    board_method.py's own editing rule: when a threshold changes in code it changes there in
    the same commit, and these assertions are what makes that true rather than aspirational.
    """

    def setUp(self):
        from . import board_method, decision_board as db
        self.rows = {r["what"]: r for g in board_method.CATALOG for r in g["rows"]}
        self.db = db

    def test_the_shear_row_quotes_the_floor_the_code_uses(self):
        row = self.rows["Whether there is wind shear to organise a thunderstorm"]
        floor = mbb.VARS["helicity"]["bounds"][self.db.MB_SHEAR_FLOOR - 1]
        self.assertIn(f"{floor:.0f}", row["formula"])
        cut = round((1 - self.db.MB_SHEAR_DOWN) * 100)
        self.assertIn(f"{cut}%", row["formula"], "the confidence cut quoted does not match MB_SHEAR_DOWN")

    def test_the_shear_row_states_that_it_is_one_directional(self):
        row = self.rows["Whether there is wind shear to organise a thunderstorm"]
        self.assertIn("changes nothing", row["formula"])
        self.assertIn("one", row["limits"].lower())

    def test_the_snow_phase_row_quotes_the_density_assumption(self):
        row = self.rows["Whether precipitation falls as snow rather than rain"]
        self.assertIn("1 cm", row["limits"])
        self.assertIn(str(mbb.VARS["snow"]["code"]), row["data"])

    def test_the_cams_row_quotes_the_aqi_edges_the_code_uses(self):
        row = self.rows["Air pollution where neither a station nor the Pakistan forecast reaches"]
        for b in mbb.VARS["aqi"]["bounds"]:
            self.assertIn(f"{b:.0f}", row["formula"], f"AQI edge {b} is not quoted in the catalogue")

    def test_the_cap_row_quotes_the_severity_and_certainty_mapping(self):
        row = self.rows["PMD's own bulletins, read as CAP documents"]
        for word in ("Minor", "Moderate", "Severe", "Extreme", "Observed", "Likely", "Possible", "Unlikely"):
            self.assertIn(word, row["formula"], word)
        for v in (mbb.CAP_CONF["observed"], mbb.CAP_CONF["likely"], mbb.CAP_CONF["possible"]):
            self.assertIn(f"{v}", row["formula"], f"certainty weight {v} is not quoted")

    def test_the_cap_row_says_an_empty_result_is_not_all_clear(self):
        self.assertIn("not all clear", self.rows["PMD's own bulletins, read as CAP documents"]["limits"])

    def test_the_tile_decoding_row_quotes_the_ramp_step(self):
        row = self.rows["Whether a forecast rain band is actually read from a number"]
        self.assertIn(f"rgb({mbb.STEP}k, 0, 0)", row["formula"])
        self.assertIn(f"round(R / {mbb.STEP})", row["formula"])
        self.assertIn(f"zoom {mbb.ZOOM}", row["data"])
        self.assertIn(str(mb.CREDITS_PER_CALL), row["limits"])

    def test_the_observed_imagery_row_says_no_value_is_read_from_it(self):
        row = self.rows["How much observed imagery there is to look back at"]
        self.assertIn("No district value is read from these", row["limits"])
        self.assertIn(str(mbb.PAST_DAYS), row["data"])

    def test_every_new_row_still_obeys_the_files_own_rules(self):
        for what in ("Whether a forecast rain band is actually read from a number",
                     "Whether there is wind shear to organise a thunderstorm",
                     "Whether precipitation falls as snow rather than rain",
                     "Air pollution where neither a station nor the Pakistan forecast reaches",
                     "PMD's own bulletins, read as CAP documents",
                     "How much observed imagery there is to look back at"):
            r = self.rows[what]
            for field in ("data", "refresh", "formula", "limits"):
                self.assertTrue(str(r.get(field, "")).strip(), f"{what}: {field} empty")
            self.assertTrue(r["cites"], f"{what}: no citation")
            self.assertNotIn(r["limits"].strip().lower(), ("none", "n/a"), what)


class FramesViewTests(_Isolated):
    """
    The observed-frame list the radar animation walks instead of guessing.

    Guessing was the real bug: the 12 animation steps were built from the browser's clock,
    while Meteoblue's newest observed frame runs hours behind real time, so the most recent
    steps asked for frames that did not exist.
    """

    FRAMES = [{"value": "20261203/20261203_2315", "timestep": "2026-12-03T23:15:00+00:00"},
              {"value": "20261203/20261203_2330", "timestep": "2026-12-03T23:30:00+00:00"},
              {"value": "20261203/20261203_2345", "timestep": "2026-12-03T23:45:00+00:00"}]

    def setUp(self):
        super().setUp()
        self.c = Client()

    def test_the_real_frames_are_served_newest_last(self):
        with mock.patch.object(mb, "time_history", return_value={"frames": self.FRAMES, "error": None}):
            r = self.c.get("/api/meteoblue/frames/precipitation_global/")
        self.assertEqual(r.status_code, 200)
        d = json.loads(r.content)
        self.assertEqual(d["count"], 3)
        self.assertEqual(d["newest"], "2026-12-03T23:45:00+00:00")
        self.assertEqual(d["oldest"], "2026-12-03T23:15:00+00:00")
        self.assertEqual(d["frames"][-1]["value"], "20261203/20261203_2345")

    def test_the_value_is_already_the_tile_path_segment(self):
        """Nothing should have to format a frame name, which is how the guessing crept in."""
        with mock.patch.object(mb, "time_history", return_value={"frames": self.FRAMES, "error": None}):
            r = self.c.get("/api/meteoblue/frames/satellite_global/")
        for f in json.loads(r.content)["frames"]:
            mb._validate("tiles", f"satellite_global/{f['value']}/5/23/12.jpg")

    def test_an_unknown_tileset_is_refused_rather_than_proxied(self):
        with mock.patch.object(mb, "time_history") as th:
            r = self.c.get("/api/meteoblue/frames/not_a_tileset/")
        self.assertEqual(r.status_code, 400)
        th.assert_not_called()

    def test_the_frames_route_is_not_swallowed_by_the_tile_route(self):
        """It sits above the catch-all; otherwise it would be proxied upstream as a tile path."""
        with mock.patch.object(mb, "time_history", return_value={"frames": [], "error": None}), \
             mock.patch.object(mb, "tile_bytes") as tb:
            self.c.get("/api/meteoblue/frames/satellite_global/")
        tb.assert_not_called()

    def test_listing_frames_costs_nothing(self):
        with mock.patch.object(mb.requests, "get") as get:
            get.return_value = mock.Mock(status_code=200, headers={},
                                         json=lambda: {"timesteps": self.FRAMES})
            mb.time_history("satellite_global", "20261120", "20261204")
        self.assertEqual(mb.spend_report()["credits"], 0)

    def test_a_failed_listing_is_an_empty_list_with_a_reason(self):
        with mock.patch.object(mb.requests, "get", side_effect=OSError("down")):
            doc = mb.time_history("satellite_global", "20261120", "20261204")
        self.assertEqual(doc["frames"], [])
        self.assertIn("OSError", doc["error"])


class PastOutlookAttributionTests(TestCase):
    """
    The sidebar's "Radar Layers" names mislead, and the mistake is easy to make twice.

    `dwd_satellite_infrared` is DWD's own GeoServer WMS and `imerg_precipitation_rate_14_days`
    is NASA Earthdata GIBS. Neither is Meteoblue, neither is metered, and neither must ever be
    attributed to the Meteoblue budget - otherwise a credit figure cannot be explained.
    """

    def test_meteoblues_own_tilesets_are_not_claimed_to_be_the_free_layers(self):
        claimed = {v["layer"] for v in mbb.PAST_TILESETS.values()}
        free = {k for k, _ in mbb.PAST_FREE_ELSEWHERE}
        self.assertEqual(claimed & free, set(),
                         "a Meteoblue tileset is attributed to a layer that is not Meteoblue")

    def test_the_free_layers_are_named_so_the_board_can_say_they_cost_nothing(self):
        keys = {k for k, _ in mbb.PAST_FREE_ELSEWHERE}
        self.assertEqual(keys, {"dwd_satellite_infrared", "imerg_precipitation_rate_14_days"})
        for _k, label in mbb.PAST_FREE_ELSEWHERE:
            self.assertIn("free", label.lower())

    def test_the_catalogue_says_which_observed_layers_are_not_meteoblue(self):
        from . import board_method
        rows = {r["what"]: r for g in board_method.CATALOG for r in g["rows"]}
        limits = rows["How much observed imagery there is to look back at"]["limits"]
        self.assertIn("NOT Meteoblue", limits)
        self.assertIn("DWD", limits)
        self.assertIn("Earthdata", limits)

    def test_the_board_row_states_the_free_layers_cost_nothing(self):
        from . import decision_board as db
        entries, status = [], []
        past = {k: {**v, "frames": 10, "from": "a", "to": "b", "age_h": 1.0, "error": None}
                for k, v in mbb.PAST_TILESETS.items()}
        with mock.patch.object(mbb, "cap_warnings", return_value={"alerts": [], "at": 0, "calls": 0, "error": None}), \
             mock.patch.object(mbb, "past_outlook", return_value=past), \
             mock.patch.object(mbb, "air_support", return_value={"dates": {}}):
            db._meteoblue(entries, status)
        detail = next(r for r in status if r["id"] == "mb_past")["detail"]
        self.assertIn("neither Meteoblue nor metered", detail)
        self.assertIn("DWD", detail)


def _blank_ledger():
    """A fresh ledger for today, so a test never inherits the real one from disk."""
    return dict(date=mb._today(), credits=0, calls=0, board_credits=0,
                served_from_cache=0, refused=0, refused_by={}, cooldown_until=0,
                minute=[], warn_calls=0, warn_credits=0)


class TheWarningBandsMeteoblueActuallyPublishes(TestCase):
    """Two of the four official-warning layers could never load.

    Meteoblue names its lead-time bands "all", "<24h", "24-48h" and ">48h". The browser
    sends the angle brackets percent-encoded, Django decodes them before a view sees
    them, and NCOP's own path guard allowed no angle bracket - so "<24h" and ">48h" were
    turned away with a 400 whatever the state of the budget, while "24-48h" and "all"
    went through. The map reported it as "no tile for part of this view", which reads
    like a model-domain edge and hid it.
    """

    def test_every_band_the_map_asks_for_is_accepted(self):
        for band in mb.WARN_BANDS:
            mb._validate("warn", f"{band}/3/5/2.pbf")      # raises if refused

    def test_the_two_with_angle_brackets_are_among_them(self):
        self.assertIn("<24h", mb.WARN_BANDS)
        self.assertIn(">48h", mb.WARN_BANDS)

    def test_the_map_and_the_proxy_agree_on_the_spelling(self):
        """The layer config sends them percent-encoded; what arrives is the decoded
        form, so the two lists have to be the same list."""
        from urllib.parse import unquote

        js = io.open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..",
                                  "frontend", "src", "modules", "time-functions.js"),
                     encoding="utf-8").read()
        block = js[js.index("generateMBX_MeteoblueOfficialWeatherWarningsLayers"):]
        listed = block[block.index("const urls = ["):block.index("]", block.index("const urls = ["))]
        asked = [unquote(part.strip().strip('"\'')) for part in
                 listed.split("[", 1)[1].split(",")]
        self.assertTrue(asked, "no warning bands found in the layer config")
        # Every band the map asks for must be one the proxy knows; the proxy may know
        # more (meteoalarm is served by the same API but not currently on the map).
        self.assertEqual(sorted(set(asked) - set(mb.WARN_BANDS)), [])

    def test_a_band_it_does_not_publish_is_still_refused(self):
        for bad in ("<36h", "72h", "", "all/extra"):
            with self.assertRaises(ValueError):
                mb._validate("warn", f"{bad}/3/5/2.pbf")

    def test_the_guard_still_turns_away_what_it_is_there_for(self):
        for bad in ("../../etc/passwd/3/5/2.pbf", "all;rm -rf/3/5/2.pbf",
                    "all/3/5/2.pbf?apikey=x"):
            with self.assertRaises(ValueError):
                mb._validate("warn", bad)


class TheLedgerSaysWhenItIsRefusing(TestCase):
    """A spend report that reads "refused: 0" beside a blank map explains nothing.

    Only a 429 from Meteoblue used to be counted. A budget that had simply run out -
    by far the commoner reason, and the one behind every 503 on the map - was not.
    """

    def setUp(self):
        # A ledger of our own. Loading the real one would read whatever the running
        # server has spent and refused today, which is not a fixture.
        self._doc = mb._L["doc"]
        mb._L["doc"] = _blank_ledger()
        self.addCleanup(lambda: mb._L.__setitem__("doc", self._doc))

    def _spent(self):
        d = mb._ledger()
        d["credits"] = mb.DAILY_CREDITS
        return d

    def test_a_refused_call_is_counted_and_named(self):
        self._spent()
        with self.assertRaises(mb.Refused):
            mb._may_call()
        report = mb.spend_report()
        self.assertEqual(report["refused"], 1)
        self.assertEqual(report["refused_by"], {"budget-spent": 1})

    def test_a_background_job_running_out_is_told_apart_from_the_map(self):
        d = mb._ledger()
        d["board_credits"] = int(mb.DAILY_CREDITS * mb.BOARD_CREDIT_SHARE)
        with self.assertRaises(mb.Refused):
            mb._may_call(board=True)
        self.assertEqual(mb.spend_report()["refused_by"], {"board-budget-spent": 1})

    def test_counting_a_refusal_does_not_touch_the_disk(self):
        """There can be hundreds of refusals in a few seconds, one per tile the map
        wants; writing the ledger for each would cost more than the refusal saves."""
        self._spent()
        with mock.patch.object(mb, "_atomic_write") as wrote:
            for _ in range(50):
                with self.assertRaises(mb.Refused):
                    mb._may_call()
        wrote.assert_not_called()
        self.assertEqual(mb.spend_report()["refused"], 50)


class AWarningTileCostsTwentyMapTiles(TestCase):
    """The warnings host is billed at a different rate and says so to nobody.

    From the account's own usage statistics for 1-16 December 2026: warnings 13,918 calls
    for 55,672,000 credits, which is exactly 4,000 a call, against 200 for a map tile -
    and that feed was 98.3% of everything the account spent. The warnings host sends no
    MB-Credits-Accounted header at all (measured), so NCOP fell back to 200 and
    under-counted its dominant feed twentyfold.
    """

    def setUp(self):
        self._doc = mb._L["doc"]
        mb._L["doc"] = _blank_ledger()
        self.addCleanup(lambda: mb._L.__setitem__("doc", self._doc))

    def test_the_rates_are_the_ones_the_account_is_billed(self):
        self.assertEqual(mb.CREDITS_BY_KIND["warn"], 4000)
        self.assertEqual(mb.CREDITS_BY_KIND["map"], 200)
        self.assertEqual(mb.CREDITS_BY_KIND["time"], 0)       # the Time API is free
        self.assertEqual(mb.CREDITS_BY_KIND["warn"], 20 * mb.CREDITS_BY_KIND["map"])

    def test_a_silent_upstream_is_charged_the_rate_not_the_default(self):
        """No header is the normal case for warnings, not an error case."""
        resp = mock.Mock(headers={})
        with mock.patch.object(mb, "_save_ledger"):
            self.assertEqual(mb._charge(resp, board=False, kind="warn"), 4000)
            self.assertEqual(mb._charge(resp, board=False, kind="map"), 200)

    def test_what_meteoblue_does_say_still_wins(self):
        resp = mock.Mock(headers={"MB-Credits-Accounted": "123"})
        with mock.patch.object(mb, "_save_ledger"):
            self.assertEqual(mb._charge(resp, board=False, kind="warn"), 123)

    def test_the_gate_reserves_what_the_feed_really_costs(self):
        """With a flat reservation the expensive feed walked through a budget that had
        only room for a cheap one."""
        d = mb._ledger()
        d["credits"] = mb.DAILY_CREDITS - 1000        # room for a map tile, not a warning
        mb._may_call(kind="map")                      # allowed
        with self.assertRaises(mb.Refused):
            mb._may_call(kind="warn")

    def test_warnings_spend_is_reported_on_its_own(self):
        resp = mock.Mock(headers={})
        with mock.patch.object(mb, "_save_ledger"):
            mb._charge(resp, board=False, kind="warn")
        self.assertEqual(mb.spend_report()["warn_credits"], 4000)


class TheBudgetCoversAtLeastOneLayer(TestCase):
    """The old budget was 100 calls. One eleven-frame hourly layer over Pakistan at
    provincial zoom is 176 map tiles, so a single layer activation spent 1.76 days and
    every Meteoblue layer went to 503 within seconds."""

    FRAMES_ON_THE_BIGGEST_HOURLY_LAYER = 11
    TILES_OVER_PAKISTAN_AT_Z6 = 16

    def test_one_layer_activation_fits_inside_a_day(self):
        cost = (self.FRAMES_ON_THE_BIGGEST_HOURLY_LAYER
                * self.TILES_OVER_PAKISTAN_AT_Z6 * mb.CREDITS_BY_KIND["map"])
        self.assertLess(cost, mb.DAILY_CREDITS,
                        "a single layer still cannot be opened within the daily budget")

    def test_one_look_at_every_warning_band_fits_too(self):
        cost = 4 * self.TILES_OVER_PAKISTAN_AT_Z6 * mb.CREDITS_BY_KIND["warn"]
        self.assertLess(cost, mb.DAILY_CREDITS)

    def test_the_budget_stays_inside_what_the_account_has(self):
        """Read 16 Dec 2026: 2,311,127,360 credits left, expiring 2027-08-01 (228 days),
        with the account already burning 3,538,675 a day across all its consumers."""
        remaining, days, other_burn = 2_311_127_360, 228, 3_538_675
        self.assertLess((mb.DAILY_CREDITS + other_burn) * days, remaining)


class ALayerMustBeAbleToFinishLoading(TestCase):
    """The per-minute gate, not the budget, is what was breaking the hourly layers.

    Every frame of a layer is its own tile source and they all load the moment the layer
    is switched on, so turning one on is a burst, not a trickle. Measured 16 December
    2026: 599 of 828 tile requests refused by this gate and none at all by the budget.
    A refused tile is not retried by Mapbox, so it leaves a hole in the map.
    """

    FRAMES_ON_AN_HOURLY_LAYER = 12
    TILES_OVER_PAKISTAN = {5: 4, 6: 16, 7: 49}

    def test_an_hourly_layer_fits_in_one_minute_at_working_zooms(self):
        for z in (5, 6):
            burst = self.FRAMES_ON_AN_HOURLY_LAYER * self.TILES_OVER_PAKISTAN[z]
            self.assertLessEqual(
                burst, mb.MAX_CALLS_PER_MIN,
                f"an hourly layer at zoom {z} is {burst} tiles and cannot finish loading")

    def test_it_stays_inside_what_meteoblue_documents(self):
        """"Without further agreement, we impose a rate limit of 500 calls per minute" -
        and NCOP is not the only system holding this key."""
        self.assertLessEqual(mb.MAX_CALLS_PER_MIN, 500)
        self.assertLessEqual(mb.MAX_CALLS_PER_MIN, 400,
                             "leave headroom for the other consumers of this account")

    def test_spend_is_still_guarded_by_the_budget_not_the_rate(self):
        """A minute of warnings at the rate cap would be 1.6M credits, so the daily
        budget has to be the limit that actually binds."""
        worst_minute = mb.MAX_CALLS_PER_MIN * mb.CREDITS_BY_KIND["warn"]
        self.assertLess(mb.DAILY_CREDITS, worst_minute * 2,
                        "the budget must bite before a sustained expensive burst can")
