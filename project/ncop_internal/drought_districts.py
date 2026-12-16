# project/ncop_internal/drought_districts.py
# ---------------------------------------------------------------------------
# Drought per district for the Decision Board (background lane), from the same
# two datasets as the sidebar's "Drought & Soil Moisture" layers (ews_layers.py):
#   - rain vs normal: CHIRPS v3, 90-day total as % of the 2001-2020 average for
#     the same days (masked where the normal is under 10 mm: % is noise there);
#   - vegetation condition (VCI): MODIS NDVI of the latest 16 days against the
#     same 16 days of 2001-2020 (masked where land never greens up).
#
# Level, by convergence of evidence (the idea of the European Drought
# Observatory's Combined Drought Indicator: a rain deficit first, then the
# land's response):
#   rain deficit alone (under 75% of normal)                 -> Watch
#   rain deficit + vegetation stress (VCI under 0.35)        -> Advisory
#   both severe (under 50% of normal and VCI under 0.2)      -> Warning
# Never Severe: that needs an official drought declaration. Vegetation stress
# without a rain deficit is not counted (irrigation, snow and harvest also
# lower NDVI).
#
# Cost: one Earth Engine computePixels call a day on the GEFS 0.25° grid,
# district means with the area weights NCOP already keeps (gefs_districts),
# cached on disk; built in the background.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time
from datetime import date, timedelta

import numpy as np

from . import district_reports as dr

log = logging.getLogger(__name__)

EVERY_S = 24 * 3600
FAIL_BACKOFF_S = 2 * 3600
RAIN_PCT = [25, 50, 75]          # % of normal: under 25 / 50 / 75
VCI = [0.1, 0.2, 0.35]           # under 0.1 extreme / 0.2 severe / 0.35 moderate-mild

_S = {"doc": None, "at": 0.0, "building": False, "error": None, "fail_at": 0.0}
_lock = threading.Lock()


def _path():
    return os.path.join(dr._root(), "drought_districts.json")


def rain_class(pct):
    if pct is None or not np.isfinite(pct):
        return None
    return 3 if pct < RAIN_PCT[0] else 2 if pct < RAIN_PCT[1] else 1 if pct < RAIN_PCT[2] else 0


def veg_class(v):
    if v is None or not np.isfinite(v):
        return None
    return 3 if v < VCI[0] else 2 if v < VCI[1] else 1 if v < VCI[2] else 0


def level_of(pct, vci):
    r, v = rain_class(pct), veg_class(vci)
    if not r:
        return 0
    if not v:
        return 1
    return 3 if r >= 2 and v >= 2 else 2


def _images(ee):
    chirps = ee.ImageCollection("UCSB-CHC/CHIRPS/V3/PENTAD")
    last_ms = chirps.filterDate((date.today() - timedelta(days=120)).isoformat(), date.today().isoformat()) \
        .aggregate_max("system:time_start").getInfo()
    end = ee.Date(last_ms).advance(5, "day")
    start = end.advance(-90, "day")
    now = chirps.filterDate(start, end).sum()
    norm = ee.ImageCollection(ee.List.sequence(2001, 2020).map(
        lambda y: chirps.filterDate(start.advance(ee.Number(y).subtract(start.get("year")), "year"),
                                    end.advance(ee.Number(y).subtract(start.get("year")), "year")).sum())).mean()
    pct = now.divide(norm.max(1)).multiply(100).updateMask(norm.gte(10)).rename("pct")

    modis = ee.ImageCollection("MODIS/061/MOD13A2").select("NDVI")
    latest = modis.filterDate((date.today() - timedelta(days=60)).isoformat(), date.today().isoformat()) \
        .sort("system:time_start", False).first()
    when = ee.Date(latest.get("system:time_start"))
    doy = when.getRelative("day", "year").add(1)
    hist = modis.filterDate("2001-01-01", "2021-01-01").filter(ee.Filter.calendarRange(doy, doy, "day_of_year"))
    lo, hi = hist.min(), hist.max()
    vci = latest.subtract(lo).divide(hi.subtract(lo).max(1)).updateMask(hi.gte(2000)).rename("vci")
    info = ee.Dictionary({"rain_to": end.advance(-1, "day").format("YYYY-MM-dd"), "veg_from": when.format("YYYY-MM-dd")}).getInfo()
    return pct, vci, info


def _build():
    from . import gefs_client as gc
    from . import gefs_districts as gd
    from . import rain_obs as ro
    from .ews_layers import _ee
    ee = _ee()
    if not gd.ensure_index(block=True):
        raise RuntimeError("district index unavailable")
    weights, meta = gd._load_index()
    w = weights["hr"]
    res = gc._HR["res"]
    rows, cols, grid = ro._grid_request(None, res)
    pct, vci, info = _images(ee)
    proj = dict(crs="EPSG:4326", crsTransform=[res, 0, gc.REGION["west"] - res / 2, 0, -res, gc.REGION["north"] + res / 2])
    img = ee.Image.cat([
        pct.setDefaultProjection(crs="EPSG:4326", scale=5566).reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(**proj),
        vci.setDefaultProjection(crs="SR-ORG:6974", scale=1000).reduceResolution(ee.Reducer.mean(), maxPixels=4096).reproject(**proj),
    ]).clip(ee.Geometry.Rectangle([60.5, 23.3, 78.0, 37.2]))
    arr = ee.data.computePixels({"expression": img, "fileFormat": "NUMPY_NDARRAY", "grid": grid})
    out = {}
    for band in ("pct", "vci"):
        a = np.asarray(arr[band], np.float32).reshape(rows, cols)
        out[band] = ro._district_means(a, w, meta)
    R = dr.raster()
    idx = {m["name"].strip().lower(): i for i, m in enumerate(R["meta"])}
    districts = {}
    for k, m in enumerate(meta):
        i = idx.get((m.get("name") or "").strip().lower())
        p, v = float(out["pct"][k]), float(out["vci"][k])
        if i is None or (not np.isfinite(p) and not np.isfinite(v)):
            continue
        districts[str(i)] = {"pct": round(p) if np.isfinite(p) else None, "vci": round(v, 2) if np.isfinite(v) else None}
    return {"built_at": time.time(), **info, "districts": districts}


def districts():
    """(state, doc). Never blocks: rebuilt in the background once a day."""
    s = _S
    if s["doc"] is None and os.path.exists(_path()):
        try:
            with open(_path(), encoding="utf-8") as f:
                s["doc"] = json.load(f)
            s["at"] = s["doc"].get("built_at", 0)
        except (OSError, ValueError):
            pass
    due = time.time() - s["at"] > EVERY_S
    with _lock:
        start = due and not s["building"] and time.time() - s["fail_at"] > FAIL_BACKOFF_S
        if start:
            s["building"] = True
    if start:
        def run():
            try:
                doc = _build()
                dr._atomic_json(_path(), doc)
                s.update(doc=doc, at=time.time(), error=None)
            except Exception as e:
                s.update(error=f"{type(e).__name__}: {str(e)[:120]}", fail_at=time.time())
                log.warning("drought_districts: build failed", exc_info=True)
            finally:
                s["building"] = False
        threading.Thread(target=run, name="drought-districts", daemon=True).start()
    if s["doc"] is not None:
        return ("stale" if time.time() - s["at"] > 3 * EVERY_S else "ok"), s["doc"]
    if s["error"] and not s["building"]:
        return "unavailable", {"error": s["error"]}
    return "preparing", {}
