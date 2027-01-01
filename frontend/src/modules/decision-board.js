// decision-board.js
// NCOP Decision Board — an operations window that answers, for every district:
// which need attention, for what, how many people, how soon, and how sure.
//
// Data: GET /api/decision-board/ (decision_board.py). The server puts every hazard
// (forecast rain / snow / heat / wind, landslide and snow-slide chance, air
// pollution, Flood Watch, Food Watch, PMD warnings) on one 0-4 ladder; the
// browser only filters, ranks and draws. Nothing is fetched until the board is
// opened; it refreshes every 10 minutes while open.
//
// Map: a choropleth of the ranking on NCOP's own district boundary vector tiles
// (no extra GeoJSON download). The district name is promoted to the feature id and
// each district's level is set as feature-state, so a redraw only touches the
// districts whose level changed (no paint expression rebuilt). It exists only while
// the board is open (and its "Show on map" switch is on) and is removed when the
// board closes. Hovering a table row outlines the district on the map and the other
// way round; clicking a district opens its card. A legend with counts sits on the
// map; the map can show the worst level over the window or one chosen day.
// Ladder colours are data colours and are never themed.
//
// Lanes: slow-moving hazards (doc.lanes, e.g. food security) are "background":
// off by default in the ranking and map, always listed in a district's card.
// "beta" entries (low-confidence gridded fills) are marked and never counted in
// people totals.

import { exportBoardReport, watchScope, reportScope, scopeSentence, REPORT_KINDS, REPORT_FORMATS } from "./board-reports.js";
import { boundaryTileUrl } from "./boundary-tiles.js";
import { createWeatherFx } from "./weather-effects.js";
import { osmRoadSpec } from "./road-layers.js";

const API = `${window.location.origin}/api/decision-board/`;
const MODAL_ID = "decisionBoardModal";
const BTN_ID = "decisionBoardToggle";
const SRC_ID = "decision-board-districts";
const FILL_ID = "decision-board-fill";
const LINE_ID = "decision-board-line";
// Slow enough to read a line as it passes; a wall screen is watched, not scanned. The lap time
// is derived from this, so a long list takes longer rather than moving faster.
const AUTOSCROLL_PX_S = 16;
const AUTOSCROLL_MIN_S = 18;
const AUTOSCROLL_TARGET = { situation: ".db-list", outlook: ".db-ol", inbox: ".db-ibs.ev" };
// The inbox runs its event list, not the whole tab: the warnings above it and the method
// below are there to be read standing still, and a wall display scrolling an explanation
// past the room is worse than one that holds it.

const LEGEND_ID = "decisionBoardLegend";
// Hazard susceptibility: THREE sources at most, whatever is turned on - one for the national
// road lines (shared by every hazard, each feature carrying its own colour), and one image source
// for each of the two zone overlays. Separate from the choropleth above so neither can clear the
// other, and never added until an operator asks.
const SUS_SRC = "decision-board-sus";
const SUS_GROUND_ID = "decision-board-sus-ground";   // static: release ground along the road
const SUS_ROAD_ID = "decision-board-sus-road";       // this day's road class
const SUS_AV_ID = "decision-board-sus-av";           // this day's screening advisory on the road
const SUS_ZONE_SRC = "decision-board-sus-zone";      // this day's hazard on the ground (image)
const SUS_ZONE_ID = "decision-board-sus-zone-lyr";
const SUS_GZONE_SRC = "decision-board-sus-ground-zone";   // the ground itself (image)
// Every OTHER road. The national table names 11,363 km; OpenStreetMap holds 613,023 km, and six
// fog-prone districts (Bhakkar, Layyah, Mianwali, Narowal, Sialkot, Khushab) carry no national
// road at all. NCOP keeps no local-road geometry - osm_roads.py stores kilometres per pixel, not
// lines - so the network is drawn from the same OpenFreeMap vector tiles the sidebar layer uses,
// straight to the browser, for the viewport only. It costs NCOP no payload and no memory.
const SUS_OSM_SRC = "decision-board-sus-osm";
const SUS_OSM_CASE_ID = "decision-board-sus-osm-casing";
const SUS_OSM_ID = "decision-board-sus-osm-road";
const SUS_OSM_UNPAVED_ID = "decision-board-sus-osm-unpaved";
const SUS_GZONE_ID = "decision-board-sus-ground-zone-lyr";
// River flood swaths. These are NOT NCOP geometry: they are the same 20 published extent layers
// the sidebar draws, from GeoServer's hydrological_global workspace, requested as vector tiles
// straight by the browser for the viewport only. The board adds nothing to the payload for them
// and never holds a polygon in memory. Ids are prefixed so they can coexist with the sidebar's.
const SUS_RIV_PRE = "decision-board-sus-river-";
// Where the published swath geometry actually stops in GWC. See #susRiver.
const RIVER_MAX_ZOOM = 16;
const SUS_LEGEND_ID = "decisionBoardSusLegend";
const LEGEND_HOST_ID = "decisionBoardLegends";
// The hazards that have a susceptibility answer, and what each offers. Snow, rain and cold
// deliberately have no zone: how much snow or rain falls, and what form it arrives in, is a
// forecast field over the whole district, not a property of particular ground, and drawing it as
// a zone would claim something the data does not say.
//
// Water and ice were modelled and quoted as knock-on effects long before they were drawn. An
// operator who picked Heavy rain or Cold had to go and tick Landslides to see what the day did to
// the road, which is a thing nobody discovers. Neither costs a fetch: the rain lane reads the same
// ecmwf_total_precip report the landslide lane reads, and the ice lane reads the ecmwf_precip_type
// report the board's precipitation-form lane already holds.
const SUS_HAZARDS = {
  snow: { road: "Snow on roads" },
  avalanche: { road: "Snow slides on roads", zone: "Snow-slide zones", ground: "The slide ground" },
  landslide: { road: "Landslides on roads", zone: "Landslide zones", ground: "The slope classes" },
  fog: { road: "Low visibility on roads", zone: "Low-visibility zones" },
  rain: { road: "Water over roads" },
  cold: { road: "Ice on roads" },
  // Rivers have no "road" toggle and no forecast day: NCOP cannot rate a stretch of road against
  // a flood (no flood depth along the network), and a swath belongs to the river, not to Tuesday.
  flood: { zone: "River flood swaths" },
};
const SUS_TIPS = {
  "snow:road": "The national network through this district, coloured by what this day's snow implies for it, plus every other road from OpenStreetMap drawn underneath",
  "avalanche:road": "Where three days of new snow reach a critical load on release ground beside the road, plus every other road from OpenStreetMap drawn underneath",
  "avalanche:zone": "The whole district: where new snow has reached a critical load on release ground",
  "avalanche:ground": "The ground itself — release terrain, whatever the weather is doing",
  "landslide:road": "The national network coloured by this day's rain, with the landslide advisory beside it, plus every other road from OpenStreetMap drawn underneath",
  "landslide:zone": "The whole district: where rain over 1–3 days has crossed the threshold on ground that slides",
  "landslide:ground": "The slope classes themselves — gentle, moderate, steep — whatever the weather is doing",
  "fog:road": "The national network coloured by the fog level in each road point's own forecast cell, plus every other road from OpenStreetMap drawn underneath",
  "fog:zone": "The whole district: where dawn air is saturated and the column stable enough for fog",
  "rain:road": "The national network through this district, coloured by what this day's rain implies for it - wet, water on the road, cut - plus every other road from OpenStreetMap drawn underneath",
  "cold:road": "The national network coloured by the form the precipitation reaches the road as, from wet through slushy to an ice glaze, plus every other road from OpenStreetMap drawn underneath",
  "flood:zone": "The published river flood envelopes that reach this district — high, medium and low flood magnitude — and everything inside each one. A susceptibility map, not a forecast of today",
};
// Screening-advisory colours, and the dashed release-ground colour. Hazard colours are DATA
// colours in NCOP: these are the district report's own, so the board and the PDF agree.
const SUS_ADV_COLORS = ["#64748b", "#f2c12e", "#d7301f"];
const SUS_GROUND_COLOR = "#f2c12e";
// Fallback order for the exposure table when the server does not send one.
const SUS_EXPOSURE = [
  ["population", "people"], ["settlements", "settlements"], ["built_up_km2", "km² built up"],
  ["roads_km", "km of road, all of it"], ["roads_unpaved_km", "km known to be unpaved"],
  ["highways_km", "km national highway"], ["motorways_km", "km motorway"],
  ["bridges", "road bridges"], ["schools", "schools"], ["health", "health centres"],
  ["airports", "airports"], ["rail_stations", "railway stations"], ["seaports", "seaports"],
];
const SRC_LAYER = "district_boundary";
// Hazards that get a weather animation inside the district, and what it looks
// like. Only the atmospheric ones: an animation over a landslide, flood or GLOF
// district would imply something the data does not say. Decoration only - the
// density follows the ladder level, never the millimetres on the card.
const FX_KINDS = {
  rain: "rain", storm: "storm", snow: "snow", wind: "wind",
  fog: "fog", air: "air", cold: "cold",
};
// When a district is flagged for more than one of them at the same level, this decides
// which single effect it gets. One effect per district, never three stacked: the point
// is to read the district at a glance, not to render the weather.
const FX_ORDER = ["storm", "snow", "rain", "wind", "fog", "air", "cold"];
// PMD names its own warning elements, and those names are the only thing that says WHICH
// hazard a PMD warning is about: "gale", "fog/visibility", "rainstorm", "dust storm", and
// the ten others the sidebar's own filter lists. Without this the whole PMD lane animated as
// nothing at all, because its hazard key is "pmd" and there is no such weather.
//
// Matched on substring, in this order, because the names overlap: "dust storm" must be read
// as dust and not as a storm, and "snowstorm" as snow. Where two patterns could both match,
// the earlier one wins, so the specific ones are listed above the general ones.
//
// Heatwave, flood and anything unrecognised return null deliberately: there is no honest
// shimmer for heat and a river flood is not weather falling out of the sky. Those warnings
// still rank, still colour the district and still appear on the card - they just do not move.
const PMD_FX_PATTERNS = [
  ["fog", "fog"], ["visibility", "fog"], ["haze", "fog"], ["mist", "fog"],
  ["dust", "air"], ["sand", "air"], ["smog", "air"],
  ["snow", "snow"], ["blizzard", "snow"],
  ["cold", "cold"], ["frost", "cold"],
  ["gale", "wind"], ["wind", "wind"],
  ["thunder", "storm"], ["convect", "storm"], ["lightning", "storm"], ["hail", "storm"],
  ["rain", "rain"], ["torrential", "rain"],
];
const PMD_FX = (el) => {
  const t = String(el || "").toLowerCase();
  for (const [pat, kind] of PMD_FX_PATTERNS) if (t.includes(pat)) return kind;
  return null;
};
// Read at addSource time, so a host elected earlier in this session is used straight away
// rather than after a round of failed tiles. See boundary-tiles.js.
const DISTRICT_TILES = () => boundaryTileUrl("district_boundary");
const DISTRICT_BOUNDS = [60.7795, 23.7445, 79.3996, 37.1575];   // = GCOP_TILE_BOUNDS.district_boundary
const REFRESH_MS = 10 * 60 * 1000;
// How far ahead the ranking may look. The last two were added once the board's horizon was
// widened to what ECMWF actually publishes (15 days) and each hazard was given a measured
// level horizon - see decision_board.HAZARD_HORIZON. Past a hazard's horizon its forecast is
// still drawn, but it no longer ranks a district, so a 15-day window does NOT mean every
// hazard speaks for 15 days.
// Two KINDS of window, deliberately side by side.
//
// The day windows (0, 2, 6, ...) are CALENDAR days in PKT: "Today" is this calendar date,
// however much of it is left. At 23:00 that is one hour of information, which is not what a
// duty officer on shift is asking for.
//
// The hour windows are ROLLING from this moment. 24/48/72 h is the standard operational
// triplet: the WMO Manual on the GDPFS (WMO-No. 485, Appendix I-4) defines the SHORT RANGE as
// beyond 12 h and up to 72 h, with the medium range beyond 72 h and up to 240 h - so the
// three hour windows cover exactly the short range and the 7/10/15-day windows cover the
// medium and extended ranges.
//
// Reading order is Today, then the three hour windows, then the day windows, so the list runs
// from the shortest span to the longest however it is measured. Note that "24 hours" and
// "Today" are NOT the same question and both are offered on purpose: at 23:00 today has an
// hour left in it, while 24 hours still reaches a whole day ahead.
//
// A rolling window is resolved to a span of days by #applyWin, because every hazard the board
// carries is bucketed by day. See the honest limit recorded there.
const DOW3 = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const WINDOW_HOURS = [24, 48, 72];
const WINDOWS = [[0, "Today"],
                 ...WINDOW_HOURS.map((h) => [`h${h}`, `${h} hours`]),
                 [2, "3 days"], [6, "7 days"], [9, "10 days"], [14, "15 days"]];
// The largest calendar day on offer, read from the table rather than from its last entry: the
// order here is a presentation choice and a rolling entry's value is a STRING ("h24"), so
// Math.min against a reordered last element would quietly yield NaN.
const WIN_MAX_DAY = Math.max(...WINDOWS.map(([v]) => (typeof v === "number" ? v : 0)));
const LEAD_DECAY = (d) => (d <= 0 ? 1 : d <= 2 ? 0.85 : 0.6);
// District risk classes (MHVRA, INFORM thresholds): data colours, never themed.
const RISK_CLASSES = ["Very low", "Low", "Medium", "High", "Very high"];
// One colour per forecast centre. These are chart series colours, not hazard colours, so
// they are allowed to be chosen here - the hazard and level palettes are never themed and
// never redefined (see RISK_COLORS below and doc.colors from the server).
const MG_COLORS = ["#2563eb", "#dc2626", "#059669", "#d97706", "#7c3aed", "#0891b2"];
// Dash patterns for the second-model curves, so three lines stay apart for a reader who
// cannot tell the colours apart.
const MODEL_DASH = ["2.4 1.6", "0.9 1.1", "4 1.2 1 1.2"];

// 16-point compass, for saying where the wind comes from in words rather than in degrees.
const COMPASS_PTS = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
  "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"];
const COMPASS_WORDS = ["north", "north-north-east", "north-east", "east-north-east", "east",
  "east-south-east", "south-east", "south-south-east", "south", "south-south-west",
  "south-west", "west-south-west", "west", "west-north-west", "north-west", "north-north-west"];
const COMPASS = (deg) => COMPASS_PTS[Math.round((((Number(deg) % 360) + 360) % 360) / 22.5) % 16];
const COMPASS_WORD = (deg) => COMPASS_WORDS[Math.round((((Number(deg) % 360) + 360) % 360) / 22.5) % 16];

const RISK_COLORS = ["#d9f0d3", "#a6dba0", "#fee08b", "#f46d43", "#a50026"];
// The verb phrase joining a hazard to its districts, mirroring board_outlook.LEAD exactly.
// "Landslides is expected in" is not English and a PMD warning is not "expected", it is in force.
// tests_board_outlook.py reads this object out of this file and fails if it drifts from Python.
const OL_LEAD = {
  rain: "is expected in", snow: "is expected in", heat: "is expected in",
  cold: "is expected in", wind: "is expected in", storm: "are expected in",
  landslide: "are likely in", avalanche: "are possible in", air: "is expected in",
  fog: "is expected in", fire: "is raised in", flood: "are expected along the rivers in",
  glof: "are a risk in", food: "is flagged in", drought: "conditions continue in",
  pmd: "is in force for",
};

const CONF_WORD = (c) => (c >= 0.85 ? "High" : c >= 0.7 ? "Medium" : "Low");
// Drag + resize, matching the Weather Report panel (weather-report-control.js).
// MIN_W is 420, not that panel's 460, because this board's list pane folds away
// below 480 and the card alone reads fine at 420.
const MIN_W = 420, MIN_H = 280, EDGE = 8;
const RESIZE_GRIP = `<div class="db-resize" data-db-resize title="Drag to resize" aria-label="Resize">
  <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
    <path d="M14 6 L6 14 M14 10 L10 14" stroke="currentColor" stroke-width="1.6" fill="none" stroke-linecap="round"/>
  </svg></div>`;
// Relative luminance of a CSS colour, used only to decide whether the OS should
// draw native <select> popups with its light or its dark palette.
function lumOf(css) {
  const m = String(css).match(/-?\d*\.?\d+/g);
  if (!m) return null;
  let r, g, b;
  if (String(css).trim().startsWith("#")) {
    const h = String(css).trim().slice(1);
    const v = h.length === 3 ? h.split("").map((c) => c + c).join("") : h;
    const n = parseInt(v.slice(0, 6), 16);
    if (!Number.isFinite(n)) return null;
    [r, g, b] = [n >> 16, (n >> 8) & 255, n & 255];
  } else {
    if (m.length < 3) return null;
    [r, g, b] = m.slice(0, 3).map(Number);
  }
  return (0.299 * r + 0.587 * g + 0.114 * b) / 255;
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
function people(n) {
  if (n == null) return "–";
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)} M`;
  if (n >= 1e3) return `${Math.round(n / 1e3).toLocaleString("en-GB")} k`;
  return String(Math.round(n));
}
// Infrastructure inside the affected area, as the backend sent it (doc.infra_labels names each class).
// The wet bulb on a heat card. A SECOND reading of the same forecast, never a level: the two
// published human limits disagree (31 degC measured, 35 degC theoretical), so the card says
// where the number sits between them and refuses to pick one. The dry-heat case is the one
// that matters most in Pakistan and is the easiest to read backwards - at a given wet bulb,
// dry air means a much higher air temperature and a much heavier radiant load, so the limit
// there is LOWER, not higher. See district_reports.WETBULB_NOTE.
function wetBulbLine(e, wb) {
  if (e.wb == null || !wb) return "";
  const [lo, hi] = wb.band || [31, 35];
  let where;
  if (e.wb >= hi) {
    where = `at or past ${hi} \u00b0C, the theoretical limit of human adaptability`;
  } else if (e.wb >= lo) {
    where = `inside the ${lo}\u2013${hi} \u00b0C band where the published limits disagree`;
  } else {
    where = `below the ${lo} \u00b0C humid limit \u2014 but in DRY heat the measured limit is lower still, about 25\u201328 \u00b0C`;
  }
  return `<div class="db-hzwb" title="${esc(wb.note || "")}"><b>Wet-bulb ${e.wb.toFixed(1)} \u00b0C</b> \u2014 ${esc(where)}. <small>The heat index says how hot the air feels; this says whether a body can shed heat at all. No level is assigned from it.</small></div>`;
}

// The satellite-observed water reading on a river-flood row.
//
// Drawn with the level words deliberately absent. This is an OBSERVATION of how much unusually
// wet land radar saw, and nothing maps square kilometres onto the ladder - so it carries no
// colour from doc.colors and no band name, only the number, the window it covers, and what it
// cannot see. Same treatment as the wet bulb above, for the same reason.
function observedWaterLine(e) {
  const w = e.water_obs;
  if (!w) return "";
  const km = Math.round(w.km2).toLocaleString();
  const seen = w.observed_km2 != null
    ? ` <small>Radar covered ${Math.round(w.observed_km2).toLocaleString()} km&sup2; of this district in that window.</small>`
    : "";
  const old = w.stale ? " <b>(reading is old)</b>" : "";
  return `<div class="db-hzwater"><b>Water seen from orbit: about ${km} km&sup2; unusually wet</b>${old}. <small>${esc(w.text)}</small>${seen}</div>`;
}

function infraLine(e, labels) {
  if (!e.x || !labels) return "";
  const parts = Object.keys(labels)
    .filter((k) => e.x[k] != null)
    .map((k) => `<b>${esc(num(e.x[k]))}</b> ${esc(labels[k])}`);
  return parts.length ? `<div class="db-infra"><span>In the affected area</span>${parts.join(" · ")}</div>` : "";
}
function num(n) {
  if (n == null) return "–";
  if (n >= 1e4) return Math.round(n).toLocaleString("en-GB");
  return String(Math.round(n * 10) / 10);
}
const whenTxt = (d) => (d == null ? "now" : d <= 0 ? "today" : d === 1 ? "tomorrow" : `in ${d} days`);
function textOn(hex) {
  const n = parseInt(String(hex).slice(1), 16);
  return (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255 > 0.6 ? "#111" : "#fff";
}
function ago(iso) {
  const t = Date.parse(iso || "");
  if (!t) return "";
  const m = Math.max(0, Math.round((Date.now() - t) / 60000));
  return m < 60 ? `${m} min ago` : m < 2880 ? `${Math.round(m / 60)} h ago` : `${Math.round(m / 1440)} days ago`;
}

export class DecisionBoardControl {
  #map;
  #fx = null;                   // the weather animation over the districts; see weather-effects.js
  #el = null;
  #doc = null;
  // hazards starts EMPTY and nothing is ranked, counted or coloured on the map
  // until the operator picks. It used to be filled with every non-background
  // key on first open, so the board answered a question nobody had asked and
  // painted all 163 districts before anyone chose what they were looking for.
  // chips starts open, because with nothing selected the chooser IS the board.
  #playTimer = null;                   // the day player's own interval; see #player()
  #hourly = null;
  #hourIdxCache = null;              // the 3-hourly series, fetched only for a rolling window
  #lastDayCache = null;              // hazard -> the furthest day it actually has an entry on
  #hourState = "idle";
  #ui = { win: 2, winH: null, mapStep: null, method: "worst", hazards: new Set(), chips: true, province: "", q: "", tab: "situation", sel: null, mapOn: true, mapDay: "win", fx: false, dq: "", dsel: "", rptFmt: "pdf", inboxHome: false, playMs: 1200, pmdEl: new Set(),
    // Hands-free reading for a wall screen. Off by default, so nothing moves unless it is
    // asked for - which is also what anyone who has set "reduce motion" needs.
    auto: { situation: false, outlook: false, inbox: false } };
  #tick = { el: null };   // the one panel currently wrapped as a marquee, so it can be unwrapped
  #rows = [];
  // The multi-centre meteogram, one district at a time. Never part of the board document:
  // six centres x six variables x fifteen days for 163 districts would be megabytes on a
  // payload re-fetched every ten minutes, and would exhaust the forecast service's whole
  // daily allowance in a single refresh.
  #mg = new Map();            // district name -> doc
  #mgState = new Map();       // district name -> "loading" | "failed" | "quota"
  #mgReason = new Map();      // district name -> why there is no curve, in plain words
  #mgPlay = false;
  #timer = null;
  #loading = false;
  #mapClick = null;
  #mapMove = null;
  #mapLeave = null;
  #styleReload = null;
  #states = new Map();          // district name -> level currently set as feature-state
  #hover = null;                // district name outlined on the map
  #prog = null;                 // the build's task list while it runs
  #progTimer = null;
  #teh = null;                  // tehsil profiles, fetched once on first drill-down
  #tehState = "idle";           // idle | loading | ready | failed
  #tehOpen = new Set();         // districts whose drill-down is expanded
  // Road susceptibility, one district-day at a time, and only once asked for.
  #sus = new Map();             // "district|day" -> doc
  #susState = new Map();        // "district|day" -> "loading" | "failed" | "preparing"
  #susOn = {};                  // "<hazard>:<road|zone|ground>" -> true; every one off by default
  #susPick = null;              // the stretch last clicked on the map
  #susRivKeys = [];             // the flood-extent layers currently added, so they can come off
  #susWhy = new Map();          // "district|day|hazard" -> why it is unavailable, in words
  #susClick = null;             // the map handler, so it can be taken off again
  #susMove = null;
  #susLeave = null;

  constructor(map) {
    this.#map = map;
    // A console probe for the susceptibility chain; see #susDiag.
    if (typeof window !== "undefined") window.__ncopSusDiag = () => this.#susDiag();
    this.#render();
  }

  // ---------------------------------------------------------------- shell
  #render() {
    const mapEl = document.getElementById("map");
    if (!mapEl) return;
    const wrap = document.createElement("div");
    wrap.className = "custom-decision-board-control";
    wrap.innerHTML = `<button id="${BTN_ID}" class="custom-decision-board-btn" type="button" title="Decision Board — which districts need attention" aria-label="Decision Board">
        <i data-lucide="layout-dashboard"></i></button>`;
    mapEl.appendChild(wrap);
    const el = document.createElement("div");
    el.id = MODAL_ID;
    el.className = "decision-board";
    el.style.display = "none";
    el.setAttribute("role", "dialog");
    el.setAttribute("aria-label", "Decision Board");
    mapEl.appendChild(el);
    this.#el = el;
    document.getElementById(BTN_ID).addEventListener("click", () => (this.#isOpen() ? this.close() : this.open()));
    el.addEventListener("click", (e) => this.#onClick(e));
    this.#attachDragAndResize(el);
    window.addEventListener("resize", () => this.#syncFrame());
    el.addEventListener("change", (e) => this.#onChange(e));
    el.addEventListener("mouseover", (e) => {
      const row = e.target.closest?.("[data-db-row]");
      if (this.#ui.mapOn && this.#map?.getLayer?.(FILL_ID)) this.#setHover(row ? row.dataset.dbRow : null);
    });
    el.addEventListener("mouseleave", () => { if (this.#map?.getLayer?.(FILL_ID)) this.#setHover(null); });
    el.addEventListener("input", (e) => {
      // Dragging the day slider recolours the map as it moves, and takes the wheel from
      // the player: a scrub that fought a running animation would be unusable.
      if (e.target?.dataset?.dbUi === "playday") { this.#playPause(); this.#posSet(Number(e.target.value), true); return; }
      if (e.target?.dataset?.dbUi === "q") { this.#ui.q = e.target.value; clearTimeout(this._qt); this._qt = setTimeout(() => this.#draw(), 150); }
      // The District view's own search. It picks a district outright as soon as what has been
      // typed matches exactly one, so the common case needs no second click.
      if (e.target?.dataset?.dbUi === "dq") {
        this.#ui.dq = e.target.value;
        const hits = this.#districtMatches(e.target.value);
        if (hits.length === 1) this.#ui.dsel = hits[0].name;
        clearTimeout(this._dqt); this._dqt = setTimeout(() => this.#draw(), 150);
      }
    });
    // Another rail panel opening hides this one (dashboard mutual exclusion sets display:none): clean up the map too.
    new MutationObserver(() => { if (!this.#isOpen()) this.#teardown(); }).observe(el, { attributes: true, attributeFilter: ["style"] });
    window.lucide?.createIcons?.();
    window.ncopDecisionBoard = this;
  }

  #isOpen() { return this.#el && this.#el.style.display !== "none"; }

  open() {
    if (!this.#el) return;
    this.#el.style.display = "flex";
    document.getElementById(BTN_ID)?.classList.add("active-decision-board");
    if (!this.#doc) this.#el.innerHTML = this.#loadingHtml();
    this.#load();
    clearInterval(this.#timer);
    this.#timer = setInterval(() => this.#load(true), REFRESH_MS);
  }

  close() {
    if (!this.#el) return;
    this.#el.style.display = "none";
    this.#teardown();
  }

  #teardown() {
    this.#playStop(false);               // a hidden board must not keep stepping the map
    clearInterval(this.#timer);
    clearTimeout(this._soon);
    this.#stopScroll();                  // a closed panel must not keep a doubled list behind it
    this.#watchProgress(false);
    this.#timer = null;
    document.getElementById(BTN_ID)?.classList.remove("active-decision-board");
    this.#removeMapLayer();
  }

  // ---------------------------------------------------------------- data
  async #load(quiet = false) {
    if (this.#loading) return;
    this.#loading = true;
    const started = Date.now();
    try {
      for (;;) {
        // no-cache: always ask the server, which answers 304 (no body) while the board is unchanged (ETag).
        const r = await fetch(API, { credentials: "same-origin", cache: "no-cache" });
        if (r.status === 200) { this.#doc = await r.json(); break; }
        if (r.status !== 202 || Date.now() - started > 240000) {
          let d = "";
          try { d = (await r.json()).detail || ""; } catch { /* not JSON */ }
          throw new Error(d || `HTTP ${r.status}`);
        }
        if (!quiet && !this.#doc) this.#el.innerHTML = this.#loadingHtml("Bringing the sources together for every district… (first open after a restart can take a minute)");
        this.#watchProgress(true);
        await new Promise((res) => setTimeout(res, 8000));
        if (!this.#isOpen()) return;
      }
      if (this.#isOpen()) this.#drawAll();
      // A board already on screen that is being rebuilt shows the task list in the header strip.
      this.#watchProgress(!!this.#doc.refreshing);
      // Some sources still being prepared (e.g. just after a server restart): look again in ~75 s, not 10 min.
      clearTimeout(this._soon);
      if (this.#doc.sources.some((s) => s.state === "preparing")) this._soon = setTimeout(() => this.#isOpen() && this.#load(true), 75000);
    } catch (e) {
      console.warn("[decision-board]", e);
      if (!this.#doc && this.#isOpen()) {
        this.#el.innerHTML = `${this.#header()}${RESIZE_GRIP}<div class="db-empty"><h4>The board could not be prepared</h4><p>${esc(e.message)}. It is retried automatically every 10 minutes while the board is open.</p></div>`;
      }
    } finally {
      this.#loading = false;
    }
  }

  // ================================================================
  //  Drag + resize — same contract as WeatherReportControl
  //  (#attachDragAndResize, weather-report-control.js).
  //   * the header row is the handle; its buttons and the tab strip opt out,
  //     otherwise pointer capture swallows the click they were meant to get
  //   * #pin() converts the dock's anchored right/bottom offsets into explicit
  //     left/top/width/height before the first move, so nothing afterwards is
  //     fighting those offsets
  //   * move/up listeners exist only for the duration of the gesture
  //   * the board is not in dashboard.js's RAIL_PANEL_BUTTON_MAP, so unlike the
  //     weather panel it needs no opt-out from rail anchoring
  // ================================================================
  #attachDragAndResize(el) {
    const setPx = (k, v) => el.style.setProperty(k, v, "important");
    const pin = () => {
      const r = el.getBoundingClientRect();
      const host = el.offsetParent?.getBoundingClientRect?.() || { left: 0, top: 0 };
      setPx("left", `${Math.round(r.left - host.left)}px`);
      setPx("top", `${Math.round(r.top - host.top)}px`);
      setPx("right", "auto");
      setPx("bottom", "auto");
      setPx("width", `${Math.round(r.width)}px`);
      setPx("height", `${Math.round(r.height)}px`);
      el.dataset.dbUserPositioned = "true";
      return { l: Math.round(r.left - host.left), t: Math.round(r.top - host.top), w: Math.round(r.width), h: Math.round(r.height) };
    };
    const run = (handle, e, cls, onMove) => {
      el.classList.add(cls);
      try { handle.setPointerCapture(e.pointerId); } catch { /* no capture: the gesture still works */ }
      const up = () => {
        el.classList.remove(cls);
        try { handle.releasePointerCapture(e.pointerId); } catch { /* already released */ }
        handle.removeEventListener("pointermove", onMove);
        handle.removeEventListener("pointerup", up);
        handle.removeEventListener("pointercancel", up);
        this.#syncFrame();
      };
      handle.addEventListener("pointermove", onMove);
      handle.addEventListener("pointerup", up);
      handle.addEventListener("pointercancel", up);
    };

    el.addEventListener("pointerdown", (e) => {
      if (e.button !== undefined && e.button !== 0) return;

      const grip = e.target.closest?.("[data-db-resize]");
      if (grip) {
        const s0 = pin();
        const x0 = e.clientX, y0 = e.clientY;
        run(grip, e, "is-resizing", (ev) => {
          const maxW = window.innerWidth - s0.l - EDGE, maxH = window.innerHeight - s0.t - EDGE;
          setPx("width", `${Math.round(Math.max(MIN_W, Math.min(maxW, s0.w + ev.clientX - x0)))}px`);
          setPx("height", `${Math.round(Math.max(MIN_H, Math.min(maxH, s0.h + ev.clientY - y0)))}px`);
          this.#syncFrame();
        });
        e.preventDefault(); e.stopPropagation();
        return;
      }

      const head = e.target.closest?.(".db-head");
      if (!head) return;
      if (e.target.closest?.("button, input, select, label, a")) return;
      const s0 = pin();
      const x0 = e.clientX, y0 = e.clientY;
      run(head, e, "is-dragging", (ev) => {
        const w = el.offsetWidth, h = el.offsetHeight;
        setPx("left", `${Math.round(Math.max(EDGE, Math.min(window.innerWidth - w - EDGE, s0.l + ev.clientX - x0)))}px`);
        setPx("top", `${Math.round(Math.max(EDGE, Math.min(window.innerHeight - h - EDGE, s0.t + ev.clientY - y0)))}px`);
      });
      e.preventDefault();
    });
  }

  /** Back to the docked default: drop everything the gesture pinned. */
  #resetFrame() {
    ["left", "top", "right", "bottom", "width", "height"].forEach((k) => this.#el.style.removeProperty(k));
    delete this.#el.dataset.dbUserPositioned;
    this.#syncFrame();
  }

  /** Two things that depend on the frame rather than on the data:
   *  width breakpoints, so the inside re-proportions instead of overflowing,
   *  and the colour-scheme hint the OS needs to draw native dropdown popups. */
  #syncFrame() {
    const el = this.#el;
    if (!el) return;
    const w = el.getBoundingClientRect().width;
    // Scaled with the type. These breakpoints are about whether the CONTENT fits, so when
    // every font grew by 2px they had to grow with it, or a dock the reader never touched
    // would silently change layout underneath them.
    el.dataset.dbW = w < 436 ? "narrow" : w < 890 ? "mid" : "wide";
    el.dataset.dbFold = w < 480 ? "1" : "0";
    // Derived, not guessed from the theme's name: NCOP has fourteen themes and
    // the day/night flag does not track light/dark reliably (NCOP Day is dark).
    const cs = getComputedStyle(el);
    const lum = lumOf(cs.getPropertyValue("--popup-bg-solid").trim())
      ?? (1 - (lumOf(cs.getPropertyValue("--text-primary").trim()) ?? 1));
    el.style.setProperty("--db-scheme", lum > 0.5 ? "light" : "dark");
  }

  // ---------------------------------------------------------------- tehsils
  // 578 static records, so they are NOT in the board document (which is polled
  // every ten minutes): they come from their own endpoint, once, on the first
  // drill-down, and are kept for the life of the page.
  // The 3-hourly series for the rolling windows. Fetched ONLY when one is picked: it is
  // about 260 kB and costs the server ~10 s of Earth Engine, and most sessions never leave
  // the calendar windows. Cached on the server per run, so a second window costs nothing.
  async #loadHourly() {
    if (this.#hourState === "loading" || this.#hourState === "ready") return;
    this.#hourState = "loading";
    try {
      const r = await fetch(`${API}hourly/`, { credentials: "same-origin" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      this.#hourly = await r.json();
      this.#hourState = "ready";
    } catch (e) {
      console.warn("[decision-board] hourly", e);
      this.#hourState = "failed";
    }
    if (this.#isOpen()) this.#draw();
  }

  async #loadTehsils() {
    if (this.#tehState === "loading" || this.#tehState === "ready") return;
    this.#tehState = "loading";
    try {
      const r = await fetch(`${API}tehsils/`, { credentials: "same-origin" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      this.#teh = await r.json();
      this.#tehState = "ready";
    } catch (e) {
      console.warn("[decision-board] tehsils", e);
      this.#tehState = "failed";
    }
    if (this.#isOpen()) this.#draw();
  }

  /** Every centre's own week for ONE district, fetched the first time that district is opened. */
  async #loadMeteogram(name) {
    if (!name || this.#mg.has(name) || this.#mgState.get(name) === "loading") return;
    this.#mgState.set(name, "loading");
    try {
      const r = await fetch(`${API}meteogram/?district=${encodeURIComponent(name)}`,
                            { credentials: "same-origin" });
      if (!r.ok) {
        // The one expected failure is the point service's free daily allowance running out, which
        // is not an error in NCOP and must not read like one in the console. The reason travels in
        // the body, so the card can say what happened instead of showing "HTTP 503".
        let why = null;
        try { why = await r.json(); } catch { /* not JSON: keep the status */ }
        this.#mgReason.set(name, why?.detail || `The other forecast centres could not be reached (HTTP ${r.status}).`);
        this.#mgState.set(name, why?.state === "quota" ? "quota" : "failed");
        if (why?.state !== "quota") console.warn("[decision-board] meteogram", name, why || r.status);
        if (this.#isOpen()) this.#draw();
        return;
      }
      this.#mg.set(name, await r.json());
      this.#mgState.delete(name);
      this.#mgReason.delete(name);
    } catch (e) {
      console.warn("[decision-board] meteogram", name, e);
      this.#mgReason.set(name, "The other forecast centres could not be reached.");
      this.#mgState.set(name, "failed");
    }
    if (this.#isOpen()) this.#draw();
  }

  /** Who and what is in each tehsil of this district. Static exposure, never a forecast. */
  #tehsilBlock(d) {
    const open = this.#tehOpen.has(d.name);
    const head = (extra = "") => `<details class="db-teh"${open ? " open" : ""}>
      <summary data-db-teh="${esc(d.name)}">Tehsils in ${esc(d.name)}${extra}</summary>`;
    if (!open) return `${head()}</details>`;
    if (this.#tehState === "loading" || this.#tehState === "idle") return `${head()}<p class="db-note">Loading…</p></details>`;
    if (this.#tehState === "failed") return `${head()}<p class="db-note">Tehsil boundaries are not available right now.</p></details>`;
    const list = (this.#teh?.tehsils || {})[d.name] || [];
    if (!list.length) return `${head()}<p class="db-note">No tehsil boundary covers this district.</p></details>`;
    const labels = this.#teh.labels || {};
    const EXTRA = ["built_up_km2", "settlements", "roads_km", "schools", "health"];
    const rows = list.map((t) => {
      const bits = EXTRA.filter((k) => t[k] != null).map((k) => `<b>${esc(num(t[k]))}</b> ${esc(labels[k] || k)}`);
      return `<li>
        <div class="db-tname">${esc(t.name)}${t.tiny ? ` <em title="Smaller than one 2.7 km grid cell: no figures can be given for it">too small to measure</em>` : ""}</div>
        <div class="db-tmeta">${t.population ? `<b>${people(t.population)}</b> people${t.share != null ? ` · ${t.share}% of the district` : ""}` : "no population measured"}${bits.length ? ` · ${bits.join(" · ")}` : ""}</div>
      </li>`;
    }).join("");
    const cov = (this.#teh.coverage || {})[d.name];
    return `${head(` (${list.length})`)}
      <ul class="db-tlist">${rows}</ul>
      ${cov != null ? `<p class="db-note">The tehsil boundaries cover ${cov}% of this district's people; the two boundary layers do not nest exactly here.</p>` : ""}
      <p class="db-note">${esc(this.#teh.note || "")}</p></details>`;
  }

  #lane(h) { return (this.#doc?.lanes || {})[h]; }

  /** Does this hazard count towards the ranking and the map?
   *  Exactly what the operator has ticked, and nothing else. Background lanes
   *  (slow, static sources such as food security) are still always listed in a
   *  district's card whether or not their chip is on — that is what makes them
   *  background rather than hidden. */
  #hzOn(h) { return this.#ui.hazards.has(h); }

  /** Which segment button is lit: a rolling window is "h24", a calendar one is its day span. */
  #winValue() { return this.#ui.winH ? `h${this.#ui.winH}` : this.#ui.win; }

  /** Hours elapsed in the PKT day, as a fraction. The board's day indices are PKT calendar
   *  days (see decision_board._today), so a rolling window has to be measured from the same
   *  clock or it would select the wrong days twice a day. */
  /** Now, shifted so the ordinary local getters read Pakistan wall-clock. UTC+5, no DST. */
  #pktNow() { const n = new Date(); return new Date(n.getTime() + (n.getTimezoneOffset() + 300) * 60000); }

  #pktHour() { const pkt = this.#pktNow(); return pkt.getHours() + pkt.getMinutes() / 60; }

  /** What the weather sheet would be right now. The Weekly button follows the timescale: with
   *  a rolling window selected the same sheet is a 24, 48 or 72-hour outlook over the days
   *  that window touches, so the button says so and the report matches what is on screen. */
  #watchScope() {
    const ui = this.#ui;
    if (!ui.winH) return watchScope(null);
    const from = Date.now();            // a true epoch: board-reports applies Pakistan time itself
    return watchScope({ hours: ui.winH, days: ui.win + 1, from, to: from + ui.winH * 3600e3 });
  }

  /** Why the weather sheet is what it is, in the words the button carries. */
  #watchTip(s) {
    return s.hours
      ? `${s.hours}-hour weather outlook \u2014 the Weekly Weather Watch in the same format, over the ${s.days} forecast day${s.days === 1 ? "" : "s"} the next ${s.hours} hours touch. Meteorological parameters only. Pick a calendar window for the full week.`
      : REPORT_KINDS.weekly.title;
  }

  /** Turn a rolling hour window into the span of day buckets it touches.
   *
   *  Day k covers [24k, 24k+24) hours from midnight today; the window covers [t, t+H). They
   *  overlap when 24k < t+H, so the last day needed is ceil((t + H) / 24) - 1. At midnight a
   *  24 h window is today alone; at 10:00 it is today and tomorrow, which is correct - there
   *  genuinely is weather within 24 hours if tomorrow morning is bad.
   *
   *  THE HONEST LIMIT, and it is stated on the control itself: every hazard on this board is
   *  bucketed by DAY, because that is what the daily aggregates are (ECMWF total precipitation
   *  is acc(b)-acc(a) over a whole day, the gust is the day's peak, cold is the day's minimum).
   *  So a rolling window can say "a day at this level overlaps the next 24 hours". It cannot
   *  say "this level occurs inside the next 24 hours" - the part of the day that earned the
   *  level may fall outside the window. Including the day is the safe direction for a warning
   *  board: it can read early, never late.
   *
   *  Re-run on every draw, so the window follows the clock and corrects itself over midnight.
   */
  #applyWin() {
    const h = this.#ui.winH;
    if (!h) return;
    this.#ui.win = Math.max(0, Math.min(WIN_MAX_DAY, Math.ceil((this.#pktHour() + h) / 24) - 1));
    // The span can SHRINK as well as grow: crossing midnight takes a 24 h window from two
    // days back to one. A map day left outside the window would then colour a day the board
    // is no longer ranking, so it is pulled back here rather than only on the click path.
    const k = Number(this.#ui.mapDay);
    if (Number.isFinite(k) && k > this.#ui.win) this.#ui.mapDay = "win";
  }

  /** The window in words, for the badge, the legend and the report. */
  #winLabel() {
    if (this.#ui.winH) return `next ${this.#ui.winH} hours`;
    return (WINDOWS.find(([v]) => v === this.#ui.win)?.[1] || "").toLowerCase();
  }

  /** What a window that reaches past the medium-range mark actually covers.
   *
   *  Measured on the live document: between the 7-day and 15-day windows only COLD gains any
   *  district (92 -> 123 at Watch or above), and the Warning+ total does not move at all. The
   *  reason is the per-hazard level horizons the server already publishes - rain stops at day
   *  9, snow, storm, avalanche and air at day 6 - so a 15-day window is a cold-and-heat window
   *  wearing a general label. Saying so costs nothing: the caps are already in the document,
   *  no extra request, no extra compute. Silence here would let an operator read an empty
   *  stretch of days as "nothing expected" when it is really "nothing forecast this far".
   */
  #winNote() {
    const doc = this.#doc, hz = doc.horizon || {}, per = hz.per_hazard || {};
    const win = this.#ui.win;
    const picked = Object.keys(doc.hazards || {}).filter((k) => this.#hzOn(k));
    if (!picked.length) return "";
    // For a hazard whose source sets its own horizon (`horizon.own`) the published cap is
    // only "NCOP does not cap this one" - 14 for every one of them - so it says nothing about
    // where the source actually ends. Fog is the case that matters: it is published as 14 and
    // hazard_fog computes five days, so a 15-day window used to pass over it in silence, which
    // is precisely the reading this note exists to prevent. Measured off the document instead.
    const own = new Set(hz.own || []);
    const cap = (k) => (own.has(k) ? this.#lastDay(k) : per[k] == null ? (hz.default ?? 6) : per[k]);
    // A hazard is "short" when its last forecast day falls INSIDE the window: the window is
    // asking for days it has nothing to say about. Naming the ones that STOP is the useful
    // half - with every hazard picked, fourteen of eighteen reach day 14 and listing those
    // says nothing, while the four that stop at day 6 are what an operator needs to know.
    //
    // A lane that sits ENTIRELY on day 0 is left out, and so is one with no entry at all.
    // Measured: drought, food insecurity and seawater intrusion carry exactly one day-0 entry
    // each, because they are standing assessments and not forecasts that ran out, and the
    // quiet lanes (earthquake, river flood, coastal, GLOF, tsunami) carry none. Including them
    // put "food insecurity, drought and seawater in the delta stop at day 1" at the head of
    // every note three days or longer, under a tail that promises "later days repeat the last
    // day forecast" - which is not what a monthly drought assessment is. A note nobody finishes
    // reading warns nobody, so the constant clause is dropped and the lanes that genuinely
    // stop keep the space.
    const short = picked.filter((k) => cap(k) >= 1 && cap(k) < win);
    if (!short.length) return "";
    if (short.length === picked.length && picked.length > 1) {
      return `every hazard picked stops before day ${win + 1} – the later days repeat each one's last forecast day`;
    }
    // Grouped by the day they stop, because they do not all stop together: snow, storm,
    // avalanche and air end at day 6, rain, wind and landslide at day 9.
    const byCap = new Map();
    for (const k of short) {
      const c = cap(k);
      if (!byCap.has(c)) byCap.set(c, []);
      byCap.get(c).push(String(doc.hazards[k]).toLowerCase());
    }
    const parts = [...byCap.entries()].sort((a, b) => a[0] - b[0]).map(([c, names]) => {
      const txt = names.length > 3 ? `${names.slice(0, 3).join(", ")} +${names.length - 3} more`
        : names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`
          : names[0];
      return `${txt} stop${names.length > 1 ? "" : "s"} at day ${c + 1}`;
    });
    return `${parts.join("; ")} – later days repeat the last day forecast`;
  }

  /** Is this ENTRY in play? #hzOn answers for a whole lane; PMD is thirteen different hazards
   *  sharing one lane, so it also has to be asked which of them. An empty set means all of
   *  them, which is what "PMD warning" meant before there was any way to narrow it. */
  #eOn(e) {
    if (!this.#hzOn(e.h)) return false;
    if (e.h !== "pmd" || !this.#ui.pmdEl.size) return true;
    return this.#ui.pmdEl.has(String(e.el || ""));
  }

  /** The PMD elements actually in force today, commonest first, with how many district-days
   *  each covers. Read off the document rather than from a fixed list: PMD issues gales all
   *  winter and heatwaves all summer, and a filter offering empty categories is noise. */
  #pmdElements() {
    const n = new Map();
    for (const d of (this.#doc?.districts || [])) {
      for (const e of d.hazards) {
        if (e.h !== "pmd") continue;
        const k = String(e.el || "");
        if (k) n.set(k, (n.get(k) || 0) + 1);
      }
    }
    return [...n.entries()].sort((a, b) => b[1] - a[1]);
  }

  /** Nothing picked yet: there is no ranking to draw and nothing to colour. */
  #nothingPicked() { return this.#ui.hazards.size === 0; }

  /** Source states, by id, as the last build reported them. */
  #srcState() {
    if (!this._srcMap || this._srcDoc !== this.#doc) {
      this._srcDoc = this.#doc;
      this._srcMap = new Map((this.#doc?.sources || []).map((x) => [x.id, x.state]));
    }
    return this._srcMap;
  }

  /** Can this hazard be computed yet?
   *
   *  doc.hazard_sources[h] is a list of ALTERNATIVE groups; a group is a list of
   *  sources that must ALL be ready (thunderstorms needs the CAPE doc and the
   *  rain doc together). The hazard is ready if any one group is.
   *
   *  A hazard with no declared sources is treated as ready rather than silently
   *  disabled — a missing mapping must not take a working chip off the board.
   *  Returns { ready, waiting: [source labels] }. */
  #hzReady(h) {
    const groups = (this.#doc?.hazard_sources || {})[h];
    if (!groups || !groups.length) return { ready: true, waiting: [] };
    const state = this.#srcState();
    const bad = new Set(this.#doc.not_ready_states || ["preparing", "unavailable"]);
    const blocked = (id) => bad.has(state.get(id));
    if (groups.some((g) => !g.some(blocked))) return { ready: true, waiting: [] };
    // Nothing can produce it: name every source it is waiting on, once.
    const labels = new Map((this.#doc.sources || []).map((x) => [x.id, x.label]));
    const waiting = [...new Set(groups.flat().filter(blocked))].map((id) => labels.get(id) || id);
    return { ready: false, waiting };
  }


  // ---------------------------------------------------------------- ranking
  #compute() {
    const doc = this.#doc, ui = this.#ui;
    const maxPop = Math.max(1, ...doc.districts.map((d) => d.population || 0));
    const q = ui.q.trim().toLowerCase();
    const rows = doc.districts.map((d) => {
      const hz = d.hazards.filter((e) => this.#eOn(e) && (e.day ?? 0) <= ui.win);
      const best = new Map();                         // per hazard: highest level, then soonest
      for (const e of hz) {
        const b = best.get(e.h);
        if (!b || e.lvl > b.lvl || (e.lvl === b.lvl && (e.day ?? 0) < (b.day ?? 0))) best.set(e.h, e);
      }
      const per = [...best.values()].sort((a, b) => b.lvl - a.lvl || (a.day ?? 0) - (b.day ?? 0));
      const worst = per.length ? per[0].lvl : 0;
      const top = per.filter((e) => e.lvl === worst);
      const conf = top.length ? top.reduce((s, e) => s + e.conf, 0) / top.length : 1;
      // People figures are per hazard: people in the part of the district at Advisory or worse for that hazard.
      // Largest across hazards (not the sum) so nobody is counted twice.
      // Beta (low-confidence) entries never count towards people figures.
      const counted = per.filter((e) => e.people != null && !e.beta);
      const exposed = Math.max(0, ...counted.filter((e) => e.lvl >= 2).map((e) => e.people));
      const exposedWarn = Math.max(0, ...counted.filter((e) => e.lvl >= 3).map((e) => e.people));
      const lead = top.length ? Math.min(...top.map((e) => e.day ?? 0)) : null;
      // Priority index: s(h) = (L/4)^2 x confidence x lead decay; combined like independent chances; x exposure
      const parts = per.map((e) => ({ e, s: (e.lvl / 4) ** 2 * e.conf * LEAD_DECAY(e.day ?? 0) }));
      const hazard = 1 - parts.reduce((p, x) => p * (1 - x.s), 1);
      const expo = d.population ? 0.6 + (0.4 * Math.log10(d.population)) / Math.log10(maxPop) : 0.6;
      // Vulnerability and lack of coping capacity (MHVRA, 0-10): x0.7 for the most resilient districts up to x1.0
      // for the least, so P stays on 0-100. Districts without a risk profile get the middle value.
      const vf = d.risk && d.risk.v != null && d.risk.lcc != null ? 0.7 + 0.03 * Math.sqrt(d.risk.v * d.risk.lcc) : 0.85;
      return { d, per, worst, nWarn: per.filter((e) => e.lvl >= 3).length, conf, exposed: exposed || null, exposedWarn, lead,
        P: Math.round(100 * hazard * expo * vf), parts, expo, vf, hazard, stale: per.some((e) => e.stale) };
    }).filter((r) => (!ui.province || r.d.province === ui.province) && (!q || r.d.name.toLowerCase().includes(q)));
    if (ui.method === "priority") rows.sort((a, b) => b.P - a.P || b.worst - a.worst);
    else rows.sort((a, b) => b.worst - a.worst || b.nWarn - a.nWarn || (b.exposed || 0) - (a.exposed || 0)
      || (a.lead ?? 9) - (b.lead ?? 9) || b.conf - a.conf || a.d.name.localeCompare(b.d.name));
    this.#rows = rows;
    return rows;
  }

  // ---------------------------------------------------------------- drawing
  #drawAll() {
    this.#el.innerHTML = `${this.#header()}<div class="db-controls"></div><div class="db-body"></div>${RESIZE_GRIP}`;
    this.#draw();
  }

  #draw() {
    if (!this.#doc || !this.#isOpen()) return;
    // A rolling window is measured from NOW, so it is re-resolved here rather than when the
    // button was pressed: a board left open across midnight would otherwise keep yesterday's
    // span, and "next 24 hours" would quietly mean something else by morning.
    this.#applyWin();
    // Both searches redraw on a debounce, and the redraw replaces the markup they
    // live in, so without this the caret jumps out of the box mid-word and the
    // next letter goes nowhere. Remember which control had it and where.
    const act = document.activeElement;
    const keep = act && this.#el.contains(act) && act.dataset?.dbUi
      ? { ui: act.dataset.dbUi, start: act.selectionStart, end: act.selectionEnd } : null;
    const rows = this.#compute();
    const ctl = this.#el.querySelector(".db-controls");
    const body = this.#el.querySelector(".db-body");
    if (!ctl || !body) return this.#drawAll();
    ctl.innerHTML = this.#controls();
    const tab = this.#ui.tab;
    // With no hazard picked there is no ranking to summarise: the counters
    // would read "163 Normal", which is not true — nothing has been assessed.
    // The reference tabs (inbox, sources, literature) do not depend on the
    // selection, so they stay usable.
    const ranked = tab === "situation" || tab === "week" || tab === "outlook" || tab === "provinces";
    body.innerHTML = `${this.#nothingPicked() ? "" : this.#summary(rows)}${this.#tabs()}<div class="db-tab">${
      this.#nothingPicked() && ranked ? this.#pickPrompt()
        : tab === "situation" ? this.#situation(rows) : tab === "week" ? this.#week(rows)
          : tab === "outlook" ? this.#outlook() : tab === "provinces" ? this.#provinces()
          : tab === "inbox" ? this.#inbox()
          : tab === "lit" ? this.#literature()
          : tab === "accuracy" ? this.#accuracy()
          : tab === "district" ? this.#districtView() : this.#method()}</div>`;
    if (keep) {
      const back = this.#el.querySelector(`[data-db-ui="${keep.ui}"]`);
      if (back) {
        back.focus({ preventScroll: true });
        // A search input accepts a caret; a select does not, and setSelectionRange throws on it.
        if (keep.start != null) try { back.setSelectionRange(keep.start, keep.end); } catch { /* not a text field */ }
      }
    }
    this.#syncHeader();        // the header is not rebuilt here, so its live bits are patched
    this.#syncMap();
    this.#syncSus();
    this.#syncFrame();
    this.#syncScroll();        // the markup was just replaced: re-attach to the new element
  }

  /** Shown instead of a ranking until the operator has chosen what to rank by. */
  #pickPrompt() {
    const doc = this.#doc;
    const all = Object.keys(doc.hazards).filter((k) => !this.#lane(k));
    const n = all.filter((k) => this.#hzReady(k).ready).length;
    const waiting = all.length - n;
    return `<div class="db-pick">
      <h4>No hazard selected</h4>
      <p>The board ranks districts by the hazards you choose, so nothing is ranked and nothing is coloured on the map until you pick at least one. Open <b>Hazards</b> above and tick what this shift is watching &mdash; or take ${n === 1 ? "the one that is ready" : `all ${n} that are ready`} at once.</p>
      <p><button type="button" class="db-btn" data-db-act="allhz"${n ? "" : " disabled"}>Select all ${n} ready forecast hazards</button></p>
      ${waiting ? `<p class="db-note">${waiting} more ${waiting === 1 ? "is" : "are"} still being prepared and cannot be picked yet; ${waiting === 1 ? "its chip turns" : "their chips turn"} on automatically once the data is in.</p>` : ""}
      <p class="db-note">Background lanes (slow, static sources such as food security and drought) stay out of the ranking either way, and are always listed in a district's card.</p>
    </div>`;
  }

  #loadingHtml(msg = "Loading the Decision Board…") {
    return `${this.#header()}${RESIZE_GRIP}<div class="db-empty db-loading" role="status" aria-live="polite">
      <div class="db-spin" aria-hidden="true"></div><p>${esc(msg)}</p>
      <div class="db-tasks-wrap">${this.#tasksHtml()}</div></div>`;
  }

  // The board pulls fourteen sources together, so the wait is shown as the task list it is working
  // through rather than one spinner: the room can see WHICH source is slow, and which came back
  // stale or failed. Driven by /api/decision-board/progress/, which only reads process memory.
  #tasksHtml() {
    const p = this.#prog;
    if (!p || !p.tasks?.length) return "";
    const MARK = { wait: "○", run: "◍", done: "✓", warn: "!", fail: "✕" };
    const WORD = { wait: "Waiting", run: "Loading…", done: "Ready", warn: "Ready, needs attention", fail: "Failed" };
    const rows = p.tasks.map((t) => `<tr class="tk-${esc(t.state)}">
        <td class="tk-box"><span class="tk-mark" role="img" aria-label="${esc(WORD[t.state] || t.state)}">${MARK[t.state] || "○"}</span></td>
        <td class="tk-label">${esc(t.label)}${t.detail ? `<small>${esc(t.detail)}</small>` : ""}</td>
        <td class="tk-time">${t.ms == null ? "" : t.ms < 1000 ? `${t.ms} ms` : `${(t.ms / 1000).toFixed(1)} s`}</td>
      </tr>`).join("");
    const pct = p.total ? Math.round((100 * p.done) / p.total) : 0;
    return `<div class="db-tasks">
      <div class="db-taskbar"><i style="width:${pct}%"></i></div>
      <div class="db-taskhead"><b>${p.done} of ${p.total} sources ready</b>${p.elapsed_s != null ? `<span>${p.elapsed_s < 60 ? `${Math.round(p.elapsed_s)} s` : `${Math.floor(p.elapsed_s / 60)} min ${Math.round(p.elapsed_s % 60)} s`} so far</span>` : ""}</div>
      <table class="db-table db-tasktable"><tbody>${rows}</tbody></table></div>`;
  }

  async #pollProgress() {
    try {
      const r = await fetch(`${API}progress/`, { credentials: "same-origin", cache: "no-store" });
      if (!r.ok) return;
      this.#prog = await r.json();
      if (!this.#isOpen()) return;
      // While the first board is still being built the whole panel is the loading view; once a
      // board exists a refresh only repaints the small strip, so the table underneath stays put.
      const wrap = this.#el.querySelector(".db-tasks-wrap");
      if (wrap) wrap.innerHTML = this.#tasksHtml();
      else this.#paintRefreshStrip();
    } catch { /* the board's own poll reports failures; this one stays quiet */ }
  }

  #watchProgress(on) {
    clearInterval(this.#progTimer);
    this.#progTimer = null;
    if (!on) return;
    this.#pollProgress();
    this.#progTimer = setInterval(() => {
      if (!this.#isOpen()) return this.#watchProgress(false);
      this.#pollProgress();
      if (this.#prog && !this.#prog.building && this.#doc) this.#watchProgress(false);
    }, 2000);
  }

  #paintRefreshStrip() {
    const host = this.#el?.querySelector(".db-refreshing");
    if (!host) return;
    const p = this.#prog;
    if (!p?.building) { host.innerHTML = ""; host.classList.remove("on"); return; }
    const run = p.tasks.find((t) => t.state === "run");
    host.classList.add("on");
    host.innerHTML = `<span class="db-spin db-spin--sm" aria-hidden="true"></span>
      <b>Refreshing ${p.done} of ${p.total}</b>${run ? `<span>${esc(run.label)}</span>` : ""}`;
  }

  /** Why the Alert report may or may not be run, in the words the button carries. */
  #alertTip(noPick) {
    if (noPick) return "Pick a hazard first: an alert report is written about one hazard.";
    const sc = this.#alertScope();
    return `${REPORT_KINDS.alert.title}. Uses the hazard and province now selected. `
      + scopeSentence(sc);
  }

  /** "Alert", with the window appended once it is not the board's default week. The SLUG is
   *  used rather than the long label, because this row already carries three buttons and
   *  "15-day alert report" would reflow it; "Alert (15d)" says the same in a third of the
   *  width. The Weekly button next to it relabels itself the same way. */
  #alertLabel() {
    const sc = this.#alertScope();
    return sc.slug === "6d" ? "Alert" : `Alert (${sc.slug})`;
  }

  /** The window an alert sheet would cover if it were made now - the same timescale the board
   *  is showing, rolling or calendar. Kept beside #watchScope so the two cannot drift. */
  #alertScope() {
    const ui = this.#ui;
    const from = Date.now();
    return reportScope({ days: ui.win + 1,
      win: ui.winH ? { hours: ui.winH, days: ui.win + 1, from, to: from + ui.winH * 3600e3 } : null });
  }

  /** The header is rendered ONCE by #drawAll(); #draw() rewrites only the controls and the
   *  body. Anything in the header that depends on the selection therefore has to be patched
   *  in here on every draw. Without this the Alert button kept the state it was born with -
   *  disabled, because nothing is picked when the board opens - and stayed greyed out for the
   *  whole session however many hazards were ticked. */
  #syncHeader() {
    // The window's dates as well: the badge kept the span the board opened on, so "7 days" sat
    // under a title reading "Fri 1 - Sun 3".
    const badge = this.#el?.querySelector(".db-daybadge");
    if (badge) badge.outerHTML = this.#dayBadge();
    const btn = this.#el?.querySelector('[data-db-act="report"][data-kind="alert"]');
    if (btn) {
      const noPick = this.#nothingPicked();
      btn.disabled = noPick;
      btn.toggleAttribute("data-nopick", noPick);
      btn.title = this.#alertTip(noPick);
      // The LABEL carries the window too, and the header is rendered once, so it has to be
      // patched here beside the title or it keeps whichever window the board opened on.
      const lbl = this.#alertLabel();
      if (btn.textContent !== lbl) btn.textContent = lbl;
    }
    // The weather sheet is named for the window, and the window is a control in the BODY, so
    // this button changes without the header being rebuilt. Same trap as the Alert button.
    const wk = this.#el?.querySelector('[data-db-act="report"][data-kind="weekly"]');
    if (wk) {
      const s = this.#watchScope();
      wk.textContent = s.label;
      wk.title = this.#watchTip(s);
    }
  }

  #header() {
    const doc = this.#doc;
    const ui = this.#ui;
    const bad = doc ? doc.sources.filter((s) => s.state !== "ok").length : 0;
    const noPick = doc && this.#nothingPicked() ? " disabled data-nopick" : "";
    return `<div class="db-head">
      <span class="db-grip" aria-hidden="true"><span></span><span></span><span></span></span>
      <div class="db-title"><b>Decision Board</b>${this.#dayBadge()}<span>${doc ? `${esc(ago(doc.generated_at))} · ${doc.districts.length} districts · ${doc.sources.length} sources${bad ? ` · <span class="db-warnchip" title="See Sources & method">${bad} need attention</span>` : ""}` : "Which districts need attention, for what, how many people, how soon"}</span></div>
      <div class="db-head-actions">
        <span class="db-refreshing" role="status" aria-live="polite"></span>
        ${doc ? `<span class="db-export" role="group" aria-label="Reports"><span>Reports</span>
          <select data-db-ui="rptfmt" aria-label="Report format" title="Which format the report comes out in. Word and Web page are fully editable after download; PDF opens the print dialogue.">
            ${REPORT_FORMATS.map(([v, lab, tip]) => `<option value="${v}"${ui.rptFmt === v ? " selected" : ""} title="${esc(tip)}">${esc(lab)}</option>`).join("")}
          </select>
          <button type="button" data-db-act="report" data-kind="advisory" title="${esc(REPORT_KINDS.advisory.title)}">Advisory</button>
          <button type="button" data-db-act="report" data-kind="weekly" title="${esc(this.#watchTip(this.#watchScope()))}">${esc(this.#watchScope().label)}</button>
          <button type="button" data-db-act="report" data-kind="alert"${noPick} title="${esc(this.#alertTip(!!noPick))}">${esc(this.#alertLabel())}</button></span>` : ""}
        <button type="button" data-db-act="refresh" title="Refresh now">↻</button>
        <button type="button" data-db-act="reset" title="Reset size and position" aria-label="Reset size and position">⤢</button>
        <button type="button" data-db-act="close" aria-label="Close" title="Close">×</button>
      </div></div>`;
  }

  #controls() {
    const doc = this.#doc, ui = this.#ui;
    const provs = [...new Set(doc.districts.map((d) => d.province))].sort();
    // data-db-seg names the group so the guided tour can point at it; nothing reads it otherwise.
    const seg = (name, items, cur, tip) => `<div class="db-seg" role="group" data-db-seg="${name}">${items.map(([v, l]) => `<button type="button" data-db-set="${name}" data-v="${v}"${tip ? ` title="${esc(tip(v, l))}"` : ""} class="${String(cur) === String(v) ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`;
    // Two kinds of window share this control, and which kind a button is changes what it
    // means, so each one says so rather than leaving it to be inferred from the label.
    const winTip = (v) => String(v).startsWith("h")
      ? `Rolling: the next ${String(v).slice(1)} hours from NOW, not a calendar day. The WMO short range is 12-72 h (Manual on the GDPFS, WMO-No. 485, Appendix I-4). Every hazard here is bucketed by day, so this selects the forecast days that OVERLAP the window - it reads early, never late.`
      : v === 0 ? "This calendar date in Pakistan time, however much of it is left. At 23:00 that is one hour. For a shift, use a rolling hour window."
      : `${Number(v) + 1} calendar days in Pakistan time, starting today.`;
    // Readiness is PER HAZARD, not a blanket "the board is busy": PMD warnings
    // and food insecurity do not come from ECMWF, so an ECMWF report still
    // being prepared must not take their chips away.
    const chips = Object.entries(doc.hazards).map(([k, l]) => {
      const r = this.#hzReady(k);
      const tip = r.ready
        ? (this.#lane(k) ? "Background: slow-changing source, off by default; always listed in the district card. " : "") + (doc.mappings[k] || "")
        : `Not available yet — waiting on ${r.waiting.join(", ")}. The chip turns on by itself once the data is in.`;
      const on = ui.hazards.has(k);
      // Disabled only when it is OFF and not ready. A hazard already ticked
      // when its source went away must stay clickable, or it cannot be removed.
      return `<button type="button" class="db-hz ${on ? "on" : ""}${this.#lane(k) ? " lane" : ""}${r.ready ? "" : " waiting"}" data-db-hz="${k}"${r.ready || on ? "" : " disabled"} title="${esc(tip)}">${esc(l)}${this.#lane(k) ? " <small>background</small>" : r.ready ? "" : " <small>preparing</small>"}</button>`;
    }).join("");
    const nWaiting = Object.keys(doc.hazards).filter((k) => !this.#hzReady(k).ready).length;
    // The dropdown and the slider must offer the SAME days or choosing one here moves the
    // other to a day it does not have. Where a player exists its reach is the shorter of
    // the window and what the picked hazards actually forecast, and days past that would
    // colour the map off a flat repeat - so the list stops there too, and db-pnote says why.
    const dayMax = this.#playable()?.reach ?? ui.win;
    const days = [["win", "Worst in window"], ["risk", "Risk (MHVRA)"], ...Array.from({ length: dayMax + 1 }, (_, k) => [String(k), k === 0 ? "Today" : k === 1 ? "Tomorrow" : this.#dayLabel(k)])];
    const nFilter = ui.hazards.size;
    return `<div class="db-ctl-row">${seg("win", WINDOWS, this.#winValue(), winTip)}${seg("method", [["worst", "Worst level first"], ["priority", "Priority"]], ui.method)}
        <select data-db-ui="province" aria-label="Province"><option value="">All provinces</option>${provs.map((p) => `<option ${ui.province === p ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>
        <input type="search" data-db-ui="q" placeholder="Find district…" value="${esc(ui.q)}" aria-label="Find district">
        <button type="button" class="db-f ${ui.chips ? "on" : ""}" data-db-act="chips"
          title="${nFilter ? "Choose which hazards drive the ranking and the map" : "No hazard selected: pick one or more to rank districts and colour the map"}"
          aria-expanded="${ui.chips}">Hazards ${nFilter ? `<span class="cnt">${nFilter}</span>` : `<em>none</em>`}</button>
        <label class="db-switch" title="Colour the districts on the map by their level"><input type="checkbox" data-db-ui="map" ${ui.mapOn ? "checked" : ""}> On map</label>
        <label class="db-switch" title="${esc(ui.fx ? (this.#fx?.reason?.() || "Weather is showing inside the districts that have it flagged.") : "Show the weather moving inside the districts that have it flagged. Decoration: it shows which hazard, not how much - the figures on the card are the only amounts.")}"><input type="checkbox" data-db-ui="fx" ${ui.fx ? "checked" : ""} ${ui.mapOn ? "" : "disabled"}> Weather</label>
        <select data-db-ui="mapday" aria-label="Map shows" title="What the map colours show" ${ui.mapOn ? "" : "disabled"}>${days.map(([v, l]) => `<option value="${v}" ${ui.mapDay === v ? "selected" : ""}>Map: ${esc(l)}</option>`).join("")}</select>${(() => { const t = this.#winNote(); return t ? `<span class="db-pnote db-winnote">${esc(t)}</span>` : ""; })()}</div>
      <div class="db-ctl-row db-hzrow${ui.chips ? " open" : ""}">${chips}
        <span class="db-hzacts">${nWaiting ? `<span class="db-hzwait" title="These turn on by themselves once their sources are in">${nWaiting} still preparing</span>` : ""}${nFilter ? `<button type="button" class="db-clr" data-db-act="clearhz">clear</button>` : ""}<button type="button" class="db-clr" data-db-act="allhz">select all forecast hazards</button></span></div>
      ${this.#pmdRow()}${this.#player()}`;
  }

  // ------------------------------------------------------------------ the day player
  // Steps the MAP through the days of the window, so a district ranking can be watched
  // arriving and clearing instead of being read one day at a time off the dropdown.
  //
  // IT OWNS NO DATA. Every frame is the board document already in the browser: the player
  // only moves `#ui.mapDay`, which is exactly what the "Map:" dropdown sets by hand. So it
  // fetches nothing, costs nothing, and can never show a day the board itself would not.
  //
  // WHERE IT APPLIES, AND WHERE IT DOES NOT
  // A player only means something for hazards whose level actually MOVES over the frames it
  // would draw, so a selection of nothing but standing assessments - drought, food insecurity,
  // seawater intrusion, one day-0 entry each - gets NO player, rather than a slider that paints
  // the same map five times and implies a forecast nobody made. The last frame it offers is the
  // furthest the SELECTED hazards may still set a level: playing a snow selection out to day 14
  // would animate ten empty maps.
  //
  // THAT QUESTION IS ASKED TWICE, BECAUSE A WINDOW HAS TWO UNITS.
  //   days  - a hazard NCOP caps by lead (`horizon.capped`) is limited by the server's cap; one
  //           whose source sets its own horizon (`horizon.own`) is limited by where the source
  //           ends, which only the document knows. See #lastDay for why the published cap
  //           cannot answer it, and #hzReach for the split.
  //   hours - the hazard needs a published 3-hourly series, which is board_hourly.LANES and
  //           nothing to do with the lead cap. Fog is the case that separates the two: it sets
  //           its own horizon, so it is NOT capped, yet it has a gate lane and is the hazard
  //           that moves most inside a single night.
  /** Where the player is: a step index in an hour window, a day otherwise. */
  #posGet() {
    if (this.#hourMode()) { const n = Number(this.#ui.mapStep); return Number.isFinite(n) ? n : null; }
    const n = Number(this.#ui.mapDay);
    return Number.isFinite(n) ? n : null;
  }

  /** The last position on offer. */
  #posMax() {
    if (this.#hourMode()) return this.#hourSteps().length - 1;
    return this.#playable()?.reach ?? 0;
  }

  #posSet(v, light = false) {
    if (this.#hourMode() && v !== "win" && v !== "risk") {
      this.#ui.mapStep = Math.max(0, Math.min(this.#posMax(), Number(v)));
      this.#susPick = null;
      this.#syncMap();
      if (light) this.#paintPlayer(); else this.#draw();
      return;
    }
    this.#ui.mapStep = null;
    this.#setMapDay(v, light);
  }

  /** The furthest day hazard `h` actually carries an entry on, read off the document.
   *
   *  `horizon.per_hazard` is a CAP, not a reach. For the hazards whose source sets its own
   *  horizon (`horizon.own`) it is published as HORIZON_DAYS-1 = 14, which means only "NCOP
   *  does not cap this one" - see hazard_horizon() in decision_board.py. Measured on the live
   *  board, 29 Dec 2026: fog carries entries on days 0, 3 and 4 and nothing further, because
   *  hazard_fog computes five days of index and no more. Trusting the published 14 would have
   *  offered a fifteen-day player and animated eleven empty maps, which is the exact failure
   *  the reach exists to prevent. The document already in the browser knows the answer, so it
   *  is measured here instead of guessed.
   *
   *  Returns -1 when the hazard has no entry at all. Province and the PMD type filter are
   *  honoured, because the player's strip is drawn under the same filters.
   */
  #lastDay(h) {
    const key = `${this.#ui.province}|${[...this.#ui.pmdEl].sort().join(",")}`;
    if (this.#lastDayCache?.doc !== this.#doc || this.#lastDayCache.key !== key) {
      const m = new Map();
      for (const d of this.#doc?.districts || []) {
        if (this.#ui.province && d.province !== this.#ui.province) continue;
        for (const e of d.hazards) {
          if (e.h === "pmd" && this.#ui.pmdEl.size && !this.#ui.pmdEl.has(String(e.el || ""))) continue;
          const k = e.day ?? 0;
          if (k > (m.get(e.h) ?? -1)) m.set(e.h, k);
        }
      }
      // One walk of 163 districts per document and per filter, not per frame: #playable() is
      // asked once a frame while the player runs, and #posMax() on every drag of the slider.
      this.#lastDayCache = { doc: this.#doc, key, m };
    }
    return this.#lastDayCache.m.get(h) ?? -1;
  }

  /** How far a single picked hazard may still move the map, inside the window as it stands. */
  #hzReach(h, capped, per, def) {
    // A capped hazard keeps the server's own answer: the cap is a deliberate policy decision
    // and can be SHORTER than the data (EXTENDED_MIN_LEVEL drops bottom-rung entries past the
    // medium range), so measuring it here would quietly overrule decision_board.py.
    if (capped.has(h)) return Math.min(this.#ui.win, per[h] ?? def);
    // Everything else is limited by its own source, and the document is where that shows.
    return Math.min(this.#ui.win, this.#lastDay(h));
  }

  #playable() {
    const doc = this.#doc, ui = this.#ui;
    if (!doc || !ui.mapOn || this.#nothingPicked()) return null;
    const hz = doc.horizon || {};
    const capped = new Set(hz.capped || []);
    const per = hz.per_hazard || {};
    const def = hz.default ?? 6;
    // An hour window is played over the 3-hourly steps, so its range is the series', not the
    // week's - and a 24 h window has eight steps to walk where it had one day.
    //
    // WHAT MAKES A HAZARD PLAYABLE HERE IS NOT `capped`. In an hour window the question is
    // whether the server publishes a sub-daily series for the lane, and board_hourly.LANES is
    // the list of those. Fog is the case that separates the two: it sets its own horizon, so
    // it is NOT in horizon.capped, yet it has a 3-hourly gate lane - and it is the hazard that
    // moves most within a night (measured 28 Dec 2026: raised 18:00Z-03:00Z, zero through every
    // daytime step). #hourLevelAt was already stepping fog correctly; only this gate was
    // hiding the player a fog-only selection should have had.
    if (this.#hourMode()) {
      const fine = this.#hourSplit().fine;
      const chosen = [...new Set([...fine, ...[...ui.hazards].filter((h) => capped.has(h))])];
      if (!chosen.length) return null;
      return { reach: this.#hourSteps().length - 1, chosen, hour: true };
    }
    if (ui.win < 1) return null;
    // A DAY player only means something for hazards whose level actually moves from day to
    // day, which is why a reach of 0 contributes nothing: drought, food security and seawater
    // intrusion carry a single day-0 entry each (measured), so a selection of nothing but
    // those still gets no player rather than a slider that paints the same map five times.
    const reaches = [...ui.hazards].map((h) => [h, this.#hzReach(h, capped, per, def)]);
    const chosen = reaches.filter(([, r]) => r >= 1).map(([h]) => h);
    if (!chosen.length) return null;
    const reach = Math.max(...reaches.map(([, r]) => r));
    return reach >= 1 ? { reach, chosen } : null;
  }

  // ------------------------------------------------- the rolling window, three hours at a time
  // A DAY IS THE WRONG UNIT INSIDE AN HOUR WINDOW. "Next 24 hours" spans one or two day
  // buckets, so a day player steps it once or twice and shows almost nothing moving. For the
  // rolling windows the board walks a 3-hourly series instead (board_hourly.py).
  //
  // THREE HOURS IS THE MODEL'S OWN STEP, not a preference. ECMWF publishes the open IFS at
  // steps 0-144 by 3, then by 6, so every rolling window here sits inside the 3-hourly part.
  // An hourly slider would have to interpolate between published steps and would draw a curve
  // ECMWF never issued.
  //
  // NOT EVERY LANE HAS ONE. Only the lanes the server publishes a sub-daily series for move
  // every three hours; the rest keep the level of the day the step falls in, because nothing
  // sub-daily is published for them and repeating a day's level every three hours would look
  // like a finer forecast than there is. #hourNote() says which is which on screen.
  #hourMode() { return !!(this.#ui.winH && this.#hourly && this.#hourSteps().length > 1); }

  /** The published steps that fall inside the window as it stands NOW, with their PKT labels. */
  #hourSteps() {
    const H = this.#hourly;
    if (!H || !this.#ui.winH) return [];
    const now = Date.now(), end = now + this.#ui.winH * 3600e3;
    const out = [];
    (H.steps || []).forEach((st, i) => {
      const t = Date.parse(st.time);
      if (Number.isFinite(t) && t > now && t <= end) out.push({ i, h: st.h, t });
    });
    return out;
  }

  /** A step's clock time in Pakistan. UTC+5 with no daylight saving, so plain arithmetic. */
  #hourLabel(t, withDay = true) {
    const d = new Date(t + 5 * 3600e3), h = d.getUTCHours();
    const clock = `${((h + 11) % 12) + 1}${h < 12 ? "am" : "pm"}`;
    return withDay ? `${DOW3[d.getUTCDay()]} ${clock}` : clock;
  }

  /** Which of the picked hazards actually move every three hours, and which do not. */
  #hourSplit() {
    const lanes = this.#hourly?.lanes || {};
    const picked = [...this.#ui.hazards];
    return { fine: picked.filter((h) => lanes[h]), daily: picked.filter((h) => !lanes[h]) };
  }

  #hourNote() {
    const { fine, daily } = this.#hourSplit();
    if (!fine.length) return "";
    const nm = (h) => (this.#doc.hazards?.[h] || h).toLowerCase();
    const verb = (n, s_, p_) => (n === 1 ? s_ : p_);
    const a = `${fine.map(nm).join(", ")} ${verb(fine.length, "moves", "move")} every 3 hours`;
    if (!daily.length) return `${a}.`;
    return `${a}; ${daily.map(nm).join(", ")} ${verb(daily.length, "holds", "hold")} the day's level - nothing sub-daily is published for ${verb(daily.length, "it", "them")}`;
  }

  #dayName(k) {
    return k === 0 ? "Today" : k === 1 ? "Tomorrow" : this.#dayLabel(k);
  }

  // The worst level anywhere, and how many districts are at Warning or worse, for each day
  // of the player's range - drawn under the slider so the shape of the week is visible
  // before it is played. Same filters as everything else on the board.
  #dayLevels(reach) {
    const dists = (this.#doc.districts || []).filter((d) => !this.#ui.province || d.province === this.#ui.province);
    return Array.from({ length: reach + 1 }, (_, k) => {
      let worst = 0, n = 0;
      dists.forEach((d) => {
        const lv = Math.max(0, ...d.hazards.filter((e) => this.#eOn(e) && (e.day ?? 0) === k).map((e) => e.lvl));
        if (lv > worst) worst = lv;
        if (lv >= 3) n += 1;
      });
      return { k, worst, n };
    });
  }

  /** PMD's own hazard types, as a second row under the chips.
   *
   *  "PMD warning" is not one hazard. It is PMD's whole warning service on a single chip -
   *  gales, fog, rainstorms, cold waves, dust storms and the rest - and with 544 warnings in
   *  force on a winter day the 408 gales simply drown the other two. One chip could turn the
   *  lane on or off and nothing in between, so an operator watching fog had no way to stop
   *  looking at wind. The sidebar's own PMD layer has had this filter all along; the board
   *  had not.
   *
   *  Nothing ticked means all of them, so the chip behaves exactly as it used to until the
   *  row is touched. The counts are district-days, which is what the ranking counts too. */
  #pmdRow() {
    if (!this.#hzOn("pmd")) return "";
    const els = this.#pmdElements();
    if (!els.length) return "";
    const picked = this.#ui.pmdEl;
    const chips = els.map(([el, n]) => {
      const on = picked.has(el);
      return `<button type="button" class="db-hz db-pmdel${on ? " on" : ""}" data-db-act="pmdel" data-v="${esc(el)}"
        aria-pressed="${on}" title="${esc(`PMD ${el} warnings: ${n} district-day${n === 1 ? "" : "s"} in force. Tick to show only the types you choose; with none ticked the lane shows all of them.`)}"
        >${esc(el)} <small>${n}</small></button>`;
    }).join("");
    return `<div class="db-ctl-row db-pmdrow"><span class="db-lab">PMD types</span>${chips}${
      picked.size ? `<button type="button" class="db-clr" data-db-act="pmdelclear">show all types</button>` : ""}</div>`;
  }

  /** District name -> its row in the hourly series. The series travels with its own district
   *  list, so the two are matched by NAME and a change of order on either side cannot
   *  silently shift every level by one district. */
  #hourIdx() {
    if (this.#hourIdxCache?.doc === this.#hourly) return this.#hourIdxCache.map;
    const map = new Map((this.#hourly?.districts || []).map((n, i) => [n, i]));
    this.#hourIdxCache = { doc: this.#hourly, map };
    return map;
  }

  /** The PKT calendar-day offset a wall-clock instant falls in, counted from the board's own
   *  `today` - which is how every hazard on the board is bucketed. */
  #dayOfTime(t) {
    const d = new Date(t + 5 * 3600e3);          // PKT, no daylight saving
    const iso = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")}`;
    const base = Date.parse(`${this.#doc.today}T00:00:00Z`);
    return Math.max(0, Math.round((Date.parse(`${iso}T00:00:00Z`) - base) / 86400000));
  }

  /** Level per district at one 3-hourly step.
   *
   *  The lanes with a sub-daily series are read AT the step. Every other picked lane keeps the
   *  level of the day the step falls in - that is the honest reading, because nothing
   *  sub-daily is published for them, and it keeps drought, dust, river flood and the rest on
   *  the map inside an hour window instead of dropping them. */
  #hourLevelAt(si) {
    const H = this.#hourly, out = new Map(), idx = this.#hourIdx();
    const fine = this.#hourSplit().fine.filter((h) => this.#hzOn(h));
    const dayK = this.#dayOfTime(Date.parse(H.steps[si].time));
    for (const d of this.#doc.districts) {
      let lv = 0;
      const r = idx.get(d.name);
      if (r != null) {
        for (const h of fine) {
          const v = H.lanes[h]?.levels?.[si]?.[r] || 0;
          if (v > lv) lv = v;
        }
      }
      for (const e of d.hazards) {
        if (H.lanes[e.h]) continue;              // already read, and at a finer step
        if (this.#eOn(e) && (e.day ?? 0) === dayK && e.lvl > lv) lv = e.lvl;
      }
      out.set(d.name, lv);
    }
    return out;
  }

  /** Worst level and Warning+ count at each step, for the strip under the slider. */
  #stepLevels(steps) {
    const prov = this.#ui.province;
    return steps.map((st, k) => {
      const lv = this.#hourLevelAt(st.i);
      let worst = 0, n = 0;
      for (const d of this.#doc.districts) {
        if (prov && d.province !== prov) continue;
        const v = lv.get(d.name) || 0;
        if (v > worst) worst = v;
        if (v >= 3) n += 1;
      }
      return { k, worst, n, name: this.#hourLabel(st.t), short: this.#hourLabel(st.t, false) };
    });
  }

  #player() {
    const p = this.#playable();
    if (!p) return "";
    const doc = this.#doc, ui = this.#ui;
    const hour = this.#hourMode();
    const cur = (() => { const n = this.#posGet(); return n == null ? null : Math.min(n, p.reach); })();
    const playing = !!this.#playTimer;
    // One strip, two units. In an hour window a frame is a 3-hourly step; otherwise a day.
    const frames = hour
      ? this.#stepLevels(this.#hourSteps())
      : this.#dayLevels(p.reach).map((d) => ({ ...d, name: this.#dayName(d.k),
          short: d.k === 0 ? "Today" : this.#dayLabel(d.k) }));
    const unit = hour ? "step" : "day";
    const labels = frames.length <= 10;
    const strip = frames.map((f) => `<button type="button" class="db-pseg${cur === f.k ? " on" : ""}" data-db-act="playday" data-v="${f.k}"
        style="--c:${f.worst ? doc.colors[f.worst] : "transparent"}"
        title="${esc(`${f.name} \u2014 worst level anywhere: ${doc.ladder[f.worst]}${f.n ? `. ${f.n} district${f.n > 1 ? "s" : ""} at ${doc.ladder[3]} or worse` : ""}`)}"
        aria-label="${esc(`Show ${f.name} on the map`)}"><i aria-hidden="true"></i>${labels ? `<span>${esc(f.short)}</span>` : ""}</button>`).join("");
    const speeds = [[2000, "Slow"], [1200, "1\u00d7"], [600, "Fast"]];
    return `<div class="db-ctl-row db-playrow" role="group" aria-label="Play the ${unit}s on the map">
      <button type="button" class="db-play${playing ? " on" : ""}" data-db-act="playpause" aria-pressed="${playing}"
        title="${playing ? `Pause on the ${unit} showing` : `Step the map through ${frames.length} ${hour ? "three-hour steps" : "days"} for the hazards selected, and keep going round until you stop it`}">${playing ? "\u23f8 Pause" : `\u25b6 Play ${hour ? "hours" : "days"}`}</button>
      <button type="button" class="db-pbtn" data-db-act="playstop"${cur === null && !playing ? " disabled" : ""}
        title="Stop and put the map back to the worst of the whole window">\u23f9</button>
      <button type="button" class="db-pbtn" data-db-act="playstep" data-v="-1" title="The ${unit} before" aria-label="Previous ${unit}">\u25c0</button>
      <span class="db-ptrack">
        <input type="range" class="db-prange" data-db-ui="playday" min="0" max="${p.reach}" step="1" value="${cur ?? 0}"
          aria-label="Forecast ${unit} shown on the map" title="Drag to any ${unit} of the window. The map recolours as you drag.">
        <span class="db-pticks">${strip}</span>
      </span>
      <button type="button" class="db-pbtn" data-db-act="playstep" data-v="1" title="The ${unit} after" aria-label="Next ${unit}">\u25b6</button>
      <span class="db-pday">${esc(cur === null ? (ui.mapDay === "risk" ? "Risk, not a day" : "Worst in window") : frames[cur]?.name || "")}</span>
      <select data-db-ui="playspeed" aria-label="Playback speed" title="How long each ${unit} is held on the map">${speeds.map(([v, l]) =>
        `<option value="${v}"${Number(ui.playMs) === v ? " selected" : ""}>${esc(l)}</option>`).join("")}</select>
      <span class="db-pnote">${hour
        ? esc(this.#hourNote())
        : p.reach < ui.win
          ? `plays to day ${p.reach + 1} of ${ui.win + 1}: no further for the hazards picked`
          : `${p.chosen.length} of ${ui.hazards.size} hazard${ui.hazards.size > 1 ? "s" : ""} change by day`}</span>
    </div>`;
  }

  // One place where mapDay moves, so the map, the legend, the dropdown and the player can
  // never fall out of step. `light` patches the player in place instead of rebuilding the
  // whole board, which is what makes a frame a second affordable.
  #setMapDay(v, light = false) {
    this.#ui.mapDay = String(v);
    this.#susPick = null;
    this.#syncMap();
    if (light) { this.#paintPlayer(); this.#refreshSus(); } else this.#draw();
  }

  /** The road block and its map layers alone, for a day step or a slice that has just arrived.
   *  The player patches instead of redrawing, and until 1 January 2027 it left this block behind
   *  on the day it started from. */
  #refreshSus() {
    const el = this.#el?.querySelector(".db-sus");
    const d = el && this.#doc?.districts.find((x) => x.name === el.dataset.name);
    if (d) el.outerHTML = this.#susBlock(d);
    this.#syncSus();
  }

  #paintPlayer() {
    const el = this.#el, row = el?.querySelector(".db-playrow");
    if (!row) return;
    const hour = this.#hourMode();
    const k = this.#posGet();
    const tracking = k != null;
    const rng = row.querySelector(".db-prange");
    if (rng && tracking) rng.value = String(k);
    const out = row.querySelector(".db-pday");
    const nameOf = (i) => {
      if (!hour) return this.#dayName(i);
      const st = this.#hourSteps()[i];
      return st ? this.#hourLabel(st.t) : "";
    };
    if (out) out.textContent = tracking ? nameOf(k) : (this.#ui.mapDay === "risk" ? "Risk, not a day" : "Worst in window");
    row.querySelectorAll(".db-pseg").forEach((b) => b.classList.toggle("on", tracking && Number(b.dataset.v) === k));
    const sel = el.querySelector('[data-db-ui="mapday"]');
    if (sel && sel.value !== this.#ui.mapDay) sel.value = this.#ui.mapDay;
    // Dragging the slider patches instead of redrawing, so the title-bar badge has to be
    // brought along by hand or it sits on the day the drag started from.
    const badge = el.querySelector(".db-daybadge .db-mapday");
    if (badge) badge.innerHTML = this.#dayBadgeMap();
    const btn = row.querySelector(".db-play");
    if (btn) {
      const on = !!this.#playTimer;
      btn.classList.toggle("on", on);
      btn.setAttribute("aria-pressed", String(on));
      btn.textContent = on ? "\u23f8 Pause" : (hour ? "\u25b6 Play hours" : "\u25b6 Play days");
    }
    row.querySelector('[data-db-act="playstop"]')?.toggleAttribute("disabled", !tracking && !this.#playTimer);
  }

  #playToggle() {
    if (this.#playTimer) return this.#playPause();
    const p = this.#playable();
    if (!p) return;
    // Start from the frame on screen if the map is already on one; otherwise from the first.
    const n = this.#posGet();
    this.#posSet(n == null ? 0 : Math.min(n, p.reach), true);
    this.#playTimer = setInterval(() => this.#playTick(), Math.max(300, Number(this.#ui.playMs) || 1200));
    this.#paintPlayer();
  }

  #playPause() {
    clearInterval(this.#playTimer);
    this.#playTimer = null;
    this.#paintPlayer();
  }

  // reset: also put the map back to the worst of the window, which is where it started.
  #playStop(reset = true) {
    clearInterval(this.#playTimer);
    this.#playTimer = null;
    if (reset) this.#posSet("win"); else this.#paintPlayer();
  }

  #playTick() {
    const p = this.#playable();
    if (!p || !this.#isOpen()) return this.#playStop(false);
    const n = this.#posGet();
    const next = n == null || n >= p.reach ? 0 : n + 1;
    this.#posSet(next, true);
  }

  #playStep(by) {
    const p = this.#playable();
    if (!p) return;
    const from = this.#posGet() ?? 0;
    const next = Math.min(p.reach, Math.max(0, from + by));
    this.#playPause();                   // stepping by hand means taking the wheel
    this.#posSet(next, true);
  }

  #playGo(k) {
    const p = this.#playable();
    if (!p) return;
    this.#playPause();
    this.#posSet(Math.min(p.reach, Math.max(0, k)), true);
  }

  // The window, the hazards or the map switch changed: if the player no longer applies,
  // or the day it is on no longer exists, it must not keep running on a stale range.
  #playClamp() {
    if (!this.#playTimer) return;
    const p = this.#playable();
    if (!p) { this.#playStop(false); return; }
    const n = this.#posGet();
    if (n != null && n > p.reach) this.#posSet(p.reach, true);
  }

  #summary(rows) {
    const doc = this.#doc;
    const count = [0, 0, 0, 0, 0];
    rows.forEach((r) => { count[r.worst] += 1; });
    const warnPeople = rows.reduce((s, r) => s + (r.exposedWarn || 0), 0);
    const raised = rows.filter((r) => r.d.prev != null && this.#todayWorst(r.d) > r.d.prev).length;
    const tiles = doc.ladder.map((l, k) => `<div class="db-tile" style="--c:${doc.colors[k]}"><i></i><b>${count[k]}</b><span>${esc(l)}</span></div>`).reverse().join("");
    return `<div class="db-summary">${tiles}
      <div class="db-tile db-tile--txt"><b>${people(warnPeople)}</b><span>people in affected areas of hazards at Warning or worse (forecast hazards; largest per district)</span></div>
      ${doc.prev_day ? `<div class="db-tile db-tile--txt"><b>${raised}</b><span>districts raised since ${esc(doc.prev_day)}</span></div>` : ""}</div>`;
  }


  // "Sat 20 Dec" - the same shape as #dayLabel but carrying the month, for the one place
  // where a date is read on its own rather than in a row of its neighbours.
  #dayFull(k) {
    const dt = new Date(`${this.#doc.today}T00:00:00`);
    dt.setDate(dt.getDate() + k);
    return dt.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  }

  // A single-look answer to "which day am I looking at?", in the title bar where it is
  // visible whatever tab is open. The board answers to TWO clocks and conflating them is
  // how a duty officer reads the wrong date off it: the WINDOW drives the ranking, the
  // table and every card, while the MAP DAY drives only the colours on the map. So the
  // badge names both, and says plainly when the map is showing a worst-of rather than a day.
  #dayBadge() {
    const doc = this.#doc, ui = this.#ui;
    if (!doc) return "";
    const span = ui.winH
      ? `next ${ui.winH} h`
      : (ui.win === 0 ? this.#dayFull(0) : `${this.#dayLabel(0)} – ${this.#dayFull(ui.win)}`);
    const tip = (ui.winH
      ? `Rolling window: the next ${ui.winH} hours from now, which touches ${ui.win + 1} forecast day${ui.win ? "s" : ""} - ${this.#dayFull(0)} to ${this.#dayFull(ui.win)}. Every hazard on this board is bucketed by day, so this shows the days that OVERLAP the next ${ui.winH} hours; the part of a day that earned its level may fall outside the window. It reads early, never late.`
      : `The ranking, the table and the cards cover ${ui.win + 1} day${ui.win ? "s" : ""}: ${this.#dayFull(0)} to ${this.#dayFull(ui.win)}.`)
      + (this.#mapOneDay() == null ? "" : ` The map is coloured for ${this.#dayFull(this.#mapOneDay())} alone.`);
    // .db-mapday is always present, empty when there is no single day: #paintPlayer patches
    // it in place during a slider drag and cannot create an element that is not there.
    return `<span class="db-daybadge" title="${esc(tip)}"><b>${esc(span)}</b>${ui.winH ? `<span class="db-winto">to ${esc(this.#dayFull(ui.win))}</span>` : ""}<span class="db-mapday">${this.#dayBadgeMap()}</span></span>`;
  }

  // The map day, but only when it IS a day. "Worst in window" and "Risk" are not dates, and
  // spelling them out here was both redundant - the dropdown directly below says the same
  // thing - and long enough to push the badge past the width it has in a 720px dock.
  #mapOneDay() {
    const k = Number(this.#ui.mapDay);
    return this.#ui.mapOn && Number.isFinite(k) ? k : null;
  }

  // One wording, used by the badge and by the live patch, so the two can never disagree.
  #dayBadgeMap() {
    const k = this.#mapOneDay();
    return k == null ? "" : `<i>map</i>${esc(this.#dayFull(k))}`;
  }

  #dayLabel(k) {
    const dt = new Date(`${this.#doc.today}T00:00:00`);
    dt.setDate(dt.getDate() + k);
    return dt.toLocaleDateString("en-GB", { weekday: "short", day: "numeric" });
  }

  #todayWorst(d) {
    return Math.max(0, ...d.hazards.filter((e) => (e.day ?? 0) === 0).map((e) => e.lvl));
  }

  #tabs() {
    const t = this.#ui.tab;
    const n = (this.#doc.inbox || []).length;
    const ol = this.#outlookDays().reduce((a, d) => a + d.recs.length, 0);
    return `<div class="db-tabs" role="tablist">${[["situation", "Situation", 0, "Which districts need attention now"],
      ["week", `${(this.#ui.win ?? 6) + 1} days`, 0, "Level per district for each day of the window chosen above"],
      ["provinces", "Provinces", 0, "The same districts rolled up by province: who is worst placed, how many people, and when"],
      ["outlook", "Outlook", ol, "The week in plain language: what is expected, where, what it does and what to do"],
      ["inbox", "Inbox", n, "Alerts issued by PMD, NDMA and the Flood Forecasting Division"],
      ["district", "District", 0, "One district in detail: its week, its numbers and its charts"],
      ["method", "Sources", 0, "Sources & method"],
      ["accuracy", "Accuracy", 0, "How often the board has been right, measured — and which lanes nobody has checked"],
      ["lit", "Literature", 0, "Data & literature"]]
      .map(([k, l, c, tip]) => `<button type="button" role="tab" aria-selected="${t === k}" class="${t === k ? "on" : ""}" data-db-tab="${k}" title="${esc(tip)}">${esc(l)}${c ? `<span class="db-pill">${c}</span>` : ""}</button>`).join("")}</div>`;
  }

  #chip(e) {
    const doc = this.#doc, col = doc.colors[e.lvl];
    return `<span class="db-chip" style="background:${col};color:${textOn(col)}" title="${esc(`${doc.hazards[e.h]} — ${doc.ladder[e.lvl]} ${whenTxt(e.day)}: ${e.v} (${e.src})`)}">${esc(doc.hazards[e.h])} <b>${e.lvl}</b>${e.stale ? " ⏱" : ""}${e.beta ? " β" : ""}</span>`;
  }

  // The ranked list used to be a nine-column table, which needed a 1060px board
  // to avoid sideways scrolling.  The same nine facts are now one row of two
  // lines: name + level on the first, and the four that drive triage — people,
  // lead time, confidence, movement since yesterday — on the second.  Everything
  // else (per-hazard detail, infrastructure, background lanes, risk profile,
  // the P working) is in the card beside it, as it always was.
  #situation(rows) {
    const doc = this.#doc;
    const shown = rows.slice(0, 80);
    const list = shown.map((r, k) => {
      const col = doc.colors[r.worst];
      const top = r.per[0];
      const prevTxt = r.d.prev == null ? "" : (() => {
        const now = this.#todayWorst(r.d);
        return now > r.d.prev ? ` · <span class="db-up">▲ up</span>` : now < r.d.prev ? ` · <span class="db-down">▼ down</span>` : "";
      })();
      const who = r.exposed ? `<b>${people(r.exposed)}</b> in affected area` : `<b>${people(r.d.population)}</b> live here`;
      const meta = top
        ? `${esc(doc.hazards[top.h])} · ${who} · ${esc(whenTxt(r.lead))} · ${CONF_WORD(r.conf).toLowerCase()} confidence${prevTxt}${r.stale ? ' · <span class="db-up">source stale</span>' : ""}`
        : `${who}`;
      return `<div class="db-lrow ${this.#ui.sel === r.d.name ? "sel" : ""}" data-db-row="${esc(r.d.name)}" role="button" tabindex="0"
          style="--c:${col}" title="${esc(`${r.d.name}, ${r.d.province} — ${doc.ladder[r.worst]}`)}">
        <i></i>
        <div class="db-lmain">
          <div class="db-lname">${esc(r.d.name)} <em>${k + 1}</em></div>
          <div class="db-lmeta">${meta}</div>
        </div>
        <span class="db-lvl sm" style="background:${col};color:${textOn(col)}">${esc(doc.ladder[r.worst])}${this.#ui.method === "priority" ? ` ${r.P}` : ""}</span>
      </div>`;
    }).join("");
    const card = this.#card(rows.find((r) => r.d.name === this.#ui.sel) || rows[0]);
    const auto = this.#ui.auto.situation;
    return `<div class="db-sitbar">
        <span class="db-note" style="margin:0">${shown.length} district${shown.length === 1 ? "" : "s"}, worst first.</span>
        ${this.#autoToggle("situation", "the ranked list")}
      </div>
      <div class="db-split">
      <div class="db-list${auto ? " db-scroll" : ""}">${list || `<p class="db-note">No district matches.</p>`}
        ${rows.length > shown.length ? `<p class="db-note">Top ${shown.length} of ${rows.length}; search or filter by province for the rest.</p>` : ""}</div>
      <aside class="db-card">${card}</aside></div>`;
  }

  #card(r) {
    if (!r) return `<p class="db-note">Select a district.</p>`;
    const doc = this.#doc, d = r.d;
    const rows = r.per.map((e) => `<div class="db-hzrow2">
        <div class="db-hzhead"><span>${esc(doc.hazards[e.h])}</span><span class="db-lvl sm" style="background:${doc.colors[e.lvl]};color:${textOn(doc.colors[e.lvl])}">${esc(doc.ladder[e.lvl])}</span></div>
        <div class="db-bar"><i style="width:${(e.lvl / 4) * 100}%;background:${doc.colors[e.lvl]}"></i></div>
        <div class="db-hzmeta">${esc(e.v)} · ${esc(whenTxt(e.day))} · ${esc(e.src)} · confidence ${CONF_WORD(e.conf).toLowerCase()}${e.stale ? " · <b>source is stale</b>" : ""}${e.beta ? ' · <b class="db-beta" title="Low-confidence gridded fill where no measured source covers the district; not counted in people figures">beta</b>' : ""}</div>
        ${wetBulbLine(e, doc.wetbulb)}
        ${e.air_note ? `<div class="db-hzair">${esc(e.air_note)}</div>` : ""}
        ${observedWaterLine(e)}
        ${infraLine(e, doc.infra_labels)}
        ${e.note ? `<div class="db-hznote">${esc(e.note)}</div>` : ""}
        ${e.hist ? `<div class="db-hzhist${e.hist.prominent ? " db-hzhist-peak" : ""}"><b>Past floods here:</b> ${esc(e.hist.sentence)} <small>${esc(e.hist.src)} · ${esc(e.hist.caveat)}</small></div>` : ""}
        ${e.msg ? `<details><summary>PMD message</summary><p>${esc(e.msg)}</p></details>` : ""}</div>`).join("");
    const why = r.parts.length ? `<details class="db-why"><summary>Why this rank</summary>
        <p>Worst level <b>${esc(doc.ladder[r.worst])}</b>; ${r.nWarn} hazard(s) at Warning or worse; people in the affected area ${people(r.exposed)}; soonest ${esc(whenTxt(r.lead))}; confidence ${CONF_WORD(r.conf).toLowerCase()}.</p>
        <p>Priority index P = 100 × [1 − Π(1 − s)] × exposure × vulnerability = 100 × ${r.hazard.toFixed(2)} × ${r.expo.toFixed(2)} × ${r.vf.toFixed(2)} = <b>${r.P}</b>, with s = (level/4)² × confidence × lead decay: ${r.parts.map((x) => `${esc(doc.hazards[x.e.h])} ${x.s.toFixed(2)}`).join(", ")}.</p></details>` : "";
    return `<div class="db-cardhead"><div><b>${esc(d.name)}</b><small>${esc(d.province)} · ${people(d.population)} people</small></div>
        <span class="db-lvl" style="background:${doc.colors[r.worst]};color:${textOn(doc.colors[r.worst])}">${esc(doc.ladder[r.worst])}</span></div>
      ${d.bbox ? `<button type="button" class="db-btn" data-db-act="zoom" data-name="${esc(d.name)}">Zoom to district</button>` : ""}
      ${rows || `<p class="db-note">Nothing above Normal in this window for the hazards selected.</p>`}
      ${this.#cardCharts(d, r)}${this.#background(r)}${this.#susBlock(d)}${this.#tehsilBlock(d)}${this.#riskCard(d)}${why}`;
  }

  /** The forecast curve behind the chips on a district card, for the hazards actually shown.
   *
   *  A chip says "Advisory, 34 mm rain". It does not say whether that is one wet day in a dry
   *  week or the third of five, which is the difference between a warning and a trend. Only
   *  hazards with a measured series are drawn; the rest keep their sentence, because drawing a
   *  curve for a categorical rule would be inventing a number nobody measured.
   */
  #cardCharts(d, r) {
    // The hazards this card is actually reporting; where it is reporting none, fall back to
    // what the operator has switched on rather than to all six, so a quiet district does not
    // answer a question about rain with a chart of gusts.
    const shown = new Set((r.per || []).map((e) => e.h));
    const charts = this.#charts(d, shown.size ? shown : this.#ui.hazards);
    if (!charts) return "";
    return `<details class="db-charts" open><summary>The week behind these levels</summary>${charts}</details>`
      + `<details class="db-charts"><summary>What the other forecast centres say</summary>`
      + this.#meteogram(d, shown.size ? shown : this.#ui.hazards) + `</details>`;
  }

  /** Static district risk profile (MHVRA): what the district is exposed to and how well it can cope. */
  #riskCard(d) {
    const k = d.risk;
    if (!k) return "";
    const ci = RISK_CLASSES.indexOf(k.cls);
    const bar = (lbl, v) => `<div class="db-rk"><span>${esc(lbl)}</span><div class="db-bar"><i style="width:${(v ?? 0) * 10}%;background:${RISK_COLORS[Math.min(4, Math.floor((v ?? 0) / 2))]}"></i></div><b>${v ?? "–"}</b></div>`;
    const HZ = { flood: "River floods", earthquake: "Earthquakes", landslide: "Landslides", drought: "Drought", heat: "Heat" };
    const v = k.values || {};
    return `<details class="db-risk"><summary>Risk profile <span class="db-lvl sm" style="background:${RISK_COLORS[ci]};color:${textOn(RISK_COLORS[ci])}">${esc(k.cls)} ${k.r}/10</span></summary>
      ${bar("Hazard & exposure", k.he)}${bar("Vulnerability", k.v)}${bar("Lack of coping capacity", k.lcc)}
      <p class="db-hzmeta">Main hazards: ${k.top.map(([h, x]) => `${esc(HZ[h] || h)} ${x}/10`).join(", ")}.</p>
      <p class="db-hzmeta">In the 1-in-100-year river floodplain: ${people(k.flood_people)} people, ${Math.round(k.flood_road_km)} km of national roads, ${k.built_flood_km2} km² built-up.
        On steep ground (over 25°): ${people(k.slope_people)} people. Strong earthquake shaking zone (PGA ≥ 0.3 g): ${people(k.quake_people)} people.</p>
      <p class="db-hzmeta">Earthquake: ${v.pga_g ?? "–"} g (475-year, rock) · days of 40 °C+ a year: ${v.heat_days ?? "–"} · drought months: ${v.drought_pct_months ?? "–"}% ·
        wealth index: ${v.rwi ?? "–"} · under 5 and 65+: ${v.dependants_pct ?? "–"}% · rural: ${v.rural_pct ?? "–"}% · to nearest city: ${v.city_minutes ?? "–"} min · health facilities per 100k: ${v.health_per_100k ?? "–"}</p>
      <p class="db-note">Static, relative index (INFORM method) for comparing districts; not a loss estimate. See Sources &amp; method.</p></details>`;
  }

  /** Background lanes for a district, whatever the hazard filter (they are slow and do not drive the ranking by default). */
  #background(r) {
    const doc = this.#doc;
    const shown = new Set(r.per.map((e) => e.h));
    const bg = r.d.hazards.filter((e) => this.#lane(e.h) && !shown.has(e.h) && (e.day ?? 0) <= this.#ui.win);
    if (!bg.length) return "";
    return `<div class="db-bg"><div class="db-bghead">Background <small>(slow-changing; not in the ranking unless its chip is on)</small></div>${bg.map((e) =>
      `<div class="db-hzmeta"><span class="db-lvl sm" style="background:${doc.colors[e.lvl]};color:${textOn(doc.colors[e.lvl])}">${esc(doc.ladder[e.lvl])}</span> ${esc(doc.hazards[e.h])}: ${esc(e.v)} · ${esc(e.src)}${e.stale ? " · <b>source is stale</b>" : ""}</div>`).join("")}</div>`;
  }

  #week(rows) {
    const doc = this.#doc, ui = this.#ui;
    const top = rows.filter((r) => r.worst > 0).slice(0, 30);
    const days = Array.from({ length: ui.win + 1 }, (_, k) => k);
    const label = (k) => this.#dayLabel(k);
    const hz = doc.horizon || {};
    const per = hz.per_hazard || {};
    // The last day on which ANY selected hazard may still set a level. Columns past it exist
    // only when a longer-reaching hazard is selected, so the header says which.
    const reach = Math.max(0, ...Object.keys(doc.hazards || {}).filter((k) => this.#hzOn(k))
      .map((k) => (per[k] == null ? (hz.default ?? 6) : per[k])));
    const body = top.map((r) => `<tr data-db-row="${esc(r.d.name)}"><td class="db-name"><b>${esc(r.d.name)}</b><small>${esc(r.d.province)}</small></td>${days.map((k) => {
      const es = r.d.hazards.filter((e) => this.#eOn(e) && (e.day ?? 0) === k);
      const lv = Math.max(0, ...es.map((e) => e.lvl));
      const tip = es.filter((e) => e.lvl === lv).map((e) => `${doc.hazards[e.h]}: ${e.v}`).join("; ");
      return `<td class="db-cell" style="background:${lv ? doc.colors[lv] : "transparent"};color:${lv ? textOn(doc.colors[lv]) : "inherit"}"
        title="${esc(`${r.d.name}, ${label(k)} \u2014 ${doc.ladder[lv]}${tip ? `. ${tip}` : ""}`)}"
        aria-label="${esc(`${doc.ladder[lv]}`)}">${lv || ""}</td>`;
    }).join("")}</tr>`).join("");
    const far = days.filter((k) => k > reach).length;
    // A grid of coloured numbers says nothing on its own: the number is the rung, and only the
    // ladder gives it a name. Level colours are never themed, so they are read from the document.
    const legend = `<div class="db-wkleg">
      <span class="db-wkleg-t">What a cell means</span>
      ${(doc.ladder || []).map((w, i) => (i === 0
        ? `<span class="db-wkk db-wkk0"><i aria-hidden="true"></i>blank &middot; ${esc(w)}</span>`
        : `<span class="db-wkk"><i style="background:${doc.colors[i]};color:${textOn(doc.colors[i])}">${i}</i>${esc(w)}</span>`)).join("")}
      <span class="db-wkleg-n">The figure is the rung on the ladder, ${esc(doc.ladder[0])} to ${esc(doc.ladder[doc.ladder.length - 1])}. An empty cell means nothing above ${esc(doc.ladder[0])} <em>for the hazards you have selected</em> &mdash; not that the district was checked and found quiet.</span>
    </div>`;
    return `<p class="db-note">Worst level each day across the hazards selected (forecast hazards change by day; Watch levels and PMD warnings count for today). Hover a cell to see which hazard.</p>
      ${legend}
      ${far ? `<p class="db-note"><b>The last ${num(far)} column${far > 1 ? "s are" : " is"} blank for every hazard selected.</b> Each hazard may set a level only as far ahead as its band survives a change of run, measured over four consecutive ECMWF runs: cold and heat reach ${num((per.cold ?? 14) + 1)} days, rain and wind ${num((per.rain ?? 9) + 1)}, snow and thunderstorms ${num((per.snow ?? 6) + 1)}. Beyond that the forecast is still drawn in the district charts, but it does not rank a district.</p>` : ""}
      <div class="db-tablewrap"><table class="db-table db-week"><thead><tr><th>District</th>${days.map((k) => `<th${k > reach ? ' class="db-far" title="Past the level horizon of every hazard selected"' : ""}>${esc(label(k))}</th>`).join("")}</tr></thead><tbody>${body || `<tr><td colspan="${days.length + 1}" class="db-empty">Nothing above Normal.</td></tr>`}</tbody></table></div>`;
  }

  // ------------------------------------------------------------------ provincial analysis
  // Composed server-side in board_provinces.py from the SAME district rows the Situation tab
  // ranks - nothing is fetched or recomputed here. Three rules carry over and the wording on
  // screen states them, because each is a place where the obvious arithmetic is wrong:
  //   a province takes its WORST district's level, never an average;
  //   people are added up within a hazard and never across hazards;
  //   a count of districts is meaningless without the population behind it.
  #provinces() {
    const doc = this.#doc, ui = this.#ui;
    const pv = doc.provinces;
    if (!pv || !pv.provinces) {
      return `<p class="db-empty">The provincial roll-up is not in this board document. It is composed from the district rows and costs no extra data, so it reappears on the next build.</p>`;
    }
    const hz = doc.horizon || {}, per = hz.per_hazard || {};
    const chosen = Object.keys(doc.hazards || {}).filter((k) => this.#hzOn(k));
    const list = ui.province ? pv.provinces.filter((p) => p.name === ui.province) : pv.provinces;
    const lvlCol = (k) => doc.colors[k] || "transparent";
    const cards = list.map((p) => {
      // Only the hazards the operator has selected, so this tab agrees with every other one.
      const hazards = (p.ranked_hazards || []).filter((h) => chosen.includes(h));
      const back = (p.background_hazards || []).filter((h) => chosen.includes(h));
      const worst = Math.max(0, ...hazards.map((h) => p.hazards[h].worst));
      const rows = hazards.map((h) => {
        const s = p.hazards[h];
        const cap = per[h] == null ? (hz.default ?? 6) : per[h];
        const names = (s.names || []).slice(0, 6).map((x) => x.d).join(", ");
        const more = (s.names || []).length > 6 ? ` +${(s.names || []).length - 6} more` : "";
        const dayKeys = Object.keys(s.days || {}).filter((d) => d !== "static").map(Number).sort((a, b) => a - b);
        const first = dayKeys.length ? dayKeys[0] : null;
        const spark = dayKeys.length
          ? `<span class="db-pvspark">${Array.from({ length: cap + 1 }, (_, k) => {
            const lv = s.days[String(k)] || 0;
            return `<i style="background:${lv ? lvlCol(lv) : "var(--db-rule, #d7dbe0)"}" title="${esc(`${this.#dayLabel(k)}: ${lv ? doc.ladder[lv] : "Normal"}`)}"></i>`;
          }).join("")}</span>` : "";
        return `<tr><td class="db-pvh">${esc(doc.hazards[h] || h)}</td>
          <td><span class="db-lv" style="background:${lvlCol(s.worst)};color:${textOn(lvlCol(s.worst))}">${esc(doc.ladder[s.worst] || s.worst)}</span></td>
          <td class="db-pvwhen">${first == null ? "now" : esc(whenTxt(first))}${spark}</td>
          <td class="db-pvppl">${s.people ? `<b>${esc(people(s.people))}</b>` : "–"}</td>
          <td class="db-pvwhere">${esc(names)}${more ? `<em>${esc(more)}</em>` : ""}</td></tr>`;
      }).join("");
      const lead = p.lead_hazard && chosen.includes(p.lead_hazard) ? p.lead_hazard : null;
      return `<section class="db-pv" data-db-prov="${esc(p.name)}">
        <header class="db-pvhead" style="--c:${lvlCol(worst)}">
          <div><b>${esc(p.name)}</b> <small>${esc(num(p.districts))} districts · ${esc(people(p.population))} people</small></div>
          <span class="db-lv" style="background:${lvlCol(worst)};color:${textOn(lvlCol(worst))}">${esc(doc.ladder[worst] || "Normal")}</span>
        </header>
        ${worst && p.at_worst && p.at_worst.length ? `<p class="db-pvnote">Worst placed: <b>${esc(p.at_worst.slice(0, 5).join(", "))}</b>${p.at_worst.length > 5 ? ` and ${p.at_worst.length - 5} more` : ""} — <b>${esc(people(p.people_at_worst))}</b> people live there, ${esc(Math.round((p.share_at_worst || 0) * 100))}% of the province. <em>A province takes its worst district, not an average.</em></p>` : ""}
        ${lead && p.lead_people ? `<p class="db-pvnote"><b>${esc(people(p.lead_people))}</b> people are inside the affected area of <b>${esc((doc.hazards[lead] || lead).toLowerCase())}</b>${p.lead_day != null ? ` ${esc(whenTxt(p.lead_day))}` : ""}${Object.keys(p.lead_x || {}).length ? ` — ${Object.entries(p.lead_x).filter(([k]) => doc.infra_labels && doc.infra_labels[k]).slice(0, 4).map(([k, v]) => `<b>${esc(num(v))}</b> ${esc(doc.infra_labels[k])}`).join(" · ")}` : ""}. <em>That is one hazard, the largest; figures are never added across hazards, or the same person would be counted twice.</em></p>` : ""}
        ${rows ? `<div class="db-tablewrap"><table class="db-table db-pvtab"><thead><tr><th>Hazard</th><th>Worst</th><th>From</th><th>People</th><th>Districts</th></tr></thead><tbody>${rows}</tbody></table></div>`
          : `<p class="db-pvnote db-quiet">Nothing raised here among the hazards selected. That is not an all-clear: ${esc(num(p.districts))} districts were looked at.</p>`}
        ${back.length ? `<p class="db-pvnote db-quiet">Background lanes present: ${esc(back.map((h) => doc.hazards[h] || h).join(", "))}. They never rank a province.</p>` : ""}
      </section>`;
    }).join("");
    const head = pv.headline ? `<p class="db-note db-pvlead">${esc(pv.headline)}</p>` : "";
    return `${head}
      <p class="db-note">The same district rows as every other tab, added up by province. Nothing extra is fetched and no level changes. ${esc((pv.notes || [])[0] || "")}</p>
      ${ui.province ? `<p class="db-note">Showing <b>${esc(ui.province)}</b> only — clear the province selector above to compare all ${esc(num(pv.provinces.length))}.</p>` : ""}
      <div class="db-pvwrap">${cards}</div>
      <details class="db-pvmore"><summary>How a province's figures are worked out</summary><ul>${(pv.notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}</ul></details>`;
  }

  // ------------------------------------------------------------------ weekly outlook
  // The board's own district entries, worded. Everything substantive — impact, action, the
  // physical link between hazards — is composed server-side in board_outlook.py so the wording
  // is testable and lives in one place; this method only filters by the operator's selection and
  // lays the parts out. Deliberately NOT bound to the window selector: the outlook is a week.
  #outlookDays() {
    const ol = this.#doc.outlook;
    if (!ol || !ol.days) return [];
    const prov = this.#ui.province;
    // Never show a day that has already gone. The board document is rebuilt every ten minutes,
    // but a page left open across midnight would otherwise still be offering yesterday as if it
    // were ahead. Comparing ISO date strings is correct here: both are local calendar dates.
    const today = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
    return ol.days.filter((d) => !d.date || d.date >= today).map((day) => {
      const recs = [];
      for (const r of day.recs || []) {
        if (!this.#hzOn(r.h)) continue;
        if (!prov) { recs.push(r); continue; }
        // A province filter narrows WHERE, so the people and road totals for the rest of the
        // country would be wrong against the names left on screen. They are dropped rather than
        // shown beside a shorter list.
        const where = (r.where || []).filter((g) => g.p === prov);
        if (where.length) recs.push({ ...r, where, people: null, x: null, n: null, scoped: true });
      }
      return { ...day, recs };
    });
  }

  #whereText(where) {
    const parts = (where || []).map((g) => {
      const names = [...(g.d || [])];
      if (g.more) names.push(`${g.more} more`);
      const inner = names.length <= 1 ? (names[0] || "") : `${names.slice(0, -1).join(", ")} and ${names[names.length - 1]}`;
      return inner ? `${g.p} (${inner})` : g.p;
    });
    return parts.length <= 1 ? (parts[0] || "") : `${parts.slice(0, -1).join(", ")} and ${parts[parts.length - 1]}`;
  }

  #olSummary(recs) {
    const doc = this.#doc, order = (doc.outlook?.hazard_order || []);
    if (!recs.length) return "";
    const by = new Map();
    for (const r of recs) {
      const g = by.get(r.h) || { lvl: 0, n: 0, provs: [] };
      const n = r.n || 0;
      // Worst band only, so the provinces named and the district count describe the same thing.
      if (r.lvl > g.lvl) { g.lvl = r.lvl; g.n = n; g.provs = []; } else if (r.lvl < g.lvl) { by.set(r.h, g); continue; } else { g.n += n; }
      for (const grp of r.where || []) if (!g.provs.includes(grp.p)) g.provs.push(grp.p);
      by.set(r.h, g);
    }
    const ranked = [...by.entries()].sort((a, b) => b[1].lvl - a[1].lvl
      || (order.indexOf(a[0]) + 99 * (order.indexOf(a[0]) < 0)) - (order.indexOf(b[0]) + 99 * (order.indexOf(b[0]) < 0)));
    const join = (xs) => (xs.length <= 1 ? (xs[0] || "") : `${xs.slice(0, -1).join(", ")} and ${xs[xs.length - 1]}`);
    const out = ranked.slice(0, 4).map(([h, g]) => {
      const where = join(g.provs.slice(0, 5).concat(g.provs.length > 5 ? ["elsewhere"] : []));
      const tail = g.n ? `, ${doc.ladder[g.lvl]} in ${g.n} district${g.n === 1 ? "" : "s"}` : `, ${doc.ladder[g.lvl]}`;
      return `${doc.hazards[h] || h} ${OL_LEAD[h] || "is expected in"} ${where}${tail}.`;
    });
    const rest = ranked.length - 4;
    if (rest > 0) out.push(`${rest} further hazard${rest === 1 ? "" : "s"} ${rest === 1 ? "is" : "are"} set out below.`);
    return out.join(" ");
  }

  #olCopy(h) { return ((this.#doc.outlook || {}).copy || {})[h] || {}; }

  /** impact, then action — both fall back to the nearest band below, as board_outlook.paragraph does. */
  #olBand(map, lvl) {
    for (let k = lvl; k >= 1; k--) { const v = (map || {})[String(k)]; if (v) return v; }
    return "";
  }

  #olRec(r) {
    const doc = this.#doc, c = this.#olCopy(r.h);
    const col = doc.colors[r.lvl], band = doc.ladder[r.lvl];
    const impact = this.#olBand(c.impact, r.lvl);
    const act = this.#olBand(c.action_by_level, r.lvl) || c.action || "";
    const lead = OL_LEAD[r.h] || "is expected in";
    const facts = [];
    if (r.people) facts.push(`<li><b>${num(r.people)}</b> people</li>`);
    for (const [k, v] of Object.entries(r.x || {})) {
      const lab = (doc.infra_labels || {})[k] || k;
      facts.push(`<li><b>${num(v)}</b> ${esc(lab)}</li>`);
      if (facts.length >= 5) break;
    }
    if (r.n) facts.push(`<li><b>${r.n}</b> district${r.n === 1 ? "" : "s"}</li>`);
    const sit = (r.sit || []).filter((x) => x.what).map((x) => `<li><i>${esc(x.label)}</i> — ${esc(x.what)}</li>`).join("");
    return `<article class="db-ol-rec" data-db-lvl="${r.lvl}" style="--db-ol-c:${col}">
      <h5><span class="db-lvl sm" style="background:${col};color:${textOn(col)}">${esc(band)}</span>
        <span class="db-ol-what">${esc(doc.hazards[r.h] || r.h)}</span> <span class="db-ol-lead">${esc(lead)}</span>
        <span class="db-ol-where">${esc(this.#whereText(r.where))}</span></h5>
      ${impact ? `<p class="db-ol-impact">${esc(impact)}</p>` : ""}
      ${facts.length ? `<ul class="db-ol-facts">${facts.join("")}</ul>` : ""}
      ${r.scoped ? `<p class="db-ol-scoped">People and infrastructure totals are hidden while one province is selected: they are measured for the whole affected area, not for the districts left on screen.</p>` : ""}
      ${r.eg ? `<p class="db-ol-eg">Worst reading — ${esc(r.eg)}</p>` : ""}
      ${sit ? `<ul class="db-ol-sit">${sit}</ul>` : ""}
      ${act ? `<p class="db-ol-act"><b>What to do</b> ${esc(act)}</p>` : ""}
      ${c.chain ? `<p class="db-ol-chain">${esc(c.chain)}</p>` : ""}
      <footer>${r.src ? esc(r.src) : "NCOP"}${r.conf != null ? ` · confidence ${Math.round(r.conf * 100)}%` : ""}</footer>
    </article>`;
  }

  #outlook() {
    const doc = this.#doc, ol = doc.outlook;
    if (!ol) return `<p class="db-note">The outlook is not in this board document. It is composed when the board is built; if the board was built before this feature, the next rebuild will carry it.</p>`;
    const days = this.#outlookDays();
    const total = this.#ui.province
      ? doc.districts.filter((d) => d.province === this.#ui.province).length
      : (ol.districts_total || doc.districts.length);
    const sections = days.map((day) => {
      const worst = Math.max(0, ...day.recs.map((r) => r.lvl));
      const named = new Set(day.recs.flatMap((r) => (r.where || []).flatMap((g) => g.d || [])));
      const hz = [...new Set(day.recs.filter((r) => r.lvl === worst).map((r) => doc.hazards[r.h] || r.h))];
      const lede = day.recs.length
        ? `${doc.ladder[worst]} is the worst level today: ${hz.join(", ")}. ${named.size} of ${total} district${total === 1 ? "" : "s"} named below; the rest show nothing above Normal for the hazards selected.`
        : `Nothing above Normal in any of the ${total} district${total === 1 ? "" : "s"} for the hazards selected. That is not an all-clear: a hazard out of its season, or a source still being prepared, also reads as nothing.`;
      const summary = this.#olSummary(day.recs);
      return `<section class="db-ol-day" data-db-ol-worst="${worst}">
        <header><h4>${esc(day.label)}</h4><span class="db-ol-when" style="${worst ? `background:${doc.colors[worst]};color:${textOn(doc.colors[worst])}` : ""}">${esc(day.when)}</span></header>
        ${summary ? `<p class="db-ol-summary">${esc(summary)}</p>` : ""}
        <p class="db-ol-lede">${esc(lede)}</p>
        ${day.recs.map((r) => this.#olRec(r)).join("")}
      </section>`;
    }).join("");
    const gaps = (ol.hazard_order || []).filter((h) => this.#hzOn(h) && (this.#olCopy(h).gap || (this.#olCopy(h).cites || []).length));
    return `<p class="db-note">The same district entries as the other tabs, written out: what is expected, where, <b>what it does</b>, what to do, and which hazards it drags along with it.
        The impact sentence leads on purpose — in Sutton's 2026 content-mapping experiment it mattered more to whether people understood and acted than the hazard's name or even the advice.
        It starts at today and runs the seven days PMD's own weekly outlook covers, whatever the window selector says, never showing a day that has gone, and follows the hazards and the province you have selected. Nothing is fetched for it.</p>
      <div class="db-ol-bar">
        <button type="button" data-db-act="ol-copy" title="Copy the whole week as plain text">Copy the week</button>
        <span class="db-ol-issued">Issued ${esc(ol.issued || doc.today || "")}</span>
        ${this.#autoToggle("outlook", "the week")}
      </div>
      <div class="db-ol${this.#ui.auto.outlook ? " db-scroll" : ""}">${sections}</div>
      <details class="db-ol-more"><summary>Where this wording comes from, and what is not approved</summary>
        <ul class="db-ol-notes">${(ol.notes || []).map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
        ${gaps.map((h) => {
          const c = this.#olCopy(h);
          return `<div class="db-ol-gap"><b>${esc(doc.hazards[h] || h)}</b>
            ${(c.cites || []).length ? `<ul class="db-cites">${c.cites.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}
            ${c.gap ? `<p class="db-ol-gaptxt">${esc(c.gap)}</p>` : ""}</div>`;
        }).join("")}
        <h5>The message research this tab is built on</h5>
        <ul class="db-cites">${(ol.refs || []).map((r) => `<li>${esc(r.text)} <i>${esc(r.use)}</i></li>`).join("")}</ul>
      </details>`;
  }

  /** The week as plain text — the same grammar board_outlook.paragraph() writes. */
  #outlookText() {
    const doc = this.#doc, ol = doc.outlook || {};
    const out = [`NCOP weekly outlook — issued ${ol.issued || doc.today || ""}`, ""];
    for (const day of this.#outlookDays()) {
      out.push(`${day.label} (${day.when})`);
      const sum = this.#olSummary(day.recs);
      if (sum) out.push("  " + sum);
      if (!day.recs.length) out.push("  Nothing above Normal for the hazards selected.");
      for (const r of day.recs) {
        const c = this.#olCopy(r.h);
        const bits = [`${doc.hazards[r.h] || r.h} — ${doc.ladder[r.lvl]} — ${OL_LEAD[r.h] || "is expected in"} ${this.#whereText(r.where)}.`,
          this.#olBand(c.impact, r.lvl)];
        if (r.eg) bits.push(`Worst reading: ${r.eg}.`);
        if (r.people) bits.push(`About ${num(r.people)} people inside the area at this level.`);
        for (const x of r.sit || []) if (x.what) bits.push(`${x.label}: ${x.what}.`);
        const act = this.#olBand(c.action_by_level, r.lvl) || c.action;
        if (act) bits.push(`What to do: ${act}`);
        if (c.chain) bits.push(c.chain);
        if (r.src) bits.push(`Source: ${r.src}${r.conf != null ? `, confidence ${Math.round(r.conf * 100)}%` : ""}.`);
        out.push("  " + bits.filter(Boolean).join(" "));
      }
      out.push("");
    }
    return out.join("\n");
  }

  /* The Inbox. Four feeds that overlap on purpose - World Natural Disasters already merges
   * GDACS and USGS, and both are now read directly as well - so the server merges them into one
   * row per real incident carrying the sources that reported it. Three sources agreeing is a
   * stronger signal than one; the same event printed three times is just noise.
   *
   * Warnings and events are kept apart because they are different objects: a PMD warning says
   * what is EXPECTED, a GDACS or USGS record says what HAPPENED.
   */
  #inbox() {
    const doc = this.#doc, m = doc.inbox_meta || null;
    const all = doc.inbox || [];
    const homeOnly = this.#ui.inboxHome;
    const warnings = all.filter((x) => x.kindly !== "event");
    let events = all.filter((x) => x.kindly === "event");
    const nHome = events.filter((x) => x.home).length;
    if (homeOnly) events = events.filter((x) => x.home);

    const KIND = {
      earthquake: "Earthquake", cyclone: "Cyclone", storm: "Storm", flood: "Flood",
      drought: "Drought", wildfire: "Wildfire", volcano: "Volcano", landslide: "Landslide",
      avalanche: "Avalanche", tsunami: "Tsunami", heat: "Heat", cold: "Cold", snow: "Snow",
      other: "Other",
    };
    const row = (x) => {
      const col = doc.colors[x.lvl || 0];
      const srcs = (x.feeds || [x.src]).filter(Boolean);
      return `<article class="db-ib${x.home ? " home" : ""}" style="--c:${col}">
        <header>
          <span class="db-lvl sm" style="background:${col};color:${textOn(col)}">${esc(doc.ladder[x.lvl || 0])}</span>
          ${x.kind ? `<span class="db-ib-kind">${esc(KIND[x.kind] || x.kind)}</span>` : ""}
          ${x.mag != null ? `<span class="db-ib-mag" title="Magnitude, from the agency that reported it">M ${esc(Number(x.mag).toFixed(1))}</span>` : ""}
          ${x.home ? `<span class="db-ib-home" title="Inside Pakistan or within 2° of its border">Pakistan &amp; borders</span>` : ""}
          <span class="db-ib-when">${esc(x.updated || x.t ? ago(x.updated || x.t) : "")}</span>
        </header>
        <p class="db-ib-title">${esc(x.title)}</p>
        ${x.where ? `<p class="db-ib-where">${esc(x.where)}</p>` : ""}
        <footer>
          <span class="db-ib-srcs" title="${esc(srcs.length > 1 ? `Reported independently by ${srcs.length} sources, merged into one entry` : "Reported by one source only")}">
            ${srcs.map((sname, i) => `<span class="db-ib-src${i === 0 ? " of-record" : ""}">${esc(sname)}</span>`).join("")}
            ${srcs.length > 1 ? `<em>${srcs.length} sources agree</em>` : ""}
          </span>
          ${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">Open</a>` : ""}
        </footer>
      </article>`;
    };

    const warnRow = (x) => {
      const col = doc.colors[x.lvl || 0];
      return `<article class="db-ib warn" style="--c:${col}">
        <header>
          <span class="db-lvl sm" style="background:${col};color:${textOn(col)}">${esc(doc.ladder[x.lvl || 0])}</span>
          <span class="db-ib-kind">Official warning</span>
          <span class="db-ib-when">${esc(x.t ? ago(x.t) : "")}</span>
        </header>
        <p class="db-ib-title">${esc(x.title)}</p>
        ${x.where ? `<p class="db-ib-where">${esc(x.where)}</p>` : ""}
        <footer><span class="db-ib-srcs"><span class="db-ib-src of-record">${esc(x.src || "PMD")}</span></span>
          ${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">Open</a>` : ""}</footer>
      </article>`;
    };

    return `<div class="db-lit-head">
        <div class="db-lit-stats">
          <span><b>${m ? m.read : all.length}</b>records read</span>
          <span><b>${m ? m.events : events.length}</b>distinct events</span>
          <span><b>${m ? m.merged_away : 0}</b>duplicates merged away</span>
          <span><b>${m ? m.corroborated : 0}</b>seen by more than one source</span>
        </div>
        <p>Four feeds, and they overlap on purpose. <b>World Natural Disasters</b> already merges USGS,
        EMSC, GDACS, NASA and the WMO Alert Hub; <b>GDACS</b> and <b>USGS</b> are read directly as well,
        so the room gets the primary agency's own record and not only the aggregator's copy of it.
        An event reported by several of them is shown <b>once</b>, naming every source that saw it —
        three sources agreeing is a stronger signal than one, and the same event printed three times
        only inflates how much appears to be happening. Global feeds raise attention here;
        <b>they never set a district's level</b>.</p>
      </div>

      ${warnings.length ? `<section class="db-lit-group">
        <header class="db-lit-gh"><h4>Official warnings for Pakistan</h4>
          <span class="db-lit-count">${warnings.length}</span></header>
        <p class="db-lit-gnote">Kept apart from the events below, and never merged into them: a warning says
          what is <b>expected</b>, an event record says what <b>happened</b>. Collapsing one into the other
          would claim the event had occurred.</p>
        <div class="db-ibs">${warnings.map(warnRow).join("")}</div>
      </section>` : ""}

      <section class="db-lit-group">
        <header class="db-lit-gh"><h4>Events in the region</h4>
          <span class="db-lit-count">${events.length} shown${m ? ` of ${m.events}` : ""}</span></header>
        <div class="db-ib-bar">
          <span class="db-note" style="margin:0">Newest first, over the same ground the World Natural Disasters layer covers.</span>
          <label class="db-auto${homeOnly ? " on" : ""}" title="Show only events inside Pakistan or within 2° of its border (${nHome} of ${all.filter((x) => x.kindly === "event").length}).">
            <input type="checkbox" data-db-ui="inboxhome"${homeOnly ? " checked" : ""}>
            <span class="db-auto-dot" aria-hidden="true"></span>Pakistan &amp; borders only</label>
          ${this.#autoToggle("inbox", "the alerts")}
        </div>
        <div class="db-ibs ev${this.#ui.auto.inbox ? " db-scroll" : ""}">${events.map(row).join("") || `<p class="db-empty">Nothing in this window.</p>`}</div>
      </section>

      ${m ? `<section class="db-lit-group">
        <header class="db-lit-gh"><h4>How the duplicates are removed, and what is cut</h4>
          <span class="db-lit-count">method</span></header>
        <div class="db-acc-read">
          <div><span>One event, many sources</span><p>Records are bucketed by hazard and day, and only
            records from <b>different</b> feeds are compared — this is standard record linkage (Fellegi &amp;
            Sunter 1969; Christen 2012), and the bucketing is what keeps it cheap enough to run on every
            build. ${esc(m.rule || "")} Matches are merged transitively, so if two feeds each match a third
            all three become one entry.</p></div>
          <div><span>How long a hazard stays here</span><p>${esc(m.cutoff_rule || "")} Each window is that
            hazard's own documented operational life rather than one flat cut-off — ${esc(m.aged_out || 0)}
            record${(m.aged_out || 0) === 1 ? " was" : "s were"} dropped as no longer current on this build.</p></div>
          <div><span>What it cannot do</span><p>A space-time window cannot tell a <b>duplicate</b> from an
            <b>aftershock</b>: both are close in space and time. Comparing only across feeds and requiring the
            magnitudes to agree keeps it tolerable, and every row names what was merged — but in a dense
            aftershock sequence this will occasionally put two real earthquakes in one row.</p></div>
          <div><span>Which earthquakes appear</span><p>Magnitude ${esc(String(m.mag_min_region))} and above across the
            region, lowered to ${esc(String(m.mag_min_home))} inside Pakistan and its borders, where a magnitude that is
            unremarkable regionally is felt and reported at home.</p></div>
        </div>
      </section>` : ""}`;
  }

  // Every dataset and every calculation, with the published work behind it. Served as data from
  // board_method.py so the page, the documentation and the assistant all quote one source.
  #literature() {
    const cat = this.#doc.method || [];
    if (!cat.length) return `<p class="db-note">The method catalogue is not in this board document.</p>`;
    const cites = cat.reduce((s, g) => s + g.rows.reduce((t, r) => t + (r.cites || []).length, 0), 0);
    const rows = cat.reduce((s, g) => s + g.rows.length, 0);
    // An entry whose rule was set here rather than taken from a published standard is marked, and
    // the mark is earned by the absence of a citation rather than written by hand anywhere.
    const housed = (r) => !(r.cites || []).length || /NCOP rule/i.test(r.formula || "");
    const nHouse = cat.reduce((n, g) => n + g.rows.filter(housed).length, 0);
    let seq = 0;
    const body = cat.map((g) => `
      <section class="db-lit-group">
        <header class="db-lit-gh">
          <h4>${esc(g.group)}</h4>
          <span class="db-lit-count">${g.rows.length} ${g.rows.length === 1 ? "entry" : "entries"}</span>
        </header>
        ${g.note ? `<p class="db-lit-gnote">${esc(g.note)}</p>` : ""}
        ${g.rows.map((r) => {
          const n = (r.cites || []).length;
          const own = housed(r);
          return `<article class="db-lit${own ? " own" : ""}">
          <header class="db-lit-h">
            <span class="db-lit-no">${String(++seq).padStart(2, "0")}</span>
            <h5>${esc(r.what)}</h5>
            ${own ? `<span class="db-lit-tag own" title="This rule was set inside NCOP and is not drawn from a published standard.">NCOP rule</span>` : ""}
            <span class="db-lit-tag" title="How often this is refreshed">${esc(r.refresh)}</span>
          </header>
          <dl>
            <dt>Data</dt><dd>${esc(r.data)}</dd>
            <dt>How the number is worked out</dt><dd>${esc(r.formula)}</dd>
          </dl>
          <div class="db-lit-lim"><span>What it cannot tell you</span><p>${esc(r.limits)}</p></div>
          ${n ? `<details class="db-lit-src"><summary>${n} reference${n === 1 ? "" : "s"}</summary>
            <ol class="db-cites">${r.cites.map((c) => `<li>${esc(c)}</li>`).join("")}</ol></details>`
            : `<p class="db-lit-nosrc">No external reference &mdash; this rule is NCOP’s own.</p>`}
        </article>`;
        }).join("")}
      </section>`).join("");
    return `<div class="db-lit-head">
        <div class="db-lit-stats">
          <span><b>${rows}</b>datasets &amp; calculations</span>
          <span><b>${cites}</b>published references</span>
          <span><b>${nHouse}</b>NCOP’s own rules</span>
          <span><b>${cat.length}</b>groups</span>
        </div>
        <p>Every entry says what is measured, from which dataset, by what rule, where that rule was
        published, and <b>what it cannot tell you</b>. An entry marked <em>NCOP rule</em> was set here
        and is not drawn from a published standard. The 0–4 ladder itself is an NCOP proposal that
        <b>NDMA has not approved</b>.</p>
      </div>${body}`;
  }

  // How accurate the board actually is. Every other tab says what the board THINKS; this one
  // says how often it has been right, and names the lanes nobody has checked. The base rate
  // sits beside every hit rate on purpose: a "99.97% correct" rain score in a dry month is
  // what you get for forecasting nothing everywhere, and it means nothing.
  #accuracy() {
    const a = this.#doc.accuracy;
    if (!a) return `<p class="db-note">The accuracy record is not in this board build.</p>`;
    const doc = this.#doc;
    const pct = (v) => `${(v * 100).toFixed(0)}%`;
    const STATE = {
      measured: ["Measured", "ok", "Scored against a reanalysis, lead by lead."],
      published: ["Published only", "check", "The method has published skill; this board's own output has not been scored."],
      "not-checked": ["Not checked", "unavailable", "Nobody has scored this lane. Read its level as an opinion."],
    };
    const RANK = { measured: 0, published: 1, "not-checked": 2 };
    const n = a.lanes.reduce((m, l) => ({ ...m, [l.status]: (m[l.status] || 0) + 1 }), {});

    // Each test gets a card shaped like a literature entry: a number, the sample it was measured
    // on, the lead-by-lead table, then the two sentences that matter - what it says, and the
    // worst number in it. The worst number is a block of its own because it is the one a duty
    // officer needs before relying on the lane, not a footnote under the table.
    let seq = 0;
    const tests = a.tests.map((t) => {
      const first = t.skill?.[0];
      return `<article class="db-acc-test">
        <header class="db-lit-h">
          <span class="db-lit-no">${String(++seq).padStart(2, "0")}</span>
          <h5>${esc(t.name)}</h5>
          <span class="db-lit-tag" title="What the event scored is">${esc(t.event)}</span>
        </header>
        <p class="db-acc-sample">${esc(t.sample)}.</p>
        ${first ? `<div class="db-acc-kpi" title="At the shortest lead measured: ${first.lead} day${first.lead === 1 ? "" : "s"} ahead">
          <div><b>${first.r.toFixed(2)}</b><span>correlation</span></div>
          <div><b>${first.bias > 0 ? "+" : ""}${first.bias.toFixed(2)}</b><span>bias, ${esc(t.unit)}</span></div>
          <div><b>${pct(first.exact)}</b><span>same band</span></div>
          <div class="base"><b>${pct(first.base)}</b><span>base rate</span></div>
          <div><b>${pct(first.pod)}</b><span>events caught</span></div>
          <div class="${first.far >= 0.5 ? "bad" : ""}"><b>${pct(first.far)}</b><span>false alarms</span></div>
          <div><b>${first.pss.toFixed(2)}</b><span>skill over chance</span></div>
        </div>` : ""}
        <div class="db-tablewrap"><table class="db-table db-src db-nums"><thead><tr>
          <th title="Days ahead">Lead</th>
          <th title="Pearson correlation between forecast and reanalysis">r</th>
          <th title="Mean forecast minus mean reanalysis: positive means the forecast runs high">Bias (${esc(t.unit)})</th>
          <th title="Mean absolute error">MAE (${esc(t.unit)})</th>
          <th title="Forecast and reanalysis landed in the same NCOP band">Same band</th>
          <th class="db-acc-base" title="How often the event actually happened. Every rate to its right is meaningless without this.">Base rate</th>
          <th title="Probability of detection: share of real events the forecast caught">POD</th>
          <th title="False-alarm ratio: share of alerts that did not verify">FAR</th>
          <th title="Peirce skill score: 0 is no better than chance, 1 is perfect">PSS</th>
        </tr></thead><tbody>${t.skill.map((k) => `<tr>
          <td>${k.lead} ${k.lead === 1 ? "day" : "days"}</td><td>${k.r.toFixed(2)}</td>
          <td>${k.bias > 0 ? "+" : ""}${k.bias.toFixed(2)}</td><td>${k.mae.toFixed(2)}</td>
          <td>${pct(k.exact)}</td><td class="db-acc-base">${pct(k.base)}</td>
          <td>${pct(k.pod)}</td><td class="${k.far >= 0.5 ? "db-badnum" : ""}">${pct(k.far)}</td>
          <td>${k.pss.toFixed(2)}</td></tr>`).join("")}</tbody></table></div>
        <div class="db-acc-says"><span>What this says</span><p>${esc(t.verdict)}</p></div>
        <div class="db-lit-lim"><span>The worst number here</span><p>${esc(t.worst)}</p></div>
      </article>`;
    }).join("");

    // The lanes as cards rather than table rows, worst-known first: eighteen rows of prose in a
    // five-column table is unreadable in a 720px dock, and the status is the thing being looked
    // up. Sorted measured first so "what has actually been checked" is answered at a glance.
    const lanes = [...a.lanes].sort((x, y) =>
      (RANK[x.status] ?? 9) - (RANK[y.status] ?? 9) || String(doc.hazards[x.h] || x.h).localeCompare(String(doc.hazards[y.h] || y.h))
    ).map((l) => {
      const [word, cls, why] = STATE[l.status] || [l.status, "check", ""];
      return `<article class="db-acc-lane st-${cls}">
        <header><h6>${esc(doc.hazards[l.h] || l.h)}</h6>
          <span class="db-state st-${cls}"${why ? ` title="${esc(why)}"` : ""}>${esc(word)}</span></header>
        <dl>
          <dt>Built on</dt><dd>${esc(l.on)}</dd>
          <dt>What the check says</dt><dd>${esc(l.says)}</dd>
        </dl>
        <div class="db-acc-gap"><span>The gap</span><p>${esc(l.gap)}</p></div>
      </article>`;
    }).join("");

    const cites = (a.cites || []).length;
    return `<div class="db-lit-head">
        <div class="db-lit-stats">
          <span><b>${a.lanes.length}</b>hazard lanes on the board</span>
          <span><b>${n.measured || 0}</b>scored against reanalysis</span>
          <span><b>${n.published || 0}</b>published skill only</span>
          <span><b>${n["not-checked"] || 0}</b>never checked</span>
        </div>
        <p>${esc(a.headline)}</p>
      </div>

      <section class="db-lit-group">
        <header class="db-lit-gh"><h4>Measured skill</h4>
          <span class="db-lit-count">${a.tests.length} test${a.tests.length === 1 ? "" : "s"} · run ${esc(a.measured_on)}</span></header>
        <p class="db-lit-gnote">${esc(a.how)}</p>
        ${tests}
      </section>

      <section class="db-lit-group">
        <header class="db-lit-gh"><h4>Every lane, and what is known about it</h4>
          <span class="db-lit-count">${a.lanes.length} lanes</span></header>
        <p class="db-lit-gnote">Checked first, then the lanes carrying published skill only, then the ones nobody has scored. A lane that has never been checked is not a lane that is wrong - it is one whose level the room should read as an opinion, and the gap says what it would take to settle it.</p>
        <div class="db-acc-lanes">${lanes}</div>
      </section>

      <section class="db-lit-group">${this.#modelAgreement()}</section>

      ${this.#areaRule()}

      ${this.#calibration()}

      <section class="db-lit-group">
        <header class="db-lit-gh"><h4>How to read all of this</h4>
          <span class="db-lit-count">${cites} reference${cites === 1 ? "" : "s"}</span></header>
        <div class="db-acc-read">
          <div><span>Truth is a reanalysis, not a rain gauge</span><p>${esc(a.truth_note)}</p></div>
          <div><span>Scored on the grid, not per district</span><p>${esc(a.grid_note)}</p></div>
          ${a.tradeoff_note ? `<div><span>Fewer false alarms costs detection and lead time</span><p>${esc(a.tradeoff_note)}</p></div>` : ""}
        </div>
        ${cites ? `<details class="db-lit-src"><summary>${cites} reference${cites === 1 ? "" : "s"} behind these scores</summary>
          <ol class="db-cites">${a.cites.map((c) => `<li>${esc(c)}</li>`).join("")}</ol></details>` : ""}
      </section>`;
  }

  /** How often the second model picks the same band as ECMWF - measured, and conditioned.
   *
   *  The second column of this table is the one that matters. Unconditional agreement between
   *  two models over a dry Pakistan is as misleading as an unconditional hit rate: it was
   *  97.8% for gusts, against 9.4% once at least one of the two models actually raised a gale.
   */
  // Whether correcting the forecast against its own recent errors helps. Published even though
  // it is switched off: the measurement is the point, and a reader who is told the cold forecast
  // runs warm deserves to know by how much and what was done about it.
  #calibration() {
    const c = this.#doc?.accuracy?.calibration;
    if (!c) return "";
    const WHAT = {
      raw: "no correction (what the board serves today)",
      national: "one national offset per lead day",
      per_cell: "each cell's own error, subtracted",
      per_cell_x: "each cell's own error, as a multiplier",
    };
    const rows = (hz, res) => Object.keys(res).map((k) => {
      const s = res[k];
      const worse = k !== "raw" && s.mae > res.raw.mae;
      return `<tr><td>${esc(hz)}</td><td>${esc(WHAT[k] || k)}</td>
        <td>${s.bias > 0 ? "+" : ""}${s.bias}</td>
        <td class="${worse ? "db-badnum" : ""}">${s.mae}</td>
        <td>${s.base}</td><td>${s.raised}</td><td>${s.pod}</td>
        <td class="${s.far >= 0.5 ? "db-badnum" : ""}">${s.far}</td>
        <td>${s.csi}</td><td>${s.pss}</td></tr>`;
    }).join("");
    const where = (c.bias_by_observed || []).map((b) =>
      `<tr><td>${esc(b.band)}</td><td>${b.n.toLocaleString()}</td>
       <td>${b.bias > 0 ? "+" : ""}${b.bias}</td><td>${b.mae}</td></tr>`).join("");
    const decay = (c.decay || []).map((d) =>
      `<tr><td>${d.age_days} days old</td><td>${d.mae}</td><td>${d.csi}</td><td>${d.far}</td></tr>`).join("");
    const on = (c.enabled || []).length
      ? `Applied to: ${c.enabled.map(esc).join(", ")}.`
      : "Not applied to anything yet - see the verdict below.";
    return `<section class="db-lit-group">
      <header class="db-lit-gh"><h4>Would correcting the forecast against its own errors help?</h4>
        <span class="db-lit-count">measured ${esc(c.measured_on)}</span></header>
      <p class="db-acc-note">${esc(on)}</p>
      <div class="db-tablewrap"><table class="db-table db-src db-nums"><thead><tr>
        <th>field</th><th>correction</th>
        <th title="Forecast minus observed. Positive means the forecast reads too warm, or too wet.">bias</th>
        <th title="Mean absolute error. If this gets worse while CSI improves, the correction is only raising more alerts.">MAE</th>
        <th title="How often the event actually happened. Every rate to its right is meaningless without this.">base</th>
        <th title="Share of district-days the board would raise. Compare it with the base rate beside it.">raised</th>
        <th>POD</th><th>FAR</th><th>CSI</th>
        <th title="Peirce skill score: detection minus false-alarm rate.">PSS</th></tr></thead>
        <tbody>${rows("cold", c.cold)}${rows("rain", c.rain)}</tbody></table></div>
      <div class="db-acc-read">
        <div><span>Where the cold error actually is</span>
          <p>The error is not spread evenly, which is why one national number was rejected. By the
          observed lowest temperature of the day:</p>
          <div class="db-tablewrap"><table class="db-table db-src db-nums"><thead><tr>
            <th>observed</th><th>cell-days</th><th>bias °C</th><th>MAE °C</th></tr></thead>
            <tbody>${where}</tbody></table></div></div>
        <div><span>How fast a correction goes off</span><p>${esc(c.decay_note)}</p>
          <div class="db-tablewrap"><table class="db-table db-src db-nums"><thead><tr>
            <th>age when applied</th><th>MAE °C</th><th>CSI</th><th>FAR</th></tr></thead>
            <tbody>${decay}</tbody></table></div></div>
        <div><span>How it was measured</span><p>${esc(c.how)}</p></div>
        <div><span>The verdict</span><p>${esc(c.verdict)}</p></div>
      </div>
      <details class="db-lit-src"><summary>What the measurement found, in four parts</summary>
        <ol class="db-cites">${(c.findings || []).map((f) => `<li>${esc(f)}</li>`).join("")}</ol>
      </details></section>`;
  }
  // The 10% area rule measured against its two obvious alternatives. This is NOT the skill of a
  // lane: it is the skill of the step that turns every lane's grid into one level per district,
  // which board_accuracy's own grid note used to say had never been checked.
  #areaRule() {
    const r = this.#doc?.accuracy?.area_rule;
    if (!r) return "";
    const row = (hz, rules) => Object.keys(r.what).map((k) => {
      const s = rules[k] || {};
      const bad = s.far != null && s.far >= 0.5 ? " db-badnum" : "";
      return `<tr><td>${esc(hz)}</td><td>${esc(k)}${k === "area" ? " <b>(today)</b>" : ""}</td>
        <td>${s.base ?? "-"}</td><td>${s.raised ?? "-"}</td><td>${s.pod ?? "-"}</td>
        <td class="${bad.trim()}">${s.far ?? "-"}</td><td>${s.csi ?? "-"}</td><td>${s.pss ?? "-"}</td></tr>`;
    }).join("");
    return `<section class="db-lit-group">
      <header class="db-lit-gh"><h4>Is the 10% area rule the right rule?</h4>
        <span class="db-lit-count">measured ${esc(r.measured_on)}</span></header>
      <div class="db-tablewrap"><table class="db-table db-src db-nums"><thead><tr><th>hazard</th><th>rule</th><th title="How often the event actually happened. Every rate to its right is meaningless without this.">base</th>
        <th title="How often the rule fired at all. A rule that fires more often buys detection with false alarms.">raised</th>
        <th>POD</th><th>FAR</th><th>CSI</th><th title="Peirce skill score: detection minus false-alarm rate.">PSS</th></tr></thead>
        <tbody>${row("Rain", r.rain)}${row("Cold", r.cold)}</tbody></table></div>
      <div class="db-acc-read">
        <div><span>The verdict: leave it alone</span><p>${esc(r.verdict)}</p></div>
        ${(r.findings || []).map((f, i) => `<div><span>What it did show (${i + 1} of ${r.findings.length})</span><p>${esc(f)}</p></div>`).join("")}
        <div><span>How it was measured</span><p>${esc(r.how)}</p></div>
        <div><span>What the sample cannot support</span><p>${esc(r.sample_limit)}</p></div>
      </div></section>`;
  }

  #modelAgreement() {
    const m = this.#doc.models;
    if (!m || !m.rows?.length) return "";
    const doc = this.#doc;
    const name = { cold: "Cold", heat: "Heat", wind: "Strong wind", temp: "Average temperature", rain: "Heavy rain" };
    const order = ["cold", "heat", "wind", "temp", "rain"];
    const rows = [...m.rows].sort((a, b) =>
      (order.indexOf(a.h) - order.indexOf(b.h)) || String(a.m || "").localeCompare(String(b.m || ""))
    ).map((r) => {
      // Below one in three, two models picking the same band is barely better than chance
      // across a five-band ladder - worth flagging rather than printing flat.
      const weak = r.cond < 33;
      return `<tr>
        <td>${esc(doc.hazards?.[r.h] || name[r.h] || r.h)}</td>
        <td>${esc(r.m || "GFS")}${r.days ? ` <span class="db-mgspread">${r.days} d</span>` : ""}</td>
        <td><b class="${weak ? "db-badnum" : ""}">${r.cond.toFixed(1)}%</b></td>
        <td>${r.within1.toFixed(1)}%</td>
        <td>${r.base.toFixed(1)}%</td>
        <td>${r.all.toFixed(1)}%</td>
        <td>${r.bias > 0 ? "+" : ""}${r.bias.toFixed(2)} ${esc(r.unit)}</td>
        <td>${r.r.toFixed(3)}</td>
        <td>${esc(r.says)}</td></tr>`;
    }).join("");
    return `<header class="db-lit-gh"><h4>Does a second model agree?</h4>
        <span class="db-lit-count">measured ${esc(m.measured_on)}</span></header>
      <p class="db-lit-gnote">${esc(m.how)}</p>
      <div class="db-tablewrap"><table class="db-table db-src db-wide"><thead><tr>
        <th>Hazard</th>
        <th title="Which model was compared with ECMWF, and how many days ahead it reaches">Model</th>
        <th title="Share of district-days on which both models picked the same band, counting only the days when at least one of them was above Normal">Same band, when either fires</th>
        <th title="Allowing a one-band difference">Within one band</th>
        <th title="Share of district-days on which either model was above Normal at all">Base rate</th>
        <th title="Counting every district-day, including the quiet ones - the misleading figure">Same band, all days</th>
        <th title="How much the second model runs above or below ECMWF">Offset</th>
        <th title="Correlation of the two models' own numbers">r</th>
        <th>What that means</th></tr></thead><tbody>${rows}</tbody></table></div>
      ${m.how_extra ? `<p class="db-note">${esc(m.how_extra)}</p>` : ""}
      ${this.#snowAgreement(m.snow)}
      <div class="db-lit-lim"><span>What agreement is not</span><p>${esc(m.note)}</p></div>
      ${m.gaps?.length ? `<div class="db-acc-gap"><span>Where there is still only one model</span>
        <ul>${m.gaps.map((g) => `<li>${esc(g)}</li>`).join("")}</ul></div>` : ""}
      ${(m.cites || []).length ? `<details class="db-lit-src"><summary>${m.cites.length} reference${m.cites.length === 1 ? "" : "s"}</summary>
        <ol class="db-cites">${m.cites.map((c) => `<li>${esc(c)}</li>`).join("")}</ol></details>` : ""}`;
  }

  /** Snow's own block: three questions about snow, measured separately because they got
   *  three different answers. Kept out of the table above on purpose - that table's columns
   *  are band agreement on an amount, and two of these are not that. */
  #snowAgreement(sn) {
    if (!sn) return "";
    const f = sn.form, o = sn.occurrence, mb = sn.meteoblue, am = sn.amount;
    const row = (q, answer, measured, says, bad) => `<tr>
      <td>${esc(q)}</td>
      <td><b class="${bad ? "db-badnum" : ""}">${esc(answer)}</b></td>
      <td>${measured}</td>
      <td>${esc(says)}</td></tr>`;
    const rows = [
      f && row("Is it falling as snow?", "PMD WRF agrees",
        `r <b>${f.r.toFixed(3)}</b> on the share of the day's precipitation falling as snow; the two
         models agreed on whether the day was <b>mostly snow ${f.mostly.toFixed(1)}%</b> of the time
         (${f.n} district-days, offset ${f.bias > 0 ? "+" : ""}${f.bias.toFixed(1)} ${esc(f.unit)})`,
        f.says),
      o && row("Does anyone else expect snow at all?", "Five other centres agree",
        `Two or more of the five agree on <b>${o.when_ecmwf_snows.toFixed(1)}%</b> of the days ECMWF
         has snow, against <b>${o.when_ecmwf_dry.toFixed(1)}%</b> of the days it does not
         (${o.n.toLocaleString()} district-days; detection ${esc(o.pod)}, false alarms ${esc(o.far)})`,
        o.says),
      mb && row("Meteoblue's own snow band", "No longer counted against snow",
        `<b>${mb.hits}</b> agreements against <b>${mb.misses}</b> misses over ${mb.n} district-days
         — a detection rate of <b>${mb.pod.toFixed(1)}%</b>, where ECMWF crossed the same threshold
         on ${mb.ecmwf_rate.toFixed(1)}% of them`, mb.says, true),
      am && row("How much snow?", "Refused — ECMWF alone",
        `Where two models both have snow, the amounts barely correlate: ${esc(am.r)}`, am.says, true),
    ].filter(Boolean).join("");
    return `<h5>Snow: three questions, three different answers</h5>
      <div class="db-tablewrap"><table class="db-table db-src db-wide"><thead><tr>
        <th>What was asked of the other models</th>
        <th>What came back</th>
        <th title="Measured ${esc(sn.measured_on || "")}">Measured</th>
        <th>What that means</th></tr></thead><tbody>${rows}</tbody></table></div>
      <ul class="db-notes">${(sn.cites || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`;
  }

  // ------------------------------------------------------------- district view
  /** Districts whose name contains what has been typed, best (prefix) matches first. */
  #districtMatches(q) {
    const all = this.#doc?.districts || [];
    const t = (q || "").trim().toLowerCase();
    if (!t) return [];
    const pre = [], mid = [];
    for (const d of all) {
      const n = d.name.toLowerCase();
      if (n.startsWith(t)) pre.push(d); else if (n.includes(t)) mid.push(d);
    }
    return [...pre, ...mid];
  }

  /** A day-by-day bar chart for one measured quantity, coloured by the board's OWN daily level.
   *
   *  Two things are drawn, and they are deliberately not derived from each other. The bar
   *  HEIGHT is the number district_reports quotes for that day (the district mean, or its
   *  hottest / windiest cell where the spec is scored that way) - the same number the hazard
   *  chip prints. The bar COLOUR is the level district_reports assigned that day, which is the
   *  highest band covering at least 10% of the district's area, not a band of the mean. A
   *  district can sit at Severe frost on its high ground while its mean is mild, so re-banding
   *  the number here disagreed with the chip on 281 of 625 day/hazard pairs; now it cannot.
   *
   *  The dashed lines are the spec's own thresholds, drawn so the reader can see how far the
   *  quoted number sits from the next band. Cold series run the other way (colder is worse)
   *  and cross zero, so the baseline is drawn at zero and bars hang below it where they must.
   */
  #chart(meta, s, days) {
    const vals = s?.v || [], levels = s?.l || [];
    const nums = vals.filter((v) => v != null);
    if (!nums.length) return "";
    const bounds = meta.bounds || [], colors = meta.colors || [];
    const W = 100, H = 40, padL = 0, padB = 9;          // viewBox units; CSS scales it
    const lo = Math.min(0, ...nums, ...(meta.cold ? bounds : []));
    const hi = Math.max(0, ...nums, ...(meta.cold ? [] : [bounds[0] ?? 1]), lo + 1);
    const y = (v) => H - padB - ((v - lo) / (hi - lo)) * (H - padB - 2);
    const n = vals.length, bw = (W - padL) / n;
    // Only used where the record carried no level for that day: the number is all there is.
    const band = (v) => {
      if (v == null) return 0;
      let k = 0;
      for (const b of bounds) k += meta.cold ? (v <= b ? 1 : 0) : (v >= b ? 1 : 0);
      return k;
    };
    const lvl = (i) => (levels[i] == null ? band(vals[i]) : levels[i]);
    const zero = Math.min(H - padB, Math.max(2, y(0)));
    // Past this day the board will not put a LEVEL on this quantity, because its band did not
    // survive a change of run often enough (decision_board.HAZARD_HORIZON). The number is still
    // the model's and is still drawn, so a cold spell building on day 12 is visible - but the
    // bar is drawn hollow instead of filled with a level colour, because colouring it would be
    // claiming a band the measurement says is not there.
    const horizon = meta.horizon == null ? vals.length - 1 : meta.horizon;
    const bars = vals.map((v, i) => {
      if (v == null) return "";
      const x = padL + i * bw + bw * 0.18, w = bw * 0.64;
      const yv = y(v), top = Math.min(yv, zero), h = Math.max(0.8, Math.abs(zero - yv));
      const far = i > horizon;
      const col = colors[lvl(i)] || "#9ca3af";
      const lab = `${this.#shortDay(days[i], i)}: ${v} ${meta.unit}${far ? " - signal only, too far ahead for a level" : (meta.labels || [])[lvl(i)] ? ` - ${(meta.labels || [])[lvl(i)]}` : ""}`;
      const paint = far ? `fill="none" stroke="${col}" stroke-width="0.4" stroke-dasharray="1 0.8"` : `fill="${col}"`;
      return `<rect x="${x.toFixed(2)}" y="${top.toFixed(2)}" width="${w.toFixed(2)}" height="${h.toFixed(2)}" ${paint} rx="0.6"><title>${esc(lab)}</title></rect>`;
    }).join("");
    // Threshold lines for the bands that actually fall inside the drawn range.
    const lines = bounds.map((b, k) => (b > lo && b < hi)
      ? `<line x1="0" x2="${W}" y1="${y(b).toFixed(2)}" y2="${y(b).toFixed(2)}" stroke="${colors[k + 1] || "#888"}" stroke-width="0.35" stroke-dasharray="1.5 1.5" opacity="0.8"></line>` : "").join("");
    const base = `<line x1="0" x2="${W}" y1="${zero.toFixed(2)}" y2="${zero.toFixed(2)}" stroke="currentColor" stroke-width="0.35" opacity="0.45"></line>`;
    const labels = vals.map((v, i) => v == null ? "" :
      `<text x="${(padL + i * bw + bw / 2).toFixed(2)}" y="${(H - 2.5).toFixed(2)}" text-anchor="middle" font-size="3.4" fill="currentColor" opacity="0.85">${v}</text>`).join("");
    // Every second model's curve on the same axis. They are the same quantity, read on the
    // same bands (board_models), which is the only reason they can share an axis. Drawn as
    // lines rather than bars so they read as second opinions and not as second measurements,
    // and absent for snow and rain, where no other model has a comparable field (see
    // decision_board._SECOND_OF). Each model gets its own colour and dash so three curves
    // stay separable; these are series colours, never hazard colours.
    const others = (Array.isArray(s?.o) ? s.o : s?.o ? [s.o] : [])
      .filter((o) => o?.v?.some((v) => v != null));
    let second = "", legend = "";
    others.forEach((o, j) => {
      const col = MG_COLORS[j % MG_COLORS.length], dash = MODEL_DASH[j % MODEL_DASH.length];
      const pts = o.v.map((v, i) => v == null ? null
        : `${(padL + i * bw + bw / 2).toFixed(2)},${y(v).toFixed(2)}`).filter(Boolean);
      if (pts.length < 1) return;
      if (pts.length > 1) {
        second += `<polyline points="${pts.join(" ")}" fill="none" stroke="${col}"
          stroke-width="0.7" stroke-linejoin="round" opacity="0.95" stroke-dasharray="${dash}"></polyline>`;
      }
      second += o.v.map((v, i) => v == null ? "" :
        `<circle cx="${(padL + i * bw + bw / 2).toFixed(2)}" cy="${y(v).toFixed(2)}" r="0.7" fill="${col}" opacity="0.95"><title>${esc(`${o.m} ${this.#shortDay(days[i], i)}: ${v} ${meta.unit}`)}</title></circle>`).join("");
      const spread = o.v.map((v, i) => v == null || vals[i] == null ? null : Math.abs(v - vals[i]))
        .filter((x) => x != null);
      const worst = spread.length ? Math.max(...spread).toFixed(1) : null;
      const reach = o.v.filter((v) => v != null).length;
      legend += `<span class="db-chart2nd" style="--db-mc:${col}">${esc(o.m)}${worst ? ` · up to ${worst} ${esc(meta.unit)} apart` : ""}${reach < vals.length ? ` · ${reach} day${reach === 1 ? "" : "s"}` : ""}</span>`;
    });
    const head = days.map((d, i) => `<span>${esc(this.#shortDay(d, i))}</span>`).join("");
    // The headline is the week's worst LEVEL, and the number beside it is the worst reading
    // among the days AT that level. Quoting the first such day read "Severe frost -14.4" over
    // a Skardu week that reaches -27, and "Severe frost -0.7" over Haveli - an understatement
    // in the one place an operator looks first. The week's biggest number is not used either:
    // it can sit on a lower-level day.
    let wi = -1;
    vals.forEach((v, i) => {
      if (v == null || i > horizon) return;     // never headline a day past the level horizon
      if (wi < 0 || lvl(i) > lvl(wi)) { wi = i; return; }
      if (lvl(i) === lvl(wi) && (meta.cold ? v < vals[wi] : v > vals[wi])) wi = i;
    });
    const wk = wi < 0 ? 0 : lvl(wi), wc = colors[wk] || "#9ca3af";
    return `<div class="db-chart">
      <div class="db-charthead"><b>${esc(meta.label)}</b><span>${esc(meta.unit)}</span>
        <span class="db-lvl sm" style="background:${wc};color:${textOn(wc)}">${esc((meta.labels || [])[wk] || "")}${wi < 0 ? "" : ` ${vals[wi]}`}</span>${legend}</div>
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(meta.label)} by day">${lines}${base}${bars}${second}${labels}</svg>
      <div class="db-chartdays">${head}</div>
      ${meta.caution ? `<div class="db-chartnote db-warn">${esc(meta.caution)}</div>` : ""}
      ${meta.what ? `<div class="db-chartnote">${esc(meta.what)}, in ${esc(meta.unit)}${meta.stat === "max" ? " (the district's most exposed cell)" : " (district average)"}. Bar colour is the level for that day, which is the worst band covering at least a tenth of the district - so a coloured bar can sit under a mild average. Dashed horizontal lines are the thresholds themselves.${horizon < vals.length - 1 ? ` The last ${vals.length - 1 - horizon} bar${vals.length - horizon > 2 ? "s are" : " is"} drawn hollow: that far ahead two ECMWF runs a day apart no longer put the same day in the same band often enough, so the number is shown as a signal and no level is claimed from it.` : ""}${others.length ? ` The dotted curve${others.length > 1 ? "s are" : " is"} ${esc(others.map((o) => o.m).join(", "))}, read on the same bands by the same rule: where the models part company the forecast is less settled than one line would suggest.${others.some((o) => o.v.filter((v) => v != null).length < vals.length) ? " A curve that stops short is a model that does not reach that far." : ""}` : ""}</div>` : ""}
    </div>`;
  }

  /** One panel of the multi-centre meteogram: every centre's line for one quantity.
   *
   *  A meteogram in operational practice is a stack of panels on one shared time axis, and
   *  what makes a MULTI-CENTRE one worth reading is the spread between the lines: where the
   *  centres agree the forecast is settled, where they fan out it is not. That is the
   *  standard reading of ensemble spread (WMO-No. 1091, 2012) and the reason more than one
   *  centre is carried at all (Hagedorn et al. 2005; Park et al. 2008 on TIGGE).
   *
   *  The left half is the week that has gone and the right half the week ahead, on one axis,
   *  so a reader can see whether the models have been tracking reality before trusting what
   *  they say next. The past is each centre's own analysis, not a gauge - the panel says so.
   */
  #mgPanel(v, rows, doc, cursor, norm) {
    const days = doc.days, n = days.length, cut = doc.first_forecast ?? 0;
    const names = Object.keys(rows);
    const all = names.flatMap((m) => rows[m]).filter((x) => x != null);
    if (!all.length) return "";
    const bounds = (v.bounds || []).filter((b) => Number.isFinite(b));
    const W = 100, H = 34, padB = 6;
    const lo = Math.min(0, ...all, ...(v.cold ? bounds : []));
    const hi = Math.max(0, ...all, ...(v.cold ? [] : bounds.slice(0, 1)), lo + 1);
    const x = (i) => ((i + 0.5) / n) * W;
    const y = (val) => H - padB - ((val - lo) / (hi - lo)) * (H - padB - 2);
    // Thresholds the board actually grades this quantity on, where they fall in range.
    const thr = bounds.map((b, k) => (b > lo && b < hi)
      ? `<line x1="0" x2="${W}" y1="${y(b).toFixed(2)}" y2="${y(b).toFixed(2)}" stroke="${(v.colors || [])[k + 1] || "#888"}" stroke-width="0.3" stroke-dasharray="1.4 1.4" opacity="0.75"></line>` : "").join("");
    // The past is shaded, so "what happened" is never mistaken for "what is forecast".
    const pastBox = cut > 0
      ? `<rect x="0" y="0" width="${(x(cut - 0.5)).toFixed(2)}" height="${H - padB}" class="db-mgpast"></rect>` : "";
    const nowLine = `<line x1="${x(cut - 0.5).toFixed(2)}" x2="${x(cut - 0.5).toFixed(2)}" y1="0" y2="${H - padB}" stroke="currentColor" stroke-width="0.4" opacity="0.6"></line>`;
    const zero = (lo < 0 && hi > 0)
      ? `<line x1="0" x2="${W}" y1="${y(0).toFixed(2)}" y2="${y(0).toFixed(2)}" stroke="currentColor" stroke-width="0.3" opacity="0.35"></line>` : "";
    // The band between the highest and lowest centre on each day, filled. Six lines crossing
    // each other is the thing that makes a multi-centre meteogram hard to read; the band is
    // the spread itself, which is what the page is actually for (WMO-No. 1091, 2012), and the
    // lines stay on top of it for anyone who wants to know WHICH centre is which.
    const bandPts = [];
    const bandLo = [];
    for (let i = 0; i < n; i++) {
      const col = names.map((m) => rows[m][i]).filter((q) => q != null);
      if (col.length < 2) continue;
      bandPts.push(`${x(i).toFixed(2)},${y(Math.max(...col)).toFixed(2)}`);
      bandLo.unshift(`${x(i).toFixed(2)},${y(Math.min(...col)).toFixed(2)}`);
    }
    const band = bandPts.length > 1
      ? `<polygon points="${bandPts.concat(bandLo).join(" ")}" class="db-mgband"></polygon>` : "";
    // The normal for the time of year, where NASA POWER's grid cell was measured to sit at
    // this district's elevation at all. A long dash so it never reads as a forecast.
    const normal = norm == null || !(norm > lo && norm < hi) ? "" :
      `<line x1="0" x2="${W}" y1="${y(norm).toFixed(2)}" y2="${y(norm).toFixed(2)}" class="db-mgnorm"></line>
       <text x="${(W - 0.6).toFixed(2)}" y="${(y(norm) - 0.9).toFixed(2)}" text-anchor="end" font-size="2.6" class="db-mgnormtx">normal ${norm}</text>`;
    const lines = names.map((m, mi) => {
      const col = MG_COLORS[mi % MG_COLORS.length];
      const ref = m === "ECMWF";
      const pts = rows[m].map((val, i) => val == null ? null : `${x(i).toFixed(2)},${y(val).toFixed(2)}`);
      // Split on gaps: a centre that stops at day 6 must not be joined across the hole.
      const runs = [];
      let cur = [];
      for (const pt of pts) { if (pt) cur.push(pt); else { if (cur.length > 1) runs.push(cur); cur = []; } }
      if (cur.length > 1) runs.push(cur);
      return runs.map((r) => `<polyline points="${r.join(" ")}" fill="none" stroke="${col}" stroke-width="${ref ? 0.9 : 0.55}" stroke-linejoin="round" opacity="${ref ? 1 : 0.8}"${ref ? "" : ' stroke-dasharray="2 1.2"'} class="db-mgline"></polyline>`).join("");
    }).join("");
    // The spread, as two numbers: the widest single day, and the TYPICAL day.
    //
    // Only the typical one may be compared with the sampling floor. The floor is a mean
    // absolute difference between two samplings of one model on one day, so the maximum over
    // six centres and fifteen days clears it almost always - flagging on the maximum lit up
    // every quantity in every district, including Badin's rain at 0.6 mm against a floor of
    // 0.54. The median daily spread is the like-for-like figure, and a median above the floor
    // means the centres genuinely disagree on most days rather than on one.
    const spreads = [];
    let worst = 0, worstDay = null;
    for (let i = 0; i < n; i++) {
      const col = names.map((m) => rows[m][i]).filter((q) => q != null);
      if (col.length < 2) continue;
      const dd = Math.max(...col) - Math.min(...col);
      spreads.push(dd);
      if (dd > worst) { worst = dd; worstDay = i; }
    }
    spreads.sort((a, b) => a - b);
    const typical = spreads.length ? spreads[Math.floor(spreads.length / 2)] : 0;
    const beyond = v.floor != null && typical > v.floor;
    return `<div class="db-mgpanel">
      <div class="db-mghead"><b>${esc(v.label)}</b><span>${esc(v.unit || "")}</span>
        ${worstDay == null ? "" : `<span class="db-mgspread${beyond ? " wide" : ""}" title="${esc(v.floor == null ? "No sampling floor has been measured for this quantity" : beyond ? `On a typical day the centres differ by ${typical.toFixed(1)} ${v.unit}, more than the ${v.floor} ${v.unit} one model differs by when sampled two ways - so they genuinely disagree` : `On a typical day the centres differ by ${typical.toFixed(1)} ${v.unit}, within the ${v.floor} ${v.unit} one model differs by when sampled two ways - so this is mostly sampling`)}">${typical.toFixed(1)} apart on a typical day, up to ${worst.toFixed(1)} ${esc(v.unit || "")} on ${esc(this.#shortDay(days[worstDay], worstDay - cut))}</span>`}</div>
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(v.label)}, every centre">
        ${pastBox}${thr}${zero}${band}${normal}${lines}${nowLine}${cursor}
      </svg>
      ${v.note ? `<div class="db-chartnote">${esc(v.note)}</div>` : ""}
    </div>`;
  }

  /** Chance of snow, read off the centres already on the page.
   *
   *  A probability made by counting how many models of a set say a thing is the standard way
   *  a multi-model probability is produced (WMO-No. 1091, 2012), and it costs nothing extra
   *  here because all six snow series are already loaded. The second row is the temperature
   *  cross-check against the 1.0 degC rain-snow threshold of Jennings et al. (2018), which is
   *  why a day can have precipitation and no snow.
   */
  #mgSnow(doc) {
    const c = doc.chance;
    if (!c) return "";
    const days = doc.days, n = days.length, cut = doc.first_forecast ?? 0;
    if (c.quiet) {
      return `<div class="db-mgpanel">
        <div class="db-mghead"><b>Chance of snow</b><span>%</span>
          <span class="db-mgspread">none of the centres expects snow this week</span></div>
        <div class="db-chartnote">${esc(c.note)}</div></div>`;
    }
    const W = 100, H = 26, padB = 6;
    const bw = W / n;
    const y = (pc) => H - padB - (pc / 100) * (H - padB - 2);
    const bars = (c.snow || []).map((pc, i) => {
      if (pc == null) return "";
      const cnt = (c.counts || [])[i];
      const lab = `${this.#shortDay(days[i], i - cut)}: ${pc}% chance of snow${cnt ? ` (${cnt[0]} of ${cnt[1]} centres)` : ""}`;
      return `<rect x="${(i * bw + bw * 0.2).toFixed(2)}" y="${y(pc).toFixed(2)}" width="${(bw * 0.6).toFixed(2)}" height="${Math.max(0.6, H - padB - y(pc)).toFixed(2)}" class="db-mgsnowbar" rx="0.5"><title>${esc(lab)}</title></rect>`;
    }).join("");
    const coldPts = (c.cold || []).map((pc, i) => pc == null ? null
      : `${(i * bw + bw / 2).toFixed(2)},${y(pc).toFixed(2)}`).filter(Boolean);
    const cold = coldPts.length > 1
      ? `<polyline points="${coldPts.join(" ")}" class="db-mgcold" fill="none"></polyline>` : "";
    const pastBox = cut > 0
      ? `<rect x="0" y="0" width="${(cut * bw).toFixed(2)}" height="${H - padB}" class="db-mgpast"></rect>` : "";
    const nowLine = `<line x1="${(cut * bw).toFixed(2)}" x2="${(cut * bw).toFixed(2)}" y1="0" y2="${H - padB}" stroke="currentColor" stroke-width="0.4" opacity="0.6"></line>`;
    const peak = Math.max(...(c.snow || []).filter((q) => q != null).map(Number), 0);
    const nums = (c.snow || []).map((pc, i) => pc == null ? "" :
      `<text x="${(i * bw + bw / 2).toFixed(2)}" y="${(H - 1.6).toFixed(2)}" text-anchor="middle" font-size="3" fill="currentColor" opacity="0.8">${pc}</text>`).join("");
    return `<div class="db-mgpanel">
      <div class="db-mghead"><b>Chance of snow</b><span>%</span>
        <span class="db-mgspread">peaks at ${peak}% this week</span>
        <span class="db-mgkey sm"><i class="line cold"></i>at or below ${c.rain_snow_c} °C</span></div>
      <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Chance of snow by day">
        ${pastBox}${bars}${cold}${nowLine}${nums}<rect class="db-mgcursor" x="0" y="0" width="${bw.toFixed(2)}" height="${(H - padB).toFixed(2)}"></rect>
      </svg>
      <div class="db-chartnote">${esc(c.note)}</div>
    </div>`;
  }

  /** The texture of the week from one centre: humidity, chance of precipitation, wind, cloud.
   *
   *  These are not multi-model comparisons and do not pretend to be - they are one centre's
   *  detail, labelled with the centre's name. Asking six centres for them would have
   *  multiplied the cost of the page for no extra reading.
   */
  #mgDetail(doc) {
    const det = doc.detail;
    if (!det?.rows?.length) return "";
    const days = doc.days, n = days.length, cut = doc.first_forecast ?? 0;
    const dirRow = det.rows.find((r) => r.k === "dir");
    const norm = {};
    for (const [, nv] of Object.entries((doc.normals?.values) || {})) {
      for (const k of nv.applies || []) norm[k] = nv.v;
    }
    const rows = det.rows.filter((r) => r.k !== "dir").map((r) => {
      const nums = r.v.filter((q) => q != null);
      if (!nums.length) return "";
      const W = 100, H = 18, padB = 5.5;
      const pct = r.unit === "%";
      const lo = pct ? 0 : Math.min(...nums, norm[r.k] ?? Infinity);
      const hi = Math.max(pct ? 100 : Math.max(...nums), norm[r.k] ?? -Infinity, lo + 1);
      const x = (i) => ((i + 0.5) / n) * W;
      const y = (val) => H - padB - ((val - lo) / (hi - lo)) * (H - padB - 1.5);
      const pts = r.v.map((val, i) => val == null ? null : `${x(i).toFixed(2)},${y(val).toFixed(2)}`);
      const runs = []; let cur = [];
      for (const pt of pts) { if (pt) cur.push(pt); else { if (cur.length > 1) runs.push(cur); cur = []; } }
      if (cur.length > 1) runs.push(cur);
      const foot = (pt) => `${pt.split(",")[0]},${(H - padB).toFixed(2)}`;
      const area = runs.map((rr) => `<polygon points="${[foot(rr[0]), ...rr, foot(rr[rr.length - 1])].join(" ")}" class="db-mgfill"></polygon>`).join("");
      const line = runs.map((rr) => `<polyline points="${rr.join(" ")}" class="db-mgdline" fill="none"></polyline>`).join("");
      const dots = r.v.map((val, i) => val == null ? "" :
        `<circle cx="${x(i).toFixed(2)}" cy="${y(val).toFixed(2)}" r="0.55" class="db-mgdot"><title>${esc(`${this.#shortDay(days[i], i - cut)}: ${val} ${r.unit}`)}</title></circle>`).join("");
      const nline = norm[r.k] == null || !(norm[r.k] > lo && norm[r.k] < hi) ? "" :
        `<line x1="0" x2="${W}" y1="${y(norm[r.k]).toFixed(2)}" y2="${y(norm[r.k]).toFixed(2)}" class="db-mgnorm"></line>`;
      const pastBox = cut > 0
        ? `<rect x="0" y="0" width="${x(cut - 0.5).toFixed(2)}" height="${H - padB}" class="db-mgpast"></rect>` : "";
      const nowLine = `<line x1="${x(cut - 0.5).toFixed(2)}" x2="${x(cut - 0.5).toFixed(2)}" y1="0" y2="${H - padB}" stroke="currentColor" stroke-width="0.4" opacity="0.5"></line>`;
      const nums2 = r.v.map((val, i) => val == null ? "" :
        `<text x="${x(i).toFixed(2)}" y="${(H - 1.2).toFixed(2)}" text-anchor="middle" font-size="2.9" fill="currentColor" opacity="0.8">${Math.round(val)}</text>`).join("");
      return `<div class="db-mgdet">
        <div class="db-mgdethead"><b>${esc(r.label)}</b><span>${esc(r.unit)}</span>
          ${norm[r.k] == null ? "" : `<em>normal ${norm[r.k]} ${esc(r.unit)}</em>`}</div>
        <svg viewBox="0 0 100 ${H}" preserveAspectRatio="none" role="img" aria-label="${esc(r.label)} by day">
          ${pastBox}${area}${nline}${line}${dots}${nowLine}${nums2}
        </svg>
        <div class="db-chartnote">${esc(r.about)}</div>
      </div>`;
    }).join("");
    const arrows = !dirRow ? "" : `<div class="db-mgdet">
      <div class="db-mgdethead"><b>${esc(dirRow.label)}</b><span>direction</span></div>
      <div class="db-mgdirs">${dirRow.v.map((deg, i) => deg == null ? `<span></span>`
        : `<span title="${esc(`${this.#shortDay(days[i], i - cut)}: from the ${COMPASS_WORD(deg)} (${Math.round(deg)}°)`)}"><i style="transform:rotate(${Math.round(Number(deg) + 180)}deg)">↑</i><em>${COMPASS(deg)}</em></span>`).join("")}</div>
      <div class="db-chartnote">${esc(dirRow.about)} The arrow points the way the wind is blowing.</div>
    </div>`;
    return `<details class="db-mgdetails"><summary>The week in detail — ${esc(det.model)} only (${det.rows.length} more readings)</summary>
      ${rows}${arrows}</details>`;
  }

  /** The whole animated multi-centre meteogram for the district that is open. */
  #meteogram(d, hazards) {
    const doc = this.#mg.get(d.name);
    if (!doc) {
      const st = this.#mgState.get(d.name);
      if (st === "quota") return `<p class="db-note">${esc(this.#mgReason.get(d.name) || "")}</p>`;
      if (st === "failed") return `<p class="db-note db-warn">${esc(this.#mgReason.get(d.name) || `The other forecast centres could not be reached for ${d.name}.`)}</p>`;
      this.#loadMeteogram(d.name);
      return `<p class="db-note">Reading the other forecast centres for ${esc(d.name)}…</p>`;
    }
    const want = hazards && hazards.size ? hazards : null;
    const vars = (doc.vars || []).filter((v) => doc.series?.[v.k] && (!want || (v.h && want.has(v.h))));
    if (!vars.length) return `<p class="db-note">None of the hazards selected has a measured curve the other centres also publish.</p>`;
    const n = doc.days.length;
    // The animation is a CSS keyframe on one rect per panel, so a paused meteogram costs
    // nothing at all: no timer, no re-render, no JavaScript running between frames.
    const cursor = `<rect class="db-mgcursor" x="0" y="0" width="${(100 / n).toFixed(2)}" height="28"></rect>`;
    // The normal for the time of year, matched to the panels it was measured on. Dropped
    // entirely where NASA POWER's cell was measured not to sit at this district's elevation.
    const norm = {};
    for (const [, nv] of Object.entries((doc.normals?.values) || {})) {
      for (const k of nv.applies || []) norm[k] = nv.v;
    }
    const panels = vars.map((v) => this.#mgPanel(v, doc.series[v.k], doc, cursor, norm[v.k])).join("");
    const snow = (!want || want.has("snow")) ? this.#mgSnow(doc) : "";
    const axis = doc.days.map((day, i) => `<span class="${i < (doc.first_forecast ?? 0) ? "past" : ""}">${esc(this.#shortDay(day, i - (doc.first_forecast ?? 0)))}</span>`).join("");
    const centres = (doc.centres || []).map((c, i) =>
      `<span class="db-mgkey" title="${esc(c.about)}"><i style="background:${MG_COLORS[i % MG_COLORS.length]}"></i>${esc(c.m)}</span>`).join("");
    return `<div class="db-mg${this.#mgPlay ? " playing" : ""}">
      <div class="db-mgbar">
        <button type="button" class="db-btn" data-db-act="mgplay">${this.#mgPlay ? "Pause" : "Play the week"}</button>
        <div class="db-mgkeys">${centres}</div>
      </div>
      ${panels}${snow}
      <div class="db-mgaxis">${axis}</div>
      ${this.#mgDetail(doc)}
      ${doc.fallback_note ? `<p class="db-note db-warn">${esc(doc.fallback_note)}</p>` : ""}
      ${doc.stale_note ? `<p class="db-note db-warn">${esc(doc.stale_note)} Taken ${esc(num(Math.round((doc.stale_seconds || 0) / 3600)))} h ago.</p>` : ""}
      <p class="db-note">${esc(doc.past_note)}</p>
      <p class="db-note">${esc(doc.point_note)}</p>
      ${doc.normals ? `<p class="db-note${doc.normals.usable === false ? " db-warn" : ""}">${esc(doc.normals.note)}${doc.normals.usable === false ? "" : ` Source: ${esc(doc.normals.source)}.`}</p>` : ""}
    </div>`;
  }

  #shortDay(iso, i) {
    if (i === 0) return "Today";
    const d = new Date(`${iso}T00:00:00Z`);
    if (Number.isNaN(+d)) return String(iso).slice(5);
    const wd = d.toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
    // The meteogram runs a week into the past, where a bare weekday is ambiguous: "Thu"
    // could be four days ago or three days ahead.
    return i < 0 ? `${wd} ${iso.slice(5)}` : wd;
  }

  /** The charts that apply to the hazards asked for (all measured ones when none are given). */
  #charts(d, hazards) {
    const doc = this.#doc;
    const days = doc.series_days || [], meta = doc.series_meta || [], ser = d.series;
    if (!days.length || !ser) return "";
    const want = hazards && hazards.size ? hazards : null;
    const out = meta.filter((m) => ser[m.k] && (!want || (m.h && want.has(m.h))))
      .map((m) => this.#chart(m, ser[m.k], days)).join("");
    return out;
  }

  /** Level per hazard for each day of the week, as a compact grid. */
  #weekGrid(d) {
    const doc = this.#doc;
    const days = doc.series_days || [];
    if (!days.length) return "";
    const byH = {};
    for (const e of d.hazards || []) {
      const k = e.day ?? 0;
      if (k < 0 || k >= days.length) continue;
      (byH[e.h] ||= {});
      if (!byH[e.h][k] || e.lvl > byH[e.h][k].lvl) byH[e.h][k] = e;
    }
    const keys = Object.keys(byH).sort((a, b) =>
      Math.max(...Object.values(byH[b]).map((e) => e.lvl)) - Math.max(...Object.values(byH[a]).map((e) => e.lvl)));
    if (!keys.length) return `<p class="db-note">Nothing above Normal anywhere in the week for this district.</p>`;
    const head = days.map((x, i) => `<th>${esc(this.#shortDay(x, i))}</th>`).join("");
    const rows = keys.map((h) => `<tr><td>${esc(doc.hazards[h] || h)}</td>${days.map((_x, i) => {
      const e = byH[h][i];
      if (!e) return `<td class="db-wk0"></td>`;
      const c = doc.colors[e.lvl];
      return `<td class="db-wkc" style="background:${c};color:${textOn(c)}" title="${esc(`${doc.ladder[e.lvl]} — ${e.v} (${e.src})`)}">${e.lvl}</td>`;
    }).join("")}</tr>`).join("");
    // 420px minimum against a 720px dock that the reader can narrow: it needs the scroller.
    return `<div class="db-tablewrap"><table class="db-table db-week2"><thead><tr><th>Hazard</th>${head}</tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  /** Every reading the board holds for this district, as numbers rather than prose. */
  #valueTable(d, hazards) {
    const doc = this.#doc;
    const want = hazards && hazards.size ? hazards : null;
    const rows = (d.hazards || []).filter((e) => !want || want.has(e.h))
      .sort((a, b) => (b.lvl - a.lvl) || ((a.day ?? 0) - (b.day ?? 0)))
      .map((e) => {
        const c = doc.colors[e.lvl];
        return `<tr><td>${esc(doc.hazards[e.h] || e.h)}</td>
          <td><span class="db-lvl sm" style="background:${c};color:${textOn(c)}">${esc(doc.ladder[e.lvl])}</span></td>
          <td>${esc(whenTxt(e.day))}</td><td>${esc(e.v)}</td>
          <td>${esc(e.src)}</td><td>${e.conf == null ? "" : Math.round(e.conf * 100) + "%"}</td></tr>`;
      }).join("");
    if (!rows) return `<p class="db-note">No readings above Normal for the hazards selected.</p>`;
    return `<table class="db-table db-src"><thead><tr><th>Hazard</th><th>Level</th><th>When</th>
      <th>Reading</th><th>Source</th><th>Confidence</th></tr></thead><tbody>${rows}</tbody></table>`;
  }

  #districtView() {
    const doc = this.#doc, ui = this.#ui;
    const hits = this.#districtMatches(ui.dq);
    const d = (doc.districts || []).find((x) => x.name === ui.dsel);
    const list = !ui.dq.trim() ? ""
      : hits.length ? `<div class="db-dhits">${hits.slice(0, 12).map((h) =>
          `<button type="button" class="db-clr${h.name === ui.dsel ? " on" : ""}" data-db-act="dpick" data-name="${esc(h.name)}">${esc(h.name)} <small>${esc(h.province)}</small></button>`).join("")}</div>`
        : `<p class="db-note">No district matches “${esc(ui.dq)}”.</p>`;
    const search = `<div class="db-dsearch">
      <input type="search" data-db-ui="dq" value="${esc(ui.dq)}" placeholder="Type a district name…"
             aria-label="Find a district" autocomplete="off" list="db-dlist">
      <datalist id="db-dlist">${(doc.districts || []).map((x) => `<option value="${esc(x.name)}"></option>`).join("")}</datalist>
    </div>${list}`;

    if (!d) return `<h4>One district in detail</h4>
      <p class="db-note">Type a district name to see its whole week: the level for every hazard on every day, the forecast numbers behind those levels as charts, and every reading with its source and confidence.</p>
      ${search}`;

    const sel = ui.hazards;
    const charts = this.#charts(d, sel);
    const chosen = sel.size ? [...sel].map((h) => doc.hazards[h] || h).join(", ") : "all hazards";
    const worst = Math.max(0, ...(d.hazards || []).filter((e) => !this.#lane(e.h)).map((e) => e.lvl));
    const wc = doc.colors[worst];
    return `${search}
      <div class="db-cardhead"><div><b>${esc(d.name)}</b><small>${esc(d.province)}${d.population ? ` · ${people(d.population)} people` : ""}</small></div>
        <span class="db-lvl" style="background:${wc};color:${textOn(wc)}">${esc(doc.ladder[worst])}</span></div>
      <button type="button" class="db-btn" data-db-act="zoom" data-name="${esc(d.name)}">Zoom to district</button>

      <h4>The week, hazard by hazard</h4>
      <p class="db-note">Level 0–4 for each day. Hover a cell for the reading behind it.</p>
      ${this.#weekGrid(d)}

      <h4>The numbers behind the levels</h4>
      <p class="db-note">Showing ${esc(chosen)}. ${charts ? "Bar height is the number the forecast gives; bar colour is that day's level. Hover a bar for both." : ""}</p>
      ${charts || `<p class="db-note">No measured series for ${esc(chosen)}. Rain, snow, heat, cold and wind come from ECMWF district reports and can be charted; air, fog, floods, glacial lakes, food, drought and the PMD lane are levels from other products or from categorical rules, so there is no curve to draw without inventing one.</p>`}

      <h4>What the other forecast centres say</h4>
      <p class="db-note">Six centres on one axis, the week behind and the week ahead. The solid
      line is ECMWF, the model the levels above come from; the dotted lines are the others. Where
      they fan out, the forecast is less settled than a single line makes it look.</p>
      ${this.#meteogram(d, sel)}

      <h4>Every reading</h4>
      ${this.#valueTable(d, sel)}
      ${this.#background({ per: [], d })}${this.#riskCard(d)}`;
  }

  /* The Sources & method tab. Same chrome as Literature and Accuracy, because the three answer
   * one question between them: where a number came from, how it was turned into a level, and how
   * often that has been right. Sources are sorted PROBLEMS FIRST - with 54 of them, "which feed
   * is down" is the question being asked, and it should not need scrolling to find.
   */
  #method() {
    const doc = this.#doc;
    const STATE = {
      ok: ["Up to date", "ok"], stale: ["Stale", "check"], preparing: ["Being prepared", "check"],
      unavailable: ["Unavailable", "unavailable"], check: ["Check", "check"],
    };
    const RANK = { unavailable: 0, stale: 1, check: 2, preparing: 3, ok: 4 };
    const n = doc.sources.reduce((m, x) => ({ ...m, [x.state]: (m[x.state] || 0) + 1 }), {});
    const trouble = (n.unavailable || 0) + (n.stale || 0) + (n.check || 0);

    const src = [...doc.sources].sort((a, b) =>
      (RANK[a.state] ?? 9) - (RANK[b.state] ?? 9) || String(a.label).localeCompare(String(b.label))
    ).map((x) => {
      const [word, cls] = STATE[x.state] || [x.state, "check"];
      return `<tr><td>${esc(x.label)}</td>
        <td><span class="db-state st-${cls}">${esc(word)}</span></td>
        <td class="db-num">${esc(x.as_of ? ago(x.as_of) : "—")}</td>
        <td>${esc(x.detail || "")}</td></tr>`;
    }).join("");

    const map = Object.entries(doc.mappings)
      .map(([k, v]) => `<tr><td>${esc(doc.hazards[k] || k)}</td><td>${esc(v)}</td></tr>`).join("");

    const RANKING = [
      ["Worst level first", "the default",
       "The district's highest level across the hazards selected; ties broken by the number of hazards at Warning or worse, people in the affected area, the soonest time, then confidence. A single Severe hazard is never ranked below a district whose worst is Warning."],
      ["Priority index", "0–100",
       "Each hazard adds s = (level/4)² × confidence × lead decay (1.0 today, 0.85 in 2–3 days, 0.6 later); they combine like independent chances, 1 − Π(1 − s), and are scaled by exposure 0.6 + 0.4 × log10(people) / log10(people of the largest district) and by the district's vulnerability and lack of coping capacity from its risk profile (0.7 for the most resilient to 1.0 for the least). Useful to spot where several medium hazards stack up in the places least able to cope."],
      ["Risk profile (MHVRA)", "static, rebuilt monthly",
       "A static district index on the INFORM method. Hazard & exposure (river floods: people in the 1-in-100-year floodplain; earthquakes: GEM 475-year shaking; landslides: people on ground over 25°; drought: months in severe drought since 1991, weighted to rural people; heat: days of 40 °C+ a year), vulnerability (relative wealth, children under 5 and people over 65, rural share) and lack of coping capacity (travel time to a city, health facilities, schools and roads per person or area). Risk = geometric mean of the three; classes are fifths of Pakistan's districts. It compares districts; it is not a loss estimate. Rebuilt monthly with manage.py build_mhvra."],
    ].map(([t, tag, body]) => `<article class="db-meth">
        <header><h5>${esc(t)}</h5><span class="db-lit-tag">${esc(tag)}</span></header>
        <p>${esc(body)}</p></article>`).join("");

    return `<div class="db-lit-head">
        <div class="db-lit-stats">
          <span><b>${doc.sources.length}</b>sources behind this board</span>
          <span><b>${n.ok || 0}</b>up to date</span>
          <span><b>${trouble}</b>stale, being prepared or unavailable</span>
          <span><b>${Object.keys(doc.mappings).length}</b>hazards on one ladder</span>
        </div>
        <p>Every feed the board read, what state it was in, and how each hazard's own scale — millimetres,
        degrees, an index — becomes the same 0–4 ladder. Sources with a problem are listed first.
        A source that is stale or unavailable does not silence its hazard; it <b>lowers confidence</b> and
        says so, because a missing feed and a quiet one are not the same thing.</p>
      </div>

      <section class="db-lit-group">
        <header class="db-lit-gh"><h4>Sources</h4>
          <span class="db-lit-count">${trouble ? `${trouble} needing attention` : "all up to date"}</span></header>
        <div class="db-tablewrap"><table class="db-table db-src db-wide"><thead><tr>
          <th>Source</th><th>State</th><th>Updated</th><th>Detail</th>
        </tr></thead><tbody>${src}</tbody></table></div>
      </section>

      <section class="db-lit-group">
        <header class="db-lit-gh"><h4>One ladder for every hazard</h4>
          <span class="db-lit-count">${Object.keys(doc.mappings).length} hazards</span></header>
        <p class="db-lit-gnote">The ladder is an NCOP proposal and <b>NDMA has not approved it</b>. A district
          takes the worst band covering at least ${Math.round(doc.area_share * 100)}% of its <b>area</b> — it is
          not a band of the district's average.</p>
        <div class="db-ladder">${doc.ladder.map((l, k) => `<span style="background:${doc.colors[k]};color:${textOn(doc.colors[k])}">${k} ${esc(l)}</span>`).join("")}</div>
        <div class="db-tablewrap"><table class="db-table db-src db-wide"><thead><tr>
          <th>Hazard</th><th>How its own scale becomes 0–4</th>
        </tr></thead><tbody>${map}</tbody></table></div>
      </section>

      <section class="db-lit-group">
        <header class="db-lit-gh"><h4>Ranking</h4>
          <span class="db-lit-count">3 orderings</span></header>
        <p class="db-lit-gnote">Which district goes to the top of the list, and why. None of the three changes
          a level; they only change the order the same levels are read in.</p>
        <div class="db-meths">${RANKING}</div>
        <div class="db-acc-read"><div><span>Confidence</span><p>Official and observed sources start high;
          forecasts start medium and fall with lead time; a source older than its normal refresh is marked
          stale and lowered. Confidence here is about the <b>source</b>, not a calibrated probability of
          the event.</p></div></div>
      </section>

      ${doc.notes?.length ? `<section class="db-lit-group">
        <header class="db-lit-gh"><h4>Notes on this build</h4>
          <span class="db-lit-count">${doc.notes.length}</span></header>
        <ul class="db-notes">${doc.notes.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>
      </section>` : ""}`;
  }

  // ---------------------------------------------------------------- events
  #onClick(e) {
    const t = e.target.closest?.("[data-db-act],[data-db-set],[data-db-hz],[data-db-tab],[data-db-row],[data-db-teh]");
    if (!t) return;
    if (t.dataset.dbAct === "close") return this.close();
    if (t.dataset.dbAct === "refresh") { this.#watchProgress(true); return this.#load(); }
    if (t.dataset.dbAct === "zoom") return this.#zoom(t.dataset.name);
    if (t.dataset.dbAct === "dpick") { this.#ui.dsel = t.dataset.name; this.#ui.tab = "district"; return this.#draw(); }
    if (t.dataset.dbAct === "report") return this.#report(t.dataset.kind, this.#ui.rptFmt, t);
    if (t.dataset.dbSet) {
      if (t.dataset.dbSet === "win") {
        const v = String(t.dataset.v);
        // "h24" is a rolling window; it owns #ui.win from here until a calendar one is picked.
        if (v.startsWith("h")) {
          this.#ui.winH = Number(v.slice(1));
          this.#applyWin();
          // A rolling window is played three hours at a time, so it needs the sub-daily
          // series. Fetched here, on the first hour window of the session, and not before.
          if (this.#hourState === "idle") this.#loadHourly();
          const m = this.#hourSteps().length - 1;         // a shorter window may drop the step
          if (this.#ui.mapStep != null && this.#ui.mapStep > m) this.#ui.mapStep = m < 0 ? null : m;
        } else { this.#ui.winH = null; this.#ui.win = Number(v); this.#ui.mapStep = null; }
      } else this.#ui[t.dataset.dbSet] = t.dataset.v;
      if (!["win", "risk"].includes(this.#ui.mapDay) && Number(this.#ui.mapDay) > this.#ui.win) this.#ui.mapDay = "win";
      this.#playClamp();
      return this.#draw();
    }
    if (t.dataset.dbHz) {
      if (t.disabled) return;
      const h = t.dataset.dbHz;
      this.#ui.hazards.has(h) ? this.#ui.hazards.delete(h) : this.#ui.hazards.add(h);
      // Turning the PMD lane off drops any type narrowing with it. A hidden selection that
      // survives would come back the next time the chip is ticked and quietly leave most of
      // PMD out, with the row that explains it only visible once the chip is already on.
      if (h === "pmd" && !this.#ui.hazards.has("pmd")) this.#ui.pmdEl.clear();
      this.#playClamp();
      return this.#draw();
    }
    if (t.dataset.dbAct === "mgplay") { this.#mgPlay = !this.#mgPlay; return this.#draw(); }
    if (t.dataset.dbAct === "chips") { this.#ui.chips = !this.#ui.chips; return this.#draw(); }
    if (t.dataset.dbAct === "pmdel") {
      const v = t.dataset.v || "";
      if (this.#ui.pmdEl.has(v)) this.#ui.pmdEl.delete(v); else this.#ui.pmdEl.add(v);
      this.#susPick = null;
      this.#syncMap(); this.#fxSync();
      return this.#draw();
    }
    if (t.dataset.dbAct === "pmdelclear") {
      this.#ui.pmdEl.clear();
      this.#syncMap(); this.#fxSync();
      return this.#draw();
    }
    if (t.dataset.dbAct === "sus") {
      const id = `${t.dataset.h}:${t.dataset.k}`;
      this.#susOn[id] = !this.#susOn[id];
      this.#susPick = null;
      return this.#draw();            // the block fetches the district-day-hazard if it needs to
    }
    if (t.dataset.dbAct === "ol-copy") {
      const txt = this.#outlookText();
      const done = (ok) => { t.textContent = ok ? "Copied" : "Copy failed"; setTimeout(() => { t.textContent = "Copy the week"; }, 1600); };
      if (navigator.clipboard?.writeText) navigator.clipboard.writeText(txt).then(() => done(true), () => done(false));
      else done(false);
      return;
    }
    if (t.dataset.dbAct === "playpause") return this.#playToggle();
    if (t.dataset.dbAct === "playstop") return this.#playStop(true);
    if (t.dataset.dbAct === "playstep") return this.#playStep(Number(t.dataset.v));
    if (t.dataset.dbAct === "playday") return this.#playGo(Number(t.dataset.v));
    if (t.dataset.dbAct === "reset") { this.#resetFrame(); return; }
    if (t.dataset.dbAct === "brief" && this.#nothingPicked()) return;
    if (t.dataset.dbTeh) {
      const name = t.dataset.dbTeh;
      this.#tehOpen.has(name) ? this.#tehOpen.delete(name) : this.#tehOpen.add(name);
      if (this.#tehOpen.size && this.#tehState === "idle") this.#loadTehsils();
      // The <details> toggles itself; redraw so the body is built (or cleared).
      setTimeout(() => this.#draw(), 0);
      return;
    }
    if (t.dataset.dbAct === "clearhz") { this.#ui.hazards.clear(); this.#playClamp(); return this.#draw(); }
    if (t.dataset.dbAct === "allhz") {
      // Everything the board forecasts, still without the background lanes:
      // those are slow and static, and sweeping them in would put food
      // insecurity and drought into a ranking meant for the next few days.
      this.#ui.hazards = new Set(Object.keys(this.#doc.hazards).filter((k) => !this.#lane(k) && this.#hzReady(k).ready));
      return this.#draw();
    }
    if (t.dataset.dbTab) { this.#ui.tab = t.dataset.dbTab; return this.#draw(); }
    if (t.dataset.dbRow) { this.#ui.sel = t.dataset.dbRow; if (this.#ui.tab !== "situation") this.#ui.tab = "situation"; this.#draw(); }
  }

  #onChange(e) {
    const k = e.target?.dataset?.dbUi;
    if (k === "province") { this.#ui.province = e.target.value; this.#draw(); }
    if (k === "map") { this.#ui.mapOn = e.target.checked; this.#playClamp(); this.#draw(); if (!this.#ui.mapOn) this.#removeMapLayer(); }
    // Choosing a day by hand is taking the wheel: the player stops rather than fighting it.
    if (k === "fx") { this.#ui.fx = e.target.checked; this.#fxSync(); return this.#draw(); }
    // Through #setMapDay, never around it: that is the one place the map, the legend, the
    // slider and this dropdown are brought back into step. Setting #ui.mapDay here directly
    // left the player sitting on the old day, which is the whole point of having one door.
    if (k === "mapday") { this.#playPause(); this.#ui.mapStep = null; return this.#setMapDay(e.target.value); }
    if (k === "playspeed") {
      this.#ui.playMs = Number(e.target.value) || 1200;
      if (this.#playTimer) { clearInterval(this.#playTimer); this.#playTimer = setInterval(() => this.#playTick(), Math.max(300, this.#ui.playMs)); }
    }
    if (k === "rptfmt") { this.#ui.rptFmt = e.target.value; }   // no redraw: the choice is the control's own state
    if (k === "inboxhome") { this.#ui.inboxHome = e.target.checked; this.#draw(); }
    if (k === "auto") {
      this.#ui.auto[e.target.dataset.tab] = e.target.checked;
      this.#draw();                       // the container needs its scroller class either way
    }
  }

  /**
   * The three NDMA-shaped products. They RENDER the board; they never decide a level, so every
   * hazard the board carries is reportable without a per-hazard template. The alert report is
   * about ONE hazard: it takes the worst of those selected, over the province filter in force.
   */
  async #report(kind, fmt, btn) {
    if (!this.#doc) return;
    const ui = this.#ui;
    // The weather sheet reads the timescale off the board, so the report always covers the
    // window the operator is looking at rather than a week they did not select.
    const now = Date.now();             // one reading, so the two edges cannot straddle a tick
    const ctx = { doc: this.#doc, win: ui.winH
      ? { hours: ui.winH, days: ui.win + 1, from: now, to: now + ui.winH * 3600e3 } : null,
      // The alert reads CALENDAR windows as well (Today, 3, 7, 10, 15 days), which carry no
      // `win` object because they are not rolling. The weather sheet is a weekly product and
      // ignores this on purpose; see reportScope.
      days: ui.win + 1 };
    if (kind === "alert") {
      // The lead hazard of the current selection: worst level first, then the most districts.
      const want = [...ui.hazards];
      const score = new Map();
      for (const d of this.#doc.outlook?.days || []) {
        for (const r of d.recs || []) {
          if (!want.includes(r.h) || r.h === "pmd") continue;   // see NOT_REPORTED in board-reports.js
          if (ui.province && !(r.where || []).some((w) => w.p === ui.province)) continue;
          const n = (r.where || []).reduce((a, w) => a + (ui.province && w.p !== ui.province ? 0 : (w.d || []).length), 0);
          const cur = score.get(r.h) || [0, 0];
          score.set(r.h, [Math.max(cur[0], r.lvl), cur[1] + n]);
        }
      }
      // Worst level first, then the board's own reporting precedence - see leadOrder() in
      // board-reports.js for why level alone picks the wrong hazard in a dry December.
      const ord = this.#doc.outlook?.hazard_order || [];
      const lead = [...score.entries()].sort((a, b) => (b[1][0] - a[1][0])
        || ((ord.indexOf(a[0]) + 1 || 99) - (ord.indexOf(b[0]) + 1 || 99))
        || (b[1][1] - a[1][1]))[0];
      if (!lead) { alert("None of the selected hazards is above Normal in this region, so there is nothing to alert on."); return; }
      ctx.hazard = lead[0];
      ctx.provinces = ui.province ? new Set([ui.province]) : null;
      ctx.regionLabel = ui.province || "Pakistan";
    }
    btn.disabled = true;
    try { await exportBoardReport(kind, ctx, fmt, ui.mapOn ? this.#map : null); }
    catch (e) { console.warn("[decision-board] report", kind, e); alert(`The ${REPORT_KINDS[kind].label.toLowerCase()} could not be made: ${e.message}`); }
    finally { btn.disabled = false; }
  }

  /* ---------------------------------------------------------------- hands-free scrolling
   * A duty room leaves the board on a screen nobody is holding a mouse for. These two tabs are
   * the long ones, so each can run itself past the viewer as a continuously moving script -
   * the same technique as the horizontal news ticker along the bottom of the dashboard, turned
   * ninety degrees: the rendered content is duplicated once and the pair is translated upwards
   * by exactly the height of the first copy, forever. When the copy reaches where the original
   * started, the frame is pixel-identical, so the loop has no seam and nothing ever jumps.
   *
   * Four things make it usable rather than annoying, and each is deliberate:
   *   - it RUNS CONTINUOUSLY in one direction. A list that reverses makes the reader track it;
   *     one that loops lets them stand still and wait for the entry they want to come round;
   *   - it PAUSES while the pointer is over the panel or anything inside it has focus, so
   *     reading or clicking a district never fights the scroll;
   *   - the lap distance is MEASURED from the laid-out copies, margins and gaps included,
   *     rather than assumed from scrollHeight - anything less and the seam shows;
   *   - it does not start at all when the content already fits, because a marquee on a short
   *     list is movement with nothing to show.
   * The animation is CSS, not a frame loop, so it keeps time on a compositor thread and costs
   * nothing while the board is busy drawing a map.
   * Off by default, which is also the right behaviour for "prefers reduced motion".
   */
  #autoScroll(sel) {
    this.#stopScroll();
    const el = this.#el?.querySelector(sel);
    if (!el || !el.firstChild) return;
    // The rendered content becomes the first copy; the track holds both.
    const half = document.createElement("div");
    half.className = "db-mq-half";
    while (el.firstChild) half.appendChild(el.firstChild);
    const track = document.createElement("div");
    track.className = "db-mq";
    track.appendChild(half);
    el.appendChild(track);
    this.#tick.el = el;
    // Measure it the way it will RUN. Switched on, the panel has no scrollbar; measuring with
    // one still there leaves the content a few pixels narrower, so it lays out taller and the
    // lap overshoots - which is exactly what a seam looks like.
    el.classList.add("db-mq-on");
    if (half.getBoundingClientRect().height <= el.clientHeight + 2) {
      el.classList.remove("db-mq-on");        // it already fits: a marquee here is only noise
      return;
    }
    const echo = half.cloneNode(true);
    echo.classList.add("db-mq-echo");
    echo.setAttribute("aria-hidden", "true");          // a screen reader reads the list once
    // Clicks on the copy still work - the handlers are delegated and read data attributes - but
    // it is out of the tab order and carries no duplicate ids, so nothing else can see double.
    echo.querySelectorAll("[id]").forEach((n) => n.removeAttribute("id"));
    echo.querySelectorAll("a, button, input, select, textarea, summary, [tabindex]")
      .forEach((n) => { n.tabIndex = -1; });
    track.appendChild(echo);
    const span = echo.offsetTop - half.offsetTop;     // one lap, exactly
    if (span < 2) { el.classList.remove("db-mq-on"); return; }
    track.style.setProperty("--db-mq-span", `${span}px`);
    track.style.setProperty("--db-mq-dur", `${Math.max(AUTOSCROLL_MIN_S, span / AUTOSCROLL_PX_S)}s`);
  }

  /** Puts the panel back the way it was rendered, so a redraw never inherits a doubled list. */
  #stopScroll() {
    const el = this.#tick.el;
    if (el?.isConnected) {
      el.classList.remove("db-mq-on");
      const track = el.querySelector(":scope > .db-mq");
      const half = track?.querySelector(":scope > .db-mq-half");
      if (track && half) {
        while (half.firstChild) el.appendChild(half.firstChild);
        track.remove();
      }
    }
    this.#tick = { el: null };
  }

  /** Re-attached after every redraw: innerHTML is replaced, so the old element is gone. */
  #syncScroll() {
    const tab = this.#ui.tab;
    const sel = this.#ui.auto[tab] ? AUTOSCROLL_TARGET[tab] : null;
    if (sel) this.#autoScroll(sel); else this.#stopScroll();
  }

  /** The toggle itself, so both tabs show the same control in the same words. */
  #autoToggle(tab, what) {
    const on = this.#ui.auto[tab];
    return `<label class="db-auto${on ? " on" : ""}" title="Run ${what} past the screen as a continuously looping script, for a wall nobody is standing at. Pauses while the pointer is over it, and does not start if the list already fits.">
      <input type="checkbox" data-db-ui="auto" data-tab="${esc(tab)}"${on ? " checked" : ""}>
      <span class="db-auto-dot" aria-hidden="true"></span>Auto-scroll</label>`;
  }

  #zoom(name) {
    const d = this.#doc?.districts.find((x) => x.name === name);
    if (d?.bbox && this.#map) this.#map.fitBounds([[d.bbox[0], d.bbox[1]], [d.bbox[2], d.bbox[3]]], { padding: 60, maxZoom: 9, duration: 900 });
  }

  // ---------------------------------------------------------------- map choropleth
  /** Level per district for the map: all districts (not only the filtered rows), hazards selected,
   *  worst over the window or on one day. */
  #mapLevels() {
    const ui = this.#ui, out = new Map();
    if (ui.mapDay === "risk") {
      for (const d of this.#doc.districts) out.set(d.name, d.risk ? RISK_CLASSES.indexOf(d.risk.cls) + 1 : 0);
      return out;
    }
    // In a rolling window the player walks 3-hourly steps, so the map is coloured from the
    // step rather than the day. "Worst in window" (mapStep null) still answers the whole window.
    if (this.#hourMode() && ui.mapStep != null) {
      const steps = this.#hourSteps();
      const st = steps[Math.min(ui.mapStep, steps.length - 1)];
      if (st) return this.#hourLevelAt(st.i);
    }
    const day = ui.mapDay === "win" ? null : Number(ui.mapDay);
    for (const d of this.#doc.districts) {
      let lv = 0;
      for (const e of d.hazards) {
        const k = e.day ?? 0;
        if (this.#eOn(e) && (day == null ? k <= ui.win : k === day) && e.lvl > lv) lv = e.lvl;
      }
      out.set(d.name, lv);
    }
    return out;
  }

  #setHover(name) {
    const map = this.#map;
    if (name === this.#hover) return;
    try {
      if (this.#hover && map.getSource(SRC_ID)) map.setFeatureState({ source: SRC_ID, sourceLayer: SRC_LAYER, id: this.#hover }, { hover: false });
      if (name && map.getSource(SRC_ID)) map.setFeatureState({ source: SRC_ID, sourceLayer: SRC_LAYER, id: name }, { hover: true });
    } catch { /* style changing */ }
    this.#hover = name || null;
    // Not `tr.hl`: the Situation ranking is a list of divs now, only the
    // 7-day matrix is still a table. Both carry data-db-row.
    this.#el.querySelectorAll(".hl").forEach((el) => el.classList.remove("hl"));
    if (name) this.#el.querySelectorAll(`[data-db-row="${CSS.escape(name)}"]`).forEach((el) => el.classList.add("hl"));
  }

  #syncMap() {
    const map = this.#map;
    if (!map || !this.#ui.mapOn || !this.#isOpen() || !this.#doc) { this.#legend(null); return; }
    // Nothing picked: take the choropleth off the map entirely rather than
    // leaving every district drawn at level 0. A transparent fill would still
    // leave the outlines and the legend behind, which reads as "assessed and
    // found normal" instead of "not assessed".
    if (this.#nothingPicked()) { this.#removeMapLayer(); return; }   // it clears the legend too
    if (!map.isStyleLoaded?.()) { map.once("idle", () => this.#syncMap()); return; }
    if (!map.getSource(SRC_ID)) {
      // promoteId: the district name becomes the feature id, so levels are set per district as feature-state.
      map.addSource(SRC_ID, { type: "vector", scheme: "tms", tiles: [DISTRICT_TILES()], bounds: DISTRICT_BOUNDS, maxzoom: 12, promoteId: { [SRC_LAYER]: "name" } });
      this.#states.clear();
      this.#hover = null;
    }
    const before = (map.getStyle().layers || []).find((l) => l.type === "symbol")?.id;
    const lvl = ["coalesce", ["feature-state", "lvl"], 0];
    const hov = ["boolean", ["feature-state", "hover"], false];
    if (!map.getLayer(FILL_ID)) {
      const c = this.#doc.colors;
      map.addLayer({ id: FILL_ID, type: "fill", source: SRC_ID, "source-layer": SRC_LAYER,
        paint: { "fill-color": ["match", lvl, 1, c[1], 2, c[2], 3, c[3], 4, c[4], "rgba(0,0,0,0)"],
          "fill-opacity": ["interpolate", ["linear"], ["zoom"], 4, 0.55, 9, 0.35] } }, before);
      this._pal = c.join();                 // the layer starts with ladder colours
      map.addLayer({ id: LINE_ID, type: "line", source: SRC_ID, "source-layer": SRC_LAYER,
        paint: { "line-color": ["case", hov, "#ffffff", "#1f2937"], "line-opacity": ["case", hov, 1, 0.45],
          "line-width": ["interpolate", ["linear"], ["zoom"], 4, ["case", hov, 2.5, 0.3], 9, ["case", hov, 3.5, 1]] } }, before);
      this.#mapClick = (ev) => {
        const name = ev.features?.[0]?.properties?.name;
        if (name && this.#doc.districts.some((d) => d.name === name)) { this.#ui.sel = name; this.#ui.tab = "situation"; this.#draw(); }
      };
      this.#mapMove = (ev) => { map.getCanvas().style.cursor = "pointer"; this.#setHover(ev.features?.[0]?.properties?.name); };
      this.#mapLeave = () => { map.getCanvas().style.cursor = ""; this.#setHover(null); };
      map.on("click", FILL_ID, this.#mapClick);
      map.on("mousemove", FILL_ID, this.#mapMove);
      map.on("mouseleave", FILL_ID, this.#mapLeave);
      // A basemap switch replaces the style (and drops our layers and states): put them back while open.
      if (!this.#styleReload) {
        this.#styleReload = () => { if (this.#isOpen() && this.#ui.mapOn && !map.getLayer(FILL_ID)) { this.#states.clear(); setTimeout(() => this.#syncMap(), 300); } };
        map.on("style.load", this.#styleReload);
      }
    }
    // Ladder colours or risk-class colours (one paint update when the view switches).
    const pal = this.#ui.mapDay === "risk" ? ["rgba(0,0,0,0)", ...RISK_COLORS] : this.#doc.colors;
    const key = pal.join();
    if (this._pal !== key) {
      const c = pal;
      map.setPaintProperty(FILL_ID, "fill-color", ["match", lvl, 1, c[1], 2, c[2], 3, c[3], 4, c[4], ...(c[5] ? [5, c[5]] : []), "rgba(0,0,0,0)"]);
      this._pal = key;
    }
    // Only districts whose level changed are touched.
    const levels = this.#mapLevels();
    for (const [name, v] of levels) {
      if ((this.#states.get(name) || 0) === v) continue;
      map.setFeatureState({ source: SRC_ID, sourceLayer: SRC_LAYER, id: name }, { lvl: v });
      this.#states.set(name, v);
    }
    this.#legend(levels);
    this.#fxSync();
  }


  /** One bottom-left column for every legend the board puts on the map.
   *
   *  They used to be two absolutely positioned siblings in opposite corners, and the
   *  susceptibility one was pinned to top:12px - straight underneath the operator panel,
   *  which is fixed at the same corner with a far higher z-index, so turning a susceptibility
   *  layer on appeared to do nothing at all. A single stack cannot land under it, and cannot
   *  land on the other legend either. */
  #legendHost() {
    const map = document.getElementById("map");
    if (!map) return null;
    let host = document.getElementById(LEGEND_HOST_ID);
    if (!host) {
      host = document.createElement("div");
      host.id = LEGEND_HOST_ID;
      host.className = "db-maplegend-stack";
      map.appendChild(host);
    }
    return host;
  }

  #legend(levels) {
    let el = document.getElementById(LEGEND_ID);
    if (!levels) { el?.remove(); return; }
    if (!el) {
      el = document.createElement("div");
      el.id = LEGEND_ID;
      el.className = "db-maplegend";
      this.#legendHost()?.appendChild(el);
    }
    const doc = this.#doc, ui = this.#ui;
    const n = [0, 0, 0, 0, 0, 0];
    levels.forEach((v) => { n[v] += 1; });
    if (ui.mapDay === "risk") {
      el.innerHTML = `<b>District risk (MHVRA)</b><small>INFORM method · static · districts</small>${[5, 4, 3, 2, 1].map((k) =>
        `<div><i style="background:${RISK_COLORS[k - 1]}"></i>${esc(RISK_CLASSES[k - 1])}<span>${n[k]}</span></div>`).join("")}`;
      return;
    }
    const what = ui.mapDay === "win" ? `worst, ${this.#winLabel()}`
      : ui.mapDay === "0" ? "today" : ui.mapDay === "1" ? "tomorrow" : this.#dayLabel(Number(ui.mapDay));
    el.innerHTML = `<b>Decision Board</b><small>${esc(what)} · districts</small>${[4, 3, 2, 1, 0].map((k) =>
      `<div><i style="background:${k ? doc.colors[k] : "transparent"}"></i>${esc(doc.ladder[k])}<span>${n[k]}</span></div>`).join("")}`;
  }

  // ------------------------------------------------------- hazard susceptibility on the map
  // WHAT THIS IS, AND WHAT IT IS NOT
  // For snow, snow slides, landslides and dense fog: which roads a hazard lands on, which ground
  // it sits on, and who and what is inside it. Every class is computed on the server by a model
  // NCOP already runs and already caches - the Snowfall and rainfall district reports' own road
  // model, and the board's own Fog Stability Index lane - and only sliced to one district. The
  // browser invents no threshold and no colour of its own.
  //
  // THREE ANSWERS, KEPT APART, because they are three different questions:
  //   roads   the NATIONAL network (NHA highways and motorways), named, stretch by stretch.
  //           "Where do I send the plough." 11,363 km.
  //   zone    this forecast day's hazard on the GROUND, as a small image overlay.
  //           "Which side of the valley." A few hundred bytes to a few kB per district.
  //   ground  the terrain itself, which does not move with the weather (slides only).
  // and beside them, the EXPOSURE inside the zone, counted over ALL 613,023 km of
  // OpenStreetMap road rather than only the national table - because 45 of the 162 districts
  // carry no national road at all, and people leave on a district road.
  //
  // It is a screening assessment, never an observation: NCOP has no live road-closure feed, so
  // "likely closed" is what a forecast implies for a road, and a road crossing a susceptible
  // stretch is not a closed road.
  //
  // Every toggle starts OFF and nothing is fetched or drawn until one is turned on.

  /** The toggles this hazard offers, in card order. */
  #susToggles(h) {
    const t = [{ k: "road", label: SUS_HAZARDS[h]?.road }];
    if (SUS_HAZARDS[h]?.zone) t.push({ k: "zone", label: SUS_HAZARDS[h].zone });
    if (SUS_HAZARDS[h]?.ground) t.push({ k: "ground", label: SUS_HAZARDS[h].ground });
    return t.filter((x) => x.label);
  }

  /** Which of the four hazards the operator has picked, in a fixed order. */
  #susKinds() { return Object.keys(SUS_HAZARDS).filter((h) => this.#hzOn(h)); }

  #susAnyOn(h) { return this.#susToggles(h).some((t) => this.#susOn[`${h}:${t.k}`]); }

  /** Is any layer of any hazard on? Used to decide whether to draw or tear down. */
  #susActive() { return this.#susKinds().filter((h) => this.#susAnyOn(h)); }

  /** The forecast day the layers are drawn for.
   *  The map's own day picker where it names one. "Worst in window" and the static risk map name
   *  no single day, so each hazard is read for the day that earned the selected district its level:
   *  the highest, then the soonest - the SAME rule as the ranking in #compute, so the roads and the
   *  "in 2 days" above them are always the same day. It fell back to today until 1 January 2027,
   *  which printed "0 km" under a snow Warning that was two days away. */
  #susDay(h, name = this.#ui.sel) {
    const v = this.#ui.mapDay;
    if (!this.#susPeak()) return Math.max(0, Number(v) || 0);
    const d = this.#doc?.districts.find((x) => x.name === name);
    let best = null;
    for (const e of d?.hazards || []) {
      const k = e.day ?? 0;
      if (e.h !== h || k > this.#ui.win) continue;
      if (!best || e.lvl > best.lvl || (e.lvl === best.lvl && k < best.k)) best = { lvl: e.lvl, k };
    }
    return best ? best.k : 0;
  }

  /** True when the map names no single day, so each hazard is read on its own worst one. */
  #susPeak() { return this.#ui.mapDay === "win" || this.#ui.mapDay === "risk"; }

  #susKey(name, day, h) { return `${name}|${day}|${h}`; }

  /** The day THIS hazard is read for. River swaths have none - they are a property of the river,
   *  not of a day - so they are fetched once per district and reused across every day. */
  #susDayFor(h, name) { return h === "flood" ? 0 : this.#susDay(h, name); }

  #susDoc(h) {
    const name = this.#ui.sel;
    return name ? this.#sus.get(this.#susKey(name, this.#susDayFor(h), h)) : null;
  }

  /** One district-day-hazard, fetched the first time a toggle asks for it and then kept. */
  async #loadSus(name, day, h) {
    const k = this.#susKey(name, day, h);
    if (!name || this.#sus.has(k) || this.#susState.get(k) === "loading") return;
    this.#susState.set(k, "loading");
    try {
      const r = await fetch(`${API}susceptibility/?district=${encodeURIComponent(name)}&day=${day}&hazard=${encodeURIComponent(h)}`,
                            { credentials: "same-origin" });
      if (r.status === 202) { this.#susState.set(k, "preparing"); }
      else if (!r.ok) {
        // Carry the server's own reason through. A lane whose artefact has never been built says
        // which command builds it, and that is worth far more than "not available".
        const why = await r.json().catch(() => null);
        if (why?.detail) this.#susWhy.set(k, String(why.detail));
        throw new Error(`HTTP ${r.status}`);
      }
      else {
        const body = await r.json();
        // "beyond" is a 200: the fog index runs five days and the board's window runs seven, so
        // the last days have NO FIGURE rather than a figure of zero.
        if (body.state === "beyond") { this.#susState.set(k, "beyond"); this.#susWhy.set(k, String(body.error || "")); }
        else { this.#sus.set(k, body); this.#susState.delete(k); }
      }
    } catch (e) {
      console.warn("[decision-board] susceptibility", name, day, h, e);
      this.#susState.set(k, "failed");
    }
    if (this.#isOpen()) this.#refreshSus();
  }

  /** The susceptibility block inside the district card, one section per picked hazard. */
  #susBlock(d) {
    const kinds = this.#susKinds();
    if (!kinds.length || !d) return "";
    // River swaths have no day at all, so a card showing only them must not carry a day note that
    // implies one, nor a subtitle about the road network they are not measured on.
    const dayed = kinds.filter((h) => h !== "flood");
    const sub = dayed.length
      ? `screening, ${this.#susPeak() ? "each hazard on its worst day in the window" : esc(whenTxt(this.#susDay()))} · roads rated every 500 m, exposure over every road`
      : "susceptibility, no day · published river envelopes, exposure over every road";
    return `<div class="db-sus" data-name="${esc(d.name)}"><div class="db-sushead"><b>What it lands on</b>
        <small>${sub}</small></div>
      ${kinds.map((h) => this.#susOne(d, h)).join("")}</div>`;
  }

  #susOne(d, h) {
    const day = this.#susDayFor(h, d.name);
    const k = this.#susKey(d.name, day, h);
    const st = this.#susState.get(k), doc = this.#sus.get(k);
    const title = esc(this.#doc.hazards[h] || h);
    const btns = this.#susToggles(h).map(({ k: kind, label }) => {
      const on = !!this.#susOn[`${h}:${kind}`];
      // A toggle that can never draw anything has to say so ON ITSELF. Most districts are not
      // on a mapped river - Malakand is one - and the swath toggle there switched on, reported
      // itself pressed, and drew nothing, with the explanation several paragraphs further down
      // the card. That reads as a broken layer. "none here" is the whole answer, in place.
      const empty = h === "flood" && kind === "zone" && doc
        && !(doc.rivers || []).some((r) => (r.severities || []).some((x) => (x.km2 || 0) > 0));
      return `<button type="button" class="db-f ${on ? "on" : ""}${empty ? " db-f-empty" : ""}" data-db-act="sus" data-h="${h}" data-k="${kind}"
          aria-pressed="${on}" title="${esc(empty
            ? `No published river flood envelope reaches this district, so there is nothing to draw. The 20 swaths cover the seven main river stems only - ${label} is not available here.`
            : (SUS_TIPS[`${h}:${kind}`] || label))}">${esc(label)}${empty ? ' <small>none here</small>' : ""}</button>`;
    }).join("");
    const head = `<div class="db-sushz"><span class="db-sushzname">${title}</span><div class="db-susacts">${btns}</div></div>`;
    if (!this.#susAnyOn(h)) return `${head}`;
    if (!doc && !st) this.#loadSus(d.name, day, h);     // first ask for this district-day-hazard
    if (st === "loading" || (!doc && !st)) return `${head}<p class="db-note">Loading…</p>`;
    if (st === "preparing") return `${head}<p class="db-note">That forecast is still being built. This fills in by itself.</p>`;
    if (st === "beyond") return `${head}<p class="db-note">There is <b>no figure</b> for this day, which is not a figure of zero: ${esc(this.#susWhy.get(k) || "the forecast does not reach it")}.</p>`;
    if (st === "failed" || !doc) return `${head}<p class="db-note">Not available right now.${this.#susWhy.get(k) ? ` <small>${esc(this.#susWhy.get(k))}</small>` : ""}</p>`;
    return `${head}${this.#susBody(d, h, doc)}`;
  }

  #susBody(d, h, doc) {
    const on = (kind) => !!this.#susOn[`${h}:${kind}`];
    const sv = doc.stats;
    const out = [];
    if (h !== "flood") {
      const rated = (d.hazards || []).some((e) => e.h === h && (e.day ?? 0) <= this.#ui.win);
      const why = !this.#susPeak() ? "the day picked on the map"
        : rated ? "this district's worst day for it in the window" : "nothing above Normal in the window, so today";
      out.push(`<p class="db-note">Shown for <b>${esc(this.#dayFull(doc.day))}</b>, ${why}.</p>`);
      if (on("road")) out.push(this.#susByDay(doc));
    }
    if (doc.zone_note) out.push(`<p class="db-note">${esc(doc.zone_note)}</p>`);
    if (doc.zone_error) out.push(`<p class="db-note">${esc(doc.zone_error)}</p>`);
    // Fog level 0 means two different things — assessed and clear, or ground above the 850 hPa
    // level where the index does not apply at all. Where much of a district is the second, say so,
    // or a Karakoram district reads as a clear night the model never forecast.
    if (h === "fog" && doc.low_ground != null && doc.low_ground < 0.995) {
      out.push(`<p class="db-note">The index applies to <b>${esc(num(Math.round(doc.low_ground * 100)))}%</b> of this district${doc.low_ground < 0.05 ? " — effectively none of it" : ""}. The rest sits above the 850 hPa level the stability term is read at, so for that ground there is <b>no figure</b>, not a figure of no fog.</p>`);
    }

    // --- the national network, named stretch by stretch
    if (on("road")) {
      if (!sv || !(sv.km_network > 0)) {
        out.push(`<p class="db-note">No national highway or motorway runs through ${esc(d.name)}, so no stretch here carries an official N- or M- code. The main roads below come from OpenStreetMap and are rated by the same rules.</p>`);
      } else {
        const cls = (doc.classes || []).filter((c) => c.k > 0 && (sv.by_class.find((b) => b.k === c.k)?.km || 0) > 0)
          .map((c) => `<div><i style="background:${c.color}"></i>${esc(c.label)}<span>${esc(num(sv.by_class.find((b) => b.k === c.k)?.km || 0))} km</span></div>`).join("");
        const split = [["km_motorway", "motorway"], ["km_highway", "national highway"]]
          .filter(([f]) => (sv[f] || 0) > 0).map(([f, l]) => `<b>${esc(num(sv[f]))} km</b> ${l}`).join(" · ");
        out.push(`<div class="db-susrow"><span>National network here</span><b>${esc(num(sv.km_network))} km</b></div>
          ${this.#networkAgeNote(doc)}
          <div class="db-susrow"><span>Susceptible this day</span><b>${esc(num(sv.km_affected))} km</b>${sv.segments ? ` <small>on ${sv.segments} road${sv.segments > 1 ? "s" : ""}</small>` : ""}</div>
          ${this.#groundRow(sv)}
          ${this.#noFigureRow(doc, sv)}
          ${this.#zeroSusNote(doc, sv)}
          ${split ? `<div class="db-susrow"><span>Of which</span><b>${split}</b></div>` : ""}
          ${sv.km_high > 0 ? `<div class="db-susrow"><span>Above 2,000 m, slow or worse</span><b>${esc(num(sv.km_high))} km</b></div>` : ""}
          ${sv.km_av_warning > 0 || sv.km_av_watch > 0 ? `<div class="db-susrow"><span>Screening advisory on the road</span><b>${esc(num(sv.km_av_warning))} km / ${esc(num(sv.km_av_watch))} km</b> <small>high / possible</small></div>` : ""}
          ${cls ? `<div class="db-suslegend">${cls}</div>` : ""}
          ${(doc.places || []).length ? `<p class="db-note"><b>Nearest places along those stretches:</b> ${doc.places.map(esc).join(", ")}</p>` : ""}
          <p class="db-note">The thicker coloured lines are the <b>national</b> network, named with its official N- and M- codes. Every other road is drawn under them from OpenStreetMap. Minor roads and the surface appear from zoom 12; below that the tiles carry only the major classes.</p>`);
      }
    }

    // --- the local network: rated by the same rules, named separately on purpose
    if (on("road")) out.push(this.#susLocal(d, doc));

    // --- river flood swaths: no image, no day, one table per river
    if (h === "flood") { out.push(this.#susRivers(d, doc)); return out.join("") + this.#susFoot(doc); }

    // --- the hazard on the ground, this day, with everything inside it
    if (on("zone")) out.push(this.#susArea(doc.area, "In the forecast zone", doc));
    if (on("ground")) out.push(this.#susArea(doc.ground_area, "On that ground, whatever the weather", doc));

    // --- the report's own district-wide band counts, which are a different measurement again.
    // These hang off the REPORT, not off the road network, so a district with no national road
    // still gets them - which is the only figure 45 districts have.
    const band = doc.band;
    if (band?.counts) {
      const bits = (band.keys || []).filter(([, l]) => band.counts[l] != null && band.counts[l] !== 0)
        .map(([key, l]) => `<b>${key === "population" ? people(band.counts[l]) : num(band.counts[l])}</b> ${esc(l)}`);
      if (bits.length) out.push(`<p class="db-note"><b>Inside the forecast band for this district</b> — a different measurement again: the whole district area above the hazard's own threshold, not what sits on susceptible ground. ${bits.join(" · ")}.</p>`);
    }

    out.push(this.#susFoot(doc));

    if (this.#susPick && this.#susPick.__h === h) {
      const p = this.#susPick;
      out.push(`<div class="db-suspick"><b>${esc(p.code || "")} ${esc(p.name || "")}</b>${p.net === "osm" ? ` <small>OpenStreetMap name, not NHA</small>` : ""}
        ${esc(num(p.km))} km · ${esc(p.lvl)}${p.av > 0 ? ` · screening ${esc(p.avl)}` : ""}
        · highest point ${esc(num(p.elev))} m · hillside ${esc(num(p.slope))}°${p.amtl ? ` · ${esc(p.amtl)}` : ""}${p.lscl ? ` · ${esc(p.lscl)}` : ""}</div>`);
    }
    return out.join("");
  }

  /**
   * The local road network: OpenStreetMap trunk, primary, secondary and tertiary roads, sampled
   * every 500 m exactly as the national table is and rated by the SAME function on the SAME
   * terrain fields — so a provincial road and a national highway are never rated by two different
   * standards. It is reported APART from the national figures because the codes are not official.
   */
  #susLocal(d, doc) {
    const L = doc.local;
    if (!L) return "";
    const sv = L.stats;
    // Ask the NETWORK, never the features: only affected stretches are sent, so on a quiet day an
    // empty list means "all clear". Read as "no road here" it told Gilgit, which has 367 km of
    // main road and the Karakoram Highway, that none ran through it.
    if (!sv || !(sv.km_network > 0)) {
      return `<p class="db-note">No trunk, primary, secondary or tertiary road from OpenStreetMap runs through ${esc(d.name)} either, so the only roads here are local and last-mile ones — drawn on the map, counted in the figures below, and <b>not rated</b>, because NCOP has no terrain sampled at their own points.</p>`;
    }
    const cls = (doc.classes || []).filter((c) => c.k > 0 && (sv.by_class.find((b) => b.k === c.k)?.km || 0) > 0)
      .map((c) => `<div><i style="background:${c.color}"></i>${esc(c.label)}<span>${esc(num(sv.by_class.find((b) => b.k === c.k)?.km || 0))} km</span></div>`).join("");
    const kinds = (L.by_kind || []).filter((k) => k.km_affected > 0)
      .map((k) => `<b>${esc(num(k.km_affected))} km</b> of ${esc(k.label)}`).join(" · ");
    return `<div class="db-susav"><b>All main roads, from OpenStreetMap</b>
      <small>OpenStreetMap ${esc((L.classes || []).join(" / ") || "through-traffic roads")}, sampled every ${esc(num(L.step_km || 0.5))} km, same rules as above</small>
      <div class="db-susrow"><span>Main roads here</span><b>${esc(num(sv.km_network))} km</b></div>
      <div class="db-susrow"><span>Susceptible this day</span><b>${esc(num(sv.km_affected))} km</b>${sv.segments ? ` <small>on ${sv.segments} road${sv.segments > 1 ? "s" : ""}</small>` : ""}</div>
      ${this.#groundRow(sv)}
      ${this.#noFigureRow(doc, sv, L)}
      ${this.#zeroSusNote(doc, sv)}
      ${kinds ? `<div class="db-susrow"><span>Of which</span><b>${kinds}</b></div>` : ""}
      ${sv.km_high > 0 ? `<div class="db-susrow"><span>Above 2,000 m, slow or worse</span><b>${esc(num(sv.km_high))} km</b></div>` : ""}
      ${sv.km_av_warning > 0 || sv.km_av_watch > 0 ? `<div class="db-susrow"><span>Screening advisory on the road</span><b>${esc(num(sv.km_av_warning))} km / ${esc(num(sv.km_av_watch))} km</b> <small>high / possible</small></div>` : ""}
      ${cls ? `<div class="db-suslegend">${cls}</div>` : ""}
      ${(L.places || []).length ? `<p class="db-note"><b>Nearest places along those stretches:</b> ${L.places.map(esc).join(", ")}</p>` : ""}
      <p class="db-note">These are drawn <b>thinner</b> than the national lines and their names come from <b>OpenStreetMap, not from NHA</b> — a community name. They <b>include</b> the national highways above under their OpenStreetMap names, so the two totals overlap and must not be added. Everything below tertiary level stays drawn but unrated.</p></div>`;
  }

  /** Affected kilometres on every day of the window, so one quiet day can never hide the next.
   *  One network only: OpenStreetMap's main roads where there are any, which include the national. */
  #susByDay(doc) {
    const rows = (doc.by_day || []).filter((r) => r.day <= this.#ui.win);
    const key = rows.some((r) => r.osm != null) ? "osm" : "national";
    const top = Math.max(0, ...rows.map((r) => r[key] || 0));
    if (rows.length < 2 || !rows.some((r) => r[key] != null)) return "";
    const what = key === "osm" ? "main roads" : "national network";
    // Past the last day this hazard may claim a level, a figure is a signal: drawn hollow, as the
    // weekly chart does. Day NUMBERS alone once the row is too tight for "Wed 13".
    const sure = this.#doc.horizon?.per_hazard?.[doc.hazard] ?? 99;
    const far = rows.some((r) => r.day > sure);
    const tick = (k) => (rows.length > 8 ? this.#dayLabel(k).split(" ").pop() : this.#dayLabel(k));
    return `<div class="db-susdays" role="img" aria-label="${esc(`Affected km of ${what} by day: ${rows.map((r) => `${this.#dayLabel(r.day)} ${num(r[key] || 0)}`).join(", ")}`)}">
      <small>Affected km by day, ${what}${far ? " · hollow: too far ahead to claim a level" : ""}</small>
      <div>${rows.map((r) => `<span class="${r.day === doc.day ? "on" : ""}${r.day > sure ? " far" : ""}" title="${esc(`${this.#dayFull(r.day)}: ${num(r[key] || 0)} km`)}"><b>${esc(num(Math.round(r[key] || 0)))}</b><i style="height:${top ? Math.round(((r[key] || 0) / top) * 28) : 0}px"></i><em>${esc(tick(r.day))}</em></span>`).join("")}</div></div>`;
  }

  /**
   * The road on its STANDING ground, beside what this day does to it.
   *
   * These are two different questions and the card used to answer only one. The shaded overlay
   * on the map is the ground - release ground for the snow-slide lane, ground that slides for
   * the landslide lane - and it is there in a dry week, because the ground does not move with
   * the weather. "Susceptible this day" is the forecast on top of it. With only the second of
   * them printed, every district below the day's threshold read "0 km" beside a map covered in
   * susceptible ground, which is the one reading an operator must not take away from this card.
   *
   * km_ground is null, not 0, for a lane that does not rate ground at all (snow on the road,
   * water, ice, fog) - so this row appears only where there is a real ground figure to give.
   */
  /**
   * Said only when the road GEOMETRY itself is a month old.
   *
   * road_points() serves a file past its thirty-day clock rather than withholding it, because a
   * board with no roads at all answers nothing - but a stale file presented in silence is the
   * same outage in a quieter form. The forecast on top of it is current either way; it is where
   * the roads ARE that has not been refreshed.
   */
  #networkAgeNote(doc) {
    const a = doc?.network_age;
    if (!a?.stale) return "";
    return `<p class="db-note">The road <b>geometry</b> here was last rebuilt
      <b>${esc(num(a.age_days))} days</b> ago, past its ${esc(num(a.max_age_days))}-day refresh, and a
      rebuild is owed &mdash; the NHA source has been unreachable. Highways do not move in a month, so
      the stretches and kilometres still stand; the <b>forecast</b> on top of them is this run.</p>`;
  }

  #groundRow(sv) {
    const km = sv?.km_ground;
    if (km == null || !(km > 0)) return "";
    return `<div class="db-susrow"><span>On ${esc(sv.ground_label || "susceptible ground")}</span>
      <b>${esc(num(km))} km</b> <small>whatever the weather</small></div>`;
  }

  /**
   * Why nothing is susceptible today when the map is shaded anyway.
   *
   * Only printed when the two figures genuinely disagree in the way that confuses: no kilometre
   * rated by this day, but kilometres standing on the ground the overlay draws. Saying it here
   * is cheaper than leaving an operator to conclude the layer is broken.
   */
  #zeroSusNote(doc, sv) {
    if (!sv || Number(sv.km_affected || 0) > 0) return "";
    const km = sv.km_ground;
    if (km == null || !(km > 0)) return "";
    const trigger = doc?.hazard === "avalanche" ? "new snow" : "rain";
    return `<p class="db-note">No kilometre of this network is rated susceptible <b>by this day</b>,
      yet <b>${esc(num(km))} km</b> of it runs on ${esc(sv.ground_label || "susceptible ground")} &mdash;
      which is what the shaded ground on the map is showing. The two are different statements and
      both are true: the shading is the <b>standing ground</b>, and the zero is this day&rsquo;s
      ${esc(trigger)} staying below the threshold that would act on it. Step the day forward to see
      whether it does.</p>`;
  }

  /**   * Why a zero is a zero. Fog is the one lane that can decline to answer: the stability term is
   * read at 850 hPa, so where the ground rises above that level there is NO FIGURE, which is a
   * different statement from "no fog". The district's assessable share is printed higher up, but
   * that is an AREA share and a reader naturally applies it to the road figure underneath - and
   * for roads it is usually wrong, because roads follow valley floors. Mansehra on 29 December
   * 2026: 31% of the district assessable, and 100% of its 248 km of national road assessed, all
   * of it clear. So the road says its own assessed share rather than leaving the area share to
   * be misread.
   */
  #noFigureRow(doc, sv, L) {
    if (!doc || doc.hazard !== "fog") return "";
    const nf = Number((L ? L.no_figure_km : doc.no_figure_km) || 0);
    const net = Number(sv?.km_network || 0);
    if (!net) return "";
    if (nf > 0) {
      return `<div class="db-susrow"><span>No figure</span><b>${esc(num(nf))} km</b>
        <small>above the 850 hPa level the index is read at</small></div>`;
    }
    if (Number(sv?.km_affected || 0) > 0) return "";
    return `<p class="db-note">Every kilometre of this network is low enough to be assessed, and
      came back clear &mdash; this is a measured zero, not a gap. The share quoted above is of the
      district&rsquo;s AREA; roads here follow ground below the level the index is read at.</p>`;
  }

  /** The method, the limits and the sources. Every lane ends with these, river swaths included:
   *  a figure on this card is only usable next to what it will not say. */
  #susFoot(doc) {
    return `<details class="db-susm"><summary>How this is worked out, and what it will not say</summary>
      ${["static", "forecast", "dynamic", "two_figures", "exposure", "network"].map((f) => doc.method?.[f]
        ? `<p><b>${f === "static" ? "The ground (static)" : (f === "dynamic" || f === "forecast") ? "This day (dynamic)" : f === "two_figures" ? "Ground versus day" : f === "exposure" ? "Exposure" : "The network"}:</b> ${esc(doc.method[f])}</p>` : "").join("")}
      <p><b>Limits:</b> ${esc(doc.limits || "")}</p>
      <ul class="db-suscite">${(doc.sources || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul></details>
      ${doc.run ? `<p class="db-note">${esc(doc.source_report ? "ECMWF IFS run" : "Run")} ${esc(doc.run)}${doc.date ? ` · forecast for ${esc(doc.date)}` : ""}</p>` : ""}`;
  }

  /**
   * River flood swaths: which published envelopes reach this district, how wide each is here,
   * and everything inside it - beside what satellites have actually seen under water.
   *
   * The modelled swath and the observed record are kept APART on purpose. Nationally only 27% of
   * the flooding seen between 2003 and 2018 fell inside any of these 20 envelopes, so an operator
   * who reads them as the flood-prone land will be wrong three times in four.
   */
  #susRivers(d, doc) {
    const out = [];
    out.push(`<p class="db-note">This is a <b>susceptibility map, not a forecast</b> — it does not change with the day picker, and nothing here says a river is rising. Whether one is rising today is the <b>River floods</b> lane above, which leads with the Flood Forecasting Division.</p>`);

    const rivers = doc.rivers || [];
    if (!rivers.length) {
      out.push(`<p class="db-note">No published river flood envelope reaches ${esc(d.name)}. That is not the same as no flood risk: these 20 swaths cover the seven main stems only, and water from urban drainage, a hill torrent or a flash flood away from a main river is outside every one of them.</p>`);
    } else {
      if (doc.swath_note) out.push(`<p class="db-note">${esc(doc.swath_note)}</p>`);
      const order = doc.exposure_order || SUS_EXPOSURE;
      for (const r of rivers) {
        const sev = r.severities || [];
        const legend = sev.map((x) => `<div><i style="background:${x.color}"></i>${esc(x.severity)} flood<span>${esc(num(x.km2))} km²</span></div>`).join("");
        const rows = order.filter(([key]) => sev.some((x) => x.exposed?.[key]))
          .map(([key, lbl]) => `<tr><td>${esc(lbl)}</td>${sev.map((x) =>
            `<td>${x.exposed?.[key] == null ? "—" : (key === "population" ? people(x.exposed[key]) : num(x.exposed[key]))}</td>`).join("")}</tr>`).join("");
        const table = rows ? `<table class="db-sustab"><thead><tr><th></th>${sev.map((x) =>
          `<th style="color:${x.color}">${esc(x.severity)}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table>`
          : `<p class="db-note">The swath touches this district but nothing counted falls inside it.</p>`;
        const miss = sev.length < (doc.severity_order || []).length
          ? `<p class="db-note">This river publishes only ${sev.map((x) => esc(x.severity.toLowerCase())).join(" and ")} — that is the source dataset, not a gap here.</p>` : "";
        const seen = r.observed_share == null ? ""
          : `<p class="db-note">Satellites have caught <b>${esc(num(Math.round(r.observed_share * 100)))}%</b> of this river's swath under water somewhere between 2003 and 2018${r.observed_share < 0.35 ? ` — <b>low</b>, so this swath is far less tested than the Indus and Chenab ones, which is not the same as safer` : ""}.</p>`;
        out.push(`<div class="db-susav"><b>${esc(r.river)}</b>
          <small>widest swath here ${esc(num(r.widest_km2))} km²${sev[0]?.total_km2 ? `, of ${esc(num(sev[0].total_km2))} km² nationally across ${esc(sev[0].districts_touched)} districts` : ""}</small>
          ${legend ? `<div class="db-suslegend">${legend}</div>` : ""}${table}${miss}${seen}</div>`);
      }
    }

    // --- what has actually been seen here, which is a different question entirely
    const hi = doc.history;
    if (hi) {
      const pct = hi.share == null ? null : Math.round(hi.share * 100);
      out.push(`<div class="db-susav"><b>What has actually been seen under water here</b>
        <small>observed, ${esc(num(hi.events))} events ${hi.years?.length ? `${hi.years[0]}–${hi.years[hi.years.length - 1]}` : ""} · not a forecast, not an envelope</small>
        <div class="db-susrow"><span>Ever seen flooded</span><b>${esc(num(hi.ever_km2))} km²</b>${pct == null ? "" : ` <small>${pct}% of the district</small>`}</div>
        ${hi.repeat_km2 ? `<div class="db-susrow"><span>Flooded three times or more</span><b>${esc(num(hi.repeat_km2))} km²</b></div>` : ""}
        ${hi.sentence ? `<p class="db-note">${esc(hi.sentence)}</p>` : ""}
        ${hi.national ? `<p class="db-note">Nationally, of the <b>${esc(num(hi.national.observed_flooded_km2))} km²</b> satellites saw flooded in that period, only <b>${esc(num(Math.round(hi.national.share_of_observed_inside_an_envelope * 100)))}%</b> fell inside any of the 20 swaths above. Water outside a swath is <b>normal</b>, not a surprise.</p>` : ""}
        ${(hi.caveats || []).length ? `<ul class="db-suscite">${hi.caveats.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}</div>`);
    }
    return out.join("");
  }

  /** One area block: the size of the zone, then everything measured inside it. */
  #susArea(area, title, doc) {
    if (!area) return "";
    const labels = area.labels || [];
    const colors = area.colors || [];
    const km2 = area.km2;
    const ex = area.exposed;
    if (!ex && !km2) return "";
    const rows = labels.map((l, k) => {
      if (!k && !(km2 && km2[0])) return "";
      const v = km2 ? km2[k] : null;
      return k ? `<div><i style="background:${colors[k] || "#64748b"}"></i>${esc(l)}<span>${v == null ? "" : `${num(v)} km²`}</span></div>` : "";
    }).join("");
    const hot = labels.map((l, k) => k).filter((k) => k > 0 && ex && Object.values(ex).some((a) => a[k]));
    const table = hot.length ? `<table class="db-sustab"><thead><tr><th></th>${hot.map((k) =>
      `<th style="color:${colors[k] || "inherit"}">${esc(labels[k])}</th>`).join("")}</tr></thead><tbody>${
      (doc.exposure_order || SUS_EXPOSURE).filter(([key]) => ex[key] && hot.some((k) => ex[key][k]))
        .map(([key, lbl]) => `<tr><td>${esc(lbl)}</td>${hot.map((k) =>
          `<td>${key === "population" ? people(ex[key][k]) : num(ex[key][k])}</td>`).join("")}</tr>`).join("")
      }</tbody></table>` : `<p class="db-note">Nothing in this district falls in a rated class ${title.startsWith("In the") ? "on this day" : ""}.</p>`;
    return `<div class="db-susav"><b>${esc(title)}</b>
      ${area.cell_km ? `<small>computed on ${esc(num(area.cell_km))} km cells${area.drawn_at_km ? `, drawn at ${esc(num(area.drawn_at_km))} km` : ""}</small>` : ""}
      ${area.per_day === false ? `<p class="db-note">This zone is the <b>worst of the whole forecast window</b>, not this day alone: the report in memory was built before per-day zones were kept. It reverts to the day on the next run.</p>` : ""}
      ${rows ? `<div class="db-suslegend">${rows}</div>` : ""}${table}</div>`;
  }

  /** The layers on the board's OWN map instance. One source per kind, never per hazard. */
  #syncSus() {
    const map = this.#map;
    if (!map) return;
    const active = this.#susActive();
    if (!active.length) { this.#removeSus(); return; }
    if (!map.isStyleLoaded?.()) { map.once("idle", () => this.#syncSus()); return; }

    // --- lines: merge every hazard whose "road" toggle is on into one feature collection, each
    // feature carrying the hazard it came from so the click handler can say which.
    const feats = [];
    for (const h of active) {
      if (!this.#susOn[`${h}:road`]) continue;
      const doc = this.#susDoc(h);
      const col = (lv) => (doc.classes || []).find((c) => c.k === lv)?.color || "#64748b";
      for (const f of (doc?.roads?.features || [])) {
        feats.push({ ...f, properties: { ...f.properties, __h: h, __c: col(f.properties.lv) } });
      }
      // The local network, rated by the same rules and carried on the SAME source so it shares
      // one click handler and cannot duplicate a layer. `net` tells the two apart everywhere.
      for (const f of (doc?.local?.roads?.features || [])) {
        feats.push({ ...f, properties: { ...f.properties, __h: h, __c: col(f.properties.lv) } });
      }
    }
    this.#susLines(map, feats);

    // --- the two image overlays, at most one of each
    // `find` must skip the flood lane: it has a zone toggle but no image to put in the source,
    // and taking it here would silently hide a landslide zone the operator also asked for.
    const zh = active.find((h) => this.#susOn[`${h}:zone`] && this.#susDoc(h)?.zone);
    const gh = active.find((h) => this.#susOn[`${h}:ground`]);
    this.#susImage(map, SUS_ZONE_SRC, SUS_ZONE_ID, zh ? this.#susDoc(zh)?.zone : null, SUS_ROAD_ID);
    this.#susImage(map, SUS_GZONE_SRC, SUS_GZONE_ID, gh ? this.#susDoc(gh)?.ground_zone : null, SUS_ZONE_ID);
    // Every other road, under the rated national lines and over the zone, so an operator can see
    // which of the routes people actually take run through the affected ground.
    this.#susOsm(map, active.some((h) => this.#susOn[`${h}:road`]));
    // The published river swaths, as vector tiles the browser fetches itself.
    this.#susRiver(map, (active.includes("flood") && this.#susOn["flood:zone"]) ? this.#susDoc("flood") : null);
    this.#susLegend(active);
  }

  #susLines(map, feats) {
    const data = { type: "FeatureCollection", features: feats };
    if (!feats.length) {
      if (map.getSource(SUS_SRC)) map.getSource(SUS_SRC).setData(data);
      for (const id of [SUS_GROUND_ID, SUS_ROAD_ID, SUS_AV_ID]) {
        if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "none");
      }
      return;
    }
    if (!map.getSource(SUS_SRC)) map.addSource(SUS_SRC, { type: "geojson", data });
    else map.getSource(SUS_SRC).setData(data);
    if (!map.getLayer(SUS_GROUND_ID)) {
      // Static first, so it sits under everything: the ground a slide could come from.
      map.addLayer({ id: SUS_GROUND_ID, type: "line", source: SUS_SRC,
        filter: [">=", ["coalesce", ["get", "avc"], 0], 2],
        layout: { "line-cap": "round" },
        paint: { "line-width": 7, "line-opacity": 0.5, "line-dasharray": [1, 1.4], "line-color": SUS_GROUND_COLOR } });
      // Thinner for a provincial road: rated by the same rules, but a community-named road
      // should not read as loudly as a national highway an operator can call in.
      //
      // THE CASE GOES INSIDE THE STOPS, NOT AROUND THEM. `["zoom"]` may only be the input of a
      // TOP-LEVEL "step" or "interpolate", so wrapping two zoom curves in a `case` is rejected
      // by the style spec - and Mapbox drops the WHOLE property when it is, which left every
      // rated road at the 1 px default and is how this was found. Interpolating between two
      // per-feature outputs is exactly equivalent and is the shape the hover outline above
      // already uses: the widths below are the same six numbers as before.
      const byNet = (osm, nat) => ["case", ["==", ["get", "net"], "osm"], osm, nat];
      map.addLayer({ id: SUS_ROAD_ID, type: "line", source: SUS_SRC,
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-width": ["interpolate", ["linear"], ["zoom"],
                   6, byNet(0.9, 1.6), 10, byNet(2.0, 3.4), 13, byNet(3.2, 5)],
                 // The colour travels ON the feature: four hazards share one source, and each has
                 // its own palette, so a match expression here could only be right for one.
                 "line-color": ["coalesce", ["get", "__c"], "#64748b"] } });
      map.addLayer({ id: SUS_AV_ID, type: "line", source: SUS_SRC,
        filter: [">=", ["coalesce", ["get", "av"], 0], 1],
        layout: { "line-cap": "round" },
        paint: { "line-width": 3, "line-offset": 4, "line-dasharray": [0.6, 0.8],
                 "line-color": ["match", ["get", "av"], 2, SUS_ADV_COLORS[2], SUS_ADV_COLORS[1]] } });
      this.#susClick = (e) => {
        const f = e.features?.[0];
        if (!f) return;
        this.#susPick = f.properties;
        e.originalEvent?.stopPropagation?.();
        this.#draw();
      };
      this.#susMove = () => { map.getCanvas().style.cursor = "pointer"; };
      this.#susLeave = () => { map.getCanvas().style.cursor = ""; };
      for (const id of [SUS_ROAD_ID, SUS_AV_ID]) {
        map.on("click", id, this.#susClick);
        map.on("mousemove", id, this.#susMove);
        map.on("mouseleave", id, this.#susLeave);
      }
    }
    for (const id of [SUS_GROUND_ID, SUS_ROAD_ID, SUS_AV_ID]) {
      if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "visible");
    }
  }

  /**
   * The whole OpenStreetMap vehicle network on the board's own map.
   *
   * It is NOT rated: NCOP has no forecast value and no terrain at these roads' own points, only
   * per-pixel kilometres, so colouring them by class here would be inventing a number. What it
   * does do is show WHERE they run, over a zone that is rated - which is the question the
   * national-only layer could not answer in a district the NHA network never enters.
   */
  #susOsm(map, show) {
    const ids = [SUS_OSM_CASE_ID, SUS_OSM_ID, SUS_OSM_UNPAVED_ID];
    if (!show) {
      for (const id of ids) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "none");
      return;
    }
    if (!map.getSource(SUS_OSM_SRC)) map.addSource(SUS_OSM_SRC, { ...osmRoadSpec.source });
    if (!map.getLayer(SUS_OSM_ID)) {
      // Under the board's own rated lines, so a named national stretch always reads on top.
      const under = map.getLayer(SUS_ROAD_ID) ? SUS_ROAD_ID : undefined;
      const base = { type: "line", source: SUS_OSM_SRC, "source-layer": osmRoadSpec.sourceLayer, minzoom: 5 };
      map.addLayer({ ...base, id: SUS_OSM_CASE_ID,
        filter: ["all", osmRoadSpec.isMajor, ["!=", ["get", "brunnel"], "bridge"]],
        layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": osmRoadSpec.casing, "line-opacity": 0.45, "line-width": osmRoadSpec.widthExpr(1.4) } }, under);
      map.addLayer({ ...base, id: SUS_OSM_ID,
        filter: ["all", osmRoadSpec.isClass, ["!", osmRoadSpec.unpaved]],
        layout: { "line-join": "round", "line-cap": "round", "line-sort-key": osmRoadSpec.rank },
        // Dimmer than the sidebar layer draws it: here it is context under a rated overlay, not
        // the subject. The class colours are the sidebar's own, so the two agree.
        paint: { "line-color": osmRoadSpec.colorByClass, "line-width": osmRoadSpec.roadWidth, "line-opacity": 0.55 } }, under);
      map.addLayer({ ...base, id: SUS_OSM_UNPAVED_ID,
        filter: ["all", osmRoadSpec.isClass, osmRoadSpec.unpaved],
        layout: { "line-join": "round", "line-cap": "butt", "line-sort-key": osmRoadSpec.rank },
        // Unpaved is the vulnerability signal: it washes out in rain a paved road shrugs off, and
        // it is usually the only way into the village behind it. Dashed, as the sidebar draws it.
        paint: { "line-color": osmRoadSpec.colorByClass, "line-width": osmRoadSpec.roadWidth,
                 "line-opacity": 0.75, "line-dasharray": [2, 1.4] } }, under);
    }
    for (const id of ids) if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", "visible");
  }

  /**
   * The published river flood swaths that reach the selected district.
   *
   * These are the sidebar's own 20 GeoServer layers, requested as vector tiles by the browser for
   * the viewport only, so the board's payload carries no geometry and NCOP stores none. Only the
   * rivers that actually reach this district are added - at most three, nine layers - and they go
   * on in High, Medium, Low order so the nested swaths stay visible: the smallest, yellow one
   * (the land that floods even in a modest flood) ends up on top.
   */
  /** window.__ncopSusDiag() - why the river swaths are or are not on the map.
   *
   *  Every stage of the chain in one object, because the chain is long and each link fails
   *  silently: the hazard chip, the toggle, the fetched document, the layers, and where those
   *  layers sit relative to the choropleth that can hide them. */
  #susDiag() {
    const map = this.#map, out = {
      mapOn: !!this.#ui.mapOn, selected: this.#ui.sel || null,
      floodChipOn: this.#hzOn("flood"), swathToggle: !!this.#susOn["flood:zone"],
      active: this.#susActive(), styleLoaded: !!map?.isStyleLoaded?.(),
    };
    const key = this.#ui.sel ? this.#susKey(this.#ui.sel, 0, "flood") : null;
    const doc = key ? this.#sus.get(key) : null;
    out.docKey = key;
    out.docState = this.#susState.get(key) || (doc ? "loaded" : "never fetched");
    out.tilesUrl = doc?.tiles?.url || null;
    out.swaths = (doc?.rivers || []).flatMap((r) => (r.severities || [])
      .filter((x) => (x.km2 || 0) > 0).map((x) => `${r.river}/${x.severity}/${x.key} ${x.km2}km2`));
    out.keysAdded = [...this.#susRivKeys];
    if (map) {
      const order = (map.getStyle().layers || []).map((l) => l.id);
      out.zoom = Number(map.getZoom().toFixed(2));
      out.fillAt = order.indexOf(FILL_ID);
      out.layers = order.map((id, i) => [id, i]).filter(([id]) => id.startsWith(SUS_RIV_PRE))
        .map(([id, i]) => `${id} @${i}${i < out.fillAt ? " UNDER the choropleth" : ""}`);
      out.sourcesLoaded = this.#susRivKeys.map((k) => {
        const s = map.getSource(SUS_RIV_PRE + k);
        return `${k}: ${!s ? "missing" : (map.isSourceLoaded(SUS_RIV_PRE + k) ? "loaded" : "loading")}`;
      });
      out.featuresOnScreen = this.#susRivKeys.map((k) => {
        try { return `${k}: ${map.querySourceFeatures(SUS_RIV_PRE + k, { sourceLayer: k }).length}`; }
        catch (e) { return `${k}: ${e.message}`; }
      });
    }
    return out;
  }

  #susRiver(map, doc) {
    const want = [];
    if (doc?.tiles?.url) {
      for (const r of (doc.rivers || [])) {
        for (const x of (r.severities || [])) {
          if ((x.km2 || 0) > 0) want.push({ key: x.key, color: x.color, river: r.river, severity: x.severity });
        }
      }
      // High first so it lands at the bottom of the stack; Low last, drawn on top.
      want.sort((a, b) => (doc.severity_order || []).indexOf(a.severity) - (doc.severity_order || []).indexOf(b.severity));
    }
    const keep = new Set(want.map((w) => w.key));
    for (const key of this.#susRivKeys) {
      if (keep.has(key)) continue;
      for (const sfx of ["-fill", "-line"]) {
        const id = `${SUS_RIV_PRE}${key}${sfx}`;
        if (map.getLayer(id)) map.removeLayer(id);
      }
      if (map.getSource(SUS_RIV_PRE + key)) map.removeSource(SUS_RIV_PRE + key);
    }
    this.#susRivKeys = [...keep];
    if (!want.length) return;
    // Under the rated road lines and the district outline, over the basemap.
    const under = map.getLayer(SUS_OSM_CASE_ID) ? SUS_OSM_CASE_ID
      : (map.getLayer(SUS_ROAD_ID) ? SUS_ROAD_ID : (map.getLayer(LINE_ID) ? LINE_ID : undefined));
    for (const w of want) {
      const src = SUS_RIV_PRE + w.key;
      if (!map.getSource(src)) {
        // maxzoom 16, not 22. GWC serves every zoom with a 200, but the swath geometry stops
        // at 16: measured 17 Dec 2026 over the Lower Indus at Rajanpur, z16 returns 206 bytes
        // and z17-z20 return 200 OK with ZERO bytes. Claiming 22 therefore made Mapbox fetch
        // empty tiles past z16 and the swaths vanished exactly when an operator zoomed in to
        // look at them. At 16 it overzooms the deepest real tile instead, and they stay drawn.
        map.addSource(src, { type: "vector", scheme: "tms", maxzoom: RIVER_MAX_ZOOM,
          tiles: [doc.tiles.url.replace("{key}", w.key)] });
      }
      if (!map.getLayer(`${src}-fill`)) {
        map.addLayer({ id: `${src}-fill`, type: "fill", source: src, "source-layer": w.key,
          paint: { "fill-color": w.color, "fill-opacity": 0.3 } }, under);
        map.addLayer({ id: `${src}-line`, type: "line", source: src, "source-layer": w.key,
          paint: { "line-color": w.color, "line-width": 1.2 } }, under);
      }
      for (const sfx of ["-fill", "-line"]) {
        const id = `${src}${sfx}`;
        map.setLayoutProperty(id, "visibility", "visible");
        // Re-assert the position on EVERY sync, not just at creation. The choropleth is added
        // back whenever the map layer is rebuilt, and Mapbox appends, so a swath created before
        // that rebuild ends up underneath an opaque fill and silently stops being visible.
        if (under && map.getLayer(under)) { try { map.moveLayer(id, under); } catch { /* gone mid-sync */ } }
      }
    }
  }

  /** A hazard zone as a Mapbox image source. The PNG arrives inline with the figures (a few
   *  hundred bytes to a few kB), so there is no second request and nothing to cache-bust. */
  #susImage(map, srcId, layerId, img, below) {
    if (!img?.url) {
      if (map.getLayer(layerId)) map.removeLayer(layerId);
      if (map.getSource(srcId)) map.removeSource(srcId);
      return;
    }
    const src = map.getSource(srcId);
    if (src?.updateImage) {
      src.updateImage({ url: img.url, coordinates: img.coordinates });
    } else {
      if (map.getLayer(layerId)) map.removeLayer(layerId);
      if (map.getSource(srcId)) map.removeSource(srcId);
      map.addSource(srcId, { type: "image", url: img.url, coordinates: img.coordinates });
    }
    if (!map.getLayer(layerId)) {
      // Under the road lines, so a susceptible road stays readable on top of its own zone.
      const under = map.getLayer(below) ? below : (map.getLayer(FILL_ID) ? LINE_ID : undefined);
      map.addLayer({ id: layerId, type: "raster", source: srcId,
        paint: { "raster-opacity": 0.72, "raster-resampling": "nearest", "raster-fade-duration": 0 } }, under);
    }
  }

  #susLegend(active) {
    let el = document.getElementById(SUS_LEGEND_ID);
    if (!active?.length) { el?.remove(); return; }
    const parts = [];
    for (const h of active) {
      const doc = this.#susDoc(h);
      if (!doc) continue;
      const name = esc(this.#doc.hazards[h] || h);
      if (this.#susOn[`${h}:road`] && (doc.stats || doc.local?.stats)) {
        // OpenStreetMap's main roads include the national highways, so they are the one figure to
        // print; the national table only where that network is missing.
        const st = doc.local?.stats || doc.stats;
        parts.push(`<b>${name} — roads, ${esc(this.#dayLabel(doc.day))}</b>` + (doc.classes || []).filter((c) => c.k > 0).map((c) => {
          const km = (st.by_class || []).find((b) => b.k === c.k)?.km;
          return `<div><i style="background:${c.color}"></i>${esc(c.label)}<span>${km == null ? "" : `${num(km)} km`}</span></div>`;
        }).join(""));
      }
      if (this.#susOn[`${h}:zone`] && doc.area) {
        parts.push(`<b>${name} — forecast zone</b>` + (doc.area.labels || []).map((l, k) => k
          ? `<div><i style="background:${(doc.area.colors || [])[k] || "#64748b"}"></i>${esc(l)}<span>${doc.area.km2?.[k] == null ? "" : `${num(doc.area.km2[k])} km²`}</span></div>` : "").join(""));
      }
      if (h === "flood" && this.#susOn["flood:zone"]) {
        const rows = (doc.rivers || []).map((r) => (r.severities || []).map((x) =>
          `<div><i style="background:${x.color}"></i>${esc(r.river)} — ${esc(x.severity)}<span>${num(x.km2)} km²</span></div>`).join("")).join("");
        parts.push(`<b>${name} — published swaths</b>` + (rows || `<div><span>no swath reaches this district</span></div>`));
      }
      if (this.#susOn[`${h}:ground`] && doc.ground_area) {
        parts.push(`<b>${name} — the ground</b>` + (doc.ground_area.labels || []).map((l, k) => k
          ? `<div><i style="background:${(doc.ground_area.colors || [])[k] || "#64748b"}"></i>${esc(l)}<span>${doc.ground_area.km2?.[k] == null ? "" : `${num(doc.ground_area.km2[k])} km²`}</span></div>` : "").join(""));
      }
    }
    if (!parts.length) { el?.remove(); return; }
    if (!el) {
      el = document.createElement("div");
      el.id = SUS_LEGEND_ID;
      el.className = "db-maplegend db-suslegmap";
      this.#legendHost()?.appendChild(el);
    }
    const osm = active.some((h) => this.#susOn[`${h}:road`])
      ? `<b>Every other road</b><div><i style="background:${osmRoadSpec.casing};outline:1px solid #94a3b8"></i>clear, or a minor road<span>not coloured</span></div><div><i style="background:transparent;border-bottom:2px dashed #64748b"></i>recorded as unpaved<span>from zoom 12</span></div>`
      : "";
    el.innerHTML = `${parts.join("")}${osm}<small>screening · not observed closures</small>`;
  }

  #removeSus() {
    const map = this.#map;
    this.#susLegend(null);
    this.#susPick = null;
    if (!map) return;
    try {
      for (const id of [SUS_ROAD_ID, SUS_AV_ID]) {
        if (this.#susClick) map.off("click", id, this.#susClick);
        if (this.#susMove) map.off("mousemove", id, this.#susMove);
        if (this.#susLeave) map.off("mouseleave", id, this.#susLeave);
      }
      this.#susClick = this.#susMove = this.#susLeave = null;
      for (const key of this.#susRivKeys) {
        for (const sfx of ["-fill", "-line"]) {
          const id = `${SUS_RIV_PRE}${key}${sfx}`;
          if (map.getLayer(id)) map.removeLayer(id);
        }
        if (map.getSource(SUS_RIV_PRE + key)) map.removeSource(SUS_RIV_PRE + key);
      }
      this.#susRivKeys = [];
      for (const id of [SUS_OSM_UNPAVED_ID, SUS_OSM_ID, SUS_OSM_CASE_ID,
                        SUS_ZONE_ID, SUS_GZONE_ID, SUS_AV_ID, SUS_ROAD_ID, SUS_GROUND_ID]) {
        if (map.getLayer(id)) map.removeLayer(id);
      }
      for (const id of [SUS_OSM_SRC, SUS_ZONE_SRC, SUS_GZONE_SRC, SUS_SRC]) {
        if (map.getSource(id)) map.removeSource(id);
      }
    } catch { /* style already gone */ }
  }
  // The districts that get a weather animation, grouped by what it looks like and
  // how strong it reads. Mirrors #mapLevels: same hazard filter, same day window,
  // so what animates is exactly what the choropleth has coloured. One group per
  // kind and level, because each needs its own stencil.
  #fxGroups() {
    const ui = this.#ui;
    if (!this.#doc || !ui.fx || !ui.mapOn || ui.mapDay === "risk") return [];
    const day = ui.mapDay === "win" ? null : Number(ui.mapDay);
    const byKind = new Map();                 // kind -> Map(level -> district names)
    for (const d of this.#doc.districts) {
      const worst = new Map();                // kind -> worst level in this district
      for (const e of d.hazards) {
        // PMD is one lane carrying thirteen different hazards, told apart only by the element
        // PMD itself names, so it resolves per entry rather than per lane.
        const kind = e.h === "pmd" ? PMD_FX(e.el) : FX_KINDS[e.h];
        if (!kind || !this.#eOn(e)) continue;
        const k = e.day ?? 0;
        if (day == null ? k > ui.win : k !== day) continue;
        if (e.lvl > (worst.get(kind) || 0)) worst.set(kind, e.lvl);
      }
      let bk = null, bl = 0;                  // the one hazard this district shows
      for (const [kind, lvl] of worst) {
        if (lvl < 1) continue;
        if (lvl > bl || (lvl === bl && FX_ORDER.indexOf(kind) < FX_ORDER.indexOf(bk))) { bk = kind; bl = lvl; }
      }
      if (!bk) continue;
      if (!byKind.has(bk)) byKind.set(bk, new Map());
      const lv = byKind.get(bk);
      if (!lv.has(bl)) lv.set(bl, []);
      lv.get(bl).push(d.name);
    }
    const out = [];
    for (const [kind, lv] of byKind) for (const [level, names] of lv) out.push({ kind, level, names });
    return out;
  }

  // Built on first use and kept, so toggling it off and on again does not rebuild
  // the canvases. It sits at z-index 3, under both particle canvases and well
  // under the dock.
  #fxSync() {
    const ui = this.#ui;
    if (!this.#map || !ui.fx || !ui.mapOn) { this.#fx?.setEnabled(false); return; }
    if (!this.#fx) {
      try {
        this.#fx = createWeatherFx({ map: this.#map, sourceId: SRC_ID, sourceLayer: SRC_LAYER, zIndex: 6 });
      } catch (_) { this.#fx = null; return; }     // never let decoration break the board
    }
    this.#fx.setEnabled(true);
    this.#fx.update(this.#fxGroups());
  }

  #removeMapLayer() {
    const map = this.#map;
    this.#fx?.destroy();
    this.#fx = null;
    this.#removeSus();
    this.#legend(null);
    if (!map) return;
    try {
      if (this.#mapClick) map.off("click", FILL_ID, this.#mapClick);
      if (this.#mapMove) map.off("mousemove", FILL_ID, this.#mapMove);
      if (this.#mapLeave) map.off("mouseleave", FILL_ID, this.#mapLeave);
      this.#mapClick = this.#mapMove = this.#mapLeave = null;
      if (this.#styleReload) map.off("style.load", this.#styleReload);
      this.#styleReload = null;
      if (map.getLayer(FILL_ID)) map.removeLayer(FILL_ID);
      if (map.getLayer(LINE_ID)) map.removeLayer(LINE_ID);
      if (map.getSource(SRC_ID)) map.removeSource(SRC_ID);
      map.getCanvas().style.cursor = "";
    } catch { /* style already gone */ }
    this.#states.clear();
    this.#hover = null;
    this._pal = null;
  }
}
