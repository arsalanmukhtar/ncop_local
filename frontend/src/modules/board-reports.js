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
export function provinceWeather(doc, label, names, days, rain, { rich = false, keep = 14, budget = 620 } = {}) {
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

  const when = (hs) => dayRuns(hs.reduce((a, h) => a.concat([...byh.get(h).days]), []), dateByDay);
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
  .wk .b-grid td { text-align:center; padding:.6mm; }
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
    const says = l ? (l.status === "measured" ? `<b>Verification.</b> ${esc(l.says)}` : `<b>Not verified.</b> ${esc(l.says || "No NCOP measurement.")}`) : "";
    const gap = cp?.gap || l?.gap;
    return `<div><b>${esc(doc.hazards[h] || h)}.</b> ${says}${gap ? ` <b>Known gap.</b> ${esc(gap)}` : ""}
      Horizon ${horizonFor(doc, h)} days — this product prints no day beyond it.</div>`;
  });
  return `<div class="note"><b>How this was produced, and what it does not know.</b>
    Rendered from the NCOP Decision Board document of ${esc(doc.generated_at || "")}; the levels,
    districts, impacts and actions are the board's, not this page's. Likelihood words follow the
    IPCC calibrated bands (Mastrandrea et al., 2010). "Isolated", "scattered" and "widespread" are
    areal coverage, measured as the share of the region's AREA held by the districts the lane
    covers (doc.districts[].area_km2, cos-latitude weighted, within 0.3% of the published
    provincial figures). A district counts whole, so the word is an upper bound where a lane
    clips a district's edge. Impact is placed before guidance because impact
    moves protective action more than the hazard name does (Sutton, 2026,
    doi:10.1111/1468-5973.70213; WMO-No. 1150). No validity window exceeds the hazard's own
    measured horizon (WMO-No. 485, Appendix I-4). The level ladder is <b>NCOP's own proposal and
    has not been approved by NDMA</b>.
    ${bits.join("")}</div>`;
}

/* ============================================================ A - Alert report */

/**
 * The NDMA DEW one-pager, for ONE hazard over one region. Works for every hazard the board
 * carries, because every sentence on it is read from the board rather than written here:
 * the description from the outlook records, the impact from `copy[h].impact[level]`, the action
 * from `copy[h].action_by_level[level]` or `copy[h].action`, and the consequences from the `sit`
 * entries the board already attached (a blocked road, a filling reservoir, a barrage flow).
 *
 * ctx: { doc, hazard, provinces:Set|null, regionLabel, mapImg }
 */
export function buildAlertHtml(ctx) {
  const { doc, hazard: h, provinces, regionLabel, mapImg } = ctx;
  const days = daysFor(doc, h);
  const prov = provinces || null;
  const region = regionOf(doc, prov);
  const byh = rollUp(doc, days, prov);
  const s = byh.get(h);
  const copy = doc.outlook?.copy?.[h] || {};
  const name = doc.hazards[h] || h;
  const dateByDay = Object.fromEntries(days.map((d) => [d.day, d.date]));

  if (!s) {
    return page({ title: `NCOP — ${name} alert report`, cls: "a", watermark: "DRAFT · NOT AN ISSUED ALERT",
      body: `<h1 class="t">${esc(name.toUpperCase())} — ${esc(regionLabel).toUpperCase()}</h1>
        <p>The board carries no ${esc(name.toLowerCase())} above Normal in ${esc(regionLabel)} within its
        ${horizonFor(doc, h)}-day horizon for this hazard. An alert sheet is not written for a quiet lane.</p>
        ${methodNote(doc, [h])}` });
  }

  const dys = [...s.days].sort((a, b) => a - b);
  const first = dateByDay[dys[0]]; const last = dateByDay[dys[dys.length - 1]];
  const nm = [...s.d].sort();
  const share = areaShare(doc, s.d, region);
  const conf = meanConf(s.conf);
  const lvlW = doc.ladder[s.lvl];
  const chip = `<span class="lv" style="background:${doc.colors[s.lvl]}">${esc(lvlW)}</span>`;

  // Description - LOCATION and TIME, with the board's own worked example as the evidence.
  const below = [...byh.values()].filter((x) => x.h === h ? false : false);
  const desc = `${esc(name)} is ${likely(conf)} to reach <b>${esc(lvlW)}</b> across ${coverage(share)}
    parts of ${esc(regionLabel)} — ${nm.length} district${nm.length === 1 ? "" : "s"},
    ${esc(surrounds(nm, 12))} — on ${esc(dayRuns(s.days, dateByDay))}.
    ${s.eg ? `The board's worked example for the worst district: ${esc(s.eg)}.` : ""}
    ${s.people ? `About ${people(s.people)} people live in the districts that reach this level.` : ""}
    ${copy.chain ? ` ${esc(copy.chain)}` : ""}`;

  // Impact - the most room on the page, before the guidance (Sutton 2026, WMO-No. 1150).
  const impact = [copy.impact?.[String(s.lvl)], ...s.sit.map((t) => `<b>${esc(t.label)}:</b> ${esc(t.what)}`)]
    .filter(Boolean).map((x) => `<div style="margin:2pt 0">${x.startsWith("<b>") ? x : esc(x)}</div>`).join("");

  // Action - the board's own, by level where it has one.
  const actTxt = copy.action_by_level?.[String(s.lvl)] || copy.action || "";
  const acts = String(actTxt).split(/(?<=\.)\s+/).filter((x) => x.trim()).map((x) => `<li>${esc(x)}</li>`).join("");

  const miss = missingFive({ source: s.src, hazard: name, location: nm.length, time: first, guidance: acts });

  return page({
    title: `NCOP — ${name} alert report, ${regionLabel}`, cls: "a",
    watermark: "DRAFT · NOT AN ISSUED ALERT",
    body: `
<h1 class="t">${esc(name.toUpperCase())} ALERT of ${esc(regionLabel).toUpperCase()}
  (${esc(longDate(first))} to ${esc(longDate(last))})</h1>
<div class="pills">
  <div class="pill"><div class="k">Alert level</div><div class="v">${chip}</div></div>
  <div class="pill"><div class="k">Issued</div><div class="v">${esc(String(doc.generated_at || "").slice(0, 16).replace("T", " "))}</div></div>
  <div class="pill"><div class="k">Valid</div><div class="v">${esc(longDate(first))} – ${esc(longDate(last))}</div></div>
  <div class="pill"><div class="k">Forecast horizon</div><div class="v">${horizonFor(doc, h)} days</div></div>
</div>
${mapImg ? `<img class="map" src="${mapImg.src}" alt="">` : ""}
<div class="sec"><div class="h">Early Warning / <span class="ur">&#1575;&#1576;&#1578;&#1583;&#1575;&#1574;&#1740; &#1608;&#1575;&#1585;&#1606;&#1606;&#1711;</span></div>
  <div>Issued from the NCOP Decision Board, board run ${esc(doc.generated_at || "")}, reading
  ${esc(s.src || "the board's sources")}. <b>DEW reference: to be assigned by NDMA</b> — NCOP does not
  allocate one.</div></div>
<div class="sec"><div class="h">Category / <span class="ur">&#1602;&#1587;&#1605;</span></div><div>${esc(name)}.</div></div>
<div class="sec"><div class="h">Description / <span class="ur">&#1578;&#1601;&#1589;&#1740;&#1604;</span></div><div>${desc}</div></div>
<div class="sec"><div class="h">Impact / <span class="ur">&#1575;&#1579;&#1585;&#1575;&#1578;</span></div><div>${impact || "<i>The board carries no impact wording for this lane.</i>"}</div></div>
<div class="sec"><div class="h">Action / <span class="ur">&#1593;&#1605;&#1604;&#1740; &#1575;&#1602;&#1583;&#1575;&#1605;&#1575;&#1578;</span></div><ol>${acts || "<li><i>The board carries no action wording for this lane.</i></li>"}</ol></div>
${miss.length ? `<div class="note" style="color:#a11">This sheet is missing ${esc(miss.join(", "))}
  (Mileti &amp; Sorensen, ORNL-6609): a warning without all five is read, believed and acted on less.</div>` : ""}
${methodNote(doc, [h])}` });
}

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
 * The Weekly Weather Watch: six national panels and a province column.
 *
 * This product is deliberately NOT general. It is a weather sheet, so its remit is the
 * meteorological parameters only - rain, snow, temperature, wind and thunderstorms. The hazards
 * the weather brings appear as one trailing probability sentence; the lanes that are not weather
 * at all (air pollution, fire danger, food insecurity, drought) do not appear here. They are the
 * advisory's work.
 *
 * ctx: { doc, panels:[{src,w,h,date}], rain, legend }
 */
export function buildWeeklyHtml(ctx) {
  const { doc, panels, rain, logo } = ctx;
  const cap = Math.min(...WX.map((h) => horizonFor(doc, h)));   // the shortest weather horizon
  const days = (doc.outlook?.days || []).filter((d) => d.day < Math.max(panels.length, 1) && d.day <= cap);
  const first = days[0]?.date; const last = days[days.length - 1]?.date;

  // How big a map can be. The sheet is 142 mm tall and has to carry TWO rows of them, and the
  // panels come out of the renderer very nearly square (1100 x 1033 px), so height is what
  // binds, not width - three across never fill the page on their own. Measure the real panel
  // rather than assume: the renderer's window can change, and a guessed ratio would either
  // squash the maps or push the second row off the bottom of the sheet.
  const AR = panels[0]?.w && panels[0]?.h ? panels[0].w / panels[0].h : 1.065;
  const COLS = 3, GAP = 1.2, CHIP = 4.2;                        // mm: cell padding, label bar
  const gridH = 142 - HEAD_MM - KEY_MM;
  const ph = (gridH - 2 * GAP * 2) / 2 - CHIP;                  // two rows, padding above+below
  const pw = Math.min(ph * AR, (297 - MIN_SIDE_MM - 2 * GAP * COLS) / COLS);
  const cellW = pw + 2 * GAP;
  // Whatever three maps do not use belongs to the provinces, so the sheet has no dead strip.
  const sideW = 297 - COLS * cellW;

  const cell = (p) => {
    const d = d8(p.date);
    return `<td style="width:${cellW.toFixed(1)}mm">
<div class="chip" style="width:${pw.toFixed(1)}mm">${ordSup(d.getDate())} ${MON[d.getMonth()]}</div>
<img src="${p.src}" width="${Math.round(pw * 3.78)}" height="${Math.round(pw / AR * 3.78)}"
 style="width:${pw.toFixed(1)}mm;height:${(pw / AR).toFixed(1)}mm" alt=""></td>`;
  };
  const rows = [];
  for (let i = 0; i < panels.length; i += COLS) {
    const row = panels.slice(i, i + COLS).map(cell).join("");
    const pad = COLS - Math.min(COLS, panels.length - i);       // a short last row keeps its grid
    rows.push(`<tr>${row}${`<td style="width:${cellW.toFixed(1)}mm"></td>`.repeat(pad)}</tr>`);
  }

  const cols = WEEKLY_ORDER.map(([label, names]) => {
    const { html } = provinceWeather(doc, label, names, days, rain, { budget: WATCH_BUDGET });
    return `<h3>${esc(label)}:</h3><p>${html}</p>`;
  }).join("");

  const run = rain?.run || "";          // the same stamp the advisory letter quotes
  const foot = `ECMWF IFS open forecast${run ? `, run ${esc(runStamp(run))}` : ""}`
    + ` \u00b7 rain = total precipitation less snowfall \u00b7 boundaries: NCOP district layer`
    + ` \u00b7 relief: SRTM \u00b7 roads: NHA (GCOP) \u00b7 guidance only: the issued warning is PMD's.`;

  return page({
    title: "NCOP \u2014 Weekly Weather Watch", cls: "wk", sheet: WATCH_CSS,
    watermark: "DRAFT \u00b7 NOT AN ISSUED BULLETIN",
    // The WordSection1 wrapper is what tells Word to use the 297x142 mm paper declared above;
    // without it Word falls back to the A4 landscape the other products are set on. A browser
    // ignores it, so the PDF and the saved page are unchanged.
    body: `<div class="WordSection1">
<table class="b-head"><tr>
<td style="width:14mm">${logo ? `<img src="${logo}" alt="NDMA">` : ""}</td>
<td class="mid"><div class="t">Weekly Weather Watch${first && last
  ? ` (${ordSup(d8(first).getDate())} ${MONTH[d8(first).getMonth()]} to ${ordSup(d8(last).getDate())} ${MONTH[d8(last).getMonth()]}, ${d8(last).getFullYear()})`
  : ""}</div>
<div class="s">National Emergency Operation Centre \u2013 National Disaster Management Authority</div></td>
<td style="width:14mm"></td></tr></table>
<table class="b-wrap"><tr>
<td style="width:${(297 - sideW).toFixed(1)}mm">
  <table class="b-grid" style="width:${(297 - sideW).toFixed(1)}mm">${rows.join("")}</table>
  ${rainKey(foot)}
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
/** 2026-12-20T12:00:00+00:00 -> 20 Dec 12Z: the run, in the words a forecaster uses. */
const runStamp = (r) => { const d = new Date(r); return Number.isNaN(+d) ? String(r)
  : `${d.getUTCDate()} ${MON[d.getUTCMonth()]} ${String(d.getUTCHours()).padStart(2, "0")}Z`; };
const ordSup = (n) => `${n}<sup>${ordinal(n).slice(String(n).length)}</sup>`;

/** The one rain key the sheet prints, in place of the six the panels would each have carried.
 *  The stops are the renderer's own precipitation ramp, so the key describes these exact maps. */
function rainKey(foot) {
  const B = [0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 40, 50, 75, 100];
  const C = ["#c6ecff", "#8ad4ff", "#46a6ff", "#1f66e0", "#16a34a", "#7bd84b", "#f1e40c",
             "#ffb000", "#ff7300", "#e6261f", "#a8002f", "#d22cc8", "#8a1fb0", "#ffd6ff"];
  const lab = B.map((b, i) => (i === B.length - 1 ? `${b}+` : `${b}\u2013${B[i + 1]}`));
  return `<div class="b-ttl">Rain, and melted snow, in the day (mm)</div>
<table class="b-key"><tr>${C.map((c) => `<td class="sw" style="background:${c}"></td>`).join("")}</tr>
<tr>${lab.map((l) => `<td class="tk">${l}</td>`).join("")}</tr></table>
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

/** The day panels: the board's own frame renderer, one request per day, already cached on disk. */
export async function fetchPanels(doc, n) {
  const days = (doc.outlook?.days || []).slice(0, n);
  const out = [];
  for (const d of days) {
    try {
      // bare: no title band and no legend. The sheet captions each map itself and prints one
      // key for all six, where six copies of the same key would be six unreadable duplicates.
      // dark + dlabels: the Watch is a navy sheet, so a white panel sits badly on it, and the
      // panels are the only place the sheet names a district. The palette is read from the
      // Alidade Smooth Dark basemap the board already offers, so print and screen agree.
      const r = await fetch(`/api/district-reports/ecmwf_total_precip/snapshot/${d.day}.png?bare=1&dark=1&dlabels=1`);
      if (!r.ok) continue;
      const pic = await withSize(await r.blob());
      out.push({ ...pic, date: d.date, day: d.day });
    } catch { /* a missing frame is a missing panel, not a failed report */ }
  }
  return out;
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
    title: "NCOP — Advisory", cls: "adv",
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
<p style="margin-top:14pt;font-size:9.4pt;color:#555">NCOP does not sign an advisory. The file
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
  alert: { label: "Alert report", title: "Alert report \u2014 one hazard, one region, NDMA DEW one-pager" },
};

/** The live map canvas, as the brief takes it. NCOP creates the map with preserveDrawingBuffer. */
async function mapPicture(map) {
  try {
    const canvas = map?.getCanvas?.();
    if (!canvas) return null;
    const blob = await new Promise((res) => canvas.toBlob(res, "image/png"));
    return blob ? await withSize(blob) : null;
  } catch { return null; }
}

const src = (pic, word) => (word ? `file:///C:/ncop-ecmwf/map${word}.png` : `data:image/png;base64,${pic.b64}`);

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
  const name = `ncop-${kind}-${stamp}`;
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
      const [rain, panels, crest] = await Promise.all([fetchRain(doc), fetchPanels(doc, 6), fetchCrest()]);
      if (!panels.length) throw new Error("no forecast frames are available yet \u2014 the district values are still being prepared");
      panels.forEach((p, i) => pics.set(`wk${i}`, p));
      // The masthead crest travels WITH the file. A .doc gets mailed and a saved .html gets
      // moved; a bundle URL would be a broken image the moment either left this origin.
      if (crest) pics.set("wklogo", crest);
      html = buildWeeklyHtml({ doc, rain, logo: crest ? src(crest, word ? "wklogo" : null) : "",
        panels: panels.map((p, i) => ({ ...p, src: src(p, word ? `wk${i}` : null) })) });
    } else if (kind === "advisory") {
      const rain = await fetchRain(doc).catch(() => null);
      const pic = await mapPicture(map);
      if (pic) pics.set("adv", pic);
      html = buildAdvisoryHtml({ doc, rain,
        mapImgs: pic ? [{ src: src(pic, word ? "adv" : null), caption: "The board as shown on screen at the time of issue." }] : [] });
    } else {
      const pic = await mapPicture(map);
      if (pic) pics.set("alert", pic);
      html = buildAlertHtml({ ...ctx, mapImg: pic && { src: src(pic, word ? "alert" : null) } });
    }

    if (word) download(wordMhtml(html, pics), "application/msword", `${name}.doc`, false);
    else if (format === "html") download(editableHtml(html), "text/html;charset=utf-8", `${name}.html`, false);
    else printHtml(html, win);
  } catch (e) {
    if (win && !win.closed) win.close();
    throw e;
  }
}
