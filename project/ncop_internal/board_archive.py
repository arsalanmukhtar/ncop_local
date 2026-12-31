# project/ncop_internal/board_archive.py
# ---------------------------------------------------------------------------
# Reads archived ECMWF IFS runs and their ERA5-Land truth, for the measurement commands.
#
# Extracted so that measure_area_rule and measure_calibration share ONE copy of it. The run
# selection below carries two filters that are easy to forget and both change the answer
# silently, which is exactly the kind of thing that must not exist twice:
#
#   * COMPLETENESS - a half-published run has fewer steps than its siblings, and scoring one
#     verifies a forecast against missing hours. ews_layers.ifs_run guards the live layer the same
#     way, by image count per run.
#   * THE ERA5-LAND LAG - the reanalysis runs about a week behind, so a run is only scoreable once
#     the lag AND every lead day have passed, or the last lead days are graded against no truth.
#
# Nothing here is reached by a board build. Only management commands import it.
# ---------------------------------------------------------------------------

import numpy as np
from datetime import datetime, timedelta, timezone

from . import district_reports as dr

IFS = "ECMWF/NRT_FORECAST/IFS/OPER"
ERA5 = "ECMWF/ERA5_LAND/HOURLY"
ERA5_LAG_DAYS = 8

# hazard -> the district_reports spec its levels are read with (exposure dropped: it plays no
# part in a level and needs arrays a measurement fixture will not have).
SPECS = {
    "rain": {"spec": {k: v for k, v in dr.RAIN.items() if k != "exposure_from"}, "unit": "mm/day"},
    "cold": {"spec": {k: v for k, v in dr.MINTEMP.items() if k != "exposure_from"},
             "unit": "degC (daily minimum)"},
}


def runs(ee, want, leads, start=None, end=None):
    """The newest `want` COMPLETE 00Z runs whose whole verification window ERA5-Land covers."""
    now = datetime.now(timezone.utc)
    latest = now - timedelta(days=ERA5_LAG_DAYS + leads)
    if start or end:
        lo = (datetime.fromisoformat(start).replace(tzinfo=timezone.utc) if start
              else latest - timedelta(days=60))
        hi = (datetime.fromisoformat(end).replace(tzinfo=timezone.utc) if end else latest)
        hi = min(hi, latest)
    else:
        lo, hi = latest - timedelta(days=max(want, 1) * 3 + 20), latest
    if hi <= lo:
        return []
    hist = (ee.ImageCollection(IFS).filterDate(lo.isoformat(), hi.isoformat())
            .filter(ee.Filter.eq("creation_hour", 0))
            .aggregate_histogram("creation_time")).getInfo() or {}
    counts = {int(float(k)): int(v) for k, v in hist.items()}
    if not counts:
        return []
    full = max(counts.values())
    out = []
    for ms in sorted(counts, reverse=True):
        if counts[ms] < full:                       # a partial run is not scoreable
            continue
        run = datetime.fromtimestamp(ms / 1000, timezone.utc)
        if run.hour != 0:
            continue
        out.append((ms, run))
        if len(out) >= want:
            break
    return out


# hazard -> the district_reports REPORT KEY whose field the board actually ranks on. The field is
# never rebuilt here: _ecmwf_images is the board's own builder and is called directly, so a
# measurement cannot be scoring something the board does not serve.
#
# This was learned the hard way on 31 Dec 2026. An earlier version of this module rebuilt the cold
# field as a SINGLE step's `min_2m_temperature` at hour b. But the IFS publishes a minimum over
# each step WINDOW, so the day's minimum is the smallest across all of the day's steps - which is
# exactly what district_reports does. Comparing one 3-6 h window minimum against ERA5's 24 h
# minimum invented a warm bias of +2.55 degC, against the +0.26 to +0.76 degC board_accuracy had
# measured, and would have been reported as a large calibration win that was really just the
# repair of a self-inflicted sampling error.
REPORT_KEY = {"rain": "ecmwf_total_precip", "cold": "ecmwf_min_temp"}

# Fields that are bounded below at zero, where a correction must be a multiplier and not a
# subtraction. See board_calibration.fit_cell_ratio for the measurement that says so.
RATIO_OK = {"rain"}


def forecast_images(ee, hazard, run, leads):
    """The board's own per-lead-day images for one archived run, via its own builder."""
    frames = [{"date": (run.date() + timedelta(days=lead - 1)).isoformat(), "time": None}
              for lead in range(1, leads + 1)]
    return dr._ecmwf_images(ee, REPORT_KEY[hazard], frames, run)

def truth(ee, hazard, run, lead):
    """ERA5-Land over exactly the same 24 hours the forecast day covers."""
    day0 = run + timedelta(hours=24 * (lead - 1))
    col = ee.ImageCollection(ERA5).filterDate(day0.isoformat(),
                                              (day0 + timedelta(hours=24)).isoformat())
    if hazard == "rain":
        return col.select("total_precipitation_hourly").sum().multiply(1000).max(0)
    return col.select("temperature_2m").min().subtract(273.15).rename("v")


def grids_for_run(ee, hazard, ms, run, leads):
    """{lead: (forecast_grid, observed_grid)} for one run, in ONE computePixels request.

    Every lead day and its truth ride the same request as bands of one image, so cost scales with
    RUNS and not with runs x leads. Grids are returned at the FORECAST grid resolution, which is
    the resolution a per-cell correction has to be fitted and stored at: the fine district raster
    repeats each forecast cell many times over, so fitting on district pixels would weight a cell
    by how much district area it happens to cover.
    """
    # _ecmwf_images derives creation_time from run itself, so `ms` is redundant here - asserted
    # rather than dropped, so that a caller pairing the wrong ms with the wrong run is caught
    # instead of silently scoring a different run than it reports.
    assert int(run.timestamp() * 1000) == ms, "run and ms disagree"
    fc = forecast_images(ee, hazard, run, leads)
    imgs = []
    for lead in range(1, leads + 1):
        imgs.append(fc[lead - 1])
        imgs.append(truth(ee, hazard, run, lead))
    grids = dr._compute_stack(ee, imgs)
    return {lead: (np.asarray(grids[2 * (lead - 1)], float),
                   np.asarray(grids[2 * (lead - 1) + 1], float))
            for lead in range(1, leads + 1)}


def pairs_for_run(ee, hazard, ms, run, leads, idx):
    """{lead: (forecast_pixels, observed_pixels)} - grids_for_run mapped onto district pixels."""
    g = grids_for_run(ee, hazard, ms, run, leads)
    return {lead: (dr.pixel_values(f, idx), dr.pixel_values(o, idx)) for lead, (f, o) in g.items()}

def cell_idx():
    g = dr._EC
    return dr.cell_index(g["west"], g["north"], g["res"], -g["res"], g["cols"], g["rows"])
