# project/ncop_internal/board_snow_models.py
# ---------------------------------------------------------------------------
# A second model for SNOW - on the two questions where the models actually agree.
#
# WHY THIS MODULE EXISTS
# ----------------------
# Until now the board's snow levels were ECMWF's alone, and the Accuracy tab said so.
# The rain lane already carries four cross-check models (PMD WRF, GDPS, NOAA GEFS and
# Meteoblue, see model_consensus), but they are compared on TOTAL precipitation - rain
# and melted snow together - because that is the field they publish. "Rain or snow as
# water agrees" is not the same statement as "it will snow".
#
# So snow was measured from scratch, and the measurements split cleanly into three
# questions with three different answers. This module publishes the two that hold up
# and refuses the third in writing.
#
#   1. THE FORM - is this precipitation falling as snow?   ANSWERED by PMD WRF.
#      PMD WRF publishes 3-hourly precipitation (WRFPRS/HOURTPE) and hourly 2 m
#      temperature (WRFPRS/TEM) on the same ~5.6 km grid. Splitting each 3-hour block
#      of precipitation by the share of its hours at or below 1.0 degC (Jennings et al.
#      2018) gives WRF's own snow/rain split, independently of ECMWF.
#      MEASURED 11 Dec 2026 (one run, 3 UTC days, 489 district-days; 29 district-days
#      where both models had at least 1 mm): the share of the day's precipitation
#      falling as snow agreed at r 0.928, bias +4.9 percentage points, MAE 8.9 points,
#      and the two models agreed on whether it was MOSTLY snow on 96.6% of them.
#      That is the strongest agreement measured anywhere on this board.
#
#   2. WHETHER IT SNOWS AT ALL - ANSWERED by the five other centres.
#      Open-Meteo serves every district centroid in ONE request, so GFS, ICON, GEM,
#      UKMO and JMA each give a daily snowfall for all 163 districts for 150 KB.
#      MEASURED 11 Dec 2026 (163 districts x 7 days = 1,141 district-days, every
#      centre returning all 1,141): where ECMWF has snow, a mean of 2.35 of the 5
#      other centres also have snow, and 2 or more of them do on 61.5% of those days.
#      Where ECMWF is dry, the mean is 0.05 of 5 and 2 or more agree on just 1.1%.
#      A 56-fold separation - which is what makes "two or more centres agree" worth
#      saying. Per centre, probability of detection ran 27-63% and false-alarm ratio
#      4-30%, UKMO strongest (POD 62.8%, r 0.406) and GFS driest (24 snowy
#      district-days against ECMWF's 78).
#
#   3. HOW MUCH SNOW - REFUSED, and measured twice before refusing.
#      Where both ECMWF and another centre have snow, the AMOUNTS barely correlate:
#      r 0.164 (GFS), 0.162 (ICON), 0.164 (GEM), -0.014 (UKMO), 0.024 (JMA), on 21-49
#      district-days each, with MAE 1.2-2.0 cm against a national weekly maximum of
#      12.4 cm. PMD WRF's snow AMOUNT is no better: 19.6% same band and r 0.323 on 51
#      live district-days, because it inherits WRF's disagreement with ECMWF about the
#      total precipitation underneath it. GDPS snow was measured and rejected on the
#      same grounds earlier (r 0.15-0.40). Five independent centres and two Pakistan-
#      specific models all failing the same test is not a bad sample, it is the answer:
#      nothing here may move the snow AMOUNT, and nothing here may add a snow entry.
#
# WHAT IT IS ALLOWED TO DO
# ------------------------
# Annotate and nudge confidence on snow entries the board has already made. It never
# sets a level, never changes a number and never adds an entry. Its terms are ADDED,
# not multiplied, on exactly the scale board_models uses, so the models accumulate
# rather than compound.
#
# TWO HONEST LIMITS, BOTH STATED ON THE BOARD
# -------------------------------------------
# * The five centres are read at the district CENTROID, a point, while the board's own
#   level is the worst band covering 10% of the district's AREA. board_models measured
#   that sampling difference for snow at 0.26 mm w.e. - which is why these centres are
#   only ever asked the yes/no question, never the amount.
# * PMD WRF reaches about three days, so the form check goes quiet after that.
# ---------------------------------------------------------------------------
import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta

import numpy as np

from . import board_temp_models as btm
from . import district_reports as dr
from . import model_consensus as mc

log = logging.getLogger(__name__)

DAYS_AHEAD = 7                      # today .. today+6, like the board

# ---- the rain/snow split ---------------------------------------------------
# 1.0 degC, from Jennings, Winchell, Livneh & Molotch (2018), Nature Communications
# 9:1148: the Northern-Hemisphere median air temperature at which snow and rain are
# equally likely. The same threshold the meteogram's chance-of-snow line uses, so the
# board tells one story about where snow starts.
RAIN_SNOW_C = 1.0
# A 3-hour block of PMD WRF precipitation is split by the share of ITS OWN hours at or
# below that threshold, rather than switched on or off by a daily mean: a day averaging
# 3 degC can still snow before dawn, and in these valleys it does.
BLOCK_ENDS = (3, 6, 9, 12, 15, 18, 21, 24)
# WRFPRS/HOURTPE publishes a frame every hour but each frame is a ROLLING 3-hour total,
# so the hours above are the only non-overlapping tiling of a UTC day. VERIFIED against
# WRFPRS/DAYTPE for 12 Dec 2026: the eight blocks reproduced the 24-hour total with a
# bias of 0.000 mm, r 1.0000 and the same 86.5 mm maximum. Summing all 24 hourly frames
# instead would treble the day's rainfall.
WRF_PRECIP = "hourtpe"
WRF_TEMP = "temp2m"
WRF_EVERY_S = 3600
WRF_MAX_RUN_AGE_D = 2
WRF_KEEP_FILES = 4
FAIL_BACKOFF_S = 30 * 60
# Below this the share is noise: 0.2 mm split 70/30 says nothing anyone can act on.
MIN_TOTAL_MM = 1.0
MOSTLY = 0.5                        # "mostly snow" - the threshold the 96.6% figure was measured at

# ---- the five other centres ------------------------------------------------
CENTRES_URL = "https://api.open-meteo.com/v1/forecast"
CENTRES_TIMEOUT = 60
CENTRES_CACHE_S = 3 * 3600          # snowfall runs refresh about four times a day
TRACE_CM = 0.1                      # the meteogram's own trace threshold, and the one POD/FAR were measured at
CENTRE_AGREE_MIN = 2                # "two or more": 61.5% where ECMWF snows, 1.1% where it is dry
# Open-Meteo returned 98 NEGATIVE daily totals across this request on 11 Dec 2026
# (precipitation_sum down to -0.1). A negative snowfall is a fill artefact, not a thaw,
# and it is clamped to zero rather than trusted.
CLAMP_NEGATIVE = True

_S = {"wrf": {"doc": None, "at": 0.0, "building": False, "error": None, "fail_at": 0.0},
      "centres": {"doc": None, "at": 0.0, "building": False, "error": None, "fail_at": 0.0}}
_lock = threading.Lock()


def _utc_today():
    return btm._utc_today()


def _days():
    return btm._days()


def _round(a, nd=1):
    return [None if not np.isfinite(x) else round(float(x), nd) for x in a]


# ------------------------------------------------------------------ PMD WRF: the form
def _frames(key):
    """(run id, {datetime -> frame}) for the newest WRF run of one element."""
    from . import views
    cfg = views._MON_PRED_ELEMENTS[key]
    q = {"data_type": cfg["data_type"], "element": cfg["element"]}

    def latest():
        times = ((views._mon_get("/api/modelTimeList", q) or {}).get("data") or [])
        if not times:
            raise ValueError(f"PMD Monitor lists no WRF run for {key}")
        return times[0]["data_time"]

    run = views._mon_cached(f"pmd_pred_run_{key}", WRF_EVERY_S, latest, f"pmd_pred_run_{key}_last")

    def frames():
        return (views._mon_get("/api/model", {**q, "date_time": run}) or {}).get("ds") or []

    steps = views._mon_cached(f"pmd_pred_frames_{key}_{run}", 10800, frames, f"pmd_pred_frames_{key}_{run}_last")
    out = {}
    for it in steps:
        ft = it.get("forecast_time_utc") or it.get("forecast_time") or ""
        if not ft:
            continue
        try:
            out[datetime.fromisoformat(ft)] = it
        except ValueError:
            continue
    return run, out


def _cold_share(frames, end, views):
    """Share of the 3 hours ending at `end` that WRF has at or below the rain/snow threshold.

    A float grid in 0..1 on WRF's own grid, or None when WRF published no temperature for
    any of those hours - in which case the block cannot be split and the day is dropped.
    """
    cold = None
    have = 0
    for hour in (end - timedelta(hours=2), end - timedelta(hours=1), end):
        it = frames.get(hour)
        if it is None:
            continue
        warped = views._mon_pred_ensure_warped(WRF_TEMP, it)
        if not warped:
            continue
        with views._MON_PRED_GDAL_LOCK:
            arr, _gt = btm.read_temp_tif(warped)
        c = (arr <= RAIN_SNOW_C).astype(np.float32)
        c[~np.isfinite(arr)] = 0.0          # no temperature means no claim of snow, not snow
        cold = c if cold is None else cold + c
        have += 1
        del arr, c
    if not have:
        return None
    cold /= have
    return cold


def _build_wrf():
    """Per board district and UTC day: WRF's own snow share and its daily precipitation total.

    One pair of accumulators on WRF's ~5.6 km grid (about 2.9 MB each), reused for every
    block of the day and dropped before the next day starts.
    """
    from . import views
    run, precip = _frames(WRF_PRECIP)
    _trun, temps = _frames(WRF_TEMP)
    run_day = datetime.strptime(run[:8], "%Y%m%d").date()
    age = (_utc_today() - run_day).days
    if age > WRF_MAX_RUN_AGE_D:
        return {"model": "PMD WRF", "run": run, "built_at": time.time(), "stale_days": age,
                "share": {}, "total": {}, "blocks": {}}
    path = os.path.join(mc._folder(), f"wrf_snow_{run}_{_utc_today().isoformat()}.json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    R = dr.raster()
    lon, lat = R["lon"].astype(np.float64), R["lat"].astype(np.float64)
    share, total, blocks = {}, {}, {}
    for day in _days():
        d0 = datetime.fromisoformat(day)
        ends = [d0 + timedelta(hours=h) for h in BLOCK_ENDS]
        blocks[day] = sum(1 for e in ends if e in precip)
        if blocks[day] < len(BLOCK_ENDS):
            continue                        # a part-day understates the day's snow; say nothing
        snow = tot = None
        gt = None
        for end in ends:
            cold = _cold_share(temps, end, views)
            if cold is None:
                snow = None
                break
            warped = views._mon_pred_ensure_warped(WRF_PRECIP, precip[end])
            if not warped:
                snow = None
                break
            with views._MON_PRED_GDAL_LOCK:
                p, gt = mc._read_tif(warped, nodata_default=-9999.0)
            p = np.nan_to_num(p, nan=0.0).astype(np.float32)
            s = p * cold
            if snow is None:
                snow, tot = s, p
            else:
                snow += s
                tot += p
                del s, p
            del cold
        if snow is None:
            continue
        sample_t = mc._sampler_mercator(tot, gt)
        t_mm = btm.district_mean(tot, lon, lat, R["d"], R["n"], sample_t)
        s_mm = btm.district_mean(snow, lon, lat, R["d"], R["n"], mc._sampler_mercator(snow, gt))
        with np.errstate(invalid="ignore", divide="ignore"):
            frac = np.where(t_mm > 0, np.minimum(1.0, s_mm / np.maximum(t_mm, 1e-9)), np.nan)
        total[day] = _round(t_mm, 2)
        share[day] = _round(frac * 100.0, 0)
        del snow, tot, t_mm, s_mm, frac
    doc = {"model": "PMD WRF", "run": run, "built_at": time.time(), "stale_days": age,
           "share": share, "total": total, "blocks": blocks}
    dr._atomic_json(path, doc)
    keep = sorted(f for f in os.listdir(mc._folder()) if f.startswith("wrf_snow_") and f.endswith(".json"))
    for old in keep[:-WRF_KEEP_FILES]:
        try:
            os.remove(os.path.join(mc._folder(), old))
        except OSError:
            pass
    return doc


def wrf_form():
    """(state, doc) for PMD WRF's rain/snow split. Refreshes in the background."""
    return _background("wrf", _build_wrf, WRF_EVERY_S, WRF_MAX_RUN_AGE_D)


# ------------------------------------------------------------------ the five other centres
def _build_centres():
    """Daily snowfall for every district centroid from all six centres, in one request."""
    import requests
    from . import board_models as bmo
    R = dr.raster()
    pts = [(m["centroid"][1], m["centroid"][0]) for m in R["meta"]]
    par = {"latitude": ",".join(f"{a:.4f}" for a, _b in pts),
           "longitude": ",".join(f"{b:.4f}" for _a, b in pts),
           "daily": "snowfall_sum", "forecast_days": DAYS_AHEAD, "timezone": "UTC",
           "models": ",".join(c[0] for c in bmo.CENTRES)}
    r = requests.get(CENTRES_URL, params=par, timeout=CENTRES_TIMEOUT)
    r.raise_for_status()
    body = r.json()
    locs = body if isinstance(body, list) else [body]
    if len(locs) != R["n"]:
        # Positional: Open-Meteo returns the locations in the order they were asked for.
        # A different count means the lists no longer line up with the district index, and
        # a silently shifted snow forecast is worse than none.
        raise ValueError(f"Open-Meteo returned {len(locs)} locations for {R['n']} districts")
    want = set(_days())
    ref = bmo.CENTRES[0][0]
    others = [(c[0], c[1]) for c in bmo.CENTRES[1:]]
    count, ecmwf_pt, per = {}, {}, {s: {} for _api, s in others}
    for i, loc in enumerate(locs):
        daily = loc.get("daily") or {}
        times = daily.get("time") or []
        for k, day in enumerate(times):
            if day not in want:
                continue
            for api, short in others:
                col = per[short].setdefault(day, [None] * R["n"])
                col[i] = _cm(daily.get(f"snowfall_sum_{api}"), k)
            ec = ecmwf_pt.setdefault(day, [None] * R["n"])
            ec[i] = _cm(daily.get(f"snowfall_sum_{ref}"), k)
    for day in sorted(per[others[0][1]] if others else {}):
        col = [0] * R["n"]
        for _api, short in others:
            vals = per[short].get(day) or []
            for i, v in enumerate(vals):
                if v is not None and v >= TRACE_CM:
                    col[i] += 1
        count[day] = col
    return {"model": "Five other centres", "run": datetime.utcnow().strftime("%Y%m%d%H%M"),
            "built_at": time.time(), "stale_days": 0, "of": len(others),
            "names": [s for _a, s in others], "count": count, "ecmwf_pt": ecmwf_pt, "per": per}


def _cm(series, k):
    """One daily snowfall in cm, clamped at zero, or None."""
    if not series or k >= len(series) or series[k] is None:
        return None
    try:
        v = float(series[k])
    except (TypeError, ValueError):
        return None
    return round(max(0.0, v) if CLAMP_NEGATIVE else v, 2)


def centres():
    """(state, doc) for the five other centres. Refreshes in the background."""
    return _background("centres", _build_centres, CENTRES_CACHE_S, None)


# ------------------------------------------------------------------ background refresh
def _background(key, build, every_s, max_age_d):
    st = _S[key]
    with _lock:
        doc, at, building, err, fail_at = st["doc"], st["at"], st["building"], st["error"], st["fail_at"]
        fresh = doc is not None and (time.time() - at) < every_s
        if not fresh and not building and (time.time() - fail_at) > FAIL_BACKOFF_S:
            st["building"] = True
            threading.Thread(target=_thread, args=(key, build), daemon=True,
                             name=f"board-snow-{key}").start()
    if doc is not None:
        if max_age_d is not None and doc.get("stale_days", 0) > max_age_d:
            return "stale", doc
        return "ok", doc
    return ("unavailable", {"error": err}) if err else ("preparing", {})


def _thread(key, build):
    try:
        doc = build()
        with _lock:
            _S[key].update(doc=doc, at=time.time(), error=None, building=False)
    except Exception as e:                            # noqa: BLE001 - a missing model is not a board failure
        log.warning("board snow models: %s unavailable: %s", key, e)
        with _lock:
            _S[key].update(error=f"{type(e).__name__}: {str(e)[:120]}", building=False,
                           fail_at=time.time())


# ------------------------------------------------------------------ what the board does with it
# Terms, not factors: added together and applied once, the way board_models does it, so two
# models agreeing counts for more than one instead of compounding.
FORM_AGREES = 0.08              # PMD WRF agrees this precipitation falls as snow
FORM_DIFFERS = -0.12            # PMD WRF has the same precipitation falling as rain
CENTRES_AGREE = 0.08            # two or more of the five other centres also have snow
CENTRES_STRONG = 0.04           # four or five of them do: 17.9% where ECMWF snows, 0.0% where dry
CENTRES_QUIET = -0.12           # none of the five has any snow at this district's centre
STRONG_AT = 4
# Snow slides are read off the SAME ECMWF snowfall field as snow, so the five centres say
# something about them too - at zero extra cost, since the answer is already fetched. But
# they are sampled at the DISTRICT CENTRE, and avalanche terrain is by definition steep high
# ground, which the centre of a district almost never is. A quiet centre is therefore weak
# evidence that no new snow fell on the slopes above it, and the level is built from three
# days of accumulation while the check is for one day. Both reasons point the same way, so
# the term is applied at half weight and the note says why.
AVALANCHE_SCALE = 0.5


def _day_iso(today, lead):
    return (today + timedelta(days=int(lead))).isoformat()


def _wrf_row(state, doc):
    days = sorted(doc.get("share") or {})
    blocks = doc.get("blocks") or {}
    part = sorted(d for d, n in blocks.items() if n and n < len(BLOCK_ENDS))
    detail = (f"run {doc.get('run')}; not used: {doc.get('stale_days')} days old" if state == "stale"
              else f"run {doc.get('run')}; splits rain from snow on {days[0]} to {days[-1]}"
                   + (f"; {len(part)} part-day(s) dropped" if part else "") if days
              else doc.get("error") or "no complete UTC day yet")
    return {"id": "snow_form_wrf", "state": state, "as_of": doc.get("run"), "detail": detail,
            "label": "Is it falling as snow? (PMD WRF, about 5.6 km)"}


def _centres_row(state, doc):
    days = sorted(doc.get("count") or {})
    names = ", ".join(doc.get("names") or [])
    detail = (f"{names}; {len(days)} day(s), {days[0]} to {days[-1]}, one request for all "
              f"{len(((doc.get('count') or {}).get(days[0])) or [])} districts" if days
              else doc.get("error") or "not fetched yet")
    return {"id": "snow_centres", "state": state, "as_of": doc.get("run"), "detail": detail,
            "label": "Does anyone else expect snow? (five other centres, district centres)"}


def second_opinion(entries, status, today, note, form=None, cent=None):
    """Annotate the board's SNOW and SNOW-SLIDE entries with the form and occurrence checks.

    Snow slides are read off the same ECMWF snowfall field as snow, so the answers already
    fetched for snow apply to them as well and cost nothing more. They are applied at
    AVALANCHE_SCALE there, because the check samples the district centre rather than the steep
    ground a slide starts on, and covers one day where the slide level is built from three.

    Sets no level, changes no number and adds no entry - see the module docstring for the
    measurements behind each of those refusals. Returns how many entries were touched.
    """
    f_state, f_doc = form if form is not None else wrf_form()
    c_state, c_doc = cent if cent is not None else centres()
    status.append(_wrf_row(f_state, f_doc))
    status.append(_centres_row(c_state, c_doc))
    f_total = (f_doc.get("total") or {}) if f_state == "ok" else {}
    f_share = (f_doc.get("share") or {}) if f_state == "ok" else {}
    c_count = (c_doc.get("count") or {}) if c_state == "ok" else {}
    c_per = (c_doc.get("per") or {}) if c_state == "ok" else {}
    c_of = int(c_doc.get("of") or 0) if c_state == "ok" else 0
    if not f_share and not c_count:
        return 0
    touched = 0
    for i, e in entries:
        if e.get("h") not in ("snow", "avalanche") or e.get("day") is None:
            continue
        scale = AVALANCHE_SCALE if e["h"] == "avalanche" else 1.0
        day = _day_iso(today, e["day"])
        delta, words = 0.0, []
        tot = (f_total.get(day) or [None] * 0)
        shr = (f_share.get(day) or [None] * 0)
        if i < len(tot) and i < len(shr) and tot[i] is not None and shr[i] is not None \
                and float(tot[i]) >= MIN_TOTAL_MM:
            t, s = float(tot[i]), float(shr[i])
            if s >= MOSTLY * 100.0:
                delta += FORM_AGREES
                words.append(f"PMD WRF agrees it falls as snow ({s:.0f}% of its {t:.1f} mm that day)")
            else:
                delta += FORM_DIFFERS
                words.append(f"PMD WRF has most of its {t:.1f} mm falling as rain, not snow "
                             f"(only {s:.0f}% as snow)")
        col = c_count.get(day) or []
        if c_of and i < len(col) and col[i] is not None:
            k = int(col[i])
            who = [short for short in (c_doc.get("names") or [])
                   if (((c_per.get(short) or {}).get(day) or [None] * (i + 1))[i] or 0) >= TRACE_CM]
            if k >= CENTRE_AGREE_MIN:
                delta += CENTRES_AGREE + (CENTRES_STRONG if k >= STRONG_AT else 0.0)
                words.append(f"{k} of the {c_of} other centres expect snow here too "
                             + (f"({', '.join(who)})" if who else ""))
            elif k == 0:
                delta += CENTRES_QUIET
                words.append(f"none of the {c_of} other centres expects any snow at this "
                             "district's centre")
            else:
                words.append(f"only {who[0] if who else '1'} of the {c_of} other centres "
                             "expects snow here")
        if not words:
            continue
        if scale != 1.0:
            delta *= scale
            words.append("read at the district centre, which is not the steep ground a slide "
                         "starts on, and for one day where the level is built from three - so "
                         "this counts for half what it would on the snow lane")
        from . import board_models as bmo
        e["conf"] = round(min(bmo.CONF_MAX, max(bmo.CONF_MIN, float(e["conf"]) * (1.0 + delta))), 2)
        note(e, "; ".join(w.strip() for w in words))
        touched += 1
    return touched


# ------------------------------------------------------------------ what is published about it
MEASURED_ON = "11 Dec 2026"
MEASURED = {
    "form": {"what": "The share of the day's precipitation that falls as snow: PMD WRF's own "
                     "split against ECMWF's, both as a district mean.",
             "n": 29, "r": 0.928, "bias": +4.9, "mae": 8.9, "unit": "percentage points",
             "mostly": 96.6,
             "says": "The strongest agreement measured anywhere on this board. The two models "
                     "agreed on whether the day was MOSTLY snow on 96.6% of the district-days "
                     "where both had at least 1 mm of precipitation. Read it as a check on the "
                     "FORM only - it says nothing about how much."},
    "occurrence": {"what": "Whether it snows at all (0.1 cm or more at the district centre): "
                           "how many of the five other centres agree with ECMWF.",
                   "n": 1141, "when_ecmwf_snows": 61.5, "when_ecmwf_dry": 1.1,
                   "mean_of_five": 2.35, "all_five": 17.9, "ecmwf_days": 78,
                   "pod": "27-63%", "far": "4-30%",
                   "says": "Two or more of the five agree on 61.5% of the days ECMWF has snow "
                           "and on 1.1% of the days it does not - a 56-fold separation, which "
                           "is what makes the count worth saying. UKMO was the strongest single "
                           "centre (detection 62.8%), GFS the driest (24 snowy district-days "
                           "against ECMWF's 78)."},
    "meteoblue": {"what": "Meteoblue's own snow band, which the board already bought and "
                          "which used to answer the form question on its own.",
                  "n": 489, "pod": 0.0, "hits": 0, "misses": 36, "ecmwf_rate": 7.36,
                  "says": "Measured for the first time here, and it failed: its tile-read snow "
                          "band never once reached level 1 over 489 district-days, 0 hits "
                          "against 36 misses, while ECMWF crossed the same 2 cm threshold under "
                          "the same 10%-of-area rule on 7.4% of them. It had been subtracting "
                          "15% of the confidence from every snow entry in range, and "
                          "contradicting PMD WRF and all five other centres when they agreed "
                          "snow was falling. That penalty is gone. Meteoblue may still agree "
                          "snow is falling - it may no longer be counted against it. Worth "
                          "re-measuring in a heavy snow week: this one peaked at 12.4 cm."},
    "amount": {"what": "How much snow. REFUSED.",
               "r": "0.164 GFS, 0.162 ICON, 0.164 GEM, -0.014 UKMO, 0.024 JMA; 0.323 PMD WRF",
               "says": "Where both ECMWF and another centre have snow, the amounts barely "
                       "correlate at all, on 21-49 district-days each, with errors of 1.2-2.0 cm "
                       "against a national weekly maximum of 12.4 cm. PMD WRF's snow amount is "
                       "no better (19.6% same band, r 0.323), because it inherits WRF's "
                       "disagreement with ECMWF about the total precipitation underneath. GDPS "
                       "snow failed the same test earlier (r 0.15-0.40). Five independent "
                       "centres and two Pakistan-specific models failing together is the answer, "
                       "not a bad sample: the snow AMOUNT stays ECMWF's alone, and nothing here "
                       "may add a snow entry."},
}
CITES = (
    "Jennings, Winchell, Livneh & Molotch (2018), Nature Communications 9:1148 - the "
    "Northern-Hemisphere rain-snow air-temperature threshold, median 1.0 degC, which is "
    "where this module splits WRF's precipitation.",
    "WMO-No. 1091 (2012), Guidelines on Ensemble Prediction Systems and Forecasting - "
    "reading the share of centres that agree as a probability, and its limits.",
    "Mass et al. (2002), BAMS 83(3), 407-430 - why a 5.6 km model is worth keeping for "
    "terrain-driven precipitation even though it reaches only about three days.",
)
