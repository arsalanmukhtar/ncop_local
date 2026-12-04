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
        "note": "Rain is the only hazard read from more than one model. The others come from ECMWF "
                "alone, because the open feeds of the other models do not publish the fields they need.",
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
                     "PMD WRF (Pakistan model, via PMD Monitor)",
             "refresh": "GEFS and GDPS four times a day; PMD WRF twice a day",
             "formula": "Each model is read on the same rain bands as ECMWF. Each that agrees raises "
                        "confidence, each showing under 10 mm lowers it. Where ECMWF is quiet but two or "
                        "more others show Advisory or worse, the lower of their two levels is added at low "
                        "confidence rather than discarded.",
             "limits": "Agreement between models is not proof: they share observations and often share "
                       "errors, so three agreeing models can be wrong together. PMD WRF is nested inside a "
                       "global model and inherits its errors at the boundary.",
             "cites": ["Zhou et al. (2022) The Development of the NCEP Global Ensemble Forecast System "
                       "Version 12, Wea. Forecasting 37, 1069",
                       "Buizza et al. (2005) A Comparison of the ECMWF, MSC and NCEP Ensemble Systems, "
                       "Mon. Wea. Rev. 133, 1076",
                       "Skamarock et al. (2019) A Description of the Advanced Research WRF Model Version 4, "
                       "NCAR Technical Note"]},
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
                       "storm from a damaging one is deep-layer wind shear, which NCOP does not carry, so "
                       "the worst case cannot be identified and Severe is never raised.",
             "cites": ["Rasmussen & Blanchard (1998) A Baseline Climatology of Sounding-Derived "
                       "Supercell and Tornado Forecast Parameters, Wea. Forecasting 13, 1148",
                       "Craven & Brooks (2004) Baseline Climatology of Sounding-Derived Parameters "
                       "Associated with Deep Moist Convection, Natl. Wea. Digest 28, 13",
                       "Riemann-Campe, Fraedrich & Lunkeit (2009) Global Climatology of CAPE and CIN in "
                       "ERA-40 Reanalysis Data, Atmos. Res. 93, 534"]},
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
