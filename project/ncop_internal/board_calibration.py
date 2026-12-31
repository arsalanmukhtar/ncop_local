# project/ncop_internal/board_calibration.py
# ---------------------------------------------------------------------------
# A rolling-window bias correction for the board's gridded forecast fields.
#
# WHY THIS IS NOT EMOS, which is what the upgrade plan asked for. Ensemble Model Output
# Statistics calibrates an ensemble: its whole mechanism is to regress the predictive variance on
# the ensemble SPREAD. NCOP has no spread to regress on, and that was checked before any of this
# was written:
#
#   * the board's gridded fields come from ECMWF/NRT_FORECAST/IFS/OPER - the deterministic
#     operational run, one member;
#   * GEFS is fetched as `geavg`, the ensemble MEAN (gefs_client.ATTRIBUTION says so), and the
#     "lagged ensemble" there blends successive RUNS of that mean, not members;
#   * the only true members reachable are Open-Meteo's 17 seasonal members, which are POINT
#     forecasts from a DIFFERENT model behind a quota that has already hung a board build once -
#     they cannot calibrate a gridded IFS field.
#
# So EMOS is not implementable here and this is a plain rolling bias correction instead. That is a
# weaker method, and it is named honestly rather than dressed up: no variance is modelled and no
# predictive distribution is produced.
#
# WHY IT IS STILL WORTH DOING, and why COLD first. Two measurements agree and they compound:
# board_accuracy measured a WARM bias in the IFS cold field of +0.26 to +0.76 degC at every lead
# day, and board_area_rule then measured the cold district rule raising on 33.9% of district-days
# when 47.2% of them qualify - 1,869 misses against just 47 false alarms. On a ladder where COLDER
# is worse, a warm bias pushes districts out of cold bands, so the second finding is what the
# first predicts. And a false-alarm ratio of 0.0075 leaves enormous room to trade false alarms for
# detection. Correcting a measured bias is the principled way to make that trade; lowering the
# band thresholds by hand would be the unprincipled way.
#
# THE TRAP THIS MODULE IS BUILT AROUND. A correction fitted and scored on the same days will
# always look good - it has seen the answer. `split` below refuses to let a training day into the
# evaluation set, and the command that drives this fits on one period and scores on a later one.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time

import numpy as np

from . import gefs_client as gc

log = logging.getLogger(__name__)

# The plan's window, and it is not arbitrary: a censored shifted gamma EMOS on a 30-day rolling
# window matched quantile mapping that needed a 20-year archive (Weather and Forecasting 38(8)).
# NCOP has no 20-year archive and never will, so a short rolling window is the only affordable
# shape - whatever the method fitted inside it.
WINDOW_DAYS = 30

# Below this many paired samples a per-lead bias is noise, not a correction.
MIN_SAMPLES = 200


def fit_bias(pairs, min_samples=MIN_SAMPLES):
    """Mean forecast-minus-observed per lead day, over a training window.

    `pairs` is {lead: [(forecast_pixels, observed_pixels), ...]}. Returns {lead: bias} in the
    field's own units, with a lead omitted entirely when it has too few samples - an absent lead
    means "do not correct", never "correct by zero", because those are different claims.

    A NATIONAL bias per lead, deliberately, not one per district. Thirty days gives about 30
    samples per district per lead, which is thin enough to fit noise; pooled over the country it
    is thousands. A per-district correction is a separate question and needs its own evidence.
    """
    out = {}
    for lead, items in pairs.items():
        d = []
        for fc, ob in items:
            ok = np.isfinite(fc) & np.isfinite(ob)
            if ok.any():
                d.append(np.asarray(fc, np.float64)[ok] - np.asarray(ob, np.float64)[ok])
        if not d:
            continue
        alld = np.concatenate(d)
        if alld.size < min_samples:
            continue
        out[lead] = float(np.mean(alld))
    return out


def apply_bias(v, bias):
    """Subtract the fitted bias. A warm-biased field corrected this way gets COLDER."""
    if bias is None:
        return v
    return np.asarray(v, np.float32) - np.float32(bias)


def split(days, window_days=WINDOW_DAYS):
    """(train, test) run-dates: the oldest `window_days` to fit on, everything later to score on.

    Returns disjoint lists, and that is the whole point of having this as a function rather than a
    slice written inline at the call site: a correction fitted and scored on the same days has
    seen its own answer and will report a gain that does not exist.
    """
    ordered = sorted(days)
    train = ordered[:window_days]
    test = [d for d in ordered[window_days:] if d not in set(train)]
    return train, test


def bias_summary(pairs):
    """Bias, mean absolute error and sample count per lead - what the correction is fitted on."""
    out = {}
    for lead, items in sorted(pairs.items()):
        d = []
        for fc, ob in items:
            ok = np.isfinite(fc) & np.isfinite(ob)
            if ok.any():
                d.append(np.asarray(fc, np.float64)[ok] - np.asarray(ob, np.float64)[ok])
        if not d:
            continue
        alld = np.concatenate(d)
        out[lead] = {"n": int(alld.size), "bias": round(float(np.mean(alld)), 4),
                     "mae": round(float(np.mean(np.abs(alld))), 4)}
    return out

# A cell is only corrected if the window gave it this many usable days. Below that the fitted
# value is mostly noise, and an uncorrected cell is better than a confidently wrong one.
MIN_CELL_DAYS = 20


def fit_cell_bias(grid_pairs, min_days=MIN_CELL_DAYS):
    """{lead: bias_grid} - each forecast cell's OWN mean error over the training window.

    A single national offset is the wrong instrument for this field, and the measurement that
    says so is in MEASURED below: on 31 Dec 2026 the IFS cold bias over Pakistan was ~0.0 degC in
    the plains between 4 and 20 degC, +2.8 to +9.9 degC in the Gilgit-Baltistan valleys, and +3.5
    to +5.0 degC over Karachi and Gwadar at WARM temperatures, where it is a land/sea mask effect
    and nothing to do with cold at all. One national number subtracted everywhere would cool the
    plains, where Punjab and Sindh frost warnings are decided, and still leave GB far too warm.

    Per-cell is also how this board already calibrates fire danger, where a cell is graded
    against its own monthly record rather than against an absolute national class.

    A cell with too few days is left as NaN, which apply_cell_bias passes through uncorrected.
    """
    out = {}
    for lead, items in grid_pairs.items():
        tot = None
        cnt = None
        for fc, ob in items:
            d = fc - ob
            ok = np.isfinite(d)
            if tot is None:
                tot = np.zeros(d.shape, float)
                cnt = np.zeros(d.shape, np.int32)
            tot[ok] += d[ok]
            cnt[ok] += 1
        if tot is None:
            continue
        bias = np.full(tot.shape, np.nan)
        enough = cnt >= min_days
        bias[enough] = tot[enough] / cnt[enough]
        out[lead] = bias
    return out


def apply_cell_bias(grid, bias):
    """Subtract each cell's own fitted error, leaving cells that were never fitted alone."""
    if bias is None:
        return grid
    out = np.array(grid, float)
    use = np.isfinite(bias)
    out[use] = out[use] - bias[use]
    return out


def cell_coverage(bias):
    """What share of the cells that carry a forecast actually got a correction."""
    fitted = int(np.isfinite(bias).sum())
    return {"fitted": fitted, "cells": int(bias.size), "share": round(fitted / max(bias.size, 1), 4)}

# Multipliers are clipped to this factor either way. An unclipped ratio from a cell that was
# forecast almost dry and then rained is arbitrarily large and would be applied to every later
# forecast for that cell.
RATIO_CAP = 5.0


def fit_cell_ratio(grid_pairs, min_days=MIN_CELL_DAYS, cap=RATIO_CAP):
    """{lead: ratio_grid} - observed total over forecast total, per cell, for a NON-NEGATIVE field.

    Rain cannot be corrected by subtraction. The field is zero most days and bounded below at
    zero, so taking a mean error off it drives dry days negative: measured on 31 Dec 2026, an
    additive per-cell correction cut rain's district false-alarm ratio from 0.497 to 0.430 but
    pushed mean absolute error the wrong way, 0.730 to 1.081 mm, and left a -0.306 mm dry bias.
    A multiplier keeps zeros at zero and keeps the shape of the distribution.
    """
    out = {}
    for lead, items in grid_pairs.items():
        fsum = osum = cnt = None
        for fc, ob in items:
            ok = np.isfinite(fc) & np.isfinite(ob)
            if fsum is None:
                fsum = np.zeros(fc.shape, float)
                osum = np.zeros(fc.shape, float)
                cnt = np.zeros(fc.shape, np.int32)
            fsum[ok] += np.maximum(fc[ok], 0.0)
            osum[ok] += np.maximum(ob[ok], 0.0)
            cnt[ok] += 1
        if fsum is None:
            continue
        ratio = np.full(fsum.shape, np.nan)
        # A cell the model never wet in the window gives no ratio at all, not a ratio of zero:
        # there is nothing to scale and nothing was learned about it.
        use = (cnt >= min_days) & (fsum > 0.0)
        ratio[use] = np.clip(osum[use] / fsum[use], 1.0 / cap, cap)
        out[lead] = ratio
    return out


def apply_cell_ratio(grid, ratio):
    """Scale each cell by its own fitted multiplier, leaving unfitted cells alone."""
    if ratio is None:
        return grid
    out = np.array(grid, float)
    use = np.isfinite(ratio)
    out[use] = out[use] * ratio[use]
    return out

# ---------------------------------------------------------------------------
# Storing the fitted correction.
#
# Bumped when the FORMAT changes, not when the numbers are refitted - a refit overwrites in place
# so that the board never has to choose between two live corrections.
CAL_VERSION = 1

# Which hazards the board actually corrects. Measured on held-out days, 31 Dec 2026:
#
#   cold  - every reading improves together. Mean absolute error 2.683 -> 1.673 degC, bias +1.541
#           -> -0.077, district POD 0.711 -> 0.957, false-alarm ratio 0.010 -> 0.035, CSI 0.706 ->
#           0.925, and the share of districts raised lands on 0.468 against a base rate of 0.472.
#           There is no trade here, so it is on.
#
#   rain  - NOT on, and not because it does not work. The multiplier cuts the district false-alarm
#           ratio from 0.497 to 0.382 and mean absolute error from 0.730 to 0.619 mm, but it buys
#           that by raising fewer alerts: probability of detection falls 0.669 -> 0.616 and the
#           Peirce score falls 0.626 -> 0.592. That is the trade board_accuracy.TRADEOFF_NOTE
#           describes, and which error to prefer on rain is a decision for NDMA, not one to make
#           inside a calibration module. Build the file and flip this to see it.
# ENABLED IS EMPTY even for cold, and the reason is consistency, not doubt about the measurement.
# The board draws cold TWICE from the same IFS field: district_reports computes the district
# numbers, and ews_layers.build_cold renders the coloured raster in Earth Engine. This module can
# only reach the first. Turning it on would leave the map disagreeing with the levels beside it by
# the size of the correction - about 1.5 degC nationally, up to 25 degC in the GB valleys. Making
# the raster agree means uploading the fitted grid to Earth Engine as an asset, which is real work
# and a new external dependency, so it is a decision to take deliberately rather than a side
# effect of landing this module. Until then the measurement stands on the Accuracy tab instead.
ENABLED = ()

# When a stored correction is old enough to be worth refitting. It is NOT a use-by date: past it
# the existing file is still applied, exactly as exposure() serves a stale exposure file, because
# a month-old correction measurably beats none. Measured 31 Dec 2026 on cold: aged by 0, 14 and 30
# days the per-cell correction gave mean absolute error 1.605, 1.789 and 1.900 degC against an
# uncorrected 2.714, and district CSI 0.930, 0.924 and 0.921 against 0.714.
MAX_AGE_S = 7 * 86400

_CACHE = {}
_lock = threading.Lock()


def _root():
    path = os.path.join(gc._root(), "district_reports")
    os.makedirs(path, exist_ok=True)
    return path


def path_for(hazard):
    return os.path.join(_root(), f"_calibration_{hazard}_v{CAL_VERSION}.npz")


def age_s(hazard):
    """Seconds since the stored correction was written, or None when there is none."""
    p = path_for(hazard)
    return (time.time() - os.path.getmtime(p)) if os.path.exists(p) else None


def is_fresh(hazard, max_age_s=MAX_AGE_S):
    a = age_s(hazard)
    return a is not None and a < max_age_s


def save_cells(hazard, fit, meta):
    """Write one hazard's per-lead correction grids plus the metadata that explains them."""
    p = path_for(hazard)
    tmp = p + ".tmp"
    arrays = {f"lead_{lead}": np.asarray(grid, np.float32) for lead, grid in fit.items()}
    np.savez_compressed(tmp, meta=np.array(json.dumps(meta)), **arrays)
    # savez appends .npz to a name that lacks it, so the real temporary file is tmp + ".npz".
    written = tmp if os.path.exists(tmp) else tmp + ".npz"
    os.replace(written, p)
    with _lock:
        _CACHE.pop(hazard, None)
    return p


def load_cells(hazard):
    """({lead: grid}, meta) for a hazard, or (None, None) when nothing has been fitted.

    Never raises. A board that cannot read its correction serves the uncorrected forecast, which
    is what it served before this existed, rather than failing to serve a forecast at all.
    """
    p = path_for(hazard)
    try:
        stamp = os.path.getmtime(p)
    except OSError:
        return None, None
    with _lock:
        hit = _CACHE.get(hazard)
        if hit and hit[0] == stamp:
            return hit[1], hit[2]
    try:
        with np.load(p, allow_pickle=False) as z:
            meta = json.loads(str(z["meta"]))
            fit = {int(k.split("_")[1]): z[k] for k in z.files if k.startswith("lead_")}
    except Exception:
        log.warning("board calibration: %s is unreadable, serving the uncorrected forecast",
                    p, exc_info=True)
        return None, None
    with _lock:
        _CACHE[hazard] = (stamp, fit, meta)
    return fit, meta


def correct(hazard, lead, grid, ratio_hazards=("rain",)):
    """Apply whatever correction is stored for this hazard and lead. Never raises.

    Returns (grid, applied): `applied` is False when nothing was stored, so a caller can say so
    rather than implying a forecast was corrected when it was not.
    """
    try:
        if hazard not in ENABLED:
            return grid, False
        fit, _meta = load_cells(hazard)
        if not fit or lead not in fit:
            return grid, False
        f = fit[lead]
        if np.shape(f) != np.shape(grid):
            log.warning("board calibration: %s lead %s is %s but the forecast is %s, skipped",
                        hazard, lead, np.shape(f), np.shape(grid))
            return grid, False
        out = (apply_cell_ratio(grid, f) if hazard in ratio_hazards
               else apply_cell_bias(grid, f))
        return out, True
    except Exception:
        log.warning("board calibration: %s lead %s failed, serving uncorrected", hazard, lead,
                    exc_info=True)
        return grid, False

# ---------------------------------------------------------------------------
# WHAT THE MEASUREMENT FOUND. Reproduce with:
#   python manage.py measure_calibration --hazard cold --train 30 --test 12
#   python manage.py measure_calibration --hazard rain --train 30 --test 12 \
#       --start 2026-07-01 --end 2026-09-05
MEASURED_ON = "2026-12-31"
MEASURED_HOW = (
    "Thirty consecutive 00Z ECMWF IFS runs were used to fit a correction and twelve LATER runs, "
    "sharing no day with them, to score it. Seven lead days each, graded against ERA5-Land, on "
    "the forecast grid for fitting and on district pixels for the district scores. Cold was "
    "measured on 4 November to 15 December 2026, rain on 25 July to 4 September 2026."
)

# Per-cell correction, scored on days it never saw. "raised" is the share of district-days the
# board would call at Watch or worse; "base" is the share that qualify, read off the truth, and it
# does not move between variants because only the forecast was corrected.
COLD_RESULT = {
    "raw":      {"bias": 1.541, "mae": 2.683, "base": 0.472, "raised": 0.339, "pod": 0.711,
                 "far": 0.010, "csi": 0.706, "pss": 0.705},
    "national": {"bias": -1.140, "mae": 2.965, "base": 0.472, "raised": 0.496, "pod": 0.909,
                 "far": 0.135, "csi": 0.796, "pss": 0.781},
    "per_cell": {"bias": -0.077, "mae": 1.673, "base": 0.472, "raised": 0.468, "pod": 0.957,
                 "far": 0.035, "csi": 0.925, "pss": 0.926},
}
RAIN_RESULT = {
    "raw":      {"bias": 0.059, "mae": 0.730, "base": 0.061, "raised": 0.081, "pod": 0.669,
                 "far": 0.497, "csi": 0.403, "pss": 0.626},
    "per_cell": {"bias": -0.306, "mae": 1.081, "base": 0.061, "raised": 0.068, "pod": 0.640,
                 "far": 0.430, "csi": 0.432, "pss": 0.609},
    "per_cell_x": {"bias": -0.050, "mae": 0.619, "base": 0.061, "raised": 0.060, "pod": 0.616,
                   "far": 0.382, "csi": 0.446, "pss": 0.592},
}

# Where the cold error actually lives, by the observed daily minimum. This is the measurement that
# ruled out a single national offset.
BIAS_BY_OBSERVED = [
    {"band": "below -10 degC", "n": 760493, "bias": 3.96, "mae": 5.84},
    {"band": "-10 to -5", "n": 81413, "bias": 5.21, "mae": 6.68},
    {"band": "-5 to 0", "n": 294832, "bias": 3.13, "mae": 3.73},
    {"band": "0 to 4", "n": 492267, "bias": 2.28, "mae": 2.79},
    {"band": "4 to 10", "n": 1421421, "bias": 0.59, "mae": 1.44},
    {"band": "10 to 20", "n": 1010470, "bias": 0.04, "mae": 1.84},
]

# How fast a correction goes off, in days of age at the moment it is applied.
DECAY = [
    {"age_days": 0, "mae": 1.605, "csi": 0.930, "far": 0.031},
    {"age_days": 14, "mae": 1.789, "csi": 0.924, "far": 0.038},
    {"age_days": 30, "mae": 1.900, "csi": 0.921, "far": 0.043},
]
DECAY_NOTE = (
    "Aged deliberately, by fitting on an older window and scoring the same twelve days. A "
    "month-old correction still beat no correction by a wide margin - 1.900 against 2.714 degC of "
    "mean absolute error - so ERA5-Land running about eight days behind real time does not stand "
    "in the way, and a weekly refit is comfortably often enough."
)

VERDICT = (
    "A per-cell correction works on cold and is ready, but it is NOT switched on, because the "
    "board draws cold twice - these district numbers and the coloured raster on the map - and "
    "this can only reach one of them. On rain a correction works too, and differently: it lowers "
    "false alarms by raising fewer alerts, which is a choice about which error to prefer rather "
    "than a repair, and that choice belongs to NDMA."
)
FINDINGS = [
    "EMOS, which the upgrade plan asked for, is not implementable here at all. It calibrates an "
    "ensemble by regressing on its SPREAD, and the board has no spread: the gridded fields are "
    "the single deterministic IFS run, GEFS arrives already averaged, and the only true members "
    "reachable are point forecasts from another model.",

    "A single national offset is the wrong instrument and the measurement says so plainly. The "
    "IFS cold error over Pakistan is about zero in the plains between 4 and 20 degC, +2.8 to "
    "+9.9 degC in the Gilgit-Baltistan valleys, and +3.5 to +5.0 degC over Karachi and Gwadar at "
    "WARM temperatures, where it is a land/sea mask effect and not cold at all. Applied anyway, "
    "the national offset pushed mean absolute error the WRONG way, 2.683 to 2.965 degC, and "
    "multiplied false alarms thirteenfold, while still scoring better on CSI - which is exactly "
    "how a base rate near one half flatters a correction that merely raises more alerts.",

    "Corrected cell by cell, every reading of the cold forecast improves together: mean absolute "
    "error 2.683 to 1.673 degC, bias +1.541 to -0.077, detection 0.711 to 0.957, false alarms "
    "0.010 to 0.035, and the share of districts raised lands on 0.468 against the 0.472 that "
    "qualify.",

    "Rain cannot be corrected by subtraction. The field is zero most days and bounded below at "
    "zero, so taking a mean error off it drives dry days negative: that cut the district "
    "false-alarm ratio from 0.497 to 0.430 but pushed mean absolute error from 0.730 to 1.081 mm. "
    "Scaled instead, both improve - false alarms 0.497 to 0.382 and error 0.730 to 0.619 mm - but "
    "detection falls from 0.669 to 0.616 and the Peirce score with it.",
]
