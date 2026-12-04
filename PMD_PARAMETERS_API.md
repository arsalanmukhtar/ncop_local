# PMD Parameters API — integration guide

**Purpose.** This document describes the four HTTP endpoints another
application needs to reproduce the "pick a parameter → see all stations on
a map → click a station → see its trend chart + table" feature from the
National GLOF Monitoring dashboard. It is written for an AI agent working
in a separate codebase: every endpoint carries a concrete URL, a worked
request, a concrete response, and the state-ID → colour rule so the new
UI can render stations the same way the source app does.

---

## 1. Base URL

The API is reverse-proxied by nginx at port **8090** (the backend itself
listens on 3001 inside the Docker network; do not hit it directly).

| Caller location | Base URL |
|---|---|
| Same host as the Docker stack | `http://localhost:8090` |
| Another machine on the same LAN | `http://172.18.0.15:8090` |

Replace `172.18.0.15` with the host's actual LAN address if the other
machine sees it differently. Treat the base URL as a configuration value
in the consuming app (one `API_BASE` constant).

**CORS.** The backend runs `cors()` with default settings, so any browser
origin is accepted. No preflight tuning is needed in the consuming app.

**Auth.** None. These endpoints are read-only and unauthenticated. If the
consuming app is public-internet, put it behind an edge proxy; don't
expose port 8090 directly to the internet.

---

## 2. Endpoints

Call them in this order:

1. `GET /api/parameters/elements` — discover which parameters exist.
2. `GET /api/parameters/{element}/latest` — one FeatureCollection with every station's current reading for that parameter.
3. `GET /api/parameters/{element}/stations/{stationId}/trend?days=N` — raw time-series for one station, for the chart and the table.
4. `GET /api/parameters/station-status` — network-wide totals, optional (for a header badge).

Parameter name URL-encoding: spaces become `%20`. `Air Temperature` is
`Air%20Temperature`, `Wind Speed` is `Wind%20Speed`, etc.

---

### 2.1 `GET /api/parameters/elements` — discovery

Call once on app load to populate the parameter picker. Every name in the
returned list is a valid `{element}` segment for the next two endpoints.

**Request**
```
GET http://localhost:8090/api/parameters/elements
```

**Response (truncated)**
```json
{
  "elements": [
    { "name": "Air Temperature",     "unit": "°C",   "stationCount": 90 },
    { "name": "Wind Speed",          "unit": "m/s",  "stationCount": 36 },
    { "name": "Cumulated Rain",      "unit": "mm",   "stationCount": 91 },
    { "name": "Water Level",         "unit": "m",    "stationCount": 101 },
    { "name": "Atmospheric Pressure","unit": "mBar", "stationCount": 36 }
  ]
}
```

**Field notes**
- `name` — pass verbatim (URL-encoded) to the `/latest` and `/trend` endpoints.
- `unit` — display next to the value.
- `stationCount` — how many stations have this element registered; useful to grey out picker options with 0.

Full canonical list of 42 parameter names and units is in **Section 4** below.

---

### 2.2 `GET /api/parameters/{element}/latest` — GeoJSON of all stations

Returns a GeoJSON `FeatureCollection` — one Point feature per station
that has the requested element. Render directly on a Mapbox / Leaflet /
MapLibre map. Every station appears, even silent ones (they come back
with `value: null` and `stateId: null` — classify as "Inactive", see
Section 3).

**Request**
```
GET http://localhost:8090/api/parameters/Air%20Temperature/latest
```

Optional query params:
- `minState=<int>` — filter to stations with alert state ≥ this level. Example: `?minState=70` to show only Pre-alarm + Alarm.
- `earlyFactor=<float>` — apply tightened thresholds (NDMA-side early-warning mode). Example: `?earlyFactor=0.9` shifts upper bounds down and lower bounds up by ~11 %, producing an additional `ourStateId` field per feature. Leave absent for PMD's own classification.

**Response (one feature shown, FC has many)**
```json
{
  "type": "FeatureCollection",
  "features": [
    {
      "type": "Feature",
      "geometry": { "type": "Point", "coordinates": [74.5746, 36.3521] },
      "properties": {
        "stationId":    1234,
        "stationName":  "Arandu_ARG_1",
        "elementId":    5678,
        "element":      "Air Temperature",
        "value":        12.4,
        "unit":         "°C",
        "stateId":      0,
        "stateDescr":   "Normal",
        "lastUpdate":   "2026-12-04T10:30:00.000Z",
        "fetchedAt":    "2026-12-04T10:40:00.000Z",
        "crossedThreshold": null,
        "ourStateId":   null
      }
    }
  ]
}
```

**Field notes for the consuming app**
- `stationId` — opaque integer, keep it; it's the key for the trend endpoint.
- `stationName` — human label for popups and the trend-view title.
- `value` / `unit` — display as `${value} ${unit}`. `value` may be `null` (silent station).
- `stateId` — alert bucket (0–100, discrete). Classify into a colour via the rule in Section 3.
- `lastUpdate` — ISO string; show as "n minutes ago" and use it to mark a station Inactive if older than 48 h.
- `crossedThreshold` — object naming the alarm band the current value falls into (or `null`). Useful for the station detail popup.
- `ourStateId` — only present when `earlyFactor` was passed.

---

### 2.3 `GET /api/parameters/{element}/stations/{stationId}/trend?days=N` — chart + table data

Returns the raw reading time-series for one station + one element.
`days` is 1–365, default 1. The response is ready to plot directly or
drop into a table.

**Request**
```
GET http://localhost:8090/api/parameters/Air%20Temperature/stations/1234/trend?days=7
```

**Response**
```json
{
  "element":   "Air Temperature",
  "stationId": 1234,
  "days":      7,
  "points": [
    { "ts": "2026-11-27T00:00:00.000Z", "value": 8.1 },
    { "ts": "2026-11-27T00:10:00.000Z", "value": 8.2 },
    { "ts": "2026-11-27T00:20:00.000Z", "value": 8.3 }
  ]
}
```

`points` is sorted ascending by `ts`. Readings are raw (no aggregation).

**For a chart.** X-axis = `ts`, Y-axis = `value`. Unit lives on the
`/latest` feature, not in this response — carry it over from the user's
picker selection, or re-hit `/elements` once and keep the `name → unit`
map in memory.

**For a table.** Two columns (`ts`, `value`) are enough. If you want
units in a third column, pull them from `/elements`.

**Picking a window.** The dashboard uses three presets:
- Daily → `days=1`
- Weekly → `days=7`
- Custom → user-entered integer, clamp to 1–365.

---

### 2.4 `GET /api/parameters/station-status` — network-wide totals (optional)

For a header badge showing "N of M stations currently active". Served
from an in-memory warm cache, so it's instant.

**Request**
```
GET http://localhost:8090/api/parameters/station-status
```

**Response**
```json
{
  "totalStations":   300,
  "totalActive":     269,
  "currentActive":   188,
  "windowMinutes":   600
}
```

- `totalStations` — all PMD-registered stations network-wide.
- `totalActive` — reported at least once in PMD's historic window.
- `currentActive` — reported within the last `windowMinutes` (currently 600 = 10 h).

Response may 503 with `Retry-After: 10` for the first few seconds after
the backend boots (cache still warming); poll again.

---

## 3. Alert state → colour (critical for the map)

Every feature from `/latest` carries a `stateId` (0–100 integer). To
render stations the same way the source dashboard does, apply this
classification:

```js
// Pass stateId + lastUpdate; returns the matching state descriptor.
export const ALERT_STATES = {
  normal:    { label: 'Normal',    color: '#22c55e' },  // green-500
  warning:   { label: 'Warning',   color: '#facc15' },  // yellow-400
  prealarm:  { label: 'Pre-alarm', color: '#f97316' },  // orange-500
  alarm:     { label: 'Alarm',     color: '#dc2626' },  // red-600
  error:     { label: 'Error',     color: '#6b7280' },  // gray-500
  inactive:  { label: 'Inactive',  color: '#9ca3af' },  // gray-400
};

const INACTIVE_THRESHOLD_MS = 48 * 60 * 60 * 1000;  // 48 hours

export function classifyState(stateId, lastUpdate) {
  // 1. Stale or missing timestamp → Inactive (regardless of stateId)
  if (!lastUpdate) return ALERT_STATES.inactive;
  const t = new Date(lastUpdate).getTime();
  if (!Number.isFinite(t) || Date.now() - t > INACTIVE_THRESHOLD_MS) {
    return ALERT_STATES.inactive;
  }
  // 2. Missing / non-numeric stateId → Inactive
  if (stateId == null || !Number.isFinite(Number(stateId))) {
    return ALERT_STATES.inactive;
  }
  // 3. Bucket by numeric stateId
  const s = Number(stateId);
  if (s === 0)             return ALERT_STATES.normal;
  if (s === 20)            return ALERT_STATES.error;
  if (s >= 40 && s < 70)   return ALERT_STATES.warning;
  if (s >= 70 && s < 90)   return ALERT_STATES.prealarm;
  if (s >= 90)             return ALERT_STATES.alarm;
  return ALERT_STATES.inactive;
}
```

**Rendering rule.** Colour each map Point with `classifyState(stateId,
lastUpdate).color`. For a legend, iterate `ALERT_STATES` in the order
shown above.

---

## 4. Canonical parameter list (42 elements)

Pass each `name` verbatim (URL-encoded) in place of `{element}` in
Sections 2.2 and 2.3. The receiving app should call `/elements` on
startup to get this live — the table below is a snapshot for reference
only.

| Name | Unit | Approx station count |
|---|---|---:|
| Air Temperature | °C | 90 |
| Air Temperature Hukseflux | °C | 16 |
| Air Temperature THS | °C | 17 |
| Alarm Button | — | 45 |
| Atmospheric Pressure | mBar | 36 |
| Battery Current | A | 251 |
| Battery Voltage | V | 251 |
| Compact GAS State | — | 45 |
| Cumulated Rain | mm | 91 |
| Cumulative Flow | m³/s | 34 |
| Depth | m | 1 |
| Direct Solar Radiation IR | W/m² | 16 |
| Direct Solar Radiation SR | W/m² | 16 |
| Discharge Area | m² | 34 |
| Gust Wind Direction | ° | 36 |
| Gust Wind Speed | m/s | 36 |
| Inclination | ° | 1 |
| Index Flow Speed | m/s | 34 |
| Instantaneous Flow | m³/s | 37 |
| Mean Flow Rate | m/s | 34 |
| Quality of the Measure Snow | cm | 18 |
| Rain Intensity | mm/h | 107 |
| Received Signal Strength | dBm | 1 |
| Reflected Solar Radiation IR | W/m² | 16 |
| Reflected Solar Radiation SR | W/m² | 16 |
| Relative Humidity | % | 90 |
| Relative Humidity THS | % | 17 |
| Scalar Wind Direction | ° | 36 |
| Scalar Wind Speed | m/s | 35 |
| Snow Level | cm | 35 |
| Solar Radiation | W/m² | 20 |
| Total Rain | mm | 15 |
| TotalRain | mm | 1 |
| Vectorial Wind Direction | ° | 36 |
| Vectorial Wind Speed | m/s | 35 |
| Water Level | m | 101 |
| Water Level Rate 10m | m | 1 |
| Water Level Var 10m | cm/s | 1 |
| Water Level Var 30min | m | 1 |
| Water Temperature | °C | 66 |
| Wind Direction | ° | 36 |
| Wind Speed | m/s | 36 |

---

## 5. End-to-end integration pattern

### 5.1 Plain fetch (vanilla JS / React / any framework)

```js
const API_BASE = 'http://localhost:8090';   // or http://172.18.0.15:8090

// -- Step 1: discover parameters (call once on app load) --------------------
async function fetchElements() {
  const r = await fetch(`${API_BASE}/api/parameters/elements`);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  const { elements } = await r.json();
  return elements;   // [{ name, unit, stationCount }]
}

// -- Step 2: get the GeoJSON FC for the picked parameter --------------------
async function fetchStationsForParameter(elementName) {
  const url = `${API_BASE}/api/parameters/${encodeURIComponent(elementName)}/latest`;
  const r = await fetch(url);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return await r.json();   // GeoJSON FeatureCollection
}

// -- Step 3: get the trend for a clicked station ----------------------------
async function fetchTrend(elementName, stationId, days = 7) {
  const url = `${API_BASE}/api/parameters/${encodeURIComponent(elementName)}`
            + `/stations/${stationId}/trend?days=${days}`;
  const r = await fetch(url);
  if (!r.ok) throw new Error(`HTTP ${r.status}`);
  return await r.json();   // { element, stationId, days, points: [{ts, value}] }
}
```

### 5.2 Wiring to a map + chart

```js
// On parameter pick
const fc = await fetchStationsForParameter(picked);
map.getSource('stations').setData(fc);

// On station click (Mapbox pattern — adapt to your map lib)
map.on('click', 'stations-layer', async (e) => {
  const props = e.features[0].properties;
  const trend = await fetchTrend(picked, props.stationId, 7);
  renderChart(trend.points, props.unit);        // X=ts, Y=value
  renderTable(trend.points);                    // two columns: ts, value
});
```

### 5.3 Rendering a station Point (colour from state)

```js
function pointStyleFor(feature) {
  const { stateId, lastUpdate } = feature.properties;
  const state = classifyState(stateId, lastUpdate);
  return { color: state.color, label: state.label };
}
```

---

## 6. Constraints the consuming app needs to know

- **Data freshness is 10 minutes.** A cron on the source backend fetches from PMD on that cadence. Polling the API faster than every ~5 minutes just returns the same numbers. If the consuming app wants a "live" badge, use `lastUpdate` on each feature and show relative age; don't try to out-poll the cron.
- **Silent stations stay in the FeatureCollection.** They come back with `value: null` and `stateId: null`. Classify them as Inactive and render in gray — do NOT drop them from the map (operators need to see which stations are offline).
- **48 h = Inactive.** A station whose `lastUpdate` is older than 48 hours is considered Inactive regardless of the `stateId` PMD stamped on it. This is enforced in `classifyState()` above; don't override it in the consuming app without a reason.
- **`stationId` is stable but opaque.** Same ID across all parameters that station reports — safe to use as a React key or map feature id. The upstream source for the ID is PMD's Datascape v3 API.
- **Response size.** The largest `/latest` FeatureCollection (`Battery Voltage` with 251 features) is under 100 KB uncompressed. No pagination is needed.
- **Date format.** All timestamps are ISO 8601 with a `Z` suffix (UTC). The consuming app is responsible for converting to local time for display.
- **No WebSocket / SSE push.** Updates are poll-only. Suggested cadence: refetch `/latest` every 5–10 minutes while the tab is visible, pause when hidden.

---

## 7. Troubleshooting checklist (for the receiving agent)

| Symptom | First thing to check |
|---|---|
| CORS error in the browser console | The backend is not reachable at `API_BASE` at all — verify the host + port with `curl`. CORS is enabled network-wide. |
| 404 on `/api/parameters/.../latest` | Element name is misspelled or wrong casing. Hit `/elements` and copy a name verbatim. Spaces must be `%20`. |
| 404 on `/trend` | `stationId` isn't a feature from the matching element's `/latest` call. Different elements have different station rosters. |
| `features: []` on a known-good element | The parameter exists but no stations currently report it. Check `stationCount` in `/elements`. |
| 503 on `/station-status` with `Retry-After` | Warm cache hasn't landed its first refresh yet. Wait 10 s and try again. |
| Every station is gray on the map | `classifyState()` is receiving `null` / undefined `lastUpdate` — check the feature path. Or the cron hasn't run (verify `/status`). |
| Timestamps show the wrong hour | `ts` values are UTC; convert to local time on display. |

---

## 8. Source references (for anyone extending this)

In the source codebase:

- Router: `server/routes/parameters.js`
- Classification logic: `src/config/alertStates.js`
- Station fetcher (reference React implementation): `src/contexts/ParameterContext.jsx`
- Example map renderer: `src/components/dashboard/MapPanel.jsx` (`applyStationLayers` pattern)
- Example trend chart: `src/components/dashboard/ChartsRow.jsx` (`PmdTrendPanel` component)

The consuming app does not need to copy that code; the four endpoints
above plus the `classifyState()` snippet are sufficient to reproduce the
feature.
