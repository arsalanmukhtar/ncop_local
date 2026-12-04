# project/ncop_internal/decision_board.py
# ---------------------------------------------------------------------------
# NCOP Decision Board: which districts need attention, for what, how many
# people, how soon, and how sure — from data NCOP already holds.
#
# Every hazard is put on ONE ladder, 0-4: Normal, Watch, Advisory, Warning,
# Severe. The mapping from each source's own scale is fixed below (MAPPINGS)
# and shown to the user; it is a proposal that still needs NDMA sign-off.
#
# Sources (in-process, sharing their own caches; nothing is fetched twice):
#   ECMWF district reports (district_reports.py): rain (rain only: snow
#     removed), snow, heat, wind, and area-wide landslide / snow-slide chance
#   Air pollution: the National Air Quality Watch (station PM2.5 and its
#     station-corrected forecast, read from its saved snapshot, so no extra
#     calls) for districts with a Watch city; elsewhere the Hawanama PM2.5
#     forecast (beta), marked low confidence and kept out of people totals
#   NASA LHASA2 landslide nowcast per district (lhasa2_districts.py): a second
#     opinion on NCOP's landslide rule, Advisory at most on its own
#   National Flood Watch (flood_ews.watch) and Food Security Watch
#     (foodsec_watch.watch) district levels; Food is a BACKGROUND lane (slow,
#     not a hazard of the coming days): shown, not ranked unless switched on
#   PMD warning polygons (GCOP /api/pmd/monitor/warnings/), reduced on the
#     server to the share of each district they cover
#   Inbox only (never district levels): World Natural Disasters events in and
#     around Pakistan (it already merges USGS, GDACS and other feeds, so they
#     are not called separately), plus changes in the Watches and PMD.
#
# Rules from the design: a source older than its normal refresh is flagged
# stale and its confidence lowered, never dropped; global feeds can raise
# attention but district levels come from PMD, FFD-based Flood Watch, NCOP's
# Watches and the forecast; every number carries its source and time.
#
# Cost: one document built in a background thread at most every 10 minutes
# (cached in memory, ~100-200 KB JSON). PMD warnings (a 25 MB GeoJSON) are
# fetched at most every 30 minutes and reduced at once to a few hundred
# district entries; the raw polygons are not kept.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import requests
from django.conf import settings
from django.http import HttpResponseNotModified, JsonResponse
from django.views import View

from . import board_method
from . import district_reports as dr

log = logging.getLogger(__name__)

PKT = timezone(timedelta(hours=5))
LADDER = ["Normal", "Watch", "Advisory", "Warning", "Severe"]
LADDER_COLORS = ["#9ca3af", "#facc15", "#f97316", "#dc2626", "#7e1d6b"]
BUILD_EVERY_S = 600
RETRY_PREPARING_S = 60          # a board built while a source was still being prepared is rebuilt sooner
PMD_EVERY_S = 1800
GCOP = getattr(settings, "GCOP_BASE_URL", "http://172.18.7.21:8000")
AREA_SHARE = 0.10            # a level counts for a district when it covers >= 10% of the district (as elsewhere in NCOP)
PAK_BOX = (60.5, 23.3, 78.0, 37.2)      # lon/lat window for the inbox (Pakistan and its borders)

HAZARDS = {
    "rain": "Heavy rain", "snow": "Snow", "heat": "Heat", "cold": "Cold", "wind": "Strong wind",
    "storm": "Thunderstorms",
    "landslide": "Landslides", "avalanche": "Snow slides", "air": "Air pollution",
    "flood": "River floods", "glof": "Glacial-lake floods",
    "food": "Food insecurity", "drought": "Drought", "pmd": "PMD warning",
}
# Background lane: slow-changing context shown in the district card, not used to rank
# districts unless the operator switches it on.
LANES = {"food": "background", "drought": "background"}
# Shown in the board: how each source's own scale becomes 0-4.
MAPPINGS = {
    "rain": ("Daily rain (ECMWF, snow removed), the highest band covering at least 10% of the district: 10-25 mm Watch · 25-50 mm Advisory · 50-100 mm Warning · 100 mm+ Severe. "
             "Three other models are read on the same bands (PMD WRF, Canada's GDPS, NOAA GEFS): each that agrees raises confidence, each showing under 10 mm "
             "lowers it; where ECMWF is quiet but two or more others show Advisory or worse, the lower of their two levels is added with low confidence. "
             "PMD station rain (observed, last 24 h) counts for today when a station has reported in the last 3 hours"),
    "snow": "Daily new snow (ECMWF), the highest band covering at least 10% of the district: 2-5 cm Watch · 5-10 cm Advisory · 10-20 cm Warning · 20 cm+ Severe",
    "heat": "Afternoon heat index (ECMWF): 27-32 °C Watch · 32-41 Advisory · 41-54 Warning · 54+ Severe (NOAA heat index bands)",
    "cold": ("Average air temperature over the day (ECMWF 2 m), the coldest band covering at least 10% of the district: "
             "5 °C or below Watch · 0 or below Advisory · -5 or below Warning · -10 or below Severe. A daily MEAN of 5 °C is "
             "already a cold day for Pakistan (Lahore's December mean is about 12 °C); at 0 and below, standing water freezes "
             "all day. This is free air temperature, not a frost forecast for a particular field"),
    "wind": "Strongest gust of the day (ECMWF): 62-89 km/h Watch · 89-118 Advisory · 118-150 Warning · 150+ Severe",
    "glof": ("PMD's own alert state at a glacier-lake gauge, read live from PMD's Parameters API: "
             "Warning (state 40-69) Advisory · Pre-alarm (70-89) Warning · Alarm (90+) Severe. Only the gauge "
             "elements may raise a level - water level, discharge and the on-site alarm button - because PMD "
             "puts alarm bands on battery voltage and air temperature too, and a flat battery is not a flood. "
             "A station silent for more than 48 hours is Inactive whatever state PMD last stamped on it, and a "
             "reading outside what the sensor can physically measure is treated as a fault, not an alert. One "
             "gauge speaks for one valley: a lake can burst above a gauge that never sees it coming"),
    "storm": ("Thunderstorm fuel (ECMWF most-unstable CAPE, the day's peak) WITH at least 10 mm of rain forecast the same day: "
              "1,000-2,500 J/kg Watch · 2,500-4,000 Advisory · 4,000+ Warning. Never Severe: what makes a thunderstorm "
              "damaging rather than ordinary is deep-layer wind shear, which NCOP does not carry, so the worst case cannot be "
              "told apart here. CAPE without rain is not reported at all - it is fuel, not a forecast"),
    "landslide": ("NCOP landslide rule (rain over 1-3 days vs the Kashmir Himalaya curve, on slopes that slide easily): possible → Advisory · high chance → Warning. "
                  "NASA LHASA2 nowcast (today) is a second opinion: where it agrees (50%+ probability over at least 10% of the district) confidence goes up, "
                  "where it shows nothing (all under 20%) confidence goes down; on its own it gives Watch (50%+) or Advisory (80%+) at most, low confidence, "
                  "because it has no published validation for Pakistan"),
    "avalanche": "New snow over 3 days on steep snowy ground (European avalanche warning amounts): possible → Advisory · high chance → Warning",
    "air": ("US EPA AQI category of PM2.5: Unhealthy for sensitive groups → Watch · Unhealthy → Advisory · Very unhealthy → Warning · Hazardous → Severe. "
            "From the National Air Quality Watch where a Watch city lies in the district (today: stations' 24-hour mean; days 1-4: its station-corrected "
            "forecast, right category 71/65/61/61% in its backtest); elsewhere from the Hawanama gridded forecast (beta, low confidence, not counted in people totals)"),
    "flood": "National Flood Watch level: Elevated → Watch · Alert → Advisory · Warning → Warning · Severe → Severe",
    "food": "Food Security Watch level: Watch → Watch · Warning → Warning · Alert → Severe",
    "drought": ("Rain over the last 90 days as % of normal (CHIRPS v3) and vegetation condition (MODIS VCI, 0 = worst on record): "
                "rain under 75% alone → Watch · plus vegetation stress (VCI under 0.35) → Advisory · rain under 50% and VCI under 0.2 → Warning. "
                "Never Severe (that needs an official drought declaration)"),
    "pmd": "PMD warning colour covering at least a tenth of the district: blue → Watch · yellow → Advisory · orange → Warning · red → Severe",
}

_STATE = {"doc": None, "at": 0.0, "building": False, "error": None, "progress": None, "progress_at": 0.0,
          "pmd": None, "pmd_at": 0.0, "pmd_error": None, "pmd_last_n": 0, "pmd_last_at": 0.0}
_lock = threading.Lock()

# ---- what a build does, in the order it does it ----------------------------
# The board pulls fourteen sources together and the first build after a restart can take a minute,
# so the wait is shown as a task list that ticks off instead of one spinner: an operations room
# needs to know WHICH source it is waiting for, and whether one came back stale or failed.
TASKS = [
    ("grid", "District grid, population and exposure"),
    ("ecmwf", "ECMWF IFS district reports: rain, snow, heat, wind, ice"),
    ("models", "Cross-check models: PMD WRF, GDPS, NOAA GEFS"),
    ("lhasa2", "NASA LHASA-2 landslide nowcast"),
    ("drought", "Drought and soil moisture"),
    ("stations", "PMD weather stations: SYNOP, METAR, flood AWS"),
    ("glof", "PMD glacier-lake stations (GLOF)"),
    ("watches", "National Flood Watch and Food Security Watch"),
    ("pmd", "PMD district warnings"),
    ("inbox", "World Natural Disasters alert inbox"),
    ("situation", "Situation awareness: knock-on effects"),
    ("rank", "Ranking districts, comparing with yesterday"),
]
_TASK_OF = {"_ecmwf": "ecmwf", "_models": "models", "_lhasa2": "lhasa2", "_drought": "drought",
            "_stations": "stations", "_glof": "glof", "_watches": "watches", "_pmd": "pmd"}


def _progress_init():
    _STATE["progress"] = [{"id": i, "label": l, "state": "wait", "ms": None, "detail": None} for i, l in TASKS]
    _STATE["progress_at"] = time.time()


def _task(tid, state, detail=None, t0=None):
    """Mark one task: wait -> run -> done / warn (came back stale or still preparing) / fail."""
    for row in _STATE.get("progress") or []:
        if row["id"] == tid:
            row["state"] = state
            if detail is not None:
                row["detail"] = str(detail)[:160]
            if t0 is not None:
                row["ms"] = int((time.time() - t0) * 1000)
            return


STATE_WORD = {"ok": "up to date", "stale": "stale", "preparing": "still being prepared",
              "unavailable": "unavailable", "check": "needs checking"}


def _task_state(rows):
    """A task is only 'done' when every source it brought back is up to date."""
    states = {r.get("state") for r in rows}
    if "unavailable" in states:
        return "fail"
    return "warn" if ("stale" in states or "preparing" in states or "check" in states) else "done"


def _task_detail(rows):
    """Name each source that is not up to date, WITH its state: a task shown as failed has to say
    which of its sources is down, or the mark reads as a crash the board did not have."""
    bad = [f"{r.get('label')} ({STATE_WORD.get(r.get('state'), r.get('state'))})"
           for r in rows if r.get("state") != "ok"]
    return "; ".join(bad) or None


def progress():
    """The running build's task list, for the loading view. No I/O: just what _STATE holds."""
    rows = _STATE.get("progress") or []
    return {"tasks": rows, "building": bool(_STATE["building"]),
            "elapsed_s": round(time.time() - _STATE["progress_at"], 1) if _STATE["progress_at"] else None,
            "have_board": _STATE["doc"] is not None, "error": _STATE["error"],
            "done": sum(1 for r in rows if r["state"] in ("done", "warn", "fail")), "total": len(rows)}


def _today():
    return datetime.now(PKT).date()


def _lead(day_iso):
    try:
        return (date.fromisoformat(day_iso[:10]) - _today()).days
    except (TypeError, ValueError):
        return None


def _conf_forecast(lead):
    """Single-model forecast confidence by lead time (days ahead)."""
    if lead is None:
        return 0.6
    return 0.8 if lead <= 2 else 0.7 if lead <= 5 else 0.6


def _age_txt(seconds):
    if seconds is None:
        return "unknown"
    h = seconds / 3600
    return f"{round(seconds / 60)} min" if h < 1 else f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"


# ------------------------------------------------------------------ forecast hazards
def _area_note(avg_txt, level, bounds, unit):
    """Value text for an area-based level: the district average, plus the band that set the level when the
    average itself is below it (the level is the highest band covering at least AREA_SHARE of the district)."""
    if not level or not bounds or level > len(bounds):
        return avg_txt
    lo = bounds[level - 1]
    return f"{avg_txt}; {lo:g}{unit}+ over at least {round(AREA_SHARE * 100)}% of the district"


# Thunderstorms. CAPE on its own forecasts nothing - a sounding with 3,000 J/kg and no lift gives a
# clear afternoon - so a storm is only raised where instability AND rain appear on the same day in
# the same district. It is capped at Warning because the thing that separates an ordinary
# thunderstorm from a damaging, organised one is deep-layer wind shear (Rasmussen & Blanchard 1998;
# Craven & Brooks 2004; Brooks 2009), and NCOP does not carry a shear field: claiming Severe from
# CAPE alone would be inventing the half of the ingredient list that is missing.
STORM_CAPE = [1000, 2500, 4000]          # J/kg -> Watch, Advisory, Warning
STORM_RAIN_MM = 10.0                     # the trigger has to actually be forecast to arrive


def _storm(entries, docs):
    cape_doc, tp = docs.get("ecmwf_cape"), docs.get("ecmwf_total_precip")
    if not cape_doc or not tp:
        return
    # CAPE frames are 6-hourly, so take the day's peak per district.
    peak = {}
    for fi, f in enumerate(cape_doc["frames"]):
        vals = cape_doc["records"][fi].get("max") or []
        day = peak.setdefault(f["date"], {})
        for i, v in enumerate(vals):
            if v is not None and v > day.get(i, -1):
                day[i] = v
    rain_by_date = {f["date"]: tp["records"][fi].get("mean") or [] for fi, f in enumerate(tp["frames"])}
    for date, by_district in peak.items():
        lead = _lead(date)
        if lead is None or lead < 0 or lead > 6:
            continue
        rain = rain_by_date.get(date) or []
        for i, cape in by_district.items():
            mm = rain[i] if i < len(rain) and rain[i] is not None else 0.0
            if cape < STORM_CAPE[0] or mm < STORM_RAIN_MM:
                continue
            lvl = sum(1 for b in STORM_CAPE if cape >= b)
            entries.append((i, {"h": "storm", "lvl": lvl, "day": lead,
                                "v": f"{cape:,.0f} J/kg of instability with {mm:.0f} mm of rain forecast",
                                "src": "ECMWF IFS", "conf": round(0.7 * _conf_forecast(lead), 2),
                                "people": None, "x": None}))


def _ecmwf(entries, status):
    _DOCS.clear()
    docs = _DOCS
    for key in ("ecmwf_total_precip", "ecmwf_snowfall", "heat_index_fc", "ecmwf_cyclone", "ecmwf_temp_2m",
                "ecmwf_cape", "ecmwf_runoff", "ecmwf_soil_moisture", "hawanama_pm25_forecast"):
        code, doc = dr.report(key)
        docs[key] = doc if code == 200 else None
        status.append({"id": key, "label": {"ecmwf_total_precip": "ECMWF rain", "ecmwf_snowfall": "ECMWF snow",
                                            "heat_index_fc": "ECMWF heat index", "ecmwf_cyclone": "ECMWF wind",
                                            "ecmwf_temp_2m": "ECMWF temperature", "ecmwf_cape": "ECMWF thunderstorm fuel",
                                            "ecmwf_runoff": "ECMWF surface runoff", "ecmwf_soil_moisture": "ECMWF soil wetness",
                                            "hawanama_pm25_forecast": "Hawanama PM2.5 forecast"}[key],
                       "state": "ok" if code == 200 else "preparing" if code == 202 else "unavailable",
                       "as_of": doc.get("run") if code == 200 else None,
                       "detail": None if code == 200 else str(doc)[:120]})
    snow = docs["ecmwf_snowfall"]
    snow_by_date = {f["date"]: snow["records"][i]["mean"] for i, f in enumerate(snow["frames"])} if snow else {}
    rain_bounds, rain_from = dr.RAIN["bounds"], dr.RAIN["exposure_from"]

    tp = docs["ecmwf_total_precip"]
    if tp:
        for fi, f in enumerate(tp["frames"]):
            lead = _lead(f["date"])
            if lead is None or lead < 0 or lead > 6:
                continue
            rec, sm = tp["records"][fi], snow_by_date.get(f["date"])
            for i, (mean, lvl) in enumerate(zip(rec["mean"], rec.get("level") or [])):
                if mean is None:
                    continue
                s = (sm[i] or 0) if sm else 0
                rain = max(0.0, mean - s)
                # Rain only: the area-based level of total precipitation when it is mostly rain;
                # otherwise the level of the rain-only district average (snow is its own hazard).
                level = lvl if s < 0.2 * mean else int(np.searchsorted(rain_bounds, rain, side="right"))
                if level >= 1:
                    people = (rec.get("exposed") or {}).get("population", {}).get(str(i)) if level >= rain_from and s < 0.2 * mean else None
                    entries.append((i, {"h": "rain", "lvl": level, "day": lead, "v": (_area_note(f"{rain:.0f} mm rain on average", level, rain_bounds, " mm")
                                              if s < 0.2 * mean and rain < rain_bounds[level - 1] else f"{rain:.0f} mm rain (district average)"),
                                        "src": "ECMWF IFS", "conf": _conf_forecast(lead), "people": people,
                                        "x": _infra(rec, i) if people is not None else None}))
    for key, code, unit in (("ecmwf_snowfall", "snow", "cm new snow"), ("heat_index_fc", "heat", "°C feels-like (peak)"),
                            ("ecmwf_cyclone", "wind", "km/h gust (peak)"), ("ecmwf_temp_2m", "cold", "°C average for the day")):
        doc = docs[key]
        if not doc:
            continue
        frm = doc["spec"].get("exposure_from")
        for fi, f in enumerate(doc["frames"]):
            lead = _lead(f["date"])
            if lead is None or lead < 0 or lead > 6:
                continue
            rec = doc["records"][fi]
            val = rec["max"] if doc["spec"].get("value") == "max" else rec["mean"]
            for i, lvl in enumerate(rec.get("level") or []):
                if lvl >= 1:
                    people = (rec.get("exposed") or {}).get("population", {}).get(str(i)) if frm is not None and lvl >= frm else None
                    txt = f"{val[i]:.0f} {unit}" if val[i] is not None else ""
                    bounds = doc["spec"].get("bounds")
                    if txt and doc["spec"].get("cold") and bounds:
                        # Cold bounds are held negated (see district_reports.TEMP2M), and colder is
                        # worse, so the band reads "-10 °C or below", not "10 °C+".
                        thr = -bounds[int(lvl) - 1]
                        if val[i] > thr:
                            txt = (f"{txt} on average; {thr:g} °C or below over at least "
                                   f"{round(AREA_SHARE * 100)}% of the district")
                    elif txt and doc["spec"].get("value") != "max" and bounds and val[i] < bounds[int(lvl) - 1]:
                        txt = _area_note(f"{txt} on average", int(lvl), bounds, " cm" if code == "snow" else f" {unit.split()[0]}")
                    entries.append((i, {"h": code, "lvl": int(lvl), "day": lead, "v": txt,
                                        "src": "ECMWF IFS", "conf": _conf_forecast(lead), "people": people,
                                        "x": _infra(rec, i) if people is not None else None}))
    _storm(entries, docs)
    # Area-wide landslide (rain) and snow-slide (snow) chance: possible -> Advisory (2), high -> Warning (3)
    for key, code in (("ecmwf_total_precip", "landslide"), ("ecmwf_snowfall", "avalanche")):
        doc = docs[key]
        ah = (doc or {}).get("area_hazard") or {}
        for fi, pf in enumerate(ah.get("per_frame") or []):
            lead = _lead(doc["frames"][fi]["date"])
            if lead is None or lead < 0 or lead > 6:
                continue
            for i, (hi, po) in (pf.get("by_district") or {}).items():
                level = 3 if hi >= 1 else 2 if po >= 1 else 0
                if level:
                    entries.append((int(i), {"h": code, "lvl": level, "day": lead,
                                             "v": f"{hi:,.0f} km² high chance, {po:,.0f} km² possible",
                                             "src": "NCOP rule on ECMWF", "conf": _conf_forecast(lead) * 0.9, "people": None}))
    _air(entries, status, docs["hawanama_pm25_forecast"])


# ------------------------------------------------------------------ air pollution
AQ_LEVEL = {"usg": 1, "unhealthy": 2, "very_unhealthy": 3, "hazardous": 4}
AQ_WORD = ["", "unhealthy for sensitive groups", "unhealthy", "very unhealthy", "hazardous"]
AQ_SNAPSHOT_MAX_AGE_S = 6 * 3600
AQ_REFRESH_AFTER_S = 3 * 3600      # older than this: ask the Air Quality Watch to rebuild (in the background) ...
AQ_REFRESH_EVERY_S = 3600          # ... at most once an hour, so the board never multiplies Hawanama/CAMS calls
AQ_CONF = {"high": 0.95, "medium": 0.85, "low": 0.65}


def _aq_snapshot():
    """Newest Air Quality Watch snapshot on disk (written by aqi_watch.build) and its age; no network."""
    folder = os.path.join(settings.MEDIA_ROOT, "aqi_snapshots")
    try:
        files = sorted(f for f in os.listdir(folder) if f.endswith(".json"))
    except OSError:
        return None, None
    if not files:
        return None, None
    path = os.path.join(folder, files[-1])
    with open(path, encoding="utf-8") as f:
        snap = json.load(f)
    return snap.get("aqi", snap), time.time() - os.path.getmtime(path)


def _aq_refresh():
    """Rebuild the Air Quality Watch digest in the background (the same build the story runs; it saves the
    snapshot this board reads). The next board build picks it up."""
    now = time.time()
    if now - _STATE.get("aq_kick", 0.0) < AQ_REFRESH_EVERY_S:
        return
    _STATE["aq_kick"] = now
    try:
        from . import hawanama_client as hc
        hc._watch_refresh_async(7)
    except Exception:
        log.warning("decision board: Air Quality Watch refresh could not start", exc_info=True)


def _district_of_point(lon, lat):
    """District index of the district-raster pixel nearest to a point (None if outside every district)."""
    R = dr.raster()
    k = int(np.argmin((R["lon"] - lon) ** 2 + (R["lat"] - lat) ** 2))
    if (R["lon"][k] - lon) ** 2 + (R["lat"][k] - lat) ** 2 > 0.05 ** 2:
        return None
    return int(R["d"][k])


def _air(entries, status, hawanama_fc):
    covered = set()
    try:
        aq, age = _aq_snapshot()
    except (OSError, ValueError) as e:
        aq, age = None, None
        log.warning("decision board: AQ snapshot unreadable: %s", e)
    if age is None or age > AQ_REFRESH_AFTER_S:
        _aq_refresh()
    if aq and (aq.get("observed") or aq.get("forecast")):
        stale = age is not None and age > AQ_SNAPSHOT_MAX_AGE_S
        status.append({"id": "aq", "label": "National Air Quality Watch", "state": "stale" if stale else "ok",
                       "as_of": aq.get("generated_at"), "detail": f"{_age_txt(age)} old" + ("; a refresh has been requested" if stale else "")})
        best = {}                                         # (district, day) -> (level, conf, text, src)
        obs = aq.get("observed") or {}
        dates = obs.get("dates") or []
        today = _today().isoformat()
        for c in obs.get("cities") or []:
            i = _district_of_point(c.get("lon"), c.get("lat"))
            if i is None:
                continue
            covered.add(i)
            ser = c.get("series") or []
            if not ser or not dates or ser[-1] is None:
                continue
            lead = _lead(dates[-1])
            if lead is None or lead < -1:                  # older than yesterday: not "today" any more
                continue
            cat = _aq_category(ser[-1].get("aqi"))
            lvl = AQ_LEVEL.get(cat, 0)
            if not lvl:
                continue
            conf = AQ_CONF.get(c.get("confidence"), 0.65) * (0.7 if stale else 1)
            txt = (f"{c['city']}: PM2.5 {ser[-1].get('pm25', 0):.0f} µg/m³ 24-hour mean on {dates[-1]} ({AQ_WORD[lvl]}; "
                   f"{c.get('n_stations', 1)} station(s), confidence {c.get('confidence')})")
            _keep(best, (i, 0), (lvl, conf, txt, "National Air Quality Watch (stations)"))
        fc = aq.get("forecast") or {}
        base = fc.get("today") or today
        for c in fc.get("cities") or []:
            i = _district_of_point(c.get("lon"), c.get("lat"))
            if i is None:
                continue
            covered.add(i)
            for dd in c.get("days") or []:
                if not dd:
                    continue                      # the Watch leaves a day empty when it has no forecast for it
                lead_from_base = int(dd.get("lead") or 0)
                day = (_lead(base) or 0) + lead_from_base
                lvl = AQ_LEVEL.get(dd.get("category"), 0)
                if not lvl or day < 0 or day > 6:
                    continue
                hit = {1: 0.71, 2: 0.65, 3: 0.61, 4: 0.61}.get(lead_from_base, 0.6)
                txt = (f"{c['city']}: forecast PM2.5 {dd.get('pm25', 0):.0f} µg/m³ ({AQ_WORD[lvl]}; likely range AQI {dd.get('lo')}-{dd.get('hi')}; "
                       f"right category {round(hit * 100)}% of the time at this lead in the Watch's backtest)")
                _keep(best, (i, day), (lvl, hit * (0.7 if stale else 1), txt, "National Air Quality Watch (station-corrected forecast)"))
        for (i, day), (lvl, conf, txt, src) in best.items():
            entries.append((i, {"h": "air", "lvl": lvl, "day": day, "v": txt, "src": src, "conf": round(conf, 2), "people": None,
                                "stale": stale}))
    else:
        status.append({"id": "aq", "label": "National Air Quality Watch", "state": "unavailable", "as_of": None,
                       "detail": "No saved Air Quality Watch digest yet; open the Air Quality Watch story once to create it"})
    # Elsewhere: the Hawanama gridded forecast (beta)
    if hawanama_fc:
        best = {}
        for fi, f in enumerate(hawanama_fc["frames"]):
            lead = _lead(f.get("time") or f["date"])
            if lead is None or lead < 0 or lead > 6:
                continue
            rec = hawanama_fc["records"][fi]
            for i, lvl in enumerate(rec.get("level") or []):
                if i in covered:
                    continue
                level = {2: 1, 3: 2, 4: 3, 5: 4}.get(int(lvl), 0)
                if level and (best.get((i, lead), (0,))[0] < level):
                    best[(i, lead)] = (level, rec["mean"][i])
        for (i, lead), (level, v) in best.items():
            entries.append((i, {"h": "air", "lvl": level, "day": lead,
                                "v": (f"{v:.0f} µg/m³ PM2.5 on average; {AQ_WORD[level]} air over at least {round(AREA_SHARE * 100)}% "
                                      f"of the district (no Air Quality Watch city here)") if v is not None else "",
                                "src": "Hawanama gridded forecast (beta)", "conf": 0.5, "people": None, "beta": True}))


def _aq_category(aqi):
    """US EPA AQI category key for an AQI value: the Air Quality Watch's own engine, so both always agree."""
    from . import aqi_engine
    return None if aqi is None else aqi_engine.category(aqi)


def _keep(best, key, val):
    if key not in best or (val[0], val[1]) > (best[key][0], best[key][1]):
        best[key] = val


# ------------------------------------------------------------------ landslides: LHASA2 second opinion
def _lhasa2(entries, status):
    from . import lhasa2_districts as l2
    state, doc = l2.districts()
    label = "NASA LHASA2 landslide nowcast"
    if state in ("preparing", "unavailable"):
        status.append({"id": "lhasa2", "label": label, "state": state, "as_of": None, "detail": doc.get("error")})
        return
    t = doc.get("date") or ""
    day = f"{t[:4]}-{t[4:6]}-{t[6:8]}" if len(t) >= 8 else "?"
    old = l2.age_days(t)
    if old is None or old > l2.MAX_AGE_DAYS:
        # A nowcast describes ground conditions on its own day; an old one says nothing about today.
        status.append({"id": "lhasa2", "label": label, "state": "stale", "as_of": day if day != "?" else None,
                       "detail": f"Meteoblue's LHASA2 feed has not updated since {day} ({old} days); not used until it does"})
        return
    stale = state == "stale" or old > 1
    status.append({"id": "lhasa2", "label": label, "state": "stale" if stale else "ok", "as_of": day,
                   "detail": f"nowcast for {day}; second opinion on the landslide rule"})
    per = {int(k): v for k, v in (doc.get("districts") or {}).items()}
    # 1) agreement with NCOP's landslide rule for today and tomorrow
    for i, e in entries:
        if e["h"] != "landslide" or (e.get("day") or 0) > 1:
            continue
        rec = per.get(i)
        if not rec:
            continue
        if rec["elevated"] >= AREA_SHARE:
            e["conf"] = round(min(0.95, e["conf"] + 0.15), 2)
            e["note"] = "LHASA2 agrees: " + l2.describe(rec)
        elif rec["max"] < 20:
            e["conf"] = round(e["conf"] * 0.85, 2)
            e["note"] = "LHASA2 does not show it: " + l2.describe(rec)
    # 2) LHASA2 on its own (Advisory at most, low confidence)
    for i, rec in per.items():
        lvl = l2.level_of(rec, AREA_SHARE)
        if lvl:
            entries.append((i, {"h": "landslide", "lvl": lvl, "day": 0, "v": l2.describe(rec),
                                "src": "NASA LHASA2 nowcast (via Meteoblue)", "conf": 0.5 if stale else 0.6, "people": None,
                                "stale": stale}))


# ------------------------------------------------------------------ Watches
def _name_index():
    R = dr.raster()
    return {m["name"].strip().lower(): i for i, m in enumerate(R["meta"])}


_FLOOD = {"doc": None}


def _watches(entries, status, inbox):
    idx = _name_index()
    from . import flood_ews, foodsec_watch
    # Flood Watch
    try:
        doc = flood_ews.watch()
        _FLOOD["doc"] = doc
        age = doc.get("age_s")
        ttl = flood_ews.TTL_S if (doc.get("season") or {}).get("open") else flood_ews.TTL_OFF_S
        stale = age is not None and age > 2 * ttl
        status.append({"id": "flood", "label": "National Flood Watch", "state": "stale" if stale else "ok",
                       "as_of": doc.get("generated_at"), "detail": f"{_age_txt(age)} old" + (" — older than its normal refresh" if stale else "")})
        for d in doc.get("districts") or []:
            i = idx.get((d.get("name") or "").strip().lower())
            if i is None or not d.get("level"):
                continue
            why = "; ".join(f"{h.get('hazard')}: {h.get('why', '')}".strip(": ") for h in (d.get("hazards") or [])[:2])
            entries.append((i, {"h": "flood", "lvl": int(d["level"]), "day": 0, "v": why or flood_ews.LEVELS[int(d["level"])],
                                "src": "National Flood Watch (FFD first)", "conf": 0.6 if stale else 0.9, "people": None, "stale": stale}))
        nat = doc.get("national") or {}
        if nat.get("level"):
            inbox.append({"t": doc.get("generated_at"), "src": "Flood Watch", "lvl": int(nat["level"]),
                          "title": f"National flood level: {nat.get('label')}", "where": "Pakistan"})
    except flood_ews.FloodBuilding:
        status.append({"id": "flood", "label": "National Flood Watch", "state": "preparing", "as_of": None, "detail": None})
    except Exception as e:
        status.append({"id": "flood", "label": "National Flood Watch", "state": "unavailable", "as_of": None, "detail": str(e)[:120]})
    # Food Security Watch
    try:
        doc = foodsec_watch.watch()
        ews = doc.get("ews") or {}
        age = doc.get("age_s")
        stale = age is not None and age > 2 * foodsec_watch.TTL_S
        status.append({"id": "food", "label": "Food Security Watch", "state": "stale" if stale else "ok",
                       "as_of": doc.get("generated_at"), "detail": f"{_age_txt(age)} old; levels for {ews.get('as_of')}"})
        conf_of = {"High": 1.0, "Medium": 0.8, "Low": 0.6}
        for d in ews.get("districts") or []:
            lvl = {1: 1, 2: 3, 3: 4}.get(int(d.get("level") or 0), 0)
            i = idx.get((d.get("name") or "").strip().lower())
            if i is None or not lvl:
                continue
            by = ", ".join((ews.get("pillars") or {}).get(p, p) for p in (d.get("by") or []))
            entries.append((i, {"h": "food", "lvl": lvl, "day": 0,
                                "v": f"Food Security Watch: {foodsec_watch_level(ews, d)}" + (f" ({by.lower()})" if by else ""),
                                "src": "Food Security Watch (NCOP overlay, not IPC)", "conf": conf_of.get(d.get("confidence"), 0.6) * (0.6 if stale else 1),
                                "people": None, "stale": stale}))
        ch = ews.get("changes") or {}
        if ch.get("raised_n"):
            inbox.append({"t": doc.get("generated_at"), "src": "Food Watch", "lvl": 3,
                          "title": f"Food Security Watch raised {ch['raised_n']} district(s)", "where": ", ".join(ch.get("raised", [])[:6])})
    except foodsec_watch.FoodsecBuilding:
        status.append({"id": "food", "label": "Food Security Watch", "state": "preparing", "as_of": None, "detail": None})
    except Exception as e:
        status.append({"id": "food", "label": "Food Security Watch", "state": "unavailable", "as_of": None, "detail": str(e)[:120]})


def foodsec_watch_level(ews, d):
    levels = ews.get("levels") or ["Normal", "Watch", "Warning", "Alert"]
    lv = int(d.get("level") or 0)
    return levels[lv] if lv < len(levels) else str(lv)


# ------------------------------------------------------------------ PMD warnings
PMD_COLOURS = {"blue": 1, "yellow": 2, "orange": 3, "red": 4}


def _pmd_reduce(fc):
    """PMD warning polygons -> {district index: [(level, element, forecast time, message, share %, model)]} by area share."""
    import shapely
    from shapely.geometry import shape
    R = dr.raster()
    lon, lat, d = R["lon"].astype(np.float64), R["lat"].astype(np.float64), R["d"]
    counts = R["counts"]
    feats = fc.get("features") or []
    # PMD Monitor lists warnings from more than one model run (e.g. yesterday's and today's GRAPES run)
    # for overlapping days. Only each model's latest run is in force; older runs are superseded and
    # counting them would double up warnings. Warnings for days already past are dropped too.
    latest = {}
    for f in feats:
        p = f.get("properties") or {}
        m, t = str(p.get("model") or ""), str(p.get("data_time") or "")
        if t > latest.get(m, ""):
            latest[m] = t
    today = _today().isoformat()
    out, used = {}, 0
    for f in feats:
        p = f.get("properties") or {}
        level = PMD_COLOURS.get(str(p.get("level") or "").lower())
        if not level or str(p.get("warning_status", "1")) == "0":
            continue
        model = str(p.get("model") or "")
        if str(p.get("data_time") or "") != latest.get(model, ""):
            continue
        if str(p.get("forecast_time") or "9999")[:10] < today:
            continue
        used += 1
        try:
            g = shape(f["geometry"])
            # PMD polygons are drawn in great detail (25 MB for ~160). Simplifying to ~500 m cannot
            # change which 2.7 km district-grid pixels fall inside, and makes the test ~50x faster.
            g = g.simplify(0.005, preserve_topology=False)
            if g.is_empty:
                continue
            shapely.prepare(g)
        except Exception:
            continue
        x0, y0, x1, y1 = g.bounds
        sel = np.nonzero((lon >= x0) & (lon <= x1) & (lat >= y0) & (lat <= y1))[0]
        if not len(sel):
            continue
        inside = sel[shapely.contains_xy(g, lon[sel], lat[sel])]
        if not len(inside):
            continue
        share = np.bincount(d[inside], minlength=R["n"]) / np.maximum(counts, 1)
        for i in np.nonzero(share >= AREA_SHARE)[0]:
            out.setdefault(int(i), []).append((level, p.get("element_label") or p.get("element") or "Weather",
                                               p.get("forecast_time") or p.get("data_time"), (p.get("message") or "").strip()[:300],
                                               round(float(share[i]) * 100), model))
    # One entry per district, element and day: the highest level (then the largest share) of the models.
    for i, items in out.items():
        best = {}
        for it in items:
            k = (it[1], str(it[2])[:10])
            if k not in best or (it[0], it[4]) > (best[k][0], best[k][4]):
                best[k] = it
        out[i] = sorted(best.values(), key=lambda it: (str(it[2]), -it[0]))
    return out, used


def _pmd_refresh():
    try:
        r = requests.get(f"{GCOP}/api/pmd/monitor/warnings/", timeout=90, headers={"Accept-Encoding": "gzip"})
        r.raise_for_status()
        fc = r.json()
        reduced, used = _pmd_reduce(fc)
        n = len(fc.get("features") or [])
        del fc
        _STATE.update(pmd={"districts": reduced, "n_polygons": n, "n_in_force": used}, pmd_at=time.time(), pmd_error=None)
        if n:
            _STATE.update(pmd_last_n=n, pmd_last_at=time.time())
    except Exception as e:
        _STATE["pmd_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        log.warning("decision board: PMD warnings unavailable: %s", _STATE["pmd_error"])


def _pmd(entries, status, inbox):
    if time.time() - _STATE["pmd_at"] > PMD_EVERY_S:
        _pmd_refresh()
    pm = _STATE["pmd"]
    age = time.time() - _STATE["pmd_at"] if _STATE["pmd_at"] else None
    stale = age is not None and age > 2 * PMD_EVERY_S
    if pm is None:
        status.append({"id": "pmd", "label": "PMD warnings", "state": "unavailable", "as_of": None, "detail": _STATE["pmd_error"]})
        return
    detail = (f"{pm.get('n_in_force', pm['n_polygons'])} warning areas in force (latest run of each PMD model; "
              f"{pm['n_polygons'] - pm.get('n_in_force', pm['n_polygons'])} older or past ones set aside)") + (f"; last fetch failed: {_STATE['pmd_error']}" if _STATE["pmd_error"] else "")
    state = "stale" if stale or _STATE["pmd_error"] else "ok"
    if not pm["n_polygons"]:
        # An empty list is either "no warnings in force" or GCOP failing to reach PMD Monitor; the
        # response does not say which, so the board says so instead of implying all clear.
        state = "check"
        detail = "PMD lists no warnings in force right now. An empty list can also mean GCOP could not reach PMD Monitor"
        if _STATE.get("pmd_last_n"):
            ago = _age_txt(time.time() - _STATE["pmd_last_at"])
            detail += f"; {_STATE['pmd_last_n']} warning areas were listed {ago} ago"
        detail += ". Check PMD directly before reading this as all clear."
    status.append({"id": "pmd", "label": "PMD warnings", "state": state,
                   "as_of": datetime.fromtimestamp(_STATE["pmd_at"], timezone.utc).isoformat(timespec="seconds"), "detail": detail})
    worst_by_element = {}
    for i, items in pm["districts"].items():
        for level, element, when, msg, share, model in items:
            lead = _lead(when) if when else 0
            entries.append((i, {"h": "pmd", "lvl": level, "day": max(0, lead or 0),
                                "v": f"PMD {['', 'blue', 'yellow', 'orange', 'red'][level]} {element.lower()} warning ({share}% of the district)",
                                "src": f"PMD Monitor ({model} model run, via GCOP)" if model else "PMD Monitor (via GCOP)", "conf": 0.6 if stale else 1.0, "people": None, "stale": stale, "msg": msg}))
            k = element
            worst_by_element[k] = max(worst_by_element.get(k, 0), level)
    for element, level in worst_by_element.items():
        n = sum(1 for items in pm["districts"].values() if any(it[1] == element for it in items))
        inbox.append({"t": status[-1]["as_of"], "src": "PMD", "lvl": level,
                      "title": f"PMD {element.lower()} warnings in force", "where": f"{n} district(s), worst {['', 'blue', 'yellow', 'orange', 'red'][level]}"})


# ------------------------------------------------------------------ inbox: global feeds near Pakistan
def _near(lon, lat):
    w, s, e, n = PAK_BOX
    return lon is not None and lat is not None and w - 2 <= lon <= e + 2 and s - 2 <= lat <= n + 2


def _global_inbox(inbox, status):
    """World Natural Disasters only: it already merges the global feeds (USGS, EMSC, GDACS, NASA EONET/FIRMS, NOAA,
    WMO Alert Hub, ReliefWeb ...) and is not an official warning system, so it never sets a district level and USGS etc.
    are not called separately. In-process call: shares its 5-minute cache with the map layer."""
    from django.test import RequestFactory
    rf = RequestFactory()
    try:
        from .wnd_hazards import WndHazardEventsView
        resp = WndHazardEventsView.as_view()(rf.get("/get-wnd-hazards/"))
        fc = json.loads(resp.content) if resp.status_code == 200 else {}
        sev = {"minor": 1, "moderate": 2, "severe": 3, "extreme": 4}
        for f in fc.get("features") or []:
            p, g = f.get("properties") or {}, (f.get("geometry") or {}).get("coordinates") or [None, None]
            if (p.get("country") or "").lower() == "pakistan" or _near(g[0], g[1]):
                inbox.append({"t": p.get("time"), "src": "World Natural Disasters" + (f" (from {p['source']})" if p.get("source") else ""),
                              "lvl": sev.get(str(p.get("severity")).lower(), 1),
                              "title": p.get("title") or p.get("type_name") or "Event", "where": p.get("region") or p.get("country") or "",
                              "url": p.get("url")})
        status.append({"id": "wnd", "label": "World Natural Disasters (inbox only)", "state": "ok" if fc else "unavailable", "as_of": None, "detail": None})
    except Exception as e:
        status.append({"id": "wnd", "label": "World Natural Disasters (inbox only)", "state": "unavailable", "as_of": None, "detail": str(e)[:120]})


# ------------------------------------------------------------------ the board
def _since_yesterday(worst):
    """Compare today's worst level per district with the last snapshot from an earlier day (kept on disk)."""
    folder = os.path.join(dr._root(), "decision_board")
    os.makedirs(folder, exist_ok=True)
    today = _today().isoformat()
    path_today = os.path.join(folder, f"{today}.json")
    prev = None
    olds = sorted(f for f in os.listdir(folder) if f.endswith(".json") and f[:-5] < today)
    if olds:
        try:
            with open(os.path.join(folder, olds[-1]), encoding="utf-8") as fh:
                prev = json.load(fh)
        except (OSError, ValueError):
            prev = None
    dr._atomic_json(path_today, worst)
    for old in olds[:-7]:                                   # keep a week
        try:
            os.remove(os.path.join(folder, old))
        except OSError:
            pass
    return prev, (olds[-1][:-5] if olds else None)


# ------------------------------------------------------------------ other weather models (agreement with ECMWF)
MODEL_SOURCES = (("gefs", "NOAA GEFS (ensemble mean, bias-corrected)", "GEFS"),
                 ("gdps", "GDPS (Environment Canada, 15 km)", "GDPS"),
                 ("wrf", "PMD WRF (Pakistan model, via PMD Monitor)", "PMD WRF"))
BAND_TXT = ["under 10 mm", "10-25 mm", "25-50 mm", "50-100 mm", "100 mm+"]
HEAT_AGREE_TMAX_C = 40          # PMD heatwave criterion for the plains: a GEFS daily maximum this high supports a heat level


def _note(e, txt):
    e["note"] = f"{e['note']} · {txt}" if e.get("note") else txt


def _models(entries, status):
    """PMD WRF, GDPS and GEFS put on ECMWF's rain bands: confidence up where they agree, down where they show
    almost nothing, and an entry where ECMWF is quiet but two or more of them show Advisory or worse.
    Compared with ECMWF's TOTAL precipitation level (rain + snow as water), since that is what these models give."""
    from . import model_consensus as mc
    code, tp = dr.report("ecmwf_total_precip")
    ec = {f["date"]: (tp["records"][fi].get("level") or []) for fi, f in enumerate(tp["frames"])} if code == 200 else {}
    models = []
    for key, label, short in MODEL_SOURCES:
        try:
            state, doc = mc.gefs() if key == "gefs" else mc.get(key)
        except Exception as e:
            state, doc = "unavailable", {"error": f"{type(e).__name__}: {str(e)[:100]}"}
        days = sorted(doc.get("dates") or {})
        too_old = key == "wrf" and (doc.get("stale_days") or 0) > mc.WRF_MAX_RUN_AGE_D
        if too_old:
            state = "stale"
        detail = (f"run {doc.get('run')}; not used: {doc.get('stale_days')} days old" if too_old
                  else f"run {doc.get('run')}; days {days[0]} to {days[-1]}" if days else doc.get("error"))
        status.append({"id": f"model_{key}", "label": label, "state": state, "as_of": doc.get("run"), "detail": detail})
        if state in ("ok", "stale") and days and not too_old:
            models.append((short, doc["dates"], state == "stale"))
    if not models:
        return
    ours = {}
    for i, e in entries:
        if e["src"] == "ECMWF IFS" and e["h"] in ("rain", "snow", "heat"):
            ours.setdefault((i, e["day"]), []).append(e)
    n = dr.raster()["n"]
    for lead in range(7):
        day = (_today() + timedelta(days=lead)).isoformat()
        L = ec.get(day)
        avail = [(short, dd[day], stale) for short, dd, stale in models if day in dd]
        if not avail:
            continue
        gefs = next((rec for short, rec, _ in avail if short == "GEFS"), None)
        for i in range(n):
            lv_e = int(L[i] or 0) if L and i < len(L) else 0
            others = [(short, int(rec["level"][i] or 0), stale) for short, rec, stale in avail]
            mine = ours.get((i, lead), [])
            prec = [e for e in mine if e["h"] in ("rain", "snow")]
            if prec and lv_e >= 1:
                agree = [o for o in others if o[1] >= max(1, lv_e - 1)]
                differ = [o for o in others if o[1] == 0 and lv_e >= 2]
                f = 1 + 0.08 * len(agree) - 0.12 * len(differ)
                txt = (f"Rain or snow as water over 10% of the district: ECMWF {BAND_TXT[lv_e]}; other models: ") + "; ".join(
                    f"{o[0]} {BAND_TXT[o[1]]}" + (" (agrees)" if o in agree else " (does not)" if o in differ else "") for o in others)
                for e in prec:
                    e["conf"] = round(min(0.95, max(0.3, e["conf"] * f)), 2)
                    _note(e, txt)
            elif L and lv_e <= 1:                 # only when ECMWF has this day: "ECMWF quiet" must be a fact
                strong = sorted((o for o in others if o[1] >= 2), key=lambda o: -o[1])
                if len(strong) >= 2:
                    lvl = strong[1][1]                    # the lower of the two highest: needs two models to agree
                    entries.append((i, {"h": "rain", "lvl": lvl, "day": lead,
                                        "v": f"Rain or snow (as water) {BAND_TXT[lvl]} over 10% of the district in "
                                             + ", ".join(f"{o[0]} ({BAND_TXT[o[1]]})" for o in strong) + f"; ECMWF {BAND_TXT[lv_e]}",
                                        "src": "Other models (" + ", ".join(o[0] for o in strong) + ")",
                                        "conf": 0.55 if lead <= 2 else 0.47, "people": None, "stale": any(o[2] for o in strong)}))
            if gefs and gefs.get("tmax"):
                tx = gefs["tmax"][i]
                for e in (x for x in mine if x["h"] == "heat" and x["lvl"] >= 2):
                    if tx is not None and tx >= HEAT_AGREE_TMAX_C:
                        e["conf"] = round(min(0.95, e["conf"] * 1.08), 2)
                        _note(e, f"GEFS daily maximum {tx:.0f} °C agrees (PMD heatwave level for the plains: {HEAT_AGREE_TMAX_C} °C)")


# ------------------------------------------------------------------ drought (background lane)
def _drought(entries, status):
    from . import drought_districts as dd
    state, doc = dd.districts()
    status.append({"id": "drought", "label": "Drought (CHIRPS rain vs normal + MODIS vegetation)", "state": state,
                   "as_of": doc.get("rain_to"),
                   "detail": (f"rain to {doc.get('rain_to')}, vegetation from {doc.get('veg_from')} (CHIRPS arrives about a month late)"
                              if doc.get("districts") else doc.get("error"))})
    for k, v in (doc.get("districts") or {}).items():
        lvl = dd.level_of(v.get("pct"), v.get("vci"))
        if not lvl:
            continue
        parts = [f"rain {v['pct']}% of normal over 90 days to {doc.get('rain_to')}" if v.get("pct") is not None else None,
                 f"vegetation condition {v['vci']:.2f} (0 = worst on record)" if v.get("vci") is not None else None]
        entries.append((int(k), {"h": "drought", "lvl": lvl, "day": 0, "v": "; ".join(p for p in parts if p),
                                 "src": "CHIRPS v3 + MODIS NDVI (NCOP drought rule)", "conf": 0.6 if state == "ok" else 0.45,
                                 "people": None, "stale": state != "ok"}))


# ------------------------------------------------------------------ PMD stations and GLOF sensors (observed)
STATION_FRESH_S = 3 * 3600
STATION_EVERY_S = 600
WARN_LEVEL = {"blue": 1, "yellow": 2, "orange": 3, "red": 4}
WARN_WHAT = {"warn_temp": "temperature", "warn_wind": "wind", "warn_rain": "rain", "warn_vis": "visibility (fog)"}


def _gcop_cached(path, key):
    now = time.time()
    hit = _STATE.get(key)
    if hit and now - hit[0] < STATION_EVERY_S:
        return hit[1]
    r = requests.get(f"{GCOP}{path}", timeout=25)
    r.raise_for_status()
    data = r.json()
    _STATE[key] = (now, data)
    return data


def _stations(entries, status):
    now_pkt = datetime.now(PKT).replace(tzinfo=None)
    try:
        from . import pmd_live            # PMD SYNOP via WMO GTS + airport METARs + PMD flood AWS (PMD Monitor stalled 31 Oct 2026)
        feats = pmd_live.stations().get("features") or []
        fresh, latest = [], None
        for f in feats:
            p = f.get("properties") or {}
            try:
                t = datetime.strptime(p.get("date_time") or "", "%Y-%m-%d %H:%M:%S")      # station times are PKT
            except ValueError:
                continue
            latest = max(latest or t, t)
            if 0 <= (now_pkt - t).total_seconds() <= STATION_FRESH_S:
                fresh.append((f, p, t))
        n_rain = sum(1 for _, p, _ in fresh if p.get("rain_24h") is not None)
        status.append({"id": "stations", "label": "PMD weather stations (SYNOP via WMO GTS, METAR, flood AWS)",
                       "state": "ok" if feats and len(fresh) >= 0.5 * len(feats) else "check",
                       "as_of": latest.isoformat() if latest else None,
                       "detail": f"{len(fresh)} of {len(feats)} stations reported in the last 3 hours ({n_rain} with 24-hour rain); older readings are not used"})
        for f, p, t in fresh:
            coords = (f.get("geometry") or {}).get("coordinates") or []
            i = _district_of_point(coords[0], coords[1]) if len(coords) >= 2 else None
            if i is None:
                continue
            for k, what in WARN_WHAT.items():
                lvl = WARN_LEVEL.get(str(p.get(k) or "").lower())
                if lvl:
                    entries.append((i, {"h": "pmd", "lvl": lvl, "day": 0, "v": f"{p.get(k)} {what} warning at {p.get('name')} station ({t:%H:%M} PKT)",
                                        "src": "PMD station (observed)", "conf": 0.85, "people": None}))
            mm = p.get("rain_24h")
            if mm is not None:
                lvl = int(np.searchsorted(dr.RAIN["bounds"], float(mm), side="right"))
                if lvl:
                    ending = f" to {p['rain_24h_ending']}" if p.get("rain_24h_ending") else ""
                    entries.append((i, {"h": "rain", "lvl": lvl, "day": 0, "v": f"{float(mm):.0f} mm rain in 24 h{ending} at {p.get('name')} station (measured)",
                                        "src": "PMD station (observed)", "conf": 0.95, "people": None}))
    except Exception as e:
        status.append({"id": "stations", "label": "PMD weather stations (SYNOP via WMO GTS, METAR, flood AWS)", "state": "unavailable", "as_of": None, "detail": str(e)[:120]})

# Level on the board for a gauge's own PMD state. PMD's Pre-alarm is the step before its
# Alarm, so it maps to Warning and leaves Severe for an Alarm the gauge has actually
# declared. A gauge in Error (a fault, including a reading screened out as physically
# impossible) raises nothing - it is reported as a data problem instead.
GLOF_LEVEL = {"warning": 2, "prealarm": 3, "alarm": 4}
GLOF_LABEL = "PMD glacier-lake stations (GLOF, live)"


def _glof(entries, status):
    """
    Glacial-lake flood gauges, live from PMD's Parameters API.

    Until now this row read the GCOP relay of PMD Monitor and always said
    "0 of 185 sensors online; their alert labels are not used while offline" - the relay
    returns every reading null while 147 stations still carry a stale "WARNING" label.
    `pmd_params` reaches the same sensors (the same PMD Datascape station ids) over a
    live path, so these gauges can finally raise a level. PMD's 48-hour Inactive rule
    still applies, so a stale label with no reading behind it cannot become an alert.
    """
    from . import pmd_params
    try:
        # The board is itself a background job, so a first build may wait for the first
        # fill rather than report the gauges unavailable for the 30 minutes the board is
        # cached. Once there is anything to serve - including from the disk copy kept
        # across restarts - later builds read the cache and refresh behind them, so no
        # build after the first ever one pays the ~30 s this takes.
        cold = not any(pmd_params._st(f"latest:{el}")["data"]
                       for el in pmd_params.ALERT_ELEMENTS)
        g = pmd_params.glof_status(wait=cold)
    except Exception as e:
        status.append({"id": "glof", "label": GLOF_LABEL, "state": "unavailable", "as_of": None,
                       "detail": f"{type(e).__name__}: {str(e)[:110]}"})
        return
    if not g.get("stations"):
        status.append({"id": "glof", "label": GLOF_LABEL, "state": "unavailable", "as_of": g.get("as_of"),
                       "detail": (g.get("why") or "no station reported")
                                 + "; a glacial-lake flood would arrive without this warning"})
        return
    c = g.get("counts") or {}
    wl = g.get("water_level") or {}
    net = g.get("network") or {}
    bits = [f"{g['online']} of {g['stations']} stations reporting in the last "
            f"{g.get('inactive_after_hours', 48)} hours",
            f"{wl.get('reporting', 0)} of {wl.get('stations', 0)} water-level gauges current"]
    if g.get("alert_count"):
        bits.append(f"{g['alert_count']} at Warning or above")
    if c.get("error"):
        bits.append(f"{c['error']} with a faulty reading, which raises nothing")
    if net.get("active_now") is not None:
        bits.append(f"PMD's own count: {net['active_now']} of {net.get('total')} active in the last "
                    f"{round((net.get('window_minutes') or 0) / 60)} h")
    status.append({"id": "glof", "label": GLOF_LABEL,
                   "state": "ok" if g["online"] else "unavailable",
                   "as_of": g.get("as_of"), "detail": "; ".join(bits)})

    for a in g.get("alerts") or []:
        lvl = GLOF_LEVEL.get(a.get("state"))
        coords = a.get("coords") or []
        if not lvl or len(coords) < 2:
            continue
        i = _district_of_point(coords[0], coords[1])
        if i is None:
            continue
        val, unit = a.get("value"), a.get("unit") or ""
        where = f" at {a['name']}" + (f" ({a['city']})" if a.get("city") else "")
        reading = f"{val:g} {unit}".strip() if val is not None else "no reading"
        band = f", in PMD's {a['band']} band" if a.get("band") else ""
        age = a.get("age_h")
        # A reading up to 48 h old still counts, per PMD's own rule, so say how old it is.
        when = f" ({a['obs_time']} PKT" + (f", {age:g} h old)" if age is not None and age >= 2 else ")")             if a.get("obs_time") else ""
        entries.append((i, {
            "h": "glof", "lvl": lvl, "day": 0,
            "v": f"PMD {a.get('state', '').replace('prealarm', 'pre-alarm').capitalize()} on the "
                 f"{a.get('element', 'gauge').lower()}{where}: {reading}{band}{when}",
            "src": "PMD glacier-lake station (observed)",
            # PMD's own threshold on its own gauge, but one gauge speaks for one valley,
            # and a lake can burst above a gauge that never sees it coming.
            "conf": 0.8 if (age is None or age < 6) else 0.6,
            "people": None}))


# ------------------------------------------------------------------ district risk profile (MHVRA, static)
def _risk(districts, status):
    from . import mhvra
    try:
        state, doc = mhvra.districts()
    except Exception as e:
        state, doc = "unavailable", {"error": f"{type(e).__name__}: {str(e)[:100]}"}
    status.append({"id": "mhvra", "label": "District risk profile (MHVRA, INFORM method)", "state": state,
                   "as_of": datetime.fromtimestamp(doc["built_at"], timezone.utc).date().isoformat() if doc.get("built_at") else None,
                   "detail": "static: hazard & exposure, vulnerability and coping capacity, rebuilt monthly" if doc.get("districts") else doc.get("error")})
    per = doc.get("districts") or {}
    for d in districts:
        r = per.get(str(d["i"]))
        if r:
            top = sorted(r["hazards"].items(), key=lambda kv: -(kv[1] or 0))[:3]
            d["risk"] = {"r": r["risk"], "cls": r["class"], "he": r["he"], "v": r["v"], "lcc": r["lcc"], "top": top,
                         "flood_people": r["exposed"]["flood"]["population"], "slope_people": r["exposed"]["landslide"]["population"],
                         "quake_people": r["exposed"]["earthquake"]["population"], "flood_road_km": r["exposed"]["flood"]["highways_km"]
                         + r["exposed"]["flood"].get("motorways_km", 0), "built_flood_km2": r["built_flood_km2"], "values": r["values"]}


# What is in the affected area, read from the very same per-pixel exposure the people count uses,
# so it costs nothing extra. (key, label, decimals) - only non-zero classes are sent to the browser.
INFRA_SHOW = [("roads_km", "km of road", 0), ("roads_unpaved_km", "km of road known to be unpaved", 0),
              ("built_up_km2", "km2 of built-up land", 1), ("settlements", "settlements", 0),
              ("schools", "schools", 0), ("health", "health facilities", 0), ("bridges", "road bridges", 0),
              ("motorways_km", "km of motorway", 0), ("highways_km", "km of national highway", 0)]
INFRA_LABELS = {k: lab for k, lab, _ in INFRA_SHOW}


def _infra(rec, i):
    """{class: amount} for the infrastructure inside the area at this level or worse, or None."""
    ex = rec.get("exposed") or {}
    out = {}
    for key, _, nd in INFRA_SHOW:
        v = (ex.get(key) or {}).get(str(i))
        if v:
            v = round(float(v), nd) if nd else int(round(float(v)))
            if v:
                out[key] = v
    return out or None


# The ECMWF district reports the last _ecmwf() run read, kept so situation.build can compose from
# them without asking for them again (they are the same objects dr.report already holds in memory).
_DOCS = {}


def _situation(districts, status, flood_doc):
    """Cause -> effect -> where -> when, composed from documents NCOP has already built."""
    from . import situation
    try:
        per, national, summary = situation.build(_DOCS, flood_doc, _lead, dr.raster()["meta"], _name_index())
    except Exception as e:
        status.append({"id": "situation", "label": "Situation awareness", "state": "unavailable",
                       "as_of": None, "detail": str(e)[:120]})
        return None
    for d in districts:
        sig = per.get(d["i"])
        if sig:
            d["sit"] = sig
    n = sum(len(v) for v in per.values()) + len(national)
    status.append({"id": "situation", "label": "Situation awareness (knock-on effects)", "state": "ok", "as_of": None,
                   "detail": f"{n} knock-on effects worked out from the forecasts, the road network and the Flood Watch; "
                             "no extra data is fetched for them"})
    return {"national": national, "summary": summary, **situation.labels()}


def build():
    t0 = time.time()
    _progress_init()
    t = time.time()
    _task("grid", "run")
    R = dr.raster()
    meta = R["meta"]
    tot = dr.exposure_totals() or {}
    pop = tot.get("population")
    _task("grid", "done" if pop is not None else "warn",
          f"{len(meta)} districts, {len(tot)} exposure layers" if pop is not None
          else "exposure not built yet: people and infrastructure totals are missing", t)
    entries, status, inbox = [], [], []
    for part in (_ecmwf, _models, _lhasa2, _drought, _stations, _glof, _watches, _pmd):
        tid, t, before = _TASK_OF[part.__name__], time.time(), len(status)
        _task(tid, "run")
        try:
            part(entries, status, inbox) if part in (_watches, _pmd) else part(entries, status)
            rows = status[before:]
            _task(tid, _task_state(rows), _task_detail(rows), t)
        except Exception as e:
            _task(tid, "fail", f"{type(e).__name__}: {e}", t)
            log.warning("decision board: %s failed", part.__name__, exc_info=True)
    t, before = time.time(), len(status)
    _task("inbox", "run")
    try:
        _global_inbox(inbox, status)
        _task("inbox", _task_state(status[before:]), _task_detail(status[before:]) or f"{len(inbox)} alerts", t)
    except Exception as e:
        _task("inbox", "fail", f"{type(e).__name__}: {e}", t)
        log.warning("decision board: inbox failed", exc_info=True)
    by = {}
    for i, e in entries:
        by.setdefault(i, []).append(e)
    districts = []
    for i, m in enumerate(meta):
        prov = (m.get("province") or "").replace("_", " ")
        if prov.lower().startswith("indian illegally"):
            continue                                     # outside the area NCOP's authorities act on
        hz = sorted(by.get(i, []), key=lambda e: (-e["lvl"], e["day"] if e["day"] is not None else 99))
        districts.append({"i": i, "name": m["name"], "province": prov, "bbox": m.get("bbox"),
                          "population": int(round(float(pop[i]))) if pop is not None else None, "hazards": hz})
    t = time.time()
    _task("situation", "run")
    sit = _situation(districts, status, _FLOOD.get("doc"))
    _task("situation", "done", f"{len(sit.get('national') or [])} effects worked out", t)
    t = time.time()
    _task("rank", "run")
    worst_today = {d["name"]: max([e["lvl"] for e in d["hazards"] if e["day"] == 0 and e["h"] not in LANES] or [0]) for d in districts}
    prev, prev_day = _since_yesterday(worst_today)
    for d in districts:
        d["prev"] = None if prev is None else prev.get(d["name"])
    inbox.sort(key=lambda x: str(x.get("t") or ""), reverse=True)      # newest first ...
    inbox.sort(key=lambda x: -(x.get("lvl") or 0))                       # ... within each level, worst first
    doc = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "today": _today().isoformat(),
           "ladder": LADDER, "colors": LADDER_COLORS, "hazards": HAZARDS, "lanes": LANES, "mappings": MAPPINGS,
           "area_share": AREA_SHARE, "infra_labels": INFRA_LABELS, "situation": sit, "sources": status,
           "method": board_method.catalogue(), "inbox": inbox[:60], "districts": districts,
           "prev_day": prev_day, "build_s": round(time.time() - t0, 1),
           "notes": ["The 0-4 ladder and the mapping from each source are an NCOP proposal; NDMA has not approved them yet.",
                     "World Natural Disasters (which merges USGS, GDACS and other global feeds) appears in the inbox only; district levels come from PMD, the Watches and the forecast.",
                     "Rain is checked against three more models (PMD WRF, GDPS, GEFS): agreement raises confidence, disagreement lowers it.",
                     "PMD station readings count only when the station reported in the last 3 hours; GLOF sensor alert labels are not used while sensors are offline.",
                     "Food insecurity and drought are background lanes: slow-changing context shown in each district card, not used to rank districts unless switched on.",
                     "Air pollution comes from the National Air Quality Watch where it has a city; the Hawanama gridded forecast elsewhere is beta, low confidence and not counted in people totals.",
                     "A source older than its normal refresh is marked stale and its confidence lowered; it is never dropped.",
                     "Indian Illegally Occupied Jammu and Kashmir is left out of the ranking."]}
    _task("rank", "done", f"{len(districts)} districts ranked", t)
    return doc


def board():
    """(status, doc). Rebuilt in the background at most every BUILD_EVERY_S; 202 until the first one exists."""
    with _lock:
        doc = _STATE["doc"]
        every = BUILD_EVERY_S
        if doc and any(x.get("state") == "preparing" for x in doc.get("sources", [])):
            every = RETRY_PREPARING_S
        need = (doc is None or time.time() - _STATE["at"] > every) and not _STATE["building"]
        if need:
            _STATE["building"] = True

    def run():
        try:
            doc = build()
            _STATE.update(doc=doc, at=time.time(), error=None)
        except Exception as e:
            _STATE["error"] = f"{type(e).__name__}: {str(e)[:160]}"
            log.warning("decision board build failed", exc_info=True)
        finally:
            _STATE["building"] = False

    if need:
        threading.Thread(target=run, name="decision-board", daemon=True).start()
    if _STATE["doc"] is not None:
        return 200, {**_STATE["doc"], "age_s": round(time.time() - _STATE["at"]), "refreshing": _STATE["building"]}
    if _STATE["error"] and not _STATE["building"]:
        return 503, _STATE["error"]
    return 202, "The board is being prepared"


class DecisionBoardProgressView(View):
    """GET /api/decision-board/progress/ - the build's task list, for the loading view.

    Deliberately separate from the board itself: the board is cached by ETag on its build time, so
    progress cannot ride along without breaking that. This answer reads only process memory, has no
    body worth caching and is a few hundred bytes, so the loading view can poll it every couple of
    seconds without costing anything."""

    def get(self, request):
        r = JsonResponse(progress(), json_dumps_params={"ensure_ascii": False})
        r["Cache-Control"] = "no-store"
        return r


class DecisionBoardView(View):
    """GET /api/decision-board/ - every district on one 0-4 ladder across NCOP's hazards."""

    def get(self, request):
        code, body = board()
        if code == 200:
            # The board changes only when it is rebuilt: its build time is the version. The browser
            # revalidates every time (no-cache) and gets a 304 with no body when nothing changed.
            etag = f'"db-{body.get("generated_at", "")}"'
            if request.headers.get("If-None-Match") == etag:
                r = HttpResponseNotModified()
            else:
                r = JsonResponse(body, json_dumps_params={"ensure_ascii": False, "separators": (",", ":")})
            r["ETag"] = etag
            r["Cache-Control"] = "private, no-cache"
            return r
        r = JsonResponse({"detail": body}, status=code)
        if code == 202:
            r["Retry-After"] = "10"
        return r
