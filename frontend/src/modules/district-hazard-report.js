// district-hazard-report.js
// District view of the ECMWF IFS forecast layers and the Hawanama PM2.5
// layers for the Weather Report panel, with what each frame puts at risk:
// people and NCOP's own infrastructure (highways, motorways, schools,
// health facilities, settlements, airports, railway stations, seaports).
//
// Everything is computed server-side (district_reports.py): the source grid
// sampled over each district polygon, levels by fixed published bands, and
// exposure from population / infrastructure counted where the level is met.
// The browser does one small request per layer and run, then pure DOM —
// no map sampling. Styles reuse the GEFS report's (wrp-gefs-*) so both read
// as one panel; re-renders are keyed on (layer, run, frame, filters).

import { ECMWF_REPORT_KEYS, exportEcmwfReport } from "./ecmwf-report-export.js";
import { PLAIN, valueText, levelName, roadLevelName } from "./ecmwf-plain.js";

// Plain level names for ECMWF layers (ecmwf-plain.js), the server's names otherwise.
const LV = (doc, k) => (ECMWF_REPORT_KEYS.has(doc.key) ? levelName(doc.key, k, doc.spec) : doc.spec.labels?.[k] || "");

const API = `${window.location.origin}/api/district-reports/`;
const MAX_WAIT_MS = 180000;
const CACHE_MS = 10 * 60 * 1000;

const ECMWF_KEYS = ["heat_index_fc", "ecmwf_temperature_850hPa", "ecmwf_total_precip", "ecmwf_snowfall",
  "ecmwf_cyclone", "ecmwf_precip_type", "ecmwf_cloud_cover"];
const HAWANAMA_KEYS = ["hawanama_pm25_estimate", "hawanama_pm25_estimate_stations", "hawanama_pm25_forecast", "hawanama_pm25_nowcast"];
const KEYS = new Set([...ECMWF_KEYS, ...HAWANAMA_KEYS]);

const ASSET_ORDER = [
  ["highways_km", "National highways", "km"], ["motorways_km", "Motorways", "km"], ["schools", "Schools", ""],
  ["health", "Health facilities", ""], ["settlements", "Settlements", ""], ["airports", "Airports", ""],
  ["rail_stations", "Railway stations", ""], ["seaports", "Seaports", ""],
];

const _data = {};   // key -> { doc, at, promise, error, errorAt }
const _ui = { province: "", sort: "level", q: "", affected: false };
let _lastKey = "";

export function isDistrictReportLayer(layerKey) {
  return KEYS.has(layerKey || "");
}

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const fmt = (v, d = 1) => (v == null || !Number.isFinite(v) ? "–" : v.toFixed(d));
function people(n) {
  if (!n) return "0";
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)} M`;
  if (n >= 1e3) return `${Math.round(n / 1e3)} k`;
  return String(Math.round(n));
}
const count = (n, unit) => (unit === "km" ? `${Math.round(n || 0).toLocaleString("en-GB")} km` : Math.round(n || 0).toLocaleString("en-GB"));

async function fetchDoc(key) {
  const started = Date.now();
  for (;;) {
    const r = await fetch(`${API}${key}/`, { credentials: "same-origin" });
    if (r.status === 200) return r.json();
    if (r.status !== 202 || Date.now() - started > MAX_WAIT_MS) {
      let detail = "";
      try { detail = (await r.json()).detail || ""; } catch { /* non-JSON */ }
      throw new Error(detail || `HTTP ${r.status}`);
    }
    await wait(Math.min(Number(r.headers.get("Retry-After")) || 10, 15) * 1000);
  }
}

function getDoc(key, onReady) {
  const e = (_data[key] ||= {});
  const fresh = e.doc && Date.now() - e.at < CACHE_MS;
  if (!fresh && !e.promise && !(e.error && Date.now() - e.errorAt < 60000)) {
    e.promise = fetchDoc(key)
      .then((doc) => { e.doc = doc; e.at = Date.now(); e.error = null; })
      .catch((err) => { e.error = err; e.errorAt = Date.now(); console.warn("[district-report]", key, err); })
      .finally(() => { e.promise = null; onReady?.(); });
  }
  return e.doc || null;
}

/** The report document for a layer (cached one if fresh, else fetched). Used by the exports. */
export async function loadDistrictReportDoc(key) {
  const e = _data[key];
  if (e?.doc && Date.now() - e.at < CACHE_MS) return e.doc;
  const doc = await fetchDoc(key);
  _data[key] = { ...(e || {}), doc, at: Date.now(), error: null };
  return doc;
}

// ------------------------------------------------------- slider <-> frames
function entryKey(entry, layerKey) {
  if (!entry) return null;
  if (entry.hawanamaDate) return entry.hawanamaDate;
  const id = entry.layers?.[0]?.id || "";
  if (layerKey.startsWith("hawanama_")) return id.split("_").pop();
  const pre = `ews_${layerKey}_`;
  return id.startsWith(pre) ? id.slice(pre.length) : null;
}

function frameIndex(doc, state) {
  const k = entryKey(state?.currentEntry, doc.key);
  const i = k == null ? -1 : doc.frames.findIndex((f) => f.key === k);
  if (i >= 0) return i;
  return Math.min(doc.frames.length - 1, Math.max(0, state?.currentIndex || 0));
}

function jumpToFrame(doc, i) {
  const state = window.getCurrentTemporalState?.();
  const defs = state?.layersDef || [];
  let idx = defs.findIndex((e) => entryKey(e, doc.key) === doc.frames[i]?.key);
  if (idx < 0) idx = i;
  const slider = document.getElementById("slider1");
  if (!slider || idx < 0 || idx > Number(slider.max)) return;
  slider.value = String(idx);
  slider.dispatchEvent(new Event("input", { bubbles: true }));
}

function frameLabel(f, long = false) {
  if (!f) return "";
  const lead = f.lead_h != null ? `+${f.lead_h} h · ` : "";
  if (f.time) {
    const d = new Date(f.time);
    if (!Number.isNaN(d.getTime())) {
      return lead + (long
        ? d.toLocaleString("en-GB", { weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", timeZone: "Asia/Karachi", hour12: false }) + " PKT"
        : d.toLocaleString("en-GB", { day: "2-digit", month: "short", hour: "2-digit", timeZone: "Asia/Karachi", hour12: false }));
    }
  }
  const d = new Date(`${f.date}T00:00:00Z`);
  return Number.isNaN(d.getTime()) ? String(f.date || "") : d.toLocaleDateString("en-GB", { ...(long ? { weekday: "short" } : {}), day: "2-digit", month: "short", timeZone: "UTC" });
}

// ---------------------------------------------------------------- helpers
function chip(color) {
  if (!color) return { bg: "transparent", fg: "inherit" };
  const n = parseInt(color.slice(1), 16);
  const lum = (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255;
  return { bg: color, fg: lum > 0.6 ? "#111" : "#fff" };
}

const valueOf = (rec, spec, i) => (spec.value === "max" ? rec.max[i] : rec.mean[i]);

function dominant(shares, names) {
  const e = Object.entries(shares || {}).sort((a, b) => b[1] - a[1])[0];
  return e ? { name: names[Number(e[0]) - 1], pct: e[1] } : null;
}

function buildRows(doc, fi) {
  const spec = doc.spec, rec = doc.records[fi];
  return doc.districts.map((d, i) => {
    const series = doc.records.map((r) => valueOf(r, spec, i));
    const levels = doc.records.map((r) => (r.level ? r.level[i] : null));
    const exp = rec.exposed ? Object.fromEntries(Object.entries(rec.exposed).map(([k, m]) => [k, m[i] || 0])) : null;
    return {
      i, name: d.name, province: d.province || "", bbox: d.bbox, assets: d.assets,
      v: valueOf(rec, spec, i), mean: rec.mean[i], max: rec.max[i], level: rec.level ? rec.level[i] : null,
      area: rec.area_pct ? rec.area_pct[i] : null, shares: rec.shares ? rec.shares[i] : null,
      stations: rec.stations ? rec.stations[i] : null, exp, series, levels,
      peak: Math.max(-1, ...levels.filter((x) => x != null)),
    };
  });
}

// Sparkline across frames: bars coloured by level (or a line for 850 hPa temperature).
function sparkline(r, fi, spec, range) {
  const W = 140, H = 26, n = r.series.length, bw = W / Math.max(n, 1);
  let marks = "";
  if (spec.bounds) {
    const top = Math.max(range.max, 1e-6), bottom = Math.min(0, range.min);
    r.series.forEach((v, i) => {
      if (v == null) return;
      const h = Math.max(1, ((v - bottom) / (top - bottom)) * (H - 2));
      const col = spec.colors?.[r.levels[i] ?? 0] || "currentColor";
      marks += `<rect x="${(i * bw + 0.3).toFixed(2)}" y="${(H - h).toFixed(2)}" width="${Math.max(0.6, bw - 0.6).toFixed(2)}" height="${h.toFixed(2)}" fill="${col}"/>`;
    });
  } else {
    const fin = r.series.filter((v) => v != null);
    if (fin.length) {
      const lo = range.min, hi = Math.max(range.max, lo + 1);
      const pts = r.series.map((v, i) => (v == null ? null : `${(i * bw + bw / 2).toFixed(1)},${(H - 2 - ((v - lo) / (hi - lo)) * (H - 4)).toFixed(1)}`)).filter(Boolean);
      marks = `<polyline points="${pts.join(" ")}" fill="none" stroke="currentColor" stroke-width="1.4"/>`;
    }
  }
  const cur = `<rect class="wrp-gefs-spark__cur" x="${(fi * bw).toFixed(2)}" y="0" width="${bw.toFixed(2)}" height="${H}"/>`;
  return `<svg class="wrp-gefs-spark" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" data-dr-frames="${n}" aria-label="Trend over all frames; click to move the slider">${cur}${marks}</svg>`;
}

// ------------------------------------------------------------- summaries
function card(label, value, sub) {
  return `<div class="wrp-card wrp-gefs-card"><span class="wrp-gefs-card__label">${esc(label)}</span><span class="wrp-gefs-card__value">${value}</span>${sub ? `<span class="wrp-gefs-card__sub">${sub}</span>` : ""}</div>`;
}

function summary(doc, rows, fi) {
  const spec = doc.spec, rec = doc.records[fi], when = frameLabel(doc.frames[fi]);
  const valid = rows.filter((r) => r.v != null);
  if (!valid.length) return "";
  const by = (k, dir) => valid.reduce((a, b) => (dir * ((b[k] ?? -1e9) - (a[k] ?? -1e9)) > 0 ? b : a));
  const u = spec.unit ? ` <small>${esc(spec.unit)}</small>` : "";
  if (!spec.bounds) {
    const hot = by("v", 1), cold = by("v", -1), hi = by("max", 1);
    const lo = valid.reduce((a, b) => ((b.mean ?? 1e9) < (a.mean ?? 1e9) ? b : a));
    return card(`Warmest district (${when})`, `${fmt(hot.v)}${u}`, esc(hot.name)) +
      card(`Coldest district (${when})`, `${fmt(cold.v)}${u}`, esc(cold.name)) +
      card("Highest grid point", `${fmt(hi.max)}${u}`, esc(hi.name)) +
      card("Districts below 0 °C (mean)", `${valid.filter((r) => r.v < 0).length} <small>of ${valid.length}</small>`, lo ? `coldest ${esc(lo.name)}` : "");
  }
  const L = spec.labels.length, from = spec.exposure_from;
  const nAt = (k) => valid.filter((r) => (r.level ?? 0) >= k).length;
  const worst = by("v", 1);
  const top = Math.max(...valid.map((r) => r.level ?? 0));
  let html = "";
  if (doc.points_only) {
    const withSt = rows.filter((r) => r.stations);
    html += card(`Districts with stations`, `${withSt.length} <small>of ${rows.length}</small>`, "") +
      card(`Worst district (${when})`, `${fmt(worst.v)}${u}`, esc(worst.name)) +
      card(`At "${LV(doc, 3)}" or worse`, `${withSt.filter((r) => r.level >= 3).length} <small>districts</small>`, "") +
      card("Highest level", esc(LV(doc, top) || "–"), `${nAt(top)} district${nAt(top) === 1 ? "" : "s"}`);
    return html;
  }
  if (from != null) {
    const pop = (rec.national?.population || []).slice(from).reduce((s, x) => s + x, 0);
    const total = (rec.national?.population || []).reduce((s, x) => s + x, 0);
    const everyone = doc.districts.reduce((s, d) => s + (d.assets?.population || 0), 0);
    const partial = everyone && total < 0.98 * everyone;      // the source grid does not cover every district
    html += card(`Districts at "${LV(doc, from)}" or worse`, `${nAt(from)} <small>of ${valid.length}${valid.length < rows.length ? " with data" : ""}</small>`, `${esc(when)} · level covering ≥ 10% of the district`) +
      card(`People in "${LV(doc, from)}"+ areas`, rec.national ? `${people(pop)}` : "…",
        rec.national && total ? `${((100 * pop) / total).toFixed(1)}% of ${partial ? `the ${people(total)} people where there is data` : "the population"}` : "exposure being prepared");
  } else {
    const deep = valid.filter((r) => (r.shares?.["7"] || 0) >= 25).length;
    const cloudy = valid.filter((r) => Object.values(r.shares || {}).reduce((s, x) => s + x, 0) >= 50).length;
    html += card(`Districts mostly cloudy (${when})`, `${cloudy} <small>of ${valid.length}</small>`, "half or more of the area") +
      card("Districts with deep rain cloud", `${deep} <small>of ${valid.length}</small>`, "a quarter or more of the area");
  }
  if (spec.categories && spec.bounds && from != null) {
    const snow = valid.filter((r) => (r.level ?? 0) >= from).sort((a, b) => (b.area ?? 0) - (a.area ?? 0))[0];
    html += card("Highest level", esc(LV(doc, top) || "–"), `${nAt(top)} district${nAt(top) === 1 ? "" : "s"}`) +
      card("Most affected district", snow ? esc(snow.name) : "None", snow ? `${snow.area}% of its area` : "");
  } else if (!spec.categories) {
    html += card(`Highest district value (${spec.value === "max" ? "peak" : "mean"})`, `${fmt(worst.v)}${u}`, esc(worst.name)) +
      card("Highest level", esc(LV(doc, top) || "–"), `${nAt(top)} district${nAt(top) === 1 ? "" : "s"}`);
  }
  return html;
}

// People by level (national stacked bar) + infrastructure inside "exposure_from"+ areas.
function exposureBlock(doc, fi) {
  const spec = doc.spec, rec = doc.records[fi], from = spec.exposure_from;
  if (from == null || doc.points_only) return "";
  if (!rec.national) {
    return `<div class="wrp-dr-exp"><p class="wrp-gefs-method">Exposure (people and infrastructure) is being prepared once on the server; it appears on the next refresh.</p></div>`;
  }
  const pop = rec.national.population || [];
  const total = pop.reduce((s, x) => s + x, 0) || 1;
  const bar = pop.map((x, k) => (x > 0 ? `<i style="width:${((100 * x) / total).toFixed(3)}%;background:${spec.colors[k]}" title="${esc(LV(doc, k))}: ${people(x)} people (${((100 * x) / total).toFixed(1)}%)"></i>` : "")).join("");
  const legend = spec.labels.map((l, k) => (pop[k] > 0 ? `<span><i style="background:${spec.colors[k]}"></i>${esc(l)} ${people(pop[k])}</span>` : "")).join("");
  const tiles = ASSET_ORDER.map(([k, label, unit]) => {
    const arr = rec.national[k] || [];
    const hit = arr.slice(from).reduce((s, x) => s + x, 0);
    const all = arr.reduce((s, x) => s + x, 0);
    return `<div class="wrp-dr-asset${hit > 0 ? " is-hit" : ""}" title="${esc(label)} inside &quot;${esc(LV(doc, from))}&quot; or worse areas, of ${count(all, unit)} in NCOP's layer">
      <span>${esc(label)}</span><b>${count(hit, unit)}</b><small>${all ? `${((100 * hit) / all).toFixed(hit && hit / all < 0.01 ? 2 : 0)}%` : ""}</small></div>`;
  }).join("");
  return `<div class="wrp-dr-exp">
    <div class="wrp-dr-exp__head">People by level <small>(${people(total)} in the district layer)</small></div>
    <div class="wrp-dr-bar" role="img" aria-label="Share of people at each level">${bar}</div>
    <div class="wrp-dr-legend">${legend}</div>
    <div class="wrp-dr-exp__head">Infrastructure inside "${esc(LV(doc, from))}" or worse</div>
    <div class="wrp-dr-assets">${tiles}</div>
  </div>`;
}

// Roads (snow, rain, precipitation type): national km by impact level + the worst roads.
function roadBlock(doc, fi) {
  const rs = doc.road_spec, ri = doc.records[fi]?.road_impact;
  if (!rs || !ri || !doc.road_list) return "";
  const n = ri.national;
  const RL = (k) => roadLevelName(doc.key, k, rs);
  const bar = n.km.map((v, k) => (k && v >= 0.5 ? `<span><i style="background:${rs.colors[k]}"></i>${esc(RL(k))}: ${Math.round(v)} km</span>` : "")).join("");
  const rows = Object.entries(ri.roads).map(([i, r]) => ({ rd: doc.road_list[Number(i)], r, sev: r.km.reduce((s2, v, k) => s2 + v * k * k, 0) + 50 * ((r.km_ls_warning || 0) + (r.km_av_warning || 0)) + 10 * ((r.km_ls_watch || 0) + (r.km_av_watch || 0)) }))
    .filter((x) => x.sev > 0).sort((a, b) => b.sev - a.sev).slice(0, 6);
  const adv = [n.km_ls_warning && `landslides: high chance on ${Math.round(n.km_ls_warning)} km`, n.km_ls_watch && `landslides: possible on ${Math.round(n.km_ls_watch)} km`,
    n.km_av_warning && `snow slides: high chance on ${Math.round(n.km_av_warning)} km`, n.km_av_watch && `snow slides: possible on ${Math.round(n.km_av_watch)} km`].filter(Boolean);
  const list = rows.map(({ rd, r }) => {
    const top = r.km.reduce((a, v, k) => (v >= 0.5 && k > a ? k : a), 0);
    const st = r.stretches?.[0];
    const where = st ? (st.from && st.to && st.from !== st.to ? ` between ${esc(st.from)} and ${esc(st.to)}` : st.from ? ` near ${esc(st.from)}` : "") : "";
    const extra = [r.km_ls_warning && "landslide chance high", r.km_ls_watch && "landslides possible", r.km_av_warning && "snow-slide chance high", r.km_av_watch && "snow slides possible"].filter(Boolean).join(", ");
    return `<li title="${esc(rd.name)}${r.where?.length ? ` — districts: ${esc(r.where.join(", "))}` : ""}"><b>${esc(rd.code)}</b> <span class="wrp-dr-level" style="--lvl:${rs.colors[top]}"><i></i>${esc(RL(top))}</span>
      ${Math.round(r.km.slice(1).reduce((s2, v) => s2 + v, 0))} km${st ? ` <small>· longest ${Math.round(st.km)} km${where}${st.elev_max ? `, up to ${st.elev_max.toLocaleString("en-GB")} m high` : ""}</small>` : ""}${extra ? ` <small>· ${esc(extra)}</small>` : ""}</li>`;
  }).join("");
  return `<div class="wrp-dr-exp">
    <div class="wrp-dr-exp__head">National roads <small>· ${doc.road_list.length} roads checked every ${Math.round(rs.step_km * 1000)} m</small></div>
    <div class="wrp-dr-legend">${bar || "<span>No national road affected</span>"}</div>
    ${adv.length ? `<div class="wrp-dr-legend"><span><b>${esc(adv.join(" · "))}</b></span></div>` : ""}
    ${list ? `<ul class="wrp-dr-roads">${list}</ul>` : ""}
  </div>`;
}

// "What this means": plain words for the frame on the slider + the first pieces of advice.
function plainBlock(doc, fi) {
  const P = PLAIN[doc.key];
  if (!P) return "";
  const spec = doc.spec, rec = doc.records[fi], from = spec.exposure_from;
  const lines = [];
  if (spec.bounds && rec.level) {
    const top = Math.max(0, ...rec.level);
    const nTop = rec.level.filter((x) => x === top).length;
    if (top === 0) lines.push(`No district gets more than "${esc(LV(doc, 0).toLowerCase())}" at this time.`);
    else lines.push(`The worst is <b>${esc(LV(doc, top).toLowerCase())}</b> in ${nTop} district${nTop === 1 ? "" : "s"}.`);
    if (from != null && rec.national?.population) {
      const pop = rec.national.population.slice(from).reduce((a, b) => a + b, 0);
      if (pop >= 1) lines.push(`About <b>${people(pop)} people</b> live where it is "${esc(LV(doc, from).toLowerCase())}" or worse.`);
    }
  } else if (!spec.bounds) {
    const v = rec.mean.filter((x) => x != null);
    lines.push(`Average over all districts: <b>${esc(valueText(doc.key, v.reduce((a, b) => a + b, 0) / v.length, spec))}</b>.`);
  }
  const ri = rec.road_impact;
  if (ri && doc.road_spec) {
    const fromR = 3;                                   // "likely closed" (snow), "floods and landslides likely" (rain), "snow on the road" (type)
    const bad = ri.national.km.slice(fromR).reduce((a, b) => a + b, 0);
    lines.push(bad >= 0.5 ? `<b>${Math.round(bad).toLocaleString("en-GB")} km</b> of national roads are "${esc(roadLevelName(doc.key, fromR, doc.road_spec).toLowerCase())}" or worse.` : "No national road is expected to close.");
  }
  const groups = Object.entries(P.advice || {});
  const tips = groups.length ? groups[0][1].slice(0, 2) : [];
  return `<div class="wrp-dr-exp wrp-dr-plain">
    <div class="wrp-dr-exp__head">What this means</div>
    <p class="wrp-dr-plain__what">${esc(P.what)}</p>
    ${lines.length ? `<p>${lines.join(" ")}</p>` : ""}
    ${tips.length ? `<ul class="wrp-dr-roads">${tips.map((t) => `<li>${esc(t)}</li>`).join("")}</ul><p class="wrp-dr-plain__more">More advice, road by road details and maps: <b>Word</b> or <b>PDF</b> above.</p>` : ""}
  </div>`;
}

// ---------------------------------------------------------------- table
function renderTable(root, doc, fi) {
  const spec = doc.spec;
  const all = buildRows(doc, fi);
  const q = _ui.q.trim().toLowerCase();
  const from = spec.exposure_from ?? 1;
  let rows = all.filter((r) => (!_ui.province || r.province === _ui.province) && (!q || r.name.toLowerCase().includes(q)));
  if (doc.points_only) rows = rows.filter((r) => r.stations);
  if (_ui.affected && spec.bounds) rows = rows.filter((r) => (r.level ?? 0) >= from);
  const s = _ui.sort;
  const cmp = {
    level: (a, b) => (b.level ?? -1) - (a.level ?? -1) || (b.area ?? 0) - (a.area ?? 0) || (b.v ?? -1e9) - (a.v ?? -1e9),
    value: (a, b) => (b.v ?? -1e9) - (a.v ?? -1e9),
    people: (a, b) => (b.exp?.population || 0) - (a.exp?.population || 0) || (b.level ?? -1) - (a.level ?? -1),
    peak: (a, b) => b.peak - a.peak || Math.max(...b.series.map((x) => x ?? -1e9)) - Math.max(...a.series.map((x) => x ?? -1e9)),
    name: (a, b) => a.name.localeCompare(b.name),
  }[s] || ((a, b) => (b.v ?? -1e9) - (a.v ?? -1e9));
  rows.sort((a, b) => cmp(a, b) || a.name.localeCompare(b.name));

  const flat = all.flatMap((r) => r.series).filter((v) => v != null);
  const range = { min: flat.length ? Math.min(...flat) : 0, max: flat.length ? Math.max(...flat) : 1 };
  const filtered = all.filter((r) => !_ui.province || r.province === _ui.province);
  root.querySelector(".wrp-gefs-summary").innerHTML = summary(doc, filtered, fi);
  root.querySelector(".wrp-dr-expwrap").innerHTML = plainBlock(doc, fi) + exposureBlock(doc, fi) + roadBlock(doc, fi);
  const f = doc.frames[fi];
  root.querySelector(".wrp-gefs-daynote").innerHTML =
    `<b>${esc(frameLabel(f, true))}</b> · frame ${fi + 1} of ${doc.frames.length} · ${esc(spec.what || "")}${doc.points_only ? " · station values, not a map average" : ""}`;

  const hasExp = spec.exposure_from != null && !doc.points_only;
  const body = rows.map((r) => {
    const lvl = r.level ?? 0;
    const c = chip(spec.bounds ? spec.colors[lvl] : null);
    let val;
    if (spec.categories) {
      const dm = dominant(r.shares, spec.categories);
      val = dm ? `${esc(dm.name)} <small>${dm.pct}%</small>` : "none";
    } else val = r.v == null ? "–" : ECMWF_REPORT_KEYS.has(doc.key) ? esc(valueText(doc.key, r.v, spec)) : fmt(r.v);
    const detail = spec.categories
      ? Object.entries(r.shares || {}).map(([k, p]) => `${spec.categories[Number(k) - 1]} ${p}%`).join(", ") || "nothing falling"
      : `mean ${fmt(r.mean)} · highest grid point ${fmt(r.max)} ${spec.unit || ""}${r.stations ? ` · ${r.stations} station${r.stations === 1 ? "" : "s"}` : ""}`;
    const levelCell = spec.bounds
      ? `<span class="wrp-dr-level" style="--lvl:${spec.colors[lvl]}" title="${esc(LV(doc, lvl))}${r.area != null ? ` — ${r.area}% of the district is at &quot;${esc(LV(doc, spec.exposure_from))}&quot; or worse` : ""}"><i></i>${esc(LV(doc, lvl))}${r.area ? ` <small>${r.area}%</small>` : ""}</span>`
      : `<span class="wrp-dr-range">${fmt(r.mean)}…${fmt(r.max)}</span>`;
    let expCell = "";
    if (hasExp) {
      const e = r.exp || {};
      const tip = [`People: ${people(e.population || 0)}${r.assets?.population ? ` of ${people(r.assets.population)}` : ""}`,
        ...ASSET_ORDER.filter(([k]) => e[k]).map(([k, l, u]) => `${l}: ${count(e[k], u)}${r.assets?.[k] ? ` of ${count(r.assets[k], u)}` : ""}`)].join("\n");
      const infra = ASSET_ORDER.filter(([k]) => e[k] && k !== "settlements").length;
      expCell = `<td class="wrp-gefs-total" title="${esc(tip)}">${e.population ? people(e.population) : "–"}${infra ? `<small> +${infra} infra</small>` : ""}</td>`;
    } else if (doc.points_only) {
      expCell = `<td class="wrp-gefs-total">${r.stations || "–"}</td>`;
    } else {
      expCell = `<td class="wrp-gefs-total">${spec.bounds ? "" : `${fmt(Math.min(...r.series.filter((x) => x != null)), 0)}…${fmt(Math.max(...r.series.filter((x) => x != null)), 0)}<small> °C</small>`}</td>`;
    }
    const bb = Array.isArray(r.bbox) ? r.bbox.join(",") : "";
    return `<tr class="wrp-gefs-row" data-fly-bbox="${esc(bb)}" tabindex="0" title="${esc(r.name)} — click to zoom to the district">
      <td class="wrp-gefs-name"><span>${esc(r.name)}</span><small>${esc(r.province.replace(/_/g, " "))}</small></td>
      <td class="wrp-gefs-val"><span class="wrp-gefs-chip" style="background:${c.bg};color:${c.fg}" title="${esc(detail)}">${val}</span></td>
      <td class="wrp-gefs-conf">${levelCell}</td>
      <td class="wrp-gefs-trend">${sparkline(r, fi, spec, range)}</td>
      ${expCell}</tr>`;
  }).join("");
  const unit = spec.unit ? `<small> ${esc(spec.unit)}</small>` : "";
  const valHead = spec.categories ? "Main type" : spec.value === "max" ? `Peak${unit}` : `Mean${unit}`;
  const lvlHead = spec.bounds ? "Level" : "Mean…max";
  const lastHead = hasExp ? `<th title="People (and infrastructure) inside the district where the level is &quot;${esc(LV(doc, spec.exposure_from))}&quot; or worse">Exposed</th>`
    : doc.points_only ? "<th>Stations</th>" : spec.bounds ? "<th></th>" : "<th>Range</th>";
  root.querySelector(".wrp-gefs-table-wrap").innerHTML = rows.length
    ? `<table class="wrp-gefs-table"><thead><tr><th>District</th><th>${valHead}</th><th>${lvlHead}</th><th>${esc(frameLabel(doc.frames[0]))} → ${esc(frameLabel(doc.frames[doc.frames.length - 1]))}</th>${lastHead}</tr></thead><tbody>${body}</tbody></table>`
    : `<div class="wrp-empty"><p>No district matches the filter.</p></div>`;
  root.querySelector(".wrp-gefs-count").textContent = `${rows.length} of ${doc.points_only ? all.filter((r) => r.stations).length : all.length} districts`;
}

function shell(doc) {
  const provinces = [...new Set(doc.districts.map((x) => x.province).filter(Boolean))].sort();
  const spec = doc.spec;
  const opt = (v, l) => `<option value="${esc(v)}"${_ui.sort === v ? " selected" : ""}>${esc(l)}</option>`;
  const hasExp = spec.exposure_from != null && !doc.points_only;
  return `<div class="wrp-gefs wrp-dr" data-dr-key="${esc(doc.key)}" data-dr-run="${esc(doc.run || doc.built_at)}">
    ${ECMWF_REPORT_KEYS.has(doc.key) ? `<div class="wrp-gefs-export" role="group" aria-label="Export the district forecast report">
      <span class="wrp-gefs-export__label"><b>District forecast report</b> · ${esc(doc.label)} · ${esc(doc.frames.length)} ${doc.frames[0]?.time ? "time steps" : "days"} · maps for every day${hasExp ? " · exposure" : ""}</span>
      <button type="button" data-dr-export="word" title="Word document: key messages, day-by-day table, a map for every day, exposure, province tables, method">Word</button>
      <button type="button" data-dr-export="pdf" title="Printable report with maps (save as PDF from the print dialog)">PDF</button>
      <button type="button" data-dr-export="csv" title="Every district x every frame: value, level, types, exposed people and infrastructure (spreadsheet)">CSV</button>
    </div>` : `<div class="wrp-gefs-export" role="group" aria-label="District report">
      <span class="wrp-gefs-export__label"><b>${esc(doc.label)} by district</b> · ${esc(doc.frames.length)} frames${hasExp ? " · people and infrastructure exposed" : ""}</span>
      <button type="button" data-dr-export="csv" title="Every district x every frame: value, level, exposed people (spreadsheet)">CSV</button>
    </div>`}
    <div class="wrp-gefs-summary"></div>
    <div class="wrp-dr-expwrap"></div>
    <div class="wrp-gefs-daynote"></div>
    <div class="wrp-gefs-controls">
      <select data-dr-ui="province" aria-label="Province"><option value="">All provinces</option>${provinces.map((p) => `<option value="${esc(p)}"${_ui.province === p ? " selected" : ""}>${esc(p.replace(/_/g, " "))}</option>`).join("")}</select>
      <select data-dr-ui="sort" aria-label="Sort">${spec.bounds ? opt("level", "Highest level first") : ""}${opt("value", spec.categories ? "Most severe first" : "Highest value first")}${hasExp ? opt("people", "Most people exposed") : ""}${opt("peak", "Worst over all frames")}${opt("name", "A–Z")}</select>
      <input type="search" data-dr-ui="q" placeholder="Find district…" value="${esc(_ui.q)}" aria-label="Find district">
      ${spec.bounds && !doc.points_only ? `<label class="wrp-dr-check"><input type="checkbox" data-dr-ui="affected"${_ui.affected ? " checked" : ""}> only "${esc(LV(doc, spec.exposure_from ?? 1))}"+</label>` : ""}
      <span class="wrp-gefs-count"></span>
    </div>
    <div class="wrp-gefs-table-wrap"></div>
    <p class="wrp-gefs-method">${esc(doc.method || "")}.${spec.bounds ? ` District level = the highest level covering at least 10% of the district's area.` : ""}${hasExp ? ` Exposure: ${esc(doc.exposure?.classes?.population?.source || "")}; infrastructure from NCOP's own GeoServer layers, counted where the level is met.` : ""} Click a district to zoom to it; click its trend to move the slider.</p>
  </div>`;
}

function exportCsv(doc) {
  const spec = doc.spec;
  const head = ["district", "province", "frame", "valid", "mean", "max", ...(spec.bounds ? ["level", "level_name"] : []),
    ...(spec.exposure_from != null && !doc.points_only ? ["area_pct_at_or_above", "people_exposed", ...ASSET_ORDER.map(([k]) => `${k}_exposed`)] : []),
    ...(doc.points_only ? ["stations"] : [])];
  const lines = [head.join(",")];
  const q = (s) => `"${String(s ?? "").replace(/"/g, '""')}"`;
  doc.frames.forEach((f, fi) => {
    const rec = doc.records[fi];
    doc.districts.forEach((d, i) => {
      const row = [q(d.name), q(d.province), fi + 1, q(f.time || f.date), rec.mean[i] ?? "", rec.max[i] ?? ""];
      if (spec.bounds) row.push(rec.level?.[i] ?? "", q(LV(doc, rec.level?.[i] ?? 0)));
      if (spec.exposure_from != null && !doc.points_only) {
        row.push(rec.area_pct?.[i] ?? "", rec.exposed?.population?.[i] ?? 0, ...ASSET_ORDER.map(([k]) => rec.exposed?.[k]?.[i] ?? 0));
      }
      if (doc.points_only) row.push(rec.stations?.[i] ?? 0);
      lines.push(row.join(","));
    });
  });
  const blob = new Blob([`﻿${lines.join("\n")}`], { type: "text/csv;charset=utf-8" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = `${doc.key}_districts_${String(doc.run || doc.built_at || "").replace(/[^0-9]/g, "").slice(0, 10)}.csv`;
  document.body.appendChild(a);
  a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 1000);
}

function wire(root, rerender) {
  root.addEventListener("change", (e) => {
    const k = e.target?.dataset?.drUi;
    if (k === "province" || k === "sort") { _ui[k] = e.target.value; rerender(); }
    if (k === "affected") { _ui.affected = e.target.checked; rerender(); }
  });
  let t = null;
  root.addEventListener("input", (e) => {
    if (e.target?.dataset?.drUi !== "q") return;
    _ui.q = e.target.value;
    clearTimeout(t);
    t = setTimeout(rerender, 120);
  });
  root.addEventListener("click", (e) => {
    const btn = e.target.closest?.("[data-dr-export]");
    if (btn) {
      e.stopPropagation();
      const key = root.dataset.drKey;
      const doc = _data[key]?.doc;
      if (!ECMWF_REPORT_KEYS.has(key)) { if (doc) exportCsv(doc); return; }
      if (btn.disabled) return;
      const all = root.querySelectorAll("[data-dr-export]");
      const label = btn.textContent;
      all.forEach((b) => { b.disabled = true; });
      btn.textContent = "Preparing…";
      exportEcmwfReport(key, btn.dataset.drExport)
        .catch(async (err) => { console.warn("[district-report] export failed", err); btn.textContent = "Failed"; await wait(2500); })
        .finally(() => { btn.textContent = label; all.forEach((b) => { b.disabled = false; }); });
      return;
    }
    const svg = e.target.closest?.(".wrp-gefs-spark");
    if (!svg) return;
    e.stopPropagation();
    const doc = _data[root.dataset.drKey]?.doc;
    const box = svg.getBoundingClientRect();
    const n = Number(svg.dataset.drFrames) || 1;
    if (doc && box.width > 0) jumpToFrame(doc, Math.min(n - 1, Math.max(0, Math.floor(((e.clientX - box.left) / box.width) * n))));
  });
}

/**
 * Render the district report for an ECMWF / Hawanama layer into the panel body.
 * @param {object} o  { container, footerEl, subtitleEl, state, districtVisible, rerender }
 */
export function renderDistrictHazardReport(o) {
  const key = o.state?.layerKey;
  const onReady = () => { _lastKey = ""; o.rerender?.(); };
  const doc = getDoc(key, onReady);
  if (!doc) {
    const err = _data[key]?.error;
    _lastKey = "";
    if (o.subtitleEl) o.subtitleEl.textContent = "District report";
    o.container.innerHTML = err
      ? `<div class="wrp-empty"><h4>District values unavailable</h4><p>${esc(err.message || "The district service did not respond.")} It is retried automatically.</p></div>`
      : `<div class="wrp-loading" role="status" aria-live="polite"><div class="wrp-loader" aria-hidden="true"></div>
           <div class="wrp-loading-text">Preparing values and exposure for every district…</div></div>`;
    if (o.footerEl) { o.footerEl.innerHTML = ""; o.footerEl.classList.remove("is-visible"); }
    return;
  }
  const fi = frameIndex(doc, o.state);
  if (o.subtitleEl) o.subtitleEl.textContent = `${doc.label} by district · ${frameLabel(doc.frames[fi], true)}`;

  let root = o.container.querySelector(":scope > .wrp-dr");
  if (!root || root.dataset.drKey !== doc.key || root.dataset.drRun !== String(doc.run || doc.built_at)) {
    o.container.innerHTML = shell(doc);
    root = o.container.querySelector(":scope > .wrp-dr");
    wire(root, () => { _lastKey = ""; renderDistrictHazardReport({ ...o, state: window.getCurrentTemporalState?.() || o.state }); });
    _lastKey = "";
  }
  const rk = [doc.key, doc.run, doc.built_at, fi, _ui.province, _ui.sort, _ui.q, _ui.affected, o.districtVisible].join("|");
  if (rk === _lastKey) return;
  _lastKey = rk;

  const scroll = root.scrollTop;
  renderTable(root, doc, fi);
  root.scrollTop = scroll;
  if (!o.districtVisible) {
    root.querySelector(".wrp-gefs-daynote").insertAdjacentHTML("beforeend",
      `<div class="wrp-gefs-hint">Tip: turn on <b>District Boundary</b> to see the district outlines.</div>`);
  }
  if (o.footerEl) {
    o.footerEl.innerHTML = `${esc(doc.source || "")} · ${esc(doc.districts.length)} districts`;
    o.footerEl.classList.add("is-visible");
  }
}
