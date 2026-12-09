# project/ncop_internal/board_glacier_lakes.py
# ---------------------------------------------------------------------------
# The glacier-lake inventory as a GLOF monitoring-gap check.
#
# The board already reads PMD's glacier-lake GAUGES live (decision_board._glof,
# via pmd_params). Its own published limit says the thing this module answers:
#
#     "One gauge speaks for one valley: a lake can burst above a gauge that
#      never sees it coming."
#
# Until now nothing on the board knew WHERE the lakes are, so it could not say
# which valleys those are. The sidebar's Glacier Lake Inventory layer does: a
# static 2018-21 satellite survey, served by GCOP from PMD Monitor's GeoServer
# (binghu18-21).
#
# WHAT THIS IS ALLOWED TO DO, AND WHY IT IS SO LITTLE
#
# It raises no hazard level, ever, for two independent reasons.
#
# 1. It is a survey from 2018-21, not a forecast. A lake that existed in 2020
#    is not a flood in 2026, and glacial lakes grow, drain and appear between
#    surveys. Putting a 2020 lake on a 0-4 ladder of the coming week would be
#    dressing a map up as a warning.
#
# 2. The feed is TRUNCATED. Measured on 9 December 2026 it returns exactly 5000
#    features and ignores `limit`, `count`, `maxFeatures` and even `bbox`, so
#    there is no way to ask for the rest. Worse, 2763 of those 5000 lakes sit
#    outside Pakistan altogether - Nepal, Tibet, Bhutan and the Hengduan Shan -
#    so more than half the cap is spent on lakes no Pakistani district lies
#    below. Every count here is therefore a LOWER BOUND of unknown slack, and it
#    is reported with "at least" in front of it. A count that is quietly wrong
#    is worse than no count.
#
# What survives both limits is the one thing truncation cannot break: a district
# that this partial inventory already shows holding lakes, with no gauge in it,
# is a real monitoring gap. More data could only lengthen that list, never
# shorten it. That is a statement about NCOP's own coverage rather than about
# the weather, so it belongs beside the gauges and not on the hazard ladder.
#
# GAUGE POSITIONS COME FROM THE SAME NETWORK THE BOARD RAISES GLOF LEVELS FROM
#
# Positions arrive from decision_board._gauge_positions(), which reads the live
# Parameters API - the 251 gauges `_glof` itself raises levels from, every one
# with coordinates, every one placing inside a Pakistani district. That caller
# documents why GCOP's glof-obs relay is only a fallback and never a union.
#
# A gap list is only ever as good as those positions, which is why the row and
# the note both say "no gauge WE KNOW OF" rather than "no gauge". The earlier
# wording was measurably too strong: reading the 185-station relay alone, this
# row told the room no gauge stood in Ghizer while the board was simultaneously
# showing a GLOF Warning there, raised by one of the 18 gauges that do.
#
# Alert labels are ignored whichever feed arrives. The relay's are frozen (147
# stale "WARNING"s with no reading behind them) and the live ones are `_glof`'s
# business, not this row's. This row is read for WHERE a gauge stands.
#
# A position seen twice is counted once, rounded to GAUGE_DEDUPE_DP decimal
# places (~110 m). That is not about feeds overlapping - it is about sites: the
# Sosat site alone carries three sensors within 59 m of each other, and three
# sensors on one bank is one place a lake can be watched from, not three. It
# takes the live list from 251 features to 248 positions.
# ---------------------------------------------------------------------------

import logging
import math

log = logging.getLogger(__name__)

# A lake this big is worth naming in the text: at 1 km2 a sudden release is a
# valley-scale event rather than a nullah rising.
BIG_LAKE_KM2 = 1.0
# Districts the board does not act on, so they are never counted or listed.
SKIP_PROVINCE_PREFIX = "indian illegally"
GAUGE_DEDUPE_DP = 3     # ~110 m: several sensors on one bank are one gauge position


def _centroid(geom):
    """Mean vertex of a (Multi)Polygon. These lakes are small and nearly convex, so the
    vertex mean is within a few tens of metres of the true centroid - far inside the
    district raster's own cell, which is what the point is used for."""
    if not geom:
        return None
    t, co = geom.get("type"), geom.get("coordinates")
    if not co:
        return None
    if t == "Point":
        return (co[0], co[1]) if len(co) >= 2 else None
    rings = []
    if t == "MultiPolygon":
        for poly in co:
            rings.extend(poly)
    elif t == "Polygon":
        rings = co
    else:
        return None
    sx = sy = 0.0
    n = 0
    for ring in rings:
        # A GeoJSON ring repeats its first vertex to close itself; counting that twice
        # pulls the mean towards that corner, which for a small lake is tens of metres.
        pts = ring[:-1] if len(ring) > 2 and ring[0] == ring[-1] else ring
        for pt in pts:
            if len(pt) >= 2:
                sx += pt[0]
                sy += pt[1]
                n += 1
    return (sx / n, sy / n) if n else None


def _f(v):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def summarise(lakes_fc, gauges_fc, locate, province_of):
    """Per-district lake totals and the districts with lakes but no gauge.

    `gauges_fc` may be one FeatureCollection or a list of them; positions repeated
    across feeds are counted once.

    Returns (by_district, summary). Nothing in here is a hazard level.
    """
    by = {}
    placed = outside = skipped = 0
    for f in (lakes_fc or {}).get("features") or []:
        c = _centroid(f.get("geometry"))
        if not c:
            continue
        i = locate(c[0], c[1])
        if i is None:
            outside += 1                       # Nepal, Tibet, Bhutan - over half the feed
            continue
        # The grid stores provinces with underscores ("Indian_Illegally_Occupied_..."), so the
        # name has to be normalised the same way build() does before it can be matched.
        if str(province_of(i) or "").replace("_", " ").strip().lower().startswith(SKIP_PROVINCE_PREFIX):
            skipped += 1
            continue
        p = f.get("properties") or {}
        area, elev = _f(p.get("area_km2")), _f(p.get("elevation_m"))
        d = by.setdefault(i, {"lakes": 0, "area_km2": 0.0, "biggest_km2": 0.0,
                              "highest_m": None, "gauges": 0, "big": 0})
        d["lakes"] += 1
        placed += 1
        if area is not None:
            d["area_km2"] += area
            d["biggest_km2"] = max(d["biggest_km2"], area)
            if area >= BIG_LAKE_KM2:
                d["big"] += 1
        if elev is not None:
            d["highest_m"] = elev if d["highest_m"] is None else max(d["highest_m"], elev)

    n_gauge = 0
    feeds = gauges_fc if isinstance(gauges_fc, (list, tuple)) else [gauges_fc]
    seen = set()
    for fc in feeds:
        for f in (fc or {}).get("features") or []:
            co = ((f.get("geometry") or {}).get("coordinates")) or []
            if len(co) < 2:
                continue
            lon, lat = _f(co[0]), _f(co[1])
            if lon is None or lat is None:
                continue
            # Before locate(), which is a scan of the district raster: the same gauge in
            # a second feed must neither be counted twice nor paid for twice.
            key = (round(lon, GAUGE_DEDUPE_DP), round(lat, GAUGE_DEDUPE_DP))
            if key in seen:
                continue
            seen.add(key)
            i = locate(lon, lat)
            if i is None:
                continue
            if str(province_of(i) or "").replace("_", " ").strip().lower().startswith(SKIP_PROVINCE_PREFIX):
                continue
            n_gauge += 1
            if i in by:
                by[i]["gauges"] += 1
            else:
                # A gauge in a district this partial inventory shows no lake in. Recorded so
                # the row can say so rather than looking like the gauge does not exist.
                by.setdefault(i, {"lakes": 0, "area_km2": 0.0, "biggest_km2": 0.0,
                                  "highest_m": None, "gauges": 0, "big": 0})["gauges"] += 1

    blind = sorted((i for i, d in by.items() if d["lakes"] and not d["gauges"]),
                   key=lambda i: -by[i]["lakes"])
    summary = {
        "feed_lakes": len((lakes_fc or {}).get("features") or []),
        "placed": placed, "outside_pakistan": outside, "skipped_not_ours": skipped,
        "districts_with_lakes": sum(1 for d in by.values() if d["lakes"]),
        "gauges": n_gauge,
        "blind": blind,
        "blind_lakes": sum(by[i]["lakes"] for i in blind),
        "truncated": len((lakes_fc or {}).get("features") or []) >= 5000,
    }
    return by, summary


def row(summary, by, name_of):
    """The board's status row. State is never 'ok': the feed is knowingly incomplete."""
    s = summary
    if not s["placed"]:
        return {"id": "glacier_lakes", "label": "Glacier lake inventory (2018-21 survey)",
                "state": "unavailable", "as_of": None,
                "detail": "the inventory returned no lake inside any Pakistani district"}
    worst = ", ".join(f"{name_of(i)} ({by[i]['lakes']})" for i in s["blind"][:5])
    cap = ("; the feed stops at exactly 5000 lakes and ignores every paging and bounding-box "
           f"parameter, and {s['outside_pakistan']} of them lie outside Pakistan, so these counts "
           "are lower bounds") if s["truncated"] else ""
    return {
        "id": "glacier_lakes", "label": "Glacier lake inventory (2018-21 survey)",
        # Deliberately 'check': a survey this old and this truncated should never read as
        # a healthy live source, and the gap it reports is something to act on.
        "state": "check", "as_of": None,
        "detail": (f"at least {s['placed']} glacial lakes across {s['districts_with_lakes']} districts, "
                   f"against {s['gauges']} known PMD gauge positions. {len(s['blind'])} district(s) "
                   f"hold lakes with no gauge we know of ({s['blind_lakes']} lakes): {worst}"
                   f"{'...' if len(s['blind']) > 5 else ''}. Raises no level - it is a 2018-21 survey, "
                   f"not a forecast{cap}"),
    }


def annotate(entries, by, name_of):
    """Add the lake count behind a GLOF reading the board has already made.

    Only annotates: a static survey must not create or change a level.
    """
    n = 0
    for i, e in entries:
        if e.get("h") != "glof" or i not in by or not by[i]["lakes"]:
            continue
        if "glacial lakes above" in (e.get("note") or ""):
            continue
        d = by[i]
        big = (f", {d['big']} of them over {BIG_LAKE_KM2:g} km²" if d["big"]
               else f", the largest {d['biggest_km2']:.2f} km²")
        where = f" up to {d['highest_m']:.0f} m" if d["highest_m"] is not None else ""
        # "no gauge we know of" rather than "no gauge": the claim is only as good as the
        # two position feeds, and the board must never tell the room a district is
        # unwatched more firmly than the data behind that sentence allows.
        gauges = (f"{d['gauges']} PMD gauge(s) stand in this district" if d["gauges"]
                  else "NO PMD gauge we know of stands in this district")
        e["note"] = ((e["note"] + " · ") if e.get("note") else "") + (
            f"at least {d['lakes']} glacial lakes above {name_of(i)}{where}{big} "
            f"(2018-21 survey, count is a lower bound); {gauges}")
        n += 1
    return n
