"""Early-warning data layers drawn straight from Earth Engine (sidebar layers, Nov 2026).

New open datasets that NCOP did not show before, one map layer each:

  heat_index_fc     ECMWF IFS open forecast  - daily peak heat index, next 7 days   (time slider)
  ecmwf_temperature_850hPa  ECMWF IFS open forecast - temperature at 850 hPa, every 12 h,
                    South & Southeast Asia (GEFS window)                        (time slider)
                    Replaces the ecCharts WMS layer: ECMWF disabled its shared
                    "token=public" (403 "Access token disabled", Nov 2026). The open
                    GRIB files use CCSDS packing that NCOP's GDAL 3.4 cannot read, so
                    the same runs are read from Earth Engine's copy.
  viirs_fires       NOAA-20 VIIRS 375 m      - active fires, last 10 days            (time slider)
  s5p_no2           Sentinel-5P TROPOMI      - NO2 in the air column, last 10 days   (time slider)
  s5p_aerosol       Sentinel-5P TROPOMI      - smoke and dust (aerosol index), 10 d  (time slider)
  smap_rootzone     SMAP L4                  - how wet the root zone is, latest day  (on/off)
  rain_vs_normal    CHIRPS v3 pentads        - last 90 days of rain vs 2001-2020     (on/off)
  vegetation_cond   MODIS NDVI               - vegetation condition index, latest    (on/off)
  open_buildings    Google Open Buildings v3 - building footprints (zoom 12+)        (on/off)

Only layers whose days really follow on from each other get the time slider;
slow-changing ones are a single "latest" map.

Light on the server: nothing is computed until someone switches a layer on.
- Slider layers: Earth Engine renders each day once as one small PNG
  (web-mercator, 64-colour palette, like the GEFS frames), saved under
  media/ews_layers/ and served as plain media files (nginx in production);
  finished observation days and unchanged forecast runs are never fetched again. The browser
  then needs no live Earth Engine tiles, which failed with 503s when a
  slider asked for 7-10 days of tiles at once.
- On/off layers: Earth Engine draws the tiles; the server only hands out the
  tile address (getMapId) through a redirect and keeps it for CACHE_S.
A per-layer lock stops two users building the same layer at once.
"""
import io
import logging
import math
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import requests
from PIL import Image
from django.conf import settings
from django.http import HttpResponseRedirect, JsonResponse
from django.views import View

log = logging.getLogger(__name__)

# Pakistan plus its neighbours whose fires and smoke blow in (Indian Punjab/Haryana, eastern Afghanistan).
REGION = [60.0, 23.0, 80.0, 37.5]
# South & Southeast Asia, the same window as the GEFS outlook (gefs_client.REGION).
SOUTH_ASIA = [44.0, -11.0, 141.0, 40.0]
PAKISTAN = [60.8, 23.6, 77.9, 37.1]
CACHE_S = 2 * 3600          # Earth Engine tile addresses stay valid well beyond this
FAIL_S = 120                # after a failure, wait this long before asking Earth Engine again
WORKERS = 4                 # parallel Earth Engine requests when building a slider
FRAME_WIDTH = 1600          # px across REGION (about 1.2 km a pixel), for 375 m fires; heat uses 1100 across PAKISTAN
S5P_WIDTH = 800             # Sentinel-5P pixels are about 5 km; 2.5 km frames keep each day near 250 KB, not 1 MB

# Heat index classes (deg C): cool shades for "no heat stress", then the four NOAA heat-stress classes from 27.
HEAT_BOUNDS = [0, 10, 20, 27, 32, 41, 54]
HEAT_COLORS = ["#4575b4", "#91bfdb", "#d4ecf2", "#cfe8b0", "#ffe873", "#ffb000", "#f2541b", "#a50026"]

FIRE_COLORS = ["#fff27a", "#ffb000", "#ff5a00", "#d40000", "#7a0000"]      # by fire radiative power, MW
FIRE_BOUNDS = [5, 15, 40, 100]
NO2_COLORS = ["#2c7bb6", "#5fb3cf", "#abd9e9", "#ffffbf", "#fdae61", "#f46d43", "#d73027", "#8b0026"]
NO2_RANGE = [20, 150]       # micromol per m2, tropospheric column (Punjab cities reach 120-150 in winter)
AER_COLORS = ["#fde0c5", "#facba6", "#f8b58b", "#f59e72", "#f2855d", "#ef6a4c", "#eb4a40", "#8b1a1a"]
AER_RANGE = [0.5, 4.0]
WET_COLORS = ["#8c510a", "#bf812d", "#dfc27d", "#f6e8c3", "#c7eae5", "#80cdc1", "#35978f", "#01665e"]
RAIN_BOUNDS = [25, 50, 75, 125, 200]
RAIN_COLORS = ["#8c2d04", "#d94801", "#fdae6b", "#f0f0f0", "#6baed6", "#08519c"]
RAIN_LABELS = ["Under 25% of normal", "25-50%", "50-75%", "75-125% (near normal)", "125-200%", "Over 200%"]
VCI_BOUNDS = [0.1, 0.2, 0.35, 0.5]
VCI_COLORS = ["#67000d", "#cb181d", "#fb6a4a", "#fcbba1"]
VCI_LABELS = ["Extreme stress (VCI < 0.1)", "Severe (0.1-0.2)", "Moderate (0.2-0.35)", "Mild (0.35-0.5)"]

# Rothfusz regression (deg F, % RH), as used by NOAA's heat index calculator.
_ROTHFUSZ = [-42.379, 2.04901523, 10.14333127, -0.22475541, -6.83783e-3, -5.481717e-2, 1.22874e-3, 8.5282e-4, -1.99e-6]


def heat_index_c(t_c, rh):
    """Heat index in deg C from air temperature (deg C) and relative humidity (%). Plain Python, for tests."""
    f = t_c * 9 / 5 + 32
    simple = 0.5 * (f + 61 + (f - 68) * 1.2 + rh * 0.094)
    if (simple + f) / 2 < 80:
        hi = simple
    else:
        c = _ROTHFUSZ
        hi = (c[0] + c[1] * f + c[2] * rh + c[3] * f * rh + c[4] * f * f + c[5] * rh * rh
              + c[6] * f * f * rh + c[7] * f * rh * rh + c[8] * f * f * rh * rh)
    return (hi - 32) * 5 / 9


def rh_from_dewpoint(t_c, td_c):
    """Relative humidity (%) from temperature and dew point, Magnus formula."""
    return 100 * math.exp(17.625 * td_c / (243.04 + td_c)) / math.exp(17.625 * t_c / (243.04 + t_c))

# --------------------------------------------------------------- wet bulb
# Why a SECOND heat number at all. The heat index is the Rothfusz regression, which models
# how hot air FEELS in shade and light wind. It is not a limit of survivability, and the
# accuracy tab used to say exactly that - its heat lane ended "it says nothing about humidity
# extremes outside the regression's fitted range" until this was added, and that sentence has
# now been replaced by one naming what the wet bulb does and does not fix. The South Asian
# mortality literature is built on WET-BULB
# temperature instead, because that is the temperature sweat can actually reach: once the
# wet bulb passes skin temperature, evaporation stops cooling a body at all, and no amount
# of shade, water or acclimatisation changes that. So the two numbers answer two different
# questions and NCOP now carries both.
#
# STULL_LIMIT is the formula's own fitted ceiling, and it matters here more than it would
# anywhere else on Earth: Pakistani dry-bulb temperatures in Sindh and Balochistan go past
# 50 degC, so in exactly the heat that matters most the value is an extrapolation. It is
# published rather than hidden, and the card says so.
STULL_LIMIT = (-20.0, 50.0)      # Stull (2011) fitted range for AIR temperature, deg C
STULL_RH = (5.0, 99.0)           # and for relative humidity, %


def wet_bulb_c(t_c, rh):
    """Wet-bulb temperature (deg C) from air temperature (deg C) and relative humidity (%).

    Stull (2011), J. Appl. Meteorol. Climatol. 50:2267-2269, doi:10.1175/JAMC-D-11-0143.1 -
    an empirical fit to the psychrometric solution, mean absolute error under 0.3 degC and
    errors from -1.0 to +0.65 degC across its fitted range, at 101.325 kPa.

    Two guards, both physical rather than cosmetic. RH is clamped into the fitted range
    because the fit returns a wet bulb slightly ABOVE the dry bulb as RH approaches 100%,
    which is impossible. And the result is capped at the air temperature, because the wet
    bulb cannot exceed it: saturated air has a wet bulb equal to its dry bulb.

    Checked 31 Dec 2026 against an independent iterative solution of the psychrometer
    equation over the whole fitted range (1,728 points): agreement is within 0.1-0.5 degC
    through the warm half, and the worst disagreement, +2.09 degC, sits at -14 degC and 17%
    RH - the cold, dry corner the paper itself excludes. Only 1.9% of the range is off by
    more than 1.5 degC and all of it is in that corner, which Pakistan's heat season never
    visits. The largest disagreement in HOT air is about 0.9 degC at 50 degC and 20% RH, and
    that is two approximations differing, not a measured error of either.

    Saturated air returns the dry bulb closely but not exactly, because RH is clamped at 99
    first. Measured: the gap is 0.09 degC or less from 25 to 50 degC, zero at 45 degC and
    above, and widens to 0.32 degC at -20 degC - cold, where nothing reads this. It errs COOL,
    which on a heat metric is the unwelcome direction, so it is worth being plain that it is
    an order of magnitude inside the formula's own 0.3 degC mean error and far inside a 25 km
    grid cell. Keeping the clamp makes this function and _wet_bulb_image the same rule exactly,
    which is worth more than the last hundredth of a degree at saturation.
    """
    r = min(max(float(rh), STULL_RH[0]), STULL_RH[1])
    tw = (t_c * math.atan(0.151977 * math.sqrt(r + 8.313659))
          + math.atan(t_c + r)
          - math.atan(r - 1.676331)
          + 0.00391838 * r ** 1.5 * math.atan(0.023101 * r)
          - 4.686035)
    return min(tw, t_c)


def _wet_bulb_image(ee, img):
    """Earth Engine version of wet_bulb_c for one IFS step (this collection stores deg C)."""
    t = img.select("temperature_2m_sfc")
    td = img.select("dewpoint_temperature_2m_sfc")
    rh = (td.multiply(17.625).divide(td.add(243.04)).exp()
          .divide(t.multiply(17.625).divide(t.add(243.04)).exp()).multiply(100)
          .clamp(*STULL_RH))
    tw = (t.multiply(rh.add(8.313659).sqrt().multiply(0.151977).atan())
          .add(t.add(rh).atan())
          .subtract(rh.subtract(1.676331).atan())
          .add(rh.pow(1.5).multiply(0.00391838).multiply(rh.multiply(0.023101).atan()))
          .subtract(4.686035))
    return tw.min(t).rename("tw")


# ---------------------------------------------------------------- Earth Engine
def _ee():
    import ee
    try:
        ee.Number(1).getInfo()
    except Exception:
        ee.Initialize(project=getattr(settings, "GEE_PROJECT_ID", None))
    return ee


def _classes(ee, img, bounds):
    """0..len(bounds) class number per pixel; pixels under bounds[0] stay masked."""
    cls = ee.Image(0)
    for b in bounds[1:]:
        cls = cls.add(img.gte(b))
    return cls.updateMask(img.gte(bounds[0]))


def _all_classes(ee, img, bounds):
    """Like _classes but keeps everything: class 0 is below bounds[0]."""
    cls = ee.Image(0)
    for b in bounds:
        cls = cls.add(img.gte(b))
    return cls.updateMask(img.mask())


def _tile(img, vis):
    return img.getMapId(vis)["tile_fetcher"].url_format


def _heat_index_image(ee, img):
    """Earth Engine version of heat_index_c for one IFS step (this collection stores deg C, not K)."""
    t = img.select("temperature_2m_sfc")
    td = img.select("dewpoint_temperature_2m_sfc")
    rh = td.multiply(17.625).divide(td.add(243.04)).exp().divide(t.multiply(17.625).divide(t.add(243.04)).exp()).multiply(100)
    f = t.multiply(9 / 5).add(32)
    c = _ROTHFUSZ
    full = f.expression(
        "c0 + c1*F + c2*R + c3*F*R + c4*F*F + c5*R*R + c6*F*F*R + c7*F*R*R + c8*F*F*R*R",
        {"F": f, "R": rh, **{f"c{i}": v for i, v in enumerate(c)}})
    simple = f.add(61).add(f.subtract(68).multiply(1.2)).add(rh.multiply(0.094)).multiply(0.5)
    hi = simple.where(simple.add(f).divide(2).gte(80), full)
    return hi.subtract(32).multiply(5 / 9).rename("hi")


def _days(n, end):
    return [end - timedelta(days=i) for i in range(n - 1, -1, -1)]


def _region(ee, box=REGION):
    return ee.Geometry.Rectangle(box, None, False)


# ------------------------------------------------------------- layer builders
def build_heat(ee):
    # ifs_run, not a local copy of it: it is the one place that skips a run Earth Engine is still
    # publishing (see its docstring - a half-published run makes these builders fail or, worse,
    # quietly drop forecast days).
    run_dt, steps = ifs_run(ee)
    steps = steps.select(["temperature_2m_sfc", "dewpoint_temperature_2m_sfc"])
    first = (run_dt + timedelta(hours=6)).date() if run_dt.hour == 0 else (run_dt + timedelta(days=1)).date()
    area = _region(ee, PAKISTAN)
    vis = {"min": 0, "max": len(HEAT_COLORS) - 1, "palette": HEAT_COLORS}

    def one(day):
        # Afternoon in Pakistan (11:00-17:00 PKT) = 06-12 UTC, when heat peaks.
        lo = datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc)
        hi = lo + timedelta(hours=6)
        sel = steps.filter(ee.Filter.rangeContains("forecast_time", int(lo.timestamp() * 1000), int(hi.timestamp() * 1000)))
        peak = sel.map(lambda i: _heat_index_image(ee, i)).max()
        top = peak.reduceRegion(ee.Reducer.max(), area, 27830, bestEffort=True).get("hi").getInfo()
        smooth = peak.resample("bilinear")                           # 0.25 deg grid; avoid blocky class edges
        return {"date": day.isoformat(), "image": _all_classes(ee, smooth, HEAT_BOUNDS).visualize(**vis),
                "note": None if top is None else f"hottest {round(top)} °C", "tag": f"r{run_dt:%Y%m%d%H}"}

    reach = run_dt + timedelta(hours=steps.aggregate_max("forecast_hours").getInfo())
    days = [d for d in (first + timedelta(days=i) for i in range(7))
            if datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc) <= reach]
    with ThreadPoolExecutor(WORKERS) as ex:
        frames = list(ex.map(one, days))
    return {"frames": frames, "issued": run_dt.isoformat(), "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": PAKISTAN, "width": 1100}


def build_t850(ee):
    """ECMWF temperature at 850 hPa every 12 h for 10 days, classed like the GEFS 2 m temperature."""
    from .gefs_client import COLORSCALES
    scale = COLORSCALES["t2m"]                       # 3 deg C classes, -27..45; same colours as the GEFS legend
    run_dt, steps = ifs_run(ee)                      # shared picker: never a half-published run
    steps = steps.select("temperature_pl850")
    reach = min(240, steps.aggregate_max("forecast_hours").getInfo())
    vis = {"min": 0, "max": len(scale["colors"]) - 1, "palette": [c.lstrip("#") for c in scale["colors"]]}
    frames = []
    now = datetime.now(timezone.utc)
    for h in range(0, reach + 1, 12):
        when = run_dt + timedelta(hours=h)
        if when < now - timedelta(hours=6):          # already past: start at the time closest to now
            continue
        img = ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first()).resample("bilinear")
        frames.append({"date": when.date().isoformat(), "time": when.isoformat(), "note": None,
                       "image": _all_classes(ee, img, scale["bounds"]).visualize(**vis), "tag": f"r{run_dt:%Y%m%d%H}s{h:03d}"})
    return {"frames": frames, "issued": run_dt.isoformat(), "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": SOUTH_ASIA, "width": 2000}


# ------------------------------------------------------------- CAMS (air quality)
# Replaces the ecCharts CAMS WMS layers (same 403 "Access token disabled").
# ECMWF open data has no CAMS fields and the Atmosphere Data Store needs a
# registered key, so these read Earth Engine's copy of the CAMS global
# forecast (ECMWF/CAMS/NRT, ~44 km, runs 00Z/12Z, 3-hourly to 120 h).
# Pressure-level gases (NO2/SO2 at 850 hPa, CH4 at 300 hPa) are not in that
# copy, so those layers show the total amount in the air column instead, and
# CO2 is not there at all (its two layers are hidden in the sidebar).
#   Each frame is one UTC day: the mean of its 3-hourly steps (UV: the maximum),
#   each step taken from the newest CAMS run that covers it.
_C = "_surface"
CAMS = {
    "particulate_matter_25": {"bands": ["particulate_matter_d_less_than_25_um" + _C], "factor": 1e9, "unit": "µg/m³",
                              "classes": ([9.1, 35.5, 55.5, 125.5, 225.5], ["#00e400", "#ffff00", "#ff7e00", "#ff0000", "#8f3f97", "#7e0023"])},
    "particulate_matter_10": {"bands": ["particulate_matter_d_less_than_10_um" + _C], "factor": 1e9, "unit": "µg/m³",
                              "classes": ([55, 155, 255, 355, 425], ["#00e400", "#ffff00", "#ff7e00", "#ff0000", "#8f3f97", "#7e0023"])},
    "nitrogen_dioxide_850hPa": {"bands": ["total_column_nitrogen_dioxide" + _C], "factor": 1e6, "unit": "mg/m²", "range": [3, 20], "floor": True,
                                "palette": ["#ffffb2", "#fed976", "#feb24c", "#fd8d3c", "#f03b20", "#bd0026", "#800026"]},
    "ozone": {"bands": ["gems_total_column_ozone" + _C], "factor": 1 / 2.1415e-5, "unit": "DU", "range": [220, 340],
              "palette": ["#313695", "#4575b4", "#74add1", "#abd9e9", "#e0f3f8", "#fee090", "#fdae61", "#f46d43", "#d73027"]},
    "sulphur_dioxide_850hPa": {"bands": ["total_column_sulphur_dioxide" + _C], "factor": 1e6, "unit": "mg/m²", "range": [2, 30], "floor": True,
                               "palette": ["#efedf5", "#dadaeb", "#bcbddc", "#9e9ac8", "#807dba", "#6a51a3", "#4a1486"]},
    "carbon_monoxide": {"bands": ["total_column_carbon_monoxide" + _C], "factor": 1e3, "unit": "g/m²", "range": [0.6, 1.6],
                        "palette": ["#440154", "#3b528b", "#21918c", "#5ec962", "#fde725"]},
    "dust": {"bands": ["dust_aerosol_optical_depth_at_550nm" + _C], "factor": 1, "unit": "AOD", "range": [0.05, 1.0], "floor": True,
             "palette": ["#fff5eb", "#fdd0a2", "#fdae6b", "#f16913", "#d94801", "#8c2d04"]},
    "methane_at_300hPa": {"bands": ["total_column_methane" + _C], "factor": 1e3, "unit": "g/m²", "range": [9.5, 11.2],
                          "palette": ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"]},
    "sulphate_aod_550": {"bands": ["sulphate_aerosol_optical_depth_at_550nm" + _C], "factor": 1, "unit": "AOD", "range": [0.02, 0.5], "floor": True,
                         "palette": ["#ffffcc", "#c2e699", "#78c679", "#31a354", "#006837"]},
    "biomass_burning_aod_550": {"bands": ["organic_matter_aerosol_optical_depth_at_550nm" + _C, "black_carbon_aerosol_optical_depth_at_550nm" + _C],
                                "factor": 1, "unit": "AOD", "range": [0.02, 0.6], "floor": True,
                                "palette": ["#fee5d9", "#fcae91", "#fb6a4a", "#de2d26", "#a50f15", "#67000d"]},
    "hcho_surface": {"bands": ["total_column_formaldehyde" + _C], "factor": 1e6, "unit": "mg/m²", "range": [1, 10], "floor": True,
                     "palette": ["#f2f0f7", "#cbc9e2", "#9e9ac8", "#756bb1", "#54278f"]},
    "sea_salt_aod_550": {"bands": ["sea_salt_aerosol_optical_depth_at_550nm" + _C], "factor": 1, "unit": "AOD", "range": [0.01, 0.3], "floor": True,
                         "palette": ["#f7fbff", "#c6dbef", "#6baed6", "#2171b5", "#08306b"]},
    # UV index = erythemally weighted irradiance (W/m2) x 40; WHO classes.
    "uv_index_daily_max": {"bands": ["uv_biologically_effective_dose" + _C], "factor": 40, "unit": "UV index", "agg": "max",
                           "classes": ([3, 6, 8, 11], ["#4eb400", "#f7e400", "#f85900", "#d8001d", "#6b49c8"])},
}
CAMS_DAYS = 5
_cams_plan = {"at": 0.0, "plan": None}
_cams_lock = threading.Lock()


def cams_plan(ee):
    """{valid time -> (system:index, run)} using the newest run for each 3-hourly step. Shared by all CAMS layers, kept 1 h."""
    with _cams_lock:
        if _cams_plan["plan"] and time.time() - _cams_plan["at"] < 3600:
            return _cams_plan["plan"]
        today = datetime.now(timezone.utc).date()
        # filterDate works on valid time here (system:time_start = run + forecast hour), so reach 6 days ahead.
        col = ee.ImageCollection("ECMWF/CAMS/NRT").filterDate((today - timedelta(days=2)).isoformat(), (today + timedelta(days=6)).isoformat())
        info = ee.Dictionary({"i": col.aggregate_array("system:index"), "r": col.aggregate_array("model_initialization_datetime"),
                              "h": col.aggregate_array("model_forecast_hour")}).getInfo()
        plan = {}
        for idx, run, h in zip(info["i"], info["r"], info["h"]):
            r = datetime.fromisoformat(run).replace(tzinfo=timezone.utc)
            t = r + timedelta(hours=int(h))
            if t not in plan or plan[t][1] < r:
                plan[t] = (idx, r)
        if not plan:
            raise RuntimeError("no CAMS forecast in Earth Engine")
        _cams_plan.update(at=time.time(), plan=plan)
        return plan


def build_cams(ee, key):
    spec = CAMS[key]
    plan = cams_plan(ee)
    today = datetime.now(timezone.utc).date()
    days = []
    for d in range(-2, 6):                                  # days with at least 6 of their 8 steps
        day = today + timedelta(days=d)
        steps = [plan[t] for t in plan if t.date() == day]
        if len(steps) >= 6:
            days.append((day, steps))
    days = ([x for x in days if x[0] >= today] or days[-1:])[:CAMS_DAYS]
    if not days:
        raise RuntimeError("CAMS: no complete day")
    col = ee.ImageCollection("ECMWF/CAMS/NRT")
    frames, runs = [], set()
    for day, steps in days:
        ids = [i for i, _ in steps]
        newest = max(r for _, r in steps)
        runs.add(newest)
        sel = col.filter(ee.Filter.inList("system:index", ids)).select(spec["bands"])
        sel = sel.map(lambda im: im.reduce(ee.Reducer.sum()).multiply(spec["factor"]).rename("v"))
        img = (sel.max() if spec.get("agg") == "max" else sel.mean()).resample("bilinear")
        if "classes" in spec:
            bounds, colours = spec["classes"]
            vis = {"min": 0, "max": len(colours) - 1, "palette": [c.lstrip("#") for c in colours]}
            img = _all_classes(ee, img, bounds)
        else:
            lo, hi = spec["range"]
            vis = {"min": lo, "max": hi, "palette": [c.lstrip("#") for c in spec["palette"]]}
            if spec.get("floor"):
                img = img.updateMask(img.gte(lo))           # plumes only: low background stays see-through
        frames.append({"date": day.isoformat(), "note": None, "image": img.visualize(**vis), "tag": f"r{newest:%Y%m%d%H}"})
    newest = max(runs)
    return {"frames": frames, "source": f"CAMS global forecast, run {newest:%d %b %H}Z", "region": SOUTH_ASIA, "width": 1600}


# ------------------------------------------------------- more ECMWF IFS layers
# Precipitation type and total precipitation from the same ECMWF IFS open
# forecast (Earth Engine's copy; its GRIB files use CCSDS packing NCOP's GDAL
# cannot read). One run lookup is shared by every IFS layer and kept 30 min.
_ifs_run = {"at": 0.0, "run": None}
_ifs_lock = threading.Lock()

# ECMWF precipitation-type codes -> (label, colour); 0 = no precipitation (see-through)
PTYPE = [(1, "Rain", "#1a9850"), (3, "Freezing rain", "#d73027"), (5, "Snow", "#4575b4"), (6, "Wet snow", "#74add1"),
         (7, "Rain and snow", "#fdae61"), (8, "Ice pellets", "#762a83"), (12, "Freezing drizzle", "#f46d43")]


def ifs_run(ee):
    """(run time, steps collection) of the newest FULLY PUBLISHED 00Z/12Z ECMWF IFS run.

    Earth Engine ingests a run step by step, so for a few hours after 00Z/12Z the newest run is
    incomplete (observed 3 Dec 2026: 33 of 85 images, with 63 h, 66 h, 96 h, 120 h and others
    missing). Taking it regardless made every accumulation layer fail outright - differencing two
    forecast steps raises "Image.subtract: Parameter 'image1' ... may not be null" when one step
    is not there yet - which took out the ECMWF rain and snow layers and their district reports
    until the ingest finished. A run is therefore used only once it has as many images as the
    fullest recent run; until then NCOP stays on the last complete run, 12 hours older at worst.
    The test is self-calibrating, so a change in how many steps ECMWF publishes needs no edit here.
    """
    with _ifs_lock:
        if _ifs_run["run"] and time.time() - _ifs_run["at"] < 1800:
            return _ifs_run["run"], ee.ImageCollection("ECMWF/NRT_FORECAST/IFS/OPER").filter(ee.Filter.eq("creation_time", _ifs_run["ms"]))
        col = ee.ImageCollection("ECMWF/NRT_FORECAST/IFS/OPER")
        today = datetime.now(timezone.utc).date()
        rec = col.filterDate((today - timedelta(days=2)).isoformat(), (today + timedelta(days=1)).isoformat())
        # One call for both the run list and how many images each has.
        hist = ee.Dictionary(rec.filter(ee.Filter.inList("creation_hour", [0, 12]))
                             .aggregate_histogram("creation_time")).getInfo() or {}
        counts = {int(float(k)): int(v) for k, v in hist.items()}
        if not counts:
            raise RuntimeError("no recent ECMWF run")
        runs = sorted(counts)
        full = max(counts.values())
        complete = [ms for ms in runs if counts[ms] >= full]
        pick = complete[-1] if complete else runs[-1]
        if pick != runs[-1]:
            log.info("ECMWF IFS: newest run %s has only %d of %d images (still publishing); using %s",
                     datetime.fromtimestamp(runs[-1] / 1000, timezone.utc).isoformat(timespec="hours"),
                     counts[runs[-1]], full,
                     datetime.fromtimestamp(pick / 1000, timezone.utc).isoformat(timespec="hours"))
        _ifs_run.update(at=time.time(), run=datetime.fromtimestamp(pick / 1000, timezone.utc), ms=pick)
        return _ifs_run["run"], col.filter(ee.Filter.eq("creation_time", pick))


def build_ptype(ee):
    """Precipitation type every 6 h for 5 days (instantaneous, categorical: never smoothed)."""
    run_dt, steps = ifs_run(ee)
    steps = steps.select("precipitation_type_sfc")
    codes = [c for c, _, _ in PTYPE]
    vis = {"min": 0, "max": len(PTYPE) - 1, "palette": [c.lstrip("#") for _, _, c in PTYPE]}
    now, frames = datetime.now(timezone.utc), []
    for h in range(0, 121, 6):
        when = run_dt + timedelta(hours=h)
        if when < now - timedelta(hours=3):
            continue
        img = ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first())
        cls = img.remap(codes, list(range(len(codes))))            # 0 and unknown codes drop out
        frames.append({"date": when.date().isoformat(), "time": when.isoformat(), "note": None,
                       "image": cls.visualize(**vis), "tag": f"r{run_dt:%Y%m%d%H}s{h:03d}"})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z", "region": SOUTH_ASIA, "width": 2000}


def build_tp(ee):
    """Daily precipitation totals for 10 days (UTC days), GEFS rain classes; under 0.5 mm see-through."""
    from .gefs_client import COLORSCALES
    scale = COLORSCALES["precip"]
    run_dt, steps = ifs_run(ee)
    steps = steps.select("total_precipitation_sfc")                # metres, accumulated from the run start
    first = run_dt if run_dt.hour == 0 else run_dt + timedelta(hours=12)
    s0 = int((first - run_dt).total_seconds() // 3600)
    reach = steps.aggregate_max("forecast_hours").getInfo()
    vis = {"min": 0, "max": len(scale["bounds"]) - 1, "palette": [c.lstrip("#") for c in scale["colors"][1:]]}
    today, frames = datetime.now(timezone.utc).date(), []

    def acc(h):
        return ee.Image(0) if h == 0 else ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first())

    for d in range(10):
        a, b = s0 + 24 * d, s0 + 24 * d + 24
        day = (first + timedelta(days=d)).date()
        if b > min(reach, 240) or day < today:
            continue
        mm = acc(b).subtract(acc(a)).multiply(1000).max(0).resample("bilinear")
        frames.append({"date": day.isoformat(), "note": None, "image": _classes(ee, mm, scale["bounds"]).visualize(**vis),
                       "tag": f"r{run_dt:%Y%m%d%H}"})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z", "region": SOUTH_ASIA, "width": 1200}



# Total cloud cover and snowfall exist in ECMWF open data only as CCSDS-packed GRIB
# (unreadable by NCOP's GDAL without a new library), and Earth Engine's IFS copy has
# neither. Substitutes with no new dependency:
#   cloud cover - cloud layers by height diagnosed from ECMWF humidity (build_cloud)
#   snowfall    - estimated from ECMWF itself: each 6 h precipitation counted as snow
#                 where ECMWF's precipitation type is snow/wet snow (half for rain+snow)
# Cloud types by height. Code = low*1 + middle*2 + high*4 (0 = clear, see-through).
CLOUD_LEVELS = {"low": [925, 850], "mid": [700, 600, 500], "high": [400, 300, 250]}
CLOUD_TYPES = [(1, "Low only (fog, stratus)", "#a3a3a3"), (2, "Middle only", "#6fa8dc"), (3, "Low + middle", "#4f6d8a"),
               (4, "High only (cirrus)", "#d9c8f2"), (5, "Low + high", "#b9a9c9"), (6, "Middle + high", "#8e7cc3"),
               (7, "Low + middle + high (deep, rain clouds)", "#2c3e50")]
SNOW_BOUNDS = [0.5, 1, 2, 5, 10, 20, 40]
SNOW_COLORS = ["#deebf7", "#9ecae1", "#6baed6", "#3182bd", "#08519c", "#54278f", "#3f007d"]


def build_cloud(ee):
    """Cloud layers (low / middle / high and their combinations) every 6 h for 5 days.

    ECMWF's own low/medium/high cloud cover (lcc/mcc/hcc) is open data but only as
    CCSDS-packed GRIB, which NCOP's GDAL cannot read, and Earth Engine's IFS copy
    lacks it. So cloud is diagnosed from the same ECMWF run's relative humidity:
    a layer is cloudy where the air is close to saturation at any of its levels
    (low 925-850 hPa >= 90 %, middle 700-500 hPa >= 80 %, high 400-250 hPa >= 75 %).
    Levels below the ground (surface pressure lower than the level) are skipped.
    """
    run_dt, steps = ifs_run(ee)
    vis = {"min": 1, "max": 7, "palette": [c.lstrip("#") for _, _, c in CLOUD_TYPES]}
    now, frames = datetime.now(timezone.utc), []

    def layer(img, levels, limit):
        sp = img.select("surface_pressure_sfc").divide(100)
        wet = ee.Image(0)
        for lev in levels:
            rh = img.select(f"relative_humidity_pl{lev}")
            wet = wet.Or(rh.gte(limit).And(sp.gt(lev + 10)))   # the level must be above the ground
        return wet

    for h in range(0, 121, 6):
        when = run_dt + timedelta(hours=h)
        if when < now - timedelta(hours=3):
            continue
        img = ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first()).resample("bilinear")
        code = (layer(img, CLOUD_LEVELS["low"], 90)
                .add(layer(img, CLOUD_LEVELS["mid"], 80).multiply(2))
                .add(layer(img, CLOUD_LEVELS["high"], 75).multiply(4)))
        frames.append({"date": when.date().isoformat(), "time": when.isoformat(), "note": None,
                       "image": code.selfMask().visualize(**vis), "tag": f"r{run_dt:%Y%m%d%H}s{h:03d}"})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z (cloud from humidity)",
            "region": SOUTH_ASIA, "width": 1200}


def build_snow(ee):
    """Daily snowfall (water equivalent, mm) for 10 days from ECMWF precipitation x precipitation type."""
    run_dt, steps = ifs_run(ee)
    first = run_dt if run_dt.hour == 0 else run_dt + timedelta(hours=12)
    s0 = int((first - run_dt).total_seconds() // 3600)
    reach = min(240, steps.aggregate_max("forecast_hours").getInfo())
    vis = {"min": 0, "max": len(SNOW_COLORS) - 1, "palette": [c.lstrip("#") for c in SNOW_COLORS]}
    today, frames = datetime.now(timezone.utc).date(), []

    def step(h):
        return ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first())

    def acc(h):
        return ee.Image(0) if h == 0 else step(h).select("total_precipitation_sfc")

    for d in range(10):
        a, b = s0 + 24 * d, s0 + 24 * d + 24
        day = (first + timedelta(days=d)).date()
        if b > reach or day < today:
            continue
        total = ee.Image(0)
        for k in range(4):                                    # four 6 h slices; type taken at the end of each
            lo, hi = a + 6 * k, a + 6 * k + 6
            frac = step(hi).select("precipitation_type_sfc").remap([5, 6, 7], [1, 1, 0.5], 0)
            total = total.add(acc(hi).subtract(acc(lo)).max(0).multiply(frac))
        mm = total.multiply(1000).resample("bilinear")
        frames.append({"date": day.isoformat(), "note": None, "image": _classes(ee, mm, SNOW_BOUNDS).visualize(**vis),
                       "tag": f"r{run_dt:%Y%m%d%H}"})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z (snow estimated)",
            "region": SOUTH_ASIA, "width": 1600}



# Stand-in for "Tropical Cyclone Strike Probability" (ecCharts, token disabled).
# ECMWF's open cyclone tracks are BUFR files that need a decoder NCOP does not
# have, so this shows where the same ECMWF IFS forecast puts damaging winds:
# daily maximum 10 m gust, from gale force up (cyclone wind classes).
STORM_BOUNDS = [62, 89, 118, 150, 180]                   # km/h: gale, storm, cyclone/hurricane force, severe, extreme
STORM_COLORS = ["#fdd49e", "#fc8d59", "#d7301f", "#990000", "#4a0018"]


def build_storm(ee):
    run_dt, steps = ifs_run(ee)
    # the gust band is named per step ("since last post-processing", "last 3h", "last 6h")
    gust = steps.map(lambda im: im.select("max_10m_wind_gust.*").rename("g").multiply(3.6)
                     .set("forecast_hours", im.get("forecast_hours")))
    first = run_dt if run_dt.hour == 0 else run_dt + timedelta(hours=12)
    s0 = int((first - run_dt).total_seconds() // 3600)
    reach = min(240, steps.aggregate_max("forecast_hours").getInfo())
    vis = {"min": 0, "max": len(STORM_COLORS) - 1, "palette": [c.lstrip("#") for c in STORM_COLORS]}
    today, frames = datetime.now(timezone.utc).date(), []
    for d in range(10):
        a, b = s0 + 24 * d, s0 + 24 * d + 24
        day = (first + timedelta(days=d)).date()
        if b > reach or day < today:
            continue
        peak = gust.filter(ee.Filter.And(ee.Filter.gt("forecast_hours", a), ee.Filter.lte("forecast_hours", b))).max()
        frames.append({"date": day.isoformat(), "note": None, "tag": f"r{run_dt:%Y%m%d%H}",
                       "image": _classes(ee, peak.resample("bilinear"), STORM_BOUNDS).visualize(**vis)})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z", "region": SOUTH_ASIA, "width": 1600}


# ===================================================================== more IFS parameters
# Five further ECMWF IFS open-data parameters, each chosen because it answers a question the
# Decision Board was having to leave open, and each with published bands rather than invented ones.
# All five come from the SAME run and the same collection as the layers above, so they add no new
# dependency and no new credential; the run lookup is already shared and cached for 30 minutes.
#
# Deliberately NOT added, because Earth Engine's IFS copy does not carry them (checked 4 Dec 2026
# against the 157 bands it publishes): snow depth (sd, 141), snow density (rsn, 33), convective
# precipitation (cp, 143) and the cloud-cover fields (tcc/hcc/mcc/lcc). They exist in ECMWF's own
# open-data GRIB, which is CCSDS-packed and unreadable by NCOP's GDAL. Snow depth is the one worth
# revisiting if that changes: it would let lying snow be forecast instead of read from MODIS.

# CAPE, J/kg. Convective available potential energy says how much energy a rising parcel could
# release - it is the fuel for thunderstorms, NOT a forecast of one: a storm also needs a trigger
# and, to organise, wind shear. The bands are the ones the severe-storm literature uses:
#   Rasmussen & Blanchard (1998), Wea. Forecasting 13, 1148: sounding climatology of severe storms
#   Craven & Brooks (2004), Natl. Wea. Digest 28, 13: CAPE/shear for significant severe weather
#   Riemann-Campe, Fraedrich & Lunkeit (2009), Atmos. Res. 93, 534: global CAPE/CIN climatology
# Below 300 J/kg is left see-through: too little to build a storm on.
CAPE_BOUNDS = [300, 1000, 2500, 4000]
CAPE_COLORS = ["#ffeda0", "#feb24c", "#f03b20", "#7a0177"]
CAPE_LABELS = ["Marginal 300-1,000", "Moderate 1,000-2,500", "Strong 2,500-4,000", "Extreme 4,000+"]

# Accumulated precipitation since the run started, mm. The bands follow the step the eye needs
# rather than a daily scale: this map answers "how much in total by then", over 10 days.
ACC_BOUNDS = [1, 5, 10, 20, 30, 50, 75, 100, 150, 200, 300, 400, 500]
ACC_COLORS = ["#e0f3db", "#ccebc5", "#a8ddb5", "#7bccc4", "#4eb3d3", "#2b8cbe", "#0868ac", "#084081",
              "#6a51a3", "#9e3ab5", "#d13c9a", "#e7298a", "#67000d"]

# Surface runoff, mm/day. Water the land cannot take in, which is what reaches streams and drains.
# It is a land-surface diagnostic from the IFS's H-TESSEL scheme, NOT routed streamflow: GloFAS
# does the routing, and NCOP already carries GloFAS for that. Treat this as "water arriving".
#   Balsamo et al. (2009), J. Hydrometeorol. 10, 623: H-TESSEL land surface / runoff generation
#   ECMWF IFS Documentation Part IV: Physical Processes, ch. 8 (surface parametrization)
RUNOFF_BOUNDS = [1, 5, 10, 25, 50, 100]
RUNOFF_COLORS = ["#f7fcf0", "#bae4bc", "#7bccc4", "#43a2ca", "#0868ac", "#084081"]

# Volumetric soil moisture, top layer (0-7 cm), m3/m3. How wet the ground already is decides how
# much of the next rain runs off and whether a slope is primed to fail.
#   Brocca et al. (2010), J. Hydrol. 387, 24: antecedent soil moisture and runoff prediction
#   Bogaard & Greco (2016), WIREs Water 3, 439: hydrological triggering of landslides
#   Ponziani et al. (2012), Landslides 9, 229: soil-moisture-based landslide warning
SOIL_BOUNDS = [0.05, 0.15, 0.25, 0.35, 0.45]
SOIL_COLORS = ["#8c510a", "#d8b365", "#f6e8c3", "#80cdc1", "#01665e"]

# Daily minimum 2 m temperature, deg C, for frost and cold waves. NCOP already forecasts the hot
# side (heat index); this is the cold side, which in Pakistan damages standing crops and kills.
#   WMO (2015) Guidelines on the Definition and Monitoring of Extreme Weather and Climate Events
#   Snyder & de Melo-Abreu (2005), FAO Environment and Natural Resources Series 10: frost protection
# Shown from +4 deg C down: at +4 in a screen, sheltered ground can already be at freezing.
COLD_BOUNDS = [4, 0, -5, -10, -15]
COLD_COLORS = ["#c6dbef", "#6baed6", "#3182bd", "#08519c", "#54278f"]


# Daily MEAN 2 m temperature. This is the field the Decision Board's cold levels and its snowmelt
# rule both read (district_reports.TEMP2M): the degree-day method takes a daily mean, and unlike
# the 850 hPa layer it is a real surface field over the mountains rather than an extrapolation
# into the ground. Bands span Pakistan's whole range, from Karakoram winter to Sindh summer.
TEMP_BOUNDS = [-15, -10, -5, 0, 5, 10, 15, 20, 25, 30, 35, 40]
TEMP_COLORS = ["#3b0f70", "#54278f", "#3182bd", "#6baed6", "#c6dbef", "#ffffcc", "#fee391",
               "#fec44f", "#fe9929", "#ec7014", "#cc4c02", "#8c2d04", "#4d1500"]


def build_temp2m(ee):
    """Average 2 m air temperature over each UTC day, deg C, for 10 days."""
    run_dt, steps = ifs_run(ee)
    t2m = steps.select("temperature_2m_sfc")
    first, s0, reach = _ifs_window(ee, steps, run_dt)
    vis = {"min": 0, "max": len(TEMP_COLORS) - 1, "palette": [c.lstrip("#") for c in TEMP_COLORS]}
    today, frames = datetime.now(timezone.utc).date(), []
    for d in range(10):
        a, b = s0 + 24 * d, s0 + 24 * d + 24
        day = (first + timedelta(days=d)).date()
        if b > reach or day < today:
            continue
        mean = t2m.filter(ee.Filter.And(ee.Filter.gt("forecast_hours", a), ee.Filter.lte("forecast_hours", b))).mean()
        # _all_classes, not _classes: every pixel has a temperature, so nothing is masked away.
        frames.append({"date": day.isoformat(), "note": None, "tag": f"r{run_dt:%Y%m%d%H}",
                       "image": _all_classes(ee, mean.resample("bilinear"), TEMP_BOUNDS).visualize(**vis)})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": SOUTH_ASIA, "width": 1600}


def _ifs_window(ee, steps, run_dt):
    """(first whole UTC day of the run, its offset in hours, how far the run reaches)."""
    first = run_dt if run_dt.hour == 0 else run_dt + timedelta(hours=12)
    s0 = int((first - run_dt).total_seconds() // 3600)
    return first, s0, min(240, steps.aggregate_max("forecast_hours").getInfo())


def build_cape(ee):
    """Most-unstable CAPE every 6 h for 5 days (instantaneous: never averaged over a day).

    Averaging CAPE over a day would erase it - instability peaks in the afternoon and collapses
    overnight, so a daily mean of an 3,000 J/kg afternoon reads as a quiet day."""
    run_dt, steps = ifs_run(ee)
    steps = steps.select("most_unstable_convective_available_potential_energy_sfc")
    vis = {"min": 0, "max": len(CAPE_BOUNDS) - 1, "palette": [c.lstrip("#") for c in CAPE_COLORS]}
    now, frames = datetime.now(timezone.utc), []
    for h in range(0, 121, 6):
        when = run_dt + timedelta(hours=h)
        if when < now - timedelta(hours=3):
            continue
        img = ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first())
        frames.append({"date": when.date().isoformat(), "time": when.isoformat(), "note": None,
                       "image": _classes(ee, img.resample("bilinear"), CAPE_BOUNDS).visualize(**vis),
                       "tag": f"r{run_dt:%Y%m%d%H}s{h:03d}"})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": SOUTH_ASIA, "width": 1600}


def build_accum_precip(ee):
    """Total precipitation accumulated from the run start to the end of each day, 10 days.

    The cheapest layer NCOP has: the IFS field is already an accumulation from the run start, so
    each frame is one band read with no differencing."""
    run_dt, steps = ifs_run(ee)
    steps = steps.select("total_precipitation_sfc")                   # metres, from the run start
    first, s0, reach = _ifs_window(ee, steps, run_dt)
    vis = {"min": 0, "max": len(ACC_BOUNDS) - 1, "palette": [c.lstrip("#") for c in ACC_COLORS]}
    today, frames = datetime.now(timezone.utc).date(), []
    for d in range(10):
        b = s0 + 24 * d + 24
        day = (first + timedelta(days=d)).date()
        if b > reach or day < today:
            continue
        mm = ee.Image(steps.filter(ee.Filter.eq("forecast_hours", b)).first()).multiply(1000).max(0)
        frames.append({"date": day.isoformat(), "tag": f"r{run_dt:%Y%m%d%H}",
                       "note": f"total since {run_dt:%d %b %H}Z",
                       "image": _classes(ee, mm.resample("bilinear"), ACC_BOUNDS).visualize(**vis)})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": SOUTH_ASIA, "width": 1600}


def build_runoff(ee):
    """Surface runoff per UTC day, mm, for 10 days (an accumulated field, differenced like rain)."""
    run_dt, steps = ifs_run(ee)
    steps = steps.select("runoff_sfc")                                # metres, from the run start
    first, s0, reach = _ifs_window(ee, steps, run_dt)
    vis = {"min": 0, "max": len(RUNOFF_BOUNDS) - 1, "palette": [c.lstrip("#") for c in RUNOFF_COLORS]}
    today, frames = datetime.now(timezone.utc).date(), []

    def acc(h):
        return ee.Image(0) if h == 0 else ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first())

    for d in range(10):
        a, b = s0 + 24 * d, s0 + 24 * d + 24
        day = (first + timedelta(days=d)).date()
        if b > reach or day < today:
            continue
        mm = acc(b).subtract(acc(a)).multiply(1000).max(0)
        frames.append({"date": day.isoformat(), "note": None, "tag": f"r{run_dt:%Y%m%d%H}",
                       "image": _classes(ee, mm.resample("bilinear"), RUNOFF_BOUNDS).visualize(**vis)})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": SOUTH_ASIA, "width": 1600}


def build_soil_moisture(ee):
    """Top-layer (0-7 cm) soil wetness at midday UTC for 10 days.

    Instantaneous, taken at one hour a day rather than averaged: the daily swing in the top 7 cm
    is large, and a mean of a wet morning and a dry afternoon describes neither."""
    run_dt, steps = ifs_run(ee)
    steps = steps.select("volumetric_soil_moisture_sol1")
    first, s0, reach = _ifs_window(ee, steps, run_dt)
    vis = {"min": 0, "max": len(SOIL_BOUNDS) - 1, "palette": [c.lstrip("#") for c in SOIL_COLORS]}
    today, frames = datetime.now(timezone.utc).date(), []
    for d in range(10):
        h = s0 + 24 * d + 12
        day = (first + timedelta(days=d)).date()
        if h > reach or day < today:
            continue
        img = ee.Image(steps.filter(ee.Filter.eq("forecast_hours", h)).first())
        frames.append({"date": day.isoformat(), "note": None, "tag": f"r{run_dt:%Y%m%d%H}",
                       "image": _classes(ee, img.resample("bilinear"), SOIL_BOUNDS).visualize(**vis)})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": SOUTH_ASIA, "width": 1600}


def build_cold(ee):
    """Lowest 2 m temperature of each UTC day, deg C, for 10 days; above +4 deg C left see-through.

    The IFS publishes a minimum over each window, so the day's minimum is the smallest of them.
    The band is named per step - 'last_3h' out to 144 h, then 'last_6h' - so it is matched by
    pattern, exactly as the gust band is in build_storm; naming the 3 h one outright failed at
    step 150 h. Classes run downwards, so the image is negated before banding (_classes counts up)."""
    run_dt, steps = ifs_run(ee)
    tmin = steps.map(lambda im: im.select("min_2m_temperature.*").rename("t")
                     .set("forecast_hours", im.get("forecast_hours")))
    first, s0, reach = _ifs_window(ee, steps, run_dt)
    bounds = [-b for b in COLD_BOUNDS]                                # -4, 0, 5, 10, 15 ascending
    vis = {"min": 0, "max": len(bounds) - 1, "palette": [c.lstrip("#") for c in COLD_COLORS]}
    today, frames = datetime.now(timezone.utc).date(), []
    for d in range(10):
        a, b = s0 + 24 * d, s0 + 24 * d + 24
        day = (first + timedelta(days=d)).date()
        if b > reach or day < today:
            continue
        low = tmin.filter(ee.Filter.And(ee.Filter.gt("forecast_hours", a), ee.Filter.lte("forecast_hours", b))).min()
        frames.append({"date": day.isoformat(), "note": None, "tag": f"r{run_dt:%Y%m%d%H}",
                       "image": _classes(ee, low.multiply(-1).resample("bilinear"), bounds).visualize(**vis)})
    return {"frames": frames, "source": f"ECMWF IFS open forecast, run {run_dt:%d %b %H}Z",
            "region": SOUTH_ASIA, "width": 1600}


def _daily(ee, collection, band, n, make_vis, prep=None, lag_days=1):
    """One frame per UTC day for the last n days that have data."""
    end = datetime.now(timezone.utc).date()
    col = ee.ImageCollection(collection).filterBounds(_region(ee))
    have = set(col.filterDate((end - timedelta(days=n + 6)).isoformat(), (end + timedelta(days=1)).isoformat())
               .aggregate_array("system:time_start").map(lambda t: ee.Date(t).format("YYYY-MM-dd")).distinct().getInfo())
    days = [d for d in _days(n + 6, end) if d.isoformat() in have][-n:]
    if not days:
        raise RuntimeError(f"{collection}: nothing in the last {n + 6} days")

    # A day is final once the next day is over in UTC; until then its passes are still arriving.
    stamp = datetime.now(timezone.utc).strftime("h%Y%m%d%H")

    def one(day):
        sel = col.filterDate(day.isoformat(), (day + timedelta(days=1)).isoformat())
        img = prep(sel) if prep else sel.select(band).mean()
        return {"date": day.isoformat(), "image": img.visualize(**make_vis), "note": None,
                "tag": "final" if day < end - timedelta(days=1) else stamp}

    return [one(d) for d in days]                     # lazy Earth Engine objects only; render() fetches


def build_fires(ee):
    def prep(sel):
        frp = sel.select("frp").max()
        # 375 m fires vanish at country zoom; grow each to 3 screen pixels at whatever zoom is drawn.
        return _all_classes(ee, frp, FIRE_BOUNDS).focalMax(3, "circle", "pixels")
    frames = _daily(ee, "NASA/LANCE/NOAA20_VIIRS/C2", "frp", 10, {"min": 0, "max": 4, "palette": FIRE_COLORS}, prep)
    return {"frames": frames, "source": "NASA LANCE / FIRMS, NOAA-20 VIIRS 375 m active fires", "region": REGION, "width": FRAME_WIDTH}


def build_no2(ee):
    def prep(sel):
        no2 = sel.map(lambda i: i.select("tropospheric_NO2_column_number_density")
                      .updateMask(i.select("cloud_fraction").lt(0.3))).mean().multiply(1e6)
        return no2.updateMask(no2.gte(NO2_RANGE[0]))
    vis = {"min": NO2_RANGE[0], "max": NO2_RANGE[1], "palette": NO2_COLORS}
    frames = _daily(ee, "COPERNICUS/S5P/NRTI/L3_NO2", None, 10, vis, prep)
    return {"frames": frames, "source": "Copernicus Sentinel-5P TROPOMI near-real-time NO2 (clouds over 30% removed)",
            "region": REGION, "width": S5P_WIDTH}


def build_aerosol(ee):
    def prep(sel):
        ai = sel.select("absorbing_aerosol_index").mean()
        return ai.updateMask(ai.gte(AER_RANGE[0]))
    vis = {"min": AER_RANGE[0], "max": AER_RANGE[1], "palette": AER_COLORS}
    frames = _daily(ee, "COPERNICUS/S5P/NRTI/L3_AER_AI", None, 10, vis, prep)
    return {"frames": frames, "source": "Copernicus Sentinel-5P TROPOMI near-real-time absorbing aerosol index",
            "region": REGION, "width": S5P_WIDTH}


def build_smap(ee):
    col = ee.ImageCollection("NASA/SMAP/SPL4SMGP/008").filterBounds(_region(ee))
    last = ee.Date(col.filterDate((date.today() - timedelta(days=10)).isoformat(), (date.today() + timedelta(days=1)).isoformat())
                   .aggregate_max("system:time_start"))
    day = datetime.fromtimestamp(last.millis().getInfo() / 1000, timezone.utc).date()
    img = col.filterDate(day.isoformat(), (day + timedelta(days=1)).isoformat()).select("sm_rootzone_wetness").mean()
    url = _tile(img.clip(_region(ee)), {"min": 0.1, "max": 0.9, "palette": WET_COLORS})
    return {"frames": [{"date": day.isoformat(), "tile_url": url, "note": None}], "source": "NASA SMAP L4 v8 root-zone soil wetness (daily mean)"}


def build_rain(ee):
    col = ee.ImageCollection("UCSB-CHC/CHIRPS/V3/PENTAD")
    last_ms = col.filterDate((date.today() - timedelta(days=120)).isoformat(), date.today().isoformat()).aggregate_max("system:time_start").getInfo()
    end = ee.Date(last_ms).advance(5, "day")
    start = end.advance(-90, "day")
    now = col.filterDate(start, end).sum()
    norm = ee.ImageCollection(ee.List.sequence(2001, 2020).map(
        lambda y: col.filterDate(start.advance(ee.Number(y).subtract(start.get("year")), "year"),
                                 end.advance(ee.Number(y).subtract(start.get("year")), "year")).sum())).mean()
    pct = now.divide(norm.max(1)).multiply(100).updateMask(norm.gte(10))         # skip true deserts, where % is noise
    img = _all_classes(ee, pct, RAIN_BOUNDS).clip(_region(ee, PAKISTAN))
    url = _tile(img, {"min": 0, "max": 5, "palette": RAIN_COLORS})
    upto = (datetime.fromtimestamp(last_ms / 1000, timezone.utc) + timedelta(days=4)).date()
    return {"frames": [{"date": upto.isoformat(), "tile_url": url, "note": "90 days ending"}],
            "source": "CHIRPS v3 rainfall (pentads), 90-day total vs the 2001-2020 average for the same days"}


def build_vci(ee):
    col = ee.ImageCollection("MODIS/061/MOD13A2").select("NDVI")
    latest = col.filterDate((date.today() - timedelta(days=60)).isoformat(), date.today().isoformat()).sort("system:time_start", False).first()
    when = ee.Date(latest.get("system:time_start"))
    doy = when.getRelative("day", "year").add(1)
    hist = col.filterDate("2001-01-01", "2021-01-01").filter(ee.Filter.calendarRange(doy, doy, "day_of_year"))
    lo, hi = hist.min(), hist.max()
    vci = latest.subtract(lo).divide(hi.subtract(lo).max(1)).updateMask(hi.gte(2000))     # NDVI x1e4: keep land that greens up
    img = _classes(ee, ee.Image(1).subtract(vci), [1 - b for b in reversed(VCI_BOUNDS)]).clip(_region(ee, PAKISTAN))
    url = _tile(img, {"min": 0, "max": 3, "palette": list(reversed(VCI_COLORS))})
    day = datetime.fromtimestamp(when.millis().getInfo() / 1000, timezone.utc).date()
    return {"frames": [{"date": day.isoformat(), "tile_url": url, "note": "16 days from"}],
            "source": "MODIS Terra NDVI 1 km (MOD13A2), compared with the same 16 days in 2001-2020"}


def build_buildings(ee):
    fc = ee.FeatureCollection("GOOGLE/Research/open-buildings/v3/polygons").filter(ee.Filter.gte("confidence", 0.75))
    url = _tile(fc.style(color="#f59e0b", fillColor="#f59e0b66", width=0.6), {})
    return {"frames": [{"date": None, "tile_url": url, "note": None}], "source": "Google Open Buildings v3 (confidence 0.75 and over)"}


# ===================================================================== Pakistan's coast
# Three layers for the coastal hazards the Decision Board gained on 9 Dec 2026 (see
# board_coastal.py). All three are cheap: one is a daily global product, two are static.
#
# WHY THESE THREE AND NOT A WAVE MAP. The board's rough-seas lane runs on the Open-Meteo
# Marine point forecast, which is not a raster and cannot be drawn as one; Earth Engine's
# IFS copy carries no wave band (checked against all 157: there is sea surface height and
# surface sea-water velocity, but no significant wave height). So the sea state is shown as
# board entries, and the map answers the three questions the board cannot:
#   where the sea is warm enough to fuel a cyclone, how low the coast lies, and what
#   natural defence is left in front of it.

ARABIAN_SEA = [56.0, 5.0, 78.0, 26.5]       # the genesis region plus Pakistan's coastal water
COAST_STRIP = [60.5, 23.3, 70.0, 26.3]      # Makran coast to the Rann, the only place these layers mean anything

# Sea-surface temperature, deg C. The band edge that matters is 26.5 deg C, the empirical
# threshold below which tropical cyclones do not form:
#   Palmen (1948), Geophysica 3, 26: the observed lower limit on genesis temperature
#   Gray (1968), Mon. Wea. Rev. 96, 669: the same value in the global genesis climatology
#   Dare & McBride (2011), Mon. Wea. Rev. 139, 3798: 26.5 deg C re-tested against 40 years
#     of best-track data and supported as a practical threshold
# NOTE on that last one: Dare & McBride is on hazard_season.py's banned list, and this is
# NOT it creeping back. It was banned there for being cited as evidence of an ARABIAN SEA
# SEASON, which it is not; that ban note itself describes it as "a global SST threshold for
# cyclogenesis", which is exactly and only what it is used for here.
# It is a rule of thumb, not a wall: some studies use 26 or 27 deg C, and warm water alone
# cannot make a storm (low wind shear, mid-level moisture and a vorticity seed are needed
# too). Measured off Pakistan on 6 Dec 2026: 26.91 deg C - above the threshold in midwinter,
# which is exactly why the board does NOT put a level on this and the map only shows it.
SST_BOUNDS = [20, 22, 24, 26.5, 28, 29, 30]
SST_COLORS = ["#2c7bb6", "#74add1", "#c7e3f0", "#fee090", "#fdae61", "#e8513f", "#a50026"]
SST_LABELS = ["20-22 °C", "22-24", "24-26.5 (too cool for a cyclone to form)",
              "26.5-28 (warm enough to fuel one)", "28-29", "29-30", "30 °C and above"]

# Land close to sea level - the low-elevation coastal zone, the standard way of measuring
# who a rising sea and a storm surge can reach:
#   McGranahan, Balk & Anderson (2007), Environ. Urban. 19, 17: defines the LECZ as land
#     under 10 m, and is the source of the 10 m convention used worldwide
#   Hawker et al. (2022), Environ. Res. Lett. 17, 024016: FABDEM, the terrain model used
#     here - Copernicus DEM with building and forest height removed
# FABDEM is the right instrument because a SURFACE model counts mangrove canopy and
# buildings as ground and so hides low land. Over the Indus delta the two were measured
# within 0.2 of a percentage point of each other (49.4 vs 49.5% under 2 m, 62.1 vs 62.3%
# under 5 m, 74.2 vs 74.3% under 10 m), because the delta is mostly bare tidal flat and
# farmland with little to correct - but the terrain model is still the correct one to use.
# THE SEA HAS TO BE MASKED OUT IN TWO STEPS, and the first one alone is a trap. FABDEM
# returns a valid 0 m over open ocean rather than no-data, so an elevation test by itself
# paints the Arabian Sea as "land under 1 m": measured over a box of open sea south of the
# delta, the JRC record alone left 97.2% of it painted, because JRC maps surface water and
# simply has no data over 97% of open ocean - unmasking that to "never water" let the sea
# straight through. MODIS MOD44W is used as the ocean mask because it classifies ocean
# explicitly: over the same three boxes it reads 100% water on open sea, 0.5% on inland
# delta farmland, and 27% on tidal flat (which is honest - a tidal flat IS part water).
# JRC is kept alongside it for creeks and inland water bodies, which it resolves at 30 m
# against MOD44W's 250 m.
LECZ_BOUNDS = [0, 1, 2, 5]
LECZ_COLORS = ["#67000d", "#cb181d", "#fb6a4a", "#fcbba1"]
LECZ_LABELS = ["Under 1 m above sea level", "1-2 m", "2-5 m", "5-10 m"]
LECZ_TOP_M = 10
WATER_OCCURRENCE_PCT = 50       # JRC: water seen in at least half the record is permanent water


def build_coastal_sst(ee):
    """Sea-surface temperature over the Arabian Sea, with the 26.5 °C cyclone line drawn on it."""
    col = ee.ImageCollection("NOAA/CDR/OISST/V2_1").sort("system:time_start", False)
    latest = ee.Image(col.first())
    sst = latest.select("sst").multiply(0.01)            # OISST stores hundredths of a degree
    img = _classes(ee, sst, SST_BOUNDS).clip(_region(ee, ARABIAN_SEA))
    url = _tile(img, {"min": 0, "max": len(SST_COLORS) - 1, "palette": SST_COLORS})
    when = datetime.fromtimestamp(latest.get("system:time_start").getInfo() / 1000, timezone.utc).date()
    return {"frames": [{"date": when.isoformat(), "tile_url": url, "note": "sea temperature on"}],
            "source": ("NOAA Optimum Interpolation SST v2.1, 0.25° daily. The 26.5 °C edge is the "
                       "empirical threshold for tropical cyclone formation (Palmén 1948, Gray 1968, "
                       "re-tested by Dare & McBride 2011). Warm water is fuel, not a forecast.")}


def build_coastal_lowland(ee):
    """Land within 10 m of sea level along the coast: who a surge or a rising sea can reach."""
    dem = ee.ImageCollection("projects/sat-io/open-datasets/FABDEM").select("b1").mosaic()
    ocean = ee.ImageCollection("MODIS/006/MOD44W").first().select("water_mask").unmask(0)
    inland = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0)
    land = (dem.updateMask(dem.lte(LECZ_TOP_M))
            .updateMask(ocean.eq(0))                       # the sea, which FABDEM reports as a valid 0 m
            .updateMask(inland.lt(WATER_OCCURRENCE_PCT)))  # creeks, lakes and permanent river channels
    img = _classes(ee, land, LECZ_BOUNDS).clip(_region(ee, COAST_STRIP))
    url = _tile(img, {"min": 0, "max": len(LECZ_COLORS) - 1, "palette": LECZ_COLORS})
    return {"frames": [{"date": date.today().isoformat(), "tile_url": url, "note": None}],
            "source": ("FABDEM terrain model, 30 m (Hawker et al. 2022). Sea removed with MODIS MOD44W, "
                       "creeks and inland water with the JRC Global Surface Water record. Low-elevation "
                       "coastal zone as defined by McGranahan et al. (2007). Fixed ground height, not a "
                       "flood forecast: 62% of the Indus delta sits within 5 m of sea level.")}


def build_coastal_mangroves(ee):
    """Mangrove forest along the coast - the delta's own sea defence."""
    mg = ee.ImageCollection("LANDSAT/MANGROVE_FORESTS").mosaic()
    img = mg.selfMask().clip(_region(ee, COAST_STRIP))
    url = _tile(img, {"min": 1, "max": 1, "palette": ["#00703c"]})
    return {"frames": [{"date": "2000-01-01", "tile_url": url, "note": "as mapped in"}],
            "source": ("Global mangrove forests, 30 m, year 2000 baseline (Giri et al. 2011, Global Ecol. "
                       "Biogeogr. 20, 154). 506 km² of it lies in the Indus delta. Mangroves take the "
                       "force out of a storm surge and hold the shoreline together, so where they have "
                       "gone the coast behind them is more exposed. This is a 2000 baseline, NOT current "
                       "extent - a newer survey (Global Mangrove Watch) is not in this Earth Engine copy.")}


LAYERS = {
    "heat_index_fc": {"build": build_heat, "temporal": True, "label": "Heat Index Forecast (next 7 days)"},
    # Keeps its original sidebar entry and thumbnail (map-layers.js), so no ews_ thumbnail of its own.
    "ecmwf_temperature_850hPa": {"build": build_t850, "temporal": True, "label": "Temperature (850hPa)", "own_entry": True},
    "ecmwf_precip_type": {"build": build_ptype, "temporal": True, "label": "Precipitation Type"},
    "ecmwf_total_precip": {"build": build_tp, "temporal": True, "label": "Total Precipitation (daily)"},
    "ecmwf_cloud_cover": {"build": build_cloud, "temporal": True, "label": "Cloud Types (low / middle / high)"},
    "ecmwf_snowfall": {"build": build_snow, "temporal": True, "label": "Snowfall (daily)"},
    # Keeps the original "Tropical Cyclone Strike Probability" sidebar slot (key ecmwf_cyclone).
    "ecmwf_cyclone": {"build": build_storm, "temporal": True, "label": "Cyclone & Storm Winds"},
    "ecmwf_accum_precip": {"build": build_accum_precip, "temporal": True, "label": "Accumulated Precipitation (total so far)"},
    "ecmwf_cape": {"build": build_cape, "temporal": True, "label": "Thunderstorm Fuel (CAPE)"},
    "ecmwf_runoff": {"build": build_runoff, "temporal": True, "label": "Surface Runoff (daily)"},
    "ecmwf_soil_moisture": {"build": build_soil_moisture, "temporal": True, "label": "Soil Wetness (top 7 cm, forecast)"},
    "ecmwf_min_temp": {"build": build_cold, "temporal": True, "label": "Frost & Cold (daily minimum)"},
    "ecmwf_temp_2m": {"build": build_temp2m, "temporal": True, "label": "Air Temperature (daily average)"},
    "viirs_fires": {"build": build_fires, "temporal": True, "label": "Active Fires (VIIRS, last 10 days)"},
    "s5p_no2": {"build": build_no2, "temporal": True, "label": "NO2 from Satellite (last 10 days)"},
    "s5p_aerosol": {"build": build_aerosol, "temporal": True, "label": "Smoke & Dust Index (last 10 days)"},
    "smap_rootzone": {"build": build_smap, "temporal": False, "label": "Soil Wetness (root zone, latest)"},
    "rain_vs_normal": {"build": build_rain, "temporal": False, "label": "Rain vs Normal (last 90 days)"},
    "vegetation_cond": {"build": build_vci, "temporal": False, "label": "Vegetation Condition (drought stress)"},
    "open_buildings": {"build": build_buildings, "temporal": False, "label": "Building Footprints (Google)"},
    "coastal_sst": {"build": build_coastal_sst, "temporal": False, "label": "Sea Temperature & Cyclone Fuel (Arabian Sea)"},
    "coastal_lowland": {"build": build_coastal_lowland, "temporal": False, "label": "Coast Near Sea Level (within 10 m)"},
    "coastal_mangroves": {"build": build_coastal_mangroves, "temporal": False, "label": "Mangroves (coastal defence, year 2000)"},
}

def frame_dir(key):
    return os.path.join(settings.MEDIA_ROOT, "ews_layers", key)


def corners(box):
    w, s, e, n = box
    return [[w, n], [e, n], [e, s], [w, s]]


# ----------------------------------------------- throttled frame fetches
# Earth Engine rate-limits the THUMBNAIL endpoint, which is how every temporal slider frame
# is fetched (render() below). WORKERS caps the fetches for ONE slider, but nothing capped
# the total: the decision board asks for ten ECMWF layers at once, each starting its own
# pool, so up to forty thumbnail requests were in flight together.
#
# Measured on this project on 1 January 2027: asking for the ten board layers at once left
# EIGHT of them raising "429 Too Many Requests" from /v1/projects/.../thumbnails/..., which
# is why every ECMWF row on the board read Unavailable at the same moment. The daily quota
# was NOT spent - a single layer asked for on its own built cleanly seconds later. So the
# answer is to queue the work rather than to ask for less of it.
THUMB_WORKERS = 6           # concurrent thumbnail fetches across ALL sliders, process-wide
THUMB_TRIES = 5
THUMB_WAIT_S = 2.0          # doubles each attempt: 2 / 4 / 8 / 16 s
THUMB_WAIT_MAX_S = 30.0     # never sleep longer than this, whatever Retry-After asks for
_THUMB_GATE = threading.Semaphore(THUMB_WORKERS)


def _throttled(e):
    """Is this failure worth waiting out? Only a rate limit is.

    The twin of district_reports._is_throttle, kept separate rather than imported because
    district_reports imports THIS module, so importing it back would be circular. A missing
    asset or an expired credential fails again in ten seconds exactly as it failed now, so
    waiting is only ever right for a throttle."""
    msg = str(e).lower()
    return ("too many requests" in msg or "rate limit" in msg or "quota" in msg
            or "concurrency" in msg or "429" in msg)


def _retry_after(resp, fallback):
    """How long to wait after a 429, bounded.

    Retry-After is honoured only while it is SHORT. Measured on another feed in December
    2026: a spent daily allowance answered Retry-After: 49694 (13.8 hours), urllib3 slept on
    it inside the request where the timeout could not see it, and the whole board hung until
    the browser gave up. A throttle that cannot be waited out is a failure to report, not a
    wait to take."""
    try:
        hinted = float(resp.headers.get("Retry-After") or 0)
    except (TypeError, ValueError):
        hinted = 0
    return min(hinted, THUMB_WAIT_MAX_S) if hinted > 0 else fallback


def _fetch_frame(make_url, what):
    """Render one frame in Earth Engine and fetch it. Returns the PNG bytes.

    `make_url` is called INSIDE the gate, because getThumbURL is itself an Earth Engine
    request against the same limit. Raises the last failure if it never succeeds, so a layer
    that truly cannot be built still reports why - get() then serves the previous frames
    marked stale, exactly as it did before."""
    wait = THUMB_WAIT_S
    for attempt in range(1, THUMB_TRIES + 1):
        with _THUMB_GATE:
            try:
                r = requests.get(make_url(), timeout=180)
            except Exception as e:                                # noqa: BLE001
                if not _throttled(e) or attempt == THUMB_TRIES:
                    raise
                nap = wait
            else:
                if r.status_code != 429:
                    r.raise_for_status()
                    return r.content
                if attempt == THUMB_TRIES:
                    r.raise_for_status()                          # surface the 429 itself
                nap = _retry_after(r, wait)
        # Sleep OUTSIDE the gate: a frame that is backing off must not hold a slot another
        # slider could be using.
        log.warning("earth engine throttled %s (attempt %d/%d), waiting %.0f s",
                    what, attempt, THUMB_TRIES, nap)
        time.sleep(nap)
        wait = min(wait * 2, THUMB_WAIT_MAX_S)


def render(key, out):
    """Turn each frame's Earth Engine image into a saved PNG; reuse files already on disk."""
    folder = frame_dir(key)
    os.makedirs(folder, exist_ok=True)
    region = _ee().Geometry.Rectangle(out["region"], None, False)

    def one(f):
        name = f"{f['date']}_{f.pop('tag')}"
        path = os.path.join(folder, name + ".png")
        img = f.pop("image")
        if not os.path.exists(path):
            png = _fetch_frame(
                lambda: img.getThumbURL({"region": region, "dimensions": out["width"],
                                         "crs": "EPSG:3857", "format": "png"}),
                f"{key} frame {name}")
            tmp = path + ".part"
            # 64-colour palette PNG: 2-3x smaller for smooth colour ramps, no visible change on the map.
            with Image.open(io.BytesIO(png)) as im:
                im.convert("RGBA").quantize(64, method=Image.Quantize.FASTOCTREE).save(tmp, "PNG", optimize=True)
            os.replace(tmp, path)
        # Served from /media/ like the GEFS frames: nginx sends the file in production, Django never touches it.
        f["url"] = f"{settings.MEDIA_URL}ews_layers/{key}/{name}.png"
        return name + ".png"

    with ThreadPoolExecutor(WORKERS) as ex:
        keep = set(ex.map(one, out["frames"]))
    for old in os.listdir(folder):                    # drop days that left the window and superseded runs
        if old not in keep:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    out["coordinates"] = corners(out.pop("region"))
    out.pop("width", None)


# CAMS layers keep their original sidebar entries and thumbnails (map-layers.js).
LAYERS.update({k: {"build": (lambda ee, k=k: build_cams(ee, k)), "temporal": True, "label": k, "own_entry": True} for k in CAMS})

_cache = {}                      # key -> (built_at, payload)
_failed = {}                     # key -> (failed_at, message)
_locks = {k: threading.Lock() for k in LAYERS}


def get(key):
    """Payload for one layer, built at most once per CACHE_S (and never by two requests at once)."""
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_S:
        return hit[1]
    with _locks[key]:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_S:
            return hit[1]
        bad = _failed.get(key)
        if bad and time.time() - bad[0] < FAIL_S:
            if hit:
                return {**hit[1], "stale": True}
            raise RuntimeError(bad[1])
        t0 = time.time()
        try:
            out = LAYERS[key]["build"](_ee())
            if LAYERS[key]["temporal"]:
                render(key, out)
        except Exception as e:
            msg = f"{type(e).__name__}: {str(e)[:160]}"
            _failed[key] = (time.time(), msg)
            log.warning("ews layer %s failed: %s", key, msg)
            if hit:                                   # keep showing the last good one, marked stale
                return {**hit[1], "stale": True}
            raise RuntimeError(msg)
        out.update({"key": key, "label": LAYERS[key]["label"], "temporal": LAYERS[key]["temporal"],
                    "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "stale": False})
        _cache[key] = (time.time(), out)
        _failed.pop(key, None)
        log.info("ews layer %s built in %.1fs (%d frames)", key, time.time() - t0, len(out["frames"]))
        return out


class EwsLayerFramesView(View):
    """GET /api/ews-layers/<key>/ - tile addresses for a layer (one per frame)."""

    def get(self, request, key):
        if key not in LAYERS:
            return JsonResponse({"error": "unknown layer"}, status=404)
        try:
            out = get(key)
        except RuntimeError as e:
            return JsonResponse({"error": "layer unavailable", "detail": str(e)}, status=503)
        r = JsonResponse(out)
        r["Cache-Control"] = "private, max-age=600"
        return r



class EwsLayerTileView(View):
    """GET /api/ews-layers/<key>/tile/<z>/<x>/<y> - redirect to the Earth Engine tile (on/off layers)."""

    def get(self, request, key, z, x, y):
        if key not in LAYERS or LAYERS[key]["temporal"]:
            return JsonResponse({"error": "unknown layer"}, status=404)
        try:
            url = get(key)["frames"][0]["tile_url"]
        except (RuntimeError, IndexError, KeyError):
            return JsonResponse({"error": "layer unavailable"}, status=503)
        r = HttpResponseRedirect(url.replace("{z}", str(z)).replace("{x}", str(x)).replace("{y}", str(y)))
        r["Cache-Control"] = "private, max-age=1800"
        return r
