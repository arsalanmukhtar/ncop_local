// board-reports.js
// The three NDMA-shaped products, built from the Decision Board document already in the browser.
//
//   advisory  - "Advisory".              NDMA weather-advisory letter format. EVERY hazard.
//   weekly    - "Weekly weather report". NEOC Weekly Weather Watch. Meteorological parameters only.
//   alert     - "Alert report".          NDMA DEW one-pager. ONE hazard, one region, one window.
//
// Three rules hold all of this together, and they are the reason a new hazard needs no code here:
//
//  1. Reports RENDER; they never decide a level. Every level, district, day, impact, action and
//     consequence is read from the board document. `doc.outlook.copy[h]` already carries
//     impact-by-level, action, the hazard chain and the known gap for all eighteen hazards, so
//     the advisory and the alert sheet speak about drought or air pollution in exactly the way
//     they speak about snow, with no per-hazard template.
//  2. Nothing is said that the maps do not show. The weekly report's rainfall sentences are built
//     from the same per-district daily means the board grades, gated at the legend's own first
//     class - so a province cannot read "dry" beside a panel that is coloured, nor be named on a
//     day the panel leaves blank.
//  3. No product prints a window longer than the hazard may speak for. WMO-No. 485 (Manual on the
//     GDPFS, Appendix I-4); the board already measures the cap per hazard in
//     `doc.horizon.per_hazard`.
//
// Standards followed, and why each one is here:
//   OASIS Common Alerting Protocol v1.2  - headline / description / instruction, plus area, onset,
//     expires, severity and certainty. The alert sheet is a CAP record rendered as a page, so
//     machine distribution later is a rendering choice rather than a rewrite.
//   WMO-No. 1150, Guidelines on Multi-hazard Impact-based Forecast and Warning Services (Part I
//     2015, Part II 2021) - say what the weather will DO, not only what it will be.
//   Sutton, J. (2026), Content Mapping: An Experimental Analysis of Missing Message Content,
//     J. Contingencies and Crisis Management, DOI 10.1111/1468-5973.70213 - hazard IMPACT moves
//     understanding, belief and protective action more than the hazard name or the guidance does,
//     so impact gets the most room and comes before the advice.
//   Mileti, D. & Sorensen, J. (1990), ORNL-6609 - a warning must carry SOURCE, HAZARD, LOCATION,
//     TIME and GUIDANCE. Every product here carries all five; `missingFive()` checks it.
//   Mastrandrea et al. (2010), IPCC Guidance Note on Consistent Treatment of Uncertainties -
//     calibrated likelihood words, so "likely" always means the same thing.
//   WMO-No. 306 / standard forecast usage - "isolated", "scattered" and "widespread" are AREAL
//     coverage terms, measured against district AREA (doc.districts[].area_km2), never by counting
//     districts, which would weight Islamabad the same as Chagai.
//
// Page style and file output are shared with the ECMWF district reports and the board's daily
// brief (ecmwf-report-export.js): same A4 CSS, same print-to-PDF, same Word packaging.

import { REPORT_CSS, download, printHtml, wordMhtml, withSize } from "./ecmwf-report-export.js";
// The letterhead logo, bundled like every other NCOP asset so the print window and the Word
// package both resolve it. The Government of Pakistan state emblem is NOT in the repository;
// its slot is left marked rather than filled from an outside source.
import ndmaLogo from "@assets/images/bg_images/ndma-logo.png";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ------------------------------------------------------------------ calibrated language */

// IPCC's bands, in the words NDMA's readers use. "More likely than not" is the IPCC wording for
// 0.55-0.75; a double negative is read twice and sometimes backwards, so these sheets say "more
// likely". The band is unchanged - better than even, short of likely.
const LIKELY = [[0.90, "very likely"], [0.75, "likely"], [0.55, "more likely"], [0.40, "an even chance"], [0, "possible, but uncertain"]];
export function likely(c) {
  if (c == null) return "not scored";
  return (LIKELY.find(([lo]) => c >= lo) || LIKELY[LIKELY.length - 1])[1];
}

// Areal coverage, measured as area. Standard forecast usage: isolated under a quarter, scattered
// a quarter to just over a half, widespread beyond that.
const COVER = [[0.25, "isolated"], [0.55, "scattered"], [1.01, "widespread"]];
export const coverage = (frac) => (COVER.find(([lim]) => frac < lim) || COVER[2])[1];

/** "A, B and C" - never "B and C and 13 more": the counts are gone from these products. */
function listed(xs, last = "and") {
  const a = [...xs];
  if (!a.length) return "";
  if (a.length === 1) return a[0];
  return `${a.slice(0, -1).join(", ")} ${last} ${a[a.length - 1]}`;
}
/** The serial comma the bulletins use: "rainfall, thunderstorm, and windstorm". */
function oxford(xs) {
  const a = [...xs];
  if (a.length < 3) return a.join(" and ");
  return `${a.slice(0, -1).join(", ")}, and ${a[a.length - 1]}`;
}
/** The bulletin's own way of saying a list is indicative. It replaces every count. */
const surrounds = (names, keep) => `${names.slice(0, keep).join(", ")} and surrounding areas`;

function people(n) {
  if (n == null) return "–";
  if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)} million`;
  if (n >= 1e3) return `${Math.round(n / 1e3).toLocaleString("en-GB")} thousand`;
  return String(Math.round(n));
}

/* ------------------------------------------------------------------ dates */

const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const MONTH = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const d8 = (iso) => new Date(`${iso}T00:00:00`);
export const ordinal = (n) => `${n}${[, "st", "nd", "rd"][(n % 100 >> 3) ^ 1 && n % 10] || "th"}`;
export const longDate = (iso) => { const d = d8(iso); return `${ordinal(d.getDate())} ${MONTH[d.getMonth()]} ${d.getFullYear()}`; };

/**
 * Dates, not a tally. Consecutive days collapse into a run and the month is written once:
 * "Wed 16, Fri 18-Sun 20 Dec". A reader plans against a date; "4 of 6 days" cannot be planned
 * against at all.
 */
export function dayRuns(dayNums, dateByDay) {
  const xs = [...dayNums].filter((d) => dateByDay[d]).sort((a, b) => a - b);
  if (!xs.length) return "";
  const runs = [[xs[0]]];
  for (const d of xs.slice(1)) {
    if (d === runs[runs.length - 1][runs[runs.length - 1].length - 1] + 1) runs[runs.length - 1].push(d);
    else runs.push([d]);
  }
  const months = new Set(xs.map((d) => d8(dateByDay[d]).getMonth()));
  const one = months.size === 1;
  const lab = (d) => { const x = d8(dateByDay[d]); return `${DOW[x.getDay()]} ${x.getDate()}${one ? "" : ` ${MON[x.getMonth()]}`}`; };
  const parts = runs.map((r) => (r.length === 1 ? lab(r[0]) : `${lab(r[0])}–${lab(r[r.length - 1])}`));
  return parts.join(", ") + (one ? ` ${MON[d8(dateByDay[xs[xs.length - 1]]).getMonth()]}` : "");
}

/* ------------------------------------------------------------------ reading the board */

/** The hazard's own horizon. No product may print a window longer than this (WMO-No. 485). */
export const horizonFor = (doc, h) => (doc.horizon?.per_hazard?.[h] ?? doc.horizon?.default ?? 6);

/** The days of the board's outlook this product may use for one hazard. */
export function daysFor(doc, h, limit) {
  const cap = Math.min(horizonFor(doc, h), limit == null ? 99 : limit);
  return (doc.outlook?.days || []).filter((d) => d.day <= cap);
}

/**
 * Roll the outlook up for one region: every hazard, with its worst level, its districts, the days
 * it speaks for, its confidences and the consequences the board already attached to it.
 *
 * `provinces` is a Set of province names, or null for the whole country. Nothing is computed here
 * that the board has not already decided - this only gathers.
 */
// Lanes these products never carry. The board's PMD row is a re-publication of a warning someone
// else issued; an NDMA product states the weather and the hazard, not who else has warned about
// it, and attributing our own sentences to PMD would misstate where they came from. Excluded here,
// at the reader, so all three products inherit it and none can drift.
export const NOT_REPORTED = new Set(["pmd"]);

export function rollUp(doc, days, provinces) {
  const byh = new Map();
  for (const d of days) {
    for (const r of d.recs || []) {
      if (NOT_REPORTED.has(r.h)) continue;
      for (const w of r.where || []) {
        if (provinces && !provinces.has(w.p)) continue;
        let s = byh.get(r.h);
        if (!s) byh.set(r.h, (s = { h: r.h, lvl: 0, d: new Set(), days: new Set(), conf: [], src: r.src, people: 0, eg: null, sit: [] }));
        s.lvl = Math.max(s.lvl, r.lvl);
        (w.d || []).forEach((n) => s.d.add(n));
        s.days.add(d.day);
        if (r.conf != null) s.conf.push(r.conf);
        if (r.people) s.people = Math.max(s.people, r.people);
        if (!s.eg && r.eg) s.eg = r.eg;
        for (const t of r.sit || []) if (!s.sit.some((x) => x.what === t.what)) s.sit.push(t);
      }
    }
  }
  return byh;
}

const meanConf = (xs) => (xs.length ? Math.round((xs.reduce((a, b) => a + b, 0) / xs.length) * 100) / 100 : null);

/**
 * Which hazard leads a report. Worst level first, then the board's OWN reporting precedence
 * (`doc.outlook.hazard_order`: fast-onset lanes first, the slow background lanes last).
 *
 * Level alone is not enough. Fire danger is scored as the cell's own monthly percentile, so a dry
 * December reads "Severe" - true, and not what a national advisory should open on while cold and
 * fog are at the same level. Using the board's order rather than a list invented here keeps the
 * judgement where the board already made it, and a new hazard inherits its place automatically.
 */
export function leadOrder(doc) {
  const ord = doc.outlook?.hazard_order || [];
  return (a, b) => (b.lvl - a.lvl)
    || ((ord.indexOf(a.h) + 1 || 99) - (ord.indexOf(b.h) + 1 || 99))
    || (b.d.size - a.d.size);
}

/** Area share of the region a hazard covers - the areal coverage word's only honest basis. */
export function areaShare(doc, names, regionDistricts) {
  const area = new Map(doc.districts.map((d) => [d.name, d.area_km2 || 0]));
  const tot = regionDistricts.reduce((s, d) => s + (d.area_km2 || 0), 0) || 1;
  return [...names].reduce((s, n) => s + (area.get(n) || 0), 0) / tot;
}

/** The districts of a region, in board order. `provinces` null means the whole country. */
export const regionOf = (doc, provinces) => doc.districts.filter((d) => !provinces || provinces.has(d.province));

/**
 * Mileti & Sorensen's five contents. A product that is missing one of these is a worse warning
 * than a short one, so every builder runs this and prints the result rather than hiding it.
 */
export function missingFive({ source, hazard, location, time, guidance }) {
  const miss = [];
  if (!source) miss.push("SOURCE");
  if (!hazard) miss.push("HAZARD");
  if (!location) miss.push("LOCATION");
  if (!time) miss.push("TIME");
  if (!guidance) miss.push("GUIDANCE");
  return miss;
}

/* ------------------------------------------------------------------ the weather subset */

// The Weekly Weather Report's remit, and only this. It is a WEATHER sheet: the parameters a
// meteorological bulletin states. Everything the weather BRINGS - landslides, snow slides,
// glacial-lake floods, fog - is an afterthought in one trailing sentence, and the lanes that are
// not weather at all (air, fire, food, drought) do not appear. The advisory carries those.
export const WX = ["rain", "snow", "heat", "cold", "wind", "storm"];
const FALLS = [["rain", "rainfall"], ["storm", "thunderstorm"], ["wind", "windstorm"]];
const DERIVED = [["landslide", "landslides in %s"], ["avalanche", "snow slides in %s"],
  ["glof", "glacial-lake outburst flooding in %s"], ["flood", "river flooding in %s"],
  ["coastal", "rough seas off %s"], ["fog", "dense fog over %s"]];
const WARMTH = { cold: ["cool", "cold", "severely cold"], heat: ["warm", "hot", "unusually hot"] };

// Pakistan's seasonal snow belongs to the Hindu Kush-Karakoram-Himalaya and to the Balochistan and
// Sulaiman highlands; the Indus plain and the delta have no snow record. A snow pixel over the
// plain is a model artefact, so a district is named for snow only where the board's own snow lane
// put it - which is the board's decision, not this file's.
//
// The rain gate is the LEGEND'S first class, 0.5 mm, which is the least rain the sheet can draw.
// Below it the panel stays blank, so a lower gate would put rain in the prose that the map beside
// it cannot show. Above it, every district the reader can see coloured is named. (WMO calls
// 0.1 mm a rain day and 1.0 mm a wet day; 0.5 mm sits between them and is what this sheet prints.)
export const WET_MM = 0.5;
// The board's own rule for calling a fall rain rather than snow, so the two can never disagree.
const MOSTLY_RAIN = (rain, snow) => snow < 0.2 * (rain + snow || 1);
// How hard it rains, on the board's own bands (district_reports.RAIN: 10 / 25 / 50 / 100 mm).
const RAIN_WORD = (mm) => (mm < 10 ? "light rainfall" : mm < 25 ? "rainfall" : "heavy rainfall");

export { listed, oxford, surrounds, people, esc, meanConf, FALLS, DERIVED, WARMTH, MOSTLY_RAIN, RAIN_WORD, REPORT_CSS, download, printHtml, wordMhtml, withSize };

/* ============================================================ the shared weather paragraph */

/**
 * One province, in the sentences the NEOC bulletin uses, with calibrated likelihood words in
 * place of its flat "is expected to". Shared by the weekly report and the advisory so the two
 * products can never contradict each other about the same week.
 *
 * `rain` is the measured field: { [date]: { [district]: { rain, snow } } }, district daily means
 * from the board's own ECMWF reading with snow taken out by the board's own rule. It is what
 * stops the prose drifting from the panels - see rule 2 at the top of this file.
 */
export function provinceWeather(doc, label, names, days, rain, { rich = false, keep = 14, budget = 620, hours = null } = {}) {
  const prov = new Set(names);
  const region = regionOf(doc, prov);
  const dset = new Set(region.map((d) => d.name));
  const byh = rollUp(doc, days, prov);
  const dateByDay = Object.fromEntries(days.map((d) => [d.day, d.date]));
  const hot = rich ? (t) => `<span class="red">${t}</span>` : (t) => t;
  const blu = rich ? (t) => `<span class="blue">${t}</span>` : (t) => t;

  // --- the measured rain, district by district and day by day
  const wetD = new Set(); const wetDays = new Set(); let wetMax = 0; let rainArea = 0;
  for (const d of days) {
    const mm = rain?.byDate?.[d.date];
    if (!mm) continue;
    const today = [];
    for (const n of dset) {
      const v = mm[n];
      if (!v || v.rain < WET_MM || !MOSTLY_RAIN(v.rain, v.snow)) continue;
      today.push(n); wetD.add(n); wetDays.add(d.day); wetMax = Math.max(wetMax, v.rain);
    }
    if (today.length) rainArea = Math.max(rainArea, areaShare(doc, today, region));
  }
  if (wetD.size) {
    const s = byh.get("rain") || { h: "rain", lvl: 0, d: new Set(), days: new Set(), conf: [], src: "ECMWF IFS", sit: [] };
    wetD.forEach((n) => s.d.add(n));
    wetDays.forEach((k) => s.days.add(k));
    // A sentence the board has no record for still carries a calibrated likelihood word rather
    // than a flat claim: single-model forecast confidence by lead, as the board scores it.
    if (!s.conf.length) s.conf = [...wetDays].map((k) => (k <= 2 ? 0.8 : 0.7));
    byh.set("rain", s);
  } else if (byh.has("rain") && rain?.byDate) {
    byh.delete("rain");                 // the board's lane without a wet district is not a rain day
  }

  // On an hour outlook a clause is timed to the THREE HOURS it is true for, not to the day it
  // falls in: "Tue 23 Dec 6am to Tue 23 Dec 6pm" rather than "Tue 23 Dec". The board's own
  // 3-hourly lanes answer this (see hourRanges), and when a hazard has no such lane - fog,
  // glacial-lake outburst flooding - the clause keeps its day label rather than being given an
  // hour that was never computed. Every calendar window keeps day labels throughout.
  const when = (hs) => {
    if (hours) {
      const pool = new Set(hs.flatMap((h) => [...byh.get(h).d]));
      const r = hours.range(hs, pool);
      if (r) return r;                                  // timed off the 3-hourly lanes
      // No sub-daily series for these - say which hours of the WINDOW their days occupy
      // rather than naming a day, which is what the operator already picked.
      const dates = [...new Set(hs.flatMap((h) => [...byh.get(h).days])
        .map((k) => dateByDay[k]).filter(Boolean))];
      const c = hours.clipDays(dates);
      if (c) return c;
    }
    return dayRuns(hs.reduce((a, h) => a.concat([...byh.get(h).days]), []), dateByDay);
  };
  // A sentence is only as certain as its least certain part, so the most cautious word across
  // the lanes it covers wins - never the average, which would round a doubtful lane up.
  const how = (hs) => likely(Math.min(...hs.map((h) => Math.min(...(byh.get(h).conf.length ? byh.get(h).conf : [0.6])))));
  const where = (hs, k, pool) => {
    const nm = [...(pool || new Set(hs.flatMap((h) => [...byh.get(h).d])))].sort();
    return surrounds(nm, k);
  };
  const cover = (h) => coverage(areaShare(doc, byh.get(h).d, region));

  const falls = FALLS.filter(([h]) => byh.has(h));
  const snow = byh.get("snow");
  const derived = DERIVED.filter(([h]) => byh.has(h)).sort((a, b) => byh.get(b[0]).lvl - byh.get(a[0]).lvl);
  const temps = ["cold", "heat"].filter((h) => byh.has(h)).map((h) => [h, byh.get(h)]);
  let tword = "settled";
  if (temps.length) {
    const [th, ts] = temps.sort((a, b) => (b[1].lvl - a[1].lvl) || (b[1].d.size - a[1].d.size))[0];
    tword = WARMTH[th][ts.lvl >= 4 ? 2 : ts.lvl >= 3 ? 1 : 0];
  }
  const subj = /^Punjab/.test(label) ? "The ICT region &amp; the Punjab province" : "The province";
  const rainWord = wetD.size ? RAIN_WORD(wetMax) : "rainfall";

  const build = (k, nd) => {
    const out = [];
    if (falls.length) {
      // Two parameters share one clause only when the coverage word, the DAYS and the DISTRICTS
      // are all the same. Merging on the coverage word alone put the wind's dates and districts
      // on the rain: a province was named for rain on a day its panel is completely dry.
      const grp = [];
      for (const [h, w0] of falls) {
        const word = h === "rain" ? rainWord : w0;
        const c = h === "rain" && wetD.size ? coverage(rainArea) : cover(h);
        const solo = word.includes(" ");           // "light rainfall and windstorm" reads as a light windstorm
        const key = `${c}|${[...byh.get(h).days].sort()}|${[...byh.get(h).d].sort()}`;
        const last = grp[grp.length - 1];
        if (last && last.key === key && !solo && !last.solo) { last.w.push(word); last.hs.push(h); }
        else grp.push({ key, c, w: [word], hs: [h], solo });
      }
      out.push(`${subj} is ${how(falls.map(([h]) => h))} to experience ${listed(grp.map((g) =>
        `${g.c} ${hot(oxford(g.w))} in districts including ${esc(where(g.hs, k))} (${blu(when(g.hs))})`))}.`);
    } else {
      out.push(`${subj} is expected to remain mainly ${tword} and dry.`);
    }
    if (snow) out.push(`${hot("Snowfall")} is ${how(["snow"])} over high-altitude regions of ${esc(where(["snow"], k))} (${blu(when(["snow"]))}).`);
    if (falls.length && temps.length) out.push(`Overall temperatures are expected to remain ${tword}.`);
    if (nd.length) {
      // "probability of X and probability of Y" - the word is repeated, so the second item is
      // read as a probability too and not as a statement of fact.
      out.push(`There is also a ${listed(nd.map(([h, tpl]) =>
        `probability of ${tpl.replace("%s", esc(where([h], 3)))} (${blu(when([h]))})`))}.`);
    }
    return out;
  };

  let k = keep; let nd = derived.slice(0, 2);
  let out = build(k, nd);
  // The afterthoughts go before any weather detail: this is a weather sheet.
  while (out.join(" ").length > budget && (k > 3 || nd.length > 1)) {
    if (k > 3) k -= 1; else nd = nd.slice(0, -1);
    out = build(k, nd);
  }
  return { html: out.join(" "), byh, region, dateByDay };
}

/** The lanes that are not weather, for the advisory: air, fire, food, drought and the rest. */
function standingLanes(doc, byh, limit = 4) {
  const rest = [...byh.values()].filter((s) => !WX.includes(s.h) && !DERIVED.some(([h]) => h === s.h))
    .sort(leadOrder(doc)).slice(0, limit);
  if (!rest.length) return "";
  return `<p class="also">Also standing: ${listed(rest.map((s) =>
    `${esc(doc.hazards[s.h] || s.h)} (<b>${esc(doc.ladder[s.lvl])}</b>, ${s.d.size} district${s.d.size === 1 ? "" : "s"})`))}.</p>`;
}

/* ============================================================ shared page chrome */

const SHEET_CSS = `
  .rpt { font-family:"Segoe UI",Arial,sans-serif; color:#111; }
  .rpt .wm { position:fixed; inset:0; display:flex; align-items:center; justify-content:center;
    pointer-events:none; z-index:9; }
  .rpt .wm span { transform:rotate(-24deg); font:800 34pt/1 "Segoe UI",Arial; color:rgba(190,30,45,.11);
    letter-spacing:2px; white-space:nowrap; }
  .rpt h1.t { font-size:15pt; margin:0 0 6pt; letter-spacing:.2px; }
  .rpt .pills { display:flex; gap:6pt; margin:0 0 8pt; }
  .rpt .pill { flex:1; border:1px solid #c9d2de; border-radius:3pt; padding:3pt 6pt; }
  .rpt .pill .k { font-size:7pt; text-transform:uppercase; letter-spacing:.6px; color:#5a6475; }
  .rpt .pill .v { font-size:10pt; font-weight:700; }
  .rpt .sec { margin:7pt 0; }
  .rpt .sec .h { font-weight:800; font-size:9.5pt; border-bottom:1.2pt solid #111; padding-bottom:1pt; margin-bottom:3pt; }
  .rpt .ur { font-family:"Jameel Noori Nastaleeq","Noto Nastaliq Urdu",serif; }
  .rpt .lv { display:inline-block; padding:0 5pt; border-radius:2pt; font-weight:700; font-size:8.5pt; color:#fff; }
  .rpt img.map { width:100%; display:block; border:1.2pt solid #111; }
  .rpt .note { font-size:7.6pt; color:#444; border-top:1px solid #c9d2de; padding-top:4pt; margin-top:8pt; line-height:1.4; }
  .rpt ol { margin:3pt 0 3pt 16pt; padding:0; }
  .rpt ol li { margin:2pt 0; }
  /* --- the advisory letter -------------------------------------------------- */
  .adv { font-family:"Times New Roman",Georgia,serif; font-size:11.4pt; line-height:1.5; }
  .adv .pg { text-align:center; font-size:10pt; margin-bottom:3pt; }
  .adv .imm { text-align:right; font-weight:700; text-decoration:underline; margin-bottom:-16pt; }
  .adv .letterhead { display:flex; align-items:center; gap:9pt; margin-bottom:5pt; }
  .adv .org { text-align:center; line-height:1.3; flex:1; }
  .adv .org .hdr { font-weight:700; }
  .adv .org .l1 { font-size:10pt; }
  .adv .crest { width:62pt; height:62pt; flex:0 0 62pt; object-fit:contain; }
  .adv div.crest { display:flex; align-items:center; justify-content:center; text-align:center;
    border:1px dashed #b6bfcc; border-radius:50%; color:#8b94a3; font-size:5.6pt; line-height:1.25;
    font-family:"Segoe UI",Arial,sans-serif; }
  .adv p { margin:6pt 0; text-align:justify; }
  .adv .also { opacity:.86; margin:2pt 0 0; }
  .adv ol.lv1 { list-style:lower-alpha; margin:3pt 0 3pt 24pt; }
  .adv ol.lv2 { list-style:decimal; margin:3pt 0 3pt 22pt; }
  .adv ol.lv3 { list-style:lower-alpha; margin:3pt 0 3pt 20pt; }
  .adv .blue { color:#0b57c0; font-weight:700; }
  .adv .red { color:#c00; font-weight:700; }
  .adv .sig { margin-top:20pt; text-align:right; line-height:1.35; }
  .adv .dist { font-size:9.4pt; line-height:1.38; }
`;

/* --- the Weekly Weather Watch -----------------------------------------------
   One wide sheet: a navy masthead, six day maps, and the provinces down the side.

   It is laid out in TABLES, not in grid or flexbox, and that is deliberate. The same markup
   has to come out looking the same as a PDF, as a saved web page and as a .doc, and Word's
   renderer understands neither grid nor flexbox - it would stack the six maps into one long
   column and throw the sheet away. Tables are the one layout all three agree on. For the same
   reason the day label sits in a bar ABOVE its map rather than floating on top of it:
   absolute positioning is the other thing Word drops.                                      */
const WATCH_CSS = `
  @page { size:297mm 142mm; margin:0; }
  @page WordSection1 { size:297mm 142mm; mso-page-orientation:landscape; margin:0; }
  body { margin:0; }
  .wk { width:297mm; height:142mm; overflow:hidden; }
  .wk table { border-collapse:collapse; }
  .wk td { padding:0; vertical-align:top; }
  .wk .b-head { width:100%; background:#1f3864; }
  .wk .b-head td { vertical-align:middle; padding:2.2mm 3mm; }
  .wk .b-head img { display:block; width:11mm; height:11mm; }
  .wk .b-head .mid { text-align:center; }
  .wk .b-head .t { font:800 15pt/1.15 "Segoe UI",Arial; color:#fff; }
  .wk .b-head .s { font:400 8.4pt/1.3 "Segoe UI",Arial; color:#dbe6f5; }
  .wk .b-wrap { width:100%; }
  /* middle, not top: a one-row grid does not fill the sheet's height, and the leftover reads
     as margin above and below the maps rather than as a row that failed to render. */
  .wk .b-grid td { text-align:center; padding:.6mm; vertical-align:middle; }
  .wk .b-grid .chip { background:#1f5fa8; color:#fff; font:700 8pt/1.5 "Segoe UI",Arial;
    padding:0 2mm; text-align:left; box-sizing:border-box; }
  .wk .b-grid img { display:block; border:.3mm solid #b4bdc9; }
  .wk .b-side { background:#1f3864; height:100%; }
  .wk .b-side td { padding:2mm 2.6mm 0; }
  .wk .b-side h3 { font:800 8.6pt/1.2 "Segoe UI",Arial; color:#fff; margin:0 0 .4mm;
    text-decoration:underline; }
  .wk .b-side p { font:400 7pt/1.28 "Segoe UI",Arial; color:#e6eefb; text-align:justify;
    margin:0 0 1.6mm; }
  .wk .b-ttl { font:700 7.4pt/1.2 "Segoe UI",Arial; color:#1f3864; padding:.4mm 1.6mm .8mm; }
  .wk .b-note { font:400 6pt/1.25 "Segoe UI",Arial; color:#334155; padding:0 1.6mm .8mm; }
  .wk .b-key { width:100%; }
  .wk .b-key .sw { height:2.8mm; border-right:.2mm solid #fff; }
  .wk .b-key .tk { font:400 5.8pt/1.1 "Segoe UI",Arial; color:#334155; text-align:center;
    padding-top:.3mm; }
  .wk .b-foot { font:400 5.6pt/1.2 "Segoe UI",Arial; color:#64748b; padding:.7mm 1.6mm 0; }
`;

/** Every product carries the same provenance and the same draft marking.
 *  `sheet` is a stylesheet for one product only. It goes last so that a product on a page of
 *  its own size - the Weekly Watch is 297x142 mm, not A4 - can restate @page and win. */
function page({ title, cls, body, watermark, sheet = "" }) {
  return `<!doctype html><html><head><meta charset="utf-8"><title>${esc(title)}</title>
<style>${REPORT_CSS}${SHEET_CSS}${sheet}</style></head>
<body><div class="rpt ${cls}"><div class="wm"><span>${esc(watermark)}</span></div>${body}</div></body></html>`;
}

/** The method note every product ends on: what it was built from, and what it does not know. */
function methodNote(doc, hazards) {
  const lanes = new Map((doc.accuracy?.lanes || []).map((l) => [l.h, l]));
  const bits = hazards.map((h) => {
    const l = lanes.get(h); const cp = doc.outlook?.copy?.[h];
    const says = l ? (l.status === "measured" ? `<b>Verification.</b> ${esc(l.says)}` : `<b>Not verified.</b> ${esc(l.says || "Not measured.")}`) : "";
    const gap = cp?.gap || l?.gap;
    return `<div><b>${esc(doc.hazards[h] || h)}.</b> ${says}${gap ? ` <b>Known gap.</b> ${esc(gap)}` : ""}
      Horizon ${horizonFor(doc, h)} days — this product prints no day beyond it.</div>`;
  });
  return `<div class="note"><b>How this was produced, and what it does not know.</b>
    Rendered from the NDMA Decision Board document of ${esc(doc.generated_at || "")}; the levels,
    districts, impacts and actions are the board's, not this page's. Likelihood words follow the
    IPCC calibrated bands (Mastrandrea et al., 2010). "Isolated", "scattered" and "widespread" are
    areal coverage, measured as the share of the region's AREA held by the districts the lane
    covers (doc.districts[].area_km2, cos-latitude weighted, within 0.3% of the published
    provincial figures). A district counts whole, so the word is an upper bound where a lane
    clips a district's edge. Impact is placed before guidance because impact
    moves protective action more than the hazard name does (Sutton, 2026,
    doi:10.1111/1468-5973.70213; WMO-No. 1150). No validity window exceeds the hazard's own
    measured horizon (WMO-No. 485, Appendix I-4). The level ladder is <b>a proposal of the board's
    own and has not been approved by NDMA</b>.
    ${bits.join("")}</div>`;
}

/* ============================================================ A - Alert report */

/**
 * Province names as a DEW heading writes them. NDMA's own sheets say "of KP" and "of GB", not
 * the full constitutional name: a heading that wraps to a second line on a one-pager costs a
 * centimetre of the map underneath it.
 */
export const PROV_SHORT = {
  "Khyber Pakhtunkhwa": "KP", "Gilgit Baltistan": "GB", "Azad Kashmir": "AJK",
  "Federal Capital": "ICT", Punjab: "Punjab", Sindh: "Sindh", Balochistan: "Balochistan",
};
export const provShort = (p) => PROV_SHORT[p] || p;
// North to south, the way a Pakistani bulletin reads the country.
const PROV_ORDER = ["Gilgit Baltistan", "Azad Kashmir", "Khyber Pakhtunkhwa", "Federal Capital",
                    "Punjab", "Balochistan", "Sindh"];
const provSort = (a, b) => (PROV_ORDER.indexOf(a) + 1 || 99) - (PROV_ORDER.indexOf(b) + 1 || 99);

/**
 * The level ladder in the words an alert sheet uses.
 *
 * The board's ladder - Normal, Watch, Advisory, Warning, Severe - names what a DUTY OFFICE
 * should do about a hazard. It is an operational ladder, and outside the operations room it
 * reads as jargon: "Advisory" says nothing about how bad the weather is, and "Severe" is a
 * word people already use for weather rather than for a tier. A DEW sheet is read by a
 * district administration, a highway operator and a journalist, so it states HOW BAD in the
 * plainest words available, the same ones NDMA's own alerts carry.
 *
 * One-to-one with the board's levels: nothing is merged, nothing is dropped, and the foot of
 * the sheet prints the mapping so an operator can always line the two up.
 */
export const ALERT_LEVEL = ["None", "Low", "Medium", "High", "Very high"];
export const alertLevel = (lvl) => ALERT_LEVEL[lvl] || ALERT_LEVEL[0];

/**
 * What the sheet is CALLED, and the words its first sentence uses, for each hazard the board
 * carries. This is the one per-hazard table in the file, and it holds no judgement: a level,
 * a district, a day, an impact and an action still all come from the board. It exists because
 * "Landslides alert of KP" is not what a landslide alert is called, and because an opening
 * sentence reading "Dense fog is expected" has to be written in words somewhere.
 *
 *   [0] the heading, which is also the file's subject line
 *   [1] the lead phrase: the subject of the first sentence
 *   [2] the noun the level sentence grades - "very high LANDSLIDE HAZARD in Shangla"
 *
 * A hazard added to the board and not added here still produces a correct sheet, from the
 * hazard's own name; the backend test names every hazard that is missing, so the gap is
 * visible rather than silent.
 */
export const ALERT_COPY = {
  rain: ["HEAVY RAIN ALERT", "Heavy rainfall", "rainfall"],
  snow: ["SNOWFALL ALERT", "Heavy snowfall", "snowfall"],
  heat: ["HEATWAVE ALERT", "Very hot weather", "heat"],
  cold: ["COLD WAVE ALERT", "A cold spell with frost at night", "cold"],
  wind: ["WINDSTORM ALERT", "Strong winds and damaging gusts", "wind"],
  storm: ["THUNDERSTORM ALERT", "Thunderstorms with lightning and squally winds", "thunderstorm activity"],
  landslide: ["LANDSLIDE ALERT", "Rockfall and landslide", "landslide hazard"],
  avalanche: ["AVALANCHE ALERT", "Snow slides on steep slopes", "snow-slide hazard"],
  air: ["AIR QUALITY ALERT", "Unhealthy air", "air pollution"],
  fog: ["DENSE FOG ALERT", "Dense fog", "fog"],
  fire: ["FIRE WEATHER ALERT", "Weather that will dry out and carry a forest or scrub fire", "fire danger"],
  flood: ["FLOOD ALERT", "River flooding", "flooding"],
  glof: ["GLACIAL LAKE FLOOD ALERT", "Flooding from a glacial lake", "glacial-lake flood hazard"],
  food: ["FOOD SECURITY ALERT", "Food shortage", "food insecurity"],
  drought: ["DROUGHT ALERT", "Dry conditions and drought", "drought"],
  coastal: ["ROUGH SEA ALERT", "Rough sea conditions off the coast", "sea conditions"],
  intrusion: ["SEAWATER INTRUSION ALERT", "Seawater pushing further up the Indus delta", "seawater intrusion"],
  quake: ["EARTHQUAKE ALERT", "Earthquake shaking", "shaking"],
  tsunami: ["TSUNAMI THREAT ALERT", "A possible sea-wave (tsunami) threat", "tsunami threat"],
  dust: ["DUST STORM ALERT", "Blowing dust", "dust"],
};
/**
 * The MAP each hazard's alert carries, and what the sheet has to say about it.
 *
 * An alert about rain and an alert about a landslide should not print the same picture, and
 * neither should print the board's own choropleth when the field the lane is graded on can be
 * drawn instead: a reader who can see where the rain lands can check the districts the sheet
 * names, where a block of flat colour per district can only be taken on trust.
 *
 *   [0] the layer key the district-report renderer draws, framed on the alert's own region
 *   [1] what the caption must say about it - and for the lanes where the layer is the hazard's
 *       TRIGGER rather than the hazard itself, that it is the trigger
 *
 * Only layers whose frames are whole forecast DAYS are listed, because the sheet asks for a
 * frame by the board's day number and a sub-daily layer's frame 3 is not day 3. That rules out
 * CAPE, which is why a thunderstorm alert draws the rain the board's storm rule also requires
 * rather than the instability it cannot index. A hazard that is not listed - earthquake, air
 * pollution, fire danger, the sea lanes - keeps the board's own map, framed on the region.
 */
export const ALERT_MAP = {
  rain: ["ecmwf_total_precip", "Forecast rain for this day, the field the board grades the rain lane on."],
  snow: ["ecmwf_snowfall", "Forecast new snow for this day, the field the board grades the snow lane on."],
  heat: ["heat_index_fc", "How hot the afternoon will feel, the field the board grades the heat lane on."],
  cold: ["ecmwf_min_temp", "The lowest air temperature of the day, the field the board grades the cold lane on."],
  wind: ["ecmwf_cyclone", "The strongest gust of the day, the field the board grades the wind lane on."],
  storm: ["ecmwf_total_precip", "Forecast rain for this day. The board raises a thunderstorm only where instability AND at least 10 mm of rain fall on the same day; the rain is the half that can be mapped by day, and it is not on its own a thunderstorm forecast."],
  landslide: ["ecmwf_total_precip", "Forecast rain for this day \u2014 what TRIGGERS a landslide, not where one can happen. The slopes that slide easily are a separate, standing map; this one shows the weather arriving on them."],
  avalanche: ["ecmwf_snowfall", "Forecast new snow for this day \u2014 the load that brings a slope down, not the slopes themselves."],
  flood: ["ecmwf_runoff", "Rain and melt the ground cannot take in, which is the water that reaches streams and low ground. It is not routed river flow: the river forecast is the Flood Forecasting Division's."],
  drought: ["ecmwf_soil_moisture", "How wet the top of the soil is. The drought lane itself is graded on 90 days of rain and on vegetation condition; this is the state of the ground those leave behind."],
};

export function alertCopy(doc, h) {
  const name = doc?.hazards?.[h] || h;
  return ALERT_COPY[h] || [`${String(name).toUpperCase()} ALERT`, name, String(name).toLowerCase()];
}

/** "3rd to 6th December 2026". The month and the year are written once where they are shared. */
export function dateSpan(a, b) {
  if (!a) return "";
  const x = d8(a); const y = d8(b || a);
  const full = (d) => `${ordinal(d.getDate())} ${MONTH[d.getMonth()]} ${d.getFullYear()}`;
  if (!b || a === b) return full(x);
  if (x.getFullYear() !== y.getFullYear()) return `${full(x)} to ${full(y)}`;
  if (x.getMonth() !== y.getMonth()) return `${ordinal(x.getDate())} ${MONTH[x.getMonth()]} to ${full(y)}`;
  return `${ordinal(x.getDate())} to ${full(y)}`;
}
/** The short date the pills carry, as NDMA's alert cards print it. */
const dmy = (iso) => {
  const d = d8(String(iso).slice(0, 10));
  if (Number.isNaN(d.getTime())) return "";
  return `${String(d.getDate()).padStart(2, "0")}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getFullYear()).slice(2)}`;
};

/**
 * One hazard, rolled up for an alert sheet. `rollUp` keeps only the worst level and one flat
 * set of districts, which is all the advisory needs; an alert sheet names districts BY LEVEL
 * ("very high in Shangla and Battagram, high in Upper Kohistan"), so it needs the split, and
 * it needs to know which provinces the hazard actually reaches so the map can frame them.
 *
 * A district keeps its WORST level over the window, so no district is named twice.
 */
export function alertRoll(doc, days, provinces, h) {
  const out = { h, lvl: 0, d: new Set(), days: new Set(), conf: [], src: "", people: 0,
                eg: null, sit: [], provs: new Set(), byLevel: new Map(), byProv: new Map() };
  const best = new Map();
  for (const day of days) {
    for (const r of day.recs || []) {
      if (r.h !== h || NOT_REPORTED.has(r.h)) continue;
      for (const w of r.where || []) {
        if (provinces && !provinces.has(w.p)) continue;
        if (!(w.d || []).length) continue;
        out.lvl = Math.max(out.lvl, r.lvl);
        out.src = out.src || r.src;
        out.provs.add(w.p);
        out.days.add(day.day);
        if (r.conf != null) out.conf.push(r.conf);
        if (r.people) out.people = Math.max(out.people, r.people);
        if (!out.eg && r.eg) out.eg = r.eg;
        for (const t of r.sit || []) if (!out.sit.some((x) => x.what === t.what)) out.sit.push(t);
        // (region filtering happens once below, against the districts this sheet ended up naming)
        if (!out.byProv.has(w.p)) out.byProv.set(w.p, new Set());
        for (const n of w.d || []) {
          out.d.add(n);
          out.byProv.get(w.p).add(n);
          if ((best.get(n) || 0) < r.lvl) best.set(n, r.lvl);
        }
      }
    }
  }
  for (const [n, lv] of best) {
    if (!out.byLevel.has(lv)) out.byLevel.set(lv, new Set());
    out.byLevel.get(lv).add(n);
  }
  // The board writes a worked example as "District: what the number was there", and a record
  // spans the whole country - so a sheet filtered to Khyber Pakhtunkhwa was quoting Loralai.
  // Keep it only when its district is one this sheet is about; an example from somewhere else
  // is worse than none, because the reader has no way to tell it is somewhere else.
  if (out.eg && !out.d.has(String(out.eg).split(":")[0].trim())) out.eg = null;
  // The same test for the knock-on effects. A record spans the country, so a sheet filtered to
  // Punjab was free to print "N-35: 64 km passable only with chains" about Mansehra - a road in
  // a province this sheet does not speak for, with nothing on the line to say so. An effect is
  // kept only when it is in a district the sheet actually names, and it is then PREFIXED with
  // that district, because "219 km of road" with no place on it is not a usable sentence.
  // An effect that arrives with no district at all (an older board document, or a national
  // signal) is kept as it was: dropping it would lose a true statement over a missing field.
  out.sit = out.sit
    .filter((t) => !(t.where || []).length || (t.where || []).some((n) => out.d.has(n)))
    .map((t) => {
      const here = (t.where || []).filter((n) => out.d.has(n));
      return here.length ? { ...t, what: `${listed(here)} \u2014 ${t.what}` } : t;
    })
    // Worst first, the same order the sheet puts everything else in: a road likely to be blocked
    // outranks one likely to have low visibility however many kilometres of it there are, so the
    // level leads and the size only separates effects of equal severity. Both come off the
    // signal; an effect carrying neither keeps the order it arrived in.
    .sort((a, b) => ((b.lvl || 0) - (a.lvl || 0)) || ((b.mag || 0) - (a.mag || 0)));
  return out.d.size ? out : null;
}

/**
 * The frame the alert map takes: the PROVINCES this alert speaks for, not the country.
 *
 * A national frame puts a Gilgit-Baltistan landslide alert on a map where Gilgit-Baltistan is
 * a sixth of the picture and the reader cannot see which districts are coloured. The frame is
 * the province extent rather than the flagged districts' extent, because a district
 * administration reads its own district against the province it sits in - a frame drawn tight
 * around three coloured districts hides where they are.
 *
 * Returns [[west, south], [east, north]] in degrees, or null when the board carries no boxes.
 */
export function alertBounds(doc, provinces) {
  const ds = regionOf(doc, provinces && provinces.size ? provinces : null)
    .filter((d) => Array.isArray(d.bbox) && d.bbox.length === 4 && d.bbox.every(Number.isFinite));
  if (!ds.length) return null;
  const b = ds.reduce((a, d) => [Math.min(a[0], d.bbox[0]), Math.min(a[1], d.bbox[1]),
                                 Math.max(a[2], d.bbox[2]), Math.max(a[3], d.bbox[3])],
                      [180, 90, -180, -90]);
  return b[0] < b[2] && b[1] < b[3] ? [[b[0], b[1]], [b[2], b[3]]] : null;
}

/**
 * What one alert sheet is ABOUT, decided once so the map frame and the heading cannot disagree.
 *
 * The operator may have filtered the board to a province, in which case that is the region. If
 * they have not, the region is the provinces the hazard ACTUALLY reaches, not "Pakistan": a
 * sheet headed "of Pakistan" over four Gilgit-Baltistan districts overstates where the alert
 * applies, which is the one thing a warning may not do. Past three provinces it is a national
 * sheet and says so, and the map pulls back to the whole country.
 */
/**
 * The window an alert sheet covers: the one the operator has on the board, not a fixed week.
 *
 * The board offers two kinds of timescale and this honours both. A ROLLING window (24, 48 or
 * 72 hours) comes through watchScope, exactly as the weather sheet reads it, so the two
 * products can never disagree about what "the next 24 hours" means. A CALENDAR window (Today,
 * 3, 7, 10 or 15 days) is a count of days, and `days` is how many the operator picked.
 *
 * Before this, an alert always covered the hazard's whole horizon - up to fifteen days - however
 * short a window was selected, so a sheet produced while looking at Today could name districts
 * flagged a fortnight out. The hazard's own horizon still caps it: a window cannot ask for days
 * a lane does not reach.
 */
export function reportScope(ctx) {
  if (ctx?.win?.hours) return watchScope(ctx.win);
  const days = Math.max(1, Math.min(15, Number(ctx?.days) || 6));
  return { hours: 0, days,
           label: days === 1 ? "Today" : `${days}-day`,
           title: days === 1 ? "Today" : `${days}-Day`,
           slug: days === 1 ? "today" : `${days}d` };
}

/**
 * Every road effect this hazard has, district by district, for the annex.
 *
 * The sheet's Impact section carries ONE sentence per effect kind - the worst - because a DEW
 * page is read standing up and a column of thirty roads is not read at all. But the detail is
 * worth having, so the whole list goes behind the page break with the method, where an operator
 * who is dispatching rather than deciding can work through it.
 *
 * IT COSTS NOTHING TO SEND. These are the signals the board already attaches to each district
 * (`districts[].sit`, situation.py), already in the browser, already drawn on the district cards.
 * Nothing extra is fetched and nothing is added to the payload: this reads what is there.
 *
 * `doc.situation.hazard` is the server's own kind -> hazard map (board_outlook.SIT_HAZARD),
 * published rather than copied so the two cannot drift.
 */
export function roadDetail(doc, h, days, provinces) {
  const of = doc?.situation?.hazard || {};
  // Only the effects that are about a road. The hazard map also carries barrage readings and
  // reservoir storage, which belong to flood but not under a heading about roads.
  const road = new Set(doc?.situation?.road_kinds || []);
  const inWindow = new Set((days || []).map((d) => d.day));
  const dateOf = Object.fromEntries((days || []).map((d) => [d.day, d.date]));
  const rows = [];
  for (const d of doc?.districts || []) {
    if (provinces && !provinces.has(d.province)) continue;
    for (const s of d.sit || []) {
      if (of[s.k] !== h || !road.has(s.k)) continue;
      // A standing effect carries no day and belongs to every window; a dated one has to fall
      // inside the window the sheet is about, exactly like every other figure on it.
      if (s.day != null && !inWindow.has(s.day)) continue;
      rows.push({ district: d.name, province: d.province, kind: s.k, day: s.day,
                  date: s.day == null ? null : dateOf[s.day], lvl: s.lvl || 0,
                  km: s.mag || null, what: s.what || "", why: s.why || "", detail: s.detail || "" });
    }
  }
  // Worst first, then longest, then by district - the order the sheet puts everything else in.
  rows.sort((a, b) => (b.lvl - a.lvl) || ((b.km || 0) - (a.km || 0))
    || a.district.localeCompare(b.district) || ((a.day ?? 99) - (b.day ?? 99)));
  return rows;
}

/** How the sheet says which window it covers, in words an operator reads the same way the
 *  board's own window tooltips put it. */
export function scopeSentence(scope) {
  if (scope.hours) {
    return `This sheet covers a ROLLING WINDOW: the next ${scope.hours} hours`
      + (scope.from ? ` (${pktPlain(scope.from)} to ${pktPlain(scope.to)} PKT)` : "")
      + ". Every hazard on the board is bucketed by day, so a window selects the forecast days "
      + "that OVERLAP it - it reads early, never late.";
  }
  return scope.days === 1
    ? "This sheet covers TODAY only, in Pakistan time, however much of it is left."
    : `This sheet covers the next ${scope.days} calendar days in Pakistan time, starting today.`;
}

export function alertScope(ctx) {
  const { doc, hazard: h } = ctx;
  const scope = ctx.scope || reportScope(ctx);
  const filter = ctx.provinces && ctx.provinces.size ? new Set(ctx.provinces) : null;
  // scope.days is a COUNT and d.day is zero-based, so the last day wanted is days - 1. The
  // hazard's published horizon still caps it inside daysFor.
  const days = daysFor(doc, h, scope.days - 1);
  const s = alertRoll(doc, days, filter, h);
  const reach = [...(s?.provs || [])].sort(provSort);
  const provs = filter || (reach.length && reach.length <= 3 ? new Set(reach) : null);
  const label = filter ? listed([...filter].sort(provSort).map(provShort))
    : provs ? listed(reach.map(provShort))
      : (ctx.regionLabel || "Pakistan");
  return { days, s, provs, reach, label, scope, bounds: alertBounds(doc, provs) };
}

/**
 * The NDMA DEW one-pager, for ONE hazard over the region it actually reaches.
 *
 * Every sentence is read from the board rather than written here: the districts and days from
 * the outlook records, the impact from `copy[h].impact[level]`, the action from
 * `copy[h].action_by_level[level]` or `copy[h].action`, and the consequences from the `sit`
 * entries the board already attached (a blocked road, a filling reservoir, a barrage flow).
 * What this file adds is the SHAPE - heading, level word and lead sentence - and it adds those
 * per hazard from ALERT_COPY, so a landslide sheet opens on rockfall and a fog sheet on fog.
 *
 * ctx: { doc, hazard, provinces:Set|null, regionLabel, mapImg, logo }
 */
export function buildAlertHtml(ctx) {
  const { doc, hazard: h, mapImg } = ctx;
  const sc = alertScope(ctx);
  const { days, s } = sc;
  const copy = doc.outlook?.copy?.[h] || {};
  const name = doc.hazards[h] || h;
  const [TITLE, LEAD, NOUN] = alertCopy(doc, h);
  const crest = ctx.logo || ndmaLogo;
  const dateByDay = Object.fromEntries(days.map((d) => [d.day, d.date]));
  const head = (title, body) => page({ title, cls: "a", sheet: ALERT_CSS,
    watermark: "DRAFT \u00b7 NOT AN ISSUED ALERT",
    body: `<table class="lead-head"><tr>
      <td style="width:46pt"><img src="${crest}" alt="NDMA" onerror="this.style.visibility='hidden'"></td>
      <td class="org"><div class="o1">Government of Pakistan</div>
        <div class="o2">National Disaster Management Authority</div>
        <div class="o1">National Emergencies Operation Centre \u00b7 Decision Board</div></td>
    </tr></table>${body}` });

  if (!s) {
    return head(`NDMA \u2014 ${name} alert report`,
      `<h1 class="t">${esc(TITLE)} of ${esc(sc.label)} <span class="dt">(${esc(sc.scope.label)})</span></h1>
       <p>The board carries no ${esc(name.toLowerCase())} worth alerting on in ${esc(sc.label)}
       within ${sc.scope.hours ? `the next ${sc.scope.hours} hours`
         : sc.scope.days === 1 ? "today" : `the next ${sc.scope.days} days`}. An alert sheet is
       not written for a quiet lane. This hazard's own horizon is
       ${horizonFor(doc, h)} days, so a longer window may well find something.</p>
       <p class="note">${esc(scopeSentence(sc.scope))}</p>${methodNote(doc, [h])}`);
  }

  const dys = [...s.days].sort((a, b) => a - b);
  const first = dateByDay[dys[0]]; const last = dateByDay[dys[dys.length - 1]];
  const span = dateSpan(first, last);
  const nm = [...s.d].sort();
  const region = regionOf(doc, sc.provs);
  const share = areaShare(doc, s.d, region);
  const conf = meanConf(s.conf);
  const word = alertLevel(s.lvl);
  const chip = `<span class="badge" style="background:${doc.colors[s.lvl]}">${esc(word)}</span>`;

  // --- Description. The shape NDMA's own DEW sheets use: what, where, when, then which
  // districts are worst. Level words are the plain ones; the board's own ladder is printed
  // once at the foot, where an operator can line the two up.
  const lvls = [...s.byLevel.entries()].sort((a, b) => b[0] - a[0]);
  const clauses = lvls.map(([lv, set], i) => {
    const w = alertLevel(lv).toLowerCase();
    const who = esc(surrounds([...set].sort(), 10));
    return i === 0 ? `${w.charAt(0).toUpperCase()}${w.slice(1)} ${esc(NOUN)} is expected in ${who}`
      : `${w} in ${who}`;
  });
  // Days that do not run on end to end are named, because "3rd to 6th" over a gap claims a day
  // the board did not flag. A clean run is already in the heading and is not repeated.
  const runs = dayRuns(s.days, dateByDay);
  const gappy = dys.length > 1 && dys[dys.length - 1] - dys[0] + 1 !== dys.length;
  const graded = clauses.length
    ? `${clauses[0]}${clauses.length > 1 ? `, while ${listed(clauses.slice(1))}` : ""}.` : "";
  const desc = `${esc(LEAD)} is expected across ${esc(sc.label)}
    ${span ? `from ${esc(span)}` : ""}, affecting ${coverage(share)} parts of the region \u2014
    ${esc(surrounds(nm, 12))}. ${graded}
    ${gappy ? `Not every day in between: the board flags ${esc(runs)}.` : ""}
    ${conf != null ? `On the board's reading this is <b>${esc(likely(conf))}</b>.` : ""}
    ${s.eg ? `The worst the board has worked out is ${esc(String(s.eg).replace(/[.\u2026]+$/, ""))}.` : ""}
    ${s.people ? `About ${people(s.people)} people live in the districts named.` : ""}
    ${copy.chain ? ` ${esc(copy.chain)}` : ""}`;

  // --- Impact. The most room on the page, and before the guidance (Sutton 2026, WMO-No. 1150).
  const impact = [copy.impact?.[String(s.lvl)], ...s.sit.map((t) => `<b>${esc(t.label)}:</b> ${esc(t.what)}`)]
    .filter(Boolean).map((x) => `<div style="margin:2.5pt 0">${x.startsWith("<b>") ? x : esc(x)}</div>`).join("");

  // --- Action. The board's own, by level where it has one, numbered the way a DEW sheet
  // numbers them: badges in flowing text, not a bulleted column.
  const actTxt = copy.action_by_level?.[String(s.lvl)] || copy.action || "";
  const steps = String(actTxt).split(/(?<=\.)\s+/).map((x) => x.trim()).filter(Boolean);
  const acts = steps.map((x, i) => `<span class="step">${i + 1}</span>${esc(x)}`).join(" ");

  // --- Location. Districts under the province they belong to, so a PDMA reads its own line.
  const loc = [...s.byProv.entries()].sort((a, b) => provSort(a[0], b[0]))
    .map(([p, set]) => `<div><b>${esc(p)}:</b> ${esc([...set].sort().join(", "))}</div>`).join("");

  const miss = missingFive({ source: s.src, hazard: name, location: nm.length, time: first, guidance: acts });
  const sec = (en, ur, body, cls = "") =>
    `<div class="sec${cls ? ` ${cls}` : ""}"><div class="h">${en} / <span class="ur">${ur}</span></div><div>${body}</div></div>`;

  return head(`NDMA \u2014 ${TITLE.toLowerCase()}, ${sc.label}`, `
<h1 class="t">${esc(TITLE)} of ${esc(sc.label)} <span class="dt">(${esc(sc.scope.label)}${span ? `, ${esc(span)}` : ""})</span></h1>
<table class="pil"><tr>
  <td><div class="k">Alert Level</div>${chip}</td>
  <td><div class="k">Reported</div><span class="badge g">${esc(dmy(doc.generated_at || doc.today))}</span></td>
  <td><div class="k">Updated</div><span class="badge g">${esc(dmy(doc.generated_at || doc.today))}</span></td>
</tr></table>
${mapImg ? `${mapImg.title ? `<div class="mt">${esc(mapImg.title)}${mapImg.when ? ` \u2014 ${esc(mapImg.when)}` : ""}</div>` : ""}
  <img class="map"${mapFit(mapImg)} src="${mapImg.src}" alt="">
  ${mapKey(mapImg.legend ? mapImg : { ...mapImg, legend: ladderKey(doc) })}
  <div class="cap">${esc(mapImg.note || `The Decision Board as it stands. Districts are coloured by the level they reach over ${span || "the window"}.`)}
  Framed on ${esc(sc.label)}.</div>` : ""}
${sec("Early Warning", "&#1575;&#1576;&#1578;&#1583;&#1575;&#1574;&#1740; &#1608;&#1575;&#1585;&#1606;&#1606;&#1711;",
  `Issued from the NDMA Decision Board, board run ${esc(doc.generated_at || "")}, reading
   ${esc(s.src || "the board's sources")}. <b>DEW reference: to be assigned by NDMA</b> \u2014 the
   board does not allocate one.`)}
${sec("Validity", "&#1605;&#1583;&#1578;", esc(scopeSentence(sc.scope))
  + (sc.scope.hours ? ` The hazard's own forecast horizon is ${horizonFor(doc, h)} days.` : ""))}
${sec("Category", "&#1602;&#1587;&#1605;", esc(name) + ".")}
${sec("Description", "&#1578;&#1601;&#1589;&#1740;&#1604;", desc)}
${sec("Impact", "&#1575;&#1579;&#1585;&#1575;&#1578;", impact || "<i>The board carries no impact wording for this lane.</i>")}
${sec("Action", "&#1593;&#1605;&#1604;&#1740; &#1575;&#1602;&#1583;&#1575;&#1605;&#1575;&#1578;", acts || "<i>The board carries no action wording for this lane.</i>")}
${sec("Location", "&#1605;&#1602;&#1575;&#1605;", loc || esc(surrounds(nm, 12)), "loc")}
${miss.length ? `<div class="note" style="color:#a11">This sheet is missing ${esc(miss.join(", "))}
  (Mileti &amp; Sorensen, ORNL-6609): a warning without all five is read, believed and acted on less.</div>` : ""}
<div class="annex">
${roadAnnex(doc, h, days, sc)}
<div class="note"><b>Alert level, in the board's own terms.</b> Low = Watch, Medium = Advisory,
  High = Warning, Very high = Severe. The plain words are what this sheet prints; the board's
  ladder is what produced them, and the two are one-to-one. Coverage
  (&ldquo;${coverage(share)}&rdquo;) is measured against the area of ${esc(sc.label)}, the
  region this sheet is about, not against the country.</div>
${methodNote(doc, [h])}</div>`);
}

/**
 * The road annex: every stretch this hazard reaches, district by district.
 *
 * Page one stays a DEW sheet - one map, short sections, one sentence per effect. This sits behind
 * the page break beside the method, for the person who has to dispatch rather than decide. It is
 * a table rather than a grid because Word has to read it, the same reason the weekly sheet is.
 *
 * The caveat under it is not optional. NCOP has no live road-closure feed, every class here is
 * what a FORECAST implies for a road, and the two networks overlap and are never added.
 */
function roadAnnex(doc, h, days, sc) {
  const rows = roadDetail(doc, h, days, sc.provs);
  if (!rows.length) return "";
  const kinds = doc.situation?.kinds || {};
  const total = rows.reduce((s, r) => s + (r.km || 0), 0);
  const body = rows.map((r) => `<tr>
      <td class="d">${esc(r.district)}</td>
      <td class="w">${esc(r.date ? dmy(r.date) : "standing")}</td>
      <td class="k">${esc(kinds[r.kind] || r.kind)}</td>
      <td>${esc(r.what)}</td></tr>`).join("");
  return `<div class="note roadx"><b>Roads this ${esc(String(doc.hazards?.[h] || h).toLowerCase())}
    reaches, stretch by stretch.</b> ${rows.length} effect${rows.length > 1 ? "s" : ""} the board
    has worked out across ${esc(sc.label)}${total ? `, covering about ${total.toLocaleString("en-GB", { maximumFractionDigits: 0 })} km of road` : ""}.
    Worst first. Page one names only the worst of each kind, because a DEW sheet is read standing up.
    <table class="rx"><thead><tr><th>District</th><th>Day</th><th>Effect</th><th>What the forecast implies for the road</th></tr></thead>
    <tbody>${body}</tbody></table>
    <i>A screening assessment, not an observation and not a closure: the board carries no live
    road-closure feed, so every line is what a forecast implies for a road. The national network
    (NHA codes) and the wider OpenStreetMap network overlap and are counted separately - the two
    figures are never added. Kilometres are sampled every ${esc(String(doc.situation?.step_km || 0.5))} km along each
    route.</i></div>`;
}

/**
 * The picture, sized in POINTS on the sheet rather than left to the renderer.
 *
 * A province crop is whatever shape the province is - Gilgit-Baltistan comes out wide, Khyber
 * Pakhtunkhwa comes out tall - so a flat `width:100%` would stretch one and run the other off
 * the bottom of the page. CSS alone will not do it either: Word honours neither max-height nor
 * object-fit, and an <img> with no dimensions prints at its natural pixel size. So the box is
 * computed here from the picture's real pixels and written as width/height ATTRIBUTES, which
 * all three outputs obey.
 *
 * A4 portrait at a 12 mm margin leaves 186 mm (527 pt) of width. The height allowance is set
 * so that a WIDE region - Gilgit-Baltistan comes out about 1.6:1 - fills that width exactly,
 * which is the common case; a tall region then uses the same height and simply takes less of
 * the width, rather than being shrunk to fit a box drawn for a shape it does not have.
 */
const MAP_BOX = [527, 455];

/**
 * The map's colour key, set on the SHEET rather than drawn on the picture.
 *
 * The renderer draws its own legend under a full snapshot, and at full size it is the right
 * legend; but an alert prints that map at a quarter of its width, and a quarter of 12 px type
 * is a grey line. A map whose key cannot be read is a map that cannot be used, so the alert
 * asks for a bare picture and sets the key here, in the sheet's own type, from the same
 * `_snap_legend` table the renderer draws from.
 *
 * A TABLE, like the Weekly Watch's key and for the same reason: Word's renderer understands
 * neither grid nor flexbox, and this sheet has to come out of Word looking like the PDF.
 * Seven bands to a row, which is what fits across 186 mm at a legible size; rain has fourteen
 * and takes two rows.
 */
/**
 * The key for the board's OWN map, for the hazards that have no forecast field to draw -
 * earthquake shaking, air pollution, fire danger, the sea lanes. A choropleth without a key
 * is four unexplained colours, and the sheet has no business printing one.
 *
 * The words are the sheet's plain ones and the colours are the board's, unchanged: hazard and
 * level colours are the same everywhere in NCOP, and an alert sheet is not the place to
 * start a second palette.
 */
const ladderKey = (doc) => ALERT_LEVEL.slice(1)
  .map((w, i) => [doc.colors?.[i + 1], w])
  .filter(([c]) => c);

const KEY_PER_ROW = 7;
function mapKey(img) {
  const ks = img?.legend || [];
  if (!ks.length) return "";
  const w = img.w && img.h ? Math.round(img.w * Math.min(MAP_BOX[0] / img.w, MAP_BOX[1] / img.h)) : MAP_BOX[0];
  const rows = [];
  for (let i = 0; i < ks.length; i += KEY_PER_ROW) rows.push(ks.slice(i, i + KEY_PER_ROW));
  const body = rows.map((r) => {
    const pad = Array.from({ length: KEY_PER_ROW - r.length });
    return `<tr>${r.map(([c]) => `<td class="sw" style="background:${esc(c)}"></td>`).join("")}${pad.map(() => '<td></td>').join("")}</tr>
      <tr>${r.map(([, lab]) => `<td class="tk">${esc(lab)}</td>`).join("")}${pad.map(() => '<td></td>').join("")}</tr>`;
  }).join("");
  return `<table class="mkey" style="width:${w}pt">${body}</table>`;
}
function mapFit(img) {
  if (!img?.w || !img?.h) return "";
  const k = Math.min(MAP_BOX[0] / img.w, MAP_BOX[1] / img.h);
  return ` width="${Math.round(img.w * k)}" height="${Math.round(img.h * k)}"`;
}

/* --- the alert one-pager ----------------------------------------------------
   Portrait, unlike the other two products: a DEW sheet is a column of short sections under one
   map, and the A4 landscape the district reports use would set the paragraphs 27 cm wide. */
const ALERT_CSS = `
  @page { size:A4 portrait; margin:12mm; }
  @page WordSection1 { size:595.3pt 841.9pt; mso-page-orientation:portrait; margin:34pt; }
  .a { font-size:10.2pt; line-height:1.42; }
  .a table.lead-head { width:100%; border-collapse:collapse; margin:0 0 8pt;
    border-bottom:1.6pt solid #1f3864; padding-bottom:3pt; }
  .a table.lead-head td { vertical-align:middle; padding:0 0 4pt; }
  .a table.lead-head img { display:block; width:46pt; height:46pt; object-fit:contain; }
  .a table.lead-head .org { padding-left:10pt; line-height:1.3; }
  .a table.lead-head .org .o1 { font-size:7.6pt; letter-spacing:.7px; text-transform:uppercase; color:#5a6475; }
  .a table.lead-head .org .o2 { font-size:12pt; font-weight:800; color:#1f3864; }
  .a h1.t { color:#2f6b3c; font-size:16.5pt; font-weight:800; line-height:1.2; margin:0 0 8pt; }
  .a h1.t .dt { font-weight:700; }
  .a table.pil { width:100%; border-collapse:separate; border-spacing:7pt 0; margin:0 0 9pt; }
  .a table.pil td { width:33.33%; text-align:center; vertical-align:top; }
  .a table.pil .k { font-size:9.4pt; font-weight:800; margin-bottom:3.5pt; }
  .a .badge { display:inline-block; min-width:64pt; padding:3pt 11pt; border-radius:11pt;
    font-size:10.5pt; font-weight:700; color:#fff; text-align:center; }
  .a .badge.g { background:#e2e6ea; color:#1f2937; font-weight:600; }
  .a img.map { display:block; margin:0 auto; width:auto; max-width:100%; border:1pt solid #111; }
  .a .cap { font-size:7.6pt; color:#5a6475; margin:2.5pt 0 0; text-align:center; }
  .a .mt { font-size:9.6pt; font-weight:700; color:#1f3864; margin:0 0 2.5pt; text-align:center; }
  .a table.mkey { border-collapse:collapse; margin:3pt auto 0; table-layout:fixed; }
  .a table.mkey .sw { height:3.4mm; border-right:.4mm solid #fff; }
  .a table.mkey .tk { font-size:6.6pt; color:#334155; text-align:center; padding:.6mm .3mm 1.2mm; }
  .a .sec div { text-align:justify; }
  .a .sec.loc div, .a .cap { text-align:left; }
  .a .sec.loc { font-size:9.6pt; }
  .a .step { display:inline-block; background:#6b7280; color:#fff; font-size:8pt; font-weight:700;
    padding:0 3.6pt; border-radius:2pt; margin:0 3pt 0 1pt; }
  /* The DEW sheet is page one and nothing else. Where it came from and what it does not know
     are not optional and are not dropped - they go behind a page break, as an annex, so the
     page that is printed, photographed and circulated is the alert on its own. */
  .a .annex { page-break-before:always; break-before:page; }
  .a .annex .note:first-child { border-top:0; margin-top:0; padding-top:0; }
  /* The road annex. A table, not a grid: Word reads tables and ignores grid. */
  .a table.rx { width:100%; border-collapse:collapse; margin:4pt 0 3pt; font-size:8.2pt; }
  /* 27 effects on a 7-day sheet runs past one page, so the header repeats and no row is split
     across the break - the two things a printed table has to do that a screen table does not. */
  .a table.rx thead { display:table-header-group; }
  .a table.rx tr { break-inside:avoid; page-break-inside:avoid; }
  .a table.rx th { text-align:left; background:#eef1f5; color:#1f3864; font-weight:700;
    padding:2pt 3pt; border:.4pt solid #c3cad6; }
  .a table.rx td { padding:2pt 3pt; border:.4pt solid #d7dce4; vertical-align:top; }
  .a table.rx td.d { font-weight:700; white-space:nowrap; }
  .a table.rx td.w, .a table.rx td.k { white-space:nowrap; color:#334155; }
  .a .roadx i { display:block; margin-top:2pt; color:#5a6475; font-size:7.6pt; }
`;

/* ============================================================ B - Weekly weather report */

// The NEOC bulletin's own province grouping and order.
export const WEEKLY_ORDER = [
  ["Punjab & ICT", ["Punjab", "Federal Capital"]],
  ["Balochistan", ["Balochistan"]],
  ["Sindh", ["Sindh"]],
  ["KP", ["Khyber Pakhtunkhwa"]],
  ["GB & AJK", ["Gilgit Baltistan", "Azad Kashmir"]],
];

/**
 * What the weather sheet is ABOUT: the whole week, or the rolling window the board is set to.
 *
 * The board's timescale offers Today, 24/48/72 hours, then 3, 7, 10 and 15 days. The weather
 * sheet follows it rather than ignoring it: with 24 hours selected the same sheet comes out as
 * a 24-Hour Weather Watch over the days that window touches, instead of a week nobody asked
 * for. Every calendar window keeps the week, which is what the product has always been.
 *
 * HONEST LIMIT, and the sheet prints it: the panels are whole forecast DAYS. ECMWF's open
 * precipitation raster is published once per day - the 3-hourly steps the board plays inside an
 * hour window are district NUMBERS, not maps - so a 24-hour window shows the one or two
 * calendar days it overlaps, and some of what a panel shows can fall outside the window. It
 * reads early, never late, which is the same rule the board's own day badge states.
 *
 * win: { hours, days, from, to } from the board, or null/absent for a calendar window.
 * `from` and `to` are epoch ms already shifted to Pakistan time, so the ordinary local getters
 * on them read PKT wall-clock - the same trick #pktHour() uses on the board.
 */
export function watchScope(win) {
  const hours = Number(win?.hours) || 0;
  if (!hours) return { hours: 0, days: 6, label: "Weekly", title: "Weekly Weather Watch", slug: "weekly" };
  const days = Math.min(6, Math.max(1, Number(win.days) || 1));
  return { hours, days, from: win.from, to: win.to,
           label: `${hours}-hour`, title: `${hours}-Hour Weather Watch`, slug: `${hours}h` };
}

/**
 * The Weekly Weather Watch: national panels and a province column.
 *
 * This product is deliberately NOT general. It is a weather sheet, so its remit is the
 * meteorological parameters only - rain, snow, temperature, wind and thunderstorms. The hazards
 * the weather brings appear as one trailing probability sentence; the lanes that are not weather
 * at all (air pollution, fire danger, food insecurity, drought) do not appear here. They are the
 * advisory's work.
 *
 * ctx: { doc, panels:[{src,w,h,date}], rain, legend, scope }
 */
export function buildWeeklyHtml(ctx) {
  const { doc, panels, rain, logo } = ctx;
  const scope = ctx.scope || watchScope(null);
  const cap = Math.min(...WX.map((h) => horizonFor(doc, h)));   // the shortest weather horizon
  const days = (doc.outlook?.days || []).filter((d) => d.day < Math.max(panels.length, 1) && d.day <= cap);
  const first = days[0]?.date; const last = days[days.length - 1]?.date;

  // How big a map can be. The sheet is 142 mm tall and has to carry TWO rows of them, and the
  // panels come out of the renderer very nearly square (1100 x 1033 px), so height is what
  // binds, not width - three across never fill the page on their own. Measure the real panel
  // rather than assume: the renderer's window can change, and a guessed ratio would either
  // squash the maps or push the second row off the bottom of the sheet.
  // What the masthead claims. The week names its first and last day. A rolling window names
  // the HOURS it covers as well, because "21st to 24th December" over a 72-hour outlook claims
  // three whole days that the window only clips the ends of. Both are stated: the hours are
  // what was asked for, the days are what the panels and the paragraphs below are bucketed by.
  const span = scope.hours
    ? (scope.from && scope.to
      ? ` (${pktStamp(scope.from)} to ${pktStamp(scope.to)}, Pakistan time)`
      : ` (next ${scope.hours} hours)`)
    : (first && last
      ? ` (${ordSup(d8(first).getDate())} ${MONTH[d8(first).getMonth()]} to ${ordSup(d8(last).getDate())} ${MONTH[d8(last).getMonth()]}, ${d8(last).getFullYear()})`
      : "");
  // Said on the sheet, not only in this file: the maps are whole days, the window is not.
  // Kept SHORT - it is costed into the layout below, and every line it wraps to is a line
  // taken off the height of the maps.
  // Describe the panels this sheet HAS. Saying "each panel is a whole forecast day" over four
  // six-hour PMD maps would be a plain untruth, and saying nothing over an ECMWF fallback
  // panel would hide the one thing a reader has to know about it.
  const anyEc = panels.some((p) => p.kind !== "pmd");
  const anyPmd = panels.some((p) => p.kind === "pmd");
  const caveat = scope.hours
    ? `Rolling window: the next ${scope.hours} hours, ${pktPlain(scope.from)} to ${pktPlain(scope.to)} PKT.`
      + (anyPmd ? ` Panels marked PMD are PMD WRF totals for the period printed on each.` : "")
      + (anyEc ? ` ECMWF publishes its rain field once a day, so a panel marked ECMWF is a WHOLE forecast day overlapping the window: it reads early, never late.` : "")
      + ` Timings in the text are the board's own 3-hourly steps.`
    : "";

  const AR = panels[0]?.w && panels[0]?.h ? panels[0].w / panels[0].h : 1.065;
  const GAP = 1.2;                                              // mm: cell padding
  const N = Math.max(panels.length, 1);
  // The caption bar is one line on the week ("21st Dec") and can be three times that on an
  // hour sheet ("21st Dec 11pm - 22nd Dec 5am . PMD"). Its height is MEASURED from the
  // longest caption against the width the maps turn out to be, because a bar that wraps
  // where the layout assumed one line pushes the whole grid down and the credit line off the
  // sheet. 8pt bold Segoe UI runs about 1.5 mm a character; 4.2 mm is one line of it.
  const CHIP1 = 4.2, CHIP_MM_PER_CH = 1.5;
  const longest = Math.max(1, ...panels.map((p) => String(p.chip || "").replace(/<[^>]*>/g, "").length));
  let CHIP = CHIP1;

  // How many maps across. Three is the week's shape, but it is an OUTCOME, not a rule: a
  // rolling window carries two to four days, and holding three columns would print two small
  // maps beside an empty third. So every column count is costed and the biggest map wins,
  // which gives 2 across for a 24-hour outlook (about 106 mm each, where the week manages 52),
  // 3 for 48 hours, 4 for 72, and 3 x 2 for the week itself - the layout it already had.
  //
  // Ties are broken on EMPTY CELLS first. Four maps in three columns and four maps in four
  // columns come out the same size, but the first leaves a hole in the grid and the second
  // leaves margin above and below, which reads as margin. Then on fewer columns, so the
  // comparison is decided rather than left to the order of the loop.
  const fit = (cols, keyMm) => {
    const rows = Math.ceil(N / cols);
    const gridH = 142 - HEAD_MM - keyMm;
    const ph = (gridH - 2 * GAP * rows) / rows - CHIP;           // padding above AND below each row
    const pw = Math.min(ph * AR, (297 - MIN_SIDE_MM - 2 * GAP * cols) / cols);
    return { cols, rows, gridH, ph, pw, empty: cols * rows - N };
  };
  const best = (keyMm) => Array.from({ length: N }, (_, i) => fit(i + 1, keyMm))
    .filter((L) => L.pw > 0)
    .sort((a, b) => (b.pw - a.pw) || (a.empty - b.empty) || (a.cols - b.cols))[0];

  // A rolling window prints a line saying what it is, and that line has to come out of the
  // maps' height rather than off the bottom of a page that cannot grow. How TALL it is depends
  // on how wide the column under the maps turns out to be, which depends on the layout, which
  // depends on this height - so it is settled by iterating rather than by a guess. Three passes
  // is comfortably past the point where it stops moving, and the 72-hour sheet is the one that
  // proved a guess is not enough: it wrapped to three lines and pushed the credit line off the
  // page, which is exactly the kind of fault nobody sees until it is printed.
  // A mixed sheet prints TWO colour keys, and the second one is height the maps do not get.
  const twoKeys = panels.some((p) => p.kind === "pmd") && panels.some((p) => p.kind !== "pmd")
    && !!ctx.pmd?.stops?.length;
  const keyBase = KEY_MM + (twoKeys ? KEY_ROW_MM : 0);
  let keyMm = keyBase, L = best(keyMm);
  // Caption height and caveat height both depend on the layout, and the layout depends on
  // both. Three passes settles it; the 72-hour sheet is the one that proved a single guess is
  // not enough, wrapping where it was assumed not to and pushing the credits off the page.
  for (let i = 0; i < 3; i++) {
    const leftW = L.cols * (L.pw + 2 * GAP) - 3.2;               // the key's column, less padding
    if (caveat) {
      keyMm = keyBase + Math.max(1, Math.ceil(caveat.length * CAVEAT_MM_PER_CH / leftW)) * CAVEAT_LINE_MM + 0.8;
    }
    CHIP = CHIP1 * Math.max(1, Math.ceil(longest * CHIP_MM_PER_CH / Math.max(10, L.pw - 4)));
    L = best(keyMm);
  }
  const { cols: COLS, pw, gridH } = L;
  const cellW = pw + 2 * GAP;
  // Whatever the maps do not use belongs to the provinces, so the sheet has no dead strip.
  const sideW = 297 - COLS * cellW;
  // The province column is the same five paragraphs whatever the window, but it is NOT the
  // same width: two maps leave it 78 mm where six leave it about 133. Budget the text against
  // the column it will actually be set in, or the short sheet overflows the page the long one
  // fits. WATCH_BUDGET was measured against a 126 mm column.
  const budget = Math.max(180, Math.round(WATCH_BUDGET * sideW / 126));

  // The caption was decided WITH the picture, in planPanels, so that a panel can never carry
  // a label describing a different model or a different period from the one it shows.
  const cell = (p) => `<td style="width:${cellW.toFixed(1)}mm">
<div class="chip" style="width:${pw.toFixed(1)}mm">${p.chip || ""}</div>
<img src="${p.src}" width="${Math.round(pw * 3.78)}" height="${Math.round(pw / AR * 3.78)}"
 style="width:${pw.toFixed(1)}mm;height:${(pw / AR).toFixed(1)}mm" alt=""></td>`;
  const rows = [];
  for (let i = 0; i < panels.length; i += COLS) {
    const row = panels.slice(i, i + COLS).map(cell).join("");
    const pad = COLS - Math.min(COLS, panels.length - i);       // a short last row keeps its grid
    rows.push(`<tr>${row}${`<td style="width:${cellW.toFixed(1)}mm"></td>`.repeat(pad)}</tr>`);
  }

  const cols = WEEKLY_ORDER.map(([label, names]) => {
    const { html } = provinceWeather(doc, label, names, days, rain, { budget, hours: ctx.hours || null });
    return `<h3>${esc(label)}:</h3><p>${html}</p>`;
  }).join("");

  const run = rain?.run || "";          // the same stamp the advisory letter quotes
  // Both runs, when both models are on the sheet. A reader comparing two panels has to be
  // able to see that one is six hours of a 00Z WRF run and the other a whole ECMWF day.
  const pmdRun = panels.some((p) => p.kind === "pmd") && ctx.pmd?.run
    ? ` \u00b7 maps marked PMD: PMD WRF, run ${esc(wrfStamp(ctx.pmd.run))}` : "";
  const foot = `ECMWF IFS open forecast${run ? `, run ${esc(runStamp(run))}` : ""}${pmdRun}`
    + ` \u00b7 rain = total precipitation less snowfall \u00b7 boundaries: NDMA district layer`
    + ` \u00b7 relief: SRTM \u00b7 roads: NHA (GCOP) \u00b7 guidance only: the issued warning is PMD's.`;

  return page({
    title: `NDMA \u2014 ${scope.title}`, cls: "wk", sheet: WATCH_CSS,
    watermark: "DRAFT \u00b7 NOT AN ISSUED BULLETIN",
    // The WordSection1 wrapper is what tells Word to use the 297x142 mm paper declared above;
    // without it Word falls back to the A4 landscape the other products are set on. A browser
    // ignores it, so the PDF and the saved page are unchanged.
    body: `<div class="WordSection1">
<table class="b-head"><tr>
<td style="width:14mm">${logo ? `<img src="${logo}" alt="NDMA">` : ""}</td>
<td class="mid"><div class="t">${esc(scope.title)}${span}</div>
<div class="s">National Emergency Operation Centre \u2013 National Disaster Management Authority</div></td>
<td style="width:14mm"></td></tr></table>
<table class="b-wrap"><tr>
<td style="width:${(297 - sideW).toFixed(1)}mm">
  <table class="b-grid" style="width:${(297 - sideW).toFixed(1)}mm;height:${gridH.toFixed(1)}mm">${rows.join("")}</table>
  ${rainKey(foot, caveat, panels, ctx.pmd)}
</td>
<td class="b-side" style="width:${sideW.toFixed(1)}mm"><table><tr><td>${cols}</td></tr></table></td>
</tr></table></div>` });
}

// The masthead and the colour key are fixed furniture; the maps get what is left of the sheet.
const HEAD_MM = 15.2, KEY_MM = 15.4, MIN_SIDE_MM = 78;
// Five province paragraphs have to sit in one column of a page that cannot grow a second one,
// so the text is budgeted rather than trusted to fit. Measured against the column this layout
// produces (about 126 mm wide, 7 pt type): 620 characters is about seven lines each, which
// fills the column without reaching the foot of it on a busy week.
const WATCH_BUDGET = 620;
// The caveat line is set at 6pt/1.25 in .b-note. A 6pt line box is 6 * 1.25 = 7.5 pt = 2.65 mm,
// and Segoe UI at 6pt averages about 1.1 mm a character in running text. These two are what
// turn the caveat's LENGTH into the height it will need, which the layout has to know before
// it can decide how tall the maps may be.
const CAVEAT_LINE_MM = 2.65, CAVEAT_MM_PER_CH = 1.1;
// One colour key: its 7.4pt title, the 2.8 mm swatch row and the 5.8pt numbers under it.
// A sheet that mixes PMD and ECMWF panels prints two, and the second has to come out of the
// maps' height rather than off the bottom of a page that cannot grow.
const KEY_ROW_MM = 8.6;
/** 2026-12-20T12:00:00+00:00 -> 20 Dec 12Z: the run, in the words a forecaster uses. */
const runStamp = (r) => { const d = new Date(r); return Number.isNaN(+d) ? String(r)
  : `${d.getUTCDate()} ${MON[d.getUTCMonth()]} ${String(d.getUTCHours()).padStart(2, "0")}Z`; };
/** PMD names its runs "20261221000000" rather than in ISO. Same words either way. */
const wrfStamp = (r) => {
  const m = /^(\d{4})(\d{2})(\d{2})(\d{2})/.exec(String(r || ""));
  return m ? `${+m[3]} ${MON[+m[2] - 1]} ${m[4]}Z` : String(r || "");
};
const ordSup = (n) => `${n}<sup>${ordinal(n).slice(String(n).length)}</sup>`;
// Pakistan is UTC+5 and keeps no daylight saving, so a true epoch plus five hours read through
// the UTC getters IS Pakistan wall-clock, on a browser in any timezone. The board's own
// #hourLabel does exactly this; doing it the same way is what keeps the sheet and the screen
// from disagreeing about which three hours a step covers.
const PKT_MS = 5 * 3600e3;
const DOW3 = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** One edge of a rolling window for the MASTHEAD: "22nd Dec, 5 PM". Returns markup - the
 *  ordinal is superscripted - so it may only be placed somewhere that is not escaped. Short
 *  month, because the masthead is set at 15pt and a second line there pushes the whole sheet
 *  down and the credit line off the bottom of a page that cannot grow. */
function pktStamp(ms) {
  const d = new Date(ms + PKT_MS), h = d.getUTCHours(), m = d.getUTCMinutes();
  return `${ordSup(d.getUTCDate())} ${MON[d.getUTCMonth()]}, ${((h + 11) % 12) + 1}`
    + `${m ? `:${String(m).padStart(2, "0")}` : ""} ${h < 12 ? "AM" : "PM"}`;
}

/** The same edge as PLAIN TEXT, for anywhere that is escaped on the way out. */
function pktPlain(ms) {
  const d = new Date(ms + PKT_MS), h = d.getUTCHours();
  return `${d.getUTCDate()} ${MON[d.getUTCMonth()]} ${((h + 11) % 12) + 1}${h < 12 ? "am" : "pm"}`;
}

/** A step inside the window: "Mon 22 Dec 10pm" - the day AND the hour, which is the whole
 *  point of an hour outlook. */
function pktClock(ms) {
  const d = new Date(ms + PKT_MS), h = d.getUTCHours();
  return `${DOW3[d.getUTCDay()]} ${d.getUTCDate()} ${MON[d.getUTCMonth()]} `
    + `${((h + 11) % 12) + 1}${h < 12 ? "am" : "pm"}`;
}

// The level a sentence on this sheet is written about. Advisory is where the board starts
// telling an operator to do something, so it is also where "when does it start" starts.
const HOUR_LEVEL = 2;

/**
 * WHEN, inside a rolling window, a hazard is actually at or above Advisory - read off the
 * board's own 3-hourly lanes (/api/decision-board/hourly/, board_hourly.py).
 *
 * A 72-hour outlook that says "Mon 21-Thu 24 Dec" has answered a question nobody asked: the
 * operator picked hours, and three whole day names is the one thing they already knew. This
 * turns the same board data into "Tue 23 Dec 6am to Tue 23 Dec 6pm".
 *
 * Only the six lanes board_hourly publishes - cold, wind, storm, heat, rain, snow - can be
 * timed this way. They are the weather parameters this sheet is ABOUT, so that is the useful
 * half. Anything else (fog, glacial-lake outburst flooding) has no sub-daily series and keeps
 * its day label rather than being given an invented hour.
 *
 * A step is the END of the three hours it describes, so a run is reported from one step
 * EARLIER than the first step that crosses the level - otherwise the sheet would say the rain
 * starts three hours after it starts.
 */
export function hourRanges(hourly, scope) {
  if (!hourly?.lanes || !scope?.hours || !scope.from) return null;
  const col = new Map((hourly.districts || []).map((n, i) => [n, i]));
  const stepMs = (hourly.step_h || 3) * 3600e3;
  const t0 = scope.from, t1 = scope.from + scope.hours * 3600e3;
  const at = (hourly.steps || []).map((x) => Date.parse(x.time));
  return {
    /** One label for a GROUP of hazards: when any of them is up, across these districts. */
    range(hazards, districts) {
      const lanes = hazards.map((h) => hourly.lanes[h]);
      if (!lanes.length || lanes.some((l) => !l?.levels)) return null;   // all or nothing
      const js = [...districts].map((n) => col.get(n)).filter((j) => j != null);
      if (!js.length) return null;
      let lo = null, hi = null;
      for (let i = 0; i < at.length; i++) {
        const t = at[i];
        if (!Number.isFinite(t) || t > t1) continue;
        const up = lanes.some((l) => {
          const row = l.levels[i];
          return row && js.some((j) => (row[j] || 0) >= HOUR_LEVEL);
        });
        if (!up) continue;
        if (lo == null) lo = t;
        hi = t;
      }
      if (lo == null) return null;              // nothing crosses inside the window
      const a = Math.max(t0, lo - stepMs);
      return a >= hi ? pktClock(hi) : `${pktClock(a)} to ${pktClock(hi)}`;
    },

    /**
     * The same answer for a hazard that has NO 3-hourly series - fog, glacial-lake outburst
     * flooding - from the days it is flagged on, clipped to the window.
     *
     * This is a weaker statement than range() and it is the honest one: the board holds those
     * hazards by the day, so the most that can be said is which HOURS OF THE WINDOW the
     * flagged days occupy. On a 24-hour window a hazard flagged for today alone becomes
     * "Mon 21 Dec 5pm to Tue 22 Dec 12am" rather than the bare "Mon 21 Dec", which is the one
     * thing an operator who picked hours already knew. Nothing is invented: the edges are the
     * window's own and the day's own, never a time the data does not contain.
     */
    clipDays(dates) {
      const ts = dates.map((iso) => Date.parse(`${iso}T00:00:00Z`) - PKT_MS).filter(Number.isFinite);
      if (!ts.length) return null;
      const lo = Math.max(t0, Math.min(...ts));
      const hi = Math.min(t1, Math.max(...ts) + 864e5);
      return lo < hi ? `${pktClock(lo)} to ${pktClock(hi)}` : null;
    },
  };
}

/** The board's 3-hourly district levels. Only an hour outlook asks for them. */
export async function fetchHourly() {
  try {
    const r = await fetch("/api/decision-board/hourly/", { credentials: "same-origin" });
    return r.ok ? await r.json() : null;
  } catch { return null; }                      // no hours is a day label, not a failed report
}

/** One row of colour against the values it stands for. */
function keyRow(title, bounds, colors) {
  const lab = bounds.map((b, i) => (i === bounds.length - 1 ? `${b}+` : `${b}\u2013${bounds[i + 1]}`));
  return `<div class="b-ttl">${esc(title)}</div>
<table class="b-key"><tr>${colors.map((c) => `<td class="sw" style="background:${c}"></td>`).join("")}</tr>
<tr>${lab.map((l) => `<td class="tk">${l}</td>`).join("")}</tr></table>`;
}

/**
 * The keys the sheet prints, in place of the one each panel would have carried.
 *
 * ONE KEY PER RAMP ACTUALLY ON THE SHEET. The ECMWF stops are the renderer's own
 * precipitation ramp; the PMD stops are read off the predictions API, which publishes the
 * table its own PNGs were coloured with. A sheet that mixes the two models prints both, in
 * the order the panels appear, because one key over two ramps would mislabel half the maps
 * and nothing on the page would reveal it.
 */
function rainKey(foot, caveat = "", panels = [], pmd = null) {
  const EB = [0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 40, 50, 75, 100];
  const EC = ["#c6ecff", "#8ad4ff", "#46a6ff", "#1f66e0", "#16a34a", "#7bd84b", "#f1e40c",
              "#ffb000", "#ff7300", "#e6261f", "#a8002f", "#d22cc8", "#8a1fb0", "#ffd6ff"];
  const hasP = panels.some((p) => p.kind === "pmd") && pmd?.stops?.length;
  const hasE = !panels.length || panels.some((p) => p.kind !== "pmd");
  const parts = [];
  if (hasP) {
    const acc = panels.find((p) => p.kind === "pmd")?.acc;
    // "Expected", not "probability". The predictions API reports unit "mm" and its stops are
    // millimetre thresholds (0.01 / 2.5 / 5 / 10 / 25 / 50 / 100), so this ramp is an AMOUNT.
    // Labelling it a probability would have an operator read the top band, 100+, as a
    // percentage - on a sheet whose whole purpose is telling people how much rain is coming.
    parts.push(keyRow(`PMD WRF expected rain in ${acc} hours (mm)`, pmd.stops.map((x) => x[0]),
                      pmd.stops.map(([, c]) => `rgb(${c[0]},${c[1]},${c[2]})`)));
  }
  if (hasE) parts.push(keyRow(`ECMWF rain, and melted snow, in the day (mm)`, EB, EC));
  return `${parts.join("\n")}
${caveat ? `<div class="b-note">${esc(caveat)}</div>` : ""}
<div class="b-foot">${foot}</div>`;
}

/**
 * Fetch the measured field the weekly report needs: district daily means of total precipitation
 * and of snowfall, from the board's own district-report endpoints. Rain is total minus snow, the
 * board's own rule, so the sheet and the board can never disagree about what fell.
 */
export async function fetchRain(doc) {
  const get = async (key) => {
    const r = await fetch(`/api/district-reports/${key}/`, { headers: { Accept: "application/json" } });
    if (!r.ok) throw new Error(`${key}: ${r.status === 202 ? "district values are still being prepared" : `HTTP ${r.status}`}`);
    return r.json();
  };
  const [tp, sf] = await Promise.all([get("ecmwf_total_precip"), get("ecmwf_snowfall")]);
  const nameOf = new Map(doc.districts.map((d) => [d.i, d.name]));
  const snowByDate = Object.fromEntries((sf.frames || []).map((f, i) => [f.date, sf.records[i]?.mean || []]));
  const byDate = {};
  (tp.frames || []).forEach((f, i) => {
    const mean = tp.records[i]?.mean || []; const sm = snowByDate[f.date] || [];
    const row = {};
    mean.forEach((v, k) => {
      const n = nameOf.get(k);
      if (n == null || v == null) return;
      const s = sm[k] || 0;
      row[n] = { rain: Math.max(0, v - s), snow: s };
    });
    byDate[f.date] = row;
  });
  return { byDate, run: tp.run, key: "ecmwf_total_precip" };
}

/**
 * Which PMD WRF accumulation divides a rolling window into three or four panels.
 *
 * ECMWF's open precipitation raster is published ONCE A DAY, so a sheet drawn from it can
 * only ever show whole days however many hours were asked for. PMD WRF publishes rolling
 * 3/6/12/24-hour totals at HOURLY steps, which is what lets a 24-hour sheet show four
 * six-hour maps instead of two day maps. Three or four panels is the readable range on one
 * 297 x 142 mm sheet, which is what picks the accumulation for each window.
 *
 * MEASURED 22 Dec 2026: the PMD run spans 75 h, but it is published once a day and ages, so
 * what it REACHES from now is less - +48 h on the run that was live. A 72-hour sheet
 * therefore cannot be served by PMD alone, which is why planPanels falls back per panel
 * rather than per sheet.
 */
const PMD_FOR = { 24: ["sixtpe", 6], 48: ["twelvetpe", 12], 72: ["daytpe", 24] };

/** The PMD prediction series for one accumulation, or null if it cannot be had. */
export async function fetchPmdSteps(element) {
  try {
    const r = await fetch(`/api/pmd/monitor/predictions/${element}/`, { credentials: "same-origin" });
    if (!r.ok) return null;
    const d = await r.json();
    return d?.steps?.length ? d : null;
  } catch { return null; }          // no sub-daily maps is an ECMWF sheet, not a failed report
}

/**
 * Which picture each panel is, and what its caption says.
 *
 * One place decides BOTH, because a panel whose caption disagrees with its picture is the
 * failure that matters here: the sheet would be showing six hours of PMD rain under a label
 * claiming a whole ECMWF day, and nothing on the page would give it away.
 *
 * A rolling window is cut into equal periods ending on the hour. The grid is aligned to the
 * whole hour at or BEFORE the window opens, so the panels together cover the whole window and
 * a little before it - the board's own rule throughout: it reads early, never late.
 *
 * Where the PMD run has a frame ending on a period's end, that period is a PMD panel. Where it
 * does not - past the run's reach, or because the monitor is stale - the period falls back to
 * the ECMWF day it ends in, and consecutive periods falling into the same day collapse into
 * one panel rather than printing that day twice.
 */
export function planPanels(doc, scope, pmd) {
  const days = doc.outlook?.days || [];
  const cap = (iso) => {
    const d = d8(iso);
    return `${ordSup(d.getDate())} ${MON[d.getMonth()]}`;
  };
  if (!scope.hours) {
    return days.slice(0, scope.days).map((d) => ({ kind: "ecmwf", day: d.day, date: d.date, chip: cap(d.date) }));
  }
  const [el, acc] = PMD_FOR[scope.hours] || [];
  // valid time -> the "<run>_<validtime>" stamp the snapshot endpoint wants
  const byEnd = new Map();
  for (const st of (pmd?.steps || [])) {
    const t = Date.parse(`${st.date}Z`);                 // the API's times are naive UTC
    const m = /_(\d{14})_(\d{14})\.png$/.exec(st.url || "");
    if (Number.isFinite(t) && m) byEnd.set(t, `${m[1]}_${m[2]}`);
  }
  const t0 = Math.floor(scope.from / 36e5) * 36e5;       // align the grid to a whole hour
  const n = acc ? Math.round(scope.hours / acc) : 0;
  const clock = (ms) => { const d = new Date(ms + PKT_MS), h = d.getUTCHours();
    return `${((h + 11) % 12) + 1}${h < 12 ? "am" : "pm"}`; };
  const dayAt = (ms) => {
    const d = new Date(ms + PKT_MS - 1);                 // the last instant belongs to its own day
    const iso = `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")}`;
    return days.find((x) => x.date === iso) || null;
  };
  const out = [];
  for (let i = 1; i <= n; i++) {
    const to = t0 + i * acc * 36e5, from = to - acc * 36e5;
    const stamp = byEnd.get(to);
    if (stamp) {
      // A period that crosses midnight names BOTH days: "21 Dec 5pm - 22 Dec 5pm", never
      // "21 Dec, 5pm-5pm", which reads as a day that lasted no time at all.
      //
      // Kept SHORT, and without the week's superscript ordinals: the caption bar is as wide
      // as one panel, which is about 48 mm of usable width on a four-panel sheet, and a
      // caption that wraps to two lines takes that height off every map on the sheet. The
      // accumulation is not repeated here because the colour key above states it once.
      const a = isoDay(from), b = isoDay(to - 1);
      const span = a === b ? `${plainDay(a)}, ${clock(from)}\u2013${clock(to)}`
        : `${plainDay(a)} ${clock(from)} \u2013 ${plainDay(b)} ${clock(to)}`;
      out.push({ kind: "pmd", el, acc, stamp, from, to, chip: `${span} \u00b7 PMD` });
      continue;
    }
    const d = dayAt(to);
    if (!d || out.some((x) => x.kind === "ecmwf" && x.day === d.day)) continue;
    out.push({ kind: "ecmwf", day: d.day, date: d.date, chip: `${plainDay(d.date)}, whole day \u00b7 ECMWF` });
  }
  return out.length ? out : days.slice(0, scope.days).map((d) =>
    ({ kind: "ecmwf", day: d.day, date: d.date, chip: `${plainDay(d.date)}, whole day \u00b7 ECMWF` }));
}

/** "21 Dec" - no superscript, for captions that have to fit one panel's width. */
function plainDay(iso) { const d = d8(iso); return `${d.getDate()} ${MON[d.getMonth()]}`; }

/** The Pakistan calendar day an instant falls in, as the board writes dates. */
function isoDay(ms) {
  const d = new Date(ms + PKT_MS);
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")}`;
}

/** The day panels: the board's own frame renderer, one request per panel, cached on disk. */
export async function fetchPanels(doc, scope) {
  const el = scope.hours && PMD_FOR[scope.hours] ? PMD_FOR[scope.hours][0] : null;
  const pmd = el ? await fetchPmdSteps(el) : null;
  const plan = planPanels(doc, scope, pmd);
  const out = [];
  for (const p of plan) {
    // bare: no title band and no legend. The sheet captions each map itself and prints one
    // key, where a key per panel would be several unreadable duplicates.
    // dark + dlabels: the Watch is a navy sheet, so a white panel sits badly on it, and the
    // panels are the only place the sheet names a district. The palette is read from the
    // Alidade Smooth Dark basemap the board already offers, so print and screen agree. A PMD
    // panel is always bare, so its endpoint does not take the flag.
    const url = p.kind === "pmd"
      ? `/api/district-reports/pmd/${p.el}/snapshot/${p.stamp}.png?dark=1&dlabels=1`
      : `/api/district-reports/ecmwf_total_precip/snapshot/${p.day}.png?bare=1&dark=1&dlabels=1`;
    try {
      const r = await fetch(url);
      if (!r.ok) continue;
      out.push({ ...p, ...(await withSize(await r.blob())) });
    } catch { /* a missing frame is a missing panel, not a failed report */ }
  }
  return { panels: out, pmd };
}

/** The NDMA crest for the Weekly Watch masthead, read once and carried inside the file. */
let _crest;
async function fetchCrest() {
  if (_crest !== undefined) return _crest;
  try {
    const r = await fetch(ndmaLogo);
    _crest = r.ok ? await withSize(await r.blob()) : null;
  } catch { _crest = null; }            // a sheet with no crest still goes out
  return _crest;
}

/* ============================================================ C - Advisory */

// The provinces as NDMA's advisory letters name and order them - Balochistan first, because the
// westerly waves that drive Pakistan's winter weather arrive there first, and Sindh last.
export const ADVISORY_ORDER = [
  ["Balochistan", ["Balochistan"]],
  ["Khyber-Pakhtunkhwa", ["Khyber Pakhtunkhwa"]],
  ["Punjab/Islamabad", ["Punjab", "Federal Capital"]],
  ["Kashmir/ Gilgit-Baltistan", ["Azad Kashmir", "Gilgit Baltistan"]],
  ["Sindh", ["Sindh"]],
];

/**
 * The NDMA weather-advisory letter. Unlike the weekly report this one is general: paragraph 1
 * states the weather province by province, and every other lane the board carries - air
 * pollution, fire danger, food insecurity, drought, river floods, glacial-lake floods, rough
 * seas - follows on the same line. Paragraphs 2 and 3 are built from `copy[h].impact[level]` and
 * `copy[h].action`, which exist for all eighteen hazards, so a lane the board gains tomorrow
 * appears here with no change to this file.
 *
 * ctx: { doc, rain, mapImgs:[{src,w,h,caption}] }
 */
export function buildAdvisoryHtml(ctx) {
  const { doc, rain, mapImgs = [] } = ctx;
  const span = Math.min(...WX.map((h) => horizonFor(doc, h)));
  const days = (doc.outlook?.days || []).filter((d) => d.day <= span);
  const first = days[0]?.date; const last = days[days.length - 1]?.date;
  const national = rollUp(doc, days, null);

  // The lead hazards of the whole country, worst first - these drive paragraphs 2 and 3.
  const lead = [...national.values()].sort(leadOrder(doc)).slice(0, 4);
  const subject = listed(lead.slice(0, 2).map((s) => doc.hazards[s.h] || s.h));

  const items = ADVISORY_ORDER.map(([label, names]) => {
    const { html, byh } = provinceWeather(doc, label, names, days, rain,
      { rich: true, keep: 24, budget: 1e6 });
    return `<li><u class="blue">${esc(label)}</u>: ${html}${standingLanes(doc, byh)}</li>`;
  }).join("");

  // Paragraph 2 - likely impacts. The board's own impact wording, at the level each lane reaches.
  const impacts = lead.map((s) => {
    const cp = doc.outlook?.copy?.[s.h] || {};
    const txt = cp.impact?.[String(s.lvl)];
    if (!txt) return "";
    return `<li><span class="red">${esc(doc.hazards[s.h] || s.h)}</span> at
      <b>${esc(doc.ladder[s.lvl])}</b>: ${esc(txt)}
      ${s.sit.length ? ` <b>${esc(s.sit[0].label)}:</b> ${esc(s.sit[0].what)}` : ""}</li>`;
  }).filter(Boolean).join("");

  // Paragraph 3 - safety measures. Again the board's own, one block per lead hazard.
  const safety = lead.map((s) => {
    const cp = doc.outlook?.copy?.[s.h] || {};
    const txt = cp.action_by_level?.[String(s.lvl)] || cp.action;
    if (!txt) return "";
    const li = String(txt).split(/(?<=\.)\s+/).filter((x) => x.trim()).map((x) => `<li>${esc(x)}</li>`).join("");
    return `<li><u>${esc(doc.hazards[s.h] || s.h)}</u><ol class="lv3">${li}</ol></li>`;
  }).filter(Boolean).join("");

  const maps = mapImgs.map((m) => `<figure style="margin:6pt 0"><img class="map" src="${m.src}" alt="">
    <figcaption style="font-size:8pt;margin-top:2pt">${esc(m.caption || "")}</figcaption></figure>`).join("");

  const pg = (n, of) => `<div class="pg">Page <b>${n}</b> of <b>${of}</b></div>`;

  return page({
    title: "NDMA — Advisory", cls: "adv",
    watermark: "DRAFT · NOT AN ISSUED ADVISORY",
    body: `
${pg(1, 3)}
<div class="imm">MOST IMMEDIATE</div>
<div class="letterhead">
  <div class="crest"><span>Government of Pakistan<br>state emblem<br>[supply file]</span></div>
  <div class="org">
    <div class="l1">[File No.]–NDMA (MW/ Weather Advisory)</div>
    <div class="hdr">Government of Pakistan</div>
    <div class="hdr">Prime Minister’s Office</div>
    <div class="hdr">National Disaster Management Authority (HQ)</div>
    <div class="l1">Main Murree Road Near ITP Office, Islamabad</div>
  </div>
  <img class="crest" src="${ndmaLogo}" alt="NDMA" onerror="this.style.visibility='hidden'">
</div>
<div style="text-align:right">Dated: <b>${esc(longDate(String(doc.today || first)))}</b></div>
<p style="margin:9pt 0"><b>Subject:</b>&nbsp;&nbsp;<u><b>${esc(subject)} Predicted in Parts of the
Country from ${esc(first ? longDate(first) : "")} to ${esc(last ? longDate(last) : "")}</b></u></p>

<p>The <span class="blue">ECMWF IFS</span> forecast run of
<span class="blue">${esc(rain?.run || doc.generated_at || "")}</span>, cross-checked against the other
centres the board reads, indicates a weather system affecting the country from
<span class="red">${esc(first ? longDate(first) : "")} to ${esc(last ? longDate(last) : "")}</span>.
Under the influence of this system, the position province by province is as follows. Amounts are
not repeated here: they are on the maps at Annex&nbsp;A and in their legends.</p>
<ol class="lv1">${items}</ol>

${pg(2, 3)}
<p>2.&nbsp;&nbsp;Under the influence of this system, the following are likely impacts:</p>
<ol class="lv1">${impacts || "<li>The board carries no impact wording for the leading lanes.</li>"}</ol>
<p>3.&nbsp;&nbsp;Keeping in view the aforesaid situation, the general public is advised to follow
the safety measures mentioned below:</p>
<ol class="lv1">${safety || "<li>The board carries no action wording for the leading lanes.</li>"}</ol>
<p>4.&nbsp;&nbsp;In this regard, all concerned Federal Ministries and Departments, the respective
Provincial Governments and their line departments including PDMAs / GBDMA / SDMA / ICT
Administration, DDMAs and local administrations are advised to activate round-the-clock monitoring
through their Emergency Operation Centres, to disseminate this advisory to all concerned, and to
generate Situation Reports on any major incident.</p>
<p>5.&nbsp;&nbsp;<b><u>Press Information Department Only</u></b>. With the request for wider
circulation and public awareness.</p>
<div class="sig">([Name])<br>[Designation]<br>Tel No: […]<br>Fax No: […]</div>
<p style="margin-top:14pt;font-size:9.4pt;color:#555">The board does not sign an advisory. The file
number, the signature block and the distribution list are NDMA’s, and are left blank here by
design rather than copied from a previous advisory.</p>

${pg(3, 3)}
<div style="text-align:center;font-weight:700;text-decoration:underline;margin-bottom:5pt">Annex&nbsp;A</div>
${maps}
${methodNote(doc, lead.map((s) => s.h))}` });
}

/* ============================================================ export */

/**
 * The formats a report can come out in. The reader chooses before pressing a report button;
 * nothing is hidden behind a modifier key.
 *
 * Two of the three are EDITABLE after download, which is the point: a draft advisory that cannot
 * be amended is of no use to a duty officer who has to change a district, a date or a line of
 * guidance before it goes out. The page is plain HTML with plain CSS and no scripting, so Word
 * opens it as an ordinary document and every paragraph, table and heading can be edited in place.
 * PDF is the last step, not the working copy.
 */
export const REPORT_FORMATS = [
  ["pdf", "PDF", "Opens the print dialogue \u2014 choose Save as PDF. Final copy; not editable afterwards."],
  ["word", "Word", "A .doc you can edit in Word or LibreOffice, with the maps inside the file."],
  ["html", "Web page", "A single self-contained .html with the maps embedded. Edit in any editor or browser, then print it."],
];

export const REPORT_KINDS = {
  advisory: { label: "Advisory", title: "Advisory \u2014 NDMA letter format, every hazard the board carries" },
  weekly: { label: "Weekly weather report", title: "Weekly weather report \u2014 the meteorological parameters only" },
  alert: { label: "Alert report", title: "Alert report \u2014 one hazard, one region, NDMA DEW sheet" },
};

/**
 * The live map canvas. NCOP creates the map with preserveDrawingBuffer, so it can be read back.
 *
 * With `bounds`, the map is FRAMED on them first and the picture is cropped to that frame. Both
 * halves are needed. Framing alone leaves the province sitting in the middle of a wide screen
 * canvas with empty basemap down each side, because the window's shape has nothing to do with
 * the province's; cropping alone cannot zoom in. The camera is put back exactly where the
 * operator left it, in a `finally`, so a failed read never strands their map over one province.
 */
async function mapPicture(map, bounds) {
  const canvas = map?.getCanvas?.();
  if (!canvas) return null;
  let cam = null;
  try {
    if (bounds) {
      cam = { center: map.getCenter(), zoom: map.getZoom(),
              bearing: map.getBearing?.() || 0, pitch: map.getPitch?.() || 0 };
      map.fitBounds(bounds, { padding: MAP_PAD, bearing: 0, pitch: 0, duration: 0, animate: false });
      await mapSettled(map);
    }
    const shot = bounds ? cropToBounds(map, canvas, bounds) : canvas;
    const blob = await new Promise((res) => (shot.toBlob ? shot.toBlob(res, "image/png") : res(null)));
    return blob ? await withSize(blob) : null;
  } catch { return null; } finally {
    if (cam) { try { map.jumpTo(cam); } catch { /* the operator's view is not worth throwing over */ } }
  }
}

// Screen pixels of basemap left around the region. Small: the point of the frame is that the
// province fills the picture.
const MAP_PAD = 18;

/** Tiles in, transitions done - or four seconds, whichever comes first. A report is not held up. */
const mapSettled = (map) => new Promise((res) => {
  let done = false;
  const fin = () => { if (done) return; done = true; clearTimeout(t); try { map.off("idle", fin); } catch { /* */ } res(); };
  const t = setTimeout(fin, 4000);
  map.once("idle", fin);
});

/**
 * The part of the canvas the region occupies, as its own canvas. The projection is read from
 * the map AFTER it has been framed, so this is where the region really landed rather than
 * where it was asked to land. Clamped to the canvas, and the whole canvas is returned if the
 * crop comes out degenerate - a report with a wide map beats a report with no map.
 */
function cropToBounds(map, canvas, [[w, s], [e, n]]) {
  try {
    const a = map.project([w, n]); const b = map.project([e, s]);
    const k = canvas.width / (canvas.clientWidth || canvas.width);   // CSS px -> drawing buffer px
    const pad = MAP_PAD * 0.5;
    const x0 = Math.max(0, Math.floor((Math.min(a.x, b.x) - pad) * k));
    const y0 = Math.max(0, Math.floor((Math.min(a.y, b.y) - pad) * k));
    const x1 = Math.min(canvas.width, Math.ceil((Math.max(a.x, b.x) + pad) * k));
    const y1 = Math.min(canvas.height, Math.ceil((Math.max(a.y, b.y) + pad) * k));
    if (x1 - x0 < 80 || y1 - y0 < 80) return canvas;
    const out = document.createElement("canvas");
    out.width = x1 - x0; out.height = y1 - y0;
    out.getContext("2d").drawImage(canvas, x0, y0, out.width, out.height, 0, 0, out.width, out.height);
    return out;
  } catch { return canvas; }
}

const src = (pic, word) => (word ? `file:///C:/ncop-ecmwf/map${word}.png` : `data:image/png;base64,${pic.b64}`);

/**
 * The picture an alert sheet carries: the hazard's OWN forecast field where the board has one,
 * drawn by the district-report renderer and framed on the alert's region; otherwise the board's
 * map as it stands on screen.
 *
 * The server render is preferred for the lanes that have one, and not only because it is the
 * right picture. It is drawn at the renderer's full width for the region asked for, so a
 * one-province alert comes out at four or five times the detail a photograph of the screen has,
 * with the district names, the roads, the scale bar and the legend all drawn to that frame. It
 * also does not depend on what the operator happens to have switched on.
 *
 * Every failure falls through to the screen rather than to no map: the frame may be past the end
 * of the layer (the board reads further ahead than the map slider does), the renderer may still
 * be warming up, and neither is a reason to issue an alert with nothing to look at.
 */
async function alertMap(ctx, sc, map) {
  const shot = async () => {
    const pic = await mapPicture(map, sc.bounds);
    return pic && { ...pic, note: "" };               // the builder writes the board's own caption
  };
  const spec = ALERT_MAP[ctx.hazard];
  if (!spec || !sc.s || !sc.bounds) return shot();
  const [[w, s_], [e, n]] = sc.bounds;
  const bbox = `${w.toFixed(3)},${s_.toFixed(3)},${e.toFixed(3)},${n.toFixed(3)}`;
  const base = `${window.location.origin}/api/district-reports/${spec[0]}`;
  // The key is wanted with the picture, not after it: a map whose colours cannot be read is
  // not worth printing, so if the key cannot be had the sheet falls back to the screen, where
  // the board's own five-level legend is at least something the reader already knows.
  const key = await fetch(`${base}/legend.json`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
  if (!key?.legend?.length) return shot();
  // The first day the hazard is actually on, then today. The board reads out to fifteen days
  // and the map layer does not, so a far-out alert asks for a frame that is not there.
  const want = [...new Set([Math.min(...sc.s.days), 0])];
  for (const day of want) {
    try {
      const r = await fetch(`${base}/snapshot/${day}.png?bare=1&dlabels=1&bbox=${bbox}`);
      if (!r.ok) continue;
      const date = sc.days.find((d) => d.day === day)?.date;
      return { ...(await withSize(await r.blob())), note: spec[1], legend: key.legend,
               title: key.title + (key.unit ? ` (${key.unit})` : ""),
               when: date ? longDate(date) : "" };
    } catch { /* try the next frame, then the screen */ }
  }
  return shot();
}

/**
 * The downloadable web page. Same document, with two things added for someone who will edit it:
 * the watermark becomes removable (it is the one thing a cleared draft needs to lose) and a short
 * note at the top says the file is editable and how to turn it back into a PDF. The note is
 * marked `data-ncop-note` and prints away, so deleting it is optional.
 */
export function editableHtml(html) {
  const note = `<div data-ncop-note style="font:12px/1.5 'Segoe UI',Arial;background:#f3f6fb;
    border:1px solid #c9d2de;border-radius:4px;padding:8px 11px;margin:10px">
    <b>This file is editable.</b> Open it in Word or LibreOffice, or in any text editor, and change
    the text, districts, dates or guidance as needed \u2014 it is plain HTML with no scripting.
    To issue it, print to PDF from the browser. The <b>DRAFT</b> watermark is the
    <code>&lt;div class="wm"&gt;</code> near the top: delete that line once the document is cleared.
    This grey note does not print and may be deleted.
    </div>`;
  return html
    .replace("</style>", `  @media print { [data-ncop-note] { display:none !important; } }\n</style>`)
    // OUTSIDE the sheet, not inside it. The Weekly Watch is a fixed 142 mm tall and clips what
    // overflows, so a note pushed in at the top would shove the masthead off the sheet on screen.
    // It prints the same either way: the note is display:none in print.
    .replace(/(<div class="rpt[^"]*">)/, `${note}$1`);
}

/**
 * kind: "advisory" | "weekly" | "alert".  format: "pdf" | "word" | "html".
 * ctx: { doc, hazard?, provinces?, regionLabel? }
 */
export async function exportBoardReport(kind, ctx, format, map) {
  const { doc } = ctx;
  const stamp = String(doc.generated_at || "").replace(/[^0-9]/g, "").slice(0, 12);
  let name = `ncop-${kind}-${stamp}`;
  let win = null;
  if (format === "pdf") {                   // opened inside the click's user activation
    win = window.open("", "_blank", "width=1150,height=860");
    if (win) win.document.write(`<p style="font:14px Segoe UI,Arial;padding:24px">Preparing the ${esc(REPORT_KINDS[kind].label.toLowerCase())}\u2026</p>`);
  }
  try {
    // Only the Word package needs its pictures named and carried separately; PDF and the web
    // page both inline them, so the .html file is one file and stays one file when it is moved.
    const word = format === "word";
    const pics = new Map();
    let html;

    if (kind === "weekly") {
      // The weather sheet follows the board's timescale: a rolling window makes it a 24, 48 or
      // 72-hour outlook over the days that window touches, in the same format. The file is
      // named for what it IS, so a 24-hour outlook does not reach a registry as "weekly".
      const scope = watchScope(ctx.win);
      name = `ncop-${scope.slug}-${stamp}`;
      // The 3-hourly lanes are fetched ONLY for a rolling window: a week has nothing to time
      // to the hour, and the call is a 266 kB payload the weekly sheet would never read.
      const [rain, got, crest, hourly] = await Promise.all([
        fetchRain(doc), fetchPanels(doc, scope), fetchCrest(),
        scope.hours ? fetchHourly() : Promise.resolve(null)]);
      const { panels, pmd } = got;
      if (!panels.length) throw new Error("no forecast frames are available yet \u2014 the district values are still being prepared");
      panels.forEach((p, i) => pics.set(`wk${i}`, p));
      // The masthead crest travels WITH the file. A .doc gets mailed and a saved .html gets
      // moved; a bundle URL would be a broken image the moment either left this origin.
      if (crest) pics.set("wklogo", crest);
      html = buildWeeklyHtml({ doc, rain, scope, pmd, hours: hourRanges(hourly, scope),
        logo: crest ? src(crest, word ? "wklogo" : null) : "",
        panels: panels.map((p, i) => ({ ...p, src: src(p, word ? `wk${i}` : null) })) });
    } else if (kind === "advisory") {
      const rain = await fetchRain(doc).catch(() => null);
      const pic = await mapPicture(map);
      if (pic) pics.set("adv", pic);
      html = buildAdvisoryHtml({ doc, rain,
        mapImgs: pic ? [{ src: src(pic, word ? "adv" : null), caption: "The board as shown on screen at the time of issue." }] : [] });
    } else {
      // Framed on the province the alert is about, decided once here so the picture and the
      // heading cannot disagree about which region the sheet covers.
      const sc = alertScope(ctx);
      // Named for the window it covers, for the same reason the weather sheet is: a 24-hour
      // alert must not reach a registry as though it spoke for the hazard's whole horizon.
      name = `ncop-alert-${sc.scope.slug}-${stamp}`;
      const [pic, crest] = await Promise.all([alertMap(ctx, sc, map), fetchCrest()]);
      if (pic) pics.set("alert", pic);
      if (crest) pics.set("alogo", crest);
      html = buildAlertHtml({ ...ctx, logo: crest ? src(crest, word ? "alogo" : null) : "",
        mapImg: pic && { ...pic, b64: undefined, src: src(pic, word ? "alert" : null) } });
    }

    if (word) download(wordMhtml(html, pics), "application/msword", `${name}.doc`, false);
    else if (format === "html") download(editableHtml(html), "text/html;charset=utf-8", `${name}.html`, false);
    else printHtml(html, win);
  } catch (e) {
    if (win && !win.closed) win.close();
    throw e;
  }
}
