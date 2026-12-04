// gcop-api-cache.js
// ---------------------------------------------------------------------------
// Minimal in-browser cache for GCOP PMD / FFD REST endpoints.
//
// Two guarantees:
//   1. TTL cache — a URL fetched within its TTL window is served from
//      memory, no network round-trip, no server hit.  Server-side cache
//      windows are documented in GCOP_PMD_API_Integration.md (per-endpoint).
//   2. In-flight coalescing — if a fetch is already pending for a URL,
//      concurrent callers share the same Promise.  Prevents the "layer
//      toggled twice in a row triggers two parallel fetches" thrash.
//
// This module is deliberately dependency-free and side-effect free (the
// cache Maps are the only mutable state).  Import it anywhere in the
// frontend that needs a GCOP endpoint's payload.
// ---------------------------------------------------------------------------

export const GCOP_BASE_URL = "http://172.18.7.21:8000";

// Per-key cache entries: { data, expiresAt } (ms epoch)
const _cache = new Map();
// Per-key pending fetches — resolves with the same shape as _cache.data
const _pending = new Map();

/**
 * Fetch JSON from a GCOP endpoint, honouring a TTL cache.  Concurrent
 * callers for the same URL share the same in-flight Promise.
 *
 * @param {string} url         Fully-qualified URL (helpers below prepend GCOP_BASE_URL)
 * @param {number} ttlSeconds  Cache lifetime in seconds; matches upstream server cache
 * @returns {Promise<any>}     Parsed JSON payload
 */
// Gateway status codes that mean "upstream isn't responding right now" —
// almost always transient on the GCOP box (slow warm-up, upstream PMD
// scraper timing out on a cold cache).  A short retry with exponential
// backoff catches these without any backend change.
const _RETRYABLE_STATUSES = new Set([502, 503, 504]);
const _MAX_RETRIES        = 3;      // 3 total tries: initial + 2 retries
const _BACKOFF_BASE_MS    = 600;    // 600ms, then 1800ms

// Explicit Accept header keeps the request looking like a browser-issued
// JSON call instead of the fetch default `*/*` — some intranet reverse
// proxies (nginx WAFs, cloud LBs) refuse `*/*` from cross-origin XHR
// with a 502 while accepting the same URL from top-level navigation.
const _FETCH_HEADERS = { Accept: "application/json" };

async function _fetchWithRetry(url) {
  let lastErr = null;
  for (let attempt = 0; attempt < _MAX_RETRIES; attempt++) {
    if (attempt > 0) {
      const delay = _BACKOFF_BASE_MS * Math.pow(3, attempt - 1);
      await new Promise((r) => setTimeout(r, delay));
    }
    try {
      const resp = await fetch(url, {
        credentials: "omit",
        headers: _FETCH_HEADERS,
      });
      if (resp.ok) return resp;
      if (!_RETRYABLE_STATUSES.has(resp.status)) {
        // 4xx or non-gateway 5xx — retry won't help, fail fast.
        throw new Error(`GCOP fetch ${url}: HTTP ${resp.status}`);
      }
      lastErr = new Error(`GCOP fetch ${url}: HTTP ${resp.status}`);
      // fall through to next retry iteration
    } catch (err) {
      // Network-level failure (server unreachable, DNS, TLS).  Retry
      // once or twice — sometimes the first hit primes the connection.
      lastErr = err;
    }
  }
  throw lastErr || new Error(`GCOP fetch ${url}: exhausted retries`);
}

// When a URL has failed every retry, remember that for a few minutes so repeated callers
// get the last good copy (or a quick failure) instead of re-requesting a down upstream.
const _FAIL_PAUSE_MS = 5 * 60 * 1000;
const _failedUntil = new Map();   // url -> ms epoch
const _lastGood = new Map();      // url -> last successful payload (this page session)

export async function fetchGcopCached(url, ttlSeconds = 300) {
  const now = Date.now();
  const cached = _cache.get(url);
  if (cached && cached.expiresAt > now) return cached.data;

  if ((_failedUntil.get(url) || 0) > now) {
    if (_lastGood.has(url)) return _lastGood.get(url);
    throw new Error(`GCOP fetch ${url}: upstream unavailable (paused after recent failure)`);
  }

  const inflight = _pending.get(url);
  if (inflight) return inflight;

  const promise = (async () => {
    try {
      const resp = await _fetchWithRetry(url);
      const data = await resp.json();
      _cache.set(url, { data, expiresAt: Date.now() + ttlSeconds * 1000 });
      _lastGood.set(url, data);
      _failedUntil.delete(url);
      return data;
    } catch (err) {
      _failedUntil.set(url, Date.now() + _FAIL_PAUSE_MS);
      if (_lastGood.has(url)) return _lastGood.get(url);
      throw err;
    } finally {
      _pending.delete(url);
    }
  })();
  _pending.set(url, promise);
  return promise;
}

/**
 * Convenience: FFD waterlevels (§2.1 in the integration doc).  Server
 * caches ~5 min so we mirror that TTL here.
 */
export function getFfdWaterlevels() {
  return fetchGcopCached(`${GCOP_BASE_URL}/get-ffd-waterlevels/`, 300);
}

/**
 * Convenience: FFD river-basin outline polygons (§2.2 in the integration
 * doc).  Static geometry — server marks it long-lived cache; we mirror
 * with a 24-hour TTL so subsequent toggles never re-fetch.
 */
export function getFfdRivers() {
  return fetchGcopCached(`${GCOP_BASE_URL}/get-ffd-rivers/`, 86400);
}

/**
 * Convenience: PMD Monitor stations feed (§3.1 in the integration doc).
 * SYNOP / METAR / AWS / FloodAWS network-wide, ~250–280 features.
 * Server caches ~5 min; we mirror the TTL.
 */
export function getPmdStations() {
  // NCOP's live merge first (PMD SYNOP via WMO GTS, airport METARs, PMD flood AWS): PMD Monitor
  // stopped taking in METAR/SYNOP on 31 Oct 2026. GCOP's Monitor copy only if NCOP's is down.
  return fetchGcopCached(`${window.location.origin}/api/pmd/stations-live/`, 300)
    .then((d) => (d && Array.isArray(d.features) && d.features.length ? d : Promise.reject(new Error("empty"))))
    .catch(() => fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/monitor/stations/`, 300));
}

// ---------------------------------------------------------------------------
// FFD — remaining endpoints
// ---------------------------------------------------------------------------

/** §2.3 — Flood bulletins / advisories index (PDF links). Server caches 4h. */
export function getFfdBulletins() {
  return fetchGcopCached(`${GCOP_BASE_URL}/get-ffd-bulletins/`, 14400);
}

// Bulk 30-day discharge history for EVERY FFD station in one call — a
// DIFFERENT host than GCOP_BASE_URL above (its own internal box, not the
// GCOP server), so it gets its own base constant. `fetchGcopCached` only
// needs a fully-qualified URL (see its own docstring), so the same TTL/
// retry/in-flight-coalescing cache applies here unmodified — nothing about
// that helper is actually GCOP-specific.
export const FFD_HISTORY_ALL_BASE_URL = "http://172.18.7.35:8000/proxy_api_daily";

/**
 * Bulk discharge history — {days, stations: {NAME: {inflow:[{x,y}], outflow:[{x,y}]}}}
 * for all ~31 FFD stations in one response. Used by Story Mode's Chapter 3
 * barrage-tour popups for the 30-day-history / 14-day-outlook chart (see
 * ffd-history-forecast.js). 30-minute TTL — new readings land every 4-6h,
 * so this is generous headroom without needlessly re-fetching a ~700KB
 * payload on every popup.
 */
export function getFfdHistoryAll(days = 30) {
  return fetchGcopCached(`${FFD_HISTORY_ALL_BASE_URL}/api/history-all?days=${encodeURIComponent(days)}`, 1800);
}

// ---------------------------------------------------------------------------
// PMD Monitor — remaining endpoints
// ---------------------------------------------------------------------------

/** §3.2 — Per-station time-series.  Cache keyed by (code, days, dataType). */
export function getPmdStationHistory(code, days = 7, dataType = "synop") {
  const q = new URLSearchParams({ code: String(code), days: String(days), data_type: dataType });
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/monitor/station-history/?${q}`, 300);
}

/** §3.3 — Early-warning polygons (blue/yellow/orange/red).  Server caches 2m. */
export function getPmdWarnings() {
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/monitor/warnings/`, 120);
}

/** §3.4 — Monsoon-specific warnings.  Server caches 5m. */
export function getPmdMonsoon(warningOnly = false) {
  const suffix = warningOnly ? "?warning_only=true" : "";
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/monitor/monsoon/${suffix}`, 300);
}

/** §3.5 — GLOF observations, as relayed by GCOP from PMD Monitor.
 *  NOT USED any more: since before 4 Dec 2026 this answers with 185 stations whose
 *  every reading is null and every station OFFLINE, while 147 still carry a stale
 *  "WARNING" label. `getPmdGlofStations()` reaches the same sensors live instead.
 *  Kept so the old feed can still be compared against the live one. */
export function getPmdGlofObs() {
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/monitor/glof-obs/`, 120);
}

/** Glacier-lake / GLOF stations, live from PMD's Parameters API via NCOP.
 *  Readings merged across the elements a lake outburst shows in, each station carrying
 *  PMD's own alert state. Upstream refreshes on a 10-minute cron, so 5 min here. */
export function getPmdGlofStations() {
  return fetchGcopCached(`${window.location.origin}/api/pmd/glof/stations/`, 300);
}

/** The parameter roster (42 elements), plus PMD's state colours and network totals. */
export function getPmdGlofElements() {
  return fetchGcopCached(`${window.location.origin}/api/pmd/glof/elements/`, 3600);
}

/** Every station reporting one parameter, with that parameter's own alert state. */
export function getPmdGlofParameter(element) {
  const q = encodeURIComponent(element || "Water Level");
  return fetchGcopCached(`${window.location.origin}/api/pmd/glof/parameter/?element=${q}`, 300);
}

/** The reading series behind one station + one parameter, for a trend chart. */
export function getPmdGlofTrend(element, stationId, days = 1) {
  const q = encodeURIComponent(element || "Water Level");
  const d = Math.max(1, Math.min(365, Number(days) || 1));
  return fetchGcopCached(
    `${window.location.origin}/api/pmd/glof/trend/?element=${q}&station=${encodeURIComponent(stationId)}&days=${d}`,
    300);
}

/** §3.6 — Recent lightning strikes.  Server caches 3m; `hours` in [1,48]. */
export function getPmdLightning(hours = 1) {
  const h = Math.max(1, Math.min(48, Number(hours) || 1));
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/monitor/lightning/?hours=${h}`, 180);
}

/** City forecast in 12-hour steps for 50 Pakistani cities, from the latest ECMWF run (NCOP).
 *  PMD Monitor's city forecast stopped in Aug 2026, so it is no longer used. */
export function getPmdCityForecast() {
  return fetchGcopCached(`${window.location.origin}/api/pmd/city-forecast/`, 1800);
}

/** §3.9 — Static glacier lake inventory (2018–2021).  Server caches 24h. */
export function getPmdGlacierLakes() {
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/monitor/glacier-lakes/`, 86400);
}

/** §3.10 — PMD public daily-forecast + press-release passthrough. 30m cache. */
export function getPmdPublicForecast() {
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/public-forecast/`, 1800);
}

// ---------------------------------------------------------------------------
// PMD NWFC — every stable endpoint
// ---------------------------------------------------------------------------

/** §4.1 — NWFC station observations (second-opinion vs §3.1). */
export function getNwfcObservations() {
  // NCOP's own scraper first (works once PMD lets this server through weather.gov.pk's
  // Cloudflare check); GCOP's copy as the fallback.
  return fetchGcopCached(`${window.location.origin}/api/pmd/nwfc/observations/`, 300)
    .then((d) => (d && Array.isArray(d.features) && d.features.length ? d : Promise.reject(new Error("empty"))))
    .catch(() => fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/nwfc/observations/`, 300));
}

/** §4.2 — Daily city forecast (NWFC).  Server caches 6h. */
export function getNwfcForecast() {
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/nwfc/forecast/`, 21600);
}

/** §4.3 — Rainfall + press-release PDF index.  Server caches 4h. */
export function getNwfcReports() {
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/nwfc/reports/`, 14400);
}

/** §4.4 — Multi-day narrative weather outlook (prose per day). */
export function getNwfcWeeklyOutlook() {
  // PMD's own outlook via GCOP first; if GCOP cannot reach PMD (502), NCOP's outlook written from
  // the live ECMWF forecast, same shape, flagged `fallback` (district_reports.EcmwfOutlookView).
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/nwfc/weekly-outlook/`, 3600)
    .then((d) => (d && Array.isArray(d.days) && d.days.length ? d : Promise.reject(new Error("empty outlook"))))
    .catch(() => fetchGcopCached(`${window.location.origin}/api/pmd/nwfc/weekly-outlook/`, 1800));
}

/**
 * §4.5 — Extract plain text from a PMD NWFC press-release PDF.
 * `url` must start with `https://weather.gov.pk/` (server enforces).
 * Cache keyed per URL, 1h TTL.
 */
export function getNwfcPressReleaseText(url) {
  if (!url) return Promise.resolve({ error: "url is required" });
  const q = `?url=${encodeURIComponent(url)}`;
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/nwfc/press-release-text/${q}`, 3600);
}

/** §4.6 — Historical record maximum temperatures per station.  24h cache. */
export function getNwfcMaxTemperatures() {
  return fetchGcopCached(`${GCOP_BASE_URL}/api/pmd/nwfc/max-temperatures/`, 86400);
}

/**
 * Manual cache invalidation for a single URL (used by an admin/debug
 * escape hatch — not called during normal operation).
 */
export function invalidateGcopCache(url) {
  _cache.delete(url);
}