# project/ncop_internal/lhasa2_districts.py
# ---------------------------------------------------------------------------
# NASA LHASA v2 landslide nowcast, summarised per Pakistan district for the
# Decision Board.
#
# Source: the same Meteoblue LHASA2 tiles the sidebar layer "LHASA2 Landslide
# Probability (Latest)" shows. landslide_lhasa2_scan.py already downloads them
# for Pakistan (zoom 6, about 1 km pixels), turns each pixel's colour back into
# its probability band (0, 5, 10, 20 ... 100 %) and caches the mosaic on disk
# per LHASA2 date. This module reuses that mosaic and only samples it at the
# district raster's pixels (0.025°), so:
#   - Meteoblue is called once per LHASA2 date for the tiles (~16 requests),
#     plus one small "latest date" request at most every 3 hours;
#   - the district summary is cached on disk per LHASA2 date (a few KB).
#
# How the board uses it (see decision_board.py): as a SECOND OPINION.
#   LHASA v2 is a global machine-learning nowcast (Stanley et al. 2021,
#   Frontiers in Earth Science) driven by IMERG rain, SMAP soil moisture and
#   snow. It has no published validation for Pakistan, and NASA's README warns
#   that a probability above 50 % "does not indicate that a landslide has
#   occurred". So on its own it can raise a district to Advisory at most, with
#   low confidence; its main job is to raise or lower confidence in NCOP's own
#   landslide rule where the two agree or disagree.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time

import numpy as np

from . import district_reports as dr

log = logging.getLogger(__name__)

TIME_EVERY_S = 3 * 3600          # "latest LHASA2 date" lookup at most every 3 hours
FAIL_BACKOFF_S = 30 * 60         # after a failed build, wait before trying Meteoblue again
P_ELEVATED, P_HIGH = 50, 80      # probability bands (%) counted per district
MAX_AGE_DAYS = 2                 # an older nowcast is reported but not used
_R = 6378137.0

_S = {"time": None, "time_at": 0.0, "data": None, "building": False, "error": None, "fail_at": 0.0}
_lock = threading.Lock()


def _folder():
    p = os.path.join(dr._root(), "lhasa2_districts")
    os.makedirs(p, exist_ok=True)
    return p


def _latest_time():
    from . import landslide_lhasa2_scan as ls
    now = time.time()
    if _S["time"] and now - _S["time_at"] < TIME_EVERY_S:
        return _S["time"]
    t = ls._fetch_lhasa2_latest_time()       # never raises; falls back to yesterday
    _S.update(time=t, time_at=now)
    return t


def summarise(classes, gt, lon, lat, d, n):
    """Per district: share of its pixels at >= P_ELEVATED and >= P_HIGH, highest band, valid pixel count.
    classes: (H, W) uint8 probability bands, 255 = no data; gt: EPSG:3857 geotransform."""
    x = np.radians(lon) * _R
    y = np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)) * _R
    col = np.floor((x - gt[0]) / gt[1]).astype(np.int64)
    row = np.floor((y - gt[3]) / gt[5]).astype(np.int64)
    h, w = classes.shape
    inside = (col >= 0) & (col < w) & (row >= 0) & (row < h)
    v = np.full(lon.shape, 255, np.uint8)
    v[inside] = classes[row[inside], col[inside]]
    ok = v != 255
    n_ok = np.bincount(d[ok], minlength=n)
    n_el = np.bincount(d[ok & (v >= P_ELEVATED)], minlength=n)
    n_hi = np.bincount(d[ok & (v >= P_HIGH)], minlength=n)
    vmax = np.zeros(n, np.int16)
    np.maximum.at(vmax, d[ok], v[ok].astype(np.int16))
    out = {}
    for i in range(n):
        if n_ok[i]:
            out[i] = {"elevated": round(float(n_el[i] / n_ok[i]), 3), "high": round(float(n_hi[i] / n_ok[i]), 3),
                      "max": int(vmax[i]), "n": int(n_ok[i])}
    return out


def read_mosaic(path):
    """(classes uint8 array, geotransform). Reads raw bytes (ReadRaster) rather than ReadAsArray: GDAL's
    numpy bridge (gdal_array) is not importable with this environment's numpy, which is also why
    landslide_lhasa2_scan writes its mosaic byte by byte."""
    from osgeo import gdal
    ds = gdal.Open(path)
    try:
        w, h = ds.RasterXSize, ds.RasterYSize
        raw = ds.GetRasterBand(1).ReadRaster(0, 0, w, h, buf_type=gdal.GDT_Byte)
        return np.frombuffer(raw, np.uint8).reshape(h, w), ds.GetGeoTransform()
    finally:
        ds = None


def _build(t):
    from . import landslide_lhasa2_scan as ls
    path = os.path.join(_folder(), f"{t}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    tif = ls._fetch_and_classify_mosaic(ls._PAKISTAN_BBOX, t)
    classes, gt = read_mosaic(tif)
    if not (classes != 255).any():
        # Meteoblue answers a day it has no data for with fully transparent tiles: never cache that as "no landslides".
        try:
            os.remove(tif)
        except OSError:
            pass
        raise RuntimeError(f"LHASA2 tiles for {t} are empty (no data for that day)")
    R = dr.raster()
    per = summarise(classes, gt, R["lon"].astype(np.float64), R["lat"].astype(np.float64), R["d"], R["n"])
    doc = {"date": t, "built_at": time.time(), "p_elevated": P_ELEVATED, "p_high": P_HIGH,
           "districts": {str(k): v for k, v in per.items()}}
    dr._atomic_json(path, doc)
    for old in sorted(f for f in os.listdir(_folder()) if f.endswith(".json"))[:-10]:   # keep 10 days
        try:
            os.remove(os.path.join(_folder(), old))
        except OSError:
            pass
    return doc


def districts():
    """(state, doc). state: ok | preparing | unavailable. Never blocks on Meteoblue: builds in the background."""
    try:
        t = _latest_time()
    except Exception as e:                      # settings missing etc.
        return "unavailable", {"error": str(e)[:120]}
    old = age_days(t)
    if old is None or old > MAX_AGE_DAYS:
        # Too old for the board to use: report it, and do not spend ~20 Meteoblue tile requests on it.
        return "stale", {"date": t, "districts": {}}
    have = _S["data"]
    if have and have.get("date") == t:
        return "ok", have
    path = os.path.join(_folder(), f"{t}.json")
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                _S["data"] = json.load(f)
            return "ok", _S["data"]
        except (OSError, ValueError):
            pass
    with _lock:
        start = not _S["building"] and time.time() - _S["fail_at"] > FAIL_BACKOFF_S
        if start:
            _S["building"] = True
    if start:
        def run():
            try:
                _S.update(data=_build(t), error=None)
            except Exception as e:
                _S.update(error=f"{type(e).__name__}: {str(e)[:120]}", fail_at=time.time())
                log.warning("lhasa2_districts: build failed", exc_info=True)
            finally:
                _S["building"] = False
        threading.Thread(target=run, name="lhasa2-districts", daemon=True).start()
    if have:                                     # yesterday's summary while today's is prepared
        return "stale", have
    if _S["error"] and not _S["building"]:
        return "unavailable", {"error": _S["error"]}
    return "preparing", {}


def age_days(t):
    try:
        from datetime import date
        return (date.today() - date(int(t[:4]), int(t[4:6]), int(t[6:8]))).days
    except (TypeError, ValueError):
        return None


def level_of(rec, area_share):
    """LHASA2 alone: Watch where >= 50 % probability covers area_share of the district, Advisory where >= 80 % does."""
    if not rec:
        return 0
    return 2 if rec["high"] >= area_share else 1 if rec["elevated"] >= area_share else 0


def _pct(x):
    return f"{round(100 * x)}%"


def describe(rec):
    return (f"LHASA2 nowcast: {_pct(rec['elevated'])} of the district at {P_ELEVATED}%+ landslide probability"
            f", {_pct(rec['high'])} at {P_HIGH}%+ (highest {rec['max']}%)")

