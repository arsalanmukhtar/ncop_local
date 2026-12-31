# project/ncop_internal/flood_observed.py
# ---------------------------------------------------------------------------
# OBSERVED surface water per district, from OPERA DSWx-S1, against each district's OWN record.
#
# This is the board's first observation-based flood reading. Every other flood lane it carries is
# either a forecast (flood_ews, flood_glofas), a static susceptibility (flood_suscept, the river
# envelopes) or a historical event set (flood_history). None of them answer "where is water now".
#
# WHAT WAS ALREADY HERE, because the upgrade plan called this "NCOP's only real GEE catalogue gap"
# and that is not quite right. flood_sar.build_sar_flood_extent already derives Sentinel-1 flood
# extent, by UN-SPIDER change detection on COPERNICUS/S1_GRD. But it is event-driven and
# per-catchment: it takes a catchment key and a Global Flood Database event, needs a before/after
# pair to difference, and exists to give the flood model a ground truth to be validated against.
# It cannot answer a question about this week. DSWx-S1 is a finished, globally consistent water
# classification with no pairing, no threshold of ours to tune, and about a one-day lag.
#
# WHY EACH DISTRICT IS GRADED AGAINST ITSELF. Water is not flooding: in dry December the Indus
# corridor still carries hundreds of square kilometres of river, canal and aquaculture. Something
# must say what is NORMAL there. Measured 31 December 2026 on a 2x2 degree box at Sukkur:
#
#   * JRC Global Surface Water as the baseline FAILS. Its occurrence record ends in 2021 and this
#     sensor starts in 2024, so the residual is dominated by a standing offset, not by floods -
#     367 km2 of December water sat where JRC says water has NEVER occurred. Monsoon September
#     2025 exceeded dry December by only 15%, which is no signal at all.
#   * The sensor's OWN per-cell record works. Against it, September 2025 exceeded dry December by
#     SIX times at a 30% frequency threshold and SIXTEEN times at 10%.
#
# Which is the same principle the fire-danger lane uses (a cell against its own monthly record) and
# the same one board_calibration arrived at independently for forecast bias. A national constant is
# the wrong instrument for a country this varied, three times over now.
#
# WHY IT IS AGGREGATION AND NOT A RASTER. Measured the same day: asking Earth Engine for a
# reprojected 1.1 km raster of this took 122.6 s for a 2x2 degree box - about two hours for
# Pakistan - because reduceResolution must read every 30 m source pixel for every output cell.
# Summing the same mask per district took 1.3 s per district, and scale=100 m returns the identical
# area to native 30 m while scale=300 undercounts by 20%. So the board gets a NUMBER per district,
# which is what it wants anyway, and never a water raster.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time
import uuid
import zipfile

from . import district_reports as dr
from . import gefs_districts as gd

log = logging.getLogger(__name__)

COLLECTION = "OPERA/DSWX/L3_V1/S1"

# DSWx-S1 WTR classes: 1 open water, 3 partial surface water. Classes above 200 are fill, layover
# and shadow, and no-data - they are NOT dry land and must never be counted as such.
WET_CLASSES = (1, 3)
VALID_MAX = 200

# Sentinel-1 revisits a given place every 6-12 days, so a window shorter than this cannot cover the
# country and a longer one blurs a flood into the days around it.
WINDOW_DAYS = 14

# A cell counts as unusually wet if it was wet in at most this share of the baseline windows. With
# fourteen baseline windows that is "wet in no more than one of them" - coarse, but it is where the
# measurement found the strongest contrast (16x, against 6x at 0.30).
UNUSUAL_MAX_FREQ = 0.10

# The baseline is SAMPLED, not the whole archive. Reading every image since August 2024 to build
# the frequency took 255 s for one 2x2 degree box and then timed out outright; fourteen 10-day
# windows give the same separation in about 10 s. The windows deliberately span monsoon AND dry
# months, so a place that floods every single monsoon is counted as normally wet there.
BASELINE_FROM = "2024-10"
BASELINE_MONTHS = (2, 4, 6, 8, 10, 12)
BASELINE_DAY_FROM, BASELINE_DAY_TO = 5, 15

# District outlines are simplified before they are sent to Earth Engine. Unsimplified they are a
# 276 MB GeoJSON, which is not a payload at all - at 0.005 degrees they are 0.74 MB. Note that
# 0.005 degrees is about 550 m, which is COARSER than the 100 m the water is summed at, so the
# boundary is the least precise part of this reading, not the water. That is why LIMITS says so
# outright: rivers are frequently district boundaries, and water sitting on one may be credited
# to either side.
SIMPLIFY_DEG = 0.005
SCALE_M = 100

VERSION = 1
MAX_AGE_S = 3 * 86400

LIMITS = (
    "DSWx-S1 maps inland water bodies larger than about 3 hectares and wider than about 200 m, so "
    "it CANNOT see urban street flooding, and a city that floods badly may read as unaffected "
    "here. Sentinel-1 revisits a place every 6 to 12 days, so no observation is not the same as no "
    "water, and the share of each district actually observed is published beside its area for that "
    "reason. The baseline only starts in August 2024, which means it has never seen a flood like "
    "2022 and cannot call one unusual by comparison with it. District outlines are simplified to "
    "about 550 m before the sum, and rivers are often district boundaries, so water right on a "
    "boundary may be credited to either side."
)

SOURCE = ("OPERA Dynamic Surface Water Extent from Sentinel-1 (DSWx-S1) V1, NASA JPL, via Google "
          "Earth Engine - developers.google.com/earth-engine/datasets/catalog/OPERA_DSWX_L3_V1_S1")

_CACHE = {"fc": None, "doc": None}
_lock = threading.Lock()


def _path():
    return os.path.join(dr._root(), f"_flood_observed_v{VERSION}.json")


def age_s():
    p = _path()
    return (time.time() - os.path.getmtime(p)) if os.path.exists(p) else None


def is_fresh(max_age_s=MAX_AGE_S):
    a = age_s()
    return a is not None and a < max_age_s


def wet_mask(ee, lo, hi):
    """(wet, observed) masks over a date window, at the product's native 30 m."""
    m = (ee.ImageCollection(COLLECTION).filterDate(lo, hi)
         .select("WTR_Water_classification").mosaic())
    wet = ee.Image(0)
    for c in WET_CLASSES:
        wet = wet.Or(m.eq(c))
    return wet.unmask(0), m.lte(VALID_MAX).unmask(0)


def baseline_windows(ee, before, years=(2024, 2025, 2026)):
    """The sampled baseline windows that actually carry images, earlier than `before`.

    A window with no images mosaics to an image with NO BANDS, and comparing that to anything
    raises "If one image has no bands, the other must also have no bands" - so emptiness is
    checked once, in a single request, rather than discovered per window.
    """
    wins = [(f"{y}-{m:02d}-{BASELINE_DAY_FROM:02d}", f"{y}-{m:02d}-{BASELINE_DAY_TO:02d}")
            for y in years for m in BASELINE_MONTHS]
    wins = [w for w in wins if BASELINE_FROM <= w[0][:7] < before[:7]]
    if not wins:
        return []
    sizes = ee.List([ee.ImageCollection(COLLECTION).filterDate(a, b).size()
                     for a, b in wins]).getInfo()
    return [w for w, n in zip(wins, sizes) if n]


def baseline_freq(ee, windows):
    """Each cell's own share of baseline windows in which it was wet."""
    return ee.ImageCollection([wet_mask(ee, a, b)[0] for a, b in windows]).mean()


def districts_fc(ee):
    """District outlines as an Earth Engine FeatureCollection, simplified and cached in-process."""
    with _lock:
        if _CACHE["fc"] is not None:
            return _CACHE["fc"]
    import geopandas as gpd

    tmp = os.path.join(dr._root(), f".flood-observed-{uuid.uuid4().hex[:6]}.zip")
    try:
        gd.fetch_shapezip(tmp, timeout=180)
        with zipfile.ZipFile(tmp) as z:
            shp = next(n for n in z.namelist() if n.lower().endswith(".shp"))
        g = gpd.read_file(f"zip://{tmp}!{shp}")
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    g["geometry"] = g.geometry.simplify(SIMPLIFY_DEG, preserve_topology=True)
    feats = []
    for f in json.loads(g.to_json())["features"]:
        name = (f.get("properties") or {}).get("name")
        if name and f.get("geometry"):
            feats.append(ee.Feature(ee.Geometry(f["geometry"]), {"name": name}))
    fc = ee.FeatureCollection(feats)
    with _lock:
        _CACHE["fc"] = fc
    return fc


def measure(ee, lo, hi, windows=None):
    """Per district: water area, unusually-wet area, and how much of it was observed at all.

    Areas are square kilometres. `unusual_km2` is None when no baseline could be built, which is a
    different statement from zero and must stay distinguishable.
    """
    windows = baseline_windows(ee, lo) if windows is None else windows
    wet, seen = wet_mask(ee, lo, hi)
    bands = wet.rename("water").addBands(seen.rename("observed"))
    if windows:
        bands = bands.addBands(
            wet.And(baseline_freq(ee, windows).lt(UNUSUAL_MAX_FREQ)).rename("unusual"))
    out = (bands.multiply(ee.Image.pixelArea())
           .reduceRegions(districts_fc(ee), ee.Reducer.sum(), scale=SCALE_M).getInfo())
    rows = []
    for f in out.get("features", []):
        p = f.get("properties") or {}
        rows.append({
            "name": p.get("name"),
            "water_km2": round(float(p.get("water") or 0.0) / 1e6, 1),
            "unusual_km2": (round(float(p["unusual"]) / 1e6, 1) if "unusual" in p else None),
            "observed_km2": round(float(p.get("observed") or 0.0) / 1e6, 1),
        })
    rows.sort(key=lambda r: -(r["unusual_km2"] or 0))
    # The THRESHOLD IS PUBLISHED AS A WINDOW COUNT, not only as the ratio, because the ratio's
    # meaning moves with how many baseline windows exist. A cell is unusual if it was wet in at
    # most floor(UNUSUAL_MAX_FREQ x n) of them: with fourteen windows that is one, but with the six
    # that existed before September 2025 it is ZERO - a materially stricter test. Publishing only
    # "10%" would hide that.
    n = len(windows)
    return {"from": lo, "to": hi, "baseline_windows": list(windows), "baseline_n": n,
            "unusual_max_freq": UNUSUAL_MAX_FREQ,
            "unusual_max_windows": int(UNUSUAL_MAX_FREQ * n) if n else None,
            "scale_m": SCALE_M,
            "source": SOURCE, "limits": LIMITS, "districts": rows}


def save(doc):
    p = _path()
    dr._atomic_json(p, doc)
    with _lock:
        _CACHE["doc"] = None
    return p


def load():
    """The stored reading, or None. Never raises - the board must survive its absence."""
    p = _path()
    try:
        stamp = os.path.getmtime(p)
    except OSError:
        return None
    with _lock:
        hit = _CACHE["doc"]
        if hit and hit[0] == stamp:
            return hit[1]
    try:
        with open(p, encoding="utf-8") as fh:
            doc = json.load(fh)
    except Exception:
        log.warning("flood_observed: %s is unreadable", p, exc_info=True)
        return None
    with _lock:
        _CACHE["doc"] = (stamp, doc)
    return doc


def by_district():
    """{district name: row} for the stored reading, or {} when there is none."""
    doc = load()
    if not doc:
        return {}
    return {r["name"]: r for r in doc.get("districts", []) if r.get("name")}
