# project/ncop_internal/flood_extent_exposure.py
# ---------------------------------------------------------------------------
# What Pakistan's own flood-extent maps actually cover: people, roads, schools.
#
# NCOP has carried 20 flood-extent polygons for years - seven river systems at
# up to three severities each (Upper Indus, Lower Indus, Jhelum, Chenab, Ravi,
# Sutlej, Kabul; High / Medium / Low) - and until now they were map decoration.
# Nothing read them. The Decision Board's flood lane ended at a river LEVEL,
# and the MHVRA took its flood band from JRC/GloFAS's global 1-in-100-year
# floodplain instead, which is a global model standing in for a national
# product NCOP already owns.
#
# This module closes that gap. For each extent it answers: if this river runs
# at this severity, who and what is inside the area that floods?
#
# WHY IT IS CHEAP
#   No Earth Engine. Nothing new is measured. The extents are static local
#   polygons, and the per-pixel exposure weights (population, roads, built-up
#   land, settlements, schools, health facilities, bridges, motorways,
#   highways) are the ones district_reports.exposure() already computes for the
#   whole country. All this does is rasterise 20 polygons onto the district
#   grid NCOP already uses and run the same bincount reduction MHVRA runs.
#   Measured: the whole build is well under a minute, and because the extents
#   never change it is done once, offline, by
#   `manage.py build_flood_extent_exposure` - never by the web process.
#
# WHY THE COVERAGE IS FRACTIONAL, NOT ALL-OR-NOTHING
#   The district grid is 0.025 deg, about 2.7 km. A flood extent along a river
#   is frequently NARROWER than that. Treating a pixel as wholly flooded or
#   wholly dry would therefore be wrong in both directions at once - it would
#   invent people in dry pixels the corridor merely clips, and erase people in
#   corridors too narrow to claim a pixel centre. Each pixel is instead
#   rasterised at SUB x SUB subpixels and the flooded FRACTION kept, which is
#   also exactly how mhvra.py treats its own hazard bands. The cost is one
#   supersampled raster per extent, discarded immediately.
#
# WHAT THIS IS NOT
#   Not a forecast, and not a claim about any particular flood. These are
#   pre-computed severity envelopes: "the area the Chenab covers when it runs
#   High". Deciding WHICH envelope applies today stays with flood_ews.py and
#   its order of authority (FFD first, models assisting). This module only
#   says what is inside each envelope once something else has chosen one.
#
#   The numbers are EXPOSURE, not casualties: people who live inside the area,
#   not people predicted to be harmed. NCOP has no vulnerability model that
#   would justify the stronger claim, and WMO-1150 is explicit about the
#   difference.
# ---------------------------------------------------------------------------

import json
import logging
import os
import time
import uuid
import zipfile

import numpy as np
import requests
from django.conf import settings

from . import district_reports as dr

log = logging.getLogger(__name__)

VERSION = 1

# Subpixels per grid cell per axis when measuring coverage. 10 means each 2.7 km
# pixel is measured as 100 cells of about 280 m.
#
# Chosen by measurement, on the narrowest extents, where the choice bites hardest
# (people inside the Kabul Low and Kabul Medium envelopes):
#
#     SUB    Kabul Low    change        cost
#       1      168,169       -          all-or-nothing, 7% high here and 15% LOW
#                                       on Kabul High: wrong in both directions
#       5      155,733       -          not converged
#      10      151,466     2.74%        converged
#      16      151,358     0.07%
#      20      150,530     0.55%
#
# So 5 was not enough - it was the first guess and it was 3% out. Past 10 the
# answer moves by well under a per-cent, which is far inside the honest accuracy
# of a 2.7 km grid, and the rasterisation still costs about 0.1-0.4 s per extent.
# tests_flood_extents.py pins this so a future change of SUB has to re-argue it.
# NOTE (8 Dec 2026): the counts in the table below were measured against
# GPW v4.11 2020, the population source at the time. The population layer is
# now WorldPop R2025A 2025 scaled to the 2023 census, so those absolute
# numbers no longer reproduce - Kabul Low is 189,949 people, not 151,466. The
# convergence they establish is unaffected: it is a property of sub-pixel
# sampling, not of which population raster is sampled.
SUB = 10

# Where the extents live. NOTE the workspace: these moved from `hydrology_pak`
# on 172.18.7.35 to `hydrological_global` on 172.18.7.21, and the documentation
# page lagged behind the code long enough to cause a real mistake. The code is
# the authority. `.35` still carries the old copy, so it is listed as a
# fallback - but it is UNVERIFIED, because .35 has been down since this was
# written and the two copies could not be compared. It is tried only if the
# first fails, and the build records which one answered.
SOURCES = (
    ("hydrological_global", "http://172.18.7.21:8080/geoserver/hydrological_global/ows"),
    ("hydrology_pak", "http://172.18.7.35:8080/geoserver/hydrology_pak/ows"),
)
FETCH_TIMEOUT = (5, 180)

# key -> (river, severity). Jhelum publishes only High and Low; that is the
# source data, not an omission here.
EXTENTS = {
    "uihfex": ("Upper Indus", "High"),
    "uimfex": ("Upper Indus", "Medium"),
    "uilfex": ("Upper Indus", "Low"),
    "lihfex": ("Lower Indus", "High"),
    "limfex": ("Lower Indus", "Medium"),
    "lilfex": ("Lower Indus", "Low"),
    "jhfex": ("Jhelum", "High"),
    "jlfex": ("Jhelum", "Low"),
    "chfex": ("Chenab", "High"),
    "cmfex": ("Chenab", "Medium"),
    "clfex": ("Chenab", "Low"),
    "rhfex": ("Ravi", "High"),
    "rmfex": ("Ravi", "Medium"),
    "rlfex": ("Ravi", "Low"),
    "shfex": ("Sutlej", "High"),
    "smfex": ("Sutlej", "Medium"),
    "slfex": ("Sutlej", "Low"),
    "khfex": ("Kabul", "High"),
    "kmfex": ("Kabul", "Medium"),
    "klfex": ("Kabul", "Low"),
}

# Which exposure classes to carry. Population first because it is the one the
# board leads with; the rest are the infrastructure classes decision_board.py
# already knows how to label (INFRA_SHOW).
CLASSES = ("population", "highways_km", "motorways_km", "roads_km", "built_up_km2",
           "settlements", "schools", "health", "bridges")

# Pakistan's own bounding box, used only to reject a download that is clearly
# not what was asked for (wrong CRS is the realistic failure: a shapefile in
# EPSG:3857 would have coordinates in the millions).
SANE_BBOX = (60.0, 23.0, 80.0, 38.0)


def _root():
    path = os.path.join(settings.MEDIA_ROOT, "flood_extents")
    os.makedirs(path, exist_ok=True)
    return path


def _path():
    return os.path.join(_root(), f"extent_exposure_v{VERSION}.json")


class ExtentsUnavailable(Exception):
    """The flood-extent polygons could not be fetched from any GeoServer."""


# ------------------------------------------------------------------ fetching
def fetch_extent(key, dest, session=None):
    """Download one extent as a zipped shapefile. Returns the workspace used."""
    get = (session or requests).get
    trouble = []
    for workspace, base in SOURCES:
        try:
            with get(base, params={
                "service": "WFS", "version": "1.0.0", "request": "GetFeature",
                "typeName": f"{workspace}:{key}", "outputFormat": "SHAPE-ZIP",
                "srsName": "EPSG:4326",
            }, stream=True, timeout=FETCH_TIMEOUT) as r:
                r.raise_for_status()
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            # GeoServer answers some failures with a 200 carrying an XML
            # exception report, so the archive is checked before it is trusted.
            with zipfile.ZipFile(dest) as z:
                if not any(n.lower().endswith(".shp") for n in z.namelist()):
                    raise ExtentsUnavailable("no shapefile in the archive")
            return workspace
        except Exception as e:                       # noqa: BLE001 - any failure: try the next
            trouble.append(f"{workspace}: {type(e).__name__}")
            try:
                os.remove(dest)
            except OSError:
                pass
    raise ExtentsUnavailable(f"{key}: " + "; ".join(trouble))


# --------------------------------------------------------------- rasterising
def coverage(shp_path, sub=SUB):
    """Flooded fraction (0-1) of every district pixel, as an array over dr.raster()'s pixels.

    The polygon is burned at `sub` x `sub` subpixels and averaged back down, so a
    corridor narrower than a 2.7 km cell contributes its real share instead of
    all or nothing.
    """
    from osgeo import gdal, ogr, osr

    R = dr.raster()
    h, w = R["shape"]
    src = ogr.Open(shp_path)
    if src is None:
        raise ExtentsUnavailable(f"unreadable shapefile: {shp_path}")
    lyr = src.GetLayer(0)
    x0, y0, x1, y1 = lyr.GetExtent()[0], lyr.GetExtent()[2], lyr.GetExtent()[1], lyr.GetExtent()[3]
    if not (SANE_BBOX[0] <= x0 <= SANE_BBOX[2] and SANE_BBOX[1] <= y0 <= SANE_BBOX[3]
            and SANE_BBOX[0] <= x1 <= SANE_BBOX[2] and SANE_BBOX[1] <= y1 <= SANE_BBOX[3]):
        raise ExtentsUnavailable(
            f"extent {os.path.basename(shp_path)} lies outside Pakistan "
            f"({x0:.2f},{y0:.2f},{x1:.2f},{y1:.2f}) - wrong CRS?")

    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    fine = dr._FINE / sub
    ds = gdal.GetDriverByName("MEM").Create("", w * sub, h * sub, 1, gdal.GDT_Byte)
    ds.SetGeoTransform((dr._WIN["west"], fine, 0, dr._WIN["north"], 0, -fine))
    ds.SetProjection(srs.ExportToWkt())
    gdal.RasterizeLayer(ds, [1], lyr, burn_values=[1])
    band = ds.GetRasterBand(1)
    big = np.frombuffer(band.ReadRaster(0, 0, w * sub, h * sub, buf_type=gdal.GDT_Byte),
                        np.uint8).reshape(h * sub, w * sub)
    # Average each sub x sub block back to one grid cell.
    frac = big.reshape(h, sub, w, sub).mean(axis=(1, 3)).astype(np.float32)
    ds = src = None

    # Map the (h, w) grid onto the sorted pixel list dr.raster() uses.
    pos = R["pos"]
    out = np.zeros(len(R["d"]), np.float32)
    inside = pos >= 0
    out[pos[inside]] = frac.ravel()[inside]
    return out


# ------------------------------------------------------------------ building
def _build(log_to=None):
    say = log_to or (lambda s: None)
    R = dr.raster()
    n, d = R["n"], R["d"]
    E = dr.exposure(block=True)
    if not E:
        raise ExtentsUnavailable("district exposure is not ready; build it first")
    lat = R["lat"].astype(np.float64)
    cell_km2 = (111.32 * dr._FINE) ** 2 * np.cos(np.radians(lat))

    session = requests.Session()
    tmp_dir = _root()
    out, used = {}, set()
    t0 = time.time()
    for key, (river, severity) in EXTENTS.items():
        zp = os.path.join(tmp_dir, f".{key}-{uuid.uuid4().hex[:6]}.zip")
        try:
            workspace = fetch_extent(key, zp, session=session)
            used.add(workspace)
            with zipfile.ZipFile(zp) as z:
                shp = next(nm for nm in z.namelist() if nm.lower().endswith(".shp"))
            frac = coverage(f"/vsizip/{zp.replace(os.sep, '/')}/{shp}")
        finally:
            try:
                os.remove(zp)
            except OSError:
                pass

        exposed = {}
        for cls in CLASSES:
            if cls not in E:
                continue
            pix, wts = E[cls]
            v = np.bincount(d[pix], weights=wts * frac[pix], minlength=n)
            # Population and counts to whole numbers, lengths/areas to 1 dp:
            # more precision than that is false confidence on a 2.7 km grid.
            exposed[cls] = [int(round(x)) if cls in ("population", "settlements", "schools",
                                                     "health", "bridges")
                            else round(float(x), 1) for x in v]
        area = np.bincount(d, weights=frac * cell_km2, minlength=n)
        out[key] = {
            "river": river, "severity": severity,
            "area_km2": [round(float(x), 1) for x in area],
            "total_area_km2": round(float(area.sum()), 1),
            "districts_touched": int((area > 1.0).sum()),
            "exposed": exposed,
        }
        say(f"  {key:7s} {river} {severity}: {out[key]['total_area_km2']:,.0f} km2, "
            f"{out[key]['districts_touched']} districts, "
            f"{sum(exposed.get('population', [])):,} people")

    return {
        "version": VERSION,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seconds": round(time.time() - t0, 1),
        "sub": SUB,
        "sources_used": sorted(used),
        "districts": [m["name"] for m in R["meta"]],
        "classes": [c for c in CLASSES if c in E],
        "extents": out,
    }


_CACHE = {"doc": None, "mtime": 0.0}


def load():
    """The cached extent exposure, or None if it has never been built."""
    path = _path()
    if not os.path.exists(path):
        return None
    m = os.path.getmtime(path)
    if _CACHE["doc"] is not None and _CACHE["mtime"] == m:
        return _CACHE["doc"]
    with open(path, encoding="utf-8") as f:
        _CACHE["doc"], _CACHE["mtime"] = json.load(f), m
    return _CACHE["doc"]


def for_district(key, i, doc=None):
    """{class: amount} inside extent `key` for district index `i`, or None."""
    doc = doc or load()
    if not doc:
        return None
    rec = (doc.get("extents") or {}).get(key)
    if not rec:
        return None
    out = {}
    for cls, vals in (rec.get("exposed") or {}).items():
        if i < len(vals) and vals[i]:
            out[cls] = vals[i]
    return out or None


def extent_key(river, severity):
    """The extent key for a river and severity, or None when that pair is not published."""
    want = (river.strip().lower(), severity.strip().lower())
    for key, (rv, sv) in EXTENTS.items():
        if (rv.lower(), sv.lower()) == want:
            return key
    return None
