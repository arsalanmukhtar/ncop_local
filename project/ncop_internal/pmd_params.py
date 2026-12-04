"""
Live PMD glacier-lake / GLOF station telemetry, from PMD's Parameters API.

Why this module exists
----------------------
NCOP read glacier lakes through the GCOP relay of PMD Monitor,
`/api/pmd/monitor/glof-obs/`. On 4 Dec 2026 that feed answers with 185 stations in
which *every* reading is null, every station is OFFLINE and no station carries an
observation time - yet 147 of them still show a stale "WARNING" label left over from
PMD's last good run. NCOP refuses to read a label with no data behind it as an alert
(rightly), so glacier lakes were in practice unmonitored: `situation._melt` had to
announce "no glacial-lake sensor is reporting".

PMD's Parameters API serves the same network over a live path. The station ids are the
same PMD Datascape v3 ids as the dead relay (relay 955200 = Gulkin_ARG_1; this API's
955500 = Gulkin_DG_1, 955800 = Gulkin_WLR_3), so this is not a second, parallel
network - it is the same sensors, reporting. Measured on 4 Dec 2026: 158 of 303
stations inside PMD's 10-hour window, and of the 101 water-level stations 69 reported
within 48 h, 3 of them at Pre-alarm and 2 at Warning.

What it serves
--------------
1) `stations()`      - one Point per station, readings merged across the elements that
                       matter for a glacial-lake flood, with the station's alert state.
                       Shape is kept compatible with the old relay feed.
2) `parameter(name)` - one Point per station for a single parameter, with that
                       parameter's own alert state (the "pick a parameter" view).
3) `trend(...)`      - the raw series behind one station + one parameter (the chart).
4) `network()`       - PMD's own network totals, for a header badge.
5) `glof_status()`   - the summary `flood_ews` and the Decision Board read.

Alert state is PMD's own `stateId`, classified exactly as PMD's dashboard does
(PMD_PARAMETERS_API.md section 3), including the rule that **a station whose last
reading is older than 48 hours is Inactive whatever state PMD stamped on it** - the
very rule that keeps the 147 stale "WARNING" labels from ever becoming alerts again.

Cost and cadence
----------------
Upstream refreshes from PMD on a 10-minute cron, so polling faster than that returns
the same numbers (PMD_PARAMETERS_API.md section 6). Every fetch here is therefore on a
600 s cadence, runs in a background thread, and is kept on disk: a request is served
from the last good copy and never waits on the API. Silent stations are kept and shown
grey, never dropped, so an operator can see which sensors are down.
"""

import json
import logging
import math
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import requests
from django.conf import settings
from django.http import JsonResponse
from django.views import View

log = logging.getLogger(__name__)

PKT = timezone(timedelta(hours=5))
# The zone PMD actually stamps a reading time in, despite the `Z` suffix. See _parse_stamp.
STAMP_TZ = PKT
_DIR = Path(settings.MEDIA_ROOT) / "pmd_params"
UA = {"User-Agent": "NCOP-glof-client/1.0"}

# nginx in front of PMD's stack. The backend itself listens on 3001 inside their Docker
# network and PMD_PARAMETERS_API.md says not to hit it directly, so 8090 it is.
API_BASE = (os.environ.get("NCOP_PMD_PARAMS_BASE") or "http://172.18.0.15:8090").rstrip("/")

EVERY_S = 600                  # the upstream cron cadence; faster is wasted work
ELEMENTS_EVERY_S = 6 * 3600    # the parameter roster barely changes
NETWORK_EVERY_S = 600
TREND_EVERY_S = 300
FAIL_BACKOFF_S = 180
TIMEOUT_S = 25
INACTIVE_H = 48                # PMD_PARAMETERS_API.md section 3 / section 6

# PMD's six states, in the order their dashboard lists them, with their colours.
# These are hazard/level colours: they are never themed.
STATES = {
    "normal":   {"label": "Normal",    "color": "#22c55e"},
    "warning":  {"label": "Warning",   "color": "#facc15"},
    "prealarm": {"label": "Pre-alarm", "color": "#f97316"},
    "alarm":    {"label": "Alarm",     "color": "#dc2626"},
    "error":    {"label": "Error",     "color": "#6b7280"},
    "inactive": {"label": "Inactive",  "color": "#9ca3af"},
}
STATE_ORDER = ["normal", "warning", "prealarm", "alarm", "error", "inactive"]
# How bad a state is, for "the worst element decides the station".
# Error is a fault, not an alert, so it ranks below Warning; Inactive is "no reading".
RANK = {"inactive": -1, "normal": 0, "error": 1, "warning": 2, "prealarm": 3, "alarm": 4}
ALERT_STATES = ("warning", "prealarm", "alarm")

# The elements a glacial-lake flood shows up in, the ones that give it context, and the
# one that says whether the station itself is healthy. Ten calls per 10 minutes - one a
# minute - against an API whose own data only changes every 10.
STATION_ELEMENTS = (
    "Water Level", "Water Temperature", "Instantaneous Flow", "Cumulated Rain",
    "Rain Intensity", "Air Temperature", "Snow Level", "Relative Humidity",
    "Alarm Button", "Battery Voltage",
)

# Only these may put a station into alert. A glacial-lake outburst is read at the gauge
# as a surge in stage or discharge; "Alarm Button" is the panic button an operator at
# the site presses. Everything else is context.
#
# This split is not cosmetic. With every element allowed to escalate, PMD's own alarm
# band on **Battery Voltage** made Arkari_WLR_1 an "Alarm" station on 4 Dec 2026 on a
# battery reading of 11.6 V, and Reshun-Booni_WP_2 on 0.0 V - a flat battery announced
# as a glacial-lake flood. Rain and air temperature bands are likewise weather
# warnings, and NCOP already carries rain from GEFS, IFS, IMERG and the PMD gauges, so
# letting them fire here would both misname the hazard and double-count it.
ALERT_ELEMENTS = ("Water Level", "Instantaneous Flow", "Alarm Button")
# Station health, never an alert: it changes `battery_low`, nothing else.
HEALTH_ELEMENTS = ("Battery Voltage",)
BATTERY_LOW_V = 11.5            # a 12 V lead-acid pack near its usable floor

# Which element a glacial-lake outburst is read from.
GLOF_ELEMENT = "Water Level"
GLOF_SEASON = (5, 6, 7, 8, 9)   # same months flood_ews uses


# ------------------------------------------------------------------ small helpers
def _atomic_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


def _read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _slug(name):
    return "".join(c if c.isalnum() else "_" for c in str(name).lower()).strip("_")


def _parse_ts(s):
    """A genuinely-UTC ISO stamp (`fetchedAt`). Returns an aware datetime, or None."""
    if not s:
        return None
    try:
        t = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _parse_stamp(s):
    """
    A reading's own time (`lastUpdate`, and `ts` in a trend).

    These are **Pakistan time wearing a `Z` suffix**, not UTC, whatever
    PMD_PARAMETERS_API.md section 6 says. Measured on 4 Dec 2026 at 06:44 UTC: the
    newest `lastUpdate` across the 101 water-level stations read 12:30Z, 5.76 hours
    *ahead* of UTC, on a network that reports every 10 minutes - while `fetchedAt` on
    the same features read 06:42Z, within 40 seconds of true UTC. So `fetchedAt` is
    UTC and the reading stamps are UTC+5.

    Reading them as UTC would run the 48-hour Inactive rule on a 53-hour clock and
    show operators negative ages. `tests_pmd_params` asserts the newest stamp is never
    in the future under this interpretation, so if PMD ever fixes the suffix the test
    fails loudly and STAMP_TZ moves to UTC.
    """
    if not s:
        return None
    txt = str(s).strip()
    try:
        t = datetime.fromisoformat(txt.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if txt.endswith("Z") or t.tzinfo is None:
        return t.replace(tzinfo=STAMP_TZ)
    return t                      # a real offset was given: trust it


def _aware(t=None):
    """A moment to compare reading times against, zone-filled if a caller omitted one."""
    t = t or datetime.now(timezone.utc)
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def classify(state_id, last_update, now=None):
    """
    PMD's stateId -> one of STATES, exactly as PMD_PARAMETERS_API.md section 3 does it.

    The 48-hour rule comes first and outranks everything: a station that stopped
    reporting is Inactive no matter what state PMD last stamped on it. That is what
    stops the relay's 147 stale "WARNING" labels from being read as alerts.
    """
    now = _aware(now)
    t = _parse_stamp(last_update)
    if t is None or (now - t).total_seconds() > INACTIVE_H * 3600:
        return "inactive"
    s = _num(state_id)
    if s is None:
        return "inactive"
    if s == 0:
        return "normal"
    if s == 20:
        return "error"
    if 40 <= s < 70:
        return "warning"
    if 70 <= s < 90:
        return "prealarm"
    if s >= 90:
        return "alarm"
    return "inactive"          # 1-19, 21-39 and anything negative are not PMD states


# PMD passes a sensor fault through as INT32_MAX in milli-units: 2147483.647.
SENTINEL = 2147483.0
# What each element can physically read. Generous on purpose - these catch a broken
# sensor, not an unusual day. Stage is allowed slightly negative because a pressure
# transducer's zero is a datum, not the river bed (11 of 100 gauges read between
# -0.92 m and 0 m on 4 Dec 2026); snow likewise, for a sonic sensor's drift.
PLAUSIBLE = {
    "Water Level": (-5.0, 50.0),              # Pakistan's gauges top out near 9 m
    "Instantaneous Flow": (0.0, 20000.0),     # Indus in flood peaks ~ 3e4 cumecs
    "Cumulative Flow": (0.0, 20000.0),
    "Water Temperature": (-5.0, 40.0),
    "Air Temperature": (-60.0, 60.0),
    "Rain Intensity": (0.0, 500.0),
    "Cumulated Rain": (0.0, 5000.0),
    "Total Rain": (0.0, 5000.0),
    "Snow Level": (-20.0, 1500.0),
    "Relative Humidity": (0.0, 100.0),
    "Alarm Button": (0.0, 1.0),
    "Battery Voltage": (0.0, 30.0),
    "Atmospheric Pressure": (500.0, 1100.0),
}


def _reading(element, raw, state):
    """
    Screen a reading for physical plausibility before it is allowed to mean anything.

    On 4 Dec 2026 Gabral_DG_1 reported a water level of 2147483.647 m - INT32_MAX
    millimetres, PMD's sensor-fault sentinel - and PMD had stamped it "Warning". A
    gauge claiming 2,147 km of water is a broken gauge, not a glacial-lake flood.

    An out-of-range reading is carried as Error with the raw number kept for whoever
    services the station, and can never raise an alert, because Error ranks below
    Warning in RANK. A stale reading stays Inactive: no data is no data.
    """
    v = _num(raw)
    if v is None or state == "inactive":
        return v, state, None
    lo, hi = PLAUSIBLE.get(element, (None, None))
    if abs(v) >= SENTINEL or (lo is not None and not lo <= v <= hi):
        return None, "error", f"out of range for {element}: {v:g}"
    return v, state, None


def _station_type(name):
    """ARG / AWS / DG / WLR ... read off the station name, as the old relay feed did."""
    parts = str(name or "").split("_")
    for p in parts[1:]:
        u = p.upper()
        if u.isalpha() and 2 <= len(u) <= 4:
            return u
    return None


def _place(name):
    """`Gulkin_DG_1` -> `Gulkin`, matching the relay feed's `city`."""
    head = str(name or "").split("_")[0].strip()
    return head.replace("-", " ") or None


# ------------------------------------------------------------------ fetching
_S = {}                        # cache key -> {data, at, fail_at, busy, error}
_lock = threading.Lock()


def _st(key):
    with _lock:
        if key not in _S:
            disk = _read_json(_DIR / f"{_slug(key)}.json")
            _S[key] = {"data": (disk or {}).get("data"), "at": (disk or {}).get("at", 0.0),
                       "fail_at": 0.0, "busy": False, "error": None}
        return _S[key]


def _get(path):
    r = requests.get(f"{API_BASE}{path}", headers=UA, timeout=TIMEOUT_S)
    if r.status_code == 503:
        # section 2.4: the warm cache has not landed yet. Not an error worth caching.
        raise RuntimeError("PMD Parameters API is still warming up")
    r.raise_for_status()
    return r.json()


def _checked_latest(el, feats):
    """
    Refuse a `/latest` payload that is not station readings.

    This cache is kept on disk, so anything accepted here outlives the process. A test
    that patches `requests.get` for some other purpose once answered this module's own
    background refresh and its fixture was written to the real cache, where it then
    stood in for the whole water-level network - 1 station instead of 100 - until the
    file was deleted. A reading has a stationId; if the payload does not, it is not
    this API's and is treated as a failed fetch rather than cached and served.
    """
    if not isinstance(feats, list):
        raise ValueError(f"{el}: /latest did not return a feature list")
    if feats and not any((f.get("properties") or {}).get("stationId") is not None
                         for f in feats if isinstance(f, dict)):
        raise ValueError(f"{el}: /latest features carry no stationId; not PMD station readings")
    return feats


def _fetch(key):
    if key == "elements":
        els = (_get("/api/parameters/elements") or {}).get("elements") or []
        if els and not any(e.get("name") for e in els if isinstance(e, dict)):
            raise ValueError("/elements carried no parameter names")
        return els
    if key == "network":
        d = _get("/api/parameters/station-status") or {}
        if d and "totalStations" not in d:
            raise ValueError("/station-status did not carry totalStations")
        return d
    if key.startswith("latest:"):
        el = key.split(":", 1)[1]
        j = _get(f"/api/parameters/{quote(el)}/latest") or {}
        return _checked_latest(el, j.get("features") or [])
    raise KeyError(key)


_EVERY = {"elements": ELEMENTS_EVERY_S, "network": NETWORK_EVERY_S}


def _refresh(key, persist=True):
    s = _st(key)
    try:
        data = _fetch(key)
        s.update(data=data, at=time.time(), error=None)
        if persist:
            _atomic_json(_DIR / f"{_slug(key)}.json", {"at": s["at"], "data": data})
    except Exception as e:
        log.warning("pmd_params %s failed: %s", key, e)
        s.update(fail_at=time.time(), error=f"{type(e).__name__}: {str(e)[:160]}")
    finally:
        s["busy"] = False


def _ensure(key, wait=False, persist=True):
    """Serve the last good copy; refresh in the background when it is due."""
    s = _st(key)
    every = _EVERY.get(key, EVERY_S)
    now = time.time()
    with _lock:
        due = (now - s["at"] >= every and now - s["fail_at"] >= FAIL_BACKOFF_S
               and not s["busy"])
        if due:
            s["busy"] = True
    if due:
        if wait:
            _refresh(key, persist)
        else:
            threading.Thread(target=_refresh, args=(key, persist), daemon=True,
                             name=f"pmd-params-{_slug(key)}").start()
    return s["data"]


def _refresh_station_set():
    """One job for every element the station view merges, so it is one thread not ten."""
    try:
        for el in STATION_ELEMENTS:
            k = f"latest:{el}"
            s = _st(k)
            if time.time() - s["at"] < EVERY_S or s["busy"]:
                continue
            s["busy"] = True
            _refresh(k)
    finally:
        _STATIONS["busy"] = False


_STATIONS = {"busy": False, "at": 0.0}


def _ensure_stations(wait=False):
    now = time.time()
    with _lock:
        due = now - _STATIONS["at"] >= EVERY_S and not _STATIONS["busy"]
        if due:
            _STATIONS["busy"] = True
            _STATIONS["at"] = now
    if due:
        if wait:
            _refresh_station_set()
        else:
            threading.Thread(target=_refresh_station_set, daemon=True,
                             name="pmd-params-stations").start()


# ------------------------------------------------------------------ element roster
def elements(wait=False):
    """[{name, unit, stationCount}] - PMD's live parameter roster."""
    return _ensure("elements", wait=wait) or []


def units(wait=False):
    return {e["name"]: e.get("unit") for e in elements(wait=wait) if e.get("name")}


def element_names(wait=False):
    return [e["name"] for e in elements(wait=wait) if e.get("name")]


# ------------------------------------------------------------------ one parameter
def _threshold(p):
    """PMD's own alarm band for the current value, flattened for a popup."""
    ct = p.get("crossedThreshold")
    if not isinstance(ct, dict):
        return None
    out = {k: ct.get(k) for k in ("label", "operator", "min", "max", "condition") if ct.get(k) is not None}
    return out or None


def parameter(element, now=None, wait=False):
    """
    GeoJSON for one parameter: every station that registers it, silent ones included.

    Silent stations come back from PMD with `value: null, stateId: null` and are kept
    here, classified Inactive and coloured grey - PMD_PARAMETERS_API.md section 6 is
    explicit that they must not be dropped, because an operator needs to see which
    sensors are down.
    """
    now = _aware(now)
    key = f"latest:{element}"
    feats = _ensure(key, wait=wait) or []
    unit = units().get(element)
    out, counts = [], {k: 0 for k in STATE_ORDER}
    newest = None
    for f in feats:
        p = f.get("properties") or {}
        geom = f.get("geometry") or {}
        t = _parse_stamp(p.get("lastUpdate"))
        state = classify(p.get("stateId"), p.get("lastUpdate"), now)
        val, state, fault = _reading(p.get("element") or element, p.get("value"), state)
        counts[state] = counts.get(state, 0) + 1
        if t and (newest is None or t > newest):
            newest = t
        # clamped at 0: a station clock running fast must not read as a future age
        age_h = round(max(0.0, (now - t).total_seconds() / 3600), 1) if t else None
        name = p.get("stationName")
        out.append({"type": "Feature", "geometry": geom, "properties": {
            "id": str(p.get("stationId") or ""),
            "station_id": p.get("stationId"),
            "name": name,
            "city": _place(name),
            "station_type": _station_type(name),
            "element": p.get("element") or element,
            "value": val,
            "raw_value": _num(p.get("value")) if fault else None,
            "fault": fault,
            "unit": p.get("unit") or unit,
            "state": state,
            "state_label": STATES[state]["label"],
            "state_color": STATES[state]["color"],
            "alert_level": _num(p.get("stateId")),
            "alert_label": STATES[state]["label"].upper(),
            "pmd_state": p.get("stateDescr"),
            "obs_time": t.astimezone(PKT).strftime("%Y-%m-%d %H:%M") if t else None,
            "last_update": p.get("lastUpdate"),
            "age_h": age_h,
            "stale": bool(t is None or age_h is None or age_h > INACTIVE_H),
            "connectivity": "OFFLINE" if state == "inactive" else ("SENSOR_FAULT" if state == "error" else "ONLINE"),
            "crossed_threshold": _threshold(p),
        }})
    s = _st(key)
    return {"type": "FeatureCollection", "element": element, "unit": unit,
            "count": len(out), "counts": counts,
            "as_of": newest.isoformat() if newest else None,
            "fetched_at": datetime.fromtimestamp(s["at"], timezone.utc).isoformat() if s["at"] else None,
            "source": f"PMD Parameters API, {element}",
            "error": s["error"] if not out else None,
            "features": out}


# ------------------------------------------------------------------ merged station view
def stations(now=None, wait=False):
    """
    One Point per station, readings merged across STATION_ELEMENTS.

    The station's own state is the worst state among its elements that are still
    reporting; a station with nothing fresh is Inactive. Field names follow the old
    relay feed (`name`, `city`, `station_type`, `obs_time`, `alert_level`,
    `alert_label`, `connectivity`, `elements[]`) so the map layer and the weather
    report keep working, with `state`/`state_label`/`state_color` added for PMD's
    full six-state scale, which the relay's four-step scale could not express.
    """
    now = _aware(now)
    _ensure_stations(wait=wait)
    u = units()
    by = {}
    for el in STATION_ELEMENTS:
        for f in _st(f"latest:{el}")["data"] or []:
            p = f.get("properties") or {}
            sid = p.get("stationId")
            if sid is None:
                continue
            sid = str(sid)
            name = p.get("stationName")
            rec = by.setdefault(sid, {
                "id": sid, "station_id": p.get("stationId"), "name": name,
                "city": _place(name), "province": None, "station_type": _station_type(name),
                "geometry": f.get("geometry") or {}, "elements": [],
                "_best": "inactive", "_from": None, "_t": None, "_thr": None,
                "_alive": False, "battery_low": False, "battery_v": None,
                "has_water_level_sensor": False, "_gauge": False,
            })
            if not rec["geometry"].get("coordinates") and (f.get("geometry") or {}).get("coordinates"):
                rec["geometry"] = f["geometry"]
            t = _parse_stamp(p.get("lastUpdate"))
            state = classify(p.get("stateId"), p.get("lastUpdate"), now)
            val, state, fault = _reading(el, p.get("value"), state)
            rec["elements"].append({
                "name": el, "val": val, "unit": p.get("unit") or u.get(el),
                "raw_val": _num(p.get("value")) if fault else None, "fault": fault,
                "obs_time": t.astimezone(PKT).strftime("%Y-%m-%d %H:%M") if t else None,
                "state": state, "state_label": STATES[state]["label"],
                "stale": bool(t is None or (now - t).total_seconds() > INACTIVE_H * 3600),
                "crossed_threshold": _threshold(p),
            })
            fresh = not (t is None or (now - t).total_seconds() > INACTIVE_H * 3600)
            if el == GLOF_ELEMENT:
                rec["has_water_level_sensor"] = True
            if el in ALERT_ELEMENTS:
                rec["_gauge"] = True
            if el in HEALTH_ELEMENTS:
                if val is not None:
                    rec["battery_v"] = val
                    if val < BATTERY_LOW_V:
                        rec["battery_low"] = True
            elif el in ALERT_ELEMENTS and RANK[state] > RANK[rec["_best"]]:
                # only a gauge element may escalate the station - see ALERT_ELEMENTS
                rec["_best"] = state
                rec["_from"] = el
                rec["_thr"] = _threshold(p)
            if fresh and val is not None:
                rec["_alive"] = True               # something on this station is reporting
            if t and (rec["_t"] is None or t > rec["_t"]):
                rec["_t"] = t

    feats, counts = [], {k: 0 for k in STATE_ORDER}
    newest = None
    for rec in by.values():
        state = rec["_best"]
        if state == "inactive" and rec["_alive"]:
            # Reporting, but nothing a lake outburst would show in: a weather-only site,
            # or a gauge whose stage sensor is silent. Not an alert, and not "offline".
            state = "normal"
        counts[state] = counts.get(state, 0) + 1
        t = rec["_t"]
        if t and (newest is None or t > newest):
            newest = t
        # clamped at 0: a station clock running fast must not read as a future age
        age_h = round(max(0.0, (now - t).total_seconds() / 3600), 1) if t else None
        fresh = [e for e in rec["elements"] if not e["stale"] and e["val"] is not None]
        feats.append({"type": "Feature", "geometry": rec["geometry"], "properties": {
            "id": rec["id"], "station_id": rec["station_id"], "name": rec["name"],
            "city": rec["city"], "province": rec["province"], "station_type": rec["station_type"],
            "state": state, "state_label": STATES[state]["label"], "state_color": STATES[state]["color"],
            "alert_label": STATES[state]["label"].upper(),
            "alert_level": RANK[state] if RANK[state] > 0 else 0,
            "obs_time": t.astimezone(PKT).strftime("%Y-%m-%d %H:%M") if t else None,
            "last_update": t.isoformat() if t else None,
            "age_h": age_h,
            "stale": bool(t is None or age_h is None or age_h > INACTIVE_H),
            "connectivity": "OFFLINE" if state == "inactive" else ("SENSOR_FAULT" if state == "error" else "ONLINE"),
            "battery_low": rec["battery_low"],
            "battery_v": rec["battery_v"],
            "has_water_level_sensor": rec["has_water_level_sensor"],
            "role": "lake gauge" if rec["_gauge"] else "weather only",
            "state_from": rec["_from"],
            "crossed_threshold": rec["_thr"],
            "reading_count": len(fresh),
            "water_level": next((e["val"] for e in rec["elements"] if e["name"] == GLOF_ELEMENT and not e["stale"]), None),
            "elements": sorted(rec["elements"], key=lambda e: e["name"]),
        }})
    feats.sort(key=lambda f: (-RANK[f["properties"]["state"]], f["properties"]["name"] or ""))
    errs = [_st(f"latest:{el}")["error"] for el in STATION_ELEMENTS]
    return {"type": "FeatureCollection", "count": len(feats), "counts": counts,
            "as_of": newest.isoformat() if newest else None,
            "source": "PMD Parameters API (live), merged over "
                      + ", ".join(STATION_ELEMENTS),
            "elements_merged": list(STATION_ELEMENTS),
            "inactive_after_hours": INACTIVE_H,
            "error": next((e for e in errs if e), None) if not feats else None,
            "features": feats}


# ------------------------------------------------------------------ trend
def trend(element, station_id, days=1, wait=True):
    """The raw series behind one station + one parameter. days is clamped to 1-365."""
    try:
        d = max(1, min(365, int(days)))
    except (TypeError, ValueError):
        d = 1
    key = f"trend:{element}:{station_id}:{d}"
    s = _st(key)
    if s["data"] is None or time.time() - s["at"] >= TREND_EVERY_S:
        if wait:
            try:
                j = _get(f"/api/parameters/{quote(str(element))}/stations/{quote(str(station_id))}/trend?days={d}")
                s.update(data=j or {}, at=time.time(), error=None)
            except Exception as e:
                log.warning("pmd_params trend %s/%s failed: %s", element, station_id, e)
                s.update(fail_at=time.time(), error=f"{type(e).__name__}: {str(e)[:160]}")
        else:
            _ensure(key, persist=False)
    j = s["data"] or {}
    pts = []
    for p in j.get("points") or []:
        t = _parse_stamp(p.get("ts"))
        if t is None:
            continue
        # re-stamped with its real +05:00 offset, so a chart does not sit 5 h off
        pts.append({"ts": t.astimezone(PKT).isoformat(), "value": _num(p.get("value"))})
    vals = [p["value"] for p in pts if p["value"] is not None]
    return {"element": j.get("element") or element, "station_id": station_id, "days": d,
            "unit": units().get(element), "count": len(pts),
            "min": round(min(vals), 3) if vals else None,
            "max": round(max(vals), 3) if vals else None,
            "first": pts[0]["ts"] if pts else None, "last": pts[-1]["ts"] if pts else None,
            "change": round(vals[-1] - vals[0], 3) if len(vals) >= 2 else None,
            "error": s["error"] if not pts else None,
            "points": pts}


# ------------------------------------------------------------------ network totals
def network(wait=False):
    """PMD's own totals. `currentActive` counts the last `windowMinutes` (600 = 10 h)."""
    d = _ensure("network", wait=wait) or {}
    s = _st("network")
    return {"total": d.get("totalStations"), "ever_active": d.get("totalActive"),
            "active_now": d.get("currentActive"), "window_minutes": d.get("windowMinutes"),
            "error": s["error"] if not d else None}


# ------------------------------------------------------------------ the GLOF summary
def glof_status(now=None, wait=False):
    """
    What `flood_ews` and the Decision Board read for glacier lakes.

    Keeps the keys the old relay-based summary had (`status`, `stations`, `online`,
    `alerts`, `offline_with_label`, `in_season`) so its readers need no special case,
    and adds the live detail: per-state counts, the water-level picture, and PMD's own
    threshold band for each station in alert.
    """
    now = _aware(now)
    doc = stations(now=now, wait=wait)
    feats = doc["features"]
    if not feats:
        return {"status": "not available", "why": doc.get("error") or "no station reported",
                "stations": 0, "online": 0, "alerts": [], "offline_with_label": 0,
                "in_season": now.astimezone(PKT).month in GLOF_SEASON, "source": "PMD Parameters API"}
    counts = doc["counts"]
    online = sum(counts.get(k, 0) for k in STATE_ORDER if k != "inactive")
    alerts = []
    for f in feats:
        p = f["properties"]
        if p["state"] not in ALERT_STATES:
            continue
        src = next((e for e in p["elements"] if e["name"] == p.get("state_from")), None)             or next((e for e in p["elements"]
                     if e["name"] in ALERT_ELEMENTS and e["state"] in ALERT_STATES), None)
        alerts.append({"name": p["name"], "city": p["city"], "label": p["alert_label"],
                       "state": p["state"], "element": (src or {}).get("name"),
                       "value": (src or {}).get("val"), "unit": (src or {}).get("unit"),
                       "band": ((src or {}).get("crossed_threshold") or {}).get("label"),
                       "role": p.get("role"), "battery_low": p.get("battery_low"),
                       "obs_time": p["obs_time"], "age_h": p["age_h"],
                       "coords": (f.get("geometry") or {}).get("coordinates")})
    alerts.sort(key=lambda a: -RANK.get(a["state"], 0))
    wl = parameter(GLOF_ELEMENT, now=now, wait=wait)
    wl_fresh = [f for f in wl["features"] if not f["properties"]["stale"]]
    net = network(wait=wait)
    return {"status": "valid" if online else "not available",
            "stations": len(feats), "online": online, "counts": counts,
            "alerts": alerts[:20], "alert_count": len(alerts),
            # kept for the readers that used to warn about the dead relay's stale labels
            "offline_with_label": 0,
            "water_level": {"stations": wl["count"], "reporting": len(wl_fresh),
                            "in_alert": sum(1 for f in wl["features"]
                                            if f["properties"]["state"] in ALERT_STATES),
                            "as_of": wl["as_of"]},
            "network": net, "as_of": doc["as_of"],
            "inactive_after_hours": INACTIVE_H,
            "source": "PMD Parameters API (live)",
            "in_season": now.astimezone(PKT).month in GLOF_SEASON}


# ====================================================================== views
class GlofStationsView(View):
    """GET /api/pmd/glof/stations/ - the merged live station view."""

    def get(self, request):
        doc = stations()
        if not doc["features"]:
            r = JsonResponse({**doc, "detail": doc.get("error") or "Station readings are being fetched"},
                             status=503)
            r["Retry-After"] = "20"
            return r
        r = JsonResponse(doc)
        r["Cache-Control"] = "public, max-age=300"
        return r


class GlofElementsView(View):
    """GET /api/pmd/glof/elements/ - the parameter picker's roster."""

    def get(self, request):
        els = elements()
        if not els:
            r = JsonResponse({"elements": [], "detail": _st("elements")["error"] or "Parameter list is being fetched"},
                             status=503)
            r["Retry-After"] = "15"
            return r
        r = JsonResponse({"elements": els, "states": STATES, "state_order": STATE_ORDER,
                          "inactive_after_hours": INACTIVE_H, "network": network()})
        r["Cache-Control"] = "public, max-age=3600"
        return r


class GlofParameterView(View):
    """GET /api/pmd/glof/parameter/?element=Water%20Level"""

    def get(self, request):
        el = (request.GET.get("element") or GLOF_ELEMENT).strip()
        known = element_names()
        if known and el not in known:
            return JsonResponse({"type": "FeatureCollection", "features": [],
                                 "detail": f"Unknown parameter {el!r}"}, status=404)
        doc = parameter(el)
        if not doc["features"]:
            r = JsonResponse({**doc, "detail": doc.get("error") or "Readings are being fetched"}, status=503)
            r["Retry-After"] = "20"
            return r
        r = JsonResponse(doc)
        r["Cache-Control"] = "public, max-age=300"
        return r


class GlofTrendView(View):
    """GET /api/pmd/glof/trend/?element=Water%20Level&station=955500&days=7"""

    def get(self, request):
        el = (request.GET.get("element") or GLOF_ELEMENT).strip()
        sid = (request.GET.get("station") or "").strip()
        if not sid:
            return JsonResponse({"detail": "station is required"}, status=400)
        doc = trend(el, sid, request.GET.get("days") or 1)
        if not doc["points"]:
            r = JsonResponse({**doc, "detail": doc.get("error") or "No readings in this window"},
                             status=503 if doc.get("error") else 200)
            if doc.get("error"):
                r["Retry-After"] = "20"
            return r
        r = JsonResponse(doc)
        r["Cache-Control"] = "public, max-age=300"
        return r
