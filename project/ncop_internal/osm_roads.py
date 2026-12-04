"""
Road exposure for Pakistan from OpenStreetMap: km of road, km of unpaved road and road bridges
per district pixel, on the same 0.025° grid as the rest of NCOP's exposure.

Why: the Decision Board reports "how much infrastructure is in the affected area". NCOP already has
GeoServer tables for motorways and national highways, but those are a one-time load of unknown date
and cover only the NHA network — no district roads, no tracks, and no surface. OpenStreetMap is the
current, open, full network, and it is the same data the sidebar's "Road Network & Surface" layer
draws, so the map and the numbers agree.

Why unpaved matters: an unpaved road is the vulnerability signal. It washes out in the rain that a
paved road shrugs off, and it is usually the only way into the village behind it.

IMPORTANT, read before quoting the unpaved number: only about 10% of Pakistan's OSM road ways carry
a `surface` tag at all (measured 3 Dec 2026: 125,023 of 1,242,831). Of the ways that do carry one,
roughly half are unpaved. So `roads_unpaved_km` is a FLOOR - roads *known* to be unpaved - and the
true unpaved length is several times larger. Each build reports the tagging coverage it saw so the
floor is never mistaken for the share.

Optimized by design:
  - the 160 MB country extract is read by `manage.py build_osm_roads`, never by the web process;
  - one pass over the file, accumulating straight into the district grid (no road geometry is kept);
  - the result is a ~1 MB sparse .npz that district_reports reads with the rest of the exposure;
  - monthly is often enough (OSM road geometry changes slowly), so it is one download a month.

Run: python manage.py build_osm_roads            (downloads the latest Geofabrik extract)
     python manage.py build_osm_roads --pbf X    (uses a file already on disk)
"""

import logging
import os
import re
import time
import uuid

import numpy as np

from . import district_reports as dr

log = logging.getLogger(__name__)

FILE = "_osm_roads_v1.npz"
STEP_KM = 0.25                       # same densification step as the GeoServer road layers
PBF_URL = "https://download.geofabrik.de/asia/pakistan-latest.osm.pbf"

# Vehicle roads only. Footways, paths, cycleways, steps and pedestrian streets are left out: they are
# not what relief convoys, ambulances or evacuation buses use.
ROAD_CLASSES = {
    "motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link",
    "secondary", "secondary_link", "tertiary", "tertiary_link",
    "unclassified", "residential", "living_street", "service", "road", "track",
}
UNPAVED = {"unpaved", "ground", "dirt", "earth", "gravel", "fine_gravel", "sand", "grass", "mud",
           "compacted", "pebblestone", "rock", "stone", "woodchips", "clay", "sandy", "soil"}

_TAG = re.compile(r'"(surface|bridge)"=>"([^"]*)"')
_STATE = {"data": None, "at": 0.0}


def _path():
    return os.path.join(dr._root(), FILE)


# ------------------------------------------------------------------ read side (web process)
def exposure():
    """{key: (pixels, weights)} for the road classes, or {} when the file has not been built."""
    path = _path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return {}
    if _STATE["data"] is not None and _STATE["at"] == mtime:
        return _STATE["data"]
    try:
        with np.load(path) as z:
            data = {k: (z[f"{k}_pix"], z[f"{k}_w"]) for k in ("roads_km", "roads_unpaved_km", "bridges")
                    if f"{k}_pix" in z}
    except (OSError, ValueError) as e:
        log.warning("OSM road exposure unreadable: %s", e)
        return {}
    _STATE.update(data=data, at=mtime)
    return data


def info():
    """What the board shows under Sources: when the roads were last read from OpenStreetMap."""
    try:
        return {"built_at": os.path.getmtime(_path()), "ready": True}
    except OSError:
        return {"built_at": None, "ready": False}


# ------------------------------------------------------------------ build side (management command)
def _accumulate(lon, lat, km, into):
    """Add each sampled point's length to its district pixel."""
    pix = dr.pixel_of(lon, lat)
    ok = pix >= 0
    if ok.any():
        np.add.at(into, pix[ok], km[ok])


def _segments(points):
    """A way's node list -> (lon, lat, km) sampled every STEP_KM, so a segment crossing several
    district pixels is shared between them instead of landing wholly in one."""
    xy = np.asarray(points, np.float64)
    if xy.shape[0] < 2:
        return None
    a, b = xy[:-1, :2], xy[1:, :2]
    midlat = np.radians((a[:, 1] + b[:, 1]) / 2)
    seg_km = np.hypot((b[:, 0] - a[:, 0]) * 111.32 * np.cos(midlat), (b[:, 1] - a[:, 1]) * 110.57)
    n = np.maximum(1, np.ceil(seg_km / STEP_KM)).astype(np.int64)
    seg = np.repeat(np.arange(len(seg_km)), n)
    frac = (np.arange(n.sum()) - np.repeat(np.cumsum(n) - n, n) + 0.5) / np.repeat(n, n)
    lon = a[seg, 0] + (b[seg, 0] - a[seg, 0]) * frac
    lat = a[seg, 1] + (b[seg, 1] - a[seg, 1]) * frac
    return lon, lat, np.repeat(seg_km / n, n)


def _is_unpaved(surface, highway):
    """Tagged unpaved, or a track with no surface tag (OSM tracks are unsurfaced by convention)."""
    if surface:
        return surface in UNPAVED
    return highway == "track"


def build(pbf, progress_every=200000):
    """One pass over the extract -> sparse per-pixel road km, unpaved km and bridge counts."""
    from osgeo import gdal
    gdal.UseExceptions()
    # Keep the driver's node cache on disk instead of in RAM: this box also runs the web server.
    gdal.SetConfigOption("OSM_MAX_TMPFILE_SIZE", "512")
    gdal.SetConfigOption("OSM_COMPRESS_NODES", "YES")

    R = dr.raster()
    npix = len(R["lat"])
    km = np.zeros(npix, np.float64)
    unpaved = np.zeros(npix, np.float64)
    bridges = np.zeros(npix, np.float64)

    # Interleaved reading at the DATASET level is required by the OSM driver: iterating one layer
    # on its own stops early once the driver's buffers for the other layers fill up (a first run
    # that way read 36 k of several million ways and reported 24,085 km for the whole country).
    gdal.SetConfigOption("OGR_INTERLEAVED_READING", "YES")
    # OpenEx (not ogr.Open): the dataset-level GetNextFeature that interleaved reading needs
    # exists on gdal.Dataset, not on ogr's legacy DataSource.
    ds = gdal.OpenEx(pbf, gdal.OF_VECTOR)
    if ds is None:
        raise RuntimeError(f"GDAL could not open {pbf}")
    layer = ds.GetLayerByName("lines")
    if layer is None:
        raise RuntimeError("the extract has no 'lines' layer")
    # Let GDAL skip everything outside Pakistan's district window before it builds geometry.
    layer.SetSpatialFilterRect(dr._WIN["west"], dr._WIN["south"], dr._WIN["east"], dr._WIN["north"])
    for i in range(ds.GetLayerCount()):
        ds.GetLayer(i).ResetReading()

    t0, seen, kept, tagged = time.time(), 0, 0, 0
    while True:
        got = ds.GetNextFeature()            # this binding yields [feature, layer]
        if not got:
            break
        feat, from_layer = (got + [None])[:2] if isinstance(got, list) else (got, None)
        if feat is None:
            break
        if from_layer is not None and from_layer.GetName() != "lines":
            continue
        seen += 1
        if progress_every and seen % progress_every == 0:
            log.info("OSM roads: %d ways read, %d roads kept, %.0f s", seen, kept, time.time() - t0)
        highway = feat.GetFieldAsString("highway")
        if highway not in ROAD_CLASSES:
            continue
        geom = feat.GetGeometryRef()
        if geom is None:
            continue
        pts = geom.GetPoints()
        if not pts:
            continue
        out = _segments(pts)
        if out is None:
            continue
        kept += 1
        lon, lat, seg_km = out
        _accumulate(lon, lat, seg_km, km)
        tags = dict(_TAG.findall(feat.GetFieldAsString("other_tags") or ""))
        if tags.get("surface"):
            tagged += 1
        if _is_unpaved(tags.get("surface", "").lower(), highway):
            _accumulate(lon, lat, seg_km, unpaved)
        if tags.get("bridge", "") not in ("", "no"):
            mid = len(lon) // 2                       # one count per bridge, at its middle
            _accumulate(lon[mid:mid + 1], lat[mid:mid + 1], np.ones(1), bridges)
    ds = None

    parts = {"roads_km": km, "roads_unpaved_km": unpaved, "bridges": bridges}
    sparse = {}
    for key, arr in parts.items():
        pix = np.flatnonzero(arr > 0)
        sparse[f"{key}_pix"] = pix.astype(np.int32)
        sparse[f"{key}_w"] = arr[pix].astype(np.float32)
    path = _path()
    tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
    np.savez_compressed(tmp, built_at=np.array([time.time()]), **sparse)
    os.replace(tmp, path)
    _STATE.update(data=None, at=0.0)
    totals = {k: float(v.sum()) for k, v in parts.items()}
    surface_pct = 100.0 * tagged / max(kept, 1)
    log.info("OSM roads built in %.0f s: %d ways read, %d roads kept, %.1f%% with a surface tag, %s",
             time.time() - t0, seen, kept, surface_pct, {k: round(v) for k, v in totals.items()})
    return {"ways_read": seen, "roads_kept": kept, "seconds": round(time.time() - t0, 1),
            "surface_tagged_pct": round(surface_pct, 1), "totals": totals}


def download(dest, url=PBF_URL, chunk=1 << 20):
    """Stream the country extract to disk (about 160 MB)."""
    import requests
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    tmp = f"{dest}.part"
    with requests.get(url, stream=True, timeout=600) as r:
        r.raise_for_status()
        total = int(r.headers.get("content-length") or 0)
        got = 0
        with open(tmp, "wb") as fh:
            for block in r.iter_content(chunk):
                fh.write(block)
                got += len(block)
        if total and got < total:
            raise IOError(f"download stopped early: {got} of {total} bytes")
    os.replace(tmp, dest)
    return dest
