# project/ncop_internal/mhvra.py
# ---------------------------------------------------------------------------
# District Multi-Hazard Vulnerability and Risk Assessment (MHVRA) for NCOP.
#
# Structure: INFORM Subnational (JRC) - three dimensions on 0-10:
#   Hazard & Exposure (HE): floods, earthquakes, landslides, drought, heat -
#       how likely each is and how many people/assets sit in its reach;
#   Vulnerability (V): poverty (Meta Relative Wealth Index), dependent age
#       groups (children under 5 and people 65+, WorldPop 2020), rural share
#       (GHSL settlement model);
#   Lack of Coping Capacity (LCC): travel time to the nearest city
#       (Malaria Atlas Project 2015), health facilities and schools per person
#       and road density (NCOP's own GeoServer layers).
#   Risk = HE^(1/3) x V^(1/3) x LCC^(1/3)  (INFORM). Classes: under 2 very low,
#   Classes are quintiles across Pakistan's districts (relative index).
#   Hazards combine as 10 - [prod(10 - h_i)]^(1/n) (INFORM natural hazard).
#
# Exposure: every hazard is turned into the FRACTION of each 0.025° district
# pixel it covers (1-in-100-year floodplain from JRC/GloFAS at 90 m; ground
# steeper than 25° from SRTM 90 m; ...), then multiplied by NCOP's existing
# per-pixel exposure weights (population GPW 2020, highways, motorways,
# schools, health facilities, settlements). So "people in the 100-year
# floodplain" or "km of highway on steep ground" come out per district with no
# polygon upload and no PostGIS. Built-up area (GHSL 2020) stands for buildings.
#
# Cost: two Earth Engine computePixels calls (hazard bands, social bands) and
# one local read of GEM's seismic hazard map (clipped to Pakistan, 0.8 MB),
# once a month by `manage.py build_mhvra` (never by the web process). The result is a ~200 KB JSON.
#
# Limits (shown in the board): relative index for ranking districts, not a
# loss estimate; GPW population is 2020; the 100-year floodplain covers rivers
# in the GloFAS network, not hill torrents or urban drainage; landslide
# exposure uses slope only; the earthquake layer is rock-site PGA with 10% in
# 50 years (GEM 2023, CC BY-NC-SA 4.0) and does not replace the building code.
# ---------------------------------------------------------------------------

import json
import logging
import os
import time

import numpy as np
from django.conf import settings

from . import district_reports as dr

log = logging.getLogger(__name__)

COARSE = 0.25
GRID = {"west": 60.0, "east": 78.0, "south": 23.25, "north": 37.25, "res": 0.025}
PGA_HIGH = 0.30                 # g, 475-year: "high" seismic hazard (Building Code of Pakistan zones 3-4 start about here)
CLASS_NAMES = ["Very low", "Low", "Medium", "High", "Very high"]   # quintiles across Pakistan's districts (relative index)
FLOOR = 0.5                     # a dimension at 0 must not erase the other two
SOURCES = {
    "flood": "JRC/GloFAS river flood hazard map, 1-in-100-year depth (90 m)",
    "earthquake": "GEM Global Seismic Hazard Map 2023, PGA 10% in 50 years on rock (CC BY-NC-SA 4.0)",
    "landslide": "Ground steeper than 25° (SRTM 90 m), as NCOP's road landslide classes",
    "drought": "Share of months 1991-2022 with 12-month SPEI under -1.5 (SPEIbase 2.11)",
    "heat": "Days a year with a maximum of 40 °C or more, 1991-2019 (ERA5 daily)",
    "wealth": "Meta Relative Wealth Index (about 2.4 km)",
    "age": "Children under 5 and people 65+ (WorldPop 2020, 100 m)",
    "rural": "Population outside towns and cities (GHSL settlement model 2020)",
    "built": "Built-up area (GHSL 2020, 100 m)",
    "access": "Travel time to the nearest city of 50,000+ (Malaria Atlas Project 2015)",
    "assets": "Population GPW 2020; roads, schools, health facilities, settlements from NCOP's GeoServer",
}

_S = {"doc": None, "at": 0.0}


def _path():
    return os.path.join(dr._root(), "mhvra.json")


def _shape(res=None):
    g = GRID
    res = res or g["res"]
    return int(round((g["north"] - g["south"]) / res)), int(round((g["east"] - g["west"]) / res))


def _pixels(ee, img, bands, strips=4, res=None):
    """Band by band, in horizontal strips: keeps each Earth Engine request within its memory limit."""
    g = GRID
    res = res or g["res"]
    rows, cols = _shape(res)
    step = -(-rows // strips)
    out = {}
    for b in bands:
        parts = []
        for r0 in range(0, rows, step):
            h = min(step, rows - r0)
            arr = ee.data.computePixels({"expression": img.select([b]), "fileFormat": "NUMPY_NDARRAY", "grid": {
                "dimensions": {"width": cols, "height": h},
                "affineTransform": {"scaleX": res, "shearX": 0, "translateX": g["west"], "shearY": 0,
                                    "scaleY": -res, "translateY": g["north"] - r0 * res},
                "crsCode": "EPSG:4326"}})
            a = np.asarray(arr[b] if arr.dtype.names else arr, np.float64).reshape(h, cols)
            a[~np.isfinite(a) | (np.abs(a) > 1e20)] = np.nan          # masked pixels arrive as huge fill values
            parts.append(a.astype(np.float32))
        out[b] = np.vstack(parts)
        log.info("mhvra: band %s fetched", b)
    return out


def _to_grid(ee, img, reducer, max_px=4096):
    g = GRID
    return img.reduceResolution(reducer, maxPixels=max_px).reproject(crs="EPSG:4326", crsTransform=[g["res"], 0, g["west"], 0, -g["res"], g["north"]])


def _to_grid2(ee, img, reducer, mid=0.0025):
    """Two-step aggregation (to about 280 m, then the grid): keeps fine sources within Earth Engine's limits."""
    g = GRID
    step1 = img.reduceResolution(reducer, maxPixels=1024).reproject(crs="EPSG:4326", crsTransform=[mid, 0, g["west"], 0, -mid, g["north"]])
    return _to_grid(ee, step1, reducer, 1024)


def _hazard_bands(ee):
    box = ee.Geometry.Rectangle([GRID["west"], GRID["south"], GRID["east"], GRID["north"]])
    flood = (ee.ImageCollection("JRC/CEMS_GLOFAS/FloodHazard/v1").filterBounds(box)
             .filter(ee.Filter.stringContains("system:index", "RP100")).mosaic().select("depth").gt(0).unmask(0))
    steep = ee.Terrain.slope(ee.Image("CGIAR/SRTM90_V4")).gte(25).unmask(0)
    spei = ee.ImageCollection("CSIC/SPEI/2_11").filterDate("1991-01-01", "2023-01-01").select("SPEI_12_month")
    drought = spei.map(lambda i: i.lt(-1.5)).mean()
    era = ee.ImageCollection("ECMWF/ERA5/DAILY").filterDate("1991-01-01", "2020-01-01").select("maximum_2m_air_temperature")
    heat = era.map(lambda i: i.gte(313.15)).sum().divide(29)
    built = ee.Image("JRC/GHSL/P2023A/GHS_BUILT_S/2020").select("built_surface")
    img = ee.Image.cat([
        _to_grid(ee, flood.setDefaultProjection(crs="EPSG:4326", scale=90), ee.Reducer.mean()).rename("flood"),
        _to_grid2(ee, steep, ee.Reducer.mean()).rename("steep"),
        _to_grid2(ee, built.divide(1e4), ee.Reducer.mean()).rename("built_frac"),
    ])
    fine = {**_pixels(ee, img, ["flood"]), **_pixels(ee, img, ["steep", "built_frac"], strips=24)}
    # Climate statistics are 0.25-0.5° data: fetched on a 0.25° grid (100x fewer pixels), sampled per district pixel later.
    coarse = _pixels(ee, ee.Image.cat([drought.rename("drought"), heat.rename("heat")]), ["drought", "heat"], strips=1, res=COARSE)
    return fine, coarse


def _social_bands(ee):
    box = ee.Geometry.Rectangle([GRID["west"], GRID["south"], GRID["east"], GRID["north"]])
    wp = ee.ImageCollection("WorldPop/GP/100m/pop_age_sex_cons_unadj").filter(ee.Filter.eq("country", "PAK")).first()
    dep = wp.select(["M_0", "F_0", "M_1", "F_1", "M_65", "F_65", "M_70", "F_70", "M_75", "F_75", "M_80", "F_80"]).reduce(ee.Reducer.sum())
    smod = ee.Image("JRC/GHSL/P2023A/GHS_SMOD/2020").select("smod_code")
    rural = smod.lte(13).unmask(0)
    rwi = (ee.FeatureCollection("projects/sat-io/open-datasets/facebook/relative_wealth_index").filterBounds(box)
           .reduceToImage(["rwi"], ee.Reducer.mean()))
    access = ee.Image("projects/malariaatlasproject/assets/accessibility/accessibility_to_cities/2015_v1_0").select("accessibility")   # the 2019 healthcare map asset is corrupted in Earth Engine
    img = ee.Image.cat([
        _to_grid(ee, dep, ee.Reducer.sum()).rename("dep"),
        _to_grid(ee, wp.select("population"), ee.Reducer.sum()).rename("wp_pop"),
        _to_grid(ee, rural, ee.Reducer.mean()).rename("rural"),
        rwi.reproject(crs="EPSG:4326", scale=2400).rename("rwi").resample("bilinear"),
        _to_grid(ee, access, ee.Reducer.mean()).rename("access"),
    ])
    return _pixels(ee, img, ["dep", "wp_pop", "rural", "rwi", "access"])


def _gem_pga():
    from osgeo import gdal
    path = os.path.join(settings.MEDIA_ROOT, "mhvra", "gem_pga475_pakistan.tif")
    ds = gdal.Open(path)
    try:
        b = ds.GetRasterBand(1)
        a = np.frombuffer(b.ReadRaster(0, 0, ds.RasterXSize, ds.RasterYSize, buf_type=gdal.GDT_Float32), np.float32)
        a = a.reshape(ds.RasterYSize, ds.RasterXSize).copy()
        if b.GetNoDataValue() is not None:
            a[a == b.GetNoDataValue()] = np.nan
        return a, ds.GetGeoTransform()
    finally:
        ds = None


def _sample(arr, gt, lon, lat):
    col = np.floor((lon - gt[0]) / gt[1]).astype(np.int64)
    row = np.floor((lat - gt[3]) / gt[5]).astype(np.int64)
    h, w = arr.shape
    ok = (col >= 0) & (col < w) & (row >= 0) & (row < h)
    out = np.full(lon.shape, np.nan, np.float32)
    out[ok] = arr[row[ok], col[ok]]
    return out


# ------------------------------------------------------------------ scoring
def scale(x, lo, hi, log=False):
    """0-10, clipped. log: on log10(1 + x)."""
    x = np.asarray(x, np.float64)
    if log:
        x, lo, hi = np.log10(1 + np.maximum(x, 0)), np.log10(1 + lo), np.log10(1 + hi)
    return np.clip(10 * (x - lo) / (hi - lo), 0, 10)


def rank_scale(x):
    """0-10 between the 5th and 95th percentile across districts (robust min-max)."""
    x = np.asarray(x, np.float64)
    lo, hi = np.nanpercentile(x, 5), np.nanpercentile(x, 95)
    return np.clip(10 * (x - lo) / max(hi - lo, 1e-9), 0, 10)


def combine_hazards(scores):
    """INFORM natural-hazard aggregation: 10 - [prod(10 - h_i)]^(1/n)."""
    s = np.asarray(scores, np.float64)
    return 10 - np.prod(10 - s, axis=0) ** (1 / s.shape[0])


def risk_of(he, v, lcc):
    f = lambda x: np.maximum(np.asarray(x, np.float64), FLOOR)
    return np.cbrt(f(he) * f(v) * f(lcc))


def drought_score(pct_months, rural_pct):
    """0-10 from the share of months in severe drought (0-25%), weighted towards rural people, whose livelihoods
    depend on rain (an urban district keeps 30% of the score)."""
    if pct_months is None:
        return 0.0
    rural = (rural_pct if rural_pct is not None else 50) / 100
    return float(scale(pct_months / 100, 0, 0.25)) * (0.3 + 0.7 * rural)


def heat_score(days):
    """0-10 over 0-120 days a year at 40 °C or more (Jacobabad and Sibi reach about 125)."""
    return 0.0 if days is None else float(scale(days, 0, 120))


def classify(doc):
    """Risk from the three dimensions, and its class by quintile across districts. The dimensions are scaled
    relative to Pakistan's districts, so INFORM's fixed global thresholds would put most districts at High;
    quintiles say plainly 'compared with the other districts'."""
    D = doc.get("districts") or {}
    if not D:
        return doc
    keys = list(D)
    for k in keys:                     # drought and heat scores from the stored values (scales kept in one place)
        val = D[k].get("values")
        if not val or "hazards" not in D[k]:
            continue
        D[k]["hazards"]["drought"] = round(float(drought_score(val.get("drought_pct_months"), val.get("rural_pct"))), 1)
        D[k]["hazards"]["heat"] = round(float(heat_score(val.get("heat_days"))), 1)
        D[k]["he"] = round(float(combine_hazards([[x or 0] for x in D[k]["hazards"].values()])[0]), 1)
    r = risk_of([D[k]["he"] for k in keys], [D[k]["v"] for k in keys], [D[k]["lcc"] for k in keys])
    cuts = np.percentile(r, [20, 40, 60, 80])
    for k, x in zip(keys, r):
        D[k]["risk"] = round(float(x), 1)
        D[k]["class"] = CLASS_NAMES[int(np.searchsorted(cuts, x, side="right"))]
    doc["class_cuts"] = [round(float(c), 2) for c in cuts]
    return doc


def _exposure_score(people, share):
    """INFORM physical exposure: half absolute people (log scale, 1 k to 2 M), half share of the population."""
    return 0.5 * scale(people, 1e3, 2e6, log=True) + 0.5 * scale(share, 0, 0.5)


def _build():
    from .ews_layers import _ee
    ee = _ee()
    R = dr.raster()
    n, d = R["n"], R["d"]
    lon, lat = R["lon"].astype(np.float64), R["lat"].astype(np.float64)
    E = dr.exposure(block=True)
    if not E:
        raise RuntimeError("district exposure not ready")
    gt = (GRID["west"], GRID["res"], 0, GRID["north"], 0, -GRID["res"])
    fine, coarse = _hazard_bands(ee)
    gtc = (GRID["west"], COARSE, 0, GRID["north"], 0, -COARSE)
    hz = {**{k: _sample(v, gt, lon, lat) for k, v in fine.items()}, **{k: _sample(v, gtc, lon, lat) for k, v in coarse.items()}}
    so = {k: _sample(v, gt, lon, lat) for k, v in _social_bands(ee).items()}
    pga_arr, pga_gt = _gem_pga()
    pga = _sample(pga_arr, pga_gt, lon, lat)

    def per(key, field=None, mask=None):
        """Sum over a district of asset `key` (pixel weights) x field (fraction) [x mask]."""
        pix, w = E[key]
        f = np.ones(len(pix)) if field is None else np.nan_to_num(field[pix])
        if mask is not None:
            f = f * mask[pix]
        return np.bincount(d[pix], weights=w * f, minlength=n)

    def popmean(field):
        pix, w = E["population"]
        v = field[pix]
        ok = np.isfinite(v)
        s = np.bincount(d[pix][ok], weights=(w * v)[ok], minlength=n)
        ws = np.bincount(d[pix][ok], weights=w[ok], minlength=n)
        return np.where(ws > 0, s / np.maximum(ws, 1e-9), np.nan)

    pop = per("population")
    shares = lambda people: np.where(pop > 0, people / np.maximum(pop, 1), 0)
    seis = (pga >= PGA_HIGH).astype(np.float32)
    exp = {
        "flood": {k: per(k, hz["flood"]) for k in ("population", "highways_km", "motorways_km", "schools", "health", "settlements")},
        "landslide": {k: per(k, hz["steep"]) for k in ("population", "highways_km", "schools", "health", "settlements")},
        "earthquake": {k: per(k, seis) for k in ("population", "schools", "health", "settlements")},
    }
    cell_km2 = (111.32 * GRID["res"]) ** 2 * np.cos(np.radians(lat))
    built = np.nan_to_num(hz["built_frac"]) * cell_km2       # km2 built per district pixel
    built_total = np.bincount(d, weights=built, minlength=n)
    built_flood = np.bincount(d, weights=built * np.nan_to_num(hz["flood"]), minlength=n)

    pga_mean = popmean(pga)
    h = {
        "flood": _exposure_score(exp["flood"]["population"], shares(exp["flood"]["population"])),
        "earthquake": 0.5 * scale(pga_mean, 0.05, 0.5) + 0.5 * _exposure_score(exp["earthquake"]["population"], shares(exp["earthquake"]["population"])),
        "landslide": _exposure_score(exp["landslide"]["population"], shares(exp["landslide"]["population"])),
        "drought": scale(popmean(hz["drought"]), 0.02, 0.15),
        "heat": scale(popmean(hz["heat"]), 0, 60),
    }
    he = combine_hazards([h[k] for k in h])

    dep = np.bincount(d, weights=np.nan_to_num(so["dep"]), minlength=n)
    wp = np.bincount(d, weights=np.nan_to_num(so["wp_pop"]), minlength=n)
    dep_share = np.where(wp > 0, dep / np.maximum(wp, 1), np.nan)
    rwi = popmean(so["rwi"])
    rural = popmean(so["rural"])
    v_parts = {"poverty": 10 - rank_scale(np.nan_to_num(rwi, nan=np.nanmedian(rwi))),
               "dependants": rank_scale(np.nan_to_num(dep_share, nan=np.nanmedian(dep_share))),
               "rural": scale(rural, 0, 1)}
    v = (v_parts["poverty"] + v_parts["dependants"] + v_parts["rural"]) / 3

    access = popmean(so["access"])
    area_km2 = np.bincount(d, minlength=n) * (111.32 * GRID["res"]) ** 2 * np.cos(np.radians(np.bincount(d, weights=lat, minlength=n) / np.maximum(np.bincount(d, minlength=n), 1)))
    road_density = (per("highways_km") + per("motorways_km")) / np.maximum(area_km2, 1) * 1000
    health_pc = per("health") / np.maximum(pop, 1) * 1e5
    school_pc = per("schools") / np.maximum(pop, 1) * 1e4
    c_parts = {"access": scale(access, 15, 240, log=True),
               "health": 10 - rank_scale(health_pc), "schools": 10 - rank_scale(school_pc), "roads": 10 - rank_scale(road_density)}
    lcc = (c_parts["access"] * 2 + c_parts["health"] + c_parts["schools"] + c_parts["roads"]) / 5
    risk = risk_of(he, v, lcc)

    r1 = lambda x: None if x is None or not np.isfinite(x) else round(float(x), 1)
    districts = {}
    for i in range(n):
        if not pop[i]:
            continue
        districts[str(i)] = {
            "risk": r1(risk[i]), "class": None, "he": r1(he[i]), "v": r1(v[i]), "lcc": r1(lcc[i]),
            "hazards": {k: r1(h[k][i]) for k in h}, "vuln": {k: r1(x[i]) for k, x in v_parts.items()},
            "coping": {k: r1(x[i]) for k, x in c_parts.items()},
            "values": {"pga_g": None if not np.isfinite(pga_mean[i]) else round(float(pga_mean[i]), 2),
                       "rwi": None if not np.isfinite(rwi[i]) else round(float(rwi[i]), 2),
                       "dependants_pct": None if not np.isfinite(dep_share[i]) else round(100 * float(dep_share[i])),
                       "rural_pct": None if not np.isfinite(rural[i]) else round(100 * float(rural[i])),
                       "city_minutes": r1(access[i]), "health_per_100k": r1(health_pc[i]), "road_km_per_1000km2": r1(road_density[i])},
            "exposed": {hk: {k: round(float(x[i]), 1) for k, x in ex.items()} for hk, ex in exp.items()},
            "built_km2": round(float(built_total[i]), 1), "built_flood_km2": round(float(built_flood[i]), 1),
            "population": round(float(pop[i])),
        }
    heat_mean = popmean(hz["heat"])
    for k, dd in districts.items():
        dd["values"]["heat_days"] = r1(heat_mean[int(k)])
        dd["values"]["drought_pct_months"] = r1(100 * popmean(hz["drought"])[int(k)])
    return classify({"built_at": time.time(), "method": "INFORM Subnational structure; see mhvra.py", "sources": SOURCES,
                     "classes": CLASS_NAMES, "pga_high_g": PGA_HIGH, "districts": districts})


def districts():
    """(state, doc). Read-only: the web process never builds the MHVRA (about 20 minutes of Earth Engine work).
    Build it with `manage.py build_mhvra` (monthly scheduled job)."""
    path = _path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return "unavailable", {"error": "not built yet: run manage.py build_mhvra"}
    if _S["doc"] is None or _S["at"] != mtime:
        with open(path, encoding="utf-8") as f:
            _S.update(doc=classify(json.load(f)), at=mtime)
    old = time.time() - _S["doc"].get("built_at", mtime) > 45 * 86400
    return ("stale" if old else "ok"), _S["doc"]
