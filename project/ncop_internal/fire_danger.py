"""
Fire danger for Pakistan: spinning up the FWI moisture codes, then running them forward.

`fire_weather.py` holds the index itself, verified against published reference output. This
module is the part that makes it usable: it supplies the weather, and it solves the problem that
makes fire danger different from every other hazard in the board.

WHY FIRE DANGER CANNOT BE COMPUTED FROM A FORECAST ALONE
The three moisture codes are STATEFUL - each day's value depends on yesterday's. Their memories
are roughly 0.7 days for the Fine Fuel Moisture Code, a couple of weeks for the Duff Moisture
Code, and about 52 days for the Drought Code. So "what is the fire danger on 20 May" depends on
how wet the ground was in March. Starting the codes at their season-default values on the day you
ask produces a Drought Code that is simply wrong, and stays wrong for most of a season.

So the codes are SPUN UP over the recent past from reanalysis, the state is persisted, and each
build advances it by the days that have passed since. The forecast days are then run forward from
that state. This is the same shape as `flood_eo.py`'s persisted `.npz`, and for the same reason.

WHERE THE WEATHER COMES FROM
- Spin-up and the days already past: ERA5-Land hourly reanalysis, which runs about a week behind
  real time and carries 2 m temperature, 2 m dewpoint, 10 m wind components and hourly
  precipitation. Hourly matters: the FWI System is defined on LOCAL NOON weather, and a daily
  mean humidity would be far too high, which would under-read the danger badly.
- The gap between the end of ERA5-Land and today, plus the forecast days: ECMWF IFS.
- A second opinion: NOAA GFS, which publishes temperature, relative humidity, wind and
  precipitation directly. Fire danger is run twice, once from each forecast model, and the
  spread between them is reported rather than hidden - see `consensus()`.

THE GRID, AND WHY NOT DISTRICT AVERAGES
FWI is strongly non-linear, so the index of the average weather is not the average of the index.
The codes are therefore carried per grid cell on the same 0.25 degree ECMWF grid the rest of the
board uses, and only the finished index is aggregated to districts, by the usual rule that a
level must cover at least a tenth of the district. State for the whole country is about 50 KB.

WHAT THIS CANNOT TELL YOU
Everything in `fire_weather.py`'s own caveats still applies - above all that this is fire WEATHER
and not an ignition forecast. Two more belong here. The spin-up means a long gap in ERA5-Land
quietly degrades the Drought Code, so the state records how it was built and how stale it is.
And mixing reanalysis for the past with a forecast for the future puts a seam in the series: the
codes carry a small discontinuity across it, which matters least for the FFMC and most for the DC.
"""

import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
from django.conf import settings

from . import district_reports as dr
from . import fire_weather as fw

log = logging.getLogger(__name__)

PKT = timezone(timedelta(hours=5))
NOON_UTC_HOUR = 7                  # 12:00 Pakistan time, the hour the FWI System is defined on
SPIN_UP_DAYS = 75                  # comfortably past the Drought Code's ~52-day time constant
ERA_CHUNK_DAYS = 15                # days per Earth Engine call, to keep each request modest
FORECAST_DAYS = 5
STATE_VERSION = 1
AREA_SHARE = 0.10
CACHE_S = 6 * 3600
MS_TO_KMH = 3.6                    # FWI wind is in km/h; both models give m/s

_S = {"doc": None, "at": 0.0, "building": False, "error": None}
_lock = threading.Lock()


def _state_path():
    folder = os.path.join(settings.MEDIA_ROOT, "fire")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, f"fwi_state_v{STATE_VERSION}.npz")


def _grid_latitudes():
    """Latitude of every cell of the 0.25 degree ECMWF grid, flattened row-major.

    The day-length term in both the DMC and the DC depends on latitude, and Pakistan straddles
    a band boundary at 30 degrees N, so this cannot be a single national number.
    """
    g = dr._EC
    lats = g["north"] - g["res"] * np.arange(g["rows"], dtype=np.float64)
    return np.repeat(lats[:, None], g["cols"], axis=1).ravel()


def _today():
    return datetime.now(PKT).date()


def _noon(day):
    return datetime(day.year, day.month, day.day, NOON_UTC_HOUR, tzinfo=timezone.utc)


# ------------------------------------------------------------------ weather, per day
def _era_day_images(ee, day):
    """(temp C, rh %, wind km/h, rain mm) for one day from ERA5-Land, at local noon.

    Rain is the 24 hours ENDING at local noon, which is what the FWI System specifies - not the
    calendar day's total.
    """
    col = ee.ImageCollection("ECMWF/ERA5_LAND/HOURLY")
    noon = _noon(day)
    inst = ee.Image(col.filterDate(noon.isoformat(), (noon + timedelta(hours=1)).isoformat()).first())
    t = inst.select("temperature_2m").subtract(273.15)
    td = inst.select("dewpoint_temperature_2m").subtract(273.15)
    u = inst.select("u_component_of_wind_10m")
    v = inst.select("v_component_of_wind_10m")
    rain = (col.filterDate((noon - timedelta(hours=24)).isoformat(), noon.isoformat())
            .select("total_precipitation_hourly").sum().multiply(1000.0))
    return t, _rh(td, t), u.hypot(v).multiply(MS_TO_KMH), rain.max(0)


def _rh(td, t):
    """Relative humidity from dewpoint and temperature, by the Magnus form NCOP already uses."""
    return (td.multiply(17.625).divide(td.add(243.04)).exp()
            .divide(t.multiply(17.625).divide(t.add(243.04)).exp()).multiply(100).min(100))


IFS_FINE_STEP_H = 3            # IFS publishes 3-hourly steps out to 144 h ...
IFS_COARSE_STEP_H = 6          # ... and 6-hourly beyond that
IFS_FINE_LIMIT_H = 144


def _snap_step(h):
    """Nearest published IFS forecast hour.

    Local noon is 07:00 UTC, which from a 12Z run is forecast hour 19 - and IFS has no step at
    19, because they come every three hours. Asking for one returns a null image that fails the
    whole batch, so the hour has to be snapped onto the step grid. The result is at most 90
    minutes away from local noon, which the FWI System's nominal "noon weather" tolerates.
    """
    step = IFS_FINE_STEP_H if h <= IFS_FINE_LIMIT_H else IFS_COARSE_STEP_H
    return int(round(h / step) * step)


def _ifs_day_images(ee, run_dt, day):
    """The same four fields from an IFS run, for a forecast day. Returns None if out of range."""
    col = ee.ImageCollection("ECMWF/NRT_FORECAST/IFS/OPER").filter(
        ee.Filter.eq("creation_time", int(run_dt.timestamp() * 1000)))
    noon = _noon(day)
    h = _snap_step(int(round((noon - run_dt).total_seconds() / 3600)))
    if h <= 0:
        return None
    inst = ee.Image(col.filter(ee.Filter.eq("forecast_hours", h)).first())
    t = inst.select("temperature_2m_sfc")                      # already deg C in this collection
    td = inst.select("dewpoint_temperature_2m_sfc")
    u = inst.select("u_component_of_wind_10m_sfc")
    v = inst.select("v_component_of_wind_10m_sfc")

    def acc(hour):
        if hour <= 0:
            return ee.Image(0)
        im = ee.Image(col.filter(ee.Filter.eq("forecast_hours", int(hour))).first())
        return im.select("total_precipitation_sfc")
    # Rain in the 24 hours ending at noon. On the FIRST forecast day the run itself may not reach
    # back a full 24 hours - a 12Z run only covers 18 of them before the next day's noon - so the
    # window is clipped at the run start. That under-reads rain, which biases the index towards
    # MORE danger rather than less, and it affects only the fast-responding FFMC on one day.
    # `ifs_rain_window_h` on the document records it.
    back = max(h - 24, 0)
    rain = acc(h).subtract(acc(back)).multiply(1000.0).max(0)
    return t, _rh(td, t), u.hypot(v).multiply(MS_TO_KMH), rain


def _gfs_day_images(ee, day):
    """The same four fields from the newest GFS run that reaches this day's local noon.

    GFS publishes relative humidity directly, so no dewpoint conversion is needed here.
    """
    noon = _noon(day)
    sel = ee.ImageCollection("NOAA/GFS0P25").filter(
        ee.Filter.eq("forecast_time", int(noon.timestamp() * 1000)))
    newest = sel.aggregate_max("creation_time")
    run = sel.filter(ee.Filter.eq("creation_time", newest))
    inst = ee.Image(run.first())
    t = inst.select("temperature_2m_above_ground")
    rh = inst.select("relative_humidity_2m_above_ground").min(100)
    u = inst.select("u_component_of_wind_10m_above_ground")
    v = inst.select("v_component_of_wind_10m_above_ground")
    # GFS total_precipitation_surface is accumulated over the run's own window, so the 24-hour
    # total is taken as the difference against the step a day earlier from the same run.
    day_before = int((noon - timedelta(hours=24)).timestamp() * 1000)
    prev = ee.ImageCollection("NOAA/GFS0P25").filter(
        ee.Filter.And(ee.Filter.eq("forecast_time", day_before),
                      ee.Filter.eq("creation_time", newest)))
    rain = ee.Image(ee.Algorithms.If(
        prev.size().gt(0),
        inst.select("total_precipitation_surface").subtract(
            ee.Image(prev.first()).select("total_precipitation_surface")).max(0),
        inst.select("total_precipitation_surface")))
    return t, rh, u.hypot(v).multiply(MS_TO_KMH), ee.Image(rain)


def _read_days(ee, per_day):
    """Pull (temp, rh, wind, rain) grids for a list of day-image tuples, in one call per chunk."""
    out = []
    for i in range(0, len(per_day), ERA_CHUNK_DAYS):
        chunk = per_day[i:i + ERA_CHUNK_DAYS]
        flat = []
        for quad in chunk:
            flat.extend(list(quad))
        grids = dr._compute_stack(ee, [im.toFloat() for im in flat])
        for k in range(len(chunk)):
            out.append(tuple(g.ravel().astype(np.float64) for g in grids[4 * k:4 * k + 4]))
    return out


# ------------------------------------------------------------------ the stateful run
def era_available_days(ee, start, end):
    """The days in [start, end] for which ERA5-Land has published the local-noon hour.

    Asked in ONE call. ERA5-Land runs about a week behind real time, and the lag is not fixed, so
    requesting a day it has not published yet makes Earth Engine fail the whole batch with a null
    image rather than a gap. Listing what exists first is both cheaper than probing day by day
    and the only way to record honestly how far the state actually reached.
    """
    col = (ee.ImageCollection("ECMWF/ERA5_LAND/HOURLY")
           .filterDate(start.isoformat(), (end + timedelta(days=1)).isoformat())
           .filter(ee.Filter.calendarRange(NOON_UTC_HOUR, NOON_UTC_HOUR, "hour")))
    stamps = col.aggregate_array("system:time_start").getInfo() or []
    days = sorted({datetime.fromtimestamp(ms / 1000, timezone.utc).date() for ms in stamps})
    return [d for d in days if start <= d <= end]


def _blank_state(n):
    return {"ffmc": np.full(n, fw.START_FFMC), "dmc": np.full(n, fw.START_DMC),
            "dc": np.full(n, fw.START_DC)}


def _advance(state, weather, day, lat):
    t, rh, wind, rain = weather
    mon = np.full(lat.shape, day.month, np.int64)
    return fw.step(state, t, rh, wind, rain, lat, mon)


def _load_state():
    p = _state_path()
    if not os.path.exists(p):
        return None
    try:
        with np.load(p, allow_pickle=False) as z:
            return {"ffmc": z["ffmc"], "dmc": z["dmc"], "dc": z["dc"],
                    "through": date.fromisoformat(str(z["through"])),
                    "started": date.fromisoformat(str(z["started"])),
                    "cells": int(z["cells"])}
    except Exception:                            # noqa: BLE001 - a corrupt state rebuilds
        log.warning("fire: state file unreadable, will rebuild", exc_info=True)
        return None


def _save_state(state, through, started):
    np.savez_compressed(_state_path(), ffmc=state["ffmc"], dmc=state["dmc"], dc=state["dc"],
                        through=str(through), started=str(started), cells=len(state["ffmc"]))


def build_state(ee, upto=None, spin_days=SPIN_UP_DAYS):
    """Spin the moisture codes up from reanalysis, or advance the saved state to `upto`.

    Returns (state, info). The state is carried per grid cell, not per district.
    """
    lat = _grid_latitudes()
    n = len(lat)
    upto = upto or (_today() - timedelta(days=1))      # ERA5-Land never reaches today
    saved = _load_state()
    if saved and saved["cells"] == n and saved["through"] < upto:
        state = {k: saved[k].copy() for k in ("ffmc", "dmc", "dc")}
        start = saved["through"] + timedelta(days=1)
        started, resumed = saved["started"], True
    else:
        state = _blank_state(n)
        start = upto - timedelta(days=spin_days)
        started, resumed = start, False
    if saved and saved["cells"] == n and saved["through"] >= upto:
        return ({k: saved[k].copy() for k in ("ffmc", "dmc", "dc")},
                {"through": saved["through"], "started": saved["started"], "days_run": 0,
                 "resumed": True, "cells": n})

    days = era_available_days(ee, start, upto)
    if not days:
        # No NEW reanalysis days. That is the normal case on a second build the same day, and the
        # saved state is still good - so the date it reached must be reported, not None. Reporting
        # None here silently disabled the GFS bridge, leaving the moisture codes a week stale while
        # the document claimed a successful build.
        through = saved["through"] if saved and saved["cells"] == n else None
        return state, {"through": through, "started": started, "days_run": 0,
                       "resumed": resumed, "cells": n,
                       "era_lag_days": (_today() - through).days if through else None,
                       "note": "no new ERA5-Land day since the saved state"}
    # A hole in the middle is reported rather than skipped silently: a missing day leaves the
    # codes un-dried for 24 hours, which the Drought Code carries for weeks.
    span = (days[-1] - days[0]).days + 1
    gaps = span - len(days)

    weather = _read_days(ee, [_era_day_images(ee, d) for d in days])
    ran = 0
    for d, w in zip(days, weather):
        if not np.isfinite(w[0]).any():
            gaps += 1
            continue
        out = _advance(state, w, d, lat)
        state = {k: out[k] for k in ("ffmc", "dmc", "dc")}
        ran += 1
    _save_state(state, days[-1], started)
    return state, {"through": days[-1], "started": started, "days_run": ran,
                   "resumed": resumed, "gap_days": gaps, "cells": n,
                   "era_lag_days": (_today() - days[-1]).days}


# ---- burnable fuel ---------------------------------------------------------------------------
# The Fire Weather Index says nothing about whether there is anything to burn, and over a desert
# that is not a detail - it is the difference between a useful hazard and one that cries wolf all
# winter. The Drought Code climbs without limit where it does not rain, so on the first full run
# of this module the hyper-arid west of Balochistan came out at the very top of the national
# scale: Washuk at 57.9 and Chagai at 56.3, both in the "extreme" class, in December, over ground
# that is bare rock and sand. The index was behaving exactly as designed; it was being asked a
# question it cannot answer.
#
# So fire danger is reported only where there is fuel. The burnable fraction of each 0.25 degree
# cell is measured once from ESA WorldCover (2021) - the same land cover NCOP's flood model already
# uses - counting tree cover, shrubland, grassland, cropland, herbaceous wetland and mangrove as
# burnable, and bare or sparse ground, built-up land, snow, ice, water and moss as not. Cropland
# counts: post-harvest stubble burning is one of the commonest fire types in Pakistan.
WORLDCOVER = "ESA/WorldCover/v200/2021"
FUEL_CLASSES = (10, 20, 30, 40, 90, 95)     # tree, shrub, grass, crop, herbaceous wetland, mangrove
FUEL_MIN = 0.10                             # under a tenth burnable: no fire danger is reported
FUEL_VERSION = 1


def _fuel_path():
    folder = os.path.join(settings.MEDIA_ROOT, "fire")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, f"fuel_fraction_v{FUEL_VERSION}.npz")


def fuel_fraction(ee=None):
    """Burnable fraction of every grid cell, 0..1. Static, so measured once and cached."""
    p = _fuel_path()
    if os.path.exists(p):
        try:
            with np.load(p, allow_pickle=False) as z:
                arr = z["fuel"]
            if len(arr) == dr._EC["rows"] * dr._EC["cols"]:
                return arr
        except Exception:                    # noqa: BLE001 - a corrupt cache is rebuilt
            log.warning("fire: fuel cache unreadable, rebuilding", exc_info=True)
    if ee is None:
        from . import ews_layers as ews
        ee = ews._ee()
    lc = ee.Image(WORLDCOVER).select("Map")
    burnable = lc.remap(list(FUEL_CLASSES), [1] * len(FUEL_CLASSES), 0).rename("fuel")
    # reduceResolution averages the burnable mask up to the 0.25 degree grid, giving a fraction.
    #
    # bestEffort is not optional here. A 0.25 degree cell is about 27.8 km across, so averaging
    # straight from 10 m would need roughly nine million input pixels per output pixel against
    # Earth Engine's hard limit of 65535 - the first attempt failed with exactly that message.
    # bestEffort lets Earth Engine read a coarser level of WorldCover's own image pyramid instead,
    # about 160 m, which keeps the count near 30000. That is a real approximation, so it was
    # measured rather than assumed: against the fraction computed at the native 10 m over five
    # test boxes spanning forest, cropland, desert and glacier, the 160 m answer was within 0.03
    # everywhere (Murree 0.984, Punjab cropland 0.516 vs 0.544, Thar 0.784 vs 0.770, Karakoram
    # 0.036 vs 0.039, Chagai 0.000 vs 0.000). Far inside the 0.10 threshold it is compared against.
    coarse = burnable.reduceResolution(
        ee.Reducer.mean(), bestEffort=True, maxPixels=65535).reproject(
        crs="EPSG:4326", scale=dr._EC["res"] * 111320.0)
    grid = dr._compute_stack(ee, [coarse.toFloat()])[0]
    # Anything that is not a clean fraction becomes "no fuel". Pixels Earth Engine has masked -
    # the sea, and land outside WorldCover's footprint - do not come back as NaN here but as a
    # float sentinel, and on the first run those made the array's mean read as -inf. Zero is the
    # safe direction to resolve them in: a cell with no fuel reports no fire danger, rather than
    # reporting danger on the strength of a number that means nothing.
    arr = grid.ravel().astype(np.float32)
    arr = np.where(np.isfinite(arr) & (arr >= 0.0) & (arr <= 1.0), arr, 0.0).astype(np.float32)
    np.savez_compressed(p, fuel=arr)
    return arr


# ---- climatological calibration -------------------------------------------------------------
# The Fire Weather Index has no natural zero and no natural top. The class edges NCOP reports
# (5.2 / 11.2 / 21.3 / 38 / 50 / 70) are EFFIS's, fitted to European fire history, and on the
# first validation run against Pakistan's own fire season they turned out not to transfer: over
# May and June 2022, 54% of all reported district-days landed in the top class, and the index
# separated days with a fire detection from days without one at an AUC of 0.551 - which is
# essentially no skill. Restricted to districts with real tree cover it scored 0.730, so the
# index itself is sound; what fails is the assumption that an absolute FWI means the same thing
# in Tharparkar as in Lisbon. Ranking each cell against its OWN record for the same month lifted
# the national figure to 0.640 on the same days.
#
# So the danger level is set from where today's index sits in that cell's own distribution for
# this calendar month, built from ten years of ERA5-Land, and the absolute index and its EFFIS
# class are still reported as the number behind it. This is the standard percentile calibration
# used wherever the FWI is moved outside the fuels it was fitted on.
CLIM_VERSION = 1
CLIM_PCT = (50.0, 75.0, 90.0, 95.0, 98.0)
CLIM_YEARS = (2015, 2024)
CLIM_MIN_DAYS = 30             # a month with less than this many days is left uncalibrated
# 2022 is held out of the shipped climatology, not only of the test run. It is the year the
# classing was scored on, and leaving it out means the calibration in production is exactly the
# one those numbers describe. Nine years against ten changes a monthly 95th percentile very
# little; being able to state the validation without an asterisk is worth more.
CLIM_HOLDOUT = (2022,)


def _clim_path():
    folder = os.path.join(settings.MEDIA_ROOT, "fire")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, f"fwi_climatology_v{CLIM_VERSION}.npz")


def climatology():
    """(12, len(CLIM_PCT), cells) FWI breakpoints per month, or None if not built yet."""
    p = _clim_path()
    if not os.path.exists(p):
        return None
    try:
        with np.load(p, allow_pickle=False) as z:
            br = z["breaks"]
        if br.shape == (12, len(CLIM_PCT), dr._EC["rows"] * dr._EC["cols"]):
            return br
        log.warning("fire: climatology has shape %s, ignoring it", br.shape)
    except Exception:                            # noqa: BLE001 - a corrupt cache is ignored
        log.warning("fire: climatology unreadable", exc_info=True)
    return None


def _calibration_doc(breaks):
    """What the board and the method catalogue need to say about how the level was set."""
    if breaks is None:
        return {"kind": "absolute", "note": "no local climatology built yet; the level comes from "
                                            "the European EFFIS class edges, which over-warn here"}
    p = _clim_path()
    out = {"kind": "climatological", "percentiles": list(CLIM_PCT),
           "gate_fwi": REL_GATE_FWI, "years": list(CLIM_YEARS), "held_out": list(CLIM_HOLDOUT),
           "cells_calibrated": int(np.isfinite(breaks[:, 0, :]).all(axis=0).sum()),
           "cells": int(breaks.shape[2])}
    try:
        with np.load(p, allow_pickle=False) as z:
            out["days"] = int(len(z["days"]))
    except Exception:                            # noqa: BLE001 - the count is nice, not needed
        pass
    return out


def relative_levels(fwi_cells, month, breaks):
    """Per-cell danger level 0..4 from the cell's own monthly distribution; -1 where uncalibrated.

    p50 -> 1, p75 -> 2, p90 -> 3, p95 -> 4. The p98 breakpoint is kept in the file for reporting
    ("drier than all but two days in a hundred") but does not add a level: five levels is what
    the board's colours and the rest of the hazards use.
    """
    f = np.asarray(fwi_cells, np.float64)
    b = np.asarray(breaks)[month - 1]
    lv = np.zeros(f.shape, np.int16)
    for k in range(4):
        lv = np.where(np.isfinite(b[k]) & np.isfinite(f) & (f >= b[k]), k + 1, lv)
    return np.where(np.isfinite(b[0]) & np.isfinite(f), lv, -1).astype(np.int16)


def build_climatology(ee=None, exclude_years=CLIM_HOLDOUT, start=None, end=None,
                      log_to=None):
    """Step the codes through ten years of ERA5-Land and store the per-cell monthly breakpoints.

    Run once, offline - it reads about 3650 days and takes some minutes. `exclude_years` is how
    the validation run holds a year out so the scoring does not grade the index on its own
    training data.
    """
    from . import ews_layers as ews
    ee = ee or ews._ee()
    say = log_to or (lambda m: log.info("fire climatology: %s", m))
    lat = _grid_latitudes()
    n = dr._EC["rows"] * dr._EC["cols"]
    start = start or date(CLIM_YEARS[0], 1, 1)
    end = end or date(CLIM_YEARS[1], 12, 31)
    days = era_available_days(ee, start, end)
    say(f"{len(days)} ERA5-Land days, {days[0]}..{days[-1]}")
    state = _blank_state(n)
    fwi = np.empty((len(days), n), np.float32)
    kept = []
    for i in range(0, len(days), ERA_CHUNK_DAYS):
        chunk = days[i:i + ERA_CHUNK_DAYS]
        for d, w in zip(chunk, _read_days(ee, [_era_day_images(ee, d) for d in chunk])):
            if not np.isfinite(w[0]).any():
                say(f"gap at {d}")
                continue
            out = _advance(state, w, d, lat)
            state = {k: out[k] for k in ("ffmc", "dmc", "dc")}
            fwi[len(kept)] = out["fwi"].astype(np.float32)
            kept.append(d)
    fwi = fwi[:len(kept)]
    months = np.array([d.month for d in kept])
    years = np.array([d.year for d in kept])
    use = ~np.isin(years, list(exclude_years))
    br = np.full((12, len(CLIM_PCT), n), np.nan, np.float32)
    for m in range(1, 13):
        sel = use & (months == m)
        if sel.sum() >= CLIM_MIN_DAYS:
            br[m - 1] = np.nanpercentile(fwi[sel], CLIM_PCT, axis=0).astype(np.float32)
        else:
            say(f"month {m}: only {int(sel.sum())} days, left uncalibrated")
    np.savez_compressed(_clim_path(), breaks=br, pct=np.array(CLIM_PCT, np.float32),
                        years=np.array(sorted({d.year for d in kept}), np.int16),
                        excluded=np.array(sorted(exclude_years), np.int16),
                        days=np.array([str(d) for d in kept]))
    say(f"saved {len(kept)} days to {_clim_path()}")
    return br, {"days": len(kept), "excluded": sorted(exclude_years),
                "from": kept[0].isoformat(), "to": kept[-1].isoformat()}

# ---- turning the index into a level -----------------------------------------------------------
# Four candidate classings were scored against MODIS FIRMS fire detections over May and June
# 2022, a year deliberately left out of the climatology so the scoring was not grading the index
# on its own training data. Per district-day, over the 163 districts:
#
#   A  absolute EFFIS classes          AUC 0.754 all / 0.730 forest   level 3+ on 66% of days
#   B  percentile of own climatology    AUC 0.697 / 0.776             level 3+ on 39% of days
#   C  percentile, gated by 'moderate'  AUC 0.725 / 0.791             level 3+ on 36% of days
#   D  percentile, upper bands only     AUC 0.645 / 0.732             level 3+ on 28% of days
#
# A has the best national figure and is still the wrong answer. It sits at level 3 or above on
# two district-days out of three, which is not a warning, and its fire rate is NOT monotonic:
# 1.8%, 8.2%, 21.0%, 26.0%, then back DOWN to 18.0% at the top. A scale whose top class is less
# dangerous than the one below it cannot be put in front of a control room.
#
# C is monotonic at every step - 5.4%, 9.2%, 15.9%, 21.2%, 28.5% - and on forest ground, which is
# the fuel the FWI was built for, it reaches 0.791: the figure the global-use review reports for
# a country-calibrated index, against 0.69 for the raw one. It is the classing used.
#
# What C costs, said plainly: at level 3 and above it catches 63% of district-days that had a
# fire, where A catches 83%. A buys that by alarming two days in three.
REL_GATE_FWI = fw.EFFIS_CLASSES[2][0]      # 21.3, the EFFIS 'moderate' edge
REL_WORDS = {
    1: "drier than half the {month}s on record here",
    2: "drier than three {month}s in four here",
    3: "drier than nine {month}s in ten here",
    4: "drier than nineteen {month}s in twenty here",
}


def level_cells(fwi_cells, month, breaks=None):
    """Per-cell danger level: where the index sits in this cell's own record for this month.

    Below the EFFIS 'moderate' edge the level is held at 1 whatever the percentile says. An
    unusually dry January in a wet northern valley is worth noting, but the fuel there is still
    too damp to carry fire far, and calling that level 4 would spend the top of the scale on a
    day nothing can happen. With no climatology built yet this falls back to the absolute EFFIS
    classes, which is what NCOP did before the calibration and is still better than nothing.
    """
    if breaks is None:
        return fw.danger_levels(fwi_cells)
    rel = relative_levels(fwi_cells, month, breaks)
    f = np.asarray(fwi_cells, np.float64)
    gated = np.where(f >= REL_GATE_FWI, rel, np.minimum(rel, 1))
    return np.where(rel < 0, -1, gated).astype(np.int16)

def _district_levels(fwi_cells, fuel=None, level_cells=None):
    """District level and representative FWI, by the usual 10% area rule, over burnable ground only.

    `level_cells` is the per-cell danger level when it has already been worked out elsewhere -
    which is the case for the climatological classing, because each cell is compared against its
    own breakpoints. Without it the level comes from the absolute EFFIS class edges.

    A district with no burnable ground at all comes back at level -1, not level 0: the index has
    nothing to say there, and saying "no danger" would be a claim it has not earned.
    """
    g = dr._EC
    idx = dr.cell_index(g["west"], g["north"], g["res"], -g["res"], g["cols"], g["rows"])
    cells = np.asarray(fwi_cells, np.float64).copy()
    keep = None if fuel is None else (np.asarray(fuel) >= FUEL_MIN)
    if keep is not None:
        # Not a weighting - a mask. Where there is no fuel there is no fire danger to report, and
        # a masked cell reads as missing rather than as zero danger.
        cells = np.where(keep, cells, np.nan)
    v = dr.pixel_values(cells.reshape(g["rows"], g["cols"]).astype(np.float32), idx)
    if level_cells is None:
        level_px = fw.danger_levels(v)
    else:
        lc = np.asarray(level_cells, np.float64).copy()
        if keep is not None:
            lc = np.where(keep, lc, -1.0)
        px = dr.pixel_values(lc.reshape(g["rows"], g["cols"]).astype(np.float32), idx)
        level_px = np.where(np.isfinite(px), np.rint(px), -1).astype(np.int16)
        level_px = np.where(np.isfinite(v), level_px, -1).astype(np.int16)
    share = dr.district_level_share(level_px, 5)
    cum = np.cumsum(share[:, ::-1], axis=1)[:, ::-1]
    R = dr.raster()
    reported = np.add.reduceat((level_px >= 0).astype(np.int32), R["starts"]) > 0
    lvl = np.where(reported, 0, -1).astype(np.int16)
    for k in range(1, 5):
        lvl = np.where(reported & (cum[:, k] >= AREA_SHARE), k, lvl).astype(np.int16)
    ok = np.isfinite(v)
    mx = np.fmax.reduceat(np.where(ok, v, np.nan), R["starts"])
    mean, _m, cover = dr.district_mean_max(v)
    return lvl, mean, mx, cum, cover


# ------------------------------------------------------------------ bridging and forecasting
# ERA5-Land runs about a week behind, so between the end of the persisted state and today there
# is a gap that has to be filled or the moisture codes arrive at today's forecast a week stale -
# which the Drought Code would then carry for most of a season. GFS is used for the gap because
# its past runs stay queryable in Earth Engine, where IFS keeps only the current ones.
#
# Only the ERA5-Land part of the state is persisted. The gap is recomputed every build, because
# GFS revises its own recent past and a persisted bridge would quietly accumulate that drift.
def bridge_to_today(ee, state, through, upto=None):
    """Advance an ERA5-based state across the reanalysis gap using GFS. Not persisted."""
    lat = _grid_latitudes()
    upto = upto or (_today() - timedelta(days=1))
    if through is None or through >= upto:
        return state, {"days": 0}
    days = []
    d = through + timedelta(days=1)
    while d <= upto:
        days.append(d)
        d += timedelta(days=1)
    try:
        weather = _read_days(ee, [_gfs_day_images(ee, x) for x in days])
    except Exception as e:                       # noqa: BLE001
        log.warning("fire: GFS bridge failed, state stays at the reanalysis end", exc_info=True)
        return state, {"days": 0, "error": f"{type(e).__name__}: {str(e)[:120]}"}
    ran = 0
    for x, w in zip(days, weather):
        if not np.isfinite(w[0]).any():
            continue
        out = _advance(state, w, x, lat)
        state = {k: out[k] for k in ("ffmc", "dmc", "dc")}
        ran += 1
    return state, {"days": ran, "from": days[0].isoformat(), "to": days[-1].isoformat()}


def run_forward(ee, state, days, source, run_dt=None):
    """Run the codes forward over forecast days from one model. Returns {day: components}."""
    lat = _grid_latitudes()
    quads, used = [], []
    for d in days:
        q = _ifs_day_images(ee, run_dt, d) if source == "ifs" else _gfs_day_images(ee, d)
        if q is None:
            continue
        quads.append(q)
        used.append(d)
    if not quads:
        return {}, state
    weather = _read_days(ee, quads)
    out, cur = {}, dict(state)
    for d, w in zip(used, weather):
        if not np.isfinite(w[0]).any():
            continue
        got = _advance(cur, w, d, lat)
        cur = {k: got[k] for k in ("ffmc", "dmc", "dc")}
        out[d.isoformat()] = got
    return out, cur


def _build():
    from . import ews_layers as ews
    ee = ews._ee()
    fuel = fuel_fraction(ee)
    clim = climatology()
    state, info = build_state(ee)
    bridged, bridge = bridge_to_today(ee, state, info.get("through"))
    start = _today()
    days = [start + timedelta(days=k) for k in range(FORECAST_DAYS)]
    run_dt, _ = ews.ifs_run(ee)
    first_h = _snap_step(int(round((_noon(days[0]) - run_dt).total_seconds() / 3600)))
    ifs, _end = run_forward(ee, bridged, days, "ifs", run_dt)
    gfs, gfs_err = {}, None
    try:
        gfs, _g = run_forward(ee, bridged, days, "gfs")
    except Exception as e:                       # noqa: BLE001
        gfs_err = f"{type(e).__name__}: {str(e)[:120]}"
        log.warning("fire: GFS forecast unavailable", exc_info=True)
    if not ifs:
        raise RuntimeError("no IFS forecast day reached local noon")

    dates = {}
    for day in sorted(ifs):
        comp = ifs[day]
        month = date.fromisoformat(day).month
        lvl, mean, mx, cum, cover = _district_levels(
            comp["fwi"], fuel, level_cells(comp["fwi"], month, clim))
        rec = {"level": [int(x) for x in lvl],
               "fwi_mean": [None if not np.isfinite(x) else round(float(x), 1) for x in mean],
               "fwi_max": [None if not np.isfinite(x) else round(float(x), 1) for x in mx],
               # The share of the district standing at its OWN level, not at a fixed one: with
               # the level set by percentile, "the area at level 2" no longer means one thing.
               "area_pct": [int(round(100 * cum[j, max(int(lvl[j]), 1)])) if lvl[j] >= 0 else 0
                            for j in range(len(lvl))],
               "class": [fw.danger_class(x) if np.isfinite(x) else None for x in mx],
               # Share of the district with enough burnable cover for the index to mean anything.
               "fuelled": [round(float(x), 3) for x in cover],
               "month": month}
        # The second model is reported as a spread, not merged away: where the two disagree by a
        # whole danger class, the room should know the number is soft.
        if day in gfs:
            g_lvl, _gm, g_mx, _gc, _gcov = _district_levels(
                gfs[day]["fwi"], fuel, level_cells(gfs[day]["fwi"], month, clim))
            rec["gfs_level"] = [int(x) for x in g_lvl]
            rec["gfs_fwi_max"] = [None if not np.isfinite(x) else round(float(x), 1) for x in g_mx]
            rec["agree"] = [bool(a == b) for a, b in zip(rec["level"], rec["gfs_level"])]
        dates[day] = rec
    codes = {k: [round(float(np.nanmean(bridged[k])), 1),
                 round(float(np.nanmax(bridged[k])), 1)] for k in ("ffmc", "dmc", "dc")}
    return {"run": run_dt.isoformat(), "dates": dates, "codes_mean_max": codes,
            "ifs_rain_window_h": min(24, first_h), "ifs_first_step_h": first_h,
            "spin_up": {k: (v.isoformat() if isinstance(v, date) else v) for k, v in info.items()},
            "bridge": bridge, "gfs_error": gfs_err, "has_gfs": bool(gfs),
            "classes": {name: edge for edge, name in fw.EFFIS_CLASSES},
            "calibration": _calibration_doc(clim),
            "fuel": {"min_fraction": FUEL_MIN, "source": WORLDCOVER,
                     "cells_with_fuel": int((fuel >= FUEL_MIN).sum()), "cells": int(len(fuel))}}


def status(wait=False):
    """(state, doc). Cached for six hours: the moisture codes move with the day, not the hour."""
    now = time.time()
    with _lock:
        doc, at = _S["doc"], _S["at"]
        if doc and now - at < CACHE_S:
            return "ok", doc
        if _S["building"] and not wait:
            return ("ok", doc) if doc else ("preparing", {"error": "building"})
        _S["building"] = True
    try:
        fresh = _build()
        with _lock:
            _S.update(doc=fresh, at=time.time(), error=None)
        return "ok", fresh
    except Exception as e:                       # noqa: BLE001
        msg = f"{type(e).__name__}: {str(e)[:150]}"
        log.warning("fire danger build failed: %s", msg)
        with _lock:
            _S["error"] = msg
        if _S["doc"]:
            return "stale", _S["doc"]
        return "unavailable", {"error": msg}
    finally:
        with _lock:
            _S["building"] = False


# ---- validation ------------------------------------------------------------------------------
# Kept in the module rather than in a scratch script, because the numbers in the method catalogue
# are measurements and anyone who changes the classing has to be able to re-measure them. Not
# called by the board: it reads two months of reanalysis and two months of satellite detections.
VALIDATE_WINDOW = (date(2022, 5, 1), date(2022, 6, 30))
FIRMS = "FIRMS"
FIRMS_MIN_CONF = 50            # per cent, the usual floor for treating a detection as real


def _firms_day(ee, day, proj):
    """A 0.25 degree grid of "was any 1 km pixel in this cell detected burning today"."""
    c = ee.ImageCollection(FIRMS).filterDate(day.isoformat(),
                                             (day + timedelta(days=1)).isoformat())
    im = ee.Image(ee.Algorithms.If(c.size().gt(0), c.select(["T21", "confidence"]).max(),
                  ee.Image.constant([0, 0]).rename(["T21", "confidence"])))
    hot = (im.select("T21").updateMask(im.select("confidence").gte(FIRMS_MIN_CONF))
           .gt(0).unmask(0).setDefaultProjection(proj))
    return hot.reduceResolution(ee.Reducer.max(), bestEffort=True, maxPixels=65535).reproject(
        crs="EPSG:4326", scale=dr._EC["res"] * 111320.0)


def validate(ee=None, window=None, spin_days=None):
    """Score the danger level against observed fires. Returns the contingency table and the AUC.

    The window defaults to May and June 2022, Pakistan's worst recent fire season, which is the
    year `CLIM_HOLDOUT` keeps out of the climatology - so this is not grading the index on its
    own training data.
    """
    from . import ews_layers as ews
    ee = ee or ews._ee()
    t0, t1 = window or VALIDATE_WINDOW
    spin = spin_days or SPIN_UP_DAYS
    g = dr._EC
    n = g["rows"] * g["cols"]
    lat = _grid_latitudes()
    fuel = fuel_fraction(ee)
    clim = climatology()
    idx = dr.cell_index(g["west"], g["north"], g["res"], -g["res"], g["cols"], g["rows"])
    R = dr.raster()

    days = era_available_days(ee, t0 - timedelta(days=spin), t1)
    state = _blank_state(n)
    levels, days_used = [], []
    for i in range(0, len(days), ERA_CHUNK_DAYS):
        chunk = days[i:i + ERA_CHUNK_DAYS]
        for d, w in zip(chunk, _read_days(ee, [_era_day_images(ee, d) for d in chunk])):
            if not np.isfinite(w[0]).any():
                continue
            out = _advance(state, w, d, lat)
            state = {k: out[k] for k in ("ffmc", "dmc", "dc")}
            if d < t0:
                continue                         # still spinning the moisture codes up
            lv, _mean, _mx, _cum, _cov = _district_levels(
                out["fwi"], fuel, level_cells(out["fwi"], d.month, clim))
            levels.append(lv)
            days_used.append(d)
    lvl = np.array(levels)

    proj = ee.Image(ee.ImageCollection(FIRMS).first()).select("T21").projection()
    obs = []
    for i in range(0, len(days_used), ERA_CHUNK_DAYS):
        chunk = days_used[i:i + ERA_CHUNK_DAYS]
        for grid in dr._compute_stack(ee, [_firms_day(ee, d, proj).toFloat() for d in chunk]):
            v = dr.pixel_values(grid.astype(np.float32), idx)
            mx = np.fmax.reduceat(np.where(np.isfinite(v), v, np.nan), R["starts"])
            obs.append(np.nan_to_num(mx, nan=0.0) > 0.5)
    obs = np.array(obs)

    rep = lvl >= 0
    table = []
    for k in range(5):
        m = rep & (lvl == k)
        table.append({"level": k, "district_days": int(m.sum()),
                      "with_fire": int((obs & m).sum()),
                      "fire_rate": round(float((obs & m).sum() / m.sum()), 4) if m.sum() else None})
    score = np.where(rep, lvl, np.nan).astype(np.float64)
    a = score[rep & obs]
    b = score[rep & ~obs]
    r = np.argsort(np.argsort(np.concatenate([a, b]))) + 1
    auc = (r[:len(a)].sum() - len(a) * (len(a) + 1) / 2) / (len(a) * len(b))
    hi = rep & (lvl >= 3)
    rates = [t["fire_rate"] for t in table if t["fire_rate"] is not None]
    return {"window": [t0.isoformat(), t1.isoformat()], "days": len(days_used),
            "district_days": int(rep.sum()), "fire_district_days": int((obs & rep).sum()),
            "auc": round(float(auc), 3), "table": table,
            "monotonic": all(x <= y for x, y in zip(rates, rates[1:])),
            "warning_share": round(float(hi.sum() / max(rep.sum(), 1)), 3),
            "warning_recall": round(float((obs & hi).sum() / max((obs & rep).sum(), 1)), 3),
            "calibration": _calibration_doc(clim)}
