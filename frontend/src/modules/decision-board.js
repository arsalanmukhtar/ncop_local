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
const CONF_WORD = (c) => (c >= 0.85 ? "High" : c >= 0.7 ? "Medium" : "Low");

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
  return parts.length ? `<div class="db-infra"><span>In the affected area:</span> ${parts.join(" · ")}</div>` : "";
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
  #ui = { win: 2, method: "worst", hazards: null, province: "", q: "", tab: "situation", sel: null, mapOn: true, mapDay: "win" };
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
    el.addEventListener("change", (e) => this.#onChange(e));
    el.addEventListener("mouseover", (e) => {
      const tr = e.target.closest?.("tr[data-db-row]");
      if (this.#ui.mapOn && this.#map?.getLayer?.(FILL_ID)) this.#setHover(tr ? tr.dataset.dbRow : null);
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
      // Background lanes (slow, static sources such as food security) are off by default.
      if (!this.#ui.hazards) this.#ui.hazards = new Set(Object.keys(this.#doc.hazards).filter((k) => !this.#lane(k)));
      if (this.#isOpen()) this.#drawAll();
      // A board already on screen that is being rebuilt shows the task list in the header strip.
      this.#watchProgress(!!this.#doc.refreshing);
      // Some sources still being prepared (e.g. just after a server restart): look again in ~75 s, not 10 min.
      clearTimeout(this._soon);
      if (this.#doc.sources.some((s) => s.state === "preparing")) this._soon = setTimeout(() => this.#isOpen() && this.#load(true), 75000);
    } catch (e) {
      console.warn("[decision-board]", e);
      if (!this.#doc && this.#isOpen()) {
        this.#el.innerHTML = `${this.#header()}<div class="db-empty"><h4>The board could not be prepared</h4><p>${esc(e.message)}. It is retried automatically every 10 minutes while the board is open.</p></div>`;
      }
    } finally {
      this.#loading = false;
    }
  }

  #lane(h) { return (this.#doc?.lanes || {})[h]; }

  // ---------------------------------------------------------------- ranking
  #compute() {
    const doc = this.#doc, ui = this.#ui;
    const maxPop = Math.max(1, ...doc.districts.map((d) => d.population || 0));
    const q = ui.q.trim().toLowerCase();
    const rows = doc.districts.map((d) => {
      const hz = d.hazards.filter((e) => ui.hazards.has(e.h) && (e.day ?? 0) <= ui.win);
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
    this.#el.innerHTML = `${this.#header()}<div class="db-controls"></div><div class="db-body"></div>`;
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
    body.innerHTML = `${this.#summary(rows)}${this.#tabs()}<div class="db-tab">${
      tab === "situation" ? this.#situation(rows) : tab === "week" ? this.#week(rows) : tab === "inbox" ? this.#inbox()
        : tab === "lit" ? this.#literature() : this.#method()}</div>`;
    this.#syncMap();
  }

  #loadingHtml(msg = "Loading the Decision Board…") {
    return `${this.#header()}<div class="db-empty db-loading" role="status" aria-live="polite">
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
    return `<div class="db-head">
      <div class="db-title"><b>Decision Board</b><span>${doc ? `Built ${esc(ago(doc.generated_at))} · ${doc.districts.length} districts · ${doc.sources.length} sources${bad ? ` · <span class="db-warnchip" title="See Sources & method">${bad} need attention</span>` : ""}` : "Which districts need attention, for what, how many people, how soon"}</span></div>
      <div class="db-head-actions">
        <span class="db-refreshing" role="status" aria-live="polite"></span>
        ${doc ? `<span class="db-export" role="group" aria-label="Daily brief"><span>Brief</span>
          <button type="button" data-db-act="brief" data-fmt="pdf" title="Daily brief as PDF (print dialog), with the map as shown">PDF</button>
          <button type="button" data-db-act="brief" data-fmt="word" title="Daily brief as a Word document, with the map as shown">Word</button>
          <button type="button" data-db-act="brief" data-fmt="csv" title="Every district and hazard in the current view, as a spreadsheet (CSV)">CSV</button></span>` : ""}
        <button type="button" data-db-act="refresh" title="Refresh now">↻</button>
        <button type="button" data-db-act="close" aria-label="Close" title="Close">×</button>
      </div></div>`;
  }

  #controls() {
    const doc = this.#doc, ui = this.#ui;
    const provs = [...new Set(doc.districts.map((d) => d.province))].sort();
    const seg = (name, items, cur) => `<div class="db-seg" role="group">${items.map(([v, l]) => `<button type="button" data-db-set="${name}" data-v="${v}" class="${String(cur) === String(v) ? "on" : ""}">${esc(l)}</button>`).join("")}</div>`;
    const chips = Object.entries(doc.hazards).map(([k, l]) => `<button type="button" class="db-hz ${ui.hazards.has(k) ? "on" : ""}${this.#lane(k) ? " lane" : ""}" data-db-hz="${k}" title="${esc((this.#lane(k) ? "Background: slow-changing source, off by default; always listed in the district card. " : "") + (doc.mappings[k] || ""))}">${esc(l)}${this.#lane(k) ? " <small>background</small>" : ""}</button>`).join("");
    const days = [["win", "Worst in window"], ["risk", "Risk (MHVRA)"], ...Array.from({ length: ui.win + 1 }, (_, k) => [String(k), k === 0 ? "Today" : k === 1 ? "Tomorrow" : this.#dayLabel(k)])];
    return `<div class="db-ctl-row">${seg("win", WINDOWS, ui.win)}${seg("method", [["worst", "Worst level first"], ["priority", "Priority index"]], ui.method)}
        <select data-db-ui="province" aria-label="Province"><option value="">All provinces</option>${provs.map((p) => `<option ${ui.province === p ? "selected" : ""}>${esc(p)}</option>`).join("")}</select>
        <input type="search" data-db-ui="q" placeholder="Find district…" value="${esc(ui.q)}" aria-label="Find district">
        <label class="db-switch" title="Colour the districts on the map by their level"><input type="checkbox" data-db-ui="map" ${ui.mapOn ? "checked" : ""}> Show on map</label>
        <select data-db-ui="mapday" aria-label="Map shows" title="What the map colours show" ${ui.mapOn ? "" : "disabled"}>${days.map(([v, l]) => `<option value="${v}" ${ui.mapDay === v ? "selected" : ""}>Map: ${esc(l)}</option>`).join("")}</select></div>
      <div class="db-ctl-row db-hzrow"><span class="db-lab">Hazards</span>${chips}</div>`;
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
    return `<div class="db-tabs" role="tablist">${[["situation", "Situation"], ["week", "Next 7 days"], ["inbox", `Alert inbox${n ? ` (${n})` : ""}`], ["method", "Sources & method"], ["lit", "Data & literature"]]
      .map(([k, l]) => `<button type="button" role="tab" aria-selected="${t === k}" class="${t === k ? "on" : ""}" data-db-tab="${k}">${esc(l)}</button>`).join("")}</div>`;
  }

  #chip(e) {
    const doc = this.#doc, col = doc.colors[e.lvl];
    return `<span class="db-chip" style="background:${col};color:${textOn(col)}" title="${esc(`${doc.hazards[e.h]} — ${doc.ladder[e.lvl]} ${whenTxt(e.day)}: ${e.v} (${e.src})`)}">${esc(doc.hazards[e.h])} <b>${e.lvl}</b>${e.stale ? " ⏱" : ""}${e.beta ? " β" : ""}</span>`;
  }

  #situation(rows) {
    const doc = this.#doc;
    const shown = rows.slice(0, 80);
    const body = shown.map((r, k) => {
      const top = r.per[0];
      const prevTxt = r.d.prev == null ? "" : (() => { const now = this.#todayWorst(r.d); return now > r.d.prev ? `<span class="db-up">▲ ${doc.ladder[now]}</span>` : now < r.d.prev ? `<span class="db-down">▼ ${doc.ladder[now]}</span>` : "<span class=\"db-same\">=</span>"; })();
      return `<tr class="${this.#ui.sel === r.d.name ? "sel" : ""}" data-db-row="${esc(r.d.name)}" tabindex="0">
        <td class="db-n">${k + 1}</td>
        <td class="db-name"><b>${esc(r.d.name)}</b><small>${esc(r.d.province)}</small></td>
        <td><span class="db-lvl" style="background:${doc.colors[r.worst]};color:${textOn(doc.colors[r.worst])}">${esc(doc.ladder[r.worst])}</span>${this.#ui.method === "priority" ? `<small class="db-p">P ${r.P}</small>` : ""}</td>
        <td class="db-chips">${r.per.slice(0, 3).map((e) => this.#chip(e)).join("")}${r.per.length > 3 ? `<small>+${r.per.length - 3} more</small>` : ""}</td>
        <td class="db-drv">${top ? `${esc(doc.hazards[top.h])}<small>${esc(top.v)}</small>` : "—"}</td>
        <td class="db-num">${r.exposed ? `${people(r.exposed)}<small>in affected area</small>` : `${people(r.d.population)}<small>live in district</small>`}</td>
        <td>${r.lead == null ? "—" : esc(whenTxt(r.lead))}</td>
        <td>${top ? `<span class="db-conf c-${CONF_WORD(r.conf).toLowerCase()}">${CONF_WORD(r.conf)}</span>` : "—"}</td>
        <td>${prevTxt}</td></tr>`;
    }).join("");
    const card = this.#card(rows.find((r) => r.d.name === this.#ui.sel) || rows[0]);
    return `<div class="db-split"><div class="db-tablewrap"><table class="db-table"><thead><tr><th>#</th><th>District</th><th>Level</th><th>Hazards (0–4)</th><th>Top driver</th><th>People</th><th>When</th><th>Confidence</th><th>Since ${esc(this.#doc.prev_day || "yesterday")}</th></tr></thead>
      <tbody>${body || `<tr><td colspan="9" class="db-empty">No district matches.</td></tr>`}</tbody></table>
      ${rows.length > shown.length ? `<p class="db-note">Showing the top ${shown.length} of ${rows.length}; use the search or province filter for the rest.</p>` : ""}</div>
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
      ${rows || `<p class="db-note">Nothing above Normal in this window for the hazards selected.</p>`}${this.#background(r)}${this.#riskCard(d)}${why}`;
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
      const es = r.d.hazards.filter((e) => ui.hazards.has(e.h) && (e.day ?? 0) === k);
      const lv = Math.max(0, ...es.map((e) => e.lvl));
      const tip = es.filter((e) => e.lvl === lv).map((e) => `${doc.hazards[e.h]}: ${e.v}`).join("; ");
      return `<td class="db-cell" style="background:${lv ? doc.colors[lv] : "transparent"};color:${lv ? textOn(doc.colors[lv]) : "inherit"}" title="${esc(tip || "Normal")}">${lv || ""}</td>`;
    }).join("")}</tr>`).join("");
    return `<p class="db-note">Worst level each day across the hazards selected (forecast hazards change by day; Watch levels and PMD warnings count for today). Hover a cell to see which hazard.</p>
      <div class="db-tablewrap"><table class="db-table db-week"><thead><tr><th>District</th>${days.map((k) => `<th>${esc(label(k))}</th>`).join("")}</tr></thead><tbody>${body || `<tr><td colspan="8" class="db-empty">Nothing above Normal.</td></tr>`}</tbody></table></div>`;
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
    const t = e.target.closest?.("[data-db-act],[data-db-set],[data-db-hz],[data-db-tab],[data-db-row]");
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
    if (t.dataset.dbHz) { const h = t.dataset.dbHz; this.#ui.hazards.has(h) ? this.#ui.hazards.delete(h) : this.#ui.hazards.add(h); return this.#draw(); }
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
        if (ui.hazards.has(e.h) && (day == null ? k <= ui.win : k === day) && e.lvl > lv) lv = e.lvl;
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
    this.#el.querySelectorAll("tr.hl").forEach((tr) => tr.classList.remove("hl"));
    if (name) this.#el.querySelectorAll(`tr[data-db-row="${CSS.escape(name)}"]`).forEach((tr) => tr.classList.add("hl"));
  }

  #syncMap() {
    const map = this.#map;
    if (!map || !this.#ui.mapOn || !this.#isOpen() || !this.#doc) { this.#legend(null); return; }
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
