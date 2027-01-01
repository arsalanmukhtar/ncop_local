# project/ncop_internal/aifs_open_data.py
# ---------------------------------------------------------------------------
# ECMWF AIFS Single - daily rain totals for Pakistan, from ECMWF's open data.
#
# WHAT IT IS FOR
# --------------
# One more opinion about RAIN, and only about rain. AIFS is ECMWF's machine-
# learned forecast. It does not replace the IFS, which still sets every rain
# level on the board; it only moves the confidence of a level the IFS has set
# (decision_board._aifs_vote).
#
# WHY RAIN AND NOTHING ELSE - MEASURED 1 Jan 2027, AIFS v2 ONLY
# ------------------------------------------------------------
# AIFS v2 went live on 12 May 2026 (GRIB process id 5). Archived 00Z runs were
# put on the board's own 0.25 degree grid and its own 10%-of-district rule at
# lead days 1, 3 and 5: 24 monsoon runs (15 Jun - 15 Sep 2026) and 26 runs from
# 2 Oct - 16 Dec 2026. The question was not "is AIFS better" but "does knowing
# what AIFS says tell us whether an IFS rain warning will verify":
#
#   share of IFS rain levels that verified    AIFS agrees   AIFS quiet
#     monsoon, against ERA5-Land                  70%          25%
#     monsoon, against GPM IMERG                  65%          30%
#     monsoon, GFS in the same role, IMERG        48%          47%   <- no information
#
# It held inside every quarter of IFS rain amount, at every lead, in both
# seasons and after conditioning on GFS, so it is not simply that AIFS agrees
# whenever the IFS forecasts a lot of rain. IMERG is quoted because AIFS is
# TRAINED on ERA5: scoring it against ERA5-Land alone would flatter it.
#
#   COLD was refused. 98% of IFS cold levels already verify, so there is almost
#   nothing for a second opinion to sort. AIFS also publishes no minimum
#   temperature, only a reading every 6 hours, which runs +0.9 to +1.1 degC
#   warmer than the true minimum (measured on the IFS itself).
#   WIND, THUNDERSTORM: AIFS publishes neither gusts nor CAPE.
#
# AIFS is not fully independent of the IFS: both start from ECMWF's analysis,
# and their rain errors correlate at 0.7-0.9 (GFS: 0.5-0.7). That is why it may
# not help RAISE a level the IFS has not raised: across all 50 runs it reached
# Advisory with the IFS silent only six times, too few to rely on.
#
# HOW
# ---
# The bucket publishes an index beside every GRIB file, so one field is one
# ~350 kB byte range rather than a ~60 MB file. Seven days need eight fields,
# about 3 MB per run. The fields use CCSDS packing (GRIB template 5.42), which
# the project's GDAL 3.4 cannot read, hence ECMWF's own `eccodes`. It is
# imported only when needed: without it this source reports "unavailable" and
# the board carries on exactly as before.
#
# Source: ECMWF open data, CC BY 4.0. Mirror: Google Cloud (the AWS copy
# answered "SlowDown" to single requests when this was written).
# ---------------------------------------------------------------------------
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import requests

BASE = "https://storage.googleapis.com/ecmwf-open-data"
STEP_H = 6                                   # AIFS publishes every 6 hours
MAX_STEP_H = 360
TIMEOUT = (10, 40)
GRID = {"west": 60.25, "north": 37.75, "res": 0.25, "cols": 73, "rows": 59}   # = district_reports._EC
MAX_MM = 2000.0                              # a daily total beyond this is a decoding fault, not rain


def geotransform():
    """Cells are CENTRED on multiples of 0.25 degrees, so the corner is half a cell out."""
    g = GRID
    return (g["west"] - g["res"] / 2, g["res"], 0.0, g["north"] + g["res"] / 2, 0.0, -g["res"])


def _stem(run, step):
    return f"{BASE}/{run:%Y%m%d}/{run:%H}z/aifs-single/0p25/oper/{run:%Y%m%d%H}0000-{int(step)}h-oper-fc"


def candidate_runs(today):
    """Newest first: runs that begin no later than `today` 00Z, so that today is covered whole."""
    t0 = datetime(today.year, today.month, today.day, tzinfo=timezone.utc)
    return [t0 - timedelta(hours=12 * k) for k in range(4)]


def latest_run(today, days, session):
    """The newest run whose LAST needed step is already published. A run uploads step by step, so
    looking only at its first file would start a build that cannot finish."""
    for run in candidate_runs(today):
        end = datetime(today.year, today.month, today.day, tzinfo=timezone.utc) + timedelta(days=days)
        step = int((end - run).total_seconds() // 3600)
        r = session.head(_stem(run, step) + ".index", timeout=TIMEOUT)
        if r.status_code == 200:
            return run
        if r.status_code != 404:
            r.raise_for_status()
    raise RuntimeError("no AIFS run of the last two days is complete in ECMWF's open data")


def _message(run, step, param, session):
    stem = _stem(run, step)
    r = session.get(stem + ".index", timeout=TIMEOUT)
    r.raise_for_status()
    rec = next((x for x in (json.loads(s) for s in r.text.splitlines() if s.strip())
                if x.get("param") == param and x.get("levtype") == "sfc"), None)
    if rec is None:
        raise RuntimeError(f"AIFS {run:%Y-%m-%d %H}Z +{step} h publishes no '{param}'")
    a, n = int(rec["_offset"]), int(rec["_length"])
    b = session.get(stem + ".grib2", headers={"Range": f"bytes={a}-{a + n - 1}"}, timeout=TIMEOUT, stream=True)
    try:
        b.raise_for_status()
        if b.status_code != 206:             # range ignored: do not pull the whole file into memory
            raise RuntimeError("the open-data server ignored the byte range")
        return b.content
    finally:
        b.close()


def decode(message):
    """One GRIB message -> the Pakistan window, float32, row 0 = north."""
    import eccodes
    h = eccodes.codes_new_from_message(message)
    try:
        ni, nj = eccodes.codes_get(h, "Ni"), eccodes.codes_get(h, "Nj")
        lon0 = eccodes.codes_get(h, "longitudeOfFirstGridPointInDegrees")
        lat0 = eccodes.codes_get(h, "latitudeOfFirstGridPointInDegrees")
        dx = eccodes.codes_get(h, "iDirectionIncrementInDegrees")
        v = eccodes.codes_get_values(h)
    finally:
        eccodes.codes_release(h)
    g = GRID
    if (ni, nj) != (1440, 721) or abs(dx - g["res"]) > 1e-6 or abs(lat0 - 90) > 1e-6:
        raise RuntimeError(f"unexpected AIFS grid {ni}x{nj}, {dx} deg from {lat0}N")
    r0 = int(round((lat0 - g["north"]) / g["res"]))
    c0 = int(round(((g["west"] - lon0) % 360) / g["res"]))       # the file starts at 180E, not at 0
    return np.array(v.reshape(nj, ni)[r0:r0 + g["rows"], c0:c0 + g["cols"]], np.float32)


def daily_rain(run, today, days, session):
    """{date: mm in that UTC day}. `tp` accumulates from the start of the run, so a day is the
    difference of its two midnights - each midnight is fetched once and used by both its days."""
    t0 = datetime(today.year, today.month, today.day, tzinfo=timezone.utc)
    first = int((t0 - run).total_seconds() // 3600)
    prev = (np.zeros((GRID["rows"], GRID["cols"]), np.float32) if first == 0
            else decode(_message(run, first, "tp", session)))
    out = {}
    for k in range(days):
        end = first + 24 * (k + 1)
        if end > MAX_STEP_H:
            break
        cur = decode(_message(run, end, "tp", session))
        mm = np.maximum(cur - prev, 0)        # kg/m2 is mm; packing can leave a tiny negative
        mm[mm > MAX_MM] = np.nan
        out[today + timedelta(days=k)] = mm
        prev = cur
    return out


def session():
    s = requests.Session()
    s.headers["User-Agent"] = "NCOP/1.0 (operational multi-hazard monitoring)"
    return s
