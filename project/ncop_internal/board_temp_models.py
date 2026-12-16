# project/ncop_internal/board_temp_models.py
# ---------------------------------------------------------------------------
# Two more models for the Decision Board's TEMPERATURE lanes.
#
# model_consensus.py already cross-checks rain against PMD WRF, GDPS and GEFS.
# Temperature had only one second model (NOAA GFS, board_models.py tier 1).
# This module adds the two that are cheap and genuinely comparable:
#
#   - PMD WRF (WRFPRS/TEM, Pakistan-tuned, ~5.6 km, about 3 days). Hourly 2 m
#     temperature. A per-pixel daily minimum and daily mean are built from the
#     day's hourly frames, then read onto the board's own district raster, so
#     the numbers land on exactly the same bands as ECMWF's. 5.6 km resolves
#     valley floors and ridge lines that a 25 km grid smooths away, which is
#     where Pakistan's frost actually sits. The warped GeoTIFFs are the same
#     files the sidebar's 2m Temperature layer renders, so a step the map has
#     already fetched costs nothing - and a step the board fetches warms the map.
#   - NOAA GEFS (ensemble mean, 0.25-0.5 deg, 25-35 days). The per-district
#     t2m_min and t2m mean NCOP already computes for the Weather Report
#     (gefs_districts.py). Measured: its district list is the SAME 163
#     districts in the SAME order as the board's, so this costs one dict read.
#
# NOT INTEGRATED, and this is a measured decision, not an oversight:
#   - GDFS TMIN2M / TMAX2M (the sidebar's "24h Extreme Low/High Temperature").
#     Measured on 11 Dec 2026, run 20261211000000: 13 and 17 frames over nine
#     days, at irregular valid hours (18:00, then 00:00, then 12:00, then
#     03:00...) and with WHOLE DAYS MISSING - nothing at all for 14 or 15 Dec.
#     The 24-hour window each extreme applies to is not the UTC day the board
#     grades, and it is not stated upstream. Reading a minimum valid at 18:00
#     UTC as a UTC-day minimum is the same apples-to-oranges mistake as reading
#     total precipitation as rain. If PMD ever publishes these on a regular
#     daily cadence with a stated window, they belong here.
#   - GDFS RHU (Relative Humidity): 11 frames, also irregular. The meteogram
#     gets humidity from Open-Meteo instead, complete and free in a request it
#     already makes.
#
# This module never sets a level and never adds an entry. It reports numbers;
# board_models decides what they do to confidence.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np

from . import district_reports as dr
from . import model_consensus as mc

log = logging.getLogger(__name__)

DAYS_AHEAD = 7                      # today .. today+6, like the board
HAZARDS = ("cold", "temp")          # lowest temperature, average temperature
SPEC_OF = {"cold": dr.MINTEMP, "temp": dr.TEMP2M}

# ---- PMD WRF
WRF_ELEMENT = "temp2m"              # views._MON_PRED_ELEMENTS key: WRFPRS / TEM, degC
WRF_EVERY_S = 3600                  # a new WRF run is looked for once an hour
WRF_MAX_RUN_AGE_D = 2
# Hours of the UTC day needed before WRF is allowed to report that day at all. Measured on
# 11 Dec 2026: taking the minimum from only 00-06 UTC - the hours around a Pakistani sunrise,
# which looked like enough - came out +2.35 degC (11 Dec) and +0.90 degC (12 Dec) warmer than
# the minimum over all 24 hours, and up to 6.1 degC warmer in one district. The UTC-day
# minimum is often set in the 19-23 UTC evening hours, which are the small hours of the NEXT
# Pakistani night. A partly covered day is dropped, not reported warm.
WRF_MIN_HOURS = 20
WRF_PLAUSIBLE = (-60.0, 60.0)       # degC; outside this a WRF pixel is a fill value
WRF_KEEP_FILES = 4
FAIL_BACKOFF_S = 30 * 60

# ---- NOAA GEFS
GEFS_FIELD = {"cold": "t2m_min", "temp": "t2m"}
GEFS_MAX_RUN_AGE_D = 2

_S = {"wrf": {"doc": None, "at": 0.0, "building": False, "error": None, "fail_at": 0.0}}
_lock = threading.Lock()


def _utc_today():
    return datetime.now(timezone.utc).date()


def _days():
    t = _utc_today()
    return [(t + timedelta(days=k)).isoformat() for k in range(DAYS_AHEAD)]


# ------------------------------------------------------------------ reading a temperature GeoTIFF
def read_temp_tif(path):
    """(float32 degC with NaN for no data, geotransform).

    NOT model_consensus._read_tif: that one clamps everything below 0 to NaN because rain
    totals are never negative, which would erase every sub-freezing temperature in the
    country - exactly the values the cold lane exists for.
    """
    from osgeo import gdal
    ds = gdal.Open(path)
    try:
        b = ds.GetRasterBand(1)
        a = np.frombuffer(b.ReadRaster(0, 0, ds.RasterXSize, ds.RasterYSize, buf_type=gdal.GDT_Float32),
                          np.float32).reshape(ds.RasterYSize, ds.RasterXSize).copy()
        nd = b.GetNoDataValue()
        if nd is None:
            nd = -9999.0
        a[a == nd] = np.nan
        lo, hi = WRF_PLAUSIBLE
        a[(a < lo) | (a > hi)] = np.nan
        return a, ds.GetGeoTransform()
    finally:
        ds = None


def district_mean(values, lon, lat, d, n, sample):
    """Per district: the mean of `values` over the district's own pixels (NaN where it has none)."""
    v = sample(lon, lat)
    ok = np.isfinite(v)
    n_ok = np.bincount(d[ok], minlength=n).astype(np.float64)
    out = np.bincount(d[ok], weights=v[ok], minlength=n) / np.maximum(n_ok, 1)
    out[n_ok == 0] = np.nan
    return out


# ------------------------------------------------------------------ PMD WRF (WRFPRS / TEM)
def _wrf_frames():
    """(run id, {UTC date -> [(hour, frame)]}) for the newest WRF 2 m temperature run."""
    from . import views
    cfg = views._MON_PRED_ELEMENTS[WRF_ELEMENT]
    q = {"data_type": cfg["data_type"], "element": cfg["element"]}

    def latest():
        resp = views._mon_get("/api/modelTimeList", q)
        times = (resp or {}).get("data") or []
        if not times:
            raise ValueError("PMD Monitor lists no WRF temperature run")
        return times[0]["data_time"]

    run = views._mon_cached(f"pmd_pred_run_{WRF_ELEMENT}", WRF_EVERY_S, latest,
                            f"pmd_pred_run_{WRF_ELEMENT}_last")

    def frames():
        return (views._mon_get("/api/model", {**q, "date_time": run}) or {}).get("ds") or []

    steps = views._mon_cached(f"pmd_pred_frames_{WRF_ELEMENT}_{run}", 10800, frames,
                              f"pmd_pred_frames_{WRF_ELEMENT}_{run}_last")
    want = set(_days())
    by_day = {}
    for it in steps:
        ft = it.get("forecast_time_utc") or it.get("forecast_time") or ""
        if not ft:
            continue
        try:
            t = datetime.fromisoformat(ft)
        except ValueError:
            continue
        day = t.date().isoformat()
        if day in want:
            by_day.setdefault(day, []).append((t.hour, it))
    return run, by_day


def _build_wrf():
    """Per board district and UTC day: WRF's daily minimum and daily mean 2 m temperature."""
    from . import views
    run, by_day = _wrf_frames()
    run_day = datetime.strptime(run[:8], "%Y%m%d").date()
    age = (_utc_today() - run_day).days
    if age > WRF_MAX_RUN_AGE_D:
        return {"model": "PMD WRF", "run": run, "built_at": time.time(), "stale_days": age,
                "cold": {}, "temp": {}, "hours": {}}
    path = os.path.join(mc._folder(), f"wrf_temp_{run}_{_utc_today().isoformat()}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    R = dr.raster()
    lon, lat = R["lon"].astype(np.float64), R["lat"].astype(np.float64)
    cold, temp, hours = {}, {}, {}
    for day in sorted(by_day):
        got = sorted(by_day[day])
        lo = total = count = None
        gt = None
        present = set()
        for hour, it in got:
            warped = views._mon_pred_ensure_warped(WRF_ELEMENT, it)
            if not warped:
                continue
            with views._MON_PRED_GDAL_LOCK:
                arr, gt = read_temp_tif(warped)
            present.add(hour)
            ok = np.isfinite(arr)
            if lo is None:
                # One accumulator set on WRF's own ~5.6 km grid (about 2.9 MB each), reused
                # for every hour of the day and dropped before the next day starts. Holding
                # every hour of every day at once would be 70 frames x 2.9 MB.
                lo = np.where(ok, arr, np.inf).astype(np.float32)
                total = np.where(ok, arr, 0.0).astype(np.float32)
                count = ok.astype(np.int16)
            else:
                np.minimum(lo, np.where(ok, arr, np.inf), out=lo)
                total += np.where(ok, arr, 0.0)
                count += ok
            del arr
        hours[day] = len(present)
        if lo is None:
            continue
        if len(present) < WRF_MIN_HOURS:
            continue
        mn = np.where(np.isfinite(lo), lo, np.nan)
        cold[day] = _round(district_mean(mn, lon, lat, R["d"], R["n"], mc._sampler_mercator(mn, gt)))
        av = np.where(count > 0, total / np.maximum(count, 1), np.nan)
        temp[day] = _round(district_mean(av, lon, lat, R["d"], R["n"], mc._sampler_mercator(av, gt)))
        del lo, total, count
    doc = {"model": "PMD WRF", "run": run, "built_at": time.time(), "stale_days": age,
           "cold": cold, "temp": temp, "hours": hours}
    dr._atomic_json(path, doc)
    keep = sorted(f for f in os.listdir(mc._folder()) if f.startswith("wrf_temp_") and f.endswith(".json"))
    for old in keep[:-WRF_KEEP_FILES]:
        try:
            os.remove(os.path.join(mc._folder(), old))
        except OSError:
            pass
    return doc


def _round(a):
    return [None if not np.isfinite(x) else round(float(x), 1) for x in a]


def wrf():
    """(state, doc) for PMD WRF temperatures. Refreshes in the background; never blocks the board."""
    st = _S["wrf"]
    with _lock:
        doc, at, building, err, fail_at = st["doc"], st["at"], st["building"], st["error"], st["fail_at"]
        fresh = doc is not None and (time.time() - at) < WRF_EVERY_S
        if not fresh and not building and (time.time() - fail_at) > FAIL_BACKOFF_S:
            st["building"] = True
            threading.Thread(target=_wrf_thread, daemon=True, name="board-wrf-temp").start()
    if doc is not None:
        if doc.get("stale_days", 0) > WRF_MAX_RUN_AGE_D:
            return "stale", doc
        return "ok", doc
    return ("unavailable", {"error": err}) if err else ("preparing", {})


def _wrf_thread():
    try:
        doc = _build_wrf()
        with _lock:
            _S["wrf"].update(doc=doc, at=time.time(), error=None, building=False)
    except Exception as e:                            # noqa: BLE001 - a missing model is not a board failure
        log.warning("board temp models: PMD WRF unavailable: %s", e)
        with _lock:
            _S["wrf"].update(error=f"{type(e).__name__}: {str(e)[:120]}", building=False,
                             fail_at=time.time())


# ------------------------------------------------------------------ NOAA GEFS (already computed)
def gefs():
    """(state, doc) for GEFS temperatures. Costs one dict read - these numbers are already
    computed for the Weather Report, and the district list is the board's own."""
    from . import gefs_client as gc
    from . import gefs_districts as gd
    try:
        st = gd.district_stats("t2m")
    except (gc.GefsUnavailable, gd.DistrictsUnavailable) as e:
        return "preparing", {"error": str(e)[:120]}
    except Exception as e:                            # noqa: BLE001
        return "unavailable", {"error": f"{type(e).__name__}: {str(e)[:120]}"}
    R = dr.raster()
    idx = {(m.get("name") or "").strip().lower(): i for i, m in enumerate(R["meta"])}
    n = R["n"]
    out = {h: {} for h in HAZARDS}
    dates = (st.get("dates") or [])[:DAYS_AHEAD]
    matched = 0
    for k, day in enumerate(dates):
        cols = {h: [None] * n for h in HAZARDS}
        for row in st.get("districts") or []:
            i = idx.get((row.get("name") or "").strip().lower())
            if i is None:
                continue
            if k == 0:
                matched += 1
            for h in HAZARDS:
                series = row.get(GEFS_FIELD[h]) or []
                if k < len(series) and series[k] is not None:
                    cols[h][i] = round(float(series[k]), 1)
        for h in HAZARDS:
            out[h][day] = cols[h]
    run_day = datetime.strptime(st["run"][:8], "%Y%m%d").date()
    age = (_utc_today() - run_day).days
    doc = {"model": "NOAA GEFS", "run": st["run"], "built_at": time.time(), "stale_days": age,
           "matched": matched, "of": n, **out}
    return ("ok" if age <= GEFS_MAX_RUN_AGE_D else "stale"), doc


# ------------------------------------------------------------------ what the board asks for
MODELS = (("PMD WRF", wrf, "WRFPRS 2 m temperature, about 5.6 km, Pakistan-tuned, roughly 3 days"),
          ("NOAA GEFS", gefs, "ensemble mean 2 m temperature, 0.25-0.5 deg, out to 25 days"))


def grids():
    """{model name: {"doc": doc, "state": state}} for every extra temperature model that is ready.

    Non-blocking: a model still building, stale or down is simply reported and skipped.
    """
    out = {}
    for name, fn, _about in MODELS:
        try:
            state, doc = fn()
        except Exception as e:                        # noqa: BLE001
            log.warning("board temp models: %s failed: %s", name, e)
            state, doc = "unavailable", {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        out[name] = {"state": state, "doc": doc}
    return out


def values(grid, hazard, day):
    """The model's per-district numbers for one hazard and one UTC day, or None."""
    # "ok" only. A stale run is still shown in the Sources tab as stale, but a ten-day-old
    # forecast must not move a confidence figure or draw a line on a chart.
    if not grid or grid.get("state") != "ok":
        return None
    return ((grid.get("doc") or {}).get(hazard) or {}).get(day)
