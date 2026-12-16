# project/ncop_internal/flood_history.py
# ---------------------------------------------------------------------------
# Pakistan's observed flood history, 2000-2018, from the Global Flood Database.
#
# Why this exists. NCOP already holds the best national flood extents there are
# (SUPARCO/NDMA satellite mapping, GeoServer `gcop`, read by flood_atlas.py),
# and they beat anything global: NCOP's own 2010 extent is about 76,000 km2,
# where the Global Flood Database sees 10,894 km2 of the same flood. So this
# module is NOT here to improve on them. It is here for three things they
# cannot do:
#
#   1. the years NCOP has no extent for. NCOP's observed set is 2010-2015,
#      2022, 2023, 2025. This adds 2003-2009 and 2016-2018 - measured below.
#   2. an event register. NCOP's extents are polygons with no event attached.
#      Every record here carries a date, a cause, a severity class, deaths and
#      displacement from the Dartmouth Flood Observatory, so a district's past
#      can be read as events rather than as a shaded area.
#   3. independence. The national extents live on one GeoServer (172.18.7.35);
#      while it is unreachable, as it is today, they cannot be rebuilt. This
#      comes from Earth Engine and keeps working.
#
# What it is NOT. Not a forecast, not an extent product, and not a complete
# record. MODIS is optical, so a flood under monsoon cloud is missed or
# under-measured, which is most of why the 2010 footprint is a seventh of
# NCOP's. Treat a cell that has never appeared here as "not observed", never
# as "does not flood". The collection ends in 2018, so the 2022 flood - the
# largest in Pakistan's recorded history - is absent. Category, in the sense
# NCOP keeps them separate: HISTORICAL HAZARD (observed), not forecast and not
# susceptibility.
#
# Cost. One Earth Engine pass, not one per event: the 44 qualifying events are
# summed server-side into three bands and fetched once over the district grid
# (3 bands x 4 strips = 12 computePixels calls). The envelope comparison is
# local GDAL - it reuses flood_extent_exposure.coverage() and spends no Earth
# Engine at all. Nothing here runs in a web request; `load()` reads the cached
# JSON written by `manage.py build_flood_history`.
#
# Sources
#   events   GLOBAL_FLOOD_DB/MODIS_EVENTS/V1 (Tellman et al. 2021, Nature 596,
#            80-86), 250 m, 913 events worldwide 2000-2018. Permanent water is
#            removed with the collection's own `jrc_perm_water` band.
#   border   USDOS/LSIB_SIMPLE/2017, to keep Indian and Afghan flooding out of
#            Pakistan's totals (the raw footprints are basin-wide).
#   grid     the district raster of district_reports.py, 0.025 degree (~2.7 km)
# ---------------------------------------------------------------------------
import json
import os
import time

import numpy as np

from . import district_reports as dr
from . import flood_store as fs

VERSION = 1

# An event must put at least this much water inside Pakistan to be counted.
# Below it the "event" is a handful of 250 m pixels on the border, usually the
# edge of an Indian or Afghan flood: 95 footprints touch Pakistan, 44 clear
# this bar. Measured at 500 m, which is where the area test is run.
MIN_KM2 = 50.0

# How many separate events must have flooded a place before it counts as
# repeatedly flooded. Three is flood_atlas.py's rule ("flooded in three or
# more years"), kept the same so the two measures can be read side by side.
REPEAT = 3

GFD = "GLOBAL_FLOOD_DB/MODIS_EVENTS/V1"
GFD_SCALE_M = 250
BORDER = "USDOS/LSIB_SIMPLE/2017"

EVENT_PROPS = ("system:time_start", "pk_km2", "dfo_severity", "dfo_dead",
               "dfo_displaced", "dfo_main_cause", "id", "glide_index")


class HistoryUnavailable(Exception):
    """The flood history could not be built."""


def _path():
    return os.path.join(fs.root(), f"flood_history_v{VERSION}.json")


# ------------------------------------------------------------------ earth engine
def _pakistan(ee):
    return ee.FeatureCollection(BORDER).filter(
        ee.Filter.eq("country_na", "Pakistan")).geometry()


def _events(ee, pak):
    """The GFD events that flooded at least MIN_KM2 inside Pakistan."""
    area = ee.Image.pixelArea().divide(1e6)

    def tag(im):
        wet = im.select("flooded").updateMask(im.select("jrc_perm_water").eq(0))
        km2 = area.updateMask(wet).reduceRegion(
            ee.Reducer.sum(), pak, 500, maxPixels=int(1e9), bestEffort=True).get("area")
        return im.set("pk_km2", km2)

    return (ee.ImageCollection(GFD).filterBounds(pak).map(tag)
            .filter(ee.Filter.gt("pk_km2", MIN_KM2)))


def _bands(ee, coll, pak):
    """Three bands on the district grid, from one server-side summation.

    ever   share of the cell observed flooded at least once
    rep    share of the cell observed flooded in REPEAT or more separate events
    times  mean number of events that flooded the cell's 250 m pixels
    """
    def binary(im):
        return (im.select("flooded").eq(1)
                .And(im.select("jrc_perm_water").eq(0))
                .unmask(0).rename("f"))

    # Sum first, then aggregate once. A per-event aggregation would cost 44
    # reduceResolution chains instead of one.
    times = coll.map(binary).sum().clip(pak).unmask(0).setDefaultProjection(
        crs="EPSG:4326", scale=GFD_SCALE_M)
    g = {"west": dr._WIN["west"], "north": dr._WIN["north"], "res": dr._FINE}

    def grid(img, name):
        return (img.reduceResolution(ee.Reducer.mean(), maxPixels=4096)
                .reproject(crs="EPSG:4326",
                           crsTransform=[g["res"], 0, g["west"], 0, -g["res"], g["north"]])
                .rename(name))

    return ee.Image.cat([
        grid(times.gte(1), "ever"),
        grid(times.gte(REPEAT), "rep"),
        grid(times, "times"),
    ])


def _pixels(ee, img, bands, strips=4):
    """Band by band in horizontal strips, over the district window."""
    h, w = dr.raster()["shape"]
    res, west, north = dr._FINE, dr._WIN["west"], dr._WIN["north"]
    step = -(-h // strips)
    out = {}
    for b in bands:
        parts = []
        for r0 in range(0, h, step):
            rows = min(step, h - r0)
            arr = ee.data.computePixels({
                "expression": img.select([b]),
                "fileFormat": "NUMPY_NDARRAY",
                "grid": {
                    "dimensions": {"width": w, "height": rows},
                    "affineTransform": {"scaleX": res, "shearX": 0, "translateX": west,
                                        "shearY": 0, "scaleY": -res,
                                        "translateY": north - r0 * res},
                    "crsCode": "EPSG:4326"},
            })
            a = np.asarray(arr[b] if arr.dtype.names else arr, np.float64).reshape(rows, w)
            # Masked pixels arrive as a huge fill value, not NaN. Outside the
            # flood record means "not observed flooded", which is zero here.
            a[~np.isfinite(a) | (np.abs(a) > 1e20)] = 0.0
            parts.append(a.astype(np.float32))
        out[b] = np.vstack(parts)
    return out


def _to_pixels(grid_arr):
    """An (h, w) grid as an array over dr.raster()'s sorted pixel list."""
    R = dr.raster()
    pos = R["pos"]
    out = np.zeros(len(R["d"]), np.float32)
    inside = pos >= 0
    out[pos[inside]] = grid_arr.ravel()[inside]
    return out


# ------------------------------------------------------------------ building
def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _register(rows):
    """The event list, newest first, with dates and human attributes."""
    from datetime import datetime, timezone
    out = []
    for r in rows:
        rec = dict(zip(EVENT_PROPS, r))
        ms = rec.get("system:time_start")
        when = (datetime.fromtimestamp(ms / 1000, timezone.utc).date().isoformat()
                if ms else None)
        out.append({
            "date": when,
            "year": int(when[:4]) if when else None,
            "km2_in_pakistan": round(float(rec.get("pk_km2") or 0.0), 1),
            "severity": _num(rec.get("dfo_severity")),
            "dead": _num(rec.get("dfo_dead")),
            "displaced": _num(rec.get("dfo_displaced")),
            "cause": (str(rec.get("dfo_main_cause") or "").strip() or None),
            "gfd_id": rec.get("id"),
            "glide": (str(rec.get("glide_index") or "").strip() or None),
        })
    out.sort(key=lambda e: e["date"] or "", reverse=True)
    return out


def _envelopes(ever_pix, cell_km2, log):
    """How NCOP's own 20 flood extents line up with what was observed flooding.

    Pure local work: the extents are rasterised by flood_extent_exposure's own
    supersampled coverage(), so this adds no Earth Engine cost.
    """
    import uuid
    import zipfile

    import requests

    from . import flood_extent_exposure as fx

    R = dr.raster()
    session = requests.Session()
    union = np.zeros(len(R["d"]), np.float32)
    rows = {}
    for key, (river, severity) in fx.EXTENTS.items():
        zp = os.path.join(fs.root(), f".fh-{uuid.uuid4().hex[:6]}.zip")
        try:
            fx.fetch_extent(key, zp, session=session)
            with zipfile.ZipFile(zp) as z:
                shp = next(nm for nm in z.namelist() if nm.lower().endswith(".shp"))
            frac = fx.coverage(f"/vsizip/{zp.replace(os.sep, '/')}/{shp}")
        except Exception as e:                                  # noqa: BLE001
            log(f"  {key}: {type(e).__name__}: {e}")
            continue
        finally:
            try:
                os.remove(zp)
            except OSError:
                pass
        union = np.maximum(union, frac)
        env_km2 = float((frac * cell_km2).sum())
        both = float((frac * ever_pix * cell_km2).sum())
        rows[key] = {
            "river": river, "severity": severity,
            "envelope_km2": round(env_km2, 1),
            "observed_flooded_km2": round(both, 1),
            "share_of_envelope_observed": round(both / env_km2, 3) if env_km2 else None,
        }
        log(f"  {key:7s} {river} {severity}: {both:,.0f} of {env_km2:,.0f} km2 "
            f"observed ({(both / env_km2 * 100) if env_km2 else 0:.0f}%)")

    ever_km2 = float((ever_pix * cell_km2).sum())
    inside = float((np.minimum(union, 1.0) * ever_pix * cell_km2).sum())
    return rows, {
        "observed_flooded_km2": round(ever_km2, 1),
        "inside_any_envelope_km2": round(inside, 1),
        "share_of_observed_inside_an_envelope": round(inside / ever_km2, 3) if ever_km2 else None,
        "union_of_envelopes_km2": round(float((np.minimum(union, 1.0) * cell_km2).sum()), 1),
    }


def _build(log_to=None):
    say = log_to or (lambda s: None)
    from . import ews_layers as ews

    t0 = time.time()
    ee = ews._ee()
    pak = _pakistan(ee)
    coll = _events(ee, pak)

    n_touch = int(ee.ImageCollection(GFD).filterBounds(pak).size().getInfo())
    rows = coll.sort("system:time_start").reduceColumns(
        ee.Reducer.toList(len(EVENT_PROPS)), list(EVENT_PROPS)).get("list").getInfo()
    events = _register(rows)
    say(f"events: {n_touch} footprints touch Pakistan, {len(events)} flooded "
        f">{MIN_KM2:.0f} km2 inside it")
    if not events:
        raise HistoryUnavailable("no qualifying flood events - check the collection filter")

    arrs = _pixels(ee, _bands(ee, coll, pak), ["ever", "rep", "times"])
    say(f"recurrence grid fetched in {time.time() - t0:.0f} s")

    R = dr.raster()
    n, d = R["n"], R["d"]
    cell_km2 = ((111.32 * dr._FINE) ** 2
                * np.cos(np.radians(R["lat"].astype(np.float64)))).astype(np.float32)
    ever = np.clip(_to_pixels(arrs["ever"]), 0, 1)
    rep = np.clip(_to_pixels(arrs["rep"]), 0, 1)
    times = np.maximum(_to_pixels(arrs["times"]), 0)

    ever_km2 = np.bincount(d, weights=ever * cell_km2, minlength=n)
    rep_km2 = np.bincount(d, weights=rep * cell_km2, minlength=n)
    dist_km2 = np.bincount(d, weights=cell_km2, minlength=n)
    peak = np.zeros(n, np.float32)
    for i in range(n):
        s, c = R["starts"][i], R["counts"][i]
        if c:
            peak[i] = times[s:s + c].max()

    districts = {
        "names": [m["name"] for m in R["meta"]],
        "area_km2": [round(float(x), 1) for x in dist_km2],
        "ever_flooded_km2": [round(float(x), 1) for x in ever_km2],
        "repeatedly_flooded_km2": [round(float(x), 1) for x in rep_km2],
        "share_ever_flooded": [round(float(a / b), 3) if b else 0.0
                               for a, b in zip(ever_km2, dist_km2)],
        # Highest cell average in the district: each 0.025 degree cell holds about
        # 121 MODIS pixels, so this is "how many events hit the worst cell on
        # average", not a count at a single spot.
        "most_events_worst_cell": [round(float(x), 1) for x in peak],
    }

    say("comparing NCOP's own 20 flood extents against what was observed:")
    env, national = _envelopes(ever, cell_km2, say)

    years = sorted({e["year"] for e in events if e["year"]})
    return {
        "version": VERSION,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "seconds": round(time.time() - t0, 1),
        "source": {"collection": GFD, "native_scale_m": GFD_SCALE_M, "border": BORDER,
                   "grid_deg": dr._FINE, "min_event_km2": MIN_KM2, "repeat_events": REPEAT},
        "caveats": [
            "Observed history, not a forecast and not an extent product.",
            "MODIS is optical: flooding under monsoon cloud is missed. The Global "
            "Flood Database sees 10,894 km2 of the 2010 flood inside Pakistan, "
            "where NCOP's own SUPARCO extent covers about 76,000 km2.",
            "The collection ends in 2018, so the 2022 flood is not in it.",
            "A place with no record here was not observed flooded; that is not "
            "the same as not flooding.",
        ],
        "footprints_touching_pakistan": n_touch,
        "event_count": len(events),
        "years_covered": years,
        "events": events,
        "districts": districts,
        "extents": env,
        "national": national,
    }


# ------------------------------------------------------------------ reading
_CACHE = {"doc": None, "mtime": 0.0}


def load():
    """The cached flood history, or None if it has never been built."""
    path = _path()
    if not os.path.exists(path):
        return None
    m = os.path.getmtime(path)
    if _CACHE["doc"] is not None and _CACHE["mtime"] == m:
        return _CACHE["doc"]
    with open(path, encoding="utf-8") as f:
        _CACHE["doc"], _CACHE["mtime"] = json.load(f), m
    return _CACHE["doc"]


def for_district(i, doc=None):
    """What has been observed flooding district index `i`, or None."""
    doc = doc or load()
    if not doc:
        return None
    D = doc.get("districts") or {}
    names = D.get("names") or []
    if not (0 <= i < len(names)):
        return None
    return {
        "district": names[i],
        "ever_flooded_km2": D["ever_flooded_km2"][i],
        "repeatedly_flooded_km2": D["repeatedly_flooded_km2"][i],
        "share_ever_flooded": D["share_ever_flooded"][i],
        "most_events_worst_cell": D["most_events_worst_cell"][i],
        "years_covered": doc.get("years_covered") or [],
    }


# ------------------------------------------------------------------ board context
# A district's flood history is CONTEXT for a hazard, not a hazard of its own.
# It is attached only once something else has already raised that district's
# flood level: FFD, GloFAS and the rest reading normal is exactly when there is
# nothing to show, and an operator looking at a quiet day should not be handed a
# flood map. The flood season is when this will almost always fire - the lane is
# driven by the monsoon - but the gate is the CONDITION, not the calendar.
#
# Being out of season does NOT suppress it. That is the board's standing rule
# (decision_board.py's notes), and it is there for a reason: the 2022 floods
# began in mid-June, ahead of the monsoon's mean 1 July onset. The season only
# decides how prominent the context is, never whether a raised hazard is shown.
CONTEXT_MIN_LEVEL = 1          # the Flood Watch's ELEVATED = the board's Watch


def _sentence(rec, years, name):
    """The history as one plain sentence, with units on every number."""
    lo, hi = (years[0], years[-1]) if years else (None, None)
    span = f"between {lo} and {hi}" if lo else "in the satellite record"
    if rec["ever_flooded_km2"] < 1.0:
        return (f"No floodwater has been seen in {name} {span}. That record misses "
                f"flooding under monsoon cloud, so it does not mean the district "
                f"does not flood.")
    share = rec["share_ever_flooded"]
    out = (f"Satellites have seen floodwater on {rec['ever_flooded_km2']:,.0f} km² of "
           f"{name} — {share * 100:.0f}% of the district — {span}.")
    if rec["repeatedly_flooded_km2"] >= 1.0:
        out += (f" {rec['repeatedly_flooded_km2']:,.0f} km² of that went under in "
                f"{REPEAT} or more separate floods.")
    return out


def context(i, level, doc=None, in_season=None):
    """Observed flood history for district `i`, or None when there is nothing to show.

    `level` is the district's flood level on the 0-4 ladder. Below
    CONTEXT_MIN_LEVEL this returns None, so the board stays quiet in normal
    conditions. `in_season` only sets `prominent`; it never gates.
    """
    try:
        level = int(level)
    except (TypeError, ValueError):
        return None
    if level < CONTEXT_MIN_LEVEL:
        return None
    rec = for_district(i, doc=doc)
    if rec is None:
        return None
    doc = doc or load()
    years = (doc or {}).get("years_covered") or []
    return {
        "sentence": _sentence(rec, years, rec["district"]),
        "ever_flooded_km2": rec["ever_flooded_km2"],
        "share_ever_flooded": rec["share_ever_flooded"],
        "repeatedly_flooded_km2": rec["repeatedly_flooded_km2"],
        "years": [years[0], years[-1]] if years else None,
        "events": (doc or {}).get("event_count"),
        "prominent": bool(in_season),
        "src": "Global Flood Database (observed, MODIS 250 m)",
        "caveat": ("Observed history, not a forecast. The record ends in 2018, so the "
                   "2022 flood is not in it, and flooding under monsoon cloud is missed."),
    }


def worst_events(limit=10, doc=None):
    """The largest observed floods, by area inside Pakistan."""
    doc = doc or load()
    if not doc:
        return []
    return sorted(doc.get("events") or [], key=lambda e: e["km2_in_pakistan"],
                  reverse=True)[:limit]
