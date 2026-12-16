"""Third tier for Pakistan's administrative boundary tiles: NCOP's own cache.

The browser normally fetches boundary tiles straight from one of NCOP's two GeoServers, and
`frontend/src/modules/boundary-tiles.js` elects between them on first failure. This module is the
tier below that: a route the browser can reach even when it cannot reach either GeoServer, because
it is the same origin that served the page, and because every tile it has ever served is still on
disk.

Why a cache is the right third tier, and a public open-data boundary is not
---------------------------------------------------------------------------
Administrative boundaries are static. NCOP already treats them that way - the district raster is
built once and never refetched - so a tile fetched today is still correct next year, and a disk
cache is both the cheapest and the most accurate fallback available.

The tempting alternative is a public boundary dataset (geoBoundaries, Natural Earth, OSM country
relations). It is not used, and the reason is specific rather than cautious. The fallback
GeoServer also carries a `world_boundaries` layer, and checking it showed what the problem is: it
holds 255 Natural Earth features, including **India and no Pakistan feature at all**, with the
Line of Control drawn as India's boundary. Every public global boundary set follows de facto lines
for the same reason. On a Pakistani national operations picture that is not a styling difference,
it is the wrong map. So only NCOP's own geometry is ever served here.

What is deliberately NOT done
-----------------------------
This is not a general GeoServer proxy. Only the four boundary layers are reachable through it, and
only tile coordinates that parse as integers inside the world's bounds. The upstream hosts are
internal addresses and must not become fetchable from anything a browser can name.
"""

from __future__ import annotations

import logging
import os
import re
import threading
import time

import requests
from django.conf import settings
from django.http import HttpResponse, HttpResponseNotFound, JsonResponse
from django.views import View

log = logging.getLogger(__name__)

# Tried in order. The first is the authoritative source; the second carries the same four layers
# with identical layer names, identical extents and identical feature properties.
UPSTREAMS = (
    ("http://172.18.7.35:8080/geoserver/gwc/service/tms/1.0.0", "gcop"),
    ("http://172.18.7.21:8080/geoserver/gwc/service/tms/1.0.0", "admin_boundaries_global"),
)

# The only layers this route will serve. `world_boundaries` is deliberately absent - see above.
LAYERS = ("national_boundary", "provincial_boundary", "district_boundary", "tehsil_boundary")

MAX_ZOOM = 22
FETCH_TIMEOUT = (3.05, 12)      # (connect, read); a dead host must not hold a request open
# A host that has just refused to connect is not asked again for a minute. Without this, every
# single tile pays the full connect timeout against the dead host before reaching the live one:
# seeding four layers to zoom 6 took 404 seconds while 172.18.7.35 was down, almost all of it
# spent waiting on a server already known to be gone.
DEAD_AFTER = 2                  # consecutive connection failures before a host is skipped
DEAD_FOR_S = 60                 # how long it is skipped, after which one request tries again
MISS_SUFFIX = ".404"            # a tile the upstream says does not exist, remembered as such
CONTENT_TYPE = "application/vnd.mapbox-vector-tile"
# Boundaries do not change, so the browser may keep a tile for a long time.
CACHE_CONTROL = "public, max-age=604800, immutable"

_lock = threading.Lock()
_stats = {"served": 0, "from_cache": 0, "fetched": 0, "misses": 0,
          "upstream_errors": 0, "last_upstream": None, "last_error": None, "skipped_dead": 0}
_dead = {}                      # workspace -> {"fails": n, "until": epoch}


def _root():
    folder = os.path.join(settings.MEDIA_ROOT, "boundary_tiles")
    os.makedirs(folder, exist_ok=True)
    return folder


def tile_path(layer, z, x, y, suffix=""):
    return os.path.join(_root(), layer, str(z), str(x), f"{y}.pbf{suffix}")


def _valid(layer, z, x, y):
    if layer not in LAYERS:
        return False
    if not (0 <= z <= MAX_ZOOM):
        return False
    n = 1 << z
    return 0 <= x < n and 0 <= y < n


def upstream_url(base, workspace, layer, z, x, y):
    return f"{base}/{workspace}:{layer}@EPSG:900913@pbf/{z}/{x}/{y}.pbf"


def _store(path, body):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "wb") as fh:
        fh.write(body)
    os.replace(tmp, path)


def _is_dead(workspace):
    d = _dead.get(workspace)
    return bool(d) and d["fails"] >= DEAD_AFTER and time.time() < d["until"]


def _mark(workspace, failed):
    with _lock:
        if not failed:
            _dead.pop(workspace, None)
            return
        d = _dead.setdefault(workspace, {"fails": 0, "until": 0.0})
        d["fails"] += 1
        d["until"] = time.time() + DEAD_FOR_S


def fetch(layer, z, x, y, session=None):
    """Fetch one tile from the first upstream that has it. Returns (body, workspace) or (None, None).

    Three answers mean "this tile holds no boundary", and all three are normal rather than wrong:
    a 404 (the tile is outside the layer's own gridset coverage), a 204, and - the one that is
    easy to get wrong - **HTTP 200 with a zero-byte body**, which is what GeoWebCache returns for
    a tile inside the coverage that simply contains no features. Treating that empty 200 as an
    error made half the tiles along Pakistan's edges look like failures on the first seeding run.
    An empty answer is recorded, so the same nothing is not fetched twice.
    """
    get = (session or requests).get
    missing = False
    for base, workspace in UPSTREAMS:
        if _is_dead(workspace):
            with _lock:
                _stats["skipped_dead"] += 1
            continue
        url = upstream_url(base, workspace, layer, z, x, y)
        try:
            r = get(url, timeout=FETCH_TIMEOUT)
        except requests.RequestException as e:          # the usual case when a host is down
            _mark(workspace, True)
            with _lock:
                _stats["upstream_errors"] += 1
                _stats["last_error"] = f"{workspace}: {type(e).__name__}"
            continue
        _mark(workspace, False)
        if r.status_code == 200 and r.content:
            with _lock:
                _stats["fetched"] += 1
                _stats["last_upstream"] = workspace
            return r.content, workspace
        if r.status_code in (200, 204, 404):
            missing = True
            continue
        with _lock:
            _stats["upstream_errors"] += 1
            _stats["last_error"] = f"{workspace}: HTTP {r.status_code}"
    return (b"" if missing else None), None


def get_tile(layer, z, x, y, session=None):
    """(body, source) for one tile. `body` is b"" for a tile that genuinely holds nothing.

    `source` is "cache", the upstream workspace, or None when nothing could be reached.
    """
    if not _valid(layer, z, x, y):
        return None, None
    path = tile_path(layer, z, x, y)
    if os.path.exists(path):
        with _lock:
            _stats["from_cache"] += 1
        with open(path, "rb") as fh:
            return fh.read(), "cache"
    if os.path.exists(path + MISS_SUFFIX):
        with _lock:
            _stats["from_cache"] += 1
        return b"", "cache"

    body, workspace = fetch(layer, z, x, y, session=session)
    if body is None:
        return None, None
    if body:
        _store(path, body)
    else:
        with _lock:
            _stats["misses"] += 1
        _store(path + MISS_SUFFIX, b"")
    return body, workspace


def status():
    """What the method catalogue and a status row need to know about this cache."""
    root = _root()
    tiles = bytes_on_disk = 0
    for layer in LAYERS:
        folder = os.path.join(root, layer)
        for dirpath, _dirs, files in os.walk(folder):
            for f in files:
                if f.endswith(".pbf"):
                    tiles += 1
                    try:
                        bytes_on_disk += os.path.getsize(os.path.join(dirpath, f))
                    except OSError:
                        pass
    with _lock:
        counts = dict(_stats)
    with _lock:
        dead = [w for w in _dead if _is_dead(w)]
    return {"tiles_cached": tiles, "megabytes": round(bytes_on_disk / 1e6, 1),
            "layers": list(LAYERS), "empty_tiles_known": _miss_count(root),
            # How far the cache can draw on its own. Past this, a client on the cached tier
            # sees nothing, so the frontend says so rather than letting the map look empty.
            "max_cached_zoom": seeded_depth(),
            "deepest_tile_zoom": _deepest(root),
            "upstreams": [w for _b, w in UPSTREAMS], "skipping": dead, **counts}


SEED_MARKER = "seeded.json"


def seeded_depth():
    """The deepest zoom `warm_boundary_tiles` has actually filled in, or -1 if it never ran.

    Deliberately not the deepest directory on disk. Lazy caching creates a directory the first
    time anybody looks at a single deep tile, so a scan would have reported "zoom 0-12 cached"
    on the strength of one tile - and the frontend repeats that number to the user when it falls
    back to this cache. A claim about coverage has to come from whatever actually filled it.
    """
    import json
    try:
        with open(os.path.join(_root(), SEED_MARKER), encoding="utf-8") as fh:
            return int(json.load(fh).get("max_zoom", -1))
    except (OSError, ValueError, TypeError):
        return -1


def record_seeded(max_zoom, layers):
    import json
    from datetime import datetime, timezone
    path = os.path.join(_root(), SEED_MARKER)
    prev = seeded_depth()
    doc = {"max_zoom": max(prev, int(max_zoom)), "layers": sorted(layers),
           "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(doc, fh)
    return doc


def _deepest(root):
    best = -1
    for layer in LAYERS:
        folder = os.path.join(root, layer)
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            if name.isdigit() and os.path.isdir(os.path.join(folder, name)):
                best = max(best, int(name))
    return best


def _miss_count(root):
    n = 0
    for layer in LAYERS:
        for _dirpath, _dirs, files in os.walk(os.path.join(root, layer)):
            n += sum(1 for f in files if f.endswith(MISS_SUFFIX))
    return n


def reachable_upstreams(session=None):
    """Which upstreams answer for a known-good tile. One request each; for the status row."""
    get = (session or requests).get
    out = []
    for base, workspace in UPSTREAMS:
        # Deliberately ignores the circuit breaker: this is the question "is it back yet?".
        url = upstream_url(base, workspace, "national_boundary", 4, 11, 9)
        t0 = time.time()
        try:
            r = get(url, timeout=FETCH_TIMEOUT)
            ok = r.status_code == 200 and bool(r.content)
            out.append({"workspace": workspace, "ok": ok, "status": r.status_code,
                        "ms": int(1000 * (time.time() - t0))})
        except requests.RequestException as e:
            out.append({"workspace": workspace, "ok": False,
                        "error": f"{type(e).__name__}", "ms": int(1000 * (time.time() - t0))})
    return out


_SAFE_LAYER = re.compile(r"^[a-z_]{1,40}$")


class BoundaryTileView(View):
    """GET /api/boundaries/tms/<layer>/<z>/<x>/<y>.pbf"""

    def get(self, request, layer, z, x, y):
        if not _SAFE_LAYER.match(layer or ""):
            return HttpResponseNotFound("unknown boundary layer")
        try:
            z, x, y = int(z), int(x), int(y)
        except (TypeError, ValueError):
            return HttpResponseNotFound("bad tile coordinate")
        if not _valid(layer, z, x, y):
            return HttpResponseNotFound("unknown boundary layer or tile out of range")

        body, source = get_tile(layer, z, x, y)
        if body is None:
            # Nothing cached and no upstream reachable. 204, not 503, and the reason is the
            # client rather than the server: Mapbox does not retry a 5xx, and the dashboard's
            # error handler already treats 204 as "no tile here, draw nothing", so a 503 would
            # only fill the console with one error per tile while changing nothing on screen.
            # The header says which it was, for anyone reading the network tab, and the cache
            # depth is reported by /api/boundaries/status/.
            r = HttpResponse(status=204)
            r["X-NCOP-Boundary-Source"] = "unavailable"
            r["Retry-After"] = "60"
            return r
        with _lock:
            _stats["served"] += 1
        # An empty body is a real answer: this tile holds no boundary. 204 keeps Mapbox quiet.
        if not body:
            r = HttpResponse(status=204)
            r["Cache-Control"] = CACHE_CONTROL
            return r
        r = HttpResponse(body, content_type=CONTENT_TYPE)
        r["Cache-Control"] = CACHE_CONTROL
        r["X-NCOP-Boundary-Source"] = source or "unknown"
        return r


class BoundaryStatusView(View):
    """GET /api/boundaries/status/ - which servers answer, and how much is cached."""

    def get(self, request):
        doc = status()
        if request.GET.get("probe") == "1":
            doc["probe"] = reachable_upstreams()
        return JsonResponse(doc)
