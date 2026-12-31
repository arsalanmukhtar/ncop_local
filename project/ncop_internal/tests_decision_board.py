"""Tests for the Decision Board (decision_board.py) - small synthetic inputs, no network."""
import ast
import inspect
import os
from pathlib import Path
from datetime import date
from unittest import mock

import numpy as np
from django.test import SimpleTestCase

from . import decision_board as db

TODAY = date(2026, 12, 2)


def _raster():
    """Two districts side by side on a 10 x 10 grid: district 0 is lon 70.0-70.45, district 1 is lon 70.5-70.95."""
    lon, lat = np.meshgrid(np.arange(10) * 0.1 + 70.0, np.arange(10) * 0.1 + 30.0)
    lon, lat = lon.ravel(), lat.ravel()
    d = (lon >= 70.45).astype(np.int32)
    return {"lon": lon, "lat": lat, "d": d, "counts": np.bincount(d, minlength=2), "n": 2}


def _box(x0, y0, x1, y1):
    return {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}


def _warn(level, model, run, day, box, element="Gale"):
    return {"type": "Feature", "geometry": _box(*box),
            "properties": {"level": level, "model": model, "data_time": run, "forecast_time": day,
                           "element_label": element, "warning_status": "1", "message": "test"}}


WEST = (69.95, 29.95, 70.42, 31.0)          # covers all of district 0, nothing of district 1
SLIVER = (70.85, 29.95, 70.92, 30.05)       # one pixel of district 1 (2% of it)


@mock.patch.object(db, "_today", lambda: TODAY)
@mock.patch.object(db.dr, "raster", _raster)
class PmdReduceTests(SimpleTestCase):
    def test_only_latest_run_of_each_model_counts(self):
        fc = {"features": [
            _warn("red", "GRAPES", "2026-12-01T00:00:00", "2026-12-03T00:00:00", WEST),      # superseded run
            _warn("yellow", "GRAPES", "2026-12-02T00:00:00", "2026-12-03T00:00:00", WEST),   # latest run
        ]}
        out, used = db._pmd_reduce(fc)
        self.assertEqual(used, 1)
        self.assertEqual([it[0] for it in out[0]], [2])
        self.assertEqual(out[0][0][5], "GRAPES")

    def test_each_model_keeps_its_own_latest_run(self):
        fc = {"features": [
            _warn("orange", "WRFPRS", "2026-12-01T00:00:00", "2026-12-03T00:00:00", WEST),
            _warn("yellow", "GRAPES", "2026-12-02T00:00:00", "2026-12-03T00:00:00", WEST),
        ]}
        out, used = db._pmd_reduce(fc)
        self.assertEqual(used, 2)
        # same element and day from two models: one entry, the higher level
        self.assertEqual([(it[0], it[5]) for it in out[0]], [(3, "WRFPRS")])

    def test_past_days_dropped(self):
        fc = {"features": [_warn("red", "GDFS", "2026-12-02T00:00:00", "2026-12-01T00:00:00", WEST)]}
        out, used = db._pmd_reduce(fc)
        self.assertEqual((out, used), ({}, 0))

    def test_small_overlap_below_area_share_ignored(self):
        fc = {"features": [_warn("red", "GDFS", "2026-12-02T00:00:00", "2026-12-02T00:00:00", SLIVER)]}
        out, _ = db._pmd_reduce(fc)
        self.assertNotIn(1, out)

    def test_inactive_and_unknown_colours_ignored(self):
        a = _warn("red", "GDFS", "2026-12-02T00:00:00", "2026-12-02T00:00:00", WEST)
        a["properties"]["warning_status"] = "0"
        b = _warn("purple", "GDFS", "2026-12-02T00:00:00", "2026-12-02T00:00:00", WEST)
        out, used = db._pmd_reduce({"features": [a, b]})
        self.assertEqual((out, used), ({}, 0))


class BoardScheduleTests(SimpleTestCase):
    def _run(self, doc, age):
        state = {**db._STATE, "doc": doc, "at": db.time.time() - age, "building": False, "error": None}
        with mock.patch.dict(db._STATE, state), mock.patch.object(db.threading, "Thread") as T:
            code, _ = db.board()
        return code, T.called

    def test_fresh_board_not_rebuilt(self):
        self.assertEqual(self._run({"sources": [{"state": "ok"}]}, 120), (200, False))

    def test_board_with_preparing_source_rebuilt_after_a_minute(self):
        self.assertEqual(self._run({"sources": [{"state": "preparing"}]}, 90), (200, True))

    def test_first_request_is_202_and_starts_build(self):
        state = {**db._STATE, "doc": None, "at": 0, "building": False, "error": None}
        with mock.patch.dict(db._STATE, state), mock.patch.object(db.threading, "Thread") as T:
            code, _ = db.board()
        self.assertEqual(code, 202)
        self.assertTrue(T.called)


# ------------------------------------------------------------------ LHASA2 per district
from . import lhasa2_districts as l2


class Lhasa2SummaryTests(SimpleTestCase):
    def _mosaic(self):
        """A 4 x 4 EPSG:3857 mosaic over lon 70-70.4: left half 90 %, right half 0 %, one no-data pixel."""
        x0 = np.radians(70.0) * 6378137.0
        y0 = np.log(np.tan(np.pi / 4 + np.radians(30.4) / 2)) * 6378137.0
        px = (np.radians(70.4) * 6378137.0 - x0) / 4
        cl = np.zeros((4, 4), np.uint8)
        cl[:, :2] = 90
        cl[0, 3] = 255
        return cl, (x0, px, 0, y0, 0, -px)

    def test_shares_per_district(self):
        cl, gt = self._mosaic()
        lon = np.array([70.05, 70.15, 70.25, 70.35])
        lat = np.full(4, 30.2)
        per = l2.summarise(cl, gt, lon, lat, np.array([0, 0, 1, 1]), 2)
        self.assertEqual(per[0]["elevated"], 1.0)
        self.assertEqual(per[0]["high"], 1.0)
        self.assertEqual(per[1]["max"], 0)
        self.assertEqual(l2.level_of(per[0], 0.1), 2)
        self.assertEqual(l2.level_of(per[1], 0.1), 0)

    def test_old_nowcast_is_not_fetched(self):
        with mock.patch.object(l2, "_latest_time", return_value="20261114"), \
             mock.patch.object(l2, "age_days", return_value=19), \
             mock.patch.object(l2.threading, "Thread") as T:
            state, doc = l2.districts()
        self.assertEqual(state, "stale")
        self.assertFalse(T.called)                    # no tile download for a nowcast too old to use


class Lhasa2BoardTests(SimpleTestCase):
    def _run(self, per, date_age=0):
        entries = [(0, {"h": "landslide", "lvl": 2, "day": 0, "conf": 0.7}), (1, {"h": "landslide", "lvl": 2, "day": 0, "conf": 0.7})]
        status = []
        with mock.patch.object(l2, "districts", return_value=("ok", {"date": "20261203", "districts": per})), \
             mock.patch.object(l2, "age_days", return_value=date_age):
            db._lhasa2(entries, status)
        return entries, status

    def test_agreement_raises_and_silence_lowers_confidence(self):
        entries, status = self._run({"0": {"elevated": 0.3, "high": 0.0, "max": 60, "n": 10},
                                     "1": {"elevated": 0.0, "high": 0.0, "max": 5, "n": 10}})
        self.assertEqual(entries[0][1]["conf"], 0.85)
        self.assertIn("agrees", entries[0][1]["note"])
        self.assertLess(entries[1][1]["conf"], 0.7)                     # 0.7 x 0.85, rounded
        own = [e for i, e in entries if e.get("src", "").startswith("NASA LHASA2")]
        self.assertEqual([(e["lvl"], e["conf"]) for e in own], [(1, 0.6)])       # Watch at most here, low confidence
        self.assertEqual(status[0]["state"], "ok")

    def test_old_nowcast_not_used(self):
        entries, status = self._run({"0": {"elevated": 0.9, "high": 0.9, "max": 90, "n": 10}}, date_age=19)
        self.assertEqual([e["conf"] for _, e in entries], [0.7, 0.7])
        self.assertEqual(len(entries), 2)
        self.assertEqual(status[0]["state"], "stale")
        self.assertIn("not used", status[0]["detail"])


# ------------------------------------------------------------------ air pollution
@mock.patch.object(db, "_today", lambda: TODAY)
class AirTests(SimpleTestCase):
    SNAP = {"generated_at": "2026-12-02T10:00:00Z",
            "observed": {"dates": ["2026-12-01", "2026-12-02"], "cities": [
                {"city": "Lahore", "lon": 74.3, "lat": 31.5, "confidence": "high", "n_stations": 9,
                 "series": [None, {"aqi": 260, "pm25": 210.0}]}]},
            "forecast": {"today": "2026-12-02", "cities": [
                {"city": "Lahore", "lon": 74.3, "lat": 31.5, "days": [{"lead": 1, "category": "hazardous", "pm25": 330.0, "lo": 300, "hi": 500}]}]}}
    HAW = {"frames": [{"date": "2026-12-02"}], "records": [{"level": [5, 3], "mean": [400.0, 80.0]}]}

    def _run(self, snap=SNAP, age=600):
        entries, status = [], []
        with mock.patch.object(db, "_aq_snapshot", return_value=(snap, age)), \
             mock.patch.object(db, "_district_of_point", return_value=0), \
             mock.patch.object(db, "_aq_refresh") as refresh:          # never start a real Air Quality Watch refresh
            db._air(entries, status, self.HAW)
        self.refreshed = refresh.called
        return entries, status

    def test_watch_city_replaces_beta_grid(self):
        entries, status = self._run()
        d0 = [e for i, e in entries if i == 0]
        self.assertEqual({(e["day"], e["lvl"]) for e in d0}, {(0, 3), (1, 4)})
        self.assertTrue(all("National Air Quality Watch" in e["src"] for e in d0))
        d1 = [e for i, e in entries if i == 1]                   # no Watch city: beta grid, low confidence
        self.assertEqual([(e["lvl"], e["conf"], e.get("beta")) for e in d1], [(2, 0.5, True)])
        self.assertEqual(status[0]["state"], "ok")
        self.assertFalse(self.refreshed)

    def test_old_snapshot_is_stale_with_lower_confidence(self):
        entries, status = self._run(age=10 * 3600)
        self.assertEqual(status[0]["state"], "stale")
        self.assertTrue(self.refreshed)
        today = [e for i, e in entries if i == 0 and e["day"] == 0][0]
        self.assertAlmostEqual(today["conf"], 0.95 * 0.7, places=2)


class EtagTests(SimpleTestCase):
    def test_unchanged_board_answers_304(self):
        from django.test import RequestFactory
        body = {"generated_at": "2026-12-03T05:00:00+00:00", "districts": []}
        with mock.patch.object(db, "board", return_value=(200, body)):
            r1 = db.DecisionBoardView.as_view()(RequestFactory().get("/api/decision-board/"))
            r2 = db.DecisionBoardView.as_view()(RequestFactory().get("/api/decision-board/", HTTP_IF_NONE_MATCH=r1["ETag"]))
        self.assertEqual(r1.status_code, 200)
        self.assertEqual(r2.status_code, 304)
        self.assertEqual(r2.content, b"")


# ------------------------------------------------------------------ other models, drought, stations
from . import drought_districts as ddr
from . import model_consensus as mc


@mock.patch.object(db, "_today", lambda: TODAY)
class ModelsTests(SimpleTestCase):
    """District 0: ECMWF Warning (3). District 1: ECMWF quiet (0)."""
    def _run(self, levels, ecmwf=(3, 0)):
        day = TODAY.isoformat()
        tp = {"frames": [{"date": day}], "records": [{"level": list(ecmwf)}]}
        docs = {k: {"run": "r", "dates": {day: {"level": lv, "mean": [0, 0]}}} for k, lv in levels.items()}
        entries = [(0, {"h": "rain", "lvl": 3, "day": 0, "src": "ECMWF IFS", "conf": 0.8, "v": "x"})]
        status = []
        with mock.patch.object(db.dr, "report", return_value=(200, tp)), \
             mock.patch.object(db.dr, "raster", lambda: {"n": 2}), \
             mock.patch.object(mc, "gefs", return_value=("ok", docs["gefs"])), \
             mock.patch.object(mc, "get", side_effect=lambda k: ("ok", docs[k])):
            db._models(entries, status)
        return entries, status

    def test_agreement_raises_disagreement_lowers(self):
        up, _ = self._run({"gefs": [2, 0], "gdps": [3, 0], "wrf": [4, 0]})
        down, _ = self._run({"gefs": [0, 0], "gdps": [0, 0], "wrf": [3, 0]})
        self.assertGreater(up[0][1]["conf"], 0.8)
        self.assertLess(down[0][1]["conf"], 0.8)
        self.assertIn("(does not)", down[0][1]["note"])

    def test_two_models_needed_when_ecmwf_quiet(self):
        one, _ = self._run({"gefs": [0, 0], "gdps": [3, 3], "wrf": [3, 0]})
        two, _ = self._run({"gefs": [0, 2], "gdps": [3, 3], "wrf": [3, 0]})
        self.assertEqual([e for i, e in one if i == 1], [])
        added = [e for i, e in two if i == 1]
        self.assertEqual([(e["lvl"], e["conf"]) for e in added], [(2, 0.55)])    # the lower of the two highest, low confidence

    def test_no_model_entry_without_ecmwf(self):
        day = TODAY.isoformat()
        entries, status = [], []
        docs = {"run": "r", "dates": {day: {"level": [3, 3], "mean": [0, 0]}}}
        with mock.patch.object(db.dr, "report", return_value=(202, {})), mock.patch.object(db.dr, "raster", lambda: {"n": 2}), \
             mock.patch.object(mc, "gefs", return_value=("ok", docs)), mock.patch.object(mc, "get", return_value=("ok", docs)):
            db._models(entries, status)
        self.assertEqual(entries, [])


class DroughtLevelTests(SimpleTestCase):
    def test_convergence_of_evidence(self):
        self.assertEqual(ddr.level_of(60, None), 1)        # rain deficit alone
        self.assertEqual(ddr.level_of(60, 0.3), 2)         # plus vegetation stress
        self.assertEqual(ddr.level_of(30, 0.15), 3)        # both severe
        self.assertEqual(ddr.level_of(110, 0.05), 0)       # vegetation stress without a rain deficit is not drought
        self.assertEqual(ddr.level_of(None, 0.05), 0)


class StationTests(SimpleTestCase):
    def _feed(self, minutes_ago, warn="red"):
        t = (db.datetime.now(db.PKT).replace(tzinfo=None) - db.timedelta(minutes=minutes_ago)).strftime("%Y-%m-%d %H:%M:%S")
        return {"features": [{"geometry": {"coordinates": [70.0, 30.0]},
                              "properties": {"name": "X", "date_time": t, "warn_vis": warn, "rain_24h": 60.0}}]}

    def _run(self, minutes_ago):
        entries, status = [], []
        from . import pmd_live
        with mock.patch.object(pmd_live, "stations", return_value=self._feed(minutes_ago)),                 mock.patch.object(db, "_district_of_point", return_value=0):
            db._stations(entries, status)
        return entries, status

    def test_fresh_station_counts(self):
        entries, status = self._run(30)
        self.assertEqual(sorted((e["h"], e["lvl"]) for _, e in entries), [("pmd", 4), ("rain", 3)])
        # The weather stations are the only source this lane reports. The glacier-lake
        # gauges are their own lane now (`db._glof`), covered in tests_pmd_params.
        self.assertEqual([r["id"] for r in status], ["stations"])
        self.assertEqual(status[0]["state"], "ok")

    def test_old_station_ignored(self):
        entries, status = self._run(6 * 60)
        self.assertEqual(entries, [])
        self.assertEqual(status[0]["state"], "check")


class SynopDecodeTests(SimpleTestCase):
    def test_real_pakistani_report(self):
        from datetime import datetime, timezone
        from . import pmd_live
        when = datetime(2026, 12, 3, 3, tzinfo=timezone.utc)
        d = pmd_live.decode_synop("AAXX 03034 41506 22640 80000 10100 20062 38583 48580 8452/ 333 20023 60007 70000 84640 85460==", when)
        self.assertEqual((d["temperature"], d["dew_point"], d["pressure"], d["msl_pressure"]), (10.0, 6.2, 858.3, None))   # 48580 = 850 hPa height, not MSL
        self.assertEqual((d["visibility"], d["wind_speed"], d["min_temperature"], d["rain_24h"]), (4.0, 0.0, 2.3, 0.0))
        self.assertEqual(d["humidity"], 77)

    def test_rain_groups_and_knots(self):
        from datetime import datetime, timezone
        from . import pmd_live
        when = datetime(2026, 12, 3, 3, tzinfo=timezone.utc)
        d = pmd_live.decode_synop("AAXX 03034 41571 02960 82710 11021 20150 30050 40105 60124 76162 333 10255 70456=", when)
        self.assertEqual(d["temperature"], -2.1)
        self.assertEqual((d["wind_direction"], d["wind_speed"]), (270, 5.1))      # 10 kt
        self.assertEqual(d["rain"], [(24, 12.0)])
        self.assertEqual((d["rain_24h"], d["max_temperature"], d["weather"]), (45.6, 25.5, "Rain"))
        self.assertIsNone(pmd_live.decode_synop("AAXX 03034 41571 NIL=", when))

    def test_city_forecast_windows_start_at_08_and_20_pkt(self):
        from datetime import datetime, timezone
        from . import pmd_live
        run = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)
        w = pmd_live._windows(run, datetime(2026, 12, 3, 7, tzinfo=timezone.utc))
        self.assertEqual([(t.hour, a, b) for t, a, b in w[:2]], [(3, 15, 27), (15, 27, 39)])
        self.assertTrue(all(b <= 144 for _, _, b in w))


class OsmRoadTests(SimpleTestCase):
    def test_unpaved_classification(self):
        from . import osm_roads as osm
        self.assertTrue(osm._is_unpaved("unpaved", "residential"))
        self.assertTrue(osm._is_unpaved("gravel", "tertiary"))
        self.assertTrue(osm._is_unpaved("", "track"))              # a track with no surface tag
        self.assertFalse(osm._is_unpaved("", "residential"))       # unknown surface is not assumed unpaved
        self.assertFalse(osm._is_unpaved("asphalt", "track"))      # an explicit tag always wins

    def test_segment_length_and_densification(self):
        from . import osm_roads as osm
        lon, lat, km = osm._segments([(70.0, 30.0), (70.0, 30.09)])   # ~10 km due north
        self.assertAlmostEqual(float(km.sum()), 9.95, places=1)
        self.assertEqual(len(km), 40)                              # 10 km at a 0.25 km step
        self.assertAlmostEqual(float(lat[0]), 30.001125, places=5)  # first sample at the step's midpoint
        self.assertIsNone(osm._segments([(70.0, 30.0)]))

    def test_tag_parsing(self):
        from . import osm_roads as osm
        tags = dict(osm._TAG.findall('"surface"=>"unpaved","bridge"=>"yes","lanes"=>"2"'))
        self.assertEqual(tags, {"surface": "unpaved", "bridge": "yes"})


class InfraTests(SimpleTestCase):
    def test_only_non_zero_classes_are_sent(self):
        rec = {"exposed": {"roads_km": {"3": 12.4}, "roads_unpaved_km": {"3": 0.0},
                           "schools": {"3": 7.2}, "population": {"3": 5000}}}
        self.assertEqual(db._infra(rec, 3), {"roads_km": 12, "schools": 7})
        self.assertIsNone(db._infra({"exposed": {}}, 3))
        self.assertIsNone(db._infra({}, 3))


class SummariseTests(SimpleTestCase):
    def test_level_needs_ten_percent_of_district(self):
        arr = np.zeros((10, 10), np.float32)
        arr[0, 0] = 120                                    # one pixel of 100 in district 0
        arr[:, 5:] = 30                                    # half of district 1
        gt = (70.0, 0.1, 0, 31.0, 0, -0.1)
        lon, lat = np.meshgrid(np.arange(10) * 0.1 + 70.05, 31.0 - (np.arange(10) * 0.1 + 0.05))
        lon, lat = lon.ravel(), lat.ravel()
        d = (lon > 70.5).astype(np.int64)
        level, mean = mc.summarise(arr, lon, lat, d, 2, mc._sampler_lonlat(arr, gt))
        self.assertEqual(level.tolist(), [0, 2])           # 120 mm on 2% of district 0 does not count; 30 mm on 100% of district 1 -> 25-50 band


# ------------------------------------------------------------------ MHVRA scoring
from . import mhvra as mh


class MhvraScoringTests(SimpleTestCase):
    def test_inform_hazard_aggregation_between_mean_and_max(self):
        h = mh.combine_hazards([[8.0], [2.0]])[0]
        self.assertGreater(h, 5.0)                          # above the plain mean ...
        self.assertLess(h, 8.0)                             # ... below the worst single hazard
        self.assertAlmostEqual(mh.combine_hazards([[0.0], [0.0]])[0], 0.0)

    def test_risk_is_geometric_mean_with_floor_and_quintile_classes(self):
        self.assertAlmostEqual(float(mh.risk_of(8, 1, 8)), 4.0)
        self.assertGreater(float(mh.risk_of(8, 0, 8)), 0)                 # one zero dimension does not erase the risk
        doc = mh.classify({"districts": {str(i): {"he": i, "v": i, "lcc": i} for i in range(1, 11)}})
        self.assertEqual([doc["districts"][str(i)]["class"] for i in (1, 3, 5, 7, 10)], ["Very low", "Low", "Medium", "High", "Very high"])

    def test_scales_are_clipped(self):
        self.assertEqual(mh.scale([-5, 50, 500], 0, 100).tolist(), [0, 5, 10])
        self.assertAlmostEqual(float(mh.scale(1e3, 1e3, 2e6, log=True)), 0.0)

    def test_not_built_is_reported_not_built(self):
        with mock.patch.object(mh.os.path, "getmtime", side_effect=OSError):
            state, doc = mh.districts()
        self.assertEqual(state, "unavailable")
        self.assertIn("build_mhvra", doc["error"])


class HazardSourceDependencies(SimpleTestCase):
    """`HAZARD_SOURCES` drives which chips the board lets an operator pick.

    It is hand-derived from what actually appends an entry, so the risk is
    silent drift: a hazard added without a mapping, or a source id renamed.
    These tests make both loud.
    """

    def _emitted_source_ids(self):
        """Every id the board can put in `sources`, read out of the module.

        The PMD sidebar feeds live in board_pmd_layers.py and build their rows through a
        helper, so their ids are declared there as SOURCE_IDS rather than being visible to
        this scan; tests_board_pmd_layers keeps that declaration honest.
        """
        from . import (board_coastal as bc, board_dust as bdu, board_pmd_layers as bpl,
                       board_quake as bq)
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "decision_board.py"), encoding="utf-8").read()
        tree = ast.parse(src)
        ids = set()
        for node in ast.walk(tree):
            # status.append({"id": "...", ...})
            if not isinstance(node, ast.Dict):
                continue
            for k, v in zip(node.keys, node.values):
                if isinstance(k, ast.Constant) and k.value == "id" and isinstance(v, ast.Constant):
                    ids.add(v.value)
        # The ECMWF loop uses the report key as the id, so those come from the
        # literal tuple it iterates rather than from a dict.
        # Matched on CONTENT, not on how many keys the tuple happens to hold: pinning the
        # length meant that adding ecmwf_min_temp made every ECMWF id look unemitted.
        for node in ast.walk(tree):
            if isinstance(node, ast.Tuple):
                vals = [e.value for e in node.elts if isinstance(e, ast.Constant)]
                if "ecmwf_total_precip" in vals and "hawanama_pm25_forecast" in vals:
                    ids.update(vals)
        return (ids | set(bpl.SOURCE_IDS) | set(bc.SOURCE_IDS) | set(bq.SOURCE_IDS)
                | set(bdu.SOURCE_IDS))

    def test_every_hazard_declares_where_it_comes_from(self):
        missing = sorted(set(db.HAZARDS) - set(db.HAZARD_SOURCES))
        self.assertFalse(missing, f"hazards with no declared sources: {missing}")

    def test_no_mapping_for_a_hazard_that_does_not_exist(self):
        extra = sorted(set(db.HAZARD_SOURCES) - set(db.HAZARDS))
        self.assertFalse(extra, f"HAZARD_SOURCES names unknown hazards: {extra}")

    def test_every_declared_source_is_one_the_board_actually_reports(self):
        emitted = self._emitted_source_ids()
        declared = {i for groups in db.HAZARD_SOURCES.values() for g in groups for i in g}
        unknown = sorted(declared - emitted)
        self.assertFalse(unknown, f"HAZARD_SOURCES names source ids the board never emits: {unknown}")

    def test_the_shape_is_alternatives_of_requirements(self):
        for h, groups in db.HAZARD_SOURCES.items():
            self.assertIsInstance(groups, list, h)
            self.assertTrue(groups, f"{h} has an empty alternatives list, which would disable it forever")
            for g in groups:
                self.assertIsInstance(g, list, h)
                self.assertTrue(g, f"{h} has an empty requirement group, which would always be satisfied")

    def test_thunderstorms_needs_both_fuel_and_rain(self):
        # _storm() returns early unless it has BOTH docs: the rule is CAPE with
        # at least 10 mm of rain the same day. A single-source group here would
        # enable the chip while it can produce nothing.
        ec = next(g for g in db.HAZARD_SOURCES["storm"] if "ecmwf_cape" in g)
        self.assertIn("ecmwf_total_precip", ec)

    def test_rain_cannot_fall_back_to_the_other_models_alone(self):
        # _models()'s "ECMWF quiet, two others agree" path is gated on
        # `L = ec.get(day)` - the ECMWF rain report - so GEFS/GDPS/WRF cannot
        # stand in for it.
        flat = {i for g in db.HAZARD_SOURCES["rain"] for i in g}
        self.assertNotIn("model_gefs", flat)
        self.assertNotIn("model_gdps", flat)
        self.assertNotIn("model_wrf", flat)
        self.assertIn("ecmwf_total_precip", flat)

    def test_rain_cannot_fall_back_to_the_observed_feeds_either(self):
        """The three observed rain feeds held the chip open over an empty lane.

        PMD station rain, PMD's monsoon warnings and the NWFC station rain each append
        day 0 only, over whichever districts happen to hold a reporting station, and each
        reports "answered, added nothing" as `check` - which is NOT one of
        NOT_READY_STATES. So with the ECMWF rain report still being prepared the rain chip
        stayed lit and empty: an operator reads that as "checked, no rain", when the truth
        is that the forecast had not arrived. Rain needs the ECMWF rain report.
        """
        flat = {i for g in db.HAZARD_SOURCES["rain"] for i in g}
        for observed in ("stations", "pmd_monsoon", "nwfc_obs"):
            self.assertNotIn(observed, flat,
                             f"{observed} is day 0 and station-sparse; it supports the rain lane "
                             f"but cannot carry it, so it must not keep the chip pickable")
        self.assertEqual(db.HAZARD_SOURCES["rain"], [["ecmwf_total_precip"]])

    def test_a_feed_that_only_supports_an_ecmwf_entry_is_not_an_alternative(self):
        """_mb_snow and _mb_storm walk entries that already carry src == "ECMWF IFS" and
        append none of their own - deliberately, because Meteoblue's snow band rests on a
        density assumption and its measured detection was 0.0%. Listing "meteoblue" as an
        alternative for snow or storm therefore promised a lane it can never fill.
        _mb_air is the opposite shape: it appends for districts and days NCOP has no air
        entry of its own, so air keeps it.
        """
        for h in ("snow", "storm"):
            flat = {i for g in db.HAZARD_SOURCES[h] for i in g}
            self.assertNotIn("meteoblue", flat, f"{h} cannot be produced from Meteoblue alone")
        self.assertIn("meteoblue", {i for g in db.HAZARD_SOURCES["air"] for i in g})

    def test_snow_and_avalanche_need_the_ecmwf_snow_report(self):
        self.assertEqual(db.HAZARD_SOURCES["snow"], [["ecmwf_snowfall"]])
        self.assertEqual(db.HAZARD_SOURCES["avalanche"], [["ecmwf_snowfall"]])

    def _ready(self, states):
        """The browser's rule (decision-board.js #hzReady), in one line.

        Ready if ANY group has no source in a not-ready state. A hazard with no declared
        sources is ready, so a missing mapping cannot silently take a chip off the board.
        """
        bad = set(db.NOT_READY_STATES)
        out = {}
        for h, groups in db.HAZARD_SOURCES.items():
            out[h] = (not groups) or any(not any(states.get(i) in bad for i in g) for g in groups)
        return out

    def test_while_the_ecmwf_reports_are_being_prepared_their_chips_go_dark(self):
        """The reported bug, as data.

        With every ECMWF district report at "preparing" and every other feed answering
        normally, these lanes have nothing to say and must not look checked. Cold is in
        the list because BOTH of its sources are ECMWF temperature reports.
        """
        ecmwf = [i for groups in db.HAZARD_SOURCES.values() for g in groups for i in g
                 if i.startswith("ecmwf") or i == "heat_index_fc"]
        states = {i: "ok" for groups in db.HAZARD_SOURCES.values() for g in groups for i in g}
        states.update({i: "preparing" for i in ecmwf})
        # The observed rain feeds answer, and answer empty - the real state during a build.
        states.update({"stations": "check", "pmd_monsoon": "check", "nwfc_obs": "check"})
        ready = self._ready(states)
        for h in ("rain", "snow", "cold", "avalanche", "wind"):
            self.assertFalse(ready[h], f"{h} must go dark while its ECMWF report is being prepared")
        # And the lanes that owe ECMWF nothing stay pickable, which is the whole point
        # of doing this per hazard instead of greying the board out.
        for h in ("pmd", "food", "drought", "flood", "glof", "fire", "fog", "air", "quake", "dust"):
            self.assertTrue(ready[h], f"{h} does not come from ECMWF and must stay pickable")

    def test_once_the_reports_land_every_chip_comes_back(self):
        states = {i: "ok" for groups in db.HAZARD_SOURCES.values() for g in groups for i in g}
        self.assertTrue(all(self._ready(states).values()))

    def test_hazards_that_do_not_depend_on_ecmwf_say_so(self):
        # The point of the whole mapping: an ECMWF report being prepared must
        # not take these chips away.
        for h in ("pmd", "food", "drought", "flood", "glof", "fire", "fog"):
            flat = {i for g in db.HAZARD_SOURCES[h] for i in g}
            self.assertFalse([i for i in flat if i.startswith("ecmwf") or i == "heat_index_fc"],
                             f"{h} must not depend on an ECMWF report, but declares {sorted(flat)}")

    def test_stale_is_not_treated_as_unavailable(self):
        # Stale data exists and the board uses it, marking the entry instead;
        # disabling the chip would hide a hazard the board can still report.
        self.assertNotIn("stale", db.NOT_READY_STATES)
        self.assertIn("preparing", db.NOT_READY_STATES)
        self.assertIn("unavailable", db.NOT_READY_STATES)

    def test_the_browser_is_sent_the_mapping_and_the_states(self):
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "decision_board.py"), encoding="utf-8").read()
        self.assertIn('"hazard_sources": HAZARD_SOURCES', src)
        self.assertIn('"not_ready_states": list(NOT_READY_STATES)', src)

    def _board_js(self):
        return open(os.path.normpath(os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "..",
            "frontend", "src", "modules", "decision-board.js")), encoding="utf-8").read()

    def test_the_browser_actually_blocks_a_chip_that_is_not_ready(self):
        """The mapping only matters if the chip it describes is really unpickable.

        An already-ticked chip stays clickable on purpose - otherwise a hazard whose source
        went away mid-shift could never be taken off - but it is still marked.
        """
        js = self._board_js()
        self.assertIn('${r.ready || on ? "" : " disabled"}', js)
        self.assertIn('${r.ready ? "" : " waiting"}', js)
        self.assertIn('" <small>preparing</small>"', js)

    def test_a_blocked_chip_says_what_it_is_waiting_for(self):
        """"Not available" with no reason sends the room looking for a fault that is not
        there. #hzReady returns the source LABELS, and the tooltip prints them."""
        js = self._board_js()
        self.assertIn("Not available yet \u2014 waiting on ${r.waiting.join(\", \")}", js)
        self.assertIn('const bad = new Set(this.#doc.not_ready_states', js)


class GaugePositionSourceTests(SimpleTestCase):
    """Which feed the glacier-lake gap list places its gauges from.

    This is the bug that made the test: reading GCOP's 185-station glof-obs relay
    instead of the live Parameters API put Ghizer and Shigar on the "no gauge we know
    of" list while 18 and 15 live gauges stand in them - and while the board was
    showing a GLOF Warning in Ghizer, raised by one of them. The live list is the
    network `_glof` itself reads, so the two rows can no longer contradict each other.
    """

    LIVE = {"type": "FeatureCollection",
            "features": [{"type": "Feature",
                          "geometry": {"type": "Point", "coordinates": [74.0, 36.0]},
                          "properties": {"name": "live_gauge"}}]}
    RELAY = {"type": "FeatureCollection",
             "features": [{"type": "Feature",
                           "geometry": {"type": "Point", "coordinates": [75.0, 37.0]},
                           "properties": {"name": "relay_gauge"}}]}

    def _run(self, stations, relay=None):
        """_gauge_positions() with both feeds stubbed. `stations` may raise."""
        from . import pmd_params
        fn = (mock.Mock(side_effect=stations) if isinstance(stations, Exception)
              else mock.Mock(return_value=stations))
        with mock.patch.object(pmd_params, "stations", fn), \
             mock.patch.object(db, "_pl_fetch",
                               mock.Mock(return_value=self.RELAY if relay is None else relay)):
            return db._gauge_positions()

    def _names(self, fc):
        return [(f.get("properties") or {}).get("name")
                for f in (fc or {}).get("features") or []]

    def test_the_live_parameters_api_is_what_it_reads(self):
        self.assertEqual(self._names(self._run(self.LIVE)), ["live_gauge"])

    def test_the_relay_is_never_merged_in(self):
        """Measured 9 Dec 2026: merging it closes no district and inflates 248 to 414."""
        self.assertNotIn("relay_gauge", self._names(self._run(self.LIVE)),
                         "the relay's positions must not join the live ones")

    def test_it_returns_one_collection_not_a_list_on_the_normal_path(self):
        out = self._run(self.LIVE)
        self.assertIsInstance(out, dict)
        self.assertEqual(out.get("type"), "FeatureCollection")

    def test_the_relay_is_the_fallback_when_the_live_list_raises(self):
        """A slightly worse gap list beats losing the row."""
        self.assertEqual(self._names(self._run(RuntimeError("parameters api down"))),
                         ["relay_gauge"])

    def test_the_relay_is_the_fallback_when_the_live_list_is_empty(self):
        """An empty live list means 'not known', not 'no gauges anywhere'."""
        empty = {"type": "FeatureCollection", "features": []}
        self.assertEqual(self._names(self._run(empty)), ["relay_gauge"])

    def test_when_both_feeds_fail_the_board_loses_one_row_and_not_the_build(self):
        """It may raise; `_glof_and_lakes` is what must turn that into an 'unavailable' row."""
        from . import pmd_params
        with mock.patch.object(pmd_params, "stations", mock.Mock(side_effect=RuntimeError("down"))),              mock.patch.object(db, "_pl_fetch", mock.Mock(side_effect=RuntimeError("relay down"))),              mock.patch.object(db, "_glof", mock.Mock()):
            entries, status = [], []
            db._glof_and_lakes(entries, status)      # must not raise out of the part
        row = [r for r in status if r["id"] == "glacier_lakes"]
        self.assertEqual(len(row), 1, "a failed gap check must still report itself")
        self.assertEqual(row[0]["state"], "unavailable")


def _heat_doc(peak, wb_peak, day, levels=(3, 3)):
    """A heat report shaped exactly as build_ecmwf returns one, with the wet bulb attached."""
    from . import district_reports as dr
    return {"run": "2026-12-02T00:00:00Z", "frames": [{"date": day.isoformat(), "time": None}],
            "records": [{"mean": list(peak), "max": list(peak), "level": list(levels)}],
            "spec": dict(dr.HEAT),
            "wetbulb": [{"mean": list(wb_peak), "max": list(wb_peak)}]}


@mock.patch.object(db, "_today", lambda: TODAY)
@mock.patch.object(db.dr, "raster", _raster)
class WetBulbReachesTheHeatEntryTests(SimpleTestCase):
    """End-to-end plumbing, not a source check: report -> _ecmwf -> the entry a card draws.

    Earth Engine was rate-limiting on 31 Dec 2026, so the live build could not be run to the
    end; this stands in for it by feeding _ecmwf a report of exactly the shape build_ecmwf
    returns.
    """

    def _entries(self, peak, wb_peak, levels=(3, 3)):
        doc = _heat_doc(peak, wb_peak, TODAY, levels)

        def fake_report(key):
            return (200, doc) if key == "heat_index_fc" else (503, "not in this test")

        entries, status = [], []
        with mock.patch.object(db.dr, "report", fake_report):
            db._ecmwf(entries, status)
        return [e for _, e in entries if e["h"] == "heat"]

    def test_a_hot_humid_district_carries_its_wet_bulb(self):
        heat = self._entries([45.0, 45.0], [32.4, 26.1])
        self.assertEqual(len(heat), 2)
        self.assertEqual(heat[0]["wb"], 32.4)
        self.assertEqual(heat[1]["wb"], 26.1)

    def test_below_the_floor_it_is_left_off_entirely(self):
        """Not reported as null - absent. In winter there are no heat entries at all, and on a
        marginal heat day the number would be noise beside the heat index."""
        heat = self._entries([33.0, 33.0], [24.9, 25.0])
        self.assertNotIn("wb", heat[0])        # 24.9 is below the 25.0 floor
        self.assertEqual(heat[1]["wb"], 25.0)  # exactly at it, so it is reported

    def test_a_missing_wet_bulb_does_not_break_the_heat_entry(self):
        heat = self._entries([45.0, 45.0], [None, 31.0])
        self.assertEqual(len(heat), 2)
        self.assertNotIn("wb", heat[0])
        self.assertEqual(heat[1]["wb"], 31.0)

    def test_a_report_with_no_wet_bulb_at_all_still_works(self):
        """An older cached report, or a build where the wet bulb failed: the heat lane must
        carry on exactly as it did before this was added."""
        doc = _heat_doc([45.0, 45.0], [32.0, 32.0], TODAY)
        doc.pop("wetbulb")

        def fake_report(key):
            return (200, doc) if key == "heat_index_fc" else (503, "x")

        entries, status = [], []
        with mock.patch.object(db.dr, "report", fake_report):
            db._ecmwf(entries, status)
        heat = [e for _, e in entries if e["h"] == "heat"]
        self.assertEqual(len(heat), 2)
        self.assertTrue(all("wb" not in e for e in heat))

    def test_the_other_lanes_never_get_a_wet_bulb(self):
        """The loop is shared with snow, wind and cold. Only heat may carry it."""
        heat = self._entries([45.0, 45.0], [33.0, 33.0])
        self.assertTrue(all("wb" in e for e in heat))
        import inspect
        self.assertIn('if code == "heat":', inspect.getsource(db._ecmwf))


def _ent(h, lvl, day, i=0, **kw):
    return (i, {"h": h, "lvl": lvl, "day": day, "v": "x", "src": "s", "conf": 0.9, **kw})


class FogCarriesTheAirReadingTests(SimpleTestCase):
    """Item 12: pollution lengthens fog. The coupling ANNOTATES and must never adjust a level.

    NCOP already keeps the lanes apart on purpose (hazard_fog.NOT_FOG_WORDS sets smoke, haze and
    dust aside so smog is not counted as fog). This names the one real interaction across that
    separation without undoing it.
    """

    def test_a_fog_entry_in_polluted_air_gets_the_note(self):
        entries = [_ent("fog", 3, 0), _ent("air", 2, 0)]
        self.assertEqual(db._fog_pollution_note(entries), 1)
        self.assertIn("unhealthy", entries[0][1]["air_note"])
        self.assertIn("last longer", entries[0][1]["air_note"])

    def test_it_never_changes_the_fog_level_or_the_entry_count(self):
        entries = [_ent("fog", 3, 0), _ent("air", 4, 0)]
        before = [(i, dict(e)) for i, e in entries]
        db._fog_pollution_note(entries)
        self.assertEqual(len(entries), len(before))
        for (_, a), (_, b) in zip(entries, before):
            self.assertEqual(a["lvl"], b["lvl"])
            self.assertEqual(a["h"], b["h"])
            self.assertEqual(a["v"], b["v"])
            self.assertEqual(a["conf"], b["conf"])

    def test_no_air_reading_means_no_note(self):
        entries = [_ent("fog", 3, 0)]
        self.assertEqual(db._fog_pollution_note(entries), 0)
        self.assertNotIn("air_note", entries[0][1])

    def test_clean_air_is_not_annotated(self):
        """An air entry at level 0 is not a pollution event, so saying anything would be noise."""
        entries = [_ent("fog", 3, 0), _ent("air", 0, 0)]
        self.assertEqual(db._fog_pollution_note(entries), 0)
        self.assertNotIn("air_note", entries[0][1])

    def test_a_different_district_is_not_borrowed_from(self):
        entries = [_ent("fog", 3, 0, i=0), _ent("air", 4, 0, i=1)]
        self.assertEqual(db._fog_pollution_note(entries), 0)
        self.assertNotIn("air_note", entries[0][1])

    def test_the_same_day_is_preferred_and_today_is_the_fallback(self):
        entries = [_ent("fog", 2, 2), _ent("air", 1, 0), _ent("air", 3, 2)]
        db._fog_pollution_note(entries)
        note = entries[0][1]["air_note"]
        self.assertIn("very unhealthy", note)      # the day-2 reading, not the day-0 one
        self.assertIn("that day", note)
        # and with no day-2 air, today stands in, and says so
        entries = [_ent("fog", 2, 2), _ent("air", 1, 0)]
        db._fog_pollution_note(entries)
        self.assertIn("today", entries[0][1]["air_note"])

    def test_the_worst_air_of_the_day_wins(self):
        entries = [_ent("fog", 2, 0), _ent("air", 1, 0), _ent("air", 4, 0)]
        db._fog_pollution_note(entries)
        self.assertIn("hazardous", entries[0][1]["air_note"])

    def test_other_lanes_are_never_annotated(self):
        entries = [_ent("rain", 3, 0), _ent("snow", 3, 0), _ent("air", 4, 0)]
        self.assertEqual(db._fog_pollution_note(entries), 0)
        self.assertTrue(all("air_note" not in e for _, e in entries))

    def test_it_states_that_pakistan_has_not_measured_this(self):
        entries = [_ent("fog", 3, 0), _ent("air", 2, 0)]
        db._fog_pollution_note(entries)
        n = entries[0][1]["air_note"]
        self.assertIn("Indo-Gangetic", n)
        self.assertIn("never been measured in Pakistan", n)
        self.assertIn("NOT adjusted", n)

    def test_it_says_what_an_operator_should_actually_do(self):
        entries = [_ent("fog", 3, 0), _ent("air", 2, 0)]
        db._fog_pollution_note(entries)
        n = entries[0][1]["air_note"]
        self.assertIn("LATER", n)                   # it clears later, not harder
        self.assertIn("road and airport", n)

    def test_malformed_entries_do_not_raise(self):
        entries = [(0, {"h": "fog"}), (0, {"h": "air", "lvl": None}), (0, {})]
        db._fog_pollution_note(entries)           # must simply do nothing

    def test_it_runs_after_every_lane_so_ordering_cannot_silence_it(self):
        """The claim that makes this a post-pass rather than a lookup inside _fog. The task
        list runs _ecmwf (which carries the air lane) before _fog TODAY; a coupling resting on
        that would go blank, silently, the day the list is reordered."""
        import inspect
        src = inspect.getsource(db.build)
        self.assertIn("_fog_pollution_note(entries)", src)
        after = src.index("_fog_pollution_note(entries)")
        loop = src.index("for part in (_ecmwf")
        self.assertGreater(after, loop, "the annotation must run after the lane loop")
        self.assertLess(after, src.index("by.setdefault(i, []).append(e)"),
                        "and before the entries are grouped for the document")

    def test_the_card_draws_it(self):
        import os
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(db.__file__))))
        with open(os.path.join(root, "frontend", "src", "modules", "decision-board.js"),
                  encoding="utf-8") as f:
            body = f.read()
        self.assertIn("e.air_note ?", body)
        self.assertIn("esc(e.air_note)", body)

    def test_the_method_and_accuracy_pages_agree_with_the_card(self):
        """Three places describe this and they must not drift apart: the card, the method row
        and the accuracy lane. All three must say the level is NOT adjusted."""
        from . import board_accuracy as ba, board_method as bm
        row = {x["what"]: x for g in bm.CATALOG for x in g["rows"]}["Fog in the days ahead"]
        self.assertIn("PRINTS the air", row["limits"])
        self.assertIn("NOT adjusted", row["limits"])
        self.assertIn("never been quantified for Pakistan", row["limits"])
        lane = next(x for x in ba.LANES if x["h"] == "fog")
        self.assertIn("no term for particulate", lane["gap"])
        self.assertIn("never been quantified for Pakistan", lane["gap"])

    def test_the_fog_lane_still_sets_smog_aside_as_well(self):
        """The new coupling must not be mistaken for undoing the separation. Counting smog as
        fog would double-count it against the air hazard, and that guard stays."""
        from . import hazard_fog as hf
        self.assertEqual(hf.NOT_FOG_WORDS, ("smoke", "haze", "dust"))
        self.assertEqual(hf.NOT_FOG_MAX_RH, 90.0)

    def test_both_studies_are_cited_and_checkable(self):
        joined = " ".join(db.FOG_AIR_NOTE_CITES)
        self.assertIn("10.1029/2024GL114095", joined)
        self.assertIn("Atmos. Chem. Phys. 24:6635", joined)


class FloodCarriesTheObservedWaterReadingTests(SimpleTestCase):
    """Item 10: OPERA DSWx-S1. An OBSERVATION written onto the flood row, never a level.

    Nothing maps square kilometres of observed water onto NCOP's ladder, the sensor cannot see
    urban street flooding at all, and a district the radar did not pass over is indistinguishable
    from a dry one. So this annotates and nothing more.
    """

    DOC = {"from": "2026-12-17", "to": "2026-12-31"}

    def _rows(self, **by_name):
        return by_name

    def _run(self, entries, rows, age=0.0, meta=None):
        from ncop_internal import flood_observed as fobs
        meta = meta or [{"name": "Sukkur"}, {"name": "Chagai"}]
        with mock.patch.object(fobs, "by_district", return_value=rows), \
             mock.patch.object(fobs, "load", return_value=self.DOC), \
             mock.patch.object(fobs, "age_s", return_value=age), \
             mock.patch.object(db.dr, "raster", return_value={"meta": meta}):
            return db._observed_water_note(entries)

    def test_it_writes_the_reading_onto_a_flood_row(self):
        ents = [_ent("flood", 2, 0, i=0)]
        n = self._run(ents, {"Sukkur": {"unusual_km2": 140.6, "water_km2": 317.8,
                                        "observed_km2": 5178.0}})
        self.assertEqual(n, 1)
        w = ents[0][1]["water_obs"]
        self.assertEqual(w["km2"], 140.6)
        self.assertEqual(w["window"], "2026-12-17 to 2026-12-31")
        self.assertIn("OBSERVATION, not a forecast", w["text"])

    def test_it_never_changes_a_level(self):
        ents = [_ent("flood", 2, 0, i=0)]
        before = ents[0][1]["lvl"]
        self._run(ents, {"Sukkur": {"unusual_km2": 480.0, "water_km2": 600.0,
                                    "observed_km2": 9000.0}})
        self.assertEqual(ents[0][1]["lvl"], before)

    def test_it_adds_no_entry(self):
        ents = [_ent("flood", 1, 0, i=0)]
        n0 = len(ents)
        self._run(ents, {"Sukkur": {"unusual_km2": 90.0, "water_km2": 100.0,
                                    "observed_km2": 8000.0}})
        self.assertEqual(len(ents), n0)

    def test_it_touches_no_other_hazard(self):
        ents = [_ent("rain", 2, 0, i=0), _ent("snow", 2, 0, i=0), _ent("glof", 2, 0, i=0)]
        n = self._run(ents, {"Sukkur": {"unusual_km2": 300.0, "water_km2": 400.0,
                                        "observed_km2": 9000.0}})
        self.assertEqual(n, 0)
        for _i, e in ents:
            self.assertNotIn("water_obs", e)

    def test_a_reading_below_the_noise_floor_is_not_published(self):
        """A dry December still leaves 4-10 km2 per district; the floor keeps that quiet."""
        ents = [_ent("flood", 1, 0, i=0)]
        n = self._run(ents, {"Sukkur": {"unusual_km2": db.OBSERVED_WATER_MIN_KM2 - 0.1,
                                        "water_km2": 200.0, "observed_km2": 5000.0}})
        self.assertEqual(n, 0)
        self.assertNotIn("water_obs", ents[0][1])

    def test_a_reading_exactly_on_the_floor_is_published(self):
        ents = [_ent("flood", 1, 0, i=0)]
        n = self._run(ents, {"Sukkur": {"unusual_km2": db.OBSERVED_WATER_MIN_KM2,
                                        "water_km2": 200.0, "observed_km2": 5000.0}})
        self.assertEqual(n, 1)

    def test_an_unknown_unusual_area_is_not_reported_as_zero(self):
        ents = [_ent("flood", 1, 0, i=0)]
        n = self._run(ents, {"Sukkur": {"unusual_km2": None, "water_km2": 200.0,
                                        "observed_km2": 5000.0}})
        self.assertEqual(n, 0)

    def test_a_district_with_no_reading_is_left_alone(self):
        ents = [_ent("flood", 1, 0, i=1)]          # index 1 is Chagai, not in the rows
        n = self._run(ents, {"Sukkur": {"unusual_km2": 90.0, "water_km2": 100.0,
                                        "observed_km2": 8000.0}})
        self.assertEqual(n, 0)

    def test_an_old_reading_is_still_published_but_flagged(self):
        from ncop_internal import flood_observed as fobs
        ents = [_ent("flood", 1, 0, i=0)]
        self._run(ents, {"Sukkur": {"unusual_km2": 90.0, "water_km2": 100.0,
                                    "observed_km2": 8000.0}}, age=fobs.MAX_AGE_S * 5)
        self.assertTrue(ents[0][1]["water_obs"]["stale"])

    def test_no_stored_reading_at_all_is_silent_not_broken(self):
        ents = [_ent("flood", 1, 0, i=0)]
        self.assertEqual(self._run(ents, {}), 0)
        self.assertNotIn("water_obs", ents[0][1])

    def test_it_says_what_the_sensor_cannot_see(self):
        ents = [_ent("flood", 1, 0, i=0)]
        self._run(ents, {"Sukkur": {"unusual_km2": 90.0, "water_km2": 100.0,
                                    "observed_km2": 8000.0}})
        t = ents[0][1]["water_obs"]["text"]
        self.assertIn("street", t)
        self.assertIn("did not pass over", t)

    def test_it_runs_after_every_lane_so_task_order_cannot_silence_it(self):
        src = inspect.getsource(db.build)
        self.assertIn("_observed_water_note(entries)", src)
        loop = src.index("for part in (")
        self.assertLess(loop, src.index("_observed_water_note(entries)"),
                        "the annotation must run after the lane loop, not inside it")

    def test_the_board_survives_a_broken_reading(self):
        from ncop_internal import flood_observed as fobs
        ents = [_ent("flood", 1, 0, i=0)]
        with mock.patch.object(fobs, "by_district", side_effect=RuntimeError("corrupt")):
            with self.assertRaises(RuntimeError):
                db._observed_water_note(ents)
        src = inspect.getsource(db.build)
        self.assertIn("observed-water annotation failed", src,
                      "build must swallow it, which is why the raise above is acceptable")

    def test_the_card_draws_it(self):
        js = (Path(__file__).resolve().parents[2]
              / "frontend" / "src" / "modules" / "decision-board.js").read_text(encoding="utf-8")
        self.assertIn("function observedWaterLine(", js)
        self.assertIn("${observedWaterLine(e)}", js, "defined but never rendered")
        self.assertIn("db-hzwater", js)
        css = (Path(__file__).resolve().parents[2] / "frontend" / "src" / "styles"
               / "dashboard" / "_decision-board.css").read_text(encoding="utf-8")
        self.assertIn(".db-hzwater", css, "drawn but never styled")

    def test_the_line_carries_no_level_colour(self):
        js = (Path(__file__).resolve().parents[2]
              / "frontend" / "src" / "modules" / "decision-board.js").read_text(encoding="utf-8")
        fn = js[js.index("function observedWaterLine("):]
        fn = fn[:fn.index("\nfunction ")]
        self.assertNotIn("doc.colors", fn, "an observation with no level must carry no level colour")
        self.assertNotIn("doc.ladder", fn)
