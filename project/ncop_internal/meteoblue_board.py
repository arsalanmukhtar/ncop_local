"""
Meteoblue as a Decision Board source: district levels read out of map tiles.

The problem
-----------
Meteoblue's Maps API serves **no numbers**. Its OpenAPI reference documents exactly two
tile endpoints - styled PNG/WebP rasters and protobuf vector geometry - and no JSON,
point or value endpoint of any kind. Every other model on the board (ECMWF, GEFS, GDPS,
PMD WRF) is read from gridded numeric data, so there was nothing obvious to compare.

The approach
------------
Make the colour ramp the encoding. A raster tile's style is given **by us** in the
request: `contourSteps~<step>~<colour>~<step>~<colour>...`. So we ask for the exact
bands the board already uses - NCOP's own rain, snow, CAPE and gust thresholds - and
paint band *k* as `rgb(60k, 0, 0)`. Decoding is then `k = round(R / 60)`: not a guess at
what a colour meant, but a value we defined on the way in. Verified against the live API
on 4 Dec 2026: the tile came back with exactly three flat colours, (0,0,0), (60,0,0) and
(120,0,0), no blending and no anti-aliasing at the band edges.

This gives a *band*, never a number, and the module never pretends otherwise: a district
mean is reported as None, because the API did not send one.

The cost
--------
**Pakistan fits in two tiles at zoom 4** (x=10 and x=11, y=6), each pixel about 10 km -
the same order as ECMWF's 25 km grid, so nothing useful is lost at district level. Two
tiles is 400 credits per variable per day at Meteoblue's 200 credits a request.

The budget is therefore spent where it buys the most, and the plan is explicit rather
than incidental:

- **Rain, all 7 days** (14 calls). It joins the existing rain consensus, which is the one
  hazard the board already cross-checks across models.
- **CAPE and helicity, 3 days** (12 calls). Storms are a short-range phenomenon and the
  board's own thunderstorm rule only looks at the current day anyway.
- **Snow and AQI, 3 days** (12 calls).

38 calls, 7,600 credits, once per model run. A second board build inside the same run
costs nothing: `meteoblue.tile_bytes` caches each tile against the run's `lastUpdate`,
so tiles are re-read from disk until Meteoblue itself publishes a new run.

Why helicity matters, and how far it can be trusted
---------------------------------------------------
The board's thunderstorm rule is deliberately capped at Warning because CAPE alone is
fuel, not a forecast: whether a storm organises depends on wind shear, which none of
NCOP's other open feeds publish. Meteoblue serves helicity (code 190, m2/s2), so the
board can ask the question for the first time.

It can only be answered one way round, though. A raster tile is one day, so the only
helicity available is a daily aggregate - the day's maximum. Measured over Pakistan on
4 Dec 2026, a day with almost no instability anywhere (162 of 163 districts in the lowest
CAPE band), that daily maximum still placed 76 districts in the 300-450 m2/s2 band. The
field is not wrong; a 24-hour maximum over mountains is simply much larger than the value
at any given hour, and the 150/300 m2/s2 figures in the literature describe the hour a
storm forms. So a high reading here proves nothing, while a maximum that never reaches
100 m2/s2 does rule out an hour with the shear to organise a storm. `decision_board`
therefore uses helicity only to lower confidence, never to raise it.
"""

import logging
import math
import time
from datetime import datetime, timedelta, timezone

import numpy as np

from . import district_reports as dr
from . import meteoblue as mb

log = logging.getLogger(__name__)

ZOOM = 4                     # Pakistan in 2 tiles, ~10 km a pixel
TILE_PX = 256
STEP = 60                    # band k is painted rgb(60k, 0, 0)
AREA_SHARE = 0.10            # the board's own rule: the band covering a tenth of a district
DOMAIN = "NEMSGLOBAL"        # Meteoblue's own multi-model blend, global coverage
AQ_DOMAIN = "CAMSGLOBAL"     # CAMS, for air quality
PKT = timezone(timedelta(hours=5))

# Bands are NCOP's existing thresholds, so Meteoblue is judged on the same ladder as
# every other model. Changing one of these without changing its twin in district_reports
# would silently make the cross-check meaningless, so the tests assert they match.
VARS = {
    "rain":     {"code": 61,  "level": "sfc", "res": "daily", "agg": "sum",
                 "bounds": [10.0, 25.0, 50.0, 100.0], "unit": "mm", "days": 7,
                 "what": "Total precipitation over the day"},
    # Meteoblue serves snowfall amount in centimetres of snow; the board's snow ladder is in
    # millimetres of melted water. The two sets of numbers coincide only because fresh snow is
    # about a tenth the density of water (1 mm w.e. ~ 1 cm of snow, the ratio district_reports.SNOW
    # states), so 2/5/10/20 cm lands on the same bands as 2/5/10/20 mm w.e. That is an assumption
    # about snow density, not an identity: wind-packed or wet snow breaks it, which is why snow
    # here only ever supports the ECMWF snow level and never sets one on its own.
    "snow":     {"code": 679, "level": "sfc", "res": "daily", "agg": "sum",
                 "bounds": [2.0, 5.0, 10.0, 20.0], "unit": "cm", "days": 3,
                 "what": "New snow over the day"},
    "cape":     {"code": 157, "level": "180-0 mb above gnd", "res": "daily", "agg": "max",
                 "bounds": [300.0, 1000.0, 2500.0, 4000.0], "unit": "J/kg", "days": 3,
                 "what": "Most-unstable CAPE, the day's peak"},
    # 0-3 km storm-relative helicity. 150 m2/s2 is the usual floor for supercell
    # potential and 300+ is strongly favourable (Davies-Jones 1990; Rasmussen & Blanchard
    # 1998; Thompson et al. 2003). Only the lower two bands are ever used here.
    "helicity": {"code": 190, "level": "3000-0 m above gnd", "res": "daily", "agg": "max",
                 "bounds": [100.0, 150.0, 300.0, 450.0], "unit": "m2/s2", "days": 3,
                 "what": "0-3 km storm-relative helicity, the day's peak"},
    # US EPA AQI category edges, chosen so a band lands exactly on the board's own air ladder:
    # 100-150 Unhealthy for sensitive groups -> Watch, 150-200 Unhealthy -> Advisory,
    # 200-300 Very unhealthy -> Warning, 300+ Hazardous -> Severe. AQI under 100 raises nothing,
    # which is why 50 is not a band edge here even though EPA draws one there.
    "aqi":      {"code": 706, "level": "sfc", "res": "daily", "agg": "mean",
                 "bounds": [100.0, 150.0, 200.0, 300.0], "unit": "AQI", "days": 3,
                 "domain": AQ_DOMAIN, "what": "CAMS air quality index, daily mean"},
}
ORDER = ["rain", "snow", "cape", "helicity", "aqi"]


def _domain(var):
    return VARS[var].get("domain") or DOMAIN


def layer_spec(var):
    """`code~level~res~agg~contourSteps~0~rgb(0,0,0)~b1~rgb(60,0,0)~...` - our own ramp."""
    v = VARS[var]
    head = f"{v['code']}~{v['level']}~{v['res']}~{v['agg']}~contourSteps"
    parts = [f"0.0~rgb(0,0,0)"]
    for k, b in enumerate(v["bounds"], start=1):
        parts.append(f"{b}~rgb({STEP * k},0,0)")
    return "~".join([head] + parts)


# ------------------------------------------------------------------ tile geometry
def _tile_of(lon, lat, z=ZOOM):
    n = 2 ** z
    x = (np.asarray(lon, np.float64) + 180.0) / 360.0 * n
    la = np.radians(np.clip(np.asarray(lat, np.float64), -85.05, 85.05))
    y = (1.0 - np.log(np.tan(la) + 1.0 / np.cos(la)) / np.pi) / 2.0 * n
    return x, y


def tiles_covering_pakistan(z=ZOOM):
    """The (x, y) tiles the district window needs. Two at zoom 4."""
    w = dr._WIN
    xs, ys = _tile_of([w["west"], w["east"]], [w["north"], w["south"]], z)
    out = []
    for tx in range(int(math.floor(xs.min())), int(math.floor(xs.max())) + 1):
        for ty in range(int(math.floor(ys.min())), int(math.floor(ys.max())) + 1):
            out.append((tx, ty))
    return out


def _decode(body):
    """
    One tile's bytes -> a 256x256 band index, -1 where there is nothing to read.

    Only our own palette is accepted: red a multiple of 60, green and blue near zero.
    Anything else means Meteoblue did not honour the requested ramp, and is dropped
    rather than guessed at - a wrong band here would become a wrong warning.
    """
    from PIL import Image
    import io as _io
    im = Image.open(_io.BytesIO(body)).convert("RGBA")
    a = np.asarray(im, np.int16)
    if a.shape[:2] != (TILE_PX, TILE_PX):
        raise ValueError(f"tile is {a.shape[1]}x{a.shape[0]}, expected {TILE_PX}")
    r, g, b, alpha = a[..., 0], a[..., 1], a[..., 2], a[..., 3]
    band = np.rint(r / STEP).astype(np.int8)
    good = (alpha >= 128) & (g < 30) & (b < 30) & (np.abs(r - band.astype(np.int16) * STEP) <= 20)
    out = np.where(good, band, -1).astype(np.int8)
    return np.clip(out, -1, 4)


def _grid(var, day, allow_fetch=True):
    """{(tx, ty): band grid} for one variable and one day. Missing tiles are absent."""
    spec = layer_spec(var)
    dom = _domain(var)
    got, misses = {}, []
    for tx, ty in tiles_covering_pakistan():
        path = f"raster/{dom}/{day}/{spec}/{ZOOM}/{tx}/{ty}"
        try:
            body, _, src = mb.tile_bytes("map", path, allow_fetch=allow_fetch, board=True)
            got[(tx, ty)] = _decode(body)
        except mb.Refused as e:
            misses.append(e.why)
        except Exception as e:
            log.warning("meteoblue %s %s tile %s/%s: %s", var, day, tx, ty, e)
            misses.append(f"{type(e).__name__}")
    return got, misses


# ------------------------------------------------------------------ district levels
_PIX = {"xy": None}


def _pixel_index():
    """Each district-raster pixel's (tile x, tile y, col, row) at ZOOM. Built once."""
    if _PIX["xy"] is None:
        R = dr.raster()
        x, y = _tile_of(R["lon"], R["lat"])
        tx, ty = np.floor(x).astype(np.int32), np.floor(y).astype(np.int32)
        col = np.clip(((x - tx) * TILE_PX).astype(np.int32), 0, TILE_PX - 1)
        row = np.clip(((y - ty) * TILE_PX).astype(np.int32), 0, TILE_PX - 1)
        _PIX["xy"] = (tx, ty, col, row)
    return _PIX["xy"]


def levels(var, day, allow_fetch=True):
    """
    Per-district band 0-4 for one variable and one day, by the board's own 10 % rule.

    Returns (level array, covered fraction, misses). A district with no tile coverage
    gets level 0 and a coverage of 0, and callers must treat that as "not known" rather
    than "nothing forecast".
    """
    R = dr.raster()
    n, d = R["n"], R["d"]
    tx, ty, col, row = _pixel_index()
    band = np.full(len(d), -1, np.int8)
    grids, misses = _grid(var, day, allow_fetch=allow_fetch)
    for (gx, gy), g in grids.items():
        m = (tx == gx) & (ty == gy)
        if m.any():
            band[m] = g[row[m], col[m]]
    ok = band >= 0
    n_ok = np.bincount(d[ok], minlength=n).astype(np.float64)
    n_all = np.bincount(d, minlength=n).astype(np.float64)
    level = np.zeros(n, np.int8)
    for k in range(1, 5):
        share = np.bincount(d[ok & (band >= k)], minlength=n) / np.maximum(n_ok, 1)
        level[(share >= AREA_SHARE) & (n_ok > 0)] = k
    return level, n_ok / np.maximum(n_all, 1), misses


def _days(var):
    """The forecast days Meteoblue actually offers, capped by this variable's budget."""
    doc = mb.model_time(_domain(var), "daily") or {}
    vals = [c.get("value") for c in (doc.get("categories") or []) if c.get("value")]
    return vals[: VARS[var]["days"]], doc.get("lastUpdate")


# ------------------------------------------------------------------ public documents
def variable(var, allow_fetch=True):
    """
    {run, dates: {iso: {level, coverage}}, ...} for one variable.

    `iso` is the plain date, so it lines up with how the board keys its own days;
    Meteoblue returns the day as `2026-12-04TZ`.
    """
    days, run = _days(var)
    out, misses = {}, []
    for day in days:
        iso = str(day).split("T")[0]
        lv, cov, ms = levels(var, day, allow_fetch=allow_fetch)
        misses += ms
        if not float(np.nanmax(cov) if len(cov) else 0):
            continue                                  # nothing came back for this day
        out[iso] = {"level": [int(v) for v in lv],
                    "coverage": [round(float(c), 3) for c in cov]}
    return {"model": "meteoblue", "var": var, "run": run, "built_at": time.time(),
            "bounds": VARS[var]["bounds"], "unit": VARS[var]["unit"],
            "what": VARS[var]["what"], "domain": _domain(var),
            "dates": out, "misses": sorted(set(misses))[:3]}


def consensus_doc(allow_fetch=True):
    """
    Rain in the shape `decision_board._models` already consumes from every other model:
    `(state, {"model", "run", "dates": {iso: {"level": [...], "mean": [...]}}})`.

    `mean` is all None on purpose. The other models are read from numeric grids and can
    report a district mean; Meteoblue's API serves only pictures, so a mean would be an
    invention. The consensus uses levels, which is what this can honestly supply.
    """
    doc = variable("rain", allow_fetch=allow_fetch)
    n = dr.raster()["n"]
    dates = {iso: {"level": rec["level"], "mean": [None] * n} for iso, rec in doc["dates"].items()}
    state = "ok" if dates else "unavailable"
    return state, {"model": "meteoblue", "run": doc["run"], "built_at": doc["built_at"],
                   "dates": dates, "read_as": "bands, not values (the Maps API serves tiles only)",
                   "error": "; ".join(doc["misses"]) or None if not dates else None}


def storm_support(allow_fetch=True):
    """
    CAPE and helicity for the next few days, for the thunderstorm rule.

    Helicity is the field NCOP has nowhere else. It does not raise a level on its own -
    rotation without instability is not a storm - but where the board has already found
    CAPE and rain together, helicity above about 150 m2/s2 says the shear to organise it
    is there too (Davies-Jones 1990; Thompson et al. 2003).
    """
    out = {}
    for var in ("cape", "helicity"):
        doc = variable(var, allow_fetch=allow_fetch)
        out[var] = doc
    return out


def air_support(allow_fetch=True):
    """CAMS air quality index by district, to sit beside NCOP's own PM2.5 sources."""
    return variable("aqi", allow_fetch=allow_fetch)


# ====================================================================== PMD's own warnings, via Meteoblue (CAP 1.2)
# `pk-pmd` is one of the authority feeds Meteoblue ingests, so the National Weather
# Forecasting Centre's bulletins arrive here as CAP 1.2 documents. That matters for two
# reasons. It is an **independent route** to PMD - NCOP's usual PMD relay has been stalled
# since 31 Oct 2026 - and CAP carries severity, urgency and certainty, which the relay does
# not. The cost is zero Maps credits (checked live: the warnings host returns no
# MB-Credits-Accounted header at all).
#
# The catch is geography. The API returns no polygon for an alert, only free text, so the
# districts have to be read out of PMD's own prose. That is done by name, never by guess:
# a district is raised only where PMD has written its name (or a name PMD habitually uses
# for it). An alert whose text names no district at all raises nothing per-district and is
# reported as a national row instead - a silent nationwide escalation would be an invention.

# PMD's spellings and groupings, mapped onto NCOP's district names. Everything here comes
# from how PMD actually writes its bulletins; where PMD names an area rather than a
# district (Potohar, Galliyat, Naran-Kaghan, Kalam) the districts that area lies in are
# listed, and the entry says so in its text.
CAP_ALIAS = {
    # one PMD name, several districts
    "dir": ("Lower Dir", "Upper Dir"),
    "kohistan": ("Lower Kohistan", "Upper Kohistan", "Kolai Palas"),
    "waziristan": ("North Waziristan", "South Waziristan"),
    "karachi": ("Central Karachi", "East Karachi", "South Karachi", "West Karachi", "Korangi", "Keamari", "Malir"),
    "potohar": ("Rawalpindi", "Attock", "Chakwal", "Jhelum", "Islamabad"),
    "pothohar": ("Rawalpindi", "Attock", "Chakwal", "Jhelum", "Islamabad"),
    # PMD's valley and hill-station names, and the district each sits in
    "murree": ("Rawalpindi",), "galliyat": ("Abbottabad",), "galiyat": ("Abbottabad",),
    "naran": ("Mansehra",), "kaghan": ("Mansehra",), "kalam": ("Swat",),
    "rawalakot": ("Poonch",), "sui": ("Dera Bugti",), "turbat": ("Kech",),
    "chaman": ("Chaman",), "nawabshah": ("Shaheed Benazir Abad",),
    # spelling variants
    "battagram": ("Batagram",), "batagram": ("Batagram",),
    "d.i khan": ("Dera Ismail Khan",), "d.i.khan": ("Dera Ismail Khan",), "di khan": ("Dera Ismail Khan",),
    "dera ismail khan": ("Dera Ismail Khan",), "dikhan": ("Dera Ismail Khan",),
    "d.g khan": ("Dera Ghazi Khan",), "d.g.khan": ("Dera Ghazi Khan",), "dg khan": ("Dera Ghazi Khan",),
    "qila abdullah": ("Killa Abdullah",), "killa abdullah": ("Killa Abdullah",), "qilla abdullah": ("Killa Abdullah",),
    "qila saifullah": ("Killa Saifullah",), "killa saifullah": ("Killa Saifullah",), "qilla saifullah": ("Killa Saifullah",),
    "sudhanoti": ("Sudhnoti",), "sudhnoti": ("Sudhnoti",),
    "neelum": ("Neelam Valley",), "neelum valley": ("Neelam Valley",), "neelam valley": ("Neelam Valley",),
    "mandi bahuddin": ("Mandi Bahauddin",), "mandi bahauddin": ("Mandi Bahauddin",),
    "diamer": ("Diamir",), "diamir": ("Diamir",),
    "torghar": ("Tor Ghar",), "tor ghar": ("Tor Ghar",),
    "umerkot": ("Umer Kot",), "umer kot": ("Umer Kot",),
    "nausharo feroze": ("Naushahro Feroze",), "naushahro feroze": ("Naushahro Feroze",),
    "jafarabad": ("Jaffarabad",), "jaffarabad": ("Jaffarabad",),
    "lasbella": ("Lasbela",), "las bela": ("Lasbela",), "lasbela": ("Lasbela",),
    "bolan": ("Kachhi",), "kachhi": ("Kachhi",),
    "qambar": ("Qambar Shahdadkot",), "shahdadkot": ("Qambar Shahdadkot",), "kamber": ("Qambar Shahdadkot",),
    "gupis": ("Gupis-Yasin",), "yasin": ("Gupis-Yasin",),
    "tamboo": ("Nasirabad",),
}

# PMD writes these as province or region headings, and the heading must not be read as the
# district of the same or a similar name ("Khyber-Pakhtunkhwa:" is not Khyber district).
CAP_REGIONS = ("khyber-pakhtunkhwa", "khyber pakhtunkhwa", "gilgit-baltistan", "gilgit baltistan",
               "azad jammu", "jammu & kashmir", "upper punjab", "south punjab", "central punjab",
               "kashmir and g.b", "kashmir/gilgit-baltistan", "punjab/islamabad", "g.b")

# District names that are also ordinary English words, so a bare word-boundary match on
# lower-cased prose would pick up "the hub", "a tank" or "dir." A match for one of these
# counts only when PMD capitalised it, which it does for every place name it writes.
CAP_NEEDS_CAPS = {"hub", "dir", "tank", "kech", "nagar", "chaman", "bagh", "haveli", "duki", "surab"}

# CAP severity -> NCOP's 0-4 ladder, and certainty -> confidence. OASIS CAP v1.2, 3.2.1.
CAP_LEVEL = {"extreme": 4, "severe": 3, "moderate": 2, "minor": 1, "unknown": 0}
CAP_CONF = {"observed": 0.9, "likely": 0.8, "possible": 0.6, "unlikely": 0.35, "unknown": 0.5}


def _cap_text(alert):
    """Every piece of free text in a CAP alert's `info` blocks, flattened to one string."""
    def flat(v):
        if v is None:
            return ""
        if isinstance(v, (list, tuple)):
            return " ".join(flat(x) for x in v)
        return str(v)
    parts = []
    for info in alert.get("info") or []:
        for k in ("event", "headline", "description", "instruction", "areas_description"):
            parts.append(flat(info.get(k)))
    return " ".join(p for p in parts if p)


def cap_districts(text, idx=None):
    """
    The district indices PMD named in one alert's text, and the names it used.

    Matching is by word boundary on PMD's own wording, after the province and region
    headings have been blanked out so a heading is never read as a district. Returns
    ({index: [names PMD wrote]}, [names PMD wrote that matched nothing]).
    """
    import re as _re
    if idx is None:
        idx = {m["name"].strip().lower(): i for i, m in enumerate(dr.raster()["meta"])}
    raw = text or ""
    for reg in CAP_REGIONS:                      # blank the headings, keep the length
        raw = _re.sub(_re.escape(reg), " " * len(reg), raw, flags=_re.I)
    low = raw.lower()
    found, unmatched = {}, []
    # Longest names first, so "Mandi Bahauddin" is not consumed by a shorter fragment.
    cands = sorted(set(list(idx) + list(CAP_ALIAS)), key=len, reverse=True)
    for name in cands:
        for m in _re.finditer(r"(?<![a-z])" + _re.escape(name) + r"(?![a-z])", low):
            if name in CAP_NEEDS_CAPS and not raw[m.start()].isupper():
                continue                         # "the hub", not Hub district
            wrote, quote = raw[m.start():m.end()], _sentence_at(raw, m.start())
            for t in CAP_ALIAS.get(name, (name,)):
                i = idx.get(t.strip().lower())
                if i is None:
                    unmatched.append(t)
                    continue
                rec = found.setdefault(i, {"names": [], "quote": quote})
                if wrote not in rec["names"]:
                    rec["names"].append(wrote)
                # Prefer the sentence that actually forecasts something over a passing mention.
                if not rec["quote"] or (len(quote) > len(rec["quote"]) and len(quote) < 400):
                    rec["quote"] = quote
            break                                # one mention is enough
    return found, sorted(set(unmatched))


def _sentence_at(text, pos, span=420):
    """
    PMD's own sentence around a district name.

    The board quotes this rather than paraphrasing, because one CAP alert carries a single
    severity for its whole text: PMD may name a district in a sentence that forecasts rain
    and another in one that says the weather will be dry. Showing the sentence is what lets
    a reader tell those apart - the severity alone cannot.
    """
    lo = max(0, pos - span)
    hi = min(len(text), pos + span)
    chunk = text[lo:hi]
    at = pos - lo
    NL = chr(10)
    starts = [chunk.rfind(c, 0, at) for c in (". ", NL, ": ", "! ")]
    start = max(starts) + 2 if max(starts) >= 0 else 0
    ends = [e for e in (chunk.find(c, at) for c in (". ", NL, "! ")) if e >= 0]
    end = (min(ends) + 1) if ends else len(chunk)
    return " ".join(chunk[start:end].split()).strip(" .;:" + chr(8226))


def cap_warnings(wait=True):
    """
    PMD's active CAP alerts, with the districts each one names.

    {"alerts": [{id, level, conf, severity, certainty, urgency, event, headline, onset,
                 expires, districts: {i: [names]}, regions: [...], named: n}],
     "at", "calls", "error"}
    """
    doc = mb.warnings_active(wait=wait)
    idx = {m["name"].strip().lower(): i for i, m in enumerate(dr.raster()["meta"])}
    out = []
    for a in doc.get("alerts") or []:
        text = _cap_text(a)
        districts, unmatched = cap_districts(text, idx)
        info = (a.get("info") or [{}])[0]
        sev = str(a.get("severity") or "unknown").lower()
        out.append({"id": a.get("id"), "severity": a.get("severity"), "certainty": a.get("certainty"),
                    "urgency": a.get("urgency"), "level": CAP_LEVEL.get(sev, 0),
                    "conf": CAP_CONF.get(str(a.get("certainty") or "unknown").lower(), 0.5),
                    "event": info.get("event"), "headline": info.get("headline"),
                    "sender": info.get("sender_name"), "onset": a.get("onset"), "sent": a.get("sent"),
                    "expires": a.get("expires"), "categories": a.get("categories") or [],
                    "response": a.get("response_types") or [], "cap_urls": a.get("cap_urls") or [],
                    "districts": {i: r["names"] for i, r in districts.items()},
                    "quotes": {i: r["quote"] for i, r in districts.items()},
                    "named": len(districts), "unmatched": unmatched,
                    "regions": a.get("_seen_at") or []})
    return {"alerts": out, "at": doc.get("at"), "calls": doc.get("calls") or 0, "error": doc.get("error")}


# ====================================================================== past outlook (observed imagery)
# The two observed tilesets behind the sidebar's Radar layers. Listing their frames is free
# - the Time API's history endpoint returned MB-Credits-Accounted: 0 - so the board can say
# exactly how much observed imagery exists and how old the newest frame is without
# spending anything. The frames themselves are **not** decoded into numbers: these tiles
# carry Meteoblue's own fixed palette, which we did not choose, so reading values out of
# them would be guesswork of the kind this module exists to avoid.
#
# A correction worth recording, because the sidebar names mislead: the two entries under
# "Radar Layers" are NOT Meteoblue. `dwd_satellite_infrared` is DWD's own GeoServer WMS
# (maps.dwd.de) and `imerg_precipitation_rate_14_days` is NASA Earthdata/GIBS WMS - both
# free, neither metered, and neither touched by this module. Meteoblue's own observed
# tilesets are what back the `precipitation_radar` sidebar item, and they are what is
# listed here.
PAST_TILESETS = {
    "precipitation_global": {"label": "Precipitation radar composite (observed)", "layer": "precipitation_radar",
                             "what": "Meteoblue's radar and satellite precipitation composite, 15-minute frames"},
    "satellite_global": {"label": "Satellite infrared (observed)", "layer": "precipitation_radar",
                         "what": "Meteoblue's infrared cloud-top imagery, 15-minute frames"},
}
# The free, non-Meteoblue observed layers, named here only so the board's past-outlook row
# can say what else is on hand without implying any of it cost a credit.
PAST_FREE_ELSEWHERE = (
    ("dwd_satellite_infrared", "DWD satellite infrared (maps.dwd.de WMS, 3-hourly, free)"),
    ("imerg_precipitation_rate_14_days", "NASA GPM IMERG rain rate (Earthdata GIBS WMS, daily, 14 days, free)"),
)
PAST_DAYS = 14
_PAST = {}
PAST_EVERY_S = 1800


def observed_frames(tileset, days=PAST_DAYS, wait=True):
    """
    The observed frames Meteoblue holds for one tileset, newest last. Free.

    Each frame is {"value": "YYYYMMDD/YYYYMMDD_HHMM", "timestep": iso}; `value` is exactly
    the path segment the tile endpoint wants, so the frontend animates the real frame list
    instead of probing for 404s - which is itself a saving, since a probe is a call.
    """
    hit = _PAST.get(tileset)
    if hit and time.time() - hit[0] < PAST_EVERY_S:
        return hit[1]
    if not wait:
        return (hit or (0, {"frames": [], "error": "not fetched yet"}))[1]
    now = datetime.now(timezone.utc)
    doc = mb.time_history(tileset, (now - timedelta(days=days)).strftime("%Y%m%d"), now.strftime("%Y%m%d"))
    _PAST[tileset] = (time.time(), doc)
    return doc


def past_outlook(wait=True):
    """How much observed imagery is on hand, and how far behind the newest frame is."""
    now = datetime.now(timezone.utc)
    out = {}
    for ts, spec in PAST_TILESETS.items():
        doc = observed_frames(ts, wait=wait)
        frames = doc.get("frames") or []
        newest = frames[-1]["timestep"] if frames else None
        age_h = None
        if newest:
            try:
                age_h = max(0.0, (now - datetime.fromisoformat(newest)).total_seconds() / 3600.0)
            except (TypeError, ValueError):
                age_h = None
        out[ts] = {**spec, "frames": len(frames),
                   "from": frames[0]["timestep"] if frames else None, "to": newest,
                   "age_h": round(age_h, 1) if age_h is not None else None,
                   "error": doc.get("error")}
    return out


def status():
    """A source row for the board: what Meteoblue cost today and what it bought."""
    spend = mb.spend_report()
    return {"spend": spend, "zoom": ZOOM, "tiles_per_day": len(tiles_covering_pakistan()),
            "domain": DOMAIN, "aq_domain": AQ_DOMAIN,
            "planned_calls": sum(VARS[v]["days"] * len(tiles_covering_pakistan()) for v in ORDER)}
