/**
 * World Natural Disasters — live hazard events (Hazard Alerts » World Natural Disasters (Live)).
 *
 * Data: NCOP backend /get-wnd-hazards/ (wnd_hazards.py) which keeps one cached regional
 * copy of https://worldnaturaldisasters.com/api — latest events with a 3-day margin, for
 * Asia, South-East Asia, the Middle East and the parts of Europe next to Asia.
 *
 * Markers: the API's own SVG icon (sanitised server-side) drawn white inside a disk in the
 * API's own hazard colour, with a ring in the severity colour (Extreme / Severe / Moderate /
 * Minor), painted once on canvas and registered as map images — no fonts or DOM markers.
 * Clusters (Mapbox GL JS clustering) are canvas bubbles coloured by their most severe event,
 * so they read correctly on every basemap (no glyph fonts needed).
 */

const API = () => `${window.location.origin}/get-wnd-hazards`;
const PIXEL_RATIO = 2;                 // icons painted at 2x for crisp edges
const MARKER = 64;                     // canvas px (32 css px at icon-size 1)

export const WND_SEVERITY = [
  { key: "extreme", label: "Extreme", color: "#dc2626" },
  { key: "severe", label: "Severe", color: "#f97316" },
  { key: "moderate", label: "Moderate", color: "#facc15" },
  { key: "minor", label: "Minor", color: "#38bdf8" },
];
const SEV_COLOR = Object.fromEntries(WND_SEVERITY.map((s) => [s.key, s.color]));
const SEV_BY_RANK = { 4: "extreme", 3: "severe", 2: "moderate", 1: "minor" };

// Hazard types published by the API (labels / colours also come live from /types/).
export const WND_TYPES = [
  ["earthquake", "Earthquake", "#f43f5e"], ["flood", "Flood", "#38bdf8"], ["wildfire", "Wildfire", "#f97316"],
  ["storm", "Severe Storm", "#a78bfa"], ["hurricane", "Hurricane / Cyclone / Typhoon", "#e879f9"],
  ["heavy-rain", "Heavy Rain", "#60a5fa"], ["storm-surge", "Storm Surge", "#818cf8"], ["tsunami", "Tsunami", "#22d3ee"],
  ["tornado", "Tornado", "#c084fc"], ["volcano", "Volcanic Activity", "#fb7185"], ["landslide", "Landslide", "#a3a3a3"],
  ["avalanche", "Avalanche", "#64748b"], ["drought", "Drought", "#fbbf24"], ["heatwave", "Heatwave", "#f59e0b"],
  ["coldwave", "Cold Wave", "#7dd3fc"], ["extreme-weather", "Extreme Weather", "#94a3b8"], ["other", "Other Hazard", "#facc15"],
];

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

// ---------------------------------------------------------------------------
// Icons
// ---------------------------------------------------------------------------
let types = null;                      // slug -> {name, color, svg}
const bitmaps = new Map();             // icon id -> ImageData
const legendIcons = new Map();         // slug -> data URL (legend / popup)
let building = null;

function svgImage(svg, color = "#ffffff") {
  const markup = svg.replace(/currentColor/g, color).replace(/stroke-width="[\d.]+"/, 'stroke-width="2.1"');
  const img = new Image();
  img.src = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(markup)}`;
  return img.decode().then(() => img);
}

function paintMarker(icon, fill, ring) {
  const c = document.createElement("canvas");
  c.width = c.height = MARKER;
  const g = c.getContext("2d");
  const m = MARKER / 2;
  if (ring) {                                            // severity ring
    g.beginPath(); g.arc(m, m, 30, 0, Math.PI * 2); g.fillStyle = ring; g.fill();
  }
  g.beginPath(); g.arc(m, m, ring ? 25 : 30, 0, Math.PI * 2); g.fillStyle = "#ffffff"; g.fill();   // white gap
  g.beginPath(); g.arc(m, m, ring ? 23 : 28, 0, Math.PI * 2); g.fillStyle = fill; g.fill();        // hazard colour
  g.shadowColor = "rgba(0,0,0,0.35)"; g.shadowBlur = 2;
  const s = ring ? 28 : 34;
  g.drawImage(icon, m - s / 2, m - s / 2, s, s);
  return c;
}

/** Fetch the types once and paint every type × severity marker. */
function build() {
  if (building) return building;
  building = fetch(`${API()}/types/`)
    .then((r) => (r.ok ? r.json() : { types: {} }))
    .catch(() => ({ types: {} }))
    .then(async (j) => {
      types = Object.fromEntries(WND_TYPES.map(([k, name, color]) => [k, { name, color, svg: "" }]));
      for (const [k, v] of Object.entries(j.types || {})) types[k] = { ...types[k], ...v };
      await Promise.all(Object.entries(types).map(async ([slug, t]) => {
        if (!t.svg) return;
        try {
          const icon = await svgImage(t.svg);
          for (const s of WND_SEVERITY) {
            const c = paintMarker(icon, t.color, s.color);
            bitmaps.set(`wnd-${slug}-${s.key}`, c.getContext("2d").getImageData(0, 0, MARKER, MARKER));
          }
          legendIcons.set(slug, paintMarker(icon, t.color, null).toDataURL("image/png"));
        } catch (_) { /* a bad icon just falls back to "other" */ }
      }));
      fillLegends();
    });
  return building;
}

function addAll(map) {
  for (const [id, data] of bitmaps) if (!map.hasImage(id)) map.addImage(id, data, { pixelRatio: PIXEL_RATIO });
}

/** Cluster bubble: severity colour of the worst event inside, with the count. */
function clusterImage(count, rank) {
  const color = SEV_COLOR[SEV_BY_RANK[rank] || "moderate"];
  const r = count < 10 ? 15 : count < 50 ? 18 : 22;
  const size = (r + 6) * 2 * PIXEL_RATIO;
  const c = document.createElement("canvas");
  c.width = c.height = size;
  const g = c.getContext("2d");
  g.scale(PIXEL_RATIO, PIXEL_RATIO);
  const m = r + 6;
  g.beginPath(); g.arc(m, m, r + 5, 0, Math.PI * 2); g.fillStyle = `${color}55`; g.fill();
  g.beginPath(); g.arc(m, m, r, 0, Math.PI * 2); g.fillStyle = color; g.fill();
  g.lineWidth = 2; g.strokeStyle = "#ffffff"; g.stroke();
  g.fillStyle = rank === 2 ? "#1f2937" : "#ffffff";          // dark text on yellow
  g.font = `700 ${count < 100 ? 12 : 11}px Inter, "Segoe UI", Arial, sans-serif`;
  g.textAlign = "center"; g.textBaseline = "middle";
  g.fillText(count > 999 ? "999+" : String(count), m, m + 0.5);
  return g.getImageData(0, 0, size, size);
}

const wired = new WeakSet();
/** Make sure every marker image exists on this map (call before adding the layers). */
export function ensureWndIcons(map) {
  if (!map) return;
  if (!wired.has(map)) {
    wired.add(map);
    map.on("styleimagemissing", (e) => {
      const id = e.id || "";
      const m = id.match(/^wnd-cl-(\d+)-(\d)$/);
      if (m && !map.hasImage(id)) map.addImage(id, clusterImage(+m[1], +m[2]), { pixelRatio: PIXEL_RATIO });
    });
  }
  if (bitmaps.size) { addAll(map); return; }
  build().then(() => {
    addAll(map);
    // layers added before the icons existed: reload their data so symbols are laid out again
    for (const id of Object.keys(map.getStyle()?.sources || {})) {
      if (!id.startsWith("wnd_")) continue;
      const src = map.getSource(id);
      const url = src?.serialize?.().data;
      if (typeof url === "string") src.setData(url);
    }
  });
}
build();                               // start early: icons are ready before anyone opens the layer

// ---------------------------------------------------------------------------
// Sidebar config helpers
// ---------------------------------------------------------------------------
export function createWndSource(id, type = "all") {
  return {
    id, type: "geojson",
    data: `${API()}/?type=${encodeURIComponent(type)}`,
    cluster: true, clusterRadius: 46, clusterMaxZoom: 6,
    clusterProperties: { maxsev: ["max", ["get", "sev_rank"]] },
  };
}

export function createWndLayers(id) {
  return [
    {
      id: `${id}-cluster`, type: "symbol", source: id, filter: ["has", "point_count"],
      layout: {
        "icon-image": ["concat", "wnd-cl-", ["to-string", ["get", "point_count"]], "-", ["to-string", ["get", "maxsev"]]],
        "icon-allow-overlap": true, "icon-ignore-placement": true,
        "symbol-sort-key": ["-", 0, ["get", "point_count"]],
      },
    },
    {
      id: `${id}-halo`, type: "circle", source: id,
      filter: ["all", ["!", ["has", "point_count"]], [">=", ["get", "sev_rank"], 4]],
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 3, 16, 9, 26],
        "circle-color": SEV_COLOR.extreme, "circle-opacity": 0.2, "circle-blur": 0.7,
      },
    },
    {
      id: `${id}-point`, type: "symbol", source: id, filter: ["!", ["has", "point_count"]],
      layout: {
        "icon-image": ["coalesce",
          ["image", ["concat", "wnd-", ["get", "type"], "-", ["get", "severity"]]],
          ["image", ["concat", "wnd-other-", ["get", "severity"]]]],
        "icon-size": ["interpolate", ["linear"], ["zoom"], 3, 0.72, 9, 1],
        "icon-allow-overlap": true,
        "symbol-sort-key": ["get", "sev_rank"],          // most severe drawn on top
      },
    },
  ];
}

// Legends (Layer Info "Show Legend") — filled with the API's icons once they are painted.
const legends = [];
export function wndLegend(type = "all") {
  const legend = { title: "Icon = hazard · ring = severity", entries: [], _type: type };
  legends.push(legend);
  fillLegends();
  return legend;
}
function fillLegends() {
  for (const lg of legends) {
    const rows = WND_SEVERITY.map((s) => ({ swatch: s.color, label: `${s.label} (ring)` }));
    const list = lg._type === "all" ? WND_TYPES.map(([k]) => k) : [lg._type];
    for (const k of list) {
      const name = types?.[k]?.name || WND_TYPES.find((t) => t[0] === k)?.[1] || k;
      const icon = legendIcons.get(k);
      rows.push(icon ? { iconUrl: icon, label: name } : { swatch: types?.[k]?.color || "#999", label: name });
    }
    lg.entries.splice(0, lg.entries.length, ...rows);
  }
}

// ---------------------------------------------------------------------------
// Popup
// ---------------------------------------------------------------------------
function ago(iso) {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "";
  const min = Math.max(0, Math.round((Date.now() - t) / 60000));
  if (min < 60) return `${min} min ago`;
  const h = Math.round(min / 60);
  return h < 48 ? `${h} h ago` : `${Math.round(h / 24)} days ago`;
}
function utc(iso) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "—" : `${d.toLocaleString("en-GB", { day: "2-digit", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "UTC" })} UTC`;
}
const SOURCE_NAMES = {
  usgs: "USGS", emsc: "EMSC", gdacs: "GDACS (EC/UN)", eonet: "NASA EONET", firms: "NASA FIRMS", nws: "NOAA/NWS",
  reliefweb: "ReliefWeb (UN OCHA)", wmo: "WMO Alert Hub (national weather services)", meteoalarm: "MeteoAlarm (EUMETNET)",
  usgs_volcano: "USGS Volcano Hazards", tsunami: "Tsunami warning centres",
};
const CLASS_TEXT = {
  warning: "Warning issued to the public by an authority",
  measurement: "Instrument measurement (e.g. seismic network)",
  detection: "Automatic detection, not yet assessed (e.g. satellite fire hotspot)",
  report: "Situation report",
};

export function buildWndPopupContent(p) {
  const t = types?.[p.type] || {};
  const sev = WND_SEVERITY.find((s) => s.key === p.severity) || WND_SEVERITY[2];
  const icon = legendIcons.get(p.type) || legendIcons.get("other");
  const place = [p.region, p.country].filter(Boolean).join(", ") || "Offshore / unspecified area";
  const mag = p.magnitude != null && p.magnitude !== "" ? `<p class="ncop-popup__info-row"><strong>Magnitude:</strong> M${esc(Number(p.magnitude).toFixed(1))}</p>` : "";
  const slug = esc(p.slug || "");
  const primary = `
    <div class="ncop-popup__header" style="gap:10px;align-items:center">
      ${icon ? `<img src="${icon}" alt="" width="34" height="34" style="flex:none;border-radius:50%;box-shadow:0 0 0 3px ${sev.color}">` : ""}
      <div class="ncop-popup__title-block">
        <div class="ncop-popup__title">${esc(p.title || t.name || "Hazard event")}</div>
        <div class="ncop-popup__subtitle">${esc(p.type_name || t.name || p.type)} · ${esc(place)}</div>
      </div>
      <span class="ncop-popup__badge" style="background:${sev.color};color:${sev.key === "moderate" ? "#1f2937" : "#fff"}">${sev.label}</span>
    </div>`;
  const drawer = `
    <div class="ncop-popup__info">
      <p class="ncop-popup__info-row"><strong>Time:</strong> ${esc(utc(p.time))} <span style="opacity:.7">(${esc(ago(p.time))})</span></p>
      <p class="ncop-popup__info-row"><strong>Status:</strong> ${esc(p.status || "—")}</p>
      ${mag}
      ${p.source ? `<p class="ncop-popup__info-row"><strong>Source:</strong> ${esc(SOURCE_NAMES[p.source] || p.source)}</p>` : ""}
    </div>
    <div class="ncop-popup__info" data-wnd-detail="${slug}"><p class="ncop-popup__info-row" style="opacity:.7">Loading source details…</p></div>
    <div class="ncop-popup__info">
      ${p.url ? `<p class="ncop-popup__info-row"><a class="ncop-popup__link" href="${esc(p.url)}" target="_blank" rel="noopener noreferrer">Open event on World Natural Disasters</a></p>` : ""}
      <p class="ncop-popup__info-row" style="font-size:10.5px;opacity:.7">Data: World Natural Disasters, aggregating USGS, EMSC, GDACS, NASA, NOAA/NWS, WMO, MeteoAlarm, ReliefWeb. Marker positions are approximate. Not an official warning — follow PMD / NDMA advice.</p>
    </div>`;
  return { primary, drawer, drawerTitle: "Event details" };
}

/** Fill the popup's detail block from the cached detail proxy. */
export async function hydrateWndPopup(slug) {
  const boxes = () => [...document.querySelectorAll("[data-wnd-detail]")].filter((el) => el.dataset.wndDetail === slug);
  const fill = (html) => boxes().forEach((el) => { el.innerHTML = html; });
  if (!slug || !boxes().length) return;
  let d;
  try {
    const r = await fetch(`${API()}/event/${encodeURIComponent(slug)}/`);
    if (!r.ok) throw new Error(r.status);
    d = await r.json();
  } catch (_) {
    fill(`<p class="ncop-popup__info-row" style="opacity:.7">Source details are unavailable right now.</p>`);
    return;
  }
  const rows = [];
  if (d.source_name) rows.push(`<p class="ncop-popup__info-row"><strong>Issued by:</strong> ${esc(d.source_name)}</p>`);
  if (d.source_class) rows.push(`<p class="ncop-popup__info-row"><strong>Kind:</strong> ${esc(CLASS_TEXT[d.source_class] || d.source_class)}</p>`);
  rows.push(`<p class="ncop-popup__info-row"><strong>Severity:</strong> ${d.severity_from_source
    ? "published by the issuing agency"
    : "assigned by World Natural Disasters (not an agency grade)"}</p>`);
  if (d.last_updated) rows.push(`<p class="ncop-popup__info-row"><strong>Last updated:</strong> ${esc(utc(d.last_updated))}</p>`);
  if (d.lat != null && d.lng != null) rows.push(`<p class="ncop-popup__info-row"><strong>Location:</strong> ${esc(Number(d.lat).toFixed(3))}°, ${esc(Number(d.lng).toFixed(3))}°</p>`);
  const sm = d.shakemap;
  if (sm && Array.isArray(sm.sentences) && sm.sentences.length) {
    rows.push(`<div class="ncop-popup__section-title" style="margin-top:6px">Shaking (USGS ShakeMap${sm.reviewed ? ", reviewed" : ", automatic"})</div>
      <ul class="ncop-popup__sources">${sm.sentences.map((s) => `<li>${esc(s)}</li>`).join("")}</ul>
      ${sm.url ? `<p class="ncop-popup__info-row"><a class="ncop-popup__link" href="${esc(sm.url)}" target="_blank" rel="noopener noreferrer">USGS event page</a></p>` : ""}`);
  }
  const ems = d.copernicus_ems;
  const emsLinks = (Array.isArray(ems) ? ems : ems ? [ems] : [])
    .map((x) => (typeof x === "string" ? { url: x } : x)).filter((x) => x && /^https?:\/\//.test(x.url || ""));
  if (emsLinks.length) {
    rows.push(`<div class="ncop-popup__section-title" style="margin-top:6px">Copernicus EMS mapping</div>
      <ul class="ncop-popup__sources">${emsLinks.map((x) => `<li><a class="ncop-popup__link" href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${esc(x.code || x.title || x.name || "Activation")}</a></li>`).join("")}</ul>`);
  }
  if (Array.isArray(d.revisions) && d.revisions.length) {
    rows.push(`<div class="ncop-popup__section-title" style="margin-top:6px">Changes</div>
      <ul class="ncop-popup__sources">${d.revisions.slice(0, 6).map((r) => `<li>${esc(r.described || `${r.field}: ${r.from} → ${r.to}`)} <span style="opacity:.65">(${esc(utc(r.changed_at))})</span></li>`).join("")}</ul>`);
  }
  fill(rows.join(""));
}

/** Clicking a cluster zooms in to break it apart. Returns true when handled. */
export function handleWndClusterClick(map, feature) {
  const props = feature?.properties || {};
  if (!props.cluster) return false;
  const src = map.getSource(feature.source);
  if (!src?.getClusterExpansionZoom) return false;
  src.getClusterExpansionZoom(props.cluster_id, (err, zoom) => {
    if (err) return;
    map.easeTo({ center: feature.geometry.coordinates, zoom: Math.min(zoom, 10) });
  });
  return true;
}
