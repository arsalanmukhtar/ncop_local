"""
Where every number on the Decision Board comes from, and the published work behind it.

This module is pure data: a catalogue of the datasets the board reads, the formula applied to
each, and the citation for that formula. It performs no I/O, holds no state and is built once at
import, so including it in the board costs nothing measurable - it is a dict that gets serialised
with the rest of the document.

Why it exists: an operations room is asked to act on these numbers, and "the model said so" is not
a reason anyone can defend afterwards. Every row answers four questions - what is measured, from
which dataset, by what rule, and where that rule was published - plus the one that matters most in
a crisis: what the number cannot tell you.

Rules for editing this file:
  - a row without a citation is not allowed; if NCOP invented the rule, say so in `cites` with
    "NCOP rule" and give the reasoning in `limits`;
  - `limits` is not optional and is never "none" - every dataset has a failure mode, and the room
    needs it before it relies on the number, not after;
  - when a threshold changes in code, change it here in the same commit. The tests check that the
    numbers quoted here still match the constants they describe.
"""

# ---------------------------------------------------------------- the catalogue
# Each row: what (plain words) | data (dataset and resolution) | refresh | formula | limits | cites
CATALOG = [
    {
        "group": "Forecast models",
        "note": "Rain, dense fog and fire danger are read from more than one model; the rest come "
                "from ECMWF alone, because the open feeds of the other models do not publish the "
                "fields they need. Where a second model IS read, it is read for what it is good "
                "for rather than as an extra vote: GFS supplies fog's cloud cover, which the IFS "
                "open feed does not publish at all, but is deliberately not asked about humidity, "
                "where it was measured against Pakistani stations and found dry-biased.",
        "rows": [
            {"what": "Main forecast for every weather hazard",
             "data": "ECMWF IFS open data, 0.25° (about 25 km), 00Z and 12Z runs, out to 10 days",
             "refresh": "Twice a day; NCOP waits for a run to finish publishing before using it",
             "formula": "Read per district on NCOP's 0.025° grid; a district's level is the highest band "
                        "covering at least 10% of its area",
             "limits": "A 25 km grid smooths mountains: a valley floor and the ridge above it share one "
                       "value, so local extremes are missed. A run that is still being ingested is skipped "
                       "entirely rather than used half-published.",
             "cites": ["ECMWF (2024) IFS Documentation CY49R1, Part IV: Physical Processes",
                       "ECMWF open data (CC BY 4.0), via Google Earth Engine"]},
            {"what": "Second opinion on rain",
             "data": "NOAA GEFS ensemble mean (bias-corrected), 0.25°; Environment Canada GDPS, 15 km; "
                     "PMD WRF (Pakistan model, via PMD Monitor); Meteoblue NEMSGLOBAL, read as bands "
                     "from map tiles at about 10 km",
             "refresh": "GEFS and GDPS four times a day; PMD WRF twice a day; Meteoblue once per model run",
             "formula": "Each model is read on the same rain bands as ECMWF. Each that agrees raises "
                        "confidence, each showing under 10 mm lowers it. Where ECMWF is quiet but two or "
                        "more others show Advisory or worse, the lower of their two levels is added at low "
                        "confidence rather than discarded.",
             "limits": "Agreement between models is not proof: they share observations and often share "
                       "errors, so three agreeing models can be wrong together. PMD WRF is nested inside a "
                       "global model and inherits its errors at the boundary. Meteoblue is the odd one out: "
                       "its API serves no numbers at all, only pictures, so it can report which band a "
                       "district falls in but never a district average - and it is read at about 10 km, "
                       "which smooths narrow valleys more than the band edges suggest. Measured against "
                       "ECMWF for 4 Dec 2026 it agreed exactly on 127 of 163 districts and to within one "
                       "band on 161, with every disagreement in a narrow mountain district.",
             "cites": ["Zhou et al. (2022) The Development of the NCEP Global Ensemble Forecast System "
                       "Version 12, Wea. Forecasting 37, 1069",
                       "Buizza et al. (2005) A Comparison of the ECMWF, MSC and NCEP Ensemble Systems, "
                       "Mon. Wea. Rev. 133, 1076",
                       "Skamarock et al. (2019) A Description of the Advanced Research WRF Model Version 4, "
                       "NCAR Technical Note",
                       "meteoblue AG, Maps API reference (maps-api.meteoblue.com/v1/map); variable codes "
                       "per my.meteoblue.com/dataset/codes"]},
            {"what": "Whether a forecast rain band is actually read from a number",
             "data": "Meteoblue Maps API raster tiles, zoom 4 (two tiles cover Pakistan, about 10 km a pixel)",
             "refresh": "Once per Meteoblue model run; the run's own `lastUpdate` is both the cache key "
                        "and the upstream cache-purge parameter, so a tile is bought once and then read "
                        "from disk until Meteoblue publishes a new run",
             "formula": "The colour ramp is the encoding. NCOP asks for its own thresholds as the contour "
                        "steps and paints band k as rgb(60k, 0, 0), so decoding is k = round(R / 60) - a "
                        "value NCOP defined on the way in, not a colour guessed at on the way out. Any "
                        "pixel that is not one of those exact colours, or is transparent, is discarded as "
                        "unreadable rather than assumed to be zero.",
             "limits": "This yields a band, never a number, so no district mean is ever reported from "
                       "Meteoblue. It depends on Meteoblue honouring the requested ramp; if it ever stops "
                       "doing so the pixels stop decoding and the variable reads as no coverage, which is "
                       "the intended failure. Each tile costs 200 credits against a small daily budget, so "
                       "variables are only fetched when the board has something for them to support.",
             "cites": ["meteoblue AG, Maps API reference: raster layer definition "
                       "(Code~Level~TimeResolution~Aggregation~contourSteps~step~colour...)",
                       "NCOP rule: band thresholds are taken from district_reports.RAIN, SNOW and CAPE so "
                       "Meteoblue is judged on the same ladder as every other model"]},
        ],
    },
    {
        "group": "Weather hazard thresholds",
        "note": "Each hazard keeps its own published scale; the 0-4 ladder is how those scales are lined "
                "up so districts can be compared. The ladder itself is an NCOP proposal and NDMA has not "
                "approved it.",
        "rows": [
            {"what": "Heavy rain", "data": "ECMWF total precipitation, less the part falling as snow",
             "refresh": "Twice a day",
             "formula": "Daily totals: 10-25 mm Watch · 25-50 Advisory · 50-100 Warning · 100+ Severe. "
                        "Observed PMD station rain over the last 24 h counts for today where the station "
                        "has reported within 3 hours.",
             "limits": "A daily total hides intensity: 50 mm in an hour floods a city, 50 mm over a day "
                       "often does not. NCOP has no sub-daily rain band yet.",
             "cites": ["WMO (2018) Guide to Instruments and Methods of Observation (WMO-No. 8)",
                       "PMD rainfall warning categories", "NCOP bands, not NDMA-approved"]},
            {"what": "Snow", "data": "ECMWF precipitation where the precipitation type is snow",
             "refresh": "Twice a day",
             "formula": "Water equivalent per day: 2-5 mm Watch · 5-10 Advisory · 10-20 Warning · 20+ Severe "
                        "(1 mm of water is roughly 1 cm of fresh snow).",
             "limits": "Earth Engine's IFS copy has no snowfall field, so snow is estimated as the "
                       "precipitation falling while the type is snow (half where rain and snow are mixed). "
                       "The water-to-depth ratio varies with temperature and is not modelled.",
             "cites": ["Roebber et al. (2003) Improving Snowfall Forecasting by Diagnosing Snow Density, "
                       "Wea. Forecasting 18, 264", "NCOP estimate from ECMWF precipitation type"]},
            {"what": "Heat", "data": "ECMWF 2 m temperature and dewpoint, afternoon window",
             "refresh": "Twice a day",
             "formula": "NOAA heat index from temperature and relative humidity, taking the day's peak: "
                        "27-32 °C Caution · 32-41 Extreme caution · 41-54 Danger · 54+ Extreme danger.",
             "limits": "The heat index assumes shade and light wind. In direct sun it understates the load "
                       "by up to 8 °C. It is a reference scale, not a threshold approved by PMD or the "
                       "health departments.",
             "cites": ["Rothfusz (1990) The Heat Index Equation, NWS Technical Attachment SR 90-23",
                       "Steadman (1979) The Assessment of Sultriness, J. Appl. Meteorol. 18, 861",
                       "NOAA NWS heat index chart"]},
            {"what": "Cold", "data": "ECMWF 2 m temperature, averaged over the day",
             "refresh": "Twice a day",
             "formula": "Daily mean air temperature: 5 °C or below Watch · 0 or below Advisory · -5 or "
                        "below Warning · -10 or below Severe, for the band covering at least 10% of the "
                        "district.",
             "limits": "Free air temperature, not a frost forecast for a particular field: shelter, slope "
                       "and ground cover shift it by several degrees. Cold kills mainly through housing and "
                       "fuel poverty, which this does not measure.",
             "cites": ["WMO (2015) Guidelines on the Definition and Monitoring of Extreme Weather and "
                       "Climate Events",
                       "Snyder & de Melo-Abreu (2005) Frost Protection, FAO Environment and Natural "
                       "Resources Series 10"]},
            {"what": "Strong wind", "data": "ECMWF maximum 10 m wind gust",
             "refresh": "Twice a day",
             "formula": "Strongest gust of the day: 62-89 km/h Watch (gale) · 89-118 Advisory (storm) · "
                        "118-150 Warning (cyclone force) · 150+ Severe.",
             "limits": "Gusts over complex terrain and inside cities are poorly resolved at 25 km. This "
                       "stands in for ECMWF's cyclone strike probability, whose free feed was withdrawn.",
             "cites": ["WMO (1970) The Beaufort Scale of Wind Force",
                       "Saffir-Simpson hurricane wind scale (NHC)"]},
            {"what": "Thunderstorms", "data": "ECMWF most-unstable CAPE with ECMWF rain",
             "refresh": "Twice a day",
             "formula": "The day's peak CAPE, but only where at least 10 mm of rain is forecast the same "
                        "day in the same district: 1,000-2,500 J/kg Watch · 2,500-4,000 Advisory · 4,000+ "
                        "Warning. Never Severe.",
             "limits": "CAPE is fuel, not a forecast - high CAPE with nothing to lift it gives a clear "
                       "afternoon, which is why rain has to be forecast too. What separates an ordinary "
                       "storm from a damaging one is deep-layer wind shear. NCOP can now ask about shear "
                       "(Meteoblue helicity, see the row below) but only to argue against a storm "
                       "organising, never for one, so the worst case still cannot be identified and "
                       "Severe is never raised.",
             "cites": ["Rasmussen & Blanchard (1998) A Baseline Climatology of Sounding-Derived "
                       "Supercell and Tornado Forecast Parameters, Wea. Forecasting 13, 1148",
                       "Craven & Brooks (2004) Baseline Climatology of Sounding-Derived Parameters "
                       "Associated with Deep Moist Convection, Natl. Wea. Digest 28, 13",
                       "Riemann-Campe, Fraedrich & Lunkeit (2009) Global Climatology of CAPE and CIN in "
                       "ERA-40 Reanalysis Data, Atmos. Res. 93, 534"]},
            {"what": "Whether there is wind shear to organise a thunderstorm",
             "data": "Meteoblue helicity (variable code 190, m²/s²), NEMSGLOBAL, the day's maximum",
             "refresh": "Once per Meteoblue model run, and only on days where the board already has a "
                        "thunderstorm entry - otherwise the tiles are not bought at all",
             "formula": "Where the day's peak helicity never reaches 100 m²/s², confidence in that "
                        "thunderstorm entry is cut by 15%: there was no hour with the shear to organise a "
                        "storm. A high reading is reported in the entry's note and changes nothing. The "
                        "level is never changed in either direction.",
             "limits": "This is the one place on the board where a reading is deliberately used in only "
                       "one direction, and the reason is measurable. A raster tile covers a whole day, so "
                       "the only helicity available is a daily aggregate; the 150 and 300 m²/s² figures "
                       "in the literature describe helicity at the hour a storm forms. On 4 Dec 2026 - a "
                       "day with almost no instability anywhere, 162 of 163 districts in the lowest CAPE "
                       "band - the daily maximum still put 76 districts in the 300-450 m²/s² band. So a "
                       "high value here cannot be told apart from shear at 3 a.m., while a maximum that "
                       "never reaches 100 m²/s² is genuine evidence of none. Hourly helicity would settle "
                       "it but costs about 24 times the credits.",
             "cites": ["Davies-Jones (1990) Streamwise Vorticity: The Origin of Updraft Rotation in "
                       "Supercell Storms, J. Atmos. Sci. 41, 2991",
                       "Thompson et al. (2003) Close Proximity Soundings within Supercell Environments "
                       "Obtained from the Rapid Update Cycle, Wea. Forecasting 18, 1243",
                       "NCOP rule: one-directional use, from the 4 Dec 2026 measurement quoted above"]},
            {"what": "Whether precipitation falls as snow rather than rain",
             "data": "Meteoblue snowfall amount (code 679, cm), NEMSGLOBAL, daily total",
             "refresh": "Once per Meteoblue model run, and only on days where the board already has an "
                        "ECMWF snow entry",
             "formula": "Compared against the board's own snow bands. Agreement raises confidence in the "
                        "ECMWF snow entry by 8%; almost no snow where ECMWF expects some cuts it by 15% "
                        "and says the precipitation may fall as rain. The level is never changed.",
             "limits": "This is a different question from the rain cross-check, which compares total "
                       "precipitation and so can agree exactly while disagreeing about phase. The band "
                       "edges only line up because fresh snow is about a tenth the density of water "
                       "(1 mm water equivalent ≈ 1 cm of snow); wind-packed or wet snow breaks that "
                       "assumption, which is why this can only support an ECMWF snow level and never set "
                       "one.",
             "cites": ["Judson & Doesken (2000) Density of Freshly Fallen Snow in the Central Rocky "
                       "Mountains, Bull. Amer. Meteor. Soc. 81, 1577",
                       "meteoblue AG, variable codes: 679 Snowfall Amount, default unit cm"]},
        ],
    },
    {
        "group": "Landslides and snow slides",
        "rows": [
            {"what": "Rain-triggered landslides",
             "data": "ECMWF rain over 1, 2 and 3 days, on SRTM 90 m slopes and NCOP's landslide-prone ground",
             "refresh": "Twice a day",
             "formula": "Rainfall intensity-duration thresholds: the forecast total over each window is "
                        "compared with the critical amount for that duration, and the worst ratio is taken. "
                        "Reaching the threshold gives Advisory, clearly exceeding it gives Warning.",
             "limits": "Intensity-duration curves are regional and were fitted elsewhere in the Himalaya; "
                       "Pakistan has no published curve of its own. They say nothing about which slope will "
                       "fail, only that conditions are met somewhere in that ground.",
             "cites": ["Caine (1980) The Rainfall Intensity-Duration Control of Shallow Landslides and "
                       "Debris Flows, Geogr. Ann. A 62, 23",
                       "Guzzetti et al. (2008) The Rainfall Intensity-Duration Control of Shallow "
                       "Landslides and Debris Flows: an Update, Landslides 5, 3",
                       "Dahal & Hasegawa (2008) Representative Rainfall Thresholds for Landslides in the "
                       "Nepal Himalaya, Geomorphology 100, 429"]},
            {"what": "Landslide nowcast (second opinion)",
             "data": "NASA LHASA-2, daily, global",
             "refresh": "Daily",
             "formula": "Where it agrees with NCOP's rule (50%+ probability over at least 10% of the "
                        "district) confidence rises; where it shows nothing (all under 20%) confidence "
                        "falls. On its own it gives at most Watch (50%+) or Advisory (80%+), at low "
                        "confidence.",
             "limits": "A machine-learning model with no published validation for Pakistan, which is why it "
                       "is never allowed to set a high level by itself.",
             "cites": ["Stanley et al. (2021) Data-Driven Landslide Nowcasting at the Global Scale, "
                       "Front. Earth Sci. 9, 640043",
                       "Kirschbaum & Stanley (2018) Satellite-Based Assessment of Rainfall-Triggered "
                       "Landslide Hazard for Situational Awareness, Earth's Future 6, 505"]},
            {"what": "Snow slides (avalanches)",
             "data": "ECMWF new snow over 3 days, on slopes of 25-50° above 2,500 m (SRTM 90 m)",
             "refresh": "Twice a day",
             "formula": "New snow on avalanche terrain: about 10 cm is enough in poor conditions, about "
                        "30 cm is critical. Possible gives Advisory, high chance gives Warning.",
             "limits": "Avalanche danger depends on the layering inside the snowpack, which needs snow-pit "
                       "observations Pakistan does not collect routinely. New-snow amount alone cannot see "
                       "a buried weak layer, which is what kills.",
             "cites": ["EAWS (2022) European Avalanche Danger Scale and the Bavarian Matrix",
                       "Schweizer, Jamieson & Schneebeli (2003) Snow Avalanche Formation, "
                       "Rev. Geophys. 41, 1016",
                       "NVE (Norway) regional avalanche warning criteria"]},
        ],
    },
    {
        "group": "Water: rivers, runoff and melt",
        "note": "The Flood Forecasting Division is the authority for river flooding in Pakistan. "
                "Everything here assists FFD; nothing here overrides it.",
        "rows": [
            {"what": "River flow at barrages",
             "data": "FFD barrage readings against FFD's own published flood limits",
             "refresh": "Through the flood season",
             "formula": "The reading is compared with the site's low / medium / high / very high / "
                        "exceptional flood limits. NCOP says something from 70% of the low limit upward.",
             "limits": "Outside the flood season (16 Oct - 14 Jun) these feeds are quiet by design, so an "
                       "absence of barrage signals in winter means the season is closed, not that rivers "
                       "are safe.",
             "cites": ["Pakistan Flood Forecasting Division (PMD) site flood limits",
                       "Federal Flood Commission, Annual Flood Report"]},
            {"what": "Global river outlook",
             "data": "GloFAS (Copernicus Emergency Management Service)",
             "refresh": "Daily",
             "formula": "River points above their return-period flood threshold within the forecast window "
                        "are counted and reported as a second opinion.",
             "limits": "A global model on a coarse river network; it does not know Pakistan's barrages, "
                       "canal withdrawals or embankments. NCOP's own trust in flood-wave timing is low on "
                       "the Indus in particular.",
             "cites": ["Alfieri et al. (2013) GloFAS - Global Ensemble Streamflow Forecasting and Flood "
                       "Early Warning, Hydrol. Earth Syst. Sci. 17, 1161",
                       "Harrigan et al. (2020) GloFAS-ERA5 Operational Global River Discharge "
                       "Reanalysis, Earth Syst. Sci. Data 12, 2043"]},
            {"what": "Flood Hub", "data": "Google Flood Hub gauge-level forecasts",
             "refresh": "Daily",
             "formula": "Points flagged as flooding are reported as a second opinion.",
             "limits": "Coverage in Pakistan is partial and the model is not published in full. Assists "
                       "FFD only.",
             "cites": ["Nevo et al. (2022) Flood Forecasting with Machine Learning Models in an "
                       "Operational Framework, Hydrol. Earth Syst. Sci. 26, 4013"]},
            {"what": "Water running off the ground",
             "data": "ECMWF surface runoff (H-TESSEL land-surface scheme), with forecast soil wetness "
                     "(top 7 cm) as context",
             "refresh": "Twice a day",
             "formula": "District-average runoff over 10 mm in a day is reported, over 25 mm more "
                        "strongly. Soil wetness at or above 0.35 m³/m³ is noted as ground that will shed "
                        "the next rain rather than absorb it.",
             "limits": "This is water arriving, NOT river flow: it is not routed downstream and carries no "
                       "timing. Routing is GloFAS's and FFD's job. Urban drainage is not represented at all.",
             "cites": ["Balsamo et al. (2009) A Revised Hydrology for the ECMWF Model (H-TESSEL), "
                       "J. Hydrometeorol. 10, 623",
                       "Brocca et al. (2010) Improving Runoff Prediction through the Assimilation of the "
                       "ASCAT Soil Moisture Product, J. Hydrol. 387, 24",
                       "Bogaard & Greco (2016) Landslide Hydrology: from Hydrology to Pore Pressure, "
                       "WIREs Water 3, 439"]},
            {"what": "Snowmelt into streams",
             "data": "ECMWF 2 m temperature (daily mean) over MODIS MOD10A2 snow cover, on SRTM heights",
             "refresh": "Temperature twice a day; snow cover every 8 days",
             "formula": "The degree-day approach. Each district's average temperature is carried from its "
                        "average ground height to each 500 m snow height band at the standard 6.5 °C/km "
                        "lapse rate, and the snow area below the freezing level is reported.",
             "limits": "Three stated limits. (1) It is NEVER read from the 850 hPa level: that surface sits "
                       "near 1,460 m, so over the mountains it is underground and the model extrapolates - "
                       "on 3 Dec 2026 it gave +8.8 °C over Hunza where the 2 m field gave -14.4 °C. "
                       "(2) MODIS maps the 8-day MAXIMUM extent and reads bright desert as snow, so nothing "
                       "below 1,000 m is counted and the map's age is stated in every signal. (3) NCOP "
                       "stops at 'this much snow is above freezing' - converting that to a volume needs a "
                       "degree-day factor calibrated per basin, which Pakistan has not published.",
             "cites": ["Braithwaite (1995) Positive Degree-Day Factors for Ablation on the Greenland Ice "
                       "Sheet, J. Glaciol. 41, 153",
                       "Hock (2003) Temperature Index Melt Modelling in Mountain Areas, J. Hydrol. 282, 104",
                       "Hall & Riggs (2007) Accuracy Assessment of the MODIS Snow Products, "
                       "Hydrol. Process. 21, 1534",
                       "ICAO Standard Atmosphere (Doc 7488) for the 6.5 °C/km lapse rate"]},
            {"what": "Glacial lake outbursts",
             "data": "PMD's glacier-lake station network, live from PMD's Parameters API: about 250 "
                     "stations, of which roughly 100 carry a water-level gauge, across Gilgit-Baltistan, "
                     "Chitral and Kashmir. Each station's state is PMD's own classification of its own "
                     "gauge. Read with the static glacier-lake inventory (2018-21) for which lakes sit "
                     "above a gauge.",
             "refresh": "Every 10 minutes upstream; NCOP reads on the same cadence and no faster",
             "formula": "PMD's alert state becomes a board level: Warning (PMD state 40-69) → Advisory · "
                        "Pre-alarm (70-89) → Warning · Alarm (90+) → Severe. Only the gauge elements may "
                        "raise a level - water level, discharge and the on-site alarm button. A station "
                        "silent for more than 48 hours is Inactive whatever state PMD last stamped on it, "
                        "and a reading outside what the sensor can physically measure is treated as a "
                        "sensor fault. Confidence 0.8, dropping to 0.6 on a reading over 6 hours old.",
             "limits": "A gauge sees a surge that has already begun, so it buys the hours it takes the "
                       "water to travel downstream - it is not a forecast, and it cannot say a lake is "
                       "about to burst. One gauge speaks for one valley, and a lake can burst above a "
                       "gauge that never sees it coming: on 4 Dec 2026 only about two thirds of the "
                       "water-level gauges had reported inside 48 hours, so the rest of the mountain was "
                       "unwatched. Two guards exist because PMD's raw feed trips both ways: PMD puts "
                       "alarm bands on battery voltage and air temperature as well, so without the "
                       "gauge-only rule a flat battery reads as a flood (Arkari_WLR_1 did, at 11.6 V); "
                       "and PMD passes a sensor fault through as 2147483.647, which one gauge reported "
                       "as a water level while stamped 'Warning'. The 48-hour rule exists because the "
                       "older GCOP relay of this same network returns every reading empty while 147 of "
                       "its 185 stations still carry a stale 'WARNING' label.",
             "cites": ["Veh et al. (2020) Unchanged Frequency of Moraine-Dammed Glacial Lake Outburst "
                       "Floods in the Himalaya, Nature Climate Change 10, 379",
                       "ICIMOD (2020) Glacial Lakes and GLOFs in the Hindu Kush Himalaya",
                       "Shrestha et al. (2023) Glacial Lake Outburst Flood Early Warning Systems in the "
                       "Hindu Kush Himalaya, ICIMOD",
                       "Huggel et al. (2004) An Assessment Procedure for Glacial Hazards in the Swiss "
                       "Alps, Can. Geotech. J. 41, 1068",
                       "WMO (2021) Manual on Flood Forecasting and Warning (WMO-No. 1072) on the use of "
                       "stage thresholds at a single gauge",
                       "PMD Parameters API integration guide (PMD_PARAMETERS_API.md), section 3 for the "
                       "state classification and the 48-hour Inactive rule"]},
        ],
    },
    {
        "group": "Air quality",
        "rows": [
            {"what": "Air pollution level", "data": "National Air Quality Watch (ground stations) where a "
                                                    "city falls in the district; Hawanama gridded forecast elsewhere",
             "refresh": "Hourly for stations; the gridded forecast several times a day",
             "formula": "US EPA AQI category of PM2.5: Unhealthy for sensitive groups → Watch · Unhealthy → "
                        "Advisory · Very unhealthy → Warning · Hazardous → Severe. Today uses the stations' "
                        "24-hour mean; days 1-4 use the station-corrected forecast.",
             "limits": "Only PM2.5 is measured at scale in Pakistan, so the AQI here is a PM2.5 AQI, not the "
                       "full multi-pollutant index. The gridded forecast is beta, carries low confidence and "
                       "is left out of people totals.",
             "cites": ["US EPA (2024) Technical Assistance Document for the Reporting of Daily Air Quality "
                       "(AQI), EPA-454/B-24-002",
                       "US EPA NowCast algorithm for real-time AQI",
                       "WHO (2021) Global Air Quality Guidelines"]},
            {"what": "Air pollution where neither a station nor the Pakistan forecast reaches",
             "data": "Copernicus CAMS air quality index (variable code 706), global, via Meteoblue tiles",
             "refresh": "Once per CAMS run, for the next three days",
             "formula": "The band edges are the EPA's own category boundaries, so a band lands directly on "
                        "the board's air ladder: AQI 100-150 Watch · 150-200 Advisory · 200-300 Warning · "
                        "300+ Severe. Raised only for a district and day that has no Air Quality Watch "
                        "station and no Hawanama forecast entry, at confidence 0.5 and marked beta.",
             "limits": "CAMS is a global model at roughly 40 km with no Pakistani ground stations "
                       "assimilated into it, so it is a worse estimate than either NCOP source it stands "
                       "in for - which is why it only fills gaps and never overrides them. It is a full "
                       "multi-pollutant index while the rest of the board's air levels are PM2.5 only, so "
                       "the two are not strictly the same quantity. Read as a band from a tile, so no "
                       "concentration in µg/m³ is ever reported from it.",
             "cites": ["Copernicus Atmosphere Monitoring Service (CAMS) global atmospheric composition "
                       "forecasts, ECMWF",
                       "Inness et al. (2019) The CAMS Reanalysis of Atmospheric Composition, Atmos. Chem. "
                       "Phys. 19, 3515",
                       "US EPA (2024) AQI technical assistance document, for the category edges"]},
        ],
    },
    {
        "group": "Official warnings",
        "note": "PMD is the legal warning authority for Pakistan. NCOP reads its warnings by two "
                "independent routes, because the relay it used to depend on has failed before.",
        "rows": [
            {"what": "PMD's own bulletins, read as CAP documents",
             "data": "meteoblue Official Weather Warnings API, feed `pk-pmd` (National Weather "
                     "Forecasting Centre, CAP 1.2)",
             "refresh": "Every 30 minutes, sampled at ten points across the provinces and regions and "
                        "deduplicated by warning id; costs no map credits",
             "formula": "CAP severity sets the level (Minor → Watch · Moderate → Advisory · Severe → "
                        "Warning · Extreme → Severe) and CAP certainty sets the confidence (Observed 0.9 · "
                        "Likely 0.8 · Possible 0.6 · Unlikely 0.35), then the board's usual lead-time decay "
                        "is applied. Districts are taken from the names PMD itself writes in the bulletin, "
                        "matched against NCOP's district list including the spellings and groupings PMD "
                        "habitually uses (Dir, Kohistan, Waziristan, Potohar, Galliyat, D.I Khan, Qila "
                        "Abdullah). The entry carries PMD's own sentence verbatim. Raised for every day "
                        "from the alert's onset to its expiry.",
             "limits": "The API returns no polygon for an alert, only prose, so a district is raised only "
                       "where PMD wrote its name - a bulletin that names no district raises nothing rather "
                       "than escalating the country. One CAP alert carries a single severity for its whole "
                       "text, so a district PMD mentions only to say the weather will be dry would still "
                       "be raised at that severity; the entry quotes PMD's sentence so a reader can see "
                       "which it is. An empty result is not all clear - PMD may have issued a warning its "
                       "CAP feed has not published yet.",
             "cites": ["OASIS (2010) Common Alerting Protocol Version 1.2, section 3.2.1 for severity, "
                       "urgency and certainty",
                       "WMO Register of Alerting Authorities, entry for Pakistan Meteorological Department",
                       "meteoblue AG, Official Weather Warnings API (warnings-api.meteoblue.com)",
                       "NCOP rule: district attribution by the names PMD writes, with no polygon available"]},
            {"what": "How much observed imagery there is to look back at",
             "data": "Meteoblue tile history for `precipitation_global` (its radar and satellite "
                     "precipitation composite) and `satellite_global` (infrared cloud tops), 15-minute "
                     "frames over 14 days. These back the sidebar's Precipitation Radar item",
             "refresh": "Every 30 minutes; listing the frames returns MB-Credits-Accounted: 0, so it is free",
             "formula": "The frame list is read and reported as a count, a span and how far behind the "
                        "newest frame is. Nothing more.",
             "limits": "No district value is read from these at all, and that is deliberate: unlike the "
                       "forecast tiles, these carry Meteoblue's own fixed palette, which NCOP did not "
                       "choose, so decoding them into rain rates would be guesswork. They are an "
                       "observed-data availability check and a frame list for the map's animation - which "
                       "also saves calls, because the animation no longer asks for frames that do not "
                       "exist. The newest frame is typically several hours behind real time, which is "
                       "what made the guessing wrong in the first place. Note that the sidebar's other "
                       "two observed layers are NOT Meteoblue despite sitting beside these: DWD Satellite "
                       "Infrared comes from DWD's own WMS and IMERG Precipitation Rate from NASA "
                       "Earthdata, both free and neither metered.",
             "cites": ["meteoblue AG, Time API: /v1/time/history/{tileset}, which reports "
                       "MB-Credits-Accounted: 0",
                       "Deutscher Wetterdienst, GeoServer WMS (maps.dwd.de), for the separate satellite "
                       "infrared layer",
                       "Huffman et al. (2020) Integrated Multi-satellite Retrievals for GPM (IMERG), in "
                       "Satellite Precipitation Measurement, Springer - for NASA's own IMERG layer, served "
                       "to NCOP through Earthdata GIBS rather than Meteoblue"]},
        ],
    },
    {
        "group": "Slow-changing context",
        "note": "Background lanes: shown in every district card but not used to rank districts unless "
                "switched on, because they change over months and would otherwise dominate the ranking.",
        "rows": [
            {"what": "Drought", "data": "CHIRPS v3 rainfall over 90 days; MODIS vegetation condition index",
             "refresh": "Rainfall every 5 days; vegetation every 16 days",
             "formula": "Rain as a share of normal: under 75% alone → Watch · with vegetation stress "
                        "(VCI under 0.35) → Advisory · rain under 50% and VCI under 0.2 → Warning. Never "
                        "Severe, which needs an official declaration.",
             "limits": "Rain against normal is not drought: irrigated districts can be far below normal "
                       "rainfall and suffer nothing, while rainfed districts suffer earlier than this shows.",
             "cites": ["Funk et al. (2015) The Climate Hazards Infrared Precipitation with Stations, "
                       "Scientific Data 2, 150066",
                       "McKee, Doesken & Kleist (1993) The Relationship of Drought Frequency and Duration "
                       "to Time Scales, 8th Conf. on Applied Climatology",
                       "Kogan (1995) Application of Vegetation Index and Brightness Temperature for "
                       "Drought Detection, Adv. Space Res. 15, 91"]},
            {"what": "Food insecurity", "data": "NCOP Food Security Watch",
             "refresh": "As the register is updated",
             "formula": "Watch → Watch · Warning → Warning · Alert → Severe.",
             "limits": "Built on a hand-entered register whose entries expire; its early-warning "
                       "thresholds are an NCOP proposal and have not been approved.",
             "cites": ["IPC Global Partners (2021) Integrated Food Security Phase Classification "
                       "Technical Manual Version 3.1", "NCOP Food Security Watch (thresholds unapproved)"]},
        ],
    },
    {
        "group": "Who and what is exposed",
        "rows": [
            {"what": "People in the affected area",
             "data": "Gridded population, aggregated to NCOP's 0.025° district grid",
             "refresh": "With the exposure rebuild",
             "formula": "Population in the pixels at or above the hazard's exposure level, not the whole "
                        "district - so a level covering a fifth of a district counts a fifth of its people, "
                        "where they actually are.",
             "limits": "Gridded population is modelled from census totals and satellite settlement maps; it "
                       "is good at where people are, weaker on how many. Daytime and nighttime populations "
                       "differ and only one figure exists.",
             "cites": ["Lloyd et al. (2019) Global Spatio-Temporally Harmonised Datasets for Producing "
                       "High-Resolution Gridded Population Distribution Datasets, Big Earth Data 3, 108",
                       "CIESIN (2018) Gridded Population of the World, Version 4"]},
            {"what": "Built-up area",
             "data": "JRC Global Human Settlement Layer, GHS-BUILT-S 2023A, 100 m",
             "refresh": "Monthly rebuild",
             "formula": "Square kilometres of building surface inside the affected pixels.",
             "limits": "This is built-up AREA, never a building count. Google Open Buildings would give "
                       "counts but cannot be aggregated nationally within Earth Engine's memory limits "
                       "(tested: one 1° box alone holds 3.1 million buildings), so no count is published.",
             "cites": ["Pesaresi & Politis (2023) GHS-BUILT-S R2023A, European Commission JRC",
                       "Sirko et al. (2021) Continental-Scale Building Detection from High-Resolution "
                       "Satellite Imagery, arXiv:2107.12283"]},
            {"what": "Roads, unpaved roads and bridges",
             "data": "OpenStreetMap Pakistan extract (Geofabrik), rebuilt monthly",
             "refresh": "Monthly (manage.py build_osm_roads)",
             "formula": "Every vehicle road is sampled every 250 m and its length added to the district "
                        "pixel it falls in, so a road crossing several pixels is shared between them.",
             "limits": "Only about 10% of Pakistan's OSM road ways carry a surface tag, so 'unpaved' is a "
                       "FLOOR - roads known to be unpaved - and the true unpaved length is several times "
                       "larger. Every build prints the tagging coverage it saw.",
             "cites": ["OpenStreetMap contributors (ODbL)",
                       "Barrington-Leigh & Millard-Ball (2017) The World's User-Generated Road Map is More "
                       "Than 80% Complete, PLoS ONE 12, e0180698"]},
            {"what": "Roads affected by weather",
             "data": "NCOP road network with SRTM heights, against the snow, rain and ice forecasts",
             "refresh": "Twice a day",
             "formula": "Each road is sampled along its length; stretches are reported with their names "
                        "and highest point, with snow at the blocking band, landslide ground past its "
                        "rainfall threshold, and freezing rain marked separately.",
             "limits": "A road is judged by the weather over it, not by whether it has been cleared. Snow "
                       "clearance, gates and closures by the authorities are not in this data.",
             "cites": ["NCOP rule on SRTM terrain and ECMWF bands",
                       "ECMWF precipitation type for ice (NWS ice-storm criteria)"]},
        ],
    },
    {
        "group": "District risk profile (MHVRA)",
        "rows": [
            {"what": "Static risk index for every district",
             "data": "INFORM Subnational method over NCOP's hazard, vulnerability and coping-capacity layers",
             "refresh": "Monthly (manage.py build_mhvra)",
             "formula": "Hazard & exposure combines river flood (people in the 1-in-100-year floodplain), "
                        "earthquake (GEM 475-year shaking), landslide (people on ground over 25°), drought "
                        "(months in severe drought since 1991, weighted to rural people) and heat (days "
                        "over 40 °C a year) as HE = 10 − Π(10 − h)^(1/n). Risk is the geometric mean of "
                        "hazard & exposure, vulnerability and lack of coping capacity; classes are fifths "
                        "of Pakistan's districts.",
             "limits": "It compares districts with each other; it is not a loss estimate and carries no "
                       "return period. Being in the top fifth means worse than most Pakistani districts, "
                       "not a probability of disaster.",
             "cites": ["INFORM (2024) INFORM Subnational Risk Index Methodology, European Commission JRC",
                       "Marin-Ferrer, Vernaccini & Poljansek (2017) INFORM Index for Risk Management "
                       "Concept and Methodology, JRC Technical Report",
                       "Pagani et al. (2020) The 2018 Version of the Global Earthquake Model, "
                       "Earthquake Spectra 36, 226"]},
        ],
    },
    {
        "group": "Dense fog",
        "note": "Fog is the hazard Pakistan acts on most often in December and January, and the only "
                "weather hazard in the board that can be checked against a direct measurement the same "
                "morning. So it is built observation-first, and the forecast rule's skill is measured "
                "rather than asserted.",
        "rows": [
            {"what": "Fog happening now",
             "data": "Visibility from PMD's own SYNOP stations (via the WMO network) and airport METAR; "
                     "57 stations were reporting visibility on 7 December 2026",
             "refresh": "METAR every 10 minutes, SYNOP hourly",
             "formula": "WMO calls visibility below 1 km fog. Levels follow the categories used across the "
                        "Indo-Gangetic plain: 1-2 km Watch, 500 m-1 km Advisory, 200-500 m Warning, under "
                        "200 m Severe. A report is only counted as fog where the air is humid enough for "
                        "condensation (at least 80% relative humidity, or the station itself reporting fog): "
                        "smoke, haze and dust cut visibility without being fog, and belong to the air "
                        "hazard. On 7 December 2026 that test set aside 31 of 57 reports - Karachi airport "
                        "reporting 1.3 km in 'mist' at 50% humidity was the city's smog, not fog.",
             "limits": "A station measures one point. Fog pools in river valleys and low ground, so a "
                       "clear reading at an airport does not mean the district is clear, and 57 stations "
                       "cannot cover 141 districts. Visibility is reported in coarse steps, so a value "
                       "near a band edge can sit either side of it. Nothing here forecasts: it is what "
                       "is being measured now.",
             "cites": ["WMO (2018) Guide to Instruments and Methods of Observation (WMO-No. 8), "
                       "Volume I: definition of fog as visibility below 1 km",
                       "India Meteorological Department fog categories (shallow, moderate, dense, "
                       "very dense), as applied across the Indo-Gangetic plain",
                       "PMD SYNOP (FM-12) reports via the WMO Global Telecommunication System",
                       "NOAA Aviation Weather Center METAR feed"]},
            {"what": "Fog in the days ahead",
             "data": "ECMWF IFS 2 m temperature and dewpoint, 850 hPa temperature and wind, and surface "
                     "pressure, read at the two forecast steps nearest local dawn (00 and 03 UTC); total "
                     "cloud cover from NOAA GFS 0.25°, which the IFS open feed does not publish",
             "refresh": "Twice a day with the IFS run; cached for three hours",
             "formula": "The Fog Stability Index in its original Air Weather Service form, "
                        "FSI = 4·T_sfc − 2·(T_850 + Td_sfc) + W_850, with temperatures in °C and the "
                        "850 hPa wind in knots; published classes are above 55 low, 31-55 moderate, below "
                        "31 high. Saturation is required FIRST: a district is only considered where dawn "
                        "relative humidity reaches 94% (a dewpoint depression of 1 °C or less), and the "
                        "index then grades what passes. High-chance class gives Advisory where the "
                        "saturated air covers at least a tenth of the district, and Watch where it covers "
                        "less, since fog pools in low ground.",
             "limits": "The published class edges do not discriminate over Pakistan. Measured on "
                       "7 December 2026 the index alone put 138 of the 141 districts where it applies in "
                       "its high-chance class - perfect recall of the 9 districts then measuring fog, but "
                       "useless for deciding where to act, because FSI is a sum and a strong winter "
                       "inversion drives it below 31 whether or not the air is near saturated. That is "
                       "why the 94% humidity gate exists, and that gate is measured against Pakistani "
                       "observations, not borrowed: with it, 8 of the 9 districts measuring fog were "
                       "caught at Watch or better while the footprint fell to 53 of 141. The one missed, "
                       "Shaheed Benazir Abad, was measuring 1.0 km in mist. Only recall can be measured "
                       "this way - with 57 stations over 141 districts, a district with no observed fog "
                       "may simply have no station, so no false-alarm rate is claimed. The index is built "
                       "for RADIATION fog on a clear, calm, cooling night and is not designed for the "
                       "advection fog that comes off the sea at Jiwani and Gwadar. Its coefficients were "
                       "fitted in Germany and at US Air Force stations in the late 1970s and have never "
                       "been refitted for the Indo-Gangetic plain, where fog is thickened by crop-residue "
                       "and vehicle smoke no meteorological index can see; a Korean study had to refit "
                       "both coefficients and thresholds for a single airport. It is not reported at all "
                       "where the ground sits above the 850 hPa level, because the model's 850 hPa "
                       "temperature there is an extrapolation into rock - left unguarded, that made the "
                       "whole Karakoram read as near-certain fog. GFS is read for cloud cover only: "
                       "against those same 57 stations, which measured 94-100% humidity, GFS gave 40-52% "
                       "while IFS gave 85-90%, so GFS is dry-biased here and gets no vote on humidity. "
                       "And total cloud cover cannot confirm a clear sky where fog has already formed, "
                       "because the fog deck is itself cloud. Finally, this is not a visibility forecast, "
                       "and motorway closures are decided on measured visibility.",
             "cites": ["US Air Force Handbook 15-101, Meteorological Techniques: Fog Stability Index "
                       "formula and class thresholds",
                       "Air Force Weather Agency TN-98/002, Meteorological Techniques (rev. 2004), "
                       "crediting the index to H. Strauss and 2WW, Germany, late 1970s",
                       "Air Weather Service Forecaster Memo 90/001 (1990), the original AWS reference",
                       "Song & Kim (2012) Development of the Fog Stability Index at Incheon "
                       "International Airport (site-specific refitting of coefficients and thresholds)",
                       "NCOP rule: the 94% dawn humidity gate, measured against 57 Pakistani "
                       "visibility-reporting stations on 7 December 2026"]},
        ],
    },
    {
        "group": "Fire danger",
        "note": "Pakistan's fire season is April to June, worst in May and June. NCOP carried VIIRS "
                "hot-spot detections, which say where something is already burning; this says where "
                "conditions are building toward it.",
        "rows": [
            {"what": "How dry the fuel is and how fast a fire would spread",
             "data": "ECMWF IFS at local noon: 2 m temperature, relative humidity derived from the 2 m "
                     "dewpoint, 10 m wind speed and 24-hour rainfall. No new dataset is needed - these "
                     "are fields NCOP already pulls",
             "refresh": "Twice a day with the IFS run; the moisture codes carry forward day to day",
             "formula": "The Canadian Forest Fire Weather Index System: three stateful moisture codes "
                        "(Fine Fuel Moisture Code, responding within a day; Duff Moisture Code, with a "
                        "weeks-long memory; Drought Code, with roughly a 52-day time constant), combined "
                        "through the Initial Spread Index and Buildup Index into the FWI. Day length "
                        "enters both the DMC and the DC, and the band is chosen per district rather than "
                        "nationally, because Pakistan straddles a boundary in the official "
                        "implementation: districts above 30 °N use the 46 °N table and those below it "
                        "use the 20 °N table, while the DC's factors apply north of 20 °N, which is all "
                        "of Pakistan.",
             "limits": "FWI is a WEATHER index. It says the fuel is dry and the air will carry a fire; "
                       "it does not say a fire will start, and in Pakistan nearly every forest fire is "
                       "human-lit, which no weather field can see. Its moisture codes were calibrated in "
                       "a mature jack pine stand in Canada, and the fuels that actually burn here - "
                       "cured grass, scrub, chir and chilgoza pine litter - are not that fuel; cured "
                       "grassland carries fire at a Drought Code this system would call damp. The best "
                       "global assessment puts its discriminating power at about 0.69 by area under the "
                       "ROC curve, rising to about 0.79 only where a country has calibrated it locally, "
                       "and Pakistan has not. It says nothing about suppression capacity, access, or "
                       "whether anyone is watching. Because the moisture codes are stateful, a wrong "
                       "starting value takes weeks to wash out of the DMC and a whole season out of the "
                       "DC.",
             "cites": ["Van Wagner, C.E. (1987) Development and Structure of the Canadian Forest Fire "
                       "Weather Index System, Forestry Technical Report 35, Canadian Forestry Service",
                       "Van Wagner, C.E. and Pickett, T.L. (1985) Equations and FORTRAN Program for the "
                       "Canadian Forest Fire Weather Index System, Forestry Technical Report 33",
                       "Natural Resources Canada, official `cffdrs` reference implementation - every "
                       "equation and coefficient here is taken from it rather than from a restatement",
                       "Wotton, B.M. (2009) Interpreting and using outputs from the Canadian Forest Fire "
                       "Danger Rating System in research applications, Environ. Ecol. Stat. 16, 107"]},
            {"what": "Whether the fire-danger number has been checked",
             "data": "48 consecutive days of published reference output for the FWI System, traceable to "
                     "Van Wagner and Pickett (1985) and shipped as the test dataset with Natural "
                     "Resources Canada's own packages",
             "refresh": "Runs with the test suite on every change",
             "formula": "NCOP's implementation is run over the whole 48-day series and must reproduce "
                        "every one of FFMC, DMC, DC, ISI, BUI and FWI to the precision the reference is "
                        "printed at. It currently matches all six on all 48 days.",
             "limits": "This proves the ARITHMETIC is right, and nothing more. Whether the index "
                       "predicts fire in Pakistan is a separate question, measured separately "
                       "against the 2022 season two rows below. Taking "
                       "the equations from the official implementation rather than the published papers "
                       "mattered: the DMC drying-rate coefficient there is 1e-04, where the equation as "
                       "commonly reproduced reads 10^-6, which would leave the Duff Moisture Code almost "
                       "immobile, and the Drought Code rainfall routine and Buildup Index branch "
                       "structure also differ in shape from their textbook forms.",
             "cites": ["Van Wagner, C.E. and Pickett, T.L. (1985) Forestry Technical Report 33, "
                       "tabular test data",
                       "NCOP test: tests_fire_weather.ReferenceSeriesTests"]},
            {"what": "Whether there is anything to burn",
             "data": "ESA WorldCover v200 (2021) - the same 10 m land cover NCOP's flood model "
                     "already uses - averaged up to the 0.25° forecast grid",
             "refresh": "Measured once and cached; land cover is treated as static",
             "formula": "The burnable fraction of each grid cell is counted from tree cover, "
                        "shrubland, grassland, cropland, herbaceous wetland and mangrove. Bare or "
                        "sparse ground, built-up land, snow, ice, open water and moss are not "
                        "burnable. Where under 10% of a cell is burnable, no fire danger is "
                        "reported there at all - the cell reads as missing, not as safe - and each "
                        "district carries the share of itself that is fuelled.",
             "limits": "This is the correction that makes the index usable here, and it is worth "
                       "knowing why. The Fire Weather Index says nothing about whether there is "
                       "anything to burn, and the Drought Code climbs without limit where it does "
                       "not rain, so on the first full run the hyper-arid west of Balochistan came "
                       "out at the very top of the national scale - Washuk at 57.9 and Chagai at "
                       "56.3, both 'extreme', in December, over bare rock and sand. The index was "
                       "behaving exactly as designed and being asked a question it cannot answer. "
                       "The mask has its own limits: land cover from 2021 does not know about last "
                       "year's clearance or this year's planting, a 10 m class map averaged to 25 km "
                       "hides a wooded valley inside a bare cell, and 'burnable' says nothing about "
                       "how much fuel there is or how cured it is - a grazed grassland and a dense "
                       "pine stand both count as fuel here. The averaging is also done from about "
                       "160 m rather than 10 m, because Earth Engine will not read nine million "
                       "pixels for one grid cell; checked against the native 10 m answer over "
                       "forest, cropland, desert and glacier test boxes, that shortcut moved the "
                       "fraction by at most 0.03, far inside the 10% threshold it is compared with.",
             "cites": ["Zanaga et al. (2022) ESA WorldCover 10 m 2021 v200, Zenodo",
                       "NCOP rule: the 10% burnable-fraction floor, set after the Balochistan "
                       "desert result described above"]},
            {"what": "How the fire moisture codes are given a believable starting point",
             "data": "ERA5-Land hourly reanalysis for the spin-up (2 m temperature and dewpoint, "
                     "10 m wind, hourly precipitation, read at local noon); NOAA GFS for the gap "
                     "between the end of the reanalysis and today",
             "refresh": "The spun-up state is kept on disk and advanced as new reanalysis days "
                        "appear; the gap is recomputed every build",
             "formula": "The three moisture codes are stateful, so they are run forward day by day "
                        "over about 75 days of reanalysis - comfortably past the Drought Code's "
                        "roughly 52-day time constant - from the FWI System's standard season-start "
                        "values. ERA5-Land runs about a week behind real time, so the remaining days "
                        "to today are bridged with GFS, whose past runs stay queryable. Only the "
                        "reanalysis part is saved; the bridge is recomputed each time, because GFS "
                        "revises its own recent past and a saved bridge would accumulate that drift. "
                        "The codes are carried per grid cell rather than per district, because the "
                        "index is strongly non-linear and the index of the average weather is not "
                        "the average of the index.",
             "limits": "Mixing reanalysis for the past with a forecast for the future puts a seam in "
                       "the series, and the codes carry a small discontinuity across it - least for "
                       "the Fine Fuel Moisture Code, most for the Drought Code. A long gap in "
                       "ERA5-Land quietly degrades the Drought Code, so the document records how far "
                       "the state reached and how stale it is. On the first forecast day the model "
                       "run may not reach back a full 24 hours for rainfall - a 12Z run covers only "
                       "18 of them before the next day's noon - which under-reads rain and therefore "
                       "biases that one day towards MORE danger, not less. Local noon is 07:00 UTC, "
                       "which does not fall on an IFS forecast step, so it is snapped to the nearest "
                       "three-hourly step, up to 90 minutes away. And if the saved state is deleted, "
                       "the Drought Code is wrong until a full spin-up has run again.",
             "cites": ["Muñoz-Sabater et al. (2021) ERA5-Land: a state-of-the-art global reanalysis "
                       "dataset for land applications, Earth Syst. Sci. Data 13, 4349",
                       "Van Wagner, C.E. (1987) Forestry Technical Report 35, on the moisture codes' "
                       "time constants and standard starting values",
                       "Field et al. (2015) Development of a Global Fire Weather Database, "
                       "Nat. Hazards Earth Syst. Sci. 15, 1407, for the reanalysis-driven approach"]},
            {"what": "Turning the index into a danger level",
             "data": "Each 0.25° cell's own Fire Weather Index record for the same calendar month, "
                     "from 3,653 days of ERA5-Land reanalysis over 2015-2024 (2022 held out); the "
                     "EFFIS class edges are still reported as the number behind the level",
             "refresh": "Built once offline, about nine minutes of reanalysis; land and climate "
                        "are treated as static over the board's horizon",
             "formula": "The level is where today's index sits in that cell's distribution for this "
                        "month: above the median → Watch, above the 75th percentile → Advisory, "
                        "above the 90th → Warning, above the 95th → Severe. Nothing above Watch is "
                        "given unless the index also clears the EFFIS 'moderate' edge of 21.3, "
                        "because an unusually dry January in a wet northern valley is worth noting "
                        "but the fuel there is still too damp to carry fire far. Where no "
                        "climatology exists the absolute EFFIS classes are used instead and "
                        "confidence is cut by a quarter.",
             "limits": "This is a relative statement and must be read as one: 'drier than nineteen "
                       "Decembers in twenty here' is not the same claim as 'dangerous'. A record-dry "
                       "December in Sialkot reaches Severe at an index of 24.7, which EFFIS would "
                       "call merely 'high'; the board prints both numbers so the room can see which "
                       "it is looking at. Nine years is enough for a monthly 90th percentile and "
                       "thin for a 95th. And a climatology built on 2015-2024 bakes in whatever "
                       "those ten years were - under a drying trend, 'normal for the month' is "
                       "itself moving.",
             "cites": ["Copernicus EFFIS, Fire Danger Forecast technical background: fire danger "
                       "classes and the very extreme class introduced June 2021",
                       "Assessing fire danger classes and extreme thresholds of the Canadian Fire "
                       "Weather Index across global environmental zones: a review (2024), Environ. "
                       "Res. Lett. - the finding that the index value marking a given danger level "
                       "varies enormously by environmental zone",
                       "NCOP measurement: the four classings scored on May-June 2022, below"]},
            {"what": "Whether the index actually predicts fire in Pakistan",
             "data": "MODIS FIRMS active fire detections at 1 km, confidence 50% and above, for "
                     "1 May to 30 June 2022 - the country's worst recent fire season - against the "
                     "index run from ERA5-Land over the same 61 days; reproducible with "
                     "fire_danger.validate()",
             "refresh": "Run once; 2022 is kept out of the calibration so the score is honest",
             "formula": "Each district-day is one case: did the index's level separate the days a "
                        "district had a fire detection from the days it did not? Scored as the area "
                        "under the ROC curve over 9,638 reported district-days, of which 1,487 "
                        "(15.4%) carried a detection. Four candidate classings were compared.",
             "limits": "The result is the reason the calibration exists, and it is worth stating in "
                       "full. The absolute EFFIS classes scored 0.754 nationally but sat at Warning "
                       "or above on 66% of all district-days, and their fire rate was NOT "
                       "monotonic - 1.8%, 8.2%, 21.0%, 26.0%, then back DOWN to 18.0% at the top. A "
                       "scale whose worst class is less dangerous than the one below it cannot be "
                       "put in front of a control room. The climatological classing now in use "
                       "scores 0.724 nationally and 0.791 over districts with real tree cover, "
                       "rises monotonically at every step (5.6%, 9.1%, 16.5%, 20.5%, 28.7%) and "
                       "reaches Warning on 36% of district-days instead of 66%. What that costs: at "
                       "Warning and above it catches 62% of district-days that had a fire, where "
                       "the absolute scale caught 83% - bought by alarming two days in three. "
                       "Beyond that: one season is one season; a satellite detection is not a fire "
                       "report, and in May and June most Punjab detections are wheat stubble being "
                       "burned deliberately, which no weather index can or should predict; and "
                       "'district had a detection' says nothing about how big the fire was.",
             "cites": ["NASA FIRMS / MODIS MCD14DL active fire product, Earth Engine collection FIRMS",
                       "Global use of the Canadian Fire Weather Index: ROC AUC 0.69 raw, rising to "
                       "0.79 when calibrated to the country - the figure this matches on forest "
                       "ground",
                       "NCOP measurement, May-June 2022, 163 districts"]},
        ],
    },
    {
        "group": "Seasons",
        "note": "Pakistan's hazards are strongly seasonal, and a room needs to know which season it is "
                "standing in. This never changes a level.",
        "rows": [
            {"what": "Whether a quiet hazard is quiet or just out of season",
             "data": "A table of operational season windows per hazard, with the published onset figures "
                     "behind each",
             "refresh": "Each board build (it depends only on the date)",
             "formula": "Each hazard carries the months it is operationally in season and the months to "
                        "plan hardest for. A hazard out of season is labelled as such, with the date its "
                        "season next opens, and a readiness list shows the seasons opening within four "
                        "months. Windows are deliberately wider than the climatological mean: the monsoon's "
                        "onset over the core monsoon region averages 1 July but varies by about 11-12 days, "
                        "so the flood window opens in June.",
             "limits": "Being out of season NEVER suppresses a hazard, lowers a level or hides an entry - "
                       "it only annotates. That is not caution for its own sake: the 2022 floods, which put "
                       "roughly a third of the country under water, began in mid-June, ahead of the mean "
                       "onset, and a calendar-based filter would have been arguing with the water. The "
                       "windows are operational envelopes rather than fitted climatology, and a shifting "
                       "climate moves them.",
             "cites": ["Monsoon onset over Pakistan's core monsoon region, 1971-2010 station analysis "
                       "(mean 1 July, standard deviation about 11-12 days)",
                       "Federal Flood Commission, Annual Flood Report: flood season 1 July - "
                       "30 September, pre-flood readiness from 15 June",
                       "PMD, Analysis of Dust Storms Frequency over Pakistan (1961-2000): pre-monsoon "
                       "April-May peak",
                       "Dare & McBride (2011) The Threshold Sea Surface Temperature Condition for "
                       "Tropical Cyclogenesis, J. Climate 24, 4570",
                       "PMD dense fog and smog advisories for the Punjab plains (December-January)"]},
        ],
    },
    {
        "group": "How the board turns all this into an order of work",
        "rows": [
            {"what": "A district's level for an area hazard",
             "data": "The hazard's own per-pixel levels on the 0.025° grid",
             "refresh": "Each board build",
             "formula": "The highest level covering at least 10% of the district's area. A handful of "
                        "pixels never sets a district's level.",
             "limits": "A severe hazard affecting 5% of a large district is not shown at district level, "
                       "though it still appears on the map. The 10% rule is an NCOP choice, not a standard.",
             "cites": ["NCOP rule (AREA_SHARE = 0.10)"]},
            {"what": "Worst level first (default ranking)",
             "data": "Every selected hazard",
             "refresh": "Each board build",
             "formula": "The district's highest level, ties broken by how many hazards are at Warning or "
                        "worse, then people in the affected area, then how soon, then confidence. A single "
                        "Severe hazard is never ranked below a district whose worst is Warning.",
             "limits": "Ignores how many medium hazards are stacking up, which is what the priority index "
                       "is for.",
             "cites": ["NCOP rule"]},
            {"what": "Priority index (0-100)",
             "data": "Every selected hazard, plus exposure and the district's risk profile",
             "refresh": "Each board build",
             "formula": "Each hazard scores s = (level/4)² × confidence × lead decay (1.0 today, 0.85 at "
                        "2-3 days, 0.6 later). They combine as independent chances, 1 − Π(1 − s), then "
                        "scale by exposure 0.6 + 0.4 × log10(people)/log10(largest district's people) and "
                        "by vulnerability and lack of coping capacity (0.7 most resilient to 1.0 least).",
             "limits": "The weights are a reasoned NCOP choice, not fitted to Pakistani loss data - no such "
                       "dataset is published. Treat it as a way to spot stacking, not as a score to defend "
                       "to the decimal.",
             "cites": ["NCOP rule, after the INFORM approach to combining components"]},
            {"what": "Confidence", "data": "Source type, forecast lead time and feed age",
             "refresh": "Each board build",
             "formula": "Official and observed sources start high; forecasts start medium and fall with "
                        "lead time; a source older than its normal refresh is marked stale and lowered. "
                        "Agreement between models raises it, disagreement lowers it.",
             "limits": "Confidence here is about the source, not a calibrated probability of the event.",
             "cites": ["NCOP rule"]},
        ],
    },
]


def catalogue():
    """The catalogue as the board serves it. Pure data; safe to call per build."""
    return CATALOG


def citation_count():
    return sum(len(r["cites"]) for g in CATALOG for r in g["rows"])
