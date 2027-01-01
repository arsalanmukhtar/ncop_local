"""
Live weather stations and city forecasts for Pakistan, independent of PMD Monitor's stalled feeds.

Why: PMD Monitor (115.186.56.181:12304) stopped taking in METAR and SYNOP on 31 Oct 2026; its
city forecast stops in Aug 2026 and its lightning on 16 Aug 2026. PMD still sends its SYNOP
reports to the WMO network (GTS), and airports still issue METARs. weather.gov.pk and FFD sit
behind a Cloudflare challenge that NCOP does not bypass.

1) Stations  GET /api/pmd/stations-live/   (same fields as GCOP /api/pmd/monitor/stations/)
   - SYNOP (PMD's own stations, via GTS): DWD open data every 20 min, Ogimet once an hour for
     the stations DWD lacks, NOAA's gateway if both fail (synop_gts.py); last 26 h,
     decoded here (FM-12): temperature, dew point, humidity, pressure, wind, visibility,
     weather, max/min temperature and measured rain (6RRRt / 7R24 groups).
   - METAR (airports): NOAA Aviation Weather Center, every 10 min; the Iowa Environmental
     Mesonet relays the same reports when that fails (airport_reports.py).
   - PMD flood AWS: PMD Monitor (still live), every 10 min.
   The newest report per station wins. Coordinates come from PMD Monitor's station list,
   kept on disk (media/pmd_live/station_meta.json) so a Monitor outage does not lose them.

2) City forecast  GET /api/pmd/city-forecast/   (same fields as GCOP /api/pmd/monitor/city-forecast/)
   ECMWF IFS 0.25 deg (the run NCOP already uses), 12-hour steps (08:00-20:00, 20:00-08:00 PKT)
   for 6 days at 50 Pakistani cities. One Earth Engine call per new run (twice a day).
   Temperatures are corrected from the model's ground height to the city's real height
   (SRTM) at 6.5 degC per km, the standard lapse rate.

Everything is built in background threads (one at a time per feed) and kept on disk;
a request never waits on a third-party site.
"""

import json
import logging
import math
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from django.conf import settings
from django.http import JsonResponse
from django.views import View

log = logging.getLogger(__name__)

PKT = timezone(timedelta(hours=5))
_DIR = Path(settings.MEDIA_ROOT) / "pmd_live"
UA = {"User-Agent": "NCOP-weather-client/1.0"}
FRESH_S = 3 * 3600                     # a report older than this is not "current"
# ... except SYNOP, which is filed every 3 hours and reaches the network 32 min later (median; 43 min
# at the 95th percentile, 315 reports, 1 Jan 2027). At 3 hours exactly, every station expired together
# before the next round could arrive: over half the network was missing 17% of the day, and at the
# worst moment all of it. Three hours, plus the delay, plus NCOP's own 20-minute refresh, is four;
# with it the worst moment of the same day keeps 93% of the stations.
FRESH_BY_TYPE = {"synop": 4 * 3600}
KEEP_S = 26 * 3600                     # stations silent longer than this are dropped

OGIMET_URL = "https://www.ogimet.com/cgi-bin/getsynop"
EVERY = {"synop": 1200, "metar": 600, "monitor": 600}
FAIL_BACKOFF_S = 600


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


def _rh(t, td):
    if t is None or td is None:
        return None
    a, b = 17.625, 243.04
    return max(0, min(100, round(100 * math.exp(a * td / (b + td)) / math.exp(a * t / (b + t)))))


# ====================================================================== SYNOP (FM-12) decoding
_WW = [(range(95, 100), "Thunderstorm"), (range(91, 95), "Thunderstorm"), (range(85, 91), "Snow showers"),
       (range(80, 85), "Rain showers"), (range(70, 80), "Snow"), (range(60, 70), "Rain"), (range(50, 60), "Drizzle"),
       (range(40, 50), "Fog"), (range(36, 40), "Blowing snow"), (range(30, 36), "Dust storm"), (range(17, 18), "Thunder"),
       (range(13, 14), "Lightning"), (range(11, 13), "Shallow fog"), (range(10, 11), "Mist"), (range(6, 10), "Dust"),
       (range(5, 6), "Haze"), (range(4, 5), "Smoke")]
_TR_HOURS = {1: 6, 2: 12, 3: 18, 4: 24, 5: 1, 6: 2, 7: 3, 8: 9, 9: 15}


def _ww_text(ww, n):
    if ww is not None:
        for rng, text in _WW:
            if ww in rng:
                return text
    if n is None:
        return None
    return "Clear" if n == 0 else "Partly cloudy" if n <= 4 else "Cloudy" if n <= 7 else "Overcast" if n == 8 else "Sky obscured"


def _signed_tenths(g):
    if not re.fullmatch(r"\d[01]\d{3}", g):
        return None
    v = int(g[2:]) / 10
    return -v if g[1] == "1" else v


def _rrr(s):
    if not s.isdigit():
        return None
    v = int(s)
    return 0.0 if v == 990 else round((v - 990) / 10, 1) if v > 990 else float(v)


def _vis_km(vv):
    if not vv.isdigit():
        return None
    v = int(vv)
    if v <= 50:
        return v / 10
    if 56 <= v <= 80:
        return float(v - 50)
    if 81 <= v <= 88:
        return float(30 + (v - 80) * 5)
    if v == 89:
        return 70.0
    return {90: 0.0, 91: 0.05, 92: 0.2, 93: 0.5, 94: 1.0, 95: 2.0, 96: 4.0, 97: 10.0, 98: 20.0, 99: 50.0}.get(v)


def decode_synop(text, when):
    """One FM-12 land report -> dict of values (None where not reported). `when` is the UTC report time."""
    g = text.replace("=", " ").split()
    if len(g) < 5 or g[0] != "AAXX" or "NIL" in g[:4]:
        return None
    iw = g[1][-1]
    kt = iw in "34"
    out = {"time": when, "temperature": None, "dew_point": None, "humidity": None, "pressure": None, "msl_pressure": None,
           "wind_speed": None, "wind_direction": None, "visibility": None, "weather": None, "max_temperature": None,
           "min_temperature": None, "rain": [], "rain_24h": None}
    i = 3
    ir = g[i][0] if len(g[i]) == 5 else "/"
    out["visibility"] = _vis_km(g[i][3:5])
    i += 1
    n = ww = None
    if i < len(g) and len(g[i]) == 5:
        nd = g[i]
        n = int(nd[0]) if nd[0].isdigit() else None
        if nd[1:3].isdigit() and nd[3:5].isdigit():
            dd, ff = int(nd[1:3]), int(nd[3:5])
            i += 1
            if ff == 99 and i < len(g) and g[i].startswith("00"):
                ff = int(g[i][2:]) if g[i][2:].isdigit() else None
                i += 1
            if ff is not None:
                out["wind_speed"] = round(ff * 0.5144, 1) if kt else float(ff)
                out["wind_direction"] = None if dd in (0, 99) else dd * 10
        else:
            i += 1
    section = 1
    for grp in g[i:]:
        if grp in ("333", "555", "222"):
            section = int(grp[0])
            continue
        if section == 5 or len(grp) != 5:
            continue
        k = grp[0]
        if section == 1:
            if k == "1":
                out["temperature"] = _signed_tenths(grp)
            elif k == "2":
                if grp[1] == "9" and grp[2:].isdigit():
                    out["humidity"] = int(grp[2:])
                else:
                    out["dew_point"] = _signed_tenths(grp)
            elif k == "3" and grp[1:].isdigit():
                v = int(grp[1:]) / 10
                out["pressure"] = v + 1000 if v < 100 else v
            elif k == "4" and grp[1] in "09" and grp[1:].isdigit():
                v = int(grp[1:]) / 10
                out["msl_pressure"] = v + 1000 if v < 100 else v
            elif k == "6" and ir in "01":
                mm, tr = _rrr(grp[1:4]), int(grp[4]) if grp[4].isdigit() else None
                if mm is not None and tr in _TR_HOURS:
                    out["rain"].append((_TR_HOURS[tr], mm))
            elif k == "7" and grp[1:3].isdigit():
                ww = int(grp[1:3])
        elif section == 3:
            if k == "1":
                out["max_temperature"] = _signed_tenths(grp)
            elif k == "2":
                out["min_temperature"] = _signed_tenths(grp)
            elif k == "6" and ir in "02":
                mm, tr = _rrr(grp[1:4]), int(grp[4]) if grp[4].isdigit() else None
                if mm is not None and tr in _TR_HOURS:
                    out["rain"].append((_TR_HOURS[tr], mm))
            elif k == "7" and grp[1:].isdigit():
                v = int(grp[1:])
                out["rain_24h"] = 0.0 if v == 9999 else v / 10
    if ir == "3":                                   # "no precipitation" in the standard period
        out["rain"].append((6 if when.hour % 6 == 0 else 3, 0.0))
    if out["rain_24h"] is None:
        out["rain_24h"] = next((mm for h, mm in out["rain"] if h == 24), None)
    if out["humidity"] is None:
        out["humidity"] = _rh(out["temperature"], out["dew_point"])
    out["weather"] = _ww_text(ww, n)
    return out


def parse_ogimet(text):
    """Ogimet CSV lines 'IIiii,YYYY,MM,DD,HH,mm,AAXX ...' -> {station_id: [decoded, ...]} newest first."""
    by = {}
    for line in text.splitlines():
        parts = line.split(",", 6)
        if len(parts) < 7 or not parts[0].isdigit():
            continue
        try:
            when = datetime(*map(int, parts[1:6]), tzinfo=timezone.utc)
        except ValueError:
            continue
        d = decode_synop(parts[6], when)
        if d:
            by.setdefault(parts[0], []).append(d)
    for v in by.values():
        v.sort(key=lambda d: d["time"], reverse=True)
    return by


# ====================================================================== feeds
_S = {k: {"data": None, "at": 0.0, "fail_at": 0.0, "busy": False, "error": None} for k in ("synop", "metar", "monitor")}
_lock = threading.Lock()


def _fetch_synop():
    from . import synop_gts
    return synop_gts.reports()


def _fetch_ogimet():
    now = datetime.now(timezone.utc)
    r = requests.get(OGIMET_URL, params={"begin": (now - timedelta(seconds=KEEP_S)).strftime("%Y%m%d%H00"),
                                         "end": now.strftime("%Y%m%d%H59"), "state": "Pak"}, headers=UA, timeout=40)
    r.raise_for_status()
    by = parse_ogimet(r.text)
    if not by:
        raise ValueError("Ogimet returned no Pakistani SYNOP reports")
    return by


def _fetch_metar():
    from . import airport_reports
    return airport_reports.metars()[0]


def _fetch_monitor():
    from . import views
    return views._mon_get("/api/gts_warnning_data", timeout=25).get("data") or []


_FETCH = {"synop": _fetch_synop, "metar": _fetch_metar, "monitor": _fetch_monitor}


def _refresh(kind):
    try:
        data = _FETCH[kind]()
        _S[kind].update(data=data, at=time.time(), error=None)
        if kind == "monitor":
            _update_meta(data)
    except Exception as e:
        log.warning("pmd_live %s feed failed: %s", kind, e)
        _S[kind].update(fail_at=time.time(), error=f"{type(e).__name__}: {str(e)[:160]}")
    finally:
        _S[kind]["busy"] = False


def _ensure(kind, wait=False):
    s = _S[kind]
    now = time.time()
    with _lock:
        due = now - s["at"] >= EVERY[kind] and now - s["fail_at"] >= FAIL_BACKOFF_S and not s["busy"]
        if due:
            s["busy"] = True
    if due:
        if wait:
            _refresh(kind)
        else:
            threading.Thread(target=_refresh, args=(kind,), daemon=True, name=f"pmd-live-{kind}").start()
    return s["data"]


# ---------------------------------------------------------------- station coordinates
_META_PATH = _DIR / "station_meta.json"
_META = {"data": None}
# A station that reports but is missing from PMD Monitor's list. Position: WMO station list, via Meteostat.
EXTRA_META = {"41532": {"name": "MUZAFFARABAD", "lat": 34.3667, "lon": 73.4833, "type": "synop"}}


def _meta():
    if _META["data"] is None:
        _META["data"] = _read_json(_META_PATH, {}) or {}
    return _META["data"]


def _update_meta(rows):
    m = _meta()
    changed = False
    for r in rows:
        sid, lat, lon = str(r.get("station_id") or ""), r.get("lat"), r.get("lon")
        if not sid or lat is None or lon is None:
            continue
        rec = {"name": (r.get("site_name") or r.get("name") or sid).strip(), "lat": float(lat), "lon": float(lon),
               "type": r.get("type")}
        if m.get(sid) != rec:
            m[sid] = rec
            changed = True
    if changed:
        try:
            _atomic_json(_META_PATH, m)
        except OSError as e:
            log.info("station meta write skipped: %s", e)


# ---------------------------------------------------------------- merge
def fresh_limit(station_type):
    """How old, in seconds, a reading of this kind of station may be and still count as current."""
    return FRESH_BY_TYPE.get(station_type, FRESH_S)


def _feature(lon, lat, props):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 4), round(lat, 4)]}, "properties": props}


def _base(code, name, typ, when_utc, source):
    return {"code": code, "name": name, "station_type": typ,
            "date_time": when_utc.astimezone(PKT).strftime("%Y-%m-%d %H:%M:%S"), "obs_time_utc": when_utc.strftime("%Y-%m-%d %H:%M UTC"),
            "source": source, "temperature": None, "humidity": None, "pressure": None, "wind_speed": None,
            "wind_direction": None, "rain_1h": None, "rain_6h": None, "rain_24h": None, "visibility": None,
            "warn_temp": None, "warn_wind": None, "warn_rain": None, "warn_vis": None}


def _synop_features(by):
    from .synop_gts import LABEL
    meta, out, missing = _meta(), [], 0
    for sid, reps in by.items():
        m = meta.get(sid) or EXTRA_META.get(sid)
        if not m:
            missing += 1
            continue
        cur = reps[0]
        p = _base(sid, m["name"].upper(), "synop", cur["time"], LABEL.get(cur.get("via"), LABEL["ogimet"]))
        r24 = next(((d["rain_24h"], d["time"]) for d in reps if d["rain_24h"] is not None), (None, None))
        r6 = next((mm for d in reps[:1] for h, mm in d["rain"] if h == 6), None)
        tmax = next((d["max_temperature"] for d in reps if d["max_temperature"] is not None), None)
        tmin = next((d["min_temperature"] for d in reps if d["min_temperature"] is not None), None)
        p.update(temperature=cur["temperature"], dew_point=cur["dew_point"], humidity=cur["humidity"],
                 pressure=cur["msl_pressure"] or cur["pressure"], station_pressure=cur["pressure"],
                 wind_speed=cur["wind_speed"], wind_direction=cur["wind_direction"], visibility=cur["visibility"],
                 weather=cur["weather"], rain_6h=r6, rain_24h=r24[0],
                 rain_24h_ending=r24[1].astimezone(PKT).strftime("%d %b %H:%M PKT") if r24[1] else None,
                 max_temperature=tmax, min_temperature=tmin, reports_24h=len(reps))
        out.append(_feature(m["lon"], m["lat"], p))
    return out, missing


def _metar_features(reps):
    from .pmd_nwfc import _weather_text
    by = {}
    for r in reps:
        if r.get("lat") is None or not isinstance(r.get("obsTime"), (int, float)):
            continue
        if r["icaoId"] not in by or r["obsTime"] > by[r["icaoId"]]["obsTime"]:
            by[r["icaoId"]] = r
    out = []
    for icao, r in by.items():
        when = datetime.fromtimestamp(r["obsTime"], timezone.utc)
        p = _base(icao, (r.get("name") or icao).split(",")[0].strip().upper(), "metar", when, r.get("obs_source") or "METAR (NOAA Aviation Weather Center)")
        t, td = r.get("temp"), r.get("dewp")
        vis = r.get("visib")
        p.update(temperature=t, dew_point=td, humidity=_rh(t, td), pressure=r.get("altim"),
                 wind_speed=round(r["wspd"] * 0.5144, 1) if isinstance(r.get("wspd"), (int, float)) else None,
                 wind_direction=r.get("wdir") if isinstance(r.get("wdir"), (int, float)) else None,
                 visibility=round(float(str(vis).rstrip("+")) * 1.609, 1) if vis not in (None, "") and str(vis).rstrip("+").replace(".", "", 1).isdigit() else None,
                 weather=_weather_text(r), raw_metar=r.get("rawOb"))
        out.append(_feature(r["lon"], r["lat"], p))
    return out


def _monitor_features(rows, types):
    out = []
    for r in rows:
        if r.get("type") not in types or r.get("lat") is None:
            continue
        try:
            # flood AWS times are UTC (they track the clock to the minute); Monitor's METAR/SYNOP rows are PKT
            when = datetime.strptime(r.get("date_time") or "", "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone.utc if r.get("type") == "floodaws" else PKT)
        except ValueError:
            continue
        p = _base(str(r.get("station_id")), (r.get("site_name") or r.get("name") or "").strip().upper(), r.get("type"),
                  when.astimezone(timezone.utc), "PMD Monitor")
        p.update(temperature=r.get("temp"), wind_speed=r.get("wind_speed"), wind_direction=r.get("wind_dir"),
                 visibility=(r["vis"] / 1000) if isinstance(r.get("vis"), (int, float)) else None,
                 rain_1h=r.get("pre") if r.get("type") == "floodaws" else None,
                 warn_temp=r.get("temp_warnning"), warn_wind=r.get("wind_warnning"),
                 warn_rain=r.get("pre_warnning"), warn_vis=r.get("tvis_warnning"))
        out.append(_feature(float(r["lon"]), float(r["lat"]), p))
    return out


_OUT = {"doc": None, "key": None}


def stations(wait=False):
    """Merged live station FeatureCollection (newest report per station; silent > 26 h dropped)."""
    syn, met, mon = _ensure("synop", wait), _ensure("metar", wait), _ensure("monitor", wait)
    key = (_S["synop"]["at"], _S["metar"]["at"], _S["monitor"]["at"])
    if _OUT["key"] == key and _OUT["doc"]:
        return _OUT["doc"]
    _meta()
    feats, missing = _synop_features(syn) if syn else ([], 0)
    feats += _metar_features(met or [])
    feats += _monitor_features(mon or [], {"floodaws", "metar", "synop"})
    now = datetime.now(timezone.utc)
    best = {}
    for f in feats:
        p = f["properties"]
        t = datetime.strptime(p["date_time"], "%Y-%m-%d %H:%M:%S").replace(tzinfo=PKT)
        age = (now - t).total_seconds()
        if age > KEEP_S or age < -3600:
            continue
        p["age_min"] = max(0, round(age / 60))
        p["fresh"] = age <= fresh_limit(p["station_type"])
        if p["code"] not in best or p["date_time"] > best[p["code"]]["properties"]["date_time"]:
            best[p["code"]] = f
    out = sorted(best.values(), key=lambda f: f["properties"]["name"])
    counts = {}
    for f in out:
        p = f["properties"]
        c = counts.setdefault(p["station_type"], [0, 0])
        c[0] += 1
        c[1] += bool(p["fresh"])
    doc = {"type": "FeatureCollection", "source": "NCOP live stations: PMD SYNOP via WMO GTS (DWD open data, Ogimet), METAR (NOAA AWC), PMD flood AWS (PMD Monitor)",
           "count": len(out), "fresh_count": sum(c[1] for c in counts.values()),
           "by_type": {k: {"stations": v[0], "fresh_3h": v[1]} for k, v in counts.items()},
           "feeds": {k: {"as_of": datetime.fromtimestamp(s["at"], timezone.utc).isoformat(timespec="seconds") if s["at"] else None,
                         "error": s["error"]} for k, s in _S.items()},
           "synop_without_coordinates": missing,
           "note": "Times are PKT. A station is 'fresh' if it reported in the last 3 hours (4 for SYNOP, which is filed 3-hourly and arrives late). Rain comes from SYNOP rain groups "
                   "(measured); METARs in Pakistan carry no rain.",
           "features": out}
    _OUT.update(doc=doc, key=key)
    return doc


class LiveStationsView(View):
    """GET /api/pmd/stations-live/"""

    def get(self, request):
        doc = stations()
        if not doc["features"]:
            r = JsonResponse({**doc, "detail": "Station feeds are being fetched"}, status=503)
            r["Retry-After"] = "20"
            return r
        r = JsonResponse(doc)
        r["Cache-Control"] = "public, max-age=300"
        return r


# ====================================================================== ECMWF city forecast
CITIES = [
    ("Islamabad", 73.05, 33.69), ("Lahore", 74.34, 31.55), ("Karachi", 67.01, 24.86), ("Peshawar", 71.58, 34.01),
    ("Quetta", 66.99, 30.18), ("Gilgit", 74.31, 35.92), ("Skardu", 75.63, 35.30), ("Muzaffarabad", 73.47, 34.37),
    ("Multan", 71.47, 30.20), ("Faisalabad", 73.08, 31.42), ("Hyderabad", 68.37, 25.40), ("Sukkur", 68.86, 27.70),
    ("Larkana", 68.21, 27.56), ("Jacobabad", 68.44, 28.28), ("Nawabshah", 68.41, 26.24), ("Badin", 68.84, 24.66),
    ("Thatta", 67.92, 24.75), ("Mithi", 69.80, 24.74), ("Gwadar", 62.33, 25.12), ("Turbat", 63.04, 26.00),
    ("Panjgur", 64.10, 26.97), ("Khuzdar", 66.61, 27.81), ("Sibi", 67.88, 29.54), ("Zhob", 69.45, 31.34),
    ("Dalbandin", 64.41, 28.89), ("Nokkundi", 62.75, 28.82), ("Bahawalpur", 71.68, 29.40), ("Dera Ghazi Khan", 70.63, 30.05),
    ("Dera Ismail Khan", 70.90, 31.83), ("Sargodha", 72.67, 32.08), ("Sialkot", 74.53, 32.49), ("Gujranwala", 74.19, 32.16),
    ("Jhelum", 73.73, 32.93), ("Murree", 73.39, 33.91), ("Abbottabad", 73.21, 34.15), ("Mingora (Swat)", 72.36, 34.77),
    ("Chitral", 71.79, 35.85), ("Dir", 71.88, 35.21), ("Kohat", 71.44, 33.58), ("Bannu", 70.60, 32.99),
    ("Parachinar", 70.10, 33.90), ("Chilas", 74.10, 35.42), ("Astore", 74.86, 35.37), ("Karimabad (Hunza)", 74.67, 36.32),
    ("Kotli", 73.90, 33.52), ("Rawalakot", 73.76, 33.86), ("Mianwali", 71.54, 32.58), ("Rahim Yar Khan", 70.30, 28.42),
    ("Sahiwal", 73.11, 30.67), ("Kalat", 66.59, 29.03),
]
LAPSE_K_PER_M = 0.0065
STEP_H = 12
MAX_LEAD_H = 144                           # IFS open data is 3-hourly to 144 h
_CF_PATH = _DIR / "city_forecast.json"
_CF = {"doc": None, "busy": False, "checked": 0.0, "fail_at": 0.0, "error": None}
CF_CHECK_S = 1800


def _compass(deg):
    return ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"][int((deg % 360) / 22.5 + 0.5) % 16]


def _beaufort(ms):
    for lim, name in [(0.5, "Calm"), (1.5, "Light air"), (3.3, "Light breeze"), (5.5, "Gentle breeze"), (7.9, "Moderate breeze"),
                      (10.7, "Fresh breeze"), (13.8, "Strong breeze"), (17.1, "Near gale"), (20.7, "Gale"), (24.4, "Strong gale")]:
        if ms < lim:
            return name
    return "Storm"


def _wx(mm, snow_frac, t_city=None):
    if mm is None:
        return None
    if mm < 0.5:
        return "Dry"
    if t_city is not None:                       # the model's snow share is for its own (often higher) ground
        snow_frac = 0.0 if t_city >= 4 else 1.0 if t_city <= 0 else snow_frac
    kind = "snow" if snow_frac >= 0.6 else "rain and snow" if snow_frac >= 0.2 else "rain"
    size = "Light" if mm < 5 else "Moderate" if mm < 25 else "Heavy"
    return f"{size} {kind}"


def _windows(run_dt, now):
    """12-hour windows starting 03Z/15Z (08:00/20:00 PKT) that have not ended and lie within the 3-hourly range."""
    out = []
    t = run_dt.replace(minute=0, second=0, microsecond=0)
    while t.hour not in (3, 15):
        t += timedelta(hours=3)
    while True:
        a = int((t - run_dt).total_seconds() // 3600)
        b = a + STEP_H
        if b > MAX_LEAD_H:
            break
        if t + timedelta(hours=STEP_H) > now:
            out.append((t, a, b))
        t += timedelta(hours=STEP_H)
    return out


def _build_city_forecast():
    from . import ews_layers as ews
    ee = ews._ee()
    run_dt, col = ews.ifs_run(ee)
    wins = _windows(run_dt, datetime.now(timezone.utc))
    if not wins:
        raise RuntimeError("ECMWF run too old for a city forecast")

    def step(h):
        return ee.Image(col.filter(ee.Filter.eq("forecast_hours", int(h))).first())

    def tp(h):
        return ee.Image(0) if h == 0 else step(h).select("total_precipitation_sfc")

    bands = []                                                     # IFS temperatures in Earth Engine are already degC
    for i, (_, a, b) in enumerate(wins):
        mid = step(a + 6)
        hrs = list(range(a + 3, b + 1, 3))
        sub = col.filter(ee.Filter.inList("forecast_hours", hrs))
        snow = ee.Image(0)
        for h in hrs:                                              # snow share of the window's precipitation
            amt = tp(h).subtract(tp(h - 3)).max(0)
            snow = snow.add(amt.multiply(step(h).select("precipitation_type_sfc").remap([5, 6, 7], [1, 1, 0.5], 0)))
        pre = tp(b).subtract(tp(a)).max(0)
        bands += [
            mid.select("temperature_2m_sfc").rename(f"t{i}"),
            mid.select("dewpoint_temperature_2m_sfc").rename(f"d{i}"),
            sub.select("max_2m_temperature_last_3h_sfc").max().rename(f"x{i}"),
            sub.select("min_2m_temperature_last_3h_sfc").min().rename(f"n{i}"),
            mid.select("u_component_of_wind_10m_sfc").rename(f"u{i}"),
            mid.select("v_component_of_wind_10m_sfc").rename(f"v{i}"),
            sub.map(lambda im: im.select("max_10m_wind_gust.*").rename("g")).max().rename(f"g{i}"),
            mid.select("mean_sea_level_pressure_sfc").divide(100).rename(f"m{i}"),
            pre.multiply(1000).rename(f"p{i}"),
            snow.divide(pre.max(1e-6)).min(1).rename(f"s{i}"),
        ]
    # model ground height from the hypsometric relation (surface vs sea-level pressure) at run start
    s0 = step(wins[0][1] + 6)
    lnr = s0.select("mean_sea_level_pressure_sfc").divide(s0.select("surface_pressure_sfc")).log().rename("lnr")
    img = ee.Image.cat(bands + [lnr, s0.select("land_sea_mask_sfc").rename("lsm")])
    # the 4 ECMWF grid points around each city (grid points on multiples of 0.25 deg)
    cand = []
    for ci, (_, lon, lat) in enumerate(CITIES):
        x0, y0 = math.floor(lon * 4) / 4, math.floor(lat * 4) / 4
        for gx in (x0, x0 + 0.25):
            for gy in (y0, y0 + 0.25):
                cand.append(ee.Feature(ee.Geometry.Point([gx, gy]), {"ci": ci, "dist": math.hypot((gx - lon) * math.cos(math.radians(lat)), gy - lat)}))
    sampled = img.reduceRegions(collection=ee.FeatureCollection(cand), reducer=ee.Reducer.first(), crs="EPSG:4326",
                                crsTransform=[0.25, 0, -180.125, 0, -0.25, 90.125])
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([lon, lat]), {"name": n}) for n, lon, lat in CITIES])
    elev = ee.Image("CGIAR/SRTM90_V4").reduceRegions(collection=fc, reducer=ee.Reducer.mean(), scale=500)
    res = ee.Dictionary({"rows": sampled.toList(len(cand)).map(lambda f: ee.Feature(f).toDictionary()),
                         "elev": elev.aggregate_array("mean")}).getInfo()
    pick = {}
    for row in res["rows"]:                       # nearest land point (land-sea mask >= 0.5), else nearest point
        key = (0 if (row.get("lsm") or 0) >= 0.5 else 1, row["dist"])
        if row.get("t0") is not None and (row["ci"] not in pick or key < pick[row["ci"]][0]):
            pick[row["ci"]] = (key, row)

    feats = []
    for ci, ((name, lon, lat), z) in enumerate(zip(CITIES, res["elev"])):
        if ci not in pick:
            continue
        row = pick[ci][1]
        zm, lnr, t0 = None, row.get("lnr"), row.get("t0")
        if isinstance(lnr, (int, float)) and isinstance(t0, (int, float)):
            zm = 287.05 * (t0 + 273.15) / 9.80665 * lnr                # hypsometric, then one pass with mean-layer T
            zm = 287.05 * (t0 + 273.15 + LAPSE_K_PER_M * zm / 2) / 9.80665 * lnr
        dz = (z - zm) if isinstance(z, (int, float)) and isinstance(zm, (int, float)) else 0.0
        corr = -LAPSE_K_PER_M * dz
        steps = []
        for i, (t, _, _) in enumerate(wins):
            g = lambda k: row.get(f"{k}{i}")
            tt, dd, x, n = g("t"), g("d"), g("x"), g("n")
            if tt is None:
                continue
            u, v = g("u") or 0.0, g("v") or 0.0
            ws = math.hypot(u, v)
            pre = g("p")
            steps.append({
                "ft": t.astimezone(PKT).strftime("%Y-%m-%d %H:%M"),
                "tem": round(tt + corr, 1), "tmax": round(x + corr, 1) if x is not None else None,
                "tmin": round(n + corr, 1) if n is not None else None, "rhu": _rh(tt, dd),
                "wspd": round(ws, 1), "wdir": _compass(math.degrees(math.atan2(-u, -v))), "wdesc": _beaufort(ws),
                "gust": round(g("g"), 1) if g("g") is not None else None,
                "pre": round(pre, 1) if pre is not None else None, "pre24": None,
                "prs": round(g("m"), 1) if g("m") is not None else None, "vis": None, "tcc": None,
                "wx": _wx(pre, g("s") or 0.0, tt + corr),
            })
        if not steps:
            continue
        for k in range(len(steps)):                                # rain over the next 24 h from this step
            if k + 1 < len(steps) and steps[k]["pre"] is not None and steps[k + 1]["pre"] is not None:
                steps[k]["pre24"] = round(steps[k]["pre"] + steps[k + 1]["pre"], 1)
        s = steps[0]
        day = steps[:2]
        feats.append(_feature(lon, lat, {
            "station_id": re.sub(r"[^a-z]+", "_", name.lower()).strip("_"), "name": name,
            "temp": s["tem"], "temp_max": max((d["tmax"] for d in day if d["tmax"] is not None), default=None),
            "temp_min": min((d["tmin"] for d in day if d["tmin"] is not None), default=None),
            "weather": s["wx"], "wind_speed": s["wspd"], "wind_dir": s["wdir"], "precipitation": s["pre"],
            "pressure": s["prs"], "humidity": s["rhu"], "visibility": None, "cloud_cover": None,
            "elevation_m": round(z) if isinstance(z, (int, float)) else None,
            "model_elevation_m": round(zm) if isinstance(zm, (int, float)) else None,
            "fc": json.dumps(steps, ensure_ascii=False),
        }))
    return {"type": "FeatureCollection", "source": "ECMWF IFS 0.25° open data (NCOP), city forecast",
            "run": run_dt.isoformat(), "count": len(feats), "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "note": "12-hour steps from 08:00 and 20:00 PKT. Temperature at the step's midpoint (14:00 / 02:00 PKT), "
                    "max/min over the 12 h, rain total over the 12 h. Temperatures corrected from the model's ground height "
                    "to the city's height (SRTM) at 6.5 °C per km. Wind at 10 m in m/s; gust is the 12 h maximum.",
            "features": feats}


def _cf_work():
    try:
        doc = _build_city_forecast()
        _CF.update(doc=doc, error=None)
        _atomic_json(_CF_PATH, doc)
        log.info("city forecast built: run %s, %d cities", doc["run"], doc["count"])
    except Exception as e:
        log.warning("city forecast build failed: %s", e)
        _CF.update(fail_at=time.time(), error=f"{type(e).__name__}: {str(e)[:160]}")
    finally:
        _CF["busy"] = False


def city_forecast(wait=False):
    if _CF["doc"] is None:
        _CF["doc"] = _read_json(_CF_PATH)
    now = time.time()
    if now - _CF["checked"] >= CF_CHECK_S and now - _CF["fail_at"] >= FAIL_BACKOFF_S and not _CF["busy"]:
        _CF["checked"] = now
        try:
            from . import ews_layers as ews
            run_dt, _ = ews.ifs_run(ews._ee())                     # cached 30 min inside ews_layers
            doc = _CF["doc"]
            stale_steps = doc and doc.get("features") and json.loads(doc["features"][0]["properties"]["fc"])[0]["ft"] < \
                (datetime.now(PKT) - timedelta(hours=STEP_H)).strftime("%Y-%m-%d %H:%M")
            need = not doc or doc.get("run") != run_dt.isoformat() or stale_steps
        except Exception as e:
            log.info("city forecast run check failed: %s", e)
            need = not _CF["doc"]
        if need:
            _CF["busy"] = True
            if wait:
                _cf_work()
            else:
                threading.Thread(target=_cf_work, daemon=True, name="pmd-city-forecast").start()
    return _CF["doc"]


def _trim_past(doc):
    """Drop steps that have already ended (a run is used for up to 12 h)."""
    cutoff = (datetime.now(PKT) - timedelta(hours=STEP_H)).strftime("%Y-%m-%d %H:%M")
    feats = []
    for f in doc["features"]:
        p = dict(f["properties"])
        steps = [s for s in json.loads(p["fc"]) if s["ft"] > cutoff]
        if not steps:
            continue
        s = steps[0]
        p.update(fc=json.dumps(steps, ensure_ascii=False), temp=s["tem"], weather=s["wx"], wind_speed=s["wspd"],
                 wind_dir=s["wdir"], precipitation=s["pre"], pressure=s["prs"], humidity=s["rhu"])
        feats.append({**f, "properties": p})
    return {**doc, "features": feats, "count": len(feats)}


class CityForecastView(View):
    """GET /api/pmd/city-forecast/"""

    def get(self, request):
        doc = city_forecast()
        if not doc:
            r = JsonResponse({"type": "FeatureCollection", "features": [], "detail": _CF["error"] or "City forecast is being prepared"},
                             status=503 if _CF["error"] and not _CF["busy"] else 202)
            r["Retry-After"] = "30"
            return r
        r = JsonResponse(_trim_past(doc))
        r["Cache-Control"] = "public, max-age=600"
        return r
