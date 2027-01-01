# project/ncop_internal/decision_board.py
# ---------------------------------------------------------------------------
# NCOP Decision Board: which districts need attention, for what, how many
# people, how soon, and how sure — from data NCOP already holds.
#
# Every hazard is put on ONE ladder, 0-4: Normal, Watch, Advisory, Warning,
# Severe. The mapping from each source's own scale is fixed below (MAPPINGS)
# and shown to the user; it is a proposal that still needs NDMA sign-off.
#
# Sources (in-process, sharing their own caches; nothing is fetched twice):
#   ECMWF district reports (district_reports.py): rain (rain only: snow
#     removed), snow, heat, wind, and area-wide landslide / snow-slide chance
#   Air pollution: the National Air Quality Watch (station PM2.5 and its
#     station-corrected forecast, read from its saved snapshot, so no extra
#     calls) for districts with a Watch city; elsewhere the Hawanama PM2.5
#     forecast (beta), marked low confidence and kept out of people totals
#   NASA LHASA2 landslide nowcast per district (lhasa2_districts.py): a second
#     opinion on NCOP's landslide rule, Advisory at most on its own
#   National Flood Watch (flood_ews.watch) and Food Security Watch
#     (foodsec_watch.watch) district levels; Food is a BACKGROUND lane (slow,
#     not a hazard of the coming days): shown, not ranked unless switched on
#   PMD warning polygons (GCOP /api/pmd/monitor/warnings/), reduced on the
#     server to the share of each district they cover
#   Inbox only (never district levels): World Natural Disasters events in and
#     around Pakistan (it already merges USGS, GDACS and other feeds, so they
#     are not called separately), plus changes in the Watches and PMD.
#
# Rules from the design: a source older than its normal refresh is flagged
# stale and its confidence lowered, never dropped; global feeds can raise
# attention but district levels come from PMD, FFD-based Flood Watch, NCOP's
# Watches and the forecast; every number carries its source and time.
#
# Cost: one document built in a background thread at most every 10 minutes
# (cached in memory, ~100-200 KB JSON). PMD warnings (a 25 MB GeoJSON) are
# fetched at most every 30 minutes and reduced at once to a few hundred
# district entries; the raw polygons are not kept.
# ---------------------------------------------------------------------------

import json
import logging
import os
import threading
import time
from datetime import date, datetime, timedelta, timezone

import numpy as np
import requests
from django.conf import settings
from django.http import HttpResponseNotModified, JsonResponse
from django.views import View

from . import board_accuracy, board_method
from . import district_reports as dr
from . import flood_history as fh

log = logging.getLogger(__name__)

PKT = timezone(timedelta(hours=5))
LADDER = ["Normal", "Watch", "Advisory", "Warning", "Severe"]
LADDER_COLORS = ["#9ca3af", "#facc15", "#f97316", "#dc2626", "#7e1d6b"]
BUILD_EVERY_S = 600
RETRY_PREPARING_S = 60          # a board built while a source was still being prepared is rebuilt sooner
PMD_EVERY_S = 1800
GCOP = getattr(settings, "GCOP_BASE_URL", "http://172.18.7.21:8000")
AREA_SHARE = 0.10            # a level counts for a district when it covers >= 10% of the district (as elsewhere in NCOP)
# Below this wet-bulb temperature no published human limit is in play for anyone, so printing
# the number would be noise on a heat card that already carries the heat index. 25 degC is not
# a round number chosen for neatness: it is the BOTTOM of the measured dry-heat range in
# Vecellio et al. (2022), the lowest wet bulb at which that study found heat stress becoming
# uncompensable in any condition. See district_reports.WETBULB_NOTE.
WETBULB_FLOOR = 25.0
PAK_BOX = (60.5, 23.3, 78.0, 37.2)      # lon/lat window for Pakistan and its borders (board_inbox marks these "at home")

HAZARDS = {
    "rain": "Heavy rain", "snow": "Snow", "heat": "Heat", "cold": "Cold", "wind": "Strong wind",
    "storm": "Thunderstorms",
    "landslide": "Landslides", "avalanche": "Snow slides", "air": "Air pollution",
    "fog": "Dense fog", "fire": "Forest and scrub fire danger",
    "flood": "River floods", "glof": "Glacial-lake floods",
    "food": "Food insecurity", "drought": "Drought", "pmd": "PMD warning",
    "coastal": "Rough seas", "intrusion": "Seawater in the delta",
    "quake": "Earthquake shaking", "tsunami": "Tsunami threat", "dust": "Blowing dust",
}
# Background lane: slow-changing context shown in the district card, not used to rank
# districts unless the operator switches it on.
LANES = {"food": "background", "drought": "background", "intrusion": "background"}
# Which sources a hazard needs before the board will let an operator pick it, so
# the chips whose data is not in yet go dark and the rest are left alone.  Read as
# "any one of these GROUPS, all of whose sources are ready" - a list of
# alternatives, each a list of requirements.  Thunderstorms is the reason the inner
# list exists: _storm() returns early unless it has BOTH the CAPE doc and the rain
# doc, because the rule is "fuel AND at least 10 mm of rain the same day".
#
# This is a READINESS map, not a provenance map.  A source belongs here only if it
# can carry the lane BY ITSELF - produce a level over the whole country, for every
# day the lane forecasts.  Everything else a lane reads is listed in MAPPINGS
# instead, where it is described to the room, and must not appear here: a chip that
# stays lit on a support-only feed reads as "checked, nothing found" when the truth
# is "the forecast has not arrived".  On an NDMA board that is a false all-clear.
#
# Derived by reading what actually appends an entry, not by guessing from names:
#  - rain's "other models agree" path (_models) is gated on `L = ec.get(day)`,
#    the ECMWF rain report, so GEFS/GDPS/WRF cannot stand in for ECMWF here.
#    Neither can the observed feeds: PMD station rain, PMD's monsoon warnings and
#    the NWFC station rain are day 0 only, cover the districts that happen to hold
#    a reporting station, and each reports "answered, nothing added" as `check`
#    (not a NOT_READY state), so they would hold the chip open over an empty lane
#    while ECMWF is still being prepared.  Rain therefore needs ECMWF rain.
#  - snow had ["meteoblue"] as an alternative and could not have: _mb_snow only
#    walks entries that already carry src == "ECMWF IFS" and appends none of its
#    own, by design - its centimetres-of-snow band rests on a density assumption,
#    so it may support an ECMWF snow level and never set one (meteoblue_board.VARS).
#    _mb_storm is the same shape, so ["meteoblue"] is gone from storm too.  Air
#    keeps it: _mb_air DOES append, for districts and days NCOP has no entry for.
#  - landslide and snow-slide come off ecmwf_total_precip / ecmwf_snowfall's
#    `area_hazard`, with LHASA-2 as an independent second route for landslide.
HAZARD_SOURCES = {
    "rain":      [["ecmwf_total_precip"]],
    "snow":      [["ecmwf_snowfall"]],
    "heat":      [["heat_index_fc"], ["heat_watch"]],
    # The day's LOWEST temperature is what a frost decision needs; the day's average is kept as
    # an alternative so the chip still has a source if the minimum report fails. See
    # district_reports.MINTEMP for the bands and the literature behind them.
    #
    # PMD's own "24h Extreme Low Temperature" (GDFS/TMIN2M) was measured as a third source on
    # 9 Dec 2026 and REJECTED: the product is floored at zero. Across all 80 steps of the
    # 00Z run there is not one negative cell in the grid, and the coldest district reads
    # 0.0-0.3 deg C on days 0-2 while ECMWF puts 21, 20 and 30 districts below freezing on
    # those same days. Above freezing it tracks ECMWF closely (r = 0.86-0.91, median bias
    # -0.3 to +0.6 deg C), so it is a real temperature field - it simply cannot express frost,
    # which is the only thing this lane needed it for. Wiring it in would have created silent
    # false negatives: a confident "0 deg C, no frost" over a district at -6 deg C.
    "cold":      [["ecmwf_min_temp"], ["ecmwf_temp_2m"]],
    "wind":      [["ecmwf_cyclone"]],
    "storm":     [["ecmwf_cape", "ecmwf_total_precip"], ["pmd_lightning"]],
    "landslide": [["ecmwf_total_precip"], ["lhasa2"]],
    "avalanche": [["ecmwf_snowfall"]],
    # "aq_pollutants" is the same snapshot read for ozone, NO2, SO2, CO and PM10 - the EPA
    # AQI is the highest sub-index across pollutants, not the PM2.5 one. Measured over 92 days:
    # ozone is the worst pollutant on 25.6% of city-days and changes the EPA category on 11.9%.
    "air":       [["aq"], ["aq_pollutants"], ["hawanama_pm25_forecast"], ["meteoblue"]],
    "fog":       [["fog_obs"], ["fog_fsi"]],
    "fire":      [["fire_fwi"], ["fire_gfs"]],
    "flood":     [["flood"]],
    "glof":      [["glof"]],
    "food":      [["food"]],
    "drought":   [["drought"]],
    "pmd":       [["pmd"], ["mb_cap"]],
    # Pakistan's coast. Rough seas come from the Open-Meteo Marine wave forecast (free, no
    # key, all eight offshore points in ONE request). Seawater intrusion is read from the
    # Kotri barrage row NCOP already fetches for the flood lane, so it costs nothing.
    # Cyclone genesis from sea-surface temperature was measured and NOT wired in: the north
    # Arabian Sea reads 26.91 deg C in December, already above the ~26.5 deg C genesis
    # threshold, so an SST level would warn almost every day of the year. See board_coastal.
    "coastal":   [["sea_state"]],
    "intrusion": [["intrusion"]],
    # Both read the SAME USGS realtime feed board_inbox already fetches, so one source
    # answers for both and neither adds a request. See board_quake.
    "quake":     [["quake"]],
    "tsunami":   [["quake"]],
    # Dust is the coarse fraction the PM2.5 air lane cannot see. Same CAMS service the air
    # lane reads, its own request so aqi_watch's AQI path is untouched. See board_dust.
    "dust":      [["dust"]],
}
# A source in one of these states cannot produce entries yet.  "stale" is NOT
# here: stale data exists and the board uses it, marking the entry instead.
NOT_READY_STATES = ("preparing", "unavailable")

# Shown in the board: how each source's own scale becomes 0-4.
MAPPINGS = {
    "rain": ("Daily rain (ECMWF, snow removed), the highest band covering at least 10% of the district: 10-25 mm Watch · 25-50 mm Advisory · 50-100 mm Warning · 100 mm+ Severe. "
             "Three other models are read on the same bands (PMD WRF, Canada's GDPS, NOAA GEFS): each that agrees raises confidence, each showing under 10 mm "
             "lowers it; where ECMWF is quiet but two or more others show Advisory or worse, the lower of their two levels is added with low confidence. "
             "PMD station rain (observed, last 24 h) counts for today when a station has reported in the last 4 hours (3 for airports and flood stations). PMD monsoon warnings, when any are in force, are put on the ladder by their own colour and applied to the province they name. The NWFC station feed adds measured 24-hour rain only for stations the station row does not already carry, and nothing at all while it is serving NCOP's own fallback"),
    "snow": "Daily new snow (ECMWF), the highest band covering at least 10% of the district: 2-5 cm Watch · 5-10 cm Advisory · 10-20 cm Warning · 20 cm+ Severe",
    "heat": ("Afternoon heat index (ECMWF): 27-32 °C Watch · 32-41 Advisory · 41-54 Warning · 54+ Severe (NOAA heat index bands). A second opinion comes from the Open-Meteo city heat watch, a different provider, on its own tiers of the current temperature: 36 °C Watch · 40 Advisory · 44 Warning · 48 Severe. Because that is one model's current value and not a station reading, on its own it is held to Advisory at most - the same restraint the board puts on NASA LHASA-2 for landslides"),
    "cold": ("LOWEST air temperature of the day (ECMWF 2 m minimum), the coldest band covering at least 10% of the "
             "district: 4 °C or below Watch · 2 or below Advisory · 0 or below Warning · -4 or below Severe. The bands are "
             "the published freeze classes - light freeze 29-32 °F, moderate 25-28 °F, severe 24 °F and below (NWS/WRCC) - "
             "with the Watch set at India's cold-wave criterion for the plains. The day's AVERAGE is kept only as a fallback "
             "source, on its own wider bands, for when the minimum report fails. This is free air temperature, not a frost "
             "forecast for a particular field: a sheltered hollow freezes before an open one"),
    "wind": "Strongest gust of the day (ECMWF): 62-89 km/h Watch · 89-118 Advisory · 118-150 Warning · 150+ Severe",
    "glof": ("PMD's own alert state at a glacier-lake gauge, read live from PMD's Parameters API: "
             "Warning (state 40-69) Advisory · Pre-alarm (70-89) Warning · Alarm (90+) Severe. Only the gauge "
             "elements may raise a level - water level, discharge and the on-site alarm button - because PMD "
             "puts alarm bands on battery voltage and air temperature too, and a flat battery is not a flood. "
             "A station silent for more than 48 hours is Inactive whatever state PMD last stamped on it, and a "
             "reading outside what the sensor can physically measure is treated as a fault, not an alert. One "
             "gauge speaks for one valley: a lake can burst above a gauge that never sees it coming"),
    "storm": ("Thunderstorm fuel (ECMWF most-unstable CAPE, the day's peak) WITH at least 10 mm of rain forecast the same day: "
              "1,000-2,500 J/kg Watch · 2,500-4,000 Advisory · 4,000+ Warning. Never Severe: what makes a thunderstorm "
              "damaging rather than ordinary is deep-layer wind shear, which NCOP does not carry, so the worst case cannot be "
              "told apart here. CAPE without rain is not reported at all - it is fuel, not a forecast. Observed lightning is the one measurement this lane has: strikes detected inside a district in the last hour give Advisory, ten or more give Warning. Still never Severe - the rain, wind and hail a storm brings are each on their own lane"),
    "landslide": ("NCOP landslide rule (rain over 1-3 days vs the Kashmir Himalaya curve, on slopes that slide easily): possible → Advisory · high chance → Warning. "
                  "NASA LHASA2 nowcast (today) is a second opinion: where it agrees (50%+ probability over at least 10% of the district) confidence goes up, "
                  "where it shows nothing (all under 20%) confidence goes down; on its own it gives Watch (50%+) or Advisory (80%+) at most, low confidence, "
                  "because it has no published validation for Pakistan"),
    "avalanche": "New snow over 3 days on steep snowy ground (European avalanche warning amounts): possible → Advisory · high chance → Warning",
    "air": ("US EPA AQI category of PM2.5: Unhealthy for sensitive groups → Watch · Unhealthy → Advisory · Very unhealthy → Warning · Hazardous → Severe. "
            "From the National Air Quality Watch where a Watch city lies in the district (today: stations' 24-hour mean; days 1-4: its station-corrected "
            "forecast, right category 71/65/61/61% in its backtest); elsewhere from the Hawanama gridded forecast (beta, low confidence, not counted in people totals)"),
    "flood": "National Flood Watch level: Elevated → Watch · Alert → Advisory · Warning → Warning · Severe → Severe",
    "quake": ("Shaking actually felt, not long-term risk: the Modified Mercalli intensity at every pixel of the "
              "district from the Allen, Wald & Worden (2012) intensity model, for each magnitude 5.0+ earthquake "
              "USGS has reported near Pakistan in the last 24 hours, then the board's usual rule - the worst band "
              "covering at least a tenth of the district. MMI V-VI → Watch · VI-VII → Advisory (the degree at which "
              "the scale starts describing damage) · VII-VIII → Warning · VIII+ → Severe. Below magnitude 5.0 no level "
              "is set, because that is outside the model's published range; those earthquakes still reach the Inbox. "
              "The model has no site term and treats the rupture as a point, so it reads LOW for a long fault - the "
              "2005 Kashmir earthquake comes out at Warning, not Severe. Intensity is what the ground did, not what "
              "the buildings did: Pakistan's building stock is the missing half and NCOP does not hold it per district. "
              "An earthquake at Hindu Kush depths is marked and its confidence cut, because the model is fitted for "
              "shallow crust and a subducting slab is not that. Long-term seismic risk stays where it was, in MHVRA"),
    "dust": ("The dust component of the air, averaged over the day, from the CAMS global composition "
             "forecast: 45 \u00b5g/m\u00b3 \u2192 Watch (the WHO 2021 24-hour guideline for coarse particles, PM10) \u00b7 "
             "150 \u2192 Advisory (WHO's first interim target) \u00b7 350 \u2192 Warning \u00b7 700 \u2192 Severe, the last two "
             "being NCOP's own steps. The day MEAN is used, not the peak hour, because the WHO figures are "
             "24-hour values. Graded on an absolute concentration rather than on how unusual it is locally: "
             "percentile bands were tried first and rejected, because they flag a fixed share of days by "
             "construction and put 63-73 of 163 districts on the board whatever the weather was doing. This is "
             "the coarse dust the PM2.5 air lane cannot see - measured on 21 December 2026, Gwadar had 2,384 "
             "\u00b5g/m\u00b3 of dust while its PM2.5 AQI said little. In western Balochistan dust is chronic rather "
             "than episodic - Washuk was above the WHO guideline on 78 of 92 days - so read those districts as a "
             "standing condition. It is a 45 km model with nothing in Pakistan to check it against, and it is a "
             "concentration, not the visibility that actually closes a road. CAMS dust reaches about four whole days, not the week: measured on 21 December 2026 the fifth day came back part-filled and the sixth and seventh empty"),
    "tsunami": ("A SCREEN, never a warning. A magnitude 7.0+ earthquake no deeper than 70 km, either carrying USGS's "
                "own oceanic tsunami flag or inside the Makran subduction zone, puts the districts that front the sea "
                "on Advisory, or Warning from magnitude 7.5. Never Severe: only PMD and the national tsunami warning "
                "arrangements may say a wave is coming, and USGS states plainly that its flag does not mean one exists. "
                "Pakistan's exposure is Makran, which generated a destructive tsunami on 28 November 1945. This lane "
                "says 'go and ask now', nothing more - it models no wave, no arrival time and no run-up"),
    "food": "Food Security Watch level: Watch → Watch · Warning → Warning · Alert → Severe",
    "drought": ("Rain over the last 90 days as % of normal (CHIRPS v3) and vegetation condition (MODIS VCI, 0 = worst on record): "
                "rain under 75% alone → Watch · plus vegetation stress (VCI under 0.35) → Advisory · rain under 50% and VCI under 0.2 → Warning. "
                "Never Severe (that needs an official drought declaration)"),
    "fog": ("Measured visibility at a PMD or airport station, where the air is humid enough for the cut to be fog "
            "rather than smog: 1-2 km → Watch · 500 m-1 km → Advisory · 200-500 m → Warning · under 200 m → Severe "
            "(WMO calls visibility under 1 km fog; the finer steps are the categories used across the Indo-Gangetic plain). "
            "For the days ahead, the Fog Stability Index from ECMWF IFS, but only where dawn humidity reaches 94% - "
            "the index alone flagged 138 of 141 districts on 7 Dec 2026, so saturation is required first and the index "
            "then grades it: high-chance class → Advisory, and a Watch where the saturated air covers under a tenth of "
            "the district. Smoke, haze and dust are excluded and left to the air hazard. Not reported where the ground "
            "sits above the 850 hPa level, because the index cannot be computed there"),
    "fire": ("Canadian Fire Weather Index, computed from ECMWF IFS at local noon (temperature, humidity from "
             "dewpoint, 10 m wind, 24-hour rain) and graded against each place's OWN record for the month, "
             "built from ten years of ERA5-Land reanalysis: above its median → Watch · above its 75th "
             "percentile → Advisory · above its 90th → Warning · above its 95th → Severe. Nothing above Watch "
             "is given unless the index also clears the EFFIS 'moderate' edge of 21.3, so a damp month cannot "
             "reach a high level on rarity alone. The EFFIS classes (11.2 moderate, 21.3 high, 38 very high, "
             "50 extreme, 70 very extreme) are still printed as the number behind the level. Absolute EFFIS "
             "edges are NOT used to set the level: measured against MODIS fire detections over May-June 2022 "
             "they sat at Warning or above on two district-days out of three and their worst class was less "
             "dangerous than the one below it. The calibrated level scores 0.79 over districts with real tree "
             "cover. Fire danger is not reported at all where under a tenth of the ground is burnable. The "
             "index measures fire WEATHER: it says the fuel is dry and the air will carry a fire, never that "
             "one will start, and almost every forest fire in Pakistan is human-lit"),
    "pmd": "PMD warning colour covering at least a tenth of the district: blue → Watch · yellow → Advisory · orange → Warning · red → Severe",
    "coastal": ("Highest wave of the day just offshore (Open-Meteo Marine forecast), on the WMO sea state code "
                "(WMO-No. 306, Code table 3700): 1.25-2.5 m moderate → Watch · 2.5-4 m rough → Advisory · 4-6 m very "
                "rough → Warning · over 6 m high → Severe. Rough sea is the threshold that matters for Pakistan's "
                "fishing fleet, which is mostly small craft. Eight points just offshore each speak for the districts "
                "they sit off; districts that do not front the sea are not reported. A cyclone out in the Arabian Sea "
                "lifts these wave heights days before any landfall, which is what this lane is for - NCOP does not "
                "attempt to detect cyclone formation itself, because sea-surface temperature off Pakistan is above the "
                "genesis threshold most of the year and would warn of nothing"),
    "intrusion": ("How much water the Indus is passing to the sea below Kotri barrage, the last barrage above the "
                  "delta, against the 13,813 cusecs a steady 10 MAF a year would mean: below that → Watch · under "
                  "5,000 cusecs → Advisory · under 1,000 → Warning · nothing at all → Severe. The requirement is "
                  "DISPUTED, not settled: published estimates of what the delta needs run from 8.7 MAF a year "
                  "(the 2005 escapages study) to 35 MAF (IUCN Pakistan), and the 1991 Water Accord recognises a need "
                  "for minimum escapages without fixing any figure, so 10 MAF is used as a benchmark and named as "
                  "one. In the dry season, when barrages routinely pass nothing downstream, the level is held at "
                  "Advisory - the intrusion is real but it is not an emergency of that day. Reported for Thatta, "
                  "Sujawal and Badin, the delta districts the sea actually reaches"),
}

_STATE = {"doc": None, "at": 0.0, "building": False, "error": None, "progress": None, "progress_at": 0.0,
          "pmd": None, "pmd_at": 0.0, "pmd_error": None, "pmd_last_n": 0, "pmd_last_at": 0.0}
_lock = threading.Lock()

# ---- what a build does, in the order it does it ----------------------------
# The board pulls fourteen sources together and the first build after a restart can take a minute,
# so the wait is shown as a task list that ticks off instead of one spinner: an operations room
# needs to know WHICH source it is waiting for, and whether one came back stale or failed.
TASKS = [
    ("grid", "District grid, population and exposure"),
    ("ecmwf", "ECMWF IFS district reports: rain, snow, heat, wind, ice"),
    ("models", "Cross-check models: PMD WRF, GDPS, NOAA GEFS, Meteoblue"),
    ("second_model", "More models for cold, heat and wind (NOAA GFS, PMD WRF, NOAA GEFS)"),
    ("snow_model", "A second model for snow: is it snow, and does anyone else expect it"),
    ("lhasa2", "NASA LHASA-2 landslide nowcast"),
    ("drought", "Drought and soil moisture"),
    ("stations", "PMD weather stations: SYNOP, METAR, flood AWS"),
    ("glof", "PMD glacier-lake stations (GLOF)"),
    ("meteoblue", "Meteoblue: PMD bulletins, wind shear, air quality, observed imagery"),
    ("fog", "Dense fog: station visibility and the Fog Stability Index"),
    ("fire", "Fire danger: Fire Weather Index, spun up on reanalysis"),
    ("watches", "National Flood Watch and Food Security Watch"),
    ("pmd", "PMD district warnings"),
    ("pmd_layers", "PMD city forecast, heat watch, monsoon warnings, lightning, NWFC stations"),
    ("inbox", "World Natural Disasters alert inbox"),
    ("coastal", "Coast: offshore wave forecast and the Indus below Kotri"),
    ("quake", "Earthquake shaking (USGS realtime) and the tsunami screen"),
    ("dust", "Blowing dust (CAMS)"),
    ("mhvra", "District risk profile (MHVRA)"),
    ("situation", "Situation awareness: knock-on effects"),
    ("rank", "Ranking districts, comparing with yesterday"),
]
_TASK_OF = {"_ecmwf": "ecmwf", "_second_model": "second_model", "_snow_model": "snow_model", "_models": "models", "_lhasa2": "lhasa2", "_drought": "drought",
            "_stations": "stations", "_glof": "glof", "_glof_and_lakes": "glof",
            "_meteoblue": "meteoblue", "_fog": "fog", "_fire": "fire", "_quake": "quake", "_dust": "dust",
            "_watches": "watches", "_pmd": "pmd",
            "_pmd_layers": "pmd_layers", "_coastal": "coastal"}


def _progress_init():
    _STATE["progress"] = [{"id": i, "label": l, "state": "wait", "ms": None, "detail": None} for i, l in TASKS]
    _STATE["progress_at"] = time.time()


def _task(tid, state, detail=None, t0=None):
    """Mark one task: wait -> run -> done / warn (came back stale or still preparing) / fail."""
    for row in _STATE.get("progress") or []:
        if row["id"] == tid:
            row["state"] = state
            if detail is not None:
                row["detail"] = str(detail)[:160]
            if t0 is not None:
                row["ms"] = int((time.time() - t0) * 1000)
            return


STATE_WORD = {"ok": "up to date", "stale": "stale", "preparing": "still being prepared",
              "unavailable": "unavailable", "check": "needs checking"}


def _task_state(rows):
    """done when every source is up to date, fail only when NOTHING usable came back.

    A task bundles several sources - the ECMWF one alone carries eleven. Marking the whole
    task failed because one of them is down put a cross against eleven sources when ten were
    fine, which reads as a crash the board did not have. A partial result is a warning that
    names what is missing; a cross now means the task genuinely brought back nothing. Hard
    failures (the part itself raising) are still marked "fail" directly by build().
    """
    states = [r.get("state") for r in rows]
    if not states:
        return "done"
    if all(st == "unavailable" for st in states):
        return "fail"
    return "warn" if any(st != "ok" for st in states) else "done"


def _task_detail(rows):
    """Say how much of the task came back, then name what did not and why.

    A task shown as anything but done has to say which of its sources is missing, or the
    mark is unreadable.
    """
    bad = [f"{r.get('label')} ({STATE_WORD.get(r.get('state'), r.get('state'))})"
           for r in rows if r.get("state") != "ok"]
    if not bad:
        return None
    ok = len(rows) - len(bad)
    head = f"{ok} of {len(rows)} ready" if ok and len(rows) > 1 else ""
    return "; ".join([head] + bad) if head else "; ".join(bad)


def progress():
    """The running build's task list, for the loading view. No I/O: just what _STATE holds."""
    rows = _STATE.get("progress") or []
    return {"tasks": rows, "building": bool(_STATE["building"]),
            "elapsed_s": round(time.time() - _STATE["progress_at"], 1) if _STATE["progress_at"] else None,
            "have_board": _STATE["doc"] is not None, "error": _STATE["error"],
            "done": sum(1 for r in rows if r["state"] in ("done", "warn", "fail")), "total": len(rows)}


def _today():
    return datetime.now(PKT).date()


def _lead(day_iso):
    try:
        return (date.fromisoformat(day_iso[:10]) - _today()).days
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# HOW FAR AHEAD THE BOARD IS ALLOWED TO SPEAK
# ---------------------------------------------------------------------------
# The board used to stop at seven days because that is what it had always done, not because
# anything said it should. Two things were established before this was widened.
#
# 1. WHAT THE DATA REACHES. Measured 14 Dec 2026 against the live Earth Engine collection:
#    the ECMWF IFS open run carries 85 steps to forecast_hours 360 - FIFTEEN days - and every
#    band the board reads is published at all 85 of them. The ten-day cap this file inherited
#    was a cap on NCOP, not on ECMWF. The five extra days cost almost nothing, because a
#    district report is one computePixels over a 73 x 59 grid: 10 -> 15 days measured at
#    1.0 -> 1.0 s for rain, 1.1 -> 1.2 s for the lowest temperature, 1.6 -> 1.2 s for gusts
#    and 1.3 -> 2.0 s for snow (district_reports.HORIZON_DAYS).
#
# 2. WHAT THE DATA IS WORTH THERE, which is the part that decides this.
#
#    THE LITERATURE. WMO-No. 485, Manual on the GDPFS, Appendix I-4, defines the MEDIUM RANGE
#    as beyond 72 h and up to 240 h - ten days - and the EXTENDED RANGE as beyond ten days and
#    up to thirty, where it says forecasts are "usually averaged and expressed as a departure
#    from climate values", NOT given as daily values. Zhang, Sun, Magnusson, Buizza, Lin, Chen
#    & Emanuel (2019), "What Is the Predictability Limit of Midlatitude Weather?", J. Atmos.
#    Sci. 76(4), 1077-1091, DOI 10.1175/JAS-D-18-0269.1, put the skilful lead time of
#    instantaneous midlatitude weather at about 10 days, with an intrinsic limit near two
#    weeks that no better model can pass. ECMWF's own scale-dependent verification (ECMWF
#    Newsletter 174) loses useful precipitation skill - fractions skill score above 0.5 - after
#    about 8 to 9 days even at 100-200 km scales, while 2 m temperature holds an anomaly
#    correlation of 0.6 to about 10 days. Precipitation dies first; temperature lasts longest.
#
#    NCOP'S OWN MEASUREMENT, which matters more here because it is this board's own bands on
#    this board's own grid. Four consecutive 00Z runs (10->11, 11->12, 12->13, 13->14 Dec 2026)
#    were asked the same question: for the same valid day, do two runs a day apart put a cell
#    in the same band? Pooled over all 4,307 ECMWF cells, counting only cells where at least
#    one run fired:
#
#      lead        rain              lowest temp          gusts              snow
#              same / within 1    same / within 1    same / within 1    same / within 1
#       0       .41 / .97          .91 / 1.00         .61 / 1.00         .42 / .96
#       3       .49 / 1.00         .88 / 1.00         .42 / .96          .49 / .97
#       6       .38 / .99          .81 / .99          .31 / .99          .31 / .79
#       7       .19 / .93          .71 / .92          .23 / .99          .14 / .54
#       9       .16 / .92          .62 / .91          .22 / .97          .14 / .58
#      11       .05 / .86          .59 / .89          .03 / .94          .10 / .59
#      13        -  / -            .55 / .90          .13 / .99           -  / .83
#
#    Read the "within 1" column. TEMPERATURE is the only field that still lands within one band
#    nine times in ten at a fortnight, which is exactly what the literature predicts. RAIN holds
#    to about day 11 and then goes. SNOW falls off a cliff at day 7 - .79 at day 6, .54 at
#    day 7 - so snow is NOT extended at all: its own numbers say it has no business past the
#    week it already had. GUSTS stay within a band only because almost every firing cell sits
#    just over the 62 km/h line; their exact band is a coin flip from day 7 and worthless by
#    day 10, which agrees with the 9.4% IFS/GFS agreement already published on the Accuracy tab.
#
# THE RULE THIS PRODUCES. A hazard keeps a LEVEL - a place in the ranking, a share of the
# priority index, a people total - only out to the last lead at which its band survives a
# change of run. Past that the forecast is not thrown away: it is still drawn in the charts and
# still worded in the outlook, but as a SIGNAL rather than a level, and it never ranks a
# district or counts a person. No hazard's existing horizon is shortened by any of this.
HORIZON_DAYS = 15                  # what ECMWF publishes, and what the charts and outlook cover
MEDIUM_RANGE_DAYS = 10             # WMO-No. 485: the medium range ends at 240 h
WEEK_DAYS = 7                      # what the board showed before this, kept as the default window

# Last lead (days ahead, 0 = today) at which each hazard may still set a LEVEL. Anything not
# listed keeps the week it already had. Values come from the table above, never from taste.
HAZARD_HORIZON = {
    "cold": 14,        # within one band .89-.93 all the way to day 13
    "heat": 14,        # same field, same behaviour; and the 6 h maximum keeps the peak honest
    "rain": 9,         # within one band .92 at day 9, .86 by day 11
    "landslide": 9,    # read off the same rain report, so it cannot outlive it
    "wind": 9,         # exact band already a coin flip by day 7; .06 by day 10
    "snow": 6,         # .54 within one band at day 7: not extended
    "avalanche": 6,    # read off the same snow report
    "storm": 6,        # convection at a fortnight is not a forecast; CAPE is 6-hourly past 144 h
    "air": 6,          # CAMS reaches about six days and no further
}
LEVEL_HORIZON_DEFAULT = 6          # everything else: the week it already had

# Hazards that do NOT come from an NCOP forecast and so are not NCOP's to cap. A PMD warning
# states its own validity and NCOP does not second-guess it; a GLOF sensor, a station reading,
# a river swath and the background lanes are observations or standing facts, not model days.
# They are limited by their own source's reach, which is why they are listed here rather than
# given a number that nothing in the code would actually enforce - the cap below is applied by
# _ranks(), and _ranks() is not on any of their paths. Publishing 6 for them was simply wrong:
# PMD warnings were already landing on day 7 and would have been drawn in a column the board
# had just labelled "past the horizon".
SOURCE_SETS_OWN_HORIZON = ("pmd", "glof", "flood", "coastal", "food", "drought", "intrusion",
                           "fog", "fire", "quake", "tsunami")


def hazard_horizon(h):
    """Last lead at which hazard `h` may set a level."""
    if h in SOURCE_SETS_OWN_HORIZON:
        return HORIZON_DAYS - 1
    return HAZARD_HORIZON.get(h, LEVEL_HORIZON_DEFAULT)


# Past the medium range, a hazard must clear ADVISORY to set a level. This is the one number
# here that is not about whether the forecast is right - it is about whether it still tells
# districts APART, which is the trap this project has walked into twice before (the Fog
# Stability Index flagged 138 of 141 districts; rain once scored 99.97% in a dry month).
#
# MEASURED on the live board, 14 Dec 2026, over all 162 districts, the cold lane by lead:
#
#   lead      0    3    6    7    9   11   12   13   14
#   Watch    20   26   10   14   27   31   54   65   76     <- inflates almost fourfold
#   Advisory+ 46   43   43   53   54   60   63   55   45    <- flat across the fortnight
#
# At day 14 three quarters of the country carried a cold entry, and essentially every extra
# one was a Watch: the forecast relaxes towards climatology, and late-December climatology
# puts most of Pakistan under +4 degC at night somewhere over a tenth of its area. A Watch
# covering 75% of districts tells an operator nothing. The SERIOUS end does not do this at
# all - Advisory and above is 46 districts on day 0 and 45 on day 14 - so the extended range
# is perfectly capable of carrying the cold that matters. Only the bottom rung is noise, and
# only the bottom rung is dropped.
EXTENDED_MIN_LEVEL = 2             # "Advisory" on the 0-4 ladder


def _ranks(h, lead, lvl=None):
    """May a reading of hazard `h` at this lead set a level and rank a district?

    `lvl` is optional so a caller can ask the question once per FRAME, before it knows any
    district's level, and again per district once it does. Leaving it out skips the
    extended-range floor rather than applying it to an unknown level.
    """
    if lead is None or not 0 <= lead <= hazard_horizon(h):
        return False
    if lvl is None:
        return True
    if int(lvl) < 1:
        return False               # Normal is not a reading; it never ranks, at any lead
    if lead >= MEDIUM_RANGE_DAYS and h not in SOURCE_SETS_OWN_HORIZON:
        return int(lvl) >= EXTENDED_MIN_LEVEL
    return True


def _conf_forecast(lead):
    """Single-model forecast confidence by lead time (days ahead).

    The first three steps are unchanged. The two beyond the week are set from the run-to-run
    table above, scaled off the day-0 figure: at day 7-9 a temperature band survives a change
    of run about three quarters of the time against nine tenths on day 0, and past day 10
    only about three fifths. They are deliberately a little lower than that ratio, because
    run-to-run agreement is an upper bound on skill - two runs can agree and both be wrong.
    """
    if lead is None:
        return 0.6
    if lead <= 2:
        return 0.8
    if lead <= 5:
        return 0.7
    if lead <= 6:
        return 0.6
    return 0.5 if lead < MEDIUM_RANGE_DAYS else 0.4


def _age_txt(seconds):
    if seconds is None:
        return "unknown"
    h = seconds / 3600
    return f"{round(seconds / 60)} min" if h < 1 else f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} days"


# ------------------------------------------------------------------ forecast hazards
def _area_note(avg_txt, level, bounds, unit):
    """Value text for an area-based level: the district average, plus the band that set the level when the
    average itself is below it (the level is the highest band covering at least AREA_SHARE of the district)."""
    if not level or not bounds or level > len(bounds):
        return avg_txt
    lo = bounds[level - 1]
    return f"{avg_txt}; {lo:g}{unit}+ over at least {round(AREA_SHARE * 100)}% of the district"


# Thunderstorms. CAPE on its own forecasts nothing - a sounding with 3,000 J/kg and no lift gives a
# clear afternoon - so a storm is only raised where instability AND rain appear on the same day in
# the same district. It is capped at Warning because the thing that separates an ordinary
# thunderstorm from a damaging, organised one is deep-layer wind shear (Rasmussen & Blanchard 1998;
# Craven & Brooks 2004; Brooks 2009), and NCOP does not carry a shear field: claiming Severe from
# CAPE alone would be inventing the half of the ingredient list that is missing.
STORM_CAPE = [1000, 2500, 4000]          # J/kg -> Watch, Advisory, Warning
STORM_RAIN_MM = 10.0                     # the trigger has to actually be forecast to arrive


def _storm(entries, docs):
    cape_doc, tp = docs.get("ecmwf_cape"), docs.get("ecmwf_total_precip")
    if not cape_doc or not tp:
        return
    # CAPE frames are 6-hourly, so take the day's peak per district.
    peak = {}
    for fi, f in enumerate(cape_doc["frames"]):
        vals = cape_doc["records"][fi].get("max") or []
        day = peak.setdefault(f["date"], {})
        for i, v in enumerate(vals):
            if v is not None and v > day.get(i, -1):
                day[i] = v
    rain_by_date = {f["date"]: tp["records"][fi].get("mean") or [] for fi, f in enumerate(tp["frames"])}
    for date, by_district in peak.items():
        lead = _lead(date)
        if not _ranks("storm", lead):
            continue
        rain = rain_by_date.get(date) or []
        for i, cape in by_district.items():
            mm = rain[i] if i < len(rain) and rain[i] is not None else 0.0
            if cape < STORM_CAPE[0] or mm < STORM_RAIN_MM:
                continue
            lvl = sum(1 for b in STORM_CAPE if cape >= b)
            entries.append((i, {"h": "storm", "lvl": lvl, "day": lead,
                                "v": f"{cape:,.0f} J/kg of instability with {mm:.0f} mm of rain forecast",
                                "src": "ECMWF IFS", "conf": round(0.7 * _conf_forecast(lead), 2),
                                "people": None, "x": None}))


_AREA_KM2 = {"v": None}


def _district_area_km2():
    """Ground area of every district, in km2. Static - the boundaries never move.

    Counted on the raster the whole board already uses, with each cell weighted by cos(lat):
    a 0.025 deg cell covers about 13% less ground at Khunjerab than at Karachi, and an unweighted
    count would hand the northern districts an area they do not have. The reports need this to
    say "isolated", "scattered" or "widespread", which are AREAL coverage terms (WMO/NWS usage) -
    counting districts instead weights Islamabad the same as Chagai.
    """
    if _AREA_KM2["v"] is not None:
        return _AREA_KM2["v"]
    R = dr.raster()
    h, w = R["shape"]
    did = np.where(R["pos"] >= 0, R["d"][np.maximum(R["pos"], 0)] + 1, 0).reshape(h, w)
    # Row 0 is the north edge of the board's own window; cell centres, not edges.
    lat = dr._WIN["north"] - (np.arange(h) + 0.5) * dr._FINE
    cell = (dr._FINE * 111.32) ** 2                       # km2 at the equator
    wgt = (np.cos(np.radians(lat)) * cell)[:, None]
    n = len(R["meta"])
    out = np.zeros(n + 1)
    np.add.at(out, did.ravel(), np.broadcast_to(wgt, did.shape).ravel())
    _AREA_KM2["v"] = [round(float(out[i + 1]), 1) for i in range(n)]
    return _AREA_KM2["v"]


def _rain_only(total_mm, snow_mm, total_level):
    """(rain in mm, its level) once the snow has been taken out of the total precipitation.

    Snow is its own hazard, so the rain lane never counts it twice. Where the fall is mostly
    rain the district keeps total precipitation's AREA-based level, which is the honest one;
    where a fifth or more of it is snow that level belongs to the snow, so the rain level is
    read off the rain-only district average instead. _series charts the same rule, so the
    rain curve and the rain chip cannot disagree.
    """
    s = snow_mm or 0
    rain = max(0.0, total_mm - s)
    bounds = dr.RAIN["bounds"]
    mostly_rain = s < 0.2 * total_mm
    level = total_level if mostly_rain else int(np.searchsorted(bounds, rain, side="right"))
    return rain, level, mostly_rain


_PT_STATE = {"state": None}      # the precipitation-type report's own code, for its form row


def _ecmwf(entries, status):
    _DOCS.clear()
    docs = _DOCS
    for key in ("ecmwf_total_precip", "ecmwf_snowfall", "heat_index_fc", "ecmwf_cyclone", "ecmwf_temp_2m",
                "ecmwf_min_temp", "ecmwf_cape", "ecmwf_runoff", "ecmwf_soil_moisture",
                "ecmwf_precip_type", "hawanama_pm25_forecast"):
        code, doc = dr.report(key)
        docs[key] = doc if code == 200 else None
        if key == "ecmwf_precip_type":
            # 202 means the report is still being built, which is not the same as broken.
            _PT_STATE["state"] = "ok" if code == 200 else "preparing" if code == 202 else "unavailable"
        status.append({"id": key, "label": {"ecmwf_total_precip": "ECMWF rain", "ecmwf_snowfall": "ECMWF snow",
                                            "heat_index_fc": "ECMWF heat index", "ecmwf_cyclone": "ECMWF wind",
                                            "ecmwf_temp_2m": "ECMWF temperature",
                                            "ecmwf_min_temp": "ECMWF lowest temperature of the day",
                                            "ecmwf_precip_type": "ECMWF precipitation type",
                                            "ecmwf_cape": "ECMWF thunderstorm fuel",
                                            "ecmwf_runoff": "ECMWF surface runoff", "ecmwf_soil_moisture": "ECMWF soil wetness",
                                            "hawanama_pm25_forecast": "Hawanama PM2.5 forecast"}[key],
                       "state": "ok" if code == 200 else "preparing" if code == 202 else "unavailable",
                       "as_of": doc.get("run") if code == 200 else None,
                       "detail": None if code == 200 else str(doc)[:120]})
    snow = docs["ecmwf_snowfall"]
    snow_by_date = {f["date"]: snow["records"][i]["mean"] for i, f in enumerate(snow["frames"])} if snow else {}
    rain_bounds, rain_from = dr.RAIN["bounds"], dr.RAIN["exposure_from"]

    tp = docs["ecmwf_total_precip"]
    if tp:
        for fi, f in enumerate(tp["frames"]):
            lead = _lead(f["date"])
            if not _ranks("rain", lead):
                continue
            rec, sm = tp["records"][fi], snow_by_date.get(f["date"])
            for i, (mean, lvl) in enumerate(zip(rec["mean"], rec.get("level") or [])):
                if mean is None:
                    continue
                s = (sm[i] or 0) if sm else 0
                rain, level, mostly_rain = _rain_only(mean, s, lvl)
                if _ranks("rain", lead, level):
                    people = (rec.get("exposed") or {}).get("population", {}).get(str(i)) if level >= rain_from and mostly_rain else None
                    entries.append((i, {"h": "rain", "lvl": level, "day": lead, "v": (_area_note(f"{rain:.0f} mm rain on average", level, rain_bounds, " mm")
                                              if mostly_rain and rain < rain_bounds[level - 1] else f"{rain:.0f} mm rain (district average)"),
                                        "src": "ECMWF IFS", "conf": _conf_forecast(lead), "people": people,
                                        "x": _infra(rec, i) if people is not None else None}))
    for key, code, unit in (("ecmwf_snowfall", "snow", "cm new snow"), ("heat_index_fc", "heat", "°C feels-like (peak)"),
                            ("ecmwf_cyclone", "wind", "km/h gust (peak)"),
                            ("ecmwf_min_temp", "cold", "°C at its coldest"),
                            ("ecmwf_temp_2m", "cold", "°C average for the day")):
        doc = docs[key]
        if not doc:
            continue
        # Cold is read from ONE field, not two. The day's minimum is strictly the better one
        # for frost, so the average is a FALLBACK and is skipped whenever the minimum is there.
        # Emitting both put two rows on every district - "-1.0 C at its coldest" beside
        # "+6.2 C average for the day" for the same district and day, which is confusing rather
        # than corroborating - and grew the payload 47% (832 -> 1225 kB, measured 9 Dec 2026).
        if key == "ecmwf_temp_2m" and docs.get("ecmwf_min_temp"):
            continue
        frm = doc["spec"].get("exposure_from")
        for fi, f in enumerate(doc["frames"]):
            lead = _lead(f["date"])
            if not _ranks(code, lead):
                continue
            rec = doc["records"][fi]
            val = rec["max"] if doc["spec"].get("value") == "max" else rec["mean"]
            for i, lvl in enumerate(rec.get("level") or []):
                if _ranks(code, lead, lvl):
                    people = (rec.get("exposed") or {}).get("population", {}).get(str(i)) if frm is not None and lvl >= frm else None
                    # Cold is the one ladder that crosses zero, where whole degrees cannot say
                    # which side of freezing a district is on: -0.4 and +0.4 both print as "0".
                    txt = (f"{val[i]:.{1 if code == 'cold' else 0}f} {unit}"
                           if val[i] is not None else "")
                    bounds = doc["spec"].get("bounds")
                    if txt and doc["spec"].get("cold") and bounds:
                        # Cold bounds are held negated (see district_reports.TEMP2M), and colder is
                        # worse, so the band reads "-10 °C or below", not "10 °C+".
                        thr = -bounds[int(lvl) - 1]
                        if val[i] > thr:
                            txt = (f"{txt} on average; {thr:g} °C or below over at least "
                                   f"{round(AREA_SHARE * 100)}% of the district")
                    elif txt and doc["spec"].get("value") != "max" and bounds and val[i] < bounds[int(lvl) - 1]:
                        txt = _area_note(f"{txt} on average", int(lvl), bounds, " cm" if code == "snow" else f" {unit.split()[0]}")
                    e = {"h": code, "lvl": int(lvl), "day": lead, "v": txt,
                         "src": "ECMWF IFS", "conf": _conf_forecast(lead), "people": people,
                         "x": _infra(rec, i) if people is not None else None}
                    # A SECOND reading of the same forecast on the heat card, never a level of
                    # its own. The heat index says how hot the air feels; the wet bulb says
                    # whether a body can shed heat at all, which is the quantity the South Asian
                    # mortality literature is built on. Attached only above WETBULB_FLOOR and
                    # only to heat, so it costs nothing on the other three lanes or in winter.
                    if code == "heat":
                        wbf = (doc.get("wetbulb") or [])
                        wbv = (wbf[fi].get("max") or []) if fi < len(wbf) else []
                        w = wbv[i] if i < len(wbv) else None
                        if w is not None and w >= WETBULB_FLOOR:
                            e["wb"] = round(float(w), 1)
                    entries.append((i, e))
    # LAST of the ECMWF work, so the form of the precipitation can be written onto every
    # rain, snow and cold reading the lane has just made. Annotates only - see board_precip_type.
    try:
        from . import board_precip_type as bpt
        status.append(bpt.row(docs.get("ecmwf_precip_type"),
                              bpt.annotate(entries, docs.get("ecmwf_precip_type"), _lead),
                              state=_PT_STATE.get("state")))
    except Exception:
        log.warning("decision board: precipitation form failed", exc_info=True)
        status.append({"id": "precip_form", "label": "What is falling (ECMWF precipitation type)",
                       "state": "unavailable", "as_of": None,
                       "detail": "could not be worked out on this build"})
    _storm(entries, docs)
    # Area-wide landslide (rain) and snow-slide (snow) chance: possible -> Advisory (2), high -> Warning (3)
    for key, code in (("ecmwf_total_precip", "landslide"), ("ecmwf_snowfall", "avalanche")):
        doc = docs[key]
        ah = (doc or {}).get("area_hazard") or {}
        for fi, pf in enumerate(ah.get("per_frame") or []):
            lead = _lead(doc["frames"][fi]["date"])
            if not _ranks(code, lead):
                continue
            for i, (hi, po) in (pf.get("by_district") or {}).items():
                level = 3 if hi >= 1 else 2 if po >= 1 else 0
                if level:
                    entries.append((int(i), {"h": code, "lvl": level, "day": lead,
                                             "v": f"{hi:,.0f} km² high chance, {po:,.0f} km² possible",
                                             "src": "Board rule on ECMWF", "conf": _conf_forecast(lead) * 0.9, "people": None}))
    _air(entries, status, docs["hawanama_pm25_forecast"])


# ------------------------------------------------------------------ air pollution
AQ_LEVEL = {"usg": 1, "unhealthy": 2, "very_unhealthy": 3, "hazardous": 4}
AQ_WORD = ["", "unhealthy for sensitive groups", "unhealthy", "very unhealthy", "hazardous"]
AQ_SNAPSHOT_MAX_AGE_S = 6 * 3600
AQ_REFRESH_AFTER_S = 3 * 3600      # older than this: ask the Air Quality Watch to rebuild (in the background) ...
AQ_REFRESH_EVERY_S = 3600          # ... at most once an hour, so the board never multiplies Hawanama/CAMS calls
AQ_CONF = {"high": 0.95, "medium": 0.85, "low": 0.65}


def _aq_snapshot():
    """Newest Air Quality Watch snapshot on disk (written by aqi_watch.build) and its age; no network."""
    folder = os.path.join(settings.MEDIA_ROOT, "aqi_snapshots")
    try:
        files = sorted(f for f in os.listdir(folder) if f.endswith(".json"))
    except OSError:
        return None, None
    if not files:
        return None, None
    path = os.path.join(folder, files[-1])
    with open(path, encoding="utf-8") as f:
        snap = json.load(f)
    return snap.get("aqi", snap), time.time() - os.path.getmtime(path)


def _aq_refresh():
    """Rebuild the Air Quality Watch digest in the background (the same build the story runs; it saves the
    snapshot this board reads). The next board build picks it up."""
    now = time.time()
    if now - _STATE.get("aq_kick", 0.0) < AQ_REFRESH_EVERY_S:
        return
    _STATE["aq_kick"] = now
    try:
        from . import hawanama_client as hc
        hc._watch_refresh_async(7)
    except Exception:
        log.warning("decision board: Air Quality Watch refresh could not start", exc_info=True)


def _district_of_point(lon, lat):
    """District index of the district-raster pixel nearest to a point (None if outside every district)."""
    R = dr.raster()
    k = int(np.argmin((R["lon"] - lon) ** 2 + (R["lat"] - lat) ** 2))
    if (R["lon"][k] - lon) ** 2 + (R["lat"][k] - lat) ** 2 > 0.05 ** 2:
        return None
    return int(R["d"][k])


def _air(entries, status, hawanama_fc):
    covered = set()
    try:
        aq, age = _aq_snapshot()
    except (OSError, ValueError) as e:
        aq, age = None, None
        log.warning("decision board: AQ snapshot unreadable: %s", e)
    if age is None or age > AQ_REFRESH_AFTER_S:
        _aq_refresh()
    if aq and (aq.get("observed") or aq.get("forecast")):
        stale = age is not None and age > AQ_SNAPSHOT_MAX_AGE_S
        status.append({"id": "aq", "label": "National Air Quality Watch", "state": "stale" if stale else "ok",
                       "as_of": aq.get("generated_at"), "detail": f"{_age_txt(age)} old" + ("; a refresh has been requested" if stale else "")})
        best = {}                                         # (district, day) -> (level, conf, text, src)
        obs = aq.get("observed") or {}
        dates = obs.get("dates") or []
        today = _today().isoformat()
        for c in obs.get("cities") or []:
            i = _district_of_point(c.get("lon"), c.get("lat"))
            if i is None:
                continue
            covered.add(i)
            ser = c.get("series") or []
            if not ser or not dates or ser[-1] is None:
                continue
            lead = _lead(dates[-1])
            if lead is None or lead < -1:                  # older than yesterday: not "today" any more
                continue
            cat = _aq_category(ser[-1].get("aqi"))
            lvl = AQ_LEVEL.get(cat, 0)
            if not lvl:
                continue
            conf = AQ_CONF.get(c.get("confidence"), 0.65) * (0.7 if stale else 1)
            txt = (f"{c['city']}: PM2.5 {ser[-1].get('pm25', 0):.0f} µg/m³ 24-hour mean on {dates[-1]} ({AQ_WORD[lvl]}; "
                   f"{c.get('n_stations', 1)} station(s), confidence {c.get('confidence')})")
            _keep(best, (i, 0), (lvl, conf, txt, "National Air Quality Watch (stations)"))
        fc = aq.get("forecast") or {}
        base = fc.get("today") or today
        for c in fc.get("cities") or []:
            i = _district_of_point(c.get("lon"), c.get("lat"))
            if i is None:
                continue
            covered.add(i)
            for dd in c.get("days") or []:
                if not dd:
                    continue                      # the Watch leaves a day empty when it has no forecast for it
                lead_from_base = int(dd.get("lead") or 0)
                day = (_lead(base) or 0) + lead_from_base
                lvl = AQ_LEVEL.get(dd.get("category"), 0)
                if not lvl or not _ranks("air", day):
                    continue
                hit = {1: 0.71, 2: 0.65, 3: 0.61, 4: 0.61}.get(lead_from_base, 0.6)
                txt = (f"{c['city']}: forecast PM2.5 {dd.get('pm25', 0):.0f} µg/m³ ({AQ_WORD[lvl]}; likely range AQI {dd.get('lo')}-{dd.get('hi')}; "
                       f"right category {round(hit * 100)}% of the time at this lead in the Watch's backtest)")
                _keep(best, (i, day), (lvl, hit * (0.7 if stale else 1), txt, "National Air Quality Watch (station-corrected forecast)"))
        # Pollutants other than PM2.5. The EPA AQI is the HIGHEST sub-index across pollutants,
        # not the PM2.5 one, and the Watch already works that out - the board simply was not
        # reading it. Goes through _keep like everything else, so a measured PM2.5 reading at
        # the same or a higher level still wins. See board_air_pollutants for the measurements.
        try:
            from . import board_air_pollutants as bap
            more, prow = bap.readings(aq, _district_of_point, _lead,
                                      lambda cat: AQ_LEVEL.get(cat, 0),
                                      lambda lvl: AQ_WORD[lvl], stale)
            status.append(prow)
            for i, e in more:
                covered.add(i)
                _keep(best, (i, e["day"]), (e["lvl"], e["conf"], e["v"], e["src"]))
        except Exception:
            log.warning("decision board: non-PM2.5 pollutants failed", exc_info=True)
            status.append({"id": "aq_pollutants", "label": "Pollutants other than PM2.5 (CAMS)",
                           "state": "unavailable", "as_of": None,
                           "detail": "could not be worked out on this build"})
        for (i, day), (lvl, conf, txt, src) in best.items():
            entries.append((i, {"h": "air", "lvl": lvl, "day": day, "v": txt, "src": src, "conf": round(conf, 2), "people": None,
                                "stale": stale}))
    else:
        status.append({"id": "aq", "label": "National Air Quality Watch", "state": "unavailable", "as_of": None,
                       "detail": "No saved Air Quality Watch digest yet; open the Air Quality Watch story once to create it"})
    # Elsewhere: the Hawanama gridded forecast (beta)
    if hawanama_fc:
        best = {}
        for fi, f in enumerate(hawanama_fc["frames"]):
            lead = _lead(f.get("time") or f["date"])
            if not _ranks("air", lead):
                continue
            rec = hawanama_fc["records"][fi]
            for i, lvl in enumerate(rec.get("level") or []):
                if i in covered:
                    continue
                level = {2: 1, 3: 2, 4: 3, 5: 4}.get(int(lvl), 0)
                if level and (best.get((i, lead), (0,))[0] < level):
                    best[(i, lead)] = (level, rec["mean"][i])
        for (i, lead), (level, v) in best.items():
            entries.append((i, {"h": "air", "lvl": level, "day": lead,
                                "v": (f"{v:.0f} µg/m³ PM2.5 on average; {AQ_WORD[level]} air over at least {round(AREA_SHARE * 100)}% "
                                      f"of the district (no Air Quality Watch city here)") if v is not None else "",
                                "src": "Hawanama gridded forecast (beta)", "conf": 0.5, "people": None, "beta": True}))


def _aq_category(aqi):
    """US EPA AQI category key for an AQI value: the Air Quality Watch's own engine, so both always agree."""
    from . import aqi_engine
    return None if aqi is None else aqi_engine.category(aqi)


def _keep(best, key, val):
    if key not in best or (val[0], val[1]) > (best[key][0], best[key][1]):
        best[key] = val


# ------------------------------------------------------------------ landslides: LHASA2 second opinion
def _lhasa2(entries, status):
    from . import lhasa2_districts as l2
    state, doc = l2.districts()
    label = "NASA LHASA2 landslide nowcast"
    if state in ("preparing", "unavailable"):
        status.append({"id": "lhasa2", "label": label, "state": state, "as_of": None, "detail": doc.get("error")})
        return
    t = doc.get("date") or ""
    day = f"{t[:4]}-{t[4:6]}-{t[6:8]}" if len(t) >= 8 else "?"
    old = l2.age_days(t)
    if old is None or old > l2.MAX_AGE_DAYS:
        # A nowcast describes ground conditions on its own day; an old one says nothing about today.
        status.append({"id": "lhasa2", "label": label, "state": "stale", "as_of": day if day != "?" else None,
                       "detail": f"Meteoblue's LHASA2 feed has not updated since {day} ({old} days); not used until it does"})
        return
    stale = state == "stale" or old > 1
    status.append({"id": "lhasa2", "label": label, "state": "stale" if stale else "ok", "as_of": day,
                   "detail": f"nowcast for {day}; second opinion on the landslide rule"})
    per = {int(k): v for k, v in (doc.get("districts") or {}).items()}
    # 1) agreement with NCOP's landslide rule for today and tomorrow
    for i, e in entries:
        if e["h"] != "landslide" or (e.get("day") or 0) > 1:
            continue
        rec = per.get(i)
        if not rec:
            continue
        if rec["elevated"] >= AREA_SHARE:
            e["conf"] = round(min(0.95, e["conf"] + 0.15), 2)
            e["note"] = "LHASA2 agrees: " + l2.describe(rec)
        elif rec["max"] < 20:
            e["conf"] = round(e["conf"] * 0.85, 2)
            e["note"] = "LHASA2 does not show it: " + l2.describe(rec)
    # 2) LHASA2 on its own (Advisory at most, low confidence)
    for i, rec in per.items():
        lvl = l2.level_of(rec, AREA_SHARE)
        if lvl:
            entries.append((i, {"h": "landslide", "lvl": lvl, "day": 0, "v": l2.describe(rec),
                                "src": "NASA LHASA2 nowcast (via Meteoblue)", "conf": 0.5 if stale else 0.6, "people": None,
                                "stale": stale}))


# ------------------------------------------------------------------ Watches
def _coastal(entries, status):
    """Pakistan's coast: the wave forecast just offshore, and the Indus below Kotri.

    Both readers are cheap by design. The marine forecast is one HTTP request for all eight
    offshore points (free, no key, no quota). The Kotri outflow is already in memory from the
    flood lane's own fetch, so the intrusion reader costs nothing at all. See board_coastal
    for the WMO sea state bands, the disputed delta requirement, and what was left out.
    """
    from . import board_coastal as bc
    idx = _name_index()

    def index_of(name):
        return idx.get(name.strip().lower())

    got, row = bc.sea_state(index_of, _lead)
    status.append(row)
    entries.extend(got)

    try:
        from . import flood_store as fs
        rows, as_of = fs.live()
    except Exception as e:                               # noqa: BLE001 - the flood lane reports its own failures
        status.append({"id": "intrusion", "label": "Sea pushing into the Indus delta (Kotri barrage outflow)",
                       "state": "unavailable", "as_of": None,
                       "detail": f"Kotri outflow could not be read: {type(e).__name__}: {str(e)[:100]}"})
        return
    got, row = bc.intrusion(index_of, rows, as_of if isinstance(as_of, str) else
                            (as_of.isoformat() if hasattr(as_of, "isoformat") else None))
    status.append(row)
    entries.extend(got)


def _name_index():
    R = dr.raster()
    return {m["name"].strip().lower(): i for i, m in enumerate(R["meta"])}


_FLOOD = {"doc": None}


def _watches(entries, status, inbox):
    idx = _name_index()
    from . import flood_ews, foodsec_watch, hazard_season as hseason
    # Flood Watch
    try:
        doc = flood_ews.watch()
        _FLOOD["doc"] = doc
        flood_season = bool(hseason.in_season("flood"))
        age = doc.get("age_s")
        ttl = flood_ews.TTL_S if (doc.get("season") or {}).get("open") else flood_ews.TTL_OFF_S
        stale = age is not None and age > 2 * ttl
        status.append({"id": "flood", "label": "National Flood Watch", "state": "stale" if stale else "ok",
                       "as_of": doc.get("generated_at"), "detail": f"{_age_txt(age)} old" + (" — older than its normal refresh" if stale else "")})
        for d in doc.get("districts") or []:
            i = idx.get((d.get("name") or "").strip().lower())
            if i is None or not d.get("level"):
                continue
            why = "; ".join(f"{h.get('hazard')}: {h.get('why', '')}".strip(": ") for h in (d.get("hazards") or [])[:2])
            e = {"h": "flood", "lvl": int(d["level"]), "day": 0, "v": why or flood_ews.LEVELS[int(d["level"])],
                 "src": "National Flood Watch (FFD first)", "conf": 0.6 if stale else 0.9, "people": None, "stale": stale}
            # Observed flood history, attached ONLY where a flood level is
            # actually raised. While FFD, GloFAS and the rest read normal there
            # is nothing to put in context, and a quiet day should not be
            # handed a flood map. The season sets prominence, never the gate:
            # a raised hazard is shown whatever the month (2022 began in June).
            hist = fh.context(i, int(d["level"]), in_season=flood_season)
            if hist:
                e["hist"] = hist
            entries.append((i, e))
        nat = doc.get("national") or {}
        if nat.get("level"):
            inbox.append({"t": doc.get("generated_at"), "src": "Flood Watch", "lvl": int(nat["level"]),
                          "title": f"National flood level: {nat.get('label')}", "where": "Pakistan"})
    except flood_ews.FloodBuilding:
        status.append({"id": "flood", "label": "National Flood Watch", "state": "preparing", "as_of": None, "detail": None})
    except Exception as e:
        status.append({"id": "flood", "label": "National Flood Watch", "state": "unavailable", "as_of": None, "detail": str(e)[:120]})
    # Food Security Watch
    try:
        doc = foodsec_watch.watch()
        ews = doc.get("ews") or {}
        age = doc.get("age_s")
        stale = age is not None and age > 2 * foodsec_watch.TTL_S
        status.append({"id": "food", "label": "Food Security Watch", "state": "stale" if stale else "ok",
                       "as_of": doc.get("generated_at"), "detail": f"{_age_txt(age)} old; levels for {ews.get('as_of')}"})
        conf_of = {"High": 1.0, "Medium": 0.8, "Low": 0.6}
        for d in ews.get("districts") or []:
            lvl = {1: 1, 2: 3, 3: 4}.get(int(d.get("level") or 0), 0)
            i = idx.get((d.get("name") or "").strip().lower())
            if i is None or not lvl:
                continue
            by = ", ".join((ews.get("pillars") or {}).get(p, p) for p in (d.get("by") or []))
            entries.append((i, {"h": "food", "lvl": lvl, "day": 0,
                                "v": f"Food Security Watch: {foodsec_watch_level(ews, d)}" + (f" ({by.lower()})" if by else ""),
                                "src": "Food Security Watch (board overlay, not IPC)", "conf": conf_of.get(d.get("confidence"), 0.6) * (0.6 if stale else 1),
                                "people": None, "stale": stale}))
        ch = ews.get("changes") or {}
        if ch.get("raised_n"):
            inbox.append({"t": doc.get("generated_at"), "src": "Food Watch", "lvl": 3,
                          "title": f"Food Security Watch raised {ch['raised_n']} district(s)", "where": ", ".join(ch.get("raised", [])[:6])})
    except foodsec_watch.FoodsecBuilding:
        status.append({"id": "food", "label": "Food Security Watch", "state": "preparing", "as_of": None, "detail": None})
    except Exception as e:
        status.append({"id": "food", "label": "Food Security Watch", "state": "unavailable", "as_of": None, "detail": str(e)[:120]})


def foodsec_watch_level(ews, d):
    levels = ews.get("levels") or ["Normal", "Watch", "Warning", "Alert"]
    lv = int(d.get("level") or 0)
    return levels[lv] if lv < len(levels) else str(lv)


# ------------------------------------------------------------------ PMD warnings
PMD_COLOURS = {"blue": 1, "yellow": 2, "orange": 3, "red": 4}


def _pmd_reduce(fc):
    """PMD warning polygons -> {district index: [(level, element, forecast time, message, share %, model)]} by area share."""
    import shapely
    from shapely.geometry import shape
    R = dr.raster()
    lon, lat, d = R["lon"].astype(np.float64), R["lat"].astype(np.float64), R["d"]
    counts = R["counts"]
    feats = fc.get("features") or []
    # PMD Monitor lists warnings from more than one model run (e.g. yesterday's and today's GRAPES run)
    # for overlapping days. Only each model's latest run is in force; older runs are superseded and
    # counting them would double up warnings. Warnings for days already past are dropped too.
    latest = {}
    for f in feats:
        p = f.get("properties") or {}
        m, t = str(p.get("model") or ""), str(p.get("data_time") or "")
        if t > latest.get(m, ""):
            latest[m] = t
    today = _today().isoformat()
    out, used = {}, 0
    for f in feats:
        p = f.get("properties") or {}
        level = PMD_COLOURS.get(str(p.get("level") or "").lower())
        if not level or str(p.get("warning_status", "1")) == "0":
            continue
        model = str(p.get("model") or "")
        if str(p.get("data_time") or "") != latest.get(model, ""):
            continue
        if str(p.get("forecast_time") or "9999")[:10] < today:
            continue
        used += 1
        try:
            g = shape(f["geometry"])
            # PMD polygons are drawn in great detail (25 MB for ~160). Simplifying to ~500 m cannot
            # change which 2.7 km district-grid pixels fall inside, and makes the test ~50x faster.
            g = g.simplify(0.005, preserve_topology=False)
            if g.is_empty:
                continue
            shapely.prepare(g)
        except Exception:
            continue
        x0, y0, x1, y1 = g.bounds
        sel = np.nonzero((lon >= x0) & (lon <= x1) & (lat >= y0) & (lat <= y1))[0]
        if not len(sel):
            continue
        inside = sel[shapely.contains_xy(g, lon[sel], lat[sel])]
        if not len(inside):
            continue
        share = np.bincount(d[inside], minlength=R["n"]) / np.maximum(counts, 1)
        for i in np.nonzero(share >= AREA_SHARE)[0]:
            out.setdefault(int(i), []).append((level, p.get("element_label") or p.get("element") or "Weather",
                                               p.get("forecast_time") or p.get("data_time"), (p.get("message") or "").strip()[:300],
                                               round(float(share[i]) * 100), model))
    # One entry per district, element and day: the highest level (then the largest share) of the models.
    for i, items in out.items():
        best = {}
        for it in items:
            k = (it[1], str(it[2])[:10])
            if k not in best or (it[0], it[4]) > (best[k][0], best[k][4]):
                best[k] = it
        out[i] = sorted(best.values(), key=lambda it: (str(it[2]), -it[0]))
    return out, used


def _pmd_refresh():
    try:
        r = requests.get(f"{GCOP}/api/pmd/monitor/warnings/", timeout=90, headers={"Accept-Encoding": "gzip"})
        r.raise_for_status()
        fc = r.json()
        reduced, used = _pmd_reduce(fc)
        n = len(fc.get("features") or [])
        del fc
        _STATE.update(pmd={"districts": reduced, "n_polygons": n, "n_in_force": used}, pmd_at=time.time(), pmd_error=None)
        if n:
            _STATE.update(pmd_last_n=n, pmd_last_at=time.time())
    except Exception as e:
        _STATE["pmd_error"] = f"{type(e).__name__}: {str(e)[:120]}"
        log.warning("decision board: PMD warnings unavailable: %s", _STATE["pmd_error"])


def _pmd(entries, status, inbox):
    if time.time() - _STATE["pmd_at"] > PMD_EVERY_S:
        _pmd_refresh()
    pm = _STATE["pmd"]
    age = time.time() - _STATE["pmd_at"] if _STATE["pmd_at"] else None
    stale = age is not None and age > 2 * PMD_EVERY_S
    if pm is None:
        status.append({"id": "pmd", "label": "PMD warnings", "state": "unavailable", "as_of": None, "detail": _STATE["pmd_error"]})
        return
    detail = (f"{pm.get('n_in_force', pm['n_polygons'])} warning areas in force (latest run of each PMD model; "
              f"{pm['n_polygons'] - pm.get('n_in_force', pm['n_polygons'])} older or past ones set aside)") + (f"; last fetch failed: {_STATE['pmd_error']}" if _STATE["pmd_error"] else "")
    state = "stale" if stale or _STATE["pmd_error"] else "ok"
    if not pm["n_polygons"]:
        # An empty list is either "no warnings in force" or GCOP failing to reach PMD Monitor; the
        # response does not say which, so the board says so instead of implying all clear.
        state = "check"
        detail = "PMD lists no warnings in force right now. An empty list can also mean GCOP could not reach PMD Monitor"
        if _STATE.get("pmd_last_n"):
            ago = _age_txt(time.time() - _STATE["pmd_last_at"])
            detail += f"; {_STATE['pmd_last_n']} warning areas were listed {ago} ago"
        detail += ". Check PMD directly before reading this as all clear."
    status.append({"id": "pmd", "label": "PMD warnings", "state": state,
                   "as_of": datetime.fromtimestamp(_STATE["pmd_at"], timezone.utc).isoformat(timespec="seconds"), "detail": detail})
    worst_by_element = {}
    for i, items in pm["districts"].items():
        for level, element, when, msg, share, model in items:
            lead = _lead(when) if when else 0
            entries.append((i, {"h": "pmd", "lvl": level, "day": max(0, lead or 0),
                                "v": f"PMD {['', 'blue', 'yellow', 'orange', 'red'][level]} {element.lower()} warning ({share}% of the district)",
                                # The element as PMD itself names it ("gale", "fog/visibility",
                                # "rainstorm", ...). It was only ever inside the sentence above, so
                                # nothing downstream could act on WHICH hazard PMD warned about -
                                # the map effects in particular had no way to tell a fog warning
                                # from a gale. Carried as its own field, lowercased, so the browser
                                # does not have to parse English back out of a display string.
                                "el": str(element).strip().lower(),
                                "src": f"PMD Monitor ({model} model run, via GCOP)" if model else "PMD Monitor (via GCOP)", "conf": 0.6 if stale else 1.0, "people": None, "stale": stale, "msg": msg}))
            k = element
            worst_by_element[k] = max(worst_by_element.get(k, 0), level)
    for element, level in worst_by_element.items():
        n = sum(1 for items in pm["districts"].values() if any(it[1] == element for it in items))
        inbox.append({"t": status[-1]["as_of"], "src": "PMD", "lvl": level,
                      "title": f"PMD {element.lower()} warnings in force", "where": f"{n} district(s), worst {['', 'blue', 'yellow', 'orange', 'red'][level]}"})


# ------------------------------------------------------------------ inbox: global feeds
# Four feeds overlap on purpose (World Natural Disasters already merges GDACS and USGS, which
# are now also read directly), so they are merged into one row per real incident carrying the
# list of sources that reported it. The record linkage, its thresholds and their published
# basis live in board_inbox.py; this stays a one-line call so the board's own flow is unchanged.
_INBOX_META = {"v": None}


def _global_inbox(inbox, status):
    from . import board_inbox
    _INBOX_META["v"] = board_inbox.build(inbox, status)


# ------------------------------------------------------------------ the board
def _since_yesterday(worst):
    """Compare today's worst level per district with the last snapshot from an earlier day (kept on disk)."""
    folder = os.path.join(dr._root(), "decision_board")
    os.makedirs(folder, exist_ok=True)
    today = _today().isoformat()
    path_today = os.path.join(folder, f"{today}.json")
    prev = None
    olds = sorted(f for f in os.listdir(folder) if f.endswith(".json") and f[:-5] < today)
    if olds:
        try:
            with open(os.path.join(folder, olds[-1]), encoding="utf-8") as fh:
                prev = json.load(fh)
        except (OSError, ValueError):
            prev = None
    dr._atomic_json(path_today, worst)
    for old in olds[:-7]:                                   # keep a week
        try:
            os.remove(os.path.join(folder, old))
        except OSError:
            pass
    return prev, (olds[-1][:-5] if olds else None)


# ------------------------------------------------------------------ other weather models (agreement with ECMWF)
MODEL_SOURCES = (("gefs", "NOAA GEFS (ensemble mean, bias-corrected)", "GEFS"),
                 ("gdps", "GDPS (Environment Canada, 15 km)", "GDPS"),
                 ("wrf", "PMD WRF (Pakistan model, via PMD Monitor)", "PMD WRF"),
                 ("meteoblue", "Meteoblue NEMSGLOBAL (multi-model blend, read as bands from map tiles)", "Meteoblue"),
                 ("aifs", "ECMWF AIFS (machine-learned, confidence in rain only)", "AIFS"))
BAND_TXT = ["under 10 mm", "10-25 mm", "25-50 mm", "50-100 mm", "100 mm+"]
BAND_LVL_TXT = ["no useful instability", "1,000-2,500 J/kg", "2,500-4,000 J/kg", "4,000 J/kg and up"]
HEAT_AGREE_TMAX_C = 40          # PMD heatwave criterion for the plains: a GEFS daily maximum this high supports a heat level


def _note(e, txt):
    e["note"] = f"{e['note']} · {txt}" if e.get("note") else txt


# How far AIFS may move the confidence of a rain or snow-as-water level. Measured 1 Jan 2027 over
# 24 monsoon runs against GPM IMERG, which AIFS was not trained on: 47% of ECMWF rain levels
# verified overall, 65% where AIFS agreed and 30% where it was quiet (aifs_open_data.py has the
# full table). Only HALF the measured effect is applied, because that is a single season and the
# board's confidence is a ranking aid rather than a calibrated probability.
AIFS_BASE, AIFS_AGREED, AIFS_QUIET = 0.47, 0.65, 0.30
AIFS_SHRINK = 0.5
AIFS_UP = round(AIFS_SHRINK * (AIFS_AGREED / AIFS_BASE - 1), 2)        # +0.19
AIFS_DOWN = round(AIFS_SHRINK * (AIFS_QUIET / AIFS_BASE - 1), 2)       # -0.18


def _aifs_vote(ours, theirs):
    """(confidence term, verdict) for AIFS at level `theirs` against ECMWF IFS at level `ours`.

    Two differences from the other models' rule, both measured. Agreement means the SAME band or
    higher: at Advisory, one band lower verified 22% of the time against 59% for a match, so it
    is not support. And silence counts from the first band up, not only from Advisory."""
    if theirs >= ours:
        return AIFS_UP, " (agrees)"
    if theirs == 0:
        return AIFS_DOWN, " (does not)"
    return 0.0, ""


def _models(entries, status):
    """PMD WRF, GDPS and GEFS put on ECMWF's rain bands: confidence up where they agree, down where they show
    almost nothing, and an entry where ECMWF is quiet but two or more of them show Advisory or worse.
    Compared with ECMWF's TOTAL precipitation level (rain + snow as water), since that is what these models give."""
    from . import model_consensus as mc
    code, tp = dr.report("ecmwf_total_precip")
    ec = {f["date"]: (tp["records"][fi].get("level") or []) for fi, f in enumerate(tp["frames"])} if code == 200 else {}
    models = []
    for key, label, short in MODEL_SOURCES:
        try:
            # Meteoblue is not a numeric grid: its Maps API serves only styled tiles, so the
            # band is read back out of a ramp we chose ourselves (meteoblue_board).  Same
            # document shape, so it joins the consensus on equal terms - except that it can
            # offer no district mean, which is why nothing here reads one.
            if key == "meteoblue":
                from . import meteoblue_board as mbb
                state, doc = mbb.consensus_doc()
            else:
                state, doc = mc.gefs() if key == "gefs" else mc.get(key)
        except Exception as e:
            state, doc = "unavailable", {"error": f"{type(e).__name__}: {str(e)[:100]}"}
        days = sorted(doc.get("dates") or {})
        too_old = key == "wrf" and (doc.get("stale_days") or 0) > mc.WRF_MAX_RUN_AGE_D
        if key == "aifs" and days:
            age = mc.aifs_run_age_days(doc)
            too_old = age is None or age > mc.AIFS_MAX_RUN_AGE_D
            doc = {**doc, "stale_days": age}
        if too_old:
            state = "stale"
        detail = (f"run {doc.get('run')}; not used: {doc.get('stale_days')} days old" if too_old
                  else f"run {doc.get('run')}; days {days[0]} to {days[-1]}" if days else doc.get("error"))
        status.append({"id": f"model_{key}", "label": label, "state": state, "as_of": doc.get("run"), "detail": detail})
        if state in ("ok", "stale") and days and not too_old:
            models.append((short, doc["dates"], state == "stale"))
    if not models:
        return
    ours = {}
    for i, e in entries:
        if e["src"] == "ECMWF IFS" and e["h"] in ("rain", "snow", "heat"):
            ours.setdefault((i, e["day"]), []).append(e)
    n = dr.raster()["n"]
    for lead in range(hazard_horizon("rain") + 1):
        day = (_today() + timedelta(days=lead)).isoformat()
        L = ec.get(day)
        avail = [(short, dd[day], stale) for short, dd, stale in models if day in dd]
        if not avail:
            continue
        gefs = next((rec for short, rec, _ in avail if short == "GEFS"), None)
        for i in range(n):
            lv_e = int(L[i] or 0) if L and i < len(L) else 0
            others = [(short, int(rec["level"][i] or 0), stale) for short, rec, stale in avail if short != "AIFS"]
            # AIFS is kept out of `others`: it votes by its own rule, and because it starts from
            # the same ECMWF analysis it may not be one of the two models that ADD a level below.
            ai = next((int(rec["level"][i] or 0) for short, rec, _ in avail if short == "AIFS"), None)
            mine = ours.get((i, lead), [])
            prec = [e for e in mine if e["h"] in ("rain", "snow")]
            if prec and lv_e >= 1:
                agree = [o for o in others if o[1] >= max(1, lv_e - 1)]
                differ = [o for o in others if o[1] == 0 and lv_e >= 2]
                f = 1 + 0.08 * len(agree) - 0.12 * len(differ)
                txt = (f"Rain or snow as water over 10% of the district: ECMWF {BAND_TXT[lv_e]}; other models: ") + "; ".join(
                    f"{o[0]} {BAND_TXT[o[1]]}" + (" (agrees)" if o in agree else " (does not)" if o in differ else "") for o in others)
                if ai is not None:
                    term, verdict = _aifs_vote(lv_e, ai)
                    f += term
                    txt += ("; " if others else "") + f"AIFS {BAND_TXT[ai]}{verdict}"
                for e in prec:
                    e["conf"] = round(min(0.95, max(0.3, e["conf"] * f)), 2)
                    _note(e, txt)
            elif L and lv_e <= 1:                 # only when ECMWF has this day: "ECMWF quiet" must be a fact
                strong = sorted((o for o in others if o[1] >= 2), key=lambda o: -o[1])
                if len(strong) >= 2:
                    lvl = strong[1][1]                    # the lower of the two highest: needs two models to agree
                    entries.append((i, {"h": "rain", "lvl": lvl, "day": lead,
                                        "v": f"Rain or snow (as water) {BAND_TXT[lvl]} over 10% of the district in "
                                             + ", ".join(f"{o[0]} ({BAND_TXT[o[1]]})" for o in strong) + f"; ECMWF {BAND_TXT[lv_e]}",
                                        "src": "Other models (" + ", ".join(o[0] for o in strong) + ")",
                                        "conf": 0.55 if lead <= 2 else 0.47, "people": None, "stale": any(o[2] for o in strong)}))
            if gefs and gefs.get("tmax"):
                tx = gefs["tmax"][i]
                for e in (x for x in mine if x["h"] == "heat" and x["lvl"] >= 2):
                    if tx is not None and tx >= HEAT_AGREE_TMAX_C:
                        e["conf"] = round(min(0.95, e["conf"] * 1.08), 2)
                        _note(e, f"GEFS daily maximum {tx:.0f} °C agrees (PMD heatwave level for the plains: {HEAT_AGREE_TMAX_C} °C)")


def _second_model(entries, status):
    """Three more models on the lanes that had one: cold, heat and wind.

    NOAA GFS is read through NCOP's own district machinery (district_reports.build_gfs), so it
    is graded on the same area rule, the same thresholds and the same heat-index regression as
    ECMWF. PMD WRF (about 5.6 km, two days) and NOAA GEFS (out to 25 days) join it on the cold
    lane through board_temp_models, banded on the same thresholds.

    Each model gets one term in the confidence, added the way the rain consensus already adds
    them, so three models agreeing counts for more than one. They explain themselves and never
    set a level. The agreement figures they quote were measured, conditioned on something
    actually happening - see board_models.
    """
    from . import board_models as bmo

    bmo.second_opinion(entries, status, _today(), _note)


def _snow_model(entries, status):
    """A second model for snow - on the two questions the models agree on, and not the third.

    Snow was the last weather lane with no second model at all, because the four cross-check
    models on the rain lane are compared on TOTAL precipitation: "rain or snow as water
    agrees" is not the statement "it will snow". Two checks were measured and kept:

      * the FORM, from PMD WRF's own rain/snow split (3-hourly precipitation sorted by
        hourly 2 m temperature at the Jennings et al. 2018 threshold) - which agreed with
        ECMWF's split at r 0.928, the strongest agreement on this board;
      * WHETHER IT SNOWS AT ALL, from the five other centres at the district centres - two
        or more agree on 61.5% of the days ECMWF has snow and 1.1% of the days it does not.

    The snow AMOUNT was measured across all five centres and PMD WRF and refused: see
    board_snow_models.MEASURED["amount"]. Nothing here sets a level or adds an entry.
    """
    from . import board_snow_models as bsm

    bsm.second_opinion(entries, status, _today(), _note)


# ------------------------------------------------------------------ Meteoblue (warnings, storms, air, past outlook)
# Meteoblue reaches the board by four separate routes, and the budget is the reason they are
# kept separate rather than bundled:
#
#   rain          -> the model consensus above, through MODEL_SOURCES (7 days, 14 tiles)
#   CAPE+helicity -> support for the thunderstorm rule (3 days, 12 tiles)
#   CAMS AQI      -> air pollution where NCOP has no station or forecast of its own (3 days, 6 tiles)
#   PMD CAP + observed-imagery recency -> free: no Maps credits at all
#
# Helicity is why this lane was built: the thunderstorm rule is capped at Warning because
# deep-layer shear decides whether instability organises into a damaging storm, and NCOP
# carries no shear field. Meteoblue publishes helicity, so the board can now ask the question -
# but only in one direction, for the reason set out at MB_SHEAR_FLOOR below. The Warning cap
# stays either way: this adds evidence against a storm organising, never certainty that one will.
# The shear check is deliberately ONE-DIRECTIONAL, and that is a finding about the data
# rather than caution for its own sake. Meteoblue serves helicity as a tile per day, so the
# only daily statistic available is an aggregate - here the day's maximum. Checked over
# Pakistan on 4 Dec 2026, a quiet winter day with almost no instability anywhere (162 of 163
# districts in the lowest CAPE band), the daily-maximum helicity still put 76 districts in
# the 300-450 m2/s2 band. That is not an error in the field; it is what taking a 24-hour
# maximum over mountains does. The 150 and 300 m2/s2 figures in the literature (Davies-Jones
# 1990; Thompson et al. 2003) describe helicity at the hour a storm forms, not the highest
# value anywhere in the day, so a high reading here cannot be told apart from shear at 3 a.m.
#
# A LOW reading survives that objection: if the day's maximum never reaches 100 m2/s2, there
# was no hour with the shear to organise a storm. So shear only ever lowers confidence here,
# and never raises it. Buying hourly helicity instead would cost a tile per hour per day -
# roughly 24 times the credits - which the budget does not allow.
MB_SHEAR_FLOOR = 1           # band 0 = the day's peak never reached 100 m2/s2
MB_SHEAR_DOWN = 0.85
MB_HELI_TXT = ["under 100", "100-150", "150-300", "300-450", "450+"]
MB_AQ_WORD = ["", "unhealthy for sensitive groups", "unhealthy", "very unhealthy", "hazardous"]
MB_SNOW_TXT = ["under 2 cm", "2-5 cm", "5-10 cm", "10-20 cm", "20 cm or more"]


def _mb_cap(entries, status, cap):
    """PMD's own bulletin, arriving as CAP 1.2 through Meteoblue's warnings feed."""
    if cap.get("error") and not cap.get("alerts"):
        status.append({"id": "mb_cap", "label": "PMD bulletins via Meteoblue (CAP 1.2)", "state": "unavailable",
                       "as_of": None, "detail": cap["error"]})
        return
    alerts = cap.get("alerts") or []
    named = sum(a["named"] for a in alerts)
    status.append({"id": "mb_cap", "label": "PMD bulletins via Meteoblue (CAP 1.2)",
                   "state": "ok" if alerts else "check",
                   "as_of": max((a.get("sent") or "") for a in alerts) if alerts else None,
                   "detail": (f"{len(alerts)} PMD alert(s) in force, naming {named} district(s) between them; "
                              f"an independent route to the same National Weather Forecasting Centre bulletins "
                              f"that NCOP's PMD relay carries" if alerts else
                              "Meteoblue lists no PMD alert in force. That is not the same as all clear: PMD may have "
                              "issued one that its CAP feed has not published yet")})
    for a in alerts:
        if not a["level"] or not a["districts"]:
            continue
        first, last = _lead(str(a.get("onset") or "")[:10]), _lead(str(a.get("expires") or "")[:10])
        days = range(max(0, first if first is not None else 0),
                     min(6, last if last is not None else 0) + 1)
        days = list(days) or [0]
        head = " ".join(str(a.get("headline") or a.get("event") or "PMD bulletin").split())
        for i, wrote in a["districts"].items():
            quote = (a.get("quotes") or {}).get(i) or head
            said = ", ".join(chr(8220) + w + chr(8221) for w in wrote)
            via = f" (PMD wrote {said})" if wrote else ""
            for day in days:
                # CAP certainty is the authority's own confidence on the day it was issued;
                # it still has to lose weight with lead, as every other forecast here does.
                entries.append((i, {"h": "pmd", "lvl": a["level"], "day": day,
                                    "v": f"PMD bulletin, {str(a.get('severity') or '').lower()} severity{via}: {quote[:300]}",
                                    "src": "PMD NWFC bulletin (CAP 1.2, via Meteoblue warnings feed)",
                                    "conf": round(a["conf"] * _conf_forecast(day), 2), "people": None, "msg": head}))


def _mb_storm(entries, storm):
    """Meteoblue CAPE and helicity against the board's own thunderstorm entries."""
    heli, cape = storm.get("helicity") or {}, storm.get("cape") or {}
    if not heli.get("dates"):
        return 0
    touched = 0
    for i, e in entries:
        if e["h"] != "storm" or e.get("src") != "ECMWF IFS":
            continue
        day = (_today() + timedelta(days=int(e["day"]))).isoformat()
        rec = (heli["dates"] or {}).get(day)
        if not rec or i >= len(rec["level"]) or not rec["coverage"][i]:
            continue
        hb = int(rec["level"][i])
        # Meteoblue's CAPE bands follow district_reports.CAPE (300/1000/2500/4000), while the
        # board's storm levels start at 1000 J/kg - so band b is storm level b-1.
        crec = (cape.get("dates") or {}).get(day)
        mb_lvl = max(0, int(crec["level"][i]) - 1) if (crec and i < len(crec["level"]) and crec["coverage"][i]) else None
        if hb < MB_SHEAR_FLOOR:
            e["conf"] = round(max(0.3, e["conf"] * MB_SHEAR_DOWN), 2)
            _note(e, "Meteoblue: no wind shear to organise it - helicity stayed under 100 m2/s2 all day, so the "
                     "instability is more likely to give short-lived showers than an organised storm"
                     + (f"; Meteoblue's own instability reads {BAND_LVL_TXT[mb_lvl]}" if mb_lvl else ""))
        else:
            _note(e, f"Meteoblue: the day's peak helicity reaches {MB_HELI_TXT[hb]} m2/s2, but this is a 24-hour "
                     f"maximum and not necessarily shear at storm time, so it does not raise the level or the "
                     f"confidence"
                     + (f"; Meteoblue's own instability reads {BAND_LVL_TXT[mb_lvl]}" if mb_lvl else ""))
        touched += 1
    return touched


def _mb_snow(entries, snow):
    """
    Meteoblue's snowfall amount against the board's ECMWF snow entries.

    ONE-DIRECTIONAL, and measured: Meteoblue may now agree that snow is falling but may no
    longer be counted against it. Over 489 district-days on 11 Dec 2026 its tile-read snow
    band never reached level 1 at all (0 hits, 36 misses, detection 0.0%) while ECMWF crossed
    the same 2 cm threshold under the same area rule on 7.4% of them. See the b == 0 branch.

    This is not the same check as the rain consensus above. That one compares TOTAL
    precipitation - rain and snow together, as water - so two models can agree on it
    exactly while disagreeing about whether anything falls as snow. Phase is what decides
    whether a road closes or merely gets wet, so it is worth asking separately.
    """
    if not snow.get("dates"):
        return 0, 0
    touched = quiet = 0
    for i, e in entries:
        if e["h"] != "snow" or e.get("src") != "ECMWF IFS":
            continue
        day = (_today() + timedelta(days=int(e["day"]))).isoformat()
        rec = (snow["dates"] or {}).get(day)
        if not rec or i >= len(rec["level"]) or not rec["coverage"][i]:
            continue
        b = int(rec["level"][i])
        if b >= max(1, e["lvl"] - 1):
            e["conf"] = round(min(0.95, e["conf"] * 1.08), 2)
            _note(e, f"Meteoblue agrees it falls as snow: {MB_SNOW_TXT[b]} of new snow over a tenth of the district")
            touched += 1
        elif b == 0:
            # Deliberately silent, and this is a measured decision rather than caution.
            # This branch used to read "Meteoblue shows almost no new snow here, so the
            # precipitation may fall as rain rather than snow" and take 15% off the
            # confidence. MEASURED 11 Dec 2026 over 489 district-days: Meteoblue's
            # tile-read snow band never once reached level 1 - 0 hits against 36 misses,
            # a probability of detection of 0.0% - while ECMWF crossed the SAME 2 cm
            # threshold under the SAME 10%-of-area rule on 7.4% of district-days. So the
            # branch fired on every snow entry in range and subtracted confidence from all
            # of them without ever carrying information, and it contradicted PMD WRF and
            # all five other centres when they agreed snow was falling (board_snow_models).
            # A check with zero detection is not evidence against snow. The agreement
            # branch above is kept: if Meteoblue ever does raise a snow band, that is a
            # real second opinion. Re-measure in a heavy snow week before restoring any
            # penalty - this week's national maximum was 12.4 cm at a point.
            quiet += 1
    return touched, quiet


def _mb_air(entries, air):
    """CAMS air quality for districts and days where NCOP has no air entry of its own."""
    if not air.get("dates"):
        return 0
    have = {(i, e["day"]) for i, e in entries if e["h"] == "air"}
    added = 0
    for iso, rec in air["dates"].items():
        lead = _lead(iso)
        if not _ranks("air", lead):
            continue
        for i, lvl in enumerate(rec["level"]):
            lvl = int(lvl)
            if not lvl or (i, lead) in have or not rec["coverage"][i]:
                continue
            entries.append((i, {"h": "air", "lvl": lvl, "day": lead,
                                "v": (f"CAMS air quality index in the {MB_AQ_WORD[lvl]} band over at least "
                                      f"{round(AREA_SHARE * 100)}% of the district (no Air Quality Watch city "
                                      f"and no Hawanama forecast here)"),
                                "src": "Copernicus CAMS air quality (via Meteoblue)", "conf": 0.5,
                                "people": None, "beta": True}))
            added += 1
    return added


def _meteoblue(entries, status):
    from . import meteoblue as mb
    from . import meteoblue_board as mbb

    # --- free: PMD's bulletins, and how fresh the observed imagery is
    try:
        _mb_cap(entries, status, mbb.cap_warnings())
    except Exception as e:
        status.append({"id": "mb_cap", "label": "PMD bulletins via Meteoblue (CAP 1.2)", "state": "unavailable",
                       "as_of": None, "detail": f"{type(e).__name__}: {str(e)[:120]}"})
    try:
        past = mbb.past_outlook()
        bits = [f"{v['label']}: {v['frames']:,} frames to {str(v['to'] or '?')[:16].replace('T', ' ')} UTC"
                + (f", {v['age_h']:.0f} h behind" if v.get("age_h") is not None else "")
                for v in past.values()]
        worst = max((v.get("age_h") or 0) for v in past.values()) if past else None
        free = "; ".join(label for _k, label in mbb.PAST_FREE_ELSEWHERE)
        status.append({"id": "mb_past", "label": "Observed imagery for the past two weeks (Meteoblue tiles)",
                       "state": "ok" if all(v["frames"] for v in past.values()) else "check",
                       "as_of": max((str(v.get("to") or "") for v in past.values()), default=None),
                       "detail": "; ".join(bits) + (". Listing the frames costs nothing; these are pictures, so no "
                                                    "district value is read from them. Two more observed layers sit "
                                                    "beside these and cost nothing at all, being neither Meteoblue "
                                                    "nor metered: " + free if bits else "")})
        _STATE["mb_past"] = past
    except Exception as e:
        status.append({"id": "mb_past", "label": "Observed imagery for the past two weeks (Meteoblue tiles)",
                       "state": "unavailable", "as_of": None, "detail": f"{type(e).__name__}: {str(e)[:120]}"})

    # --- metered: storms, snow phase and air quality.
    # Each of these is only worth buying if there is something on the board for it to
    # support. Checking first is the single biggest saving in this lane: in a Pakistani
    # winter there are usually no thunderstorm entries at all, and fetching CAPE and
    # helicity anyway would spend 2,400 credits - a tenth of the day's budget - on an
    # answer nothing would read.
    bought = []
    want_storm = any(e["h"] == "storm" and e.get("src") == "ECMWF IFS" and int(e["day"]) < mbb.VARS["cape"]["days"]
                     for _, e in entries)
    want_snow = any(e["h"] == "snow" and e.get("src") == "ECMWF IFS" and int(e["day"]) < mbb.VARS["snow"]["days"]
                    for _, e in entries)
    try:
        if want_storm:
            n = _mb_storm(entries, mbb.storm_support())
            bought.append(f"wind shear checked on {n} thunderstorm entr{'y' if n == 1 else 'ies'}")
        else:
            bought.append("no thunderstorm entries in range, so no CAPE or helicity tiles were bought")
    except mb.Refused as e:
        bought.append(f"storm support skipped: {e.why}")
    except Exception as e:
        bought.append(f"storm support failed: {type(e).__name__}")
    try:
        if want_snow:
            n, quiet = _mb_snow(entries, mbb.variable("snow"))
            bought.append(f"snow phase: Meteoblue agrees on {n} snow entr{'y' if n == 1 else 'ies'}"
                          + (f", and shows no snow band on {quiet} (measured at 0% detection over 489 "
                             f"district-days, so it is recorded and not counted against them)" if quiet else ""))
        else:
            bought.append("no snow entries in range, so no snowfall tiles were bought")
    except mb.Refused as e:
        bought.append(f"snow support skipped: {e.why}")
    except Exception as e:
        bought.append(f"snow support failed: {type(e).__name__}")
    try:
        n = _mb_air(entries, mbb.air_support())
        bought.append(f"{n} district-days of CAMS air quality where NCOP had none")
    except mb.Refused as e:
        bought.append(f"air quality skipped: {e.why}")
    except Exception as e:
        bought.append(f"air quality failed: {type(e).__name__}")

    sp = mb.spend_report()
    state = "check" if sp["cooling_down"] else ("warn" if sp["calls_left"] < 5 else "ok")
    status.append({"id": "meteoblue", "label": "Meteoblue credit budget", "state": state,
                   "as_of": sp["date"],
                   "detail": (f"{sp['credits']:,} of {sp['budget']:,} credits used today "
                              f"({sp['calls']} metered calls at {sp['credits_per_call']}, "
                              f"{sp['from_cache']} tiles served from NCOP's own cache, "
                              f"{sp['warn_calls']} free warning calls); {sp['calls_left']} metered calls left. "
                              + "; ".join(bought)
                              + (f". Paused until {sp['cooldown_ends']} after a 429" if sp["cooling_down"] else ""))})


# ------------------------------------------------------------------ drought (background lane)
# ------------------------------------------------------------------ dense fog
# Fog is the hazard Pakistan's operations rooms act on most often in December and January, and
# the board had none. It is also the only weather hazard here that can be CHECKED the same
# morning: 57 stations report visibility, so the forecast rule is validated rather than asserted
# (hazard_fog.validate). Observations lead and the index follows, the same way the Flood
# Forecasting Division leads NCOP's own flood model.
FOG_VIS_TXT = {4: "under 200 m", 3: "200-500 m", 2: "500 m to 1 km", 1: "1 to 2 km"}
FOG_FC_CONF = 0.9            # the forecast rule is literature-based and locally validated ...
FOG_PATCHY_CONF = 0.6       # ... but a flag covering under a tenth of a district is weak evidence


def _fog(entries, status):
    from . import hazard_fog as hfog
    obs = hfog.observed(wait=False)
    seen = obs.get("by_district") or {}
    for i, o in seen.items():
        vis = o["vis"]
        # SYNOP reports the lowest visibility class as 0.0 km, which means "below 100 m" rather
        # than literally nothing, so it must not be rendered as "0 m".
        txt = (f"visibility {vis:g} km" if vis >= 1
               else "visibility under 100 m" if vis <= 0
               else f"visibility {int(round(vis * 1000))} m")
        rh = f", humidity {o['rh']:.0f}%" if o.get("rh") is not None else ""
        entries.append((i, {"h": "fog", "lvl": int(o["lvl"]), "day": 0,
                            "v": f"{txt} measured at {o['station']}{rh} ({FOG_VIS_TXT[int(o['lvl'])]})",
                            "src": "PMD station (observed)", "conf": hfog.OBS_CONF,
                            "people": None, "x": None}))
    status.append({"id": "fog_obs", "label": "Station visibility (fog)",
                   # A cold station feed is "preparing", which makes the board come back sooner,
                   # not "unavailable", which reads as a broken source.
                   "state": "preparing" if obs.get("warming") else "ok" if obs.get("n") else "stale",
                   "as_of": None,
                   "detail": (f"{obs.get('n')} of {obs.get('stations')} stations reporting visibility; "
                              f"fog in {len(seen)} districts; {obs.get('smog_skipped')} reports set "
                              f"aside as smoke, haze or dry air")
                             if obs.get("n") else obs.get("error")
                             or f"{obs.get('stations')} stations, none reporting visibility"})
    from . import airport_reports
    status.append(airport_reports.status_row())
    state, doc = hfog.get(wait=False)
    days = sorted((doc.get("dates") or {}))
    status.append({"id": "fog_fsi", "label": "Fog Stability Index (ECMWF IFS, cloud from GFS)",
                   "state": state, "as_of": doc.get("run"),
                   "detail": (f"run {doc.get('run')}; days {days[0]} to {days[-1]}" if days
                              else doc.get("error"))})
    if state not in ("ok", "stale") or not days:
        return
    for day in days:
        rec = doc["dates"][day]
        lead = _lead(day)
        if lead is None or lead < 0:
            continue
        for i, lv in enumerate(rec["level"]):
            lv = int(lv)
            if lv < 1:
                continue
            rh = rec["rh_max"][i]
            fsi = rec["fsi_min"][i]
            share = rec["area_pct"][i]
            if lv >= 2:
                v = (f"dawn humidity {rh:.0f}% with a fog index of {fsi:g} (under "
                     f"{hfog.FSI_HIGH:g} is the published high-chance class); saturated air over "
                     f"{share}% of the district")
                conf = round(FOG_FC_CONF * _conf_forecast(lead), 2)
            else:
                v = (f"dawn humidity {rh:.0f}% with a fog index of {fsi:g}, but over less than a "
                     f"tenth of the district: patchy fog in the low ground rather than widespread")
                conf = round(FOG_PATCHY_CONF * _conf_forecast(lead), 2)
            e = {"h": "fog", "lvl": lv, "day": lead, "v": v, "src": "ECMWF IFS (Fog Stability Index)",
                 "conf": conf, "people": None, "x": None}
            clear = (rec.get("clear_share") or [None] * len(rec["level"]))[i]
            if clear is not None and clear >= 0.5:
                _note(e, f"GFS expects clear sky over {round(100 * clear)}% of the district at dawn, "
                         "which is what lets the ground cool enough to fog")
            entries.append((i, e))


# ------------------------------------------------------------------ fire danger
# Fire danger is the only hazard here whose inputs reach back months: the Drought Code has
# roughly a 52-day memory, so today's number depends on how wet the ground was in the autumn.
# fire_danger.py keeps that state on disk and advances it; this lane only reads the result.
FIRE_FC_CONF = 0.8           # calibrated against Pakistan's own 2022 fire season, AUC 0.79 on forest
FIRE_DISAGREE_DOWN = 0.8     # the two models landing in different danger classes lowers it further
FIRE_UNCAL_DOWN = 0.75       # no local climatology yet: the European class edges over-warn here


def _fire(entries, status):
    from . import fire_danger as fdg
    from . import hazard_season as hseason
    state, doc = fdg.status(wait=False)
    spin = doc.get("spin_up") or {}
    bridge = doc.get("bridge") or {}
    detail = None
    if state in ("ok", "stale"):
        detail = (f"codes spun up from {spin.get('started')} to {spin.get('through')} on ERA5-Land "
                  f"({spin.get('days_run')} days, reanalysis {spin.get('era_lag_days')} days behind), "
                  f"bridged {bridge.get('days', 0)} days on GFS")
        if spin.get("gap_days"):
            detail += f"; {spin['gap_days']} day(s) missing from the reanalysis"
    cal = doc.get("calibration") or {}
    if detail and cal.get("kind") == "climatological":
        detail += (f"; the danger level is set against each cell's own record for the month, "
                   f"from {cal.get('days', 0)} days of reanalysis over "
                   f"{cal['years'][0]}-{cal['years'][1]}")
    elif detail:
        detail += "; no local climatology built yet, so the European class edges are being used"
    status.append({"id": "fire_fwi", "label": "Fire Weather Index (ECMWF IFS, spun up on ERA5-Land)",
                   "state": state, "as_of": doc.get("run"), "detail": detail or doc.get("error")})
    status.append({"id": "fire_gfs", "label": "Fire danger cross-check (NOAA GFS)",
                   "state": "ok" if doc.get("has_gfs") else "unavailable", "as_of": None,
                   "detail": ("fire danger run a second time from GFS; the two are compared per district"
                              if doc.get("has_gfs") else doc.get("gfs_error") or "not available")})
    if state not in ("ok", "stale"):
        return
    season = hseason.status("fire")
    for day in sorted(doc.get("dates") or {}):
        rec = doc["dates"][day]
        lead = _lead(day)
        if lead is None or lead < 0:
            continue
        agree = rec.get("agree")
        g_max = rec.get("gfs_fwi_max")
        for i, lv in enumerate(rec["level"]):
            lv = int(lv)
            if lv < 1:
                continue
            fwi_max = rec["fwi_max"][i]
            cls = rec["class"][i]
            if fwi_max is None or cls is None:
                continue
            conf = FIRE_FC_CONF * _conf_forecast(lead)
            fuelled = (rec.get("fuelled") or [1.0] * len(rec["level"]))[i]
            month = hseason.MONTHS[(rec.get("month") or 1) - 1]
            # How dry it is FOR THIS PLACE AND MONTH is the level; the index itself is the number
            # behind it. Said the other way round, a Fire Weather Index of 50 in Tharparkar in May
            # is an ordinary day and the same 50 in Mansehra is the driest week of the year.
            if fdg.REL_WORDS.get(lv) and cal.get("kind") == "climatological":
                how = fdg.REL_WORDS[lv].format(month=month)
            else:
                how = f"{cls} danger on the European scale"
                conf *= FIRE_UNCAL_DOWN
            e = {"h": "fire", "lvl": lv, "day": lead,
                 "v": (f"Fire danger {how}, over {rec['area_pct'][i]}% of the district's burnable "
                       f"ground - which is {round(100 * fuelled)}% of the district. "
                       f"Fire Weather Index {fwi_max:g}, \"{cls}\" on the European scale"),
                 "src": "ECMWF IFS (Fire Weather Index)", "people": None, "x": None}
            if agree is not None and not agree[i]:
                conf *= FIRE_DISAGREE_DOWN
                if g_max and g_max[i] is not None:
                    _note(e, f"GFS puts it at {g_max[i]:g} instead, a different danger class, so the "
                             "number is soft")
            elif agree is not None:
                _note(e, "GFS agrees on the danger class")
            # Out of season never suppresses, but it must be said, or a Thar grass-fire reading in
            # December gets mistaken for the forest-fire season starting early.
            if not season.get("in_season"):
                _note(e, f"Outside the fire season ({season.get('months_txt')}); dry winter grass and "
                         "scrub still burn, but this is not the forest-fire season")
            e["conf"] = round(conf, 2)
            entries.append((i, e))


def _drought(entries, status):
    from . import drought_districts as dd
    state, doc = dd.districts()
    status.append({"id": "drought", "label": "Drought (CHIRPS rain vs normal + MODIS vegetation)", "state": state,
                   "as_of": doc.get("rain_to"),
                   "detail": (f"rain to {doc.get('rain_to')}, vegetation from {doc.get('veg_from')} (CHIRPS arrives about a month late)"
                              if doc.get("districts") else doc.get("error"))})
    for k, v in (doc.get("districts") or {}).items():
        lvl = dd.level_of(v.get("pct"), v.get("vci"))
        if not lvl:
            continue
        parts = [f"rain {v['pct']}% of normal over 90 days to {doc.get('rain_to')}" if v.get("pct") is not None else None,
                 f"vegetation condition {v['vci']:.2f} (0 = worst on record)" if v.get("vci") is not None else None]
        entries.append((int(k), {"h": "drought", "lvl": lvl, "day": 0, "v": "; ".join(p for p in parts if p),
                                 "src": "CHIRPS v3 + MODIS NDVI (board drought rule)", "conf": 0.6 if state == "ok" else 0.45,
                                 "people": None, "stale": state != "ok"}))


# ------------------------------------------------------------------ PMD stations and GLOF sensors (observed)
STATION_EVERY_S = 600
WARN_LEVEL = {"blue": 1, "yellow": 2, "orange": 3, "red": 4}
WARN_WHAT = {"warn_temp": "temperature", "warn_wind": "wind", "warn_rain": "rain", "warn_vis": "visibility (fog)"}


def _gcop_cached(path, key):
    now = time.time()
    hit = _STATE.get(key)
    if hit and now - hit[0] < STATION_EVERY_S:
        return hit[1]
    r = requests.get(f"{GCOP}{path}", timeout=25)
    r.raise_for_status()
    data = r.json()
    _STATE[key] = (now, data)
    return data


def _stations(entries, status):
    now_pkt = datetime.now(PKT).replace(tzinfo=None)
    try:
        from . import pmd_live            # PMD SYNOP via WMO GTS + airport METARs + PMD flood AWS (PMD Monitor stalled 31 Oct 2026)
        feats = pmd_live.stations().get("features") or []
        fresh, latest = [], None
        for f in feats:
            p = f.get("properties") or {}
            try:
                t = datetime.strptime(p.get("date_time") or "", "%Y-%m-%d %H:%M:%S")      # station times are PKT
            except ValueError:
                continue
            latest = max(latest or t, t)
            if 0 <= (now_pkt - t).total_seconds() <= pmd_live.fresh_limit(p.get("station_type")):
                fresh.append((f, p, t))
        n_rain = sum(1 for _, p, _ in fresh if p.get("rain_24h") is not None)
        status.append({"id": "stations", "label": "PMD weather stations (SYNOP via WMO GTS, METAR, flood AWS)",
                       "state": "ok" if feats and len(fresh) >= 0.5 * len(feats) else "check",
                       "as_of": latest.isoformat() if latest else None,
                       "detail": f"{len(fresh)} of {len(feats)} stations have a current reading ({n_rain} with 24-hour rain); older readings are not used"})
        for f, p, t in fresh:
            coords = (f.get("geometry") or {}).get("coordinates") or []
            i = _district_of_point(coords[0], coords[1]) if len(coords) >= 2 else None
            if i is None:
                continue
            for k, what in WARN_WHAT.items():
                lvl = WARN_LEVEL.get(str(p.get(k) or "").lower())
                if lvl:
                    entries.append((i, {"h": "pmd", "lvl": lvl, "day": 0, "v": f"{p.get(k)} {what} warning at {p.get('name')} station ({t:%H:%M} PKT)",
                                        "src": "PMD station (observed)", "conf": 0.85, "people": None}))
            mm = p.get("rain_24h")
            if mm is not None:
                lvl = int(np.searchsorted(dr.RAIN["bounds"], float(mm), side="right"))
                if lvl:
                    ending = f" to {p['rain_24h_ending']}" if p.get("rain_24h_ending") else ""
                    entries.append((i, {"h": "rain", "lvl": lvl, "day": 0, "v": f"{float(mm):.0f} mm rain in 24 h{ending} at {p.get('name')} station (measured)",
                                        "src": "PMD station (observed)", "conf": 0.95, "people": None}))
    except Exception as e:
        status.append({"id": "stations", "label": "PMD weather stations (SYNOP via WMO GTS, METAR, flood AWS)", "state": "unavailable", "as_of": None, "detail": str(e)[:120]})

# Level on the board for a gauge's own PMD state. PMD's Pre-alarm is the step before its
# Alarm, so it maps to Warning and leaves Severe for an Alarm the gauge has actually
# declared. A gauge in Error (a fault, including a reading screened out as physically
# impossible) raises nothing - it is reported as a data problem instead.
GLOF_LEVEL = {"warning": 2, "prealarm": 3, "alarm": 4}
GLOF_LABEL = "PMD glacier-lake stations (GLOF, live)"


def _gauge_positions():
    """Where the GLOF gauges stand: the same live network `_glof` raises levels from.

    `pmd_params.stations()` carries coordinates for all 251 gauges, and all 251 place
    inside a Pakistani district. GCOP's glof-obs relay is the FALLBACK only, never a
    union, and all of it measured 9 Dec 2026:

      * The relay alone is wrong. It lists 185 gauges and put Ghizer and Shigar on the
        "no gauge we know of" list while 18 and 15 live gauges stand in them - and while
        the board was showing a GLOF Warning in Ghizer raised by one of them.
      * Unioning it in is wrong too. It closes no district the live list leaves open and
        adds a gauge to no district at all, while inflating the row's count from 248 to
        414: the two feeds describe the same network with positions that disagree by a
        median of 371 m, so almost every relay gauge survives the dedupe as a duplicate.
        179 of its 185 have a live gauge within 1 km; it also carries a test handset
        ("PhoneClone_ThinkPhone25") 21.8 km from the nearest real gauge.

    So the relay is read only if the live list yields nothing, where a slightly worse gap
    list still beats losing the row. 251 live gauges dedupe to 248 positions, because a
    site with several sensors on it is one place a lake can be watched from, not three.
    """
    try:
        from . import pmd_params
        fc = pmd_params.stations()
        if (fc or {}).get("features"):
            return fc
        log.warning("decision board: live gauge list empty, falling back to the glof-obs relay")
    except Exception:
        log.warning("decision board: live gauge positions unavailable, falling back to the relay",
                    exc_info=True)
    return _pl_fetch("glof_obs")


def _glacier_lakes(entries, status):
    """Where the glacial lakes are, and which of their districts has no gauge.

    Raises nothing: see board_glacier_lakes for why a truncated 2018-21 survey may not
    put a number on the hazard ladder. Kept out of the glof source id so the `glof` chip
    still depends only on the live gauges.
    """
    from . import board_glacier_lakes as gl
    meta = dr.raster()["meta"]
    name_of = lambda i: (meta[i].get("name") or f"district {i}")
    # Placing 5000 lake centroids and ~250 gauges costs ~2 s, because each point is a scan of
    # the district raster. Both feeds are static for a day, so the DERIVED summary is cached
    # for the same day and the 6 MB of polygons are dropped as soon as it is built.
    hit = _STATE.get("lakes_derived")
    if hit and time.time() - hit[0] < PL_TTL["lakes"]:
        by, summary = hit[1], hit[2]
    else:
        by, summary = gl.summarise(_pl_fetch("lakes"), _gauge_positions(), _district_of_point,
                                   lambda i: meta[i].get("province"))
        _STATE["lakes_derived"] = (time.time(), by, summary)
        _STATE.pop("pl:lakes", None)          # the polygons are not needed again
        _STATE.pop("pl:glof_obs", None)
    status.append(gl.row(summary, by, name_of))
    gl.annotate(entries, by, name_of)
    _STATE["lake_gaps"] = summary


def _glof(entries, status):
    """
    Glacial-lake flood gauges, live from PMD's Parameters API.

    Until now this row read the GCOP relay of PMD Monitor and always said
    "0 of 185 sensors online; their alert labels are not used while offline" - the relay
    returns every reading null while 147 stations still carry a stale "WARNING" label.
    `pmd_params` reaches the same sensors (the same PMD Datascape station ids) over a
    live path, so these gauges can finally raise a level. PMD's 48-hour Inactive rule
    still applies, so a stale label with no reading behind it cannot become an alert.
    """
    from . import pmd_params
    try:
        # The board is itself a background job, so a first build may wait for the first
        # fill rather than report the gauges unavailable for the 30 minutes the board is
        # cached. Once there is anything to serve - including from the disk copy kept
        # across restarts - later builds read the cache and refresh behind them, so no
        # build after the first ever one pays the ~30 s this takes.
        cold = not any(pmd_params._st(f"latest:{el}")["data"]
                       for el in pmd_params.ALERT_ELEMENTS)
        g = pmd_params.glof_status(wait=cold)
    except Exception as e:
        status.append({"id": "glof", "label": GLOF_LABEL, "state": "unavailable", "as_of": None,
                       "detail": f"{type(e).__name__}: {str(e)[:110]}"})
        return
    if not g.get("stations"):
        status.append({"id": "glof", "label": GLOF_LABEL, "state": "unavailable", "as_of": g.get("as_of"),
                       "detail": (g.get("why") or "no station reported")
                                 + "; a glacial-lake flood would arrive without this warning"})
        return
    c = g.get("counts") or {}
    wl = g.get("water_level") or {}
    net = g.get("network") or {}
    bits = [f"{g['online']} of {g['stations']} stations reporting in the last "
            f"{g.get('inactive_after_hours', 48)} hours",
            f"{wl.get('reporting', 0)} of {wl.get('stations', 0)} water-level gauges current"]
    if g.get("alert_count"):
        bits.append(f"{g['alert_count']} at Warning or above")
    if c.get("error"):
        bits.append(f"{c['error']} with a faulty reading, which raises nothing")
    if net.get("active_now") is not None:
        bits.append(f"PMD's own count: {net['active_now']} of {net.get('total')} active in the last "
                    f"{round((net.get('window_minutes') or 0) / 60)} h")
    # Nothing reporting, while PMD's own network endpoint says the stations are alive. Those two
    # numbers read as a contradiction and an operator should not be left to resolve it, because
    # the two come from different PMD endpoints: the network summary is live while the parameters
    # feed the gauges actually warn from has stopped arriving. Measured 1 January 2027 - the
    # newest lastUpdate across all 251 stations was 25 December, seven days earlier, while the
    # network endpoint reported 170 of 303 active within 10 hours.
    #
    # Saying which feed stalled points at PMD rather than leaving the board looking broken, and
    # it records that this is the 48-hour Inactive rule WORKING: a week-old reading must not
    # raise a level, and a stale Warning label with no live reading behind it must not either.
    if not g["online"] and (net.get("active_now") or 0) > 0:
        since = (g.get("as_of") or "")[:10]
        bits.append(("no reading has arrived on the parameters feed"
                     + (f" since {since}" if since else "")
                     + ", so PMD's station network is up but its readings are not reaching here; "
                       "a glacial-lake flood would arrive without this warning"))
    status.append({"id": "glof", "label": GLOF_LABEL,
                   "state": "ok" if g["online"] else "unavailable",
                   "as_of": g.get("as_of"), "detail": "; ".join(bits)})

    for a in g.get("alerts") or []:
        lvl = GLOF_LEVEL.get(a.get("state"))
        coords = a.get("coords") or []
        if not lvl or len(coords) < 2:
            continue
        i = _district_of_point(coords[0], coords[1])
        if i is None:
            continue
        val, unit = a.get("value"), a.get("unit") or ""
        where = f" at {a['name']}" + (f" ({a['city']})" if a.get("city") else "")
        reading = f"{val:g} {unit}".strip() if val is not None else "no reading"
        band = f", in PMD's {a['band']} band" if a.get("band") else ""
        age = a.get("age_h")
        # A reading up to 48 h old still counts, per PMD's own rule, so say how old it is.
        when = f" ({a['obs_time']} PKT" + (f", {age:g} h old)" if age is not None and age >= 2 else ")")             if a.get("obs_time") else ""
        entries.append((i, {
            "h": "glof", "lvl": lvl, "day": 0,
            "v": f"PMD {a.get('state', '').replace('prealarm', 'pre-alarm').capitalize()} on the "
                 f"{a.get('element', 'gauge').lower()}{where}: {reading}{band}{when}",
            "src": "PMD glacier-lake station (observed)",
            # PMD's own threshold on its own gauge, but one gauge speaks for one valley,
            # and a lake can burst above a gauge that never sees it coming.
            "conf": 0.8 if (age is None or age < 6) else 0.6,
            "people": None}))


# ------------------------------------------------------------------ daily numbers per district
# The board's entries carry a LEVEL and a sentence. A chart needs the number behind them, so
# the same ECMWF district reports the levels come from are read a second time into a compact
# per-district daily series. Nothing extra is fetched: _DOCS already holds these reports.
#
# The chart bands are deliberately the SAME bounds the board grades on (district_reports.RAIN,
# SNOW, HEAT, MINTEMP, WIND), so a reader cannot see one threshold on the chart and a different
# one in the chip. Those bounds carry their own literature at the point of definition.
#
# Only hazards with a real measured quantity get a series. Air, fog, flood, glacial lakes, food,
# drought and the PMD lane are levels from other people's products or from categorical rules;
# inventing a curve for them would be drawing a number nobody measured.
# (name, report key, chart label, the hazard it belongs to). The unit, the bands and the band
# colours are all taken from the report's OWN spec in district_reports, never retyped here, so
# a chart cannot drift from the chip it sits next to.
SERIES = [
    ("rain",  "ecmwf_total_precip", "Rain",                    "rain"),
    ("snow",  "ecmwf_snowfall",     "New snow",                "snow"),
    ("heat",  "heat_index_fc",      "Heat index (feels like)", "heat"),
    ("tmin",  "ecmwf_min_temp",     "Lowest temperature",      "cold"),
    ("tmean", "ecmwf_temp_2m",      "Average temperature",     None),
    ("wind",  "ecmwf_cyclone",      "Strongest gust",          "wind"),
    ("cape",  "ecmwf_cape",         "Thunderstorm fuel",       "storm"),
]
# The charts run the WHOLE horizon, including the days past a hazard's level horizon. Those
# days are drawn as a signal with no coloured level (see `horizon` on each series' meta), which
# is the point: an operator should be able to see a cold spell building on day 12 even though
# the board refuses to rank a district on it. Measured cost of the extra days in the board
# document: see the note on HORIZON_DAYS.
SERIES_DAYS = HORIZON_DAYS


# The one series whose band is NOT the hazard's level, and so the one place the charts'
# usual promise does not hold. Every other chart colours a bar with the level the board
# actually assigned. CAPE cannot: the thunderstorm lane requires instability AND at least
# 10 mm of rain the same day, and is capped below Severe because NCOP carries no deep-layer
# wind shear - so a district can sit in the "Strong" fuel band with no storm raised at all.
# Rather than drop the panel (storm would then be the only weather hazard with a single
# infographic) or colour it a lie, the chart carries this sentence.
_CAUTION = {"cape": ("The colours here are bands of FUEL, not the thunderstorm level. The board "
                     "raises a storm only where this instability meets at least 10 mm of rain "
                     "the same day, and never above Warning, because what makes a storm damaging "
                     "rather than ordinary is deep-layer wind shear, which NCOP does not carry. "
                     "A coloured bar with no storm chip beside it means the fuel was there and "
                     "the rain was not.")}


# Which series have a second model behind them, and which board_models quantity to ask for.
#
# Two deliberate absences. SNOW, because GFS publishes no snowfall band at all, so there is
# nothing to draw and the chart says so rather than drawing ECMWF twice. And RAIN, which is
# the subtler one: the board's rain series has the snow taken OUT of the total, while GFS
# offers only total precipitation and has no snow field to subtract. On 10 Dec 2026 that put
# Skardu's rain chart at 0.0 mm for ECMWF beside 9.1 mm for GFS on the same day - the whole
# difference being 10.4 mm of snow that ECMWF had correctly moved to the snow lane. Two
# curves of different quantities on one axis is worse than one curve, so rain keeps its own
# four-model consensus (_models) and gets no second line here.
# Which series may carry a second model's curve at all. The NAMES are not listed here any
# more: cold and average temperature now carry up to three models, and the chart reads the
# names off the curves themselves (series[name]["o"][*]["m"]), so a single name published
# beside the series would go stale the moment a model was added or went quiet.
_SECOND_OF = {"tmin": True, "tmean": True, "heat": True, "wind": True}
_SECOND_KEY = {"tmin": "cold", "tmean": "temp", "heat": "heat", "wind": "wind"}


def _model_agreement():
    """The measured second-model agreement table, for the Accuracy tab. Never raises."""
    try:
        from . import board_models as bmo

        return bmo.report()
    except Exception as e:                              # noqa: BLE001 - a missing table is not a board failure
        log.warning("decision board: model agreement unavailable: %s", e)
        return None


def _series_meta(name, key, label, hazard):
    """One chart's unit, bands, colours and wording, taken from the report's own spec.

    The one thing that is not passed straight through is a cold band. district_reports holds
    cold bounds NEGATED, because it reads the level off the negated value (frame_record), so
    MINTEMP's [-4, 0, 2, 4] means "+4 degC or below is a cold night, -4 degC or below is severe
    frost". Published raw, a chart would draw its dashed lines at the wrong temperatures and
    band +1 degC as Frost. They are turned back into real temperatures here, once.
    """
    sp = dr.ECMWF[key]
    cold = bool(sp.get("cold"))
    bounds = sp.get("bounds") or []
    return {"k": name, "label": label, "h": hazard,
            # Last day on this chart that the board will put a LEVEL on. Past it the bars are
            # drawn uncoloured: the number is still the model's, but its band did not survive a
            # change of run often enough to rank a district (see HAZARD_HORIZON).
            "horizon": hazard_horizon(hazard) if hazard else HORIZON_DAYS - 1,
            "unit": sp["unit"],
            "bounds": [-b for b in bounds] if cold else list(bounds),
            "colors": sp["colors"], "labels": sp["labels"],
            "cold": cold, "stat": "max" if sp.get("value") == "max" else "mean",
            "what": sp.get("what"), "second": bool(_SECOND_OF.get(name)),
            "caution": _CAUTION.get(name)}


def _series(districts):
    """Attach a daily number series per district, and return the days they are indexed on.

    Returns [] when the ECMWF reports are not in yet, in which case no district gets a series
    and the charts say so rather than drawing an empty axis.
    """
    tp = _DOCS.get("ecmwf_total_precip")
    if not tp:
        return []
    days, idx = [], []
    for fi, f in enumerate(tp.get("frames") or []):
        lead = _lead(f["date"])
        if lead is None or lead < 0 or lead >= SERIES_DAYS:
            continue
        days.append(f["date"])
        idx.append(fi)
    if not days:
        return []

    def column(key, field):
        """key -> list of per-district lists, one slot per day in `days` (None where missing)."""
        doc = _DOCS.get(key)
        if not doc:
            return None
        if field == "value":
            # The SAME statistic the chip quotes: heat and gusts are reported on the district's
            # hottest / windiest cell ("value": "max" in the spec), everything else on the mean.
            field = "max" if (doc.get("spec") or {}).get("value") == "max" else "mean"
        by_date = {f["date"]: doc["records"][i].get(field)
                   for i, f in enumerate(doc.get("frames") or [])
                   if i < len(doc.get("records") or [])}
        return [by_date.get(d) for d in days]

    from . import board_models as bmo

    gfs_docs = bmo._docs()
    # The extra temperature models' columns, fetched once for the whole build rather than once
    # per district - 163 districts x 7 series would otherwise re-read the same dictionaries.
    extra_cols = bmo.chart_columns()
    cols = {name: column(key, "value") for name, key, _l, _h in SERIES}
    # The level is NOT a band of the number above it. district_reports sets a district's level to
    # the highest band covering at least 10% of its AREA (frame_record), so a district whose mean
    # is mild can still be at Severe frost on its high ground. Re-banding the mean disagreed with
    # the chip on 281 of 625 day/hazard pairs (measured 10 Dec 2026), so the chart carries the
    # board's own daily level and colours the bars with it. The number is the reading; the colour
    # is the level; neither is derived from the other, and both come from the same record.
    lvls = {name: column(key, "level") for name, key, _l, _h in SERIES}
    snow_col = cols.get("snow")
    n = len(districts)
    for name, key, _l, _h in SERIES:
        col, lcol = cols.get(name), lvls.get(name)
        if col is None:
            continue
        for d in districts:
            i = d["i"]
            vals, levels = [], []
            for k, means in enumerate(col):
                v = means[i] if means is not None and i < len(means) else None
                lv = (lcol[k] or [None])[i] if (lcol is not None and lcol[k] is not None
                                                and i < len(lcol[k])) else None
                if v is not None and name == "rain":
                    # The rain lane's own rule, shared rather than copied: take the snow out of
                    # the total, and keep total precipitation's area level only where the fall
                    # is mostly rain. Without this the rain curve read a band higher than the
                    # rain chip in the snow districts - Hattian, Swat, Mansehra and two more,
                    # 5 of 625 pairs, measured 10 Dec 2026.
                    sm = snow_col[k] if snow_col is not None else None
                    snow_mm = (sm[i] or 0) if sm is not None and i < len(sm) else 0
                    v, rl, _mr = _rain_only(v, snow_mm, lv if lv is not None and lv >= 0 else 0)
                    lv = rl if lv is not None and lv >= 0 else None
                vals.append(None if v is None else round(float(v), 1))
                levels.append(None if lv is None or lv < 0 else int(lv))
            if any(v is not None for v in vals):
                row = {"v": vals, "l": levels}
                # Every second model's curve on the same axis, so a chart shows the models
                # rather than one of them. They are the same quantity read on the same bands,
                # which is the only reason they can share an axis at all. Empty where no other
                # model publishes the field - nothing here has a snowfall or a CAPE band.
                other = bmo.envelope(_SECOND_KEY.get(name), i, days, gfs_docs, extra_cols)
                if other:
                    row["o"] = other
                d.setdefault("series", {})[name] = row
    with_any = sum(1 for d in districts if d.get("series"))
    log.info("decision board: daily series for %d of %d districts over %d days", with_any, n, len(days))
    return days


# ------------------------------------------------------------------ district risk profile (MHVRA, static)
def _risk(districts, status):
    from . import mhvra
    try:
        state, doc = mhvra.districts()
    except Exception as e:
        state, doc = "unavailable", {"error": f"{type(e).__name__}: {str(e)[:100]}"}
    status.append({"id": "mhvra", "label": "District risk profile (MHVRA, INFORM method)", "state": state,
                   "as_of": datetime.fromtimestamp(doc["built_at"], timezone.utc).date().isoformat() if doc.get("built_at") else None,
                   "detail": "static: hazard & exposure, vulnerability and coping capacity, rebuilt monthly" if doc.get("districts") else doc.get("error")})
    per = doc.get("districts") or {}
    for d in districts:
        r = per.get(str(d["i"]))
        if r:
            top = sorted(r["hazards"].items(), key=lambda kv: -(kv[1] or 0))[:3]
            d["risk"] = {"r": r["risk"], "cls": r["class"], "he": r["he"], "v": r["v"], "lcc": r["lcc"], "top": top,
                         "flood_people": r["exposed"]["flood"]["population"], "slope_people": r["exposed"]["landslide"]["population"],
                         "quake_people": r["exposed"]["earthquake"]["population"], "flood_road_km": r["exposed"]["flood"]["highways_km"]
                         + r["exposed"]["flood"].get("motorways_km", 0), "built_flood_km2": r["built_flood_km2"], "values": r["values"]}


# What is in the affected area, read from the very same per-pixel exposure the people count uses,
# so it costs nothing extra. (key, label, decimals) - only non-zero classes are sent to the browser.
INFRA_SHOW = [("roads_km", "km of road", 0), ("roads_unpaved_km", "km of road known to be unpaved", 0),
              ("built_up_km2", "km2 of built-up land", 1), ("settlements", "settlements", 0),
              ("schools", "schools", 0), ("health", "health facilities", 0), ("bridges", "road bridges", 0),
              ("motorways_km", "km of motorway", 0), ("highways_km", "km of national highway", 0)]
INFRA_LABELS = {k: lab for k, lab, _ in INFRA_SHOW}


def _infra(rec, i):
    """{class: amount} for the infrastructure inside the area at this level or worse, or None."""
    ex = rec.get("exposed") or {}
    out = {}
    for key, _, nd in INFRA_SHOW:
        v = (ex.get(key) or {}).get(str(i))
        if v:
            v = round(float(v), nd) if nd else int(round(float(v)))
            if v:
                out[key] = v
    return out or None


# ------------------------------------------------- the rest of the PMD sidebar group
# Five of the seven PMD layers in the sidebar were not on the board: the ECMWF city
# forecast, the Open-Meteo heat watch, PMD's monsoon warnings, observed lightning and
# the NWFC station feed. board_pmd_layers.py says what each is allowed to do and why -
# in particular why the city forecast never raises a level (same ECMWF run as the
# district reports) and why the NWFC feed raises nothing while it is serving NCOP's own
# fallback (measured as a strict subset of the station lane).
# The NWFC feed is read on a long cycle on purpose: while PMD's own site is behind
# Cloudflare it contributes no level at all, and each attempt costs ~2.5 s waiting for
# the challenge. Lightning gets the shortest cycle because an hour-old strike is history.
# How long any ONE PMD sidebar feed may take before the build abandons it. Five feeds, so the task
# can cost at most about two minutes even if every upstream is dead - against a browser that gives
# up at four. No feed is worth the whole board.
PL_DEADLINE_S = 25
PL_TTL = {"heatwave": 600, "city": 1800, "monsoon": 600, "lightning": 180, "nwfc": 1800,
          # A 2018-21 survey and a fixed station list: once a day is often enough, and only
          # the derived per-district summary is kept, never the 6 MB of lake polygons.
          "lakes": 86400, "glof_obs": 86400}
_PL_LOCAL = {"heatwave": ("views", "HeatwaveMonitoringView", "/get-heatwave-monitoring/"),
             "city": ("pmd_live", "CityForecastView", "/api/pmd/city-forecast/"),
             "nwfc": ("pmd_nwfc", "NwfcObservationsView", "/api/pmd/nwfc/observations/")}
_PL_GCOP = {"monsoon": "/api/pmd/monitor/monsoon/", "lightning": "/api/pmd/monitor/lightning/?hours=1",
            "lakes": "/api/pmd/monitor/glacier-lakes/", "glof_obs": "/api/pmd/monitor/glof-obs/"}
# Spelling variants between the feeds and the district grid ("ICT" is Islamabad).
PROV_ALIAS = {"ict": "islamabad", "islamabad capital territory": "islamabad",
              "gb": "gilgit baltistan", "ajk": "azad kashmir", "kp": "khyber pakhtunkhwa",
              "kpk": "khyber pakhtunkhwa", "fata": "khyber pakhtunkhwa"}


def _prov_key(name):
    n = str(name or "").replace("_", " ").strip().lower()
    return PROV_ALIAS.get(n, n)


def _province_districts(name):
    """District indices of a province named by a PMD feed ([] if it names none we know)."""
    key = _prov_key(name)
    if not key:
        return []
    return [i for i, m in enumerate(dr.raster()["meta"]) if _prov_key(m.get("province")) == key]


def _pl_fetch(which):
    """One cached read per feed. The local three are called in process, so they share the
    very caches the map layers fill - a board build adds no upstream traffic of its own."""
    now = time.time()
    hit = _STATE.get(f"pl:{which}")
    if hit and now - hit[0] < PL_TTL[which]:
        return hit[1]
    if which in _PL_GCOP:
        r = requests.get(f"{GCOP}{_PL_GCOP[which]}", timeout=120 if which == "lakes" else 25)
        r.raise_for_status()
        data = r.json()
    else:
        from django.test import RequestFactory
        mod, cls, path = _PL_LOCAL[which]
        view = getattr(__import__(f"{__package__}.{mod}", fromlist=[cls]), cls)
        resp = view.as_view()(RequestFactory().get(path))
        if resp.status_code != 200:
            raise RuntimeError(f"{path}: HTTP {resp.status_code}")
        data = json.loads(resp.content.decode("utf-8"))
    _STATE[f"pl:{which}"] = (now, data)
    return data


def _known_station_points():
    """Coordinates (2 dp) the station lane already counts, so NWFC cannot double-count them."""
    try:
        from . import pmd_live
        out = set()
        for f in pmd_live.stations().get("features") or []:
            c = (f.get("geometry") or {}).get("coordinates") or []
            if len(c) >= 2 and c[0] is not None and c[1] is not None:
                out.add((round(float(c[0]), 2), round(float(c[1]), 2)))
        return out
    except Exception:
        return set()


def _dust(entries, status):
    """Blowing dust per district, from CAMS. One request, about a second, no Earth Engine."""
    from . import board_dust as bd
    out, rows = bd.entries()
    status.extend(rows)
    for i, e in out:
        if _ranks(e["h"], e.get("day"), e.get("lvl")):
            entries.append((i, e))


def _quake(entries, status):
    """Earthquake shaking per district, and the tsunami screen that rides on the same feed.

    Adds no request of its own: board_quake reuses board_inbox's USGS client and cache. The
    shaking is computed on NCOP's district raster, so it costs one vectorised pass over 145,032
    pixels per earthquake - about 30 ms - and no Earth Engine call.
    """
    from . import board_quake as bq
    out, rows, diag = bq.entries()
    status.extend(rows)
    for i, e in out:
        if _ranks(e["h"], e.get("day"), e.get("lvl")):
            entries.append((i, e))
    if diag.get("tsunami"):
        log.info("decision board: tsunami screen raised by %d event(s)", diag["tsunami"])


def _glof_and_lakes(entries, status):
    """The GLOF task: the live gauges first, then the inventory's view of what they miss."""
    _glof(entries, status)
    try:
        _glacier_lakes(entries, status)
    except Exception as e:
        log.warning("decision board: glacier-lake inventory failed", exc_info=True)
        status.append({"id": "glacier_lakes", "label": "Glacier lake inventory (2018-21 survey)",
                       "state": "unavailable", "as_of": None,
                       "detail": f"{type(e).__name__}: {str(e)[:110]}"})


# ------------------------------------------------------- fog x air pollution
# Particulate pollution does not CREATE fog - the 94% dawn humidity gate decides that, and NCOP
# deliberately keeps the two lanes apart so smog is not counted as fog (hazard_fog.NOT_FOG_WORDS
# sets smoke, haze and dust aside). What pollution does is make fog that has already formed last
# LONGER. A WRF-Chem case study over the central and eastern Indo-Gangetic Plain (December 2017)
# found that with aerosol-radiation interaction and aqueous-phase chemistry fog began 1-2 hours
# EARLIER and lasted longer, because the feedback weakens turbulence, lowers the boundary layer
# and raises both PM2.5 and humidity inside it. An observational study over the whole IGP found
# positive aerosol-to-fog-duration links at hourly and monthly scales.
#
# So this ANNOTATES and never adjusts a level, for two honest reasons. The evidence is
# Indo-Gangetic rather than Pakistani - the same gap already recorded against the fog
# climatology - and the model result is a single case, which demonstrates a mechanism, not a
# magnitude. Converting it into a level would invent a calibration nobody has measured. What it
# does change is what an operator expects: a polluted fog clears LATER than the index alone
# suggests, which is a road and airport decision, not a meteorological one.
FOG_AIR_NOTE_CITES = [
    "Particulate Pollution Increases Fog Duration Over the Indo-Gangetic Plain, Geophys. Res. "
    "Lett. (2025), doi:10.1029/2024GL114095 - positive aerosol/fog-duration links, hourly and "
    "monthly",
    "Role of atmospheric aerosols in severe winter fog over the Indo-Gangetic Plain of India: a "
    "case study, Atmos. Chem. Phys. 24:6635 (2024) - fog began 1-2 h earlier and lasted longer "
    "with aerosol-radiation interaction and aqueous-phase chemistry",
]


def _fog_pollution_note(entries):
    """Write the air lane's reading onto each fog entry for the same district.

    A POST-PASS over the finished entry list, deliberately, rather than a lookup inside _fog.
    The task list happens to run _ecmwf (which carries the air lane) before _fog today, but a
    coupling that depends on that order would go silently blank the day somebody reorders the
    list - and silence is the one failure nobody notices. Running last, it cannot. This is the
    same shape as board_precip_type.annotate, which writes the form of the precipitation onto
    the rain, snow and cold readings after all of them exist.

    Never raises, never changes a level, never adds or removes an entry.
    """
    air = {}
    for i, e in entries:
        if e.get("h") == "air" and int(e.get("lvl") or 0) >= 1:
            # Worst air for the district on each day; day 0 (observed) is the fallback for any
            # fog day the forecast does not reach.
            k = (i, e.get("day"))
            if int(e["lvl"]) > int(air.get(k, {"lvl": 0})["lvl"]):
                air[k] = e
    if not air:
        return 0
    done = 0
    for i, e in entries:
        if e.get("h") != "fog":
            continue
        hit = air.get((i, e.get("day"))) or air.get((i, 0))
        if not hit:
            continue
        word = AQ_WORD[int(hit["lvl"])] if int(hit["lvl"]) < len(AQ_WORD) else "poor"
        same_day = air.get((i, e.get("day"))) is not None
        when = "that day" if same_day and e.get("day") else "today"
        e["air_note"] = (
            f"Air here is {word} {when}. Particulate pollution does not cause fog, but it makes "
            f"fog that has formed last longer - measured over the Indo-Gangetic Plain, where fog "
            f"began 1-2 hours earlier and cleared later in polluted air - so expect this to clear "
            f"LATER than the index alone suggests, and treat road and airport timings "
            f"accordingly. The fog level is NOT adjusted for it: that effect has never been "
            f"measured in Pakistan, and a number here would be invented.")
        done += 1
    return done


# How much unusually-wet land a district must show before the board says anything at all. Below
# this the figure is noise: measured 31 December 2026, a DRY December window still left 4-10 km2
# per district in the Indus corridor, against 140-484 km2 in the September 2025 flood. Ten km2
# sits above that floor and far below the signal.
OBSERVED_WATER_MIN_KM2 = 10.0


def _observed_water_note(entries):
    """Write the observed surface-water reading onto each district's river-flood entry.

    A POST-PASS for the same reason as _fog_pollution_note: it must not depend on where in the
    task list the flood lane runs. It reads a STORED file that build_flood_observed produced and
    never touches Earth Engine, so it cannot slow or fail a board build.

    It ANNOTATES ONLY. It does not set, raise or lower a level, and it adds no entry, because
    nothing maps square kilometres of observed water onto NCOP's ladder: there is no validated
    threshold, the sensor cannot see urban flooding at all, and a district it did not observe is
    indistinguishable from a dry one. Publishing a level here would be inventing one.
    """
    try:
        from . import flood_observed as fobs
    except Exception:
        return 0
    rows = fobs.by_district()
    if not rows:
        return 0
    doc = fobs.load() or {}
    meta = dr.raster()["meta"]
    age = fobs.age_s()
    lo = doc.get("from") or "?"
    hi = doc.get("to") or "?"
    when = f"{lo} to {hi}"
    stale = bool(age is not None and age >= fobs.MAX_AGE_S)
    done = 0
    for i, e in entries:
        if e.get("h") != "flood" or i >= len(meta):
            continue
        r = rows.get((meta[i].get("name") or "").strip())
        if not r or r.get("unusual_km2") is None:
            continue
        km2 = float(r["unusual_km2"])
        if km2 < OBSERVED_WATER_MIN_KM2:
            continue
        total = float(r.get("water_km2") or 0.0)
        e["water_obs"] = {
            "km2": round(km2, 1),
            "water_km2": r.get("water_km2"),
            "observed_km2": r.get("observed_km2"),
            "window": when,
            "stale": stale,
            "text": (
                f"Satellite radar saw about {km2:,.0f} km2 of water here between {when} that is "
                f"not normally wet, out of {total:,.0f} km2 of water in all. This is an "
                f"OBSERVATION, not a forecast, and it sets no level: it cannot see street "
                f"flooding in a city, and a place the radar did not pass over reads the same as "
                f"a dry one."),
        }
        done += 1
    return done


def _pmd_layers(entries, status, inbox):
    from . import board_pmd_layers as pl
    # Each feed is independent: one being down must not take the other four with it - and "down"
    # has to include SLOW, not only raising. Measured 14 December 2026: when Open-Meteo's free
    # daily allowance was spent it answered 429 with `Retry-After: 49694` (13.8 hours), urllib3
    # slept on that header inside the request where the 8-second timeout could not see it, and the
    # heat watch's forty cities hung this task - and with it the whole board - indefinitely. The
    # board reported "being prepared" until the browser gave up at four minutes.
    #
    # So every feed now runs under a DEADLINE. A feed that overruns is abandoned, recorded as
    # unavailable with the time it took, and the build moves on. Each one writes into its own
    # scratch lists and they are merged only when it finishes, so an abandoned feed can never
    # leave the board half-updated.
    for name, label, fn in (
            ("heatwave", "Heat watch (cities)", lambda e, s_, i: pl.heat_watch(e, s_, _district_of_point, _pl_fetch)),
            ("monsoon", "Monsoon warnings", lambda e, s_, i: pl.monsoon(e, s_, i, _district_of_point, _province_districts, _pl_fetch)),
            ("lightning", "Lightning", lambda e, s_, i: pl.lightning(e, s_, i, _district_of_point, _pl_fetch)),
            ("nwfc", "NWFC stations", lambda e, s_, i: pl.nwfc(e, s_, _district_of_point, _pl_fetch, _known_station_points())),
            # Last: the city forecast annotates entries the rest of the board has already made.
            ("city", "ECMWF city forecast", lambda e, s_, i: pl.cities(e, s_, _district_of_point, _pl_fetch))):
        mine = ([], [], [])
        box = {}
        t0 = time.time()

        def run(fn=fn, mine=mine, box=box):
            try:
                fn(*mine)
            except Exception as e:                       # noqa: BLE001
                box["error"] = e

        t = threading.Thread(target=run, name=f"board-pl-{name}", daemon=True)
        t.start()
        t.join(PL_DEADLINE_S)
        took = time.time() - t0
        if t.is_alive():
            # Abandoned, not killed: the thread is a daemon and will finish or die with the
            # process. Its scratch lists are DISCARDED, so nothing half-written reaches the board.
            log.warning("decision board: PMD feed %s exceeded %.0f s; abandoned", name, PL_DEADLINE_S)
            status.append({"id": "pmd_layers", "label": label, "state": "unavailable", "as_of": None,
                           "detail": f"took longer than {PL_DEADLINE_S:.0f} s and was skipped so "
                                     f"the board could finish"})
            continue
        if "error" in box:
            e = box["error"]
            log.warning("decision board: a PMD sidebar feed failed", exc_info=(type(e), e, e.__traceback__))
            status.append({"id": "pmd_layers", "label": label, "state": "unavailable",
                           "as_of": None, "detail": f"{type(e).__name__}: {str(e)[:110]}"})
            continue
        entries.extend(mine[0])
        status.extend(mine[1])
        inbox.extend(mine[2])


# The ECMWF district reports the last _ecmwf() run read, kept so situation.build can compose from
# them without asking for them again (they are the same objects dr.report already holds in memory).
_DOCS = {}


def _situation(districts, status, flood_doc):
    """Cause -> effect -> where -> when, composed from documents NCOP has already built."""
    from . import situation
    # Fog is the one road signal with no district report behind it, so its numbers are prepared
    # here and handed in; situation.build composes and measures nothing. Warm cache only - a fog
    # run that is not ready costs the build nothing and fills in on the next one.
    fog_roads, fog_gate = [], None
    try:
        from . import board_susceptibility as bsu
        from . import hazard_fog as hfog
        fog_roads = bsu.fog_road_summary(_lead, meta=dr.raster()["meta"])
        fog_gate = (hfog.RH_GATE, hfog.FSI_HIGH)
    except Exception:                                    # noqa: BLE001
        log.warning("decision board: fog road summary unavailable", exc_info=True)
    try:
        per, national, summary = situation.build(_DOCS, flood_doc, _lead, dr.raster()["meta"],
                                                 _name_index(), fog_roads=fog_roads,
                                                 fog_gate=fog_gate)
    except Exception as e:
        status.append({"id": "situation", "label": "Situation awareness", "state": "unavailable",
                       "as_of": None, "detail": str(e)[:120]})
        return None
    for d in districts:
        sig = per.get(d["i"])
        if sig:
            d["sit"] = sig
    n = sum(len(v) for v in per.values()) + len(national)
    status.append({"id": "situation", "label": "Situation awareness (knock-on effects)", "state": "ok", "as_of": None,
                   "detail": f"{n} knock-on effects worked out from the forecasts, the road network and the Flood Watch; "
                             "no extra data is fetched for them"})
    # Which hazard each effect belongs under, published rather than copied: the alert sheet lists
    # the road effects for the ONE hazard it is about, and a second copy of this map in the
    # browser would be free to drift from board_outlook's.
    from . import board_outlook as _bo
    return {"national": national, "summary": summary, "hazard": dict(_bo.SIT_HAZARD),
            # The sampling step the kilometres are measured at, so a sheet quoting them can say so
            # rather than carrying a hard-coded 0.5 that would survive a change to the sampler.
            "step_km": dr.ROAD_STEP_KM, **situation.labels()}


def build():
    t0 = time.time()
    _progress_init()
    t = time.time()
    _task("grid", "run")
    R = dr.raster()
    meta = R["meta"]
    tot = dr.exposure_totals() or {}
    pop = tot.get("population")
    _task("grid", "done" if pop is not None else "warn",
          f"{len(meta)} districts, {len(tot)} exposure layers" if pop is not None
          else "exposure not built yet: people and infrastructure totals are missing", t)
    entries, status, inbox = [], [], []
    for part in (_ecmwf, _models, _second_model, _snow_model, _lhasa2, _drought, _stations, _glof_and_lakes,
                 _meteoblue, _fog, _fire, _watches, _pmd, _pmd_layers, _coastal, _quake, _dust):
        tid, t, before = _TASK_OF[part.__name__], time.time(), len(status)
        _task(tid, "run")
        try:
            part(entries, status, inbox) if part in (_watches, _pmd, _pmd_layers) else part(entries, status)
            rows = status[before:]
            _task(tid, _task_state(rows), _task_detail(rows), t)
        except Exception as e:
            _task(tid, "fail", f"{type(e).__name__}: {e}", t)
            log.warning("decision board: %s failed", part.__name__, exc_info=True)
    t, before = time.time(), len(status)
    _task("inbox", "run")
    try:
        _global_inbox(inbox, status)
        _task("inbox", _task_state(status[before:]), _task_detail(status[before:]) or f"{len(inbox)} alerts", t)
    except Exception as e:
        _task("inbox", "fail", f"{type(e).__name__}: {e}", t)
        log.warning("decision board: inbox failed", exc_info=True)
    # Cross-lane annotation, deliberately AFTER every lane has run so no ordering in the task
    # list above can make it silently blank. Annotates only - see _fog_pollution_note.
    try:
        n = _fog_pollution_note(entries)
        if n:
            log.info("decision board: air reading written onto %d fog entries", n)
    except Exception:
        log.warning("decision board: fog/air annotation failed", exc_info=True)
    try:
        from . import airport_reports
        n = airport_reports.annotate_fog(entries, _today(), _district_of_point, _note)
        if n:
            log.info("decision board: PMD airport forecast written onto %d fog entries", n)
    except Exception:
        log.warning("decision board: airport-forecast annotation failed", exc_info=True)
    try:
        n = _observed_water_note(entries)
        if n:
            log.info("decision board: observed water written onto %d flood entries", n)
    except Exception:
        log.warning("decision board: observed-water annotation failed", exc_info=True)

    by = {}
    for i, e in entries:
        by.setdefault(i, []).append(e)
    area_km2 = _district_area_km2()
    districts = []
    for i, m in enumerate(meta):
        prov = (m.get("province") or "").replace("_", " ")
        if prov.lower().startswith("indian illegally"):
            continue                                     # outside the area NCOP's authorities act on
        hz = sorted(by.get(i, []), key=lambda e: (-e["lvl"], e["day"] if e["day"] is not None else 99))
        districts.append({"i": i, "name": m["name"], "province": prov, "bbox": m.get("bbox"),
                          "population": int(round(float(pop[i]))) if pop is not None else None,
                          "area_km2": area_km2[i], "hazards": hz})
    # The static district risk profile. This was defined and never called, which left every
    # district without a "risk" key: the MHVRA map view had nothing to colour and the risk
    # card never opened, although mhvra.districts() had a profile for all 163 districts.
    series_days = _series(districts)
    t = time.time()
    _task("mhvra", "run")
    before = len(status)
    try:
        _risk(districts, status)
        _task("mhvra", _task_state(status[before:]), _task_detail(status[before:])
              or f"{sum(1 for d in districts if d.get('risk'))} districts profiled", t)
    except Exception as e:
        _task("mhvra", "fail", f"{type(e).__name__}: {e}", t)
        log.warning("decision board: risk profile failed", exc_info=True)
    t = time.time()
    _task("situation", "run")
    sit = _situation(districts, status, _FLOOD.get("doc"))
    _task("situation", "done", f"{len(sit.get('national') or [])} effects worked out", t)
    t = time.time()
    _task("rank", "run")
    worst_today = {d["name"]: max([e["lvl"] for e in d["hazards"] if e["day"] == 0 and e["h"] not in LANES] or [0]) for d in districts}
    prev, prev_day = _since_yesterday(worst_today)
    for d in districts:
        d["prev"] = None if prev is None else prev.get(d["name"])
    # Season context. This NEVER changes a level or hides an entry - it only lets the room tell
    # "quiet" apart from "not the season", and says what is coming. A hazard reading nothing in
    # December means one thing for fog and quite another for floods.
    from . import hazard_season as hseason
    seasons = {h: hseason.status(h) for h in HAZARDS}
    readiness = hseason.readiness()
    inbox.sort(key=lambda x: str(x.get("t") or ""), reverse=True)      # newest first ...
    inbox.sort(key=lambda x: -(x.get("lvl") or 0))                       # ... within each level, worst first
    # Weekly outlook. Composed from the district entries just built and the knock-on effects just
    # attached - it fetches nothing and computes no hazard, so it cannot fail the board. If it
    # throws, the board goes out without the Outlook tab rather than not at all.
    try:
        from . import board_outlook
        outlook = board_outlook.compose(districts, HAZARDS, LADDER, lanes=LANES, situation=sit,
                                        infra_labels=INFRA_LABELS, today=_today(), days=HORIZON_DAYS)
    except Exception as e:                               # noqa: BLE001
        outlook = None
        status.append({"id": "outlook", "label": "Weekly outlook", "state": "unavailable",
                       "as_of": None, "detail": f"{type(e).__name__}: {str(e)[:120]}"})
        log.warning("decision board: outlook failed", exc_info=True)
    else:
        n = sum(len(d["recs"]) for d in outlook["days"])
        status.append({"id": "outlook", "label": "Weekly outlook (plain-language messages)",
                       "state": "ok", "as_of": None,
                       "detail": f"{n} outlook paragraphs over {len(outlook['days'])} days, worded "
                                 "from the district entries above; no extra data is fetched for them"})
    # Provincial roll-up. Like the outlook, pure composition from the district rows just built -
    # it fetches nothing, so it cannot fail the board. If it throws, the board goes out without
    # the Provinces tab rather than not at all.
    _horizon = {"days": HORIZON_DAYS, "week": WEEK_DAYS, "medium_range": MEDIUM_RANGE_DAYS,
                "per_hazard": {h: hazard_horizon(h) for h in HAZARDS},
                "capped": sorted(h for h in HAZARDS if h not in SOURCE_SETS_OWN_HORIZON),
                "own": sorted(h for h in HAZARDS if h in SOURCE_SETS_OWN_HORIZON),
                "default": LEVEL_HORIZON_DEFAULT}
    try:
        from . import board_provinces
        provinces = board_provinces.compose(districts, HAZARDS, LADDER, lanes=LANES,
                                            horizon=_horizon, infra_labels=INFRA_LABELS)
        provinces["headline"] = board_provinces.headline(provinces, HAZARDS, LADDER)
    except Exception as e:                               # noqa: BLE001
        provinces = None
        status.append({"id": "provinces", "label": "Provincial analysis", "state": "unavailable",
                       "as_of": None, "detail": f"{type(e).__name__}: {str(e)[:120]}"})
        log.warning("decision board: provincial roll-up failed", exc_info=True)
    else:
        raised = sum(1 for p in provinces["provinces"] if p["worst"] >= 1)
        status.append({"id": "provinces", "label": "Provincial analysis (districts rolled up by province)",
                       "state": "ok", "as_of": None,
                       "detail": f"{len(provinces['provinces'])} provinces and territories, {raised} with "
                                 f"something raised; a province takes its WORST district's level, never an "
                                 f"average, and people are never added across hazards. No extra data is fetched"})
    doc = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "today": _today().isoformat(),
           "ladder": LADDER, "colors": LADDER_COLORS, "hazards": HAZARDS, "lanes": LANES, "mappings": MAPPINGS,
           "hazard_sources": HAZARD_SOURCES, "not_ready_states": list(NOT_READY_STATES),
           "area_share": AREA_SHARE, "infra_labels": INFRA_LABELS, "situation": sit, "sources": status,
           # Published ONCE for the whole document, not on every heat entry: the explanation is
           # ~900 bytes and would otherwise be repeated for each district and day.
           "wetbulb": {"band": list(dr.WETBULB_BAND), "floor": WETBULB_FLOOR, "note": dr.WETBULB_NOTE},
           "horizon": _horizon, "provinces": provinces,
           "method": board_method.catalogue(), "accuracy": board_accuracy.report(), "models": _model_agreement(),
           "inbox_meta": _INBOX_META["v"],
           "series_days": series_days,
           "series_meta": [_series_meta(k, key, lab, hz) for k, key, lab, hz in SERIES],
           "inbox": inbox[:60], "districts": districts,
           "outlook": outlook,
           "prev_day": prev_day, "build_s": round(time.time() - t0, 1),
           "seasons": seasons, "readiness": readiness,
           "notes": ["The 0-4 ladder and the mapping from each source are an NCOP proposal; NDMA has not approved them yet.",
                     "World Natural Disasters (which merges USGS, GDACS and other global feeds) appears in the inbox only; district levels come from PMD, the Watches and the forecast.",
                     "Rain is checked against three more models (PMD WRF, GDPS, GEFS): agreement raises confidence, disagreement lowers it.",
                     "PMD station readings count only when the station reported in the last 4 hours (3 for airports and flood stations); GLOF sensor alert labels are not used while sensors are offline.",
                     "Food insecurity and drought are background lanes: slow-changing context shown in each district card, not used to rank districts unless switched on.",
                     "Air pollution comes from the National Air Quality Watch where it has a city; the Hawanama gridded forecast elsewhere is beta, low confidence and not counted in people totals.",
                     "A source older than its normal refresh is marked stale and its confidence lowered; it is never dropped.",
                     "Indian Illegally Occupied Jammu and Kashmir is left out of the ranking.",
                     "Each hazard carries its season, so a quiet reading can be told apart from a hazard that is out of season. "
                     "Being out of season never suppresses a hazard: the 2022 floods began ahead of the monsoon's mean onset.",
                     "Dense fog leads with measured station visibility; the Fog Stability Index only fills in the days ahead, "
                     "and only where dawn humidity reaches 94%, because the index on its own flagged almost every district.",
                     "The Outlook tab words the same district entries shown here; it fetches nothing of its own. Its impact and "
                     "action sentences are NCOP drafting unless they carry a citation, and NDMA has not approved them.",
                     f"The board reads {HORIZON_DAYS} days ahead, which is as far as the ECMWF open run goes. How far each "
                     "hazard may still SET A LEVEL was measured, not chosen: four consecutive runs were asked whether they "
                     "put the same cell in the same band for the same day. Temperature still lands within one band nine times "
                     "in ten at a fortnight, rain holds to about day 10, and snow falls to barely half by day 7 - so snow and "
                     "thunderstorms keep the week they had, rain and wind reach ten days, and cold and heat reach fifteen.",
                     "Past a hazard's level horizon the forecast is still drawn in the charts and still worded in the outlook, "
                     "but it does not rank a district, does not count towards the priority index and does not count people. "
                     "WMO-No. 485 puts the medium range at ten days and says longer ranges are normally given as departures "
                     "from climate rather than daily values."]}
    _task("rank", "done", f"{len(districts)} districts ranked", t)
    return doc


def board():
    """(status, doc). Rebuilt in the background at most every BUILD_EVERY_S; 202 until the first one exists."""
    with _lock:
        doc = _STATE["doc"]
        every = BUILD_EVERY_S
        if doc and any(x.get("state") == "preparing" for x in doc.get("sources", [])):
            every = RETRY_PREPARING_S
        need = (doc is None or time.time() - _STATE["at"] > every) and not _STATE["building"]
        if need:
            _STATE["building"] = True

    def run():
        try:
            doc = build()
            _STATE.update(doc=doc, at=time.time(), error=None)
        except Exception as e:
            _STATE["error"] = f"{type(e).__name__}: {str(e)[:160]}"
            log.warning("decision board build failed", exc_info=True)
        finally:
            _STATE["building"] = False

    if need:
        threading.Thread(target=run, name="decision-board", daemon=True).start()
    if _STATE["doc"] is not None:
        return 200, {**_STATE["doc"], "age_s": round(time.time() - _STATE["at"]), "refreshing": _STATE["building"]}
    if _STATE["error"] and not _STATE["building"]:
        return 503, _STATE["error"]
    return 202, "The board is being prepared"


class DecisionBoardProgressView(View):
    """GET /api/decision-board/progress/ - the build's task list, for the loading view.

    Deliberately separate from the board itself: the board is cached by ETag on its build time, so
    progress cannot ride along without breaking that. This answer reads only process memory, has no
    body worth caching and is a few hundred bytes, so the loading view can poll it every couple of
    seconds without costing anything."""

    def get(self, request):
        r = JsonResponse(progress(), json_dumps_params={"ensure_ascii": False})
        r["Cache-Control"] = "no-store"
        return r


class DecisionBoardView(View):
    """GET /api/decision-board/ - every district on one 0-4 ladder across NCOP's hazards."""

    def get(self, request):
        code, body = board()
        if code == 200:
            # The board changes only when it is rebuilt: its build time is the version. The browser
            # revalidates every time (no-cache) and gets a 304 with no body when nothing changed.
            etag = f'"db-{body.get("generated_at", "")}"'
            if request.headers.get("If-None-Match") == etag:
                r = HttpResponseNotModified()
            else:
                r = JsonResponse(body, json_dumps_params={"ensure_ascii": False, "separators": (",", ":")})
            r["ETag"] = etag
            r["Cache-Control"] = "private, no-cache"
            return r
        r = JsonResponse({"detail": body}, status=code)
        if code == 202:
            r["Retry-After"] = "10"
        return r


class DecisionBoardMeteogramView(View):
    """GET /api/decision-board/meteogram/?district=<name> - a meteogram for one district: six
    forecasting centres' own daily forecasts for the days ahead, side by side (ECMWF, GFS, ICON,
    GEM, UKMO, JMA). Use when asked how the models compare for a district, whether the centres
    agree or disagree, or what one named centre forecasts there.

    Kept OUT of the board document for the same reason as the tehsil profiles, only more so.
    Six centres x six variables x fifteen days for all 163 districts would be megabytes on a
    payload that is re-fetched every ten minutes, and about 12,500 units of Open-Meteo's free
    daily allowance of 10,000 - a single refresh would exhaust the day, which it did (429).
    One district is roughly 16 kB and about 70 units, and an operator reads one at a time.
    """

    # ASSISTANT TOOL (assistant_route_tools.FLAG). Measured 23 Dec 2026: 2,383 bytes
    # in 5.3 s for Islamabad - small enough to put in a prompt and the only place
    # several centres' forecasts for one district can be read at all. Flagged here,
    # on the view, so it cannot drift from a list in another file.
    assistant_tool = True

    def get(self, request):
        from . import board_models as bmo

        name = (request.GET.get("district") or "").strip()
        if not name:
            return JsonResponse({"detail": "district is required"}, status=400)
        try:
            meta = dr.raster()["meta"]
        except Exception as e:                           # noqa: BLE001
            return JsonResponse({"detail": f"{type(e).__name__}: {str(e)[:160]}"}, status=503)
        row = next((m for m in meta if (m.get("name") or "").lower() == name.lower()), None)
        if not row or not row.get("centroid"):
            return JsonResponse({"detail": "unknown district"}, status=404)
        lon, lat = row["centroid"][0], row["centroid"][1]
        try:
            doc = bmo.meteogram(lat, lon, name=row["name"])
        except bmo.MeteoQuotaExceeded as e:
            # Expected, not a fault: the free allowance is 10,000 units a day and one meteogram is
            # about 70. Answered with a plain reason and the time it clears, so the card can say so
            # instead of the browser logging a bare "HTTP 503".
            wait = int(getattr(e, "retry_after", 0) or 0)
            r = JsonResponse({"state": "quota", "detail":
                              "The point-forecast service is out of free allowance for today. The "
                              "other centres' curves come back when it resets at 00:00 UTC; the "
                              "board's own lanes are unaffected.",
                              "retry_after": wait}, status=503)
            if wait:
                r["Retry-After"] = str(wait)
            r["Cache-Control"] = "no-store"
            return r
        except Exception as e:                           # noqa: BLE001 - upstream is not ours
            log.warning("meteogram for %s unavailable", name, exc_info=True)
            return JsonResponse({"state": "failed",
                                 "detail": f"{type(e).__name__}: {str(e)[:160]}"}, status=503)
        r = JsonResponse(doc)
        # The centres publish four runs a day at most, and the module caches for three hours.
        r["Cache-Control"] = "private, max-age=1800"
        return r


class DecisionBoardTehsilsView(View):
    """GET /api/decision-board/tehsils/ - static tehsil profiles for the drill-down.

    Kept OUT of the board document on purpose. The board is re-fetched every ten
    minutes while it is open and after every rebuild; these 578 records never
    change, so sending them with it would be ~146 KB of unchanging payload on
    every poll. Here they are fetched once, on the first drill-down, behind a
    far-future ETag keyed to the module version.
    """

    def get(self, request):
        from . import tehsil_profile as tp

        etag = f'"teh-{tp.VERSION}"'
        if request.headers.get("If-None-Match") == etag:
            r = HttpResponseNotModified()
            r["ETag"] = etag
            return r
        try:
            body = tp.document()
        except Exception as e:                       # noqa: BLE001 - any failure is "not available"
            log.warning("tehsil profiles unavailable", exc_info=True)
            return JsonResponse({"detail": f"{type(e).__name__}: {str(e)[:160]}"}, status=503)
        r = JsonResponse(body, json_dumps_params={"ensure_ascii": False, "separators": (",", ":")})
        r["ETag"] = etag
        r["Cache-Control"] = "private, max-age=86400"
        return r


class DecisionBoardHourlyView(View):
    """GET /api/decision-board/hourly/ - three-hourly district levels for the rolling windows.

    Kept OUT of the board document, like the tehsil profiles and for the same reason twice
    over. It is about 200 kB, which would be paid on every ten-minute poll by every operator,
    and it costs ~10 s of Earth Engine to build, which would be added to every board rebuild.
    Most sessions never pick an hour window. So it is built on the first request that needs it
    and cached for the run, and the daily board is untouched whether or not anyone asks.

    ?force=1 rebuilds rather than serving the cache.
    ?values=1 adds each lane's per-district numbers. They are LEFT OFF by default: measured
    29 Dec 2026 they were 66.7% of the payload and no consumer in frontend/ reads them. See
    board_hourly.without_values.
    """

    def get(self, request):
        from . import board_hourly as bh

        want_values = request.GET.get("values") in ("1", "true", "yes")
        try:
            body = bh.build(force=request.GET.get("force") in ("1", "true", "yes"))
        except Exception as e:                       # noqa: BLE001 - any failure is "not available"
            log.warning("hourly series unavailable", exc_info=True)
            return JsonResponse({"detail": f"{type(e).__name__}: {str(e)[:160]}"}, status=503)
        if not want_values:
            body = bh.without_values(body)
        r = JsonResponse(body, json_dumps_params={"ensure_ascii": False, "separators": (",", ":")})
        # keyed to the run, so a new run is picked up without anyone clearing anything - and to
        # whether the values are on it, so the two shapes can never share a cache entry
        r["ETag"] = f'"hrly-{body.get("run", "")}-{body.get("step_h")}-{int(want_values)}"'
        r["Cache-Control"] = "private, max-age=900"
        return r


class DecisionBoardSusceptibilityView(View):
    """GET /api/decision-board/susceptibility/?district=Swat&day=1&hazard=snow - what a hazard
    lands on in one district on one forecast day, for the board's own map.

    hazard is one of snow, avalanche, landslide, fog, flood. The first four answer three separate
    questions in one
    payload - the named national stretches, the hazard on the ground as a small image overlay, and
    what is inside it including ALL 613,023 km of OpenStreetMap road rather than only the 11,363 km
    national table - so a card's toggles share one fetch and cannot duplicate a map source.

    flood is the odd one out and deliberately so: it carries NO forecast and no day. It returns the
    published river flood envelopes that reach the district - which rivers, how wide here, what is
    inside each - beside what satellites have actually seen under water, and leaves which swath
    applies today to the board's own flood lane. It reads two pre-built artefacts and nothing else,
    so it is the cheapest lane here: about 8-10 kB and under 30 ms cold, 0 ms after.

    READ-ONLY, and on demand. It computes no susceptibility of its own: every class comes
    from the Snowfall district report's road model (district_reports.ROAD_SPECS and
    road_impacts), which the board's snow lane already fetches, and from the cached road
    network whose terrain was sampled from SRTM once. This view only slices those arrays
    to one district and merges them into lines a map can draw.

    Kept OUT of the board document for the same reason as the tehsil profiles and the
    meteogram. The national network is 66,737 points; sending every district's lines on a
    payload that is re-fetched every ten minutes would be megabytes. One district-day is
    5-20 kB gzipped, and an operator looks at one district at a time, only after turning a
    layer on.
    """

    def get(self, request):
        from . import board_susceptibility as bsu

        name = (request.GET.get("district") or "").strip()
        if not name:
            return JsonResponse({"detail": "district is required"}, status=400)
        hazard = (request.GET.get("hazard") or "snow").strip().lower()
        if hazard not in bsu.LANES:
            return JsonResponse({"detail": f"no road layer for {hazard!r}"}, status=404)
        try:
            day = int(request.GET.get("day") or 0)
        except ValueError:
            return JsonResponse({"detail": "day must be a whole number"}, status=400)
        try:
            state, body = bsu.build(name, day, hazard)
        except Exception as e:                       # noqa: BLE001 - any failure is "not available"
            log.warning("susceptibility for %s (%s) unavailable", name, hazard, exc_info=True)
            return JsonResponse({"detail": f"{type(e).__name__}: {str(e)[:160]}"}, status=503)
        if state == "unknown":
            return JsonResponse({"detail": body.get("error") or "unknown district"}, status=404)
        if state == "preparing":
            return JsonResponse({"detail": body.get("error") or "preparing", "state": state}, status=202)
        if state == "beyond":
            # Not an error: the fog index runs five days and the board's window runs seven, so the
            # last two days have no figure rather than a figure of zero.
            return JsonResponse({**body, "state": state}, status=200)
        if state != "ok":
            return JsonResponse({"detail": body.get("error") or "not available", "state": state}, status=503)
        r = JsonResponse(body, json_dumps_params={"ensure_ascii": False, "separators": (",", ":")})
        # Keyed to the forecast run, which changes twice a day; the module caches the slice too.
        r["Cache-Control"] = "private, max-age=1800"
        return r
