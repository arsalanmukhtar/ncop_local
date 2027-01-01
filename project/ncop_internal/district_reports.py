# project/ncop_internal/district_reports.py
# ---------------------------------------------------------------------------
# District reports for the Weather Report panel, beyond NOAA GEFS:
#   - ECMWF IFS forecast layers (heat index, 850 hPa temperature, daily rain,
#     snowfall, storm gusts, precipitation type, cloud layers)
#   - Hawanama PM2.5 (daily estimate, gridded forecast, station nowcast)
# each with "what is exposed" for every frame: people and NCOP's own
# infrastructure layers (highways, motorways, schools, health facilities,
# settlements, airports, railway stations, seaports).
#
# Built for low cost:
#   - One district raster (0.025°, from gcop:district_boundary, the layer the
#     map draws) is kept on disk; every grid is sampled through it with numpy,
#     so a district value is an area-weighted mean over the real polygon.
#   - Exposure is computed ONCE (population from WorldPop R2025A 2025, scaled to the 2023 census, via Earth Engine;
#     infrastructure from NCOP's GeoServer WFS) and stored per fine pixel as
#     sparse arrays (~2-3 MB in memory). A frame's exposure is then a few
#     bincounts, no geometry work at request time.
#   - ECMWF values: one Earth Engine computePixels call per layer and run
#     (all frames as bands, native 0.25° over Pakistan).
#   - Hawanama: the raw 0.1° grids, reduced to district numbers and cached
#     per date / lead; raw grids are never kept.
#   - Responses are small JSON (163 districts x frames, sparse exposure) and
#     cached in memory + on disk until the source run changes.
# ---------------------------------------------------------------------------

import csv
import io
import json
import logging
import math
import os
import re
import threading
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import numpy as np
import requests
from django.conf import settings
from django.http import JsonResponse
from django.views import View

from . import gefs_client as gc
from . import gefs_districts as gd

log = logging.getLogger(__name__)

VERSION = 1
_FINE = gd._FINE
_WIN = gd._WIN
# How old an exposure file may be before the board tries to build a new one. It is NOT a
# use-by date: past it the existing file is still served (see exposure()), because the
# classes in it - schools, health facilities, bridges, roads, built-up land - do not change
# in a month, and a board with no exposure cannot answer the only question an operator
# actually asks, which is who and what is inside the hazard area.
EXPOSURE_MAX_AGE_S = 30 * 86400
CACHE_S = 1800
FAIL_S = 300
# How long to wait before trying the rebuild again when it fails. Two speeds, because the
# two situations are not equally urgent: with NO exposure at all the board is degraded and
# should keep trying; with a stale file in hand nothing is broken, so retry hourly instead
# of spawning a thread every five minutes to sit on a timeout against a host that is down.
STALE_RETRY_S = 3600

GEOSERVER_GCOP = "http://172.18.7.35:8080/geoserver/wfs"
GEOSERVER_INFRA = "http://172.18.7.21:8080/geoserver/wfs"
WFS_TIMEOUT = (5, 300)        # (connect, read) for every GeoServer WFS CSV stream below
# key -> (wfs base, typeName, unit, label)
ASSETS = {
    "highways_km": (GEOSERVER_INFRA, "infrastructure_global:highways", "km", "National highways"),
    "motorways_km": (GEOSERVER_INFRA, "infrastructure_global:motorways", "km", "Motorways"),
    "schools": (GEOSERVER_GCOP, "gcop:schools", "", "Schools"),
    "health": (GEOSERVER_INFRA, "infrastructure_global:health_facilities", "", "Health facilities"),
    "settlements": (GEOSERVER_GCOP, "gcop:settlements", "", "Settlements"),
    "airports": (GEOSERVER_GCOP, "gcop:airports", "", "Airports"),
    "rail_stations": (GEOSERVER_INFRA, "infrastructure_global:railway_stations", "", "Railway stations"),
    "seaports": (GEOSERVER_INFRA, "infrastructure_global:seaports", "", "Seaports"),
}
# Classes built from open rasters / OpenStreetMap instead of GeoServer. key -> (unit, label, source)
GHSL_BUILT = "JRC/GHSL/P2023A/GHS_BUILT_S/2020"
EXTRA = {
    "built_up_km2": ("km2", "Built-up land", f"JRC GHSL built-up surface 2020 (100 m) via Google Earth Engine ({GHSL_BUILT})"),
    "roads_km": ("km", "All roads (OpenStreetMap)", "OpenStreetMap roads for Pakistan (Geofabrik extract), refreshed by manage.py build_osm_roads"),
    "roads_unpaved_km": ("km", "Roads known to be unpaved",
                         "OpenStreetMap roads tagged with an unpaved surface, plus tracks with no surface tag. "
                         "A floor, not a share: only about 10% of Pakistan's OSM roads carry a surface tag"),
    "bridges": ("", "Road bridges", "OpenStreetMap road bridges (bridge tag) for Pakistan"),
}
EXPOSURE_KEYS = ["population", *ASSETS, *EXTRA]
EXPOSURE_VERSION = 2                 # bumped whenever an exposure class is added
POP_COLLECTION = "WorldPop/GP/100m/R2025A/v1/pop"
POP_YEAR = 2025
POP_SOURCE = ("WorldPop R2025A population, 2025 (100 m), scaled to the 2023 census provincial "
              "totals, via Google Earth Engine")

# PBS 7th Population and Housing Census 2023, final results approved by the Council
# of Common Interests. These five sum to 241,499,431.
#
# Azad Kashmir and Gilgit-Baltistan are deliberately ABSENT: their census results
# had not been approved by the CCI, so there is no official total to scale to and
# inventing one would be worse than not having it. Those two get the national
# factor from the five below, and that is recorded in _POP_SCALE. Indian Illegally
# Occupied Jammu and Kashmir is never scaled - NCOP excludes it from its ranking.
CENSUS_2023 = {
    "Punjab": 127_688_922,
    "Sindh": 55_696_147,
    "Khyber Pakhtunkhwa": 40_856_097,
    "Balochistan": 14_894_402,
    "Federal Capital": 2_363_863,
}
CENSUS_PENDING = ("Azad Kashmir", "Gilgit Baltistan")
CENSUS_NEVER = ("Indian_Illegally_Occupied_Jammu_Kashmir",)

# Filled in when the population layer is built, so the scaling is inspectable
# rather than invisible: {province: factor applied}.
_POP_SCALE = {}


def _root():
    path = os.path.join(gc._root(), "district_reports")
    os.makedirs(path, exist_ok=True)
    return path


def _atomic_json(path, obj):
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


# ============================================================ district raster
_R = {"data": None}
_r_lock = threading.Lock()


def _build_raster(path, meta_path):
    tmp_zip = os.path.join(_root(), f".districts-{uuid.uuid4().hex[:6]}.zip")
    try:
        # Tries NCOP's second GeoServer if the first is down. The fallback is a verified
        # drop-in: the raster it produces is identical pixel for pixel, which matters because
        # every hazard below is reported by a district's position in this index.
        source = gd.fetch_shapezip(tmp_zip, timeout=180)
        with zipfile.ZipFile(tmp_zip) as z:
            shp = next(n for n in z.namelist() if n.lower().endswith(".shp"))
        raster, meta = gd._rasterize(f"/vsizip/{tmp_zip.replace(os.sep, '/')}/{shp}")
        if not meta:
            raise RuntimeError("no district features")
        tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
        np.savez_compressed(tmp, raster=raster)
        os.replace(tmp, path)
        _atomic_json(meta_path,
                     {"version": VERSION, "districts": meta, "source": source})
    finally:
        try:
            os.remove(tmp_zip)
        except OSError:
            pass


def raster():
    """District raster as pixel lists sorted by district:
    {meta, d (district per pixel), lon, lat, starts, counts, pos (fine flat -> pixel or -1), shape}."""
    if _R["data"] is not None:
        return _R["data"]
    with _r_lock:
        if _R["data"] is not None:
            return _R["data"]
        path = os.path.join(_root(), f"_district_raster_v{VERSION}.npz")
        meta_path = os.path.join(_root(), f"_district_raster_meta_v{VERSION}.json")
        if not (os.path.exists(path) and os.path.exists(meta_path)):
            _build_raster(path, meta_path)
        with np.load(path) as z:
            ras = z["raster"]
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)["districts"]
        h, w = ras.shape
        flat = np.flatnonzero(ras.ravel() > 0)
        d = ras.ravel()[flat].astype(np.int32) - 1
        order = np.argsort(d, kind="stable")
        flat, d = flat[order].astype(np.int32), d[order]
        rows, cols = np.divmod(flat, w)
        n = len(meta)
        counts = np.bincount(d, minlength=n)
        starts = np.concatenate([[0], np.cumsum(counts)[:-1]]).astype(np.int64)
        pos = np.full(h * w, -1, np.int32)
        pos[flat] = np.arange(len(flat), dtype=np.int32)
        _R["data"] = {
            "meta": meta, "d": d, "n": n, "counts": counts, "starts": starts, "pos": pos, "shape": (h, w),
            "lon": (_WIN["west"] + (cols + 0.5) * _FINE).astype(np.float32),
            "lat": (_WIN["north"] - (rows + 0.5) * _FINE).astype(np.float32),
        }
        return _R["data"]


def pixel_of(lon, lat):
    """Pixel index (into the sorted pixel list) for coordinate arrays; -1 outside every district."""
    R = raster()
    h, w = R["shape"]
    lon, lat = np.asarray(lon, np.float64), np.asarray(lat, np.float64)
    c = np.floor((lon - _WIN["west"]) / _FINE).astype(np.int64)
    r = np.floor((_WIN["north"] - lat) / _FINE).astype(np.int64)
    ok = (c >= 0) & (c < w) & (r >= 0) & (r < h)
    out = np.full(lon.shape, -1, np.int32)
    out[ok] = R["pos"][r[ok] * w + c[ok]]
    return out


_cell_cache = {}


def cell_index(lon0, lat0, dlon, dlat, ncols, nrows):
    """For every district pixel, the flat index of the nearest cell of a regular grid
    whose first column/row centres are lon0/lat0 (dlat negative for north-to-south rows); -1 outside."""
    key = (round(lon0, 5), round(lat0, 5), round(dlon, 6), round(dlat, 6), ncols, nrows)
    hit = _cell_cache.get(key)
    if hit is not None:
        return hit
    R = raster()
    c = np.rint((R["lon"] - lon0) / dlon).astype(np.int64)
    r = np.rint((R["lat"] - lat0) / dlat).astype(np.int64)
    ok = (c >= 0) & (c < ncols) & (r >= 0) & (r < nrows)
    idx = np.where(ok, r * ncols + c, -1).astype(np.int64)
    if len(_cell_cache) > 8:
        _cell_cache.clear()
    _cell_cache[key] = idx
    return idx


def pixel_values(grid2d, idx):
    flat = np.asarray(grid2d, np.float32).ravel()
    return np.where(idx >= 0, flat[np.maximum(idx, 0)], np.nan).astype(np.float32)


def district_mean_max(v):
    """Area-weighted mean and maximum per district of per-pixel values (NaN ignored)."""
    R = raster()
    ok = np.isfinite(v)
    s = np.add.reduceat(np.where(ok, v, 0.0), R["starts"])
    c = np.add.reduceat(ok.astype(np.int32), R["starts"])
    mx = np.fmax.reduceat(np.where(ok, v, np.nan), R["starts"])
    empty = (R["counts"] == 0) | (c == 0)
    mean = np.where(empty, np.nan, s / np.maximum(c, 1))
    mx = np.where(empty, np.nan, mx)
    return mean, mx, c / np.maximum(R["counts"], 1)


def district_level_share(level, L):
    """(n, L) share of each district's area at each level (level per pixel, int, -1 = no data)."""
    R = raster()
    ok = level >= 0
    cnt = np.bincount(R["d"][ok] * L + level[ok], minlength=R["n"] * L).reshape(R["n"], L)
    return cnt / np.maximum(R["counts"][:, None], 1)


# ============================================================ exposure store
_E = {"data": None, "building": False, "failed_at": 0.0, "error": None,
      "stale": False, "mtime": None}
_e_lock = threading.Lock()


def _wfs_csv(base, type_name):
    params = {"service": "WFS", "version": "1.0.0", "request": "GetFeature", "typeName": type_name,
              "outputFormat": "csv", "srsName": "EPSG:4326", "propertyName": "geom"}
    # (connect, read): a dead GeoServer must fail in seconds, not hold a build open for
    # five minutes. Measured 14 Dec 2026 - gcop:settlements on a down host stalled a
    # road-network build for the full 300 s before it raised.
    r = requests.get(base, params=params, timeout=WFS_TIMEOUT, stream=True)
    r.raise_for_status()
    r.raw.decode_content = True           # GeoServer gzips the CSV
    reader = csv.reader(io.TextIOWrapper(r.raw, encoding="utf-8", newline=""))
    next(reader, None)
    for row in reader:
        if len(row) >= 2:
            yield row[1]


_NUM = re.compile(r"-?\d+(?:\.\d+)?(?:[eE]-?\d+)?")


def _points(base, type_name):
    lons, lats = [], []
    for wkt in _wfs_csv(base, type_name):
        nums = _NUM.findall(wkt)
        for i in range(0, len(nums) - 1, 2):            # POINT or MULTIPOINT
            lons.append(float(nums[i]))
            lats.append(float(nums[i + 1]))
    pix = pixel_of(lons, lats)
    pix = pix[pix >= 0]
    u, n = np.unique(pix, return_counts=True)
    return u.astype(np.int32), n.astype(np.float32)


def _lines_km(base, type_name, step_km=0.25):
    pix_all, km_all = [], []
    for wkt in _wfs_csv(base, type_name):
        for part in re.findall(r"\(([^()]+)\)", wkt):    # each linestring
            xy = np.array(_NUM.findall(part), np.float64)
            if xy.size < 4:
                continue
            xy = xy[: xy.size // 2 * 2].reshape(-1, 2)
            a, b = xy[:-1], xy[1:]
            midlat = np.radians((a[:, 1] + b[:, 1]) / 2)
            seg_km = np.hypot((b[:, 0] - a[:, 0]) * 111.32 * np.cos(midlat), (b[:, 1] - a[:, 1]) * 110.57)
            n = np.maximum(1, np.ceil(seg_km / step_km)).astype(np.int64)
            seg = np.repeat(np.arange(len(seg_km)), n)
            frac = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n) + 0.5) / np.repeat(n, n)
            lon = a[seg, 0] + (b[seg, 0] - a[seg, 0]) * frac
            lat = a[seg, 1] + (b[seg, 1] - a[seg, 1]) * frac
            pix_all.append(pixel_of(lon, lat))
            km_all.append(np.repeat(seg_km / n, n))
    if not pix_all:
        return np.zeros(0, np.int32), np.zeros(0, np.float32)
    pix, km = np.concatenate(pix_all), np.concatenate(km_all)
    ok = pix >= 0
    u, inv = np.unique(pix[ok], return_inverse=True)
    return u.astype(np.int32), np.bincount(inv, weights=km[ok]).astype(np.float32)


# ------------------------------------------------------- Earth Engine pixel reads
# Every grid the board reads comes back through ee.data.computePixels, and Earth Engine
# answers a BURST of those calls with 429. The board asks for eleven at once: report()
# starts one thread per ECMWF key and each builds its own stack. Measured 1 January 2027
# on this project - one key alone built in 21 s with no 429, while the eleven together had
# nine refused, so every ECMWF row on the board read "Unavailable: HTTPError: 429 Too Many
# Requests" at the same moment. Neither the daily quota nor the credential was exhausted;
# the calls were merely concurrent.
#
# Two narrow guards, and no change to what any caller computes:
#   * a semaphore caps how many reads are in flight, so the board queues its own requests
#     instead of having Earth Engine refuse them. A key waiting its turn reports 202
#     "being prepared", which the board and the frontend already handle - and report()
#     goes on serving the previous run's numbers meanwhile, so no row goes blank.
#   * a short retry, because a 429 caused by concurrency clears in seconds. Whether a
#     failure is worth waiting out is _is_throttle() (defined further down, beside the
#     road-terrain sampler that already uses it), so a bad geometry, a missing asset or
#     an expired credential still fails at once instead of after four rounds of waiting.
EE_PIXEL_WORKERS = 3          # concurrent computePixels calls, process-wide
EE_PIXEL_TRIES = 4
EE_PIXEL_WAIT_S = 2.0         # doubles each time: 2 / 4 / 8 s, so at most 14 s of waiting
_EE_PIXEL_GATE = threading.Semaphore(EE_PIXEL_WORKERS)


def _compute_pixels(ee, request, what="a grid"):
    """ee.data.computePixels, rate-limited and retried on a throttle. Returns the raw array."""
    wait = EE_PIXEL_WAIT_S
    for attempt in range(1, EE_PIXEL_TRIES + 1):
        with _EE_PIXEL_GATE:
            try:
                return ee.data.computePixels(request)
            except Exception as e:                                   # noqa: BLE001
                if not _is_throttle(e) or attempt == EE_PIXEL_TRIES:
                    raise
                log.warning("earth engine throttled reading %s (attempt %d/%d), waiting %.0f s",
                            what, attempt, EE_PIXEL_TRIES, wait)
        # Wait OUTSIDE the gate: a call that is backing off must not hold a slot another
        # key could be using.
        time.sleep(wait)
        wait *= 2


def _fine_grid(build, max_pixels=256, strips=1):
    """`build(ee)` -> one image, read onto the 0.025° district grid as an area-weighted mean
    of the source cells.

    `max_pixels` must cover how many source cells fall in one 0.025° cell (~2.8 km): 8 for GPW's
    1 km, ~784 for GHSL's 100 m. `strips` splits the read into that many horizontal bands, one
    request each: Earth Engine refuses to reproject a fine image over the whole country at once
    ("Reprojection output too large"), and a band keeps that extent inside its limit."""
    from . import ews_layers
    ee = ews_layers._ee()
    R = raster()
    h, w = R["shape"]
    tr = [_FINE, 0, _WIN["west"], 0, -_FINE, _WIN["north"]]
    mean = build(ee).unmask(0).reduceResolution(ee.Reducer.mean(), maxPixels=max_pixels).reproject(crs="EPSG:4326", crsTransform=tr)
    out = np.empty((h, w), np.float64)
    edges = np.linspace(0, h, max(1, strips) + 1).round().astype(int)
    for top, bottom in zip(edges[:-1], edges[1:]):
        if bottom <= top:
            continue
        arr = _compute_pixels(ee, {
            "expression": mean, "fileFormat": "NUMPY_NDARRAY",
            "grid": {"dimensions": {"width": w, "height": int(bottom - top)},
                     "affineTransform": {"scaleX": _FINE, "shearX": 0, "translateX": _WIN["west"],
                                         "shearY": 0, "scaleY": -_FINE, "translateY": _WIN["north"] - top * _FINE},
                     "crsCode": "EPSG:4326"}}, "a fine-grid strip")
        band = np.asarray(arr[arr.dtype.names[0]] if arr.dtype.names else arr, np.float64)
        out[top:bottom] = band.reshape(int(bottom - top), w)
    return out


def _per_km2_to_totals(arr):
    """A per-km² grid -> sparse (district pixels, total in that pixel). Multiplying by each
    pixel's true area at its latitude keeps the national total exact without a summing resampler."""
    R = raster()
    pix_flat = np.flatnonzero(R["pos"] >= 0)
    p = R["pos"][pix_flat]
    lat = R["lat"][p].astype(np.float64)
    # Area of a 0.025° x 0.025° cell on the WGS84 ellipsoid (km²), ~6.7 km² at 30°N.
    area = (np.radians(_FINE) * 6378.137) ** 2 * np.cos(np.radians(lat)) * (1 - 0.00669438) / (1 - 0.00669438 * np.sin(np.radians(lat)) ** 2) ** 2
    v = np.nan_to_num(arr.ravel()[pix_flat]) * area
    keep = v > 0
    return p[keep].astype(np.int32), v[keep].astype(np.float32)


def _scale_to_census(pix, wts):
    """Scale each province's people to its 2023 census total.

    WorldPop gives the SHAPE of the distribution; the census gives the TOTALS.
    Summed inside each province, WorldPop 2023 came to 0.82-0.96 of the census
    count and 0.85 nationally - measured, by province, before this was written -
    so the raw counts would understate every exposure figure by about a sixth.
    """
    R = raster()
    d = R["d"][pix]
    prov = [m["province"] for m in R["meta"]]
    per_district = np.bincount(d, weights=wts, minlength=R["n"])
    raw = {}
    for i, name in enumerate(prov):
        raw[name] = raw.get(name, 0.0) + float(per_district[i])

    known = {name: CENSUS_2023[name] / raw[name]
             for name in CENSUS_2023 if raw.get(name, 0.0) > 0}
    if not known:
        log.warning("population: no province matched the census table; left unscaled")
        return pix, wts
    national = (sum(CENSUS_2023[name] for name in known)
                / sum(raw[name] for name in known))

    factor = np.ones(R["n"], np.float64)
    applied = {}
    for i, name in enumerate(prov):
        if name in known:
            factor[i] = known[name]
        elif name in CENSUS_PENDING:
            factor[i] = national            # no CCI-approved total; see CENSUS_2023
        elif name in CENSUS_NEVER:
            continue                        # left at 1.0 on purpose
        applied[name] = round(float(factor[i]), 4)
    _POP_SCALE.clear()
    _POP_SCALE.update(applied)
    _POP_SCALE["_national_factor_for_pending"] = round(float(national), 4)
    log.info("population scaled to the 2023 census: %s", applied)
    return pix, (wts * factor[d]).astype(np.float32)


def _population():
    """People per district pixel, from WorldPop R2025A, scaled to the 2023 census.

    Replaces GPW v4.11 2020 (~1 km). Two reasons, both measured: WorldPop is ten
    times finer, which matters on a 0.025° grid where a flood corridor is often
    narrower than one cell, and it is the latest release rather than a 2020 one.
    The census anchoring is what keeps the national and provincial totals right -
    see _scale_to_census.
    """
    def build(ee):
        im = ee.Image(ee.ImageCollection(POP_COLLECTION).filter(
            ee.Filter.And(ee.Filter.eq("year", POP_YEAR),
                          ee.Filter.eq("country", "PAK"))).first())
        # People per 100 m pixel -> people per km², so _fine_grid's area-weighted
        # mean and _per_km2_to_totals' true-area multiply both stay exact.
        return im.select("population").divide(ee.Image.pixelArea().divide(1e6))

    pix, wts = _per_km2_to_totals(_fine_grid(build, max_pixels=1024, strips=12))
    return _scale_to_census(pix, wts)


def _built_up_km2():
    """Built-up land (km²) per district pixel. GHSL gives built-up m² inside each 100 m cell, so the
    area-weighted mean share of a district pixel times the pixel's own area is its built-up area."""
    return _per_km2_to_totals(_fine_grid(lambda ee: ee.Image(GHSL_BUILT).select("built_surface").divide(1e4),
                                        max_pixels=1024, strips=12))


def _build_exposure(path):
    t0 = time.time()
    parts = {"population": _population(), "built_up_km2": _built_up_km2()}
    for key, (base, name, unit, _) in ASSETS.items():
        parts[key] = _lines_km(base, name) if unit == "km" else _points(base, name)
    from . import osm_roads
    parts.update(osm_roads.exposure())              # whatever manage.py build_osm_roads last wrote
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
    np.savez_compressed(tmp, **{f"{k}_pix": v[0] for k, v in parts.items()}, **{f"{k}_w": v[1] for k, v in parts.items()},
                        built_at=np.array([time.time()]))
    os.replace(tmp, path)
    log.info("district exposure built in %.1fs", time.time() - t0)


def _exposure_path():
    return os.path.join(_root(), f"_district_exposure_v{EXPOSURE_VERSION}.npz")


# ----------------------------------------------------------------- population
# Population is versioned SEPARATELY from the rest of the exposure, and this is
# deliberate. The other classes - schools, health facilities, bridges, roads -
# come from the GeoServer at 172.18.7.35, so bumping EXPOSURE_VERSION makes the
# whole file unbuildable whenever that host is down, as it was through December
# 2026. Population comes from Earth Engine alone, so as its own small overlay it
# can be improved at any time, needs nothing from .35, and leaves the previous
# exposure file valid underneath as a fallback.
POP_VERSION = 1


def _population_path():
    return os.path.join(_root(), f"_district_population_v{POP_VERSION}.npz")


def build_population(path=None):
    """Build the population overlay from Earth Engine. Needs no GeoServer."""
    path = path or _population_path()
    pix, wts = _population()
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
    np.savez_compressed(tmp, population_pix=pix, population_w=wts,
                        scale=np.array(json.dumps(_POP_SCALE)),
                        source=np.array(POP_SOURCE), built_at=np.array([time.time()]))
    os.replace(tmp, path)
    log.info("district population overlay built: %s", path)
    return pix, wts


def _read_population():
    """The population overlay, or None when it has never been built."""
    path = _population_path()
    if not os.path.exists(path):
        return None
    try:
        with np.load(path, allow_pickle=True) as z:
            return z["population_pix"], z["population_w"]
    except Exception:                                            # noqa: BLE001
        log.warning("population overlay unreadable: %s", path, exc_info=True)
        return None


def _read_exposure(path):
    """The exposure file, with the population overlay substituted in when present."""
    with np.load(path) as z:
        out = {k: (z[f"{k}_pix"], z[f"{k}_w"]) for k in EXPOSURE_KEYS if f"{k}_pix" in z}
    pop = _read_population()
    if pop is not None:
        out["population"] = pop
    return out


def exposure(block=False):
    """{key: (pixels, weights)}, or None only when there is no file to read at all.

    AN EXPOSURE FILE THAT EXISTS IS ALWAYS SERVED, however old it is. Past
    EXPOSURE_MAX_AGE_S the board asks for a new one in the background and goes on
    answering from the one it has until that arrives.

    This is the same rule the board already applies to every other source: stale data
    exists and is used, marked rather than withheld, which is why "stale" is not one of
    decision_board.NOT_READY_STATES. Exposure was the exception, and the exception was a
    silent outage waiting to happen. Most of the classes in this file - schools, health
    facilities, bridges, roads, built-up land - come from the GeoServer at 172.18.7.35,
    which was unreachable through December 2026. On the thirty-first day after the file
    was written, the old code read nothing, started a rebuild that could not finish, and
    returned None; exposed() then returned {} and exposure_totals() None, so every
    "people affected", every school and every kilometre of road fell off the board and
    out of every report - while a perfectly usable file sat on disk. A month-old count of
    schools is not perfect. No count at all is worse, and it is worse silently.

    What is NOT changed: when the file is built, when a rebuild is triggered, what the
    build does, or the thirty-day clock. Only what is served while a rebuild is owed.

    exposure_info() publishes `stale` and `age_days` so the staleness is stated rather
    than hidden.
    """
    if _E["data"] is not None and not _E["stale"]:
        return _E["data"]                       # fresh and already in memory: nothing to do
    path = _exposure_path()
    if _E["data"] is None and os.path.exists(path):
        try:
            _E["mtime"] = os.path.getmtime(path)
            _E["data"] = _read_exposure(path)
            _E["stale"] = time.time() - _E["mtime"] >= EXPOSURE_MAX_AGE_S
        except Exception:
            # Unreadable or half-written. Fall through to a rebuild rather than raising
            # into a board build, which is what the caller is in the middle of.
            _E["data"], _E["mtime"], _E["stale"] = None, None, False
            log.warning("district exposure file could not be read; rebuilding", exc_info=True)
        if _E["data"] is not None and not _E["stale"]:
            return _E["data"]
    # A rebuild is owed. Keep serving whatever we have while it is attempted.
    wait = STALE_RETRY_S if _E["data"] is not None else FAIL_S
    if _E["building"] or time.time() - _E["failed_at"] < wait:
        return _E["data"]

    def run():
        try:
            _build_exposure(path)
            _E["mtime"] = os.path.getmtime(path)
            _E["data"] = _read_exposure(path)
            _E["stale"], _E["error"] = False, None
        except Exception as e:
            _E["failed_at"], _E["error"] = time.time(), f"{type(e).__name__}: {str(e)[:160]}"
            log.warning("district exposure build failed", exc_info=True)
        finally:
            _E["building"] = False

    with _e_lock:
        if _E["building"]:
            return _E["data"]
        _E["building"] = True
    if block:
        run()
    else:
        threading.Thread(target=run, name="district-exposure", daemon=True).start()
    return _E["data"]


def exposed(level, from_level):
    """Per district, totals of every exposure class in pixels at level >= from_level.
    Returns {key: ndarray(n)} or {} when exposure is not ready."""
    E = exposure()
    if not E or from_level is None:
        return {}
    R = raster()
    out = {}
    hit = level >= from_level
    for k, (pix, w) in E.items():
        sel = hit[pix]
        out[k] = np.bincount(R["d"][pix[sel]], weights=w[sel], minlength=R["n"])
    return out


def exposure_totals():
    """Per-district totals of every class (what each district has), for the report's district detail."""
    E = exposure()
    if not E:
        return None
    R = raster()
    return {k: np.bincount(R["d"][pix], weights=w, minlength=R["n"]) for k, (pix, w) in E.items()}


# ============================================================ report builder
def _r1(a):
    return [None if not np.isfinite(x) else round(float(x), 1) for x in a]


def _level_of(v, bounds):
    """Level per pixel: 0 below bounds[0], i+1 from bounds[i]; -1 for no data."""
    lev = np.searchsorted(np.asarray(bounds, np.float32), np.nan_to_num(v, nan=-1e9), side="right").astype(np.int16)
    return np.where(np.isfinite(v), lev, -1).astype(np.int16)


def frame_record(v, spec):
    """District numbers for one frame of per-pixel values v."""
    mean, mx, cover = district_mean_max(v)
    rec = {"mean": _r1(mean), "max": _r1(mx)}
    if spec.get("bounds"):
        # "cold": the ladder runs downwards (colder is worse), so levels are read off the negated
        # field against negated bounds. The reported values stay the real temperatures.
        level = _level_of(-v if spec.get("cold") else v, spec["bounds"])
        L = len(spec["bounds"]) + 1
        share = district_level_share(level, L)
        # District level: the highest level covering at least AREA_SHARE of the district.
        cum = np.cumsum(share[:, ::-1], axis=1)[:, ::-1]           # share at >= each level
        lvl = np.zeros(share.shape[0], np.int16)
        for k in range(1, L):
            lvl = np.where(cum[:, k] >= spec.get("area_share", 0.1), k, lvl)
        rec["level"] = [int(x) for x in lvl]
        frm = spec.get("exposure_from")
        if frm is not None:
            rec["area_pct"] = [int(round(100 * x)) for x in (cum[:, frm] if frm < L else np.zeros(share.shape[0]))]
            ex = exposed(level, frm)
            rec["exposed"] = {k: {str(i): (int(round(x)) if k != "highways_km" and k != "motorways_km" else round(float(x), 1))
                                  for i, x in enumerate(arr) if x >= 0.5} for k, arr in ex.items()}
            # National totals by level (people + assets), for the summary cards.
            rec["national"] = {}
            E = exposure()
            if E:
                for k, (pix, w) in E.items():
                    lv = level[pix]
                    ok = lv >= 0
                    rec["national"][k] = [round(float(x), 1) for x in np.bincount(lv[ok], weights=w[ok], minlength=L)]
    return rec


def districts_meta():
    R = raster()
    tot = exposure_totals()
    out = []
    for i, m in enumerate(R["meta"]):
        row = {k: m[k] for k in ("name", "province", "division", "bbox", "centroid")}
        if tot:
            row["assets"] = {k: (round(float(tot[k][i]), 1) if k.endswith("_km") else int(round(tot[k][i]))) for k in tot}
        out.append(row)
    return out


def exposure_info():
    """What the exposure store holds, including how old it is.

    `age_days` and `stale` are published so a reader is never shown a month-old count of
    schools without being told that is what it is."""
    E = exposure()
    age = None if not _E["mtime"] else round((time.time() - _E["mtime"]) / 86400, 1)
    return {"ready": bool(E), "building": _E["building"], "error": _E["error"],
            "stale": bool(_E["stale"]), "age_days": age,
            "max_age_days": round(EXPOSURE_MAX_AGE_S / 86400),
            "classes": {"population": {"label": "People", "unit": "", "source": POP_SOURCE},
                        **{k: {"label": v[3], "unit": v[2], "source": f"NCOP GeoServer {v[1]}"} for k, v in ASSETS.items()},
                        **{k: {"label": v[1], "unit": v[0], "source": v[2]} for k, v in EXTRA.items()}}}


# ============================================================ ECMWF IFS layers
HEAT = {"unit": "°C", "bounds": [27, 32, 41, 54], "labels": ["No heat stress", "Caution", "Extreme caution", "Danger", "Extreme danger"],
        "colors": ["#cfe8b0", "#ffe873", "#ffb000", "#f2541b", "#a50026"], "exposure_from": 2, "value": "max",
        "what": "Afternoon peak heat index (feels-like temperature)"}
RAIN = {"unit": "mm", "bounds": [10, 25, 50, 100], "labels": ["Light or none", "Moderate", "Heavy", "Very heavy", "Extremely heavy"],
        "colors": ["#e0f3db", "#7bccc4", "#2b8cbe", "#084081", "#4d004b"], "exposure_from": 2, "value": "mean",
        "what": "Rain and snow (as water) in the day"}
SNOW = {"unit": "mm w.e.", "bounds": [2, 5, 10, 20], "labels": ["Little or none", "Light", "Moderate", "Heavy", "Very heavy"],
        "colors": ["#f7fbff", "#9ecae1", "#4292c6", "#08519c", "#3f007d"], "exposure_from": 2, "value": "mean",
        "what": "Snowfall as melted water (1 mm ≈ 1 cm of fresh snow)"}
STORM = {"unit": "km/h", "bounds": [62, 89, 118, 150], "labels": ["Below gale", "Gale", "Storm", "Cyclone force", "Severe / extreme"],
         "colors": ["#f3f4f6", "#fdd49e", "#fc8d59", "#d7301f", "#990000"], "exposure_from": 2, "value": "max",
         "what": "Strongest 10 m wind gust of the day"}
T850 = {"unit": "°C", "bounds": None, "value": "mean", "what": "Air temperature at 850 hPa (about 1.5 km up)"}
# Daily MEAN 2 m temperature. One report, two jobs, and both need the mean rather than a peak:
#   cold      - levels count downwards (the "cold" flag below), so a colder day is a higher level
#   snowmelt  - the degree-day method, which is what glaciology uses to turn temperature into melt,
#               takes the daily MEAN temperature (Braithwaite 1995, J. Glaciol. 41, 153; Hock 2003,
#               J. Hydrol. 282, 104). It is also the field the 850 hPa layer could never give over
#               the mountains, where 850 hPa sits below the ground (see situation.py).
# Bounds are on the NEGATED field (see the "cold" flag in frame_record), so they read as:
# level 1 at a daily mean of 5 degC or below, 2 at 0 or below, 3 at -5 or below, 4 at -10 or below.
# A daily MEAN of 5 degC is already a cold day for Pakistan - Lahore's December mean is about 12 -
# while 0 and below means standing water freezes all day. The 10% area rule still applies, so a
# plains district is not flagged for a few cold pixels on its northern hills.
# Lowest 2 m temperature of the day. This is the field a frost decision needs: the day's
# AVERAGE runs a median 5.3 deg C warmer than its minimum over Pakistan's districts (measured
# 9 Dec 2026 on one IFS run, 163 districts), so an average of +4 deg C can hide a -4 deg C dawn.
# On that run the minimum put 33 districts below freezing on day 2 where the average saw 20.
#
# The bands are held negated, like TEMP2M, because colder is worse (see frame_record). They read:
#   <= +4 deg C  Cold night    IMD's absolute cold-wave threshold for plain stations, the
#                              convention PMD shares; also the point frost becomes possible
#                              overnight at shelter height.
#   <=  0 deg C  Frost         Water freezes. The US NWS / WRCC "light freeze" class (29-32 F):
#                              tender plants killed, little harm to the rest.
#   <= -2 deg C  Hard frost    WRCC "moderate freeze" (25-28 F): widely destructive to most
#                              vegetation, heavy damage to fruit blossom and semi-hardy plants.
#   <= -4 deg C  Severe frost  WRCC "severe freeze" (<= 24 F): heavy damage to most plants.
#                              IMD's severe cold wave for the plains sits at <= 2 deg C, which is
#                              a human-impact threshold rather than a crop one; the colder band is
#                              kept because the board already reports people separately.
# Shelter-height air temperature is what both schemes are defined on, which is what the IFS
# 2 m field is. Frost damage also depends on how long the cold lasts, on whether the crop has
# hardened and on local terrain - none of which a daily minimum carries. That is in "limits".
MINTEMP = {"unit": "°C", "bounds": [-4, 0, 2, 4], "cold": True, "value": "mean",
           "labels": ["Mild", "Cold night", "Frost", "Hard frost", "Severe frost"],
           "colors": ["#f3f4f6", "#c6dbef", "#6baed6", "#3182bd", "#08519c"], "exposure_from": 2,
           "what": "Lowest air temperature 2 m above the ground, over the day"}
TEMP2M = {"unit": "°C", "bounds": [-5, 0, 5, 10], "cold": True, "value": "mean",
          "labels": ["Mild", "Cold", "Very cold", "Severe cold", "Extreme cold"],
          "colors": ["#f3f4f6", "#c6dbef", "#6baed6", "#3182bd", "#08519c"], "exposure_from": 2,
          "what": "Average air temperature 2 m above the ground, over the day"}
# Most-unstable CAPE, J/kg: the fuel a thunderstorm could draw on. Bands from the severe-storm
# sounding literature (Rasmussen & Blanchard 1998; Craven & Brooks 2004; Riemann-Campe 2009).
# On its own it forecasts NOTHING - the Decision Board only raises a storm where CAPE AND rain
# appear together, and never above Warning, because NCOP does not carry the wind shear that
# separates an ordinary thunderstorm from an organised, damaging one.
CAPE = {"unit": "J/kg", "bounds": [300, 1000, 2500, 4000], "value": "max", "exposure_from": None,
        "labels": ["Stable", "Marginal", "Moderate", "Strong", "Extreme"],
        "colors": ["#f3f4f6", "#ffeda0", "#feb24c", "#f03b20", "#7a0177"],
        "what": "Energy available to a thunderstorm (most-unstable CAPE)"}
# Surface runoff, mm/day: rain and melt the ground cannot take in, which is what reaches streams
# and low-lying ground. From the IFS land-surface scheme (H-TESSEL, Balsamo et al. 2009). It is
# water ARRIVING, not routed river flow - GloFAS and FFD answer that, and NCOP already carries both.
RUNOFF = {"unit": "mm", "bounds": [5, 10, 25, 50], "value": "mean", "exposure_from": 2,
          "labels": ["Little or none", "Some", "Moderate", "High", "Very high"],
          "colors": ["#f7fcf0", "#bae4bc", "#7bccc4", "#0868ac", "#084081"],
          "what": "Rain and melt running off the surface in the day"}
# Volumetric soil moisture, top 7 cm, m3/m3. Not a hazard on its own: it is the state the ground
# is in when the next rain lands, which decides how much runs off and whether a slope is primed
# to fail (Brocca et al. 2010; Bogaard & Greco 2016; Ponziani et al. 2012). No bounds, so no level.
SOIL = {"unit": "m³/m³", "bounds": None, "value": "mean",
        "what": "How wet the top 7 cm of soil is (0 dry, about 0.5 saturated)"}
# ECMWF precipitation-type codes -> category 1..7 (ews_layers.PTYPE order) and severity level.
PTYPE_CODES = [1, 3, 5, 6, 7, 8, 12]
PTYPE_NAMES = ["Rain", "Freezing rain", "Snow", "Wet snow", "Rain and snow", "Ice pellets", "Freezing drizzle"]
PTYPE_SEVERITY = [0, 1, 4, 3, 2, 2, 3, 4]                      # by category (0 = none)
PTYPE = {"unit": "", "bounds": [1, 2, 3, 4], "labels": ["None", "Rain", "Mixed / wet snow", "Snow / ice pellets", "Freezing rain or drizzle"],
         "colors": ["#f3f4f6", "#1a9850", "#fdae61", "#4575b4", "#d73027"], "exposure_from": 3, "value": "share",
         "categories": PTYPE_NAMES, "what": "Kind of precipitation falling"}
CLOUD_NAMES = ["Low only", "Middle only", "Low + middle", "High only", "Low + high", "Middle + high", "Deep (all three)"]
CLOUD = {"unit": "", "bounds": [1, 7], "labels": ["Clear", "Cloudy", "Deep rain cloud"], "colors": ["#f3f4f6", "#9ca3af", "#2c3e50"],
         "exposure_from": None, "value": "share", "categories": CLOUD_NAMES, "what": "Cloud layers by height"}

ECMWF = {"heat_index_fc": HEAT, "ecmwf_temperature_850hPa": T850, "ecmwf_total_precip": RAIN, "ecmwf_snowfall": SNOW,
         "ecmwf_cyclone": STORM, "ecmwf_precip_type": PTYPE, "ecmwf_cloud_cover": CLOUD,
         "ecmwf_temp_2m": TEMP2M, "ecmwf_min_temp": MINTEMP, "ecmwf_cape": CAPE, "ecmwf_runoff": RUNOFF,
         "ecmwf_soil_moisture": SOIL}
# 0.25° cells centred on multiples of 0.25 over the district window (ECMWF's own grid points).
_EC = {"west": 60.25, "north": 37.75, "res": 0.25, "cols": 73, "rows": 59}

# ---------------------------------------------------------------------------
# How far ahead a district report may read, and why it is NOT the map slider's horizon
# ---------------------------------------------------------------------------
# MEASURED 14 Dec 2026, against the live collection rather than the documentation: the
# 00Z run of ECMWF/NRT_FORECAST/IFS/OPER in Earth Engine carries 85 steps reaching
# forecast_hours 360 - fifteen days, not the ten this file used to cap itself at with
# min(240, ...). Every band the reports need is published at all 85 steps, and past 144 h
# the 3-hourly window fields are replaced by their 6-hourly equivalents
# (min_2m_temperature_last_3h -> _last_6h, max_10m_wind_gust_last_3h ->
# _since_last_post_processing), which the patterns below already match and which tile a
# whole day with no gap.
#
# THE HORIZON IS DELIBERATELY DECOUPLED FROM THE MAP LAYER. A report asks Earth Engine for
# one computePixels over a 73 x 59 grid with one band per day, so five more days cost
# almost nothing: measured 14 Dec 2026, going from 10 to 15 days took rain from 1.0 s to
# 1.0 s, lowest temperature 1.1 -> 1.2 s, gusts 1.6 -> 1.2 s and snow 1.3 -> 2.0 s. The map
# SLIDER is a different matter - every frame there is a rendered, stored tile pyramid, so
# five more days would be 50% more tiles for days whose band does not survive a change of
# run (see decision_board.HAZARD_HORIZON). The slider therefore keeps its ten days and the
# report appends the rest itself, for the whole-day aggregates where a date is all that is
# needed to build the image.
HORIZON_DAYS = 15
# Keys whose frames are WHOLE UTC DAYS, so an extra frame needs nothing but its date. The
# sub-daily keys (precipitation type, cloud cover, CAPE, 850 hPa temperature) are left out:
# their frames carry a specific instant and are the slider's own business.
DAILY_KEYS = ("ecmwf_total_precip", "ecmwf_snowfall", "ecmwf_cyclone", "ecmwf_min_temp",
              "ecmwf_temp_2m", "ecmwf_runoff", "ecmwf_soil_moisture", "heat_index_fc")


def _extended_frames(key, frames, run_dt):
    """The layer's frames, followed by whole-day frames out to HORIZON_DAYS.

    Appends only - the slider's frames keep their index and their url, so anything that
    lines a report up against the layer by position still lines up.
    """
    if key not in DAILY_KEYS or not frames:
        return list(frames)
    out = list(frames)
    have = {f["date"] for f in out}
    first = (run_dt if run_dt.hour == 0 else run_dt + timedelta(hours=12)).date()
    if key == "heat_index_fc":
        # The heat index is read off the 06-12 UTC window, which for a 00Z run is the same
        # day and for a 12Z run is the next one. build_heat picks its first day the same way.
        first = (run_dt + timedelta(hours=6)).date() if run_dt.hour == 0 else (run_dt + timedelta(days=1)).date()
    reach = 360 if run_dt.hour == 0 else 348
    for d in range(HORIZON_DAYS):
        day = first + timedelta(days=d)
        end_h = int(((datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
                      + timedelta(days=1)) - run_dt).total_seconds() // 3600)
        if end_h > reach or day.isoformat() in have:
            continue
        out.append({"date": day.isoformat(), "time": None, "url": None})
        have.add(day.isoformat())
    return out


def _first_day(run_dt):
    """The first whole forecast day of a run. A 12Z run's first full day is the NEXT one."""
    return run_dt if run_dt.hour == 0 else run_dt + timedelta(hours=12)


def frame_lead(day, run_dt):
    """1-based lead day of a frame within its run - 1 is the run's first whole forecast day.

    One definition, used both to pick a frame's forecast window in _ecmwf_images and to pick the
    matching calibration grid in build_ecmwf. Two copies of this would be two things to keep in
    step, and board_archive already learned what happens when a measurement and the board disagree
    about which hours a day is made of.
    """
    return (day - _first_day(run_dt).date()).days + 1


def _ecmwf_images(ee, key, frames, run_dt, heat_fn=None):
    """The per-frame images for one report key.

    heat_fn exists so the wet-bulb temperature can ride the SAME afternoon-peak rule as the
    heat index rather than copying it. The 144 h rule below was measured and is easy to get
    wrong; a second transcription of it would be a second thing to keep in step, so wet bulb
    passes ews._wet_bulb_image here and gets the identical window, the identical 3-hourly peak
    and the identical 6 h true-maximum fallback.
    """
    from . import ews_layers as ews
    heat_fn = heat_fn or ews._heat_index_image
    col = ee.ImageCollection("ECMWF/NRT_FORECAST/IFS/OPER").filter(
        ee.Filter.eq("creation_time", int(run_dt.timestamp() * 1000)))

    def step(h):
        return ee.Image(col.filter(ee.Filter.eq("forecast_hours", int(h))).first())

    def acc(h):
        return ee.Image(0) if h == 0 else step(h).select("total_precipitation_sfc")

    first = _first_day(run_dt)
    s0 = int((first - run_dt).total_seconds() // 3600)
    out = []
    for f in frames:
        if f.get("time"):
            h = int(round((datetime.fromisoformat(f["time"]) - run_dt).total_seconds() / 3600))
        day = datetime.fromisoformat(f["date"]).date()
        a = s0 + 24 * (frame_lead(day, run_dt) - 1)
        b = a + 24
        if key == "heat_index_fc":
            lo = datetime(day.year, day.month, day.day, 6, tzinfo=timezone.utc)
            sel = col.filter(ee.Filter.rangeContains("forecast_time", int(lo.timestamp() * 1000),
                                                     int((lo + timedelta(hours=6)).timestamp() * 1000)))
            if a + 9 <= 144:
                # 3-hourly: the afternoon peak is simply the hottest of 06, 09 and 12 UTC.
                img = sel.select(["temperature_2m_sfc", "dewpoint_temperature_2m_sfc"]).map(lambda i: heat_fn(ee, i)).max()
            else:
                # Past 144 h the run is 6-hourly, so 09 UTC - 14:00 PKT, which is when the heat
                # index actually peaks - is not published. Taking the hottest of the 06 and 12 UTC
                # SNAPSHOTS misses it: measured 14 Dec 2026 over all 4,307 ECMWF cells on days 1-5
                # of the live run, where both samplings exist, that under-read the day's peak by
                # 1.39 to 1.66 degC on average, by up to 7.76 degC, on 81-85% of cells. A whole
                # heat band is 5-9 degC wide, so it would have silently talked the board out of
                # heat warnings at long lead - the same failure the GDFS minimum temperature was
                # rejected for (see MINTEMP).
                #
                # The run publishes a TRUE maximum over each 6 h window instead. Paired with the
                # window's moistest dewpoint it reproduces the 3-hourly peak to a mean of +0.17 to
                # +0.33 degC and a MAE of 0.27-0.36 degC, and it errs WARM, which is the safe
                # direction for a heat warning. The band is matched by pattern for the same reason
                # the minimum temperature is: it is named per step length.
                #
                # This also corrects an error that was already there. The last day of the old
                # seven-day heat layer sits at 150-156 h for a 00Z run, so it was ALREADY being
                # read from the two snapshots, about 1.6 degC too cool, before any of this.
                tmax = step(a + 12).select("max_2m_temperature.*").rename("temperature_2m_sfc")
                tdew = sel.select("dewpoint_temperature_2m_sfc").max().rename("dewpoint_temperature_2m_sfc")
                img = heat_fn(ee, ee.Image.cat([tmax, tdew]))
        elif key == "ecmwf_temperature_850hPa":
            img = step(h).select("temperature_pl850")
        elif key == "ecmwf_total_precip":
            img = acc(b).subtract(acc(a)).multiply(1000).max(0)
        elif key == "ecmwf_cape":
            # Peak instability of the day: averaging would erase it, since CAPE builds through the
            # afternoon and collapses overnight.
            img = col.filter(ee.Filter.And(ee.Filter.gt("forecast_hours", a), ee.Filter.lte("forecast_hours", b))).select(
                "most_unstable_convective_available_potential_energy_sfc").max()
        elif key == "ecmwf_runoff":
            ro = lambda h: ee.Image(0) if h == 0 else step(h).select("runoff_sfc")
            img = ro(b).subtract(ro(a)).multiply(1000).max(0)     # accumulated field, metres -> mm
        elif key == "ecmwf_soil_moisture":
            img = step(a + 12).select("volumetric_soil_moisture_sol1")   # midday, not a daily mean
        elif key == "ecmwf_temp_2m":
            # Mean of the day's instantaneous 2 m temperatures (3-hourly to 144 h, then 6-hourly),
            # which is the degree-day method's input. Already deg C in this collection.
            img = col.filter(ee.Filter.And(ee.Filter.gt("forecast_hours", a),
                                           ee.Filter.lte("forecast_hours", b))).select("temperature_2m_sfc").mean()
        elif key == "ecmwf_min_temp":
            # The IFS publishes a minimum over each step window, so the day's minimum is the
            # smallest of them. The band is named per step - "last_3h" out to 144 h, then
            # "last_6h" - so it is matched by pattern, exactly as ews_layers.build_cold does it;
            # naming the 3 h one outright fails at step 150 h. Already deg C in this collection,
            # and the same run and window as ecmwf_temp_2m, so the two are like for like.
            img = col.filter(ee.Filter.And(ee.Filter.gt("forecast_hours", a),
                                           ee.Filter.lte("forecast_hours", b))).map(
                lambda im: im.select("min_2m_temperature.*").rename("t")).min()
        elif key == "ecmwf_snowfall":
            total = ee.Image(0)
            for k in range(4):
                lo_h, hi_h = a + 6 * k, a + 6 * k + 6
                frac = step(hi_h).select("precipitation_type_sfc").remap([5, 6, 7], [1, 1, 0.5], 0)
                total = total.add(acc(hi_h).subtract(acc(lo_h)).max(0).multiply(frac))
            img = total.multiply(1000)
        elif key == "ecmwf_cyclone":
            gust = col.filter(ee.Filter.And(ee.Filter.gt("forecast_hours", a), ee.Filter.lte("forecast_hours", b))).map(
                lambda im: im.select("max_10m_wind_gust.*").rename("g").multiply(3.6))
            img = gust.max()
        elif key == "ecmwf_precip_type":
            img = step(h).select("precipitation_type_sfc").remap(PTYPE_CODES, list(range(1, 8)), 0)
        elif key == "ecmwf_cloud_cover":
            im = step(h)
            sp = im.select("surface_pressure_sfc").divide(100)

            def layer(levels, limit):
                wet = ee.Image(0)
                for lev in levels:
                    wet = wet.Or(im.select(f"relative_humidity_pl{lev}").gte(limit).And(sp.gt(lev + 10)))
                return wet
            img = (layer(ews.CLOUD_LEVELS["low"], 90).add(layer(ews.CLOUD_LEVELS["mid"], 80).multiply(2))
                   .add(layer(ews.CLOUD_LEVELS["high"], 75).multiply(4)))
        else:
            raise KeyError(key)
        out.append(ee.Image(img).toFloat())
    return out


def _compute_stack(ee, images):
    g = _EC
    stack = ee.Image.cat([im.rename(f"b{i}") for i, im in enumerate(images)])
    arr = _compute_pixels(ee, {
        "expression": stack, "fileFormat": "NUMPY_NDARRAY",
        "grid": {"dimensions": {"width": g["cols"], "height": g["rows"]},
                 "affineTransform": {"scaleX": g["res"], "shearX": 0, "translateX": g["west"] - g["res"] / 2,
                                     "shearY": 0, "scaleY": -g["res"], "translateY": g["north"] + g["res"] / 2},
                 "crsCode": "EPSG:4326"}}, f"a {len(images)}-band day stack")
    return [np.asarray(arr[f"b{i}"], np.float32) for i in range(len(images))]


# The wet bulb is reported as a NUMBER against a band of published thresholds, and is given no
# level and no place on the ladder. That is deliberate and it is the honest reading of the
# evidence, not caution for its own sake:
#
#   * Sherwood & Huber (2010, PNAS 107:9552) put the theoretical limit of human adaptability
#     at 35 degC wet bulb - the point at which sweat cannot cool a body at all.
#   * Vecellio et al. (2022, J. Appl. Physiol. 132:340-345, doi:10.1152/japplphysiol.00738.2021)
#     MEASURED it in young healthy adults and found uncompensable heat stress begins near
#     30-31 degC in humid air - well below 35, in the fittest people there are.
#
# So the two ends of the band are 31 and 35, and neither is a line that NCOP may draw for a
# district. The dangerous subtlety for Pakistan is the DRY end: the same study found the limit
# falls to roughly 25-28 degC in dry heat, because at a given wet bulb dry air means a far
# higher dry-bulb temperature and a far heavier radiant load. Sindh and Balochistan are exactly
# that case, so a 31-35 band read on its own UNDER-warns in the hottest, driest districts in
# the country. The card says this rather than leaving an operator to infer it.
WETBULB_BAND = (31.0, 35.0)
WETBULB_NOTE = (
    "Wet-bulb temperature is the lowest temperature sweat can reach, so it is the number that "
    "says whether a body can cool itself at all - which the heat index, a comfort regression "
    "fitted for shade and light wind, does not. Two published limits bracket it and they do not "
    "agree: 35 degC is the theoretical limit of human adaptability (Sherwood & Huber 2010), "
    "while a measurement on young, healthy, acclimatised adults found heat stress already "
    "uncompensable near 31 degC in humid air (Vecellio et al. 2022). The board reports the "
    "number against that 31-35 degC band and assigns NO level from it, because choosing one end "
    "would be inventing a threshold two laboratories disagree about. Two limits point the "
    "dangerous way and must be read with it. In DRY heat the same measurement puts the limit "
    "lower still, about 25-28 degC, so in Sindh and Balochistan this band under-warns rather "
    "than over-warns. And the formula behind it (Stull 2011) is fitted only to 50 degC of air "
    "temperature, which Pakistan exceeds, so in the very worst heat the value is an "
    "extrapolation. It is a second opinion on the heat lane, never a trigger on its own."
)


def _wetbulb_records(grids, idx):
    """Per-district wet-bulb mean and afternoon peak for each frame.

    `idx` is the cell index the caller already built: the grids are 2-D rasters and
    district_mean_max wants the district-ordered PIXELS, so pixel_values has to run first -
    exactly as the heat frames do a few lines below. Measured 31 Dec 2026: skipping it does
    not return wrong numbers, it raises IndexError, which is the good kind of mistake.

    No level, no ladder, no area share - see WETBULB_NOTE for why the thresholds are a band
    rather than a line. frame_record is deliberately NOT used here: it would attach a level
    the moment a `bounds` key appeared in the spec, which is the mistake this guards against.
    """
    out = []
    for g in grids:
        mean, mx, _ = district_mean_max(pixel_values(g, idx))
        out.append({"mean": _r1(mean), "max": _r1(mx)})
    return out

# Report key -> the hazard board_calibration fitted a correction for. Only these two have one:
# they are the only fields whose forecast has been graded against an observed record on held-out
# days, and a correction that has not been graded has no business being applied.
CALIBRATED_KEYS = {"ecmwf_min_temp": "cold", "ecmwf_total_precip": "rain"}


def _calibrated(key, grids, frames, run_dt):
    """Apply the stored per-cell correction to each frame. Returns (grids, note or None).

    Never raises and never partially applies: a frame whose lead was never fitted is served
    uncorrected, and the note says how many frames were actually touched, so a reader is never
    told a forecast was corrected when it was not.

    NOTE ON CONSISTENCY, and the reason board_calibration.ENABLED is empty. The district numbers
    here and the coloured raster on the map are two independent renderings of the same IFS field:
    this function corrects the first, ews_layers.build_cold draws the second straight from Earth
    Engine. Correcting only this one would leave a cold map whose colours disagree with the
    district levels beside it by the size of the correction - about 1.5 degC nationally and up to
    25 degC in the Gilgit-Baltistan valleys. Correcting the raster too means putting the fitted
    grid into Earth Engine as an asset, which is real work and a new external dependency, so it is
    a decision to take deliberately rather than a side effect of landing this module.
    """
    hazard = CALIBRATED_KEYS.get(key)
    if not hazard:
        return grids, None
    try:
        from . import board_calibration as bcal
        out, done, leads = [], 0, []
        for grid, f in zip(grids, frames):
            day = datetime.fromisoformat(f["date"]).date()
            lead = frame_lead(day, run_dt)
            g, applied = bcal.correct(hazard, lead, grid)
            out.append(g)
            if applied:
                done += 1
                leads.append(lead)
        if not done:
            return grids, None
        _fit, meta = bcal.load_cells(hazard)
        age = bcal.age_s(hazard)
        return out, {
            "hazard": hazard,
            "how": (meta or {}).get("how"),
            "frames": done,
            "of": len(grids),
            "leads": leads,
            "fitted_on": (meta or {}).get("runs", [])[:1] + (meta or {}).get("runs", [])[-1:],
            "age_days": round(age / 86400, 1) if age is not None else None,
            "stale": (age is not None and age >= bcal.MAX_AGE_S),
        }
    except Exception:
        log.warning("district reports: calibration of %s failed, serving uncorrected", key,
                    exc_info=True)
        return grids, None


def build_ecmwf(key):
    from . import ews_layers as ews
    spec = ECMWF[key]
    layer = ews.get(key)                                   # the frames the map slider shows ...
    frames = layer.get("frames") or []
    if not frames:
        raise RuntimeError("no frames")
    m = re.search(r"_r(\d{10})", frames[0].get("url") or "")
    run_dt = datetime.strptime(m.group(1), "%Y%m%d%H").replace(tzinfo=timezone.utc) if m else ews.ifs_run(ews._ee())[0]
    ee = ews._ee()
    frames = _extended_frames(key, frames, run_dt)         # ... plus the days only the board reads
    imgs = _ecmwf_images(ee, key, frames, run_dt)
    # The wet bulb rides the SAME computePixels call as the heat index. It is a function of the
    # two bands that call already pulls, so asking for it costs extra BANDS and not a second
    # round trip - which matters on this key above all others, because its afternoon window is
    # already a 3-step reduce and Earth Engine was returning 429s on 31 Dec 2026.
    wb_imgs = (_ecmwf_images(ee, key, frames, run_dt, heat_fn=ews._wet_bulb_image)
               if key == "heat_index_fc" else [])
    stack = _compute_stack(ee, imgs + wb_imgs)
    grids, wb_grids = stack[:len(imgs)], stack[len(imgs):]
    grids, cal = _calibrated(key, grids, frames, run_dt)
    g = _EC
    idx = cell_index(g["west"], g["north"], g["res"], -g["res"], g["cols"], g["rows"])
    recs = []
    for grid in grids:
        v = pixel_values(grid, idx)
        if key == "ecmwf_precip_type":
            cat = np.where(np.isfinite(v), np.rint(v), -1).astype(np.int16)
            sev = np.where(cat >= 0, np.asarray(PTYPE_SEVERITY, np.int16)[np.clip(cat, 0, 7)], -1).astype(np.float32)
            recs.append(frame_record(sev, spec) | _shares(cat, spec))
        elif key == "ecmwf_cloud_cover":
            cat = np.where(np.isfinite(v), np.rint(v), -1).astype(np.int16)
            cls = np.where(cat < 0, np.nan, np.where(cat == 7, 7, np.where(cat > 0, 1, 0))).astype(np.float32)
            recs.append(frame_record(cls, spec) | _shares(cat, spec))
        else:
            recs.append(frame_record(v, spec))
    road = road_impacts(key, grids) if key in ROAD_SPECS else None
    extra = {}
    if cal:
        extra["calibration"] = cal
    if wb_grids:
        # The NUMBERS only. The note and the band are module constants that decision_board
        # reads directly and publishes once per board document, so repeating them here would
        # put ~1.1 kB of unchanging prose on every heat district-report response as well -
        # DistrictReportView passes through everything that does not start with "_".
        extra["wetbulb"] = _wetbulb_records(wb_grids, idx)
    if key in AREA_LAYERS:
        try:
            extra.update(area_hazard(key, grids))
        except Exception:
            log.warning("area hazard for %s failed", key, exc_info=True)
    if road:
        rrecs, rlevels, rspec, rlist = road
        for rec, rr in zip(recs, rrecs):
            rec["road_impact"] = rr
        rspec = {**rspec, "maps": [m for m in rspec.get("maps", []) if m not in AREA_MAPS or extra.get(f"_has_{m}")]}
        extra.update({"road_spec": rspec, "road_list": rlist, "_road_levels": rlevels})
        # The local OpenStreetMap network, rated by the same rules and kept apart from the
        # national table. Absent until the network has been built, and nothing requires it.
        try:
            olevels = osm_road_levels(key, grids)
        except Exception:                                # noqa: BLE001
            olevels, _ = None, log.warning("local road levels failed for %s", key, exc_info=True)
        if olevels:
            extra["_osm_road_levels"] = olevels
    return {
        **extra,
        "key": key, "label": ews.LAYERS[key]["label"], "source": layer.get("source"), "run": run_dt.isoformat(),
        "frames": [{"key": re.sub(r"[^0-9A-Za-z]", "", f.get("time") or f["date"]), "date": f["date"], "time": f.get("time")} for f in frames],
        "spec": {k: v for k, v in spec.items()}, "records": recs,
        "method": "ECMWF IFS 0.25° grid points sampled over each district polygon (0.025° rasterisation of gcop:district_boundary); "
                  "mean is area-weighted, max is the highest grid point touching the district",
    }


def _shares(cat, spec):
    R = raster()
    K = len(spec["categories"]) + 1
    ok = cat >= 0
    cnt = np.bincount(R["d"][ok] * K + cat[ok].astype(np.int64), minlength=R["n"] * K).reshape(R["n"], K)
    sh = cnt / np.maximum(R["counts"][:, None], 1)
    return {"shares": [{str(k): int(round(100 * sh[i, k])) for k in range(1, K) if sh[i, k] >= 0.01} for i in range(R["n"])]}


# ============================================================ Hawanama PM2.5
PM25 = {"unit": "µg/m³", "bounds": [9.1, 35.5, 55.5, 125.5, 225.5],
        "labels": ["Good", "Moderate", "Unhealthy for sensitive groups", "Unhealthy", "Very unhealthy", "Hazardous"],
        "colors": ["#00e400", "#ffff00", "#ff7e00", "#ff0000", "#8f3f97", "#7e0023"], "exposure_from": 3, "value": "mean",
        "what": "Fine particles (PM2.5), US EPA 24-hour AQI bands"}
HAWANAMA = {"hawanama_pm25_estimate": "estimate", "hawanama_pm25_estimate_stations": "estimate",
            "hawanama_pm25_forecast": "forecast", "hawanama_pm25_nowcast": "nowcast"}


def _grid_stack(payload):
    """(values 2-D north-to-south, lon0, lat0, res_lon, res_lat) from a Hawanama grid payload."""
    g = payload["grid"]
    rows, cols = int(g["shape"][0]), int(g["shape"][1])
    b = g["bounds"]
    vals = np.array([np.nan if x is None else x for x in payload["pm25"]], np.float32).reshape(rows, cols)
    if g.get("row_order", "south_to_north") == "south_to_north":
        vals = vals[::-1]
    rlat = (b["north"] - b["south"]) / max(rows - 1, 1)
    rlon = (b["east"] - b["west"]) / max(cols - 1, 1)
    return vals, b["west"], b["north"], rlon, -rlat


def _grid_record(payload):
    vals, lon0, lat0, dlon, dlat = _grid_stack(payload)
    idx = cell_index(lon0, lat0, dlon, dlat, vals.shape[1], vals.shape[0])
    return frame_record(pixel_values(vals, idx), PM25)


def _hawanama_estimate():
    from . import hawanama_client as hc
    dates = hc.tile_dates(limit=30)["dates"][-30:]
    folder = os.path.join(_root(), "hawanama_estimate")
    os.makedirs(folder, exist_ok=True)
    newest = set(dates[-2:])                                 # still being revised upstream

    def one(d):
        path = os.path.join(folder, f"{d}.json")
        if os.path.exists(path) and (d not in newest or time.time() - os.path.getmtime(path) < 3 * 3600):
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        payload = hc._http_get(f"api/v1/ops/pipeline/predictions/{d}")
        rec = _grid_record(payload)
        rec["track"] = payload.get("data_track")
        _atomic_json(path, rec)
        return rec

    with ThreadPoolExecutor(3) as ex:
        recs = list(ex.map(one, dates))
    for old in os.listdir(folder):
        if old.endswith(".json") and old[:-5] not in dates:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    return {"frames": [{"key": d, "date": d} for d in dates], "records": recs,
            "source": "Hawanama daily PM2.5 estimate (Pakistan Air Quality Initiative, CC BY 4.0), 0.1° grid",
            "method": "Hawanama 0.1° estimate sampled over each district polygon; mean is area-weighted"}


def _hawanama_forecast():
    from . import hawanama_client as hc
    index, _ = hc.cached_json("forecast_index", "api/v1/forecast-grid/latest",
                              validate=lambda p: isinstance(p, dict) and isinstance(p.get("leads"), list))
    init = index.get("init_time") or ""
    run_tag = re.sub(r"[^0-9]", "", init)[:12] or "unknown"
    frames, recs = [], []
    for lead in index["leads"]:
        lead_h = int(lead.get("lead_h"))
        grid, _ = hc.cached_json(f"forecast_lead:{run_tag}:{lead_h}", f"api/v1/forecast-grid/latest/{lead_h}",
                                 ttl_name="forecast_lead",
                                 validate=lambda p: isinstance(p, dict) and isinstance(p.get("pm25"), list))
        frames.append({"key": str(lead_h), "date": (lead.get("valid_time") or "")[:10], "time": lead.get("valid_time"), "lead_h": lead_h})
        recs.append(_grid_record(grid))
    return {"frames": frames, "records": recs, "run": init,
            "source": "Hawanama PM2.5 forecast grid (beta; Pakistan Air Quality Initiative, CC BY 4.0), 0.1°",
            "method": "Hawanama 0.1° forecast sampled over each district polygon; mean is area-weighted"}


def _hawanama_nowcast():
    from . import hawanama_client as hc
    fc = hc.nowcast_geojson()
    feats = fc["features"]
    leads = fc["metadata"].get("leads") or []
    R = raster()
    lon = [f["geometry"]["coordinates"][0] for f in feats]
    lat = [f["geometry"]["coordinates"][1] for f in feats]
    pix = pixel_of(lon, lat) if feats else np.zeros(0, np.int32)
    did = np.where(pix >= 0, R["d"][np.maximum(pix, 0)], -1)
    frames, recs = [], []
    n = R["n"]
    for lead in leads:
        v = np.array([(f["properties"].get(f"pm25_{lead}") if f["properties"].get(f"pm25_{lead}") is not None else np.nan)
                      for f in feats], np.float64)
        ok = (did >= 0) & np.isfinite(v)
        s = np.bincount(did[ok], weights=v[ok], minlength=n)
        c = np.bincount(did[ok], minlength=n)
        mx = np.full(n, -np.inf)
        np.maximum.at(mx, did[ok], v[ok])
        mean = np.where(c > 0, s / np.maximum(c, 1), np.nan)
        lvl = np.where(c > 0, np.searchsorted(PM25["bounds"], np.nan_to_num(mean), side="right"), 0)
        recs.append({"mean": _r1(mean), "max": _r1(np.where(c > 0, mx, np.nan)), "level": [int(x) for x in lvl],
                     "stations": [int(x) for x in c]})
        frames.append({"key": str(lead), "time": fc["metadata"].get("valid_times", {}).get(str(lead)), "lead_h": lead,
                       "date": (fc["metadata"].get("valid_times", {}).get(str(lead)) or "")[:10]})
    return {"frames": frames, "records": recs, "run": fc["metadata"].get("init_time"),
            "source": "Hawanama station nowcast (Pakistan Air Quality Initiative, CC BY 4.0)",
            "method": "Mean of the nowcast stations inside each district (only districts with stations are shown)",
            "points_only": True}


def build_hawanama(key):
    kind = HAWANAMA[key]
    out = {"estimate": _hawanama_estimate, "forecast": _hawanama_forecast, "nowcast": _hawanama_nowcast}[kind]()
    out.update({"key": key, "label": {"estimate": "Hawanama PM2.5 estimate", "forecast": "Hawanama PM2.5 forecast",
                                      "nowcast": "Hawanama station nowcast"}[kind], "spec": PM25})
    return out


# ============================================================ GFS: the second model
# NOAA GFS 0.25 deg, read through exactly the same machinery as ECMWF above, which is the
# whole point of putting it here rather than in a module of its own.
#
# The board's own Accuracy page listed cold, heat and wind as carried on ECMWF IFS alone -
# two of them never verified at all. A second opinion needs to be comparable, and the usual
# way of getting one (a point forecast API) is not: Open-Meteo samples the district CENTROID
# while NCOP grades the worst band covering a tenth of the district's AREA. Running the same
# model (ecmwf_ifs025) through both samplings measured that gap on 1,304 district-days,
# 10 Dec 2026: lowest temperature MAE 2.12 degC - as wide as a whole cold band - and gusts
# MAE 8.00 km/h, because a centroid cannot see the windiest cell.
#
# GFS in Earth Engine avoids all of it. The same district raster, the same area rule, the
# same frame_record, the same Rothfusz heat index, and no HTTP rate limit to spend. GFS0P25
# is a 0.25 deg grid on multiples of 0.25, so even the grid window _EC is shared.
#
# What GFS cannot do: it publishes no snowfall and no CAPE band, so snow and thunderstorms
# get no second opinion here and the board says so rather than deriving one.
#
# Citations for using it this way: Hagedorn, Doblas-Reyes & Palmer (2005), Tellus A 57(3),
# 219-233 (why a multi-model beats the best single model); Park, Buizza & Leutbecher (2008),
# QJRMS 134(637), 2029-2050 (the same result in the medium range, from TIGGE); Bougeault
# et al. (2010), BAMS 91(8), 1059-1072 (TIGGE itself); WMO-No. 1091 (2012) on reading spread
# as uncertainty, and its limits.
GFS_COLLECTION = "NOAA/GFS0P25"
GFS_DAYS = 8                       # today .. today+7, the span the board's series covers
GFS_MIN_STEPS_H = 192              # a run is only used once it reaches day 8

# key -> (band spec, the ECMWF report it is the second opinion for)
GFS = {"gfs_min_temp":     MINTEMP,
       "gfs_temp_2m":      TEMP2M,
       "gfs_heat_index":   HEAT,
       "gfs_gust":         STORM,
       "gfs_total_precip": RAIN}
GFS_PAIR = {"gfs_min_temp": "ecmwf_min_temp", "gfs_temp_2m": "ecmwf_temp_2m",
            "gfs_heat_index": "heat_index_fc", "gfs_gust": "ecmwf_cyclone",
            "gfs_total_precip": "ecmwf_total_precip"}
GFS_LABEL = {"gfs_min_temp": "GFS lowest temperature", "gfs_temp_2m": "GFS average temperature",
             "gfs_heat_index": "GFS heat index", "gfs_gust": "GFS strongest gust",
             "gfs_total_precip": "GFS rain"}


def _gfs_heat_index_image(ee, img):
    """Rothfusz heat index for one GFS step, from the SAME regression ews_layers uses on IFS.

    GFS publishes relative humidity outright, so unlike the IFS path there is no dewpoint
    conversion in the way - which also means the two heat indices differ only by the model,
    not by how humidity was derived.
    """
    from . import ews_layers as ews

    t = img.select("temperature_2m_above_ground")
    rh = img.select("relative_humidity_2m_above_ground")
    f = t.multiply(9 / 5).add(32)
    full = f.expression(
        "c0 + c1*F + c2*R + c3*F*R + c4*F*F + c5*R*R + c6*F*F*R + c7*F*R*R + c8*F*F*R*R",
        {"F": f, "R": rh, **{f"c{i}": v for i, v in enumerate(ews._ROTHFUSZ)}})
    simple = f.add(61).add(f.subtract(68).multiply(1.2)).add(rh.multiply(0.094)).multiply(0.5)
    hi = simple.where(simple.add(f).divide(2).gte(80), full)
    return hi.subtract(32).multiply(5 / 9).rename("hi")


def gfs_run(ee):
    """(run datetime, its steps' max forecast hour) for the newest GFS run that reaches day 8."""
    now = datetime.now(timezone.utc)
    col = ee.ImageCollection(GFS_COLLECTION).filterDate(
        (now - timedelta(days=2)).strftime("%Y-%m-%d"), (now + timedelta(days=1)).strftime("%Y-%m-%d"))
    runs = sorted({int(x) for x in col.aggregate_array("creation_time").getInfo()}, reverse=True)
    for ms in runs:
        hrs = col.filter(ee.Filter.eq("creation_time", ms)).aggregate_array("forecast_hours").getInfo()
        if hrs and max(int(h) for h in hrs) >= GFS_MIN_STEPS_H:
            return datetime.fromtimestamp(ms / 1000, timezone.utc), max(int(h) for h in hrs)
    raise RuntimeError("no GFS run reaches day 8 yet")


def _gfs_images(ee, key, days, run_dt):
    """One image per day for `key`: the same daily statistic district_reports grades ECMWF on."""
    col = ee.ImageCollection(GFS_COLLECTION).filter(
        ee.Filter.eq("creation_time", int(run_dt.timestamp() * 1000)))
    out = []
    for day in days:
        lo = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        hi = lo + timedelta(days=1)
        # Steps are hourly to 120 h and 3-hourly after it, so a day is a window of steps,
        # not a single field - selected on forecast_time so the arithmetic cannot drift.
        sel = col.filter(ee.Filter.rangeContains(
            "forecast_time", int(lo.timestamp() * 1000), int((hi - timedelta(hours=1)).timestamp() * 1000)))
        if key == "gfs_min_temp":
            img = sel.select("temperature_2m_above_ground").min()
        elif key == "gfs_temp_2m":
            img = sel.select("temperature_2m_above_ground").mean()
        elif key == "gfs_gust":
            # Metres per second in this collection (measured, not assumed) -> km/h, the unit
            # STORM's gale/storm/cyclone bands are written in.
            img = sel.select("gust").max().multiply(3.6)
        elif key == "gfs_heat_index":
            # The afternoon window ECMWF's own heat report uses: 06-12 UTC is 11:00-17:00 PKT.
            hot = col.filter(ee.Filter.rangeContains(
                "forecast_time", int((lo + timedelta(hours=6)).timestamp() * 1000),
                int((lo + timedelta(hours=12)).timestamp() * 1000)))
            img = hot.map(lambda i: _gfs_heat_index_image(ee, i)).max()
        elif key == "gfs_total_precip":
            # kg/m2/s averaged over the day's steps -> mm for the day. Taking the mean rather
            # than a sum because the step spacing changes at 120 h and a sum would silently
            # weight the 3-hourly half of the run a third as much.
            img = sel.select("precipitation_rate").mean().multiply(86400).max(0)
        else:
            raise RuntimeError(f"unknown GFS key {key}")
        out.append(img.rename("v"))
    return out


def build_gfs(key):
    """District values for one GFS quantity, on the same bands and the same area rule as ECMWF."""
    spec = GFS[key]
    ee_ = None
    from . import ews_layers as ews

    ee_ = ews._ee()
    run_dt, maxh = gfs_run(ee_)
    # The board indexes every hazard by PKT calendar day (decision_board._today), and
    # board_models.second_opinion looks these frames up by their real ISO date. Indexing from
    # the UTC date instead put the first frame on a day the board never asks about - wasted
    # Earth Engine work - and left the board's furthest day with no GFS opinion at all, for
    # the five hours each night when the two dates differ. The dates themselves were never
    # mismatched (the lookup is by date, not by lead number), so no comparison was ever wrong;
    # it was a coverage and cost problem, not a correctness one.
    #
    # Keep only the days this run covers to the END of the day: a day sampled to 18:00 would
    # bias a daily minimum low, and a day past the run's reach would come back empty. Dropping
    # one is safe because second_opinion reads these by date and already tolerates a missing
    # one (`by_day.get(day, ([], []))`); the >= 192 h run guard keeps at least seven.
    today = datetime.now(timezone(timedelta(hours=5))).date()
    reach = run_dt + timedelta(hours=maxh)
    days = [d for d in (today + timedelta(days=k) for k in range(GFS_DAYS))
            if datetime(d.year, d.month, d.day, 23, tzinfo=timezone.utc) <= reach]
    grids = _compute_stack(ee_, _gfs_images(ee_, key, days, run_dt))
    g = _EC
    idx = cell_index(g["west"], g["north"], g["res"], -g["res"], g["cols"], g["rows"])
    recs = [frame_record(pixel_values(grid, idx), spec) for grid in grids]
    return {"key": key, "label": GFS_LABEL[key], "spec": spec,
            "frames": [{"key": str(k), "date": d.isoformat(), "lead_d": k} for k, d in enumerate(days)],
            "records": recs, "run": run_dt.isoformat(),
            "source": f"NOAA GFS 0.25 deg via Earth Engine ({GFS_COLLECTION}), run {run_dt:%Y-%m-%d %H}Z, "
                      f"steps to +{maxh} h",
            "method": "Same district rule as the ECMWF reports: the worst band covering at least "
                      "a tenth of the district's area, on NCOP's own thresholds",
            "second_opinion_for": GFS_PAIR[key]}


# ============================================================ cache + view
LAYERS = {**{k: build_ecmwf for k in ECMWF}, **{k: build_hawanama for k in HAWANAMA},
          **{k: build_gfs for k in GFS}}
_cache = {}                    # key -> (at, doc)
_failed = {}                   # key -> (at, message)
_building = set()
_locks = {k: threading.Lock() for k in LAYERS}


def _reusable(key):
    """The cached doc when recomputing it would only produce the same numbers again.

    An ECMWF district report is a function of one IFS run, and a run changes twice a day - but the
    cache goes stale every CACHE_S (30 min), so without this check each report was recomputed about
    24 times per run, every time reducing the same images over all 163 districts. That is the
    single largest avoidable Earth Engine cost in the board. Reusing is only safe when nothing else
    that feeds the report has changed since, so the exposure and road-point conditions that
    report() tests for staleness are re-tested here rather than assumed."""
    hit = _cache.get(key)
    if not hit or key not in ECMWF:
        return None
    doc = hit[1]
    if doc.get("exposure_ready") is False and _E["data"]:
        return None                                          # exposure arrived: the report can say more now
    if key in ROAD_SPECS and "road_spec" not in doc and _RP["data"] is not None:
        return None                                          # road points arrived
    if key == "heat_index_fc":
        return None                                          # its window follows the clock, not just the run
    try:
        from . import ews_layers as ews
        layer = ews.get(key) or {}
        if layer.get("source") != doc.get("source"):
            return None                                      # a newer run is published
        # The same run drops days as they pass, so the run string alone is not enough: a report
        # built yesterday still carries yesterday's frame. Compare what the frames actually are.
        stamp = lambda fr: [(f.get("date"), f.get("time")) for f in (fr or [])]
        if stamp(layer.get("frames")) != stamp(doc.get("frames")):
            return None
    except Exception:
        return None
    return doc


def _build(key):
    with _locks[key]:
        try:
            raster()
            exposure()                                       # starts the one-time exposure build if needed
            if key in ROAD_SPECS:
                road_points()                                # starts the one-time road sampling if needed
            t0 = time.time()
            same = _reusable(key)
            if same is not None:
                _cache[key] = (time.time(), same)            # same run, same numbers: just reset the clock
                _failed.pop(key, None)
                log.debug("district report %s reused (run unchanged)", key)
                return
            doc = LAYERS[key](key)
            doc["exposure_ready"] = bool(_E["data"])
            doc["built_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            _cache[key] = (time.time(), doc)
            _failed.pop(key, None)
            log.info("district report %s built in %.1fs", key, time.time() - t0)
        except Exception as e:
            _failed[key] = (time.time(), f"{type(e).__name__}: {str(e)[:200]}")
            log.warning("district report %s failed", key, exc_info=True)
        finally:
            _building.discard(key)


def report(key):
    """(status, doc_or_detail). 200 with the doc; 202 while it is being prepared; 503 after a failure."""
    hit = _cache.get(key)
    stale = (not hit or time.time() - hit[0] > CACHE_S or (hit[1].get("exposure_ready") is False and _E["data"])
             or (key in ROAD_SPECS and "road_spec" not in hit[1] and _RP["data"] is not None))
    if stale and key not in _building:
        bad = _failed.get(key)
        if not (bad and time.time() - bad[0] < FAIL_S):
            _building.add(key)
            threading.Thread(target=_build, args=(key,), name=f"district-report-{key}", daemon=True).start()
    if hit:
        return 200, hit[1]
    bad = _failed.get(key)
    if bad and key not in _building:
        return 503, bad[1]
    return 202, "District values are being prepared"


class DistrictReportView(View):
    """GET /api/district-reports/<key>/ - district values + exposure for one ECMWF / Hawanama layer."""

    def get(self, request, key):
        if key not in LAYERS:
            return JsonResponse({"error": "unknown layer"}, status=404)
        status, body = report(key)
        if status == 200:
            r = JsonResponse({**{k: v for k, v in body.items() if not k.startswith("_")},
                              "districts": districts_meta(), "exposure": exposure_info()})
            r["Cache-Control"] = "private, max-age=300"
            return r
        r = JsonResponse({"detail": body}, status=status)
        if status == 202:
            r["Retry-After"] = "10"
        return r


# ============================================================ map snapshots (ECMWF)
# One PNG per frame for the exported report: the very frame image the map shows
# (media/ews_layers/<key>/...png, Web Mercator), cropped to Pakistan, laid over
# a plain land/sea base with district, province and national boundaries from the
# same district raster, province names, a title and the layer's own legend.
# Rendered once per frame and run, kept on disk (~60-120 KB each).
SNAP_W = 1100
SNAP_VERSION = 8
_snap = {"grid": None}
_snap_lock = threading.Lock()


def _merc(lat):
    return np.log(np.tan(np.pi / 4 + np.radians(lat) / 2))


def _box_token(box):
    """A folder name for one view box, quantised to a quarter degree.

    Quantised on purpose. A snapshot is an expensive render and a cached file, so the set of
    boxes has to be SMALL and repeatable: the alert sheet asks for one of seven provinces or
    the whole country, and rounding outwards means the same province always lands on the same
    box and the same file, however the district boxes shift when boundaries are rebuilt.
    Rounding OUTWARDS, never inwards, so quantising can only ever show more ground than was
    asked for - never clip a district off the edge of its own alert.
    """
    w, e, s_, n = box
    q = 0.25
    w = max(_WIN["west"], math.floor(w / q) * q)
    s_ = max(_WIN["south"], math.floor(s_ / q) * q)
    e = min(_WIN["east"], math.ceil(e / q) * q)
    n = min(_WIN["north"], math.ceil(n / q) * q)
    return f"{w:.2f}_{s_:.2f}_{e:.2f}_{n:.2f}"


def _box_from_token(tok):
    w, s_, e, n = (float(x) for x in tok.split("_"))
    return (w, e, s_, n)


def _snap_grid(box=None):
    box = tuple(box or (_WIN["west"], _WIN["east"], _WIN["south"], _WIN["north"]))
    hit = _snap.setdefault("grids", {}).get(box)
    if hit is not None:
        return hit
    with _snap_lock:
        hit = _snap["grids"].get(box)
        if hit is not None:
            return hit
        R = raster()
        h, w = R["shape"]
        west, east, south, north = box
        my0, my1 = _merc(north), _merc(south)
        H = int(round(SNAP_W * (my0 - my1) / np.radians(east - west)))
        lon = west + (np.arange(SNAP_W) + 0.5) * (east - west) / SNAP_W
        my = my0 - (np.arange(H) + 0.5) * (my0 - my1) / H
        lat = np.degrees(2 * np.arctan(np.exp(my)) - np.pi / 2)
        LON, LAT = np.meshgrid(lon, lat)
        dist2d = np.where(R["pos"] >= 0, R["d"][np.maximum(R["pos"], 0)] + 1, 0).reshape(h, w)
        rr = np.floor((_WIN["north"] - LAT) / _FINE).astype(int)
        cc = np.floor((LON - _WIN["west"]) / _FINE).astype(int)
        ok = (rr >= 0) & (rr < h) & (cc >= 0) & (cc < w)
        did = np.where(ok, dist2d[np.clip(rr, 0, h - 1), np.clip(cc, 0, w - 1)], 0)
        provs = sorted({_prov_name(m.get("province")) for m in R["meta"]})
        pid_of = np.array([0] + [provs.index(_prov_name(m.get("province"))) + 1 for m in R["meta"]])
        pid = pid_of[did]

        def edge(a):
            e = np.zeros(a.shape, bool)
            e[:, 1:] |= a[:, 1:] != a[:, :-1]
            e[1:, :] |= a[1:, :] != a[:-1, :]
            return e
        nat = edge(did > 0)
        nat[1:, :] |= nat[:-1, :]                     # national border two pixels wide
        nat[:, 1:] |= nat[:, :-1]
        labels = []
        for k, name in enumerate(provs, start=1):
            ys, xs = np.nonzero(pid == k)
            if len(xs) > 400 and "federal" not in name.lower() and "islamabad" not in name.lower():   # the city label covers ICT
                labels.append((name, float(np.median(xs)), float(np.median(ys))))
        grid = {"H": H, "LON": LON, "LAT": LAT, "inside": did > 0, "dedge": edge(did), "pedge": edge(pid),
                "nedge": nat, "labels": labels, "box": box}
        _snap["grids"][box] = grid
        return grid


def _prov_name(raw):
    from .rain_obs import _province_display
    name = _province_display(raw)
    return {"Indian_Illegally_Occupied_Jammu_Kashmir": "IIOJK"}.get(name, name.replace("_", " "))


# Places drawn on every map (well-known coordinates; passes with their height).
SNAP_CITIES = [("Islamabad", 73.05, 33.69), ("Lahore", 74.34, 31.55), ("Karachi", 67.01, 24.86), ("Peshawar", 71.58, 34.01),
               ("Quetta", 66.99, 30.18), ("Gilgit", 74.31, 35.92), ("Skardu", 75.63, 35.30), ("Muzaffarabad", 73.47, 34.37),
               ("Multan", 71.47, 30.20), ("Faisalabad", 73.08, 31.42), ("Hyderabad", 68.37, 25.40), ("Sukkur", 68.86, 27.70),
               ("Gwadar", 62.33, 25.13), ("D.I. Khan", 70.90, 31.83), ("Chitral", 71.79, 35.85), ("Mingora", 72.36, 34.77),
               ("Murree", 73.39, 33.91), ("Zhob", 69.45, 31.34), ("Turbat", 63.05, 26.00), ("Abbottabad", 73.21, 34.15)]
SNAP_PASSES = [("Khunjerab Pass", 75.43, 36.85, 4693), ("Babusar Top", 74.04, 35.15, 4173), ("Shandur Pass", 72.52, 36.07, 3738),
               ("Lowari Pass", 71.80, 35.37, 3118)]
SNAP_TITLES = {
    "heat_index_fc": ("How hot it will feel in the afternoon", "°C"),
    "ecmwf_temperature_850hPa": ("Air temperature about 1.5 km above sea level", "°C"),
    "ecmwf_total_precip": ("Rain (and melted snow) in the day", "mm"),
    "ecmwf_snowfall": ("New snow in the day", "cm"),
    "ecmwf_cyclone": ("Strongest wind gust in the day", "km/h"),
    "ecmwf_precip_type": ("What is falling from the sky", ""),
    "ecmwf_cloud_cover": ("Which cloud layers are in the sky", ""),
    "ecmwf_temp_2m": ("Average air temperature over the day", "°C"),
    "ecmwf_min_temp": ("Lowest air temperature of the day", "°C"),
    "ecmwf_cape": ("Energy available to a thunderstorm", "J/kg"),
    "ecmwf_runoff": ("Rain and melt running off the surface", "mm"),
    "ecmwf_soil_moisture": ("How wet the top of the soil is", "m³/m³"),
}


def _snap_legend(key):
    """[(hex colour, label with unit)] matching the map frame's own colours (ews_layers palettes)."""
    from . import ews_layers as ews
    sc = gc.COLORSCALES
    unit = SNAP_TITLES.get(key, ("", ""))[1]

    def ranges(bounds, colors, below=False):
        out = []
        if below:
            out.append((colors[0], f"below {bounds[0]:g} {unit}"))
            colors = colors[1:]
        for k, col in enumerate(colors):
            lo = bounds[k]
            hi = bounds[k + 1] if k + 1 < len(bounds) else None
            out.append((col, f"{lo:g}–{hi:g} {unit}" if hi is not None else f"{lo:g} {unit} or more"))
        return out
    if key == "heat_index_fc":
        return ranges(ews.HEAT_BOUNDS, ews.HEAT_COLORS, below=True)
    if key == "ecmwf_temperature_850hPa":
        b, cols = sc["t2m"]["bounds"], sc["t2m"]["colors"]
        step = max(1, len(cols) // 12)
        return [(cols[k], (f"below {b[0]:g} °C" if k == 0 else f"{b[k - 1]:g} °C")) for k in range(0, len(cols), step)]
    if key == "ecmwf_total_precip":
        return ranges(sc["precip"]["bounds"], sc["precip"]["colors"][1:])
    if key == "ecmwf_snowfall":
        return ranges(ews.SNOW_BOUNDS, ews.SNOW_COLORS)
    if key == "ecmwf_cyclone":
        return ranges(ews.STORM_BOUNDS, ews.STORM_COLORS)
    if key == "ecmwf_precip_type":
        return [(c, n) for _, n, c in ews.PTYPE]
    if key == "ecmwf_cloud_cover":
        return [(c, n) for _, n, c in ews.CLOUD_TYPES]
    # The five below had no legend at all, so every map of them - the district reports' as well
    # as the alert sheet's - printed a coloured field with no key to read it by. Each is built
    # from its own bounds in ews_layers, and each is banded the same way (_classes counts how
    # many bounds a pixel is at or above, and masks anything under the first), so the bands can
    # be written out of the same lists the image is drawn from rather than copied by hand.
    if key == "ecmwf_runoff":
        return ranges(ews.RUNOFF_BOUNDS, ews.RUNOFF_COLORS)
    if key == "ecmwf_soil_moisture":
        return ranges(ews.SOIL_BOUNDS, ews.SOIL_COLORS)
    if key == "ecmwf_cape":
        return list(zip(ews.CAPE_COLORS, ews.CAPE_LABELS))
    if key == "ecmwf_min_temp":
        # Cold runs DOWNWARDS, and the layer is banded on the negated temperature so that
        # _classes can count upwards (ews_layers.build_cold). Written back out in the
        # temperatures a reader sees: coldest band last, and the first band masked off above
        # +4 °C, which is where the layer starts.
        b = ews.COLD_BOUNDS                               # 4, 0, -5, -10, -15 downwards
        out = [(ews.COLD_COLORS[k], f"{b[k + 1]:g} to {b[k]:g} {unit}") for k in range(len(b) - 1)]
        out.append((ews.COLD_COLORS[len(b) - 1], f"{b[-1]:g} {unit} or below"))
        return out
    if key == "ecmwf_temp_2m":
        # _all_classes, not _classes: class 0 is everything below the first bound, so the
        # palette carries one more colour than there are bounds.
        b, cols = ews.TEMP_BOUNDS, ews.TEMP_COLORS
        out = [(cols[0], f"below {b[0]:g} {unit}")]
        out += [(cols[k + 1], f"{b[k]:g}–{b[k + 1]:g} {unit}") for k in range(len(b) - 1)]
        out.append((cols[len(b)], f"{b[-1]:g} {unit} or more"))
        return out
    return []


def _font(size, bold=False):
    from PIL import ImageFont
    for name in (("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "arial.ttf", "DejaVuSans.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _hex(c):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


_RELIEF = {"arr": None}
RELIEF_RES = 0.015


def _relief():
    """Hill shading (0-255) of the district window on a 0.015° grid from SRTM 90 m, rendered once."""
    if _RELIEF["arr"] is not None:
        return _RELIEF["arr"]
    path = os.path.join(_root(), "_snap_relief_v1.npy")
    if os.path.exists(path):
        _RELIEF["arr"] = np.load(path)
        return _RELIEF["arr"]
    from . import ews_layers
    ee = ews_layers._ee()
    w = int(round((_WIN["east"] - _WIN["west"]) / RELIEF_RES))
    h = int(round((_WIN["north"] - _WIN["south"]) / RELIEF_RES))
    tr = [RELIEF_RES, 0, _WIN["west"], 0, -RELIEF_RES, _WIN["north"]]
    dem = ee.Image("CGIAR/SRTM90_V4").select("elevation").unmask(0)
    dem = dem.reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(crs="EPSG:4326", crsTransform=tr)
    shade = ee.Terrain.hillshade(dem.multiply(3), 315, 40)       # vertical exaggeration x3 for a 1.6 km grid
    arr = _compute_pixels(ee, {"expression": shade, "fileFormat": "NUMPY_NDARRAY",
                                 "grid": {"dimensions": {"width": w, "height": h},
                                          "affineTransform": {"scaleX": RELIEF_RES, "shearX": 0, "translateX": _WIN["west"],
                                                              "shearY": 0, "scaleY": -RELIEF_RES, "translateY": _WIN["north"]},
                                          "crsCode": "EPSG:4326"}}, "the hillshade relief")
    arr = np.asarray(arr[arr.dtype.names[0]] if arr.dtype.names else arr, np.uint8).reshape(h, w)
    np.save(path, arr)
    _RELIEF["arr"] = arr
    return arr


def _xy(lon, lat, top, H, box=None):
    west, east, south, north = box or (_WIN["west"], _WIN["east"], _WIN["south"], _WIN["north"])
    my0, my1 = _merc(north), _merc(south)
    return (np.asarray(lon) - west) / (east - west) * SNAP_W, top + (my0 - _merc(np.asarray(lat))) / (my0 - my1) * H


# Two palettes for the same map. The light one is NCOP's own, and is what every layer in the
# sidebar uses. The dark one exists for the Weekly Weather Watch, whose sheet is a navy
# bulletin that a white panel sits badly on. Its values are READ FROM the Stadia Alidade
# Smooth Dark style the board already offers as a basemap (tiles.stadiamaps.com/styles/
# alidade_smooth_dark.json, fetched 21 Dec 2026: background hsl(0,0%,20%), water #222,
# boundaries hsla(353,34%,80%,30%), place labels #9aa2ac on a #333 halo) rather than invented,
# so the printed panel and the screen basemap are the same map in the same colours. The style
# itself is not used: it is a browser vector style needing an API key and a GL renderer, and
# NCOP already holds the relief, the boundaries and the labels it draws from.
SNAP_PALETTE = {
    "light": {"land_in": (247, 244, 236), "land_out": (226, 231, 238),
              "shade_in": (0.55, 0.6), "shade_out": (0.75, 0.35),
              "edges": (((120, 130, 145), 0.4), ((40, 50, 65), 0.8), ((20, 28, 40), 1.0)),
              "ink": (20, 28, 40), "halo": (255, 255, 255), "prov": (60, 70, 85),
              "dist": (92, 101, 115), "road": (95, 104, 118),
              "alpha_in": 0.86, "alpha_out": 0.4, "panel": (255, 255, 255)},
    "dark":  {"land_in": (58, 58, 58), "land_out": (38, 38, 38),
              "shade_in": (0.62, 0.75), "shade_out": (0.8, 0.3),
              "edges": (((101, 91, 93), 0.55), ((150, 136, 139), 0.9), ((205, 190, 193), 1.0)),
              "ink": (208, 213, 219), "halo": (34, 34, 34), "prov": (196, 204, 214),
              "dist": (154, 162, 172), "road": (120, 126, 134),
              "alpha_in": 0.92, "alpha_out": 0.45, "panel": (51, 51, 51)},
}


# The PMD WRF sub-daily precipitation fields, as /api/pmd/monitor/predictions/ publishes them.
# They are the only sub-daily rain RASTER NCOP has: ECMWF's open precipitation field is one
# frame a day, so an hour sheet drawn from it can only ever show whole days. These are hourly
# steps of a rolling accumulation, which is what lets a 24-hour sheet show four six-hour maps.
PMD_PRED_DIR = "pmd_predictions"
PMD_PRED_ELEMENTS = {"hourtpe": 3, "sixtpe": 6, "twelvetpe": 12, "daytpe": 24}   # accumulation, hours
_PMD_STAMP = re.compile(r"^\d{14}_\d{14}$")


def snapshot_pmd_png(element, stamp, bare=True, dark=False, dlabels=False):
    """One PMD WRF precipitation frame, rendered as a Weekly Watch panel.

    `stamp` is the frame's "<run>_<validtime>" pair, exactly as the predictions API names the
    file it already wrote. Nothing here downloads or renders a forecast: the PNG and its meta
    sidecar were written by PmdMonitorPredictionsAPIView, and this reads them off disk.

    The element and the stamp are both validated against a fixed pattern before they touch a
    path, because they arrive from a query string and `..` in either would otherwise walk out
    of the media directory.
    """
    if element not in PMD_PRED_ELEMENTS:
        raise KeyError(element)
    if not _PMD_STAMP.match(stamp or ""):
        raise ValueError("bad frame stamp")
    base = os.path.join(settings.MEDIA_ROOT, PMD_PRED_DIR, f"{element}_{stamp}")
    png, meta = f"{base}.png", f"{base}.json"
    if not (os.path.exists(png) and os.path.exists(meta)):
        raise FileNotFoundError(f"{element} {stamp} has not been rendered")
    with open(meta, encoding="utf-8") as fh:
        m = json.load(fh)
    return snapshot_png(None, 0, bare=bare, dark=dark, dlabels=dlabels, ext={
        "src": png, "coordinates": m["coordinates"],
        "folder": os.path.join(_root(), "snapshots", f"pmd_{element}"),
        "stem": f"{element}_{stamp}"})


def snapshot_png(key, index, bare=False, dark=False, dlabels=False, ext=None, box=None):
    """PNG of frame `index` of an ECMWF layer: shaded relief, the frame, boundaries, roads, cities,
    passes, title, legend (with units), scale bar and north arrow.

    `ext` renders a frame that is NOT an ECMWF layer - a PMD WRF precipitation step, via
    snapshot_pmd_png - from {src, coordinates, folder, stem}. Everything drawn AROUND the frame
    is identical, which is the point: two panels from two models have to sit on one sheet and
    differ only in the weather they show. An external frame is always bare, carries no road
    impacts (those are scored against ECMWF lanes) and prunes nothing, because its folder holds
    one model's frames and the ECMWF prune does not know about them.

    `bare` drops the navy title band and the whole legend block, leaving the map and the things
    drawn ON it - roads, place names, scale bar, north arrow. That is what a multi-panel sheet
    needs: the Weekly Weather Watch puts six of these in one grid, where six copies of the same
    legend would be six illegible duplicates of a legend the sheet prints once underneath.

    `dark` renders in the Alidade Smooth Dark palette (SNAP_PALETTE) instead of NCOP's light
    one, so a panel printed on the Watch's navy sheet reads as part of the sheet.

    `dlabels` adds DISTRICT names beneath the province names. All 163 will not fit on one
    1100 px map, so they are placed largest-district-first and any name whose box would touch
    something already on the map is left off: the map says fewer names legibly rather than
    more names on top of each other.

    `box` is (west, east, south, north) and frames the map on part of the country instead of
    all of it. It is a RE-RENDER, not a crop: the grid is rebuilt for that window at the same
    1100 px width, so a province comes out at four or five times the detail a crop of the
    national map would have, and the district names, roads and scale bar are drawn to the new
    frame rather than scaled up with it. A boxed render keeps its own cache folder, because
    the prune in a folder deletes everything that is not a current frame, and a national
    render must not be able to delete the alert sheet's province maps.
    """
    from PIL import Image, ImageDraw
    from . import ews_layers as ews
    if ext is None:
        if key not in ECMWF:
            raise KeyError(key)
        layer = ews.get(key)
        frames = layer.get("frames") or []
        if not 0 <= index < len(frames):
            raise IndexError(index)
        f = frames[index]
        rel = f["url"][len(settings.MEDIA_URL):] if f["url"].startswith(settings.MEDIA_URL) else f["url"].lstrip("/")
        src_path = os.path.join(settings.MEDIA_ROOT, *rel.split("/"))
        folder = os.path.join(_root(), "snapshots", key, *( [_box_token(box)] if box else []))
        stem = os.path.splitext(os.path.basename(src_path))[0]
    else:
        bare, layer, frames, f = True, {"coordinates": ext["coordinates"]}, [], {}
        src_path, folder, stem = ext["src"], ext["folder"], ext["stem"]
    os.makedirs(folder, exist_ok=True)
    # What the prune may keep. An ECMWF folder is pruned against the layer's live frame list;
    # an external folder has no such list, so it is pruned against the RUN its frames came from
    # - "sixtpe_20261221000000_" - which drops yesterday's run and keeps today's whole series.
    # Without this the prune would see an empty frame list and delete every panel but the one
    # it had just written, so each export would re-render all of them.
    keep_prefix = None if ext is None else "_".join(stem.split("_")[:2]) + "_"
    road_layer = None
    if ext is None and key in ROAD_SPECS:
        hit = _cache.get(key)
        doc = hit[1] if hit else None
        if doc and doc.get("_road_levels") and len(doc["_road_levels"]) >= len(frames) and \
                doc["frames"][index]["key"] == re.sub(r"[^0-9A-Za-z]", "", f.get("time") or f["date"]):
            road_layer = doc["_road_levels"][index]
    suffix = _snap_suffix(road_layer is not None, bare, dark, dlabels)
    out_path = os.path.join(folder, f"{stem}_v{SNAP_VERSION}{suffix}.png")
    if os.path.exists(out_path):
        with open(out_path, "rb") as fh:
            return fh.read()

    g = _snap_grid(box)
    H = g["H"]
    (w, n), (e, _), (_, s_) = layer["coordinates"][0], layer["coordinates"][1], layer["coordinates"][2]
    with Image.open(src_path) as im:
        frame = np.asarray(im.convert("RGBA"))
    H0, W0 = frame.shape[:2]
    sx = np.clip(((g["LON"] - w) / (e - w) * W0).astype(int), 0, W0 - 1)
    sy = np.clip(((_merc(n) - _merc(g["LAT"])) / (_merc(n) - _merc(s_)) * H0).astype(int), 0, H0 - 1)
    px = frame[sy, sx].astype(np.float32)
    covered = (g["LON"] >= w) & (g["LON"] <= e) & (g["LAT"] >= s_) & (g["LAT"] <= n)
    px[~covered, 3] = 0
    inside = g["inside"][..., None]
    try:
        rel_arr = _relief()
        rr = np.clip(((_WIN["north"] - g["LAT"]) / RELIEF_RES).astype(int), 0, rel_arr.shape[0] - 1)
        rc = np.clip(((g["LON"] - _WIN["west"]) / RELIEF_RES).astype(int), 0, rel_arr.shape[1] - 1)
        shade = rel_arr[rr, rc].astype(np.float32)[..., None] / 255.0
    except Exception:
        log.warning("snapshot relief unavailable", exc_info=True)
        shade = np.full(g["LON"].shape + (1,), 0.7, np.float32)
    PAL = SNAP_PALETTE["dark" if dark else "light"]
    land_in = np.array(PAL["land_in"], np.float32)
    land_out = np.array(PAL["land_out"], np.float32)
    (si0, si1), (so0, so1) = PAL["shade_in"], PAL["shade_out"]
    shade_k = np.where(inside, si0 + si1 * shade, so0 + so1 * shade)   # stronger relief inside Pakistan
    base = np.where(inside, land_in, land_out) * np.clip(shade_k, 0, 1.1)
    a = px[..., 3:4] / 255.0 * np.where(inside, PAL["alpha_in"], PAL["alpha_out"])
    rgb = base * (1 - a) + px[..., :3] * a
    for mask, (col, k) in zip((g["dedge"], g["pedge"], g["nedge"]), PAL["edges"]):
        rgb[mask] = rgb[mask] * (1 - k) + np.array(col, np.float32) * k
    mapimg = Image.fromarray(rgb.clip(0, 255).astype(np.uint8), "RGB")

    legend = [] if ext is not None else _snap_legend(key)
    per_row = 6
    title_h = 0 if bare else 64
    leg_rows = (len(legend) + per_row - 1) // per_row
    leg_h = 0 if bare else 40 + 22 * leg_rows + (64 if road_layer is not None else 0) + 26
    canvas = Image.new("RGB", (SNAP_W, title_h + H + leg_h), PAL["panel"])
    canvas.paste(mapimg, (0, title_h))
    d = ImageDraw.Draw(canvas)
    # Title band.
    if not bare:
        d.rectangle([0, 0, SNAP_W, title_h], fill=(11, 46, 89))
    # Only the title band uses these, and only an ECMWF frame has a layer to read them from -
    # an external frame carries no `date`, no `time` and no entry in ews.LAYERS, and is always
    # bare. Computing them unconditionally is what made the first PMD panel raise KeyError.
    title = unit = when_txt = ""
    if not bare:
        when = f.get("time")
        if when:
            dt = datetime.fromisoformat(when)
            pk = dt + timedelta(hours=5)
            when_txt = f"{pk:%A %d %B %Y}, {pk:%I %p} Pakistan time".replace(" 0", " ")
        else:
            when_txt = datetime.fromisoformat(f["date"]).strftime("%A %d %B %Y")
        title, unit = SNAP_TITLES.get(key, (ews.LAYERS[key]["label"], ""))
        d.text((14, 8), title, font=_font(22, True), fill=(255, 255, 255))
        d.text((14, 38), when_txt, font=_font(15), fill=(205, 222, 242))
        src_txt = f"Forecast: {layer.get('source') or 'ECMWF IFS'}"
        d.text((SNAP_W - 14 - d.textlength(src_txt, font=_font(11)), 42), src_txt,
               font=_font(11), fill=(169, 200, 234))
    # Roads: thin grey network on every map; coloured by impact where the layer has road impacts.
    P = road_points()
    if P is not None:
        rx, ry = _xy(P["lon"], P["lat"], title_h, H, box)
        if road_layer is not None:
            lv, adv = road_layer
            order = np.argsort(lv, kind="stable")
            for k2 in order:
                col = (90, 98, 110) if lv[k2] == 0 else _hex(ROAD_COLORS[int(lv[k2])])
                r = 0.9 if lv[k2] == 0 else 2.0
                d.ellipse([rx[k2] - r, ry[k2] - r, rx[k2] + r, ry[k2] + r], fill=col)
            _advisory_markers(d, key, P, adv, rx, ry)
        else:
            for k2 in range(0, len(rx), 2):
                d.point((rx[k2], ry[k2]), fill=PAL["road"])
    # Province names, cities, passes. `taken` collects the box every label occupies, so the
    # district names added last can be placed only where nothing is already written.
    taken = []
    for name, x, y in g["labels"]:
        tw = d.textlength(name.upper(), font=_font(12, True))
        d.text((x - tw / 2, title_h + y - 7), name.upper(), font=_font(12, True),
               fill=PAL["prov"], stroke_width=3, stroke_fill=PAL["halo"])
        taken.append((x - tw / 2 - 2, title_h + y - 9, x + tw / 2 + 2, title_h + y + 9))
    cx, cy = _xy([c[1] for c in SNAP_CITIES], [c[2] for c in SNAP_CITIES], title_h, H, box)
    for (name, _, _), x, y in zip(SNAP_CITIES, cx, cy):
        d.ellipse([x - 3.5, y - 3.5, x + 3.5, y + 3.5], fill=PAL["halo"], outline=PAL["ink"], width=2)
        d.text((x + 6, y - 8), name, font=_font(12, True), fill=PAL["ink"],
               stroke_width=2, stroke_fill=PAL["halo"])
        taken.append((x - 5, y - 10, x + 8 + d.textlength(name, font=_font(12, True)), y + 10))
    qx, qy = _xy([p_[1] for p_ in SNAP_PASSES], [p_[2] for p_ in SNAP_PASSES], title_h, H, box)
    for (name, _, _, elev_m), x, y in zip(SNAP_PASSES, qx, qy):
        d.polygon([(x, y - 6), (x - 6, y + 5), (x + 6, y + 5)], fill=PAL["ink"], outline=PAL["halo"])
        lab = f"{name} ({elev_m:,} m)"
        d.text((x + 8, y - 6), lab, font=_font(11), fill=PAL["ink"], stroke_width=2, stroke_fill=PAL["halo"])
        taken.append((x - 7, y - 8, x + 10 + d.textlength(lab, font=_font(11)), y + 8))
    # Scale bar (at 30° N) and north arrow.
    w_deg = (box[1] - box[0]) if box else (_WIN["east"] - _WIN["west"])
    km_per_px = w_deg * 111.32 * np.cos(np.radians(30)) / SNAP_W
    # The bar is a round number of kilometres that takes between a sixth and a third of the
    # map. A fixed 200 km bar spans the whole width of a one-province frame and reads as a
    # border; a bar chosen from the view always looks like a scale bar.
    full_km = km_per_px * SNAP_W
    bar_km = next((v for v in (10, 20, 25, 50, 100, 150, 200, 250, 300, 500) if v >= full_km / 5), 500)
    bar_px = bar_km / km_per_px
    bx, by = 18, title_h + H - 26
    d.rectangle([bx - 6, by - 18, bx + bar_px + 46, by + 10], fill=PAL["halo"])
    d.rectangle([bx, by, bx + bar_px / 2, by + 5], fill=PAL["ink"])
    d.rectangle([bx + bar_px / 2, by, bx + bar_px, by + 5], fill=PAL["halo"], outline=PAL["ink"])
    d.text((bx, by - 16), "0", font=_font(11), fill=PAL["ink"])
    d.text((bx + bar_px / 2 - 10, by - 16), f"{bar_km // 2}", font=_font(11), fill=PAL["ink"])
    d.text((bx + bar_px - 10, by - 16), f"{bar_km} km", font=_font(11), fill=PAL["ink"])
    taken.append((bx - 8, by - 20, bx + bar_px + 48, by + 12))
    ax, ay = SNAP_W - 34, title_h + 18
    d.polygon([(ax, ay), (ax - 9, ay + 24), (ax, ay + 18), (ax + 9, ay + 24)], fill=PAL["ink"])
    d.text((ax - 5, ay + 26), "N", font=_font(13, True), fill=PAL["ink"])
    taken.append((ax - 12, ay - 2, ax + 12, ay + 42))
    if dlabels:
        _district_labels(d, taken, title_h, H, PAL, view=box)
    # Legend. A bare panel has none: the sheet that embeds it prints one legend for all of them.
    y0 = title_h + H + 10
    if bare:
        return _snap_encode(canvas, key, road_layer, out_path, folder, frames, keep_prefix)
    d.text((14, y0), f"{title}{f' ({unit})' if unit else ''}", font=_font(13, True), fill=(20, 28, 40))
    cw = (SNAP_W - 28) / per_row
    for k2, (col, lab) in enumerate(legend):
        x, y = 14 + (k2 % per_row) * cw, y0 + 22 + (k2 // per_row) * 22
        d.rounded_rectangle([x, y + 2, x + 22, y + 15], radius=3, fill=_hex(col), outline=(160, 170, 185))
        d.text((x + 28, y), lab, font=_font(12), fill=(51, 65, 85))
    yr = y0 + 22 + leg_rows * 22 + 6
    if road_layer is not None:
        rs = ROAD_SPECS[key]
        d.text((14, yr), "National roads — what the forecast does to them", font=_font(13, True), fill=(20, 28, 40))
        x = 14
        for k2, lab in enumerate(rs["labels"]):
            d.line([x, yr + 30, x + 22, yr + 30], fill=_hex(ROAD_COLORS[k2]) if k2 else (90, 98, 110), width=5)
            d.text((x + 28, yr + 22), lab, font=_font(12), fill=(51, 65, 85))
            x += 40 + d.textlength(lab, font=_font(12))
        mk = {"ecmwf_total_precip": "landslide chance on the road", "ecmwf_snowfall": "snow-slide (avalanche) chance on the road"}.get(key)
        if mk:
            x = 14
            for a_, word in ((2, "high"), (1, "possible")):
                _marker(d, key, x + 7, yr + 50, a_)
                d.text((x + 18, yr + 42), f"{mk}: {word}", font=_font(12), fill=(51, 65, 85))
                x += 40 + d.textlength(f"{mk}: {word}", font=_font(12))
        yr += 64
    elif P is not None:
        d.text((14, yr), "Grey dotted lines: national highways and motorways", font=_font(11), fill=(100, 110, 125))
    d.text((14, yr + 4 if road_layer is None and P is None else yr + 4), "", font=_font(11))
    foot = "Map: NCOP · boundaries: NCOP district layer · relief: SRTM · roads: NHA (GCOP)"
    d.text((SNAP_W - 14 - d.textlength(foot, font=_font(10)), canvas.height - 18), foot, font=_font(10), fill=(140, 150, 165))
    return _snap_encode(canvas, key, road_layer, out_path, folder, frames, keep_prefix)


# The cached variants of one frame. Written in ONE place and read by both the cache key and
# the prune, because the two drifting apart is silent and expensive: a suffix the prune does
# not know about is deleted by the next ordinary render, so the variant is never cached and
# is rebuilt from scratch every time it is asked for. That is exactly what happened when the
# dark Weekly Watch panels were added against a hardcoded list (21 Dec 2026): all six were
# deleted on the next map snapshot and cost 5.6 s each on every export instead of 0.4 s.
_SNAP_VARIANTS = ("_roads", "_bare", "_dark", "_dl")


def _snap_suffix(roads, bare, dark, dlabels):
    """The cache suffix for one combination of variants, in a fixed order."""
    on = (roads, bare, dark, dlabels)
    return "".join(v for v, want in zip(_SNAP_VARIANTS, on) if want)


def _snap_all_suffixes():
    """Every suffix _snap_suffix can produce, so the prune keeps all of them."""
    out = [""]
    for v in _SNAP_VARIANTS:
        out += [s + v for s in out]
    return sorted(set(out))


def _snap_encode(canvas, key, road_layer, out_path, folder, frames, keep_prefix=None):
    """Quantise, write and prune. Shared by the full snapshot and the bare one so the two can
    never drift apart on caching - and so the prune keeps EVERY variant of every live frame
    rather than deleting whichever one it was not asked for."""
    from PIL import Image
    buf = io.BytesIO()
    canvas.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(buf, "PNG", optimize=True)
    data = buf.getvalue()
    if key in ROAD_SPECS and road_layer is None:
        return data                                   # roads not ready yet: serve, but do not cache without them
    tmp = f"{out_path}.tmp{uuid.uuid4().hex[:6]}"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, out_path)
    keep = {os.path.basename(out_path)} | {f"{os.path.splitext(os.path.basename(x['url']))[0]}_v{SNAP_VERSION}{sfx}.png"
                                           for x in frames
                                           for sfx in _snap_all_suffixes()}
    for old in os.listdir(folder):                   # drop frames of superseded runs
        if keep_prefix is not None and old.startswith(keep_prefix):
            continue                                 # same run: every step of it is still wanted
        if old.endswith(".png") and old not in keep:
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    return data


# District names sit BELOW the cities and the provinces in the hierarchy, so they are drawn
# smaller than both (cities and province names are 12 px here).
#
# They cannot be sized to be readable at the Weekly Watch's printed panel size, and nothing on
# these maps is. A Watch panel is about 53.6 mm wide for SNAP_W px, so one pixel prints at
# roughly 0.049 mm: the existing 12 px city labels print at 0.58 mm, which is already a smudge
# on paper and is read by zooming the PDF, which is how these sheets are actually used.
# MEASURED 21 Dec 2026, names placed without overlapping anything, against printed height:
#
#     font 10 px -> 0.49 mm, 122 of 163     font 28 px -> 1.36 mm, 45 of 163
#     font 16 px -> 0.78 mm,  88 of 163     font 34 px -> 1.66 mm, 38 of 163
#     font 22 px -> 1.07 mm,  63 of 163     font 40 px -> 1.95 mm, 28 of 163
#
# So six maps of Pakistan on one 297 x 142 mm sheet cannot carry more than about 38 district
# names that are legible WITHOUT zooming - a property of the paper, not of this code - and at
# that size they tower over the cities and provinces and bury the rain they are meant to sit
# beside (tried, 21 Dec 2026, and rejected on looking at it). 11 px keeps the hierarchy
# intact and labels 110 of the 163. Readable-at-print district names need a bigger panel,
# which is a decision about the sheet rather than about the map.
DLABEL_PX = 11


def _district_labels(draw, taken, title_h, H, P, font_px=DLABEL_PX, view=None):
    """District names, as many as will fit without touching anything already on the map.

    All 163 will not fit - the small districts of central Punjab are a few pixels across - so
    this is a placement problem, not a drawing one. The rule is the ordinary cartographic one:
    work from the largest district down, and drop any name whose box would overlap a name
    already placed (the province names, the cities, the passes, the scale bar and the north
    arrow are all in `taken` by the time this runs). A name that does not fit is left off
    rather than overprinted, because two names on top of each other identify neither district.

    Largest-first is deliberate: a big district has the room for its name and is what a reader
    orients by, and dropping it to squeeze in three small ones makes the map harder to read,
    not easier. The cities are labelled separately and are the primary anchors.
    """
    R = raster()
    counts = R.get("counts")
    if counts is None:
        return 0
    # 11 px is the size measured for the NATIONAL frame, where 163 names compete for 1100 px.
    # A one-province frame is the same 1100 px over a quarter of the ground, so the names can
    # grow with it - otherwise the alert sheet prints a map with four times the room and the
    # same unreadable 11 px labels. Capped at double: past that the names start colliding
    # again and the placement rule simply drops more of them.
    if view:
        font_px = int(round(font_px * min(2.0, max(1.0, ((_WIN["east"] - _WIN["west"]) / (view[1] - view[0])) ** 0.5))))
    order = sorted(range(len(R["meta"])), key=lambda i: -int(counts[i]))
    font = _font(font_px)
    placed = 0
    for i in order:
        m = R["meta"][i]
        cen = m.get("centroid")
        if not cen:
            continue
        x, y = _xy([cen[0]], [cen[1]], title_h, H, view)
        x, y = float(x[0]), float(y[0])
        name = m["name"]
        w = draw.textlength(name, font=font)
        box = (x - w / 2 - 2, y - font_px / 2 - 2, x + w / 2 + 2, y + font_px / 2 + 2)
        if box[0] < 2 or box[2] > SNAP_W - 2 or box[1] < title_h + 2 or box[3] > title_h + H - 2:
            continue
        if any(box[0] < t[2] and t[0] < box[2] and box[1] < t[3] and t[1] < box[3] for t in taken):
            continue
        draw.text((box[0] + 2, box[1] + 2), name, font=font, fill=P["dist"],
                  stroke_width=2, stroke_fill=P["halo"])
        taken.append(box)
        placed += 1
    return placed


def _advisory_markers(d, key, P, adv, rx, ry):
    """▲ landslide / ◆ avalanche markers, one per ~16 px cell and road, worst advisory wins."""
    if key not in ("ecmwf_total_precip", "ecmwf_snowfall"):
        return
    best = {}
    for k2 in np.nonzero(adv >= 1)[0]:
        c = (int(P["road"][k2]), int(rx[k2] // 16), int(ry[k2] // 16))
        if best.get(c, (0,))[0] < adv[k2]:
            best[c] = (int(adv[k2]), rx[k2], ry[k2])
    for a_, x, y in best.values():
        _marker(d, key, x, y, a_)


def _marker(d, key, x, y, a_):
    """Triangle (landslide, rain) or diamond (snow slide, snow); dark red = high chance, orange = possible."""
    col = (127, 29, 29) if a_ == 2 else (234, 88, 12)
    pts = [(x, y - 7), (x - 6.5, y + 5), (x + 6.5, y + 5)] if key == "ecmwf_total_precip" else [(x, y - 7), (x + 6, y), (x, y + 7), (x - 6, y)]
    d.polygon(pts, fill=col, outline=(255, 255, 255))


# ------------------------------------------------ extra report maps (roads, landslide, snow slide)
# Drawn once and cached: the road map per forecast run (worst level each road point reaches over
# the whole forecast), the two susceptibility maps until the road points are rebuilt.
EXTRA_MAPS = {
    "ecmwf_snowfall": ["roads", "snowcover", "avalanche_area", "avalanche", "landslide_area", "landslide"],
    "ecmwf_total_precip": ["roads", "landslide_area", "landslide"],
    "ecmwf_precip_type": ["roads", "avalanche"],
}
AREA_MAPS = ("landslide_area", "avalanche_area", "snowcover")
NORTH_BOX = (70.6, 77.9, 33.3, 37.2)                 # Gilgit-Baltistan, upper KP, AJK
SUS_COLORS = ["#c4cad3", "#86c98a", "#f2c12e", "#d7301f"]
SUS_LABELS = ["Not rated", "Low", "Medium", "High"]
AV_LABELS = ["Not snow-slide ground", "Low", "Medium", "High"]
ROAD_MAP_TITLES = {
    "ecmwf_snowfall": "Roads blocked or slowed by snow",
    "ecmwf_total_precip": "Roads hit by heavy rain, floods and landslides",
    "ecmwf_precip_type": "Roads with snow, slush or ice",
}


def _base_map(box, title, subtitle):
    """Canvas with title band, shaded relief, district / province / national borders. Returns (canvas, draw, top, grid)."""
    from PIL import Image, ImageDraw
    g = _snap_grid(box)
    H = g["H"]
    inside = g["inside"][..., None]
    try:
        rel_arr = _relief()
        rr = np.clip(((_WIN["north"] - g["LAT"]) / RELIEF_RES).astype(int), 0, rel_arr.shape[0] - 1)
        rc = np.clip(((g["LON"] - _WIN["west"]) / RELIEF_RES).astype(int), 0, rel_arr.shape[1] - 1)
        shade = rel_arr[rr, rc].astype(np.float32)[..., None] / 255.0
    except Exception:
        shade = np.full(g["LON"].shape + (1,), 0.7, np.float32)
    base = np.where(inside, np.array([247, 244, 236], np.float32), np.array([226, 231, 238], np.float32))
    rgb = base * np.clip(np.where(inside, 0.55 + 0.6 * shade, 0.75 + 0.35 * shade), 0, 1.1)
    for mask, col, k in ((g["dedge"], (120, 130, 145), 0.4), (g["pedge"], (40, 50, 65), 0.8), (g["nedge"], (20, 28, 40), 1.0)):
        rgb[mask] = rgb[mask] * (1 - k) + np.array(col, np.float32) * k
    title_h = 64
    canvas = Image.new("RGB", (SNAP_W, title_h + H + 150), (255, 255, 255))
    canvas.paste(Image.fromarray(rgb.clip(0, 255).astype(np.uint8), "RGB"), (0, title_h))
    d = ImageDraw.Draw(canvas)
    d.rectangle([0, 0, SNAP_W, title_h], fill=(11, 46, 89))
    d.text((14, 8), title, font=_font(22, True), fill=(255, 255, 255))
    d.text((14, 38), subtitle, font=_font(14), fill=(205, 222, 242))
    return canvas, d, title_h, g


def _places(d, g, top, box):
    H = g["H"]
    for name, x, y in g["labels"]:
        if 20 < x < SNAP_W - 20 and 10 < y < H - 10:
            tw = d.textlength(name.upper(), font=_font(12, True))
            d.text((x - tw / 2, top + y - 7), name.upper(), font=_font(12, True), fill=(60, 70, 85), stroke_width=3, stroke_fill=(255, 255, 255))
    west, east, south, north = box
    for name, lon, lat in SNAP_CITIES:
        if west < lon < east and south < lat < north:
            (x,), (y,) = _xy([lon], [lat], top, H, box)
            d.ellipse([x - 3.5, y - 3.5, x + 3.5, y + 3.5], fill=(255, 255, 255), outline=(20, 28, 40), width=2)
            d.text((x + 6, y - 8), name, font=_font(12, True), fill=(20, 28, 40), stroke_width=2, stroke_fill=(255, 255, 255))
    for name, lon, lat, elev_m in SNAP_PASSES:
        if west < lon < east and south < lat < north:
            (x,), (y,) = _xy([lon], [lat], top, H, box)
            d.polygon([(x, y - 6), (x - 6, y + 5), (x + 6, y + 5)], fill=(20, 28, 40), outline=(255, 255, 255))
            d.text((x + 8, y - 6), f"{name} ({elev_m:,} m)", font=_font(11), fill=(20, 28, 40), stroke_width=2, stroke_fill=(255, 255, 255))
    # scale bar at the map's mid latitude, north arrow
    km_per_px = (east - west) * 111.32 * np.cos(np.radians((south + north) / 2)) / SNAP_W
    step = 100 if km_per_px > 0.6 else 50
    bar_px = 2 * step / km_per_px
    bx, by = 18, top + H - 26
    d.rectangle([bx - 6, by - 18, bx + bar_px + 46, by + 10], fill=(255, 255, 255))
    d.rectangle([bx, by, bx + bar_px / 2, by + 5], fill=(20, 28, 40))
    d.rectangle([bx + bar_px / 2, by, bx + bar_px, by + 5], fill=(255, 255, 255), outline=(20, 28, 40))
    d.text((bx, by - 16), "0", font=_font(11), fill=(20, 28, 40))
    d.text((bx + bar_px / 2 - 10, by - 16), f"{step}", font=_font(11), fill=(20, 28, 40))
    d.text((bx + bar_px - 10, by - 16), f"{2 * step} km", font=_font(11), fill=(20, 28, 40))
    ax, ay = SNAP_W - 34, top + 18
    d.polygon([(ax, ay), (ax - 9, ay + 24), (ax, ay + 18), (ax + 9, ay + 24)], fill=(20, 28, 40))
    d.text((ax - 5, ay + 26), "N", font=_font(13, True), fill=(20, 28, 40))


def _draw_road_classes(d, P, cls, colors, top, H, box, radius=2.4):
    rx, ry = _xy(P["lon"], P["lat"], top, H, box)
    west, east, south, north = box
    keep = (P["lon"] > west) & (P["lon"] < east) & (P["lat"] > south) & (P["lat"] < north)
    for k in np.argsort(cls, kind="stable"):
        if not keep[k]:
            continue
        c = int(cls[k])
        r = 1.0 if c == 0 else radius
        d.ellipse([rx[k] - r, ry[k] - r, rx[k] + r, ry[k] + r], fill=_hex(colors[c]) if c else (95, 104, 118))
    return rx, ry


def _legend_row(d, x, y, items, title):
    d.text((14, y), title, font=_font(13, True), fill=(20, 28, 40))
    for col, lab in items:
        d.line([x, y + 30, x + 22, y + 30], fill=_hex(col), width=6)
        d.text((x + 28, y + 22), lab, font=_font(12), fill=(51, 65, 85))
        x += 44 + d.textlength(lab, font=_font(12))


def extra_map_png(key, name):
    """PNG of one extra report map. Raises KeyError / RuntimeError when not available."""
    from PIL import Image
    if name not in EXTRA_MAPS.get(key, []):
        raise KeyError(name)
    if name in ("landslide_area", "avalanche_area", "snowcover"):
        return area_map_png(key, name)
    P = road_points()
    if P is None:
        raise RuntimeError("road points are being prepared")
    folder = os.path.join(_root(), "maps")
    os.makedirs(folder, exist_ok=True)
    stamp = int(os.path.getmtime(os.path.join(_root(), ROAD_FILE)))
    full = (_WIN["west"], _WIN["east"], _WIN["south"], _WIN["north"])
    if name == "roads":
        hit = _cache.get(key)
        doc = hit[1] if hit else None
        if not doc or not doc.get("_road_levels"):
            raise RuntimeError("road impacts not ready")
        run = re.sub(r"[^0-9]", "", doc.get("run") or "")[:10]
        path = os.path.join(folder, f"{key}_roads_{run}_{stamp}_v{SNAP_VERSION}.png")
        if os.path.exists(path):
            return open(path, "rb").read()
        lv = np.max(np.stack([l_ for l_, _ in doc["_road_levels"]]), axis=0).astype(np.int8)
        adv = np.max(np.stack([a_ for _, a_ in doc["_road_levels"]]), axis=0).astype(np.int8)
        hitpts = lv >= 1
        if hitpts.any():                                  # zoom to the affected roads (with a margin)
            lo, la = P["lon"][hitpts], P["lat"][hitpts]
            w_, e_ = max(full[0], float(lo.min()) - 1.0), min(full[1], float(lo.max()) + 1.0)
            s_, n_ = max(full[2], float(la.min()) - 0.8), min(full[3], float(la.max()) + 0.8)
            if e_ - w_ < 6:
                cx = (w_ + e_) / 2
                w_, e_ = max(full[0], cx - 3), min(full[1], cx + 3)
            if n_ - s_ < 4:
                cy = (s_ + n_) / 2
                s_, n_ = max(full[2], cy - 2), min(full[3], cy + 2)
            box = (round(w_, 2), round(e_, 2), round(s_, 2), round(n_, 2))
        else:
            box = full
        rs = ROAD_SPECS[key]
        canvas, d, top, g = _base_map(box, ROAD_MAP_TITLES[key], "The worst each road gets on any day of this forecast")
        rx, ry = _draw_road_classes(d, P, lv, ROAD_COLORS, top, g["H"], box)
        if key in ("ecmwf_total_precip", "ecmwf_snowfall"):
            _advisory_markers(d, key, P, adv, rx, ry)
        _places(d, g, top, box)
        y0 = top + g["H"] + 10
        _legend_row(d, 14, y0, [(ROAD_COLORS[k] if k else "#5f6876", rs["labels"][k]) for k in range(len(rs["labels"]))], "Road colour = the worst it gets")
        if key in ("ecmwf_total_precip", "ecmwf_snowfall"):
            word = "landslide" if key == "ecmwf_total_precip" else "snow-slide (avalanche)"
            x = 14
            for a_, wd in ((2, "high"), (1, "possible")):
                _marker(d, key, x + 7, y0 + 58, a_)
                d.text((x + 18, y0 + 50), f"{word} chance on the road: {wd}", font=_font(12), fill=(51, 65, 85))
                x += 40 + d.textlength(f"{word} chance on the road: {wd}", font=_font(12))
        src = f"Forecast: {doc.get('source') or 'ECMWF IFS'} · roads: NHA (GCOP), checked every {int(ROAD_STEP_KM * 1000)} m"
    else:
        is_av = name == "avalanche"
        path = os.path.join(folder, f"{name}_{stamp}_v{SNAP_VERSION}.png")
        if os.path.exists(path):
            return open(path, "rb").read()
        box = NORTH_BOX if is_av else full
        cls = P["av_class"] if is_av else P["ls_class"]
        title = "Where snow slides (avalanches) can reach the road" if is_av else "Where landslides can hit the road"
        sub = "Does not change with the weather — shows the slopes next to each road" if not is_av else             "Steep snowy slopes within 1 km of the road — does not change with the weather"
        canvas, d, top, g = _base_map(box, title, sub)
        _draw_road_classes(d, P, cls, SUS_COLORS, top, g["H"], box, radius=2.6 if is_av else 2.2)
        _places(d, g, top, box)
        y0 = top + g["H"] + 10
        _legend_row(d, 14, y0, [(SUS_COLORS[k] if k else "#5f6876", (AV_LABELS if is_av else SUS_LABELS)[k]) for k in range(4)],
                    "Road colour = how easily the slopes next to it slide")
        src = ("Snow-slide ground: NCOP avalanche model (studied areas) and NCOP's rules on SRTM terrain (steep 25-50° slopes over 2,500 m within 1 km)"
               if is_av else "Landslide rating: NCOP landslide model (studied areas), NCOP village landslide rating (gcop:settlements), SRTM slope (elsewhere)")
    d.text((14, top + g["H"] + 104), src, font=_font(11), fill=(100, 110, 125))
    foot = "Map: NCOP · relief: SRTM · boundaries: NCOP district layer"
    d.text((SNAP_W - 14 - d.textlength(foot, font=_font(10)), canvas.height - 18), foot, font=_font(10), fill=(140, 150, 165))
    buf = io.BytesIO()
    canvas.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(buf, "PNG", optimize=True)
    data = buf.getvalue()
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)
    for old in os.listdir(folder):                       # keep only the current files
        if old.endswith(".png") and (old.startswith(f"{key}_roads_") if name == "roads" else old.startswith(f"{name}_")) and old != os.path.basename(path):
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    return data


# ------------------------------------------------ area-wide hazard (not only along roads)
# A 0.015 deg grid (~1.6 km) over the district window, built once from SRTM 90 m in Earth Engine:
#   slope       mean slope of the cell (deg)
#   rel_frac    share of the cell with 25-50 deg slopes (snow-slide release ground)
#   rel_slope   mean slope of that release ground (deg)
#   elev_max    highest ground in the cell (m)
#   aspect      which way the cell faces (deg, from the DEM smoothed over 800 m)
# Landslide-prone ground: slope classes as on the roads (low < 15, medium 15-25, high >= 25 deg),
#   checked against NCOP's own village landslide ratings (gcop:settlements.hi_landslide).
# Snow-slide ground: NCOP's avalanche gates (>= 2,500 m, 25-50 deg release slopes on >= 20 % of the
#   cell) and weights (slope 0.40 x release share, elevation 0.25, north/south aspect 0.20, release
#   share 0.15 in place of curvature, which a 1.6 km cell cannot resolve); classes by natural breaks.
# Forecast part (per run, numpy): rain -> NCOP's landslide trigger (Kashmir curve over 24/48/72 h)
#   with NCOP's decision matrix; snow -> 3-day new-snow load vs the EAWS critical amounts.
# Snow cover: MODIS/061/MOD10A2 8-day maximum snow extent (the newest), refreshed daily, plus the
#   forecast's total new snow.
AREA_RES = 0.015
SNOW_ELEV_BIN_M = 500          # snow-cover area is reported in 500 m height bands ...
SNOW_ELEV_BINS = 17            # ... from 0-500 m up to 8,000 m+ (K2 is 8,611 m)
AREA_LAYERS = {"ecmwf_total_precip", "ecmwf_snowfall", "ecmwf_precip_type"}
_AREA = {"t": None, "cls": None, "vill": None}
_area_lock = threading.Lock()


def _area_shape():
    w = int(round((_WIN["east"] - _WIN["west"]) / AREA_RES))
    h = int(round((_WIN["north"] - _WIN["south"]) / AREA_RES))
    return h, w


def _ee_grid(ee, img, h, w, tile=300):
    """img on the area grid (h x w cells), fetched in tiles so Earth Engine stays within its memory limit."""
    out = np.zeros((h, w), np.float32)
    jobs = [(r0, c0) for r0 in range(0, h, tile) for c0 in range(0, w, tile)]

    def one(job):
        r0, c0 = job
        th, tw = min(tile, h - r0), min(tile, w - c0)
        arr = _compute_pixels(ee, {"expression": img, "fileFormat": "NUMPY_NDARRAY",
                                     "grid": {"dimensions": {"width": tw, "height": th},
                                              "affineTransform": {"scaleX": AREA_RES, "shearX": 0, "translateX": _WIN["west"] + c0 * AREA_RES,
                                                                  "shearY": 0, "scaleY": -AREA_RES, "translateY": _WIN["north"] - r0 * AREA_RES},
                                              "crsCode": "EPSG:4326"}}, "an area tile")
        return r0, c0, np.asarray(arr[arr.dtype.names[0]] if arr.dtype.names else arr, np.float32).reshape(th, tw)

    with ThreadPoolExecutor(4) as ex:
        for r0, c0, a in ex.map(one, jobs):
            out[r0:r0 + a.shape[0], c0:c0 + a.shape[1]] = a
    return out


def area_terrain():
    if _AREA["t"] is not None:
        return _AREA["t"]
    with _area_lock:
        if _AREA["t"] is not None:
            return _AREA["t"]
        path = os.path.join(_root(), "_area_terrain_v1.npz")
        if not os.path.exists(path):
            from . import ews_layers
            ee = ews_layers._ee()
            h, w = _area_shape()
            tr = [AREA_RES, 0, _WIN["west"], 0, -AREA_RES, _WIN["north"]]
            dem = ee.Image("CGIAR/SRTM90_V4").select("elevation")
            slope = ee.Terrain.slope(dem)
            release = slope.gte(25).And(slope.lte(50))

            def agg(img, red):
                return img.reduceResolution(red, maxPixels=1024).reproject(crs="EPSG:4326", crsTransform=tr)
            bands = {
                "slope": agg(slope, ee.Reducer.mean()),
                "rel_frac": agg(release.unmask(0), ee.Reducer.mean()),
                "rel_slope": agg(slope.updateMask(release), ee.Reducer.mean()).unmask(0),
                "elev_max": agg(dem, ee.Reducer.max()),
                "aspect": ee.Terrain.aspect(dem.focalMean(800, "circle", "meters")).reproject(crs="EPSG:4326", crsTransform=tr),
            }
            got = {k: _ee_grid(ee, b.unmask(0), h, w) for k, b in bands.items()}
            tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
            np.savez_compressed(tmp, **got)
            os.replace(tmp, path)
        with np.load(path) as z:
            _AREA["t"] = {k: z[k] for k in z.files}
        return _AREA["t"]


def area_classes():
    """{"ls": int8 (1 low, 2 medium, 3 high), "av": int8 (0 none, 1-3), "inside": bool, "district": int32} on the area grid."""
    if _AREA["cls"] is not None:
        return _AREA["cls"]
    from . import avalanche_model as av
    from . import flood_model
    t = area_terrain()
    sl = t["slope"]
    ls = np.where(sl >= 25, 3, np.where(sl >= 15, 2, 1)).astype(np.int8)
    gate = (t["elev_max"] >= av.AVALANCHE_ELEVATION_GATE_M) & (t["rel_frac"] >= 0.2)
    avc = np.zeros(sl.shape, np.int8)
    if gate.any():
        rs = t["rel_slope"][gate]
        s_score = np.clip(np.where(rs < av.AVALANCHE_SLOPE_PEAK_MIN_DEG,
                                   (rs - av.AVALANCHE_SLOPE_GATE_MIN_DEG) / (av.AVALANCHE_SLOPE_PEAK_MIN_DEG - av.AVALANCHE_SLOPE_GATE_MIN_DEG),
                                   np.where(rs > av.AVALANCHE_SLOPE_PEAK_MAX_DEG,
                                            1 - (rs - av.AVALANCHE_SLOPE_PEAK_MAX_DEG) / (av.AVALANCHE_SLOPE_GATE_MAX_DEG - av.AVALANCHE_SLOPE_PEAK_MAX_DEG), 1.0)), 0, 1)
        share = t["rel_frac"][gate]
        el = t["elev_max"][gate]
        e_score = np.clip((el - el.min()) / max(el.max() - el.min(), 1), 0, 1)
        a_score = np.abs(np.cos(np.radians(t["aspect"][gate])))
        w = av.AVALANCHE_FACTOR_WEIGHTS
        score = w["slope"] * s_score * np.clip(share / 0.5, 0, 1) + w["elevation"] * e_score + w["aspect"] * a_score + w["curvature"] * share
        b = flood_model._local_natural_breaks(score)
        avc[gate] = np.where(score < b[0], 1, np.where(score < b[1], 2, 3))
    h, w_ = sl.shape
    rows, cols = np.mgrid[0:h, 0:w_]
    lon = _WIN["west"] + (cols + 0.5) * AREA_RES
    lat = _WIN["north"] - (rows + 0.5) * AREA_RES
    pix = pixel_of(lon.ravel(), lat.ravel()).reshape(h, w_)
    R = raster()
    district = np.where(pix >= 0, R["d"][np.maximum(pix, 0)], -1).astype(np.int32)
    _AREA["cls"] = {"ls": ls, "av": avc, "inside": district >= 0, "district": district, "lon": lon.astype(np.float32), "lat": lat.astype(np.float32)}
    return _AREA["cls"]


def _villages():
    """NCOP settlements with their landslide rating (hi_landslide 0-4) inside the window: (lon, lat, hi)."""
    if _AREA["vill"] is not None:
        return _AREA["vill"]
    path = os.path.join(_root(), "_villages_v1.npz")
    if not os.path.exists(path) or time.time() - os.path.getmtime(path) > EXPOSURE_MAX_AGE_S:
        xs, ys, hs = [], [], []
        for row in _settlement_rows():
            nums = _NUM.findall(row.get("geom") or "")
            if len(nums) < 2:
                continue
            try:
                hv = int(float(row.get("hi_landslide") or 0))
            except ValueError:
                hv = 0
            xs.append(float(nums[0])); ys.append(float(nums[1])); hs.append(hv)
        tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
        np.savez_compressed(tmp, lon=np.array(xs, np.float32), lat=np.array(ys, np.float32), hi=np.array(hs, np.int8))
        os.replace(tmp, path)
    with np.load(path) as z:
        _AREA["vill"] = (z["lon"], z["lat"], z["hi"])
    return _AREA["vill"]


def landslide_check():
    """How well the landslide-prone ground agrees with NCOP's own village landslide ratings."""
    lon, lat, hi = _villages()
    ls = area_classes()["ls"]
    h, w = ls.shape
    r = np.floor((_WIN["north"] - lat) / AREA_RES).astype(int)
    c = np.floor((lon - _WIN["west"]) / AREA_RES).astype(int)
    ok = (r >= 0) & (r < h) & (c >= 0) & (c < w)
    cls = ls[r[ok], c[ok]]
    hv = hi[ok]
    hiv, nov = hv >= 3, hv == 0
    return {"villages_high": int(hiv.sum()),
            "high_in_medium_or_high": round(float((cls[hiv] >= 2).mean()) * 100, 1) if hiv.any() else None,
            "villages_none": int(nov.sum()),
            "none_in_high": round(float((cls[nov] == 3).mean()) * 100, 1) if nov.any() else None}


def _cell_values(grids):
    """ECMWF 0.25 deg frames at every area cell, interpolated bilinearly between the four nearest
    ECMWF grid points (smooth, and closer to the value between grid points than the nearest one)."""
    cls = area_classes()
    g = _EC
    fx = np.clip((cls["lon"] - g["west"]) / g["res"], 0, g["cols"] - 1.000001)
    fy = np.clip((g["north"] - cls["lat"]) / g["res"], 0, g["rows"] - 1.000001)
    x0, y0 = np.floor(fx).astype(int), np.floor(fy).astype(int)
    tx, ty = (fx - x0).astype(np.float32), (fy - y0).astype(np.float32)
    out = []
    for gr in grids:
        a = np.nan_to_num(np.asarray(gr, np.float32))
        top = a[y0, x0] * (1 - tx) + a[y0, x0 + 1] * tx
        bot = a[y0 + 1, x0] * (1 - tx) + a[y0 + 1, x0 + 1] * tx
        out.append(top * (1 - ty) + bot * ty)
    return out


def snow_cover_modis():
    """Fraction of each area cell covered by snow in the newest MODIS 8-day maximum snow extent, and its date."""
    folder = _root()
    path = os.path.join(folder, "_snow_modis.npz")
    if os.path.exists(path) and time.time() - os.path.getmtime(path) < 86400:
        with np.load(path) as z:
            return z["frac"], str(z["date"])
    from . import ews_layers
    ee = ews_layers._ee()
    col = ee.ImageCollection("MODIS/061/MOD10A2").filterDate(
        (datetime.now(timezone.utc) - timedelta(days=40)).date().isoformat(), datetime.now(timezone.utc).date().isoformat())
    img = ee.Image(col.sort("system:time_start", False).first())
    date = ee.Date(img.get("system:time_start")).format("YYYY-MM-dd").getInfo()   # first day of the 8-day window
    snow = img.select("Maximum_Snow_Extent").eq(200).unmask(0)
    tr = [AREA_RES, 0, _WIN["west"], 0, -AREA_RES, _WIN["north"]]
    h, w = _area_shape()
    frac = _ee_grid(ee, snow.reduceResolution(ee.Reducer.mean(), maxPixels=1024).reproject(crs="EPSG:4326", crsTransform=tr), h, w)
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
    np.savez_compressed(tmp, frac=frac.astype(np.float32), date=np.array(date))
    os.replace(tmp, path)
    return frac, date


def _pack_adv(adv, inside):
    """One frame's 0/1/2 advisory grid as two packed bit planes over the inside cells."""
    a = adv[inside]
    return np.packbits(a >= 1), np.packbits(a == 2)


def unpack_adv(packed, inside):
    """The 2-D advisory grid back out of _pack_adv, zero outside Pakistan."""
    n = int(inside.sum())
    a1 = np.unpackbits(packed[0], count=n).astype(np.int8)
    a2 = np.unpackbits(packed[1], count=n).astype(np.int8)
    out = np.zeros(inside.shape, np.int8)
    out[inside] = a1 + a2
    return out


def area_hazard(key, grids):
    """Area-wide chance of landslides (rain) or snow slides (snow), worst over the forecast, plus snow cover.
    Public part: km2 by advisory level, the worst day, top districts. Private part (_area_*): arrays for the maps."""
    cls = area_classes()
    vals = _cell_values(grids)
    inside = cls["inside"]
    cell_km2 = (AREA_RES * 111.32) ** 2 * np.cos(np.radians(cls["lat"]))
    R = raster()
    out = {}
    packed = []                        # per frame, the advisory grid as two bit planes (see _pack_adv)
    if key == "ecmwf_total_precip":
        T = _id_thresholds_mm()
        worst = np.zeros(inside.shape, np.int8)
        day = np.full(inside.shape, -1, np.int16)
        ls = cls["ls"]
        per_frame = []
        for fi, v in enumerate(vals):
            d2 = v + (vals[fi - 1] if fi >= 1 else 0)
            d3 = d2 + (vals[fi - 2] if fi >= 2 else 0)
            ratio = np.maximum.reduce([v / T[24], d2 / T[48], d3 / T[72]])
            exceeded = ratio >= 1
            adv = np.where(exceeded & (ls == 3), 2, np.where(exceeded | ((v >= LS_RAIN_GATE_MM) & (ls == 3)), 1, 0)).astype(np.int8)
            per_frame.append({"warning_km2": round(float(cell_km2[(adv == 2) & inside].sum())), "watch_km2": round(float(cell_km2[(adv == 1) & inside].sum())),
                              "by_district": _by_district(adv, cls["district"], inside, cell_km2, R["n"])})
            packed.append(_pack_adv(adv, inside))
            better = adv > worst
            worst = np.where(better, adv, worst)
            day = np.where(better, fi, day)
        out["area_hazard"] = {"kind": "landslide", "per_frame": per_frame, "check": landslide_check()}
    elif key in ("ecmwf_snowfall", "ecmwf_precip_type"):
        avc = cls["av"]
        worst = np.zeros(inside.shape, np.int8)
        day = np.full(inside.shape, -1, np.int16)
        per_frame = []
        if key == "ecmwf_snowfall":
            for fi, v in enumerate(vals):
                cum3 = v + (vals[fi - 1] if fi >= 1 else 0) + (vals[fi - 2] if fi >= 2 else 0)
                adv = np.where((avc >= 2) & (cum3 >= AV_CRITICAL_MM), 2,
                               np.where((avc > 0) & (((avc >= 2) & (cum3 >= AV_POOR_MM)) | (cum3 >= AV_CRITICAL_MM)), 1, 0)).astype(np.int8)
                per_frame.append({"warning_km2": round(float(cell_km2[(adv == 2) & inside].sum())), "watch_km2": round(float(cell_km2[(adv == 1) & inside].sum())),
                                  "by_district": _by_district(adv, cls["district"], inside, cell_km2, R["n"])})
                packed.append(_pack_adv(adv, inside))
                better = adv > worst
                worst = np.where(better, adv, worst)
                day = np.where(better, fi, day)
            total = np.sum(vals, axis=0)
            out["_area_snow_total"] = total.astype(np.float32)
            try:
                frac, mdate = snow_cover_modis()
                out["_area_snow_now"] = frac
                # Share of each district that still holds snow: the situation-awareness melt rule
                # needs it per district, and both arrays are already here, so it is two bincounts.
                dd, ok = cls["district"], inside & (cls["district"] >= 0)
                area_d = np.bincount(dd[ok], weights=cell_km2[ok], minlength=R["n"])
                snow_d = np.bincount(dd[ok], weights=(cell_km2 * frac)[ok], minlength=R["n"])
                pct = np.where(area_d > 0, 100.0 * snow_d / np.maximum(area_d, 1e-9), 0.0)
                # ... and how high that snow lies. A district mean height would be useless here:
                # Hunza holds snow from 1,500 m to 7,000 m, and only the lowest of it can melt. So
                # the snow area is binned by ground height, and the melt rule asks how much sits
                # below the freezing level. The terrain grid is the same grid, so it is one more
                # bincount over a (district, height band) index.
                elev = area_terrain()["elev_max"]
                band = np.clip((elev / SNOW_ELEV_BIN_M).astype(np.int32), 0, SNOW_ELEV_BINS - 1)
                hist = np.bincount(dd[ok] * SNOW_ELEV_BINS + band[ok], weights=(cell_km2 * frac)[ok],
                                   minlength=R["n"] * SNOW_ELEV_BINS).reshape(R["n"], SNOW_ELEV_BINS)
                # The district's area-mean ground height. A forecast's district-average temperature
                # belongs at this height; the melt rule carries it to each snow band from here with
                # a lapse rate, instead of pretending one temperature covers 1,500 m to 7,000 m.
                elev_d = np.bincount(dd[ok], weights=(cell_km2 * elev)[ok], minlength=R["n"])
                emean = np.where(area_d > 0, elev_d / np.maximum(area_d, 1e-9), 0.0)
                keep = np.nonzero(pct >= 1)[0]
                out["snow_cover"] = {"modis_date": mdate, "modis_to": (datetime.fromisoformat(mdate) + timedelta(days=7)).date().isoformat(),
                                     "snow_now_km2": round(float((cell_km2 * frac)[inside].sum())),
                                     "new_snow_10cm_km2": round(float(cell_km2[(total >= 10) & inside].sum())),
                                     "new_snow_30cm_km2": round(float(cell_km2[(total >= 30) & inside].sum())),
                                     "elev_bin_m": SNOW_ELEV_BIN_M,
                                     "by_district": {str(i): round(float(pct[i]), 1) for i in keep},
                                     "by_elev": {str(i): [round(float(v)) for v in hist[i]] for i in keep},
                                     "elev_mean": {str(i): round(float(emean[i])) for i in keep}}
            except Exception:
                log.warning("MODIS snow cover unavailable", exc_info=True)
        out["area_hazard"] = {"kind": "avalanche", "per_frame": per_frame,
                              "ground_km2": round(float(cell_km2[(avc > 0) & inside].sum())),
                              "ground_high_km2": round(float(cell_km2[(avc == 3) & inside].sum()))}
    else:
        return out
    # districts with the most ground at "high" / "possible" (worst over the forecast)
    dist = cls["district"]
    m = (worst >= 1) & inside
    if m.any():
        wk = np.bincount(dist[m & (worst == 2)], weights=cell_km2[m & (worst == 2)], minlength=R["n"])
        pk = np.bincount(dist[m & (worst == 1)], weights=cell_km2[m & (worst == 1)], minlength=R["n"])
        top = np.argsort(-(wk * 10 + pk))[:15]
        out["area_hazard"]["districts"] = [{"name": R["meta"][i]["name"], "province": R["meta"][i].get("province"),
                                            "high_km2": round(float(wk[i])), "possible_km2": round(float(pk[i]))}
                                           for i in top if wk[i] + pk[i] >= 1]
    out["area_hazard"]["cell_km"] = round(AREA_RES * 111.32, 1)
    out["_area_worst"] = worst
    out["_area_day"] = day
    # Per-FRAME advisory grids, so a susceptibility zone can be drawn for the day an operator
    # picked rather than only for the worst of the window. worst + day cannot answer that: they
    # say what the peak was and when, not what a cell was on some other day.
    #
    # Two bit planes per frame (adv >= 1, adv == 2) over the INSIDE cells only, which is what
    # makes this affordable: the grid is 967 x 1200, but only 402,833 cells are in Pakistan, so a
    # frame costs 2 x 402,833 / 8 = 98 kB instead of 1.16 MB, and nine frames come to under 0.9 MB
    # per report. In-memory only - the _ keys are never written to disk or sent to a browser.
    out["_area_levels"] = packed
    hit = (worst >= 1) & inside
    if out["area_hazard"]["kind"] == "landslide":
        out["_has_landslide_area"] = bool(hit.any())
    else:
        out["_has_avalanche_area"] = bool(hit.any())
        tot = out.get("_area_snow_total")
        out["_has_snowcover"] = tot is not None and bool(((tot >= 2) & inside).any())
    return out


def _by_district(adv, district, inside, cell_km2, n):
    """{district index: [km2 at high chance, km2 at possible chance]} for districts with any (sparse)."""
    m = (adv >= 1) & inside
    if not m.any():
        return {}
    hi = np.bincount(district[m & (adv == 2)], weights=cell_km2[m & (adv == 2)], minlength=n)
    po = np.bincount(district[m & (adv == 1)], weights=cell_km2[m & (adv == 1)], minlength=n)
    return {str(i): [round(float(hi[i]), 1), round(float(po[i]), 1)] for i in np.nonzero((hi + po) >= 1)[0]}


def _area_rgb(g, layer_rgba):
    """Blend an area-grid RGBA overlay (h, w, 4 float 0-1) onto the map grid g (nearest cell)."""
    h, w = _area_shape()
    rr = np.clip(((_WIN["north"] - g["LAT"]) / AREA_RES).astype(int), 0, h - 1)
    cc = np.clip(((g["LON"] - _WIN["west"]) / AREA_RES).astype(int), 0, w - 1)
    return layer_rgba[rr, cc]


def area_map_png(key, name):
    from PIL import Image, ImageDraw
    hit = _cache.get(key)
    doc = hit[1] if hit else None
    if not doc:
        raise RuntimeError("report not ready")
    kind = (doc.get("area_hazard") or {}).get("kind")
    if name not in (doc.get("road_spec") or {}).get("maps", []) or             (name == "landslide_area" and kind != "landslide") or (name in ("avalanche_area", "snowcover") and kind != "avalanche"):
        raise KeyError(name)                         # only maps that belong to this layer and run
    run = re.sub(r"[^0-9]", "", doc.get("run") or "")[:10]
    folder = os.path.join(_root(), "maps")
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{key}_{name}_{run}_v{SNAP_VERSION}.png")
    if os.path.exists(path):
        return open(path, "rb").read()
    cls = area_classes()
    full = (_WIN["west"], _WIN["east"], _WIN["south"], _WIN["north"])
    h, w = _area_shape()
    over = np.zeros((h, w, 4), np.float32)

    def paint(mask, hexcol, alpha):
        over[mask, :3] = np.array(_hex(hexcol), np.float32) / 255.0
        over[mask, 3] = alpha

    def zoom(mask, pad=0.6, min_w=4.0, min_h=3.0):
        """Map box around the cells in mask (affected area only), within the district window."""
        if mask is None or not mask.any():
            raise KeyError(name)                     # nothing affected: no map
        rows, cols = np.nonzero(mask)
        w_ = _WIN["west"] + cols.min() * AREA_RES - pad
        e_ = _WIN["west"] + (cols.max() + 1) * AREA_RES + pad
        n_ = _WIN["north"] - rows.min() * AREA_RES + pad
        s_ = _WIN["north"] - (rows.max() + 1) * AREA_RES - pad
        if e_ - w_ < min_w:
            c_ = (w_ + e_) / 2
            w_, e_ = c_ - min_w / 2, c_ + min_w / 2
        if n_ - s_ < min_h:
            c_ = (s_ + n_) / 2
            s_, n_ = c_ - min_h / 2, c_ + min_h / 2
        return (round(max(full[0], w_), 2), round(min(full[1], e_), 2), round(max(full[2], s_), 2), round(min(full[3], n_), 2))

    affected = (doc.get("_area_worst") >= 1) & cls["inside"] if doc.get("_area_worst") is not None else None
    if name == "landslide_area":
        box = zoom(affected)
        paint(cls["ls"] == 2, "#f2c12e", 0.30)
        paint(cls["ls"] == 3, "#d7301f", 0.30)
        worst = doc.get("_area_worst")
        if worst is not None:
            paint(worst == 1, "#ea580c", 0.85)
            paint(worst == 2, "#7f1d1d", 0.92)
        title, sub = "Landslide chance where the rain falls", "Pale colours: slopes that slide easily. Strong colours: where the forecast rain makes landslides possible / likely (worst day)"
        legend = [("#f2c12e", "Slopes slide somewhat easily"), ("#d7301f", "Slopes slide easily"),
                  ("#ea580c", "Landslides possible"), ("#7f1d1d", "Landslides: high chance")]
        src = "Rain: ECMWF IFS · rule: NCOP landslide trigger (Kashmir Himalaya curve) · slopes: SRTM 90 m, ~1.6 km cells · dots: NCOP villages rated high"
    elif name == "avalanche_area":
        box = zoom(affected)
        for k2, col in ((1, "#c7d2fe"), (2, "#818cf8"), (3, "#4338ca")):
            paint(cls["av"] == k2, col, 0.45)
        worst = doc.get("_area_worst")
        if worst is not None and doc["key"] == "ecmwf_snowfall":
            paint(worst == 1, "#ea580c", 0.85)
            paint(worst == 2, "#7f1d1d", 0.92)
        title = "Snow-slide (avalanche) chance where the snow falls"
        sub = ("Blue: steep snowy ground where snow slides can start. Orange / dark red: where the forecast new snow makes them possible / likely"
               if doc["key"] == "ecmwf_snowfall" else "Blue: steep snowy ground where snow slides can start (does not change with the weather)")
        legend = [("#c7d2fe", "Snow-slide ground: low"), ("#818cf8", "medium"), ("#4338ca", "high")]
        if doc["key"] == "ecmwf_snowfall":
            legend += [("#ea580c", "Snow slides possible"), ("#7f1d1d", "Snow slides: high chance")]
        src = "Snow: ECMWF IFS · rule: 3-day new snow vs European avalanche warning amounts · ground: NCOP snow-slide rules on SRTM 90 m, ~1.6 km cells"
    elif name == "snowcover":
        now = doc.get("_area_snow_now")
        total = doc.get("_area_snow_total")
        box = zoom(((total >= 2) if total is not None else np.zeros(cls["inside"].shape, bool)) & cls["inside"])
        if now is not None:
            paint(now >= 0.5, "#94a3b8", 0.55)
        if total is not None:
            for lo_, col in ((2, "#bfdbfe"), (10, "#60a5fa"), (30, "#2563eb"), (60, "#1e3a8a")):
                paint(total >= lo_, col, 0.8)
        md = (doc.get("snow_cover") or {}).get("modis_date", "")
        try:
            d0 = datetime.fromisoformat(md)
            mdate = f"{d0:%d %b}–{d0 + timedelta(days=7):%d %b %Y}"
        except ValueError:
            mdate = md
        title = "Snow on the ground — now and after this forecast"
        sub = f"Grey: snow already lying (satellite picture of {mdate}). Blue: total new snow forecast for the whole period"
        legend = [("#94a3b8", "Snow already on the ground"), ("#bfdbfe", "2–10 cm new"), ("#60a5fa", "10–30 cm new"),
                  ("#2563eb", "30–60 cm new"), ("#1e3a8a", "60 cm or more new")]
        src = "Snow now: NASA MODIS (MOD10A2, 500 m) · new snow: ECMWF IFS total over the forecast (melting not included)"
    else:
        raise KeyError(name)
    canvas, d, top, g = _base_map(box, title, sub)
    mapped = _area_rgb(g, over)
    arr = np.asarray(canvas, np.float32)
    a = mapped[..., 3:4] * np.where(g["inside"][..., None], 1.0, 0.3)
    region = arr[top:top + g["H"]]
    arr[top:top + g["H"]] = region * (1 - a) + mapped[..., :3] * 255 * a
    for mask, col, k in ((g["dedge"], (120, 130, 145), 0.35), (g["pedge"], (40, 50, 65), 0.8), (g["nedge"], (20, 28, 40), 1.0)):
        sub_ = arr[top:top + g["H"]]
        sub_[mask] = sub_[mask] * (1 - k) + np.array(col, np.float32) * k
    canvas = Image.fromarray(arr.clip(0, 255).astype(np.uint8), "RGB")
    d = ImageDraw.Draw(canvas)
    if name == "landslide_area":                         # NCOP villages rated high (3-4) for landslides
        vx, vy, vh = _villages()
        sel = vh >= 3
        west, east, south, north = box
        sel &= (vx > west) & (vx < east) & (vy > south) & (vy < north)     # only inside the map
        x, y = _xy(vx[sel], vy[sel], top, g["H"], box)
        for k2 in range(len(x)):
            d.point((x[k2], y[k2]), fill=(60, 20, 10))
    P = road_points()
    if P is not None:
        rx, ry = _xy(P["lon"], P["lat"], top, g["H"], box)
        west, east, south, north = box
        keep = np.nonzero((P["lon"] > west) & (P["lon"] < east) & (P["lat"] > south) & (P["lat"] < north))[0]
        for k2 in keep[::2]:
            d.point((rx[k2], ry[k2]), fill=(70, 78, 92))
    _places(d, g, top, box)
    y0 = top + g["H"] + 10
    d.text((14, y0), "Colours", font=_font(13, True), fill=(20, 28, 40))
    x = 14
    for col, lab in legend:
        d.rounded_rectangle([x, y0 + 24, x + 22, y0 + 37], radius=3, fill=_hex(col), outline=(160, 170, 185))
        d.text((x + 28, y0 + 22), lab, font=_font(12), fill=(51, 65, 85))
        x += 44 + d.textlength(lab, font=_font(12))
    extra_note = "Grey dots: national roads" + ("; brown dots: NCOP villages rated high for landslides" if name == "landslide_area" else "")
    d.text((14, y0 + 48), extra_note, font=_font(11), fill=(100, 110, 125))
    d.text((14, top + g["H"] + 104), src, font=_font(11), fill=(100, 110, 125))
    foot = "Map: NCOP · relief: SRTM · boundaries: NCOP district layer"
    d.text((SNAP_W - 14 - d.textlength(foot, font=_font(10)), canvas.height - 18), foot, font=_font(10), fill=(140, 150, 165))
    buf = io.BytesIO()
    canvas.quantize(256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(buf, "PNG", optimize=True)
    data = buf.getvalue()
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)
    for old in os.listdir(folder):
        if old.startswith(f"{key}_{name}_") and old != os.path.basename(path):
            try:
                os.remove(os.path.join(folder, old))
            except OSError:
                pass
    return data


class DistrictReportMapView(View):
    """GET /api/district-reports/<key>/map/<name>.png - roads / landslide / avalanche map for the report."""

    def get(self, request, key, name):
        from django.http import HttpResponse
        try:
            png = extra_map_png(key, name)
        except KeyError:
            return JsonResponse({"error": "no such map"}, status=404)
        except Exception as e:
            log.warning("extra map %s/%s failed: %s", key, name, e)
            return JsonResponse({"error": "map unavailable"}, status=503)
        r = HttpResponse(png, content_type="image/png")
        r["Cache-Control"] = "private, max-age=1800"
        return r


class DistrictReportLegendView(View):
    """GET /api/district-reports/<key>/legend.json - the colour key of one map layer.

    The renderer draws a legend under every full snapshot, but a sheet that prints the map
    SMALL cannot use it: scaled to a quarter, 12 px legend text is a line of grey. The alert
    sheet therefore asks for a bare map and sets the key in its own type, which means it needs
    the colours and the band labels as data. They come from `_snap_legend`, the same function
    that draws the legend on the map, so the printed key and the drawn one can never disagree.
    """

    # ASSISTANT TOOL (assistant_route_tools.FLAG). Measured 23 Dec 2026: 381 bytes,
    # instant, for each of the 21 layers - it is how the assistant can say what a
    # band on a layer actually MEANS rather than describing a colour.
    assistant_tool = True

    def get(self, request, key):
        if key not in ECMWF:
            return JsonResponse({"error": "unknown layer"}, status=404)
        title, unit = SNAP_TITLES.get(key, ("", ""))
        r = JsonResponse({"key": key, "title": title, "unit": unit,
                          "legend": [[c, lab] for c, lab in _snap_legend(key)]})
        r["Cache-Control"] = "private, max-age=86400"       # a palette does not change with a run
        return r


class DistrictReportSnapshotView(View):
    """GET /api/district-reports/<key>/snapshot/<index>.png - map snapshot of one ECMWF frame.

    ?bare=1 leaves off the title band and the legend block, for a sheet that prints six
    panels under one shared legend of its own. ?dark=1 renders in the Alidade Smooth Dark
    palette and ?dlabels=1 adds district names, both for the Weekly Weather Watch.

    ?bbox=west,south,east,north frames the map on part of the country and RE-RENDERS it there
    at full width, which is what the alert sheet asks for: a Gilgit-Baltistan alert on a map
    of Pakistan shows the alert at a sixth of the page. The box is clamped to the district
    window and quantised to a quarter degree, so a handful of province frames share a handful
    of cache folders instead of a new render per request. A box smaller than half a degree is
    refused: below that the relief and the district raster have nothing left to draw.
    """

    def get(self, request, key, index):
        from django.http import HttpResponse
        if key not in ECMWF:
            return JsonResponse({"error": "unknown layer"}, status=404)
        yes = ("1", "true", "yes")
        bare = request.GET.get("bare") in yes
        dark = request.GET.get("dark") in yes
        dlabels = request.GET.get("dlabels") in yes
        box = None
        raw = request.GET.get("bbox")
        if raw:
            try:
                w, s_, e, n = (float(x) for x in raw.split(","))
            except (TypeError, ValueError):
                return JsonResponse({"error": "bbox must be west,south,east,north"}, status=400)
            w = max(_WIN["west"], min(_WIN["east"], w)); e = max(_WIN["west"], min(_WIN["east"], e))
            s_ = max(_WIN["south"], min(_WIN["north"], s_)); n = max(_WIN["south"], min(_WIN["north"], n))
            if e - w < 0.5 or n - s_ < 0.5:
                return JsonResponse({"error": "bbox is too small to draw"}, status=400)
            box = _box_from_token(_box_token((w, e, s_, n)))
        try:
            png = snapshot_png(key, int(index), bare=bare, dark=dark, dlabels=dlabels, box=box)
        except IndexError:
            return JsonResponse({"error": "no such frame"}, status=404)
        except Exception as e:
            log.warning("snapshot %s/%s failed: %s", key, index, e)
            return JsonResponse({"error": "snapshot unavailable"}, status=503)
        r = HttpResponse(png, content_type="image/png")
        r["Cache-Control"] = "private, max-age=1800"
        return r


class PmdPredictionSnapshotView(View):
    """GET /api/district-reports/pmd/<element>/snapshot/<stamp>.png - one PMD WRF
    precipitation step, drawn as a Weekly Watch panel.

    The hour sheets need SUB-DAILY rain maps and ECMWF's open precipitation raster is one
    frame a day, so the 24 and 48-hour sheets draw their panels from this instead. Always
    bare: it exists to be one panel of a multi-panel sheet. ?dark=1 and ?dlabels=1 match the
    ECMWF endpoint, so the two models' panels differ only in the weather they show.

    `stamp` is "<run>_<validtime>", both 14 digits, exactly as the predictions API names the
    file. Nothing is rendered here - the PNG was written by PmdMonitorPredictionsAPIView.
    """

    def get(self, request, element, stamp):
        from django.http import HttpResponse
        yes = ("1", "true", "yes")
        try:
            png = snapshot_pmd_png(element, stamp, bare=True,
                                   dark=request.GET.get("dark") in yes,
                                   dlabels=request.GET.get("dlabels") in yes)
        except (KeyError, ValueError):
            return JsonResponse({"error": "unknown element or frame"}, status=404)
        except FileNotFoundError:
            # The run has not been rendered this far ahead. The sheet falls back to an ECMWF
            # day panel, so this is a normal answer rather than a failure.
            return JsonResponse({"error": "frame not rendered"}, status=404)
        except Exception as e:
            log.warning("pmd snapshot %s/%s failed: %s", element, stamp, e)
            return JsonResponse({"error": "snapshot unavailable"}, status=503)
        r = HttpResponse(png, content_type="image/png")
        r["Cache-Control"] = "private, max-age=1800"
        return r


# ============================================================ road impact (snow, rain, precipitation type)
# Which named national roads (GCOP / NHA highways N-xx and motorways M-xx) are
# affected, how many km at each impact level, and where: high sections
# (>= 2,000 m) and steep sections (landslide / avalanche terrain).
#
# The network is sampled every 0.5 km once; each point carries its road, length,
# SRTM elevation and the mean hillside slope within 300 m (SRTM 30 m, Earth
# Engine). Per frame, the forecast value at each point is read from the native
# ECMWF 0.25° cell, and the point is classed by the thresholds below.
#
# Thresholds (literature):
#   Snow, mm water equivalent per day (~ cm of fresh snow at the usual 10:1 ratio):
#     >= 1  slippery: snow on the road; FHWA: light snow cuts freeway speed 3-13 %
#     >= 5  disrupted: chains / 4x4; FHWA: heavy snow cuts speed 5-40 %, capacity 12-27 %
#     >= 10 closure likely on passes and high sections (NHA routinely closes
#           Babusar, Khunjerab, Shandur, Lowari approaches in such snowfall)
#     >= 20 blocked: lanes buried, clearance needed
#     Avalanche-prone: >= 30 mm in 3 days on slopes >= 30° — EAWS / Varsom: the
#     critical new-snow load is often 30-50 cm (as little as 10-20 cm in poor
#     conditions); slab avalanches start on 30-45° slopes.
#   Rain, mm per day:
#     >= 10 wet: FHWA: rain cuts freeway speed 2-16 %
#     >= 25 local flooding of dips, underpasses, nullah crossings
#     >= 50 flash floods; landslides / rockfall on steep sections (>= 25°) —
#           above Guzzetti et al. 2008's global minimum (~13 mm in 24 h) and about
#           half of Caine 1980 (~103 mm/24 h)
#     >= 100 severe: near Dahal & Hasegawa 2008's Himalayan threshold (144 mm/day,
#           "landslide risk high"); widespread cuts
#   Precipitation type (any amount): rain = wet; rain + snow / wet snow = slush;
#     snow / ice pellets = snow on road; freezing rain / drizzle = ice glaze (the
#     most dangerous for traffic: NWS ice-storm criteria start at 6 mm of ice).
ROAD_FILE = "_road_points_v4.npz"
ROAD_META = "_road_points_meta_v4.json"
ROAD_STEP_KM = 0.5
ROAD_COLORS = ["#64748b", "#facc15", "#f97316", "#dc2626", "#7f1d1d"]
ROAD_SPECS = {
    "ecmwf_snowfall": {
        "bounds": [1, 5, 10, 20], "unit": "mm w.e./day",
        "labels": ["Road clear", "Slippery", "Slow — chains or 4x4 needed", "Likely closed on high stretches", "Blocked by snow"],
        "high_from": 2, "steep_from": None, "avalanche": {"mm_3day": 30, "slope": 30},
    },
    "ecmwf_total_precip": {
        "bounds": [10, 25, 50, 100], "unit": "mm/day",
        "labels": ["Normal", "Wet — drive slower", "Water on the road in places", "Floods and landslides likely on steep stretches", "Many roads cut"],
        "high_from": None, "steep_from": 3, "steep_slope": 25,
    },
    "ecmwf_precip_type": {
        "bounds": [1, 2, 3, 4], "unit": "",
        "labels": ["Dry", "Wet", "Slushy", "Snow on the road", "Ice on the road — very slippery"],
        "high_from": 3, "steep_from": None,
    },
}
ROAD_SOURCES = [
    "FHWA Road Weather Management Program, 'How do weather events impact roads?' (speed / capacity loss in rain and snow) — https://ops.fhwa.dot.gov/weather/roadimpact.htm",
    "Dahal R.K. & Hasegawa S. (2008) Representative rainfall thresholds for landslides in the Nepal Himalaya, Geomorphology 100: 429-443 (I = 73.90 D^-0.79; > 144 mm/day high risk)",
    "Guzzetti F. et al. (2008) The rainfall intensity-duration control of shallow landslides and debris flows: an update, Landslides 5: 3-17 (global minimum I = 2.20 D^-0.44)",
    "Caine N. (1980) The rainfall intensity-duration control of shallow landslides and debris flows, Geografiska Annaler 62A: 23-27 (I = 14.82 D^-0.39)",
    "EAWS avalanche problems (new snow) and Varsom (NVE): critical new-snow load often 30-50 cm; slab release on 30-45° slopes — https://www.avalanches.org/standards/avalanche-problems/",
    "US National Weather Service ice-storm warning criteria (freezing rain accretion of 1/4 inch, ~6 mm)",
]
_RP = {"data": None, "failed_at": 0.0, "building": False, "mtime": None, "stale": False}
_rp_lock = threading.Lock()


def _road_csv(base, type_name):
    params = {"service": "WFS", "version": "1.0.0", "request": "GetFeature", "typeName": type_name,
              "outputFormat": "csv", "srsName": "EPSG:4326", "propertyName": "geom,route,name"}
    # (connect, read): a dead GeoServer must fail in seconds, not hold a build open for
    # five minutes. Measured 14 Dec 2026 - gcop:settlements on a down host stalled a
    # road-network build for the full 300 s before it raised.
    r = requests.get(base, params=params, timeout=WFS_TIMEOUT, stream=True)
    r.raise_for_status()
    r.raw.decode_content = True
    reader = csv.DictReader(io.TextIOWrapper(r.raw, encoding="utf-8", newline=""))
    for row in reader:
        yield row


def _road_geometry():
    """GCOP national roads sampled every ROAD_STEP_KM: (roads, lon, lat, km, road id). Points of one
    road part are consecutive in the arrays, in drawing order."""
    roads, lon_all, lat_all, km_all, rid_all = [], [], [], [], []
    for kind, (base, name) in (("motorway", ASSETS["motorways_km"][:2]), ("highway", ASSETS["highways_km"][:2])):
        index = {}
        for row in _road_csv(base, name):
            if kind == "motorway":                     # motorways: name = M-number, route = description
                code, desc = (row.get("name") or "").strip(), (row.get("route") or "").strip()
            else:                                      # highways: route = N-number, name = description
                code, desc = (row.get("route") or "").strip(), (row.get("name") or "").strip()
            key = (kind, code or desc)
            if key not in index:
                index[key] = len(roads)
                roads.append({"code": code or "–", "name": desc, "kind": kind, "km": 0.0})
            rid = index[key]
            for part in re.findall(r"\(([^()]+)\)", row.get("geom") or ""):
                xy = np.array(_NUM.findall(part), np.float64)
                if xy.size < 4:
                    continue
                xy = xy[: xy.size // 2 * 2].reshape(-1, 2)
                a, b = xy[:-1], xy[1:]
                midlat = np.radians((a[:, 1] + b[:, 1]) / 2)
                seg_km = np.hypot((b[:, 0] - a[:, 0]) * 111.32 * np.cos(midlat), (b[:, 1] - a[:, 1]) * 110.57)
                n = np.maximum(1, np.ceil(seg_km / ROAD_STEP_KM)).astype(np.int64)
                seg = np.repeat(np.arange(len(seg_km)), n)
                frac = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n) + 0.5) / np.repeat(n, n)
                lon_all.append(a[seg, 0] + (b[seg, 0] - a[seg, 0]) * frac)
                lat_all.append(a[seg, 1] + (b[seg, 1] - a[seg, 1]) * frac)
                km_all.append(np.repeat(seg_km / n, n))
                rid_all.append(np.full(int(n.sum()), rid, np.int32))
                roads[rid]["km"] += float(seg_km.sum())
    for r in roads:
        r["km"] = round(r["km"], 1)
    return (roads, np.concatenate(lon_all), np.concatenate(lat_all),
            np.concatenate(km_all).astype(np.float32), np.concatenate(rid_all))


def _settlements_near(lon, lat, name_km=5.0, hazard_km=2.0):
    """Nearest NCOP settlement name (within name_km) and the highest NCOP settlement landslide
    index (gcop:settlements.hi_landslide, 0-4) within hazard_km of each point (-1 = none)."""
    xs, ys, his, names = [], [], [], []
    for row in _settlement_rows():
        nums = _NUM.findall(row.get("geom") or "")
        if len(nums) < 2:
            continue
        xs.append(float(nums[0])); ys.append(float(nums[1]))
        try:
            his.append(int(float(row.get("hi_landslide") or 0)))
        except ValueError:
            his.append(0)
        names.append((row.get("places") or "").strip())
    sx, sy, sh = np.array(xs), np.array(ys), np.array(his, np.int8)
    cell = 0.05                                          # ~5 km buckets; a 3 x 3 block covers >= 5 km
    key = lambda x, y: (np.floor(x / cell).astype(np.int64) * 100000 + np.floor(y / cell).astype(np.int64))
    sk = key(sx, sy)
    order = np.argsort(sk, kind="stable")
    sk_sorted = sk[order]
    place = np.full(len(lon), -1, np.int32)
    hi = np.full(len(lon), -1, np.int8)
    px_, py_ = np.floor(lon / cell).astype(np.int64), np.floor(lat / cell).astype(np.int64)
    coslat = np.cos(np.radians(lat))
    for i in range(len(lon)):
        cand = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                k = (px_[i] + dx) * 100000 + (py_[i] + dy)
                a, b = np.searchsorted(sk_sorted, k), np.searchsorted(sk_sorted, k, side="right")
                if b > a:
                    cand.append(order[a:b])
        if not cand:
            continue
        c = np.concatenate(cand)
        d = np.hypot((sx[c] - lon[i]) * 111.32 * coslat[i], (sy[c] - lat[i]) * 110.57)
        k = np.argmin(d)
        if d[k] <= name_km:
            place[i] = c[k]
        near = d <= hazard_km
        if near.any():
            hi[i] = sh[c[near]].max()
    used = np.unique(place[place >= 0])                  # keep only the names actually used
    remap = np.full(len(names), -1, np.int32)
    remap[used] = np.arange(len(used), dtype=np.int32)
    place = np.where(place >= 0, remap[np.maximum(place, 0)], -1).astype(np.int32)
    return place, [names[k] for k in used], hi


def _settlement_rows():
    base, name = GEOSERVER_GCOP, "gcop:settlements"
    params = {"service": "WFS", "version": "1.0.0", "request": "GetFeature", "typeName": name,
              "outputFormat": "csv", "srsName": "EPSG:4326", "propertyName": "geom,places,hi_landslide"}
    # (connect, read): a dead GeoServer must fail in seconds, not hold a build open for
    # five minutes. Measured 14 Dec 2026 - gcop:settlements on a down host stalled a
    # road-network build for the full 300 s before it raised.
    r = requests.get(base, params=params, timeout=WFS_TIMEOUT, stream=True)
    r.raise_for_status()
    r.raw.decode_content = True
    yield from csv.DictReader(io.TextIOWrapper(r.raw, encoding="utf-8", newline=""))


def _terrain_cached(lon, lat):
    """_terrain_at, kept on disk per point set (Earth Engine is the slow part; run once)."""
    import hashlib
    h = hashlib.md5(np.asarray(lon, np.float32).tobytes() + np.asarray(lat, np.float32).tobytes()).hexdigest()[:12]
    path = os.path.join(_root(), f"_road_terrain_{h}.npz")
    if os.path.exists(path):
        with np.load(path) as z:
            return {k: z[k] for k in z.files}
    t = _terrain_at(lon, lat)
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
    np.savez_compressed(tmp, **{k: v.astype(np.float32) for k, v in t.items()})
    os.replace(tmp, path)
    return t


def _build_road_points(path, meta_path):
    t0 = time.time()
    roads, lon, lat, km, rid = _road_geometry()
    terrain = _terrain_cached(lon, lat)
    t1 = time.time()
    place, names, hi = _settlements_near(lon, lat)
    sus = _susceptibility_at(lon, lat, terrain, hi)
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
    np.savez_compressed(tmp, lon=lon.astype(np.float32), lat=lat.astype(np.float32), km=km, road=rid,
                        district=pixel_of(lon, lat).astype(np.int32), place=place, hi_landslide=hi,
                        **{k: v.astype(np.float32) for k, v in terrain.items()}, **sus)
    os.replace(tmp, path)
    _atomic_json(meta_path, {"version": VERSION, "roads": roads, "places": names,
                             "terrain": "SRTM 90 m (CGIAR/SRTM90_V4) via Earth Engine",
                             "settlements": "NCOP gcop:settlements (names, hi_landslide)"})
    log.info("road points: terrain %.1fs, settlements + susceptibility %.1fs", t1 - t0, time.time() - t1)


# Earth Engine puts a noncommercial project into Restricted Mode when it exceeds its concurrency
# limit, and then refuses whole requests rather than queueing them. The SDK's own retry gives up
# after five quick attempts, which is far too short for a throttle that lasts minutes - so a
# single refused batch used to lose the entire terrain job, half an hour of work and every batch
# already fetched. These two settings make the job survive it: fewer workers once the network is
# big enough to provoke the limit, and a batch-level retry that waits in minutes, not seconds.
TERRAIN_WORKERS = 4                 # concurrent reduceRegions calls for a network up to ...
TERRAIN_WORKERS_BIG = 2             # ... TERRAIN_BIG points; above that, this many
TERRAIN_BIG = 200_000
TERRAIN_TRIES = 6                   # attempts per batch
TERRAIN_WAIT_S = 20.0               # first wait; doubles each time, so 20/40/80/160/320 s


def _is_throttle(e):
    """Is this worth waiting out? Only a rate limit is.

    A bad geometry, a missing asset or an expired credential will fail again in five minutes
    exactly as it failed now, so waiting ten minutes to find that out helps nobody. Earth Engine
    reports a throttle in several different wordings, which is why this matches on all of them
    rather than on one exception class."""
    msg = str(e).lower()
    return ("too many requests" in msg or "restricted mode" in msg or "concurrency" in msg
            or "quota" in msg or "rate limit" in msg or "429" in msg)


def _terrain_at(lon, lat, batch=5000, workers=None):
    """Terrain around each road point from SRTM 90 m, via Earth Engine (one reduceRegions per batch):
    elev (m), slope = mean hillside slope within 300 m (deg), aspect of that hillside, concavity
    (> 0: road in a hollow), elev_above = highest ground within 500 m, and for avalanche paths within
    1 km: release_frac (share of 25-50 deg ground), release_slope (their mean slope), elev_1km, aspect_1km."""
    from . import ews_layers
    ee = ews_layers._ee()
    dem = ee.Image("CGIAR/SRTM90_V4").select("elevation")
    slope = ee.Terrain.slope(dem)
    smooth = dem.focalMean(300, "circle", "meters")
    release = slope.gte(25).And(slope.lte(50))
    k1 = ee.Kernel.circle(1000, "meters")
    img = (dem.rename("elev")
           .addBands(slope.focalMean(300, "circle", "meters").rename("slope"))
           .addBands(ee.Terrain.aspect(smooth).rename("aspect"))
           .addBands(smooth.subtract(dem).rename("concavity"))
           .addBands(dem.focalMax(500, "circle", "meters").rename("elev_above"))
           .addBands(release.reduceNeighborhood(ee.Reducer.mean(), k1).rename("release_frac"))
           .addBands(slope.updateMask(release).reduceNeighborhood(ee.Reducer.mean(), k1).rename("release_slope"))
           .addBands(dem.reduceNeighborhood(ee.Reducer.max(), k1).rename("elev_1km"))
           .addBands(ee.Terrain.aspect(dem.focalMean(500, "circle", "meters")).rename("aspect_1km")))
    names = ["elev", "slope", "aspect", "concavity", "elev_above", "release_frac", "release_slope", "elev_1km", "aspect_1km"]
    out = {k: np.full(len(lon), np.nan) for k in names}

    def one(start):
        pts = [ee.Feature(ee.Geometry.Point([float(lon[i]), float(lat[i])]), {"i": int(i)})
               for i in range(start, min(start + batch, len(lon)))]
        fc = ee.FeatureCollection(pts)
        wait = TERRAIN_WAIT_S
        for attempt in range(1, TERRAIN_TRIES + 1):
            try:
                got = img.reduceRegions(fc, ee.Reducer.first(), scale=90).getInfo()
                break
            except Exception as e:                                        # noqa: BLE001
                if not _is_throttle(e) or attempt == TERRAIN_TRIES:
                    raise
                log.warning("road points: terrain batch %d throttled (attempt %d/%d), waiting %.0f s",
                            start, attempt, TERRAIN_TRIES, wait)
                time.sleep(wait)
                wait *= 2
        return [(f["properties"]["i"], {k: f["properties"].get(k) for k in names}) for f in got["features"]]

    if workers is None:
        workers = TERRAIN_WORKERS_BIG if len(lon) > TERRAIN_BIG else TERRAIN_WORKERS
    log.info("road points: terrain for %d points, %d at a time", len(lon), workers)
    with ThreadPoolExecutor(workers) as ex:
        for rows in ex.map(one, range(0, len(lon), batch)):
            for i, vals in rows:
                for k, v in vals.items():
                    out[k][i] = np.nan if v is None else v
    return out


def _read_road_points(path, meta_path):
    """The road network from disk, with its pixel column resolved to district indices."""
    with np.load(path) as z:
        data = {k: z[k] for k in z.files}
    R = raster()
    data["district"] = np.where(data["district"] >= 0, R["d"][np.maximum(data["district"], 0)], -1)   # pixel -> district
    with open(meta_path, encoding="utf-8") as f:
        meta = json.load(f)
    data["roads"], data["places"] = meta["roads"], meta.get("places", [])
    return data


def road_points(block=False):
    """{lon, lat, km, road, elev, slope, roads} or None only when there is no file at all.

    A ROAD FILE THAT EXISTS IS ALWAYS SERVED, however old it is - the same rule exposure()
    already follows, and for the same reason. The national network is 11,363 km of NHA highway
    and motorway whose geometry does not change in a month, but it is assembled from the
    GeoServer at 172.18.7.35, which has been unreachable for long stretches.

    Measured 1 January 2027, which is the day this bit: _road_points_v4.npz was written on
    2 December, so it crossed EXPOSURE_MAX_AGE_S mid-session. The old code then read nothing,
    started a rebuild that timed out against .35, and returned None - and with no road points
    every road lane on the board reports a network of 0 km, so all four hazards say "no national
    highway or motorway runs through here" for all 163 districts while a usable file sits on
    disk. A month-old road geometry is not perfect; no roads at all is worse, and worse silently.

    What is NOT changed: when the file is built, when a rebuild is triggered, what the build
    does, or the thirty-day clock. Only what is served while a rebuild is owed. road_info()
    publishes `stale` and `age_days` so the staleness is stated rather than hidden.
    """
    if _RP["data"] is not None and not _RP["stale"]:
        return _RP["data"]                      # fresh and already in memory: nothing to do
    path, meta_path = os.path.join(_root(), ROAD_FILE), os.path.join(_root(), ROAD_META)
    if _RP["data"] is None and os.path.exists(path) and os.path.exists(meta_path):
        try:
            _RP["mtime"] = os.path.getmtime(path)
            _RP["data"] = _read_road_points(path, meta_path)
            _RP["stale"] = time.time() - _RP["mtime"] >= EXPOSURE_MAX_AGE_S
        except Exception:                       # noqa: BLE001
            # Unreadable or half-written. Fall through to a rebuild rather than raising into a
            # board build, which is what the caller is in the middle of.
            _RP["data"], _RP["mtime"], _RP["stale"] = None, None, False
            log.warning("road points file could not be read; rebuilding", exc_info=True)
        if _RP["data"] is not None and not _RP["stale"]:
            return _RP["data"]
    # A rebuild is owed. Keep serving whatever we have while it is attempted, and retry on the
    # slower clock when we do have a copy - there is no point spawning a thread every five
    # minutes to sit on a 300-second read timeout against a GeoServer that is down.
    wait = STALE_RETRY_S if _RP["data"] is not None else FAIL_S
    if _RP["building"] or time.time() - _RP["failed_at"] < wait:
        return _RP["data"]

    def run():
        try:
            t0 = time.time()
            _build_road_points(path, meta_path)
            _RP["data"], _RP["stale"], _RP["mtime"] = None, False, None   # reread below
            log.info("road points built in %.1fs", time.time() - t0)
        except Exception:
            _RP["failed_at"] = time.time()
            log.warning("road points build failed", exc_info=True)
        finally:
            _RP["building"] = False

    with _rp_lock:
        if _RP["building"]:
            return _RP["data"]
        _RP["building"] = True
    if block:
        run()
        return road_points()
    threading.Thread(target=run, name="road-points", daemon=True).start()
    return _RP["data"]


def road_info():
    """What the national road store holds, including how old it is.

    The twin of exposure_info(), and published for the same reason: road_points() now serves a
    file past the thirty-day clock rather than withholding it, so the staleness has to be STATED
    somewhere or the board would quietly present month-old geometry as current.
    """
    P = road_points()
    age = None if not _RP["mtime"] else round((time.time() - _RP["mtime"]) / 86400, 1)
    return {"ready": P is not None, "building": _RP["building"],
            "stale": bool(_RP["stale"]), "age_days": age,
            "max_age_days": round(EXPOSURE_MAX_AGE_S / 86400),
            "points": int(len(P["km"])) if P is not None else 0,
            "step_km": ROAD_STEP_KM}


def _points_on_grid(lon, lat):
    g = _EC
    c = np.rint((lon - g["west"]) / g["res"]).astype(np.int64)
    r = np.rint((g["north"] - lat) / g["res"]).astype(np.int64)
    ok = (c >= 0) & (c < g["cols"]) & (r >= 0) & (r < g["rows"])
    return np.where(ok, r * g["cols"] + c, -1)


def _id_thresholds_mm():
    """NCOP's rainfall trigger (landslide_trigger.py): Kashmir Himalaya curve I = 73.90 D^-0.79,
    as storm totals (mm) for 24, 48 and 72 h."""
    from .landslide_trigger import kashmir_id_threshold_mm_hr
    return {d: kashmir_id_threshold_mm_hr(d) * d for d in (24, 48, 72)}


LS_RAIN_GATE_MM = 25          # the NCOP matrix is only applied on days with at least "local flooding" rain
AV_CRITICAL_MM = 30           # EAWS / Varsom: 30-50 cm new snow in 1-3 days is a critical load
AV_POOR_MM = 10               # ... 10-20 cm already critical in poor conditions (weak layers, wind, cold)
ADVISORY = ["Normal", "Watch", "Warning"]


def _point_values(key, lon, lat, grids):
    """Each frame's forecast value at each point, read from the point's own forecast cell.

    Shared by every point network NCOP rates - the national table and the OpenStreetMap local
    network - so neither can drift from the other on how a value is read.
    """
    idx = _points_on_grid(lon, lat)
    vals = []
    for grid in grids:
        flat = np.asarray(grid, np.float32).ravel()
        v = np.where(idx >= 0, flat[np.maximum(idx, 0)], np.nan)
        if key == "ecmwf_precip_type":
            cat = np.clip(np.nan_to_num(np.rint(v), nan=0).astype(int), 0, 7)
            v = np.asarray(PTYPE_SEVERITY, np.float32)[cat]
        vals.append(np.nan_to_num(v))
    return vals


def _point_levels(key, spec, vals, ls_cls, av_cls, T):
    """(impact level, screening advisory, intensity-duration ratio) per frame, for ANY network.

    This is the ONE place a road level is decided. The local OpenStreetMap network is rated by
    calling it with that network's own terrain classes - identical thresholds, identical rules -
    so a provincial road and a national highway can never be rated by two different standards.
    """
    out = []
    for fi, v in enumerate(vals):
        lv = np.searchsorted(np.asarray(spec["bounds"], np.float32), v, side="right").astype(np.int8)
        adv = np.zeros(len(v), np.int8)
        ratio = None
        if T is not None:                                        # rainfall-triggered landslides (NCOP L4 rules)
            d2 = v + (vals[fi - 1] if fi >= 1 else 0)
            d3 = d2 + (vals[fi - 2] if fi >= 2 else 0)
            ratio = np.maximum.reduce([v / T[24], d2 / T[48], d3 / T[72]])
            exceeded = ratio >= 1
            rainy = v >= LS_RAIN_GATE_MM
            adv = np.where(exceeded & (ls_cls == 3), 2, np.where(exceeded | (rainy & (ls_cls == 3)), 1, 0)).astype(np.int8)
        elif key == "ecmwf_snowfall":                            # avalanches onto the road
            cum3 = v + (vals[fi - 1] if fi >= 1 else 0) + (vals[fi - 2] if fi >= 2 else 0)
            terr = av_cls > 0
            adv = np.where(terr & (av_cls >= 2) & (cum3 >= AV_CRITICAL_MM), 2,
                           np.where(terr & (((av_cls >= 2) & (cum3 >= AV_POOR_MM)) | (cum3 >= AV_CRITICAL_MM)), 1, 0)).astype(np.int8)
        out.append((lv, adv, ratio))
    return out


def osm_road_levels(key, grids):
    """(level, advisory) per frame for the local OpenStreetMap network, or None.

    Deliberately NOTHING else: no per-road record, no national total, no static table. The report's
    road section stays the national network's, exactly as it was. road_impacts() builds a per-road
    record with a `road == r` mask for every road, which is O(roads x points) - running that over
    twenty thousand local roads would cost billions of operations for a table nobody reads. What
    the board needs from this network is a level at each point, which is cheap.

    None when the network has never been built, which is the normal state until
    `manage.py build_osm_road_points` has been run. Nothing downstream may require it.
    """
    spec = ROAD_SPECS.get(key)
    if spec is None:
        return None
    try:
        from . import osm_road_points
        P = osm_road_points.points()
    except Exception:                                   # noqa: BLE001 - an absent network is normal
        log.warning("local road network could not be read", exc_info=True)
        return None
    if P is None:
        return None
    vals = _point_values(key, P["lon"], P["lat"], grids)
    T = _id_thresholds_mm() if key == "ecmwf_total_precip" else None
    return [(lv, adv) for lv, adv, _ in
            _point_levels(key, spec, vals, P["ls_class"], P["av_class"], T)]


def road_impacts(key, grids):
    """Per frame: road records + national totals, per-point (impact level, advisory) for the maps,
    the road spec and the road list with its static susceptibility. None when not applicable/ready."""
    spec = ROAD_SPECS.get(key)
    P = road_points()
    if spec is None or P is None:
        return None
    L = len(spec["bounds"]) + 1
    vals = _point_values(key, P["lon"], P["lat"], grids)
    roads = P["roads"]
    nroads = len(roads)
    km, road, elev, slope = P["km"], P["road"].astype(np.int64), P["elev"], P["slope"]
    high = np.nan_to_num(elev) >= 2000
    ls_cls, av_cls = P["ls_class"], P["av_class"]
    unstable = np.nan_to_num(P["fs"], nan=9) < 1.0
    rock = P["rockfall"] > 0
    dist = P["district"]
    dnames = [m["name"] for m in raster()["meta"]]
    T = _id_thresholds_mm() if key == "ecmwf_total_precip" else None
    recs, levels = [], []
    names = P.get("places") or []
    place = P.get("place")
    road_idx = [np.nonzero(road == r)[0] for r in range(nroads)]
    lon_, lat_ = P["lon"].astype(np.float64), P["lat"].astype(np.float64)

    def stretches(mask, r, v):
        """Longest continuous affected stretches of road r: [{km, from, to, max, elev_max}] (top 3)."""
        ids = road_idx[r][mask[road_idx[r]]]
        if not len(ids):
            return []
        gap = np.hypot(np.diff(lon_[ids]) * 111.32 * np.cos(np.radians(lat_[ids[1:]])), np.diff(lat_[ids]) * 110.57)
        cuts = np.nonzero((np.diff(ids) > 1) & (gap > 2 * ROAD_STEP_KM + 0.5))[0] + 1
        out = []
        for run in np.split(ids, cuts):
            length = float(km[run].sum())
            if length < 1.0:
                continue
            nm = [names[place[i]] for i in run if place is not None and place[i] >= 0 and place[i] < len(names) and names[place[i]]]
            out.append({"km": round(length, 1), "from": nm[0] if nm else None, "to": nm[-1] if nm else None,
                        "max": round(float(v[run].max()), 1), "elev_max": int(np.nan_to_num(elev[run]).max())})
        out.sort(key=lambda x: -x["km"])
        return out[:3]

    def per_road(mask):
        return np.bincount(road[mask], weights=km[mask], minlength=nroads)

    def where(mask, r):
        m = mask & (road == r) & (dist >= 0)
        if not m.any():
            return []
        dk = np.bincount(dist[m], weights=km[m])
        top = np.argsort(-dk)[:4]
        return [dnames[i] for i in top if dk[i] >= 0.5]

    for fi, (lv, adv, ratio) in enumerate(_point_levels(key, spec, vals, ls_cls, av_cls, T)):
        v = vals[fi]
        levels.append((lv, adv))
        by_level = np.bincount(road * L + lv, weights=km, minlength=nroads * L).reshape(nroads, L)
        vmax = np.zeros(nroads)
        np.maximum.at(vmax, road, v)
        extra = {}
        if spec.get("high_from") is not None:
            m = high & (lv >= spec["high_from"])
            extra["km_high"] = per_road(m)
        if T is not None:
            extra["km_ls_warning"], extra["km_ls_watch"] = per_road(adv == 2), per_road(adv == 1)
            extra["km_rockfall"] = per_road(rock & (adv >= 1))
            extra["km_unstable"] = per_road(unstable & (adv >= 1))
            rmax = np.zeros(nroads)
            np.maximum.at(rmax, road, ratio)
        if key == "ecmwf_snowfall":
            extra["km_av_warning"], extra["km_av_watch"] = per_road(adv == 2), per_road(adv == 1)
        roads_out = {}
        active = (by_level[:, 1:].sum(axis=1) >= 0.5) | (per_road(adv >= 1) >= 0.5)
        for r in np.nonzero(active)[0]:
            rec = {"km": [round(float(x), 1) for x in by_level[r]], "max": round(float(vmax[r]), 1)}
            for k2, arr in extra.items():
                if arr[r] >= 0.05:
                    rec[k2] = round(float(arr[r]), 1)
            if T is not None:
                rec["id_ratio"] = round(float(rmax[r]), 2)
            top_r = int(lv[road_idx[r]].max())
            if top_r >= 1:
                rec["stretches"] = stretches(lv >= top_r, r, v)              # where it is worst on this road
            if (adv[road_idx[r]] >= 1).any():
                rec["danger_stretches"] = stretches(adv >= 1, r, v)          # where landslides / snow slides are likely
            if (adv[road == r] >= 1).any():
                rec["where"] = where(adv >= 1, r)
            elif spec.get("high_from") is not None and (lv[road == r] >= spec["high_from"]).any():
                rec["where"] = where(lv >= spec["high_from"], r)
            else:
                rec["where"] = where(lv >= 1, r)
            roads_out[str(int(r))] = rec
        national = {"km": [round(float(x), 1) for x in by_level.sum(axis=0)]}
        for k2, arr in extra.items():
            national[k2] = round(float(arr.sum()), 1)
        recs.append({"roads": roads_out, "national": national})

    # Static susceptibility of each road (km by class; source of the class).
    static = []
    for r in range(nroads):
        m = road == r
        static.append({
            "ls_km": [round(float(km[m & (ls_cls == c)].sum()), 1) for c in (1, 2, 3)],
            "ls_pilot_km": round(float(km[m & (P["ls_src"] == 1)].sum()), 1),
            "av_km": [round(float(km[m & (av_cls == c)].sum()), 1) for c in (1, 2, 3)],
            "av_pilot_km": round(float(km[m & (P["av_src"] == 1)].sum()), 1),
            "rockfall_km": round(float(km[m & rock].sum()), 1),
            "unstable_km": round(float(km[m & unstable].sum()), 1),
            "elev_max": int(np.nanmax(np.where(m, elev, np.nan))) if m.any() else None,
        })
    road_list = [{**rd, **st} for rd, st in zip(roads, static)]
    src_ls, src_av = P["ls_src"], P["av_src"]
    coverage = {
        "total_km": round(float(km.sum()), 1),
        "ls_pilot_km": round(float(km[src_ls == 1].sum()), 1), "ls_settlement_km": round(float(km[src_ls == 3].sum()), 1),
        "ls_slope_km": round(float(km[src_ls == 2].sum()), 1),
        "av_pilot_km": round(float(km[src_av == 1].sum()), 1), "av_terrain_km": round(float(km[src_av == 2].sum()), 1),
        "av_ground_km": round(float(km[av_cls > 0].sum()), 1),
        "named_share": round(float((P["place"] >= 0).mean()) if P.get("place") is not None else 0.0, 3),
    }
    out_spec = {**spec, "colors": ROAD_COLORS, "sources": ROAD_SOURCES, "step_km": ROAD_STEP_KM, "coverage": coverage,
                "maps": EXTRA_MAPS.get(key, []),
                "network": "GCOP national road table (NHA): infrastructure_global:highways + motorways",
                "advisory": ADVISORY}
    if T is not None:
        out_spec["trigger"] = {"curve": "I = 73.90 D^-0.79 (Kashmir Himalaya; NCOP landslide_trigger.py)",
                               "totals_mm": {str(k): round(v, 1) for k, v in T.items()}, "rain_gate_mm": LS_RAIN_GATE_MM}
    if key == "ecmwf_snowfall":
        out_spec["avalanche_trigger"] = {"critical_mm_3day": AV_CRITICAL_MM, "poor_conditions_mm_3day": AV_POOR_MM}
    return recs, levels, out_spec, road_list


# ------------------------------------------------ static susceptibility at road points (NCOP's own models)
# Inside NCOP's landslide pilot catchments the road point takes NCOP's own result:
#   landslide: the smoothed susceptibility score NCOP serves for that catchment
#     (literature AHP, or the calibrated model where one was approved — Hunza),
#     split low / medium / high with NCOP's natural-breaks function
#     (landslide_model.static_susceptibility_summary does exactly this);
#   rockfall flag and infinite-slope factor of safety (FS < 1 = unstable);
#   avalanche: NCOP's avalanche_model score, split the same way.
# Elsewhere (no NCOP model yet) a terrain screening with NCOP's own documented rules:
#   landslide: hillside slope within 300 m — low < 15°, medium 15-25°, high >= 25°;
#   avalanche: avalanche_model's gates applied to the terrain a path can come from - ground
#     >= 2,500 m within 1 km of the road and 25-50 deg release slopes on >= 20 % of that land - and
#     its scoring (slope 0.40 peaking 30-45 deg, times the release share; elevation 0.25; aspect
#     0.20 north/south-facing; concavity 0.15), classes by natural breaks.
# Source per point: 1 = NCOP pilot model, 2 = terrain screening.
def _susceptibility_at(lon, lat, terrain, hi=None):
    from . import avalanche_model as av
    from . import flood_model, landslide_model
    n = len(lon)
    ls_class = np.zeros(n, np.int8)
    ls_src = np.zeros(n, np.int8)
    rockfall = np.zeros(n, np.int8)
    fs = np.full(n, np.nan, np.float32)
    av_class = np.zeros(n, np.int8)
    av_src = np.zeros(n, np.int8)

    def sample(path, xs, ys):
        with flood_model._gdal_lock():
            arr, gt, _, nodata, w, h = flood_model._read_raster_array(path)
        c = np.floor((xs - gt[0]) / gt[1]).astype(int)
        r = np.floor((ys - gt[3]) / gt[5]).astype(int)
        inside = (c >= 0) & (c < w) & (r >= 0) & (r < h)
        v = np.full(len(xs), np.nan)
        v[inside] = arr[r[inside], c[inside]]
        if nodata is not None:
            v[v == nodata] = np.nan
        valid = arr != nodata if nodata is not None else np.isfinite(arr)
        return v, arr, valid

    def classes(v, arr, valid):
        breaks = flood_model._local_natural_breaks(arr[valid])
        z = np.zeros(len(v), np.int8)
        ok = np.isfinite(v)
        z[ok] = np.where(v[ok] < breaks[0], 1, np.where(v[ok] < breaks[1], 2, 3))
        return z

    root = os.path.join(settings.MEDIA_ROOT, "landslide_model")
    pilots = [k for k in getattr(landslide_model, "PILOT_CATCHMENTS", {}) if os.path.isdir(os.path.join(root, k))]
    for key in pilots:
        folder = os.path.join(root, key)
        try:
            tag = landslide_model._score_tag(True, None, key)
        except Exception:
            tag = "lite"
        path = os.path.join(folder, f"susceptibility_smoothed_{tag}.tif")
        if not os.path.exists(path):
            path = os.path.join(folder, "susceptibility_smoothed_lite.tif")
        if not os.path.exists(path):
            continue
        try:
            v, arr, valid = sample(path, lon, lat)
            hit = np.isfinite(v)
            if not hit.any():
                continue
            z = classes(v, arr, valid)
            ls_class[hit], ls_src[hit] = z[hit], 1
            for name, target in (("rockfall_flag.tif", "rock"), ("infinite_slope_fs.tif", "fs")):
                pth = os.path.join(folder, name)
                if os.path.exists(pth):
                    vv, _, _ = sample(pth, lon, lat)
                    if target == "rock":
                        rockfall[hit & (np.nan_to_num(vv) >= 1)] = 1
                    else:
                        fs[hit & np.isfinite(vv)] = vv[hit & np.isfinite(vv)]
            avp = os.path.join(settings.MEDIA_ROOT, "avalanche_model", key, "avalanche_score.tif")
            if os.path.exists(avp):
                va, arra, valida = sample(avp, lon, lat)
                # inside the catchment, outside the avalanche gate = no avalanche terrain (class 0) per NCOP
                av_src[hit] = 1
                if valida.any():
                    za = classes(va, arra, valida)
                    av_class[hit] = za[hit]
        except Exception:
            log.warning("road susceptibility: pilot %s skipped", key, exc_info=True)

    # Next: NCOP's national settlement landslide index (gcop:settlements.hi_landslide, 0-4) of the
    # places within 2 km of the road: 0-1 low, 2 medium, 3-4 high.
    slope = terrain["slope"]
    if hi is not None:
        rest = (ls_src == 0) & (hi >= 0)
        ls_class[rest] = np.where(hi[rest] >= 3, 3, np.where(hi[rest] == 2, 2, 1))
        ls_src[rest] = 3
    # Last: terrain screening where neither covers the road.
    rest = ls_src == 0
    ls_class[rest] = np.where(np.isnan(slope[rest]), 0, np.where(slope[rest] >= 25, 3, np.where(slope[rest] >= 15, 2, 1)))
    ls_src[rest] = 2
    rest = av_src == 0
    # Avalanche terrain: release ground (25-50 deg, NCOP's gate) on at least a fifth of the land within
    # 1 km of the road, reaching NCOP's 2,500 m elevation gate there.
    rel_frac, rel_slope, elev_1km = (np.nan_to_num(terrain[k]) for k in ("release_frac", "release_slope", "elev_1km"))
    gate = rest & (elev_1km >= av.AVALANCHE_ELEVATION_GATE_M) & (rel_frac >= 0.2)
    if gate.any():
        sl = rel_slope[gate]
        s_score = np.clip(np.where(sl < av.AVALANCHE_SLOPE_PEAK_MIN_DEG,
                                   (sl - av.AVALANCHE_SLOPE_GATE_MIN_DEG) / (av.AVALANCHE_SLOPE_PEAK_MIN_DEG - av.AVALANCHE_SLOPE_GATE_MIN_DEG),
                                   np.where(sl > av.AVALANCHE_SLOPE_PEAK_MAX_DEG,
                                            1 - (sl - av.AVALANCHE_SLOPE_PEAK_MAX_DEG) / (av.AVALANCHE_SLOPE_GATE_MAX_DEG - av.AVALANCHE_SLOPE_PEAK_MAX_DEG), 1.0)), 0, 1)
        el = elev_1km[gate]
        e_score = np.clip((el - el.min()) / max(el.max() - el.min(), 1), 0, 1)
        a_score = np.abs(np.cos(np.radians(np.nan_to_num(terrain["aspect_1km"][gate]))))
        cv = np.nan_to_num(terrain["concavity"][gate])
        c_score = np.clip((cv - cv.min()) / max(cv.max() - cv.min(), 1e-6), 0, 1)       # hollow / gully = accumulates snow
        w = av.AVALANCHE_FACTOR_WEIGHTS
        # slope sub-score weighted by how much release ground there is (one steep cell is not a path)
        s_score = s_score * np.clip(rel_frac[gate] / 0.5, 0, 1)
        score = w["slope"] * s_score + w["elevation"] * e_score + w["aspect"] * a_score + w["curvature"] * c_score
        breaks = flood_model._local_natural_breaks(score)
        av_class[gate] = np.where(score < breaks[0], 1, np.where(score < breaks[1], 2, 3))
    av_src[rest] = 2
    return {"ls_class": ls_class, "ls_src": ls_src, "rockfall": rockfall, "fs": fs, "av_class": av_class, "av_src": av_src}


# ============================================================ fallback weekly outlook (PMD NWFC unreachable)
# PMD's NWFC weekly outlook comes through GCOP, which cannot reach weather.gov.pk (Cloudflare). This
# writes the same shape ({days: [{date, outlook}], issue_date}) from the live ECMWF district values
# above: one short paragraph per day naming provinces, districts and hazards in the words PMD uses
# (rain, heavy rain, snowfall, gusty winds, hot weather), so the Provincial Forecast story and the
# PMD Overview keep working. It is labelled as an ECMWF forecast, never as PMD's outlook.
OUTLOOK_PROVINCES = {"KHYBER PAKHTUNKHWA": "Khyber Pakhtunkhwa", "GILGIT BALTISTAN": "Gilgit-Baltistan", "PUNJAB": "Punjab",
                     "SINDH": "Sindh", "BALOCHISTAN": "Balochistan", "AZAD KASHMIR": "Azad Jammu and Kashmir",
                     "FEDERAL CAPITAL": "Islamabad"}
OUTLOOK_KEYS = ("ecmwf_total_precip", "ecmwf_snowfall", "heat_index_fc", "ecmwf_cyclone")


def _outlook_docs(wait_s=120):
    """The ECMWF report docs the outlook needs (building them if necessary)."""
    t0 = time.time()
    while True:
        docs = {k: (_cache.get(k) or (None, None))[1] for k in OUTLOOK_KEYS}
        missing = [k for k, d in docs.items() if d is None]
        if not missing or time.time() - t0 > wait_s:
            return docs
        for k in missing:
            report(k)                                    # starts the build in the background
        time.sleep(3)


def _join(names, n=4):
    names = list(names)[:n]
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def ecmwf_outlook(days=7):
    docs = _outlook_docs()
    R = raster()
    prov_of = [OUTLOOK_PROVINCES.get((m.get("province") or "").strip().upper().replace("_", " ")) for m in R["meta"]]
    names = [m["name"] for m in R["meta"]]
    by_date = {}

    def frames(doc):
        return [] if not doc else [(f["date"], doc["records"][i]) for i, f in enumerate(doc["frames"])]

    def grouped(idx):
        g = {}
        for i in idx:
            if prov_of[i]:
                g.setdefault(prov_of[i], []).append(i)
        return g

    def phrase(g, key):
        return "; ".join(f"{p} ({_join(sorted((names[i] for i in ids), key=lambda nm: -key(nm))) })" for p, ids in g.items())

    # ECMWF total precipitation counts snow as water: rain alone = total minus snowfall (same days, same
    # districts), so snowy districts are not also reported as rainy, and heavy-rain lines use rain only.
    snow_by_date = {date: rec["mean"] for date, rec in frames(docs["ecmwf_snowfall"])}
    for date, rec in frames(docs["ecmwf_total_precip"]):
        snow = snow_by_date.get(date) or [0] * len(rec["mean"])
        rain = [None if v is None else max(0.0, v - (snow[i] or 0)) for i, v in enumerate(rec["mean"])]
        wet = [i for i, v in enumerate(rain) if v is not None and v >= 2]
        heavy = [i for i in wet if rain[i] >= 25]
        vheavy = [i for i in wet if rain[i] >= 50]
        parts = by_date.setdefault(date, [])
        if wet:
            order = {names[i]: rain[i] for i in wet}
            parts.append(f"Rain is expected in {phrase(grouped(sorted(wet, key=lambda i: -rain[i])[:12]), order.get)}.")
        if heavy:
            parts.append(f"Heavy rain (25 mm or more on average) is likely in {_join([names[i] for i in sorted(heavy, key=lambda i: -rain[i])])}.")
        if vheavy:
            parts.append(f"Very heavy rain (50 mm or more) in {_join([names[i] for i in vheavy])} may cause flash flooding in streams and nullahs.")
    for date, rec in frames(docs["ecmwf_snowfall"]):
        mean, lvl = rec["mean"], rec.get("level") or []
        snowy = [i for i, v in enumerate(mean) if v is not None and v >= 1]
        heavy = [i for i in snowy if lvl and lvl[i] >= 3]
        parts = by_date.setdefault(date, [])
        if snowy:
            order = {names[i]: mean[i] for i in snowy}
            parts.append(f"Snowfall is expected over the hills of {phrase(grouped(sorted(snowy, key=lambda i: -mean[i])[:12]), order.get)}.")
        if heavy:
            parts.append(f"Heavy snowfall (10 cm or more) is likely in {_join([names[i] for i in sorted(heavy, key=lambda i: -mean[i])])}; high passes may close.")
    for date, rec in frames(docs["ecmwf_cyclone"]):
        mx, lvl = rec["max"], rec.get("level") or []
        windy = [i for i, v in enumerate(lvl) if v >= 1]
        if windy:
            by_date.setdefault(date, []).append(
                f"Strong gusty winds (62 km/h or more) are expected in {_join([names[i] for i in sorted(windy, key=lambda i: -(mx[i] or 0))])}.")
    for date, rec in frames(docs["heat_index_fc"]):
        mx, lvl = rec["max"], rec.get("level") or []
        hot = [i for i, v in enumerate(lvl) if v >= 2]
        if hot:
            word = "Heatwave conditions" if any(lvl[i] >= 3 for i in hot) else "Hot weather"
            by_date.setdefault(date, []).append(
                f"{word} (feels like 32 °C or more in the afternoon) in {_join([names[i] for i in sorted(hot, key=lambda i: -(mx[i] or 0))])}.")
    today = datetime.now(timezone(timedelta(hours=5))).date()
    out = []
    for date in sorted(by_date):
        d = datetime.fromisoformat(date).date()
        if d < today or len(out) >= days:
            continue
        text = " ".join(by_date[date]) or "Mainly dry weather is expected in most parts of the country."
        if by_date[date]:
            text += " Mainly dry weather elsewhere."
        out.append({"date": f"{d.day} {d:%B}, {d.year} {d:%A}", "outlook": text})
    # days with nothing in any layer still get a line, so the week has no gaps
    run = (docs.get("ecmwf_total_precip") or {}).get("run") or ""
    try:
        run_txt = datetime.fromisoformat(run).strftime("%d %b %Y %H UTC")
    except ValueError:
        run_txt = run
    return {"days": out, "issue_date": f"ECMWF forecast run {run_txt} (PMD outlook unavailable)",
            "source": "Written by NCOP from the ECMWF IFS open forecast (district averages) — PMD's NWFC weekly outlook could not be reached",
            "fallback": True}


_OUTLOOK = {"at": 0.0, "doc": None}


class EcmwfOutlookView(View):
    """GET /api/pmd/nwfc/weekly-outlook/ - PMD-shaped weekly outlook written from the ECMWF forecast
    (the fallback used when GCOP cannot reach PMD's NWFC)."""

    def get(self, request):
        if _OUTLOOK["doc"] is None or time.time() - _OUTLOOK["at"] > CACHE_S:
            try:
                _OUTLOOK["doc"] = ecmwf_outlook()
                _OUTLOOK["at"] = time.time()
            except Exception as e:
                log.warning("ECMWF outlook failed", exc_info=True)
                if _OUTLOOK["doc"] is None:
                    return JsonResponse({"error": "outlook unavailable", "detail": str(e)[:200]}, status=503)
        r = JsonResponse(_OUTLOOK["doc"])
        r["Cache-Control"] = "private, max-age=600"
        return r
