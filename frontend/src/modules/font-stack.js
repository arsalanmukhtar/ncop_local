// ===========================================================================
// font-stack.js — keep label layers readable on every basemap
// ---------------------------------------------------------------------------
// NCOP ships both Mapbox-hosted styles and three OpenFreeMap ones (Liberty,
// Bright, Positron). They do not serve the same fonts:
//
//   Mapbox styles      glyphs: mapbox://fonts/... — "Open Sans *", "Arial Unicode MS *"
//   OpenFreeMap styles glyphs: tiles.openfreemap.org/fonts/... — "Noto Sans *" only
//
// Measured 14 Dec 2026:
//   https://tiles.openfreemap.org/fonts/Noto%20Sans%20Bold/0-255.pbf   -> 200
//   https://tiles.openfreemap.org/fonts/Open%20Sans%20Bold/0-255.pbf   -> 404
//
// Mapbox GL requests the WHOLE stack as one comma-joined URL
// (`.../fonts/Open Sans Bold,Arial Unicode MS Bold/0-255.pbf`), so naming a
// font the glyph host does not have 404s the whole request and the labels
// simply do not draw — which is what was happening to every NCOP symbol layer
// on an OpenFreeMap basemap, one 404 per glyph range.
//
// Rather than hard-code a font per call site in twenty modules (and get it
// wrong the next time a basemap is added), `map.addLayer` is wrapped once so
// any layer's `text-font` is translated to what the ACTIVE style's glyph host
// actually serves. Nothing else about the layer is touched.
// ===========================================================================

/** What each of NCOP's font names is called on an OpenFreeMap glyph host. */
const TO_OPENFREEMAP = {
  "Open Sans Regular": "Noto Sans Regular",
  "Open Sans Bold": "Noto Sans Bold",
  "Open Sans Italic": "Noto Sans Italic",
  "Arial Unicode MS Regular": "Noto Sans Regular",
  "Arial Unicode MS Bold": "Noto Sans Bold",
};

/** True when the style's glyphs come from OpenFreeMap rather than Mapbox. */
export function usesOpenFreeMapGlyphs(map) {
  try {
    return String(map?.getStyle?.()?.glyphs || "").indexOf("openfreemap.org") !== -1;
  } catch {
    return false;                       // style not loaded yet: assume the Mapbox default
  }
}

/** The given stack, translated for this map's glyph host. Returns the same array when nothing
 *  needs changing, so a layer that already names the right fonts is passed through untouched. */
export function fontStackFor(map, stack) {
  if (!Array.isArray(stack) || !stack.length || !usesOpenFreeMapGlyphs(map)) return stack;
  const out = [];
  for (const f of stack) {
    const mapped = TO_OPENFREEMAP[f] || f;
    if (!out.includes(mapped)) out.push(mapped);   // both Open Sans and Arial map to one Noto
  }
  return out.length === stack.length && out.every((f, i) => f === stack[i]) ? stack : out;
}

/** A copy of the layer with its text-font translated, or the layer itself when it has none. */
function translated(map, layer) {
  const stack = layer?.layout?.["text-font"];
  if (!Array.isArray(stack)) return layer;         // absent, or a data-driven expression
  const fixed = fontStackFor(map, stack);
  if (fixed === stack) return layer;
  return { ...layer, layout: { ...layer.layout, "text-font": fixed } };
}

/**
 * Wrap `map.addLayer` so every label layer asks for fonts the active style can serve.
 * Idempotent, and safe to call before the style has loaded.
 */
export function installFontStackFix(map) {
  if (!map || map.__ncopFontStackFix) return;
  map.__ncopFontStackFix = true;
  const add = map.addLayer.bind(map);
  map.addLayer = function (layer, beforeId) {
    return add(translated(map, layer), beforeId);
  };
}
