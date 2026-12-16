"""Tehsil profiles — the drill-down under a district on the Decision Board.

WHAT THIS IS, AND WHAT IT DELIBERATELY IS NOT
---------------------------------------------
This gives, for each of Pakistan's 578 tehsils, **who and what is there**:
population, built-up land, roads, settlements, schools, health facilities and
road bridges, reduced from the very same per-pixel exposure arrays the district
figures already use (``district_reports.exposure()``), so it costs **no extra
Earth Engine request and no extra download** — only one rasterisation.

It does **not** give a tehsil-level hazard forecast, and that is a measured
decision rather than an omission:

  * ECMWF IFS, which drives rain, snow, heat, wind and thunderstorm levels, is
    on a 0.25° grid — about 24 km across at Pakistan's latitudes.
  * The median tehsil is ~989 km², i.e. roughly 31 km across — about **one**
    ECMWF cell.

Splitting a district's forecast level across its tehsils would therefore repeat
the same number in most tehsils and invent differences in the rest.  The honest
drill-down is the static picture: the forecast stays at district level, where
the model actually resolves, and the tehsil answers "of the people in this
district, where are they".

GRID AND COVERAGE
-----------------
Tehsils are burned onto the identical 0.025° (~2.7 km) window the district
raster uses (``district_reports._WIN`` / ``_FINE``), so a pixel's tehsil and its
district are read from the same coordinates.

Measured on the live layer (578 features):
  * median 128 pixels (~989 km²);
  * 17 tehsils (2.9%) are under 10 pixels, nearly all Karachi towns;
  * exactly **one**, Keti Bunder, lands on no pixel centre at all.  It gets a
    centroid fallback pixel, which is flagged in its record as ``tiny``.

``ALL_TOUCHED=TRUE`` was tested and rejected: it loses three tehsils rather than
one, because neighbours overwrite each other at shared edges.  Tehsils are a
clean partition, so the default (pixel-centre) burn is correct.

SOURCE ORDER
------------
``admin_boundaries_global`` on .21 is tried first here, unlike the district
raster which tries gcop on .35 first.  .35 has been unreachable and times out
after 300 s; this file is built on demand, so a five-minute stall would be felt
directly by whoever opened the drill-down.  gcop stays as the fallback.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
import zipfile

import numpy as np

from . import district_reports as dr
from . import gefs_districts as gd

log = logging.getLogger(__name__)

VERSION = 1

# .21 first — see the module docstring. Both are SHAPE-ZIP WFS, same as the districts.
SOURCES = (
    ("admin_boundaries_global",
     "http://172.18.7.21:8080/geoserver/admin_boundaries_global/ows?service=WFS&version=1.0.0"
     "&request=GetFeature&typeName=admin_boundaries_global:tehsil_boundary&outputFormat=SHAPE-ZIP"),
    ("gcop",
     "http://172.18.7.35:8080/geoserver/gcop/ows?service=WFS&version=1.0.0&request=GetFeature"
     "&typeName=gcop:tehsil_boundary&outputFormat=SHAPE-ZIP"),
)
FETCH_TIMEOUT = 180

# What a tehsil record reports, in the order the card shows it.
# (exposure key, label, decimals)
FIELDS = [
    ("population", "people", 0),
    ("built_up_km2", "km2 of built-up land", 1),
    ("settlements", "settlements", 0),
    ("roads_km", "km of road", 0),
    ("schools", "schools", 0),
    ("health", "health facilities", 0),
    ("bridges", "road bridges", 0),
]
LABELS = {k: lab for k, lab, _ in FIELDS}

_T = {"data": None}
_lock = threading.Lock()
_P = {"data": None, "error": None}
_p_lock = threading.Lock()


class TehsilsUnavailable(Exception):
    """The tehsil index could not be built (no boundary server answered)."""


# ----------------------------------------------------------------- the raster
def _fetch(dest):
    """Download the tehsil shapefile from the first source that answers; returns the workspace."""
    import requests

    trouble = []
    for workspace, url in SOURCES:
        try:
            with requests.get(url, stream=True, timeout=FETCH_TIMEOUT) as r:
                r.raise_for_status()
                with open(dest, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
            # GeoServer reports some failures as a 200 carrying an XML exception
            # report, so check for the shapefile here and let the next source be tried.
            with zipfile.ZipFile(dest) as z:
                if not any(n.lower().endswith(".shp") for n in z.namelist()):
                    raise TehsilsUnavailable("response contained no shapefile")
            return workspace
        except Exception as e:                       # noqa: BLE001 - any failure means "try next"
            trouble.append(f"{workspace}: {type(e).__name__}")
            try:
                os.remove(dest)
            except OSError:
                pass
    raise TehsilsUnavailable("no tehsil boundary server answered (" + "; ".join(trouble) + ")")


def _field(feat, *names):
    for n in names:
        try:
            v = feat.GetField(n)
        except Exception:                            # noqa: BLE001 - column absent in this source
            continue
        if v:
            return str(v).strip()
    return ""


def _rasterize(shp_path):
    """Burn every tehsil (value = index + 1) onto the district window.

    Returns (raster, meta). Mirrors gefs_districts._rasterize, streaming one
    feature at a time so the whole layer never sits in memory as geometry.
    """
    from osgeo import gdal, ogr, osr

    src = ogr.Open(shp_path)
    if src is None:
        raise TehsilsUnavailable("tehsil shapefile unreadable")
    lyr = src.GetLayer(0)
    h, w = gd._window_shape()
    ds = gdal.GetDriverByName("MEM").Create("", w, h, 1, gdal.GDT_Int16)
    ds.SetGeoTransform((dr._WIN["west"], dr._FINE, 0, dr._WIN["north"], 0, -dr._FINE))
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(4326)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds.SetProjection(srs.ExportToWkt())
    mem_drv = ogr.GetDriverByName("Memory")
    meta = []
    feat = lyr.GetNextFeature()
    while feat is not None:
        geom = feat.GetGeometryRef()
        if geom is not None and not geom.IsEmpty():
            i = len(meta)
            c = geom.Centroid()
            meta.append({
                "name": _field(feat, "name", "tehsil", "TEHSIL"),
                "district": _field(feat, "district", "DISTRICT"),
                "province": _field(feat, "province", "PROVINCE"),
                "centroid": [round(c.GetX(), 4), round(c.GetY(), 4)],
            })
            mem = mem_drv.CreateDataSource("t")
            ml = mem.CreateLayer("t", srs, geom.GetGeometryType())
            f2 = ogr.Feature(ml.GetLayerDefn())
            f2.SetGeometry(geom)
            ml.CreateFeature(f2)
            # Pixel-centre burn, NOT ALL_TOUCHED: see the module docstring.
            gdal.RasterizeLayer(ds, [1], ml, burn_values=[i + 1])
            f2 = ml = mem = None
        feat = lyr.GetNextFeature()
    if not meta:
        raise TehsilsUnavailable("no tehsil features")
    # ReadRaster + frombuffer, not ReadAsArray: this GDAL build's gdal_array
    # extension is compiled against a different numpy ABI and fails to import.
    # gefs_districts._rasterize reads the band the same way for the same reason.
    band = ds.GetRasterBand(1)
    raster = np.frombuffer(band.ReadRaster(0, 0, w, h, buf_type=gdal.GDT_Int16), np.int16).reshape(h, w).copy()
    ds = src = None
    return raster, meta


def _raster_path():
    return os.path.join(dr._root(), f"_tehsil_raster_v{VERSION}.npz")


def _meta_path():
    return os.path.join(dr._root(), f"_tehsil_raster_meta_v{VERSION}.json")


def _build(path, meta_path):
    tmp_zip = os.path.join(dr._root(), f".tehsils-{uuid.uuid4().hex[:6]}.zip")
    try:
        source = _fetch(tmp_zip)
        with zipfile.ZipFile(tmp_zip) as z:
            shp = next(n for n in z.namelist() if n.lower().endswith(".shp"))
        raster, meta = _rasterize(f"/vsizip/{tmp_zip.replace(os.sep, '/')}/{shp}")
        tmp = f"{path}.tmp{uuid.uuid4().hex[:6]}.npz"
        np.savez_compressed(tmp, raster=raster)
        os.replace(tmp, path)
        dr._atomic_json(meta_path, {"version": VERSION, "tehsils": meta, "source": source})
    finally:
        try:
            os.remove(tmp_zip)
        except OSError:
            pass


def raster():
    """Tehsil raster as a sorted pixel list, shaped exactly like district_reports.raster().

    {meta, t (tehsil per pixel), pix (pixel index into the DISTRICT pixel list),
     n, counts, tiny (set of tehsil indices with no pixel of their own)}

    ``pix`` is the key to everything cheap here: every exposure array is indexed
    by the district raster's pixel order, so once each tehsil pixel knows its
    position in that order, every class reduces with one bincount.
    """
    if _T["data"] is not None:
        return _T["data"]
    with _lock:
        if _T["data"] is not None:
            return _T["data"]
        path, meta_path = _raster_path(), _meta_path()
        if not (os.path.exists(path) and os.path.exists(meta_path)):
            _build(path, meta_path)
        with np.load(path) as z:
            ras = z["raster"]
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)["tehsils"]
        R = dr.raster()
        h, w = ras.shape
        flat = np.flatnonzero(ras.ravel() > 0)
        t = ras.ravel()[flat].astype(np.int32) - 1
        # Position in the district raster's sorted pixel list; -1 where the tehsil
        # covers a pixel no district does (coastline and border slivers).
        pix = R["pos"][flat.astype(np.int64)]
        keep = pix >= 0
        t, pix = t[keep], pix[keep].astype(np.int64)
        n = len(meta)
        counts = np.bincount(t, minlength=n)
        # Keti Bunder is the one tehsil whose shape contains no pixel centre at
        # this grid. Give it the pixel its centroid falls in, and mark it, so the
        # card can say the figure is a single-cell estimate rather than a sum.
        tiny = []
        missing = np.flatnonzero(counts == 0)
        if len(missing):
            lons = np.array([meta[i]["centroid"][0] for i in missing], np.float64)
            lats = np.array([meta[i]["centroid"][1] for i in missing], np.float64)
            p = dr.pixel_of(lons, lats)
            add_t, add_p = [], []
            for i, pp in zip(missing, p):
                tiny.append(int(i))
                if pp >= 0:
                    add_t.append(int(i))
                    add_p.append(int(pp))
            if add_t:
                t = np.concatenate([t, np.array(add_t, np.int32)])
                pix = np.concatenate([pix, np.array(add_p, np.int64)])
                counts = np.bincount(t, minlength=n)
        # Which district each tehsil belongs to is decided GEOMETRICALLY, by the
        # district most of its pixels fall in, not by the layer's own `district`
        # text column. That column is free text and is wrong for three tehsils
        # ("Bahwalnagar" and "Bahwalpur" are misspelt, and one reads "na"), which
        # would have stranded them under district names the board does not have.
        # Measured agreement between the two: reported by `agreement()`.
        dpix = dr.raster()["d"][pix]
        nd = dr.raster()["n"]
        # (tehsil, district) pair counts in one bincount over a combined key.
        pair = np.bincount(t.astype(np.int64) * nd + dpix.astype(np.int64), minlength=n * nd)
        owner = pair.reshape(n, nd).argmax(axis=1).astype(np.int32)
        _T["data"] = {"meta": meta, "t": t, "pix": pix, "n": n, "counts": counts,
                      "tiny": set(tiny), "owner": owner}
        return _T["data"]


def agreement():
    """How often the layer's own `district` text matches the geometric owner.

    Kept as a function rather than a comment so the claim can be re-measured
    whenever the boundary layer is replaced.
    """
    T = raster()
    names = [m["name"] for m in dr.raster()["meta"]]
    same = sum(1 for i, m in enumerate(T["meta"])
               if T["counts"][i] and m["district"] == names[T["owner"][i]])
    sized = int((T["counts"] > 0).sum())
    return {"agree": same, "of": sized, "pct": round(100.0 * same / sized, 1) if sized else None,
            "disagree": [(m["name"], m["district"], names[T["owner"][i]])
                         for i, m in enumerate(T["meta"])
                         if T["counts"][i] and m["district"] != names[T["owner"][i]]]}


# --------------------------------------------------------------- the profiles
def _profiles():
    """{district name: [tehsil record, ...]} — static, built once.

    Every figure is a bincount over the per-pixel exposure arrays the district
    numbers already use, so this adds no fetch of its own.
    """
    T = raster()
    E = dr.exposure(block=True)
    if not E:
        raise TehsilsUnavailable("district exposure is not ready")
    n = T["n"]
    totals = {}
    for key, _, _nd in FIELDS:
        pw = E.get(key)
        if pw is None:
            continue
        pix, wts = pw
        # Exposure arrays are (pixel index, weight) pairs over the district pixel
        # list. Lift each tehsil pixel's weight out by position, then sum by tehsil.
        lift = np.zeros(len(dr.raster()["d"]), np.float64)
        np.add.at(lift, pix, wts)
        totals[key] = np.bincount(T["t"], weights=lift[T["pix"]], minlength=n)

    out = {}
    dnames = [m["name"] for m in dr.raster()["meta"]]
    for i, m in enumerate(T["meta"]):
        # Geometric owner, not the layer's text column (see raster()).
        if T["counts"][i]:
            owner = dnames[T["owner"][i]]
        else:
            # No pixel of its own (Keti Bunder): its centroid is outside every
            # district pixel too, so fall back to the nearest district centroid
            # rather than leaving it filed under the layer's "na".
            cx, cy = m["centroid"]
            cen = np.array([dm["centroid"] for dm in dr.raster()["meta"]], np.float64)
            owner = dnames[int(np.argmin((cen[:, 0] - cx) ** 2 + (cen[:, 1] - cy) ** 2))]
        rec = {"name": m["name"], "district": owner, "province": m["province"],
               "centroid": m["centroid"], "px": int(T["counts"][i])}
        if i in T["tiny"]:
            # Smaller than one 2.7 km cell: the figures are that single cell, not a sum.
            rec["tiny"] = True
        for key, _, nd in FIELDS:
            arr = totals.get(key)
            if arr is None:
                continue
            v = float(arr[i])
            if v <= 0:
                continue
            rec[key] = round(v, nd) if nd else int(round(v))
        out.setdefault(owner, []).append(rec)

    # Biggest population first: the drill-down is read top-down.
    for lst in out.values():
        lst.sort(key=lambda r: -(r.get("population") or 0))
        tot = sum(r.get("population") or 0 for r in lst)
        for r in lst:
            r["share"] = round(100.0 * (r.get("population") or 0) / tot, 1) if tot else None

    # How much of each district the tehsil layer actually accounts for. The two
    # boundary layers are not a perfect nesting: measured nationally they agree
    # to 11 people in 247 million, but a few districts are short because the
    # tehsil polygons leave a gap. The card says so rather than implying the
    # parts add up when they do not.
    R = dr.raster()
    pix, wts = E["population"]
    dtot = np.bincount(R["d"][pix], weights=wts, minlength=R["n"])
    cover = {}
    for i, dm in enumerate(R["meta"]):
        lst = out.get(dm["name"])
        if not lst or dtot[i] <= 0:
            continue
        pct = round(100.0 * sum(r.get("population") or 0 for r in lst) / float(dtot[i]), 1)
        if pct < 97.0 or pct > 103.0:
            cover[dm["name"]] = pct
    return out, cover


def profiles():
    """Cached ({district: [tehsil, ...]}, {district: coverage %}).

    Raises TehsilsUnavailable if it cannot be built.
    """
    if _P["data"] is not None:
        return _P["data"]
    with _p_lock:
        if _P["data"] is None:
            _P["data"] = _profiles()
    return _P["data"]


def document():
    """What the browser gets: profiles, labels and the limitation, in one object."""
    p, cover = profiles()
    return {
        "version": VERSION,
        "tehsils": p,
        "coverage": cover,
        "count": sum(len(v) for v in p.values()),
        "labels": LABELS,
        "note": "Static exposure per tehsil, from the same per-pixel data as the district "
                "figures. Not a tehsil forecast: ECMWF's grid is about 24 km across and the "
                "median tehsil about 31 km, so the forecast stays at district level, where "
                "the model resolves.",
    }
