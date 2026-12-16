"""
Canadian Forest Fire Weather Index System, as the fire-danger engine for Pakistan.

WHY THIS INDEX
Pakistan's forest and scrub fire season is the hot, dry gap before the monsoon - April to June,
worst in May and June. May 2022, the worst recent season, was 48.4% drier than normal, and that
year burned roughly 5,840 ha in Khyber Pakhtunkhwa alone. NCOP carried VIIRS hot-spot detections,
which tell you where something is ALREADY burning, and nothing at all about where conditions are
building toward it. The FWI System is the most widely validated fire-danger system in the world
and the only one computable from fields NCOP already pulls.

WHAT MAKES IT COMPUTABLE HERE
The system needs noon temperature, relative humidity, 10 m wind and 24-hour rain. ECMWF IFS
publishes `dewpoint_temperature_2m_sfc` alongside `temperature_2m_sfc`, so relative humidity is
derivable, and 10 m wind components are there too. Nothing new has to be bought or ingested.

THE EQUATIONS ARE NOT PARAPHRASED
Every equation and coefficient below was taken from the official Natural Resources Canada
`cffdrs` R implementation (R/fine_fuel_moisture_code.r, duff_moisture_code.r, drought_code.r,
initial_spread_index.r, buildup_index.r, fire_weather_index.r), not from a textbook restatement.
That mattered more than expected: the DMC log-drying-rate coefficient in the official code is
1e-04, where the equation as commonly reproduced in the literature reads 10^-6, which would make
the Duff Moisture Code essentially immobile. Several other published forms - the Drought Code
rainfall routine and the Buildup Index branch structure - also differ in shape from the
textbook versions, and the official code's form is used here. `FFMC_COEFFICIENT` is the exact
250 * 59.5 / 101, not the rounded 147.2, which is what makes the moisture scale run to exactly
250 percent.

The implementation is checked against 48 days of reference output traceable to Van Wagner and
Pickett (1985), the published test dataset shipped with the NRCan packages (tests_fire_weather).

LATITUDE MATTERS INSIDE PAKISTAN
Both the DMC and the DC carry a day-length term, and the standard values are fitted for about
46 degrees N. Pakistan spans roughly 23.5 to 37 degrees N, which straddles a band boundary in
the official implementation, so the day length is selected per district rather than nationally:
- DMC uses the 46N table at latitude above 30 (Islamabad, Peshawar, the north) and the 20N table
  from 10 to 30 (Karachi, Hyderabad, the south).
- DC's factors apply north of 20 degrees N, which is all of Pakistan, so the standard table is
  correct countrywide here.

WHAT THIS CANNOT TELL YOU
FWI is a WEATHER index. It says the fuel is dry and the air will carry a fire; it does not say a
fire will start, and in Pakistan nearly every forest fire is human-lit, which no weather field
sees. Its moisture codes were calibrated in a mature jack pine stand in Canada, and the fuels
that actually burn here - cured grass, scrub, chir and chilgoza pine litter - are not that fuel;
cured grassland can carry fire at a Drought Code that this system would call damp. It has no
Pakistan validation at all: the best global assessment puts its discriminating power at about
0.69 by area under the ROC curve, rising to about 0.79 only where a country has calibrated it
locally. It says nothing about suppression capacity, access, or whether anyone is watching.
"""

import numpy as np

# Exactly as in the official implementation: the value that makes the FFMC moisture scale run
# from 0 to 250 percent. NOT the rounded 147.2 that older code used.
FFMC_COEFFICIENT = 250.0 * 59.5 / 101.0

# ---- day length, by latitude band (official cffdrs values) ----------------------------------
# DMC "effective day length" in hours, by month. Band comments are the official ones.
DMC_DAY_LENGTH = {
    "46N": (6.5, 7.5, 9.0, 12.8, 13.9, 13.9, 12.4, 10.9, 9.4, 8.0, 7.0, 6.0),   # latitude >= 30N
    "20N": (7.9, 8.4, 8.9, 9.5, 9.9, 10.2, 10.1, 9.7, 9.1, 8.6, 8.1, 7.8),      # 30 > lat >= 10
    "20S": (10.1, 9.6, 9.1, 8.5, 8.1, 7.8, 7.9, 8.3, 8.9, 9.4, 9.9, 10.2),      # -10 > lat >= -30
    "40S": (11.5, 10.5, 9.2, 7.9, 6.8, 6.2, 6.5, 7.4, 8.7, 10.0, 11.2, 11.8),   # -30 > lat
}
DMC_EQUATOR = 9.0            # within 10 degrees of the equator, a flat factor of 9
# DC day-length factor, by month. fl01 applies north of 20N - all of Pakistan.
DC_DAY_FACTOR = {
    "20N": (-1.6, -1.6, -1.6, 0.9, 3.8, 5.8, 6.4, 5.0, 2.4, 0.4, -1.6, -1.6),
    "20S": (6.4, 5.0, 2.4, 0.4, -1.6, -1.6, -1.6, -1.6, -1.6, 0.9, 3.8, 5.8),
}
DC_EQUATOR = 1.4             # between 20S and 20N, a flat factor of 1.4

# Standard season-start values for the three moisture codes, as the FWI System documentation and
# the NRCan packages use them. A spin-up still matters: see fire_danger.py.
START_FFMC = 85.0
START_DMC = 6.0
START_DC = 15.0


def _month_index(month):
    return np.clip(np.asarray(month, np.int64) - 1, 0, 11)


def dmc_day_length(lat, month):
    """Effective day length for the DMC, chosen per location (hours)."""
    lat = np.asarray(lat, np.float64)
    mi = _month_index(month)
    out = np.asarray(DMC_DAY_LENGTH["46N"], np.float64)[mi] * np.ones_like(lat)
    out = np.where((lat <= 30) & (lat > 10), np.asarray(DMC_DAY_LENGTH["20N"], np.float64)[mi], out)
    out = np.where((lat <= -10) & (lat > -30), np.asarray(DMC_DAY_LENGTH["20S"], np.float64)[mi], out)
    out = np.where((lat <= -30) & (lat >= -90), np.asarray(DMC_DAY_LENGTH["40S"], np.float64)[mi], out)
    out = np.where((lat <= 10) & (lat > -10), DMC_EQUATOR, out)
    return out


def dc_day_factor(lat, month):
    """Day-length factor for the DC, chosen per location."""
    lat = np.asarray(lat, np.float64)
    mi = _month_index(month)
    out = np.asarray(DC_DAY_FACTOR["20N"], np.float64)[mi] * np.ones_like(lat)
    out = np.where(lat <= -20, np.asarray(DC_DAY_FACTOR["20S"], np.float64)[mi], out)
    out = np.where((lat > -20) & (lat <= 20), DC_EQUATOR, out)
    return out


def fine_fuel_moisture_code(ffmc_prev, temp, rh, wind, rain):
    """FFMC: moisture of the fine surface litter that carries ignition. Responds within a day."""
    ffmc_prev = np.asarray(ffmc_prev, np.float64)
    temp = np.asarray(temp, np.float64)
    rh = np.clip(np.asarray(rh, np.float64), 0.0, 100.0)
    wind = np.asarray(wind, np.float64)
    rain = np.asarray(rain, np.float64)

    wmo = FFMC_COEFFICIENT * (101.0 - ffmc_prev) / (59.5 + ffmc_prev)        # Eq. 1
    wet = rain > 0.5
    ra = np.where(wet, rain - 0.5, rain)                                     # Eq. 2
    ra_safe = np.where(wet, np.maximum(ra, 1e-9), 1.0)                       # guard the 1/ra term
    soak = 42.5 * ra_safe * np.exp(-100.0 / (251.0 - wmo)) * (1.0 - np.exp(-6.93 / ra_safe))
    heavy = 0.0015 * (wmo - 150.0) ** 2 * np.sqrt(ra_safe)                   # Eqs. 3a, 3b
    wmo = np.where(wet, np.where(wmo > 150.0, wmo + heavy + soak, wmo + soak), wmo)
    wmo = np.minimum(wmo, 250.0)                                             # litter caps near 250%

    ed = (0.942 * rh ** 0.679 + 11.0 * np.exp((rh - 100.0) / 10.0)
          + 0.18 * (21.1 - temp) * (1.0 - 1.0 / np.exp(rh * 0.115)))         # Eq. 4
    ew = (0.618 * rh ** 0.753 + 10.0 * np.exp((rh - 100.0) / 10.0)
          + 0.18 * (21.1 - temp) * (1.0 - 1.0 / np.exp(rh * 0.115)))         # Eq. 5

    drying = wmo > ed
    wetting = (wmo < ed) & (wmo < ew)
    # Eqs. 6a/6b - wetting rate; Eqs. 7a/7b - drying rate. Both scaled for temperature.
    z_wet = (0.424 * (1.0 - ((100.0 - rh) / 100.0) ** 1.7)
             + 0.0694 * np.sqrt(wind) * (1.0 - ((100.0 - rh) / 100.0) ** 8))
    z_dry = (0.424 * (1.0 - (rh / 100.0) ** 1.7)
             + 0.0694 * np.sqrt(wind) * (1.0 - (rh / 100.0) ** 8))
    x_wet = z_wet * 0.581 * np.exp(0.0365 * temp)
    x_dry = z_dry * 0.581 * np.exp(0.0365 * temp)
    wm = np.where(wetting, ew - (ew - wmo) / (10.0 ** x_wet), wmo)           # Eq. 9
    wm = np.where(drying, ed + (wmo - ed) / (10.0 ** x_dry), wm)             # Eq. 8

    ffmc = 59.5 * (250.0 - wm) / (FFMC_COEFFICIENT + wm)                     # Eq. 10
    return np.clip(ffmc, 0.0, 101.0)


def duff_moisture_code(dmc_prev, temp, rh, rain, lat, month):
    """DMC: moisture of loosely compacted organic material a few centimetres down. Weeks-long memory."""
    dmc_prev = np.asarray(dmc_prev, np.float64)
    temp = np.maximum(np.asarray(temp, np.float64), -1.1)                    # constrain low end
    rh = np.clip(np.asarray(rh, np.float64), 0.0, 100.0)
    rain = np.asarray(rain, np.float64)
    ell = dmc_day_length(lat, month)
    # Eq. 16 - the log drying rate. The official implementation uses 1e-04 here, NOT the 10^-6
    # that the equation as commonly reproduced shows; with 10^-6 the DMC barely moves at all.
    rk = 1.894 * (temp + 1.1) * (100.0 - rh) * ell * 1e-04

    heavy = rain > 1.5
    rw = 0.92 * rain - 1.27                                                  # Eq. 11 - net rain
    wmi = 20.0 + 280.0 / np.exp(0.023 * dmc_prev)                            # altered Eq. 12
    b = np.where(dmc_prev <= 33.0, 100.0 / (0.5 + 0.3 * dmc_prev),
                 np.where(dmc_prev <= 65.0, 14.0 - 1.3 * np.log(np.maximum(dmc_prev, 1e-9)),
                          6.2 * np.log(np.maximum(dmc_prev, 1e-9)) - 17.2))  # Eqs. 13a/b/c
    wmr = wmi + 1000.0 * rw / (48.77 + b * rw)                               # Eq. 14
    pr_wet = 43.43 * (5.6348 - np.log(np.maximum(wmr - 20.0, 1e-9)))         # altered Eq. 15
    pr = np.where(heavy, pr_wet, dmc_prev)
    pr = np.maximum(pr, 0.0)
    return np.maximum(pr + rk, 0.0)


def drought_code(dc_prev, temp, rain, lat, month):
    """DC: moisture of deep, compact organic layers. Season-long memory, about a 52-day time constant."""
    dc_prev = np.asarray(dc_prev, np.float64)
    temp = np.maximum(np.asarray(temp, np.float64), -2.8)                    # constrain low end
    rain = np.asarray(rain, np.float64)
    fl = dc_day_factor(lat, month)
    pe = np.maximum((0.36 * (temp + 2.8) + fl) / 2.0, 0.0)                   # Eq. 22, capped at 0

    rw = 0.83 * rain - 1.27                                                  # Eq. 18 - effective rain
    smi = 800.0 * np.exp(-dc_prev / 400.0)                                   # Eq. 19
    dr0 = dc_prev - 400.0 * np.log(1.0 + 3.937 * rw / smi)                   # altered Eq. 21
    dr0 = np.maximum(dr0, 0.0)
    dr = np.where(rain > 2.8, dr0, dc_prev)
    return np.maximum(dr + pe, 0.0)


def initial_spread_index(ffmc, wind):
    """ISI: how fast a fire would spread, from fine fuel moisture and wind."""
    ffmc = np.asarray(ffmc, np.float64)
    wind = np.asarray(wind, np.float64)
    fm = FFMC_COEFFICIENT * (101.0 - ffmc) / (59.5 + ffmc)                   # Eq. 10
    fw = np.exp(0.05039 * wind)                                              # Eq. 24 - wind effect
    ff = 91.9 * np.exp(-0.1386 * fm) * (1.0 + fm ** 5.31 / 49_300_000.0)     # Eq. 25
    return 0.208 * fw * ff                                                   # Eq. 26


def buildup_index(dmc, dc):
    """BUI: total fuel available to a fire, from the two deeper moisture codes."""
    dmc = np.asarray(dmc, np.float64)
    dc = np.asarray(dc, np.float64)
    denom = dmc + 0.4 * dc
    bui1 = np.where((dmc == 0) & (dc == 0), 0.0,
                    0.8 * dc * dmc / np.where(denom == 0, 1.0, denom))       # Eq. 27a
    p = np.where(dmc == 0, 0.0, (dmc - bui1) / np.where(dmc == 0, 1.0, dmc))
    cc = 0.92 + (0.0114 * dmc) ** 1.7
    bui0 = np.maximum(dmc - cc * p, 0.0)                                     # Eq. 27b
    return np.where(bui1 < dmc, bui0, bui1)


def fire_weather_index(isi, bui):
    """FWI: the headline number - spread rate and available fuel combined."""
    isi = np.asarray(isi, np.float64)
    bui = np.asarray(bui, np.float64)
    bb = np.where(bui > 80.0,
                  0.1 * isi * (1000.0 / (25.0 + 108.64 / np.exp(0.023 * bui))),   # Eq. 28a
                  0.1 * isi * (0.626 * bui ** 0.809 + 2.0))                       # Eq. 28b
    # np.where evaluates BOTH branches, so the exponential branch has to stay defined even where
    # it is discarded: for bb <= 1 the log goes negative and a negative base to a fractional
    # power is a NaN that would propagate out of the discarded side as a warning.
    lg = np.maximum(0.434 * np.log(np.maximum(bb, 1e-9)), 0.0)
    return np.where(bb <= 1.0, bb, np.exp(2.72 * lg ** 0.647))               # Eqs. 30a/b


def daily_severity_rating(fwi_value):
    """DSR: FWI weighted so that the difference between a bad day and a very bad day shows."""
    return 0.0272 * np.asarray(fwi_value, np.float64) ** 1.77


def step(prev, temp, rh, wind, rain, lat, month):
    """Advance one day. `prev` is a dict of ffmc/dmc/dc; returns every component for the day.

    The three moisture codes are STATEFUL - each day's value depends on yesterday's - which is
    why fire danger cannot be computed from a single forecast day in isolation. See fire_danger.py
    for the spin-up that gives these codes a believable starting point.
    """
    ffmc = fine_fuel_moisture_code(prev["ffmc"], temp, rh, wind, rain)
    dmc = duff_moisture_code(prev["dmc"], temp, rh, rain, lat, month)
    dc = drought_code(prev["dc"], temp, rain, lat, month)
    isi = initial_spread_index(ffmc, wind)
    bui = buildup_index(dmc, dc)
    fwi = fire_weather_index(isi, bui)
    return {"ffmc": ffmc, "dmc": dmc, "dc": dc, "isi": isi, "bui": bui,
            "fwi": fwi, "dsr": daily_severity_rating(fwi)}


# ---- danger classes --------------------------------------------------------------------------
# FWI is a bare number; a class turns it into something a room can act on. Canada's own class
# edges are NOT used here, and that is deliberate: they were set for boreal forest, and a review
# of fire-danger thresholds across 18 global environmental zones found the FWI value marking a
# given danger level varies enormously by zone, with hot, dry zones reaching a given level only
# at much higher FWI than cool, wet ones. Applying Canadian edges to Pakistan would put the
# country near the top of the scale most of the fire season and tell nobody anything.
#
# The EFFIS (Copernicus European Forest Fire Information System) classes are used instead. They
# are the most widely applied FWI classes outside Canada, they were set over a Mediterranean
# fire-climate much closer to Pakistan's than Canada's, and they are published and stable. The
# breakpoints are 5.2, 11.2, 21.3, 38 and 50, with a seventh "very extreme" class above 70 added
# in June 2021.
#
# They remain UNCALIBRATED FOR PAKISTAN, which is the honest statement until the VIIRS validation
# described in fire_danger.py has been run over a real Pakistani fire season.
EFFIS_CLASSES = ((5.2, "very low"), (11.2, "low"), (21.3, "moderate"),
                 (38.0, "high"), (50.0, "very high"), (70.0, "extreme"))
EFFIS_TOP = "very extreme"
# EFFIS class -> NCOP's 0-4 ladder. EFFIS has seven classes and the board has five rungs, so the
# two quietest classes carry no level at all and the two most extreme both reach Severe.
EFFIS_LEVEL = {"very low": 0, "low": 0, "moderate": 1, "high": 2,
               "very high": 3, "extreme": 4, "very extreme": 4}


def danger_class(fwi_value):
    """EFFIS fire-danger class name for an FWI value."""
    v = float(fwi_value)
    for edge, name in EFFIS_CLASSES:
        if v < edge:
            return name
    return EFFIS_TOP


def danger_level(fwi_value):
    """NCOP 0-4 level for an FWI value, via the EFFIS class."""
    return EFFIS_LEVEL[danger_class(fwi_value)]


def danger_levels(fwi_array):
    """Vectorised danger_level: 0-4 per element, with NaN mapping to -1 (no data)."""
    v = np.asarray(fwi_array, np.float64)
    edges = np.array([c[0] for c in EFFIS_CLASSES], np.float64)
    names = [c[1] for c in EFFIS_CLASSES] + [EFFIS_TOP]
    idx = np.searchsorted(edges, v, side="right")
    lvl = np.array([EFFIS_LEVEL[n] for n in names], np.int16)[np.clip(idx, 0, len(names) - 1)]
    return np.where(np.isfinite(v), lvl, -1).astype(np.int16)
