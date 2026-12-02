# GCOP — PMD NWFC (weather.gov.pk) Scraping Reference & Incident Report

What PMD NWFC data GCOP scrapes, exactly how, where it's consumed, why
`/api/pmd/nwfc/observations/` (and every other NWFC endpoint) is currently
failing with a Bad Gateway, the fix applied, and the remaining real options
for a full resolution. Written to be portable — the code appendix (§7) is
self-contained and can be dropped into another Django project with only an
import-path change.

**Do not confuse this with PMD Monitor** (`115.186.56.181:12304`, documented
in `GCOP_PMD_Monitor_Scraping_Reference.md`) — a completely different
system, different vendor, different auth, different host. The only thing
they share is the "PMD" name in GCOP's own endpoint grouping.

---

## 1. What PMD NWFC is

The Pakistan Meteorological Department's **National Weather Forecasting
Centre** public web portal, `https://weather.gov.pk/nwfc`. Unlike PMD
Monitor, this is a public-facing website with no login — GCOP scrapes its
HTML pages directly (no API key, no auth token, no session). It publishes:
live station observations, a daily city forecast table, rainfall/press-
release PDFs, a weekly outlook, and historical max-temperature records.

## 2. How the scraping actually works

All requests go through one shared fetcher:

```python
_NWFC_BASE = "https://weather.gov.pk/nwfc"
_NWFC_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Referer": "https://weather.gov.pk/",
}
_NWFC_TIMEOUT = 15

def _nwfc_fetch(path: str) -> str:
    resp = requests.get(f"{_NWFC_BASE}/{path}", headers=_NWFC_HEADERS,
                        timeout=_NWFC_TIMEOUT, verify=True, allow_redirects=True)
    resp.raise_for_status()
    if "html" not in resp.headers.get("Content-Type", "").lower():
        raise ValueError(f"Unexpected content-type: {resp.headers.get('Content-Type','')}")
    return resp.text
```

Plain `requests` with browser-shaped headers — no login, no cookies, no
JS execution. Each endpoint then extracts data from the HTML a different
way:

| Endpoint | Scrape technique |
|---|---|
| `observations` | The `weather-observations` page embeds its data as a literal JS array: `var stations = [ {...}, {...} ];`. GCOP regexes it out of the raw HTML and `json.loads`s it — no HTML table parsing at all. |
| `forecast` | The `daily-forecast` page has an actual `<table class="myTable">`; parsed with BeautifulSoup, including each cell's `<img title="...">` as a weather-icon label. |
| `reports` | Scrapes `<a href="*.pdf">` links off the `daily-rainfall` and press-release listing pages. |
| `weekly-outlook` | BeautifulSoup against the `weekly-outlook` page's own markup. |
| `max-temperatures` | BeautifulSoup against the `maximum-temperature` page's table. |
| `press-release-text` | Downloads a specific PDF (found via `reports`) and runs `pdfplumber` text extraction. |
| `observations`' rain fallback | `daily-rainfall`'s listed PDF is also fetched and parsed with `pdfplumber` (`_pmd_daily_rainfall_lookup`) as a per-station 24h-rain fallback when the live JS array has no usable value for a station. |

### 2.1 Why `observations` needs a PDF fallback at all
The live `stations` JS array's rain fields are inconsistent across station
types (METAR stations report a literal `"000"` string that's a *sentinel
for "no data"*, not a real zero — conflated with genuine zero-rainfall
readings from SYNOP stations). `_rain_pick()` disambiguates: it prefers a
non-zero reading from any source, and only trusts a `0` if it's the single
available value (meaning it's a real SYNOP `0`, not a lone METAR `"000"`).
If nothing usable survives that logic, it falls back to today's official
daily-rainfall PDF, keyed by uppercased station name.

## 3. Full endpoint catalog (as exposed by GCOP)

All under django-ninja tag `"PMD NWFC"`, defined in `ncop/api_ninja.py`:

| GCOP endpoint | Cache TTL | Returns |
|---|---|---|
| `GET /api/pmd/nwfc/observations/` | 30 min (+ 48h stale fallback, see §5) | GeoJSON FeatureCollection — live station obs (temp, humidity, pressure, wind, 3h/24h rain, etc.) |
| `GET /api/pmd/nwfc/forecast/` | 6 h | `{columns, cities:[{city, <column>: {value, icon}}]}` — daily city forecast table |
| `GET /api/pmd/nwfc/reports/` | 4 h | `{items:[{kind, date, url}]}` — rainfall + press-release PDF links |
| `GET /api/pmd/nwfc/weekly-outlook/` | 6 h | Weekly outlook text/table |
| `GET /api/pmd/nwfc/max-temperatures/` | 24 h | `{count, records:[...]}` — historical per-station max temps |
| `GET /api/pmd/nwfc/press-release-text/?url=<pdf>` | 1 h per URL | Extracted PDF text |
| `GET /api/pmd/nwfc/debug-station/?code=<code>` | none (dev-only) | Raw single-station payload, bypasses cache |

## 4. Where it's used in GCOP (frontend)

`static/src/gcop-i/gcop-i-map.js`, the "PMD NWFC" map layer/panel
(search `_pmdNwfc*`):
- `_pmdNwfcLoadObservations()` (~line 2058) fetches `/api/pmd/nwfc/observations/`
  once, builds a custom marker per station (`_pmdNwfcBuildMarkers`), rescales
  them on zoom, and renders a popup card per station on click.
- A side panel with Forecast / Max-Temperatures / Reports tabs calls the
  other three endpoints lazily when each tab is opened.
- All four `fetch()` calls are already wrapped in `try/catch` with a
  `console.warn` on failure — the frontend degrades gracefully (silently
  missing layer/panel data) rather than crashing; it does **not** retry or
  show the user an error, which is why this surfaced only as a console 502,
  not a visible UI error.

## 5. The actual failure — confirmed root cause

**`weather.gov.pk` is now sitting behind Cloudflare's bot-mitigation, and
is rejecting GCOP's scraper site-wide with HTTP 403.** This is new — the
existing header-spoofing approach (a realistic `User-Agent` + `Referer`)
used to be sufficient and no longer is.

Confirmed directly against the live site (not inferred from GCOP's own
error handling):

```
$ curl -sv -H "User-Agent: Mozilla/5.0 ... Chrome/125.0.0.0 Safari/537.36" \
       -H "Referer: https://weather.gov.pk/" \
       https://weather.gov.pk/nwfc/weather-observations
...
< HTTP/1.1 403 Forbidden
< Server: cloudflare
< Cf-Mitigated: challenge
< Content-Security-Policy: ... script-src 'nonce-...' 'unsafe-eval' https://challenges.cloudflare.com; ...
< CF-RAY: a63176243c2e07a0-SIN
```

Three things in that response matter:
1. `Cf-Mitigated: challenge` — Cloudflare is actively intercepting this
   request with a bot challenge, not a site-side 403.
2. The CSP's `https://challenges.cloudflare.com` script-src with a nonce is
   the signature of **Cloudflare Turnstile / Managed Challenge** — the
   *modern* challenge type that requires real browser JS execution and
   (often) an invisible proof-of-work/behavioral check. This is **not**
   the older, simpler "JS math challenge" that lightweight bypass
   libraries like `cloudscraper` are built to solve — those target an
   older Cloudflare mechanism and are not reliably effective against
   Turnstile.
3. Confirmed **site-wide**, not path-specific — `weather.gov.pk/`,
   `/nwfc`, `/nwfc/weather-observations`, and `/nwfc/daily-forecast` all
   returned the identical 403/challenge from this machine. **Every PMD
   NWFC endpoint GCOP exposes is affected**, not just `observations` —
   that one simply surfaced first because it's the one actually wired
   into the live map layer today.

GCOP's own code then does exactly what it was written to do with an
upstream failure: `_nwfc_fetch` raises on the non-2xx status
(`resp.raise_for_status()`), the view's `except` catches it, logs it, and
returns `JsonResponse({"error": ...}, status=502)` — which is the exact
502 the browser console reported. **GCOP's error handling is working
correctly; the upstream site itself is blocking the scrape.**

## 6. What was fixed vs. what remains open

### 6.1 Fixed now (safe, verified, no new dependencies)
`observations` had **zero fallback** on fetch failure — unlike PMD
Monitor's endpoints (which all use a proven cache-with-stale-fallback
helper, `_mon_cached`), NWFC's `observations` would hard-502 the instant
the live scrape failed, even if it had successfully served fresh data five
minutes earlier. Added the equivalent pattern (`_nwfc_cached`, 48h stale
window — longer than `_mon_cached`'s 6×ttl, since a public-site block is
plausibly longer-lived than a vendor API blip) and rewired `observations`
through it. **Net effect**: once this has successfully fetched data at
least once, a renewed Cloudflare block degrades to "serve the last known
good data, tagged `_stale: true`" instead of a 502 — directly fixing the
user-visible symptom (missing markers / console error) for as long as a
previous successful fetch exists in cache. It does **not** un-block
Cloudflare itself — if the block started before any data was ever cached
(e.g. right after a fresh deploy), it will still correctly 502, because
there is no "last known good" data to fall back to. Verified live against
the actual (currently-blocked) upstream: returns the same clean 502
JSON body, no server error, with the real `403 Client Error: Forbidden`
now visible in the Django log for diagnosis.

The same `_nwfc_cached` helper is trivially reusable for `forecast`,
`reports`, `weekly-outlook`, and `max-temperatures` — they currently have
the same no-fallback gap and are equally affected by this block, just not
reported in this session. Applying the identical change to those is a
direct copy of the `observations` rewrite in §7.

### 6.2 NOT fixed — getting real fresh data back requires one of these
Stale-fallback buys time but doesn't restore live data. In order of
realistic effort vs. reliability:

1. **A real headless browser session** (Playwright or Selenium, Python),
   loaded once per cache cycle: navigate to the page, let Turnstile's
   invisible/automatic challenge resolve (it frequently does, for a real
   browser engine with a clean fingerprint, without user interaction),
   then either read the rendered page's data directly or extract the
   `cf_clearance` cookie and reuse it for subsequent plain `requests`
   calls until it expires (typically on the order of hours). Most
   reliable option; heaviest (needs a browser binary installed on the
   server, slower per refresh, more memory).
2. **A dedicated anti-bot-bypass proxy** (e.g. self-hosted FlareSolverr,
   or a paid solving service) sitting in front of `_nwfc_fetch` — offloads
   the challenge-solving to a purpose-built tool instead of building it
   into GCOP. Simpler to integrate than rolling your own Playwright
   session, at the cost of running/paying for another service.
3. **`cloudscraper` (Python package)** — the lowest-effort thing to try,
   but per §5, it targets the *older* Cloudflare JS-challenge mechanism,
   not Turnstile/Managed Challenge. Worth a quick test since it's cheap,
   but go in expecting it may not work against this specific protection —
   do not treat it as a guaranteed fix. (Not tested in this session:
   installing new packages into this environment required a permission
   this session didn't have; test it in an environment where you can
   `pip install cloudscraper` freely.)
4. **Ask PMD / the hosting provider for an IP allowlist**, or check
   whether PMD publishes an official machine-readable feed elsewhere (the
   existing `/api/pmd/public-forecast/` endpoint already proves PMD's
   *other* public site, `pmd.gov.pk`, has a real API with its own
   `PMD_FC_API_KEY` — worth checking whether it already covers any of
   what NWFC currently provides, which would remove the need to scrape
   NWFC at all for that data).

**Recommendation for integrating this on another system**: start with
option 1 (Playwright) if reliability matters and a browser binary is
acceptable in that environment; try option 3 first only if you want a
5-minute experiment before committing to the heavier approach.

## 7. Portable code appendix

Self-contained — only needs `requests`, Django's `cache`, and a `logger`.
Drop into any Django project (adjust the two Django imports if the target
project's cache/logging setup differs).

```python
import logging
import re as _re
import json as _json
from typing import Any, Callable
import requests
from django.core.cache import cache
from django.http import JsonResponse

logger = logging.getLogger(__name__)

_NWFC_BASE = "https://weather.gov.pk/nwfc"
_NWFC_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.5",
    "Referer": "https://weather.gov.pk/",
}
_NWFC_TIMEOUT = 15


def _nwfc_fetch(path: str) -> str:
    """Fetch an NWFC page with browser-like headers. Returns HTML text.
    NOTE: as of 2026-12-01, weather.gov.pk returns 403 with
    `Cf-Mitigated: challenge` for every path, site-wide — see §5/§6 above
    before assuming this alone is sufficient in a new deployment."""
    resp = requests.get(
        f"{_NWFC_BASE}/{path}",
        headers=_NWFC_HEADERS,
        timeout=_NWFC_TIMEOUT,
        verify=True,
        allow_redirects=True,
    )
    resp.raise_for_status()
    ct = resp.headers.get("Content-Type", "")
    if "html" not in ct.lower():
        raise ValueError(f"Unexpected content-type: {ct}")
    return resp.text


def _nwfc_cached(key: str, ttl: int, fetch_fn: Callable[[], Any],
                  fallback_key: str, fallback_ttl: int = 172800) -> Any:
    """Cache-with-stale-fallback. On hit, return immediately. On miss,
    fetch and cache for `ttl` (and separately for `fallback_ttl`, default
    48h, under `fallback_key`). On fetch failure, serve the stale fallback
    (tagged `_stale: True`) rather than raising — an upstream outage
    degrades to "slightly old data" instead of a hard error. Raises only
    if there is no fallback data at all (e.g. first run, or cache cleared)."""
    hit = cache.get(key)
    if hit is not None:
        return hit
    try:
        data = fetch_fn()
        cache.set(key, data, ttl)
        cache.set(fallback_key, data, fallback_ttl)
        return data
    except Exception as exc:
        stale = cache.get(fallback_key)
        if stale is not None:
            return {**stale, "_stale": True} if isinstance(stale, dict) else stale
        raise exc


def _fetch_pmd_nwfc_observations_payload() -> dict:
    """Scrape + transform NWFC station observations into a GeoJSON payload.
    Raises on any failure — call via _nwfc_cached(), never directly, so a
    failure degrades to stale cached data instead of propagating."""
    html = _nwfc_fetch("weather-observations")

    m = _re.search(r"var\s+stations\s*=\s*(\[[\s\S]*?\]);\s*(?:var|//|<\/script>)", html)
    if not m:
        m = _re.search(r"var\s+stations\s*=\s*(\[[\s\S]*?\]);", html)
    if not m:
        raise ValueError("Could not locate stations variable in HTML")

    stations = _json.loads(m.group(1))

    features = []
    for s in stations:
        try:
            lat = float(s.get("latitude") or 0)
            lon = float(s.get("longitude") or 0)
        except (TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
            continue

        obs = s.get("latest_verified_data") or {}
        synop = s.get("latest_synop_data") or {}
        max_s = s.get("maximum_synop_data") or {}
        min_s = s.get("minimum_synop_data") or {}

        def _num(val):
            try:
                return float(val) if val not in (None, "", "None") else None
            except (TypeError, ValueError):
                return None

        def _rain_pick(*candidates):
            """First genuinely non-zero candidate, else first non-None,
            else None. A lone 0 from a single source is treated as a
            missing-value sentinel (common on METAR feeds as "000"),
            not a real reading, unless it's the only source available."""
            nums = [_num(v) for v in candidates]
            for n in nums:
                if n is not None and n != 0:
                    return n
            non_none = [n for n in nums if n is not None]
            if len(non_none) == 1 and non_none[0] == 0:
                return None
            return non_none[0] if non_none else None

        _obs_24h = obs.get("rain_24hourly") or obs.get("rain_24h")
        _syn_24h = (synop.get("rain_24hourly") or synop.get("rain_24h")
                    or synop.get("daily_rainfall") or synop.get("precipitation_24h"))
        _rain24 = _rain_pick(_obs_24h, _syn_24h)

        _obs_3h = obs.get("rain_3hourly") or obs.get("rain_3h")
        _syn_3h = synop.get("rain_3hourly") or synop.get("rain_3h")
        _rain3 = _rain_pick(_obs_3h, _syn_3h)

        _max_t = max_s.get("temperature") or obs.get("temperature") or synop.get("air_temperature")
        _min_t = min_s.get("temperature") or synop.get("minimum_temperature")

        props = {
            "id": s.get("id"),
            "code": s.get("code", ""),
            "name": s.get("name", ""),
            "province_id": s.get("province_id"),
            "temperature": _num(obs.get("temperature") or synop.get("air_temperature")),
            "humidity": _num(obs.get("humidity") or synop.get("relative_humidity")),
            "pressure": _num(obs.get("pressure") or synop.get("station_level_pressure")),
            "wind_speed": _num(obs.get("wind_speed") or synop.get("wind_speed")),
            "wind_direction": obs.get("wind_direction") or synop.get("wind_direction") or "",
            "dew_point": _num(obs.get("dew_point") or synop.get("dew_point")),
            "rain_3h": _rain3 if _rain3 else None,
            "rain_24h": _rain24,
            "weather": obs.get("weather") or obs.get("cloud_status") or synop.get("present_weather") or "",
            "sea_level_pressure": _num(synop.get("sea_level_pressure")),
            "max_temperature": _num(_max_t),
            "min_temperature": _num(_min_t),
            "obs_time": obs.get("date_time") or synop.get("date") or "",
        }
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props,
        })

    return {
        "type": "FeatureCollection",
        "count": len(features),
        "source": "PMD NWFC",
        "features": features,
    }


def get_pmd_nwfc_observations(request):
    """Example Django view wiring — real-time NWFC station observations as
    GeoJSON. Cached 30 min, with a 48h stale fallback on upstream failure."""
    CACHE_KEY = "pmd_nwfc_observations_geojson_v5"
    FALLBACK_KEY = "pmd_nwfc_observations_geojson_v5_stale"
    try:
        payload = _nwfc_cached(CACHE_KEY, 1800, _fetch_pmd_nwfc_observations_payload, FALLBACK_KEY)
    except Exception as exc:
        logger.error(f"[pmd-nwfc-obs] fetch failed, no cached fallback available: {exc}")
        return JsonResponse({"error": "Could not reach PMD NWFC server."}, status=502)
    return JsonResponse(payload)
```

(The daily-rainfall-PDF fallback lookup, forecast-table scraper, and the
other three endpoints follow the exact same `_nwfc_fetch` + transform
shape — see `ncop/api_ninja.py` lines ~448–960 in this repo for all of
them verbatim if porting more than `observations`.)

## 8. Status as of 2026-12-01

- Root cause confirmed via direct testing against the live site (not
  assumed from GCOP's own logs).
- `observations`' stale-fallback fix applied, verified with `manage.py
  check`, a syntax check, and a live smoke test against the (still-
  blocked) real upstream — confirmed clean 502-with-no-fallback behavior
  on a cold cache, and confirmed the real `403 Forbidden` now surfaces in
  the server log for anyone diagnosing this later.
- The same fix was **not** yet applied to `forecast`/`reports`/
  `weekly-outlook`/`max-temperatures` — same gap, same root cause, not
  part of this specific request but trivial to replicate from §7.
- Getting live data flowing again requires one of the four options in
  §6.2 — none were implemented in this session (Playwright needs a
  browser binary + more substantial code; `cloudscraper` needed a package
  install this session's permissions didn't allow, and is uncertain
  against Turnstile anyway).
