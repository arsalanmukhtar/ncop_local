# project/ncop_internal/board_pmd_layers.py
# ---------------------------------------------------------------------------
# The PMD / NWFC sidebar layers as Decision Board sources.
#
# Seven layers sit in the sidebar's PMD group. Two were already on the board
# before this module:
#
#   PMD Weather Stations   decision_board._stations, via pmd_live (SYNOP off the
#                          WMO network, airport METARs, PMD flood AWS)
#   PMD Weather Warnings   decision_board._pmd, the GCOP relay of PMD Monitor's
#                          warning polygons, reduced to a share of each district
#
# The other five are wired up here. What each one is ALLOWED to do was decided by
# measuring the feed on 9 December 2026, not by reading its name, because three of
# the five turned out to carry less than their titles suggest:
#
# 1. City 12-Step Forecast (/api/pmd/city-forecast/, 49 cities)
#    ECMWF IFS 0.25 deg open data - THE SAME MODEL AND THE SAME RUN the board
#    already reads through district_reports. It is therefore NOT a second opinion
#    and must never raise a level or count as model agreement: that would be the
#    board agreeing with itself. Measured over all 490 forecast steps, `vis` and
#    `tcc` are 100% null, so there is no visibility or cloud route here either.
#    What it genuinely adds is temperature corrected from the model's ground
#    height to the city's own height (SRTM, 6.5 deg C per km), 12-hour steps
#    against the board's daily bands, and a NAMED CITY - which is how PMD and the
#    operations room talk about weather. So it contributes locator detail and
#    height-correction notes, and nothing else.
#
# 2. Heatwave Monitoring (/get-heatwave-monitoring/, 40 cities)
#    Open-Meteo, a different provider from ECMWF-direct, GEFS and Meteoblue, so
#    it is a real second opinion on heat. It is a model's `current` temperature
#    though, not a station reading, and its tiers are cut on that one number, so
#    on its own it is capped at Advisory - the same restraint the board puts on
#    NASA LHASA-2 for landslides.
#
# 3. Monsoon Warnings (GCOP /api/pmd/monitor/monsoon/)
#    Province-level PMD warnings. Empty when measured, which in December is what
#    it should be; an empty list cannot be told apart from GCOP failing to reach
#    PMD Monitor, so the row says so rather than implying all clear.
#
# 4. Lightning Strikes, last 1 h (GCOP /api/pmd/monitor/lightning/)
#    OBSERVED strikes. This is the only observation route the storm lane has:
#    everything else about thunderstorms on the board is forecast fuel plus rain.
#    Empty when measured, which the layer's own description calls the normal case.
#    This is PMD's lightning feed, NOT the EFFIS `ecmwf_lightning` raster, which
#    is left strictly alone and reported nowhere.
#
# 5. NWFC Station Observations (/api/pmd/nwfc/observations/, 56 stations)
#    Measured: a STRICT SUBSET of what the board already has. All 56 stations
#    matched a pmd_live station by name, 55 of 55 by coordinate to 2 decimal
#    places, with identical `obs_source` strings. The reason is in the feed's own
#    metadata - weather.gov.pk is behind Cloudflare for this server, so the
#    endpoint is serving NCOP's own SYNOP + METAR fallback, the very data
#    _stations() reads. Letting it raise levels would double-count observations
#    and inflate confidence. So while `fallback` is true it reports itself and
#    raises nothing. If PMD's own NWFC ever answers (`fallback` false) it becomes
#    authoritative, and only its stations that pmd_live does NOT already carry
#    contribute - deduplicated by coordinate.
#
# Cost: two GCOP calls and two local in-process views per board build, each
# behind its own cache; no Earth Engine, no new upstream credentials. The local
# two are called in process so they share the caches the map layers already fill.
# ---------------------------------------------------------------------------

import json
import logging
import math
from datetime import datetime, timedelta, timezone

log = logging.getLogger(__name__)

PKT = timezone(timedelta(hours=5))

# The status-row ids this module can put on the board. Declared rather than left
# implicit so decision_board.HAZARD_SOURCES can name them and a test can check that
# the two never drift apart.
SOURCE_IDS = ("heat_watch", "city_forecast", "pmd_monsoon", "pmd_lightning", "nwfc_obs")

# ---------------------------------------------------------------------- heat
# /get-heatwave-monitoring/ cuts its tiers on the current 2 m temperature.
HEAT_TIER = {"elevated": 1, "high": 2, "severe": 3, "extreme": 4}
HEAT_TIER_C = {"elevated": 36, "high": 40, "severe": 44, "extreme": 48}
HEAT_ALONE_MAX = 2              # Advisory: a provider's model `current`, not a measurement
HEAT_CONF = 0.6

# ------------------------------------------------------------------- lightning
# Observed strikes in the last hour. A thunderstorm standing over a district is
# not a forecast, so it starts at Advisory; a busy hour makes it a Warning. Never
# Severe, because the storm lane is never Severe - what hurts in a Pakistani
# thunderstorm is the rain, wind or hail, each of which has its own lane.
LTNG_ADVISORY = 1               # one strike inside the district
LTNG_WARNING = 10               # strikes in the hour
LTNG_CONF = 0.9

# -------------------------------------------------------------------- monsoon
MONSOON_LEVEL = {"blue": 1, "yellow": 2, "advisory": 2, "watch": 1,
                 "orange": 3, "warning": 3, "red": 4, "severe": 4, "high": 3, "low": 1, "moderate": 2}
MONSOON_CONF = 0.8

# --------------------------------------------------------------------- cities
# Fog is in here for humidity, not visibility: the city feed carries no visibility at all
# (measured 100% null), but relative humidity is the precondition the fog lane is built on -
# NCOP's own Fog Stability Index is gated at 94% RH - and in a Pakistani December fog is the
# hazard the board actually has readings for. The note says humidity, and claims nothing more.
CITY_HAZ = {"cold", "heat", "rain", "wind", "snow", "fog"}
# Worth telling the room about: the model's ground height and the city's differ by
# this much or more, so the raw grid value is off by ~1.6 deg C or worse.
HEIGHT_NOTE_M = 250
# A reading taken at a station is not improved by a model's opinion of the same place, and
# putting the two side by side reads as a contradiction: a measured visibility under 100 m
# next to "46% humidity" makes the measurement look wrong. Observed entries are left alone.
OBSERVED_SRC = ("observed", "measured")
# Fog forms overnight, and the board's own fog readings are quoted at dawn. The 12-hour step
# LABELLED 20:00 is the one that runs 20:00 -> 08:00, so it is the step that covers dawn;
# the 08:00 step is the following daytime. Taking the day's highest humidity instead would
# quote the afternoon against a dawn reading.
FOG_STEP = "20:00"


def _f(v):
    """Finite float or None - these feeds carry nulls, strings and the odd NaN."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _note(e, txt):
    e["note"] = f"{e['note']} · {txt}" if e.get("note") else txt


def _day_of(ft, today):
    """Day offset of a 'YYYY-MM-DD HH:MM' PKT stamp, or None if unparseable."""
    try:
        d = datetime.strptime(str(ft)[:10], "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return None
    return (d - today).days


def _row(sid, label, state, detail, as_of=None):
    return {"id": sid, "label": label, "state": state, "as_of": as_of, "detail": detail}


# =========================================================================== 1
# Which provider actually answered the heat watch. Open-Meteo's free allowance is a daily one, and
# when it is spent the view answers from MET Norway or from NCOP's own ECMWF IFS instead - so the
# board must name the source it really got rather than the one it asked, and must never present a
# model forecast as a current observation.
HEAT_SOURCES = {"open_meteo": ("Open-Meteo", "Heat watch (Open-Meteo cities)"),
                "met_no": ("MET Norway", "Heat watch (MET Norway cities, fallback)"),
                "ecmwf_ifs": ("ECMWF IFS", "Heat watch (ECMWF IFS cities, fallback)")}


def heat_watch(entries, status, locate, fetch):
    """City heat tiers: a second opinion on heat, Advisory at most alone.

    Normally Open-Meteo. When its free daily allowance is spent the same view answers from MET
    Norway (independent, keyless, CC BY) or from NCOP's own ECMWF IFS city forecast, and this
    reports whichever one it actually received.
    """
    try:
        fc = fetch("heatwave")
    except Exception as e:
        status.append(_row("heat_watch", "Heat watch (cities)", "unavailable",
                           f"{type(e).__name__}: {str(e)[:110]}"))
        return
    feats = (fc or {}).get("features") or []
    who, label = HEAT_SOURCES.get((fc or {}).get("source") or "open_meteo",
                                  ("Open-Meteo", "Heat watch (Open-Meteo cities)"))
    fallback_note = (fc or {}).get("note") or ""
    tiers, raised, newest = {}, 0, None
    for f in feats:
        p = f.get("properties") or {}
        tier = str(p.get("alert_level") or "").strip().lower()
        tiers[tier or "?"] = tiers.get(tier or "?", 0) + 1
        if p.get("updated"):
            newest = max(newest or str(p["updated"]), str(p["updated"]))
        lvl = HEAT_TIER.get(tier)
        if not lvl:
            continue
        coords = (f.get("geometry") or {}).get("coordinates") or []
        i = locate(coords[0], coords[1]) if len(coords) >= 2 else None
        if i is None:
            continue
        t, app = _f(p.get("temperature")), _f(p.get("apparent_temperature"))
        feels = f", feels like {app:.0f} °C" if app is not None else ""
        tmax = _f(p.get("temp_max"))
        peak = f", day's high {tmax:.0f} °C" if tmax is not None else ""
        capped = min(lvl, HEAT_ALONE_MAX)
        entries.append((i, {
            "h": "heat", "lvl": capped, "day": 0,
            "v": (f"{t:.0f} °C at {p.get('name')}{feels}{peak} — {who} puts this at "
                  f"{tier} (its tier starts at {HEAT_TIER_C.get(tier)} °C)" if t is not None
                  else f"{who} puts {p.get('name')} at {tier}"),
            "src": f"{who} city heat watch", "conf": HEAT_CONF, "people": None,
            "note": (f"a second opinion from a different provider, held at {('', 'Watch', 'Advisory')[capped]} "
                     f"on its own because it reads one model's current temperature, not a station")
                    if lvl > capped else None}))
        raised += 1
    worst = max([HEAT_TIER.get(t, 0) for t in tiers], default=0)
    spread = ", ".join(f"{n} {t}" for t, n in sorted(tiers.items(), key=lambda kv: -kv[1]))
    status.append(_row("heat_watch", label,
                       "ok" if feats else "unavailable",
                       (f"{len(feats)} cities: {spread}"
                        + (f"; {raised} district(s) given a heat level" if raised
                           else "; nothing above Normal, so no heat level from this source")
                        + (f". {fallback_note}" if fallback_note else ""))
                       if feats else "no cities returned",
                       newest))
    return worst


# =========================================================================== 2
def cities(entries, status, locate, fetch):
    """ECMWF city forecast: named-city detail and height-correction notes. Never a level.

    Same model and same run as the board's own ECMWF district reports, so a level from
    here would be the board agreeing with itself. It attaches detail to entries that
    already exist and reports what it saw.
    """
    try:
        fc = fetch("city")
    except Exception as e:
        status.append(_row("city_forecast", "ECMWF city forecast (12-hour steps)", "unavailable",
                           f"{type(e).__name__}: {str(e)[:110]}"))
        return
    feats = (fc or {}).get("features") or []
    today = datetime.now(PKT).date()
    # district -> day -> {"hot":(c,name), "cold":(c,name), "wet":(mm,name), "gust":(kmh,name)}
    best, steps, lifted = {}, 0, []
    for f in feats:
        p = f.get("properties") or {}
        coords = (f.get("geometry") or {}).get("coordinates") or []
        i = locate(coords[0], coords[1]) if len(coords) >= 2 else None
        if i is None:
            continue
        name = p.get("name") or "?"
        gap = None
        hz, mz = _f(p.get("elevation_m")), _f(p.get("model_elevation_m"))
        if hz is not None and mz is not None and abs(hz - mz) >= HEIGHT_NOTE_M:
            gap = (name, hz - mz, (hz - mz) * 6.5 / 1000.0)
            lifted.append(gap)
        raw = p.get("fc")
        try:
            fsteps = json.loads(raw) if isinstance(raw, str) else (raw or [])
        except ValueError:
            fsteps = []
        for s in fsteps:
            steps += 1
            day = _day_of(s.get("ft"), today)
            if day is None or day < 0:
                continue
            slot = best.setdefault(i, {}).setdefault(day, {})
            overnight = str(s.get("ft") or "").endswith(FOG_STEP)
            for key, val, better in (("hot", _f(s.get("tmax")), max),
                                     ("cold", _f(s.get("tmin")), min),
                                     ("wet", _f(s.get("pre")), max),
                                     ("gust", (_f(s.get("gust")) or 0) * 3.6, max),
                                     # Humidity only from the step that covers dawn.
                                     ("damp", _f(s.get("rhu")) if overnight else None, max)):
                if val is None:
                    continue
                cur = slot.get(key)
                if cur is None or better(val, cur[0]) == val:
                    slot[key] = (val, name, s.get("ft"), gap)
    # Attach to hazards the board already found. Nothing is created here.
    pick = {"heat": "hot", "cold": "cold", "rain": "wet", "snow": "wet", "wind": "gust",
            "fog": "damp"}
    unit = {"hot": "°C", "cold": "°C", "wet": "mm", "gust": "km/h", "damp": "% humidity"}
    # Temperature to one decimal: the board's own bands are whole degrees, but two
    # different days can both round to "21", which would read as a copy-paste error.
    dp = {"hot": 1, "cold": 1, "wet": 0, "gust": 0, "damp": 0}
    touched = 0
    for i, e in entries:
        if e.get("h") not in CITY_HAZ or e.get("day") is None:
            continue
        if "ECMWF puts" in (e.get("note") or ""):
            continue                      # already annotated: never say it twice
        if any(w in str(e.get("src") or "").lower() for w in OBSERVED_SRC):
            continue                      # a measurement is not corrected by a forecast
        got = (best.get(i) or {}).get(e["day"], {}).get(pick[e["h"]])
        if not got:
            continue
        val, name, ft, gap = got
        what = pick[e["h"]]
        when = str(ft)[11:16] if ft and len(str(ft)) >= 16 else None
        # The height correction is a TEMPERATURE correction (6.5 °C per km); claiming it
        # for a rainfall or a gust would be wrong.
        how = ", corrected to the city's height" if what in ("hot", "cold") else ""
        span = ("overnight into dawn" if what == "damp"
                else f"in the step to {when} PKT" if when else "")
        _note(e, f"ECMWF puts {name} at {val:.{dp[what]}f} {unit[what]}"
                 + (f" {span}" if span else "")
                 + f" (same run as above{how})")
        if gap and e["h"] in ("cold", "heat"):
            cname, dz, dt = gap
            # dz < 0: the city sits BELOW the model's ground, so the raw grid runs too cold.
            sense = "too warm" if dz > 0 else "too cold"
            _note(e, f"{cname} sits {abs(dz):.0f} m {'above' if dz > 0 else 'below'} the model's "
                     f"ground, so the plain grid reads about {abs(dt):.1f} °C {sense} here")
        touched += 1
    run = (fc or {}).get("run")
    status.append(_row("city_forecast", "ECMWF city forecast (12-hour steps)",
                       "ok" if feats else "unavailable",
                       (f"{len(feats)} cities, {steps} 12-hour steps from the {str(run)[:16] or '?'} run; "
                        f"detail added to {touched} hazard reading(s); {len(lifted)} city(ies) more than "
                        f"{HEIGHT_NOTE_M} m off the model's ground height. Same ECMWF run as the district "
                        f"reports, so it sharpens them and never raises a level of its own")
                       if feats else "no cities returned",
                       run))


# =========================================================================== 3
def monsoon(entries, status, inbox, locate, provinces, fetch):
    """PMD monsoon warnings, province level. Silent out of season, and says so."""
    try:
        fc = fetch("monsoon")
    except Exception as e:
        status.append(_row("pmd_monsoon", "PMD monsoon warnings", "unavailable",
                           f"{type(e).__name__}: {str(e)[:110]}"))
        return
    feats = (fc or {}).get("features") or []
    if not feats:
        status.append(_row("pmd_monsoon", "PMD monsoon warnings", "check",
                           "PMD lists no monsoon warnings in force. Out of the monsoon months this is "
                           "expected, but an empty list also cannot be told apart from GCOP failing to "
                           "reach PMD Monitor, so check PMD directly before reading it as all clear"))
        return
    unknown, n = 0, 0
    worst = 0
    for f in feats:
        p = f.get("properties") or {}
        raw = str(p.get("level") or p.get("alert_level") or p.get("severity") or "").strip().lower()
        lvl = MONSOON_LEVEL.get(raw)
        if not lvl:
            unknown += 1
            continue
        worst = max(worst, lvl)
        mm = _f(p.get("rainfall_24h") if p.get("rainfall_24h") is not None else p.get("rain_24h"))
        fcast = str(p.get("forecast") or p.get("message") or "").strip()
        prov = str(p.get("province") or p.get("region") or "").strip()
        coords = (f.get("geometry") or {}).get("coordinates") or []
        where = [locate(coords[0], coords[1])] if len(coords) == 2 and _f(coords[0]) is not None else []
        if not where or where == [None]:
            where = provinces(prov)
        said = f"{mm:.0f} mm in 24 h" if mm is not None else None
        bits = " · ".join(x for x in (said, fcast[:120] or None) if x)
        for i in where:
            if i is None:
                continue
            entries.append((i, {"h": "rain", "lvl": lvl, "day": 0,
                                "v": f"PMD monsoon {raw} warning for {prov or 'the area'}"
                                     + (f" — {bits}" if bits else ""),
                                "src": "PMD Monitor monsoon warnings (via GCOP)",
                                "conf": MONSOON_CONF, "people": None}))
            n += 1
    status.append(_row("pmd_monsoon", "PMD monsoon warnings", "ok" if n else "check",
                       f"{len(feats)} monsoon warning(s) in force, applied to {n} district(s)"
                       + (f"; {unknown} with a level this board does not recognise, left out" if unknown else "")))
    if worst:
        inbox.append({"t": None, "src": "PMD", "lvl": worst,
                      "title": "PMD monsoon warnings in force",
                      "where": f"{n} district(s)"})


# =========================================================================== 4
def lightning(entries, status, inbox, locate, fetch):
    """Observed strikes in the last hour - the storm lane's only measurement."""
    try:
        fc = fetch("lightning")
    except Exception as e:
        status.append(_row("pmd_lightning", "Lightning strikes (observed, last hour)", "unavailable",
                           f"{type(e).__name__}: {str(e)[:110]}"))
        return
    feats = (fc or {}).get("features") or []
    hours = (fc or {}).get("window_hours") or 1
    if not feats:
        status.append(_row("pmd_lightning", "Lightning strikes (observed, last hour)", "ok",
                           f"no strikes reported in the last {hours} hour(s). For most hours of most "
                           f"days this is the true answer, so it is not treated as a failure"))
        return
    per = {}
    for f in feats:
        coords = (f.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            continue
        i = locate(coords[0], coords[1])
        if i is not None:
            per[i] = per.get(i, 0) + 1
    for i, k in per.items():
        lvl = 3 if k >= LTNG_WARNING else 2
        entries.append((i, {"h": "storm", "lvl": lvl, "day": 0,
                            "v": f"{k} lightning strike(s) detected in the last {hours} hour(s) "
                                 f"(observed, not forecast)",
                            "src": "PMD lightning detection (via GCOP)", "conf": LTNG_CONF,
                            "people": None,
                            "note": "a thunderstorm standing over the district now; the rain, wind "
                                    "and hail it brings are each on their own lane"}))
    status.append(_row("pmd_lightning", "Lightning strikes (observed, last hour)", "ok",
                       f"{len(feats)} strike(s) in the last {hours} hour(s) over {len(per)} district(s)"))
    if per:
        inbox.append({"t": None, "src": "PMD", "lvl": max(3 if k >= LTNG_WARNING else 2 for k in per.values()),
                      "title": "Lightning detected", "where": f"{len(per)} district(s), {len(feats)} strike(s)"})


# =========================================================================== 5
def nwfc(entries, status, locate, fetch, known):
    """NWFC station observations.

    While PMD's own site is unreachable this endpoint serves NCOP's SYNOP + METAR
    fallback - measured as a strict subset of the station lane - so it raises nothing
    and says why. If PMD answers for itself, only stations the station lane does not
    already carry contribute.
    """
    try:
        fc = fetch("nwfc")
    except Exception as e:
        status.append(_row("nwfc_obs", "NWFC station observations (PMD)", "unavailable",
                           f"{type(e).__name__}: {str(e)[:110]}"))
        return
    feats = (fc or {}).get("features") or []
    fallback = bool((fc or {}).get("fallback"))
    as_of = (fc or {}).get("fetched_at")
    if fallback:
        status.append(_row("nwfc_obs", "NWFC station observations (PMD)", "check",
                           f"{len(feats)} stations, but PMD's own NWFC is unreachable from this server, "
                           f"so this is NCOP's SYNOP and METAR fallback - the same readings the station "
                           f"row above already uses. It is shown for the map and deliberately raises no "
                           f"level here, because counting it twice would inflate confidence",
                           as_of))
        return
    if not known:
        # Without the station lane's own coordinates there is no way to tell a genuinely new
        # PMD station from one already counted, and the measured overlap is total. Adding
        # blind would double-count observations and inflate confidence, so it adds nothing.
        status.append(_row("nwfc_obs", "NWFC station observations (PMD)", "check",
                           f"{len(feats)} stations from PMD's own NWFC, but the station row has not "
                           f"reported its own stations yet, so there is no way to tell which of these "
                           f"are already counted. Nothing is added rather than risk counting a "
                           f"reading twice", as_of))
        return
    added, dup = 0, 0
    for f in feats:
        p = f.get("properties") or {}
        coords = (f.get("geometry") or {}).get("coordinates") or []
        if len(coords) < 2:
            continue
        lon, lat = _f(coords[0]), _f(coords[1])
        if lon is None or lat is None:
            continue
        if (round(lon, 2), round(lat, 2)) in known:
            dup += 1
            continue
        i = locate(lon, lat)
        mm = _f(p.get("rain_24h"))
        if i is None or mm is None:
            continue
        from . import district_reports as dr
        import numpy as np
        lvl = int(np.searchsorted(dr.RAIN["bounds"], mm, side="right"))
        if not lvl:
            continue
        entries.append((i, {"h": "rain", "lvl": lvl, "day": 0,
                            "v": f"{mm:.0f} mm rain in 24 h at {p.get('name')} (PMD NWFC, measured)",
                            "src": "PMD NWFC station (observed)", "conf": 0.95, "people": None}))
        added += 1
    status.append(_row("nwfc_obs", "NWFC station observations (PMD)", "ok",
                       f"{len(feats)} stations from PMD's own NWFC; {added} district rain reading(s) added, "
                       f"{dup} station(s) skipped as already counted in the station row above", as_of))
