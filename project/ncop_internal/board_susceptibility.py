# project/ncop_internal/board_susceptibility.py
# ---------------------------------------------------------------------------
# WHICH ROADS, AND WHOSE HOUSES, A HAZARD ACTUALLY LANDS ON - on the Decision Board's own map.
#
# Four hazards are answered here: snow on roads, snow slides, landslides and dense fog. Each gets
# the same three answers, and they are kept apart because they are not the same question:
#
#   LINES    the national network (NHA highways and motorways), named, stretch by stretch, every
#            500 m. This is the "where do I send the plough" answer. 11,363 km.
#   ZONES    the hazard on the GROUND, over the whole district, as a small image overlay. This is
#            the "which side of the valley" answer. Landslide and snow-slide ground comes from
#            terrain at ~1.7 km; fog comes from the forecast's own 25 km cells.
#   EXPOSURE what is inside the zone: ALL roads, not just the national ones, plus people,
#            settlements, schools, health centres, bridges and built-up land.
#
# WHY "ALL ROADS" MATTERS, MEASURED
# ---------------------------------
# The national table is 11,363 km. OpenStreetMap's vehicle network for Pakistan, which NCOP
# already holds per pixel for exposure, is 613,023 km - FIFTY-FOUR TIMES as much road. People do
# not evacuate down the M-3; they leave on a district road, and the ambulance comes up one. So
# every figure here reports the whole network (roads_km), the length known to be unpaved
# (roads_unpaved_km - a FLOOR, because only about a tenth of Pakistan's OSM ways carry a surface
# tag at all) and road bridges, beside the named national stretches.
#
# NOTHING NEW IS MODELLED HERE
# ---------------------------
# Every class comes from a model NCOP already runs and already caches:
#   snow / snow slides   district_reports.ROAD_SPECS + road_impacts() + area_hazard()
#                        (the model the Snowfall report PDF prints)
#   landslides           the same machinery on the rain report: ROAD_SPECS["ecmwf_total_precip"]
#                        and the rainfall intensity-duration advisory
#   dense fog            hazard_fog.pixel_levels() - the Fog Stability Index behind a 94% dawn
#                        humidity gate, which is the board's own fog lane
# This module slices those cached arrays to one district and one forecast day. It reads no DEM,
# makes no Earth Engine call at request time, defines no threshold of its own, and writes nothing
# back. A test asserts each of those.
#
# MEASURED 14 Dec 2026
#   national-network lines   0-25 ms, 5-20 kB gzipped, 6-65 features per district-day
#   zone overlay             0.1-3.7 kB PNG, mean 1.4 kB, 0-38 ms (district bbox, native cells)
#   exposure by class        0-16 ms per district, exact area-share split
#   extra memory upstream    ~0.9 MB per report (packed per-frame zone grids), ~0.18 MB for fog
#
# A NOTE ON HOW EXPOSURE IS COUNTED, BECAUSE IT CHANGED THE NUMBERS
# -----------------------------------------------------------------
# The hazard grid is 0.015 deg (~1.7 km); the exposure pixels are 0.025 deg (~2.8 km). Reading
# each exposure pixel off the nearest hazard cell was measured against splitting the pixel's
# weight by the SHARE of its area in each class: the two disagreed by up to 15.7% of a district's
# people (Hunza, snow-slide ground). They cost the same, so the exact share split is used.
#
# WHAT NONE OF IT WILL SAY
# ------------------------
# No layer here reports a closure, a slide, or a crash. NCOP has no live road-closure feed, so
# every class is what a FORECAST implies for a road; the wording stays "potentially susceptible"
# and "likely" throughout, and a test fails if a bare assertion of closure is written in. The
# snow-slide and landslide layers are SCREENING assessments - NCOP holds no inventory of past
# avalanche paths or landslide scars in Pakistan to validate them against, so they say where to
# look first and never that something will run.
# ---------------------------------------------------------------------------
import base64
import io
import logging
import threading
from datetime import date, timedelta

import numpy as np

from . import district_reports as dr

log = logging.getLogger(__name__)

VERSION = 2
KEY = "ecmwf_snowfall"               # snow and snow slides: the report the board already fetches
DAYS = 15                            # the board's own horizon (decision_board.HORIZON_DAYS)
MAX_CACHE = 48                       # districts x days x hazards kept at once; a slice costs ~20 ms
HIGH_M = 2000                        # NHA closes passes and high sections first; the report's gate
GAP_KM = 2 * dr.ROAD_STEP_KM + 0.5   # never draw a line across road that was not sampled
ZONE_UPSCALE = 3                     # PNG pixels per hazard cell; keeps the file a few kB
ZONE_ALPHA = (0, 150, 190, 215)      # per class, 0 = drawn as nothing

# Which board hazard reads what. "lines" says which per-point field colours the national network:
#   class  the road-condition class 0-4 from the forecast amount at the road point
#   adv    the 0-2 screening advisory (snow slides, landslides)
#   fog    the per-pixel fog level 0-2 at the road point
# `ground` names the STANDING susceptibility of the road itself - the ground class each road
# point carries whatever the weather is doing - and is None for a lane that genuinely has none.
# It exists because the card had a gap an operator could not see past: a lane draws its ground
# zone on the map while the table reports only the forecast-driven kilometres, so a day below the
# rain or snow threshold read "Potentially susceptible: 0 km" beside a map covered in susceptible
# ground. Worse, the kilometres were taken from av_class for EVERY lane, so the landslide lane
# reported snow-slide release ground. Measured 1 January 2027 on the national network: 175.2 km
# against the 3,308.4 km actually on sliding ground - nineteen times understated, with 45
# districts reading zero while carrying sliding ground under the road (Khuzdar 326.0 km,
# Killa Saifullah 207.9 km, Mastung 151.0 km).
#
# Only the two lanes that DRAW a ground zone claim one. Snow and water on a road are properties
# of the weather over the road, not of particular ground, and assigning them a slide class would
# invent a meaning the model never gave them - their standing figure is height (km_high), which
# the card already shows.
LANES = {
    "snow": {"key": "ecmwf_snowfall", "lines": "class", "zone": None, "ground": None,
             "title": "Snow on roads", "what": "what this day's snow implies for the road"},
    "avalanche": {"key": "ecmwf_snowfall", "lines": "adv", "zone": "avalanche", "ground": "av",
                  "title": "Snow-slide screening", "what": "release ground carrying a critical new-snow load"},
    "landslide": {"key": "ecmwf_total_precip", "lines": "both", "zone": "landslide", "ground": "ls",
                  "title": "Landslides on roads", "what": "rain over 1-3 days on ground that slides"},
    "fog": {"key": None, "lines": "fog", "zone": "fog", "ground": None,
            "title": "Low visibility on roads", "what": "saturated, stable air at dawn"},
    # Water and ice. Both were ALREADY modelled and already quoted as knock-on effects
    # (situation.py's water_road and ice_road) - they simply had no map layer and no card, so an
    # operator who picked Heavy rain or Cold had to go and tick Landslides to see what the day did
    # to the road. Neither costs a new fetch: the rain lane reads the same ecmwf_total_precip
    # report the landslide lane reads, and the ice lane reads the ecmwf_precip_type report the
    # board's own precipitation-form lane already has. They take the CLASS lines only, like snow -
    # water on a road and ice on a road are properties of the weather over the road, not of
    # particular ground, so there is no zone to draw and claiming one would invent a boundary.
    "rain": {"key": "ecmwf_total_precip", "lines": "class", "zone": None, "ground": None,
             "title": "Water over roads", "what": "what this day's rain implies for the road"},
    "cold": {"key": "ecmwf_precip_type", "lines": "class", "zone": None, "ground": None,
             "title": "Ice on roads", "what": "the form the precipitation reaches the road as"},
    # Rivers are the one lane with NO forecast field of its own here. A flood swath is a property
    # of the river and the valley, not of a day, so this lane answers the susceptibility question
    # - which rivers can reach this district, how wide, and what is inside - and leaves WHICH
    # swath applies today to the board's flood lane (flood_ews, FFD first).
    "flood": {"key": None, "lines": None, "zone": "river", "ground": None,
              "title": "River flood swaths", "what": "the river corridors that can reach here"},
}
HAZARDS = tuple(LANES)

# Palettes. Hazard and level colours are DATA colours in NCOP and are never re-chosen or themed:
# these are the report's own, so the board and the PDF say the same thing in the same colours.
AV_COLORS = ["#64748b", dr.SUS_COLORS[2], dr.SUS_COLORS[3]]
LS_COLORS = AV_COLORS
FOG_COLORS = ["#64748b", "#60a5fa", "#1d4ed8"]
FOG_LABELS = ["No fog expected", "Moderate chance", "High chance"]
# The severity colours of the 20 river flood-extent layers, fixed across every river and the same
# ones the sidebar draws (hydrological_global). Data colours: never re-chosen and never themed.
RIVER_COLORS = {"High": "#C70039", "Medium": "#FF5733", "Low": "#FFC300"}
RIVER_ORDER = ("High", "Medium", "Low")
LS_GROUND_LABELS = ["Not rated", "Gentle ground", "Moderate slopes", "Steep slopes - slides easily"]

# Every exposure class the board can count, in the order a card reads them. people first.
EXPOSURE_ORDER = [
    ("population", "people"), ("settlements", "settlements"), ("built_up_km2", "km2 built up"),
    ("roads_km", "km of road, all of it"), ("roads_unpaved_km", "km known to be unpaved"),
    ("highways_km", "km national highway"), ("motorways_km", "km motorway"),
    ("bridges", "road bridges"), ("schools", "schools"), ("health", "health centres"),
    ("airports", "airports"), ("rail_stations", "railway stations"), ("seaports", "seaports"),
]
KM_KEYS = {"roads_km", "roads_unpaved_km", "highways_km", "motorways_km", "built_up_km2"}

_CACHE = {}
_lock = threading.Lock()


def _bounded(cache, limit):
    while len(cache) > limit:
        cache.pop(next(iter(cache)))


def districts():
    """{lowered district name: index} for every district on NCOP's boundary raster."""
    return {(m.get("name") or "").strip().lower(): i for i, m in enumerate(dr.raster()["meta"])}


def _report(key):
    """(state, doc) for a district report, without ever blocking the request."""
    code, doc = dr.report(key)
    if code == 200:
        return "ok", doc
    return ("preparing" if code == 202 else "unavailable"), (doc if isinstance(doc, dict) else {})


# ------------------------------------------------------------------ the national network, as lines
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


# ------------------------------------------------------------------ the hazard on the ground
def _zone_grids(hazard, doc, day, inside):
    """(dynamic, static) 2-D class grids on the area grid, either of which may be None.

    DYNAMIC is this forecast day; STATIC is the ground, which does not move with the weather and
    is still worth drawing in a dry week - it is where to look when snow or rain does arrive.
    """
    cls = dr.area_classes()
    zone = LANES[hazard]["zone"]
    if zone == "avalanche":
        return _frame_adv(doc, day, inside), cls["av"]
    if zone == "landslide":
        return _frame_adv(doc, day, inside), cls["ls"]
    return None, None


def _frame_adv(doc, day, inside):
    """This frame's 0-2 advisory grid, unpacked from the report's own cache.

    Falls back to the worst of the window where a report built before the per-frame planes
    existed is still in memory - the figure is then labelled as the window's worst, not the day's.
    """
    packed = doc.get("_area_levels") or []
    if day < len(packed):
        return dr.unpack_adv(packed[day], inside)
    return doc.get("_area_worst")


def _zone_png(grid, idx, colors, dist):
    """A district's class grid as a georeferenced RGBA PNG, as a data URI.

    Small enough to inline: measured 0.1-3.7 kB over the districts that carry mountain road, mean
    1.4 kB, which is why it is embedded rather than fetched on a second request. Rows are resampled
    to Web Mercator, because a Mapbox image source stretches linearly between its corners and a
    lat/lon grid pasted straight on would sit a few hundred metres out at these latitudes.
    """
    from PIL import Image

    m = dist == idx
    rows = np.nonzero(m.any(1))[0]
    cols = np.nonzero(m.any(0))[0]
    if not len(rows) or not len(cols):
        return None
    r0, r1, c0, c1 = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
    sub = np.where(m[r0:r1, c0:c1], grid[r0:r1, c0:c1], 0).astype(np.int16)
    if not (sub > 0).any():
        return None
    h, w = sub.shape
    north = dr._WIN["north"] - r0 * dr.AREA_RES
    south = dr._WIN["north"] - r1 * dr.AREA_RES
    west = dr._WIN["west"] + c0 * dr.AREA_RES
    east = dr._WIN["west"] + c1 * dr.AREA_RES
    H = max(1, h * ZONE_UPSCALE)
    ys = np.linspace(_merc(north), _merc(south), H + 1)
    lat = np.degrees(2 * np.arctan(np.exp((ys[:-1] + ys[1:]) / 2)) - np.pi / 2)
    src = np.clip(((north - lat) / dr.AREA_RES).astype(np.int32), 0, h - 1)
    big = np.repeat(sub[src], ZONE_UPSCALE, axis=1)
    rgba = np.zeros(big.shape + (4,), np.uint8)
    for k in range(1, min(len(colors), len(ZONE_ALPHA))):
        sel = big == k
        if sel.any():
            r, g, b = _rgb(colors[k])
            rgba[sel] = (r, g, b, ZONE_ALPHA[k])
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", optimize=True)
    raw = buf.getvalue()
    return {
        "url": "data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
        # Mapbox image-source order: top-left, top-right, bottom-right, bottom-left.
        "coordinates": [[round(west, 4), round(north, 4)], [round(east, 4), round(north, 4)],
                        [round(east, 4), round(south, 4)], [round(west, 4), round(south, 4)]],
        "bytes": len(raw), "px": [int(big.shape[1]), int(big.shape[0])],
    }


def _merc(y):
    return np.log(np.tan(np.pi / 4 + np.radians(np.clip(y, -85.0, 85.0)) / 2))


def _rgb(hexcolor):
    v = int(str(hexcolor).lstrip("#"), 16)
    return (v >> 16) & 255, (v >> 8) & 255, v & 255


# ------------------------------------------------------------------ what is inside the zone
def _area_exposure(grid, idx, nlev):
    """Every exposure class in this district, split by hazard class.

    EXACT, not nearest: a 2.8 km exposure pixel holds about three 1.7 km hazard cells, and reading
    it off the nearest one was measured up to 15.7% out on a district's people. Each pixel's weight
    is therefore divided by the share of its own area in each class. Only the district's own cells
    are touched, which is what keeps it at a few milliseconds.
    """
    E = dr.exposure()
    if not E or grid is None:
        return None
    cls = dr.area_classes()
    R = dr.raster()
    d = cls["district"].ravel()
    sel_cells = d == idx
    if not sel_cells.any():
        return None
    lon = cls["lon"].ravel()[sel_cells].astype(np.float64)
    lat = cls["lat"].ravel()[sel_cells].astype(np.float64)
    gv = np.asarray(grid).ravel()[sel_cells]
    pix = dr.pixel_of(lon, lat)
    ok = pix >= 0
    pix, gv = pix[ok], gv[ok]
    if not len(pix):
        return None
    upix, inv = np.unique(pix, return_inverse=True)
    tot = np.bincount(inv, minlength=len(upix)).astype(np.float64)
    share = np.zeros((nlev, len(upix)), np.float32)
    for lv in range(nlev):
        share[lv] = np.bincount(inv[gv == lv], minlength=len(upix)) / np.maximum(tot, 1.0)
    # Position of each of this district's fine pixels, so the exposure arrays can be looked up
    # without allocating anything the size of the country.
    pos = {int(p): k for k, p in enumerate(upix)}
    out = {}
    for k, (epix, w) in E.items():
        mine = R["d"][epix] == idx
        if not mine.any():
            continue
        q = np.array([pos.get(int(p), -1) for p in epix[mine]], np.int32)
        good = q >= 0
        if not good.any():
            continue
        ww = w[mine][good]
        qq = q[good]
        vals = [float((ww * share[lv][qq]).sum()) for lv in range(nlev)]
        out[k] = [round(v, 1) if k in KM_KEYS else int(round(v)) for v in vals]
    return out or None


def _area_km2(grid, idx, nlev):
    """km2 of the district in each class - the size of the zone itself, not what is in it."""
    cls = dr.area_classes()
    d = cls["district"]
    m = d == idx
    if grid is None or not m.any():
        return None
    km2 = (dr.AREA_RES * 111.32) ** 2 * np.cos(np.radians(cls["lat"][m].astype(np.float64)))
    g = np.asarray(grid)[m]
    return [round(float(km2[g == lv].sum()), 1) for lv in range(nlev)]


# ------------------------------------------------------------------ fog, which has no report
def _fog_day(day):
    return (date.today() + timedelta(days=max(0, int(day)))).isoformat()


def _fog(day):
    """(state, {level_px, date, run, as_of}) for one day of the fog lane.

    NEVER builds the fog run on the request. hazard_fog.get() builds inline when nothing is
    cached and nothing else is building, which measured 3.7 s - far too long to hold a card open
    for. So a cold cache is warmed on a background thread and the card is told "preparing", the
    same answer a district report gives while it builds; it fills in by itself on the next draw.
    """
    from . import hazard_fog as hfog

    import time as _time
    warm = hfog._S["doc"] and _time.time() - hfog._S["at"] < hfog.CACHE_S
    if not warm:
        if not hfog._S["building"]:
            threading.Thread(target=hfog.get, kwargs={"wait": True},
                             name="board-fog-warm", daemon=True).start()
        if not hfog._S["doc"]:
            return "preparing", {"error": "the Fog Stability Index run is being prepared"}
    state, doc = hfog.get(wait=False)
    if state != "ok" or not (doc.get("dates") or {}):
        return ("preparing" if state == "preparing" else "unavailable"), {
            "error": doc.get("error") or "the fog forecast is not ready"}
    want = _fog_day(day)
    if want not in doc["dates"]:
        days = sorted(doc["dates"])
        return "beyond", {"error": f"the Fog Stability Index runs {days[0]} to {days[-1]}; "
                                   f"{want} is past it", "dates": days}
    packed = (doc.get("_level_px") or {}).get(want)
    if packed is None:
        return "unavailable", {"error": "this fog run carries no per-pixel levels"}
    n = len(dr.raster()["lon"])
    return "ok", {"level_px": hfog.unpack_px(packed, n), "date": want, "run": doc.get("run"),
                  "model": doc.get("model"), "thresholds": doc.get("thresholds"),
                  # Carried through because level 0 means BOTH "assessed, no fog" and "the ground
                  # here is above 850 hPa so there is no figure". Without this share beside it a
                  # Karakoram district reads as a clear night, which is not what the model said.
                  "low_ground": (doc["dates"][want] or {}).get("low_ground")}


def _fog_zone_grid(level_px):
    """The per-pixel fog level back on the 2-D fine grid, for the image overlay.

    Drawn at the fine grid's own 0.025 deg, but the DATA underneath is the forecast's 0.25 deg
    cell, so the overlay is ten cells wide per real value. That is the model's resolution and it
    is drawn as it is rather than smoothed, which would invent detail the forecast does not have.
    """
    R = dr.raster()
    rows = int(round((dr._WIN["north"] - dr._WIN["south"]) / dr._FINE))
    colsn = int(round((dr._WIN["east"] - dr._WIN["west"]) / dr._FINE))
    pos = R["pos"]
    if pos.size != rows * colsn:
        return None, None
    flat = np.where(pos >= 0, np.asarray(level_px, np.int8)[np.maximum(pos, 0)], 0).astype(np.int8)
    dist = np.where(pos >= 0, R["d"][np.maximum(pos, 0)], -1).astype(np.int32)
    return flat.reshape(rows, colsn), dist.reshape(rows, colsn)


def _fog_png(grid, dist, idx):
    """The fog overlay, on the FINE grid rather than the area grid (different cell size)."""
    from PIL import Image

    m = dist == idx
    rows = np.nonzero(m.any(1))[0]
    cols = np.nonzero(m.any(0))[0]
    if not len(rows) or not len(cols):
        return None
    r0, r1, c0, c1 = int(rows[0]), int(rows[-1]) + 1, int(cols[0]), int(cols[-1]) + 1
    sub = np.where(m[r0:r1, c0:c1], grid[r0:r1, c0:c1], 0).astype(np.int16)
    if not (sub > 0).any():
        return None
    h, w = sub.shape
    north = dr._WIN["north"] - r0 * dr._FINE
    south = dr._WIN["north"] - r1 * dr._FINE
    west = dr._WIN["west"] + c0 * dr._FINE
    east = dr._WIN["west"] + c1 * dr._FINE
    ys = np.linspace(_merc(north), _merc(south), h + 1)
    lat = np.degrees(2 * np.arctan(np.exp((ys[:-1] + ys[1:]) / 2)) - np.pi / 2)
    src = np.clip(((north - lat) / dr._FINE).astype(np.int32), 0, h - 1)
    big = sub[src]
    rgba = np.zeros(big.shape + (4,), np.uint8)
    for k in (1, 2):
        sel = big == k
        if sel.any():
            r, g, b = _rgb(FOG_COLORS[k])
            rgba[sel] = (r, g, b, ZONE_ALPHA[k])
    buf = io.BytesIO()
    Image.fromarray(rgba, "RGBA").save(buf, "PNG", optimize=True)
    raw = buf.getvalue()
    return {"url": "data:image/png;base64," + base64.b64encode(raw).decode("ascii"),
            "coordinates": [[round(west, 4), round(north, 4)], [round(east, 4), round(north, 4)],
                            [round(east, 4), round(south, 4)], [round(west, 4), round(south, 4)]],
            "bytes": len(raw), "px": [int(big.shape[1]), int(big.shape[0])]}


def _fog_km2(level_px, idx, nlev=3):
    """km2 of the district in each fog class, on the exposure grid's own cells."""
    R = dr.raster()
    m = R["d"] == idx
    if not m.any():
        return None
    km2 = (dr._FINE * 111.32) ** 2 * np.cos(np.radians(R["lat"][m].astype(np.float64)))
    lv = np.asarray(level_px, np.int8)[m]
    return [round(float(km2[lv == j].sum()), 1) for j in range(nlev)]


def _fog_exposure(level_px, idx, nlev=3):
    """Fog exposure needs no area mapping: the levels are already on the exposure pixels."""
    E = dr.exposure()
    if not E:
        return None
    R = dr.raster()
    lp = np.asarray(level_px, np.int8)
    out = {}
    for k, (epix, w) in E.items():
        mine = R["d"][epix] == idx
        if not mine.any():
            continue
        lv = lp[epix[mine]]
        ww = w[mine]
        vals = [float(ww[lv == j].sum()) for j in range(nlev)]
        out[k] = [round(v, 1) if k in KM_KEYS else int(round(v)) for v in vals]
    return out or None


# ----------------------------------------------- fog on roads, for the WHOLE country at once
# The card above answers "this district, this day". The Decision Board's outlook and its alert
# sheets need the other shape - every district at once - so that a fog alert can say what snow
# and snow-slide alerts have always said: which roads it lands on.
#
# WHY THIS IS CHEAP ENOUGH TO RUN INSIDE THE BOARD BUILD (measured 29 Dec 2026)
#   road_points() load                 0.015 s, once per process
#   osm_road_points.points() load      0.074 s, once per process
#   pixel_of over 66,737 + 155,163 points  under 1 ms, once per process - the network and the
#                                      forecast grid are both fixed, so the mapping is reused
#                                      for every day and every run
#   all five fog days, both networks   0.03 s
# Nothing is modelled here either: the class at a road point is the fog level of the forecast
# cell that point falls in, which is hazard_fog.pixel_levels() - the board's own fog lane.
#
# WHY BOTH NETWORKS, MEASURED - and this is the finding that decides the shape
# Only 117 of 163 districts carry ANY point of the 11,363 km national table, and the winter fog
# belt is where it is thinnest: Narowal, Sialkot, Mandi Bahauddin and Bhimber have none at all.
# On the 28 Dec 12Z run the national network carried 187 km of high-chance fog on day 0 and
# NOTHING on days 3 and 4, while the local network carried 2,397 km, 333 km and 953 km on those
# same days. A fog road statement built on the national table alone would have been silent on
# exactly the days the fog is forecast, which is why the local network is not an optional extra
# here.
FOG_ROAD_KM_MIN = 1.0            # under a kilometre is inside the 0.5 km sampling step's noise
FOG_ROAD_NAMES = 2               # roads named per district: a sentence, not a list
_FOG_PIX = {}                    # network -> each road point's forecast pixel, computed once
_FOG_ROADS_CACHE = {}


def _fog_pixels(net, A):
    """Each road point's forecast pixel. Both the network and the grid are fixed for the life of
    the process, so this is computed once and reused for every day and every run."""
    hit = _FOG_PIX.get(net)
    if hit is not None and hit[0] == len(A["lon"]):
        return hit[1]
    pix = dr.pixel_of(A["lon"].astype(np.float64), A["lat"].astype(np.float64))
    _FOG_PIX[net] = (len(A["lon"]), pix)
    return pix


def _road_label(rec):
    """'Sialkot - Pasrur - Narowal Road (primary)', or None for a road with no real name.

    2,637 of the 5,999 local ways are grouped by CELL rather than by name and carry a class
    label as their name ("Secondary road"), which is not a route an operator can act on. Their
    kilometres still count towards the district total; they are simply never named."""
    if not isinstance(rec, dict):
        return None
    if (rec.get("named") or "name") not in ("name", "ref"):
        return None
    name = (rec.get("name") or "").strip()
    kind = (rec.get("kind") or "").strip()
    if not name:
        return None
    return f"{name} ({kind})" if kind and kind.lower() not in name.lower() else name


def _fog_net_day(net, A, lut, meta):
    """{district index: {km, roads}} for one network on one day, per fog class."""
    pix = _fog_pixels(net, A)
    lv = lut[np.where(pix >= 0, pix, -1)]
    km_all = np.asarray(A["km"], np.float64)
    dist_all = np.asarray(A["district"], np.int64)
    road_all = np.asarray(A["road"], np.int64)
    roads = A["roads"]
    out = {}
    for cls in (2, 1):
        # Compressed FIRST: a day's fog touches a few thousand of 155,163 points, and masking the
        # full arrays once per district instead would be 30x the work for the same answer.
        sel = np.nonzero((lv == cls) & (dist_all >= 0) & (km_all > 0))[0]
        if not len(sel):
            continue
        d, r, k = dist_all[sel], road_all[sel], km_all[sel]
        per = np.bincount(d, weights=k, minlength=len(meta))
        for i in np.nonzero(per >= FOG_ROAD_KM_MIN)[0]:
            m = d == i
            tot = np.bincount(r[m], weights=k[m])
            named = []
            for ri in np.argsort(-tot):
                if tot[ri] < FOG_ROAD_KM_MIN or len(named) >= FOG_ROAD_NAMES:
                    break
                lab = _road_label(roads[int(ri)] if int(ri) < len(roads) else None)
                if lab:
                    named.append(lab)
            out.setdefault(int(i), {})[cls] = {"km": round(float(per[i]), 1), "roads": named}
    return out


def fog_road_summary(lead_of, meta=None):
    """Which roads the fog lane lands on, every district and every forecast day at once.

    Returns plain rows - no numpy, no arrays - so that situation.py can stay what it is: pure
    composition from documents already built. One row per district, per day, per fog class:

        {"i", "district", "day", "cls", "national_km", "national_roads",
         "local_km", "local_roads", "date", "run"}

    `cls` is hazard_fog's own per-pixel class: 2 high chance, 1 moderate chance. Class -1, the
    ground above 850 hPa where the index cannot be computed, is NOT a class and is never counted
    as "no fog"; measured on the 28 Dec run, no road point of either network falls on one.

    NEVER builds the fog run and never warms it. This is called from inside the board build,
    which must not wait on a 10 s Earth Engine job, so a cold fog cache simply means no fog road
    rows this time - the board's own fog lane warms it, and the next build has them.
    """
    from . import hazard_fog as hfog

    if not hfog._S.get("doc"):
        return []
    state, doc = hfog.get(wait=False)
    dates = (doc or {}).get("dates") or {}
    if state not in ("ok", "stale") or not dates:
        return []
    run = doc.get("run")
    ck = (run, VERSION, "fogroads")
    with _lock:
        hit = _FOG_ROADS_CACHE.get(ck)
    if hit is not None:
        return hit

    if meta is None:
        meta = dr.raster()["meta"]
    nets = []
    P = dr.road_points()
    if P is not None:
        nets.append(("national", P))
    Q = _local_points()
    if Q is not None:
        nets.append(("local", Q))
    if not nets:
        return []

    npix = len(dr.raster()["lon"])
    rows = {}
    for day_iso in sorted(dates):
        lead = lead_of(day_iso)
        if lead is None or lead < 0:
            continue
        packed = (doc.get("_level_px") or {}).get(day_iso)
        if packed is None:
            continue
        # -1 (no figure) and every class share one lookup table; index -1 lands on the trailing
        # 0 slot, which is why a point outside the grid reads as "not in a fog class" and not as
        # the level of whatever pixel happens to sit at the end of the array.
        lut = np.zeros(npix + 1, np.int16)
        lut[:-1] = np.asarray(hfog.unpack_px(packed, npix), np.int16)
        for net, A in nets:
            try:
                found = _fog_net_day(net, A, lut, meta)
            except Exception:                    # noqa: BLE001 - one network failing is not fatal
                log.warning("fog road summary: %s network failed on %s", net, day_iso, exc_info=True)
                continue
            for i, by_cls in found.items():
                for cls, got in by_cls.items():
                    key = (i, lead, cls)
                    row = rows.setdefault(key, {
                        "i": i, "district": (meta[i].get("name") if i < len(meta) else None),
                        "day": lead, "cls": cls, "date": day_iso, "run": run,
                        "national_km": 0.0, "national_roads": [], "local_km": 0.0, "local_roads": []})
                    row[f"{net}_km"] = got["km"]
                    row[f"{net}_roads"] = got["roads"]
    out = [r for r in rows.values() if r["district"]]
    out.sort(key=lambda r: (r["day"], -r["cls"], -(r["national_km"] + r["local_km"])))
    with _lock:
        _FOG_ROADS_CACHE[ck] = out
        _bounded(_FOG_ROADS_CACHE, 4)
    return out


# ------------------------------------------------------------------ the one entry point
def build(name, day, hazard="snow"):
    """The susceptibility slice for one district, one forecast day and one hazard.

    Returns (state, payload). Lines, zone and exposure all come back together so the card's
    toggles share ONE fetch and ONE map source each - turning a second one on costs nothing and
    cannot duplicate a source.
    """
    hazard = (hazard or "snow").strip().lower()
    if hazard not in LANES:
        return "unknown", {"error": f"no road layer for {hazard!r}"}
    idx = districts().get((name or "").strip().lower())
    if idx is None:
        return "unknown", {"error": f"no district called {name!r}"}
    day = max(0, min(int(day), DAYS - 1))
    lane = LANES[hazard]

    if hazard == "fog":
        return _build_fog(name, idx, day)
    if hazard == "flood":
        return _build_river(name, idx, day)

    state, doc = _report(lane["key"])
    if state != "ok":
        return state, {"error": (doc or {}).get("error") or f"the {lane['key']} report is not ready"}
    P = dr.road_points()
    if P is None:
        return "preparing", {"error": "the road network is still being prepared"}
    frames = doc.get("frames") or []
    levels = doc.get("_road_levels") or []
    if not frames or not levels:
        return "unavailable", {"error": "the report carries no road levels"}
    last = min(len(frames), len(levels)) - 1
    if day > last:
        # Never the last day's roads under another day's name: until 1 January 2027 day 12 was
        # answered with day 9 and nothing said so.
        return "beyond", {"error": f"this road forecast runs to {frames[last].get('date')}; the day "
                                   "asked for is past it"}

    run_id = f"{doc.get('source') or ''}|{frames[day].get('key')}|{hazard}|{VERSION}"
    ck = (run_id, idx, day, hazard)
    with _lock:
        hit = _CACHE.get(ck)
    if hit is not None:
        return "ok", hit

    spec = doc.get("road_spec") or dr.ROAD_SPECS[lane["key"]]
    labels = list(spec.get("labels") or dr.ROAD_SPECS[lane["key"]]["labels"])
    colors = list(spec.get("colors") or dr.ROAD_COLORS)
    lv_all, adv_all = levels[day]
    # What the national network is COLOURED by, per lane. Snow and rain read the amount at the
    # road point; the snow-slide lane reads the screening advisory instead, because a road drawn
    # by snowfall under a layer called "Snow-slide screening" would be the snow layer again in
    # different words - and it is the advisory, not the amount, that answers this lane's question.
    if lane["lines"] == "adv":
        line_lv = adv_all
        line_labels, line_colors = list(dr.ADVISORY), list(AV_COLORS)
    else:
        line_lv, line_labels, line_colors = lv_all, labels, colors
    out = _shell(name, idx, hazard, doc, frames, day, line_labels, line_colors)
    out["band"] = _band(doc, day, idx)
    out["amount_classes"] = [{"k": k, "label": l, "color": colors[k] if k < len(colors) else "#64748b"}
                             for k, l in enumerate(labels)]

    sel = np.nonzero(P["district"] == idx)[0]
    if len(sel):
        out.update(_lines(P, sel, line_lv, adv_all, line_labels, line_colors, name, idx, doc, day,
                          amount=(lv_all, labels) if lane["lines"] == "adv" else None,
                          ground=lane.get("ground")))
    # ... and the local network beside it, rated by the same rules, named separately.
    try:
        out.update(_local_from_report(doc, day, idx, name, lane, labels, colors, labels))
    except Exception:                        # noqa: BLE001 - the national answer still stands
        log.warning("local roads for %s (%s) unavailable", name, hazard, exc_info=True)
    out["by_day"] = _by_day(doc, idx, lane, P)

    # The zone, and what is inside it. One district's cells only, so this stays in milliseconds.
    # Wrapped: the terrain grid is sampled from Earth Engine the first time it is wanted and is
    # the one part of this that can be missing. A missing zone must cost the card its overlay,
    # never its road lines - the named stretches are the answer an operator needs first.
    if lane["zone"]:
        try:
            out.update(_zone_block(hazard, doc, day, idx))
        except Exception:                        # noqa: BLE001 - the lines are still worth serving
            log.warning("susceptibility zone for %s (%s) unavailable", name, hazard, exc_info=True)
            out["zone_error"] = "the terrain grid is not ready, so no zone is drawn"
    with _lock:
        _CACHE[ck] = out
        _bounded(_CACHE, MAX_CACHE)
    return "ok", out


def _zone_block(hazard, doc, day, idx):
    """The zone overlays and their exposure, for a hazard that has ground to speak of."""
    cls = dr.area_classes()
    dyn, static = _zone_grids(hazard, doc, day, cls["inside"])
    dist = cls["district"]
    out = {}
    if dyn is not None:
        out["zone"] = _zone_png(dyn, idx, AV_COLORS if hazard == "avalanche" else LS_COLORS, dist)
        out["area"] = {"cell_km": round(dr.AREA_RES * 111.32, 1),
                       "km2": _area_km2(dyn, idx, 3),
                       "exposed": _area_exposure(dyn, idx, 3),
                       "labels": list(dr.ADVISORY),
                       "colors": list(AV_COLORS if hazard == "avalanche" else LS_COLORS),
                       # Said plainly: where a report built before the per-frame planes existed is
                       # still in memory, the zone is the WORST OF THE WINDOW, not this day.
                       "per_day": day < len(doc.get("_area_levels") or [])}
    if static is not None:
        glabels = LS_GROUND_LABELS if hazard == "landslide" else dr.AV_LABELS
        out["ground_zone"] = _zone_png(static, idx, list(dr.SUS_COLORS), dist)
        out["ground_area"] = {"km2": _area_km2(static, idx, 4),
                              "exposed": _area_exposure(static, idx, 4),
                              "labels": list(glabels), "colors": list(dr.SUS_COLORS),
                              "cell_km": round(dr.AREA_RES * 111.32, 1)}
    return out


def _build_fog(name, idx, day):
    state, f = _fog(day)
    if state != "ok":
        return state, f
    ck = (f"{f.get('run')}|{f['date']}|fog|{VERSION}", idx, day, "fog")
    with _lock:
        hit = _CACHE.get(ck)
    if hit is not None:
        return "ok", hit
    lp = f["level_px"]
    out = {
        "district": name, "day": day, "date": f["date"], "frame": f["date"], "hazard": "fog",
        "run": f.get("run"), "as_of": f.get("run"), "version": VERSION,
        "roads": {"type": "FeatureCollection", "features": []},
        "classes": [{"k": k, "label": FOG_LABELS[k], "color": FOG_COLORS[k]} for k in range(3)],
        "advisory": [{"k": k, "label": FOG_LABELS[k], "color": FOG_COLORS[k]} for k in range(3)],
        "ground": [], "stats": None, "band": None, "places": [],
        "method": _method("fog"), "sources": list(dr.ROAD_SOURCES) + CITES + FOG_CITES,
        "limits": _limits("fog"),
        "exposure_order": [[k, l] for k, l in EXPOSURE_ORDER],
    }
    lg = f.get("low_ground")
    if lg is not None and idx < len(lg):
        out["low_ground"] = round(float(lg[idx]), 3)
    # The national network, coloured by the fog level in each road point's own forecast cell.
    P = dr.road_points()
    if P is not None:
        sel = np.nonzero(P["district"] == idx)[0]
        if len(sel):
            pix = dr.pixel_of(P["lon"][sel].astype(np.float64), P["lat"][sel].astype(np.float64))
            lvl = np.zeros(len(dr.raster()["lon"]) + 1, np.int8)
            lvl[:-1] = np.asarray(lp, np.int8)
            fog_lv = np.where(pix >= 0, lvl[np.where(pix >= 0, pix, -1)], 0).astype(np.int8)
            # -1 is "the ground here rises above the level the stability term is read at", which
            # is NO FIGURE and not a class. Left as -1 it indexes FOG_LABELS[-1] - "High chance" -
            # and paints the road as the most severe class, the exact opposite of what the number
            # means. Measured 29 December 2026 it was 0 km on both networks nationwide, because
            # roads follow valley floors; it is still reachable on a run with a lower 850 hPa
            # surface, and the local network now reaches further up the valleys than it did.
            unknown = fog_lv < 0
            no_fig_nat = round(float(P["km"][sel][unknown].sum()), 1) if unknown.any() else 0.0
            fog_lv = np.where(unknown, 0, fog_lv).astype(np.int8)
            full_lv = np.zeros(len(P["road"]), np.int8)
            full_lv[sel] = fog_lv
            zero = np.zeros(len(P["road"]), np.int8)
            out.update(_lines(P, sel, full_lv, zero, FOG_LABELS, FOG_COLORS, name, idx, None, day))
            out["no_figure_km"] = no_fig_nat
    # The local network takes the fog level of its own forecast cell the same way.
    try:
        Q = _local_points()
        if Q is not None:
            lvl = np.zeros(len(dr.raster()["lon"]) + 1, np.int8)
            lvl[:-1] = np.asarray(lp, np.int8)
            qpix = dr.pixel_of(Q["lon"].astype(np.float64), Q["lat"].astype(np.float64))
            qlv = np.where(qpix >= 0, lvl[np.where(qpix >= 0, qpix, -1)], 0).astype(np.int8)
            qsel = np.nonzero(Q["district"] == idx)[0]
            qunknown = qlv[qsel] < 0
            no_fig_loc = round(float(Q["km"][qsel][qunknown].sum()), 1) if qunknown.any() else 0.0
            qlv = np.where(qlv < 0, 0, qlv).astype(np.int8)
            out.update(_local(Q, qlv, np.zeros(len(qlv), np.int8), FOG_LABELS, FOG_COLORS,
                              name, idx, day))
            if out.get("local") is not None:
                out["local"]["no_figure_km"] = no_fig_loc
    except Exception:                        # noqa: BLE001
        log.warning("local roads for %s (fog) unavailable", name, exc_info=True)
    try:
        out["by_day"] = _fog_by_day(idx, P, _local_points())
    except Exception:                        # noqa: BLE001 - the day's own answer still stands
        log.warning("fog roads by day for %s unavailable", name, exc_info=True)
    grid, dist = _fog_zone_grid(lp)
    if grid is not None:
        out["zone"] = _fog_png(grid, dist, idx)
        out["area"] = {"cell_km": round(float(dr._EC["res"]) * 111.32, 1),
                       "km2": _fog_km2(lp, idx), "exposed": _fog_exposure(lp, idx),
                       "labels": list(FOG_LABELS), "colors": list(FOG_COLORS),
                       # The index is computed on the forecast's 25 km cell, so the overlay is ten
                       # fine cells wide per real value. Said here so nobody reads the edges as
                       # a boundary the model actually drew.
                       "drawn_at_km": round(dr._FINE * 111.32, 1),
                       "low_ground": out.get("low_ground")}
    with _lock:
        _CACHE[ck] = out
        _bounded(_CACHE, MAX_CACHE)
    return "ok", out


def _build_river(name, idx, day):
    """Which rivers can reach this district, how wide their swath is here, and what is inside it.

    Reads two artefacts NCOP already builds offline and nothing else, so this lane costs no
    Earth Engine call, no GeoServer request and no forecast read:

      flood_extent_exposure  the 20 river x severity envelopes (hydrological_global) reduced to
                             area and exposure per district - 106 kB of JSON, 9.6 s to build;
      flood_history          the Global Flood Database's 44 Pakistan events 2003-2018 reduced to
                             how much of each district, and of each envelope, has ACTUALLY been
                             seen under water.

    The modelled swath and the observed record are kept APART and reported side by side. They
    disagree, and the disagreement is the most decision-relevant thing on this card: nationally
    only 27% of observed flooding falls inside any of these envelopes.

    Nothing here varies with the forecast day. The payload says so (`static_only`) rather than
    letting the board's day picker imply a forecast this lane does not make - which swath applies
    today is the flood lane's own question, answered there from FFD, GloFAS and the rest.
    """
    from . import flood_extent_exposure as fee
    from . import flood_history as fhi

    doc = fee.load()
    if not doc:
        return "unavailable", {"error": "the river flood-extent exposure has not been built yet; "
                                        "run manage.py build_flood_extent_exposure"}
    ck = (f"{doc.get('built')}|river|{VERSION}", idx, 0, "flood")
    with _lock:
        hit = _CACHE.get(ck)
    if hit is not None:
        return "ok", hit

    hist = fhi.load() or {}
    seen = hist.get("extents") or {}

    by_river, reach = {}, 0.0
    for key, (river, severity) in fee.EXTENTS.items():
        rec = (doc.get("extents") or {}).get(key) or {}
        areas = rec.get("area_km2") or []
        km2 = round(float(areas[idx]), 1) if idx < len(areas) else 0.0
        inside = fee.for_district(key, idx, doc) or {}
        if km2 <= 0 and not inside:
            continue                      # this envelope never reaches this district
        obs = seen.get(key) or {}
        share = obs.get("share_of_envelope_observed")
        by_river.setdefault(river, []).append({
            "severity": severity, "key": key, "color": RIVER_COLORS.get(severity, "#64748b"),
            "km2": km2,
            "total_km2": rec.get("total_area_km2"),
            "districts_touched": rec.get("districts_touched"),
            "exposed": {k: inside[k] for k in fee.CLASSES if inside.get(k)},
            # How much of this ENTIRE swath, nationally, satellites have actually caught under
            # water. It is the single honest confidence number this lane can offer per river.
            "observed_share": None if share is None else round(float(share), 3),
            "observed_km2": obs.get("observed_flooded_km2"),
        })
        reach = max(reach, km2)

    rivers = []
    for river, sev in by_river.items():
        sev.sort(key=lambda x: RIVER_ORDER.index(x["severity"]))
        widest = max((x["km2"] or 0.0) for x in sev)
        shares = [x["observed_share"] for x in sev if x["observed_share"] is not None]
        rivers.append({
            "river": river, "severities": sev, "widest_km2": round(widest, 1),
            # Jhelum publishes only High and Low. That is the source data, not a gap here, and
            # the card says which of the three it actually has rather than drawing two as three.
            "has": [x["severity"] for x in sev],
            "observed_share": None if not shares else round(sum(shares) / len(shares), 3),
        })
    # Widest swath first: the river that can put the most of THIS district under water leads.
    rivers.sort(key=lambda r: -r["widest_km2"])

    out = {
        "district": name, "day": day, "hazard": "flood", "version": VERSION,
        "as_of": doc.get("built"), "run": f"river envelopes built {doc.get('built')}",
        "static_only": True,
        "rivers": rivers,
        "reach_km2": round(reach, 1),
        "any_river": bool(rivers),
        "severity_order": list(RIVER_ORDER),
        "severity_colors": dict(RIVER_COLORS),
        # Measured, not assumed: across all 163 districts and every river, the Low swath never
        # exceeds the Medium and the Medium never exceeds the High - 3,097 comparisons, no
        # exception. They NEST, and that inverts how the colours read, so the card says it.
        "nested": True,
        "swath_note": ("The three swaths nest: the Low one lies inside the Medium, which lies "
                       "inside the High. So the smallest, yellow swath is the land that goes "
                       "under water even in a MODEST flood - the most often flooded ground here - "
                       "and the red one is only reached by a big flood."),
        # The tile recipe the board map draws these with - the same TMS endpoint and the same
        # severity colours the sidebar already uses, so the two can never disagree.
        "tiles": {"workspace": "hydrological_global",
                  "url": ("http://172.18.7.21:8080/geoserver/gwc/service/tms/1.0.0/"
                          "hydrological_global:{key}@EPSG:900913@pbf/{z}/{x}/{y}.pbf")},
        "history": _river_history(fhi, idx, hist),
        "roads": {"type": "FeatureCollection", "features": []},
        "classes": [], "advisory": [], "ground": [], "stats": None, "band": None, "places": [],
        "zone": None, "ground_zone": None,
        "exposure_order": [[k, l] for k, l in EXPOSURE_ORDER if k in fee.CLASSES],
        "class_names": {k: l for k, l in EXPOSURE_ORDER},
        "method": _method("flood"), "limits": _limits("flood"),
        "sources": list(RIVER_SOURCES) + RIVER_CITES,
        "sub_km": doc.get("sub"),
    }
    with _lock:
        _CACHE[ck] = out
        _bounded(_CACHE, MAX_CACHE)
    return "ok", out


def _river_history(fhi, idx, hist=None):
    """What has actually been SEEN under water in this district, beside what is modelled."""
    doc = hist if hist is not None else (fhi.load() or {})
    rec = fhi.for_district(idx, doc) if doc else None
    if not rec:
        return None
    D = doc.get("districts") or {}
    area = (D.get("area_km2") or [None])
    share = rec.get("share_ever_flooded")
    return {
        "years": doc.get("years_covered") or [], "events": doc.get("event_count"),
        "district_km2": area[idx] if idx < len(area) else None,
        "ever_km2": rec.get("ever_flooded_km2"),
        "repeat_km2": rec.get("repeatedly_flooded_km2"),
        "share": None if share is None else round(float(share), 3),
        "most_events": rec.get("most_events_worst_cell"),
        "sentence": fhi._sentence(rec, rec.get("years_covered") or [], rec.get("district") or ""),
        "caveats": list(doc.get("caveats") or []),
        "national": doc.get("national"),
    }


def _road_age():
    """{stale, age_days} for the national network, or None when it cannot be asked.

    Never raises: a card that cannot say how old the roads are is still a usable card, and this
    runs inside every susceptibility build.
    """
    try:
        info = dr.road_info()
    except Exception:                        # noqa: BLE001
        return None
    if not info.get("stale"):
        return None                          # nothing to say while it is current
    return {"stale": True, "age_days": info.get("age_days"),
            "max_age_days": info.get("max_age_days")}


def _shell(name, idx, hazard, doc, frames, day, labels, colors):
    f = frames[day]
    lane = LANES[hazard]
    return {
        "district": name, "day": day, "date": f.get("date"), "frame": f.get("key"),
        "hazard": hazard, "run": doc.get("source"), "as_of": doc.get("built_at") or doc.get("run"),
        "version": VERSION, "source_report": lane["key"],
        "roads": {"type": "FeatureCollection", "features": []},
        "classes": [{"k": k, "label": l, "color": colors[k] if k < len(colors) else "#64748b"}
                    for k, l in enumerate(labels)],
        "advisory": [{"k": k, "label": l, "color": (LS_COLORS if hazard == "landslide" else AV_COLORS)[k]}
                     for k, l in enumerate(dr.ADVISORY)],
        "ground": [{"k": k, "label": l, "color": dr.SUS_COLORS[k]} for k, l in enumerate(
            LS_GROUND_LABELS if hazard == "landslide" else dr.AV_LABELS)],
        "stats": None, "band": None, "places": [], "zone": None, "ground_zone": None,
        "zone_note": (None if lane["zone"] else
                      "Snow has no susceptibility zone, and should not be given one: how much "
                      "snow falls is a forecast field over the whole district, not a property of "
                      "particular ground the way a slide path or a steep slope is. The "
                      "kilometres and people below are the forecast snow band's own area counts; "
                      "turn on Snow slides for the ground that snow then sits on."),
        "method": _method(hazard), "sources": list(dr.ROAD_SOURCES) + CITES, "limits": _limits(hazard),
        "exposure_order": [[k, l] for k, l in EXPOSURE_ORDER],
        # road_points() now serves a file past the 30-day clock rather than withholding it, so
        # the card has to SAY when the geometry it is naming is a month old. Silence here would
        # present stale road positions as current, which is the failure the fallback replaced,
        # only quieter.
        "network_age": _road_age(),
    }


def _lines(P, sel, lv_all, adv_all, labels, colors, name, idx, doc, day, amount=None, ground=None):
    """The national network for this district as merged LineStrings, plus its kilometres."""
    road, km, elev, slope = P["road"], P["km"], P["elev"], P["slope"]
    avc, lon, lat = P["av_class"], P["lon"].astype(np.float64), P["lat"].astype(np.float64)
    lsc = P.get("ls_class")
    place, names = P.get("place"), (P.get("places") or [])
    # Sort by road, then by the network's own point order, so a run follows the road.
    sel = sel[np.lexsort((sel, road[sel]))]
    lv, adv = lv_all[sel], adv_all[sel]

    feats, seen = [], []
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
                "lsc": int(np.nan_to_num(lsc[run]).max()) if lsc is not None else None,
                "lscl": (LS_GROUND_LABELS[int(np.nan_to_num(lsc[run]).max())] if lsc is not None else None),
                # The forecast AMOUNT at the road point, where the line itself is coloured by
                # something else (the snow-slide lane). None where the line already is the amount.
                "amt": int(amount[0][run].max()) if amount is not None else None,
                "amtl": (amount[1][int(amount[0][run].max())] if amount is not None
                         and int(amount[0][run].max()) < len(amount[1]) else None),
                "km": round(float(km[run].sum()), 1),
                "elev": int(np.nan_to_num(elev[run]).max()),
                "slope": round(float(np.nan_to_num(slope[run]).mean()), 1),
                "district": name,
            }})
        if a >= 1 or k >= 2:
            for i in run:
                if place is not None and 0 <= place[i] < len(names) and names[place[i]] \
                        and names[place[i]] not in seen:
                    seen.append(names[place[i]])
    return {"roads": {"type": "FeatureCollection", "features": feats},
            "stats": _stats(P, sel, lv, adv, labels, colors, name, idx, doc, day, ground),
            "places": seen[:12]}


# ---------------------------------------------------------------- the local road network
# The national table NAMES 11,363 km and nothing else. Everything below trunk level used to be
# drawn and counted but never RATED, so 45 districts - and every district whose evacuation route
# is a provincial road - were told "no national highway or motorway runs through here".
#
# osm_road_points.py closes that: OpenStreetMap's trunk, primary, secondary and tertiary network,
# sampled every 500 m exactly as the national table is, with the SAME terrain fields from the SAME
# SRTM source, rated by the SAME function (district_reports._point_levels). So a provincial road
# and a national highway can never be rated by two different standards.
#
# It is reported as a SEPARATE network, never merged into the national figures: the national
# table's N- and M- codes are official and an OSM name is a community name, and a card has to be
# able to say which it is quoting. It is also entirely optional - until the network is built,
# every one of these functions returns nothing and the card is exactly what it was.
# A ceiling on how many local stretches one card will draw. The longest go first, so a card that
# hits it shows the stretches that matter and says how many it left out, rather than growing a
# payload without limit in a district with thousands of rated kilometres.
# MEASURED 29 December 2026, after tertiary roads joined the network. The cap keeps the LONGEST
# stretches first, so what it sheds is always the shortest ones - and a short stretch is two or
# three coordinates. Across all 163 districts, sending every rated stretch instead of 400 costs:
#   Lahore         1,115 stretches   39.4 -> 45.2 kB gzipped   (+5.8 kB, the worst in the country)
#   Rawalpindi       717             44.8 -> 47.5             (+2.6)
#   Islamabad        485             23.5 -> 23.9             (+0.4)
#   Faisalabad       434             51.9 -> 52.1             (+0.2)
#   East / South Karachi 409 / 401   12.7 -> 12.8             (+0.0)
# Six districts, and under 6 kB in the worst of them. The old 400 was therefore dropping 64% of
# Lahore's affected roads off the map to save a tenth of a percent of the payload, which is a bad
# trade in both directions - an operator looking for a named city road found it missing. The
# payload is bounded by a district's POINT count, not by its stretch count, and that is bounded by
# the network itself: uncapped, the median district is 7.6 kB gzipped, the 90th percentile 24.7
# and the worst 51.8. 2,000 clears the worst district with room for a denser extract while
# staying a real ceiling - no district is within half of it.
LOCAL_MAX_FEATURES = 2_000
LOCAL_KINDS = [("trunk", "trunk roads"), ("primary", "primary roads"),
               ("secondary", "secondary roads"), ("tertiary", "tertiary roads")]


def _local_points():
    """The local network, or None when it has never been built. Never builds it."""
    try:
        from . import osm_road_points as orp
        return orp.points()
    except Exception:                        # noqa: BLE001 - an absent network is the normal state
        log.warning("local road network could not be read", exc_info=True)
        return None


def _local(Q, lv_full, adv_full, labels, colors, name, idx, day, amount=None, ground=None):
    """One district's local network as lines, with its own kilometres, kept apart from the national.

    Returns {} when there is nothing to say, so a caller can `out.update(...)` unconditionally.
    """
    if Q is None:
        return {}
    sel = np.nonzero(Q["district"] == idx)[0]
    meta = Q.get("meta") or {}
    if not len(sel):
        return {"local": {"km_network": 0.0, "roads": {"type": "FeatureCollection", "features": []},
                          "stats": None, "places": [], "by_kind": [],
                          "step_km": meta.get("step_km"), "total_km": meta.get("total_km")}}
    block = _lines(Q, sel, lv_full, adv_full, labels, colors, name, idx, None, day,
                   amount=amount, ground=ground)
    feats = []
    for f in block["roads"]["features"]:
        # Said ON the feature, so a popup can never present a community name as an official one.
        f["properties"]["net"] = "osm"
        # Only the RATED stretches are sent. A local road at level 0 is already on the map - the
        # board draws the whole OpenStreetMap network underneath from vector tiles - so sending a
        # grey copy of it would be payload for nothing. Lahore's local network alone is 1,625 km;
        # on a quiet day that is thousands of coordinates saying "normal".
        if int(f["properties"].get("lv") or 0) >= 1 or int(f["properties"].get("av") or 0) >= 1:
            feats.append(f)
    feats.sort(key=lambda f: -(f["properties"].get("km") or 0))
    dropped = max(0, len(feats) - LOCAL_MAX_FEATURES)
    block["roads"] = {"type": "FeatureCollection", "features": feats[:LOCAL_MAX_FEATURES]}
    # The classes the LOADED file actually holds, so the card never names a class this box has
    # not sampled. Production takes its code from git and its network from a separate copy.
    block["classes"] = [c for c in (meta.get("classes") or []) if c]
    st = block["stats"] or {}
    km = Q["km"][sel]
    lv = lv_full[sel]
    hit = lv >= 1
    kinds = np.asarray(Q["cls"][sel], np.int8) if "cls" in Q else np.zeros(len(sel), np.int8)
    by_kind = []
    for k, (key, label) in enumerate(LOCAL_KINDS):
        tot = float(km[kinds == k].sum())
        if tot <= 0:
            continue
        by_kind.append({"kind": key, "label": label, "km": round(tot, 1),
                        "km_affected": round(float(km[hit & (kinds == k)].sum()), 1)})
    # The national-table fields mean nothing here and must not be served as zeros.
    for dead in ("km_motorway", "km_highway"):
        st.pop(dead, None)
    return {"local": {**block, "stats": st, "by_kind": by_kind, "dropped": dropped,
                      "drawn_only_rated": True,
                      "step_km": meta.get("step_km"), "total_km": meta.get("total_km"),
                      "points": meta.get("points"), "built_at": meta.get("built_at")}}


def _local_from_report(doc, day, idx, name, lane, labels, colors, amount_labels):
    """The local network rated by THIS report's own per-frame levels, if the report carries them."""
    L = (doc or {}).get("_osm_road_levels") or []
    if day >= len(L):
        return {}
    Q = _local_points()
    if Q is None:
        return {}
    olv, oadv = L[day]
    if len(olv) != len(Q["km"]):
        # The report was built against a different vintage of the network. Say nothing rather than
        # index one array with another's positions.
        log.warning("local road levels (%d) do not match the network (%d); skipping",
                    len(olv), len(Q["km"]))
        return {}
    line_lv = oadv if lane["lines"] == "adv" else olv
    line_labels = list(dr.ADVISORY) if lane["lines"] == "adv" else labels
    line_colors = list(AV_COLORS) if lane["lines"] == "adv" else colors
    return _local(Q, line_lv, oadv, line_labels, line_colors, name, idx, day,
                  amount=(olv, amount_labels) if lane["lines"] == "adv" else None,
                  ground=lane.get("ground"))


def _km_hit(net, sel, lv):
    """Kilometres of the points `sel` rated 1 or worse; None when the district has none to rate."""
    return round(float(net["km"][sel][np.asarray(lv)[sel] >= 1].sum()), 1) if len(sel) else None


def _by_day(doc, idx, lane, P):
    """[{day, date, national, osm}]: affected km on each network for every day of the report.

    A road class belongs to one day, so a card showing one day reads "0 km" on a quiet one even
    when the whole network is cut two days later. This is the same level arrays summed per day, so
    it cannot disagree with the day's own figures. The networks overlap and are never added.
    """
    col = 1 if lane["lines"] == "adv" else 0
    nat, loc = doc.get("_road_levels") or [], doc.get("_osm_road_levels") or []
    Q = _local_points() if loc else None
    if Q is not None and len(loc[0][0]) != len(Q["km"]):
        Q = None                             # another vintage of the network; see _local_from_report
    nsel = np.nonzero(P["district"] == idx)[0]
    qsel = np.nonzero(Q["district"] == idx)[0] if Q is not None else nsel[:0]
    return [{"day": k, "date": f.get("date"), "national": _km_hit(P, nsel, nat[k][col]),
             "osm": _km_hit(Q, qsel, loc[k][col]) if Q is not None and k < len(loc) else None}
            for k, f in enumerate((doc.get("frames") or [])[:min(DAYS, len(nat))])]


def _fog_by_day(idx, P, Q):
    """The same, for the fog lane, over the days its own run reaches."""
    nets = []
    for net in (P, Q):
        sel = np.nonzero(net["district"] == idx)[0] if net is not None else np.zeros(0, np.int64)
        nets.append((net, sel, dr.pixel_of(net["lon"][sel].astype(np.float64),
                                           net["lat"][sel].astype(np.float64)) if len(sel) else None))
    out = []
    for k in range(DAYS):
        state, f = _fog(k)
        if state != "ok":
            break
        lut = np.append(np.asarray(f["level_px"], np.int8), np.int8(0))     # -1 = off the grid
        km = [round(float(n["km"][s][lut[np.where(p >= 0, p, -1)] >= 1].sum()), 1) if len(s) else None
              for n, s, p in nets]
        out.append({"day": k, "date": f["date"], "national": km[0], "osm": km[1]})
    return out


def _band(doc, day, idx):
    """The report's own AREA counts for the district - what is inside the forecast band.

    A DIFFERENT measurement from everything else on the card, and labelled as one wherever it is
    shown: the whole district area above the hazard's own threshold, not what sits on susceptible
    ground. EVERY exposure class is carried, not a chosen few - this is where the snow lane gets
    its all-roads kilometres from, because snow has no susceptibility zone of its own.

    It hangs off the REPORT, not off the road network, which is the whole point of it: 45 districts
    carry no national road point, and for those this block is the only figure there is.
    """
    recs = (doc or {}).get("records") or []
    exp = ((recs[day] if day < len(recs) else {}) or {}).get("exposed") or {}

    def one(field):
        v = (exp.get(field) or {}).get(str(idx))
        return None if v is None else (round(float(v), 1) if isinstance(v, float) else int(v))

    vals = {label: one(key) for key, label in EXPOSURE_ORDER}
    if not any(v for v in vals.values()):
        return None
    return {"counts": vals, "keys": [[key, label] for key, label in EXPOSURE_ORDER]}


GROUND_FIELD = {"av": "av_class", "ls": "ls_class"}
GROUND_LABEL = {"av": "snow-slide release ground", "ls": "ground that slides"}


def _stats(P, sel, lv, adv, labels, colors, name, idx, doc, day, ground=None):
    """National-network kilometres for this district and day, plus the report's own area counts.

    `ground` is the lane's own standing ground class ("av", "ls" or None). It must be the LANE's,
    not always av_class: the landslide lane reporting snow-slide release ground understated its
    own ground nineteenfold and showed 45 districts a zero they did not have.
    """
    km, elev, avc = P["km"][sel], np.nan_to_num(P["elev"][sel]), P["av_class"][sel]
    gcol = P.get(GROUND_FIELD.get(ground or "", "")) if ground else None
    gnd = np.nan_to_num(gcol[sel]) if gcol is not None else None
    kinds = np.array([(P["roads"][int(r)].get("kind") if int(r) < len(P["roads"]) else "") or ""
                      for r in P["road"][sel]])
    by_class = []
    for k in range(len(labels)):
        m = lv == k
        by_class.append({"k": k, "label": labels[k],
                         "color": colors[k] if k < len(colors) else "#64748b",
                         "km": round(float(km[m].sum()), 1)})
    hit = lv >= 1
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
        # The lane's OWN ground, and the words for it. None where the lane has no ground rather
        # than 0.0, so the card can tell "this lane does not rate ground" apart from "it does and
        # there is none here" - they are different sentences and only one of them is a zero.
        "km_ground": (round(float(km[gnd >= 2].sum()), 1) if gnd is not None else None),
        "ground_label": GROUND_LABEL.get(ground or "") if ground else None,
    }


# ------------------------------------------------------------------ what it says about itself
NETWORK = ("GCOP national road table (NHA): national highways and motorways, 11,363 km, sampled "
           "every 500 m into 66,737 points. The kilometres beside them come from OpenStreetMap's "
           "whole vehicle network for Pakistan - 613,023 km, fifty-four times as much road - held "
           "per pixel with the rest of NCOP's exposure. Between the two, OpenStreetMap's trunk, "
           "primary, secondary and tertiary roads are sampled every 500 m too and rated by the same "
           "rules. They include the national highways, so the two networks are never added.")
EXPOSURE_TXT = ("What is spatially inside the result. Road kilometres along the national network "
                "are measured on its 500 m sampling. Everything else - all roads, unpaved roads, "
                "bridges, people, settlements, schools, health centres, built-up land - is counted "
                "by splitting each 2.8 km exposure pixel's weight by the SHARE of its own area in "
                "each hazard class, rather than reading it off the nearest 1.7 km hazard cell; the "
                "two were measured up to 15.7% apart on a district's people, and cost the same. "
                "The unpaved figure is a FLOOR: only about a tenth of Pakistan's OpenStreetMap "
                "ways carry a surface tag at all. The counts for the forecast BAND, shown beside "
                "these, are a DIFFERENT method again - the whole district area above the hazard's "
                "own threshold, not what sits on susceptible ground - and are labelled so wherever "
                "they appear.")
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
    "exposure": EXPOSURE_TXT,
    "network": NETWORK,
}
LANDSLIDE_METHOD = {
    "static": "The ground, from SRTM 90 m through Earth Engine, cached once: the mean hillside "
              "slope within 300 m, split on NCOP's own documented screening - under 15 deg gentle, "
              "15-25 deg moderate, 25 deg and over steep ground that slides easily - with NCOP's "
              "calibrated landslide model used instead wherever one has been approved (Hunza "
              "today) and a literature AHP model elsewhere. Whether the road sits in a hollow, and "
              "whether loose rock sits above it, are carried per point as well.",
    "dynamic": "This forecast day on that ground. The road class is ECMWF IFS's rain for the day "
               "at the road point: 10 mm wet, 25 mm water on the road in places, 50 mm floods and "
               "landslides likely on steep stretches, 100 mm many roads cut. The landslide "
               "advisory is the rainfall INTENSITY-DURATION question, not a daily total: the day's "
               "rain, the two-day and the three-day accumulation are each compared with the "
               "threshold for their own duration (Caine 1980; Guzzetti et al. 2008; and for the "
               "Himalaya, Dahal & Hasegawa 2008's I = 73.90 D^-0.79), and a Warning needs the "
               "threshold exceeded ON ground rated steep. Rain alone is not enough and slope alone "
               "is not enough. NASA's LHASA-2 nowcast is read beside it on the board as a second "
               "opinion, never as the level.",
    "exposure": EXPOSURE_TXT,
    "network": NETWORK,
}
FOG_METHOD = {
    "static": "None. Fog is not a property of the ground the way a slide is - the same stretch of "
              "the M-2 is clear on one night and shut on the next - so no static zone is drawn for "
              "it and none should be read into the overlay.",
    "dynamic": "The Fog Stability Index from ECMWF IFS in its Air Weather Service form, "
               "FSI = 4*T_sfc - 2*(T_850 + Td_sfc) + W_850, read at the IFS steps nearest local "
               "dawn (00 and 03 UTC = 05:00 and 08:00 Pakistan time) and kept at its most "
               "fog-favourable value for the day. Published classes: under 31 high chance, 31-55 "
               "moderate. SATURATION COMES FIRST: no level is given at all unless dawn relative "
               "humidity reaches 94%, because the index on its own flagged 138 of 141 districts on "
               "7 December 2026. GFS supplies the cloud cover IFS does not publish, and raises or "
               "lowers confidence on the board's own fog lane. A road point takes the level of the "
               "forecast cell it stands in.",
    "exposure": EXPOSURE_TXT,
    "network": NETWORK,
}


RIVER_METHOD = {
    "static": "The swaths are not computed here. They are Pakistan's published river flood "
              "envelopes - High, Medium and Low for each of seven rivers, 20 layers in all - read "
              "from the hydrological_global workspace, the same shapes the sidebar's flood-extent "
              "layers draw. Each shape was rasterised once on a 10x subdivided grid (about 270 m) "
              "so a district gets the SHARE of every cell the swath covers rather than a cell "
              "counted whole or not at all, and the result cached. Nothing in this lane is "
              "recomputed per request and nothing in it reads a forecast.",
    "forecast": "None. A flood swath is a property of the river and its valley, not of a day, so "
                "this lane answers only the susceptibility question - which rivers can reach "
                "here, how wide, and what is inside. Which swath applies today is the board's "
                "flood lane, which leads with the Flood Forecasting Division and reads GloFAS "
                "and the river gauges; this card deliberately refuses to imply a day.",
    "exposure": "What is spatially inside each swath, counted the same way as the other lanes: "
                "each 2.8 km exposure pixel's weight is split by the share of its own area inside "
                "the swath, not read off the nearest cell. People come from the census-anchored "
                "WorldPop 2025 grid; roads, bridges, schools and health centres from "
                "OpenStreetMap; built-up land from GHSL. The national-highway and motorway "
                "kilometres are measured on the NHA network's 500 m sampling.",
    "network": "The observed record beside it is the Global Flood Database - 44 events that "
               "touched Pakistan between 2003 and 2018, mapped from MODIS at 250 m - reduced to "
               "how much of this district has ever been seen under water, how much repeatedly, "
               "and what share of each river's own swath satellites have actually caught wet. "
               "Modelled and observed are reported apart and never reconciled.",
}
RIVER_LIMITS = (
    "A susceptibility map, not a forecast and not an observation: nothing on this card says the "
    "river is rising today. The three severities are the source dataset's own classes, and NCOP "
    "has not been given the return periods behind them, so High, Medium and Low are an ORDER and "
    "not probabilities. They are flood MAGNITUDES, and the swaths nest - measured across all 163 "
    "districts, the Low swath never exceeds the Medium and the Medium never exceeds the High - so "
    "the smallest swath is the land that floods most often, not the safest. The envelopes are also "
    "incomplete: of all the flooding satellites actually saw in Pakistan between 2003 and 2018, "
    "only 27% fell inside any of these 20 swaths, so water outside a swath is normal, not a "
    "surprise. Trust varies sharply by river - the Indus and Chenab swaths have been seen under "
    "water over about half to two-thirds of their area, the Ravi and Sutlej over as little as a "
    "twelfth, which says their swaths are far less tested, not that they are safe. Jhelum "
    "publishes only High and Low. The observed record is optical, so flooding under monsoon cloud "
    "is missed, and it ends in 2018 - the 2022 flood is absent from it entirely. None of this "
    "covers urban drainage failure, hill-torrent or flash flooding away from a main stem, or dam "
    "and barrage operation, each of which has its own lane."
)
RIVER_SOURCES = (
    "River flood extents: GeoServer workspace hydrological_global (NCOP, 172.18.7.21) - 20 "
    "published High/Medium/Low envelopes for the Upper and Lower Indus, Jhelum, Chenab, Ravi, "
    "Sutlej and Kabul; the same layers as the sidebar's flood-extent group.",
    "Observed flooding: Global Flood Database v1 (GLOBAL_FLOOD_DB/MODIS_EVENTS/V1) via Earth "
    "Engine - 44 events touching Pakistan, 2003-2018, MODIS 250 m.",
    "Exposure: WorldPop 2025 (census-anchored), GHSL built-up surface, OpenStreetMap roads, "
    "bridges, schools and health facilities (ODbL), and the NHA national network.",
)
RIVER_CITES = [
    "Directive 2007/60/EC of the European Parliament and of the Council on the assessment and "
    "management of flood risks, Article 6 - flood hazard maps are drawn for three scenarios, low, "
    "medium and high probability; cited here for the PRACTICE of publishing a flood hazard as an "
    "ordered set of envelopes, which is what these 20 layers are.",
    "Tellman B., Sullivan J.A., Kuhn C. et al. (2021) Satellite imaging reveals increased "
    "proportion of population exposed to floods, Nature 596: 80-86 - the Global Flood Database "
    "used here for the observed record, and its own statement that optical sensors miss flooding "
    "under cloud.",
    "Rentschler J., Salhab M. & Jafino B.A. (2022) Flood exposure and poverty in 188 countries, "
    "Nature Communications 13: 3527 - counting people and assets INSIDE a flood hazard extent as "
    "the exposure measure, which is the method this card uses.",
    "WMO-No. 1072 (2011) Manual on Flood Forecasting and Warning - hazard mapping and flood "
    "forecasting are separate products serving separate decisions.",
    "WMO-No. 1150 (2015) Guidelines on Multi-hazard Impact-based Forecast and Warning Services - "
    "hazard, exposure and vulnerability are reported as separate quantities.",
]


# What the card says about the local network, with its OWN measured figures rather than a number
# typed in here - so the sentence can never drift from the file on disk.
# The CLASS LIST is read from the stored network for the same reason the numbers are. Until 29
# December 2026 this sentence named tertiary while the sampled set did not include it, which was
# simply wrong; and a box running an older network file than this code - production gets the code
# from git and the network from a separate copy - would be wrong again in the other direction.
LOCAL_TXT = ("Beyond the national table, and reported apart from it: OpenStreetMap's {classes} "
             "network - {km:,.0f} km on {roads:,} named roads, "
             "sampled every {step} km into {points:,} points, the same step as the national "
             "network. Its terrain is the SAME nine SRTM fields at the same radii, and its level "
             "is decided by the SAME function, so a provincial road and a national highway are "
             "never rated by two different standards. Its names come from OpenStreetMap, not from "
             "NHA, which is why they are never added into the national total. Everything below "
             "tertiary level - residential, service and track, the great majority of the 613,023 "
             "km - stays drawn and counted but is NOT rated, because NCOP has no terrain sampled "
             "at those points and a 25 km forecast cell says nothing different about them than "
             "about the road they hang off.")


def _listed(items):
    """'trunk, primary, secondary and tertiary' - an operator's list, not a Python one."""
    items = [str(x) for x in items]
    return items[0] if len(items) < 2 else ", ".join(items[:-1]) + " and " + items[-1]


def _local_info():
    try:
        from . import osm_road_points as orp
        return orp.info()
    except Exception:                        # noqa: BLE001
        return {"ready": False}


# Said only by the lanes that HAVE standing ground, because only they can show the two figures
# disagreeing. Added 1 January 2027: until then the card printed the day and drew the ground, so
# a district with hundreds of kilometres on sliding ground read "0 km" beside a map covered in it.
TWO_FIGURES = (
    "Two different questions, answered separately and never added together. \"On ground that "
    "slides\" (or \"on snow-slide release ground\") is the STANDING susceptibility of the road "
    "itself: the ground class at each 500 m point, which reads the same in a dry week as in a wet "
    "one, and which is what the shaded overlay on the map draws. \"Susceptible this day\" is this "
    "forecast day acting on that ground. A day below the rain or new-snow threshold therefore "
    "reads zero for the day while the ground figure stands, and BOTH are correct - that zero is "
    "a statement about the weather, not about the road. The ground figure is this lane's own "
    "ground: the landslide lane counts ground that slides and the snow-slide lane counts release "
    "ground, which are different ground and are never substituted for one another.")


def _method(hazard):
    if hazard == "flood":
        return dict(RIVER_METHOD)
    m = dict(LANDSLIDE_METHOD if hazard == "landslide"
             else FOG_METHOD if hazard == "fog" else METHOD)
    if LANES.get(hazard, {}).get("ground"):
        m["two_figures"] = TWO_FIGURES
    i = _local_info()
    if i.get("ready") and i.get("total_km"):
        cls = [c for c in (i.get("classes") or []) if c]
        m["network"] = m["network"] + " " + LOCAL_TXT.format(
            classes=_listed(cls) if cls else "through-traffic",
            km=i["total_km"], roads=i.get("roads") or 0,
            step=i.get("step_km") or dr.ROAD_STEP_KM, points=i.get("points") or 0)
    return m


LIMITS = ("A screening assessment, not an observation. NCOP carries no live road-closure feed, "
          "so every class here is what the forecast implies for a road, never a reported "
          "closure - a road crossing a susceptible stretch is not a closed road. The snow-slide "
          "layer screens for release ground carrying a critical new-snow load; NCOP holds no "
          "record of past avalanche paths to validate it against, so it says where to look "
          "first and never that an avalanche will run. Snow is read at the road point from a "
          "25 km forecast cell, which cannot resolve one valley from the next.")
LANDSLIDE_LIMITS = (
    "A screening assessment, not an observation. NCOP carries no live road-closure feed and no "
    "landslide-scar inventory for most of Pakistan, so this says where rain is falling on ground "
    "that slides - never that a slope has failed or that a road is cut. The intensity-duration "
    "thresholds are transferred from the Nepal Himalaya and from global compilations; no Pakistani "
    "threshold has been published, and a transferred threshold is the weakest link in this chain. "
    "Rain is read at the road point from a 25 km forecast cell, which cannot resolve the "
    "cloudburst that triggers most Himalayan slides. The zone shows the ground and the rain on it; "
    "it does not show runout, so a road below a susceptible slope can be hit while sitting in a "
    "cell rated gentle itself.")
FOG_LIMITS = (
    "A forecast of conditions that favour fog, not a visibility measurement and not a closure. "
    "Where a PMD or airport station is actually measuring visibility, the board's fog lane leads "
    "with that instead, and it should be trusted over this overlay. The index is computed on a "
    "25 km cell, so the overlay is ten fine cells wide per real value and cannot pick out the one "
    "canal bank or river crossing where fog sits thickest - which is exactly where motorway "
    "pile-ups happen. It is not computed at all where the ground rises above the 850 hPa level, so "
    "mountain districts read as no fog when the honest answer is no figure; the share of each "
    "district low enough to be assessed is published beside it. Smoke, haze and dust are excluded "
    "and belong to the air hazard.")


# Water and ice get their own, because the generic text above is written about snow and reading
# "the snow-slide layer screens for release ground" under a rain card would be nonsense.
WATER_LIMITS = (
    "A screening assessment, not an observation. NCOP carries no live road-closure feed, so every "
    "class here is what a day's forecast rain implies for a road, never a reported closure. The "
    "classes are rain IN A DAY read at the road point from a 25 km forecast cell, which cannot "
    "resolve the cloudburst that actually cuts a road; the two heaviest classes are applied only "
    "where the stretch itself is steep, because water that runs off a hillside onto a road is a "
    "different thing from water that stands on a plain. Whether it ponds at all depends on "
    "culverts, camber and drainage, none of which OpenStreetMap records and none of which NCOP "
    "models - so a flat stretch may flood where this says it will not.")
ICE_LIMITS = (
    "A screening assessment, not an observation. NCOP carries no live road-closure feed. The "
    "classes are the FORM the precipitation is forecast to reach the ground as - wet, slushy, "
    "snow, or the freezing-rain glaze that is the most slippery case of all - read at the road "
    "point from a 25 km forecast cell. The decisive thing it does not know is the ROAD SURFACE "
    "temperature: a glaze forms when rain lands on a surface below freezing, and NCOP models air "
    "temperature, not pavement, which holds the day's warmth after the air has dropped and loses "
    "it first on a bridge deck. This therefore reads EARLY on bridges and high shaded stretches "
    "and late on a road that has been in the sun, and high sections are flagged first for that "
    "reason.")


def _limits(hazard):
    if hazard == "flood":
        return RIVER_LIMITS
    if hazard == "landslide":
        return LANDSLIDE_LIMITS
    if hazard == "fog":
        return FOG_LIMITS
    if hazard == "rain":
        return WATER_LIMITS
    if hazard == "cold":
        return ICE_LIMITS
    return LIMITS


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
    "OpenStreetMap contributors (Geofabrik Pakistan extract) - the full vehicle road network, "
    "613,023 km, under ODbL; the same data the sidebar's Road Network & Surface layer draws.",
]
FOG_CITES = [
    "Air Weather Service / US Air Force: the Fog Stability Index, "
    "FSI = 4*T_sfc - 2*(T_850 + Td_sfc) + W_850, with classes under 31 high and 31-55 moderate.",
    "WMO International Cloud Atlas / Manual on Codes: visibility under 1 km is fog, 1-5 km mist.",
    "Syed F.S., Kornich H. & Tjernstrom M. (2012) On the fog variability over south Asia, "
    "Climate Dynamics 39: 2993-3005 - the Indo-Gangetic winter fog season and its persistence.",
]
