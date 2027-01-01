"""
The road's STANDING ground, and the road file that outlived its clock. 1 January 2027.

Two faults, found together because they produce the same symptom - a road card reporting
0 km while the map shows susceptibility:

  * _stats read av_class for EVERY lane, so the landslide lane reported snow-slide release
    ground. Measured on the national network: 175.2 km against the 3,308.4 km actually on
    sliding ground, with 45 districts reading zero while carrying sliding ground under the
    road (Khuzdar 326.0 km, Killa Saifullah 207.9 km, Mastung 151.0 km). No district has
    release ground without sliding ground, so the avalanche lane's own figure was right all
    along - which is exactly why nobody noticed.
  * road_points() refused a file past EXPOSURE_MAX_AGE_S and rebuilt instead. The national
    network was written on 2 December, so on 1 January it crossed that clock mid-session, the
    rebuild timed out against the GeoServer at 172.18.7.35, and every road lane in all 163
    districts reported a 0 km network while a usable file sat on disk. exposure() had already
    been given the stale-fallback rule for the same reason; the road network had not.

No network and no Earth Engine: the file and the report are both fixtures.
"""
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from unittest import mock

import numpy as np
from django.conf import settings
from django.test import SimpleTestCase

from . import board_susceptibility as bs
from . import district_reports as dr

JS = (Path(settings.BASE_DIR).parent / "frontend" / "src" / "modules"
      / "decision-board.js").read_text(encoding="utf-8")

N = 12


def points(av=None, ls=None):
    """The road network fixture, with BOTH ground classes so the lanes can be told apart."""
    return {
        "road": np.array([0, 0, 0, 0, 1, 1, 1, 1, 1, 1, 1, 1], np.int32),
        "district": np.array([7, 7, 7, 7, 7, 7, 7, 7, 9, 9, 9, 9], np.int32),
        "km": np.full(N, 0.5, np.float32),
        "elev": np.array([500, 520, 2400, 2600, 900, 950, 3000, 3100, 3200, 3300, 100, 120], np.float32),
        "slope": np.full(N, 20.0, np.float32),
        # Deliberately DIFFERENT ground: release ground on the last two points of district 7,
        # sliding ground on the first four. A lane that reads the wrong column cannot pass.
        "av_class": np.array(av if av is not None else [0, 0, 0, 0, 0, 0, 3, 3, 0, 0, 0, 0], np.int8),
        "ls_class": np.array(ls if ls is not None else [3, 3, 2, 2, 0, 0, 0, 0, 0, 0, 0, 0], np.int8),
        "lon": np.linspace(72.0, 72.11, N).astype(np.float32),
        "lat": np.linspace(35.0, 35.11, N).astype(np.float32),
        "place": np.array([0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5], np.int32),
        "places": ["Aulia", "Bidok", "Chamuz", "Dasu", "Eidgah", "Fatehpur"],
        "roads": [{"code": "N-95", "name": "Chakdara-Chitral", "kind": "highway", "km": 2.0},
                  {"code": "M-1", "name": "Peshawar-Islamabad", "kind": "motorway", "km": 4.0}],
    }


def doc(key="ecmwf_snowfall", lv=None, adv=None):
    """A report with a QUIET day: no road is rated by the forecast, so only ground can speak."""
    f = [{"key": "20270101", "date": "2027-01-01", "time": None}]
    lv = np.array(lv if lv is not None else [0] * N, np.int8)
    adv = np.array(adv if adv is not None else [0] * N, np.int8)
    return {
        "source": "20270101000000", "built_at": "2027-01-01T06:00:00Z", "frames": f,
        "_road_levels": [(lv, adv)],
        "records": [{"exposed": {"population": {"7": 72911}}}],
        "road_spec": dict(dr.ROAD_SPECS[key], colors=list(dr.ROAD_COLORS)),
    }


class Fake:
    def __init__(self, d=None, p=None):
        self.d, self.p = d, p

    def __enter__(self):
        self._r, self._pts, self._ras = dr.report, dr.road_points, dr.raster
        meta = [{"name": f"D{i}"} for i in range(12)]
        meta[7]["name"] = "Swat"
        meta[9]["name"] = "Diamir"
        dr.report = lambda key: (200, self.d if self.d is not None else doc(key))
        dr.road_points = lambda: (self.p if self.p is not None else points())
        dr.raster = lambda: {"meta": meta}
        bs._CACHE.clear()
        return self

    def __exit__(self, *a):
        dr.report, dr.road_points, dr.raster = self._r, self._pts, self._ras
        bs._CACHE.clear()


def _stats_for(hazard, p=None):
    with Fake(d=doc(bs.LANES[hazard]["key"] or "ecmwf_snowfall"), p=p):
        st, out = bs.build("Swat", 0, hazard)
    assert st == "ok", (hazard, st, out.get("error"))
    return out


# ============================================================ the lane's own ground

class EachLaneCountsItsOwnGroundTests(SimpleTestCase):
    """The landslide lane counting release ground understated its ground nineteenfold."""

    def test_the_landslide_lane_counts_ground_that_slides(self):
        sv = _stats_for("landslide")["stats"]
        # 4 points of district 7 at ls_class >= 2, 0.5 km each
        self.assertEqual(sv["km_ground"], 2.0)
        self.assertIn("slides", sv["ground_label"])

    def test_the_snow_slide_lane_counts_release_ground(self):
        sv = _stats_for("avalanche")["stats"]
        self.assertEqual(sv["km_ground"], 1.0)        # 2 points at av_class >= 2
        self.assertIn("release", sv["ground_label"])

    def test_the_two_lanes_do_not_report_the_same_ground(self):
        """The whole bug in one assertion: they are different ground."""
        self.assertNotEqual(_stats_for("landslide")["stats"]["km_ground"],
                            _stats_for("avalanche")["stats"]["km_ground"])

    def test_the_landslide_lane_does_not_read_the_avalanche_column(self):
        """Blank av_class entirely: the landslide figure must not move."""
        flat = points(av=[0] * N)
        self.assertEqual(_stats_for("landslide", p=flat)["stats"]["km_ground"], 2.0)

    def test_the_avalanche_lane_does_not_read_the_landslide_column(self):
        flat = points(ls=[0] * N)
        self.assertEqual(_stats_for("avalanche", p=flat)["stats"]["km_ground"], 1.0)

    def test_a_lane_with_no_ground_reports_none_not_zero(self):
        """None and 0.0 are different sentences; only one of them is a measurement."""
        for hz in ("snow", "rain", "cold"):
            sv = _stats_for(hz)["stats"]
            self.assertIsNone(sv["km_ground"], hz)
            self.assertIsNone(sv["ground_label"], hz)

    def test_only_the_lanes_that_draw_a_zone_claim_ground(self):
        for hz, lane in bs.LANES.items():
            self.assertIn("ground", lane, hz)
            if lane["ground"]:
                self.assertTrue(lane["zone"], f"{hz} claims ground but draws no zone")

    def test_every_declared_ground_has_a_column_and_a_label(self):
        for hz, lane in bs.LANES.items():
            g = lane["ground"]
            if g:
                self.assertIn(g, bs.GROUND_FIELD, hz)
                self.assertIn(g, bs.GROUND_LABEL, hz)

    def test_the_local_network_is_rated_on_the_same_ground(self):
        """A provincial road and a national highway must not use two different grounds."""
        src = (Path(settings.BASE_DIR) / "ncop_internal" / "board_susceptibility.py").read_text(encoding="utf-8")
        body = src[src.index("def _local_from_report("):]
        body = body[:body.index("\ndef _band(")]
        self.assertIn('ground=lane.get("ground")', body)


class TheGroundDoesNotMoveWithTheWeatherTests(SimpleTestCase):
    def test_a_quiet_day_still_reports_ground(self):
        """The symptom the user saw: 0 km for the day, and the map shaded anyway."""
        sv = _stats_for("landslide")["stats"]
        self.assertEqual(sv["km_affected"], 0.0)
        self.assertGreater(sv["km_ground"], 0.0)

    def test_ground_is_unchanged_when_the_forecast_rises(self):
        wet = doc("ecmwf_total_precip", lv=[3] * N)
        with Fake(d=wet):
            st, out = bs.build("Swat", 0, "landslide")
        self.assertEqual(st, "ok")
        self.assertGreater(out["stats"]["km_affected"], 0.0)
        self.assertEqual(out["stats"]["km_ground"], 2.0)   # same ground, wet day


class TheMethodNamesWhichFigureIsWhichTests(SimpleTestCase):
    def test_ground_lanes_explain_the_two_figures(self):
        for hz in ("landslide", "avalanche"):
            self.assertIn("two_figures", bs._method(hz), hz)

    def test_lanes_without_ground_do_not(self):
        for hz in ("snow", "rain", "cold", "fog", "flood"):
            self.assertNotIn("two_figures", bs._method(hz), hz)

    def test_it_says_the_two_are_never_added(self):
        self.assertIn("never added together", bs.TWO_FIGURES)

    def test_it_says_the_zero_is_about_the_weather(self):
        self.assertIn("about the weather", bs.TWO_FIGURES)


# ============================================================ the card

class TheCardShowsBothFiguresTests(SimpleTestCase):
    def test_both_networks_print_the_ground_row(self):
        self.assertEqual(JS.count("${this.#groundRow(sv)}"), 2,
                         "national and local blocks must each show it")

    def test_both_networks_explain_a_zero(self):
        self.assertEqual(JS.count("${this.#zeroSusNote(doc, sv)}"), 2)

    def test_the_ground_row_is_hidden_when_the_lane_has_no_ground(self):
        body = JS[JS.index("#groundRow(sv) {"):]
        body = body[:body.index("#zeroSusNote(")]
        self.assertIn("km == null", body, "null means the lane does not rate ground")

    def test_the_zero_note_only_fires_on_the_confusing_case(self):
        body = JS[JS.index("#zeroSusNote(doc, sv) {"):]
        body = body[:body.index("\n  /**", 10)]
        self.assertIn("Number(sv.km_affected || 0) > 0) return \"\"", body)
        self.assertIn("km == null || !(km > 0)", body)

    def test_the_day_row_says_it_is_the_day(self):
        """'Potentially susceptible' read as a property of the road; it is a property of the day."""
        self.assertNotIn("<span>Potentially susceptible</span>", JS)
        self.assertEqual(JS.count("<span>Susceptible this day</span>"), 2)

    def test_the_ground_row_says_it_is_not_the_day(self):
        body = JS[JS.index("#groundRow(sv) {"):]
        body = body[:body.index("#zeroSusNote(")]
        self.assertIn("whatever the weather", body)

    def test_the_method_panel_renders_the_two_figures_section(self):
        self.assertIn('"two_figures"', JS)
        self.assertIn("Ground versus day", JS)


# ============================================================ the road file past its clock

def _write_network(root):
    """A real on-disk road file, the way _build_road_points leaves one."""
    p = points()
    np.savez_compressed(os.path.join(root, dr.ROAD_FILE),
                        **{k: v for k, v in p.items() if isinstance(v, np.ndarray)})
    with open(os.path.join(root, dr.ROAD_META), "w", encoding="utf-8") as f:
        json.dump({"roads": p["roads"], "places": p["places"]}, f)
    return os.path.join(root, dr.ROAD_FILE)


class AnExistingRoadFileIsAlwaysServedTests(SimpleTestCase):
    """The rule exposure() already follows. The road network was the exception."""

    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.path = _write_network(self.root)
        self._saved = dict(dr._RP)
        dr._RP.update({"data": None, "failed_at": 0.0, "building": False,
                       "mtime": None, "stale": False})
        meta = [{"name": f"D{i}"} for i in range(12)]
        self._ras = dr.raster
        dr.raster = lambda: {"meta": meta, "d": np.arange(12, dtype=np.int32)}
        self._root = dr._root
        dr._root = lambda: self.root

    def tearDown(self):
        dr._root, dr.raster = self._root, self._ras
        dr._RP.clear()
        dr._RP.update(self._saved)
        shutil.rmtree(self.root, ignore_errors=True)

    def _age(self, days):
        old = time.time() - days * 86400
        os.utime(self.path, (old, old))
        os.utime(os.path.join(self.root, dr.ROAD_META), (old, old))

    def test_a_fresh_file_is_served_and_is_not_stale(self):
        self._age(1)
        self.assertIsNotNone(dr.road_points())
        self.assertFalse(dr._RP["stale"])

    def test_a_file_past_the_clock_is_still_served(self):
        """2 December plus thirty days is 1 January, which is the day this bit."""
        self._age(31)
        got = dr.road_points()
        self.assertIsNotNone(got, "a usable file on disk must never produce an empty board")
        self.assertEqual(len(got["km"]), N)

    def test_it_is_marked_stale_rather_than_hidden(self):
        self._age(31)
        dr.road_points()
        self.assertTrue(dr._RP["stale"])
        info = dr.road_info()
        self.assertTrue(info["stale"])
        self.assertGreaterEqual(info["age_days"], 30)
        self.assertEqual(info["points"], N)

    def test_a_rebuild_in_flight_still_serves_the_old_copy(self):
        self._age(31)
        dr.road_points()
        dr._RP["building"] = True
        self.assertIsNotNone(dr.road_points(), "a pending rebuild must not blank the board")

    def test_a_failed_rebuild_still_serves_the_old_copy(self):
        self._age(31)
        dr.road_points()
        dr._RP["failed_at"] = time.time()
        self.assertIsNotNone(dr.road_points())

    def test_a_stale_file_retries_hourly_not_every_five_minutes(self):
        """There is no point sitting on a 300 s timeout against a host that is down."""
        self.assertGreater(dr.STALE_RETRY_S, dr.FAIL_S)
        src = (Path(settings.BASE_DIR) / "ncop_internal" / "district_reports.py").read_text(encoding="utf-8")
        body = src[src.index("def road_points(block=False):"):]
        body = body[:body.index("\ndef road_info(")]
        self.assertIn('wait = STALE_RETRY_S if _RP["data"] is not None else FAIL_S', body)

    def test_no_file_at_all_still_returns_none(self):
        """The fallback serves what exists; it must not invent a network."""
        os.remove(self.path)
        dr._RP.update({"data": None, "mtime": None, "stale": False})
        dr._RP["failed_at"] = time.time()      # do not start a real build in a test
        self.assertIsNone(dr.road_points())

    def test_the_card_says_when_the_geometry_is_a_month_old(self):
        self.assertIn("#networkAgeNote(doc)", JS)
        body = JS[JS.index("#networkAgeNote(doc) {"):]
        body = body[:body.index("#groundRow(sv)")]
        self.assertIn('if (!a?.stale) return ""', body)
        self.assertIn("geometry", body)

    def test_the_age_is_only_published_when_it_is_stale(self):
        self._age(1)
        dr.road_points()
        self.assertIsNone(bs._road_age())
        dr._RP.update({"data": None, "mtime": None, "stale": False})
        self._age(31)
        dr.road_points()
        self.assertTrue((bs._road_age() or {}).get("stale"))
