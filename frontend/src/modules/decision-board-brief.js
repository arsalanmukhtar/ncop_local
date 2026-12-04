// decision-board-brief.js
// Daily brief from the Decision Board: PDF (print), Word (.doc, MHTML with the map inside) and CSV.
// Built entirely in the browser from the board already loaded: no extra server call. The map picture
// is the map canvas as it is on screen (NCOP creates the map with preserveDrawingBuffer, so it can be read).
// Page style and file output are shared with the ECMWF district reports (ecmwf-report-export.js).

import { REPORT_CSS, download, printHtml, wordMhtml, withSize } from "./ecmwf-report-export.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TOP_N = 30;
const STATE_TXT = { ok: "Up to date", stale: "Stale", preparing: "Being prepared", unavailable: "Unavailable", check: "Check" };

function people(n) {
  if (n == null) return "–";
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)} million`;
  if (n >= 1e3) return `${Math.round(n / 1e3).toLocaleString("en-GB")} thousand`;
  return String(Math.round(n));
}
const whenTxt = (d) => (d == null ? "now" : d <= 0 ? "today" : d === 1 ? "tomorrow" : `in ${d} days`);
const confWord = (c) => (c >= 0.85 ? "High" : c >= 0.7 ? "Medium" : "Low");
function textOn(hex) {
  const n = parseInt(String(hex).slice(1), 16);
  return (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255 > 0.6 ? "#111" : "#fff";
}
const lvlChip = (doc, k) => `<span class="chip" style="background:${doc.colors[k]};color:${textOn(doc.colors[k])}">${esc(doc.ladder[k])}</span>`;

/** ctx: { doc, rows (ranked, filtered), ui, windowLabel, methodLabel, mapImg: {src,w,h} | null } */
export function buildBriefHtml(ctx) {
  const { doc, rows, ui } = ctx;
  const issued = new Date().toLocaleString("en-GB", { day: "numeric", month: "long", year: "numeric", hour: "numeric", minute: "2-digit", hour12: true });
  const count = [0, 0, 0, 0, 0];
  rows.forEach((r) => { count[r.worst] += 1; });
  const warnPeople = rows.reduce((s, r) => s + (r.exposedWarn || 0), 0);
  const hz = [...ui.hazards].map((k) => doc.hazards[k]).filter(Boolean);
  const filters = [ctx.windowLabel, `ranked by ${ctx.methodLabel.toLowerCase()}`, ui.province ? `${ui.province} only` : "all provinces",
    ui.q ? `districts matching “${ui.q}”` : ""].filter(Boolean).join(" · ");

  const hero = (k, v, s) => `<td class="hero"><div class="hero-k">${esc(k)}</div><div class="hero-v">${v}</div><div class="hero-s">${esc(s)}</div></td>`;
  const heros = `<table class="heros"><tr>
    ${hero("Districts at Severe", count[4], "the highest level on the ladder")}
    ${hero("Districts at Warning", count[3], "act now: prepare and warn people")}
    ${hero("Districts at Advisory", count[2], "be ready; watch for updates")}
    ${hero("People in affected areas", people(warnPeople), "in the parts of districts at Warning or worse (forecast hazards, largest per district)")}
  </tr></table>`;

  const top = rows.filter((r) => r.worst > 0).slice(0, TOP_N);
  const topRows = top.map((r, k) => {
    const d = r.per[0];
    return `<tr><td>${k + 1}</td><td class="l"><b>${esc(r.d.name)}</b><br><span class="note">${esc(r.d.province)}</span></td>
      <td>${lvlChip(doc, r.worst)}${ui.method === "priority" ? `<br><span class="note">P ${r.P} / 100</span>` : ""}</td>
      <td class="l">${r.per.map((e) => `${esc(doc.hazards[e.h])} <b>${e.lvl}</b>${e.beta ? " (beta)" : ""}`).join(", ")}</td>
      <td class="l">${d ? `${esc(doc.hazards[d.h])}: ${esc(d.v)}<br><span class="note">${esc(d.src)}</span>` : "–"}</td>
      <td>${r.exposed ? `${people(r.exposed)}<br><span class="note">in affected area</span>` : `${people(r.d.population)}<br><span class="note">live in district</span>`}</td>
      <td>${esc(whenTxt(r.lead))}</td><td>${confWord(r.conf)}</td></tr>`;
  }).join("");

  const provs = new Map();
  rows.forEach((r) => {
    const p = provs.get(r.d.province) || { n: [0, 0, 0, 0, 0], people: 0 };
    p.n[r.worst] += 1; p.people += r.exposedWarn || 0;
    provs.set(r.d.province, p);
  });
  const provRows = [...provs.entries()].sort((a, b) => b[1].n[4] - a[1].n[4] || b[1].n[3] - a[1].n[3] || b[1].n[2] - a[1].n[2] || a[0].localeCompare(b[0]))
    .map(([name, p]) => `<tr><td class="l"><b>${esc(name)}</b></td>${[4, 3, 2, 1, 0].map((k) => `<td>${p.n[k] || ""}</td>`).join("")}<td>${p.people ? people(p.people) : "–"}</td></tr>`).join("");

  const src = doc.sources.map((s) => `<tr><td class="l">${esc(s.label)}</td><td>${esc(STATE_TXT[s.state] || s.state)}</td><td class="l">${esc(s.detail || "")}</td></tr>`).join("");
  const inbox = (doc.inbox || []).slice(0, 15).map((x) => `<li>${lvlChip(doc, x.lvl || 0)} ${esc(x.title)} <span class="note">— ${esc(x.src)}${x.where ? ` · ${esc(x.where)}` : ""}</span></li>`).join("");
  const map = ctx.mapImg
    ? `<div class="mapblock first"><img src="${ctx.mapImg.src}" ${ctx.mapImg.w ? `width="${Math.min(900, ctx.mapImg.w)}"` : ""} alt="Map of district levels"><p class="cap">Districts coloured by their level (${esc(ctx.mapLabel || ctx.windowLabel)}), as shown on the NCOP map when this brief was made.</p></div>`
    : `<p class="note">The map picture could not be taken (switch “Show on map” on and export again).</p>`;

  return `<!doctype html><html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word"><head><meta charset="utf-8">
  <title>NCOP Decision Board brief</title><style>${REPORT_CSS}</style></head><body><div class="WordSection1">
  <div class="cover"><div class="kicker">National Common Operating Picture · Decision Board daily brief</div>
    <h1>Which districts need attention</h1>
    <div class="meta"><b>${esc(filters)}</b> · made ${esc(issued)} · board built ${esc(new Date(doc.generated_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "numeric", minute: "2-digit", hour12: true }))}</div></div>
  ${heros}
  <p class="note">Hazards included: ${esc(hz.join(", ")) || "none"}. Every hazard is put on one ladder: ${doc.ladder.map((l, k) => `${k} ${esc(l)}`).join(", ")}.
   A hazard over an area counts for a district only when it covers at least ${Math.round(doc.area_share * 100)}% of the district.</p>
  <h2><span class="num">1</span> Top districts</h2>
  ${top.length ? `<table class="t"><thead><tr><th>#</th><th class="l">District</th><th>Level</th><th class="l">Hazards (level 0–4)</th><th class="l">Main reason</th><th>People</th><th>When</th><th>Confidence</th></tr></thead><tbody>${topRows}</tbody></table>
   ${rows.filter((r) => r.worst > 0).length > TOP_N ? `<p class="note">The ${TOP_N} highest of ${rows.filter((r) => r.worst > 0).length} districts above Normal; the CSV has every district.</p>` : ""}`
    : `<p>No district is above Normal for the hazards and days chosen.</p>`}
  <h2 class="newpage"><span class="num">2</span> Map</h2>
  ${map}
  <h2 class="newpage"><span class="num">3</span> By province</h2>
  <table class="t"><thead><tr><th class="l">Province</th>${[4, 3, 2, 1, 0].map((k) => `<th>${lvlChip(doc, k)}</th>`).join("")}<th>People in affected areas (Warning or worse)</th></tr></thead><tbody>${provRows}</tbody></table>
  <p class="note">Number of districts at each level.</p>
  ${inbox ? `<h2><span class="num">4</span> Alert inbox</h2><p class="note">For attention only: these feeds never set a district's level.</p><ul class="tight">${inbox}</ul>` : ""}
  <h2 class="newpage"><span class="num">${inbox ? 5 : 4}</span> Sources and how far to trust them</h2>
  <table class="t"><thead><tr><th class="l">Source</th><th>State</th><th class="l">Detail</th></tr></thead><tbody>${src}</tbody></table>
  <ul class="tight">${doc.notes.map((n) => `<li class="note">${esc(n)}</li>`).join("")}</ul>
  <div class="foot">NCOP · Decision Board daily brief · made automatically from the sources above. Levels are guidance for decisions, not official warnings unless the source is PMD, FFD or NDMA.</div>
  </div></body></html>`;
}

export function buildBriefCsv(ctx) {
  const { doc, rows } = ctx;
  const q = (s) => `"${String(s ?? "").replace(/"/g, '""')}"`;
  const head = ["rank", "province", "district", "population", "district_level_number", "district_level_name", "priority_index_0_100",
    "hazard", "hazard_level_number", "hazard_level_name", "day_from_today", "value", "source", "confidence_0_1", "people_in_affected_area",
    "source_stale", "beta", "note", "risk_0_10", "risk_class", "hazard_exposure_0_10", "vulnerability_0_10", "lack_of_coping_0_10",
    "people_in_100yr_floodplain"];
  const lines = [head.join(",")];
  rows.forEach((r, k) => {
    const base = [k + 1, q(r.d.province), q(r.d.name), r.d.population ?? "", r.worst, q(doc.ladder[r.worst]), r.P];
    const rk = r.d.risk || {};
    const tail = [rk.r ?? "", q(rk.cls || ""), rk.he ?? "", rk.v ?? "", rk.lcc ?? "", rk.flood_people != null ? Math.round(rk.flood_people) : ""];
    if (!r.per.length) { lines.push([...base, "", "", "", "", "", "", "", "", "", "", "", ...tail].join(",")); return; }
    r.per.forEach((e) => lines.push([...base, q(doc.hazards[e.h]), e.lvl, q(doc.ladder[e.lvl]), e.day ?? 0, q(e.v), q(e.src), e.conf,
      e.people ?? "", e.stale ? 1 : 0, e.beta ? 1 : 0, q(e.note || ""), ...tail].join(",")));
  });
  return lines.join("\r\n");
}

async function mapPicture(map) {
  try {
    const canvas = map?.getCanvas?.();
    if (!canvas) return null;
    const blob = await new Promise((res) => canvas.toBlob(res, "image/png"));
    return blob ? await withSize(blob) : null;
  } catch { return null; }                  // e.g. a tainted canvas: the brief says the map is missing
}

/** format: "pdf" | "word" | "csv" */
export async function exportBrief(ctx, format, map) {
  const stamp = String(ctx.doc.generated_at || "").replace(/[^0-9]/g, "").slice(0, 12);
  const name = `ncop-decision-board-${stamp}`;
  if (format === "csv") { download(buildBriefCsv(ctx), "text/csv;charset=utf-8", `${name}.csv`); return; }
  let win = null;
  if (format === "pdf") {                   // open inside the click's user activation, before any await
    win = window.open("", "_blank", "width=1150,height=820");
    if (win) win.document.write(`<p style="font:14px Segoe UI,Arial;padding:24px">Preparing the brief…</p>`);
  }
  try {
    const pic = await mapPicture(map);
    if (format === "word") {
      const html = buildBriefHtml({ ...ctx, mapImg: pic && { src: "file:///C:/ncop-ecmwf/mapboard.png", w: pic.w, h: pic.h } });
      download(wordMhtml(html, pic ? new Map([["board", pic]]) : new Map()), "application/msword", `${name}.doc`, false);
    } else {
      printHtml(buildBriefHtml({ ...ctx, mapImg: pic && { src: `data:image/png;base64,${pic.b64}`, w: pic.w, h: pic.h } }), win);
    }
  } catch (e) {
    if (win && !win.closed) win.close();
    throw e;
  }
}
