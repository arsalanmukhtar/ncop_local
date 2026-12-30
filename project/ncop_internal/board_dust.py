"""Blowing dust, as its own hazard rather than a footnote to air quality.

WHY IT IS NOT ALREADY COVERED BY THE AIR LANE
The air lane grades the EPA AQI of PM2.5 - fine particles, a health measure. Dust is COARSE.
Measured on the live CAMS feed on 21 December 2026, Gwadar reached 2,384 ug/m3 of dust with
PM10 at 1,632 ug/m3 on the same hours; a PM2.5 AQI reads most of that as unremarkable. PMD
already issues its own "dust storm" warnings and NCOP already animates them, so the board could
show a PMD dust warning while its own air lane stayed quiet. This lane closes that gap.

WHAT IT COSTS: ONE VARIABLE ON A REQUEST SHAPE NCOP ALREADY MAKES
Dust comes from the CAMS global atmospheric composition forecast through Open-Meteo's
air-quality API - the same service and the same free, keyless endpoint aqi_watch already uses
for PM2.5, PM10, ozone, NO2, SO2 and CO. Measured: all 163 district centroids, dust only, five
days = 506 KB in 1.9 s, one request. It is deliberately NOT threaded through aqi_watch's
pollutant dictionary, because that dictionary feeds the AQI calculation and dust has no AQI
breakpoint; a separate call keeps a working lane working.

WHY THE LEVEL IS AN ABSOLUTE CONCENTRATION AND NOT A LOCAL PERCENTILE
The fire lane grades danger against each cell's own monthly percentile, and that was the first
thing tried here. It was MEASURED AND REJECTED. A percentile threshold flags a fixed share of
days by construction: over a five-day window, p75/p90/p97 bands put 73 of 163 districts on the
board and p90/p97/p99 put 63 there, whatever the weather was doing. Fire danger survives that
treatment because "dangerous for this place at this time of year" is the actual question; for
dust it is not. A day at 2,600 ug/m3 is a dust storm in Chagai whether or not Chagai has them
often, and a day at 30 ug/m3 is not one in Peshawar however rare it is there.

So the bands are absolute, and they are set on the statistic the guideline is written for - the
DAY'S MEAN, not its peak hour, because the WHO figures below are 24-hour values and comparing a
one-hour maximum against a 24-hour guideline would overstate every day.

WHAT THIS CANNOT DO, STATED PLAINLY
  - In western Balochistan dust is CHRONIC, not episodic. Measured over 92 days, Washuk is above
    the WHO 24-hour guideline on 78 of them and Awaran, Panjgur, Kech and Chagai on more than
    half. The lane is telling the truth there, but a lane that is almost always on is not an
    event signal, and an operator should read those districts as a standing condition.
  - It is a model, not a measurement. Pakistan has no dust-monitoring network to check it
    against; the PM10 stations the air lane reads are in cities, mostly far from the Sistan
    corridor where the dust is.
  - CAMS is about 45 km, so a single district centroid speaks for the whole district. Narrow
    valleys and the lee of a ridge are not resolved.
  - Visibility is what closes a road or an airport, and this is a concentration, not a
    visibility forecast. The two are related but the relation is not published here.
  - MERRA-2 was considered for this and rejected on latency: measured on 21 December 2026 the
    Earth Engine collection NASA/GSFC/MERRA/aer/2 was 19 days behind (newest image 1 December),
    which is a climatology, not an operational feed.
"""

import threading
import time
from datetime import datetime, timedelta, timezone

from . import district_reports as dr

URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
VAR = "dust"
# Seven days are ASKED FOR, but CAMS dust does not carry that far. Measured 21 December 2026:
# of 168 hours requested, days 0-3 came back complete, day 4 had 18 of 24 values and days 5-6
# were entirely null. So the real reach is four whole days, and the lane is left OUT of
# HAZARD_HORIZON rather than given a cap: an unlisted hazard keeps the board's default week,
# the cap never bites because no entry exists past the data, and nothing publishes a reach
# the feed cannot honour. Asking for seven costs nothing - it is the same single request -
# and the lane will lengthen by itself if CAMS ever publishes further.
DAYS = 7
TIMEOUT_S = 40
CACHE_S = 3600                  # CAMS runs a few times a day; an hour is plenty
MIN_HOURS_FOR_A_DAY = 20        # a part-day is dropped rather than averaged up
PKT = timezone(timedelta(hours=5))

# Micrograms per cubic metre, as a 24-hour mean of the dust component.
#   45  WHO 2021 Global Air Quality Guidelines, PM10, 24-hour AQG level
#  150  WHO 2021 PM10 24-hour Interim Target 1
#  350  NCOP's own step
#  700  NCOP's own step
# The two WHO numbers are guidelines for PM10 as a whole, applied here to the dust component of
# it. That is a deliberate and stated approximation: dust is a part of PM10, so exceeding a PM10
# guideline on the dust alone is a strictly stronger statement than exceeding it on PM10.
BOUNDS = [45.0, 150.0, 350.0, 700.0]

# Declared for tests_decision_board's source-id scan, which reads decision_board.py only.
SOURCE_IDS = ("dust",)

_lock = threading.Lock()
_cache = {"at": 0.0, "doc": None}


def points():
    """One point per district: its centroid, as district_reports already publishes it."""
    out = []
    for i, d in enumerate(dr.districts_meta()):
        c = d.get("centroid") or []
        if len(c) >= 2 and c[0] is not None and c[1] is not None:
            out.append((i, d["name"], float(c[0]), float(c[1])))
    return out


def _day_means(block):
    """PKT date -> mean dust for one location, whole days only."""
    h = block.get("hourly") or {}
    times, vals = h.get("time") or [], h.get(VAR) or []
    tot, cnt = {}, {}
    for k, t in enumerate(times):
        v = vals[k] if k < len(vals) else None
        if v is None:
            continue
        d = t[:10]
        tot[d] = tot.get(d, 0.0) + float(v)
        cnt[d] = cnt.get(d, 0) + 1
    return {d: tot[d] / cnt[d] for d in tot if cnt[d] >= MIN_HOURS_FOR_A_DAY}


ROLL_H = 24                     # the window BOUNDS are published over; see rolling_means


def rolling_means(block):
    """PKT hour -> the mean dust over the 24 hours ENDING at that hour, for one location.

    The hourly values are already in the response `_day_means` reads; until now they were
    averaged into whole days and thrown away. BOUNDS are a 24-HOUR mean (WHO's PM10 figures
    are 24-hour guidelines), so a rolling 24-hour window is the only sub-daily read that
    keeps them meaning what they say - a single hour graded against a 24-hour guideline
    would over-read a dust front badly. This is the same reasoning board_hourly applies to
    rain and snow, and the same reason it reaches into an earlier run: a window ending early
    in the series needs hours from before it, which is what PAST_DAYS supplies.
    """
    h = block.get("hourly") or {}
    times, vals = h.get("time") or [], h.get(VAR) or []
    out = {}
    buf = []                                   # the last ROLL_H (value, time) in order
    for k, t in enumerate(times):
        v = vals[k] if k < len(vals) else None
        if v is None:
            buf = []                           # a gap breaks the window rather than bridging it
            continue
        buf.append(float(v))
        if len(buf) > ROLL_H:
            buf.pop(0)
        if len(buf) == ROLL_H:
            out[t] = sum(buf) / ROLL_H
    return out


def forecast(force=False):
    """(state, doc) for the dust forecast. One request for every district, cached for an hour."""
    with _lock:
        if not force and _cache["doc"] is not None and time.time() - _cache["at"] < CACHE_S:
            return "ok", _cache["doc"]
    pts = points()
    if not pts:
        return "unavailable", {"error": "no district centroids"}
    from . import hawanama_client as hc
    try:
        r = hc._sess().get(URL, timeout=TIMEOUT_S, params={
            "latitude": ",".join(f"{p[3]:.3f}" for p in pts),
            "longitude": ",".join(f"{p[2]:.3f}" for p in pts),
            # past_days=1 is what lets a rolling 24-hour window ending in the first hours of
            # today close at all - without it the earliest steps of the board's 24 h window,
            # the ones that matter most, would have no dust. It is the SAME single request,
            # one extra day of hourly values out of eight.
            "hourly": VAR, "forecast_days": DAYS, "past_days": 1,
            "timezone": "Asia/Karachi"})
        r.raise_for_status()
        data = r.json()
    except Exception as e:                       # noqa: BLE001 - any failure means "no dust lane"
        return "unavailable", {"error": f"{type(e).__name__}: {e}"}
    blocks = data if isinstance(data, list) else [data]
    if len(blocks) != len(pts):
        return "unavailable", {"error": f"asked for {len(pts)} points, got {len(blocks)}"}
    by_district, roll = {}, {}
    for (i, _name, _lon, _lat), b in zip(pts, blocks):
        by_district[i] = _day_means(b)
        roll[i] = rolling_means(b)
    # `rolling` is server-side only: board_hourly samples it at the board's own steps and
    # publishes those, so the whole hour-by-hour series never travels to a browser.
    doc = {"by_district": by_district, "rolling": roll, "n": len(pts),
           "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    with _lock:
        _cache["at"], _cache["doc"] = time.time(), doc
    return "ok", doc


def level_of(mean_ugm3):
    lvl = 0
    for k, b in enumerate(BOUNDS, start=1):
        if mean_ugm3 >= b:
            lvl = k
    return lvl


def entries(state=None, doc=None, today=None):
    """Board entries for blowing dust. Returns (entries, status_rows)."""
    if state is None:
        state, doc = forecast()
    rows = [{"id": "dust", "label": "Blowing dust (CAMS, via Open-Meteo)", "state": state,
             "as_of": (doc or {}).get("fetched_at"),
             "detail": ((f"{(doc or {}).get('n')} district centroids, {DAYS} days, one request")
                        if state == "ok" else (doc or {}).get("error"))}]
    if state != "ok":
        return [], rows
    day0 = (today or datetime.now(PKT).date())
    out = []
    for i, days in (doc.get("by_district") or {}).items():
        for d, mean in days.items():
            lvl = level_of(mean)
            if lvl < 1:
                continue
            try:
                lead = (datetime.strptime(d, "%Y-%m-%d").date() - day0).days
            except ValueError:
                continue
            if lead < 0:
                continue
            out.append((int(i), {
                "h": "dust", "lvl": lvl, "day": lead,
                "v": f"{mean:,.0f} \u00b5g/m\u00b3 of dust averaged over the day"
                     + (" (above the WHO 24-hour guideline for coarse particles)" if lvl == 1 else ""),
                "src": "CAMS via Open-Meteo", "conf": 0.6, "people": None}))
    return out, rows
