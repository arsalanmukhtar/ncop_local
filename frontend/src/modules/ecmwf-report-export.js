// ecmwf-report-export.js
// District forecast report for the ECMWF IFS layers in the Weather Report panel
// (snow, rain, what falls, heat, wind, cloud, upper-air temperature), written in
// plain English with a unit on every number and a map for every day.
//
//   exportEcmwfReport(key, "word" | "pdf" | "csv")
//
// Data: /api/district-reports/<key>/ (district values, levels, people and places
// affected, road impacts, landslide / snow-slide chances — the document the panel
// shows) and /api/district-reports/<key>/snapshot/<i>.png (the map of that frame,
// rendered once on the server). Words come from ecmwf-plain.js (shared with the panel).
//
// Layout: cover + headline boxes · the short version · day by day · maps · roads
// (snow, rain, ice) · landslides and snow slides · people and places · what to do ·
// district by district (only where something happens) · words and sources.

import { loadDistrictReportDoc } from "./district-hazard-report.js";
import { PLAIN, valueText, levelName, levelRange, roadLevelName, km, metres, count, people } from "./ecmwf-plain.js";

const API = `${window.location.origin}/api/district-reports/`;
export const ECMWF_REPORT_KEYS = new Set(["heat_index_fc", "ecmwf_temperature_850hPa", "ecmwf_total_precip", "ecmwf_snowfall",
  "ecmwf_cyclone", "ecmwf_precip_type", "ecmwf_cloud_cover"]);

// [key, plural, unit, singular]
const ASSETS = [
  ["highways_km", "national highways", "km"], ["motorways_km", "motorways", "km"], ["schools", "schools", "n", "school"],
  ["health", "health centres and hospitals", "n", "health centre or hospital"], ["settlements", "villages and towns", "n", "village or town"],
  ["airports", "airports", "n", "airport"], ["rail_stations", "railway stations", "n", "railway station"], ["seaports", "seaports", "n", "seaport"],
];
const C = { navy: "#0b2e59", navy2: "#1d4f91", ink: "#1f2937", ink2: "#374151", muted: "#6b7280", rule: "#d1d9e6", panel: "#f3f6fa" };
const ADV_COL = ["", "#c2410c", "#7f1d1d"];

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const sum = (a) => a.reduce((s, x) => s + (x || 0), 0);
function assetText(k, v) {
  const a = ASSETS.find((x) => x[0] === k);
  return a[2] === "km" ? `${km(v)} of ${a[1]}` : count(v, a[3], a[1]);
}
function textOn(hex) {
  if (!hex || hex[0] !== "#") return C.ink;
  const n = parseInt(hex.slice(1), 16);
  return (0.299 * (n >> 16) + 0.587 * ((n >> 8) & 255) + 0.114 * (n & 255)) / 255 > 0.6 ? "#111" : "#fff";
}
function when(f, long = false) {
  if (f.time) {
    const d = new Date(f.time);
    return `${d.toLocaleString("en-GB", { weekday: long ? "long" : "short", day: "numeric", month: "long", hour: "numeric", hour12: true, timeZone: "Asia/Karachi" })} (Pakistan time)`;
  }
  return new Date(`${f.date}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: long ? "long" : "short", day: "numeric", month: "long", timeZone: "UTC" });
}
const dayName = (iso) => new Date(`${iso}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
const stepWord = (doc) => (doc.frames[0]?.time ? ["time", "times"] : ["day", "days"]);
const lvName = (doc, k) => levelName(doc.key, k, doc.spec);
const val = (doc, v) => valueText(doc.key, v, doc.spec);
const hazardWord = (doc) => ({ ecmwf_snowfall: "snow", ecmwf_total_precip: "rain", ecmwf_precip_type: "snow or ice" }[doc.key] || "weather");

// ------------------------------------------------------------- analysis
function analyse(doc) {
  const spec = doc.spec, from = spec.exposure_from, hasLv = !!spec.bounds;
  const valueOf = (rec, i) => (spec.value === "max" ? rec.max[i] : rec.mean[i]);
  const frames = doc.frames.map((f, fi) => {
    const rec = doc.records[fi];
    const lv = rec.level || [];
    const counts = hasLv ? spec.labels.map((_, k) => lv.filter((x) => x === k).length) : [];
    const atOrAbove = hasLv && from != null ? lv.filter((x) => x >= from).length : 0;
    let worst = 0;
    doc.districts.forEach((_, i) => {
      const better = hasLv
        ? (lv[i] ?? -1) > (lv[worst] ?? -1) || ((lv[i] ?? -1) === (lv[worst] ?? -1) && (valueOf(rec, i) ?? -1e9) > (valueOf(rec, worst) ?? -1e9))
        : (valueOf(rec, i) ?? -1e9) > (valueOf(rec, worst) ?? -1e9);
      if (better) worst = i;
    });
    const nat = rec.national || {};
    const exposed = Object.fromEntries(["population", ...ASSETS.map((a) => a[0])].map((k) => [k, from != null ? sum((nat[k] || []).slice(from)) : 0]));
    const roadScore = rec.road_impact ? sum(rec.road_impact.national.km.slice(1).map((v, k) => v * (k + 1))) / 100 : 0;
    return { fi, f, rec, counts, atOrAbove, worst, exposed, top: hasLv ? Math.max(0, ...lv) : null,
      score: hasLv ? sum(lv) + roadScore : sum(doc.districts.map((_, i) => valueOf(rec, i) ?? 0)) };
  });
  const districts = doc.districts.map((d, i) => {
    const vals = doc.records.map((r) => valueOf(r, i));
    const lvls = doc.records.map((r) => (r.level ? r.level[i] : null));
    let pk = 0;
    vals.forEach((v, k) => {
      if (hasLv ? ((lvls[k] ?? -1) > (lvls[pk] ?? -1) || ((lvls[k] ?? -1) === (lvls[pk] ?? -1) && (v ?? -1e9) > (vals[pk] ?? -1e9))) : (v ?? -1e9) > (vals[pk] ?? -1e9)) pk = k;
    });
    const exp = doc.records.map((r) => Object.fromEntries(["population", ...ASSETS.map((a) => a[0])].map((k) => [k, Number(r.exposed?.[k]?.[i] || 0)])));
    const maxPeople = Math.max(0, ...exp.map((e) => e.population));
    const expPeak = exp.reduce((a, e) => (e.population > a.population ? e : a), exp[0] || {});
    return { i, name: d.name, province: (d.province || "Other").replace(/_/g, " "), division: d.division, assets: d.assets || {},
      vals, lvls, pk, peak: vals[pk], peakLevel: lvls[pk], nAt: hasLv && from != null ? lvls.filter((x) => x >= from).length : 0,
      maxPeople, expPeak, active: hasLv ? lvls.some((x) => (x ?? 0) >= 1) : true,
      shares: doc.records.map((r) => (r.shares ? r.shares[i] : null)) };
  });
  // One map per day: for 6/12-hourly layers, the most severe time of that day.
  const byDay = new Map();
  frames.forEach((fr) => {
    const cur = byDay.get(fr.f.date);
    const midday = fr.f.time ? Math.abs(new Date(fr.f.time).getUTCHours() - 9) : 0;
    if (!cur || fr.score > cur.score || (fr.score === cur.score && midday < cur.midday)) byDay.set(fr.f.date, { ...fr, midday });
  });
  const mapFrames = [...byDay.values()].sort((a, b) => a.fi - b.fi);
  const provinces = [...new Set(districts.map((d) => d.province))].sort()
    .map((p) => ({ name: p, rows: districts.filter((d) => d.province === p).sort((a, b) => a.name.localeCompare(b.name)) }));
  return { spec, from, hasLv, frames, districts, mapFrames, provinces, valueOf, P: PLAIN[doc.key] || {} };
}

// ------------------------------------------------------------- roads
// "Badly affected" = the 4th road level (snow: likely closed on high stretches; rain: floods and
// landslides likely; ice/snow type: snow on the road).
const CLOSE = 3;
const CLOSE_HEAD = { ecmwf_snowfall: "National roads likely closed", ecmwf_total_precip: "National roads with floods or landslides likely",
  ecmwf_precip_type: "National roads with snow or ice on them" };
// How far ahead the forecast is -> how much to trust it (general guidance for global forecasts).
function trust(doc, f) {
  const lead = (new Date(f.time || `${f.date}T12:00:00Z`) - new Date(doc.run)) / 86400000;
  return lead <= 3 ? ["good", "next 3 days: plan on it"] : lead <= 6 ? ["fair", "4–6 days ahead: use as a guide"] : ["rough", "7 or more days ahead: an early heads-up only"];
}
const roadDays = (doc, A) => A.mapFrames.filter((fr) => fr.rec.road_impact).map((fr) => ({ fr, ri: fr.rec.road_impact }));

function roadRows(doc, ri) {
  return Object.entries(ri.roads).map(([i, r]) => ({ rd: doc.road_list[Number(i)], r,
    top: r.km.reduce((a, v, k) => (v >= 0.5 && k > a ? k : a), 0),
    sev: r.km.reduce((s, v, k) => s + v * k * k, 0) + 50 * ((r.km_ls_warning || 0) + (r.km_av_warning || 0)) + 10 * ((r.km_ls_watch || 0) + (r.km_av_watch || 0)) }))
    .filter((x) => x.sev > 0).sort((a, b) => b.sev - a.sev);
}

function stretchText(doc, s) {
  const where = s.from && s.to && s.from !== s.to ? `between ${esc(s.from)} and ${esc(s.to)}` : s.from ? `near ${esc(s.from)}` : "";
  const most = doc.key === "ecmwf_precip_type" ? "" : `up to ${esc(val(doc, s.max))}, `;
  return `${km(s.km)}${where ? ` ${where}` : ""} (${most}highest point ${metres(s.elev_max)})`;
}

function roadShortVersion(doc, A) {
  const rs = doc.road_spec;
  if (!rs) return [];
  const days = roadDays(doc, A);
  if (!days.length) return [];
  const from = CLOSE;
  const worst = days.reduce((a, b) => (sum(b.ri.national.km.slice(from)) > sum(a.ri.national.km.slice(from)) ? b : a));
  const kmBad = sum(worst.ri.national.km.slice(from));
  const out = [];
  if (kmBad >= 0.5) {
    const rows = roadRows(doc, worst.ri).filter((x) => x.top >= from).slice(0, 4);
    out.push(`<b>Roads:</b> the worst day for roads is <b>${esc(dayName(worst.fr.f.date))}</b>. About <b>${km(kmBad)}</b> of national roads will be "${esc(roadLevelName(doc.key, from, rs).toLowerCase())}" or worse — mainly ${rows.map((x) => `<b>${esc(x.rd.code)}</b>${x.r.stretches?.[0] ? ` ${stretchText(doc, x.r.stretches[0])}` : ""}`).join("; ")}.`);
  } else {
    out.push(`<b>Roads:</b> no national road is expected to be closed by ${hazardWord(doc)}.`);
  }
  const pick = (kw, kp) => days.reduce((a, b) => ((b.ri.national[kw] || 0) * 10 + (b.ri.national[kp] || 0) > (a.ri.national[kw] || 0) * 10 + (a.ri.national[kp] || 0) ? b : a));
  const ls = pick("km_ls_warning", "km_ls_watch");
  if ((ls.ri.national.km_ls_warning || 0) + (ls.ri.national.km_ls_watch || 0) >= 0.5) {
    out.push(`<b>Landslides:</b> on ${esc(dayName(ls.fr.f.date))} the chance of landslides onto national roads is <b>high</b> on ${km(ls.ri.national.km_ls_warning || 0)} and <b>possible</b> on ${km(ls.ri.national.km_ls_watch || 0)} of road.`);
  }
  const av = pick("km_av_warning", "km_av_watch");
  if ((av.ri.national.km_av_warning || 0) + (av.ri.national.km_av_watch || 0) >= 0.5) {
    out.push(`<b>Snow slides (avalanches):</b> by ${esc(dayName(av.fr.f.date))} enough new snow will have piled up for the chance of snow sliding onto national roads to be <b>high</b> on ${km(av.ri.national.km_av_warning || 0)} and <b>possible</b> on ${km(av.ri.national.km_av_watch || 0)} of road.`);
  }
  return out;
}

function seasonalNote(doc) {
  if (!["ecmwf_snowfall", "ecmwf_precip_type"].includes(doc.key)) return "";
  const m = new Date(`${doc.frames[0].date}T00:00:00Z`).getUTCMonth() + 1;
  if (m > 5 && m < 11) return "";
  return `<p class="note"><b>Passes closed every winter anyway.</b> Some high passes are closed each winter whatever the weather: Babusar Top on N-15 (Naran–Chilas) is usually closed from about November until early summer; the Khunjerab Pass border crossing on N-35 usually closes for winter from December to the end of March; Shandur Pass is usually closed in winter. Lowari is crossed through the Lowari Tunnel. Snow shown on these stretches still matters for clearance work and for people living there. Check with NHA or Motorway Police (130) before travelling.</p>`;
}

function roadsSection(doc, A) {
  const rs = doc.road_spec;
  if (!rs || !doc.road_list) return "";
  const isRain = doc.key === "ecmwf_total_precip", isSnow = doc.key === "ecmwf_snowfall", isType = doc.key === "ecmwf_precip_type";
  const amountWord = isSnow ? "cm of new snow in a day" : isRain ? "mm of rain in a day" : "";
  const scale = rs.labels.map((_, k) => `<tr><td class="l"><span class="chip" style="background:${rs.colors[k]};color:${textOn(rs.colors[k])}">${esc(roadLevelName(doc.key, k, rs))}</span></td>
    <td>${isType ? esc(lvName(doc, k)) : k === 0 ? `under ${rs.bounds[0]} ${amountWord}` : `${rs.bounds[k - 1]} ${amountWord} or more`}</td>
    <td class="l">${esc(A.P.roadMeaning?.[k] || "")}</td></tr>`).join("");
  const days = roadDays(doc, A);
  const natHead = `<tr><th class="l">Day</th>${rs.labels.slice(1).map((_, k) => `<th><span class="chip" style="background:${rs.colors[k + 1]};color:${textOn(rs.colors[k + 1])}">${esc(roadLevelName(doc.key, k + 1, rs))}</span></th>`).join("")}
    ${rs.high_from != null ? "<th>Of these, above 2,000 m</th>" : ""}${isRain ? "<th>Landslide chance: high</th><th>Landslide chance: possible</th>" : ""}${isSnow ? "<th>Snow-slide chance: high</th><th>Snow-slide chance: possible</th>" : ""}<th>Roads affected</th></tr>`;
  const natRows = days.map(({ fr, ri }) => {
    const n = ri.national;
    return `<tr><td class="l">${esc(dayName(fr.f.date))}</td>${n.km.slice(1).map((v) => `<td>${km(v)}</td>`).join("")}
      ${rs.high_from != null ? `<td>${km(n.km_high || 0)}</td>` : ""}${isRain ? `<td>${km(n.km_ls_warning || 0)}</td><td>${km(n.km_ls_watch || 0)}</td>` : ""}${isSnow ? `<td>${km(n.km_av_warning || 0)}</td><td>${km(n.km_av_watch || 0)}</td>` : ""}
      <td>${count(roadRows(doc, ri).length, "road", "roads")}</td></tr>`;
  }).join("");
  const perDay = days.map(({ fr, ri }) => {
    const rows = roadRows(doc, ri);
    if (!rows.length) return `<h4>${esc(dayName(fr.f.date))}</h4><p class="note">No national road is affected.</p>`;
    const body = rows.map(({ rd, r, top }) => {
      const d = [];
      if (r.km_av_warning) d.push(`<b style="color:${ADV_COL[2]}">Snow slides: high chance on ${km(r.km_av_warning)}</b>`);
      if (r.km_av_watch) d.push(`<span style="color:${ADV_COL[1]}">Snow slides: possible on ${km(r.km_av_watch)}</span>`);
      if (r.km_ls_warning) d.push(`<b style="color:${ADV_COL[2]}">Landslides: high chance on ${km(r.km_ls_warning)}</b>`);
      if (r.km_ls_watch) d.push(`<span style="color:${ADV_COL[1]}">Landslides: possible on ${km(r.km_ls_watch)}</span>`);
      if (r.km_rockfall) d.push(`falling rocks likely on ${km(r.km_rockfall)}`);
      if (r.km_unstable) d.push(`weak, unstable slopes on ${km(r.km_unstable)}`);
      if (r.km_high && isSnow) d.push(`${km(r.km_high)} of it above 2,000 m`);
      const stretches = (r.stretches || []).map((s) => `<li>${stretchText(doc, s)}</li>`).join("");
      const danger = (r.danger_stretches || []).map((s) => `<li>${stretchText(doc, s)}</li>`).join("");
      return `<tr><td class="l"><b>${esc(rd.code)}</b><br><span class="note">${esc(rd.name)} · ${km(rd.km)} long</span></td>
        <td class="l"><span class="chip" style="background:${rs.colors[top]};color:${textOn(rs.colors[top])}">${esc(roadLevelName(doc.key, top, rs))}</span><br>
          <span class="note">${r.km.slice(1).map((v, k) => (v >= 0.5 ? `${esc(roadLevelName(doc.key, k + 1, rs).toLowerCase())}: ${km(v)}` : "")).filter(Boolean).join("; ")}</span></td>
        <td class="l">${stretches ? `<ul class="tight">${stretches}</ul>` : "—"}</td>
        <td class="l">${d.join("<br>") || "—"}${danger ? `<ul class="tight">${danger}</ul>` : ""}</td>
        <td class="l">${esc((r.where || []).join(", ")) || "—"}</td></tr>`;
    }).join("");
    return `<div class="flow"><h4>${esc(dayName(fr.f.date))}${fr.f.time ? ` — worst time: ${esc(when(fr.f))}` : ""}</h4>
      <table class="t"><thead><tr><th class="l" style="width:17%">Road</th><th class="l" style="width:19%">How bad</th><th class="l" style="width:28%">Where it is worst (longest stretches)</th><th class="l" style="width:20%">Landslide and snow-slide danger</th><th class="l">Districts</th></tr></thead><tbody>${body}</tbody></table></div>`;
  }).join("");
  const trig = isRain && rs.trigger
    ? `<p class="note"><b>How the landslide chance is worked out.</b> NCOP's landslide warning rule compares the rain at each point of the road over 1, 2 and 3 days with the amount known to start landslides in the Himalaya: ${Object.entries(rs.trigger.totals_mm).map(([h, v]) => `${Math.round(v)} mm in ${h} hours`).join(", ")}. It then looks at how easily the slopes there slide (NCOP's landslide maps, and NCOP's landslide rating of the villages next to the road). <b>High chance</b>: the rain passes that amount where slopes slide easily. <b>Possible</b>: the rain passes that amount on other slopes, or ${rs.trigger.rain_gate_mm} mm or more falls in a day where slopes slide easily.</p>` : "";
  const avTrig = isSnow && rs.avalanche_trigger
    ? `<p class="note"><b>How the snow-slide chance is worked out.</b> Snow slides (avalanches) happen when a lot of new snow piles up on steep slopes (25–50°). European avalanche warning services say ${rs.avalanche_trigger.critical_mm_3day} cm or more of new snow in 3 days is dangerous, and even ${rs.avalanche_trigger.poor_conditions_mm_3day}–20 cm when the old snow is weak or it is windy. NCOP checks the steep ground within 1 km of each road point. <b>High chance</b>: ${rs.avalanche_trigger.critical_mm_3day} cm or more of new snow in 3 days next to slopes that often slide. <b>Possible</b>: ${rs.avalanche_trigger.poor_conditions_mm_3day} cm or more there, or ${rs.avalanche_trigger.critical_mm_3day} cm or more next to other steep slopes.</p>` : "";
  return `<p class="lead">NCOP's map of national highways and motorways (${count(doc.road_list.length, "road", "roads")}, ${km(sum(doc.road_list.map((r) => r.km)))} long) is checked every ${Math.round(rs.step_km * 1000)} m against the forecast.</p>
    <h3>What each road colour means</h3>
    <table class="t"><thead><tr><th class="l">Road</th><th>When</th><th class="l">What it means</th></tr></thead><tbody>${scale}</tbody></table>
    <h3>All national roads, day by day</h3>
    <table class="t"><thead>${natHead}</thead><tbody>${natRows}</tbody></table>
    ${trig}${avTrig}${seasonalNote(doc)}
    <h3 class="newpage">Road by road</h3>
    <p class="note">For each day: the roads affected, the longest affected stretches (named after the nearest villages and towns in NCOP's place list), the most ${hazardWord(doc)} on each stretch, and its highest point.</p>
    ${perDay}`;
}

function areaSection(doc, A) {
  const ah = doc.area_hazard;
  if (!ah?.per_frame?.length) return "";
  const isLs = ah.kind === "landslide";
  const word = isLs ? "Landslides" : "Snow slides";
  const rows = doc.frames.map((f, fi) => ({ f, x: ah.per_frame[fi] })).filter((r) => r.x)
    .map(({ f, x }) => `<tr><td class="l">${esc(when(f, true))}</td><td>${Math.round(x.warning_km2).toLocaleString("en-GB")} km²</td><td>${Math.round(x.watch_km2).toLocaleString("en-GB")} km²</td></tr>`).join("");
  const dists = (ah.districts || []).map((d) => `<tr><td class="l">${esc(d.name)}</td><td class="l">${esc((d.province || "").replace(/_/g, " "))}</td><td>${d.high_km2.toLocaleString("en-GB")} km²</td><td>${d.possible_km2.toLocaleString("en-GB")} km²</td></tr>`).join("");
  const sc = doc.snow_cover;
  const snow = sc ? `<h3>Snow on the ground</h3><p>Satellite pictures show snow lying on about <b>${sc.snow_now_km2.toLocaleString("en-GB")} km²</b> inside NCOP's district map, including Jammu and Kashmir (NASA MODIS, 8 days from ${esc(new Date(`${sc.modis_date}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "long", timeZone: "UTC" }))}). Over this forecast, <b>${sc.new_snow_10cm_km2.toLocaleString("en-GB")} km²</b> gets 10 cm or more of new snow in total, and <b>${sc.new_snow_30cm_km2.toLocaleString("en-GB")} km²</b> gets 30 cm or more.</p>` : "";
  const ground = !isLs && ah.ground_km2 ? `<p class="note">Steep high ground where snow slides can start once snow lies on it covers about ${ah.ground_km2.toLocaleString("en-GB")} km² of the northern mountains; ${ah.ground_high_km2.toLocaleString("en-GB")} km² of it is rated "high" (the kind of slope that slides most often).</p>` : "";
  return `<p class="lead">This part covers the whole mountainside, not only the roads: ${isLs ? "landslides can bury villages, fields, water channels and power lines too" : "snow slides can bury houses, animal sheds, footpaths and power lines too"}.</p>
    ${ground}
    <h3>${word}: area at risk each ${stepWord(doc)[0]}</h3>
    <table class="t" style="width:auto;min-width:60%"><thead><tr><th class="l">When</th><th>High chance</th><th>Possible</th></tr></thead><tbody>${rows}</tbody></table>
    ${dists ? `<h3>Districts with the most ground at risk (worst day)</h3><table class="t" style="width:auto;min-width:70%"><thead><tr><th class="l">District</th><th class="l">Province</th><th>High chance</th><th>Possible</th></tr></thead><tbody>${dists}</tbody></table>` : `<p class="note">No area reaches a possible ${word.toLowerCase().slice(0, -1)} chance in this forecast.</p>`}
    ${snow}`;
}

function slopeSection(doc) {
  const list = doc.road_list;
  if (!list) return "";
  const rows = list.map((r) => ({ r, w: r.ls_km[2] + r.ls_km[1] * 0.3 + r.av_km[2] + r.av_km[1] * 0.3 + r.rockfall_km }))
    .filter((x) => x.w >= 0.5).sort((a, b) => b.w - a.w);
  if (!rows.length) return "";
  const body = rows.map(({ r }) => `<tr><td class="l"><b>${esc(r.code)}</b> <span class="note">${esc(r.name)}</span></td><td>${km(r.km)}</td><td>${metres(r.elev_max)}</td>
    <td>${km(r.ls_km[2])}</td><td>${km(r.ls_km[1])}</td><td>${km(r.av_km[2])}</td><td>${km(r.av_km[1])}</td><td>${km(r.rockfall_km)}</td></tr>`).join("");
  return `<p class="lead">This part does not change with the weather. It shows where landslides and snow slides <i>can</i> happen along each road; the forecast in the section before shows <i>when</i> they become likely.</p>
    <p class="note">It comes from NCOP's own landslide maps (in the areas NCOP has studied in detail), NCOP's landslide rating of the villages next to the road (for everywhere else), and the steepness of the ground from satellite height data (SRTM). Snow-slide ground: steep slopes (25–50°) covering at least a fifth of the land within 1 km of the road, reaching 2,500 m — NCOP's own snow-slide rules.</p>
    <table class="t"><thead><tr><th class="l" rowspan="2">Road</th><th rowspan="2">Length</th><th rowspan="2">Highest point</th><th colspan="2">Landslide-prone</th><th colspan="2">Snow-slide-prone</th><th rowspan="2">Falling-rock-prone</th></tr>
    <tr><th>very</th><th>somewhat</th><th>very</th><th>somewhat</th></tr></thead><tbody>${body}</tbody></table>`;
}

// ------------------------------------------------------------- writing
function shortVersion(doc, A) {
  const { spec, from, hasLv, frames, districts, P } = A;
  const out = [esc(P.what || spec.what || "")];
  if (!hasLv) {
    const warm = districts.slice().sort((a, b) => (b.peak ?? -99) - (a.peak ?? -99))[0];
    const nat = frames.map((fr) => sum(doc.districts.map((_, i) => fr.rec.mean[i] ?? 0)) / doc.districts.length);
    const t0 = nat[0], t1 = nat[nat.length - 1];
    out.push(`Across the country it starts at about ${val(doc, t0)} and ends at about ${val(doc, t1)} — ${t1 - t0 > 2 ? "the air is getting warmer" : t1 - t0 < -2 ? "colder air is coming in" : "little change"}.`);
    out.push(`The warmest air is over <b>${esc(warm.name)}</b> (${val(doc, warm.peak)}, ${esc(when(doc.frames[warm.pk]))}).`);
    return out;
  }
  const worst = frames.reduce((a, b) => (b.atOrAbove > a.atOrAbove || (b.atOrAbove === a.atOrAbove && b.score > a.score) ? b : a));
  if (from != null) {
    if (frames.some((fr) => fr.atOrAbove > 0)) {
      const days = [...new Set(frames.filter((fr) => fr.atOrAbove > 0).map((fr) => fr.f.date))];
      out.push(`<b>${esc(lvName(doc, from))}</b> or worse (${esc(levelRange(doc.key, from, spec))}) is expected on <b>${count(days.length, "day", "days")}</b>: ${days.map((d) => esc(dayName(d))).join(", ")}.`);
      out.push(`The worst day is <b>${esc(dayName(worst.f.date))}</b>, with <b>${count(worst.atOrAbove, "district", "districts")}</b> affected. The worst-hit district is <b>${esc(doc.districts[worst.worst].name)}</b>${spec.categories ? "" : ` (${val(doc, A.valueOf(worst.rec, worst.worst))})`}.`);
      const ex = worst.exposed;
      const bits = ASSETS.filter(([k]) => ex[k] >= 0.5).map(([k]) => assetText(k, ex[k]));
      out.push(`On that day <b>${people(ex.population)}</b> live where it happens. In the same places there are ${bits.join(", ") || "no mapped schools, health centres or roads"}.`);
    } else {
      out.push(`No district gets "${esc(lvName(doc, from).toLowerCase())}" (${esc(levelRange(doc.key, from, spec))}) or worse over a tenth of its land in this forecast.`);
    }
  } else {
    const cloudy = frames.map((fr) => fr.rec.shares.filter((sh) => sum(Object.values(sh || {})) >= 50).length);
    const deep = frames.map((fr) => fr.rec.shares.filter((sh) => (sh?.["7"] || 0) >= 25).length);
    const mx = cloudy.indexOf(Math.max(...cloudy)), md = deep.indexOf(Math.max(...deep));
    out.push(`The cloudiest time is ${esc(when(doc.frames[mx], true))}: ${count(cloudy[mx], "district is", "districts are")} mostly under cloud (half of the land or more).`);
    out.push(deep[md] ? `Thick rain or snow cloud covers at least a quarter of ${count(deep[md], "district", "districts")} at ${esc(when(doc.frames[md], true))}.` : "No thick rain or snow cloud is expected over a quarter of any district.");
  }
  out.push(...roadShortVersion(doc, A));
  const ah = doc.area_hazard;
  if (ah?.per_frame?.length) {
    const k = ah.per_frame.reduce((b, x, i) => (x.warning_km2 * 10 + x.watch_km2 > ah.per_frame[b].warning_km2 * 10 + ah.per_frame[b].watch_km2 ? i : b), 0);
    const x = ah.per_frame[k];
    if (x.warning_km2 + x.watch_km2 >= 1) {
      out.push(`<b>${ah.kind === "landslide" ? "Landslides" : "Snow slides"} away from roads:</b> on ${esc(dayName(doc.frames[k].date))}, about <b>${Math.round(x.warning_km2).toLocaleString("en-GB")} km²</b> of mountainside has a high chance and ${Math.round(x.watch_km2).toLocaleString("en-GB")} km² a possible chance${ah.districts?.length ? `, mostly in ${ah.districts.slice(0, 4).map((d) => esc(d.name)).join(", ")}` : ""}.`);
    }
  }
  return out;
}

// ------------------------------------------------------------- html parts
const CSS = `
  @page { size: A4 landscape; margin: 11mm; }
  @page WordSection1 { size: 841.9pt 595.3pt; mso-page-orientation: landscape; margin: 30pt; }
  div.WordSection1 { page: WordSection1; }
  * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
  body { font-family: "Segoe UI", Arial, sans-serif; font-size: 10pt; color: ${C.ink}; margin: 0; line-height: 1.45; background: #fff; }
  .cover { background: ${C.navy}; color: #fff; padding: 14pt 18pt 12pt; }
  .cover .kicker { font-size: 8.5pt; letter-spacing: 1.5pt; text-transform: uppercase; color: #a9c8ea; }
  .cover h1 { font-size: 24pt; margin: 2pt 0; color: #fff; font-weight: 700; }
  .cover .meta { font-size: 9.5pt; color: #d6e4f3; }
  h2 { font-size: 15pt; margin: 16pt 0 6pt; color: ${C.navy}; }
  h2 .num { background: ${C.navy}; color: #fff; padding: 0 6pt; margin-right: 6pt; }
  h3 { font-size: 11.5pt; margin: 10pt 0 4pt; color: ${C.navy2}; }
  h4 { font-size: 10.5pt; margin: 10pt 0 3pt; color: ${C.ink}; }
  .note { color: ${C.ink2}; font-size: 8.6pt; margin: 2pt 0 4pt; }
  .lead { font-size: 10.5pt; color: ${C.ink2}; margin: 0 0 6pt; }
  table.heros { width: 100%; border-collapse: separate; border-spacing: 6pt 0; margin-top: 10pt; }
  td.hero { background: ${C.panel}; border-top: 3pt solid ${C.navy2}; padding: 7pt 9pt; vertical-align: top; width: 25%; }
  .hero-k { font-size: 8.5pt; color: ${C.ink2}; font-weight: 600; }
  .hero-v { font-size: 17pt; font-weight: 700; margin: 2pt 0 1pt; color: ${C.ink}; } .hero-v small { font-size: 10pt; color: ${C.muted}; font-weight: 400; }
  .hero-s { font-size: 8.6pt; color: ${C.ink2}; }
  .expect { background: #f8fafd; border-left: 4pt solid ${C.navy2}; padding: 4pt 12pt; }
  .expect p { margin: 6pt 0; font-size: 11pt; }
  table.t { border-collapse: collapse; width: 100%; margin: 4pt 0; }
  table.t th, table.t td { border: 0.5pt solid ${C.rule}; padding: 3pt 4pt; text-align: center; vertical-align: middle; }
  table.t thead th { background: #e7eef7; color: ${C.navy}; font-weight: 600; font-size: 8.4pt; }
  table.t th.l, table.t td.l { text-align: left; vertical-align: top; }
  table.bar { border-collapse: collapse; width: 100%; } table.bar td { height: 10pt; padding: 0; font-size: 1pt; border: 0; }
  table.mx { font-size: 7.2pt; table-layout: fixed; } table.mx th.l { width: 110pt; } table.mx td.m, table.mx th.m { padding: 1.5pt 0; }
  /* Maps: one per page, never split. A4 landscape leaves ~188 mm of height; the picture gets at most
     140 mm so the section heading, intro, caption and accuracy note always fit on the same page. */
  .mapblock { page-break-before: always; break-before: page; page-break-inside: avoid; break-inside: avoid; margin: 0; }
  .mapblock.first { page-break-before: auto; break-before: auto; }
  .mapblock h4 { margin: 0 0 4pt; }
  .mapblock img { display: block; margin: 0 auto; max-width: 100%; max-height: 140mm; width: auto; height: auto; border: 1pt solid ${C.rule}; }
  .mapblock .cap, .mapblock p.note { max-width: 260mm; margin-left: auto; margin-right: auto; }
  .cap { font-size: 9.5pt; color: ${C.ink2}; margin-top: 4pt; }
  .prov { background: ${C.navy}; color: #fff; padding: 5pt 10pt; margin: 12pt 0 0; font-size: 12pt; font-weight: 700; }
  .prov .sub { color: #bcd3ec; font-size: 9pt; font-weight: 400; }
  .chip { display: inline-block; padding: 0 5pt; border-radius: 3pt; font-weight: 700; }
  ul.tight { margin: 0; padding-left: 12pt; } ul.tight li { margin: 1pt 0; }
  .advice td { vertical-align: top; text-align: left; } .advice td.who { width: 22%; font-weight: 700; color: ${C.navy}; }
  .advice ul { margin: 0; padding-left: 14pt; } .advice li { margin: 2pt 0; }
  /* A heading that starts a new page has no top margin: Chrome otherwise carries the margin of a
     forced break onto an extra, blank page when the previous page is exactly full. */
  .brk, .newpage { page-break-before: always; break-before: page; margin-top: 0 !important; }
  /* Small things stay whole; long tables flow over pages with their header row repeated, never a
     blank page in front of a block taller than one page. Headings stay with what follows them. */
  .keep, tr, td.hero { page-break-inside: avoid; break-inside: avoid; }
  thead { display: table-header-group; }
  h2:not(.newpage), h3, h4, .prov { page-break-after: avoid; break-after: avoid; }
  .foot { margin-top: 14pt; border-top: 1pt solid ${C.rule}; padding-top: 4pt; font-size: 8pt; color: ${C.muted}; }
`;

function levelBar(doc, counts) {
  const n = sum(counts) || 1;
  return `<table class="bar"><tr>${counts.map((c, k) => (c ? `<td style="width:${((100 * c) / n).toFixed(2)}%;background:${doc.spec.colors[k]}" title="${esc(lvName(doc, k))}: ${count(c, "district", "districts")}">&nbsp;</td>` : "")).join("")}</tr></table>`;
}

function chip(doc, k, text) {
  const col = doc.spec.colors?.[k] || "#e5e7eb";
  return `<span class="chip" style="background:${col};color:${textOn(col)}">${esc(text)}</span>`;
}

function heroTiles(doc, A) {
  const { from, hasLv, frames, districts, spec } = A;
  const tile = (k, v, s) => `<td class="hero"><div class="hero-k">${esc(k)}</div><div class="hero-v">${v}</div><div class="hero-s">${s}</div></td>`;
  const first = doc.frames[0], last = doc.frames[doc.frames.length - 1];
  const nDays = new Set(doc.frames.map((f) => f.date)).size;
  const period = tile("How long this forecast covers", `${nDays} <small>days</small>`, `${esc(dayName(first.date))} to ${esc(dayName(last.date))}`);
  const peak = districts.reduce((a, b) => ((b.peak ?? -1e9) > (a.peak ?? -1e9) ? b : a));
  const made = tile("Forecast made", esc(new Date(doc.run).toLocaleString("en-GB", { day: "numeric", month: "long", hour: "numeric", hour12: true, timeZone: "Asia/Karachi" })), "Pakistan time, by ECMWF");
  if (!hasLv || from == null) {
    return `<table class="heros"><tr>${period}
      ${spec.categories ? tile("Districts checked", `${doc.districts.length} <small>districts</small>`, "every district of Pakistan in NCOP") : tile("Highest district value", esc(val(doc, peak.peak)), `${esc(peak.name)}, ${esc(when(doc.frames[peak.pk]))}`)}
      ${tile("Districts checked", `${doc.districts.length} <small>districts</small>`, "every district of Pakistan in NCOP")}${made}</tr></table>`;
  }
  const wf = frames.reduce((a, b) => (b.atOrAbove > a.atOrAbove || (b.atOrAbove === a.atOrAbove && b.score > a.score) ? b : a));
  const mp = frames.reduce((a, b) => (b.exposed.population > a.exposed.population ? b : a));
  const rs = doc.road_spec;
  const roadBad = rs ? Math.max(0, ...roadDays(doc, A).map(({ ri }) => sum(ri.national.km.slice(CLOSE)))) : null;
  return `<table class="heros"><tr>${period}
    ${tile(`Most districts with "${lvName(doc, from).toLowerCase()}" or worse`, `${wf.atOrAbove} <small>of ${doc.districts.length} districts</small>`, esc(dayName(wf.f.date)))}
    ${tile("Most people affected on one day", esc(people(mp.exposed.population)), esc(dayName(mp.f.date)))}
    ${roadBad != null ? tile(`${CLOSE_HEAD[doc.key]} (worst day)`, km(roadBad), `"${esc(roadLevelName(doc.key, CLOSE, rs).toLowerCase())}" or worse`)
      : tile(spec.categories ? "Worst-hit district" : "Highest district value", spec.categories ? esc(doc.districts[wf.worst]?.name || "–") : esc(val(doc, peak.peak)),
        spec.categories ? esc(lvName(doc, wf.top)) : `${esc(peak.name)}, ${esc(dayName(doc.frames[peak.pk].date))}`)}</tr></table>`;
}

function dayTable(doc, A) {
  const { from, hasLv, frames } = A;
  if (!hasLv) {
    const rows = frames.map((fr) => {
      const v = doc.districts.map((_, i) => fr.rec.mean[i]).filter((x) => x != null);
      let lo = 0, hi = 0;
      doc.districts.forEach((_, i) => { if ((fr.rec.mean[i] ?? 99) < (fr.rec.mean[lo] ?? 99)) lo = i; if ((fr.rec.mean[i] ?? -99) > (fr.rec.mean[hi] ?? -99)) hi = i; });
      return `<tr><td class="l">${esc(when(fr.f, true))}</td><td>${val(doc, sum(v) / v.length)}</td><td class="l">${esc(doc.districts[lo].name)}: ${val(doc, fr.rec.mean[lo])}</td><td class="l">${esc(doc.districts[hi].name)}: ${val(doc, fr.rec.mean[hi])}</td><td>${esc(trust(doc, fr.f)[0])}</td></tr>`;
    }).join("");
    return `<table class="t"><thead><tr><th class="l">When</th><th>Average of all districts</th><th class="l">Coldest district</th><th class="l">Warmest district</th><th>How sure</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="note">"How sure": good = the next 3 days; fair = 4–6 days ahead; rough = 7 or more days ahead.</p>`;
  }
  const rs = doc.road_spec;
  const rows = frames.map((fr) => {
    const w = fr.worst;
    const wv = doc.spec.categories ? lvName(doc, fr.rec.level[w]) : val(doc, A.valueOf(fr.rec, w));
    const rd = fr.rec.road_impact ? sum(fr.rec.road_impact.national.km.slice(CLOSE)) : null;
    const [tw, tt] = trust(doc, fr.f);
    return `<tr><td class="l">${esc(when(fr.f, true))}</td><td>${levelBar(doc, fr.counts)}</td>
      ${from != null ? `<td>${fr.atOrAbove ? chip(doc, Math.max(from, fr.top), count(fr.atOrAbove, "district", "districts")) : "0 districts"}</td>` : ""}
      <td class="l">${fr.rec.level[w] ? `${esc(doc.districts[w].name)}: ${esc(wv)}` : "—"}</td>
      ${from != null ? `<td>${esc(people(fr.exposed.population))}</td>` : ""}${rd != null ? `<td>${km(rd)}</td>` : ""}
      ${from != null ? `<td>${count(fr.exposed.schools, "school", "schools")}</td><td>${count(fr.exposed.health, "centre", "centres")}</td>` : ""}
      <td title="${esc(tt)}">${esc(tw)}</td></tr>`;
  }).join("");
  const key = `<p class="note">Colours: ${doc.spec.labels.map((_, k) => `${chip(doc, k, lvName(doc, k))} <span class="note">${esc(levelRange(doc.key, k, doc.spec))}</span>`).join(" ")}<br>A district gets a colour when at least one tenth of its land has that much.</p>`;
  return `${key}<table class="t"><thead><tr><th class="l">When</th><th style="width:20%">Districts by colour</th>${from != null ? `<th>"${esc(lvName(doc, from))}" or worse</th>` : ""}<th class="l">Worst-hit district</th>${from != null ? "<th>People there</th>" : ""}${rs ? `<th>${esc(CLOSE_HEAD[doc.key])}</th>` : ""}${from != null ? "<th>Schools there</th><th>Health centres there</th>" : ""}<th title="How far ahead the forecast is">How sure</th></tr></thead><tbody>${rows}</tbody></table>
    <p class="note">"How sure": good = the next 3 days (plan on it); fair = 4–6 days ahead (use as a guide); rough = 7 or more days ahead (an early heads-up only). Forecasts get less exact the further ahead they look.</p>`;
}

function extraMaps(doc, imgs) {
  const rs = doc.road_spec;
  if (!rs?.maps?.length) return "";
  const cov = rs.coverage || {};
  const pct = (v) => (cov.total_km ? `${Math.round((100 * v) / cov.total_km)}%` : "");
  const notes = {
    roads: `<b>How accurate is this map?</b> Each road point gets the forecast of the 25 km square it lies in, so a valley road can get less snow or rain than shown and a high pass more. Road levels follow road-weather studies and how Pakistan's passes are normally managed. Roads come from NCOP's national highway and motorway map (${km(cov.total_km || 0)}); stretch names use the nearest NCOP village or town (${Math.round(100 * (cov.named_share || 0))}% of road points have one within 5 km).`,
    landslide: `<b>How accurate is this map?</b> ${km(cov.ls_pilot_km || 0)} of road (${pct(cov.ls_pilot_km || 0)}) uses NCOP's detailed landslide model (the most exact). ${km(cov.ls_settlement_km || 0)} (${pct(cov.ls_settlement_km || 0)}) uses NCOP's landslide rating of the villages within 2 km of the road. ${km(cov.ls_slope_km || 0)} (${pct(cov.ls_slope_km || 0)}) has neither and uses only the steepness of the ground (satellite height data, about 90 m detail), so treat it as a rough guide. It does not show past slides or the state of retaining walls.`,
    avalanche: `<b>How accurate is this map?</b> ${km(cov.av_ground_km || 0)} of national road lies next to snow-slide ground. ${km(cov.av_pilot_km || 0)} is checked with NCOP's detailed snow-slide model; the rest uses NCOP's snow-slide rules on satellite height data (about 90 m detail): steep 25–50° slopes covering at least a fifth of the land within 1 km of the road, reaching 2,500 m. Real snow-slide paths need a site survey; use this map to choose where to look first.`,
  };
  const ah = doc.area_hazard || {}, chk = ah.check || {}, sc = doc.snow_cover || {};
  const mFrom = sc.modis_date ? new Date(`${sc.modis_date}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "long", timeZone: "UTC" }) : "";
  const mTo = sc.modis_to ? new Date(`${sc.modis_to}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }) : "";
  Object.assign(notes, {
    landslide_area: `<b>How accurate is this map?</b> Slopes come from satellite height data (SRTM, 90 m) averaged over squares of about ${ah.cell_km || 1.7} km; the rain comes from the forecast's 25 km squares; the rule is NCOP's own landslide warning rule. We checked the slope colours against NCOP's own landslide rating of villages: of the ${count(chk.villages_high || 0, "village", "villages")} NCOP rates as high landslide danger, <b>${chk.high_in_medium_or_high ?? "–"}%</b> are on ground this map shows as sliding easily or somewhat easily; of the ${count(chk.villages_none || 0, "village", "villages")} NCOP rates as having no landslide danger, only <b>${chk.none_in_high ?? "–"}%</b> are on ground shown as sliding easily. So the map rarely raises false alarms but misses about half of the known landslide villages — the brown dots show NCOP's high-rated villages so they are not missed. For exact places use NCOP's detailed landslide tool.`,
    avalanche_area: `<b>How accurate is this map?</b> Snow-slide ground follows NCOP's snow-slide rules on satellite height data (SRTM, 90 m): steep 25–50° slopes on at least a fifth of a square of about ${ah.cell_km || 1.7} km, with ground at 2,500 m or more. The new snow comes from the forecast's 25 km squares and the danger amounts from European avalanche warning services. NCOP has no record of past snow slides to check this map against, so use it to decide where to look and warn first, not as a certainty.`,
    snowcover: `<b>How accurate is this map?</b> Snow already on the ground comes from NASA's MODIS satellite (500 m detail), the clearest picture over 8 days (${esc(mFrom)} to ${esc(mTo)}); thick cloud can hide snow, and snow that fell after that is not in it. New snow is the forecast's total for the whole period (25 km squares); it does not take melting, wind or snow sliding off slopes into account.`,
  });
  const titles = { roads: "Roads: the worst each road gets during this forecast", landslide: "Where landslides can hit the road", avalanche: "Where snow slides (avalanches) can reach the road",
    landslide_area: "Landslide chance where the rain falls (not only on roads)", avalanche_area: "Snow-slide (avalanche) chance in the mountains (not only on roads)",
    snowcover: "Snow on the ground: now, and new snow from this forecast" };
  return rs.maps.map((nm) => {
    const src = imgs.get(`map:${nm}`);
    return `<div class="mapblock"><h4>${esc(titles[nm])}</h4>${src ? picture(src, titles[nm]) : `<p class="note">This map could not be made.</p>`}<p class="note">${notes[nm]}</p></div>`;
  }).join("");
}

// imgs values are a URL string or {src, w, h}; the size lets Word lay the picture out to fit one page.
function picture(img, alt) {
  if (!img) return "";
  const src = typeof img === "string" ? img : img.src;
  let size = "";
  if (typeof img === "object" && img.w && img.h) {
    const maxW = 1000, maxH = 520;                       // px at 96 dpi: ~265 x 138 mm
    const k = Math.min(maxW / img.w, maxH / img.h, 1);
    size = ` width="${Math.round(img.w * k)}" height="${Math.round(img.h * k)}"`;
  }
  return `<img src="${src}"${size} alt="${esc(alt)}">`;
}

function mapsSection(doc, A, imgs) {
  return `${A.mapFrames.map((fr, k) => {
    const src = imgs.get(fr.fi);
    const cap = A.hasLv && A.from != null
      ? `${count(fr.atOrAbove, "district", "districts")} with "${esc(lvName(doc, A.from).toLowerCase())}" or worse${fr.rec.level[fr.worst] ? ` · worst: ${esc(doc.districts[fr.worst].name)}${doc.spec.categories ? "" : ` (${esc(val(doc, A.valueOf(fr.rec, fr.worst)))})`}` : ""} · ${esc(people(fr.exposed.population))} in these areas`
      : `highest: ${esc(doc.districts[fr.worst].name)}`;
    return `<div class="mapblock${k === 0 ? " first" : ""}">${src ? picture(src, `Map for ${when(fr.f)}`) : `<p class="note">The map for this day could not be made.</p>`}
      <div class="cap"><b>${esc(dayName(fr.f.date))}</b>${fr.f.time && doc.frames.filter((x) => x.date === fr.f.date).length > 1 ? ` — worst time of the day: ${esc(when(fr.f))}` : ""} · ${cap} · forecast: ${esc(trust(doc, fr.f)[0])}</div></div>`;
  }).join("")}${extraMaps(doc, imgs)}`;
}

function peopleSection(doc, A) {
  const { from, frames, districts } = A;
  const [one, many] = stepWord(doc);
  const cell = (k, v) => (ASSETS.find((a) => a[0] === k)[2] === "km" ? km(v) : Math.round(v || 0).toLocaleString("en-GB"));
  const head = `<tr><th class="l">Day</th><th>People</th>${ASSETS.map(([, l, u]) => `<th>${esc(l[0].toUpperCase() + l.slice(1))}${u === "km" ? " (km)" : " (number)"}</th>`).join("")}</tr>`;
  const rows = frames.map((fr) => `<tr><td class="l">${esc(when(fr.f, true))}</td><td>${esc(people(fr.exposed.population))}</td>${ASSETS.map(([k]) => `<td>${cell(k, fr.exposed[k])}</td>`).join("")}</tr>`).join("");
  const totals = `<tr><th class="l">In all of Pakistan (NCOP maps)</th><th>${esc(people(sum(doc.districts.map((d) => d.assets?.population || 0))))}</th>${ASSETS.map(([k]) => `<th>${cell(k, sum(doc.districts.map((d) => d.assets?.[k] || 0)))}</th>`).join("")}</tr>`;
  const top = districts.filter((d) => d.maxPeople > 0).sort((a, b) => b.maxPeople - a.maxPeople).slice(0, 25);
  const topRows = top.map((d) => `<tr><td class="l">${esc(d.name)}</td><td class="l">${esc(d.province)}</td><td>${chip(doc, d.peakLevel ?? 0, lvName(doc, d.peakLevel ?? 0))}</td>
    <td>${esc(dayName(doc.frames[d.pk].date))}</td><td>${count(d.nAt, one, many)}</td><td>${esc(people(d.maxPeople))}</td>
    <td>${d.assets.population ? `${Math.round((100 * d.maxPeople) / d.assets.population)}% of the district's people` : "—"}</td>
    <td>${km(d.expPeak.highways_km)}</td><td>${count(d.expPeak.schools, "school", "schools")}</td><td>${count(d.expPeak.health, "centre", "centres")}</td><td>${count(d.expPeak.settlements, "place", "places")}</td></tr>`).join("");
  return `<p class="note">Counted only where "${esc(lvName(doc, from).toLowerCase())}" or worse is forecast — not the whole district. People: GPW population map (2020). Places: NCOP's own maps.</p>
    <h3>Each ${one}</h3><table class="t"><thead>${head}</thead><tbody>${rows}${totals}</tbody></table>
    <h3>Districts with the most people affected</h3>
    ${top.length ? `<table class="t"><thead><tr><th class="l">District</th><th class="l">Province</th><th>Worst</th><th>Worst day</th><th>${many[0].toUpperCase() + many.slice(1)} with "${esc(lvName(doc, from).toLowerCase())}" or worse</th><th>People (most on one ${one})</th><th>Share of district</th><th>Highways</th><th>Schools</th><th>Health centres</th><th>Villages and towns</th></tr></thead><tbody>${topRows}</tbody></table>`
      : `<p class="note">No people live where "${esc(lvName(doc, from).toLowerCase())}" or worse is forecast.</p>`}`;
}

function adviceSection(doc, A) {
  const groups = Object.entries(A.P.advice || {});
  if (!groups.length) return "";
  return `<table class="t advice">${groups.map(([who, items]) => `<tr><td class="who">${esc(who)}</td><td><ul>${items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></td></tr>`).join("")}</table>
    <p class="note">Emergency numbers: Rescue 1122 · Motorway Police 130. Always follow official warnings from PMD, NDMA and your PDMA.</p>`;
}

function districtSection(doc, A) {
  const { hasLv, provinces } = A;
  const heads = doc.frames.map((f) => {
    const t = f.time ? new Date(f.time) : new Date(`${f.date}T00:00:00Z`);
    return `<th class="m">${t.toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: f.time ? "Asia/Karachi" : "UTC" })}${f.time ? `<br>${t.toLocaleTimeString("en-GB", { hour: "numeric", hour12: true, timeZone: "Asia/Karachi" })}` : ""}</th>`;
  }).join("");
  const cellText = (d, k) => {
    if (doc.spec.categories) {
      const top = Object.entries(d.shares[k] || {}).sort((a, b) => b[1] - a[1])[0];
      return top ? `${esc((doc.spec.categories[Number(top[0]) - 1] || "").split(" ")[0])} ${top[1]}%` : "";
    }
    const v = d.vals[k];
    if (v == null || ((doc.key === "ecmwf_snowfall" || doc.key === "ecmwf_total_precip") && v < 0.5)) return "";
    return esc(val(doc, v));
  };
  const quiet = [];
  const blocks = provinces.map((p) => {
    const active = p.rows.filter((d) => d.active);
    if (!active.length) { quiet.push(`${esc(p.name)} (${count(p.rows.length, "district", "districts")})`); return ""; }
    const none = p.rows.filter((d) => !d.active).map((d) => esc(d.name));
    const rows = active.map((d) => `<tr><td class="l">${esc(d.name)}</td>${d.vals.map((_, k) => {
      const lv = d.lvls[k];
      const col = hasLv && lv > 0 ? doc.spec.colors[lv] : "#ffffff";
      return `<td class="m" style="background:${col};color:${textOn(col)}">${cellText(d, k)}</td>`;
    }).join("")}<td>${hasLv ? chip(doc, d.peakLevel ?? 0, doc.spec.categories ? lvName(doc, d.peakLevel ?? 0) : val(doc, d.peak)) : `${val(doc, Math.min(...d.vals.filter((v) => v != null)))} to ${val(doc, d.peak)}`}</td>
      ${A.from != null ? `<td>${d.maxPeople ? esc(people(d.maxPeople)) : "—"}</td>` : ""}</tr>`).join("");
    return `<div class="flow"><div class="prov">${esc(p.name)} <span class="sub">· ${count(active.length, "district", "districts")} affected of ${p.rows.length}</span></div>
      <table class="t mx"><thead><tr><th class="l">District</th>${heads}<th style="width:72pt">${hasLv ? "Worst" : "Range"}</th>${A.from != null ? '<th style="width:72pt">People affected (most)</th>' : ""}</tr></thead><tbody>${rows}</tbody></table>
      ${none.length ? `<p class="note">Nothing expected in: ${none.join(", ")}.</p>` : ""}</div>`;
  }).join("");
  return `<p class="lead">${hasLv ? "Only districts where something happens are listed. Each number is the district average with its unit; the colour shows the level." : "Each number is the district average with its unit."}</p>
    ${quiet.length ? `<p class="note"><b>Nothing expected anywhere in:</b> ${quiet.join(", ")}.</p>` : ""}${blocks}`;
}

function methodSection(doc, A) {
  const spec = doc.spec;
  const lv = spec.bounds ? `<table class="t" style="width:auto"><thead><tr><th class="l">Level</th><th>Amount</th></tr></thead><tbody>${spec.labels.map((_, k) => `<tr><td class="l">${chip(doc, k, lvName(doc, k))}</td><td>${esc(levelRange(doc.key, k, spec)) || "—"}</td></tr>`).join("")}</tbody></table>` : "";
  return `${lv}<ul>
    <li><b>Where the forecast comes from:</b> ECMWF, the European weather centre — its free forecast (about 25 km detail), the newest one available (${esc(doc.source || "")}). NCOP gets it through Google Earth Engine.</li>
    <li><b>District numbers:</b> the forecast is laid over each district's real border (NCOP's district map) and averaged over the district's land. "Highest" is the highest forecast point touching the district.</li>
    ${spec.bounds ? "<li><b>District colour:</b> the highest level that covers at least one tenth of the district's land, so one small corner does not colour the whole district.</li>" : ""}
    ${A.from != null ? "<li><b>People and places:</b> people from the GPW population map (2020, about 1 km detail); schools, health centres, villages and towns, roads, airports, railway stations and seaports from NCOP's own maps. Only those inside the affected area are counted.</li>" : ""}
    ${doc.road_spec ? `<li><b>Roads:</b> NCOP's national highway and motorway map, checked every ${Math.round(doc.road_spec.step_km * 1000)} m. Road levels follow road-weather studies (US Federal Highway Administration) and how Pakistan's high passes are normally managed. The landslide rule is NCOP's own (from Himalayan landslide studies); the snow-slide rule follows European avalanche warning services. Sources: ${(doc.road_spec.sources || []).map((x) => esc(x.split(" — ")[0])).join("; ")}.</li>` : ""}
    <li><b>Maps:</b> the same pictures as the NCOP map layer, with shaded mountains, district (thin), province (dark) and country (bold) borders, cities and high passes.</li>
    <li><b>How sure:</b> forecasts are most exact for the next 3 days; 4–6 days ahead use them as a guide; 7 or more days ahead only as an early heads-up. The "How sure" column in the day-by-day table marks this.</li>
    <li><b>Please note:</b> this is one computer forecast. Its 25 km squares smooth out mountain valleys and peaks, so the real amount in one place can be higher or lower. Always check official warnings from PMD, NDMA and your PDMA.</li>
  </ul>`;
}

export function buildEcmwfReportHtml(doc, imgs) {
  const A = analyse(doc);
  const P = A.P;
  let n = 0;
  // newPage: the break sits on the heading itself (an empty break element at the top of a fresh page
  // would force a second, blank page)
  const sec = (t, newPage = false) => `<h2${newPage ? ' class="newpage"' : ""}><span class="num">${++n}</span> ${t}</h2>`;
  const first = doc.frames[0], last = doc.frames[doc.frames.length - 1];
  const issued = new Date().toLocaleString("en-GB", { day: "numeric", month: "long", year: "numeric", hour: "numeric", minute: "2-digit", hour12: true });
  const isRoad = !!doc.road_spec;
  return `<!doctype html><html xmlns:o="urn:schemas-microsoft-com:office:office" xmlns:w="urn:schemas-microsoft-com:office:word"><head><meta charset="utf-8">
  <title>NCOP ${esc(P.title || doc.label)}</title><style>${CSS}</style></head><body><div class="WordSection1">
  <div class="cover"><div class="kicker">National Common Operating Picture · weather forecast report</div>
    <h1>${esc(P.title || doc.label)} for every district of Pakistan</h1>
    <div class="meta"><b>${esc(dayName(first.date))} to ${esc(dayName(last.date))}</b> · made ${esc(issued)} · forecast by ECMWF (the European weather centre)</div></div>
  ${heroTiles(doc, A)}
  ${sec("The short version")}
  <div class="expect">${shortVersion(doc, A).map((p) => `<p>${p}</p>`).join("")}</div>
  ${sec(stepWord(doc)[0] === "day" ? "Day by day" : "Time by time")}
  ${dayTable(doc, A)}
  ${sec("Maps", true)}
  <p class="lead">One map for each day${first.time ? " — the worst time of that day" : ""}. ${isRoad ? "National roads are coloured by what the weather does to them." : "Grey dotted lines are national highways and motorways."}${doc.road_spec?.maps?.length ? " After the daily maps: the worst each road gets over the whole forecast, and where landslides or snow slides can reach the roads." : ""}</p>
  ${mapsSection(doc, A, imgs)}
  ${isRoad ? `${sec("Roads: what will be blocked, and where", true)}${roadsSection(doc, A)}` : ""}
  ${doc.area_hazard?.per_frame?.length ? `${sec(doc.area_hazard.kind === "landslide" ? "Landslide chance across the mountains" : "Snow slides (avalanches) and snow cover across the mountains", true)}${areaSection(doc, A)}` : ""}
  ${isRoad && doc.road_list && doc.key !== "ecmwf_precip_type" ? `${sec(doc.key === "ecmwf_snowfall" ? "Roads where snow slides (avalanches) and landslides can happen" : "Roads where landslides can happen", true)}${slopeSection(doc)}` : ""}
  ${A.from != null ? `${sec("People and places affected", true)}${peopleSection(doc, A)}` : ""}
  ${Object.keys(P.advice || {}).length ? `${sec("What to do")}${adviceSection(doc, A)}` : ""}
  ${sec("District by district", true)}
  ${districtSection(doc, A)}
  ${sec("What the words mean, and where the numbers come from", true)}
  ${methodSection(doc, A)}
  <div class="foot">NCOP · National Common Operating Picture · ${esc(P.title || doc.label)} · made automatically from the newest ECMWF forecast.</div>
  </div></body></html>`;
}

// ------------------------------------------------------------- output
function blobToB64(blob) {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",")[1]);
    r.onerror = () => reject(r.error);
    r.readAsDataURL(blob);
  });
}

async function withSize(blob) {
  let w = 0, h = 0;
  try {
    const bmp = await createImageBitmap(blob);
    w = bmp.width; h = bmp.height;
    bmp.close?.();
  } catch { /* size unknown: Word gets the picture at its natural size */ }
  return { b64: await blobToB64(blob), w, h };
}

async function loadMaps(key, frameIdx, extra = []) {
  const out = new Map();
  await Promise.all(extra.map(async (nm) => {
    try {
      const r = await fetch(`${API}${key}/map/${nm}.png`, { credentials: "same-origin" });
      if (r.ok) out.set(`map:${nm}`, await withSize(await r.blob()));
    } catch { /* left out; the report says so */ }
  }));
  for (let i = 0; i < frameIdx.length; i += 3) {                // a few at a time
    await Promise.all(frameIdx.slice(i, i + 3).map(async (fi) => {
      try {
        const r = await fetch(`${API}${key}/snapshot/${fi}.png`, { credentials: "same-origin" });
        if (r.ok) out.set(fi, await withSize(await r.blob()));
      } catch { /* map left out; the caption says so */ }
    }));
  }
  return out;
}

function b64utf8(s) {
  const bytes = new TextEncoder().encode(s);
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}
const wrap76 = (b64) => b64.replace(/.{76}/g, "$&\r\n");

function wordMhtml(html, maps) {
  const B = "----=_NCOP_ECMWF_PART";
  let out = `MIME-Version: 1.0\r\nContent-Type: multipart/related; boundary="${B}"; type="text/html"\r\n\r\n`;
  out += `--${B}\r\nContent-Type: text/html; charset="utf-8"\r\nContent-Transfer-Encoding: base64\r\nContent-Location: file:///C:/ncop-ecmwf/report.htm\r\n\r\n${wrap76(b64utf8(html))}\r\n`;
  for (const [fi, { b64 }] of maps) out += `--${B}\r\nContent-Type: image/png\r\nContent-Transfer-Encoding: base64\r\nContent-Location: file:///C:/ncop-ecmwf/map${String(fi).replace(/[^A-Za-z0-9]/g, "_")}.png\r\n\r\n${wrap76(b64)}\r\n`;
  return `${out}--${B}--\r\n`;
}

function download(content, type, filename, bom = true) {
  const url = URL.createObjectURL(new Blob([bom ? "\ufeff" + content : content], { type }));
  const a = document.createElement("a");
  a.href = url; a.download = filename; a.rel = "noopener"; a.style.display = "none";
  document.body.appendChild(a);
  a.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window }));
  setTimeout(() => { URL.revokeObjectURL(url); a.remove(); }, 400);
}

function printHtml(html, win) {
  if (win && !win.closed) {
    win.document.open(); win.document.write(html); win.document.close();
    const go = () => { try { win.focus(); win.print(); } catch { /* closed */ } };
    if (win.document.readyState === "complete") setTimeout(go, 400); else win.addEventListener("load", () => setTimeout(go, 400), { once: true });
    return;
  }
  const frame = document.createElement("iframe");
  Object.assign(frame.style, { position: "fixed", left: "-10000px", top: "-10000px", width: "0", height: "0" });
  document.body.appendChild(frame);
  const d = frame.contentDocument || frame.contentWindow.document;
  d.open(); d.write(html); d.close();
  setTimeout(() => { try { frame.contentWindow.focus(); frame.contentWindow.print(); } catch { /* ignore */ } setTimeout(() => frame.remove(), 1500); }, 600);
}

export function buildEcmwfReportCsv(doc) {
  const A = analyse(doc);
  const q = (s) => `"${String(s ?? "").replace(/"/g, '""')}"`;
  const unit = doc.key === "ecmwf_snowfall" ? "cm_new_snow" : doc.key === "ecmwf_total_precip" ? "mm_rain"
    : doc.key === "ecmwf_cyclone" ? "km_per_h" : ["heat_index_fc", "ecmwf_temperature_850hPa"].includes(doc.key) ? "deg_c" : "severity";
  const head = ["province", "division", "district", "frame", "valid_utc", `district_average_${unit}`, `highest_point_${unit}`,
    ...(A.hasLv ? ["level_number", "level_name"] : []), ...(A.spec.categories ? ["types_percent_of_district"] : []),
    ...(A.from != null ? ["percent_of_district_at_level_or_worse", "people_affected", ...ASSETS.map(([k, , u]) => `${k.replace(/_km$/, "")}_affected_${u === "km" ? "km" : "count"}`)] : [])];
  const lines = [head.join(",")];
  A.districts.slice().sort((a, b) => a.province.localeCompare(b.province) || a.name.localeCompare(b.name)).forEach((d) => {
    doc.frames.forEach((f, fi) => {
      const r = doc.records[fi], i = d.i;
      const row = [q(d.province), q(d.division), q(d.name), fi + 1, q(f.time || f.date), r.mean[i] ?? "", r.max[i] ?? ""];
      if (A.hasLv) row.push(r.level?.[i] ?? "", q(levelName(doc.key, r.level?.[i] ?? 0, doc.spec)));
      if (A.spec.categories) row.push(q(Object.entries(r.shares?.[i] || {}).map(([k, p]) => `${A.spec.categories[Number(k) - 1]} ${p}%`).join("; ")));
      if (A.from != null) row.push(r.area_pct?.[i] ?? "", r.exposed?.population?.[i] ?? 0, ...ASSETS.map(([k]) => r.exposed?.[k]?.[i] ?? 0));
      lines.push(row.join(","));
    });
  });
  if (doc.road_spec && doc.road_list) {
    lines.push("", ["road", "road_name", "frame", "valid_utc", ...doc.road_spec.labels.map((_, k) => `km_${roadLevelName(doc.key, k, doc.road_spec).replace(/[^A-Za-z0-9]+/g, "_").toLowerCase()}`),
      `highest_on_road_${unit}`, "km_above_2000m", "km_landslide_chance_high", "km_landslide_chance_possible", "km_snow_slide_chance_high", "km_snow_slide_chance_possible",
      "rain_as_share_of_landslide_threshold", "longest_stretches", "districts"].join(","));
    doc.frames.forEach((f, fi) => {
      Object.entries(doc.records[fi].road_impact?.roads || {}).forEach(([i, r]) => {
        const rd = doc.road_list[Number(i)];
        lines.push([q(rd.code), q(rd.name), fi + 1, q(f.time || f.date), ...r.km, r.max ?? "", r.km_high ?? 0, r.km_ls_warning ?? 0, r.km_ls_watch ?? 0,
          r.km_av_warning ?? 0, r.km_av_watch ?? 0, r.id_ratio ?? "", q((r.stretches || []).map((s) => `${s.km} km ${s.from || ""}–${s.to || ""} (max ${s.max}, ${s.elev_max} m)`).join("; ")),
          q((r.where || []).join("; "))].join(","));
      });
    });
  }
  return lines.join("\r\n");
}

/** Export the district forecast report of an ECMWF layer. format: "word" | "pdf" | "csv". */
export async function exportEcmwfReport(key, format) {
  let win = null;
  if (format === "pdf") {                     // open inside the click's user activation, before any await
    win = window.open("", "_blank", "width=1150,height=820");
    if (win) win.document.write(`<p style="font:14px Segoe UI,Arial;padding:24px">Preparing the report and maps…</p>`);
  }
  try {
    const doc = await loadDistrictReportDoc(key);
    const name = `ncop-${(PLAIN[key]?.title || key).toLowerCase().replace(/[^a-z0-9]+/g, "-")}-${String(doc.run || "").replace(/[^0-9]/g, "").slice(0, 10)}`;
    if (format === "csv") { download(buildEcmwfReportCsv(doc), "text/csv;charset=utf-8", `${name}.csv`); return; }
    const A = analyse(doc);
    const maps = await loadMaps(key, A.mapFrames.map((f) => f.fi), doc.road_spec?.maps || []);
    if (format === "word") {
      const html = buildEcmwfReportHtml(doc, new Map([...maps].map(([fi, m]) => [fi, { src: `file:///C:/ncop-ecmwf/map${String(fi).replace(/[^A-Za-z0-9]/g, "_")}.png`, w: m.w, h: m.h }])));
      download(wordMhtml(html, maps), "application/msword", `${name}.doc`, false);
    } else {
      printHtml(buildEcmwfReportHtml(doc, new Map([...maps].map(([fi, m]) => [fi, { src: `data:image/png;base64,${m.b64}`, w: m.w, h: m.h }]))), win);
    }
  } catch (e) {
    if (win && !win.closed) win.close();
    throw e;
  }
}

// Shared with the Decision Board daily brief (decision-board-brief.js): same page style and file output.
export { CSS as REPORT_CSS, download, printHtml, wordMhtml, withSize };
