// Weather effects for the Decision Board map.
//
// Draws rain or snow INSIDE the boundaries of the districts a hazard is flagged
// for, as a decoration over the ladder choropleth. It is off by default and the
// operator turns it on; nothing here is quantitative. Density follows the ladder
// level (Normal..Severe), never the millimetres on the card, so that nobody can
// read "more animation" as "more rain".
//
// Two ideas keep it cheap, both borrowed from a WebGL Leaflet plugin and moved
// to a 2-D canvas:
//
//   1. Rain is not N falling objects. It is ONE small tile of streaks, repeated,
//      and scrolled by moving the pattern's transform. So a frame costs one
//      fillRect, whatever the district count or the apparent drop count.
//   2. Clipping is a stencil, not a path. The affected districts are filled once
//      into an offscreen mask; each frame ends with one destination-in drawImage.
//      Projecting the boundaries happens when the camera settles, not per frame.
//
// The canvas floats over the map and never joins its render loop, so the
// choropleth, roads, terrain and susceptibility layers are not repainted.

const TILE = 120;                 // pattern tile, device px
const MIN_ZOOM = 3.2;             // low enough that the whole-country view still animates
const MAX_BACKING_PX = 2.6e6;     // cap the canvases; this is texture, not detail
const FADE_MS = 260;
const MASK_EPS = 1.4;             // drop boundary points closer than this, in px
const MAX_MASK_POINTS = 120000;   // hard ceiling on projection work per rebuild

// The seven atmospheric hazards. Each is one periodic tile scrolled by a transform,
// and three tile makers cover all of them: streaks (rain, storm, wind), dots (snow,
// cold) and soft blobs (fog, dust). A group still costs one fillRect per layer plus
// one drawImage per frame, so the cost is in layers - at most three - and never in
// the number of drops, flakes or districts.
//
//   a       peak alpha at Severe, scaled down the ladder by LVL
//   v       scroll speed, device px per second
//   ang     degrees the pattern leans; 90 reads as horizontal
//   sway    sideways drift amplitude in px, for things that do not fall straight
//   layers  parallax copies; the number is the size multiplier for that copy
//   halo    dots only: a dark disc behind, so pale specks survive a light basemap
//   flash   storm only: a brief brightening of the whole district
// col is the light core, dk the dark casing under it. The pair is what makes an effect
// legible on CARTO Positron and on Dark Matter alike; alpha now only sets how heavy the
// weather looks, not whether it can be seen at all.
const KINDS = {
  rain:  { a: .52, v: 760, ang: 15, sway: 0,  col: "#eaf2ff", dk: "#0b1a2e", make: "streak", w: 1.4, len: 30, n: 84, layers: [1] },
  storm: { a: .60, v: 900, ang: 22, sway: 0,  col: "#f2f6ff", dk: "#080f1c", make: "streak", w: 1.6, len: 36, n: 96, layers: [1], flash: true },
  wind:  { a: .46, v: 900, ang: 96, sway: 0,  col: "#eef5ff", dk: "#132235", make: "gust", w: 1.5, len: 86, n: 26, pulse: 1.15, layers: [1, .62, 1.6] },
  snow:  { a: .62, v: 55,  ang: 0,  sway: 9,  col: "#ffffff", dk: "#1b2b40", make: "dot",  r: 2.0, n: 66, halo: .34, layers: [1, .68, 1.5] },
  cold:  { a: .34, v: 14,  ang: 0,  sway: 4,  col: "#dcefff", dk: "#16293f", make: "dot",  r: 1.0, n: 30, halo: .26, layers: [1] },
  fog:   { a: .62, v: 9,   ang: 0,  sway: 26, col: "#f4f8fc", dk: "#2b3647", make: "blob", r: 31, n: 21, pulse: .22, layers: [1, 1.5, 2.3] },
  air:   { a: .60, v: 11,  ang: 0,  sway: 20, col: "#e6cfa6", dk: "#3b2a14", make: "blob", r: 27, n: 23, pulse: .19, layers: [1, 1.45, 2.2] },
};
// Watch barely whispers, Severe is full strength. One table instead of five rows
// per hazard, which is also five fewer tiles to build and cache.
const LVL = [0, .34, .50, .66, .82, 1];

// A group is one kind at one level. Two districts with rain at different levels
// are two groups and need two stencils, or the overlap is drawn twice.
const gid = (g) => g.kind + ":" + g.level;

const reducedMotion = () =>
  typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches;

function makeCanvas(w, h) {
  const c = document.createElement("canvas");
  c.width = Math.max(1, w); c.height = Math.max(1, h);
  return c;
}

// Every mark is drawn twice into the tile: a dark casing first, then a light core on
// top. That is how map labels survive any basemap, and it is why these effects read on
// CARTO Positron and on Dark Matter, on satellite imagery and on Neon Glow, without
// knowing which one is loaded. Both passes are baked in when the tile is built and
// cached, so a frame still costs exactly one fillRect per layer.
const INK_DK = "#0a1220";

// Streaks: rain, thunderstorms, strong wind. A streak running off the bottom is drawn
// again a tile higher, so the tile repeats without a seam.
function streakTile(k, lv, s) {
  const c = makeCanvas(TILE, TILE), x = c.getContext("2d");
  x.lineCap = "round";
  const n = Math.max(4, Math.round(k.n * lv * s));
  const core = k.w * s, case_ = core + 1.7;
  for (let i = 0; i < n; i++) {
    const px = Math.random() * TILE, py = Math.random() * TILE;
    const len = k.len * s * (0.7 + Math.random() * 0.6);
    const al = 0.45 + Math.random() * 0.55;
    for (const pass of [0, 1]) {
      x.strokeStyle = pass ? k.col : (k.dk || INK_DK);
      x.lineWidth = pass ? core : case_;
      x.globalAlpha = pass ? al : al * 0.5;
      for (const dy of [0, -TILE]) {
        x.beginPath(); x.moveTo(px, py + dy); x.lineTo(px, py + dy + len); x.stroke();
      }
    }
  }
  return c;
}

// Dots: snow, cold. Edge dots are repeated on the opposite side so the tile is seamless
// both ways. The dark disc behind each one is the casing.
function dotTile(k, lv, s) {
  const c = makeCanvas(TILE, TILE), x = c.getContext("2d");
  const n = Math.max(3, Math.round(k.n * lv * s));
  for (let i = 0; i < n; i++) {
    const px = Math.random() * TILE, py = Math.random() * TILE;
    const r = k.r * s * (0.65 + Math.random() * 0.7);
    const al = 0.5 + Math.random() * 0.5;
    for (const dx of [0, -TILE, TILE]) for (const dy of [0, -TILE, TILE]) {
      if ((dx || dy) && (px + dx < -r * 2 || px + dx > TILE + r * 2 || py + dy < -r * 2 || py + dy > TILE + r * 2)) continue;
      x.globalAlpha = al * (k.halo || 0.34); x.fillStyle = k.dk || INK_DK;
      x.beginPath(); x.arc(px + dx, py + dy, r * 1.95, 0, Math.PI * 2); x.fill();
      x.globalAlpha = al; x.fillStyle = k.col;
      x.beginPath(); x.arc(px + dx, py + dy, r, 0, Math.PI * 2); x.fill();
    }
  }
  return c;
}

// Soft blobs: dense fog, air pollution. A light puff inside a wider dark one, both
// fading to nothing, so the result reads as a veil on a pale basemap and on a black
// one without ever looking like particles.
function blobTile(k, lv, s) {
  const c = makeCanvas(TILE, TILE), x = c.getContext("2d");
  const n = Math.max(3, Math.round(k.n * lv));
  const dk = k.dk || INK_DK;
  for (let i = 0; i < n; i++) {
    const px = Math.random() * TILE, py = Math.random() * TILE;
    const r = k.r * s * (0.6 + Math.random() * 0.8);
    const al = 0.45 + Math.random() * 0.4;
    for (const dx of [0, -TILE, TILE]) for (const dy of [0, -TILE, TILE]) {
      const cx = px + dx, cy = py + dy, rr = r * 1.22;
      if ((dx || dy) && (cx < -rr || cx > TILE + rr || cy < -rr || cy > TILE + rr)) continue;
      const gd = x.createRadialGradient(cx, cy, 0, cx, cy, rr);
      gd.addColorStop(0, dk); gd.addColorStop(1, "rgba(0,0,0,0)");
      x.globalAlpha = al * 0.42; x.fillStyle = gd;
      x.beginPath(); x.arc(cx, cy, rr, 0, Math.PI * 2); x.fill();
      const gl = x.createRadialGradient(cx, cy, 0, cx, cy, r);
      gl.addColorStop(0, k.col); gl.addColorStop(1, "rgba(0,0,0,0)");
      x.globalAlpha = al; x.fillStyle = gl;
      x.beginPath(); x.arc(cx, cy, r, 0, Math.PI * 2); x.fill();
    }
  }
  return c;
}

// Wind: tapered filaments, not dashes. A streamline is faint at both ends and strongest
// across its middle, and that taper is what tells the eye this is air moving PAST the
// ground rather than rain falling through it. Each filament also bends slightly across
// its run, so a field of them reads as flow instead of as ruled lines. Because the ends
// fade to nothing, the tile seam is invisible without any extra work.
//
// HONEST LIMIT: the board document carries a gust SPEED per district and no bearing, so
// the angle below is the look of airflow, not a measured direction. Level still drives
// how many filaments there are and how hard they pulse, which is the part that is real.
function gustTile(k, lv, s) {
  const c = makeCanvas(TILE, TILE), x = c.getContext("2d");
  x.lineCap = "round";
  const n = Math.max(3, Math.round(k.n * lv * s));
  const SEG = 7;
  for (let i = 0; i < n; i++) {
    const px = Math.random() * TILE, py = Math.random() * TILE;
    const len = k.len * s * (0.55 + Math.random() * 0.95);
    const bend = (Math.random() - 0.5) * k.len * s * 0.26;
    const al = 0.40 + Math.random() * 0.60;
    const core = k.w * s * (0.7 + Math.random() * 0.8);
    for (const dy of [0, -TILE]) {
      for (let g = 0; g < SEG; g++) {
        const t0 = g / SEG, t1 = (g + 1) / SEG;
        const f = Math.sin(((t0 + t1) / 2) * Math.PI);          // 0 at both ends, 1 mid-run
        const y0 = py + dy + len * t0, y1 = py + dy + len * t1;
        const x0 = px + bend * Math.sin(t0 * Math.PI), x1 = px + bend * Math.sin(t1 * Math.PI);
        for (const pass of [0, 1]) {
          x.strokeStyle = pass ? k.col : (k.dk || INK_DK);
          x.lineWidth = (pass ? core : core + 1.5) * (0.4 + f * 0.6);
          x.globalAlpha = al * f * (pass ? 1 : 0.5);
          x.beginPath(); x.moveTo(x0, y0); x.lineTo(x1, y1); x.stroke();
        }
      }
    }
  }
  return c;
}

const MAKERS = { streak: streakTile, dot: dotTile, blob: blobTile, gust: gustTile };

export function createWeatherFx(opts) {
  const map = opts.map, SRC = opts.sourceId, SLAYER = opts.sourceLayer;

  let enabled = false, groups = [], raf = 0, started = 0, moving = false, dead = false;
  let fx = null, fctx = null, scratch = null, sctx = null;
  const masks = new Map();          // kind -> canvas
  const tiles = new Map();          // "kind:level:layer" -> { tile, pattern }
  let rect = { left: 0, top: 0, width: 0, height: 0 }, scale = 1;
  // Why nothing is showing, when nothing is showing. Read it from the console as
  // window.__ncopWeatherFx.diag(), or through the switch tooltip on the board.
  const diag = { features: 0, matched: 0, error: "" };
  let debugOn = false;
  let maskKey = "", maskAt = 0;

  // Measure the map's OWN container, not the canvas's parent. In Mapbox GL the
  // .mapboxgl-canvas-container div has no height of its own - the canvas inside it is
  // absolutely positioned - so measuring that returned 1367x0 and produced a canvas one
  // pixel tall. Everything drew into that strip and nothing was ever visible.
  // map.project() is relative to this same element, so the two now agree.
  function mapRect() {
    let r = map.getContainer() && map.getContainer().getBoundingClientRect();
    if (!r || r.width < 2 || r.height < 2) {
      const cv = map.getCanvas();
      r = cv && cv.getBoundingClientRect();
    }
    return r && r.width >= 2 && r.height >= 2 ? r : null;
  }

  function ensure() {
    if (fx) return;
    fx = makeCanvas(1, 1);
    fx.id = "db-weather-fx";
    fx.setAttribute("aria-hidden", "true");
    fx.style.cssText = "position:fixed;left:0;top:0;pointer-events:none;z-index:" + (opts.zIndex || 4) +
      ";opacity:0;transition:opacity " + FADE_MS + "ms ease";
    document.body.appendChild(fx);
    fctx = fx.getContext("2d", { alpha: true });
    fit();
  }

  // Size every canvas to the map's rect. The backing store is capped: this is a
  // texture, so a half-resolution one is indistinguishable and a quarter of the
  // memory. Four full-DPR canvases on a large screen would cost over 100 MB.
  function fit() {
    if (!fx) return;
    const r = mapRect(); if (!r) return;      // laid out yet? if not, frame() retries
    rect = { left: r.left, top: r.top, width: r.width, height: r.height };
    const dpr = Math.min(window.devicePixelRatio || 1, 1.5);
    const want = r.width * dpr * r.height * dpr;
    scale = dpr * (want > MAX_BACKING_PX ? Math.sqrt(MAX_BACKING_PX / want) : 1);
    const bw = Math.max(1, Math.round(r.width * scale)), bh = Math.max(1, Math.round(r.height * scale));
    for (const c of [fx, scratch, ...masks.values()]) {
      if (!c) continue;
      if (c.width !== bw || c.height !== bh) { c.width = bw; c.height = bh; }
    }
    fx.style.left = r.left + "px"; fx.style.top = r.top + "px";
    fx.style.width = r.width + "px"; fx.style.height = r.height + "px";
    if (!scratch) { scratch = makeCanvas(bw, bh); sctx = scratch.getContext("2d", { alpha: true }); }
  }

  function patternFor(kind, level, layer) {
    const key = kind + ":" + level + ":" + layer;
    let hit = tiles.get(key);
    if (hit) return hit;
    const k = KINDS[kind];
    if (!k || !k.layers[layer]) return null;
    const tile = MAKERS[k.make](k, LVL[level] || 1, k.layers[layer]);
    hit = { tile, pattern: fctx.createPattern(tile, "repeat") };
    tiles.set(key, hit);
    return hit;
  }

  // Fill the affected districts into one mask per kind. Tile-clipped geometry
  // comes back in pieces with cut edges; for a mask that is harmless, because
  // the union is what matters and the cuts fall inside it.
  function buildMasks() {
    if (!fx) return;
    masks.forEach((c) => c.getContext("2d").clearRect(0, 0, c.width, c.height));

    // One unfiltered query, then match the names here. Handing a filter expression to
    // querySourceFeatures is a silent failure mode: if it is rejected the call throws,
    // a swallowed throw leaves an empty stencil, and an empty stencil shows nothing at
    // all with no clue why. Matching in JS also means one query for every group rather
    // than one query each.
    diag.matched = 0;
    diag.error = "";
    let feats = [];
    try {
      feats = map.querySourceFeatures(SRC, { sourceLayer: SLAYER }) || [];
    } catch (err) {
      diag.error = String((err && err.message) || err);
    }
    diag.features = feats.length;

    let budget = MAX_MASK_POINTS;
    for (const g of groups) {
      let m = masks.get(gid(g));
      if (!m) { m = makeCanvas(fx.width, fx.height); masks.set(gid(g), m); }
      if (m.width !== fx.width || m.height !== fx.height) { m.width = fx.width; m.height = fx.height; }
      const ctx = m.getContext("2d");
      ctx.fillStyle = "#fff";
      const want = new Set(g.names);
      for (const f of feats) {
        const nm = f.properties && f.properties.name != null ? f.properties.name : f.id;
        if (!want.has(nm)) { continue; }
        diag.matched++;
        const geom = f.geometry; if (!geom) continue;
        const polys = geom.type === "Polygon" ? [geom.coordinates]
          : geom.type === "MultiPolygon" ? geom.coordinates : [];
        for (const poly of polys) {
          ctx.beginPath();
          for (const ring of poly) {
            let px = 0, py = 0, first = true;
            for (const pt of ring) {
              if (budget-- < 0) break;
              const q = map.project(pt);
              const x = q.x * scale, y = q.y * scale;
              if (!first && Math.abs(x - px) < MASK_EPS && Math.abs(y - py) < MASK_EPS) continue;
              if (first) { ctx.moveTo(x, y); first = false; } else ctx.lineTo(x, y);
              px = x; py = y;
            }
            ctx.closePath();
          }
          ctx.fill("evenodd");
        }
      }
    }
    maskKey = signature();
    maskAt = performance.now();
  }

  function signature() {
    const c = map.getCenter();
    return groups.map((g) => g.kind + g.level + "|" + g.names.join(",")).join(";") +
      "@" + c.lng.toFixed(4) + "," + c.lat.toFixed(4) + "," + map.getZoom().toFixed(2) +
      "," + map.getBearing().toFixed(1) + "," + map.getPitch().toFixed(1) +
      "," + Math.round(rect.width) + "x" + Math.round(rect.height);
  }

  function live() {
    return enabled && !dead && groups.length > 0 && !reducedMotion() &&
      !document.hidden && map.getZoom() >= MIN_ZOOM;
  }

  function frame(ts) {
    raf = 0;
    if (!live()) { if (fx) fx.style.opacity = "0"; return; }
    if (!started) started = ts;
    const t = (ts - started) / 1000;

    if (moving) { fx.style.opacity = "0"; raf = requestAnimationFrame(frame); return; }
    // Self-heal a degenerate canvas: if the map was not laid out when we first sized
    // ourselves, try again rather than drawing into a sliver for the rest of the session.
    if (fx.width < 2 || fx.height < 2) { fit(); maskKey = ""; }
    if (fx.width < 2 || fx.height < 2) { raf = requestAnimationFrame(frame); return; }
    if (maskKey !== signature()) buildMasks();
    // Opacity used to be held at 0 for 40 ms after each stencil rebuild, to avoid a
    // flash. That was fragile: anything that rebuilt the stencil every frame pinned
    // the canvas at 0 and the effect never appeared at all. Not worth the risk.
    fx.style.opacity = "1";

    fctx.clearRect(0, 0, fx.width, fx.height);
    for (const g of groups) {
      const mask = masks.get(gid(g)); if (!mask) continue;
      const k = KINDS[g.kind]; if (!k) continue;
      const lv = LVL[g.level] || 1;
      if (debugOn) {                 // __ncopWeatherFx.debug(true): paint the stencil itself
        sctx.clearRect(0, 0, scratch.width, scratch.height);
        sctx.globalCompositeOperation = "source-over";
        sctx.globalAlpha = 1; sctx.fillStyle = "#ff00ff";
        sctx.fillRect(0, 0, scratch.width, scratch.height);
        sctx.globalCompositeOperation = "destination-in";
        sctx.drawImage(mask, 0, 0);
        sctx.globalCompositeOperation = "source-over";
        fctx.drawImage(scratch, 0, 0);
        continue;
      }
      const layers = k.layers.length;
      sctx.clearRect(0, 0, scratch.width, scratch.height);
      sctx.globalCompositeOperation = "source-over";
      for (let i = 0; i < layers; i++) {
        const got = patternFor(g.kind, g.level, i); if (!got || !got.pattern) continue;
        // A bigger parallax copy drifts slower, which is what sells the depth.
        const off = (t * k.v * scale / k.layers[i]) % TILE;
        const sway = k.sway ? Math.sin(t * 0.5 + i * 2.1) * k.sway * scale : 0;
        if (got.pattern.setTransform) {
          const mx = new DOMMatrix();
          if (k.ang) mx.rotateSelf(k.ang);
          mx.translateSelf(sway, off);
          got.pattern.setTransform(mx);
        }
        // Gusts breathe: each layer swells and drops on its own phase, so what crosses the
        // district reads as separate gusts passing rather than one steady draught. Fog and
        // dust use the same thing far slower, which is how a bank of haze thickens and thins.
        const pulse = k.pulse ? 0.58 + 0.42 * (0.5 + 0.5 * Math.sin(t * k.pulse + i * 1.9)) : 1;
        sctx.globalAlpha = (k.a * lv * pulse) / (layers > 1 ? layers * 0.62 : 1);
        sctx.fillStyle = got.pattern;
        sctx.fillRect(0, 0, scratch.width, scratch.height);
      }
      if (k.flash) {
        // Thunderstorms: a short brightening every few seconds. One extra fillRect on
        // about one frame in twenty, and only while the flash is actually running.
        const ph = (t * 0.21 + g.level * 0.37) % 1;
        if (ph < 0.06) {
          sctx.globalAlpha = (1 - ph / 0.06) * 0.28 * lv;
          sctx.fillStyle = "#ffffff";
          sctx.fillRect(0, 0, scratch.width, scratch.height);
        }
      }
      sctx.globalAlpha = 1;
      sctx.globalCompositeOperation = "destination-in";
      sctx.drawImage(mask, 0, 0);
      sctx.globalCompositeOperation = "source-over";
      fctx.drawImage(scratch, 0, 0);
    }
    raf = requestAnimationFrame(frame);
  }

  function kick() { if (!raf && live()) { ensure(); raf = requestAnimationFrame(frame); } }

  const onMoveStart = () => { moving = true; if (fx) fx.style.opacity = "0"; };
  const onMoveEnd = () => { moving = false; fit(); maskKey = ""; kick(); };
  const onResize = () => { fit(); maskKey = ""; kick(); };
  const onVis = () => { if (document.hidden) { if (raf) cancelAnimationFrame(raf); raf = 0; } else kick(); };

  map.on("movestart", onMoveStart);
  map.on("moveend", onMoveEnd);
  map.on("rotatestart", onMoveStart);
  map.on("rotateend", onMoveEnd);
  map.on("pitchstart", onMoveStart);
  map.on("pitchend", onMoveEnd);
  map.on("resize", onResize);
  document.addEventListener("visibilitychange", onVis);
  window.addEventListener("scroll", onResize, { passive: true });

  const api = {
    // groups: [{ kind: "rain"|"snow", level: 1..5, names: ["Abbottabad", ...] }]
    update(next) {
      const raw = (next || []).filter((g) => g && KINDS[g.kind] && g.level >= 1 && g.names && g.names.length);
      const byId = new Map();
      for (const g of raw) {
        const k = gid(g);
        if (byId.has(k)) for (const n of g.names) byId.get(k).names.push(n);
        else byId.set(k, { kind: g.kind, level: g.level, names: g.names.slice() });
      }
      groups = [...byId.values()];
      if (!groups.length) { if (fx) fx.style.opacity = "0"; return; }
      ensure(); maskKey = ""; kick();
    },
    setEnabled(on) {
      enabled = !!on;
      if (!enabled) { if (raf) cancelAnimationFrame(raf); raf = 0; if (fx) fx.style.opacity = "0"; return; }
      ensure(); maskKey = ""; kick();
    },
    enabled() { return enabled; },
    // Paint the stencil solid magenta instead of weather. If districts light up, the
    // canvas, the stacking and the mask are all fine and only the pattern is at fault.
    // If nothing lights up, the problem is before the pattern.
    debug(on) { debugOn = !!on; maskKey = ""; kick(); return debugOn; },
    reason() {
      if (!enabled) return "";
      if (reducedMotion()) return "Animation is off because this computer asks for reduced motion.";
      if (!groups.length) return "No district on the map has a weather hazard flagged for this day.";
      if (map.getZoom() < MIN_ZOOM) return "Zoom in a little to see the weather inside the districts.";
      if (diag.error) return "The district boundaries could not be read: " + diag.error;
      if (!diag.features) return "The district boundary tiles have not loaded yet.";
      if (!diag.matched) return "Boundary tiles loaded, but no flagged district is in view.";
      return "";
    },
    diag() {
      return { on: enabled, moving, zoom: map.getZoom(), groups: groups.length,
        names: groups.reduce((n, g) => n + g.names.length, 0),
        features: diag.features, matched: diag.matched, error: diag.error,
        canvas: fx ? fx.width + "x" + fx.height : "none", scale };
    },
    destroy() {
      dead = true;
      if (raf) cancelAnimationFrame(raf); raf = 0;
      map.off("movestart", onMoveStart); map.off("moveend", onMoveEnd);
      map.off("rotatestart", onMoveStart); map.off("rotateend", onMoveEnd);
      map.off("pitchstart", onMoveStart); map.off("pitchend", onMoveEnd);
      map.off("resize", onResize);
      document.removeEventListener("visibilitychange", onVis);
      window.removeEventListener("scroll", onResize);
      fx?.remove(); fx = null; fctx = null; scratch = null; sctx = null;
      masks.clear(); tiles.clear();
    },
  };
  if (typeof window !== "undefined") window.__ncopWeatherFx = api;
  return api;
}
