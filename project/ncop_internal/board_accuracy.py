"""How accurate the Decision Board actually is, measured rather than asserted.

WHY THIS EXISTS
---------------
Every other tab says what the board thinks. This one says how often it has been right, and
- just as important - names every lane where nobody has checked. An early-warning system
that cannot state its own error rate is asking to be trusted on faith.

Three kinds of entry appear here and they are never mixed up:
  MEASURED    NCOP ran the check itself. The numbers below are reproducible; the method and
              the sample are stated so they can be argued with.
  PUBLISHED   Someone else measured the underlying product, in the literature, but NOT as
              NCOP uses it. Useful, weaker.
  NOT CHECKED An honest blank. No skill figure exists for this lane. Saying so is the point.

THE VERIFICATION, AND WHY IT IS SHAPED THIS WAY
-----------------------------------------------
Archived ECMWF IFS runs were scored against ERA5-Land reanalysis over Pakistan, at the IFS
native 0.25 deg, on NCOP'S OWN LEVEL BANDS - not on the model's raw numbers, because what
the room acts on is the band. Earth Engine holds 1,936 IFS runs back to 12 Nov 2024, which
is what makes this possible at all; the board's own history keeps only seven days of worst
levels per district and cannot verify anything.

Method follows standard practice:
  Wilks (2019), Statistical Methods in the Atmospheric Sciences, 4th ed., ch. 9
  Jolliffe & Stephenson (2012), Forecast Verification: A Practitioner's Guide, 2nd ed.
A continuous part (bias, mean absolute error, correlation) and a categorical part: the 2x2
table at "anything above Normal", giving probability of detection, false-alarm ratio,
critical success index and the Peirce skill score.

THE BASE RATE IS REPORTED WITH EVERY HIT RATE, AND THAT IS NOT DECORATION.
A first attempt verified rain over late November and scored 99.97% "correct band". It was
worthless: Pakistan was dry, nothing above Normal occurred anywhere, and a forecast of
"nothing" everywhere scores almost perfectly while having no skill at all. Rain is therefore
verified over MONSOON runs and cold over WINTER runs, where the event actually happens, and
the base rate sits next to the hit rate so it can never be quoted alone.

WHAT THE RESULT ACTUALLY SAYS
-----------------------------
Cold is strong and rain is middling, and the board should be read accordingly:
  COLD  correlation 0.96-0.97, flat all the way to day 7; detects 89-92% of cell-days that
        reach Watch or worse, with a false-alarm ratio of only 4-10%. But it runs WARM by
        +0.26 to +0.76 deg C, so it will slightly UNDER-call frost - the error is in the
        dangerous direction and is stated on the tab.
  RAIN  correlation falls 0.64 -> 0.47 by day 5; it catches about 52-60% of cell-days that
        reach Watch or worse, and between 42% and 62% of its rain alerts do not verify. Half
        the rain warnings being wrong is the single most important number on this page.

UNITS NOTE, MEASURED NOT ASSUMED. IFS min_2m_temperature in this Earth Engine collection is
ALREADY deg C (Pakistan mean 8.78 on 20 Nov 2026) while ERA5-Land temperature_2m is Kelvin
(280.04 K the same day). Converting the wrong side produced a -272 deg C bias on the first
run. district_reports gets this right and says so at the point of use.
"""


# These sections are assembled from other modules and must never cost a board build, so both
# swallow their exceptions. They log first: a section that vanishes silently is one nobody fixes.
import logging

log = logging.getLogger(__name__)

VERSION = "board-accuracy-1"

# Re-run with scratch script verify2.py (see MEASURED_HOW). These are baked in deliberately:
# the verification costs about 130 s of Earth Engine time over 24 archived runs and must not
# be recomputed on every board build.
MEASURED_ON = "2026-12-09"
MEASURED_HOW = (
    "Archived ECMWF IFS runs scored against ERA5-Land hourly reanalysis over Pakistan "
    "(60.8-77.9 E, 23.6-37.1 N) at 0.25 deg, on the board's own level bands. 12 runs per variable, "
    "7 lead days each, 00Z runs only."
)
TRUTH_NOTE = (
    "ERA5-Land is a reanalysis, not a rain gauge. It is the standard reference for verifying "
    "forecasts over a country with thin observations, and it is what Pakistan has - but it is "
    "itself a model fed with observations, so it carries its own error, largest for rain over "
    "mountains. These figures are forecast-versus-reanalysis, not forecast-versus-truth."
)
GRID_NOTE = (
    "Scored on the forecast grid over the whole country, not per district. A district's level "
    "is the highest band covering at least 10% of it, and the figures on this page are the skill "
    "of the FIELD those levels are built from, not of the levels themselves. That further step "
    "has now been measured separately - see the area-rule section below - and it is not free: "
    "after the 10% rule rain's false-alarm ratio is 0.665, against 0.418-0.621 on the grid."
)
# Asked for by the evidence, not by a stakeholder: detection, false alarms and lead time are
# three readings of ONE decision threshold, so they cannot be improved independently. Rain's
# false-alarm rate is the figure most likely to be challenged - TESTS calls it "the single most
# important number on this page" - so the price of lowering it is recorded here BEFORE the
# request arrives, rather than being discovered after a threshold has been moved.
TRADEOFF_NOTE = (
    "Detection, false alarms and lead time move together. They are three readings of one "
    "decision threshold, so tightening that threshold to raise fewer false alarms also raises "
    "fewer alerts in total, and raises them later. The clearest published measurement of the "
    "trade is US tornado warnings, which held a false-alarm ratio near 0.75 in every year from "
    "2008 to 2025: the effort that lowered that ratio after 2011 lowered the probability of "
    "detection and the warning lead time with it. So a request for fewer false rain alerts is a "
    "request to catch fewer wet days, and to catch them later. It can be granted - but it is a "
    "choice about which error to prefer, not a repair, and it should be priced that way. None of "
    "the three numbers carries meaning without the base rate beside it: a rare event flatters a "
    "hit rate and punishes a false-alarm ratio however good or bad the forecast underneath is."
)

# lead day -> measured scores. r/bias/mae continuous; base is how often the event actually
# happened, and every rate below it is meaningless without it.
RAIN_SKILL = [
    {"lead": 1, "r": 0.645, "bias": -0.24, "mae": 1.90, "exact": 0.921, "within1": 0.991, "base": 0.075, "pod": 0.566, "far": 0.418, "csi": 0.402, "pss": 0.533},
    {"lead": 2, "r": 0.624, "bias": 0.00, "mae": 1.80, "exact": 0.926, "within1": 0.992, "base": 0.057, "pod": 0.580, "far": 0.528, "csi": 0.352, "pss": 0.541},
    {"lead": 3, "r": 0.587, "bias": 0.37, "mae": 1.75, "exact": 0.927, "within1": 0.992, "base": 0.047, "pod": 0.585, "far": 0.613, "csi": 0.304, "pss": 0.539},
    {"lead": 4, "r": 0.515, "bias": 0.43, "mae": 2.42, "exact": 0.908, "within1": 0.981, "base": 0.063, "pod": 0.595, "far": 0.567, "csi": 0.335, "pss": 0.543},
    {"lead": 5, "r": 0.471, "bias": 0.41, "mae": 2.61, "exact": 0.894, "within1": 0.978, "base": 0.069, "pod": 0.526, "far": 0.621, "csi": 0.283, "pss": 0.462},
    {"lead": 6, "r": 0.484, "bias": 0.31, "mae": 2.44, "exact": 0.898, "within1": 0.983, "base": 0.075, "pod": 0.519, "far": 0.570, "csi": 0.308, "pss": 0.463},
    {"lead": 7, "r": 0.554, "bias": -0.01, "mae": 2.84, "exact": 0.886, "within1": 0.978, "base": 0.093, "pod": 0.541, "far": 0.490, "csi": 0.356, "pss": 0.487},
]
COLD_SKILL = [
    {"lead": 1, "r": 0.968, "bias": 0.76, "mae": 1.98, "exact": 0.828, "within1": 0.967, "base": 0.458, "pod": 0.904, "far": 0.037, "csi": 0.874, "pss": 0.875},
    {"lead": 2, "r": 0.968, "bias": 0.71, "mae": 2.04, "exact": 0.832, "within1": 0.969, "base": 0.452, "pod": 0.923, "far": 0.041, "csi": 0.887, "pss": 0.890},
    {"lead": 3, "r": 0.967, "bias": 0.66, "mae": 2.10, "exact": 0.830, "within1": 0.967, "base": 0.459, "pod": 0.921, "far": 0.036, "csi": 0.890, "pss": 0.892},
    {"lead": 4, "r": 0.965, "bias": 0.45, "mae": 2.11, "exact": 0.811, "within1": 0.965, "base": 0.451, "pod": 0.917, "far": 0.073, "csi": 0.855, "pss": 0.858},
    {"lead": 5, "r": 0.964, "bias": 0.26, "mae": 2.04, "exact": 0.808, "within1": 0.965, "base": 0.443, "pod": 0.914, "far": 0.079, "csi": 0.848, "pss": 0.852},
    {"lead": 6, "r": 0.961, "bias": 0.45, "mae": 2.27, "exact": 0.782, "within1": 0.951, "base": 0.444, "pod": 0.889, "far": 0.091, "csi": 0.816, "pss": 0.818},
    {"lead": 7, "r": 0.960, "bias": 0.26, "mae": 2.20, "exact": 0.803, "within1": 0.958, "base": 0.427, "pod": 0.916, "far": 0.098, "csi": 0.833, "pss": 0.841},
]

TESTS = [
    {"name": "Daily rain, ECMWF IFS", "unit": "mm", "hazard": "rain", "skill": RAIN_SKILL,
     "sample": "12 monsoon runs, 5 July 2025 to 25 August 2026",
     "event": "the cell reaches Watch (10 mm) or worse",
     "verdict": "Middling. It finds a little over half of the wet cell-days and cries wolf on "
                "roughly half of its alerts. Treat a rain Watch as a reason to look, not as a "
                "fact, and lean on the observed station rain for today.",
     "worst": "Between 42% and 62% of rain alerts did not verify. That is the single most "
              "important number on this page."},
    {"name": "Lowest temperature of the day, ECMWF IFS", "unit": "°C", "hazard": "cold", "skill": COLD_SKILL,
     "sample": "12 winter runs, 15 December 2024 to 28 November 2026",
     "event": "the cell reaches Watch (4 °C or below) or worse",
     "verdict": "Strong, and strong all week: the correlation barely moves between day 1 and "
                "day 7, it finds about nine in ten cold cell-days, and fewer than one alert in "
                "ten is spurious.",
     "worst": "It runs WARM by +0.26 to +0.76 °C, so it will under-call frost rather than "
              "over-call it. The error points the dangerous way, and a forecast of +1 °C has "
              "to be read as possibly freezing."},
]

# Every lane the board can raise, and what is actually known about its accuracy.
# status: "measured" | "published" | "not-checked"
LANES = [
    {"h": "rain", "status": "measured",
     "on": "ECMWF IFS daily total, cross-checked against GEFS, GDPS, PMD WRF, Meteoblue and ECMWF AIFS",
     "says": "POD 0.52-0.60, FAR 0.42-0.62 over 12 monsoon runs (see the table above)",
     "gap": "Verified against reanalysis, not against PMD's own gauges. Of the five cross-check "
            "models only AIFS has been scored as a second opinion: an ECMWF rain level verified 65% "
            "of the time where AIFS agreed and 30% where it was quiet (24 monsoon runs, GPM IMERG). "
            "The other four change CONFIDENCE but have not been scored themselves."},
    {"h": "cold", "status": "measured",
     "on": "ECMWF IFS lowest temperature of the day",
     "says": "r 0.96-0.97 to day 7, POD 0.89-0.92, FAR 0.04-0.10; warm bias +0.26 to +0.76 °C",
     "gap": "A 25 km grid cannot see a frost hollow. The bands are published freeze classes "
            "(NWS/WRCC, IMD) but have never been checked against Pakistani crop damage."},
    {"h": "air", "status": "measured",
     "on": "US EPA AQI from station PM2.5, with a station-corrected CAMS forecast",
     "says": "The PM2.5 city forecast got the right AQI category on 61-71% of 2,446 city-days "
             "in its own backtest, days 1-4",
     "gap": "Only PM2.5 is measured at the ground in Pakistan. Ozone, NO2, SO2, CO and PM10 "
            "come from the CAMS model with NO local station to check them against, which is "
            "why they are given low confidence and labelled as model-only."},
    {"h": "fire", "status": "measured",
     "on": "Canadian Fire Weather Index from IFS, graded against each cell's own ERA5-Land record",
     "says": "Scored 0.79 against MODIS fire detections over districts with real tree cover",
     "gap": "Fire WEATHER, never ignition: almost every forest fire in Pakistan is human-lit, "
            "and the index cannot know that."},
    {"h": "snow", "status": "published",
     "on": "ECMWF IFS daily snowfall",
     "says": "Not measured. GDPS was tested as a second opinion and REJECTED: r of only "
             "0.15-0.40 against ECMWF with a 1.5-3.2x scale mismatch.",
     "gap": "Snow depth is not published in the Earth Engine IFS copy at all, so lying snow is "
            "read from MODIS instead of forecast. Not verified."},
    {"h": "heat", "status": "published",
     "on": "NOAA heat index computed from IFS temperature and dewpoint, with the wet-bulb "
           "temperature from the same two fields as a second reading",
     "says": "Both regressions are published and widely used; the board has not scored its "
             "own heat levels against Pakistani observations, and has not scored the wet bulb "
             "either.",
     "gap": "The heat index assumes shade and light wind, and in direct sun understates the load "
            "by up to 8 degC. The wet bulb now answers the humidity question the heat index "
            "could not - it is the quantity the South Asian mortality literature is built on - "
            "but it brings its own two gaps, both pointing the dangerous way: in dry heat the "
            "measured human limit is LOWER than the 31-35 degC band the board prints, so the "
            "band under-warns in Sindh and Balochistan; and the formula is fitted only to "
            "50 degC of air temperature, which Pakistan exceeds, so in the worst heat the value "
            "is an extrapolation. Neither number is a threshold approved by PMD or the health "
            "departments."},
    {"h": "wind", "status": "not-checked",
     "on": "ECMWF IFS strongest gust of the day",
     "says": "No verification has been run.",
     "gap": "Gusts are the hardest common field to forecast and the most smoothed by a 25 km "
            "grid. Unscored."},
    {"h": "storm", "status": "not-checked",
     "on": "IFS CAPE with at least 10 mm of rain the same day; observed lightning",
     "says": "No verification. The lane is deliberately capped below Severe.",
     "gap": "What makes a storm damaging is deep-layer wind shear, which the board does not carry, "
            "so the worst case cannot be told from the ordinary one."},
    {"h": "fog", "status": "measured",
     "on": "Station visibility; the Fog Stability Index behind a 94% humidity gate",
     "says": "The index ALONE flagged 138 of 141 districts on 7 December 2026, which is why the "
             "saturation gate was added before it may speak.",
     "gap": "The gate was fixed from one day's measurement, not a season's. Station visibility "
            "is trustworthy but sparse; between stations the board is guessing. And the index "
            "models fog as a purely meteorological event: it carries no term for particulate "
            "pollution, which is measured over the Indo-Gangetic Plain to make fog form "
            "earlier and clear later. The fog card now PRINTS the air lane's reading beside "
            "the level for that reason, but nothing in the level itself accounts for it, "
            "because the effect has never been quantified for Pakistan."},
    {"h": "landslide", "status": "published",
     "on": "Board rain-threshold rule; NASA LHASA-2 as a second opinion",
     "says": "LHASA-2 is published but has NO validation for Pakistan, which is why it is held "
             "to Advisory at most and given low confidence.",
     "gap": "The Nepal rainfall-threshold study once cited here was removed in the 8 December "
            "2026 audit as not transferable. The rule is the board's own and unvalidated."},
    {"h": "avalanche", "status": "not-checked",
     "on": "New snow over three days on steep snowy ground",
     "says": "No verification. The European new-snow tables once cited were removed in the "
             "8 December 2026 audit as not applicable to the Karakoram.",
     "gap": "No Pakistani avalanche record exists to score against. The weakest lane on the board."},
    {"h": "flood", "status": "published",
     "on": "The National Flood Watch, which follows the Flood Forecasting Division",
     "says": "FFD bulletins are the official product; the board repeats rather than re-forecasts.",
     "gap": "Only 27% of observed historical flooding fell inside the river envelopes the board "
            "uses for exposure, so flooding away from the main rivers is under-counted."},
    {"h": "dust", "status": "published",
     "on": "The dust component of CAMS global composition forecasts, as a daily mean per district",
     "says": "CAMS is an operational, peer-reviewed assimilation system and the band edges are "
             "WHO's own PM10 24-hour guideline and first interim target. The choice of an "
             "absolute band over a local percentile was measured: percentile bands flagged 63 to "
             "73 of 163 districts whatever the weather was doing, and were rejected for that.",
     "gap": "Nothing in Pakistan measures dust to check it against - the PM10 stations are in "
            "cities, far from the Sistan corridor where the dust is. The WHO figures are for PM10 "
            "as a whole and are applied here to the dust part of it. At 45 km one centroid speaks "
            "for a whole district. And in western Balochistan dust is chronic: Washuk exceeded the "
            "guideline on 78 of 92 days, so the lane is a standing condition there, not an event."},
    {"h": "quake", "status": "published",
     "on": "The Allen, Wald & Worden (2012) intensity model, on USGS magnitude, depth and epicentre",
     "says": "A peer-reviewed intensity equation applied as published; its own standard deviation "
             "is 0.82 to 1.19 MMI units, which is most of a whole degree. The band cut points were "
             "checked against the 2005 Kashmir and 2013 Awaran earthquakes and reproduce which "
             "districts were worst hit; no skill score has been computed for Pakistan.",
     "gap": "No site term and a point source, so it reads low for a long rupture - 2005 Kashmir "
            "comes out at Warning, not Severe. Hindu Kush earthquakes at 150-250 km depth are "
            "outside the shallow-crust class the model was fitted for. Intensity is not damage: "
            "building stock is the missing half and the board does not hold it per district."},
    {"h": "tsunami", "status": "not-checked",
     "on": "A magnitude, depth and location screen on the USGS feed",
     "says": "Nothing is modelled and no skill figure exists, because there is nothing here to "
             "score: it reports that a tsunami-capable earthquake has happened offshore, which is "
             "a trigger to ask the warning agency.",
     "gap": "No wave, no arrival time, no run-up and no inundation. USGS states its own oceanic "
            "flag does not mean a tsunami exists, so this can raise on an event that produces "
            "none, and it is capped below Severe for that reason."},
    {"h": "glof", "status": "not-checked",
     "on": "PMD's own alert state at a glacier-lake gauge",
     "says": "Official state repeated, not modelled. No skill figure exists.",
     "gap": "One gauge speaks for one valley, and 8 districts with glacial lakes have no gauge "
            "at all. A lake can burst above a gauge that never sees it coming."},
    {"h": "drought", "status": "published",
     "on": "CHIRPS rain against normal, plus MODIS vegetation condition",
     "says": "Both inputs are peer-reviewed products; the combination rule is the board's own and "
             "unscored.",
     "gap": "CHIRPS arrives about a month late, so the lane is never current."},
    {"h": "food", "status": "published",
     "on": "The Food Security Watch, built on IPC classification",
     "says": "IPC is the international standard; the board repeats it.",
     "gap": "Thresholds were never approved locally and the hand-entered register expires."},
    {"h": "pmd", "status": "not-checked",
     "on": "PMD's own warning colours",
     "says": "An official warning repeated as issued. Scoring it is not the board's business.",
     "gap": "None applicable - but note the board does not know PMD's own hit rate either."},
    {"h": "coastal", "status": "published",
     "on": "Open-Meteo Marine wave forecast, on the WMO sea state code",
     "says": "The bands are a published international standard (WMO-No. 306, table 3700). The "
             "wave forecast itself has not been scored off Pakistan.",
     "gap": "No wave buoy off Pakistan is available to the board, so there is nothing to verify "
            "against. December readings of 0.2-1.3 m are plausible but unconfirmed."},
    {"h": "intrusion", "status": "not-checked",
     "on": "Kotri barrage outflow as a stand-in for how far salt has moved up the delta",
     "says": "No verification: this is a FLOW measurement standing in for a SALT measurement.",
     "gap": "The board has no salinity gauge in the delta, so it reports the cause and not the "
            "effect. The benchmark it is judged against is itself disputed, from 8.7 to 35 "
            "MAF a year, with the 1991 Accord fixing no figure."},
]

# Written as a function of the table rather than typed out, because a hand-counted summary
# drifts the moment a lane is added: the first version of this line claimed "nine lanes have
# never been scored" when the real figure was six.
def headline():
    c = counts()
    return (f"Two lanes have been verified end to end against reanalysis. Cold is strong and "
            f"holds its skill for a full week. Rain finds only about half of the wet days and "
            f"roughly half of its alerts do not verify. Of {len(LANES)} lanes in all, "
            f"{c['measured']} have been measured here, {c['published']} rest on published "
            f"work about the underlying product rather than on the board's use of it, and "
            f"{c['not-checked']} have never been scored at all. Avalanche and glacial lakes "
            f"are the thinnest: there is no Pakistani record to score them against.")

CITES = [
    "Wilks (2019) Statistical Methods in the Atmospheric Sciences, 4th ed., ch. 9 - the "
    "contingency table, POD, FAR, CSI and the Peirce skill score",
    "Jolliffe & Stephenson (2012) Forecast Verification: A Practitioner's Guide, 2nd ed. - "
    "why a hit rate without a base rate is not a skill score",
    "Muñoz-Sabater et al. (2021) ERA5-Land: a state-of-the-art global reanalysis dataset, "
    "Earth Syst. Sci. Data 13, 4349 - the reference field used as truth",
    "ECMWF (2024) IFS Documentation CY49R1, Part IV: Physical Processes - the forecast model",
    "Reflecting on a Decade of Formalized Tornado Emergencies (2025), arXiv:2510.25011 - a "
    "false-alarm ratio held near 0.75 from 2008 to 2025, and the cost in detection and lead "
    "time of lowering it",
]


def calibration():
    """Whether correcting the forecast against its own recent errors actually helps.

    A separate section again, and for the same reason as area_rule: this is not the skill of a
    lane but of a STEP that could be added before every lane is read. Never raises - a board build
    must not depend on it.
    """
    try:
        from . import board_calibration as bcal

        return {
            "measured_on": bcal.MEASURED_ON,
            "how": bcal.MEASURED_HOW,
            "window_days": bcal.WINDOW_DAYS,
            "min_cell_days": bcal.MIN_CELL_DAYS,
            "cold": bcal.COLD_RESULT,
            "rain": bcal.RAIN_RESULT,
            "bias_by_observed": bcal.BIAS_BY_OBSERVED,
            "decay": bcal.DECAY,
            "decay_note": bcal.DECAY_NOTE,
            "enabled": list(bcal.ENABLED),
            "verdict": bcal.VERDICT,
            "findings": bcal.FINDINGS,
        }
    except Exception:  # noqa: BLE001
        log.warning("board accuracy: calibration section unavailable", exc_info=True)
        return None


def area_rule():
    """The 10% area rule measured against a district-mean and a worst-cell rule.

    Published as its own section rather than folded into the lane table, because it is not the
    skill of a lane: it is the skill of the STEP that turns every lane's grid into a district
    level. Never raises - a board build must not depend on it.
    """
    try:
        from . import board_area_rule as ar

        return {
            "measured_on": ar.MEASURED_ON,
            "how": ar.MEASURED_HOW,
            "sample_limit": ar.SAMPLE_LIMIT,
            "what": ar.RULE_WHAT,
            "rain": ar.RAIN_RULES,
            "cold": ar.COLD_RULES,
            "sweep_shares": ar.SWEEP_SHARES,
            "sweep_csi": ar.SWEEP_CSI,
            "verdict": ar.VERDICT,
            "findings": ar.FINDINGS,
        }
    except Exception:  # noqa: BLE001
        log.warning("board accuracy: area-rule section unavailable", exc_info=True)
        return None


def report():
    """The accuracy record as the board serves it. Pure data; safe to call per build."""
    return {
        "version": VERSION, "measured_on": MEASURED_ON, "how": MEASURED_HOW,
        "truth_note": TRUTH_NOTE, "grid_note": GRID_NOTE, "tradeoff_note": TRADEOFF_NOTE,
        "headline": headline(),
        "area_rule": area_rule(),
        "calibration": calibration(),
        "tests": TESTS, "lanes": LANES, "cites": CITES}


def counts():
    """How many lanes fall in each state - used for the tab's own summary line."""
    out = {"measured": 0, "published": 0, "not-checked": 0}
    for l in LANES:
        out[l["status"]] = out.get(l["status"], 0) + 1
    return out
