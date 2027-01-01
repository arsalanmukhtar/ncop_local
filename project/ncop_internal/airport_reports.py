# project/ncop_internal/airport_reports.py
# ---------------------------------------------------------------------------
# Pakistan's airports: what they report now (METAR) and what PMD's own aviation
# forecasters expect there over the next 9 to 30 hours (TAF).
#
# METAR - TWO ROUTES TO THE SAME REPORT
#   1. NOAA Aviation Weather Center (AWC), the source NCOP has always used.
#   2. Iowa Environmental Mesonet (IEM), only when AWC fails or returns nothing.
#      It relays the same airport reports, so this protects against an outage of
#      AWC; it is not extra coverage.
#   The IEM record is rewritten into AWC's field names so that nothing downstream
#   has to know which one answered, apart from the label naming the source.
#
# TAF - A PMD FORECAST THAT STILL REACHES US
#   TAFs are written by PMD's aerodrome forecasters and exchanged between weather
#   services, so they arrive even while weather.gov.pk refuses NCOP. Eight airports
#   issued one on 1 Jan 2027, and they name fog and its visibility directly.
#   On the Decision Board they are a NOTE on a fog entry and never a level: one
#   airport is not its district, and nobody has scored them here yet.
#
# METEOSTAT WAS TESTED AND REFUSED AS A STATION FEED (1 Jan 2027)
#   Its hourly files fill every gap with model output - MET Norway and DWD MOSMIX -
#   in the same column as the measurements; only the `*_source` column tells them
#   apart. Across its 54 Pakistani stations 79% of the temperatures were a model
#   forecast. Real readings were mostly 87 hours old, 5 hours at the very best, and
#   Ogimet delivers the same stations within about 3 hours. Showing it as "live
#   stations" would have presented a forecast as a measurement.
#
# TRAP: both services give visibility in statute miles and wind in knots.
# ---------------------------------------------------------------------------
import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from django.conf import settings
from django.http import JsonResponse
from django.views import View

log = logging.getLogger(__name__)

AWC = "https://aviationweather.gov/api/data"
# The documented host timed out on several attempts from NCOP's network; it redirects to
# the second name, which answered every time. So the one that works is tried first.
IEM_URLS = ("https://iem.weather.im/api/1/currents.json", "https://mesonet.agron.iastate.edu/api/1/currents.json")
IEM_NETWORK = "PK__ASOS"
PK_BBOX = "23.5,60.8,37.2,77.9"                    # lat_min,lon_min,lat_max,lon_max
UA = {"User-Agent": "NCOP-weather-client/1.0"}
TIMEOUT = 25
METAR_HOURS = 3
SRC_AWC = "METAR (NOAA Aviation Weather Center)"
SRC_IEM = "METAR (Iowa Environmental Mesonet, backup route)"
PKT = timezone(timedelta(hours=5))
MI_KM, KT_KMH = 1.609344, 1.852


def _pakistani(icao):
    return (icao or "").startswith("OP")           # ICAO prefix; the box also covers India and Kabul


# ====================================================================== METAR
def _f_to_c(f):
    return None if f is None else round((f - 32) * 5 / 9, 1)


def from_iem(r):
    """One IEM `currents` record in AWC's METAR field names."""
    when = datetime.fromisoformat(r["utc_valid"].replace("Z", "+00:00"))
    return {"icaoId": r["station"], "name": r.get("name"), "lat": r.get("lat"), "lon": r.get("lon"),
            "obsTime": int(when.timestamp()), "temp": _f_to_c(r.get("tmpf")), "dewp": _f_to_c(r.get("dwpf")),
            "wspd": r.get("sknt"), "wdir": r.get("drct"), "visib": r.get("vsby"),
            "altim": round(r["alti"] * 33.8639, 1) if r.get("alti") else None,
            "slp": r.get("mslp"), "wxString": r.get("wxcodes"), "rawOb": r.get("raw"),
            "clouds": [{"cover": r[f"skyc{k}"]} for k in (1, 2, 3, 4) if r.get(f"skyc{k}")],
            "obs_source": SRC_IEM}


def _iem():
    last = None
    for url in IEM_URLS:
        try:
            r = requests.get(url, params={"network": IEM_NETWORK}, headers=UA, timeout=TIMEOUT)
            r.raise_for_status()
            rows = r.json().get("data") or []
            break
        except (requests.RequestException, ValueError) as e:
            last = e
    else:
        raise last
    now, out = time.time(), []
    for x in rows:
        if not _pakistani(x.get("station")) or not x.get("utc_valid"):
            continue
        m = from_iem(x)
        # IEM lists an airport's LAST report however old it is, AWC only the window asked for.
        if 0 <= now - m["obsTime"] + 600 <= METAR_HOURS * 3600 + 600:
            out.append(m)
    return out


def metars():
    """(reports of the last 3 hours, source label). AWC first, IEM only if AWC gives nothing."""
    try:
        r = requests.get(f"{AWC}/metar", params={"bbox": PK_BBOX, "format": "json", "hours": METAR_HOURS},
                         headers=UA, timeout=TIMEOUT)
        r.raise_for_status()
        out = [m for m in r.json() if _pakistani(m.get("icaoId"))]
        if out:
            return out, SRC_AWC
        why = ValueError("AWC listed no Pakistani airport")
    except (requests.RequestException, ValueError) as e:
        why = e
    try:
        out = _iem()
    except Exception as e:                         # noqa: BLE001 - report the PRIMARY's failure, not the backup's
        log.warning("METAR backup (IEM) failed as well: %s", e)
        raise why
    if not out:
        raise why
    log.info("METAR from IEM because AWC failed: %s", why)
    return out, SRC_IEM


# ====================================================================== TAF
TAF_EVERY_S = 1800                                 # issued every 6 hours, amended in between
TAF_FAIL_S = 600
TAF_COLD_TIMEOUT = 10
_TAF_PATH = Path(settings.MEDIA_ROOT) / "pmd_live" / "taf.json"
_T = {"rows": None, "at": 0.0, "fail_at": 0.0, "busy": False, "error": None}
_lock = threading.Lock()

WX = (("TS", "thunderstorm"), ("SN", "snow"), ("RA", "rain"), ("DZ", "drizzle"), ("FG", "fog"), ("DS", "dust storm"),
      ("SS", "sand storm"), ("DU", "dust"), ("SA", "sand"), ("BR", "mist"), ("HZ", "haze"), ("FU", "smoke"))
DRY_HAZE = ("FU", "HZ", "DU", "SA", "DS", "SS", "VA")
THIN_FOG = ("MIFG", "BCFG", "PRFG")                # shallow, patches, partial


def _vis_km(v):
    try:
        km = float(str(v).rstrip("+")) * MI_KM
    except (TypeError, ValueError):
        return None
    return round(km, 2 if km < 0.45 else 1)


def _words(wx):
    got = [text for code, text in WX if code in (wx or "").upper()]
    return ", ".join(got) or None


def is_fog(vis, wx):
    """Fog is visibility under 1 km from water droplets (WMO-No. 49). Smoke that cuts visibility
    as far is the air-pollution hazard's business, the same split hazard_fog makes."""
    wx = (wx or "").upper()
    thin = any(k in wx for k in THIN_FOG)
    if "FG" in wx and not thin:
        return True
    return vis is not None and vis < 1 and (thin or "BR" in wx or not any(k in wx for k in DRY_HAZE))


def _chance(g):
    p, brief = g.get("probability"), "TEMPO" in (g.get("fcstChange") or "")
    if p:
        return f"{p}% chance" + (", for short spells" if brief else "")
    return "for short spells" if brief else "expected"


def groups(taf):
    """The forecast periods of one TAF, in plain units. UTC datetimes."""
    out = []
    for g in taf.get("fcsts") or []:
        if not g.get("timeFrom") or not g.get("timeTo"):
            continue
        vis, wx = _vis_km(g.get("visib")), g.get("wxString")
        out.append({"from": datetime.fromtimestamp(g["timeFrom"], timezone.utc),
                    "to": datetime.fromtimestamp(g["timeTo"], timezone.utc),
                    "vis": vis, "wx": wx, "words": _words(wx), "chance": _chance(g), "fog": is_fog(vis, wx),
                    "gust_kmh": round(g["wgst"] * KT_KMH) if isinstance(g.get("wgst"), (int, float)) else None})
    return out


def _load():
    if _T["rows"] is None:
        try:
            d = json.loads(_TAF_PATH.read_text(encoding="utf-8"))
            _T.update(rows=d["rows"], at=d["at"])
        except (OSError, ValueError, KeyError):
            pass


def _refresh(timeout=TIMEOUT):
    try:
        r = requests.get(f"{AWC}/taf", params={"bbox": PK_BBOX, "format": "json"}, headers=UA, timeout=timeout)
        r.raise_for_status()
        rows = [t for t in r.json() if _pakistani(t.get("icaoId")) and t.get("lat") is not None]
        if not rows:
            raise ValueError("no Pakistani airport forecast was listed")
        _T.update(rows=rows, at=time.time(), error=None)
        from .pmd_live import _atomic_json
        _atomic_json(_TAF_PATH, {"at": _T["at"], "rows": rows})
    except Exception as e:                         # noqa: BLE001 - one optional source
        log.warning("airport forecasts (TAF) failed: %s", e)
        _T.update(fail_at=time.time(), error=f"{type(e).__name__}: {str(e)[:120]}")
    finally:
        _T["busy"] = False


def tafs(wait=False):
    """TAFs still in force. Refreshes behind the request; `wait` blocks only when nothing is held."""
    _load()
    now = time.time()
    with _lock:
        due = now - _T["at"] >= TAF_EVERY_S and now - _T["fail_at"] >= TAF_FAIL_S and not _T["busy"]
        if due:
            _T["busy"] = True
    if due:
        if wait and _T["rows"] is None:
            _refresh(TAF_COLD_TIMEOUT)
        else:
            threading.Thread(target=_refresh, daemon=True, name="airport-taf").start()
    # An expired forecast is dropped even if the feed has been down for a day: it is about the past.
    return [t for t in (_T["rows"] or []) if (t.get("validTimeTo") or 0) > now]


def _pkt(t, day=True):
    return t.astimezone(PKT).strftime("%d %b %H:%M" if day else "%H:%M")


def _vis_txt(km):
    return None if km is None else f"{int(round(km * 1000))} m" if km < 1 else f"{km:g} km"


def _airport(t):
    name = (t.get("name") or t["icaoId"]).split(",")[0].replace(" Arpt", "").replace(" Intl", "").strip()
    return name.replace("Sailkot", "Sialkot")      # misspelt in the AWC station list


def features(now=None):
    now = now or datetime.now(timezone.utc)
    out = []
    for t in tafs(wait=True):
        gs = [g for g in groups(t) if g["to"] > now]
        if not gs:
            continue
        seen = [g for g in gs if g["vis"] is not None]
        low = min(seen, key=lambda g: g["vis"], default=None)
        fog = min((g for g in gs if g["fog"]), key=lambda g: g["vis"] if g["vis"] is not None else 0, default=None)
        storm = next((g for g in gs if "TS" in (g["wx"] or "").upper()), None)
        span = lambda g: f"{_pkt(g['from'])} to {_pkt(g['to'])} PKT ({g['chance']})"
        temps = [x for g in t.get("fcsts") or [] for x in g.get("temp") or []]
        ext = lambda k: next((x.get("surfaceTemp") for x in temps if x.get("maxOrMin") == k), None)
        deg = lambda k: None if ext(k) is None else f"{ext(k)} °C"
        gust = max((g["gust_kmh"] for g in gs if g["gust_kmh"]), default=None)
        issued = t.get("issueTime") or t.get("bulletinTime") or ""
        p = {"name": f"{_airport(t)} ({t['icaoId']})",
             "colour_visibility_km": low["vis"] if low else None,          # drives the colour; hidden in the popup
             "lowest_visibility": _vis_txt(low["vis"]) if low else None,
             "lowest_visibility_when": span(low) if low else None,
             "cause": low["words"] if low else None,
             "fog": f"Yes: {span(fog)}" if fog else "Not forecast",
             "thunderstorm": span(storm) if storm else "Not forecast",
             "strongest_gust": f"{gust} km/h" if gust else None,
             "max_temperature": deg("MAX"), "min_temperature": deg("MIN"),
             "issued": f"{_pkt(datetime.fromisoformat(issued.replace('Z', '+00:00')))} PKT" if issued else None,
             "valid_until": f"{_pkt(datetime.fromtimestamp(t['validTimeTo'], timezone.utc))} PKT",
             "raw_forecast": (t.get("rawTAF") or "").replace("<", "").replace(">", ""),
             "source": "PMD aerodrome forecast (TAF), via NOAA Aviation Weather Center"}
        out.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [t["lon"], t["lat"]]},
                    "properties": {k: v for k, v in p.items() if v is not None}})
    return out


class AirportForecastView(View):
    """GET /api/pmd/airport-forecast/ - PMD's airport forecasts (TAF), GeoJSON.

    An empty collection is a normal answer (200): the map would treat an error as a broken layer.
    """

    def get(self, request):
        feats = features()
        r = JsonResponse({"type": "FeatureCollection", "count": len(feats), "features": feats,
                          "as_of": datetime.fromtimestamp(_T["at"], timezone.utc).isoformat(timespec="seconds") if _T["at"] else None,
                          "error": _T["error"]})
        r["Cache-Control"] = "public, max-age=300" if feats else "no-store"
        return r


# ====================================================================== Decision Board
DAWN_PKT = (3, 9)                                  # the hours radiation fog forms and is thickest


def status_row():
    rows = tafs()
    fog = sorted(_airport(t) for t in rows if any(g["fog"] and g["to"].timestamp() > time.time() for g in groups(t)))
    state = ("ok" if rows and not _T["error"] else "stale" if rows else
             "unavailable" if _T["error"] else "preparing")
    return {"id": "airport_taf", "label": "PMD airport forecasts (TAF): fog and visibility", "state": state,
            "as_of": datetime.fromtimestamp(_T["at"], timezone.utc).isoformat(timespec="seconds") if _T["at"] else None,
            "detail": (f"{len(rows)} airports; fog forecast at {', '.join(fog) if fog else 'none of them'}. "
                       "A note on fog entries only: it sets no level") if rows else _T["error"]}


def fog_note(taf, day):
    """What one airport's forecast says about fog on PKT date `day`, or None if it cannot say."""
    d0 = datetime(day.year, day.month, day.day, tzinfo=PKT)
    on = [g for g in groups(taf) if g["to"] > d0 and g["from"] < d0 + timedelta(days=1)]
    where = f"PMD's forecast for {_airport(taf)} airport"
    fog = min((g for g in on if g["fog"]), key=lambda g: g["vis"] if g["vis"] is not None else 0, default=None)
    if fog:
        a, b = max(fog["from"], d0), min(fog["to"], d0 + timedelta(days=1))
        down = f" down to {_vis_txt(fog['vis'])}" if fog["vis"] is not None else ""
        return f"{where} also has fog{down}, {_pkt(a, False)} to {_pkt(b, False)} PKT ({fog['chance']})"
    # Silence means something only if the forecast covers the whole dawn. One that starts at 11:00
    # has not said there was no fog this morning.
    start, end = (datetime.fromtimestamp(taf[k], timezone.utc) for k in ("validTimeFrom", "validTimeTo"))
    if start > d0 + timedelta(hours=DAWN_PKT[0]) or end < d0 + timedelta(hours=DAWN_PKT[1]):
        return None
    vis = [g["vis"] for g in on if g["vis"] is not None]
    return f"{where} has no fog that day" + (f" (lowest visibility {_vis_txt(min(vis))})" if vis else "")


def annotate_fog(entries, today, district_of, note):
    """Write PMD's airport view onto the fog entries of each airport's district. Returns how many.

    Notes only: never adds or removes an entry, never touches a level or a confidence.
    """
    at = {}
    for t in tafs():
        i = district_of(t["lon"], t["lat"])
        if i is not None:
            at.setdefault(i, []).append(t)
    done = 0
    for i, e in entries:
        if e.get("h") != "fog" or i not in at or e.get("day") is None:
            continue
        said = [s for s in (fog_note(t, today + timedelta(days=e["day"])) for t in at[i]) if s]
        if said:
            note(e, "; ".join(said))
            done += 1
    return done
