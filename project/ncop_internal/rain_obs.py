"""
Observed rainfall by district from NASA GPM IMERG V07 — the fallback for the NWFC Daily
Rainfall report while weather.gov.pk is unreachable (Cloudflare challenge).

Why IMERG: it is the most accurate openly available near-real-time rainfall for the whole
country (satellite microwave + infrared, gauge-calibrated, 0.1°, about a day behind).
NASA POWER is coarser (0.5°, model reanalysis) and ~3 days late; METARs in Pakistan carry
no rainfall.

How: one Earth Engine computePixels call per 24 h period returns IMERG on the GEFS 0.25°
grid (the same grid NCOP's district index is built on, gefs_districts.py), so district
means reuse the existing area weights — no new boundaries, no polygon upload.

Output mirrors views._parse_nwfc_rainfall_pdf (single day), with districts in place of
gauges, so the Dynamic Weather story and the Weather Report need no change.
"""

import logging
import time
from datetime import datetime, timezone

import numpy as np

from . import gefs_client as gc
from . import gefs_districts as gd

logger = logging.getLogger(__name__)

TRACE_MM = 0.5                     # below this a district counts as "trace"
SOURCE = "NASA GPM IMERG V07 (satellite rainfall estimate), district means — fallback while PMD NWFC is unreachable"


def _grid_request(img, res):
    rows = int(round((gc.REGION["north"] - gc.REGION["south"]) / res)) + 1
    cols = int(round((gc.REGION["east"] - gc.REGION["west"]) / res)) + 1
    return rows, cols, {
        "dimensions": {"width": cols, "height": rows},
        "affineTransform": {"scaleX": res, "shearX": 0, "translateX": gc.REGION["west"] - res / 2,
                            "shearY": 0, "scaleY": -res, "translateY": gc.REGION["north"] + res / 2},
        "crsCode": "EPSG:4326",
    }


def _imerg_periods(ee, n_days=2):
    """Latest n consecutive 24 h IMERG sums on the 0.25° grid: [(start, end, ndarray), ...] newest first."""
    col = ee.ImageCollection("NASA/GPM_L3/IMERG_V07").select("precipitation")
    last = ee.Date(col.sort("system:time_start", False).first().get("system:time_start")).advance(30, "minute")
    end_ms = last.millis().getInfo()
    res = gc._HR["res"]
    rows, cols, grid = _grid_request(None, res)
    out = []
    for d in range(n_days):
        end = ee.Date(end_ms).advance(-24 * d, "hour")
        start = end.advance(-24, "hour")
        total = (col.filterDate(start, end).sum().multiply(0.5)             # mm/h per half hour -> mm
                 .setDefaultProjection(col.first().projection())          # sum() drops IMERG's 0.1° projection
                 .reduceResolution(ee.Reducer.mean(), maxPixels=64)
                 .reproject(crs="EPSG:4326", crsTransform=[res, 0, gc.REGION["west"] - res / 2, 0, -res, gc.REGION["north"] + res / 2]))
        arr = ee.data.computePixels({"expression": total, "fileFormat": "NUMPY_NDARRAY", "grid": grid})
        arr = np.asarray(arr["precipitation"] if arr.dtype.names else arr, np.float32).reshape(rows, cols)
        s = datetime.fromtimestamp((end_ms - (24 * d + 24) * 3600 * 1000) / 1000, timezone.utc)
        e = datetime.fromtimestamp((end_ms - 24 * d * 3600 * 1000) / 1000, timezone.utc)
        out.append((s, e, arr))
    return out


def _district_means(arr, weights, meta):
    flat = arr.ravel()[weights["cell"]]
    ok = np.isfinite(flat)
    n = len(meta)
    total = np.bincount(weights["district"][ok], weights=flat[ok] * weights["weight"][ok], minlength=n)
    wsum = np.bincount(weights["district"][ok], weights=weights["weight"][ok], minlength=n)
    return np.where(wsum > 0, total / np.maximum(wsum, 1e-9), np.nan)


def _province_display(raw):
    key = (raw or "").strip().upper().replace("-", " ")
    names = {"PUNJAB": "Punjab", "SINDH": "Sindh", "KHYBER PAKHTUNKHWA": "Khyber Pakhtunkhwa", "KPK": "Khyber Pakhtunkhwa",
             "BALOCHISTAN": "Balochistan", "GILGIT BALTISTAN": "Gilgit-Baltistan", "AZAD KASHMIR": "Kashmir",
             "AZAD JAMMU AND KASHMIR": "Kashmir", "AJK": "Kashmir", "KASHMIR": "Kashmir", "ISLAMABAD": "Islamabad",
             "ISLAMABAD CAPITAL TERRITORY": "Islamabad", "ICT": "Islamabad"}
    return names.get(key, (raw or "Other").strip().title())


def _day_payload(start, end, means, meta):
    provinces = {}
    for i, m in enumerate(means):
        if not np.isfinite(m):
            continue
        prov = provinces.setdefault(_province_display(meta[i].get("province")), {"stations": [], "summary_mm": 0.0, "nil": False})
        mm = round(float(m), 1)
        trace = mm < TRACE_MM
        prov["stations"].append({"name": meta[i].get("name") or f"District {i}", "mm": 0.0 if trace else mm, "trace": trace})
        if not trace:
            prov["summary_mm"] += mm
    total = 0.0
    for p in provinces.values():
        p["summary_mm"] = round(p["summary_mm"], 1)
        p["nil"] = p["summary_mm"] == 0
        p["stations"].sort(key=lambda s: s["mm"], reverse=True)
        total += p["summary_mm"]
    tops = sorted((s for p in provinces.values() for s in p["stations"] if not s["trace"]), key=lambda s: s["mm"], reverse=True)
    return {
        "date": end.strftime("%d-%m-%Y"),
        "source_url": None,
        "generated_at": int(time.time()),
        "total_mm": round(total, 1),
        "provinces": provinces,
        "trace_stations": [s["name"] for p in provinces.values() for s in p["stations"] if s["trace"]],
        "nil_provinces": [k for k, p in provinces.items() if p["nil"]],
        "top_stations": tops[:10],
        "wind": [],
        "water_level": {"normal": None, "observations": []},
        "period_utc": f"{start:%d %b %H:%M} – {end:%d %b %H:%M} UTC",
    }


def imerg_daily_payloads(n_days=2):
    """[latest day, previous day] in the NWFC single-day report shape, or raises."""
    if not gd.ensure_index(block=True):
        raise RuntimeError("district index not ready")
    weights_all, meta = gd._load_index()
    weights = weights_all["hr"]
    from . import ews_layers
    ee = ews_layers._ee()
    out = []
    for start, end, arr in _imerg_periods(ee, n_days):
        out.append(_day_payload(start, end, _district_means(arr, weights, meta), meta))
    for p in out:
        p["source"] = SOURCE
        p["fallback"] = True
    return out
