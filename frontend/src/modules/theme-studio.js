/**
 * NCOP Theme Studio — Theme Picker, Custom Theme Creator, Saved Themes.
 *
 * Ported from GCOP_Theme_Studio_Replication_Guide.md and adapted to NCOP:
 *  - NCOP's two original looks stay the defaults: "NCOP Day" (dark glass, no
 *    data-theme attribute) and "NCOP Night" (light grey glass,
 *    <html data-theme="night">). Choosing a default injects nothing.
 *  - A theme only overrides NCOP's existing CSS variables, in one small
 *    <style> tag scoped to the mode it was made for (guide §3). No existing
 *    stylesheet or program logic is changed.
 *  - Mode switches press NCOP's own sun/moon button (guide §2); the theme's
 *    basemap is chosen by clicking NCOP's own basemap item (guide §4.4), so
 *    the existing layer-restore logic runs, and it is never forced back.
 *  - Map data colours are never themed: legends, rasters, warning severities,
 *    air-quality bands and the map canvas itself (no canvas filter). Those
 *    variables are locked in the Creator and refused on import.
 *  - Every theme has one effect of its own. Effects use transform/opacity,
 *    pause while the time slider plays or the tab is hidden, and are off for
 *    users who ask their system to reduce motion.
 *  - Everything is client-side (localStorage key below). The three windows
 *    are built on first open, so the feature costs nothing until used.
 */

const STORE_KEY = "ncop_theme_templates";
const STYLE_ID = "ncop-theme-studio-vars";
const FONT_LINK_ID = "ncop-theme-studio-font";
const FX_LAYER_ID = "ncop-fx-layer";
const ROOT = document.documentElement;

// Variables that carry hazard / status meaning — never themed, never imported.
const LOCKED = /^--(popup-(sev|aqi|rain|status)-|ndma-red|ndma-green|danger|success)/i;

// ---------------------------------------------------------------------------
// Colour helpers
// ---------------------------------------------------------------------------
const hexRgb = (h) => {
  h = h.replace("#", "");
  if (h.length === 3) h = h.split("").map((c) => c + c).join("");
  return [0, 2, 4].map((i) => parseInt(h.substr(i, 2), 16));
};
const toHex = (rgb) => "#" + rgb.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("");
const mix = (a, b, t) => { const A = hexRgb(a), B = hexRgb(b); return toHex(A.map((v, i) => v + (B[i] - v) * t)); };
const rgba = (h, a) => { const [r, g, b] = hexRgb(h); return `rgba(${r}, ${g}, ${b}, ${+a.toFixed(3)})`; };

/** Parse "#hex" / "rgb()" / "rgba()" into {hex, alpha}; null for gradients etc. */
function parseColor(v) {
  v = String(v || "").trim();
  if (/^#[0-9a-f]{3}([0-9a-f]{3})?$/i.test(v)) return { hex: v.length === 4 ? toHex(hexRgb(v)) : v.toLowerCase(), alpha: 1 };
  const m = v.match(/^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)(?:[\s,/]+([\d.]+%?))?\s*\)$/i);
  if (!m) return null;
  let a = m[4] == null ? 1 : m[4].endsWith("%") ? parseFloat(m[4]) / 100 : parseFloat(m[4]);
  return { hex: toHex([+m[1], +m[2], +m[3]]), alpha: a };
}

/**
 * Chart helper for modules that draw on canvas: returns the theme's colour
 * only while a Theme Studio theme is active, so NCOP Day / Night stay
 * exactly as they were.
 */
export function themedColor(varName, fallback) {
  if (!ROOT.hasAttribute("data-ncop-theme")) return fallback;
  const v = getComputedStyle(ROOT).getPropertyValue(varName).trim();
  return v || fallback;
}

// ---------------------------------------------------------------------------
// 7 base colours -> NCOP's own variables (guide §3 / §4.2)
// ---------------------------------------------------------------------------
function deriveNcop(mode, c) {
  const dark = mode !== "light";
  const blend = c.blend ?? (dark ? 0.12 : 0.04);
  const [p1, p2] = c.panel.map((h) => mix(h, c.accent, blend));
  const a = c.alpha || (dark ? [0.72, 0.6] : [0.86, 0.8]);
  const rim = mix(c.text, c.accent, 0.45);
  const soft = (x) => mix(c.accent, "#ffffff", x);
  return {
    // panels & glass
    "--primary-bg": rgba(p1, a[0]),
    "--secondary-bg": rgba(p2, a[1]),
    "--tertiary-bg": dark ? rgba(c.text, 0.14) : rgba(mix(p2, c.text, 0.05), 0.92),
    "--overlay-bg": dark ? rgba(c.text, 0.05) : rgba(mix(p2, c.text, 0.06), 0.72),
    "--frost-bg": dark ? rgba(c.text, 0.1) : rgba(p1, 0.85),
    "--glass-light": rgba(c.text, dark ? 0.16 : 0.08),
    "--glass-lighter": rgba(c.text, dark ? 0.12 : 0.06),
    "--glass-highlight": dark ? rgba(c.text, 0.22) : rgba(mix(p1, c.text, 0.08), 0.92),
    // text
    "--text-primary": c.text,
    "--text-secondary": dark ? rgba(c.text, 0.8) : mix(c.text, p1, 0.18),
    "--text-muted": c.muted,
    "--text-inverse": dark ? "rgba(0, 0, 0, 0.85)" : "rgba(255, 255, 255, 0.95)",
    "--text-accent-blue": c.accent,
    // borders
    "--border-light": rgba(rim, dark ? 0.42 : 0.36),
    "--border-dark": rgba(c.text, 0.16),
    "--border-strong": dark ? "rgba(0, 0, 0, 0.35)" : rgba(c.text, 0.45),
    "--border-blue": rgba(c.accent, 0.45),
    // accent (NCOP calls its accent "ndma-blue")
    "--ndma-blue": c.accent,
    "--ndma-blue-opaque": rgba(c.accent, 0.75),
    "--ndma-blue-light": rgba(c.accent, 0.35),
    "--ndma-blue-glow": rgba(c.accent, 0.25),
    "--ndma-blue-gradient": `linear-gradient(to right, ${rgba(c.accent, 0.9)}, ${rgba(c.accent2, 0.6)})`,
    "--accent-bg-blue": dark ? rgba(c.accent, 0.75) : rgba(soft(0.78), 0.9),
    "--btn-blue-bg": dark ? rgba(c.accent, 0.75) : rgba(soft(0.8), 0.92),
    "--btn-blue-hover": dark ? `linear-gradient(to right, ${rgba(c.accent, 0.9)}, ${rgba(c.accent2, 0.6)})` : rgba(soft(0.7), 0.95),
    "--info-bg": rgba(c.accent, 0.25),
    "--focus-ring": rgba(c.accent, 0.55),
    // states & depth
    "--hover-bg": rgba(c.text, dark ? 0.08 : 0.07),
    "--active-bg": rgba(c.accent, dark ? 0.18 : 0.14),
    "--shadow-soft": dark ? "0 8px 16px rgba(0, 0, 0, 0.30)" : "0 8px 20px rgba(20, 30, 40, 0.12)",
    "--shadow-glow-blue": `0 0 12px 2px ${rgba(c.accent, 0.25)}`,
    // right rail
    "--rail-bg": rgba(p2, dark ? 0.62 : 0.72),
    "--rail-border": rgba(c.text, 0.12),
    "--rail-inset": dark ? "rgba(0, 0, 0, 0.35)" : "rgba(255, 255, 255, 0.5)",
    "--rail-hi": dark ? "rgba(255, 255, 255, 0.08)" : "rgba(255, 255, 255, 0.6)",
    "--rail-drop": dark ? "rgba(0, 0, 0, 0.30)" : "rgba(0, 0, 0, 0.12)",
    // pop-ups and modals (panels only — severity colours are locked)
    "--popup-bg": rgba(p1, dark ? 0.94 : 0.97),
    "--popup-bg-solid": p1,
    "--popup-border": rgba(c.text, 0.18),
    "--popup-border-strong": rgba(c.text, 0.35),
    "--popup-text": c.text,
    "--popup-text-muted": c.muted,
    "--popup-text-accent": c.accent,
    "--popup-shadow": dark ? "0 12px 36px rgba(0, 0, 0, 0.45), 0 4px 12px rgba(0, 0, 0, 0.25)" : "0 10px 30px rgba(15, 23, 42, 0.16), 0 2px 8px rgba(15, 23, 42, 0.08)",
    "--popup-card-bg": rgba(mix(p2, c.text, dark ? 0.04 : 0.02), dark ? 0.75 : 0.7),
    "--popup-card-border": rgba(rim, 0.24),
    "--popup-divider": rgba(c.text, 0.14),
    "--popup-header-bg": `linear-gradient(135deg, ${p1}, ${mix(p2, c.accent, 0.12)})`,
    "--popup-link": dark ? mix(c.accent, c.text, 0.15) : c.accent,
    "--popup-link-hover": mix(c.accent, c.text, 0.4),
    "--popup-radius": `${c.radius}px`,
    // Theme Studio's own
    "--ncop-ts-accent2": c.accent2,
    "--ncop-ts-radius": `${c.radius}px`,
  };
}

// ---------------------------------------------------------------------------
// Preset catalogue (guide §4.3) — 8 NCOP looks, each with its own effect and basemap.
// ---------------------------------------------------------------------------
const P = (id, name, mode, desc, base, extras) => ({
  id: `preset:${id}`, key: id, name, mode, desc, preset: true, vars: deriveNcop(mode, base), ...extras,
});

const PRESETS = [
  P("indus", "Indus Command", "dark", "Deep navy glass with NDMA blue and teal — daily operations and EOC screens.",
    { panel: ["#07111f", "#0b1830"], alpha: [0.74, 0.62], accent: "#46b2ff", accent2: "#2dd4bf", text: "#e8f1fb", muted: "#93a9c4", radius: 14 },
    { fx: "sweep", fxName: "Radar sweep", mapStyle: "navigation-night-v1" }),
  P("monsoon", "Monsoon Glass", "dark", "Teal-slate glass with a cyan accent — flood and rain season.",
    { panel: ["#061a1f", "#0a252b"], alpha: [0.7, 0.6], accent: "#22b8cc", accent2: "#7dd3a8", text: "#e6f6f5", muted: "#8fb8b6", radius: 18 },
    { fx: "sheen", fxName: "Rain sheen", mapStyle: "openfreemap/liberty" }),
  P("karakoram", "Karakoram Ice", "dark", "Cool graphite with glacier blue and white — snow, GLOF and landslide watch.",
    { panel: ["#151a21", "#1d242d"], alpha: [0.74, 0.64], accent: "#7cc4f5", accent2: "#e3f2ff", text: "#f1f6fb", muted: "#9fb0c2", radius: 10 },
    { fx: "frost", fxName: "Frost clear", mapStyle: "studio/digital-terrain" }),
  P("graphite", "Graphite", "dark", "Neutral near-black with hairline borders — analysts and long sessions.",
    { panel: ["#111113", "#18181b"], alpha: [0.88, 0.82], accent: "#94a3b8", accent2: "#46b2ff", text: "#fafafa", muted: "#a1a1aa", radius: 8, blend: 0 },
    { fx: "trace", fxName: "Edge trace", mapStyle: "stadia/alidade_smooth_dark" }),
  P("control", "Control Room", "dark", "ISA-101 style: solid grey, no glass, colour kept for hazards — video walls, 24/7 monitoring.",
    { panel: ["#2b2f33", "#34393e"], alpha: [0.97, 0.95], accent: "#7fa7d1", accent2: "#a7b0b8", text: "#e9ecef", muted: "#a7b0b8", radius: 4, blend: 0 },
    { fx: "attention", fxName: "Alert pulse only", mapStyle: "studio/moonlight", glass: "solid", numbers: "tabular" }),
  P("aurora", "Aurora Nocturne", "dark", "Indigo glass with a slow violet-to-cyan light behind it — night shifts and briefings.",
    { panel: ["#0c0c24", "#121433"], alpha: [0.68, 0.58], accent: "#8b9cff", accent2: "#4fd1ff", text: "#eeedff", muted: "#a8a6d6", radius: 20 },
    { fx: "aurora", fxName: "Aurora drift", mapStyle: "navigation-night-v1" }),
  P("margalla", "Margalla Day", "light", "Clean white glass with deep NDMA green — sunlit offices and projectors.",
    { panel: ["#ffffff", "#f3f7f4"], alpha: [0.86, 0.8], accent: "#0b7a3e", accent2: "#1565c0", text: "#10201a", muted: "#4d6359", radius: 14 },
    { fx: "lift", fxName: "Lift in", mapStyle: "openfreemap/liberty" }),
  P("paper", "Briefing Paper", "light", "Solid paper-white panels, navy ink, serif headings — briefings and report screenshots.",
    { panel: ["#f9f9f6", "#f0f0eb"], alpha: [1, 1], accent: "#1f3a68", accent2: "#3d6b5a", text: "#1c2333", muted: "#5a6070", radius: 6, blend: 0 },
    { fx: "settle", fxName: "Quiet settle", mapStyle: "carto/positron", glass: "solid", font: "serif" }),
  // Second round — four contrasting looks (research in the Theme Studio prototype page)
  P("forest", "Forest Canopy", "dark", "Deep evergreen glass, moss and sage, soft corners — forest fire, land cover, agriculture.",
    { panel: ["#0e231c", "#123026"], alpha: [0.76, 0.66], accent: "#5ccf9a", accent2: "#a7bfa7", text: "#e7e2d3", muted: "#a7bfa7", radius: 22 },
    { fx: "unfurl", fxName: "Unfurl", mapStyle: "outdoors-v12", font: "fraunces" }),
  P("military", "Tactical Ops", "dark", "Olive-black with a faint grid, khaki accent, square corners, monospace capitals — operations rooms.",
    { panel: ["#0f120b", "#161b10"], alpha: [0.86, 0.78], accent: "#c8b98a", accent2: "#8a9a5b", text: "#e3e6d6", muted: "#a3a88f", radius: 2, blend: 0.04 },
    { fx: "lockon", fxName: "Lock-on brackets", mapStyle: "stadia/stamen_satellite", font: "tactical", texture: "grid" }),
  P("cyber", "Neon Grid", "dark", "Near-black violet with neon cyan edges and magenta highlights — night operations and big screens.",
    { panel: ["#0a0612", "#120a1f"], alpha: [0.84, 0.74], accent: "#00e5ff", accent2: "#ff2bd6", text: "#ebe8ff", muted: "#a59fc9", radius: 3, blend: 0.06 },
    { fx: "glitch", fxName: "Glitch in", mapStyle: "studio/neon-glow", font: "chakra", texture: "scan" }),
  P("retro", "Retro Terminal", "dark", "Warm black with cream phosphor text, CRT scanlines and terminal headings — briefings with character.",
    { panel: ["#14110b", "#1b170f"], alpha: [0.9, 0.84], accent: "#d9c58f", accent2: "#8fb3a3", text: "#f0e6c8", muted: "#b4a988", radius: 6, blend: 0.03 },
    { fx: "crt", fxName: "CRT switch-on", mapStyle: "satellite-v9", font: "vt323", texture: "crt" }),
];

const DEFAULTS = [
  { id: "default:day", name: "NCOP Day", mode: "dark", desc: "NCOP's original look — dark glass, white text.", isDefault: true, vars: {} },
  { id: "default:night", name: "NCOP Night", mode: "light", desc: "NCOP's original second look — light grey glass, black text.", isDefault: true, vars: {} },
];
// Swatches for the two defaults (their real values live in _variables.css / _theme-night.css).
const DEFAULT_SWATCH = {
  "default:day": ["rgba(0,0,0,.6)", "rgba(0,0,0,.4)", "rgba(255,255,255,.7)", "#46b2ff", "#2ecc71", "#ffffff"],
  "default:night": ["rgba(190,190,190,.88)", "rgba(180,180,180,.85)", "rgba(110,110,110,.45)", "#0d4a7a", "#0a5f0a", "#000000"],
};

const BASEMAP_NAMES = {
  "carto/dark-matter": "CARTO Dark Matter", "navigation-night-v1": "Night", "studio/digital-terrain": "Digital Terrain",
  "stadia/alidade_smooth_dark": "Alidade Smooth Dark", "studio/moonlight": "MoonLight", "studio/neon-glow": "Neon Glow",
  "outdoors-v12": "Outdoors", "carto/positron": "CARTO Positron", "stadia/stamen_satellite": "Hybrid",
  "openfreemap/liberty": "OpenFreeMap Liberty", "satellite-v9": "Satellite", "carto/voyager": "CARTO Voyager",
};

// ---------------------------------------------------------------------------
// Creator categories (guide §4.1) — NCOP's own variables
// ---------------------------------------------------------------------------
const CATEGORIES = [
  { id: "accent", name: "Brand accent", props: [
    { v: "--ndma-blue", l: "Primary accent" }, { v: "--ncop-ts-accent2", l: "Secondary accent" },
    { v: "--text-accent-blue", l: "Accent text" }, { v: "--focus-ring", l: "Focus ring" },
  ] },
  { id: "panels", name: "Panels & glass", props: [
    { v: "--primary-bg", l: "Main panel" }, { v: "--secondary-bg", l: "Inner panel" }, { v: "--tertiary-bg", l: "Raised surface" },
    { v: "--overlay-bg", l: "Overlay" }, { v: "--frost-bg", l: "Frost" }, { v: "--glass-highlight", l: "Glass highlight" },
  ] },
  { id: "text", name: "Text", props: [
    { v: "--text-primary", l: "Main text" }, { v: "--text-secondary", l: "Secondary text" }, { v: "--text-muted", l: "Muted text" },
  ] },
  { id: "borders", name: "Borders", props: [
    { v: "--border-light", l: "Panel rim" }, { v: "--border-dark", l: "Hairline" }, { v: "--border-strong", l: "Strong border" },
  ] },
  { id: "rail", name: "Right rail & map controls", props: [
    { v: "--rail-bg", l: "Rail background" }, { v: "--rail-border", l: "Rail border" }, { v: "--rail-hi", l: "Rail highlight" },
    { v: "--rail-inset", l: "Rail inner shadow" }, { v: "--rail-drop", l: "Rail drop shadow" },
  ] },
  { id: "states", name: "Buttons & states", props: [
    { v: "--btn-blue-bg", l: "Button" }, { v: "--btn-blue-hover", l: "Button hover", t: "text" },
    { v: "--hover-bg", l: "Hover" }, { v: "--active-bg", l: "Selected" },
  ] },
  { id: "popups", name: "Pop-ups & modals", props: [
    { v: "--popup-bg", l: "Pop-up background" }, { v: "--popup-card-bg", l: "Card" }, { v: "--popup-border", l: "Border" },
    { v: "--popup-text", l: "Text" }, { v: "--popup-text-muted", l: "Muted text" }, { v: "--popup-divider", l: "Divider" },
    { v: "--popup-header-bg", l: "Header", t: "text" }, { v: "--popup-link", l: "Link" },
  ] },
  { id: "depth", name: "Shadows & corners", props: [
    { v: "--shadow-soft", l: "Panel shadow", t: "text" }, { v: "--popup-shadow", l: "Pop-up shadow", t: "text" },
    { v: "--ncop-ts-radius", l: "Panel corner radius", t: "text" },
  ] },
  { id: "locked", name: "Hazard & severity colours", locked: true, props: [] },
];
const ALL_VARS = CATEGORIES.flatMap((c) => c.props.map((p) => p.v));

// ---------------------------------------------------------------------------
// Storage (guide §4.6) — presets are never stored
// ---------------------------------------------------------------------------
function readStore() {
  try {
    const d = JSON.parse(localStorage.getItem(STORE_KEY) || "{}");
    return { templates: Array.isArray(d.templates) ? d.templates : [], activeId: d.activeId || null, mode: d.mode === "light" ? "light" : "dark" };
  } catch (_) { return { templates: [], activeId: null, mode: "dark" }; }
}
function writeStore(state) {
  try { localStorage.setItem(STORE_KEY, JSON.stringify(state)); } catch (_) { /* private browsing: session only */ }
}
function lookup(id, state = readStore()) {
  if (!id) return null;
  return DEFAULTS.find((t) => t.id === id) || PRESETS.find((t) => t.id === id) || state.templates.find((t) => t.id === id) || null;
}

// ---------------------------------------------------------------------------
// Injection (guide §3) — NCOP's mode lives on <html>: no attribute = dark, "night" = light
// ---------------------------------------------------------------------------
function selectorFor(mode) {
  if (mode === "light") return 'html[data-ncop-theme][data-theme="night"]';
  if (mode === "dark") return 'html[data-ncop-theme]:not([data-theme="night"])';
  return "html[data-ncop-theme]";
}
function styleEl() {
  let el = document.getElementById(STYLE_ID);
  if (!el) { el = document.createElement("style"); el.id = STYLE_ID; document.head.appendChild(el); }
  return el;
}
function cleanValue(v) { return typeof v === "string" && v.length < 400 && !/[{};<>]/.test(v); }
function inject(vars, mode = null) {
  const entries = Object.entries(vars || {}).filter(([k, v]) => v != null && v !== "" && !LOCKED.test(k) && cleanValue(v));
  styleEl().textContent = entries.length ? `${selectorFor(mode)}{${entries.map(([k, v]) => `${k}:${v};`).join("")}}` : "";
}
const isNight = () => ROOT.getAttribute("data-theme") === "night";
const currentMode = () => (isNight() ? "light" : "dark");

let internalToggle = false;
function ensureMode(mode) {
  if (!mode || currentMode() === mode) return;
  const btn = document.getElementById("themeToggleBtn");
  if (btn) {
    internalToggle = true;
    try { btn.click(); } finally { internalToggle = false; }
  } else if (mode === "light") {
    ROOT.setAttribute("data-theme", "night");   // before the toggle exists (boot); ThemeToggler reads it
  } else {
    ROOT.removeAttribute("data-theme");
  }
}

// ---------------------------------------------------------------------------
// Extras (guide §4.4): basemap, glass, font, numbers, effect
// ---------------------------------------------------------------------------
function applyMapStyle(id) {
  if (!id) return;                                     // switching back never forces a basemap (guide §4.4)
  const item = document.querySelector(`.basemap-item[data-style="${CSS.escape(id)}"]`);
  if (!item || item.classList.contains("active")) return;
  item.click();                                        // NCOP's own switch: snapshot, style.load rebuild, fallback
}
// Heading web fonts — loaded only when a theme that uses one is picked.
const FONTS = {
  serif: "Source+Serif+4:wght@500;600;700",
  fraunces: "Fraunces:opsz,wght@9..144,500;9..144,600",
  tactical: "Share+Tech+Mono",
  chakra: "Chakra+Petch:wght@500;600",
  vt323: "VT323",
};
function applyFont(font) {
  if (font && FONTS[font] && !document.getElementById(`${FONT_LINK_ID}-${font}`)) {
    const l = document.createElement("link");
    l.id = `${FONT_LINK_ID}-${font}`; l.rel = "stylesheet";
    l.href = `https://fonts.googleapis.com/css2?family=${FONTS[font]}&display=swap`;
    document.head.appendChild(l);
  }
  toggleAttr("data-ncop-font", font);
}
function toggleAttr(name, value) { value ? ROOT.setAttribute(name, value) : ROOT.removeAttribute(name); }

// ---------------------------------------------------------------------------
// Boot record for pages that paint before this module runs: the dashboard's
// loading skeleton (inline <style> in dashboard.html) and the documentation
// page (/docs/). Both read it with a tiny inline <head> script.
// ---------------------------------------------------------------------------
const BOOT_KEY = "ncop_theme_boot";
const DOCS_MODE_KEY = "ncop-docs-theme";             // the docs page's own light/dark key
const FONT_FAMILIES = {
  serif: '"Source Serif 4", Georgia, serif', fraunces: '"Fraunces", Georgia, serif',
  tactical: '"Share Tech Mono", ui-monospace, monospace', chakra: '"Chakra Petch", Inter, sans-serif',
  vt323: '"VT323", ui-monospace, monospace',
};
const hexOf = (v, fb) => parseColor(v)?.hex || fb;

function skeletonColors(mode, p, text, accent) {
  if (mode === "light") {
    const edge = mix(p, text, 0.1);
    return {
      bg: `linear-gradient(135deg, ${mix(p, text, 0.03)} 0%, ${mix(p, text, 0.08)} 100%)`,
      block: `linear-gradient(90deg, ${rgba(edge, 0.7)} 0%, ${rgba(p, 0.95)} 50%, ${rgba(edge, 0.7)} 100%)`,
      track: rgba(accent, 0.18), spin: accent,
    };
  }
  return {
    bg: `linear-gradient(135deg, ${mix(p, "#000000", 0.45)} 0%, ${mix(p, "#000000", 0.2)} 100%)`,
    block: `linear-gradient(90deg, ${rgba(text, 0.05)} 0%, ${rgba(text, 0.13)} 50%, ${rgba(text, 0.05)} 100%)`,
    track: rgba(accent, 0.18), spin: accent,
  };
}
function docsPalette(mode, p, text, muted, accent, accent2) {
  const dark = mode !== "light";
  return {
    "--bg-primary": dark ? mix(p, "#000000", 0.35) : mix(p, text, 0.02),
    "--bg-secondary": dark ? mix(p, "#000000", 0.2) : p,
    "--bg-tertiary": dark ? p : mix(p, text, 0.04),
    "--bg-card": dark ? mix(p, text, 0.05) : p,
    "--bg-hover": mix(p, text, dark ? 0.1 : 0.06),
    "--border": mix(p, text, dark ? 0.12 : 0.12),
    "--border-strong": mix(p, text, 0.2),
    "--text-primary": text,
    "--text-secondary": mix(text, p, 0.25),
    "--text-muted": mix(muted, p, 0.2),
    "--accent": accent,
    "--accent-soft": rgba(accent, dark ? 0.12 : 0.1),
    "--code-bg": dark ? mix(p, "#000000", 0.3) : mix(p, text, 0.03),
    "--code-border": mix(p, text, 0.1),
    "--gradient": `linear-gradient(135deg, ${accent} 0%, ${accent2} 100%)`,
  };
}
/** Save what the skeleton and the docs page need. `t` null = NCOP Day/Night (by current mode). */
function writeBootRecord(t) {
  let rec = null;
  const mode = t && !t.isDefault ? t.mode : currentMode();
  if (t && !t.isDefault) {
    const v = t.vars || {};
    const p = hexOf(v["--popup-bg-solid"], hexOf(v["--primary-bg"], mode === "light" ? "#ffffff" : "#0b1220"));
    const text = hexOf(v["--text-primary"], mode === "light" ? "#111111" : "#ffffff");
    const muted = hexOf(v["--text-muted"], text);
    const accent = hexOf(v["--ndma-blue"], "#46b2ff");
    const accent2 = hexOf(v["--ncop-ts-accent2"], accent);
    rec = { id: t.key || "custom", mode, sk: { ...skeletonColors(mode, p, text, accent), radius: v["--ncop-ts-radius"] || "" },
      docs: docsPalette(mode, p, text, muted, accent, accent2),
      topbar: rgba(mode === "light" ? p : mix(p, "#000000", 0.3), 0.92),   // the docs top bar has a fixed dark colour
      font: t.font && FONTS[t.font] ? { family: FONT_FAMILIES[t.font], href: `https://fonts.googleapis.com/css2?family=${FONTS[t.font]}&display=swap`,
        upper: t.font === "tactical" || t.font === "chakra" } : null };
  } else if (mode === "dark") {
    // NCOP Day: a dark skeleton instead of the light one; docs keep their own dark palette
    rec = { id: "day", mode, sk: skeletonColors("dark", "#0f172a", "#ffffff", "#46b2ff"), docs: null, font: null };
  } else {
    rec = { id: "night", mode, sk: null, docs: null, font: null };   // NCOP Night: the original light skeleton
  }
  try { localStorage.setItem(BOOT_KEY, JSON.stringify(rec)); } catch (_) { /* storage blocked */ }
}
/** Docs page follows the theme's light/dark mode (its own toggle still works afterwards). */
function syncDocsMode(mode) {
  try { localStorage.setItem(DOCS_MODE_KEY, mode === "light" ? "light" : "dark"); } catch (_) { /* storage blocked */ }
}

function applyThemeObject(t, { boot = false } = {}) {
  if (!t || t.isDefault) {
    styleEl().textContent = "";
    ["data-ncop-theme", "data-ncop-glass", "data-ncop-font", "data-ncop-numbers", "data-ncop-radius", "data-ncop-texture"].forEach((a) => ROOT.removeAttribute(a));
    FX.set(null);
    if (t && !boot) { ensureMode(t.mode); syncDocsMode(t.mode); }
    writeBootRecord(null);
    return;
  }
  ROOT.setAttribute("data-ncop-theme", t.key || "custom");
  inject(t.vars, t.mode || null);
  toggleAttr("data-ncop-glass", t.glass || null);
  toggleAttr("data-ncop-numbers", t.numbers || null);
  toggleAttr("data-ncop-texture", t.texture || null);
  toggleAttr("data-ncop-radius", t.vars && t.vars["--ncop-ts-radius"] ? "on" : null);
  applyFont(t.font || null);
  if (!boot) { ensureMode(t.mode); syncDocsMode(t.mode); applyMapStyle(t.mapStyle || null); }
  writeBootRecord(t);
  FX.set(t.fx || null, { replay: !boot });
}
function applyTemplateId(id) {
  const state = readStore();
  const t = lookup(id, state);
  state.activeId = t ? t.id : null;
  if (t) state.mode = t.mode || state.mode;
  writeStore(state);
  applyThemeObject(t);
}

// ---------------------------------------------------------------------------
// Effects — one per theme. transform/opacity only; paused while the slider plays.
// ---------------------------------------------------------------------------
const PANEL_SEL = [
  ".ncop-container", "#sidebarPanel", ".map-right-rail", "#basemapPanel", ".projection-panel", "#layerOrderPanel",
  "#layerInfoPanel", "#ncopTourPanel", "#news-modal", "#story-modal", "#gee-chat-modal", "#ncop-assistant-modal",
  ".weather-report-panel", "#floodModelPanel", "#gisExportPanel", ".heatwave-modal", ".iwmi-status-card",
  "#temp-slider1", "#userPanel", ".right-rail-panel",
].join(",");
const OPEN_FX = new Set(["sheen", "frost", "lift", "settle", "unfurl", "lockon", "glitch", "crt"]);
const LOOP_FX = new Set(["sweep", "aurora", "trace"]);
const reduceMQ = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };

const FX = (() => {
  let active = null, observer = null, pauseTimer = 0, onOver = null, onOut = null;
  const shown = new WeakMap();
  const auroraEls = [];
  let traceEl = null, tracePanel = null, auroraRaf = 0, ro = null;

  const animating = () => Boolean(window.isTemporalAnimating) || document.hidden;
  const layer = () => {
    let el = document.getElementById(FX_LAYER_ID);
    if (!el) { el = document.createElement("div"); el.id = FX_LAYER_ID; el.setAttribute("aria-hidden", "true"); document.body.appendChild(el); }
    return el;
  };
  function isShown(el) {
    if (!el.isConnected) return false;
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) < 0.02) return false;
    const r = el.getBoundingClientRect();
    return r.width > 8 && r.height > 8 && r.right > 0 && r.left < innerWidth && r.bottom > 0 && r.top < innerHeight;
  }
  function overlay(el, cls, ms, delay = 0) {
    const r = el.getBoundingClientRect();
    if (r.width < 8 || r.height < 8) return;
    const o = document.createElement("div");
    o.className = `ncop-fx-ov ${cls}`;
    Object.assign(o.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`,
      borderRadius: getComputedStyle(el).borderRadius, animationDelay: `${delay}ms` });
    o.style.setProperty("--h", `${r.height}px`);
    layer().appendChild(o);
    setTimeout(() => o.remove(), ms + delay + 50);
    return o;
  }
  function animate(el, keyframes, opts) { try { el.animate(keyframes, opts); } catch (_) { /* older browser: skip */ } }

  // One-shot "panel opened" effects
  function play(el, delay = 0) {
    if (animating()) return;
    const ease = "cubic-bezier(.2,.7,.2,1)";
    if (active === "sheen") overlay(el, "ncop-fx-sheen", 1100, delay);
    else if (active === "frost") { overlay(el, "ncop-fx-frost", 900, delay); animate(el, { scale: ["0.985", "1"] }, { duration: 550, delay, easing: ease }); }
    else if (active === "lift") animate(el, { translate: ["0 10px", "0 0"], opacity: [0, 1] }, { duration: 450, delay, easing: ease });
    else if (active === "settle") animate(el, { opacity: [0, 1] }, { duration: 240, delay, easing: "ease-out" });
    else if (active === "unfurl") {
      // Forest Canopy: the panel unrolls from the top behind a leaf-green edge
      const rad = getComputedStyle(el).borderRadius || "0px";
      animate(el, { clipPath: [`inset(0 0 100% 0 round ${rad})`, `inset(0 0 0% 0 round ${rad})`] }, { duration: 600, delay, easing: ease });
      overlay(el, "ncop-fx-unfurl", 650, delay);
    } else if (active === "lockon") overlay(el, "ncop-fx-lockon", 800, delay);   // Tactical Ops: corner brackets close in
    else if (active === "glitch") {
      // Neon Grid: slices jump sideways for a third of a second — displacement only, no brightness flashes (WCAG 2.3.1)
      animate(el, { translate: ["-4px 0", "3px 0", "-2px 0", "1px 0", "0 0"] }, { duration: 340, delay, easing: "steps(1, end)" });
      overlay(el, "ncop-fx-glitch", 360, delay);
    } else if (active === "crt") {
      // Retro Terminal: switches on like an old CRT, a thin line opening to full height
      overlay(el, "ncop-fx-crt", 420, delay);   // measure the panel before it is squashed
      animate(el, { scale: ["1 0.02", "1 1.03", "1 1"], opacity: [0.55, 1, 1], offset: [0, 0.55, 1] }, { duration: 420, delay, easing: "cubic-bezier(.2,.8,.2,1)" });
    }
  }
  function pulse(popup) {
    if (animating()) return;
    const box = popup.querySelector(".mapboxgl-popup-content") || popup;
    const alert = popup.querySelector('.ncop-popup__warn-strip, [class*="warn-pill"], [class*="severity"], [class*="--sev"]');
    overlay(box, alert ? "ncop-fx-attn ncop-fx-attn--alert" : "ncop-fx-attn", 2500);
  }

  function check(el, fire) {
    const now = isShown(el), was = shown.get(el);
    shown.set(el, now);
    if (fire && now && was === false) play(el);
  }
  function onMutations(list) {
    const cands = new Set();
    for (const m of list) {
      if (m.type === "attributes") {
        if (m.target.nodeType === 1 && m.target.matches(PANEL_SEL)) cands.add(m.target);
      } else {
        for (const n of m.addedNodes) {
          if (n.nodeType !== 1 || n.id === FX_LAYER_ID || n.classList?.contains("ncop-fx-ov")) continue;
          if (active === "attention" && n.classList?.contains("mapboxgl-popup")) setTimeout(() => pulse(n), 60);
          if (!OPEN_FX.has(active)) continue;
          if (n.matches(PANEL_SEL)) { shown.set(n, false); cands.add(n); }
          else n.querySelectorAll?.(PANEL_SEL).forEach((p) => { shown.set(p, false); cands.add(p); });
        }
      }
    }
    if (!cands.size || !OPEN_FX.has(active)) return;
    requestAnimationFrame(() => requestAnimationFrame(() => cands.forEach((el) => check(el, true))));
    setTimeout(() => cands.forEach((el) => check(el, true)), 420);
  }

  // Graphite: a line of light runs along the top edge of the hovered panel
  function traceOn(e) {
    const p = e.target.closest?.(PANEL_SEL);
    if (!p || p === tracePanel) return;
    tracePanel = p;
    const r = p.getBoundingClientRect();
    if (!traceEl) { traceEl = document.createElement("div"); traceEl.className = "ncop-fx-trace"; layer().appendChild(traceEl); }
    const rad = parseFloat(getComputedStyle(p).borderTopLeftRadius) || 0;
    Object.assign(traceEl.style, { left: `${r.left + rad}px`, top: `${r.top}px`, width: `${Math.max(0, r.width - 2 * rad)}px`, display: "block" });
  }
  function traceOff(e) {
    if (!tracePanel) return;
    if (e.relatedTarget && tracePanel.contains(e.relatedTarget)) return;
    tracePanel = null;
    if (traceEl) traceEl.style.display = "none";
  }

  // Aurora: soft light drifting behind the header card and sidebar glass (inside their outline only)
  function auroraSync() {
    cancelAnimationFrame(auroraRaf);
    auroraRaf = requestAnimationFrame(() => {
      auroraEls.forEach(({ host, el }) => {
        if (!isShown(host)) { el.style.display = "none"; return; }
        const r = host.getBoundingClientRect(), cs = getComputedStyle(host);
        const z = parseInt(cs.zIndex, 10);
        Object.assign(el.style, { display: "block", left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`,
          borderRadius: cs.borderRadius, zIndex: String(Number.isFinite(z) ? z - 1 : 0) });
      });
    });
  }
  function auroraStart() {
    [".ncop-container", "#sidebarPanel"].forEach((sel) => {
      const host = document.querySelector(sel);
      if (!host) return;
      const el = document.createElement("div");
      el.className = "ncop-fx-aurora"; el.setAttribute("aria-hidden", "true");
      el.innerHTML = '<div class="ncop-fx-aurora__glow"></div>';
      document.body.appendChild(el);
      auroraEls.push({ host, el });
    });
    ro = new ResizeObserver(auroraSync);
    auroraEls.forEach(({ host }) => ro.observe(host));
    window.addEventListener("resize", auroraSync);
    auroraSync();
  }
  function auroraStop() {
    auroraEls.splice(0).forEach(({ el }) => el.remove());
    ro?.disconnect(); ro = null;
    window.removeEventListener("resize", auroraSync);
  }

  function stop() {
    observer?.disconnect(); observer = null;
    clearInterval(pauseTimer); pauseTimer = 0;
    ROOT.classList.remove("ncop-fx-paused");
    if (onOver) { document.removeEventListener("pointerover", onOver); document.removeEventListener("pointerout", onOut); onOver = onOut = null; }
    traceEl?.remove(); traceEl = null; tracePanel = null;
    auroraStop();
    document.getElementById(FX_LAYER_ID)?.replaceChildren();
    ROOT.removeAttribute("data-ncop-fx");
  }

  function set(fx, { replay = false } = {}) {
    stop();
    active = fx && !reduceMQ.matches ? fx : null;
    if (!active) return;
    ROOT.setAttribute("data-ncop-fx", active);
    const start = () => {
      if (active !== fx) return;
      if (OPEN_FX.has(active) || active === "attention" || active === "aurora") {
        document.querySelectorAll(PANEL_SEL).forEach((el) => shown.set(el, isShown(el)));
        observer = new MutationObserver((l) => { onMutations(l); if (active === "aurora") auroraSync(); });
        observer.observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["class", "style"] });
      }
      if (LOOP_FX.has(active)) {
        pauseTimer = setInterval(() => ROOT.classList.toggle("ncop-fx-paused", animating()), 700);
      }
      if (active === "trace") {
        onOver = traceOn; onOut = traceOff;
        document.addEventListener("pointerover", onOver, { passive: true });
        document.addEventListener("pointerout", onOut, { passive: true });
      }
      if (active === "aurora") auroraStart();
      if (replay && OPEN_FX.has(active)) {
        [...document.querySelectorAll(PANEL_SEL)].filter(isShown).slice(0, 8).forEach((el, i) => play(el, i * 70));
      }
      if (replay && active === "attention") document.querySelectorAll(".mapboxgl-popup").forEach(pulse);
    };
    document.body ? start() : document.addEventListener("DOMContentLoaded", start, { once: true });
  }
  reduceMQ.addEventListener?.("change", () => { const t = lookup(readStore().activeId); set(t?.fx || null); });
  // Theme Studio's own windows play the theme's opening effect too
  const opened = (el) => { if (OPEN_FX.has(active)) requestAnimationFrame(() => play(el)); };
  return { set, opened };
})();

// ---------------------------------------------------------------------------
// Boot-time restore (guide §4.7) — runs at module evaluation, before ThemeToggler
// is constructed, so there is no flash of the wrong mode or colours.
// ---------------------------------------------------------------------------
(function bootInject() {
  const state = readStore();
  const t = lookup(state.activeId, state);
  const mode = t ? t.mode : state.mode;
  if (mode === "light") ROOT.setAttribute("data-theme", "night");
  else ROOT.removeAttribute("data-theme");
  if (t && !t.isDefault) applyThemeObject(t, { boot: true });
})();

// The sun/moon button flips between NCOP Day and NCOP Night: remember it, and
// leave any theme (its colours belong to the other mode).
document.addEventListener("click", (e) => {
  if (internalToggle || !e.target.closest?.("#themeToggleBtn")) return;
  setTimeout(() => {
    const s = readStore();
    s.mode = currentMode();
    s.activeId = s.mode === "light" ? "default:night" : "default:day";
    writeStore(s);
    applyThemeObject(null, { boot: true });
    syncDocsMode(s.mode);
    if (pickerModal?.isOpen()) renderPicker();
  }, 0);
}, true);

// ---------------------------------------------------------------------------
// Modal shell — built lazily on first open (guide §4.13)
// ---------------------------------------------------------------------------
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ICONS = {
  palette: '<circle cx="13.5" cy="6.5" r="1.3"/><circle cx="17.5" cy="10.5" r="1.3"/><circle cx="8.5" cy="7.5" r="1.3"/><circle cx="6.5" cy="12.5" r="1.3"/><path d="M12 2a10 10 0 0 0 0 20c.9 0 1.6-.7 1.6-1.6 0-.4-.2-.8-.4-1.1-.3-.3-.4-.7-.4-1.1 0-.9.7-1.6 1.6-1.6H16a6 6 0 0 0 6-6c0-4.9-4.5-8.6-10-8.6z"/>',
  brush: '<path d="m9.06 11.9 8.07-8.06a2.85 2.85 0 1 1 4.03 4.03l-8.06 8.08"/><path d="M7.07 14.94c-1.66 0-3 1.35-3 3.02 0 1.33-2.5 1.52-2 2.02 1.08 1.1 2.49 2.02 4 2.02 2.2 0 4-1.8 4-4.04a3.01 3.01 0 0 0-3-3.02z"/>',
  bookmark: '<path d="m19 21-7-4-7 4V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2v16z"/>',
  close: '<path d="M18 6 6 18M6 6l12 12"/>',
  undo: '<path d="M3 7v6h6"/><path d="M21 17a9 9 0 0 0-15-6.7L3 13"/>',
};
const icon = (name, size = 16) => `<svg width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name]}</svg>`;

function makeModal(id, title, { onClose } = {}) {
  const root = document.createElement("div");
  root.className = "ncop-ts-backdrop";
  root.hidden = true;
  root.innerHTML = `<div class="ncop-ts-modal" id="${id}" role="dialog" aria-modal="true" aria-labelledby="${id}-title">
      <div class="ncop-ts-modal__head"><h2 id="${id}-title">${esc(title)}</h2>
        <button type="button" class="ncop-ts-icon-btn" data-close aria-label="Close">${icon("close")}</button></div>
      <div class="ncop-ts-modal__body"></div>
      <div class="ncop-ts-modal__foot" hidden></div>
    </div>`;
  document.body.appendChild(root);
  let lastFocus = null;
  const api = {
    root, body: root.querySelector(".ncop-ts-modal__body"), foot: root.querySelector(".ncop-ts-modal__foot"),
    isOpen: () => !root.hidden,
    open() { lastFocus = document.activeElement; root.hidden = false; FX.opened(root.firstElementChild); setTimeout(() => root.querySelector(".ncop-ts-modal button, .ncop-ts-modal input")?.focus(), 30); },
    close() { if (root.hidden) return; root.hidden = true; onClose?.(); lastFocus?.focus?.(); },
  };
  root.addEventListener("mousedown", (e) => { if (e.target === root) api.close(); });
  root.querySelector("[data-close]").addEventListener("click", () => api.close());
  root.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); api.close(); } });
  return api;
}

function swatchStrip(colors) {
  return `<span class="ncop-ts-swatch">${colors.map((c) => `<i style="background:${esc(c)}"></i>`).join("")}</span>`;
}
const presetColors = (t) => DEFAULT_SWATCH[t.id] || ["--primary-bg", "--secondary-bg", "--border-light", "--ndma-blue", "--ncop-ts-accent2", "--text-primary"].map((k) => t.vars[k] || "transparent");

// ---------------------------------------------------------------------------
// Theme Picker (guide §4.8 + import §4.9)
// ---------------------------------------------------------------------------
let pickerModal = null;
function openPicker() {
  if (!pickerModal) pickerModal = makeModal("ncop-ts-picker", "Themes");
  renderPicker();
  pickerModal.open();
}
function themeCard(t, activeId) {
  const sub = t.isDefault ? "Original NCOP look" : `${t.fxName} · ${BASEMAP_NAMES[t.mapStyle] || "current basemap"}`;
  return `<button type="button" class="ncop-ts-card${t.id === activeId ? " is-active" : ""}" data-id="${esc(t.id)}" title="${esc(t.desc)}" aria-pressed="${t.id === activeId}">
      ${swatchStrip(presetColors(t))}
      <span class="ncop-ts-card__name">${esc(t.name)}</span>
      <span class="ncop-ts-card__sub">${esc(sub)}</span>
      <span class="ncop-ts-card__mode">${t.mode === "light" ? "Light" : "Dark"}</span>
    </button>`;
}
function renderPicker() {
  const state = readStore();
  const active = state.activeId || (state.mode === "light" ? "default:night" : "default:day");
  const custom = state.templates;
  pickerModal.body.innerHTML = `
    <p class="ncop-ts-note">A theme recolours every panel, control and window, and switches to its own basemap. Map layers, legends and warning colours never change.</p>
    <h3 class="ncop-ts-h">Default</h3>
    <div class="ncop-ts-grid">${DEFAULTS.map((t) => themeCard(t, active)).join("")}</div>
    <h3 class="ncop-ts-h">Themes</h3>
    <div class="ncop-ts-grid">${PRESETS.map((t) => themeCard(t, active)).join("")}</div>
    ${custom.length ? `<h3 class="ncop-ts-h">Your themes</h3><div class="ncop-ts-grid">${custom.map((t) => themeCard({ ...t, fxName: "Custom", mapStyle: t.mapStyle }, active)).join("")}</div>` : ""}
    <details class="ncop-ts-import"><summary>Import a theme (JSON)</summary>
      <textarea id="ncopTsImport" rows="5" spellcheck="false" placeholder='{"name":"My theme","mode":"dark","vars":{"--ndma-blue":"#46b2ff"}}'></textarea>
      <div class="ncop-ts-row"><button type="button" class="ncop-ts-btn ncop-ts-btn--primary" id="ncopTsImportBtn">Import and apply</button><span class="ncop-ts-msg" id="ncopTsImportMsg" role="status"></span></div>
    </details>`;
  pickerModal.body.querySelectorAll(".ncop-ts-card").forEach((b) => b.addEventListener("click", () => { applyTemplateId(b.dataset.id); renderPicker(); }));
  pickerModal.body.querySelector("#ncopTsImportBtn").addEventListener("click", () => {
    const msg = pickerModal.body.querySelector("#ncopTsImportMsg");
    try {
      const { theme, dropped } = importJSON(pickerModal.body.querySelector("#ncopTsImport").value);
      applyTemplateId(theme.id);
      renderPicker();
      const m = pickerModal.body.querySelector("#ncopTsImportMsg");
      m.className = "ncop-ts-msg is-ok";
      m.textContent = `Imported "${theme.name}".${dropped.length ? ` Skipped: ${dropped.join(", ")}.` : ""}`;
    } catch (err) {
      msg.className = "ncop-ts-msg is-bad";
      msg.textContent = err instanceof SyntaxError ? "That is not valid JSON." : err.message;
    }
  });
}

function importJSON(text) {
  const d = JSON.parse(text);
  const vars = d && typeof d.vars === "object" && d.vars ? d.vars : null;
  if (!vars) throw new Error('No "vars" object in this JSON.');
  const clean = {}, dropped = [];
  for (const [k, v] of Object.entries(vars)) {
    // only real custom-property names, short plain strings, no braces / angle brackets; hazard colours refused
    if (/^--[a-z0-9-]{1,40}$/i.test(k) && !LOCKED.test(k) && cleanValue(v)) clean[k] = v;
    else dropped.push(k);
  }
  if (!Object.keys(clean).length) throw new Error("No usable theme colours found.");
  const theme = {
    id: "t" + Date.now().toString(36), name: String(d.name || "Imported theme").slice(0, 60), vars: clean,
    mode: d.mode === "light" || d.mode === "dark" ? d.mode : currentMode(),
  };
  const s = readStore(); s.templates.push(theme); writeStore(s);
  return { theme, dropped };
}

// ---------------------------------------------------------------------------
// Custom Theme Creator — live editing (guide §4.10)
// ---------------------------------------------------------------------------
let creatorModal = null, baseline = {}, working = {}, seedExtras = {}, editingId = null, catId = "accent", applyRaf = 0, preCreator = null;
function captureBaseline() {
  const cs = getComputedStyle(ROOT);
  baseline = {};
  ALL_VARS.forEach((v) => { baseline[v] = cs.getPropertyValue(v).trim(); });
}
function liveApply() {
  cancelAnimationFrame(applyRaf);
  applyRaf = requestAnimationFrame(() => {
    const vars = { ...(seedExtras.vars || {}), ...working };
    if (Object.keys(vars).length) {
      ROOT.setAttribute("data-ncop-theme", seedExtras.key || "custom");
      inject(vars, currentMode());
    } else {
      styleEl().textContent = "";
      ROOT.removeAttribute("data-ncop-theme");
    }
    toggleAttr("data-ncop-radius", vars["--ncop-ts-radius"] ? "on" : null);
  });
}
function setVar(v, val) {
  if (val === baseline[v]) delete working[v];
  else working[v] = val;
  liveApply();
  updateCount();
}
function updateCount() {
  const n = Object.keys(working).length;
  const el = creatorModal?.foot.querySelector("[data-count]");
  if (el) el.textContent = `${n} change${n === 1 ? "" : "s"}`;
}

function openCreator(seed) {
  if (!creatorModal) creatorModal = makeModal("ncop-ts-creator", "Custom theme", { onClose: cancelCreator });
  const isExplicitSeed = Boolean(seed);
  const state = readStore();
  const active = lookup(state.activeId, state);
  const seedTheme = seed || (active && !active.isDefault ? active : null);
  preCreator = state.activeId;
  editingId = seed && !seed.preset ? seed.id : null;
  // A fresh theme inherits the current COLOURS, but never the current theme's effect or basemap (guide §4.10).
  seedExtras = {
    key: seedTheme?.key || null,
    vars: seedTheme ? { ...seedTheme.vars } : {},
    fx: isExplicitSeed ? seedTheme?.fx || null : null,
    fxName: isExplicitSeed ? seedTheme?.fxName || null : null,
    mapStyle: isExplicitSeed ? seedTheme?.mapStyle || null : null,
    glass: isExplicitSeed ? seedTheme?.glass || null : null,
    font: isExplicitSeed ? seedTheme?.font || null : null,
    numbers: isExplicitSeed ? seedTheme?.numbers || null : null,
    texture: isExplicitSeed ? seedTheme?.texture || null : null,
    mode: seedTheme?.mode || currentMode(),
  };
  if (seedTheme && !seedTheme.isDefault) { ensureMode(seedTheme.mode); applyThemeObject({ ...seedTheme, fx: seedExtras.fx }, { boot: true }); }
  captureBaseline();
  working = {};
  catId = "accent";
  creatorModal.foot.hidden = false;
  creatorModal.foot.innerHTML = `
    <input type="text" id="ncopTsName" class="ncop-ts-input" maxlength="60" placeholder="Theme name" value="${esc(editingId ? seed.name : "")}">
    <span class="ncop-ts-count" data-count>0 changes</span>
    <button type="button" class="ncop-ts-btn" data-cancel>Cancel</button>
    <button type="button" class="ncop-ts-btn ncop-ts-btn--primary" data-save>${editingId ? "Save changes" : "Save theme"}</button>`;
  creatorModal.foot.querySelector("[data-cancel]").addEventListener("click", () => creatorModal.close());
  creatorModal.foot.querySelector("[data-save]").addEventListener("click", saveCreator);
  renderCreator();
  creatorModal.open();
}
function renderCreator() {
  const cat = CATEGORIES.find((c) => c.id === catId);
  const rows = cat.locked
    ? `<p class="ncop-ts-note">These colours carry meaning on the map and stay the same in every theme: warning severities, air-quality bands, rain, flood status, map legends and layer colours.</p>`
    : cat.props.map((p) => {
        const val = working[p.v] ?? baseline[p.v] ?? "";
        const col = p.t === "text" ? null : parseColor(val);
        return `<div class="ncop-ts-tok${working[p.v] != null ? " is-changed" : ""}" data-v="${p.v}">
            <label for="ncopTs${p.v}">${esc(p.l)}<code>${p.v}</code></label>
            ${col ? `<input type="color" value="${col.hex}" data-alpha="${col.alpha}" aria-label="${esc(p.l)} colour">` : '<span class="ncop-ts-tok__nocolor"></span>'}
            <input type="text" id="ncopTs${p.v}" class="ncop-ts-input" value="${esc(val)}" spellcheck="false">
            <button type="button" class="ncop-ts-icon-btn" data-revert title="Back to the theme's value" aria-label="Revert ${esc(p.l)}">${icon("undo", 14)}</button>
          </div>`;
      }).join("");
  creatorModal.body.innerHTML = `
    <div class="ncop-ts-creator">
      <nav class="ncop-ts-cats" aria-label="Areas">${CATEGORIES.map((c) => `<button type="button" class="ncop-ts-cat${c.id === catId ? " is-active" : ""}${c.locked ? " is-locked" : ""}" data-cat="${c.id}">${esc(c.name)}${c.locked ? ' <span class="ncop-ts-lock">locked</span>' : ""}</button>`).join("")}</nav>
      <div class="ncop-ts-toks">${rows}</div>
    </div>`;
  creatorModal.body.querySelectorAll("[data-cat]").forEach((b) => b.addEventListener("click", () => { catId = b.dataset.cat; renderCreator(); }));
  creatorModal.body.querySelectorAll(".ncop-ts-tok").forEach((row) => {
    const v = row.dataset.v, color = row.querySelector('input[type="color"]'), text = row.querySelector('input[type="text"]');
    color?.addEventListener("input", () => {
      const a = parseFloat(color.dataset.alpha);
      const val = a < 1 ? rgba(color.value, a) : color.value;
      text.value = val; row.classList.add("is-changed"); setVar(v, val);
    });
    text.addEventListener("change", () => {
      if (!cleanValue(text.value)) { text.value = working[v] ?? baseline[v]; return; }
      const c = parseColor(text.value); if (c && color) { color.value = c.hex; color.dataset.alpha = c.alpha; }
      row.classList.toggle("is-changed", text.value !== baseline[v]); setVar(v, text.value.trim());
    });
    row.querySelector("[data-revert]").addEventListener("click", () => { delete working[v]; liveApply(); updateCount(); renderCreator(); });
  });
  updateCount();
}
function saveCreator() {
  const name = (creatorModal.foot.querySelector("#ncopTsName").value || "").trim() || "My NCOP theme";
  const s = readStore();
  const theme = {
    id: editingId || "t" + Date.now().toString(36), name: name.slice(0, 60), mode: currentMode(),
    vars: { ...(seedExtras.vars || {}), ...working },
    fx: seedExtras.fx, fxName: seedExtras.fxName, mapStyle: seedExtras.mapStyle,
    glass: seedExtras.glass, font: seedExtras.font, numbers: seedExtras.numbers, texture: seedExtras.texture, key: "custom",
  };
  if (editingId) s.templates = s.templates.map((t) => (t.id === editingId ? theme : t));
  else s.templates.push(theme);
  s.activeId = theme.id; s.mode = theme.mode;
  writeStore(s);
  preCreator = theme.id;                     // don't revert on close
  working = {};
  creatorModal.close();
  applyThemeObject(theme, { boot: true });
  FX.set(theme.fx || null);
  if (savedModal?.isOpen()) renderSaved();
}
function cancelCreator() {
  if (creatorModal) creatorModal.foot.hidden = true;
  working = {};
  const t = lookup(preCreator);
  ensureMode(t ? t.mode : readStore().mode);
  applyThemeObject(t && !t.isDefault ? t : null, { boot: true });
}

// ---------------------------------------------------------------------------
// Saved Themes (guide §4.11 / §4.12)
// ---------------------------------------------------------------------------
let savedModal = null;
function openSaved() {
  if (!savedModal) savedModal = makeModal("ncop-ts-saved", "Saved themes");
  renderSaved();
  savedModal.open();
}
function renderSaved() {
  const s = readStore();
  savedModal.body.innerHTML = s.templates.length
    ? `<ul class="ncop-ts-saved">${s.templates.map((t) => `<li class="${t.id === s.activeId ? "is-active" : ""}">
          ${swatchStrip(presetColors(t))}
          <span class="ncop-ts-saved__name">${esc(t.name)}<small>${t.mode === "light" ? "Light" : "Dark"}${t.id === s.activeId ? " · in use" : ""}</small></span>
          <span class="ncop-ts-saved__actions">
            <button type="button" class="ncop-ts-btn" data-apply="${esc(t.id)}">Apply</button>
            <button type="button" class="ncop-ts-btn" data-edit="${esc(t.id)}">Edit</button>
            <button type="button" class="ncop-ts-btn" data-dup="${esc(t.id)}">Duplicate</button>
            <button type="button" class="ncop-ts-btn" data-export="${esc(t.id)}">Export</button>
            <button type="button" class="ncop-ts-btn ncop-ts-btn--quiet" data-del="${esc(t.id)}">Delete</button>
          </span></li>`).join("")}</ul>`
    : `<div class="ncop-ts-empty">${icon("bookmark", 22)}<p>No saved themes yet.</p><p class="ncop-ts-note">Make one with the brush button, or import one from the Themes window.</p></div>`;
  const by = (attr, fn) => savedModal.body.querySelectorAll(`[data-${attr}]`).forEach((b) => b.addEventListener("click", () => fn(b.dataset[attr], b)));
  by("apply", (id) => { applyTemplateId(id); renderSaved(); });
  by("edit", (id) => { const t = lookup(id); if (t) { savedModal.close(); openCreator(t); } });
  by("dup", (id) => {
    const st = readStore(), t = lookup(id, st);
    if (!t) return;
    st.templates.push({ ...t, id: "t" + Date.now().toString(36), name: `${t.name} copy`.slice(0, 60) });
    writeStore(st); renderSaved();
  });
  by("export", (id, b) => { const t = lookup(id); if (t) { exportJSON(t); b.textContent = "Exported"; } });
  by("del", (id) => {
    const st = readStore();
    st.templates = st.templates.filter((t) => t.id !== id);
    if (st.activeId === id) { st.activeId = null; applyThemeObject(null, { boot: true }); }   // deleting the theme in use returns to the default
    writeStore(st); renderSaved();
  });
}
function exportJSON(theme) {
  const json = JSON.stringify({ name: theme.name, mode: theme.mode || null, vars: Object.fromEntries(Object.entries(theme.vars || {}).filter(([k]) => !LOCKED.test(k))) }, null, 2);
  try { navigator.clipboard?.writeText(json).catch(() => {}); } catch (_) { /* clipboard blocked */ }
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([json], { type: "application/json" }));
  a.download = `${theme.name.replace(/[^\w-]+/g, "-").toLowerCase()}.json`;
  document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 0);
}

// ---------------------------------------------------------------------------
// The three buttons, next to the sun/moon button in the header card
// ---------------------------------------------------------------------------
function mountButtons() {
  const card = document.querySelector(".ncop-container");
  if (!card || card.querySelector(".ncop-ts-cluster")) return;
  const group = document.createElement("div");
  group.className = "ncop-ts-cluster";
  group.setAttribute("role", "group");
  group.setAttribute("aria-label", "Themes");
  group.innerHTML = `
    <button type="button" id="ncop-theme-picker-btn" class="ncop-ts-hbtn" title="Themes" aria-label="Themes">${icon("palette", 15)}</button>
    <button type="button" id="ncop-theme-creator-btn" class="ncop-ts-hbtn" title="Create a custom theme" aria-label="Create a custom theme">${icon("brush", 15)}</button>
    <button type="button" id="ncop-theme-saved-btn" class="ncop-ts-hbtn" title="Saved themes" aria-label="Saved themes">${icon("bookmark", 15)}</button>
    <span class="ncop-ts-cluster__slot" aria-hidden="true"></span>`;
  card.appendChild(group);
  group.querySelector("#ncop-theme-picker-btn").addEventListener("click", (e) => { e.stopPropagation(); openPicker(); });
  group.querySelector("#ncop-theme-creator-btn").addEventListener("click", (e) => { e.stopPropagation(); openCreator(); });
  group.querySelector("#ncop-theme-saved-btn").addEventListener("click", (e) => { e.stopPropagation(); openSaved(); });
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountButtons, { once: true });
else mountButtons();

// Debug / support handle (guide §6)
window.__ncopTheme = {
  open: openPicker, openCreator, openSaved, apply: applyTemplateId,
  presets: PRESETS.map((p) => ({ id: p.id, name: p.name, mode: p.mode, fx: p.fx, basemap: p.mapStyle })),
  import: (text) => importJSON(text).theme, read: readStore,
};
