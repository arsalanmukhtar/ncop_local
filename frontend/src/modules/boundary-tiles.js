/**
 * Where Pakistan's administrative boundaries come from, and what to do when that server is down.
 *
 * NCOP's boundaries live on one GeoServer (172.18.7.35, workspace `gcop`). When that host stops
 * answering, every boundary layer on the map goes blank at once — national, provincial, district
 * and tehsil — and so does the Decision Board's own district source, which is the layer the board
 * paints its levels onto. The console fills with:
 *
 *   [NCOP] 'decision-board-districts' tile error Failed to fetch
 *   http://172.18.7.35:8080/geoserver/gwc/service/tms/1.0.0/gcop:district_boundary@...
 *
 * A second GeoServer (172.18.7.21, workspace `admin_boundaries_global`) carries the same four
 * boundary layers. It is a genuine drop-in, and that was checked rather than assumed:
 *
 *   - the layer names inside the vector tiles are identical, so every `source-layer` still matches
 *   - the published extents are identical to the decimal place, so `bounds` needs no change
 *   - the feature properties are the same (`name`, `province`, `division`, `country`), so the
 *     Decision Board's `promoteId: { district_boundary: "name" }` keeps working
 *   - `admin_boundaries_global:national_boundary` holds the same two features as the primary:
 *     "Pakistan" and "Indian Illegally Occupied Jammu & Kashmir"
 *
 * That last point matters more than it looks. The fallback is NOT taken from that server's
 * `world_boundaries` layer, even though it sounds like the obvious source for a national outline.
 * `world_boundaries` is a 255-feature Natural Earth world layer which contains **India and no
 * Pakistan feature at all**, and Natural Earth draws the Line of Control as India's boundary. On a
 * Pakistani national operations picture that is not a cosmetic difference, it is the wrong
 * boundary. For the same reason no public open-data boundary (geoBoundaries, Natural Earth, OSM
 * country relations) is used as a fallback here: they follow de facto lines and would quietly
 * redraw Kashmir. Only NCOP's own two servers are trusted for this, and the third tier below is a
 * cache of their own geometry rather than anybody else's.
 *
 * Cost of the switch, kept deliberately small:
 *   - the probe runs once per page, at startup, and costs one 13 kB tile from GeoWebCache
 *   - the answer is remembered in sessionStorage, so a reload during an outage goes straight to
 *     the working host and the user never sees the failed requests again
 *   - switching re-points the sources already on the map with `setTiles`, so nothing is removed,
 *     re-added, or re-styled, and layer order and paint properties survive
 *
 * The election is deliberately run at startup rather than on the first tile error, and that is
 * the whole difference between a fallback that works and one that merely exists. The failure
 * seen in practice was not a server refusing connections, it was a server silently dropping
 * them: nothing comes back at all, so the browser waits out its TCP connect timeout - tens of
 * seconds - before Mapbox can report a single tile error. Everything downstream of that error
 * was correct and still useless, because the map had already been blank for half a minute with
 * two healthy backup servers sitting idle. Startup election settles it in under two seconds.
 */

const PRIMARY = {
  key: "gcop",
  base: "http://172.18.7.35:8080/geoserver/gwc/service/tms/1.0.0",
  workspace: "gcop",
  label: "GeoServer 172.18.7.35 (gcop)",
};

const FALLBACK = {
  key: "admin_boundaries_global",
  base: "http://172.18.7.21:8080/geoserver/gwc/service/tms/1.0.0",
  workspace: "admin_boundaries_global",
  label: "GeoServer 172.18.7.21 (admin_boundaries_global)",
};

/**
 * Third tier: NCOP's own Django server, which keeps a disk cache of boundary tiles and will try
 * both GeoServers itself. Reached only when the browser cannot get to either host directly — a
 * different network path, so it genuinely helps, and it serves NCOP's own geometry.
 */
const LOCAL = {
  key: "local",
  base: `${window.location.origin}/api/boundaries/tms`,
  workspace: null,
  label: "NCOP cached boundaries",
};

const HOSTS = [PRIMARY, FALLBACK, LOCAL];

/** The four boundary layers, and the map source each one feeds. */
export const BOUNDARY_SOURCES = {
  "national_boundary-source": "national_boundary",
  "provincial_boundary-source": "provincial_boundary",
  "district_boundary-source": "district_boundary",
  "tehsil_boundary-source": "tehsil_boundary",
  // The Decision Board paints its levels onto its own copy of the district layer.
  "decision-board-districts": "district_boundary",
};

const PROBE_TILE = "4/11/9"; // one small tile every boundary layer holds data for
// Short on purpose. This is not "how long might the server take to answer" - a working
// GeoServer answers this tile in about 20 ms. It is "how long do we wait before deciding a
// host is gone", and every millisecond of it is time the map spends blank.
const PROBE_TIMEOUT_MS = 1800;
// A failed election must not be retried on every one of the dozens of tile errors an outage
// produces; without this the map would re-probe a dead host several times a second.
const ELECTION_COOLDOWN_MS = 30000;
// How often to ask whether the primary is back, while running on a fallback. Five minutes is a
// compromise: short enough that an operator is not left on a degraded tier for long after the
// server returns, long enough that a day-long outage costs a few hundred abandoned probes
// rather than tens of thousands.
const PRIMARY_RECHECK_MS = 300000;
const STORAGE_KEY = "ncop.boundaryHost";

let active = PRIMARY;
let probing = null;
let probed = false;
let lastElection = 0;
let recovery = null;
const listeners = new Set();

/**
 * The layer definitions in map-layers.js, so an election can rewrite them too.
 *
 * Sources are added lazily, when the sidebar toggle for a layer is first switched on, and they
 * are built from a module-level object whose tile URL was baked in at import time. Re-pointing
 * only the sources already on the map therefore fixes the map as it stands and still sends the
 * next layer somebody switches on straight back to the dead server. These definitions are
 * rewritten alongside the live sources.
 */
const sourceDefs = [];

/** Called by map-layers.js so an election can correct a layer that is not on the map yet. */
export function registerBoundarySourceDef(layer, def) {
  if (def && typeof def === "object") sourceDefs.push([layer, def]);
}

// A host elected earlier in this browser session is used straight away, so the map draws at once
// instead of waiting on a server that was dead a minute ago. It is a starting point, not a
// verdict: `probed` is deliberately left false, so the startup election still checks the primary
// and comes back to it the moment it is answering again.
try {
  const saved = window.sessionStorage?.getItem(STORAGE_KEY);
  const hit = saved && HOSTS.find((h) => h.key === saved);
  if (hit) {
    active = hit;
  }
} catch {
  /* sessionStorage can be unavailable; the primary is then simply used */
}

/** Tile URL template for a boundary layer, from whichever host is currently believed to work. */
export function boundaryTileUrl(layer, host = active) {
  if (!host.workspace) return `${host.base}/${layer}/{z}/{x}/{y}.pbf`;
  return `${host.base}/${host.workspace}:${layer}@EPSG:900913@pbf/{z}/{x}/{y}.pbf`;
}

/** Which host the boundaries are currently coming from, for a status row or the console. */
export function boundaryHost() {
  return { key: active.key, label: active.label, isPrimary: active === PRIMARY };
}

/** Called when the host changes, so a status panel can say so. */
export function onBoundaryHostChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

function probeTileUrl(host) {
  return boundaryTileUrl("national_boundary", host).replace("{z}/{x}/{y}", PROBE_TILE);
}

async function reachable(host) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), PROBE_TIMEOUT_MS);
  try {
    // A real tile, not a HEAD: GeoWebCache answers HEAD inconsistently, and a tile that returns
    // 200 with an empty body is not a working boundary source.
    const r = await fetch(probeTileUrl(host), { signal: ctrl.signal, cache: "no-store" });
    if (!r.ok) return false;
    const buf = await r.arrayBuffer();
    return buf.byteLength > 0;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/**
 * Re-point every boundary source already on the map at the elected host.
 *
 * `setTiles` is used rather than removing and re-adding the source, because the layers drawn from
 * it carry the Decision Board's paint expressions and feature state, and re-adding would drop both.
 */
function repoint(map) {
  // Correct the templates first: this must happen whether or not a map was handed in, or a
  // layer switched on later would be added pointing at the host we just rejected.
  for (const [layer, def] of sourceDefs) {
    try {
      def.tiles = [boundaryTileUrl(layer)];
    } catch {
      /* a frozen definition is not worth failing the election over */
    }
  }
  if (!map || typeof map.getSource !== "function") return 0;
  let moved = 0;
  for (const [sourceId, layer] of Object.entries(BOUNDARY_SOURCES)) {
    const src = map.getSource(sourceId);
    if (!src || typeof src.setTiles !== "function") continue;
    try {
      src.setTiles([boundaryTileUrl(layer)]);
      moved += 1;
    } catch (err) {
      console.warn(`[NCOP] could not re-point '${sourceId}' at ${active.label}`, err);
    }
  }
  return moved;
}

/**
 * Elect a working boundary host. Runs at most once per page; safe to call from every tile error.
 *
 * The primary is probed first even though a tile just failed, because one failed tile is not an
 * outage — GeoWebCache refuses individual tiles for its own reasons, and switching the whole map
 * off the authoritative server on that evidence would be worse than the problem.
 */
export function electBoundaryHost(map) {
  if (probing) return probing;
  if (probed && active !== PRIMARY) return Promise.resolve(boundaryHost());
  // An election that found nothing is worth repeating - a server may come back - but not once
  // per failed tile.
  if (probed && Date.now() - lastElection < ELECTION_COOLDOWN_MS) {
    return Promise.resolve(boundaryHost());
  }
  lastElection = Date.now();

  probing = (async () => {
    if (await reachable(PRIMARY)) {
      probed = true;
      if (active !== PRIMARY) {
        const was = active.label;
        active = PRIMARY;
        persist();
        const moved = repoint(map);
        console.info(
          `[NCOP] ${PRIMARY.label} is answering; moved ${moved} boundary source(s) back to it ` +
            `from ${was}. The fallback is only ever used while the primary is down.`
        );
        announce();
      }
      return boundaryHost();
    }

    for (const host of HOSTS.slice(1)) {
      if (!(await reachable(host))) continue;
      active = host;
      probed = true;
      persist();
      const moved = repoint(map);
      let limit = "";
      if (host === LOCAL) {
        // The cached tier is only as deep as it has been seeded, and a map that silently stops
        // drawing districts past a zoom level is worse than one that says why.
        const depth = await cachedDepth();
        limit =
          depth === null
            ? " Boundaries now come from NCOP's own cache; how deep it goes is unknown."
            : ` Boundaries now come from NCOP's own cache, which holds zoom 0-${depth}: ` +
              `they will thin out past zoom ${depth}. Run ` +
              "`manage.py warm_boundary_tiles --max-zoom <n>` to deepen it.";
      }
      console.warn(
        `[NCOP] ${PRIMARY.label} is not answering for boundary tiles. ` +
          `Switched ${moved} boundary source(s) to ${host.label}. ` +
          "The geometry, layer names and feature properties are the same; " +
          "no boundary has been redrawn." +
          limit
      );
      announce();
      return boundaryHost();
    }

    // Nothing answered. Settle on NCOP's own cache rather than staying on a server known to be
    // dead: it is same-origin, so its failures come back in milliseconds instead of hanging for
    // the browser's full connect timeout, and it is the tier most likely to start working
    // without a reload - it only needs one of the GeoServers to return, which it checks itself.
    active = LOCAL;
    probed = true;
    repoint(map);
    persist();
    console.error(
      "[NCOP] no boundary tile server answered: tried " +
        HOSTS.map((h) => h.label).join(", ") +
        ". Falling back to NCOP's cached boundaries; they will stay blank if the cache has " +
        "not been seeded (manage.py warm_boundary_tiles)."
    );
    announce();
    return boundaryHost();
  })().finally(() => {
    probing = null;
  });

  return probing;
}

/**
 * Elect a host at startup, instead of waiting for the map to notice.
 *
 * This is the difference between a fallback that works and one that only exists. The reactive
 * path below cannot fire until Mapbox reports a tile error, and Mapbox cannot report one until
 * the browser gives up on the connection - which, for a host that is not refusing connections
 * but silently dropping them (the actual failure mode here: the server answers nothing at all,
 * not even a reset), is the operating system's TCP connect timeout, tens of seconds. For that
 * whole time the map is blank, the console fills with pending tile requests, and the two
 * healthy backup servers are never asked for anything.
 *
 * Probing once at startup settles it in under two seconds. The cost on a normal day is a single
 * extra 13 kB tile request to the primary, served from GeoWebCache in about 20 ms, and nothing
 * else changes.
 */
export function startBoundaryElection(map) {
  // A remembered fallback is a head start, never a reason to skip checking whether the
  // authoritative server has come back - so the election below always runs. The re-point here
  // only aligns anything already built while a fallback was remembered; on a normal load the
  // host has not changed and calling setTiles would reload every boundary tile for nothing.
  if (active !== PRIMARY) repoint(map);
  const done = electBoundaryHost(map);
  done.then(() => watchForPrimary(map));
  return done;
}

/**
 * While the map is on a fallback, keep asking whether the primary is back.
 *
 * The primary is the authoritative source and the fallback exists only for the minutes or hours
 * it is unavailable, so the map must return to it on its own. A page reload would also do it,
 * but NCOP dashboards are left open for hours at a time, so waiting for one is not good enough.
 *
 * The check is one small tile. While the primary is still down the probe is abandoned after
 * 1.8 s and costs nothing; the moment it answers, the election switches everything back and the
 * timer stops. A hidden tab is skipped entirely rather than polling in the background.
 */
function watchForPrimary(map) {
  if (recovery || active === PRIMARY) return;
  recovery = setInterval(() => {
    if (active === PRIMARY) {
      clearInterval(recovery);
      recovery = null;
      return;
    }
    if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
    forceElection(map).then(() => {
      if (active === PRIMARY && recovery) {
        clearInterval(recovery);
        recovery = null;
        console.info(
          `[NCOP] ${PRIMARY.label} is answering again; boundaries are back on the ` +
            "authoritative server."
        );
      }
    });
  }, PRIMARY_RECHECK_MS);
}

/** An election that ignores the cooldown and the "already on a fallback" guard. */
function forceElection(map) {
  if (probing) return probing;
  probed = false;
  lastElection = 0;
  return electBoundaryHost(map);
}

async function cachedDepth() {
  try {
    const r = await fetch(`${window.location.origin}/api/boundaries/status/`, {
      cache: "no-store",
    });
    if (!r.ok) return null;
    const doc = await r.json();
    const z = doc?.max_cached_zoom;
    return Number.isInteger(z) && z >= 0 ? z : null;
  } catch {
    return null;
  }
}

function persist() {
  try {
    window.sessionStorage?.setItem(STORAGE_KEY, active.key);
  } catch {
    /* nothing to do: the election simply will not survive a reload */
  }
}

function announce() {
  const detail = boundaryHost();
  for (const fn of listeners) {
    try {
      fn(detail);
    } catch (err) {
      console.warn("[NCOP] boundary host listener failed", err);
    }
  }
  window.dispatchEvent(new CustomEvent("ncop:boundary-host", { detail }));
}

/**
 * Hook for the map's error handler: a boundary source failed to fetch a tile.
 * Returns true if this source is one of ours, so the caller can keep its logging quiet.
 */
export function handleBoundaryTileError(map, sourceId) {
  if (!Object.prototype.hasOwnProperty.call(BOUNDARY_SOURCES, sourceId)) return false;
  electBoundaryHost(map);
  return true;
}

export const BOUNDARY_HOSTS = HOSTS;
