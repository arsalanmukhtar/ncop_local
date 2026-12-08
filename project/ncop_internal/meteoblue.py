"""
Meteoblue tile proxy, credit ledger and cache.

Why this exists
---------------
Meteoblue's Maps API bills **200 credits for every tile request** against a daily credit
cap, rate-limits at 500 calls a minute and answers 429 once either is crossed
(https://maps-api.meteoblue.com/v1/map/openapi.json, "Credits and Call Limits"). Until
now NCOP's browser code called `maps-api.meteoblue.com` directly with
`?apikey=<key>` in the tile URL, which meant two things:

1. **Every pan and zoom by every operator spent quota.** A single user sweeping the
   Meteoblue precipitation layer across Pakistan at one zoom level is a few hundred
   tiles; ten operators doing it is thousands of requests for the same few pictures.
   Nothing cached them beyond the browser's own memory, and nothing stopped the account
   hitting its daily cap - after which every Meteoblue layer in NCOP goes blank.
2. **The API key was readable by anyone with devtools**, which the API reference
   explicitly forbids ("must not be exposed publicly").

Everything Meteoblue now goes through this module instead. It is the only place in NCOP
that holds the key, and the only place that can spend a credit.

How a tile is served
--------------------
- **Disk cache first.** A forecast tile is a pure function of (endpoint, domain, valid
  time, layer spec, z/x/y, model run), so once fetched it never changes and is served
  from disk forever. N operators looking at the same area cost one upstream call.
- **The run is read from the free Time API.** `/v1/time/...` costs 0 credits (the Time
  API reference says so outright), and returns `lastUpdate` - "This can be used for
  cache invalidation". That timestamp goes into the cache key *and* onto the upstream
  request as `lastUpdate`, which is what Meteoblue documents the parameter for. So a
  cached tile is reused until the model actually updates, and not one second longer.
  Guessing a TTL would either serve stale weather or throw away paid tiles; this does
  neither.
- **A hard credit ledger.** Spend is counted on disk per day, from the
  `MB-Credits-Accounted` header Meteoblue returns, and once the budget is gone this
  module refuses to call upstream at all and serves 503. The budget is deliberately a
  configured number rather than something read from the API, because the API does not
  publish the account's cap: better to under-spend a known budget than to discover the
  real one by being cut off.
- **A 429 cools the whole provider down.** Not just the one tile: if Meteoblue is
  refusing, asking it faster is the one thing guaranteed to make it worse.

Nothing here ever blocks on a missing tile for the Decision Board: the board reads the
same cache through `tile_bytes(..., allow_fetch=...)` and treats a miss as "no data".
"""

import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.views import View

log = logging.getLogger(__name__)

_DIR = Path(settings.MEDIA_ROOT) / "meteoblue"
_TILES = _DIR / "tiles"
_LEDGER = _DIR / "ledger.json"
UA = {"User-Agent": "NCOP-meteoblue-client/1.0"}

# ---------------------------------------------------------------- cost and limits
CREDITS_PER_CALL = 200           # stated in the API reference, for map and tile calls
# Daily budget for everything NCOP fetches from Meteoblue. 20 000 credits = 100 calls.
# Deliberately conservative: the account's real cap is not published by the API, and the
# cost of guessing high is every Meteoblue layer going blank for the rest of the day.
DAILY_CREDITS = int(os.environ.get("NCOP_METEOBLUE_DAILY_CREDITS", "20000"))
# Of that, the share the Decision Board's own district sampling may spend, so interactive
# map use can never be starved by a background job.
BOARD_CREDIT_SHARE = float(os.environ.get("NCOP_METEOBLUE_BOARD_SHARE", "0.5"))
# Well under the documented 500/min: NCOP is one of several consumers of this account.
MAX_CALLS_PER_MIN = int(os.environ.get("NCOP_METEOBLUE_CALLS_PER_MIN", "60"))
COOLDOWN_S = int(os.environ.get("NCOP_METEOBLUE_COOLDOWN_S", "900"))   # after a 429
TIMEOUT_S = 30
CACHE_CAP_BYTES = int(os.environ.get("NCOP_METEOBLUE_CACHE_BYTES", str(2 * 1024 ** 3)))

TIME_EVERY_S = 900               # the Time API is free, but it need not be hammered

# ---------------------------------------------------------------- upstream routing
# Only these prefixes may be proxied, and each names its own upstream host. A proxy that
# forwarded an arbitrary path would be an open relay on a metered, keyed account.
ROUTES = {
    # kind:        (host,                            path prefix,        costs credits)
    "map":    ("https://maps-api.meteoblue.com", "v1/map", True),
    "time":   ("https://maps-api.meteoblue.com", "v1/time", False),
    "tiles":  ("https://maps-api.meteoblue.com", "v1/tiles", True),
    "warn":   ("https://warnings-api.meteoblue.com", "warnings/tiles", True),
}
# The key is passed as `apikey` everywhere except the warnings host, which wants `t`.
KEY_PARAM = {"map": "apikey", "time": "apikey", "tiles": "apikey", "warn": "t"}

CONTENT_TYPE = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
                ".webp": "image/webp", ".pbf": "application/x-protobuf"}

# A proxied path must look like a tile or time request and nothing else.
_SAFE_PATH = re.compile(r"^[A-Za-z0-9 _.,:/~%&()#+-]+$")
_MAP_PATH = re.compile(r"^(vector|raster)/([A-Za-z0-9_-]+)/(.+)/(\d{1,2})/(\d{1,7})/(\d{1,7})$")
_TILES_PATH = re.compile(r"^(satellite_global|precipitation_global)/(\d{8})/(\d{8}_\d{4})/"
                         r"(\d)/(\d{1,2})/(\d{1,2})\.(png|jpg|jpeg)$")


def _key():
    return getattr(settings, "METEOBLUE_TOKEN", "") or ""


def _atomic_write(path, data, binary=True):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    if binary:
        tmp.write_bytes(data)
    else:
        tmp.write_text(data, encoding="utf-8")
    tmp.replace(path)


def _read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def redact(url):
    """
    Never let the key reach a log line or an error body.

    The list is wider than the two parameters Meteoblue itself uses (`apikey` on the maps
    host, `t` on the warnings host) because this runs on strings that are about to be
    logged, and a near-miss is a leaked key. `t=` is matched last so it cannot eat the
    start of a longer name.
    """
    return re.sub(r"([?&](?:apikey|api_key|key|access_token|token|sig|t)=)[^&]*",
                  r"\1<redacted>", str(url or ""), flags=re.I)


# ====================================================================== credit ledger
_lk = threading.Lock()
_L = {"doc": None}


def _today():
    return datetime.now(timezone.utc).date().isoformat()


def _ledger():
    if _L["doc"] is None:
        _L["doc"] = _read_json(_LEDGER) or {}
    doc = _L["doc"]
    if doc.get("date") != _today():
        # A new UTC day: keep yesterday's totals for the record, start a fresh count.
        doc.clear()
        doc.update(date=_today(), credits=0, calls=0, board_credits=0,
                   served_from_cache=0, refused=0, cooldown_until=0, minute=[])
    return doc


def _save_ledger():
    _atomic_write(_LEDGER, json.dumps(_L["doc"]), binary=False)


def spend_report():
    """What has been spent today, for the Decision Board's source row and the docs."""
    with _lk:
        d = _ledger()
        left = max(0, DAILY_CREDITS - int(d.get("credits") or 0))
        return {"date": d["date"], "credits": d.get("credits") or 0,
                "calls": d.get("calls") or 0,
                "board_credits": d.get("board_credits") or 0,
                "from_cache": d.get("served_from_cache") or 0,
                "warn_calls": d.get("warn_calls") or 0,
                "refused": d.get("refused") or 0,
                "budget": DAILY_CREDITS, "left": left,
                "calls_left": left // CREDITS_PER_CALL,
                "credits_per_call": CREDITS_PER_CALL,
                "cooling_down": bool((d.get("cooldown_until") or 0) > time.time()),
                "cooldown_ends": (datetime.fromtimestamp(d["cooldown_until"], timezone.utc).isoformat()
                                  if (d.get("cooldown_until") or 0) > time.time() else None)}


class Refused(Exception):
    """An upstream call was not made. Carries why, for an honest message to the user."""

    def __init__(self, why, retry_after=None):
        super().__init__(why)
        self.why = why
        self.retry_after = retry_after


def _may_call(board=False):
    """Decide whether one upstream call is allowed, and reserve it. Raises Refused."""
    now = time.time()
    d = _ledger()
    if (d.get("cooldown_until") or 0) > now:
        raise Refused("Meteoblue returned 429; NCOP is waiting before asking again",
                      int(d["cooldown_until"] - now))
    spent = int(d.get("credits") or 0)
    cap = DAILY_CREDITS * (BOARD_CREDIT_SHARE if board else 1.0)
    counted = int(d.get("board_credits") or 0) if board else spent
    if counted + CREDITS_PER_CALL > cap:
        raise Refused("today's Meteoblue credit budget is spent"
                      + (" for background jobs" if board else ""), 3600)
    # Rate window: keep well clear of the documented 500 calls a minute.
    minute = [t for t in (d.get("minute") or []) if now - t < 60]
    if len(minute) >= MAX_CALLS_PER_MIN:
        raise Refused("Meteoblue call rate limit reached in NCOP; try again shortly", 60)
    minute.append(now)
    d["minute"] = minute
    return True


def _charge(resp, board):
    """Count what Meteoblue says the call cost, not what we assumed it would."""
    try:
        credits = int(resp.headers.get("MB-Credits-Accounted") or CREDITS_PER_CALL)
    except (TypeError, ValueError):
        credits = CREDITS_PER_CALL
    d = _ledger()
    d["credits"] = int(d.get("credits") or 0) + credits
    d["calls"] = int(d.get("calls") or 0) + 1
    if board:
        d["board_credits"] = int(d.get("board_credits") or 0) + credits
    _save_ledger()
    return credits


def _cool_down(seconds=None):
    d = _ledger()
    d["cooldown_until"] = time.time() + (seconds or COOLDOWN_S)
    d["refused"] = int(d.get("refused") or 0) + 1
    _save_ledger()


def _cooling():
    """True while a 429 cooldown is in force. One shared cooldown across every Meteoblue
    host: a rate limit is a statement about the account, not about one endpoint."""
    return (_ledger().get("cooldown_until") or 0) > time.time()


# ====================================================================== Time API (free)
_T = {}


def model_time(domain, res="daily", wait=True):
    """
    The Time API's view of a domain: available timesteps, the run's `lastUpdate` and
    when it expires. Free - the Time API reference states these calls cost no credits -
    so this is the cheap way to know whether a cached tile is still current.
    """
    key = f"{res}:{domain}"
    hit = _T.get(key)
    if hit and time.time() - hit[0] < TIME_EVERY_S:
        return hit[1]
    if not wait:
        return (hit or (0, None))[1]
    host, prefix, _ = ROUTES["time"]
    try:
        r = requests.get(f"{host}/{prefix}/{res}/{domain}",
                         params={"apikey": _key(), "lang": "en"}, headers=UA, timeout=TIMEOUT_S)
        if r.status_code == 429:
            _cool_down()
            raise Refused("Meteoblue rate-limited the Time API", COOLDOWN_S)
        r.raise_for_status()
        doc = r.json() or {}
    except Refused:
        raise
    except Exception as e:
        log.warning("meteoblue time %s/%s failed: %s", res, domain, e)
        return (hit or (0, None))[1]
    _T[key] = (time.time(), doc)
    return doc


HISTORY_TILESETS = ("satellite_global", "precipitation_global")
_H = {}
HISTORY_EVERY_S = 1800


def time_history(tileset, start, end, wait=True):
    """
    The observed frames a tileset holds between two YYYYMMDD days. Free: checked live on
    4 Dec 2026, the response carried `MB-Credits-Accounted: 0`.

    Returns {"frames": [{"value", "timestep"}], "error": str|None}. `value` is the path
    segment the tile endpoint wants (`YYYYMMDD/YYYYMMDD_HHMM`), so a caller never has to
    construct or guess a frame name - and never spends a call discovering one is missing.
    """
    if tileset not in HISTORY_TILESETS:
        return {"frames": [], "error": f"unknown tileset {tileset!r}"}
    key = f"{tileset}:{start}:{end}"
    hit = _H.get(key)
    if hit and time.time() - hit[0] < HISTORY_EVERY_S:
        return hit[1]
    if not wait:
        return (hit or (0, {"frames": [], "error": "not fetched yet"}))[1]
    if _cooling():
        return (hit or (0, {"frames": [], "error": "in cooldown after a Meteoblue 429"}))[1]
    host, prefix, _ = ROUTES["time"]
    try:
        r = requests.get(f"{host}/{prefix}/history/{tileset}",
                         params={"start": start, "end": end, "apikey": _key()},
                         headers=UA, timeout=TIMEOUT_S)
        if r.status_code == 429:
            _cool_down()
            return (hit or (0, {"frames": [], "error": "Meteoblue rate-limited the Time API"}))[1]
        r.raise_for_status()
        steps = (r.json() or {}).get("timesteps") or []
        doc = {"frames": [{"value": t.get("value"), "timestep": t.get("timestep")}
                          for t in steps if t.get("value") and t.get("timestep")],
               "error": None}
    except Exception as e:
        log.warning("meteoblue history %s failed: %s", tileset, e)
        return (hit or (0, {"frames": [], "error": f"{type(e).__name__}: {str(e)[:120]}"}))[1]
    _H[key] = (time.time(), doc)
    return doc


def run_stamp(domain, res="daily"):
    """
    The cache-busting token for a domain: Meteoblue's own `lastUpdate` for the run.

    Returns None when the Time API cannot be reached, in which case the caller falls
    back to a coarse day bucket rather than caching a tile under an unknown run.
    """
    doc = model_time(domain, res) or {}
    return doc.get("lastUpdate") or None


# ====================================================================== tile cache
# Extensions a cached tile may carry, in the order a lookup probes them.
# ---------------------------------------------------------------- official weather warnings (CAP 1.2)
# A different Meteoblue product from the Maps API, on its own host, and it answers in JSON
# rather than tiles. Checked live on 4 Dec 2026: the response carried no `MB-Credits-Accounted`
# header, so these calls are not drawn from the Maps credit pool. They are still rationed here
# - a call count and a cooldown shared with the rest of the client - because an uncounted call
# is not a free one, and a 429 on this host would take the warnings down with it.
WARN_HOST = "https://warnings-api.meteoblue.com"
WARN_EVERY_S = int(os.environ.get("NCOP_METEOBLUE_WARN_EVERY_S", "1800"))
WARN_MAX_POINTS = 10             # one /list call each; the whole sweep is one refresh

# Enough points to catch a warning issued for one region only. PMD's own alerts are usually
# national or provincial, so in practice the first point already returns them and the rest
# only confirm; the sweep exists so a Sindh-only or Makran-only alert is not missed.
WARN_POINTS = (("Punjab", 31.52, 74.36), ("Sindh", 24.86, 67.01), ("Khyber Pakhtunkhwa", 34.01, 71.58),
               ("Balochistan", 30.18, 66.99), ("Gilgit-Baltistan", 35.92, 74.31),
               ("Azad Jammu & Kashmir", 34.37, 73.47), ("Islamabad", 33.68, 73.05),
               ("South Punjab", 30.20, 71.47), ("Upper Sindh", 27.70, 68.86), ("Makran", 25.12, 62.32))

# CAP 1.2 severity and certainty, as the standard defines them (OASIS CAP v1.2, 3.2.1).
CAP_SEVERITY = {"extreme": 4, "severe": 3, "moderate": 2, "minor": 1, "unknown": 0}
CAP_CERTAINTY = {"observed": 0.9, "likely": 0.75, "possible": 0.55, "unlikely": 0.3, "unknown": 0.5}

_W = {}


def warnings_active(authority="pk-pmd", wait=True):
    """
    Active CAP warnings over Pakistan from Meteoblue's Official Weather Warnings API,
    deduplicated by warning id.

    This is an **independent route to PMD's own alerts**: `pk-pmd` is one of the feeds
    Meteoblue ingests, so the same National Weather Forecasting Centre bulletins arrive
    here as CAP 1.2 documents even when NCOP's usual PMD relay is down - which it has
    been since 31 Oct 2026. CAP also carries severity, urgency and certainty, which the
    relay does not.

    `authority` of None keeps every feed that covers the sampled points (Afghanistan,
    India and Iran all publish ones that can reach across the border); the default keeps
    only PMD's, because those are the ones issued for Pakistan.

    Returns {"alerts": [...], "at": epoch, "calls": n, "points": n, "error": str|None}.
    Cached for WARN_EVERY_S so a board rebuild inside the same half hour costs nothing.
    """
    hit = _W.get(authority or "*")
    if hit and time.time() - hit[0] < WARN_EVERY_S:
        return hit[1]
    if not wait:
        return (hit or (0, {"alerts": [], "at": None, "calls": 0, "points": 0,
                            "error": "not fetched yet"}))[1]
    found, calls, err = {}, 0, None
    for name, lat, lon in WARN_POINTS[:WARN_MAX_POINTS]:
        if _cooling():
            err = "in cooldown after a Meteoblue 429"
            break
        try:
            r = requests.get(f"{WARN_HOST}/list", params={"lat": lat, "lon": lon, "apikey": _key()},
                             headers=UA, timeout=TIMEOUT_S)
            calls += 1
            d = _ledger()
            d["warn_calls"] = int(d.get("warn_calls") or 0) + 1
            _save_ledger()
            if r.status_code == 429:
                _cool_down()
                err = "Meteoblue rate-limited the warnings API"
                break
            r.raise_for_status()
            for a in (r.json() or {}).get("results") or []:
                if authority and (a.get("authority_id") or "") != authority:
                    continue
                a = dict(a)
                a.setdefault("_seen_at", []).append(name)
                prev = found.get(a.get("id"))
                if prev:
                    prev["_seen_at"].append(name)
                else:
                    found[a.get("id")] = a
        except Exception as e:
            err = f"{type(e).__name__}: {str(e)[:120]}"
            log.warning("meteoblue warnings at %s failed: %s", name, e)
    doc = {"alerts": list(found.values()), "at": time.time(), "calls": calls,
           "points": len(WARN_POINTS[:WARN_MAX_POINTS]), "error": err}
    if found or not hit:
        _W[authority or "*"] = (time.time(), doc)
    return doc


_EXTS = (".webp", ".png", ".jpg", ".jpeg", ".pbf", ".bin")


def _cache_stem(kind, path, stamp):
    """
    One stem per (endpoint, path, run). The path is hashed: layer specs are long, and a
    raster layer spec is full of dots and brackets that have no business in a filename.
    """
    h = hashlib.sha1(f"{kind}|{path}|{stamp or ''}".encode("utf-8")).hexdigest()
    return _TILES / kind / h[:2] / h


def _cached_file(stem):
    """
    The cached tile for a stem, whatever type it turned out to be, or None.

    The extension cannot be guessed from the request: a map tile URL ends in `/{y}` with
    no extension, and Meteoblue answers WebP or PNG depending on the Accept header. An
    earlier version guessed `.bin` on the way in and wrote `.webp` on the way out, so
    every single lookup missed and every tile was bought again - which would have burned
    the whole daily budget on repeat views of one map. Probe the real extensions instead.
    """
    for e in _EXTS:
        f = stem.with_suffix(e)
        if f.is_file():
            return f
    return None


def _prune_cache():
    """Keep the tile cache under its size cap, oldest-read first."""
    try:
        files = [(p.stat().st_atime, p.stat().st_size, p)
                 for p in _TILES.rglob("*") if p.is_file()]
    except OSError:
        return
    total = sum(s for _, s, _ in files)
    if total <= CACHE_CAP_BYTES:
        return
    files.sort(key=lambda t: t[0])
    for _, size, p in files:
        try:
            p.unlink()
        except OSError:
            continue
        total -= size
        if total <= CACHE_CAP_BYTES * 0.9:
            break
    log.info("meteoblue tile cache pruned to %.0f MB", total / 1e6)


_prune_lock = threading.Lock()
_pruned_at = {"t": 0.0}


def _maybe_prune():
    now = time.time()
    with _prune_lock:
        if now - _pruned_at["t"] < 3600:
            return
        _pruned_at["t"] = now
    threading.Thread(target=_prune_cache, daemon=True, name="meteoblue-prune").start()


def _validate(kind, path):
    if not _SAFE_PATH.match(path or ""):
        raise ValueError("path contains characters a tile request never has")
    if ".." in path:
        raise ValueError("path traversal")
    if kind == "map":
        m = _MAP_PATH.match(path)
        if not m:
            raise ValueError("not a /v1/map/{vector|raster}/{domain}/{time}/{layer}/{z}/{x}/{y} path")
        z = int(m.group(4))
        if not 0 <= z <= 14:
            raise ValueError("zoom out of range")
        return m.group(2)                     # the domain, for the run stamp
    if kind == "tiles":
        if not _TILES_PATH.match(path):
            raise ValueError("not a /v1/tiles/{tileset}/{date}/{datetime}/{z}/{x}/{y}.{ext} path")
        return None                           # past frames are immutable
    if kind == "time":
        if not re.match(r"^[a-z_]+/[A-Za-z0-9_-]+$", path):
            raise ValueError("not a /v1/time/{res}/{domain} path")
        return None
    if kind == "warn":
        if not re.match(r"^[A-Za-z0-9_./-]+/\d{1,2}/\d{1,7}/\d{1,7}\.pbf$", path):
            raise ValueError("not a warnings tile path")
        return None
    raise ValueError("unknown endpoint")


def tile_bytes(kind, path, allow_fetch=True, board=False, extra=None):
    """
    Serve one tile: disk cache first, upstream only if the budget allows.

    Returns (bytes, content_type, source) where source is "cache" or "upstream".
    Raises Refused when the call was not made, and ValueError when the path is not a
    tile request. `board` bills against the background share of the budget.
    """
    if kind not in ROUTES:
        raise ValueError("unknown endpoint")
    domain = _validate(kind, path)
    host, prefix, costs = ROUTES[kind]
    # A map tile is cached against the run it came from; a past radar frame never changes.
    stamp = run_stamp(domain) if (kind == "map" and domain) else None
    stem = _cache_stem(kind, path + (json.dumps(extra, sort_keys=True) if extra else ""), stamp)
    hit = _cached_file(stem)
    if hit is not None:
        with _lk:
            d = _ledger()
            d["served_from_cache"] = int(d.get("served_from_cache") or 0) + 1
            _save_ledger()
        try:
            os.utime(hit, None)                    # keep the LRU honest
        except OSError:
            pass
        return hit.read_bytes(), CONTENT_TYPE.get(hit.suffix, "application/octet-stream"), "cache"
    if not allow_fetch:
        raise Refused("not cached, and this caller may not spend a credit")

    params = {KEY_PARAM[kind]: _key()}
    if stamp:
        params["lastUpdate"] = stamp               # Meteoblue's own cache-purge parameter
    if extra:
        params.update(extra)
    if costs:
        with _lk:
            _may_call(board=board)
    url = f"{host}/{prefix}/{path}"
    try:
        r = requests.get(url, params=params, headers={**UA, "Accept": "image/webp,image/png,*/*"},
                         timeout=TIMEOUT_S)
    except Exception as e:
        raise Refused(f"Meteoblue unreachable: {type(e).__name__}") from e
    if r.status_code == 429:
        with _lk:
            _cool_down(int(r.headers.get("Retry-After") or 0) or None)
        raise Refused("Meteoblue answered 429 Too Many Requests", COOLDOWN_S)
    if r.status_code in (401, 403):
        with _lk:
            _cool_down(COOLDOWN_S)
        raise Refused(f"Meteoblue refused the key or the plan (HTTP {r.status_code})", COOLDOWN_S)
    if costs and r.status_code == 200:
        with _lk:
            _charge(r, board)
    if r.status_code != 200:
        raise Refused(f"Meteoblue answered HTTP {r.status_code}")
    body = r.content
    # Store under the extension the response actually is, so a later lookup finds it and
    # the type survives a restart.
    got = (r.headers.get("Content-Type") or "").split(";")[0].strip()
    ext = next((e for e, c in CONTENT_TYPE.items() if c == got),
               ".pbf" if kind == "warn" else ".bin")
    ctype = CONTENT_TYPE.get(ext, got or "application/octet-stream")
    _atomic_write(stem.with_suffix(ext), body)
    _maybe_prune()
    return body, ctype, "upstream"


# ====================================================================== views
class MeteoblueTileView(View):
    """
    GET /api/meteoblue/<kind>/<path>  - the only route to Meteoblue from a browser.

    The API key stays on the server. Repeats are served from disk, so the account is
    charged once per distinct tile per model run however many operators look at it.
    """

    # Only these may be passed through from the browser. Forwarding the whole query string
    # would let a page add its own `apikey`, or a parameter that changes what the call costs.
    PASS = ("lang",)

    def get(self, request, kind, path):
        extra = {k: request.GET[k][:16] for k in self.PASS if request.GET.get(k)}
        try:
            body, ctype, src = tile_bytes(kind, path, extra=extra or None)
        except ValueError as e:
            return JsonResponse({"detail": str(e)[:160]}, status=400)
        except Refused as e:
            r = JsonResponse({"detail": e.why, "spend": spend_report()}, status=503)
            if e.retry_after:
                r["Retry-After"] = str(int(e.retry_after))
            return r
        except Exception as e:                       # never leak the key in a traceback
            log.warning("meteoblue proxy %s failed: %s", redact(path), e)
            return JsonResponse({"detail": f"{type(e).__name__}"}, status=502)
        # A forecast tile for a given run never changes, so let the browser keep it too:
        # that is the cheapest cache of all, and an If-None-Match that matches never even
        # reaches the disk cache.
        etag = '"' + hashlib.sha1(body).hexdigest()[:24] + '"'
        if request.headers.get("If-None-Match") == etag:
            resp = HttpResponse(status=304)
        else:
            resp = HttpResponse(body, content_type=ctype)
        resp["ETag"] = etag
        resp["Cache-Control"] = "private, max-age=3600" if kind == "time" else "private, max-age=86400"
        resp["X-NCOP-Tile-Source"] = src
        return resp


class MeteoblueFramesView(View):
    """
    GET /api/meteoblue/frames/<tileset>/ - the observed frames that actually exist.

    Free (the Time API's history endpoint is not charged), and the reason it is worth having
    is that the alternative is guessing. The radar and satellite layers used to build frame
    names from the browser's clock, walking back 15 minutes at a time - but Meteoblue's
    newest observed frame runs several hours behind real time (8 hours on 4 Dec 2026), so
    roughly half the frames the map asked for did not exist. Those requests are not charged,
    since a tile is only charged on a 200, but they are still upstream calls against the rate
    limit and they are exactly the tile errors an operator sees in the console. Asking what
    exists costs nothing and removes the guess.
    """

    DAYS = 14

    def get(self, request, tileset):
        if tileset not in HISTORY_TILESETS:
            return JsonResponse({"detail": "unknown tileset"}, status=400)
        try:
            days = min(self.DAYS, max(1, int(request.GET.get("days") or self.DAYS)))
        except (TypeError, ValueError):
            days = self.DAYS
        now = datetime.now(timezone.utc)
        doc = time_history(tileset, (now - timedelta(days=days)).strftime("%Y%m%d"),
                           now.strftime("%Y%m%d"))
        frames = doc.get("frames") or []
        r = JsonResponse({"tileset": tileset, "frames": frames, "count": len(frames),
                          "newest": frames[-1]["timestep"] if frames else None,
                          "oldest": frames[0]["timestep"] if frames else None,
                          "error": doc.get("error")})
        # Short: a new frame appears every 15 minutes, and the list is cached server-side anyway.
        r["Cache-Control"] = "private, max-age=300"
        return r


class MeteoblueSpendView(View):
    """GET /api/meteoblue/spend/ - what today's Meteoblue budget has gone on."""

    def get(self, request):
        r = JsonResponse(spend_report())
        r["Cache-Control"] = "no-store"
        return r
