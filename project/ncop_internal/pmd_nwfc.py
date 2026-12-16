"""
PMD NWFC (weather.gov.pk/nwfc) — NCOP's own station-observation scraper.

PMD has authorised NCOP to use this data. weather.gov.pk sits behind Cloudflare's bot
challenge, so plain requests are refused (403, "Cf-Mitigated: challenge"). NCOP does
NOT try to defeat that challenge. Instead PMD lets NCOP through on their side, with one of:
  - a Cloudflare IP allow rule for the NCOP server, or
  - a WAF "skip" rule keyed on a secret request header. Put that header in .env:
        NWFC_REQUEST_HEADERS={"X-PMD-Access": "<value PMD gives you>"}
Optional: NWFC_BASE (default https://weather.gov.pk/nwfc).

Parsing follows GCOP (GCOP_PMD_NWFC_Scraping_Reference.md): the weather-observations
page embeds its data as `var stations = [...]`; read with a regex + json.loads.

Route: GET /api/pmd/nwfc/observations/ — GeoJSON, cached 30 min, last good copy kept
48 h (memory + media/pmd_nwfc/observations.json) and served, tagged stale, when the
site is unreachable or still challenging this server.
"""

import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests
from django.conf import settings
from django.http import JsonResponse
from django.views import View

logger = logging.getLogger(__name__)

BASE = os.environ.get("NWFC_BASE", "https://weather.gov.pk/nwfc").rstrip("/")
TTL_S = 1800
STALE_S = 48 * 3600
FAIL_BACKOFF_S = 300
TIMEOUT = 20
_STORE = Path(settings.MEDIA_ROOT) / "pmd_nwfc" / "observations.json"

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Referer": "https://weather.gov.pk/",
}


def _extra_headers():
    raw = os.environ.get("NWFC_REQUEST_HEADERS", "").strip()
    if not raw:
        return {}
    try:
        h = json.loads(raw)
        return {str(k): str(v) for k, v in h.items()} if isinstance(h, dict) else {}
    except ValueError:
        logger.warning("NWFC_REQUEST_HEADERS is not valid JSON; ignored")
        return {}


class NwfcBlocked(Exception):
    """weather.gov.pk answered with Cloudflare's challenge instead of the page."""


def fetch_page(path):
    r = requests.get(f"{BASE}/{path}", headers={**_HEADERS, **_extra_headers()}, timeout=TIMEOUT, allow_redirects=True)
    if r.status_code == 403 and (r.headers.get("Cf-Mitigated") == "challenge" or "cloudflare" in r.headers.get("Server", "").lower()):
        raise NwfcBlocked("weather.gov.pk is challenging this server (Cloudflare). Ask PMD to allow NCOP's IP or "
                          "set NWFC_REQUEST_HEADERS to the header PMD's Cloudflare rule expects.")
    r.raise_for_status()
    if "html" not in r.headers.get("Content-Type", "").lower():
        raise ValueError(f"unexpected content type {r.headers.get('Content-Type')}")
    return r.text


_STATIONS_RE = (re.compile(r"var\s+stations\s*=\s*(\[[\s\S]*?\]);\s*(?:var|//|</script>)"),
                re.compile(r"var\s+stations\s*=\s*(\[[\s\S]*?\]);"))


def _num(v):
    try:
        return float(v) if v not in (None, "", "None") else None
    except (TypeError, ValueError):
        return None


def _rain_pick(*candidates):
    """First non-zero reading; a lone 0 from a single source is METAR's "000" no-data
    sentinel unless it is the only reading (then it is a real SYNOP zero)."""
    nums = [_num(v) for v in candidates]
    for n in nums:
        if n is not None and n != 0:
            return n
    present = [n for n in nums if n is not None]
    if len(present) == 1 and present[0] == 0:
        return None
    return present[0] if present else None


def parse_observations(html):
    """HTML of weather-observations -> GeoJSON FeatureCollection (GCOP-compatible fields)."""
    m = _STATIONS_RE[0].search(html) or _STATIONS_RE[1].search(html)
    if not m:
        raise ValueError("stations array not found in the page")
    stations = json.loads(m.group(1))
    features = []
    for s in stations:
        lat, lon = _num(s.get("latitude")), _num(s.get("longitude"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
            continue
        obs = s.get("latest_verified_data") or {}
        syn = s.get("latest_synop_data") or {}
        mx = s.get("maximum_synop_data") or {}
        mn = s.get("minimum_synop_data") or {}
        rain24 = _rain_pick(obs.get("rain_24hourly") or obs.get("rain_24h"),
                            syn.get("rain_24hourly") or syn.get("rain_24h") or syn.get("daily_rainfall") or syn.get("precipitation_24h"))
        rain3 = _rain_pick(obs.get("rain_3hourly") or obs.get("rain_3h"), syn.get("rain_3hourly") or syn.get("rain_3h"))
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {
                "id": s.get("id"), "code": s.get("code", ""), "name": s.get("name", ""), "province_id": s.get("province_id"),
                "temperature": _num(obs.get("temperature") or syn.get("air_temperature")),
                "humidity": _num(obs.get("humidity") or syn.get("relative_humidity")),
                "pressure": _num(obs.get("pressure") or syn.get("station_level_pressure")),
                "wind_speed": _num(obs.get("wind_speed") or syn.get("wind_speed")),
                "wind_direction": obs.get("wind_direction") or syn.get("wind_direction") or "",
                "dew_point": _num(obs.get("dew_point") or syn.get("dew_point")),
                "rain_3h": rain3 or None, "rain_24h": rain24,
                "weather": obs.get("weather") or obs.get("cloud_status") or syn.get("present_weather") or "",
                "sea_level_pressure": _num(syn.get("sea_level_pressure")),
                "max_temperature": _num(mx.get("temperature") or obs.get("temperature") or syn.get("air_temperature")),
                "min_temperature": _num(mn.get("temperature") or syn.get("minimum_temperature")),
                "obs_time": obs.get("date_time") or syn.get("date") or "",
            },
        })
    return {"type": "FeatureCollection", "count": len(features), "source": "PMD NWFC (weather.gov.pk)", "features": features}


# ---------------------------------------------------------------------------
# Fallback while NWFC is unreachable: the most accurate open sources per value
#   - current conditions, 24 h max/min temperature: METAR reports from Pakistan's
#     synoptic/airport stations (NOAA Aviation Weather Center, measured, hourly);
#   - 24 h rainfall: NASA GPM IMERG V07 at each station (satellite, 0.1°, about
#     a day behind; METARs in Pakistan carry no rainfall). Labelled per feature.
# ---------------------------------------------------------------------------
AWC_URL = "https://aviationweather.gov/api/data/metar"
PK_BBOX = "23.5,60.8,37.2,77.9"                    # lat_min,lon_min,lat_max,lon_max
_WX = [("TS", "Thunderstorm"), ("SN", "Snow"), ("RA", "Rain"), ("DZ", "Drizzle"), ("SH", "Showers"), ("FG", "Fog"),
       ("BR", "Mist"), ("DS", "Dust storm"), ("SS", "Sand storm"), ("DU", "Dust"), ("SA", "Sand"), ("HZ", "Haze"), ("FU", "Smoke")]
_COVER = {"CLR": "Clear", "SKC": "Clear", "CAVOK": "Clear", "NSC": "Clear", "FEW": "Partly cloudy", "SCT": "Partly cloudy",
          "BKN": "Cloudy", "OVC": "Overcast"}


def _weather_text(rep):
    wx = (rep.get("wxString") or "").upper()
    for code, text in _WX:
        if code in wx:
            return ("Heavy " if "+" in wx else "Light " if "-" in wx else "") + text.lower() if code in ("RA", "SN", "DZ", "SH") else text
    covers = [c.get("cover") for c in (rep.get("clouds") or []) if isinstance(c, dict)]
    for c in ("OVC", "BKN", "SCT", "FEW"):
        if c in covers:
            return _COVER[c]
    return _COVER.get((rep.get("cover") or "").upper(), "Clear")


def _rh(t, td):
    if t is None or td is None:
        return None
    import math
    a, b = 17.625, 243.04
    return round(100 * math.exp(a * td / (b + td)) / math.exp(a * t / (b + t)))


RAIN_TTL_S = 3 * 3600                     # IMERG runs ~a day behind; refresh every 3 h
_rain = {"by": {}, "period": None, "at": 0.0, "busy": False}


def _imerg_rain_24h_compute(points):
    """{icao: mm} — sum of the latest 24 h of GPM IMERG V07 at each point (one Earth Engine call)."""
    from . import ews_layers
    ee = ews_layers._ee()
    col = ee.ImageCollection("NASA/GPM_L3/IMERG_V07").select("precipitation")
    end = ee.Date(col.sort("system:time_start", False).first().get("system:time_start")).advance(30, "minute")
    start = end.advance(-24, "hour")
    total = col.filterDate(start, end).sum().multiply(0.5)          # mm/h per half hour -> mm
    fc = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([lon, lat]), {"id": k}) for k, (lon, lat) in points.items()])
    res = ee.Dictionary({
        "rows": total.reduceRegions(collection=fc, reducer=ee.Reducer.first(), scale=11132).aggregate_array("first"),
        "ids": fc.aggregate_array("id"),
        "period": start.format("dd MMM HH:mm").cat("–").cat(end.format("dd MMM HH:mm")).cat(" UTC"),
    }).getInfo()
    return dict(zip(res["ids"], res["rows"])), res["period"]


def _imerg_rain_24h(points):
    """Cached IMERG rain; refreshed in the background so a request never waits on Earth Engine."""
    if time.time() - _rain["at"] >= RAIN_TTL_S and not _rain["busy"] and points:
        _rain["busy"] = True

        def work():
            try:
                by, period = _imerg_rain_24h_compute(points)
                _rain.update(by=by, period=period, at=time.time())
            except Exception as e:                                  # rain is optional in the fallback
                logger.info("IMERG rainfall for fallback skipped: %s", e)
                _rain["at"] = time.time() - RAIN_TTL_S + FAIL_BACKOFF_S
            finally:
                _rain["busy"] = False
        threading.Thread(target=work, daemon=True, name="nwfc-imerg").start()
    return _rain["by"], _rain["period"]


def open_fallback():
    """GeoJSON in the NWFC field layout built from METAR (+ IMERG rain)."""
    hdr = {"User-Agent": "NCOP-weather-client/1.0"}
    # 1) which Pakistani stations reported in the last 3 h; 2) their last 24 h (the API caps
    # one answer at 400 reports, so asking per station keeps the 24 h history complete)
    r = requests.get(AWC_URL, params={"bbox": PK_BBOX, "format": "json", "hours": 3}, headers=hdr, timeout=TIMEOUT)
    r.raise_for_status()
    ids = sorted({x["icaoId"] for x in r.json() if (x.get("icaoId") or "").startswith("OP")})   # Pakistan stations
    if not ids:
        raise ValueError("no Pakistani METAR stations reported")
    r = requests.get(AWC_URL, params={"ids": ",".join(ids), "format": "json", "hours": 24}, headers=hdr, timeout=TIMEOUT)
    r.raise_for_status()
    reports = r.json()
    by = {}
    for rep in reports:
        by.setdefault(rep["icaoId"], []).append(rep)
    points = {k: (v[0]["lon"], v[0]["lat"]) for k, v in by.items() if v[0].get("lat") is not None}
    rain, rain_period = _imerg_rain_24h(points)
    feats = []
    for icao, reps in by.items():
        reps.sort(key=lambda x: x.get("obsTime") or x.get("reportTime") or "", reverse=True)
        cur = reps[0]
        if cur.get("lat") is None:
            continue
        temps = [x["temp"] for x in reps if isinstance(x.get("temp"), (int, float))]
        t, td = cur.get("temp"), cur.get("dewp")
        name = (cur.get("name") or icao).split(",")[0].strip()
        rmm = rain.get(icao)
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [cur["lon"], cur["lat"]]},
            "properties": {
                "id": icao, "code": icao, "name": name.upper(), "province_id": None,
                "temperature": t, "humidity": _rh(t, td), "dew_point": td,
                "pressure": cur.get("altim"), "sea_level_pressure": cur.get("slp"),
                # knots -> m/s, the unit NCOP's NWFC popup and charts use
                "wind_speed": round(cur["wspd"] * 0.5144, 1) if isinstance(cur.get("wspd"), (int, float)) else None,
                "wind_direction": cur.get("wdir") if cur.get("wdir") not in (None, "VRB") else (cur.get("wdir") or ""),
                "weather": _weather_text(cur),
                "visibility": cur.get("visib"),
                "max_temperature": max(temps) if temps else None, "min_temperature": min(temps) if temps else None,
                "rain_3h": None,
                "rain_24h": round(rmm, 1) if isinstance(rmm, (int, float)) else None,
                "rain_24h_source": f"NASA GPM IMERG V07 (satellite), {rain_period}" if rain_period else None,
                "obs_time": (datetime.fromtimestamp(cur["obsTime"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                             if isinstance(cur.get("obsTime"), (int, float)) else cur.get("reportTime") or ""),
                "raw_metar": cur.get("rawOb"),
                "obs_source": "METAR (NOAA Aviation Weather Center)",
            },
        })
    return {"type": "FeatureCollection", "count": len(feats), "features": feats,
            "source": "Fallback while PMD NWFC is unreachable: station METARs (NOAA Aviation Weather Center); "
                      "24 h rain from NASA GPM IMERG V07",
            "fallback": True}


_lock = threading.Lock()
_state = {"data": None, "at": 0.0, "fail_at": 0.0, "error": None}
_fb = {"data": None, "at": 0.0, "fail_at": 0.0}
FB_TTL_S = 1800


def _add_synop(data):
    """Add PMD's own SYNOP stations (via WMO GTS, decoded in pmd_live) with their measured rain."""
    from . import pmd_live
    try:
        live = pmd_live.stations()
    except Exception as e:                                          # optional: METARs alone still work
        logger.info("SYNOP stations for NWFC fallback skipped: %s", e)
        return
    have = {f["properties"]["code"] for f in data["features"]}
    n = 0
    for f in live.get("features") or []:
        p = f["properties"]
        if p.get("station_type") != "synop" or p["code"] in have or (p.get("age_min") or 0) > 6 * 60:
            continue
        data["features"].append({"type": "Feature", "geometry": f["geometry"], "properties": {
            "id": p["code"], "code": p["code"], "name": p["name"], "province_id": None,
            "temperature": p.get("temperature"), "humidity": p.get("humidity"), "dew_point": p.get("dew_point"),
            "pressure": p.get("pressure"), "sea_level_pressure": p.get("pressure"),
            "wind_speed": p.get("wind_speed"), "wind_direction": p.get("wind_direction"),
            "weather": p.get("weather") or "", "visibility": p.get("visibility"),
            "max_temperature": p.get("max_temperature"), "min_temperature": p.get("min_temperature"),
            "rain_3h": None, "rain_24h": p.get("rain_24h"),
            "rain_24h_source": f"PMD rain gauge (SYNOP), 24 h to {p['rain_24h_ending']}" if p.get("rain_24h_ending") else None,
            "obs_time": p.get("obs_time_utc") or "", "obs_source": "PMD SYNOP via WMO GTS (Ogimet)"}})
        n += 1
    if n:
        data["count"] = len(data["features"])
        data["source"] = ("Fallback while PMD NWFC is unreachable: PMD SYNOP stations via WMO GTS (Ogimet, measured rain); "
                          "airport METARs (NOAA Aviation Weather Center) with 24 h rain from NASA GPM IMERG V07")


def fallback_observations():
    now = time.time()
    if _fb["data"] and now - _fb["at"] < FB_TTL_S:
        return _fb["data"]
    if now - _fb["fail_at"] < FAIL_BACKOFF_S:
        return _fb["data"]
    try:
        data = open_fallback()
        _add_synop(data)
        data["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        _fb.update(data=data, at=now)
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning("NWFC fallback (METAR) failed: %s", e)
        _fb["fail_at"] = now
    return _fb["data"]


def observations():
    """(payload, stale, error). Fresh for TTL_S; last good copy (≤ 48 h) when the site fails."""
    now = time.time()
    with _lock:
        if _state["data"] and now - _state["at"] < TTL_S:
            return _state["data"], False, None
        if _state["data"] is None and _STORE.exists():
            try:
                saved = json.loads(_STORE.read_text(encoding="utf-8"))
                _state.update(data=saved["data"], at=saved["at"])
                if now - _state["at"] < TTL_S:
                    return _state["data"], False, None
            except (OSError, ValueError, KeyError):
                pass
        if now - _state["fail_at"] >= FAIL_BACKOFF_S:
            try:
                data = parse_observations(fetch_page("weather-observations"))
                data["fetched_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
                _state.update(data=data, at=now, error=None)
                try:
                    _STORE.parent.mkdir(parents=True, exist_ok=True)
                    _STORE.write_text(json.dumps({"at": now, "data": data}), encoding="utf-8")
                except OSError as e:
                    logger.info("NWFC cache write skipped: %s", e)
                return data, False, None
            except (requests.RequestException, ValueError, NwfcBlocked) as e:
                logger.warning("PMD NWFC observations: %s", e)
                _state.update(fail_at=now, error=str(e))
        if _state["data"] and now - _state["at"] < STALE_S:
            return _state["data"], True, _state["error"]
        return None, True, _state["error"]


class NwfcObservationsView(View):
    def get(self, request):
        data, stale, err = observations()
        if data is None:
            # NWFC unreachable and no recent copy: serve the measured open-data fallback
            with _lock:
                fb = fallback_observations()
            if fb:
                resp = JsonResponse({**fb, "_stale": False, "_note": err})
                resp["Cache-Control"] = "public, max-age=300"
                return resp
            return JsonResponse({"error": err or "PMD NWFC unavailable", "source": "PMD NWFC"}, status=503)
        resp = JsonResponse({**data, "_stale": stale, **({"_note": err} if stale and err else {})})
        resp["Cache-Control"] = "public, max-age=300"
        return resp
