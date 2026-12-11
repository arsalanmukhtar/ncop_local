# project/ncop_internal/board_susceptibility.py
# ---------------------------------------------------------------------------
# Which ROADS a district's snow lands on - on the Decision Board's own map.
#
# WHY THIS IS A SLICE AND NOT A MODEL
# -----------------------------------
# NCOP already has a road susceptibility model, and it is the one the Snowfall
# district report prints: district_reports.ROAD_SPECS / road_impacts(). It samples the
# GCOP national network every 500 m (66,737 points on 37 roads), carries SRTM terrain
# precomputed per point (elevation, mean hillside slope, snow-slide release ground,
# landslide class, rockfall), reads the ECMWF value at each point from its native
# 0.25 deg cell, and classes the point on published thresholds. The board's snow lane
# ALREADY fetches that report, so every number this module serves has been computed
# and cached before the first request arrives.
#
# What was missing was only a VIEW: road_impacts aggregates per ROAD, nationally
# ("N-35: 198 km slippery"), which is what a national report wants. An operator who
# has opened Swat wants Swat's roads on the map. So this module slices the per-point
# arrays the report already holds down to one district and one forecast day, merges
# runs of equal class into line features, and adds the exposure totals for that
# district. Nothing here re-derives a threshold, re-reads a DEM or calls Earth Engine.
#
# MEASURED 11 Dec 2026, on the cached snow report: 6-9 merged features per district,
# 29-73 kB of GeoJSON (6-16 kB gzipped), 0-21 ms to build. Served only when an
# operator turns a layer on.
#
# THREE THINGS THAT ARE NOT THE SAME, AND ARE KEPT APART
# ------------------------------------------------------
#   STATIC       the ground: snow-slide release terrain (av_class 0-3), height, the
#                mean hillside slope within 300 m. Does not change with the weather.
#   DYNAMIC      this forecast day on that ground: the road class 0-4 from the day's
#                new snow, and the snow-slide advisory from three-day accumulation.
#   EXPOSURE     what is spatially inside the result: road km by class, the named
#                places along the affected stretches, and - separately labelled,
#                because it is a different method - the district's area-based counts
#                of schools, health centres and people the report already computed.
#
# WHAT IT WILL NOT SAY
# --------------------
# "Blocked" and "closed" are the forecast model's own words for a snow amount, not
# observations: NCOP holds no live NHA closure feed, and the wording published here
# says "likely" and "potentially susceptible" throughout. A road crossing a
# susceptible cell is not a closed road. The snow-slide layer is a SCREENING
# assessment - release ground plus a critical new-snow load - and never a forecast
# that an avalanche will run: NCOP has no record of past avalanche paths to validate
# against, which the report's own map note has always said.
# ---------------------------------------------------------------------------
import logging
import threading
import time

import numpy as np

from . import district_reports as dr

log = logging.getLogger(__name__)

VERSION = 1
KEY = "ecmwf_snowfall"              # both lanes read the one report the board already has
HAZARDS = ("snow", "avalanche")
DAYS = 10                           # the snow report publishes 10 daily frames
MAX_CACHE = 48                      # districts x days kept at once; a slice costs ~20 ms to rebuild
HIGH_M = 2000                       # NHA closes passes and high sections first; the report's own gate
# A run of points is cut into a new feature when the gap exceeds this, so a line is never
# drawn across a stretch of road that was not sampled (a tunnel, or a road leaving the
# district and coming back).
GAP_KM = 2 * dr.ROAD_STEP_KM + 0.5

_CACHE = {}
_lock = threading.Lock()


def _bounded(cache, limit):
    while len(cache) > limit:
        cache.pop(next(iter(cache)))


def districts():
    """{lowered district name: index} for every district the national network reaches."""
    return {(m.get("name") or "").strip().lower(): i for i, m in enumerate(dr.raster()["meta"])}


def _report():
    """(state, doc) for the snow report, without ever blocking the request."""
    code, doc = dr.report(KEY)
    if code == 200:
        return "ok", doc
    return ("preparing" if code == 202 else "unavailable"), (doc if isinstance(doc, dict) else {})


def _runs(ids, road, lv, adv, lon, lat):
    """Split point indices into runs of one road at one class, with no long gaps."""
    out, start = [], 0
    for k in range(1, len(ids) + 1):
        if k < len(ids):
            a, b = ids[k - 1], ids[k]
            gap = np.hypot((lon[b] - lon[a]) * 111.32 * np.cos(np.radians(lat[b])),
                           (lat[b] - lat[a]) * 110.57)
            if road[a] == road[b] and lv[a] == lv[b] and adv[a] == adv[b] and gap <= GAP_KM:
                continue
        out.append(ids[start:k])
        start = k
    return out


def build(name, day):
    """The susceptibility slice for one district and one forecast day.

    Returns (state, payload). Both lanes come back in ONE payload on purpose: the two
    toggles then share a single Mapbox source, so turning both on cannot create a
    duplicate source, and switching between them costs no request at all.
    """
    state, doc = _report()
    if state != "ok":
        return state, {"error": (doc or {}).get("error") or "the snowfall report is not ready"}
    P = dr.road_points()
    if P is None:
        return "preparing", {"error": "the road network is still being prepared"}
    idx = districts().get((name or "").strip().lower())
    if idx is None:
        return "unknown", {"error": f"no district called {name!r}"}
    frames = doc.get("frames") or []
    levels = doc.get("_road_levels") or []
    day = max(0, min(int(day), len(frames) - 1, len(levels) - 1))
    if not frames or not levels:
        return "unavailable", {"error": "the report carries no road levels"}

    run_id = f"{doc.get('source') or ''}|{frames[day].get('key')}|{VERSION}"
    ck = (run_id, idx, day)
    with _lock:
        hit = _CACHE.get(ck)
    if hit is not None:
        return "ok", hit

    lv_all, adv_all = levels[day]
    sel = np.nonzero(P["district"] == idx)[0]
    spec = doc.get("road_spec") or dr.ROAD_SPECS[KEY]
    labels = list(spec.get("labels") or dr.ROAD_SPECS[KEY]["labels"])
    colors = list(spec.get("colors") or dr.ROAD_COLORS)
    out = _empty(name, idx, doc, frames, day, labels, colors)
    if not len(sel):
        with _lock:
            _CACHE[ck] = out
            _bounded(_CACHE, MAX_CACHE)
        return "ok", out

    road, km, elev, slope = P["road"], P["km"], P["elev"], P["slope"]
    avc, lon, lat = P["av_class"], P["lon"].astype(np.float64), P["lat"].astype(np.float64)
    place, names = P.get("place"), (P.get("places") or [])
    # Sort by road, then by the network's own point order, so a run follows the road.
    sel = sel[np.lexsort((sel, road[sel]))]
    lv, adv = lv_all[sel], adv_all[sel]

    feats, seen_places = [], []
    for run in _runs(sel, road, lv_all, adv_all, lon, lat):
        if len(run) < 2:
            continue                       # a single 500 m point is not a line
        r = int(road[run[0]])
        meta = P["roads"][r] if r < len(P["roads"]) else {}
        k, a = int(lv_all[run[0]]), int(adv_all[run[0]])
        feats.append({
            "type": "Feature",
            "geometry": {"type": "LineString",
                         "coordinates": [[round(float(lon[i]), 4), round(float(lat[i]), 4)] for i in run]},
            "properties": {
                "code": meta.get("code"), "name": meta.get("name"), "kind": meta.get("kind"),
                "lv": k, "lvl": labels[k] if k < len(labels) else str(k),
                "av": a, "avl": dr.ADVISORY[a] if a < len(dr.ADVISORY) else str(a),
                "avc": int(np.nan_to_num(avc[run]).max()),
                "avcl": dr.AV_LABELS[int(np.nan_to_num(avc[run]).max())],
                "km": round(float(km[run].sum()), 1),
                "elev": int(np.nan_to_num(elev[run]).max()),
                "slope": round(float(np.nan_to_num(slope[run]).mean()), 1),
                "district": name,
            }})
        if a >= 1 or k >= 2:
            for i in run:
                if place is not None and 0 <= place[i] < len(names) and names[place[i]] \
                        and names[place[i]] not in seen_places:
                    seen_places.append(names[place[i]])

    out["roads"] = {"type": "FeatureCollection", "features": feats}
    out["stats"] = _stats(P, sel, lv, adv, labels, colors, name, idx, doc, day)
    out["places"] = seen_places[:12]
    with _lock:
        _CACHE[ck] = out
        _bounded(_CACHE, MAX_CACHE)
    return "ok", out


def _empty(name, idx, doc, frames, day, labels, colors):
    f = frames[day]
    return {
        "district": name, "day": day, "date": f.get("date"), "frame": f.get("key"),
        "run": doc.get("source"), "as_of": doc.get("built_at") or doc.get("run"),
        "version": VERSION,
        "roads": {"type": "FeatureCollection", "features": []},
        "classes": [{"k": k, "label": l, "color": colors[k] if k < len(colors) else "#64748b"}
                    for k, l in enumerate(labels)],
        "advisory": [{"k": k, "label": l, "color": AV_COLORS[k]} for k, l in enumerate(dr.ADVISORY)],
        "ground": [{"k": k, "label": l, "color": dr.SUS_COLORS[k]} for k, l in enumerate(dr.AV_LABELS)],
        "stats": None, "places": [],
        "method": METHOD, "sources": list(dr.ROAD_SOURCES) + CITES, "limits": LIMITS,
    }


# The snow-slide advisory has three steps, not five, and reuses the report's own
# susceptibility palette so the board and the PDF say the same thing in the same colours.
AV_COLORS = ["#64748b", dr.SUS_COLORS[2], dr.SUS_COLORS[3]]


def _stats(P, sel, lv, adv, labels, colors, name, idx, doc, day):
    """Road exposure for this district and day, plus the report's own area-based counts."""
    km, elev, avc = P["km"][sel], np.nan_to_num(P["elev"][sel]), P["av_class"][sel]
    kinds = np.array([(P["roads"][int(r)].get("kind") if int(r) < len(P["roads"]) else "") or ""
                      for r in P["road"][sel]])
    by_class = []
    for k in range(len(labels)):
        m = lv == k
        by_class.append({"k": k, "label": labels[k],
                         "color": colors[k] if k < len(colors) else "#64748b",
                         "km": round(float(km[m].sum()), 1)})
    hit = lv >= 1
    rec = ((doc.get("records") or [{}])[day]) if day < len(doc.get("records") or []) else {}
    exp = (rec.get("exposed") or {})

    def area(field):
        v = (exp.get(field) or {}).get(str(idx))
        return None if v is None else (round(float(v), 1) if isinstance(v, float) else int(v))

    return {
        "km_network": round(float(km.sum()), 1),
        "km_affected": round(float(km[hit].sum()), 1),
        "segments": int(len(np.unique(P["road"][sel][hit]))) if hit.any() else 0,
        "by_class": by_class,
        "km_motorway": round(float(km[hit & (kinds == "motorway")].sum()), 1),
        "km_highway": round(float(km[hit & (kinds == "highway")].sum()), 1),
        "km_high": round(float(km[(lv >= 2) & (elev >= HIGH_M)].sum()), 1),
        "km_av_watch": round(float(km[adv == 1].sum()), 1),
        "km_av_warning": round(float(km[adv == 2].sum()), 1),
        "km_av_ground": round(float(km[avc >= 2].sum()), 1),
        # A different method, and labelled as one wherever it is shown: these are the
        # report's AREA counts for the district - what is inside the forecast snow band -
        # not what sits on a susceptible road.
        "area": {"people": area("population"), "schools": area("schools"),
                 "health": area("health"), "settlements": area("settlements"),
                 "airports": area("airports"),
                 "highways_km": area("highways_km"), "motorways_km": area("motorways_km")},
    }


METHOD = {
    "static": "The ground, from SRTM 90 m through Earth Engine, computed once and cached with the "
              "network: height, the mean hillside slope within 300 m, whether the road sits in a "
              "hollow, and snow-slide release ground. A point is release ground when at least a "
              "fifth of the land within 1 km of it slopes 25-50 deg AND the highest ground within "
              "that kilometre reaches 2,500 m (NCOP's avalanche_model gates); it is then scored on "
              "slope (0.40, peaking 30-45 deg and weighted by how much release ground there is - "
              "one steep cell is not a path), height (0.25), north/south aspect (0.20) and "
              "hollowness (0.15), and split low / medium / high on natural breaks. None of this "
              "changes with the weather, so it is never recomputed per request.",
    "dynamic": "This forecast day on that ground. The road class is the day's new snow in water "
               "equivalent at the road point, read from ECMWF IFS's own 0.25 deg cell: 1 mm "
               "slippery, 5 slow (chains or 4x4), 10 likely closed on high stretches, 20 blocked "
               "(FHWA Road Weather). The snow-slide advisory needs release ground AND a critical "
               "new-snow load over three days: 30 mm w.e. anywhere on release ground rated medium "
               "or high, or 10 mm where it is rated high - EAWS/Varsom's 30-50 cm critical new "
               "snow, and its 10-20 cm in poor conditions, at the ~100 kg/m3 density of fresh snow "
               "(Judson & Doesken 2000), so 30 mm w.e. stands for about 30 cm of new snow. New "
               "snow alone is never enough, and steep ground alone is never enough.",
    "exposure": "What is spatially on the result: road kilometres by class, measured along the "
                "network sampled every 500 m, and the places nearest the affected stretches. The "
                "area counts beside them are a DIFFERENT method - the people, schools and health "
                "centres inside the district's forecast snow band, from the report's own area "
                "intersection - and are labelled so wherever they are shown.",
    "network": "GCOP national road table (NHA): national highways and motorways, 11,363 km, "
               "sampled every 500 m into 66,737 points. Local and district roads are not in it, "
               "so a district can show no susceptible road and still be cut off.",
}
CITES = [
    "FHWA Road Weather Management Program - How do weather events impact roads? "
    "(speed and capacity loss by snowfall rate) https://ops.fhwa.dot.gov/weather/roadimpact.htm",
    "EAWS - Avalanche problem 'new snow': critical new-snow load commonly 30-50 cm, and 10-20 cm "
    "in unfavourable conditions https://www.avalanches.org/standards/avalanche-problems/",
    "Judson A. & Doesken N. (2000) Density of freshly fallen snow in the central Rocky Mountains, "
    "Bulletin of the American Meteorological Society 81(7): 1577-1587 - the ~100 kg/m3 fresh-snow "
    "density behind the mm water equivalent to cm of new snow conversion.",
    "Schweizer J., Jamieson J.B. & Schneebeli M. (2003) Snow avalanche formation, Reviews of "
    "Geophysics 41(4): 1016 - slab release concentrates on 30-45 deg slopes.",
    "McClung D. & Schaerer P. (2006) The Avalanche Handbook, 3rd ed., The Mountaineers Books - "
    "terrain, release zones and runout.",
    "Bartelt P. et al. / WSL SLF: avalanche terrain screening needs release area, track and runout; "
    "a terrain screen without a path inventory identifies where to look, not what will run.",
    "WMO-No. 1150 (2015) Guidelines on Multi-hazard Impact-based Forecast and Warning Services - "
    "hazard, exposure and vulnerability are reported as separate quantities.",
    "Sutton J. & Woods C. (2016) Tsunami warning message interpretation and sense making, "
    "Weather, Climate and Society 8(4) - protective wording must not assert an unobserved state.",
]
LIMITS = ("A screening assessment, not an observation. NCOP carries no live road-closure feed, "
          "so every class here is what the forecast implies for a road, never a reported "
          "closure - a road crossing a susceptible stretch is not a closed road. The snow-slide "
          "layer screens for release ground carrying a critical new-snow load; NCOP holds no "
          "record of past avalanche paths to validate it against, so it says where to look "
          "first and never that an avalanche will run. Snow is read at the road point from a "
          "25 km forecast cell, which cannot resolve one valley from the next.")
