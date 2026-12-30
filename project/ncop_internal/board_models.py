# project/ncop_internal/board_models.py
# ---------------------------------------------------------------------------
# A second model for the Decision Board's weather hazards, and a multi-centre
# meteogram for one district at a time.
#
# WHY
# ---
# The board's own Accuracy page said it plainly: rain is cross-checked against
# four other models, while COLD, HEAT and WIND were carried on ECMWF IFS alone -
# wind had never been scored at all. A single deterministic run cannot tell a
# confident forecast from a marginal one. The multi-model literature is
# unambiguous that more than one centre beats the best single one:
#
#   Hagedorn, Doblas-Reyes & Palmer (2005), "The rationale behind the success of
#     multi-model ensembles in seasonal forecasting - I. Basic concept",
#     Tellus A 57(3), 219-233. Error cancellation plus better reliability.
#   Park, Buizza & Leutbecher (2008), "TIGGE: Preliminary results on comparing
#     and combining ensembles", QJRMS 134(637), 2029-2050. The same result in the
#     medium range, from the multi-centre archive.
#   Bougeault et al. (2010), "The THORPEX Interactive Grand Global Ensemble
#     (TIGGE)", BAMS 91(8), 1059-1072; Swinbank et al. (2016), BAMS 97(1), 49-67.
#   WMO-No. 1091, "Guidelines on Ensemble Prediction Systems and Forecasting"
#     (2012). Spread as a statement about uncertainty - and its limits.
#
# TWO TIERS, AND WHY
# ------------------
# Tier 1, board-wide: NOAA GFS 0.25 deg read through Earth Engine and through
# NCOP's OWN district machinery (district_reports.build_gfs), so GFS is graded on
# the same area rule, the same thresholds and - for heat - the same Rothfusz
# regression as ECMWF. It costs no HTTP rate-limit budget and no new raster code.
#
# The obvious alternative was rejected on measurement. A point-forecast API
# samples the district CENTROID, while NCOP grades the worst band covering a
# tenth of the district's AREA. Running the SAME model (ecmwf_ifs025) through
# both samplings isolated that difference over 1,304 district-days on
# 10 Dec 2026: lowest temperature MAE 2.12 degC - as wide as a whole cold band -
# and gusts MAE 8.00 km/h, because a centroid cannot see the windiest cell. A
# cross-check with a floor that wide cannot speak about a one-band difference.
# Cost ruled it out as well: 163 districts x 6 models x 6 variables x 15 days is
# about 12,500 units of Open-Meteo's free daily allowance of 10,000 - a single
# refresh would exhaust the day. It answered 429 when it was tried.
#
# Tier 2, one district at a time: the other centres (ICON, GEM, UKMO, JMA and
# GFS again) for ONE district, on request, for the meteogram. One location is
# about 70 units instead of 12,500, and it is the only way to show snowfall and
# CAPE spread, which GFS in Earth Engine does not publish.
#
# WHAT THE SECOND OPINION IS ALLOWED TO DO
# ----------------------------------------
# Move confidence, and explain itself. It never sets a level and never raises a
# hazard of its own, because two models agreeing is not an observation.
#
# AND THE HONEST PART: agreement was measured, conditioned on something actually
# happening, because unconditional agreement in a dry December is the same trap
# that once scored rain at 99.97% (see board_accuracy). Measured 10 Dec 2026 over
# 1,304 district-days, GFS 00Z against IFS, NCOP's own bands:
#
#   quantity      base rate   same band (all)   same band WHEN EITHER FIRES
#   lowest temp     38.5%          81.7%                52.6%   (90.2% within 1)
#   mean temp       24.7%          94.6%                78.0%   (100%  within 1)
#   heat index       7.0%          97.8%                68.8%   (100%  within 1)
#   gusts            2.5%          97.8%                 9.4%   (93.8% within 1)
#   rain             6.1%          96.2%                38.8%   (95.0% within 1)
#
# Read the third column, not the second. Two findings carry real weight:
#
#   GUSTS. When either model raises a gale, they pick the same band 9.4% of the
#   time. A wind level on this board is almost always backed by one model only.
#   That is now a published number where the Accuracy page said "unscored".
#
#   COLD. r is 0.986, but GFS runs +2.47 degC WARMER than IFS on the night
#   minimum. IFS already has a measured warm bias of +0.26 to +0.76 degC against
#   ERA5-Land, so GFS is warmer still and under-calls frost by more. Therefore
#   the cold lane is deliberately ASYMMETRIC: a warmer, quieter GFS is the
#   expected outcome and barely moves confidence, while a GFS that is colder than
#   IFS is strong corroboration. Treating the two directions alike would have
#   quietly talked the board out of frost warnings.
# ---------------------------------------------------------------------------

import logging
import time
from datetime import datetime, timedelta, timezone

import requests

from . import board_temp_models as btm
from . import district_reports as dr

log = logging.getLogger(__name__)

# ------------------------------------------------------------------ tier 1: GFS board-wide
# board hazard -> (GFS report key, short name, what the number is called)
PAIRS = {
    "cold": ("gfs_min_temp", "GFS", "lowest temperature"),
    "heat": ("gfs_heat_index", "GFS", "heat index"),
    "wind": ("gfs_gust", "GFS", "strongest gust"),
}
# Carried for the charts and the meteogram, but never used to judge a chip.
EXTRA_KEYS = ("gfs_temp_2m", "gfs_total_precip")
ALL_KEYS = tuple(v[0] for v in PAIRS.values()) + EXTRA_KEYS
SOURCE_IDS = ALL_KEYS

MEASURED_ON = "2026-12-10"
MEASURED_HOW = ("GFS 00Z against the same day's IFS run over 1,304 district-days (163 districts, "
                "8 days), both put on NCOP's own bands by the same area rule. Agreement is "
                "reported conditioned on at least one of the two models being above Normal, "
                "because unconditional agreement in a dry December says almost nothing.")

MEASURED_HOW_EXTRA = ("PMD WRF and NOAA GEFS against the same day's IFS run on 11 Dec 2026, "
                      "both sides read as the district MEAN and put on NCOP's own bands. These "
                      "two publish a district mean rather than a grid, so the board cannot re-run "
                      "its 10%-of-area rule over them; banding both means is the only like-for-"
                      "like comparison, and it is why their figures are not directly comparable "
                      "with the GFS rows above.")

# hazard -> measured agreement. `cond` is the share of district-days on which the two models
# picked the SAME band when either of them was above Normal; `within1` allows one band.
AGREE = {
    "cold": {"base": 38.5, "all": 81.7, "cond": 52.6, "within1": 90.2, "bias": +2.47,
             "r": 0.986, "unit": "°C", "n": 1304,
             "says": "When either model expects frost they pick the same band about half the time, "
                     "and are within one band nine times in ten. GFS is the warmer model, so it "
                     "under-calls frost by more than ECMWF already does."},
    "heat": {"base": 7.0, "all": 97.8, "cond": 68.8, "within1": 100.0, "bias": +0.09,
             "r": 0.983, "unit": "°C", "n": 1141,
             "says": "Both heat indices use the same Rothfusz regression and agree closely, but "
                     "this was measured in December, which is out of heat season."},
    "wind": {"base": 2.5, "all": 97.8, "cond": 9.4, "within1": 93.8, "bias": -8.27,
             "r": 0.557, "unit": "km/h", "n": 1304,
             "says": "When either model raises a gale the two pick the same band 9.4% of the time. "
                     "A wind level here is almost always one model's opinion."},
    "temp": {"base": 24.7, "all": 94.6, "cond": 78.0, "within1": 100.0, "bias": +0.96,
             "r": 0.990, "unit": "°C", "n": 1304,
             "says": "Daily mean temperature is the field the two models agree on best."},
    "rain": {"base": 6.1, "all": 96.2, "cond": 38.8, "within1": 95.0, "bias": -0.34,
             "r": 0.893, "unit": "mm", "n": 1304,
             "says": "Consistent with the roughly 50% false-alarm ratio measured against "
                     "reanalysis. Rain already carries four other cross-check models."},
}

# ------------------------------------------------------------------ the extra temperature models
# board_temp_models adds PMD WRF and NOAA GEFS to the cold and average-temperature lanes.
# Measured 11 Dec 2026 the same way as GFS above, except that both sides are the district MEAN
# put on NCOP's own bands - these two models publish a district mean, not a grid the board can
# re-run its 10%-of-area rule over, so banding both means is the only like-for-like comparison.
EXTRA_SOURCE = {"cold": ("ecmwf_min_temp", "lowest temperature"),
                "temp": ("ecmwf_temp_2m", "average temperature")}
EXTRA_AGREE = {
    ("cold", "PMD WRF"): {"base": 35.6, "all": 83.7, "cond": 54.3, "within1": 89.7, "bias": +0.35,
                          "r": 0.957, "mae": 2.40, "unit": "\u00b0C", "n": 326, "days": 2,
                          "says": "The only model measured here that does NOT run warm on Pakistan's "
                                  "coldest nights: +0.35 degC against ECMWF, where GFS is +2.47 and "
                                  "GEFS +2.85. At about 5.6 km it resolves valley floors that a 25 km "
                                  "grid averages away with the ridges above them, which is where cold "
                                  "air actually pools. It reaches only two days, so it speaks about "
                                  "today and tomorrow and then goes quiet."},
    ("temp", "PMD WRF"): {"base": 22.4, "all": 92.3, "cond": 65.8, "within1": 98.6, "bias": +1.24,
                          "r": 0.977, "mae": 1.96, "unit": "\u00b0C", "n": 326, "days": 2,
                          "says": "Agrees on the day's average temperature within one band almost "
                                  "always, running about 1.2 degC warmer than ECMWF."},
    ("cold", "NOAA GEFS"): {"base": 35.8, "all": 83.9, "cond": 54.9, "within1": 88.2, "bias": +2.85,
                            "r": 0.931, "mae": 4.31, "unit": "\u00b0C", "n": 1141, "days": 7,
                            "says": "Reaches 25 days, which no other model here does, but it is an "
                                    "ensemble MEAN - averaging the members flattens the extremes, and "
                                    "it is the warmest of the three on frost. Measured against a GEFS "
                                    "run that was itself already 10 days old, so read the bias as an "
                                    "upper bound on the disagreement, not as GEFS's own error."},
    ("temp", "NOAA GEFS"): {"base": 24.6, "all": 88.5, "cond": 53.4, "within1": 99.3, "bias": +0.22,
                            "r": 0.979, "mae": 1.67, "unit": "\u00b0C", "n": 1141, "days": 7,
                            "says": "Within one band on 99.3% of district-days, and the closest of the "
                                    "three on the average. Same 10-day-old-run caveat."},
}
# A model whose measured warm bias on frost is at least this big has an innocent explanation for
# being quiet about a cold night, and is saying something when it is colder than ECMWF anyway.
WARM_ON_FROST_DEGC = 1.0

# How far confidence may move. ADDITIVE, one term per model, on exactly the scale the rain
# consensus already uses (decision_board._models: 1 + 0.08 per agreeing model, -0.12 per
# dissenting one). Three models agreeing must count for more than one, and multiplying three
# factors together would have compounded instead of added.
UP_SAME = 0.08          # the other model picks the same band
UP_WITHIN1 = 0.04       # within one band
DOWN_QUIET = -0.12      # the other model sees nothing at all, and NCOP is at Advisory or worse
DOWN_QUIET_WARM = -0.04  # ... unless it is a measurably warm model being quiet about frost
UP_COLDER = 0.12        # a warm-biased model colder than ECMWF argues against its own bias
CONF_MIN, CONF_MAX = 0.30, 0.95


def _band_txt(spec, lvl):
    labels = spec.get("labels") or []
    return labels[lvl] if 0 <= lvl < len(labels) else str(lvl)


def _docs():
    """The GFS reports that are ready, keyed by report key. Never blocks the board."""
    out = {}
    for key in ALL_KEYS:
        try:
            code, doc = dr.report(key)
        except Exception as e:                      # noqa: BLE001 - a bad report is "no second opinion"
            log.warning("board models: %s unavailable: %s", key, e)
            out[key] = None
            continue
        out[key] = doc if code == 200 else None
    return out


def status_rows(docs=None):
    """One row per GFS report for the board's Sources tab."""
    docs = docs if docs is not None else _docs()
    rows = []
    for key in ALL_KEYS:
        doc = docs.get(key)
        hazard = next((h for h, v in PAIRS.items() if v[0] == key), None)
        label = f"{dr.GFS_LABEL[key]} (second model)"
        if not doc:
            rows.append({"id": key, "label": label, "state": "preparing", "as_of": None,
                         "detail": "the second model's district values are being prepared"})
            continue
        a = AGREE.get(hazard or ("rain" if key == "gfs_total_precip" else "temp"))
        detail = doc.get("source") or ""
        if a:
            detail += (f". Picks the same band as ECMWF {a['cond']:.1f}% of the time when either "
                       f"model is above Normal ({a['within1']:.1f}% within one band) over "
                       f"{a['n']} district-days; GFS runs {a['bias']:+.2f} {a['unit']} against it")
        rows.append({"id": key, "label": label, "state": "ok", "as_of": doc.get("run"),
                     "detail": detail})
    return rows


def levels_by_day(doc):
    """date -> (levels, values) for a GFS report, on the statistic its spec is graded on."""
    if not doc:
        return {}
    stat = "max" if (doc.get("spec") or {}).get("value") == "max" else "mean"
    return {f["date"]: (doc["records"][k].get("level") or [], doc["records"][k].get(stat) or [])
            for k, f in enumerate(doc.get("frames") or [])}


def _level_of(v, spec):
    """The band a single number falls in, on the spec's own bounds (cold bounds are negated)."""
    if v is None:
        return None
    x = -float(v) if spec.get("cold") else float(v)
    lvl = 0
    for k, b in enumerate(spec["bounds"], start=1):
        if x >= b:
            lvl = k
    return lvl


def extra_status_rows(extra):
    """One row per extra temperature model (PMD WRF, NOAA GEFS) for the board's Sources tab."""
    rows = []
    for name, _fn, about in btm.MODELS:
        g = (extra or {}).get(name) or {}
        state, doc = g.get("state") or "preparing", g.get("doc") or {}
        days = sorted(set(doc.get("cold") or {}) | set(doc.get("temp") or {}))
        detail = about
        if state == "ok":
            detail += f". {len(days)} day(s) of lowest and average temperature"
            a = EXTRA_AGREE.get(("cold", name))
            if a:
                detail += (f"; picks the same cold band as ECMWF {a['cond']:.1f}% of the time when "
                           f"either is above Normal ({a['within1']:.1f}% within one band) over "
                           f"{a['n']} district-days, running {a['bias']:+.2f} {a['unit']} against it")
        elif state == "stale":
            detail += f". Last run is {doc.get('stale_days', '?')} days old, so it is shown but not used"
        elif doc.get("error"):
            detail += f". {doc['error']}"
        rows.append({"id": f"temp_model_{name.lower().replace(' ', '_')}",
                     "label": f"{name} temperatures (second model)", "state": state,
                     "as_of": doc.get("run"), "detail": detail})
    return rows


def _extra_columns(extra, wanted=None):
    """{hazard: [(model name, spec, {date: [ECMWF means]}, {date: [model means]})]} for the ready models.

    `wanted` limits the work to hazards the board actually has chips for - without it this
    would fetch the average-temperature report on every build to answer a question no chip asks.
    """
    out = {}
    for hazard, (ec_key, _what) in EXTRA_SOURCE.items():
        if wanted is not None and hazard not in wanted:
            continue
        ready = [(name, g) for name, g in (extra or {}).items()
                 if (g or {}).get("state") == "ok" and (g.get("doc") or {}).get(hazard)]
        if not ready:
            continue
        try:
            code, ec = dr.report(ec_key)
        except Exception as e:                      # noqa: BLE001
            log.warning("board models: %s unavailable for the extra models: %s", ec_key, e)
            continue
        if code != 200:
            continue
        spec = ec["spec"]
        ec_mean = {f["date"]: (ec["records"][k].get("mean") or [])
                   for k, f in enumerate(ec.get("frames") or [])}
        out[hazard] = [(name, spec, ec_mean, g["doc"][hazard]) for name, g in ready]
    return out


def second_opinion(entries, status, today, note, docs=None, extra=None):
    """Annotate the board's cold, heat and wind chips with every second model that is ready,
    and move confidence once, by the sum of what they say.

    `entries` is the board's (district_index, entry) list; `note` is decision_board._note.
    Never appends an entry and never changes a level - see the module docstring.
    """
    docs = docs if docs is not None else _docs()
    extra = extra if extra is not None else btm.grids()
    status.extend(status_rows(docs))
    status.extend(extra_status_rows(extra))
    cols = _extra_columns(extra, {e["h"] for _i, e in entries})

    # GFS, prepared once per hazard rather than once per entry.
    gfs = {}
    for hazard, (key, short, what) in PAIRS.items():
        doc = docs.get(key)
        if doc:
            gfs[hazard] = (short, what, doc["spec"], levels_by_day(doc))

    touched, said = 0, 0
    for i, e in entries:
        hazard = e["h"]
        if e.get("src") != "ECMWF IFS" or e.get("day") is None:
            continue
        if hazard not in gfs and hazard not in cols:
            continue
        day = (today + timedelta(days=int(e["day"]))).isoformat()
        mine = int(e["lvl"])
        delta, words = 0.0, []

        if hazard in gfs:
            short, what, spec, by_day = gfs[hazard]
            lv, vals = by_day.get(day, ([], []))
            if i < len(lv) and i < len(vals) and lv[i] is not None and vals[i] is not None \
                    and int(lv[i]) >= 0:
                d, why = _verdict(hazard, short, int(lv[i]), mine)
                delta += d
                words.append(f"{short} {what} {float(vals[i]):.1f} {spec['unit']} "
                             f"({_band_txt(spec, int(lv[i]))}) {why}")

        for name, spec, ec_mean, mdoc in cols.get(hazard, []):
            mv = (mdoc.get(day) or [])
            ev = (ec_mean.get(day) or [])
            if i >= len(mv) or i >= len(ev) or mv[i] is None or ev[i] is None:
                continue
            # Band BOTH means, which is how the agreement above was measured. Comparing this
            # model's banded mean against the chip's own area-share level would be comparing
            # two different rules and calling the difference a disagreement.
            m_lvl, e_lvl = _level_of(mv[i], spec), _level_of(ev[i], spec)
            d, why = _verdict(hazard, name, m_lvl, e_lvl)
            delta += d
            words.append(f"{name} {EXTRA_SOURCE[hazard][1]} {float(mv[i]):.1f} {spec['unit']} "
                         f"({_band_txt(spec, m_lvl)}) {why}")

        if words:
            e["conf"] = round(min(CONF_MAX, max(CONF_MIN, float(e["conf"]) * (1.0 + delta))), 2)
            # Short on purpose. The agreement figures are the SAME sentence for every entry
            # of a hazard, so they are published once in the board document (report() ->
            # doc["models"]) and the reader joins them up. Repeating them here put about
            # 100 kB of identical prose on 517 entries, in a payload the board re-fetches
            # every ten minutes.
            note(e, "; ".join(words))
            touched += 1
            said += len(words)
    if touched:
        log.info("board models: %d second-model opinions on %d entries", said, touched)
    return touched


def _warm_on_frost(hazard, model):
    """Is this model known to run warm on frost, so that its silence has an innocent excuse?"""
    if hazard != "cold":
        return False
    if model in ("GFS", "NOAA GFS"):
        return AGREE["cold"]["bias"] >= WARM_ON_FROST_DEGC
    a = EXTRA_AGREE.get(("cold", model))
    return bool(a) and a["bias"] >= WARM_ON_FROST_DEGC


def _verdict(hazard, model, theirs, mine):
    """(how much this one model moves confidence, how to say it) - see the constants above."""
    gap = abs(theirs - mine)
    if hazard == "cold" and theirs > mine and _warm_on_frost(hazard, model):
        # This model is measurably the warmer one on frost, so when it is colder than ECMWF
        # anyway it is pushing against its own bias. That is worth more than a plain match.
        return UP_COLDER, "is colder than ECMWF, against its own measured warm bias"
    if gap == 0:
        return UP_SAME, "agrees"
    if gap == 1:
        return UP_WITHIN1, "is within one band"
    if theirs == 0 and mine >= 2:
        if _warm_on_frost(hazard, model):
            return DOWN_QUIET_WARM, "sees nothing, which is its measured habit on frost"
        return DOWN_QUIET, "sees nothing"
    return 0.0, "differs"


ALSO = {"temp": ("gfs_temp_2m", "GFS", "average temperature"),
        "rain": ("gfs_total_precip", "GFS", "rain")}


def envelope(hazard, district_i, days, docs=None, extra_cols=None):
    """Every second model's per-day value for one district: the extra lines on a forecast chart.

    Returns a list of {"m": model name, "v": [value per day]}, or None. Values only, no level
    array: the second model's BAND is already stated in words on every chip it touched
    (second_opinion writes the note), so carrying it again for every district, day and model
    would add tens of kilobytes to a payload the board re-fetches every ten minutes, to say
    the same thing twice.
    """
    out = []
    pair = PAIRS.get(hazard) or ALSO.get(hazard)
    if pair:
        docs = docs if docs is not None else _docs()
        doc = docs.get(pair[0])
        if doc:
            by_day = levels_by_day(doc)
            vs, any_val = [], False
            for d in days:
                _lv, vals = by_day.get(d, ([], []))
                if district_i < len(vals) and vals[district_i] is not None:
                    any_val = True
                    vs.append(round(float(vals[district_i]), 1))
                else:
                    vs.append(None)
            if any_val:
                out.append({"m": pair[1], "v": vs})
    for name, _spec, _ec_mean, mdoc in (extra_cols or {}).get(hazard, []):
        vs, any_val = [], False
        for d in days:
            col = mdoc.get(d) or []
            if district_i < len(col) and col[district_i] is not None:
                any_val = True
                vs.append(round(float(col[district_i]), 1))
            else:
                vs.append(None)
        if any_val:
            out.append({"m": name, "v": vs})
    return out or None


def chart_columns(extra=None):
    """The extra models' columns for the charts, for both temperature lanes at once."""
    return _extra_columns(extra if extra is not None else btm.grids(), set(EXTRA_SOURCE))


def report():
    """The measured agreement table, for the board's Accuracy tab."""
    rows = [{"h": h, "m": "GFS", **v} for h, v in AGREE.items()]
    rows += [{"h": h, "m": m, **v} for (h, m), v in EXTRA_AGREE.items()]
    # Snow is published apart from the table on purpose. The table's columns are band
    # agreement on an AMOUNT, and snow's two usable checks are not that: one is a share of
    # the precipitation and the other is a count of centres. Forcing them into the same
    # columns would have made both look like something they are not measurements of.
    from . import board_snow_models as bsm
    return {"measured_on": MEASURED_ON, "how": MEASURED_HOW, "how_extra": MEASURED_HOW_EXTRA,
            "rows": rows,
            "snow": {"measured_on": bsm.MEASURED_ON, **bsm.MEASURED, "cites": list(bsm.CITES)},
            "note": ("Read the conditional column, not the raw one. Unconditional agreement "
                     "between two models over a dry Pakistan is as misleading as an "
                     "unconditional hit rate - the same trap that once scored rain at 99.97%."),
            "gaps": [
                "The snow AMOUNT has no second model, and that is now a measured refusal "
                "rather than a missing feature. Snow has gained a second model for its FORM "
                "(PMD WRF, r 0.928) and for WHETHER IT SNOWS AT ALL (five other centres), but "
                "where two models both have snow their amounts barely correlate: r 0.164 GFS, "
                "0.162 ICON, 0.164 GEM, -0.014 UKMO, 0.024 JMA, 0.323 PMD WRF, and GDPS failed "
                "the same test earlier at r 0.15-0.40. NOAA's GFS0P25 on Earth Engine publishes "
                "no snowfall band at all. How much snow falls stays ECMWF's alone.",
                "Thunderstorms have no second model: GFS0P25 publishes no CAPE.",
                "The 24-hour extreme low and high temperature layers (GDFS TMIN2M / TMAX2M) were "
                "measured on 11 Dec 2026 and rejected: 13 and 17 frames over nine days at "
                "irregular hours, with no frames at all for 14 or 15 December, and no stated "
                "24-hour window. They are good map layers and a bad daily series.",
                "PMD WRF reaches two days, so days three to seven on the cold chart carry fewer "
                "models than days one and two.",
            ],
            "cites": [
                "Hagedorn, Doblas-Reyes & Palmer (2005), Tellus A 57(3), 219-233 - why a "
                "multi-model ensemble beats the best single model.",
                "Park, Buizza & Leutbecher (2008), QJRMS 134(637), 2029-2050 - the same result "
                "in the medium range, measured on TIGGE.",
                "Bougeault et al. (2010), BAMS 91(8), 1059-1072 - the TIGGE multi-centre archive.",
                "WMO-No. 1091 (2012), Guidelines on Ensemble Prediction Systems and Forecasting - "
                "reading spread as uncertainty, and its limits.",
                "Mass et al. (2002), BAMS 83(3), 407-430 - finer grids sharpen the terrain-driven "
                "detail that matters here, which is why a 5.6 km model is kept even though it "
                "reaches only two days.",
            ]}


# ------------------------------------------------------------------ tier 2: the meteogram
METEO_URL = "https://api.open-meteo.com/v1/forecast"
METEO_TIMEOUT = 30
METEO_CACHE_S = 3 * 3600
METEO_PAST_DAYS = 7
METEO_FCST_DAYS = 8
METEO_MAX_CACHE = 48            # districts kept in memory at once; the rest are re-fetched

# (api id, short name, who runs it). ECMWF first: it is the board's own model, the line the
# others are read against.
CENTRES = (
    ("ecmwf_ifs025", "ECMWF", "ECMWF IFS 0.25 deg - the model the board's own levels come from"),
    ("gfs_seamless", "GFS", "NOAA GFS (United States)"),
    ("icon_seamless", "ICON", "DWD ICON (Germany)"),
    ("gem_seamless", "GEM", "Environment Canada GEM"),
    ("ukmo_seamless", "UKMO", "UK Met Office Unified Model"),
    ("jma_seamless", "JMA", "Japan Meteorological Agency GSM"),
)
# Measured 10 Dec 2026: JMA returned 0 of 15 days for gusts and for CAPE, every other centre
# returned a full series. A centre missing a variable is left out of it, not read as zero.
NO_VARIABLE = {"jma_seamless": ("wind", "cape")}

# (name, Open-Meteo daily field, board hazard, the band spec to read it on)
METEO_VARS = (
    ("tmin", "temperature_2m_min", "cold", "MINTEMP"),
    ("tmax", "temperature_2m_max", "heat", None),
    ("rain", "precipitation_sum", "rain", "RAIN"),
    ("snow", "snowfall_sum", "snow", "SNOW"),
    ("wind", "wind_gusts_10m_max", "wind", "STORM"),
    ("cape", "cape_max", "storm", "CAPE"),
)
# "Total precipitation", not "Rain": Open-Meteo's precipitation_sum includes melted snow,
# whereas the board's own rain lane takes the snow out and puts it on the snow lane. Calling
# this panel "Rain" would have shown 8.5 mm beside a rain chip reading 0.0 mm on the same day
# in Skardu, when the difference was entirely snow (measured 10 Dec 2026).
METEO_LABEL = {"tmin": "Lowest temperature", "tmax": "Highest temperature",
               "rain": "Total precipitation (rain and melted snow)",
               "snow": "New snow", "wind": "Strongest gust", "cape": "Thunderstorm fuel"}

# The measured point-vs-area sampling floor, in each spec's own unit: the SAME model run
# through both samplings differed by this much over 1,304 district-days (10 Dec 2026). A
# difference smaller than this says only that the centres were sampled in different places.
SAMPLING_FLOOR = {"tmin": 2.12, "tmax": 3.01, "rain": 0.54, "snow": 0.26, "wind": 8.00,
                  "cape": 78.5}

# CAPE is the weakest comparison on the page and says so. Measured the same way as the rest
# (ECMWF through both samplings, 815 district-days, 10 Dec 2026): MAE 78.5 J/kg, bias
# -72.2 J/kg, r 0.787, with a median absolute difference of only 22 J/kg. But the medians
# themselves were 56 J/kg for NCOP against 10 J/kg for the point API, which is too large a
# gap to be sampling alone: NCOP grades MOST-UNSTABLE CAPE and the point API does not publish
# which CAPE it serves. So this floor mixes a sampling difference with a DEFINITION
# difference, and a CAPE disagreement between centres means less than the others do.
CAPE_CAVEAT = ("The centres may not all mean the same CAPE - NCOP grades most-unstable CAPE, and "
               "the point service does not publish which it serves. Measured against NCOP's own "
               "field the offset was -72 J/kg, about a quarter of the first band, so read the "
               "shape of these lines rather than their exact height.")

# Open-Meteo reports fresh snow in CENTIMETRES while NCOP's snow bands are millimetres of
# melted water. district_reports.SNOW already notes that 1 mm w.e. is about 1 cm of fresh
# snow; running the same model through both samplings confirmed it at bias -0.08 and MAE 0.26,
# so the two really can be read on one scale. Said out loud because it is an assumption.
SNOW_NOTE = ("Fresh snow in centimetres is read on NCOP's millimetres-of-water bands, which holds "
             "because fresh snow is about a tenth the density of water (measured agreement: bias "
             "-0.08, MAE 0.26 over 1,304 district-days)")

PAST_NOTE = ("The days before today are each centre's own analysis of what happened, not a gauge "
             "reading. The centres differ there too, and that difference is itself a measure of "
             "how well last week is known.")
POINT_NOTE = ("Sampled at this district's centroid, while the board's own levels are the worst "
              "band covering a tenth of the district's AREA. The same model run through both "
              "samplings differed by 2.1 °C on the night minimum and 8.0 km/h on gusts, so a "
              "small difference here is sampling rather than disagreement.")

# ------------------------------------------------------------------ the detail panels
# One centre, one extra request, measured at 1.6 kB and 0.6 s with no missing days (11 Dec
# 2026). These quantities are not multi-model comparisons - they are the texture of the week,
# and asking six centres for them would multiply the cost of the page for no extra reading.
# ECMWF is the one asked because it is the model the board's own levels come from.
DETAIL_MODEL = "ecmwf_ifs025"
DETAIL_VARS = (
    ("pop", "precipitation_probability_max", "Chance of precipitation", "%",
     "The highest hourly chance of any precipitation during the day."),
    ("wet", "precipitation_hours", "Hours with precipitation", "h",
     "How long it falls for, which is what decides whether a road washes or merely wets."),
    ("rh", "relative_humidity_2m_mean", "Humidity, daily average", "%",
     "High humidity holds heat in at night and fog in at dawn."),
    ("rhmin", "relative_humidity_2m_min", "Humidity at its driest", "%",
     "The afternoon low. Below about 30% with wind is fire weather."),
    ("dew", "dew_point_2m_mean", "Dew point", "\u00b0C",
     "How much water the air actually holds. A dew point near the night minimum means fog or dew."),
    ("wind10", "wind_speed_10m_max", "Strongest sustained wind", "km/h",
     "The sustained wind, not the gust - what a crane or a tent feels all day."),
    ("dir", "wind_direction_10m_dominant", "Wind from", "\u00b0",
     "The direction the day's wind mostly comes from."),
    ("cloud", "cloud_cover_mean", "Cloud cover", "%",
     "Cloud keeps the day cool and the night warm, so it matters to both heat and frost."),
)

# ---- chance of snow
# Read straight off the six centres already on the page: the share of them forecasting
# measurable snow is an ensemble probability, which is how operational probabilities are
# produced from a multi-model set in the first place (WMO-No. 1091, 2012). Nothing new is
# fetched for it. The temperature cross-check uses the rain-snow threshold of Jennings et al.
# (2018), who put the 50% point near 1.0 degC in the mean while showing it varies by several
# degrees between regions - which is exactly why it is shown as a cross-check and not as the
# answer.
SNOW_TRACE_CM = 0.1
RAIN_SNOW_C = 1.0
SNOW_CHANCE_NOTE = ("The share of the centres on this page forecasting measurable snow that day, "
                    "which is how a probability is made from a set of models. The cross-check is "
                    "the share whose day sits at or below the 1.0 \u00b0C rain-snow threshold "
                    "(Jennings et al. 2018): precipitation with the temperature above it falls as "
                    "rain even in a snow district.")

# ---- the climatological normal (NASA POWER)
# POWER serves OBSERVED and reanalysed meteorology, never a forecast. It is on this page as the
# normal for the time of year, so an operator can see whether the week ahead is unusual at all -
# the anomaly-against-normal framing every national service uses. Monthly means from MERRA-2
# over January 2001 - December 2025 (25 years), measured at 2.0 kB and 1.0-1.5 s.
POWER_URL = "https://power.larc.nasa.gov/api/temporal/climatology/point"
POWER_TIMEOUT = 20
POWER_CACHE_S = 30 * 24 * 3600      # a 25-year normal does not change; this is just a bound
POWER_MAX_CACHE = 200
# T2M_MAX and T2M_MIN are deliberately NOT requested. Measured for Lahore on 11 Dec 2026 they
# came back as 29.63 and 1.30 degC for December and 50.61 and -1.17 degC for the year, which
# are the extremes of the 25-year record, not the mean daily maximum and minimum (Lahore's
# December mean daily maximum is about 21 degC). POWER's own longname, "Temperature at 2
# Meters Maximum", does not say which it is. An unlabelled record drawn as a normal would be
# worse than no line at all.
POWER_VARS = (("t2m", "T2M", "Normal temperature", "\u00b0C", "tmin,tmax"),
              ("rain", "PRECTOTCORR", "Normal precipitation", "mm/day", "rain"),
              ("rh", "RH2M", "Normal humidity", "%", "rh,rhmin"),
              ("wind", "WS10M", "Normal wind", "km/h", "wind10"))
POWER_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
                "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
POWER_NOTE = ("NASA POWER monthly normals (MERRA-2, January 2001 - December 2025). These are what "
              "this place is usually like in this month, measured - not a forecast. They are here "
              "so an unusual week looks unusual.")

# MERRA-2 runs on a 0.5 x 0.625 degree grid, so one cell averages a whole valley together with
# the ridges above it. Measured 11 Dec 2026, POWER's own DAILY temperature against ECMWF's
# analysis for the same ten days at the same points: Karachi +1.6, Lahore +2.0, Multan +1.4 and
# Quetta +0.4 degC - but Gilgit -16.6, Chitral -18.3, Skardu -13.6 and Murree +8.1 degC. The
# error runs both ways (Murree's cell is LOWER than the hill station) and height alone does not
# predict it: Quetta at 1,658 m is fine while Chitral at 1,498 m is 18 degC out. So every
# district is checked against what the centres on its own page actually analysed, and a cell
# that does not represent this point is dropped rather than drawn.
POWER_DAILY_URL = "https://power.larc.nasa.gov/api/temporal/daily/point"
NORMAL_MAX_OFFSET_C = 5.0       # well above ten-day weather noise, well below the artefact
NORMAL_MIN_DAYS = 4
POWER_UNUSABLE = ("Dropped for this district. NASA POWER's grid cell does not sit at this "
                  "point's elevation: its own daily temperature for the past week is {off:+.1f} "
                  "\u00b0C from what the forecast centres analysed here, and a half-degree cell "
                  "that averages a valley with the ridges above it gets the normal wrong by up "
                  "to 18 \u00b0C in Pakistan's mountains (measured 11 Dec 2026). A wrong normal "
                  "is worse than none.")

_POWER = {}            # (lat, lon) -> (at, climatology)
_POFF = {}             # (lat, lon) -> (at, offset degC or None)
_METEO = {}            # (lat, lon) -> (at, doc)


class MeteoQuotaExceeded(Exception):
    """Open-Meteo's free daily allowance is spent (HTTP 429).

    A normal, expected condition rather than a fault: the allowance is 10,000 units a day and one
    meteogram is about 70, so a day of heavy use reaches it. Raised as its own type so the view
    can say what happened and when it clears, instead of putting a raw HTTPError in the response.
    """

    def __init__(self, retry_after=None):
        self.retry_after = retry_after
        super().__init__("the free daily allowance of the forecast point service is spent")


def _until_utc_midnight():
    """Seconds until Open-Meteo's daily counter resets (00:00 UTC)."""
    now = datetime.now(timezone.utc)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return int((nxt - now).total_seconds())


def _bounded(cache, limit):
    if len(cache) >= limit:
        for k in sorted(cache, key=lambda k: cache[k][0])[:len(cache) // 2]:
            cache.pop(k, None)


def _power_offset(lat, lon, observed, session=None):
    """How far POWER's own grid cell sits from this point, in degC, or None if unknown.

    `observed` is {date: temperature} for the days the page already shows as analysed. The
    same quantity, the same place and the same days on both sides, so what is left is the
    cell's elevation mismatch - not a weather anomaly and not a model difference.
    """
    ckey = (round(float(lat), 1), round(float(lon), 1))
    hit = _POFF.get(ckey)
    if hit and time.time() - hit[0] < POWER_CACHE_S:
        return hit[1]
    days = sorted(d for d, v in (observed or {}).items() if v is not None)
    if len(days) < NORMAL_MIN_DAYS:
        return None
    off = None
    try:
        get = (session or requests).get
        r = get(POWER_DAILY_URL, timeout=POWER_TIMEOUT,
                headers={"User-Agent": "ncop-early-warning/1.0"},
                params={"parameters": "T2M", "community": "AG",
                        "latitude": f"{float(lat):.3f}", "longitude": f"{float(lon):.3f}",
                        "start": days[0].replace("-", ""), "end": days[-1].replace("-", ""),
                        "format": "JSON"})
        r.raise_for_status()
        got = (((r.json() or {}).get("properties") or {}).get("parameter") or {}).get("T2M") or {}
        pairs = [(float(v), float(observed[f"{k[:4]}-{k[4:6]}-{k[6:]}"]))
                 for k, v in got.items()
                 if float(v) > -900 and observed.get(f"{k[:4]}-{k[4:6]}-{k[6:]}") is not None]
        if len(pairs) >= NORMAL_MIN_DAYS:
            off = sum(a - b for a, b in pairs) / len(pairs)
    except Exception as e:                            # noqa: BLE001
        log.info("board models: NASA POWER daily check unavailable: %s", e)
        return None
    _bounded(_POFF, POWER_MAX_CACHE)
    _POFF[ckey] = (time.time(), off)
    return off


def normals(lat, lon, month=None, session=None, observed=None):
    """The climatological normal for this point and month, or None. Never raises."""
    ckey = (round(float(lat), 1), round(float(lon), 1))
    hit = _POWER.get(ckey)
    if hit and time.time() - hit[0] < POWER_CACHE_S:
        got = hit[1]
    else:
        try:
            get = (session or requests).get
            r = get(POWER_URL, timeout=POWER_TIMEOUT,
                    headers={"User-Agent": "ncop-early-warning/1.0"},
                    params={"parameters": ",".join(v[1] for v in POWER_VARS), "community": "AG",
                            "latitude": f"{float(lat):.3f}", "longitude": f"{float(lon):.3f}",
                            "format": "JSON"})
            r.raise_for_status()
            got = ((r.json() or {}).get("properties") or {}).get("parameter") or {}
        except Exception as e:                        # noqa: BLE001 - no normal is not a failure
            log.info("board models: NASA POWER normals unavailable: %s", e)
            return None
        _bounded(_POWER, POWER_MAX_CACHE)
        _POWER[ckey] = (time.time(), got)
    mon = POWER_MONTHS[(month or datetime.now(timezone.utc).month) - 1]
    out = {}
    for key, pname, label, unit, applies in POWER_VARS:
        raw = (got.get(pname) or {}).get(mon)
        if raw is None or float(raw) <= -900:         # POWER's own fill value
            continue
        v = float(raw) * (3.6 if key == "wind" else 1.0)     # WS10M is m/s, the page is km/h
        out[key] = {"v": round(v, 1), "label": label, "unit": unit,
                    "applies": applies.split(",")}
    if not out:
        return None
    off = _power_offset(lat, lon, observed, session)
    if off is not None and abs(off) > NORMAL_MAX_OFFSET_C:
        return {"month": mon, "values": {}, "usable": False, "checked": True,
                "offset": round(off, 1),
                "note": POWER_UNUSABLE.format(off=off),
                "source": "NASA POWER climatology (MERRA-2, 2001-2025)"}
    return {"month": mon, "values": out, "usable": True,
            "offset": None if off is None else round(off, 1),
            "checked": off is not None,
            "note": POWER_NOTE + (f" Checked against this district's own analysed week: POWER's "
                                  f"cell sits {off:+.1f} \u00b0C from it, inside the "
                                  f"{NORMAL_MAX_OFFSET_C:.0f} \u00b0C the elevation check allows."
                                  if off is not None else
                                  " Not checked against this district's analysed week - read the "
                                  "temperature normal as approximate."),
            "source": "NASA POWER climatology (MERRA-2, 2001-2025)"}





def _spec(name):
    which = dict((v[0], v[3]) for v in METEO_VARS).get(name)
    return getattr(dr, which) if which else None


def meteogram(lat, lon, name=None, session=None):
    """Every centre's own series for ONE point: the past week and the week ahead.

    Deliberately per district and on request. The whole array for every district would be
    megabytes inside the board payload and tens of thousands of units of Open-Meteo's daily
    allowance; one district is about 70 units and roughly 16 kB.
    """
    ckey = (round(float(lat), 2), round(float(lon), 2))
    hit = _METEO.get(ckey)
    if hit and time.time() - hit[0] < METEO_CACHE_S:
        return hit[1]
    # The allowance is Open-Meteo's DAILY one and every part of NCOP shares it, so if the heat
    # watch has already discovered it is spent there is no point in this lane finding out again.
    # An expired meteogram is still a true record of what the centres published, so it is served
    # with its age rather than spending a request that is certain to fail.
    try:
        from .views import _om_quota_blocked, _om_quota_note
        spent = _om_quota_blocked()
    except Exception:                                # noqa: BLE001 - the gate is an optimisation
        spent, _om_quota_note = False, lambda: ""
    if spent:
        if hit:
            doc = dict(hit[1])
            doc["stale_seconds"] = int(time.time() - hit[0])
            doc["stale_note"] = ("The point service is out of free allowance for today, so this is "
                                 "the last reading NCOP took rather than a fresh one.")
            return doc
        return _metno_or_raise(lat, lon, name, session,
                               MeteoQuotaExceeded(retry_after=_until_utc_midnight()))
    get = (session or requests).get
    r = get(METEO_URL, timeout=METEO_TIMEOUT,
            headers={"User-Agent": "ncop-early-warning/1.0"},
            params={"latitude": f"{float(lat):.3f}", "longitude": f"{float(lon):.3f}",
                    "daily": ",".join(v[1] for v in METEO_VARS),
                    "models": ",".join(c[0] for c in CENTRES),
                    "past_days": METEO_PAST_DAYS, "forecast_days": METEO_FCST_DAYS,
                    "timezone": "UTC"})
    if r.status_code == 429:
        # Record it centrally, so the heat watch and every other caller stop asking too.
        try:
            from .views import _om_note_quota
            _om_note_quota(r)
        except Exception:                            # noqa: BLE001
            pass
        # Out of allowance. A meteogram from this morning is still a true record of what the
        # centres published, so an EXPIRED one is served with its age rather than nothing at all -
        # and only when there is none does the card get told why there is no curve.
        if hit:
            doc = dict(hit[1])
            doc["stale_seconds"] = int(time.time() - hit[0])
            doc["stale_note"] = ("The point service is out of free allowance for today, so this is "
                                 "the last reading NCOP took rather than a fresh one.")
            return doc
        try:
            wait = int(r.headers.get("Retry-After") or 0)
        except (TypeError, ValueError):
            wait = 0
        return _metno_or_raise(lat, lon, name, session,
                               MeteoQuotaExceeded(retry_after=wait or _until_utc_midnight()))
    r.raise_for_status()
    js = r.json()
    if isinstance(js, list):
        js = js[0] if js else {}
    daily = js.get("daily") or {}
    days = daily.get("time") or []
    if not days:
        raise RuntimeError("the forecast service returned no days")
    today = datetime.now(timezone.utc).date().isoformat()
    doc = {"days": days, "today": today,
           "first_forecast": days.index(today) if today in days else METEO_PAST_DAYS,
           "name": name, "lat": js.get("latitude"), "lon": js.get("longitude"),
           "elevation_m": js.get("elevation"),
           "centres": [{"m": short, "about": about} for _id, short, about in CENTRES],
           "vars": [], "series": {},
           "past_note": PAST_NOTE, "point_note": POINT_NOTE,
           "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    for vname, field, hazard, _which in METEO_VARS:
        sp = _spec(vname)
        rows = {}
        for mid, short, _about in CENTRES:
            if vname in NO_VARIABLE.get(mid, ()):
                continue
            col = daily.get(f"{field}_{mid}")
            if not col or all(x is None for x in col):
                continue
            rows[short] = [None if x is None else round(float(x), 1) for x in col]
        if not rows:
            continue
        doc["series"][vname] = rows
        doc["vars"].append({
            "k": vname, "label": METEO_LABEL[vname], "h": hazard,
            "unit": (sp or {}).get("unit") or "°C",
            # Cold bands are held negated in district_reports; published here as real
            # temperatures, for the same reason the board's own charts do it.
            "bounds": ([-b for b in sp["bounds"]] if sp and sp.get("cold")
                       else list((sp or {}).get("bounds") or [])),
            "colors": list((sp or {}).get("colors") or []),
            "labels": list((sp or {}).get("labels") or []),
            "cold": bool(sp and sp.get("cold")),
            "floor": SAMPLING_FLOOR.get(vname),
            "note": SNOW_NOTE if vname == "snow" else CAPE_CAVEAT if vname == "cape" else None})
    doc["chance"] = _snow_chance(doc)
    doc["detail"] = _detail(lat, lon, days, session)
    doc["normals"] = normals(lat, lon, session=session, observed=_observed_means(doc))
    # Bounded on purpose: 163 districts x ~20 kB would sit in memory for ever otherwise.
    _bounded(_METEO, METEO_MAX_CACHE)
    _METEO[ckey] = (time.time(), doc)
    return doc



# --------------------------------------------------------------- the keyless fallback
# WHY. The meteogram's six centres come from Open-Meteo, whose free allowance is 10,000 units
# a day and is shared by every part of NCOP. When it is spent, every district card in the
# board answered HTTP 503 and drew nothing at all for the rest of the day - which is a blank
# chart where there is in fact a perfectly good forecast to be had.
#
# WHAT IT CAN HONESTLY SAY. MET Norway's Locationforecast is keyless, open-licence and has no
# daily allowance, but it is ONE deterministic model, not six, so the spread - which is the
# whole point of a meteogram - is gone and the card says so. Measured 21 Dec 2026 at a
# Pakistani point (33.9 N, 73.9 E): 89 steps reaching 9 days, carrying air_temperature and
# precipitation_amount, and NO wind_speed_of_gust at all (0 of 89 steps). So the fallback
# publishes lowest temperature, highest temperature and total precipitation, and leaves the
# gust, snow and CAPE panels out rather than filling them from something they do not measure.
# Mean wind is NOT a gust and would read a whole band low against the board's gale thresholds.
METNO_FC_URL = "https://api.met.no/weatherapi/locationforecast/2.0/complete"
METNO_FC_UA = "NCOP/1.0 (National Common Operating Picture; operational multi-hazard monitoring)"
METNO_FC_ATTRIB = "MET Norway Locationforecast 2.0 (api.met.no), NLOD / CC BY 4.0"
METNO_FC_TIMEOUT = 20
METNO_FC_VARS = (("tmin", "Lowest temperature"), ("tmax", "Highest temperature"),
                 ("rain", "Total precipitation"))


def _metno_days(series, tz=timezone.utc):
    """Daily lowest, highest and total precipitation, bucketed by date in `tz`.

    The meteogram asks Open-Meteo for UTC days, so these are bucketed the same way or the two
    could not be compared - hence the UTC default, which is what the meteogram still gets.
    Precipitation is taken from the window each step actually covers - next_1_hours while the
    series is hourly, next_6_hours once it goes six-hourly - chosen by the gap to the NEXT
    step, so no hour is counted twice and none is missed.

    `tz` exists because not every caller wants UTC days. HeatwaveDetailView asks Open-Meteo
    for Asia/Karachi days, and a UTC day cuts at 05:00 PKT, which would put five hours of the
    previous Pakistani afternoon into the wrong bucket and read as a warm night. That caller
    passes PKT so its fallback lines up with the days it would otherwise have served, rather
    than relabelling UTC days as local ones.
    """
    out = {}
    for i, st in enumerate(series):
        try:
            t = datetime.fromisoformat(st["time"].replace("Z", "+00:00"))
        except Exception:                                # noqa: BLE001
            continue
        day = out.setdefault(t.astimezone(tz).date().isoformat(),
                             {"t": [], "p": 0.0, "seen": False})
        det = ((st.get("data") or {}).get("instant") or {}).get("details") or {}
        if det.get("air_temperature") is not None:
            day["t"].append(float(det["air_temperature"]))
        gap = None
        if i + 1 < len(series):
            try:
                nxt = datetime.fromisoformat(series[i + 1]["time"].replace("Z", "+00:00"))
                gap = round((nxt - t).total_seconds() / 3600)
            except Exception:                            # noqa: BLE001
                gap = None
        blk = {1: "next_1_hours", 6: "next_6_hours"}.get(gap)
        amt = (((st.get("data") or {}).get(blk) or {}).get("details") or {}).get("precipitation_amount") if blk else None
        if amt is not None:
            day["p"] += float(amt)
            day["seen"] = True
    return out


def metno_meteogram(lat, lon, name=None, session=None):
    """One centre's meteogram from MET Norway, for when Open-Meteo has nothing left to give."""
    get = (session or requests).get
    r = get(METNO_FC_URL, timeout=METNO_FC_TIMEOUT,
            headers={"User-Agent": METNO_FC_UA, "Accept": "application/json"},
            params={"lat": round(float(lat), 4), "lon": round(float(lon), 4)})
    r.raise_for_status()
    series = ((r.json().get("properties") or {}).get("timeseries") or [])
    if not series:
        raise RuntimeError("MET Norway returned no steps")
    by_day = _metno_days(series)
    # A part-day at either end would read as a cold day or a dry one. Only days with a full
    # set of readings are published; the first step is usually mid-morning, so today goes.
    days = [d for d in sorted(by_day) if len(by_day[d]["t"]) >= 4]
    if not days:
        raise RuntimeError("MET Norway returned no whole days")
    rows = {"tmin": [], "tmax": [], "rain": []}
    for d in days:
        rows["tmin"].append(round(min(by_day[d]["t"]), 1))
        rows["tmax"].append(round(max(by_day[d]["t"]), 1))
        rows["rain"].append(round(by_day[d]["p"], 1) if by_day[d]["seen"] else None)
    today = datetime.now(timezone.utc).date().isoformat()
    doc = {"days": days, "today": today,
           "first_forecast": days.index(today) if today in days else 0,
           "name": name, "lat": float(lat), "lon": float(lon), "elevation_m": None,
           "centres": [{"m": "MET", "about": "MET Norway Locationforecast (the only centre "
                                             "available while the point service is out of "
                                             "allowance)"}],
           "vars": [], "series": {}, "chance": None, "detail": None, "normals": None,
           "fallback": "met_no", "attribution": METNO_FC_ATTRIB,
           "fallback_note": ("Open-Meteo is out of free allowance for today, so this is ONE "
                             "model (MET Norway) instead of six. There is no spread to read "
                             "here, and gusts, snow and thunderstorm energy are missing "
                             "because MET Norway does not publish them for this point. The "
                             "board's own lanes are unaffected."),
           "past_note": PAST_NOTE, "point_note": POINT_NOTE,
           "built_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    for vname, label in METNO_FC_VARS:
        if all(x is None for x in rows[vname]):
            continue
        sp = _spec(vname)
        doc["series"][vname] = {"MET": rows[vname]}
        doc["vars"].append({
            "k": vname, "label": label,
            "h": {"tmin": "cold", "tmax": "heat", "rain": "rain"}[vname],
            "unit": (sp or {}).get("unit") or "\u00b0C",
            "bounds": ([-b for b in sp["bounds"]] if sp and sp.get("cold")
                       else list((sp or {}).get("bounds") or [])),
            "colors": list((sp or {}).get("colors") or []),
            "labels": list((sp or {}).get("labels") or []),
            "cold": bool(sp and sp.get("cold")),
            "floor": SAMPLING_FLOOR.get(vname), "note": None})
    if not doc["vars"]:
        raise RuntimeError("MET Norway gave no usable series")
    return doc


def _metno_or_raise(lat, lon, name, session, exc):
    """MET Norway, or the original failure if it cannot answer either.

    Reached only once Open-Meteo has nothing left. One keyless model is a long way short of
    six, but it is a forecast, and a card that draws one labelled curve is worth more to a
    duty officer than a card that draws nothing until midnight UTC.
    """
    try:
        return metno_meteogram(lat, lon, name=name, session=session)
    except Exception:                                    # noqa: BLE001 - the fallback is a bonus
        log.info("board models: MET Norway fallback unavailable too", exc_info=True)
        raise exc


def _observed_means(doc):
    """{date: mean temperature} for the days the page shows as analysed, averaged over centres."""
    tmin = (doc.get("series") or {}).get("tmin") or {}
    tmax = (doc.get("series") or {}).get("tmax") or {}
    days = doc.get("days") or []
    cut = int(doc.get("first_forecast") or 0)
    out = {}
    for i, d in enumerate(days[:cut]):
        got = []
        for m, lo in tmin.items():
            hi = tmax.get(m)
            if hi is None or i >= len(lo) or i >= len(hi) or lo[i] is None or hi[i] is None:
                continue
            got.append((lo[i] + hi[i]) / 2.0)
        if got:
            out[d] = sum(got) / len(got)
    return out


def _snow_chance(doc):
    """Chance of snow per day from the centres already on the page, plus the temperature check.

    No new request: this is the share of the centres that forecast measurable snow, which is
    how a probability is made from a set of models at all (WMO-No. 1091, 2012).
    """
    snow = (doc.get("series") or {}).get("snow") or {}
    tmin = (doc.get("series") or {}).get("tmin") or {}
    tmax = (doc.get("series") or {}).get("tmax") or {}
    days = doc.get("days") or []
    if not snow:
        return None
    pct, cold_pct, counts = [], [], []
    for i in range(len(days)):
        saying = [row[i] for row in snow.values() if i < len(row) and row[i] is not None]
        if saying:
            pct.append(round(100.0 * sum(1 for v in saying if v >= SNOW_TRACE_CM) / len(saying)))
            counts.append([sum(1 for v in saying if v >= SNOW_TRACE_CM), len(saying)])
        else:
            pct.append(None)
            counts.append(None)
        cold = []
        for m, lo in tmin.items():
            hi = tmax.get(m)
            if hi is None or i >= len(lo) or i >= len(hi) or lo[i] is None or hi[i] is None:
                continue
            cold.append((lo[i] + hi[i]) / 2.0 <= RAIN_SNOW_C)
        cold_pct.append(round(100.0 * sum(cold) / len(cold)) if cold else None)
    if not any(v for v in pct):
        # Nothing on the page expects snow. Say so once rather than drawing an empty panel.
        return {"snow": None, "cold": cold_pct, "counts": counts, "note": SNOW_CHANCE_NOTE,
                "quiet": True, "threshold_cm": SNOW_TRACE_CM, "rain_snow_c": RAIN_SNOW_C}
    return {"snow": pct, "cold": cold_pct, "counts": counts, "note": SNOW_CHANCE_NOTE,
            "quiet": False, "threshold_cm": SNOW_TRACE_CM, "rain_snow_c": RAIN_SNOW_C}


def _detail(lat, lon, days, session=None):
    """Humidity, chance of precipitation, wind and cloud for the same days, from one centre."""
    try:
        get = (session or requests).get
        r = get(METEO_URL, timeout=METEO_TIMEOUT,
                headers={"User-Agent": "ncop-early-warning/1.0"},
                params={"latitude": f"{float(lat):.3f}", "longitude": f"{float(lon):.3f}",
                        "daily": ",".join(v[1] for v in DETAIL_VARS), "models": DETAIL_MODEL,
                        "past_days": METEO_PAST_DAYS, "forecast_days": METEO_FCST_DAYS,
                        "timezone": "UTC"})
        r.raise_for_status()
        js = r.json()
        if isinstance(js, list):
            js = js[0] if js else {}
        daily = js.get("daily") or {}
    except Exception as e:                            # noqa: BLE001 - the detail is an extra, not the page
        log.info("board models: meteogram detail unavailable: %s", e)
        return None
    got = daily.get("time") or []
    rows = []
    for key, field, label, unit, about in DETAIL_VARS:
        col = daily.get(field) or daily.get(f"{field}_{DETAIL_MODEL}")
        if not col or all(x is None for x in col):
            continue
        # Line the days up by date rather than by position: the two requests are made moments
        # apart and a day boundary in between would shift one of them by a whole day.
        at = {d: v for d, v in zip(got, col)}
        vals = [None if at.get(d) is None else round(float(at[d]), 1) for d in days]
        if all(v is None for v in vals):
            continue
        rows.append({"k": key, "label": label, "unit": unit, "about": about, "v": vals})
    if not rows:
        return None
    return {"model": next((c[1] for c in CENTRES if c[0] == DETAIL_MODEL), DETAIL_MODEL),
            "rows": rows}
