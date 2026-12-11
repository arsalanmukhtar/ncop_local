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

import { exportBrief } from "./decision-board-brief.js";
import { boundaryTileUrl } from "./boundary-tiles.js";

const API = `${window.location.origin}/api/decision-board/`;
const MODAL_ID = "decisionBoardModal";
const BTN_ID = "decisionBoardToggle";
const SRC_ID = "decision-board-districts";
const FILL_ID = "decision-board-fill";
const LINE_ID = "decision-board-line";
const LEGEND_ID = "decisionBoardLegend";
// Road susceptibility: ONE source, three layers on it. Separate from the choropleth
// above so neither can clear the other, and never added until an operator asks.
const SUS_SRC = "decision-board-sus";
const SUS_GROUND_ID = "decision-board-sus-ground";   // static: snow-slide release ground
const SUS_ROAD_ID = "decision-board-sus-road";       // dynamic: this day's road class
const SUS_AV_ID = "decision-board-sus-av";           // dynamic: this day's snow-slide advisory
const SUS_LEGEND_ID = "decisionBoardSusLegend";
// Which hazards the road layers are about. Snow drives the blockage classes; snow slides
// drive the advisory. Both read the same Snowfall report, so one fetch serves both.
const SUS_HAZARDS = { snow: "road", avalanche: "av" };
const SRC_LAYER = "district_boundary";
// Read at addSource time, so a host elected earlier in this session is used straight away
// rather than after a round of failed tiles. See boundary-tiles.js.
const DISTRICT_TILES = () => boundaryTileUrl("district_boundary");
const DISTRICT_BOUNDS = [60.7795, 23.7445, 79.3996, 37.1575];   // = GCOP_TILE_BOUNDS.district_boundary
const REFRESH_MS = 10 * 60 * 1000;
const WINDOWS = [[0, "Today"], [2, "Next 3 days"], [6, "Next 7 days"]];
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
  #el = null;
  #doc = null;
  // hazards starts EMPTY and nothing is ranked, counted or coloured on the map
  // until the operator picks. It used to be filled with every non-background
  // key on first open, so the board answered a question nobody had asked and
  // painted all 163 districts before anyone chose what they were looking for.
  // chips starts open, because with nothing selected the chooser IS the board.
  #ui = { win: 2, method: "worst", hazards: new Set(), chips: true, province: "", q: "", tab: "situation", sel: null, mapOn: true, mapDay: "win", dq: "", dsel: "" };
  #rows = [];
  // The multi-centre meteogram, one district at a time. Never part of the board document:
  // six centres x six variables x fifteen days for 163 districts would be megabytes on a
  // payload re-fetched every ten minutes, and would exhaust the forecast service's whole
  // daily allowance in a single refresh.
  #mg = new Map();            // district name -> doc
  #mgState = new Map();       // district name -> "loading" | "failed"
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
  #susOn = { road: false, av: false };   // the two toggles, independent, both off by default
  #susPick = null;              // the stretch last clicked on the map
  #susClick = null;             // the map handler, so it can be taken off again
  #susMove = null;
  #susLeave = null;

  constructor(map) {
    this.#map = map;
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
    clearInterval(this.#timer);
    clearTimeout(this._soon);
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
    el.dataset.dbW = w < 372 ? "narrow" : w < 760 ? "mid" : "wide";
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
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      this.#mg.set(name, await r.json());
      this.#mgState.delete(name);
    } catch (e) {
      console.warn("[decision-board] meteogram", name, e);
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
      const hz = d.hazards.filter((e) => this.#hzOn(e.h) && (e.day ?? 0) <= ui.win);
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
    const ranked = tab === "situation" || tab === "week" || tab === "outlook";
    body.innerHTML = `${this.#nothingPicked() ? "" : this.#summary(rows)}${this.#tabs()}<div class="db-tab">${
      this.#nothingPicked() && ranked ? this.#pickPrompt()
        : tab === "situation" ? this.#situation(rows) : tab === "week" ? this.#week(rows)
          : tab === "outlook" ? this.#outlook() : tab === "inbox" ? this.#inbox()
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
    this.#syncMap();
    this.#syncSus();
    this.#syncFrame();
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

  #header() {
    const doc = this.#doc;
    const bad = doc ? doc.sources.filter((s) => s.state !== "ok").length : 0;
    const noPick = doc && this.#nothingPicked() ? " disabled data-nopick" : "";
    return `<div class="db-head">
      <span class="db-grip" aria-hidden="true"><span></span><span></span><span></span></span>
      <div class="db-title"><b>Decision Board</b><span>${doc ? `${esc(ago(doc.generated_at))} · ${doc.districts.length} districts · ${doc.sources.length} sources${bad ? ` · <span class="db-warnchip" title="See Sources & method">${bad} need attention</span>` : ""}` : "Which districts need attention, for what, how many people, how soon"}</span></div>
      <div class="db-head-actions">
        <span class="db-refreshing" role="status" aria-live="polite"></span>
        ${doc ? `<span class="db-export" role="group" aria-label="Daily brief"><span>Brief</span>
          <button type="button" data-db-act="brief" data-fmt="pdf"${noPick} title="${noPick ? "Pick at least one hazard first: a brief built from an empty selection would report every district as Normal when nothing has been assessed." : "Daily brief as PDF (print dialog), with the map as shown"}">PDF</button>
          <button type="button" data-db-act="brief" data-fmt="word"${noPick} title="${noPick ? "Pick at least one hazard first." : "Daily brief as a Word document, with the map as shown"}">Word</button>
          <button type="button" data-db-act="brief" data-fmt="csv"${noPick} title="${noPick ? "Pick at least one hazard first." : "Every district and hazard in the current view, as a spreadsheet (CSV)"}">CSV</button></span>` : ""}
        <button type="button" data-db-act="refresh" title="Refresh now">↻</button>
        <button type="button" data-db-act="reset" title="Reset size and position" aria-label="Reset size and position">⤢</button>
        <button type="button" data-db-act="close" aria-label="Close" title="Close">×</button>
      </div></div>`;
  }

  #controls() {
    const doc = this.#doc, ui = this.#ui;
    const provs = [...new Set(doc.districts.map((d) => d.province))].sort();
    const seg = (name, items, cur) => `<div class="db-seg" role="group">${items.map(([v, l]) => `<button type="button" data-db-set="${name}" data-v="${v}" class="${String(cur) === String(v) ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`;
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
    const days = [["win", "Worst in window"], ["risk", "Risk (MHVRA)"], ...Array.from({ length: ui.win + 1 }, (_, k) => [String(k), k === 0 ? "Today" : k === 1 ? "Tomorrow" : this.#dayLabel(k)])];
    const nFilter = ui.hazards.size;
    return `<div class="db-ctl-row">${seg("win", WINDOWS, ui.win)}${seg("method", [["worst", "Worst level first"], ["priority", "Priority"]], ui.method)}
        <select data-db-ui="province" aria-label="Province"><option value="">All provinces</option>${provs.map((p) => `<option ${ui.province === p ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>
        <input type="search" data-db-ui="q" placeholder="Find district…" value="${esc(ui.q)}" aria-label="Find district">
        <button type="button" class="db-f ${ui.chips ? "on" : ""}" data-db-act="chips"
          title="${nFilter ? "Choose which hazards drive the ranking and the map" : "No hazard selected: pick one or more to rank districts and colour the map"}"
          aria-expanded="${ui.chips}">Hazards ${nFilter ? `<span class="cnt">${nFilter}</span>` : `<em>none</em>`}</button>
        <label class="db-switch" title="Colour the districts on the map by their level"><input type="checkbox" data-db-ui="map" ${ui.mapOn ? "checked" : ""}> On map</label>
        <select data-db-ui="mapday" aria-label="Map shows" title="What the map colours show" ${ui.mapOn ? "" : "disabled"}>${days.map(([v, l]) => `<option value="${v}" ${ui.mapDay === v ? "selected" : ""}>Map: ${esc(l)}</option>`).join("")}</select></div>
      <div class="db-ctl-row db-hzrow${ui.chips ? " open" : ""}">${chips}
        <span class="db-hzacts">${nWaiting ? `<span class="db-hzwait" title="These turn on by themselves once their sources are in">${nWaiting} still preparing</span>` : ""}${nFilter ? `<button type="button" class="db-clr" data-db-act="clearhz">clear</button>` : ""}<button type="button" class="db-clr" data-db-act="allhz">select all forecast hazards</button></span></div>`;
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
      ["week", "7 days", 0, "Level per district for each of the next seven days"],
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
    return `<div class="db-split">
      <div class="db-list">${list || `<p class="db-note">No district matches.</p>`}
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
    const days = [0, 1, 2, 3, 4, 5, 6];
    const label = (k) => this.#dayLabel(k);
    const body = top.map((r) => `<tr data-db-row="${esc(r.d.name)}"><td class="db-name"><b>${esc(r.d.name)}</b><small>${esc(r.d.province)}</small></td>${days.map((k) => {
      const es = r.d.hazards.filter((e) => this.#hzOn(e.h) && (e.day ?? 0) === k);
      const lv = Math.max(0, ...es.map((e) => e.lvl));
      const tip = es.filter((e) => e.lvl === lv).map((e) => `${doc.hazards[e.h]}: ${e.v}`).join("; ");
      return `<td class="db-cell" style="background:${lv ? doc.colors[lv] : "transparent"};color:${lv ? textOn(doc.colors[lv]) : "inherit"}" title="${esc(tip || "Normal")}">${lv || ""}</td>`;
    }).join("")}</tr>`).join("");
    return `<p class="db-note">Worst level each day across the hazards selected (forecast hazards change by day; Watch levels and PMD warnings count for today). Hover a cell to see which hazard.</p>
      <div class="db-tablewrap"><table class="db-table db-week"><thead><tr><th>District</th>${days.map((k) => `<th>${esc(label(k))}</th>`).join("")}</tr></thead><tbody>${body || `<tr><td colspan="8" class="db-empty">Nothing above Normal.</td></tr>`}</tbody></table></div>`;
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
      </div>
      <div class="db-ol">${sections}</div>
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

  #inbox() {
    const doc = this.#doc;
    const items = (doc.inbox || []).map((x) => `<li><span class="db-lvl sm" style="background:${doc.colors[x.lvl || 0]};color:${textOn(doc.colors[x.lvl || 0])}">${esc(doc.ladder[x.lvl || 0])}</span>
        <div><b>${esc(x.title)}</b><small>${esc(x.src)}${x.where ? ` · ${esc(x.where)}` : ""}${x.t ? ` · ${esc(ago(x.t))}` : ""}</small></div>
        ${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">Open</a>` : ""}</li>`).join("");
    return `<p class="db-note">One feed for PMD warnings, Flood and Food Watch changes, and World Natural Disasters events in and around Pakistan (earthquakes, cyclones, floods, fires and more, from USGS, GDACS, NASA, WMO and others). Global feeds raise attention here only; they never set a district's level.</p>
      <ul class="db-inbox">${items || `<li class="db-empty">Nothing new.</li>`}</ul>`;
  }

  // Every dataset and every calculation, with the published work behind it. Served as data from
  // board_method.py so the page, the documentation and the assistant all quote one source.
  #literature() {
    const cat = this.#doc.method || [];
    if (!cat.length) return `<p class="db-note">The method catalogue is not in this board document.</p>`;
    const cites = cat.reduce((s, g) => s + g.rows.reduce((t, r) => t + (r.cites || []).length, 0), 0);
    const rows = cat.reduce((s, g) => s + g.rows.length, 0);
    const body = cat.map((g) => `
      <section class="db-lit-group">
        <h4>${esc(g.group)}</h4>
        ${g.note ? `<p class="db-note">${esc(g.note)}</p>` : ""}
        ${g.rows.map((r) => `<article class="db-lit">
          <h5>${esc(r.what)}</h5>
          <dl>
            <dt>Data</dt><dd>${esc(r.data)}</dd>
            <dt>Updated</dt><dd>${esc(r.refresh)}</dd>
            <dt>How the number is worked out</dt><dd>${esc(r.formula)}</dd>
            <dt class="db-lit-lim">What it cannot tell you</dt><dd class="db-lit-lim">${esc(r.limits)}</dd>
          </dl>
          <ul class="db-cites">${(r.cites || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>
        </article>`).join("")}
      </section>`).join("");
    return `<p class="db-note"><b>${rows} datasets and calculations, ${cites} references.</b> Every row says what is
      measured, from which dataset, by what rule, where that rule was published, and what it cannot tell you.
      Rules marked “NCOP rule” were set here and are not drawn from a published standard; the 0–4 ladder itself
      is an NCOP proposal that NDMA has not approved.</p>${body}`;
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
    const STATE = { measured: ["Measured", "ok"], published: ["Published only", "check"], "not-checked": ["Not checked", "unavailable"] };
    const n = a.lanes.reduce((m, l) => ({ ...m, [l.status]: (m[l.status] || 0) + 1 }), {});

    const tests = a.tests.map((t) => `
      <h5>${esc(t.name)}</h5>
      <p class="db-note">${esc(t.sample)}. Event scored: ${esc(t.event)}.</p>
      <table class="db-table db-src"><thead><tr>
        <th title="Days ahead">Lead</th>
        <th title="Pearson correlation between forecast and reanalysis">r</th>
        <th title="Mean forecast minus mean reanalysis: positive means the forecast runs high">Bias (${esc(t.unit)})</th>
        <th title="Mean absolute error">MAE (${esc(t.unit)})</th>
        <th title="Forecast and reanalysis landed in the same NCOP band">Same band</th>
        <th title="How often the event actually happened. Every rate to its right is meaningless without this.">Base rate</th>
        <th title="Probability of detection: share of real events the forecast caught">POD</th>
        <th title="False-alarm ratio: share of alerts that did not verify">FAR</th>
        <th title="Peirce skill score: 0 is no better than chance, 1 is perfect">PSS</th>
      </tr></thead><tbody>${t.skill.map((k) => `<tr>
        <td>${k.lead} ${k.lead === 1 ? "day" : "days"}</td><td>${k.r.toFixed(2)}</td>
        <td>${k.bias > 0 ? "+" : ""}${k.bias.toFixed(2)}</td><td>${k.mae.toFixed(2)}</td>
        <td>${pct(k.exact)}</td><td>${pct(k.base)}</td>
        <td>${pct(k.pod)}</td><td>${pct(k.far)}</td><td>${k.pss.toFixed(2)}</td></tr>`).join("")}</tbody></table>
      <p class="db-note"><b>What this says.</b> ${esc(t.verdict)}</p>
      <p class="db-note db-warn"><b>The worst number here.</b> ${esc(t.worst)}</p>`).join("");

    const lanes = a.lanes.map((l) => {
      const [word, cls] = STATE[l.status] || [l.status, "check"];
      return `<tr><td>${esc(doc.hazards[l.h] || l.h)}</td>
        <td><span class="db-state st-${cls}">${esc(word)}</span></td>
        <td>${esc(l.on)}</td><td>${esc(l.says)}</td><td>${esc(l.gap)}</td></tr>`;
    }).join("");

    return `<h4>How accurate is this board?</h4>
      <p class="db-note">${esc(a.headline)}</p>
      <div class="db-ladder"><span class="db-state st-ok">${n.measured || 0} measured</span>
        <span class="db-state st-check">${n.published || 0} published only</span>
        <span class="db-state st-unavailable">${n["not-checked"] || 0} never checked</span></div>

      <h4>Measured skill</h4>
      <p class="db-note">${esc(a.how)} Last run ${esc(a.measured_on)}.</p>
      ${tests}

      <h4>Every lane, and what is known about it</h4>
      <table class="db-table db-src"><thead><tr><th>Hazard</th><th>Checked?</th><th>Built on</th>
        <th>What the check says</th><th>The gap</th></tr></thead><tbody>${lanes}</tbody></table>

      ${this.#modelAgreement()}

      <h4>How to read all of this</h4>
      <p class="db-note"><b>Truth is a reanalysis, not a rain gauge.</b> ${esc(a.truth_note)}</p>
      <p class="db-note"><b>Scored on the grid, not per district.</b> ${esc(a.grid_note)}</p>
      <ul class="db-notes">${a.cites.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`;
  }

  /** How often the second model picks the same band as ECMWF - measured, and conditioned.
   *
   *  The second column of this table is the one that matters. Unconditional agreement between
   *  two models over a dry Pakistan is as misleading as an unconditional hit rate: it was
   *  97.8% for gusts, against 9.4% once at least one of the two models actually raised a gale.
   */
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
    return `<h4>Does a second model agree? (measured ${esc(m.measured_on)})</h4>
      <p class="db-note">${esc(m.how)}</p>
      <div class="db-tablewrap"><table class="db-table db-src"><thead><tr>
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
      <p class="db-note db-warn">${esc(m.note)}</p>
      ${m.gaps?.length ? `<h5>Where there is still only one model</h5>
        <ul class="db-notes">${m.gaps.map((g) => `<li>${esc(g)}</li>`).join("")}</ul>` : ""}
      <ul class="db-notes">${(m.cites || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`;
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
      <div class="db-tablewrap"><table class="db-table db-src"><thead><tr>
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
    const bars = vals.map((v, i) => {
      if (v == null) return "";
      const x = padL + i * bw + bw * 0.18, w = bw * 0.64;
      const yv = y(v), top = Math.min(yv, zero), h = Math.max(0.8, Math.abs(zero - yv));
      const col = colors[lvl(i)] || "#9ca3af";
      const lab = `${this.#shortDay(days[i], i)}: ${v} ${meta.unit}${(meta.labels || [])[lvl(i)] ? ` - ${(meta.labels || [])[lvl(i)]}` : ""}`;
      return `<rect x="${x.toFixed(2)}" y="${top.toFixed(2)}" width="${w.toFixed(2)}" height="${h.toFixed(2)}" fill="${col}" rx="0.6"><title>${esc(lab)}</title></rect>`;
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
      if (v == null) return;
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
      ${meta.what ? `<div class="db-chartnote">${esc(meta.what)}, in ${esc(meta.unit)}${meta.stat === "max" ? " (the district's most exposed cell)" : " (district average)"}. Bar colour is the level for that day, which is the worst band covering at least a tenth of the district - so a coloured bar can sit under a mild average. Dashed horizontal lines are the thresholds themselves.${others.length ? ` The dotted curve${others.length > 1 ? "s are" : " is"} ${esc(others.map((o) => o.m).join(", "))}, read on the same bands by the same rule: where the models part company the forecast is less settled than one line would suggest.${others.some((o) => o.v.filter((v) => v != null).length < vals.length) ? " A curve that stops short is a model that does not reach that far." : ""}` : ""}</div>` : ""}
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
      if (st === "failed") return `<p class="db-note db-warn">The other forecast centres could not be reached for ${esc(d.name)}.</p>`;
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
    return `<table class="db-table db-week2"><thead><tr><th>Hazard</th>${head}</tr></thead><tbody>${rows}</tbody></table>`;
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

  #method() {
    const doc = this.#doc;
    const src = doc.sources.map((s) => `<tr><td>${esc(s.label)}</td><td><span class="db-state st-${esc(s.state)}">${esc({ ok: "Up to date", stale: "Stale", preparing: "Being prepared", unavailable: "Unavailable", check: "Check" }[s.state] || s.state)}</span></td><td>${esc(s.as_of ? ago(s.as_of) : "")}</td><td>${esc(s.detail || "")}</td></tr>`).join("");
    const map = Object.entries(doc.mappings).map(([k, v]) => `<tr><td>${esc(doc.hazards[k])}</td><td>${esc(v)}</td></tr>`).join("");
    return `<h4>Sources</h4><table class="db-table db-src"><thead><tr><th>Source</th><th>State</th><th>Updated</th><th>Detail</th></tr></thead><tbody>${src}</tbody></table>
      <h4>One ladder for every hazard</h4>
      <div class="db-ladder">${doc.ladder.map((l, k) => `<span style="background:${doc.colors[k]};color:${textOn(doc.colors[k])}">${k} ${esc(l)}</span>`).join("")}</div>
      <table class="db-table db-src"><thead><tr><th>Hazard</th><th>How its own scale becomes 0–4</th></tr></thead><tbody>${map}</tbody></table>
      <h4>Ranking</h4>
      <p class="db-note"><b>Worst level first</b> (default): the district's highest level across the hazards selected; ties broken by the number of hazards at Warning or worse, people in the affected area, the soonest time, then confidence. A single Severe hazard is never ranked below a district whose worst is Warning.</p>
      <p class="db-note"><b>Priority index</b> (0–100): each hazard adds s = (level/4)² × confidence × lead decay (1.0 today, 0.85 in 2–3 days, 0.6 later); they combine like independent chances, 1 − Π(1 − s), and are scaled by exposure 0.6 + 0.4 × log10(people) / log10(people of the largest district) and by the district's vulnerability and lack of coping capacity from its risk profile (0.7 for the most resilient to 1.0 for the least). Useful to spot where several medium hazards stack up in the places least able to cope.</p>
      <p class="db-note"><b>Risk profile (MHVRA)</b>: a static district index on the INFORM method. Hazard &amp; exposure (river floods: people in the 1-in-100-year floodplain; earthquakes: GEM 475-year shaking; landslides: people on ground over 25°; drought: months in severe drought since 1991, weighted to rural people; heat: days of 40 °C+ a year), vulnerability (relative wealth, children under 5 and people over 65, rural share) and lack of coping capacity (travel time to a city, health facilities, schools and roads per person or area). Risk = geometric mean of the three; classes are fifths of Pakistan's districts. It compares districts; it is not a loss estimate. Rebuilt monthly (manage.py build_mhvra).</p>
      <p class="db-note">A district's level for an area hazard counts only when it covers at least ${Math.round(doc.area_share * 100)}% of the district. Confidence: official and observed sources high; forecasts medium falling to low with lead time; stale sources lowered.</p>
      <ul class="db-notes">${doc.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>`;
  }

  // ---------------------------------------------------------------- events
  #onClick(e) {
    const t = e.target.closest?.("[data-db-act],[data-db-set],[data-db-hz],[data-db-tab],[data-db-row],[data-db-teh]");
    if (!t) return;
    if (t.dataset.dbAct === "close") return this.close();
    if (t.dataset.dbAct === "refresh") { this.#watchProgress(true); return this.#load(); }
    if (t.dataset.dbAct === "zoom") return this.#zoom(t.dataset.name);
    if (t.dataset.dbAct === "dpick") { this.#ui.dsel = t.dataset.name; this.#ui.tab = "district"; return this.#draw(); }
    if (t.dataset.dbAct === "brief") return this.#brief(t.dataset.fmt, t);
    if (t.dataset.dbSet) {
      this.#ui[t.dataset.dbSet] = t.dataset.dbSet === "win" ? Number(t.dataset.v) : t.dataset.v;
      if (!["win", "risk"].includes(this.#ui.mapDay) && Number(this.#ui.mapDay) > this.#ui.win) this.#ui.mapDay = "win";
      return this.#draw();
    }
    if (t.dataset.dbHz) {
      if (t.disabled) return;
      const h = t.dataset.dbHz;
      this.#ui.hazards.has(h) ? this.#ui.hazards.delete(h) : this.#ui.hazards.add(h);
      return this.#draw();
    }
    if (t.dataset.dbAct === "mgplay") { this.#mgPlay = !this.#mgPlay; return this.#draw(); }
    if (t.dataset.dbAct === "chips") { this.#ui.chips = !this.#ui.chips; return this.#draw(); }
    if (t.dataset.dbAct === "sus") {
      const k = t.dataset.k;
      this.#susOn[k] = !this.#susOn[k];
      this.#susPick = null;
      return this.#draw();            // the block fetches the district-day if it needs to
    }
    if (t.dataset.dbAct === "ol-copy") {
      const txt = this.#outlookText();
      const done = (ok) => { t.textContent = ok ? "Copied" : "Copy failed"; setTimeout(() => { t.textContent = "Copy the week"; }, 1600); };
      if (navigator.clipboard?.writeText) navigator.clipboard.writeText(txt).then(() => done(true), () => done(false));
      else done(false);
      return;
    }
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
    if (t.dataset.dbAct === "clearhz") { this.#ui.hazards.clear(); return this.#draw(); }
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
    if (k === "map") { this.#ui.mapOn = e.target.checked; this.#draw(); if (!this.#ui.mapOn) this.#removeMapLayer(); }
    if (k === "mapday") { this.#ui.mapDay = e.target.value; this.#susPick = null; this.#syncMap(); this.#draw(); }
  }

  async #brief(fmt, btn) {
    if (!this.#doc) return;
    const ui = this.#ui;
    const ctx = { doc: this.#doc, rows: this.#rows, ui,
      windowLabel: WINDOWS.find(([v]) => v === ui.win)?.[1] || "",
      methodLabel: ui.method === "priority" ? "Priority index" : "Worst level first",
      mapLabel: ui.mapDay === "win" ? undefined : ui.mapDay === "risk" ? "district risk class, MHVRA" : ui.mapDay === "0" ? "today" : ui.mapDay === "1" ? "tomorrow" : this.#dayLabel(Number(ui.mapDay)) };
    btn.disabled = true;
    try { await exportBrief(ctx, fmt, ui.mapOn ? this.#map : null); }
    catch (e) { console.warn("[decision-board] brief", e); alert(`The brief could not be made: ${e.message}`); }
    finally { btn.disabled = false; }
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
    const day = ui.mapDay === "win" ? null : Number(ui.mapDay);
    for (const d of this.#doc.districts) {
      let lv = 0;
      for (const e of d.hazards) {
        const k = e.day ?? 0;
        if (this.#hzOn(e.h) && (day == null ? k <= ui.win : k === day) && e.lvl > lv) lv = e.lvl;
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
  }

  #legend(levels) {
    let el = document.getElementById(LEGEND_ID);
    if (!levels) { el?.remove(); return; }
    if (!el) {
      el = document.createElement("div");
      el.id = LEGEND_ID;
      el.className = "db-maplegend";
      document.getElementById("map")?.appendChild(el);
    }
    const doc = this.#doc, ui = this.#ui;
    const n = [0, 0, 0, 0, 0, 0];
    levels.forEach((v) => { n[v] += 1; });
    if (ui.mapDay === "risk") {
      el.innerHTML = `<b>District risk (MHVRA)</b><small>INFORM method · static · districts</small>${[5, 4, 3, 2, 1].map((k) =>
        `<div><i style="background:${RISK_COLORS[k - 1]}"></i>${esc(RISK_CLASSES[k - 1])}<span>${n[k]}</span></div>`).join("")}`;
      return;
    }
    const what = ui.mapDay === "win" ? `worst, ${(WINDOWS.find(([v]) => v === ui.win)?.[1] || "").toLowerCase()}`
      : ui.mapDay === "0" ? "today" : ui.mapDay === "1" ? "tomorrow" : this.#dayLabel(Number(ui.mapDay));
    el.innerHTML = `<b>Decision Board</b><small>${esc(what)} · districts</small>${[4, 3, 2, 1, 0].map((k) =>
      `<div><i style="background:${k ? doc.colors[k] : "transparent"}"></i>${esc(doc.ladder[k])}<span>${n[k]}</span></div>`).join("")}`;
  }

  // ------------------------------------------------------- road susceptibility
  // WHAT THIS IS, AND WHAT IT IS NOT
  // Which stretches of the national road network a district's forecast snow lands on,
  // and which of them sit under snow-slide release ground carrying a critical new-snow
  // load. Every class here is computed by the Snowfall district report's own road model
  // (the same one the report PDF prints) and only sliced to one district by the server -
  // the browser invents no threshold and no colour of its own.
  //
  // It is a screening assessment, never an observation: NCOP has no live road-closure
  // feed, so "likely closed" is what a forecast snow amount implies for a road, and a
  // road crossing a susceptible stretch is not a closed road.
  //
  // THREE THINGS KEPT APART, because they are not the same question:
  //   static    the ground (snow-slide release terrain) - dashed, does not move with the weather
  //   dynamic   this forecast day on that ground - the road class and the advisory
  //   exposure  what is spatially on the result - kilometres, places, and (labelled as a
  //             different method) the report's area counts of people and facilities
  //
  // Both toggles start OFF and nothing is fetched or drawn until one is turned on.

  /** Which susceptibility toggles this hazard selection makes sense for. */
  #susKinds() { return Object.keys(SUS_HAZARDS).filter((h) => this.#hzOn(h)); }

  /** The forecast day the road layers are drawn for.
   *  The map's own day picker where it names one; "worst in window" and the static risk
   *  map name no single day, and a susceptibility class belongs to one day, so those fall
   *  back to today and the block says so. */
  #susDay() {
    const v = this.#ui.mapDay;
    return (v === "win" || v === "risk") ? 0 : Math.max(0, Number(v) || 0);
  }

  #susKey(name, day) { return `${name}|${day}`; }

  #susDoc() {
    const name = this.#ui.sel;
    return name ? this.#sus.get(this.#susKey(name, this.#susDay())) : null;
  }

  /** One district-day, fetched the first time a toggle asks for it and then kept. */
  async #loadSus(name, day) {
    const k = this.#susKey(name, day);
    if (!name || this.#sus.has(k) || this.#susState.get(k) === "loading") return;
    this.#susState.set(k, "loading");
    try {
      const r = await fetch(`${API}susceptibility/?district=${encodeURIComponent(name)}&day=${day}`,
                            { credentials: "same-origin" });
      if (r.status === 202) { this.#susState.set(k, "preparing"); }
      else if (!r.ok) throw new Error(`HTTP ${r.status}`);
      else { this.#sus.set(k, await r.json()); this.#susState.delete(k); }
    } catch (e) {
      console.warn("[decision-board] susceptibility", name, day, e);
      this.#susState.set(k, "failed");
    }
    if (this.#isOpen()) this.#draw();
  }

  /** The susceptibility block inside the district card.
   *  Appears only when the operator has picked Snow or Snow slides, and draws nothing
   *  until they turn a layer on. */
  #susBlock(d) {
    const kinds = this.#susKinds();
    if (!kinds.length || !d) return "";
    const day = this.#susDay(), k = this.#susKey(d.name, day);
    const st = this.#susState.get(k), doc = this.#sus.get(k);
    const on = this.#susOn;
    const dayTxt = whenTxt(day);
    const note = (this.#ui.mapDay === "win" || this.#ui.mapDay === "risk")
      ? ` <small>A blockage class belongs to one day, so this is <b>today</b>; pick a day on the map to move it.</small>` : "";
    const btn = (kind, label, hint) => `<button type="button" class="db-f ${on[kind] ? "on" : ""}"
        data-db-act="sus" data-k="${kind}" aria-pressed="${on[kind]}" title="${esc(hint)}">${esc(label)}</button>`;
    const head = `<div class="db-sushead"><b>Roads — what the snow lands on</b>
        <small>screening, ${esc(dayTxt)} · GCOP national network, every 500 m</small></div>
      <div class="db-susacts">
        ${this.#hzOn("snow") ? btn("road", "Snow on roads", "Draw the national network for this district, coloured by what this day's snow implies for it") : ""}
        ${this.#hzOn("avalanche") ? btn("av", "Snow-slide screening", "Draw the snow-slide release ground along the road (dashed) and where three days of new snow reach a critical load") : ""}
      </div>${note ? `<p class="db-note">${note}</p>` : ""}`;
    if (!on.road && !on.av) return `<div class="db-sus">${head}
      <p class="db-note">Turn a layer on to draw it. Nothing is fetched or drawn until you do.</p></div>`;
    if (!doc && !st) this.#loadSus(d.name, day);   // first ask for this district-day
    if (st === "loading" || (!doc && !st)) return `<div class="db-sus">${head}<p class="db-note">Loading…</p></div>`;
    if (st === "preparing") return `<div class="db-sus">${head}<p class="db-note">The snowfall forecast is still being built. This fills in by itself.</p></div>`;
    if (st === "failed" || !doc) return `<div class="db-sus">${head}<p class="db-note">Road susceptibility is not available right now.</p></div>`;
    const sv = doc.stats;
    if (!sv || !doc.roads.features.length) return `<div class="db-sus">${head}
      <p class="db-note">No national highway or motorway runs through ${esc(d.name)}, so none can be rated. Local and district roads are not in the national table — this district can still be cut off.</p></div>`;
    const cls = (doc.classes || []).filter((c) => c.k > 0 && (sv.by_class.find((b) => b.k === c.k)?.km || 0) > 0)
      .map((c) => { const km = sv.by_class.find((b) => b.k === c.k)?.km || 0;
        return `<div><i style="background:${c.color}"></i>${esc(c.label)}<span>${esc(num(km))} km</span></div>`; }).join("");
    const kinds2 = [["km_motorway", "motorway"], ["km_highway", "national highway"]]
      .filter(([f]) => (sv[f] || 0) > 0).map(([f, l]) => `<b>${esc(num(sv[f]))} km</b> ${l}`).join(" · ");
    const av = on.av ? `<div class="db-susav"><b>Snow-slide screening</b>
        <div class="db-susrow"><span>Road under release ground (the ground itself, any weather)</span><b>${esc(num(sv.km_av_ground))} km</b></div>
        <div class="db-susrow"><span>Three-day new snow at a critical load (${esc(doc.advisory?.[2]?.label || "Warning")})</span><b>${esc(num(sv.km_av_warning))} km</b></div>
        <div class="db-susrow"><span>…at a load critical only in poor conditions (${esc(doc.advisory?.[1]?.label || "Watch")})</span><b>${esc(num(sv.km_av_watch))} km</b></div></div>` : "";
    const ar = sv.area || {};
    const areaBits = [["people", "people"], ["settlements", "settlements"], ["schools", "schools"], ["health", "health centres"], ["airports", "airports"]]
      .filter(([f]) => ar[f] != null).map(([f, l]) => `<b>${f === "people" ? people(ar[f]) : num(ar[f])}</b> ${l}`).join(" · ");
    const pick = this.#susPick ? `<div class="db-suspick"><b>${esc(this.#susPick.code || "")} ${esc(this.#susPick.name || "")}</b>
        ${esc(num(this.#susPick.km))} km · ${esc(this.#susPick.lvl)}${this.#susPick.av > 0 ? ` · snow-slide ${esc(this.#susPick.avl)}` : ""}
        · highest point ${esc(num(this.#susPick.elev))} m · hillside ${esc(num(this.#susPick.slope))}°
        ${this.#susPick.avc > 0 ? ` · ${esc(this.#susPick.avcl)}` : ""}</div>` : "";
    return `<div class="db-sus">${head}
      <div class="db-susrow"><span>Network in this district</span><b>${esc(num(sv.km_network))} km</b></div>
      <div class="db-susrow"><span>Potentially susceptible ${esc(dayTxt)}</span><b>${esc(num(sv.km_affected))} km</b>${sv.segments ? ` <small>on ${sv.segments} road${sv.segments > 1 ? "s" : ""}</small>` : ""}</div>
      ${kinds2 ? `<div class="db-susrow"><span>Of which</span><b>${kinds2}</b></div>` : ""}
      ${sv.km_high > 0 ? `<div class="db-susrow"><span>Above 2,000 m, slow or worse</span><b>${esc(num(sv.km_high))} km</b></div>` : ""}
      ${cls ? `<div class="db-suslegend">${cls}</div>` : ""}
      ${av}
      ${(doc.places || []).length ? `<p class="db-note"><b>Nearest places along those stretches:</b> ${doc.places.map(esc).join(", ")}</p>` : ""}
      ${areaBits ? `<p class="db-note"><b>In the forecast snow area of this district</b> (a different measurement — the whole district area, not the road): ${areaBits}.</p>` : ""}
      ${pick}
      <details class="db-susm"><summary>How this is worked out</summary>
        ${["static", "dynamic", "exposure", "network"].map((f) => doc.method?.[f] ? `<p><b>${f === "static" ? "The ground (static)" : f === "dynamic" ? "This day (dynamic)" : f === "exposure" ? "Exposure" : "The network"}:</b> ${esc(doc.method[f])}</p>` : "").join("")}
        <p><b>Limits:</b> ${esc(doc.limits || "")}</p>
        <ul class="db-suscite">${(doc.sources || []).map((c) => `<li>${esc(c)}</li>`).join("")}</ul></details>
      ${doc.run ? `<p class="db-note">ECMWF IFS run ${esc(doc.run)}${doc.date ? ` · forecast for ${esc(doc.date)}` : ""}</p>` : ""}</div>`;
  }

  /** The road layers on the board's OWN map instance: one source, three layers on it. */
  #syncSus() {
    const map = this.#map, on = this.#susOn;
    if (!map) return;
    const doc = (on.road || on.av) ? this.#susDoc() : null;
    if (!doc) { this.#removeSus(); return; }
    if (!map.isStyleLoaded?.()) { map.once("idle", () => this.#syncSus()); return; }
    const data = doc.roads;
    if (!map.getSource(SUS_SRC)) {
      map.addSource(SUS_SRC, { type: "geojson", data });
    } else {
      map.getSource(SUS_SRC).setData(data);
    }
    const cls = doc.classes || [];
    const advc = (doc.advisory || []).map((a) => a.color);
    const ground = doc.ground || [];
    if (!map.getLayer(SUS_GROUND_ID)) {
      // Static first, so it sits under everything: the ground a slide could come from.
      map.addLayer({ id: SUS_GROUND_ID, type: "line", source: SUS_SRC,
        filter: [">=", ["coalesce", ["get", "avc"], 0], 2],
        layout: { "line-cap": "round" },
        paint: { "line-width": 7, "line-opacity": 0.55, "line-dasharray": [1, 1.4],
                 "line-color": ["match", ["get", "avc"], 3, ground[3]?.color || "#d7301f", ground[2]?.color || "#f2c12e", "#f2c12e"] } });
      map.addLayer({ id: SUS_ROAD_ID, type: "line", source: SUS_SRC,
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-width": ["interpolate", ["linear"], ["zoom"], 6, 1.6, 10, 3.4, 13, 5],
                 "line-color": ["match", ["get", "lv"],
                                ...cls.flatMap((c) => [c.k, c.color]), cls[0]?.color || "#64748b"] } });
      map.addLayer({ id: SUS_AV_ID, type: "line", source: SUS_SRC,
        filter: [">=", ["coalesce", ["get", "av"], 0], 1],
        layout: { "line-cap": "round" },
        paint: { "line-width": 3, "line-offset": 4, "line-dasharray": [0.6, 0.8],
                 "line-color": ["match", ["get", "av"], 2, advc[2] || "#d7301f", advc[1] || "#f2c12e", "#64748b"] } });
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
    map.setLayoutProperty(SUS_ROAD_ID, "visibility", on.road ? "visible" : "none");
    map.setLayoutProperty(SUS_AV_ID, "visibility", on.av ? "visible" : "none");
    map.setLayoutProperty(SUS_GROUND_ID, "visibility", on.av ? "visible" : "none");
    this.#susLegend(doc);
  }

  #susLegend(doc) {
    let el = document.getElementById(SUS_LEGEND_ID);
    if (!doc) { el?.remove(); return; }
    if (!el) {
      el = document.createElement("div");
      el.id = SUS_LEGEND_ID;
      el.className = "db-maplegend db-suslegmap";
      document.getElementById("map")?.appendChild(el);
    }
    const sv = doc.stats || {};
    const road = this.#susOn.road ? (doc.classes || []).map((c) => {
      const km = (sv.by_class || []).find((b) => b.k === c.k)?.km;
      return `<div><i style="background:${c.color}"></i>${esc(c.label)}<span>${km == null ? "" : `${num(km)} km`}</span></div>`;
    }).join("") : "";
    const av = this.#susOn.av ? `<div><i style="background:${(doc.advisory || [])[2]?.color || "#d7301f"}"></i>Snow-slide load reached<span>${esc(num(sv.km_av_warning))} km</span></div>
      <div><i style="background:${(doc.advisory || [])[1]?.color || "#f2c12e"}"></i>…in poor conditions<span>${esc(num(sv.km_av_watch))} km</span></div>
      <div><i style="background:${(doc.ground || [])[2]?.color || "#f2c12e"};opacity:.55"></i>Release ground (dashed)<span>${esc(num(sv.km_av_ground))} km</span></div>` : "";
    el.innerHTML = `<b>Roads — ${esc(doc.district || "")}</b><small>screening · ${esc(whenTxt(doc.day))} · not observed closures</small>${road}${av}`;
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
      for (const id of [SUS_AV_ID, SUS_ROAD_ID, SUS_GROUND_ID]) if (map.getLayer(id)) map.removeLayer(id);
      if (map.getSource(SUS_SRC)) map.removeSource(SUS_SRC);
    } catch { /* style already gone */ }
  }

  #removeMapLayer() {
    const map = this.#map;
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
