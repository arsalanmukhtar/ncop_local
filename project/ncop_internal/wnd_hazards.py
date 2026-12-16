"""
World Natural Disasters — live hazard events for NCOP's "Hazard Alerts".

Source: https://worldnaturaldisasters.com/api (free, no key, CORS, 120 req/min/IP).
The site aggregates USGS, EMSC, GDACS (EC/UN), NASA EONET, NASA FIRMS, NOAA/NWS,
WMO Alert Hub, MeteoAlarm and ReliefWeb. Attribution to those agencies is required,
and the site is NOT an official warning system — the layer text says so.

What this module does
- Keeps ONE regional copy of the latest events (default: last 3 days) refreshed at
  most every 5 minutes with 2 upstream calls:
    /api/v1/events/geojson?days=3          -> every event, with type icon + colour
    /api/v1/events?balanced=1&limit=400&days=3&lite=1 -> region / source / url
- Keeps only Asia, South-East Asia, the Middle East and the parts of Europe next to
  Asia (country list from the API's own /countries, refreshed daily) plus offshore
  events in the seas around them.
- Serves the hazard-type icons (the API's own SVGs, sanitised) and a per-event
  detail proxy (cached), so the browser never calls the upstream API directly.
- Serves the last good copy when the upstream is down; persists it to media/ so a
  server restart does not start empty.

Routes (urls.py):
  get-wnd-hazards/                 ?type=<slug|all>&days=1..3  -> GeoJSON
  get-wnd-hazards/types/                                       -> {types: {...}}
  get-wnd-hazards/event/<slug>/                                -> event detail
"""

import json
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import requests
from django.conf import settings
from django.http import JsonResponse
from django.views import View

logger = logging.getLogger(__name__)

API = "https://worldnaturaldisasters.com/api/v1"
HEADERS = {"User-Agent": "NCOP-hazard-client/1.0", "Accept": "application/json"}
TTL_S = 300                 # refresh the regional copy at most every 5 minutes
COUNTRIES_TTL_S = 86400     # country list once a day
DETAIL_TTL_S = 600          # per-event detail
FAIL_BACKOFF_S = 60         # after an upstream failure, wait before retrying
MAX_DAYS = 3                # "latest, with a margin of the last 3 days"

ATTRIBUTION = ("World Natural Disasters (worldnaturaldisasters.com) aggregating USGS, EMSC, GDACS (EC/UN), "
               "NASA EONET, NASA FIRMS, NOAA/NWS, WMO Alert Hub, MeteoAlarm and ReliefWeb (UN OCHA). "
               "Not an official warning system.")

# Region: the API's own "Asia" continent (incl. the Middle East) + these neighbours.
EXTRA_ISO2 = {"RU", "UA", "BY", "MD", "RO", "BG", "GR", "CY",   # Europe next to Asia
              "EG"}                                              # Middle East (listed under Africa)
# Offshore events (no country) are kept when they fall in the seas around the region.
SEA_BBOX = (25.0, -12.0, 150.0, 60.0)                            # lon_min, lat_min, lon_max, lat_max

SEVERITY_RANK = {"minor": 1, "moderate": 2, "severe": 3, "extreme": 4}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,199}$")
TYPE_RE = re.compile(r"^[a-z][a-z-]{1,30}$")

# Hazard types as published by the API (name, colour, icon). Used until the live feed
# supplies them, and for types with no event in the current window (e.g. avalanche).
FALLBACK_TYPES = json.loads((Path(__file__).with_name("wnd_hazard_types.json")).read_text(encoding="utf-8"))

_lock = threading.Lock()
_state = {"data": None, "at": 0.0, "fail_at": 0.0, "countries": None, "countries_at": 0.0,
          "types": dict(FALLBACK_TYPES)}
_detail = {}                # slug -> (time, payload)
_STORE = Path(settings.MEDIA_ROOT) / "wnd_hazards" / "latest.json"


# ---------------------------------------------------------------------------
# SVG sanitising — the icons arrive as markup and are inserted into the page
# ---------------------------------------------------------------------------
_SVG_NS = "{http://www.w3.org/2000/svg}"
_OK_TAGS = {"svg", "path", "circle", "line", "polyline", "polygon", "rect", "ellipse", "g"}
_OK_ATTRS = {"viewBox", "fill", "stroke", "stroke-width", "stroke-linecap", "stroke-linejoin", "d", "cx", "cy", "r",
             "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "width", "height", "points", "opacity", "transform"}
_SAFE_VALUE = re.compile(r"^[\w\s.,#%()+-]*$")


def clean_svg(markup):
    """Rebuild an SVG keeping only drawing elements and plain attributes; '' if unusable."""
    try:
        root = ET.fromstring(markup)
    except ET.ParseError:
        return ""

    def rebuild(el):
        tag = el.tag.replace(_SVG_NS, "")
        if tag not in _OK_TAGS:
            return None
        attrs = {k: v for k, v in el.attrib.items() if k in _OK_ATTRS and _SAFE_VALUE.match(v or "")}
        out = ET.Element(tag, attrs)
        for child in el:
            c = rebuild(child)
            if c is not None:
                out.append(c)
        return out

    clean = rebuild(root)
    if clean is None or clean.tag != "svg":
        return ""
    clean.set("xmlns", "http://www.w3.org/2000/svg")
    clean.set("viewBox", clean.get("viewBox", "0 0 24 24"))
    return ET.tostring(clean, encoding="unicode")


# ---------------------------------------------------------------------------
# Upstream
# ---------------------------------------------------------------------------
def _get(path, params=None, timeout=25):
    r = requests.get(f"{API}{path}", params=params, headers=HEADERS, timeout=timeout)
    r.raise_for_status()
    return r.json()


def _region_countries():
    """Names (lower-case) of countries in the region, from the API's /countries."""
    now = time.time()
    if _state["countries"] and now - _state["countries_at"] < COUNTRIES_TTL_S:
        return _state["countries"]
    try:
        rows = _get("/countries").get("data", [])
        names = {r["name"].strip().lower() for r in rows
                 if r.get("continent") == "Asia" or (r.get("iso2") or "").upper() in EXTRA_ISO2}
        known = {r["name"].strip().lower() for r in rows}
        _state.update(countries=(names, known), countries_at=now)
    except (requests.RequestException, ValueError, KeyError) as e:
        logger.warning("WND countries fetch failed: %s", e)
        if not _state["countries"]:
            return (set(), set())
    return _state["countries"]


def _in_region(props, lon, lat, names, known):
    country = (props.get("country") or "").strip().lower()
    if country and country in known:
        return country in names
    lon_min, lat_min, lon_max, lat_max = SEA_BBOX     # offshore or unknown name: use the sea box
    return lon_min <= lon <= lon_max and lat_min <= lat <= lat_max


def _refresh(days):
    names, known = _region_countries()
    geo = _get("/events/geojson", {"days": days})
    try:
        extra = {e["slug"]: e for e in _get("/events", {"balanced": 1, "limit": 400, "days": days, "lite": 1}).get("data", [])}
    except (requests.RequestException, ValueError) as e:      # enrichment is optional
        logger.info("WND enrichment skipped: %s", e)
        extra = {}

    types = dict(_state["types"])
    seen = set()                       # live icon/colour from the API wins; sanitise each type once
    features = []
    for f in geo.get("features", []):
        p = f.get("properties") or {}
        try:
            lon, lat = (float(v) for v in f["geometry"]["coordinates"][:2])
        except (KeyError, TypeError, ValueError):
            continue
        t = p.get("type") or "other"
        if not TYPE_RE.match(t):
            t = "other"
        svg = p.get("icon_svg")
        if svg and t not in seen:
            seen.add(t)
            clean = clean_svg(svg)
            if clean:
                types[t] = {"name": p.get("type_name") or t, "color": p.get("color") or types.get(t, {}).get("color") or "#facc15", "svg": clean}
        if not _in_region(p, lon, lat, names, known):
            continue
        e = extra.get(p.get("slug"), {})
        sev = p.get("severity") if p.get("severity") in SEVERITY_RANK else "moderate"
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [round(lon, 4), round(lat, 4)]},
            "properties": {
                "slug": p.get("slug"), "title": p.get("title"), "type": t, "type_name": p.get("type_name") or t,
                "color": p.get("color") or types.get(t, {}).get("color") or "#facc15",
                "severity": sev, "sev_rank": SEVERITY_RANK[sev], "status": p.get("status"),
                "country": p.get("country"), "region": e.get("region"), "source": e.get("source"),
                "url": e.get("url"), "magnitude": p.get("magnitude"), "time": p.get("time"),
            },
        })
    features.sort(key=lambda x: x["properties"]["sev_rank"])          # most severe drawn last (on top)
    data = {"type": "FeatureCollection", "features": features,
            "meta": {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                     "upstream_generated_at": geo.get("generated_at"), "days": days,
                     "count": len(features), "attribution": ATTRIBUTION}}
    _state["types"] = types
    return data


def latest(days=MAX_DAYS):
    """Regional events, refreshed at most every TTL_S; last good copy on failure."""
    now = time.time()
    with _lock:
        fresh = _state["data"] and _state["data"]["meta"]["days"] == days and now - _state["at"] < TTL_S
        if fresh:
            return _state["data"], False
        if now - _state["fail_at"] < FAIL_BACKOFF_S and _state["data"]:
            return _state["data"], True
        try:
            data = _refresh(days)
            _state.update(data=data, at=now)
            try:
                _STORE.parent.mkdir(parents=True, exist_ok=True)
                _STORE.write_text(json.dumps(data), encoding="utf-8")
            except OSError as e:
                logger.info("WND cache write skipped: %s", e)
            return data, False
        except (requests.RequestException, ValueError, KeyError) as e:
            logger.warning("WND refresh failed: %s", e)
            _state["fail_at"] = now
            if not _state["data"] and _STORE.exists():
                try:
                    _state["data"] = json.loads(_STORE.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    pass
            return _state["data"], True


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------
class WndHazardEventsView(View):
    """GeoJSON of regional hazard events. ?type=<slug|all> &days=1..3"""

    def get(self, request):
        try:
            days = max(1, min(MAX_DAYS, int(request.GET.get("days", MAX_DAYS))))
        except ValueError:
            days = MAX_DAYS
        data, stale = latest(days)
        if not data:
            return JsonResponse({"type": "FeatureCollection", "features": [],
                                 "meta": {"count": 0, "stale": True, "attribution": ATTRIBUTION}})
        hazard = request.GET.get("type", "all")
        feats = data["features"]
        if hazard != "all" and TYPE_RE.match(hazard or ""):
            feats = [f for f in feats if f["properties"]["type"] == hazard]
        meta = dict(data["meta"], count=len(feats), stale=stale)
        resp = JsonResponse({"type": "FeatureCollection", "features": feats, "meta": meta})
        resp["Cache-Control"] = "public, max-age=120"
        return resp


class WndHazardTypesView(View):
    """Hazard types with the API's own (sanitised) SVG icon and colour."""

    def get(self, request):
        if not _state["data"]:
            latest()                                  # first call also learns the live icons
        types = {k: {"name": v.get("name"), "color": v.get("color"), "svg": v.get("svg") or ""}
                 for k, v in _state["types"].items()}
        resp = JsonResponse({"types": types, "severity": list(SEVERITY_RANK), "attribution": ATTRIBUTION})
        resp["Cache-Control"] = "public, max-age=3600"
        return resp


class WndHazardEventDetailView(View):
    """One event with source, revisions, ShakeMap / Copernicus links (cached)."""

    def get(self, request, slug):
        if not SLUG_RE.match(slug or ""):
            return JsonResponse({"error": "bad slug"}, status=400)
        now = time.time()
        hit = _detail.get(slug)
        if hit and now - hit[0] < DETAIL_TTL_S:
            return JsonResponse(hit[1])
        try:
            payload = _get(f"/events/{slug}", timeout=15).get("data") or {}
        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else 502
            return JsonResponse({"error": "not found" if code == 404 else "upstream error"}, status=404 if code == 404 else 502)
        except (requests.RequestException, ValueError):
            if hit:
                return JsonResponse(hit[1])
            return JsonResponse({"error": "upstream unavailable"}, status=502)
        keep = ("slug", "title", "type", "type_name", "severity", "status", "country", "region", "lat", "lng",
                "magnitude", "event_time", "last_updated", "source", "source_class", "source_name",
                "severity_from_source", "url", "shakemap", "copernicus_ems", "revisions")
        out = {k: payload.get(k) for k in keep}
        if len(_detail) > 500:                        # keep memory bounded
            _detail.clear()
        _detail[slug] = (now, out)
        return JsonResponse(out)
