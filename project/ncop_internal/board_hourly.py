"""Three-hourly district levels, for the board's rolling 24 / 48 / 72 hour windows.

WHY THIS EXISTS. Every hazard on the board is bucketed by PKT calendar day, so the day player
steps a day at a time. For the rolling hour windows that is too coarse to be useful: a 24 hour
window spans one or two day buckets, and stepping it shows one or two frames. This module gives
those windows a sub-daily series, so the map moves through the window the way the weather does.

WHY THREE HOURS, AND NOT ONE. Three hours is the IFS's own output step. ECMWF publishes the
open forecast at steps 0 to 144 by 3, then 150 to 360 by 6 (ECMWF, "Real-time forecasts from
IFS and AIFS", open-data dataset documentation). Every rolling window here ends at or before
72 h, so the whole series sits inside the 3-hourly part. An hourly slider would have to
interpolate between published steps, which would draw a curve the model never issued - a
forecast of NCOP's own invention presented as ECMWF's. The step is the model's, not a
preference.

NO THRESHOLD IS INVENTED HERE. This is the part that matters for a warning system. Each lane
keeps the bounds, the ladder and the >= 10% area-share rule it already uses on the daily board;
all that changes is the window the value is read over. That is only sound where a lane's
threshold carries no duration of its own, so the lanes split in two:

  INTENSITY LANES - cold, heat, wind, storm. Their bounds are a temperature, a gust speed, a
  heat index, an energy. "Gale is 62 km/h" is true of a 3 hour maximum exactly as it is of a
  daily one, so the IFS's own 3 hour window fields (min_2m_temperature_last_3h,
  max_10m_wind_gust_last_3h) and instantaneous fields are graded against the unchanged bounds.

  ACCUMULATION LANES - rain, snow. Their bounds are millimetres IN A DAY. 50 mm in three hours
  is not the same event as 50 mm in a day, and grading a 3 hour total against a daily band would
  under-read every step by roughly eight times. So these lanes are graded on a ROLLING 24 HOUR
  TOTAL ending at each step: the published band keeps its published meaning, and the series
  still moves every three hours because the window slides. A rolling 24 hour accumulation is
  established operational practice rather than a WMO standard - the Hong Kong Observatory's
  rainstorm warnings are defined on rainfall in the preceding 24 hours - and WMO-No. 1072
  (Manual on Flood Forecasting and Warning) states threshold alarms the same way, as an
  accumulation exceeding a figure within a given period.

WHAT A STEP MEANS FOR FOG, and why this lane is neither of the two kinds above. Fog's level
is not a band on one number: a 94% humidity GATE has to pass first, and the Fog Stability
Index then grades what passed it (hazard_fog.RH_GATE records the measurement behind that
ordering - the index alone put 138 of 141 districts in its high-chance class). So the lane
calls hazard_fog.district_levels directly and a step is graded by the identical code a day
is: same gate, same published classes, same >= 10% area share, same point-and-corridor Watch.

Fog is also the lane that gains the MOST from a step, because its daily value is already only
two steps. The daily lane reads the index at 00 and 03 UTC - local dawn - and keeps the lowest,
because radiation fog forms overnight and a daily mean would wash the signal away entirely. A
three-hourly series does not wash it away; it shows it. Fog forming before dawn, holding
through the morning and clearing by noon is exactly what a control room needs from this hazard,
because the question the motorway police actually ask is when the M-2 reopens, not whether
today was foggy.

The honest limit, and it is a different one from the other lanes. FSI's class edges were fitted
for radiation fog assessed on a cooling night, in Germany and at US Air Force stations in the
late 1970s. Read at 2pm the index still states whether the column is fog-favourable AT THAT
MOMENT - and a winter episode where fog never lifts is precisely the case that closes roads -
but those hours are outside the calibration the published classes came from. The threshold is
not invented here, which is this module's covenant; it is a published threshold read at an hour
its authors did not test. The series says so rather than implying a validated hourly forecast.

Observed station visibility is deliberately NOT folded into this series. It is a measurement of
the past, the rest of the series is one run's forecast, and splicing the two would present a
seam as a single curve. The daily board keeps observations on today's lane, where they belong.

THE JOIN, AND ITS LIMIT. A rolling 24 hour window ending early in the forecast reaches back
before the run started. Those hours are taken from the run 24 h earlier, which covers every
step below h = 24 with leads it certainly carries. Both halves are IFS forecasts, but the
earlier half is a staler one, so any step built across the join is marked `blended` and the
board says so rather than presenting a seam as a single forecast.

COST. Earth Engine is asked only for 3-hourly INCREMENTS and step values - never for a rolling
window - and every window is summed afterwards in NumPy. That keeps one computePixels per
quantity with a small graph, instead of one per step. Measured 21 Dec 2026 on the live 00Z run:
24 three-hourly bands cost 1.0-1.6 s per quantity, the same as the 15 daily bands the reports
already ask for, because the cost is the 73 x 59 grid and not the band count.
"""
import logging
import threading
import time
from datetime import datetime, timedelta, timezone

import numpy as np

from . import district_reports as dr

log = logging.getLogger(__name__)

STEP_H = 3                      # the IFS's own step out to 144 h; see the module docstring
# The longest rolling window the board offers is 72 h FROM NOW, and "now" is always some
# hours past the run: the 00Z run is typically 8-12 h old by the time the board is read, so
# a series that stopped at lead 72 would stop short of the window by exactly that age. 96 h
# covers the oldest run NCOP will serve and still sits inside the 3-hourly part of the
# forecast, which ends at 144 h. Steps past the window are simply never asked for.
MAX_H = 96
ROLL_H = 24                     # the window an accumulation band is defined over
PREV_BACK_H = 24                # the run used to complete a window that reaches before this one
CACHE_S = 1800
# No SOURCE_IDS here on purpose. This module publishes no hazard of its own: it is the
# board's existing lanes read on a shorter window, from the same run and the same bands,
# so declaring a source would claim a lane the board does not report.

STEPS = list(range(STEP_H, MAX_H + 1, STEP_H))          # 3, 6, ... 96

# lane -> how its value is read at a step, and which published spec grades it.
#   "step" - the IFS field AT that step, graded on the lane's own unchanged bounds
#   "roll" - a rolling 24 h accumulation ending at that step, graded on the lane's daily bounds
LANES = {
    "cold":  {"kind": "step", "spec": "MINTEMP",
              "basis": "Lowest 2 m temperature in the 3 hours ending at the step "
                       "(IFS min_2m_temperature_last_3h), on the frost bands the daily lane uses."},
    "wind":  {"kind": "step", "spec": "STORM",
              "basis": "Strongest 10 m gust in the 3 hours ending at the step "
                       "(IFS max_10m_wind_gust_last_3h), on the same gale-to-extreme bands."},
    "storm": {"kind": "step", "spec": "CAPE",
              "basis": "Most-unstable CAPE at the step, on the same instability bands. CAPE is "
                       "an instantaneous field, so a step reads it more faithfully than a day does."},
    "heat":  {"kind": "step", "spec": "HEAT",
              "basis": "Heat index at the step from 2 m temperature and dewpoint, on the same "
                       "feels-like bands."},
    "rain":  {"kind": "roll", "spec": "RAIN",
              "basis": "Rain and melted snow in the 24 hours ENDING at the step, on the daily "
                       "bands unchanged. A 3 hour total would not mean what a daily band means."},
    "snow":  {"kind": "roll", "spec": "SNOW",
              "basis": "Snowfall as melted water in the 24 hours ENDING at the step, weighted by "
                       "precipitation type exactly as the daily lane weights it."},
    # GATE LANE - fog. Not an intensity band and not an accumulation, so it is neither of the
    # two kinds above: the level comes from a humidity GATE and then an index class, and both
    # are hazard_fog's own (hazard_fog.district_levels is called directly, so a step is graded
    # by the identical code a day is). See the module docstring's "WHAT A STEP MEANS FOR FOG".
    "fog":   {"kind": "gate", "spec": None,
              "basis": "The Fog Stability Index at the step, behind the same 94% humidity gate "
                       "and on the same published classes as the daily lane. Every term of the "
                       "index is an instantaneous field, so a step reads it directly - this is "
                       "the one lane whose daily value is itself only two steps (dawn), so the "
                       "series shows what the day cannot: fog forming overnight and clearing."},
    # SERIES LANE - dust. The only lane that is not Earth Engine at all: CAMS arrives from
    # Open-Meteo as an hourly series per district centroid, which NCOP was already fetching
    # and then averaging into whole days. Nothing new is requested and nothing new is graded -
    # the published bounds are a 24-HOUR mean, so the lane reads board_dust's own rolling
    # 24-hour mean, which keeps them meaning what they say.
    "dust":  {"kind": "series", "spec": None,
              "basis": "Dust averaged over the 24 hours ENDING at the step (CAMS via "
                       "Open-Meteo, hourly), on the same WHO-derived bounds as the daily "
                       "lane. A single hour graded against a 24-hour guideline would "
                       "over-read a passing dust front, so the window slides instead."},
}

_CACHE = {"run": None, "at": 0.0, "doc": None}
_LOCK = threading.Lock()


def _spec(name):
    """The lane's published spec, with the exposure roll-ups switched off.

    The bounds, the ladder, the `cold` flag and the area share are the daily lane's own, so a
    step is graded by exactly the rule a day is. What is dropped is `exposure_from`, which makes
    `frame_record` count people and assets per level: useful once a day, 144 times over for a
    slider, and nothing the player shows.
    """
    s = dict(getattr(dr, name))
    s["exposure_from"] = None
    return s


def _col(ee, run_dt):
    return ee.ImageCollection("ECMWF/NRT_FORECAST/IFS/OPER").filter(
        ee.Filter.eq("creation_time", int(run_dt.timestamp() * 1000)))


def _bands(ee, run_dt, prev_dt):
    """One image list per lane: what Earth Engine is actually asked for.

    Only 3-hourly increments and step values. Every rolling window is summed from these in
    NumPy afterwards, so the graph stays small and the call count stays at one per lane.
    """
    from . import ews_layers as ews
    cur, prev = _col(ee, run_dt), _col(ee, prev_dt)

    def at(col, h):
        return ee.Image(col.filter(ee.Filter.eq("forecast_hours", int(h))).first())

    def acc(col, h, band):
        return ee.Image(0) if h <= 0 else at(col, h).select(band)

    def rain_inc(col, h):                      # mm falling in the 3 hours ending at lead h
        return (acc(col, h, "total_precipitation_sfc")
                .subtract(acc(col, h - STEP_H, "total_precipitation_sfc")).multiply(1000).max(0))

    def snow_inc(col, h):
        # The daily lane splits precipitation into snow by TYPE, counting codes 5 and 6 whole and
        # 7 (freezing/mixed) as half. The same remap is applied per 3 hour chunk here, so a chunk
        # is weighted the way the day is rather than by a different rule.
        frac = at(col, h).select("precipitation_type_sfc").remap([5, 6, 7], [1, 1, 0.5], 0)
        return rain_inc(col, h).multiply(frac)

    out = {}
    out["cold"] = [at(cur, h).select("min_2m_temperature.*").rename("t") for h in STEPS]
    out["wind"] = [at(cur, h).select("max_10m_wind_gust.*").rename("g").multiply(3.6) for h in STEPS]
    out["storm"] = [at(cur, h).select("most_unstable_convective_available_potential_energy_sfc")
                    for h in STEPS]
    out["heat"] = [ews._heat_index_image(
        ee, at(cur, h).select(["temperature_2m_sfc", "dewpoint_temperature_2m_sfc"])) for h in STEPS]
    # Accumulation lanes: this run's increments, then the earlier run's increments for the hours
    # that sit before this run began. PREV_BACK_H = 24 means lead h of the earlier run is the
    # same wall-clock 3 hours as lead h - 24 of this one, so leads 3..24 there cover every step
    # below h = 24 here.
    back = list(range(STEP_H, PREV_BACK_H + 1, STEP_H))
    out["rain"] = ([rain_inc(cur, h) for h in STEPS] + [rain_inc(prev, h) for h in back])
    out["snow"] = ([snow_inc(cur, h) for h in STEPS] + [snow_inc(prev, h) for h in back])
    # Fog: the index first, then the humidity, as one stack of 2 x len(STEPS) split after the
    # compute. Two quantities travel instead of the six raw fields they are built from.
    from . import hazard_fog as hfog
    fog_pairs = [hfog.step_fsi_rh(ee, cur, h) for h in STEPS]
    out["fog"] = [f for f, _ in fog_pairs] + [r for _, r in fog_pairs]
    return out, len(back)


def _roll(cur_inc, prev_inc):
    """The rolling 24 h total ending at each step, summed from 3-hourly increments.

    cur_inc[i] is the 3 hours ending at STEPS[i]; prev_inc[j] is the 3 hours ending at lead
    (j+1)*STEP_H of the run 24 h earlier, which is the 3 hours ending at STEPS[i] - 24 here.
    """
    n = ROLL_H // STEP_H                       # eight 3-hour chunks in a 24 hour window
    out, blended = [], []
    for i in range(len(cur_inc)):
        take = cur_inc[max(0, i - n + 1): i + 1]
        short = n - len(take)                  # chunks that fall before this run started
        tot = np.sum(take, axis=0)
        if short:
            # the matching chunks of the earlier run: its last `short` chunks before our start
            tot = tot + np.sum(prev_inc[len(prev_inc) - short:], axis=0)
        out.append(tot)
        blended.append(bool(short))
    return out, blended


def _fog_lane(cfg, grids, idx, blended):
    """One step of fog, graded by hazard_fog's own rule.

    `grids` is the index for every step followed by the humidity for every step. Nothing is
    decided here: district_levels applies the gate, the published classes, the >= 10% area
    share and the point-and-corridor Watch, all of them hazard_fog's.
    """
    from . import hazard_fog as hfog
    n = len(STEPS)
    starts = dr.raster()["starts"]
    levels, values = [], []
    for fsi_g, rh_g in zip(grids[:n], grids[n:]):
        lvl, _cum, _px, fsi, _rh = hfog.district_levels(dr.pixel_values(fsi_g, idx),
                                                        dr.pixel_values(rh_g, idx))
        levels.append([int(x) for x in lvl])
        # The district's most fog-favourable pixel, which is the minimum - the same number the
        # daily lane publishes as fsi_min, not a mean that would wash it out.
        mn = np.fmin.reduceat(np.where(np.isfinite(fsi), fsi, np.nan), starts)
        values.append([None if not np.isfinite(x) else round(float(x), 1) for x in mn])
    return {"basis": cfg["basis"], "kind": cfg["kind"], "unit": "FSI",
            # No band bounds: the ladder here is a gate plus two published classes, not a
            # sequence of edges on one number, so the thresholds travel instead.
            "bounds": None, "cold": True,
            "thresholds": {"high": hfog.FSI_HIGH, "moderate": hfog.FSI_MODERATE,
                           "rh_gate": hfog.RH_GATE},
            "levels": levels, "values": values, "blended": blended}


def _series_lane(cfg, run_dt, nd):
    """Dust: an hourly series that already exists, sampled at the board's own steps.

    No Earth Engine, no new request. Open-Meteo returns PKT local times for this feed
    (timezone=Asia/Karachi), so each step's wall clock is converted to PKT and looked up by
    the hour. A step with no matching hour - past the end of what CAMS publishes, which is
    about four days - is reported as missing rather than carried forward from the last hour
    that had a value.

    The same happens at the other end, and it is not a fault. past_days=1 means CAMS starts at
    00:00 PKT yesterday, so the earliest window this lane can CLOSE ends at 23:00 PKT yesterday.
    A run old enough to have steps before that - measured 29 Dec 2026 on a 12Z run roughly 18 h
    old, whose +3 h step is 20:00 PKT the previous evening - leaves those steps empty. They are
    steps in the PAST, which no rolling window the board offers ever shows, so every step an
    operator can actually see is filled. Reporting them empty is the honest answer; filling them
    would mean averaging over fewer than 24 hours and calling it a 24-hour mean.
    """
    from . import board_dust as bd
    state, doc = bd.forecast()
    if state != "ok":
        raise RuntimeError((doc or {}).get("error") or "dust forecast unavailable")
    roll = doc.get("rolling") or {}
    levels, values = [], []
    for h in STEPS:
        when = (run_dt + timedelta(hours=h)).astimezone(bd.PKT).strftime("%Y-%m-%dT%H:00")
        lv, vv = [0] * nd, [None] * nd
        for i, series in roll.items():
            i = int(i)
            if i >= nd:
                continue
            m = series.get(when)
            if m is None:
                continue
            lv[i], vv[i] = bd.level_of(m), round(float(m), 1)
        levels.append(lv)
        values.append(vv)
    return {"basis": cfg["basis"], "kind": cfg["kind"], "unit": "\u00b5g/m\u00b3",
            "bounds": list(bd.BOUNDS), "cold": False,
            "levels": levels, "values": values, "blended": [False] * len(STEPS),
            # Said plainly: CAMS reaches about four days, so the later steps of a 72 h window
            # are real but the lane simply stops where the feed does.
            "roll_h": bd.ROLL_H}


def without_values(doc):
    """The series with each lane's per-district VALUES left off - what the board is served.

    MEASURED 29 December 2026 on the live 00Z run: `values` was 183,974 bytes of a 275,788
    byte payload - 66.7% of it - and the browser reads NONE of it. Every consumer in
    frontend/ reads `levels` only (decision-board.js's player and hourSplit, and
    board-reports.js's hourRanges), which is 30%. The numbers are 32 steps x 163 districts
    of floats PER LANE, and a lane is added to this module every time a hazard is found to
    have a sub-daily source, so the waste grows with the feature.

    This endpoint is polled every ten minutes by every operator, which its own docstring
    already calls out as the reason the series is kept off the board document. Serving two
    thirds of it for nobody is the same mistake one level down.

    The values are still COMPUTED and still CACHED - they cost nothing extra to make, being a
    by-product of grading, and a few hundred kB once per run on the server is not worth a
    second cache entry or an Earth Engine rebuild to avoid. They are available on request
    (?values=1) for provenance and for checking a lane against its daily twin. A shallow copy
    per lane: the big `levels` arrays are shared, not duplicated.
    """
    return {**doc, "lanes": {h: {k: v for k, v in lane.items() if k != "values"}
                             for h, lane in (doc.get("lanes") or {}).items()}}


def build(force=False):
    """The 3-hourly series: for each lane, a district level per step. Cached per run."""
    from . import ews_layers as ews
    ee = ews._ee()
    run_dt, _ = ews.ifs_run(ee)
    with _LOCK:
        hit = _CACHE["doc"]
        if hit and _CACHE["run"] == run_dt and not force and time.time() - _CACHE["at"] < CACHE_S:
            return hit
    prev_dt = run_dt - timedelta(hours=PREV_BACK_H)
    t0 = time.time()
    imgs, nback = _bands(ee, run_dt, prev_dt)
    g = dr._EC
    idx = dr.cell_index(g["west"], g["north"], g["res"], -g["res"], g["cols"], g["rows"])

    lanes, status = {}, []
    for h, cfg in LANES.items():
        t = time.time()
        # A series lane has no Earth Engine images to evaluate - its numbers are already
        # fetched - so it must branch BEFORE the compute, not after it.
        if cfg["kind"] == "series":
            try:
                lanes[h] = _series_lane(cfg, run_dt, len(dr.raster()["meta"]))
                status.append({"id": h, "ok": True, "seconds": round(time.time() - t, 2)})
            except Exception as e:                       # noqa: BLE001 - one lane, not the series
                log.warning("hourly lane %s failed: %s", h, e)
                status.append({"id": h, "ok": False, "note": str(e)[:160]})
            continue
        try:
            grids = dr._compute_stack(ee, [im.toFloat() for im in imgs[h]])
        except Exception as e:                           # noqa: BLE001 - one lane, not the series
            log.warning("hourly lane %s failed: %s", h, e)
            status.append({"id": h, "ok": False, "note": str(e)[:160]})
            continue
        blended = [False] * len(STEPS)
        if cfg["kind"] == "gate":
            lanes[h] = _fog_lane(cfg, grids, idx, blended)
            status.append({"id": h, "ok": True, "seconds": round(time.time() - t, 2)})
            continue
        if cfg["kind"] == "roll":
            vals, blended = _roll(grids[:len(STEPS)], grids[len(STEPS):])
        else:
            vals = grids
        spec = _spec(cfg["spec"])
        levels, means = [], []
        for v in vals:
            rec = dr.frame_record(dr.pixel_values(v, idx), spec)
            levels.append(rec["level"])
            means.append(rec["mean"] if spec.get("value") != "max" else rec["max"])
        lanes[h] = {"basis": cfg["basis"], "kind": cfg["kind"], "unit": spec.get("unit"),
                    "bounds": spec.get("bounds"), "cold": bool(spec.get("cold")),
                    "levels": levels, "values": means, "blended": blended}
        status.append({"id": h, "ok": True, "seconds": round(time.time() - t, 2)})

    doc = {
        # Levels are arrays in district-raster order; the names travel with them so the board
        # matches by NAME and cannot be silently mis-indexed if either order ever changes.
        "districts": [m["name"] for m in dr.raster()["meta"]],
        "run": run_dt.isoformat(), "prev_run": prev_dt.isoformat(),
        "step_h": STEP_H, "window_h": MAX_H, "roll_h": ROLL_H,
        "steps": [{"h": h, "time": (run_dt + timedelta(hours=h)).isoformat()} for h in STEPS],
        "lanes": lanes, "status": status,
        "daily_only": "Every other lane keeps its daily level inside an hour window: nothing "
                      "sub-daily is published for it, and repeating a day's level every three "
                      "hours would look like a finer forecast than there is.",
        "build_s": round(time.time() - t0, 2),
    }
    with _LOCK:
        _CACHE.update({"run": run_dt, "at": time.time(), "doc": doc})
    return doc
