"""
A RATABLE road network for Pakistan beyond the national highways, from OpenStreetMap.

The gap this closes, in one sentence: NCOP can NAME and RATE 11,363 km of road and no more.

Everything the Decision Board says about a road stretch - its class for the day, the snow-slide
screening beside it, the slope under it, "likely closed above 2,000 m" - comes from the GCOP
national table (NHA motorways and national highways) sampled every 500 m into 66,737 points, each
carrying terrain sampled once from SRTM through Earth Engine. That is the ONLY network with a
forecast value and a terrain class at its own points. OpenStreetMap's 613,023 km is drawn on the
map and counted per 2.8 km exposure pixel, but it cannot be rated or named, so 46 districts - and
every district whose evacuation route is a provincial road - got "no national highway or motorway
runs through here".

This module builds a second point network, in exactly the shape district_reports.road_points()
returns, from the same monthly Geofabrik extract osm_roads.py already reads. It is kept SEPARATE
from the national table on purpose:

  - the national table's N- and M- codes are official; OSM names are community names, and a card
    must be able to say which it is quoting;
  - district_reports.road_impacts() builds a per-road record with a `road == r` mask per road,
    which is O(roads x points); running that over twenty thousand local roads would cost billions
    of operations, so this network gets levels and geometry but no per-road report table;
  - the two build on different cadences (WFS table vs. monthly extract), and this one being
    absent must never break a report.

WHICH CLASSES, and why. Only the classes that carry THROUGH traffic between settlements - trunk,
primary and secondary, with their link roads - which is what a convoy, an ambulance or an
evacuation bus uses when a motorway is shut. That cut-off was MEASURED, not assumed, on the
14 December 2026 extract:

    trunk + primary + secondary    67,021 km   153,845 points   163/163 districts   46/46 gained
    + tertiary                    161,016 km   354,500 points   163/163 districts   46/46 gained
    all vehicle classes           626,872 km   2.3 M+ points

The three reach every district in Pakistan and give a rateable, nameable road to all 46 districts
that have no national road point whatever - which is the entire gap this module exists to close.
Tertiary would cost 2.3 times the points, 2.3 times the Earth Engine terrain job and about 24 MB
in memory for ZERO extra district coverage, so it is off. residential, service, unclassified,
living_street and track are the last mile and the great majority of the 626,872 km; a forecast
read from a 25 km cell says nothing different about them than about the road they hang off. All of
them stay drawn (the board's OpenFreeMap tiles) and counted (osm_roads.py's per-pixel kilometres);
they are simply not pretended to be rated. `python manage.py build_osm_road_points --dry-run`
reprints that whole table so the cut-off can be re-checked against a newer extract.

Optimized the same way osm_roads.py is:
  - the 160 MB extract is read by a management command, never by the web process;
  - one interleaved pass, keeping only the kept classes' node lists;
  - terrain is sampled once through district_reports._terrain_cached, which keys the result to the
    exact point set, so re-running the build without new OSM data makes NO Earth Engine call;
  - the result is a few MB of .npz, loaded lazily and only when a board layer asks for it.

Run: python manage.py build_osm_road_points --dry-run     (measure the classes, no Earth Engine)
     python manage.py build_osm_road_points               (download, then build)
     python manage.py build_osm_road_points --pbf FILE    (a file already on disk)
"""

import json
import logging
import os
import re
import threading
import time
import uuid

import numpy as np

from . import district_reports as dr
from . import osm_roads

log = logging.getLogger(__name__)

VERSION = 1
FILE = "_osm_road_points_v1.npz"
META = "_osm_road_points_meta_v1.json"
# The SAME sampling step as the national network, so the two can be drawn and counted together
# without reweighting anything.
STEP_KM = dr.ROAD_STEP_KM

# The class codes, fixed in this order forever so a stored `cls` array keeps its meaning even if
# the sampled set below ever changes.
CLASSES = ("trunk", "primary", "secondary", "tertiary")
# What is actually sampled, CHOSEN BY MEASUREMENT (14 December 2026, Geofabrik extract):
#   trunk + primary + secondary   67,021 km, 153,845 points, reaches 163/163 districts and gives
#                                 a rateable, nameable road to ALL 46 districts that have no
#                                 national road point at all;
#   + tertiary                   161,016 km, 354,500 points - 2.3x the points, 2.3x the Earth
#                                 Engine terrain job and about 24 MB in memory, for ZERO extra
#                                 district coverage. It adds density inside districts that are
#                                 already covered, not reach.
# The gap this feature exists to close was fully closed by the three, which is why tertiary was
# off until 29 December 2026.
#
# WHY IT IS ON NOW. The question changed. Reach was the original question and tertiary answered
# none of it; DEPTH is the question the Decision Board now asks of this network, and tertiary is
# most of the answer. Three things made the old trade stop holding:
#   - the board rates four hazards against roads, and the newest of them - low visibility in fog -
#     is a PUNJAB PLAIN hazard. The fog belt is flat, densely roaded farmland where the through
#     routes are a small share of what people drive: on the 28 Dec run the whole rated network
#     carried 2,397 km of high-chance fog, and the national table carried 187 km of it;
#   - the alert sheets now name the roads a hazard lands on, so the depth of the network is read
#     directly by an operator rather than only summed into a kilometre figure;
#   - the points still fit under MAX_POINTS, the terrain job is one-off and cached against the
#     point set, and the memory cost is about 24 MB in a process that already holds the forecast
#     rasters.
# What it buys, measured on the 29 Dec extract: 161,159 km against 67,021 km - 2.4 times the road -
# and the named tertiary routes that a district road closure is actually about. What it costs is
# recorded in the same table and has not changed. Links come with their parent class.
KEEP = ("trunk", "primary", "secondary", "tertiary")
LINKS = {f"{c}_link": c for c in KEEP}
CLASS_CODE = {c: i for i, c in enumerate(CLASSES)}
CLASS_LABEL = {
    "trunk": "Trunk road",
    "primary": "Primary road",
    "secondary": "Secondary road",
    "tertiary": "Tertiary road",
}
# A sanity ceiling. If an extract ever yields more than this, something is wrong with the filter
# and the build refuses rather than starting a huge Earth Engine job on bad input.
#
# 400,000 was chosen when the build was 155,163 points. With tertiary on it is 361,953 - measured
# 29 December 2026, and MORE than the 322,318 a kilometres-divided-by-step estimate predicts,
# because each way is sampled along its own length and keeps a point at both ends. That left
# under 10% of headroom, so a newer Geofabrik extract with a few thousand more tertiary roads
# would have been refused outright rather than built. Raised to 500,000, which still sits far
# below the thing this guard exists to refuse: dropping the class filter altogether yields
# 626,872 km on over 2.3 million points.
MAX_POINTS = 500_000

# GDAL's OSM driver exposes only osm_id, name, highway, waterway, aerialway, barrier, man_made,
# z_order and other_tags on the `lines` layer. `ref` - the N-35 an operator actually says out loud
# - is NOT a field; it sits in the other_tags hstore, and so does name:en. Measured on this extract:
# 772 of 2,556 sampled trunk/primary/secondary ways carry a ref, and many names are Urdu-only.
_TAGS = re.compile(r'"([^"]+)"=>"([^"]*)"')
_LATIN = re.compile(r"[A-Za-z]")

SOURCES = [
    "OpenStreetMap contributors, Geofabrik Pakistan extract (ODbL) - the trunk, primary, secondary "
    "and tertiary network, sampled every 500 m; the same data the sidebar's Road Network & Surface "
    "layer and the board's own road underlay draw.",
    "Terrain: SRTM 90 m (CGIAR/SRTM90_V4) through Earth Engine, sampled once per point and cached "
    "with the network - the same fields, the same radii and the same thresholds as the national "
    "network's, so a local road and a national highway are rated by identical rules.",
]

_S = {"data": None, "failed_at": 0.0, "building": False}
_lock = threading.Lock()


def _path():
    return os.path.join(dr._root(), FILE)


def _meta_path():
    return os.path.join(dr._root(), META)


def _base_class(highway):
    """trunk_link -> trunk; anything not kept -> None."""
    if highway in KEEP:                  # KEEP, not CLASS_CODE: the codes cover more than is sampled
        return highway
    return LINKS.get(highway)


def _road_key(ref, name, cls):
    """How way fragments are grouped into one named road.

    `ref` first, because that is what an operator says out loud - N-35, S-1 - and because one
    ref covers the dozens of fragments OSM splits a highway into. Then the name. A way with
    neither is grouped per class within its own 0.1 deg cell, so an unnamed link does not join
    every other unnamed link in the country into one impossible 'road'.
    """
    ref = (ref or "").strip().split(";")[0].strip()
    name = (name or "").strip()
    if ref:
        return ("ref", ref, cls)
    if name:
        return ("name", name, cls)
    return None


def measure(pbf, progress_every=200000):
    """Kilometres and way counts per highway class, with no Earth Engine call and no sampling.

    This is what the class cut-off is chosen from. It reads the same extract and the same window
    as the real build, so the numbers it prints are the numbers the build would act on.
    """
    ds, layer = _open(pbf)
    t0, seen = time.time(), 0
    km_by, ways_by = {}, {}
    while True:
        feat = _next(ds)
        if feat is None:
            break
        seen += 1
        if progress_every and seen % progress_every == 0:
            log.info("OSM road points (measure): %d ways, %.0f s", seen, time.time() - t0)
        highway = feat.GetFieldAsString("highway")
        if not highway:
            continue
        geom = feat.GetGeometryRef()
        if geom is None:
            continue
        pts = geom.GetPoints()
        if not pts or len(pts) < 2:
            continue
        xy = np.asarray(pts, np.float64)
        a, b = xy[:-1, :2], xy[1:, :2]
        midlat = np.radians((a[:, 1] + b[:, 1]) / 2)
        km = float(np.hypot((b[:, 0] - a[:, 0]) * 111.32 * np.cos(midlat),
                            (b[:, 1] - a[:, 1]) * 110.57).sum())
        km_by[highway] = km_by.get(highway, 0.0) + km
        ways_by[highway] = ways_by.get(highway, 0) + 1
    ds = None
    kept_km = sum(v for k, v in km_by.items() if _base_class(k))
    return {
        "seconds": round(time.time() - t0, 1), "ways_read": seen,
        "km_by_class": {k: round(v, 1) for k, v in sorted(km_by.items(), key=lambda x: -x[1])},
        "ways_by_class": ways_by,
        "kept_classes": list(KEEP) + sorted(LINKS),
        "kept_km": round(kept_km, 1),
        "all_vehicle_km": round(sum(v for k, v in km_by.items() if k in osm_roads.ROAD_CLASSES), 1),
        "points_at_step": int(round(kept_km / STEP_KM)),
    }


def _open(pbf):
    """The extract's `lines` layer, opened exactly the way osm_roads.py has to open it."""
    from osgeo import gdal
    gdal.UseExceptions()
    gdal.SetConfigOption("OSM_MAX_TMPFILE_SIZE", "512")
    gdal.SetConfigOption("OSM_COMPRESS_NODES", "YES")
    # Interleaved reading at the DATASET level is required by the OSM driver: iterating one layer
    # on its own stops early once the driver's buffers for the other layers fill up.
    gdal.SetConfigOption("OGR_INTERLEAVED_READING", "YES")
    ds = gdal.OpenEx(pbf, gdal.OF_VECTOR)
    if ds is None:
        raise RuntimeError(f"GDAL could not open {pbf}")
    layer = ds.GetLayerByName("lines")
    if layer is None:
        raise RuntimeError("the extract has no 'lines' layer")
    layer.SetSpatialFilterRect(dr._WIN["west"], dr._WIN["south"], dr._WIN["east"], dr._WIN["north"])
    for i in range(ds.GetLayerCount()):
        ds.GetLayer(i).ResetReading()
    return ds, layer


def _next(ds):
    """The next feature of the `lines` layer, or None at the end."""
    while True:
        got = ds.GetNextFeature()
        if not got:
            return None
        feat, from_layer = (got + [None])[:2] if isinstance(got, list) else (got, None)
        if feat is None:
            return None
        if from_layer is not None and from_layer.GetName() != "lines":
            continue
        return feat


def geometry(pbf, progress_every=200000):
    """(roads, lon, lat, km, road id, class code) for the kept classes, sampled every STEP_KM.

    Points of one road are consecutive, so the board can merge neighbours into a line without
    ever joining across a gap in the sampling.
    """
    ds, _ = _open(pbf)
    t0, seen, kept = time.time(), 0, 0
    index, roads = {}, []
    lon_all, lat_all, km_all, rid_all, cls_all = [], [], [], [], []
    while True:
        feat = _next(ds)
        if feat is None:
            break
        seen += 1
        if progress_every and seen % progress_every == 0:
            log.info("OSM road points: %d ways read, %d kept, %.0f s", seen, kept, time.time() - t0)
        cls = _base_class(feat.GetFieldAsString("highway"))
        if cls is None:
            continue
        geom = feat.GetGeometryRef()
        if geom is None:
            continue
        pts = geom.GetPoints()
        if not pts:
            continue
        lon, lat, seg_km = _resample(pts)     # the same densification, at THIS module's step
        if lon is None:
            continue
        tags = dict(_TAGS.findall(feat.GetFieldAsString("other_tags") or ""))
        name = (feat.GetFieldAsString("name") or "").strip()
        # Where the name is Urdu-only and OSM also carries a Latin one, use the Latin one: this
        # name is read out over a radio and typed into a situation report.
        en = (tags.get("name:en") or "").strip()
        if en and not _LATIN.search(name):
            name = en
        ref = tags.get("ref", "")
        key = _road_key(ref, name, cls)
        if key is None:
            key = ("cell", round(float(lon[0]), 1), round(float(lat[0]), 1), cls)
        if key not in index:
            index[key] = len(roads)
            roads.append({"code": key[1] if key[0] == "ref" else "",
                          "name": name or (key[1] if key[0] == "ref" else CLASS_LABEL[cls]),
                          "kind": cls, "named": key[0], "km": 0.0})
        rid = index[key]
        roads[rid]["km"] += float(seg_km.sum())
        kept += 1
        lon_all.append(lon)
        lat_all.append(lat)
        km_all.append(seg_km)
        rid_all.append(np.full(len(lon), rid, np.int32))
        cls_all.append(np.full(len(lon), CLASS_CODE[cls], np.int8))
    ds = None
    if not lon_all:
        raise RuntimeError(f"no {', '.join(KEEP)} road was found in the extract")
    lon = np.concatenate(lon_all)
    if len(lon) > MAX_POINTS:
        raise RuntimeError(f"{len(lon):,} sampled points is past the {MAX_POINTS:,} ceiling; "
                           f"check KEEP before starting an Earth Engine job this size")
    for r in roads:
        r["km"] = round(r["km"], 1)
    log.info("OSM road points: %d ways read, %d kept, %d roads, %d points, %.0f s",
             seen, kept, len(roads), len(lon), time.time() - t0)
    # Returned in the extract's own WAY order, deliberately NOT grouped by road yet. The terrain
    # cache is keyed to the exact lon/lat byte sequence, and way order does not change when road
    # GROUPING does - so a change to how ways are joined into named roads no longer re-runs an
    # eight-minute Earth Engine job over identical geography. build() does the grouping sort
    # afterwards, to every array at once.
    return (roads, lon, np.concatenate(lat_all),
            np.concatenate(km_all).astype(np.float32),
            np.concatenate(rid_all), np.concatenate(cls_all))


def _resample(points, step_km=STEP_KM):
    """A way's node list -> (lon, lat, km) at a TRUE fixed spacing along the way's own length.

    Not per node-segment. OpenStreetMap geometry is dense - a tertiary road's nodes are usually far
    closer together than 500 m - so taking at least one point per node-segment, which is what the
    national table's own sampler does, yielded 2,309,274 points for these classes when it was
    measured. That is four times what an Earth Engine terrain job should ever be asked for and
    about 150 MB in memory. Walking the way's cumulative length instead gives exactly
    round(length / step) points, which is 322,031 for the same 161,016 km.

    The LENGTH is conserved exactly either way: each point carries an equal share of the way, so
    the kilometres this network reports can be compared with the national table's without any
    reweighting. Only the point density differs, and density costs memory, not accuracy.
    """
    xy = np.asarray(points, np.float64)
    if xy.shape[0] < 2:
        return None, None, None
    a, b = xy[:-1, :2], xy[1:, :2]
    midlat = np.radians((a[:, 1] + b[:, 1]) / 2)
    seg = np.hypot((b[:, 0] - a[:, 0]) * 111.32 * np.cos(midlat),
                   (b[:, 1] - a[:, 1]) * 110.57)
    total = float(seg.sum())
    if not np.isfinite(total) or total <= 0:
        return None, None, None
    n = max(1, int(round(total / step_km)))
    want = (np.arange(n) + 0.5) * (total / n)       # the middle of each equal piece
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    j = np.clip(np.searchsorted(cum, want, side="right") - 1, 0, len(seg) - 1)
    frac = np.where(seg[j] > 0, (want - cum[j]) / np.where(seg[j] > 0, seg[j], 1.0), 0.0)
    return (a[j, 0] + (b[j, 0] - a[j, 0]) * frac,
            a[j, 1] + (b[j, 1] - a[j, 1]) * frac,
            np.full(n, total / n))


def build(pbf, progress_every=200000):
    """Extract -> sampled, terrain-sampled, district-assigned ratable local network on disk."""
    t0 = time.time()
    roads, lon, lat, km, rid, cls = geometry(pbf, progress_every)
    t1 = time.time()
    # Keyed to this exact point set in WAY order, so a rebuild from the same extract - after any
    # change to grouping, labelling or anything else here - costs no Earth Engine call at all.
    terrain = dr._terrain_cached(lon, lat)
    t2 = time.time()
    # Now group: one road's points consecutive, so the board can merge neighbours into a line
    # without ever joining across a gap in the sampling.
    order = np.argsort(rid, kind="stable")
    lon, lat, km, rid, cls = lon[order], lat[order], km[order], rid[order], cls[order]
    terrain = {k: np.asarray(v)[order] for k, v in terrain.items()}
    # Place names are a convenience - "nearest places along those stretches" - and they come from a
    # GeoServer layer that is not always reachable. A network of 150,000 rated points must not be
    # thrown away because the gazetteer is down, so it degrades to no names and SAYS so.
    try:
        place, names, hi = dr._settlements_near(lon, lat)
        gazetteer = "NCOP gcop:settlements (names, hi_landslide)"
    except Exception as e:                   # noqa: BLE001
        log.warning("settlements unavailable; building the local network without place names",
                    exc_info=True)
        place = np.full(len(lon), -1, np.int32)
        names = []
        hi = np.full(len(lon), -1, np.int8)
        gazetteer = (f"unavailable at build time ({type(e).__name__}): no place names, and the "
                     f"settlement landslide index contributed to no class in this network")
    sus = dr._susceptibility_at(lon, lat, terrain, hi)
    path, meta_path = _path(), _meta_path()
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
    np.savez_compressed(
        tmp, lon=lon.astype(np.float32), lat=lat.astype(np.float32), km=km, road=rid, cls=cls,
        district=dr.pixel_of(lon, lat).astype(np.int32), place=place, hi_landslide=hi,
        **{k: v.astype(np.float32) for k, v in terrain.items()}, **sus)
    os.replace(tmp, path)
    dr._atomic_json(meta_path, {
        "version": VERSION, "built_at": time.time(), "step_km": STEP_KM,
        "roads": roads, "places": names, "classes": list(KEEP), "gazetteer": gazetteer,
        "class_labels": dict(CLASS_LABEL), "sources": list(SOURCES),
        "points": int(len(lon)), "total_km": round(float(km.sum()), 1),
    })
    _S.update(data=None)
    log.info("OSM road points built in %.0f s (extract %.0f s, terrain %.0f s): "
             "%d points, %d roads, %.0f km",
             time.time() - t0, t1 - t0, t2 - t1, len(lon), len(roads), float(km.sum()))
    return {"points": int(len(lon)), "roads": len(roads), "km": round(float(km.sum()), 1),
            "seconds": round(time.time() - t0, 1),
            "extract_seconds": round(t1 - t0, 1), "terrain_seconds": round(t2 - t1, 1)}


def points():
    """{lon, lat, km, road, cls, district, elev, slope, ..., roads, places} or None.

    None means the network has never been built - nothing else. A file that exists is ALWAYS
    served, however old, exactly as the exposure artifacts are: the age limit decides only when a
    REBUILD is due, never whether today's answer is given, because a stale road network still names
    the right roads and the alternative is a blank card. It is NEVER built on a request: the extract
    is 160 MB and the terrain sampling is an Earth Engine job, so this returns None and the card
    says the national network only, rather than blocking.
    """
    if _S["data"] is not None:
        return _S["data"]
    path, meta_path = _path(), _meta_path()
    if not (os.path.exists(path) and os.path.exists(meta_path)):
        return None
    try:
        with np.load(path) as z:
            data = {k: z[k] for k in z.files}
        R = dr.raster()
        # pixel -> district index, exactly as road_points() remaps it
        data["district"] = np.where(data["district"] >= 0,
                                    R["d"][np.maximum(data["district"], 0)], -1)
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
        data["roads"], data["places"] = meta["roads"], meta.get("places", [])
        data["meta"] = meta
    except Exception:                                  # noqa: BLE001 - a bad file is "not built"
        log.warning("OSM road points could not be read", exc_info=True)
        return None
    with _lock:
        _S["data"] = data
    return data


def info():
    """What the card and the docs quote, without loading the arrays."""
    meta_path = _meta_path()
    if not os.path.exists(meta_path):
        return {"ready": False}
    try:
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
    except Exception:                                  # noqa: BLE001
        return {"ready": False}
    return {"ready": True, "points": meta.get("points"), "roads": len(meta.get("roads") or []),
            "total_km": meta.get("total_km"), "built_at": meta.get("built_at"),
            "step_km": meta.get("step_km"), "classes": meta.get("classes")}
