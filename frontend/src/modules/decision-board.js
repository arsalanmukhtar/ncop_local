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
  #ui = { win: 2, method: "worst", hazards: new Set(), chips: true, province: "", q: "", tab: "situation", sel: null, mapOn: true, mapDay: "win" };
  #rows = [];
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
          : tab === "accuracy" ? this.#accuracy() : this.#method()}</div>`;
    this.#syncMap();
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
      ${rows || `<p class="db-note">Nothing above Normal in this window for the hazards selected.</p>`}${this.#background(r)}${this.#tehsilBlock(d)}${this.#riskCard(d)}${why}`;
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

      <h4>How to read all of this</h4>
      <p class="db-note"><b>Truth is a reanalysis, not a rain gauge.</b> ${esc(a.truth_note)}</p>
      <p class="db-note"><b>Scored on the grid, not per district.</b> ${esc(a.grid_note)}</p>
      <ul class="db-notes">${a.cites.map((c) => `<li>${esc(c)}</li>`).join("")}</ul>`;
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
    if (t.dataset.dbAct === "chips") { this.#ui.chips = !this.#ui.chips; return this.#draw(); }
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
    if (k === "mapday") { this.#ui.mapDay = e.target.value; this.#syncMap(); }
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

  #removeMapLayer() {
    const map = this.#map;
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
