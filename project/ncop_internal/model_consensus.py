# project/ncop_internal/model_consensus.py
# ---------------------------------------------------------------------------
# Other weather models for the Decision Board: do they agree with ECMWF?
#
# NCOP already shows four forecast models in the sidebar. ECMWF IFS sets the
# board's rain levels; the other three are read here and put on exactly the
# same scale, so the board can say where the models agree and where they do not:
#
#   - PMD WRF (WRFPRS, Pakistan-tuned, ~5.6 km, about 3 days): the 24-hour
#     totals the sidebar's "PMD Forecast" layer uses (PMD Monitor). The same
#     warped GeoTIFFs the map renders are reused (views._mon_pred_ensure_warped),
#     so a step the map already fetched costs nothing.
#   - GDPS (Environment Canada, 15 km, 10 days): GDPS_15km_Precip-Accum24h read
#     as numbers from MSC GeoMet's WCS (about 50 KB per day for Pakistan).
#   - NOAA GEFS (ensemble mean, 0.25-0.5°, 35 days): the district values NCOP
#     already computes for the Weather Report (gefs_districts.py), no new call.
#   - ECMWF AIFS (machine-learned, 0.25°, 15 days): daily totals read straight from
#     ECMWF's open data (aifs_open_data.py, about 3 MB a run). It moves confidence by
#     its own measured rule and never adds an entry - see decision_board._aifs_vote.
#
# Same rule as ECMWF: a model's level for a district and UTC day is the highest
# rain band (10 / 25 / 50 / 100 mm) covering at least 10% of the district
# (GEFS: its wettest cell in the district, since its cells are larger than
# many districts). Each source refreshes itself in the background and is
# cached on disk; the board never waits for it.
#
# How the board uses the result (decision_board._models): agreement raises
# confidence, a model showing almost nothing lowers it, and where ECMWF is
# quiet but at least two other models show Advisory or worse, the board adds
# an entry at the lower of those two levels, with low confidence.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import requests

from . import district_reports as dr

log = logging.getLogger(__name__)

BOUNDS = dr.RAIN["bounds"]                 # 10, 25, 50, 100 mm a day
AREA_SHARE = 0.10
DAYS_AHEAD = 7                             # today .. today+6, like the board
GDPS_EVERY_S = 6 * 3600                    # GDPS runs twice a day
WRF_EVERY_S = 1800                         # new WRF runs are looked for every 30 min (the run list is cached as well)
AIFS_EVERY_S = 3 * 3600                    # two usable runs a day; an unchanged run is not fetched again
AIFS_MAX_RUN_AGE_D = 2                     # an older AIFS run is reported, not used
WRF_MAX_RUN_AGE_D = 3                      # an older WRF run is reported, not used
FAIL_BACKOFF_S = 30 * 60
GEOMET = "https://geo.weather.gc.ca/geomet"
_R = 6378137.0

_S = {m: {"doc": None, "at": 0.0, "building": False, "error": None, "fail_at": 0.0} for m in ("gdps", "wrf", "aifs")}
_lock = threading.Lock()


def _folder():
    p = os.path.join(dr._root(), "models")
    os.makedirs(p, exist_ok=True)
    return p


def _utc_today():
    return datetime.now(timezone.utc).date()


# ------------------------------------------------------------------ shared: grid -> district levels
def summarise(values, lon, lat, d, n, sample):
    """Per district: (level 0-4 by the 10%-of-district rule, district mean mm). `sample(lon, lat)` returns the
    grid value at each district-raster pixel (NaN outside the grid or no data)."""
    v = sample(lon, lat)
    ok = np.isfinite(v)
    n_ok = np.bincount(d[ok], minlength=n).astype(np.float64)
    level = np.zeros(n, np.int8)
    for k, b in enumerate(BOUNDS, start=1):
        share = np.bincount(d[ok & (v >= b)], minlength=n) / np.maximum(n_ok, 1)
        level[(share >= AREA_SHARE) & (n_ok > 0)] = k
    mean = np.bincount(d[ok], weights=np.where(ok, v, 0)[ok], minlength=n) / np.maximum(n_ok, 1)
    mean[n_ok == 0] = np.nan
    return level, mean


def _sampler_lonlat(arr, gt):
    def f(lon, lat):
        col = np.floor((lon - gt[0]) / gt[1]).astype(np.int64)
        row = np.floor((lat - gt[3]) / gt[5]).astype(np.int64)
        h, w = arr.shape
        inside = (col >= 0) & (col < w) & (row >= 0) & (row < h)
        out = np.full(lon.shape, np.nan, np.float32)
        out[inside] = arr[row[inside], col[inside]]
        return out
    return f


def _sampler_mercator(arr, gt):
    inner = _sampler_lonlat(arr, gt)
    return lambda lon, lat: inner(np.radians(lon) * _R, np.log(np.tan(np.pi / 4 + np.radians(lat) / 2)) * _R)


def _read_tif(path, nodata_default=None):
    """(float32 array with NaN for no data, geotransform), via ReadRaster (GDAL's numpy bridge is broken here)."""
    from osgeo import gdal
    ds = gdal.Open(path)
    try:
        b = ds.GetRasterBand(1)
        a = np.frombuffer(b.ReadRaster(0, 0, ds.RasterXSize, ds.RasterYSize, buf_type=gdal.GDT_Float32), np.float32)
        a = a.reshape(ds.RasterYSize, ds.RasterXSize).copy()
        nd = b.GetNoDataValue() if b.GetNoDataValue() is not None else nodata_default
        if nd is not None:
            a[a == nd] = np.nan
        a[(a < 0) | (a > 2000)] = np.nan          # rain totals outside 0-2000 mm are fill values
        return a, ds.GetGeoTransform()
    finally:
        ds = None


def _doc(model, run, by_date, extra=None):
    """by_date: {iso date: (level array, mean array)} -> JSON-ready doc (lists per district)."""
    return {"model": model, "run": run, "built_at": time.time(), **(extra or {}),
            "dates": {k: {"level": [int(x) for x in lv], "mean": [None if not np.isfinite(m) else round(float(m), 1) for m in mn]}
                      for k, (lv, mn) in sorted(by_date.items())}}


# ------------------------------------------------------------------ GDPS (MSC GeoMet WCS)
def _gdps_day(day, path):
    """24 h total precipitation for UTC `day` (accumulation ending at day+1 00Z), Pakistan window, GeoTIFF."""
    end = (day + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")
    r = requests.get(GEOMET, timeout=60, params={
        "service": "WCS", "version": "2.0.1", "request": "GetCoverage", "coverageId": "GDPS_15km_Precip-Accum24h",
        "subset": ["lat(23,37.75)", "lon(60,80)"], "subsettingcrs": "EPSG:4326", "outputcrs": "EPSG:4326",
        "time": end, "format": "image/tiff"})
    if r.status_code != 200 or not r.content.startswith((b"II*", b"MM\x00*")):
        return False                              # beyond the run's reach or not published yet
    with open(path, "wb") as f:
        f.write(r.content)
    return True


def _build_gdps():
    R = dr.raster()
    lon, lat = R["lon"].astype(np.float64), R["lat"].astype(np.float64)
    tmp = os.path.join(_folder(), "gdps_tmp.tif")
    by_date = {}
    today = _utc_today()
    for k in range(DAYS_AHEAD):
        day = today + timedelta(days=k)
        if not _gdps_day(day, tmp):
            continue
        arr, gt = _read_tif(tmp)
        by_date[day.isoformat()] = summarise(arr, lon, lat, R["d"], R["n"], _sampler_lonlat(arr, gt))
    try:
        os.remove(tmp)
    except OSError:
        pass
    if not by_date:
        raise RuntimeError("GeoMet returned no GDPS precipitation for the coming days")
    return _doc("GDPS", f"latest before {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC", by_date)


# ------------------------------------------------------------------ PMD WRF (PMD Monitor)
def _build_wrf():
    from . import views
    cfg = views._MON_PRED_ELEMENTS["daytpe"]

    def latest():
        resp = views._mon_get("/api/modelTimeList", {"data_type": cfg["data_type"], "element": cfg["element"]})
        times = (resp or {}).get("data") or []
        if not times:
            raise ValueError("PMD Monitor lists no WRF run")
        return times[0]["data_time"]

    run = views._mon_cached("pmd_pred_run_daytpe", 1800, latest, "pmd_pred_run_daytpe_last")
    run_day = datetime.strptime(run[:8], "%Y%m%d").date()
    age = (_utc_today() - run_day).days
    if age > WRF_MAX_RUN_AGE_D:
        return _doc("PMD WRF", run, {}, {"stale_days": age})
    path = os.path.join(_folder(), f"wrf_{run}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def frames():
        resp = views._mon_get("/api/model", {"data_type": cfg["data_type"], "element": cfg["element"], "date_time": run})
        return (resp or {}).get("ds") or []

    steps = views._mon_cached(f"pmd_pred_frames_daytpe_{run}", 10800, frames, f"pmd_pred_frames_daytpe_{run}_last")
    R = dr.raster()
    lon, lat = R["lon"].astype(np.float64), R["lat"].astype(np.float64)
    by_date = {}
    for it in steps:
        ft = it.get("forecast_time_utc") or it.get("forecast_time") or ""
        if not ft.endswith("T00:00:00"):
            continue                              # only the 24 h totals that end at midnight UTC = one UTC day each
        day = datetime.fromisoformat(ft).date() - timedelta(days=1)
        if day < _utc_today() or (day - _utc_today()).days >= DAYS_AHEAD:
            continue
        warped = views._mon_pred_ensure_warped("daytpe", it)
        if not warped:
            continue
        with views._MON_PRED_GDAL_LOCK:
            arr, gt = _read_tif(warped, nodata_default=-9999.0)
        by_date[day.isoformat()] = summarise(arr, lon, lat, R["d"], R["n"], _sampler_mercator(arr, gt))
    doc = _doc("PMD WRF", run, by_date, {"stale_days": age})
    dr._atomic_json(path, doc)
    for old in sorted(f for f in os.listdir(_folder()) if f.startswith("wrf_") and f.endswith(".json"))[:-5]:
        try:
            os.remove(os.path.join(_folder(), old))
        except OSError:
            pass
    return doc


# ------------------------------------------------------------------ AIFS (ECMWF open data)
def _build_aifs():
    from . import aifs_open_data as ao
    today = _utc_today()
    with ao.session() as s:
        run = ao.latest_run(today, DAYS_AHEAD, s)
        held = _S["aifs"]["doc"]
        days = [(today + timedelta(days=k)).isoformat() for k in range(DAYS_AHEAD)]
        if held and held.get("run_at") == run.isoformat() and all(d in held["dates"] for d in days):
            return {**held, "built_at": time.time()}          # same run, same days: nothing to fetch
        grids = ao.daily_rain(run, today, DAYS_AHEAD, s)
    R = dr.raster()
    lon, lat = R["lon"].astype(np.float64), R["lat"].astype(np.float64)
    gt = ao.geotransform()
    by_date = {day.isoformat(): summarise(g, lon, lat, R["d"], R["n"], _sampler_lonlat(g, gt))
               for day, g in grids.items()}
    return _doc("ECMWF AIFS", f"{run:%Y-%m-%d %H}Z", by_date, {"run_at": run.isoformat()})


def aifs_run_age_days(doc):
    """Whole days since the run held, worked out NOW: an age stored at build time would freeze
    at its youngest exactly when the feed stops updating."""
    try:
        return (_utc_today() - datetime.fromisoformat(doc["run_at"]).date()).days
    except (KeyError, TypeError, ValueError):
        return None


_BUILD = {"gdps": (_build_gdps, GDPS_EVERY_S), "wrf": (_build_wrf, WRF_EVERY_S), "aifs": (_build_aifs, AIFS_EVERY_S)}


def get(model):
    """(state, doc) for gdps | wrf | aifs. state: ok | stale | preparing | unavailable. Never blocks: refreshes in the background."""
    s = _S[model]
    build, every = _BUILD[model]
    path = os.path.join(_folder(), f"{model}_latest.json")
    if s["doc"] is None and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                s["doc"] = json.load(f)
            s["at"] = s["doc"].get("built_at", 0)
        except (OSError, ValueError):
            pass
    due = time.time() - s["at"] > every
    with _lock:
        start = due and not s["building"] and time.time() - s["fail_at"] > FAIL_BACKOFF_S
        if start:
            s["building"] = True
    if start:
        def run():
            try:
                doc = build()
                dr._atomic_json(path, doc)
                s.update(doc=doc, at=time.time(), error=None)
            except Exception as e:
                s.update(error=f"{type(e).__name__}: {str(e)[:120]}", fail_at=time.time())
                log.warning("model_consensus: %s build failed", model, exc_info=True)
            finally:
                s["building"] = False
        threading.Thread(target=run, name=f"models-{model}", daemon=True).start()
    if s["doc"] is not None:
        return ("stale" if due and (s["error"] or time.time() - s["at"] > 2 * every) else "ok"), s["doc"]
    if s["error"] and not s["building"]:
        return "unavailable", {"error": s["error"]}
    return "preparing", {}


# ------------------------------------------------------------------ GEFS (already computed by NCOP)
def gefs():
    """(state, doc) in the same shape, from gefs_districts (district names mapped onto the district raster)."""
    from . import gefs_client as gc
    from . import gefs_districts as gd
    try:
        st = gd.district_stats("precip")
        tt = gd.district_stats("t2m")
    except (gc.GefsUnavailable, gd.DistrictsUnavailable) as e:
        return "preparing", {"error": str(e)[:120]}
    except Exception as e:
        return "unavailable", {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    R = dr.raster()
    idx = {m["name"].strip().lower(): i for i, m in enumerate(R["meta"])}
    n = R["n"]
    dates = {}
    for k, day in enumerate(st["dates"][:DAYS_AHEAD]):
        lv, mn, tx = [0] * n, [None] * n, [None] * n
        for drow, trow in zip(st["districts"], tt["districts"]):
            i = idx.get(drow["name"].strip().lower())
            if i is None:
                continue
            wet = (drow.get("precip_max") or [None] * (k + 1))[k]
            lv[i] = int(np.searchsorted(BOUNDS, wet, side="right")) if wet is not None else 0
            mn[i] = (drow.get("precip") or [None] * (k + 1))[k]
            tx[i] = (trow.get("t2m_max") or [None] * (k + 1))[k]
        dates[day] = {"level": lv, "mean": mn, "tmax": tx}
    run_day = datetime.strptime(st["run"][:8], "%Y%m%d").date()
    state = "ok" if (_utc_today() - run_day).days <= 2 else "stale"
    return state, {"model": "NOAA GEFS", "run": st["run"], "dates": dates, "calibrated": bool(st.get("calibration"))}
