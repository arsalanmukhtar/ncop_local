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
                     "from map tiles at about 10 km; ECMWF AIFS v2 (machine-learned), 0.25°, from "
                     "ECMWF open data",
             "refresh": "AIFS twice a day; GEFS and GDPS four times a day; PMD WRF twice a day; Meteoblue once per model run",
             "formula": "Each model is read on the same rain bands as ECMWF. Each that agrees raises "
                        "confidence, each showing under 10 mm lowers it. Where ECMWF is quiet but two or "
                        "more others show Advisory or worse, the lower of their two levels is added at low "
                        "confidence rather than discarded. AIFS has its own rule because it is the one "
                        "model here scored for this job: the same band or higher raises confidence by "
                        "19%, under 10 mm lowers it by 18%, and it can never help add a level. Those are "
                        "half the measured effect: over 24 monsoon runs in 2026, 65% of ECMWF rain levels "
                        "verified against GPM IMERG where AIFS agreed and 30% where it was quiet.",
             "limits": "AIFS starts from the same ECMWF analysis as the IFS and is trained on ERA5, so it "
                       "is a partly independent voice, scored over one season. Agreement between models is not proof: they share observations and often share "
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
                        "has reported within 4 hours (3 for airports and flood stations).",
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
            {"what": "Wet-bulb temperature (second reading on the heat card)",
             "data": "The SAME ECMWF 2 m temperature and dewpoint, in the same afternoon window - no "
                     "extra request is made for it",
             "refresh": "Twice a day, with the heat index",
             "formula": "Stull (2011), an empirical fit to the psychrometric solution. Reported as a "
                        "number against a 31-35 °C band and given NO level, because that band is two "
                        "published limits that disagree: 35 °C is the theoretical limit of human "
                        "adaptability, while a laboratory measurement on young, healthy, acclimatised "
                        "adults found heat stress already uncompensable near 31 °C in humid air. It is "
                        "shown only at or above 25 °C, the lowest wet bulb at which that measurement "
                        "found any condition uncompensable.",
             "limits": "Three, and all three point the dangerous way. In DRY heat the measured limit is "
                       "LOWER, roughly 25-28 °C, because at a given wet bulb dry air means a far higher "
                       "air temperature and a far heavier radiant load - so in Sindh and Balochistan "
                       "this band under-warns rather than over-warns. The formula is fitted only to "
                       "50 °C of air temperature and Pakistani dry-bulb temperatures exceed that, so in "
                       "the very worst heat the value is an extrapolation. And like the heat index it "
                       "has never been scored against Pakistani observations. It is a second opinion on "
                       "the heat lane and must never be read as a trigger on its own.",
             "cites": ["Stull (2011) Wet-Bulb Temperature from Relative Humidity and Air Temperature, "
                       "J. Appl. Meteorol. Climatol. 50:2267-2269, doi:10.1175/JAMC-D-11-0143.1",
                       "Sherwood & Huber (2010) An adaptability limit to climate change due to heat "
                       "stress, PNAS 107:9552 - the 35 °C theoretical limit",
                       "Vecellio et al. (2022) Evaluating the 35 °C wet-bulb temperature adaptability "
                       "threshold for young, healthy subjects (PSU HEAT Project), J. Appl. Physiol. "
                       "132:340-345, doi:10.1152/japplphysiol.00738.2021 - the measured limit, well "
                       "below 35 °C, and lower still in dry heat"]},
            {"what": "Cold", "data": "ECMWF 2 m temperature, the LOWEST of the day (the day's average "
                     "is kept only as a fallback if that report fails)",
             "refresh": "Twice a day",
             "formula": "Lowest air temperature of the day: 4 °C or below Watch (a cold night) · 0 or "
                        "below Advisory (frost) · -2 or below Warning (hard frost) · -4 or below Severe "
                        "(severe frost), for the band covering at least 10% of the district. The four "
                        "thresholds are published ones, not NCOP's: 4 °C is IMD's absolute cold-wave "
                        "threshold for plain stations, the South Asian convention PMD shares, and 0, -2 "
                        "and -4 °C are the US National Weather Service / WRCC light, moderate and severe "
                        "freeze classes (29-32 °F, 25-28 °F, 24 °F and below), defined on what each does "
                        "to vegetation. Both schemes are defined on shelter-height air temperature, which "
                        "is what the 2 m field is. Reported to one decimal place, because whole degrees "
                        "cannot say which side of freezing a district is on.",
             "limits": "Until 9 December 2026 this row read the day's AVERAGE temperature, which is the "
                       "wrong field for frost: measured on one IFS run over 163 districts, the average "
                       "runs a median 5.3 °C warmer than the minimum of the same day and run (max 9.5 °C), "
                       "and on day 2 of that run the minimum put 33 districts below freezing where the "
                       "average saw 20. Reading the minimum moved 82 district-days up into hard or severe "
                       "frost (154 to 236 over seven days) and made the payload 3.6% smaller, because one "
                       "honest row replaced two. Still free air temperature and not a frost forecast for a "
                       "particular field: shelter, slope and ground cover shift it by several degrees, and "
                       "damage also depends on how long the cold lasts and on whether the crop has "
                       "hardened - none of which a daily minimum carries. Cold kills mainly through "
                       "housing and fuel poverty, which this does not measure. PMD's own 24-hour low "
                       "(GDFS/TMIN2M) was tested as a second source and REJECTED: the product is floored "
                       "at zero - not one negative cell in any of the 80 steps of the 00Z run, coldest "
                       "district 0.0-0.3 °C while ECMWF had 21, 20 and 30 districts below freezing on days "
                       "0, 1 and 2. Above freezing it tracks ECMWF closely (r = 0.86-0.91, median bias "
                       "-0.3 to +0.6 °C), so it is a real temperature field that simply cannot express "
                       "frost, and wiring it in would have produced confident false negatives.",
             "cites": ["WMO (2015) Guidelines on the Definition and Monitoring of Extreme Weather and "
                       "Climate Events",
                       "Snyder & de Melo-Abreu (2005) Frost Protection, FAO Environment and Natural "
                       "Resources Series 10",
                       "India Meteorological Department, Cold Wave / Severe Cold Wave criteria for plain "
                       "stations (minimum temperature 4 °C and 2 °C) - the South Asian convention, at "
                       "internal.imd.gov.in/section/nhac/dynamic/faq.pdf",
                       "Western Regional Climate Center / US National Weather Service, Freeze and Frost "
                       "classes: light 29-32 °F, moderate 25-28 °F, severe 24 °F and below, at "
                       "wrcc.dri.edu/Climate/Education/freeze_frost.php",
                       "ECMWF IFS documentation, Part IV: the min_2m_temperature field is the minimum over "
                       "each step window, so the day's minimum is the smallest of them"]},
            {"what": "What is falling (rain, wet snow, snow, freezing rain)",
             "data": "ECMWF precipitation type, a sidebar layer the district-reports page already read",
             "refresh": "Twice a day, with the run. Nothing new is fetched - this reads a report the "
                        "board was already paying for",
             "formula": "The worst form seen in the day is written as a sentence onto the rain, snow and "
                        "cold readings already made for that district and day: a mix of rain and wet snow, "
                        "snow or ice pellets, or freezing rain. A lane is never told the form it already "
                        "means - a snow row is not told that it is snowing, and nothing is told that it is "
                        "raining - but a snow row IS told about freezing rain, because snow and ice are "
                        "not the same road. The day takes its worst form, so a dawn of freezing rain is "
                        "not cancelled by an afternoon of plain rain.",
             "limits": "RAISES NO LEVEL, and this is a limit of the data rather than caution: a "
                       "precipitation TYPE is not a quantity. 'Freezing rain' says nothing about how much "
                       "is falling, so it cannot sit on a 0-4 ladder that means severity; the amount is "
                       "already on the rain and snow rows. It exists because the board could say 'rain' "
                       "and 'snow' but had no way to say freezing rain - the one winter condition that "
                       "glazes a road with ice and that neither lane expresses. Measured 9 December 2026 "
                       "over 163 districts: rain 35-97 districts a frame, snow or ice pellets 18-25, mixed "
                       "wet snow 1-2, freezing rain 1 district on 1 frame. The dangerous forms are rare, "
                       "which is why a lane counting only millimetres never surfaces them - and rare is "
                       "not the same as unimportant.",
             "cites": ["ECMWF IFS documentation, Part IV: Physical Processes - the precipitation_type_sfc "
                       "code table (1 rain, 3 freezing rain, 5 snow, 6 wet snow, 7 rain and snow, 8 ice "
                       "pellets, 12 freezing drizzle)",
                       "WMO-No. 306 Manual on Codes, present-weather coding of freezing precipitation",
                       "Call (2010) Changes in Ice Storm Impacts over Time, Weather, Climate and Society "
                       "2, 23-35 - why freezing rain is treated as its own road hazard"]},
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
                       "a buried weak layer, which is what kills. The level comes from ECMWF alone; the "
                       "five other centres already fetched for the snow lane are now read here too, but "
                       "they move confidence only and at half weight, because they are sampled at the "
                       "district centre rather than on the steep ground a slide starts on, and for one "
                       "day where this level is built from three.",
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
                       "timing. Routing is GloFAS's and FFD's job. "
                       "On cities, audited 31 December 2026, and stated carefully because the easy version of this "
                       "caveat is wrong: the IFS land-surface scheme DOES represent built-up ground - an urban tile "
                       "arrived in cycle Cy49r1 in autumn 2024, before any forecast NCOP reads - and the measurement "
                       "finds no sign that the field under-states runoff over a city. In the only rain band where "
                       "paving separates from soil at all (25-50 mm in a day), runoff per millimetre RISES with how "
                       "built up a district is, 0.070 to 0.241, landing within 7 per cent of what the standard urban "
                       "curve number predicts - though on only a handful of district-days. What limits this field "
                       "over a city is SIZE. NCOP reads the IFS on 28 km cells while the urban scheme is recommended "
                       "at 9 km or finer, and Central Karachi - 53 km2 and nearly half built up - sits inside ONE "
                       "cell that averages the city with the sea and the desert beside it; South and West Karachi "
                       "are one cell each as well. Read this number as a district average that cannot see a city, "
                       "not as a drainage forecast. What is genuinely absent is drain CAPACITY: the Auditor-General "
                       "found encroachment on Karachi's named storm drains ranging from 5 per cent to 75 per cent, "
                       "and no dataset records which drain is blocked, so a working nullah and a choked one are the "
                       "same line on every map NCOP can read.",
             "cites": ["Balsamo et al. (2009) A Revised Hydrology for the ECMWF Model (H-TESSEL), "
                       "J. Hydrometeorol. 10, 623",
                       "McNorton et al. (2021) An Urban Scheme for the ECMWF Integrated Forecasting System: "
                       "Single-Column and Global Offline Application, J. Adv. Model. Earth Syst. 13, e2020MS002375",
                       "Boussetta et al. (2021) ECLand: The ECMWF Land Surface Modelling System, Atmosphere 12, 723",
                       "Auditor-General of Pakistan (2021) Special Audit Report on Preparedness of Government "
                       "Agencies to Meet Rain Emergency in Karachi for the Period 2017-18 to 2019-20, "
                       "Audit Year 2020-21",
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
             "limits": "Only PM2.5 is MEASURED at scale in Pakistan, so this row is a PM2.5 AQI. Since "
                       "9 December 2026 the other pollutants are read from the model in the row below, "
                       "which is where that gap is now covered. The gridded forecast is beta, carries low "
                       "confidence and is left out of people totals.",
             "cites": ["US EPA (2024) Technical Assistance Document for the Reporting of Daily Air Quality "
                       "(AQI), EPA-454/B-24-002",
                       "US EPA NowCast algorithm for real-time AQI",
                       "WHO (2021) Global Air Quality Guidelines"]},
            {"what": "Air pollution driven by something other than PM2.5 (ozone, NO2, SO2, CO, PM10)",
             "data": "The Air Quality Watch's own `pollutants` block: CAMS global composition forecast via "
                     "Open-Meteo, all six pollutants fetched in the SAME request the PM2.5 forecast already "
                     "makes. Nothing new is fetched or computed - this block was being built and discarded",
             "refresh": "With the Air Quality Watch snapshot, at most hourly",
             "formula": "The US EPA defines the AQI as the HIGHEST sub-index across pollutants, not the "
                        "PM2.5 one, each with its own averaging period: PM 24-hour mean · ozone maximum "
                        "8-hour (and 1-hour where defined) · CO maximum 8-hour · SO2 maximum 1-hour · NO2 "
                        "maximum 1-hour. A reading is added only where the worst pollutant is NOT PM2.5 and "
                        "its sub-index BEATS the station PM2.5 figure, so the better-measured lane always "
                        "wins a tie. The pollutant is named, with its concentration and averaging period, "
                        "and what PM2.5 alone would have read. Ozone also carries different advice: it peaks "
                        "in afternoon sunlight, so the instruction is to shift outdoor work to early morning "
                        "rather than to stay indoors.",
             "limits": "CONFIDENCE IS FIXED AT 0.45, below the PM2.5 forecast's worst measured lead (0.61), "
                       "and every reading says why: no ground station in Pakistan measures ozone, NO2, SO2, "
                       "CO or PM10, so these are raw CAMS values with no station correction and no local "
                       "backtest, where the PM2.5 numbers have both. CAMS runs at about 45 km, so a city is "
                       "a few grid cells. Measured 9 December 2026 over 12 cities: across 30 days of winter, "
                       "PM2.5 is the worst pollutant on 97.9% of city-days and the EPA category never "
                       "changes (0 of 420) - but across 92 days reaching back to September, ozone is worst "
                       "on 25.6% of city-days and the category changes on 11.9% (139 of 1,164), with the "
                       "PM2.5-only number understating the AQI by a median of 22 points and up to 95. The "
                       "winter answer and the year-round answer differ, and the winter one is the misleading "
                       "one: Lahore on 8 September 2026 reads ozone AQI 212 (very unhealthy) against PM2.5 "
                       "162 (unhealthy), which is Warning against Advisory. This is not a model artefact - "
                       "CAMS's own 2026 assessment ranks Lahore among the cities with 'extremely poor' "
                       "ground-level ozone - but it is unvalidated locally, which is why it is allowed to "
                       "raise a level and never to carry the confidence of a measurement.",
             "cites": ["US EPA (2024) Technical Assistance Document for the Reporting of Daily Air Quality "
                       "(AQI), EPA-454/B-24-002 - the overall AQI is the maximum of the sub-indices, and the "
                       "averaging period and breakpoints for each pollutant",
                       "WHO (2021) Global Air Quality Guidelines - the 8-hour ozone guideline of 100 µg/m³",
                       "Copernicus Atmosphere Monitoring Service (CAMS) global atmospheric composition "
                       "forecast, served via Open-Meteo, CC BY 4.0",
                       "Copernicus Atmosphere Monitoring Service (2026) air quality assessment, which places "
                       "Lahore among the cities with extremely poor ground-level ozone",
                       "Monks et al. (2015) Tropospheric ozone and its precursors, Atmospheric Chemistry and "
                       "Physics 15, 8889-8973 - why ozone peaks with heat and sunlight rather than with the "
                       "winter smog season"]},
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
        "group": "Where the glacial lakes are, and which valleys are unwatched",
        "note": "The board reads PMD's glacier-lake gauges live, and its own limit on that row "
                "says a lake can burst above a gauge that never sees it coming. This row answers "
                "which valleys those are. It is the only source on the board that reports a gap in "
                "NCOP's own coverage rather than a condition in the weather.",
        "rows": [
            {"what": "Districts holding glacial lakes with no gauge in them",
             "data": "Glacier Lake Inventory: a static 2018-21 satellite survey served by GCOP from "
                     "PMD Monitor's GeoServer (binghu18-21), with gauge POSITIONS taken from the "
                     "live PMD Parameters API - the same 251 gauges the GLOF row above raises its "
                     "levels from. Both are sidebar layers",
             "refresh": "Once a day. Only the derived per-district summary is kept; the 6 MB of lake "
                        "polygons are dropped as soon as it is built, and a second build in the same "
                        "day costs nothing",
             "formula": "Each lake polygon is reduced to its centroid and placed in a district; lake "
                        "count, total and largest area and the highest lake are totalled per district. "
                        "Gauge positions are placed the same way, after several sensors standing "
                        "within about 110 m of each other are counted as the one place they are - "
                        "the Sosat site alone carries three within 59 m. A district the survey shows "
                        "holding lakes, with no gauge in it, is reported as a monitoring gap, worst "
                        "first. Measured on 9 December 2026: 1,178 lakes across 23 districts against "
                        "248 gauge positions, and 8 districts with lakes and no gauge at all - Neelam "
                        "Valley (30 lakes), Tangir (23), Mansehra (13), Gilgit (9), Kolai Palas (8), "
                        "Lower Kohistan (4), Batagram (2), Shangla (1). The best-watched lake "
                        "districts are Hunza (51 lakes, 24 gauges), Ghizer (48, 18) and Shigar "
                        "(45, 15).",
             "limits": "This raises no level, for two separate reasons. It is a survey from 2018-21, "
                       "and a lake that existed in 2020 is not a flood in 2026 - glacial lakes grow, "
                       "drain and appear between surveys. And the feed is TRUNCATED: it returns exactly "
                       "5000 features and ignores limit, count, maxFeatures and even bbox, with 3,444 "
                       "of those lakes outside Pakistan, so more than half the cap is spent on lakes no "
                       "Pakistani district lies below. Every count here is therefore a lower bound of "
                       "unknown slack and is worded with 'at least' in front of it. What survives both "
                       "limits is the gap list itself: a district this partial survey already shows "
                       "holding lakes, with no gauge, is a real gap, and more data could only lengthen "
                       "that list, never shorten it. Note also that a lake in the district is not the "
                       "same as a lake upstream of its people - the drainage direction is not followed "
                       "here. The gap list is also only as good as the gauge positions behind it, "
                       "which is why it is worded 'no gauge WE KNOW OF' and not 'no gauge': an earlier "
                       "version of this row read positions from GCOP's 185-station glof-obs relay "
                       "instead, and told the room no gauge stood in Ghizer while the board was "
                       "showing a GLOF Warning there, raised by one of the 18 that do. That relay is "
                       "now the fallback only and is never merged in: measured on 9 December 2026 it "
                       "closes no district the live list leaves open and adds a gauge to no district "
                       "at all, while its positions sit a median of 371 m from the live ones, so "
                       "merging it would have inflated the count from 248 to 414 in duplicates. Gauge "
                       "alert labels are ignored whichever feed arrives - this row is read for WHERE "
                       "a gauge stands and nothing else.",
             "cites": ["Wang et al. (2020) A new global glacial lake dataset for 1990-2018, Earth "
                       "System Science Data 12, 2169-2182 - the survey family this inventory belongs to",
                       "RGI Consortium (2017) Randolph Glacier Inventory v6.0, GLIMS - the rgi_id each "
                       "lake carries",
                       "Veh et al. (2020) Unchanged frequency of moraine-dammed glacial lake outburst "
                       "floods in the Himalaya, Nature Climate Change 10, 379-383 - why a lake "
                       "inventory is not a GLOF forecast",
                       "NCOP measurement, 9 December 2026: the feed caps at 5000 features, ignores "
                       "every paging and bounding-box parameter, and 3,444 of them fall outside "
                       "Pakistan",
                       "NCOP rule: a truncated static survey may report a gap in NCOP's own coverage "
                       "but may not put a number on the hazard ladder"]},
        ],
    },
    {
        "group": "The rest of the PMD sidebar group",
        "note": "Seven layers sit in the sidebar's PMD group. Two have been on the board from the "
                "start - the weather stations and the warning polygons. The other five were "
                "measured on 9 December 2026 before being wired in, and three of them carry less "
                "than their titles suggest. What each is allowed to do follows from that "
                "measurement, which is recorded in the limits below.",
        "rows": [
            {"what": "Second opinion on heat",
             "data": "Open-Meteo forecast API, current conditions at 40 Pakistani cities "
                     "(the sidebar's Heatwave Monitoring layer)",
             "refresh": "Every 10 minutes on the board, behind the layer's own cache; free tier",
             "formula": "Open-Meteo's own tiers of the current 2 m temperature put the city on the "
                        "ladder: 36 °C Watch · 40 Advisory · 44 Warning · 48 Severe. The city is "
                        "placed in the district its coordinates fall in. On its own the entry is "
                        "held to Advisory however hot the reading, and the entry says so.",
             "limits": "This is one model's CURRENT value, not a station reading, and the tier is cut "
                       "on that single number rather than on the day's maximum - which is what PMD "
                       "actually warns on. That is why it is capped: the same restraint the board puts "
                       "on NASA LHASA-2 for landslides. Open-Meteo's own blend includes ECMWF IFS, so "
                       "it is a different provider but not a fully independent model, and agreement "
                       "between the two is worth less than it looks. Forty cities cannot speak for 162 "
                       "districts: a district with no city in it gets nothing from this source.",
             "cites": ["Zippenfenig, P. (2023) Open-Meteo.com Weather API, Zenodo, "
                       "DOI 10.5281/zenodo.7970649",
                       "WMO (2015) Guidelines on the Definition and Monitoring of Extreme Weather and "
                       "Climate Events, for the practice of tiering heat on a temperature threshold",
                       "NCOP rule: an Advisory cap on a second opinion that is a model's current "
                       "value rather than a measurement"]},
            {"what": "City-level detail under the forecast hazards",
             "data": "NCOP's own city forecast: ECMWF IFS 0.25° open data at 49 cities, in 12-hour "
                     "steps to 5 days, with temperature corrected from the model's ground height to "
                     "the city's own height from SRTM (the sidebar's City 12-Step Forecast layer)",
             "refresh": "Every 30 minutes on the board, shared in process with the map layer's cache, "
                        "so a board build costs no extra upstream call",
             "formula": "For each district and day the worst step is taken - highest 12-hour maximum, "
                        "lowest minimum, largest rainfall, strongest gust (converted from m/s to km/h), "
                        "and for fog the humidity of the step that covers dawn - and attached as a note "
                        "to a hazard reading the board has ALREADY made. Where the city's height differs "
                        "from the model's ground by 250 m or more the note also says how far the plain "
                        "grid is off, at 6.5 °C per kilometre: Skardu sits 2,429 m below the model's "
                        "ground, which is worth about 15.8 °C.",
             "limits": "This raises no level and never will. It is the SAME ECMWF model and the same "
                       "run the board has already banded into district levels, so a level from here "
                       "would be the board agreeing with itself and counting one forecast twice; it is "
                       "also why it cannot be used as model agreement. Measured over all 490 forecast "
                       "steps, visibility and cloud cover are 100% null in this feed, so there is no "
                       "visibility forecast here despite the layer carrying the field - the humidity "
                       "note is a precondition reading, not a forecast of fog. It never annotates an "
                       "observed entry either: a measured visibility under 100 m put beside a model's "
                       "46% humidity reads as though the measurement were wrong. Forty-nine cities "
                       "reach 48 districts; the other 114 get no city detail at all.",
             "cites": ["ECMWF (2024) IFS Documentation CY49R1, Part IV: Physical Processes",
                       "ICAO (1993) Manual of the ICAO Standard Atmosphere, Doc 7488, for the 6.5 °C "
                       "per kilometre lapse rate used to correct to the city's height",
                       "Farr et al. (2007) The Shuttle Radar Topography Mission, Reviews of Geophysics "
                       "45, RG2004 - the heights the correction is made to",
                       "NCOP rule: a feed that shares a model run with one already on the board may "
                       "sharpen it but may not raise a level of its own"]},
            {"what": "PMD monsoon warnings",
             "data": "PMD Monitor monsoon warnings, relayed by GCOP (the sidebar's Monsoon Warnings "
                     "layer): province, level, a 24-hour rainfall reading and a short forecast",
             "refresh": "Every 10 minutes on the board",
             "formula": "The warning's own colour or wording becomes the level (blue/low Watch · "
                        "yellow/moderate Advisory · orange/warning Warning · red/severe Severe) and is "
                        "applied as a rain entry to every district of the province PMD names, with "
                        "PMD's rainfall figure and sentence carried through. A level this board does "
                        "not recognise is left out and counted, never guessed at.",
             "limits": "These warnings are issued per PROVINCE, so every district in the province gets "
                       "the same level - including districts the rain will miss. The feed was empty "
                       "when measured, which in December is correct, but an empty list cannot be told "
                       "apart from GCOP failing to reach PMD Monitor, and that relay has stalled before "
                       "(it was down from 31 October 2026); so an empty result is reported as something "
                       "to check, not as all clear. Outside the monsoon months nothing is expected here "
                       "at all.",
             "cites": ["WMO Register of Alerting Authorities, entry for Pakistan Meteorological "
                       "Department - PMD is the legal warning authority",
                       "WMO (2021) Guidelines on Multi-hazard Impact-based Forecast and Warning "
                       "Services, Part II (WMO-No. 1150)",
                       "NCOP rule: an empty relay is reported as unverified rather than as all clear"]},
            {"what": "Lightning actually detected",
             "data": "PMD lightning detection for the last hour, relayed by GCOP (the sidebar's "
                     "Lightning Strikes layer)",
             "refresh": "Every 3 minutes on the board - the shortest cycle of any source, because an "
                        "hour-old strike is history",
             "formula": "Strikes are counted per district: one or more gives Advisory, ten or more in "
                        "the hour gives Warning. The entry says 'observed, not forecast'.",
             "limits": "This is the only MEASUREMENT the thunderstorm lane has - everything else about "
                       "storms on the board is forecast fuel plus forecast rain - but it is still never "
                       "Severe, because what makes a Pakistani thunderstorm dangerous is the rain, wind "
                       "or hail it brings, and each of those has its own lane with its own numbers. It "
                       "says nothing about the next hour: a storm detected now may already be moving "
                       "away. The feed was empty when measured, which the layer's own description calls "
                       "the normal case, so an empty sky is reported as a true answer rather than a "
                       "failure. It depends on the same GCOP relay as the monsoon warnings. This is "
                       "PMD's detection network and has nothing to do with the sidebar's separate EFFIS "
                       "lightning raster, which the board does not read.",
             "cites": ["WMO (2018) Guide to Instruments and Methods of Observation (WMO-No. 8), "
                       "Volume III, on lightning detection",
                       "WMO Register of Alerting Authorities, entry for Pakistan Meteorological "
                       "Department",
                       "NCOP rule: the Advisory and Warning strike counts, and the refusal to go "
                       "Severe on a storm whose damage is counted in other lanes"]},
            {"what": "PMD NWFC station observations",
             "data": "PMD's National Weather Forecasting Centre station feed, 56 stations (the "
                     "sidebar's NWFC Station Observations layer)",
             "refresh": "Every 30 minutes on the board - deliberately slow, because while PMD's own "
                        "site is unreachable this source contributes no level and each attempt costs "
                        "about 2.5 seconds waiting for a Cloudflare challenge",
             "formula": "When PMD's own NWFC answers, measured 24-hour rainfall is put on the board's "
                        "rain bands, but only for stations the weather-station row does not already "
                        "carry, matched by coordinate to two decimal places. While the endpoint is "
                        "serving NCOP's fallback instead, it raises nothing and reports why.",
             "limits": "Measured on 9 December 2026, this feed was a STRICT SUBSET of what the board "
                       "already had: all 56 stations matched a station already on the board by name and "
                       "55 of 55 by coordinate, with identical source strings. The reason is in the "
                       "feed's own metadata - weather.gov.pk is challenging this server with Cloudflare, "
                       "so the endpoint falls back to NCOP's own SYNOP and METAR collection, which the "
                       "weather-station row already reads. Letting it raise levels would count the same "
                       "observations twice and inflate confidence in them. If the board has not yet "
                       "learned which stations it already holds, this source adds nothing rather than "
                       "risk the duplication, because an empty comparison means 'not known', not "
                       "'no overlap'. Asking PMD to allow NCOP's address would turn this into a real "
                       "second route to PMD's own observations.",
             "cites": ["WMO (2018) Guide to Instruments and Methods of Observation (WMO-No. 8), "
                       "Volume I, for the surface observations these stations report",
                       "WMO Register of Alerting Authorities, entry for Pakistan Meteorological "
                       "Department",
                       "NCOP measurement, 9 December 2026: 56 of 56 stations by name and 55 of 55 by "
                       "coordinate already present in the board's station row",
                       "NCOP rule: a source that duplicates another raises nothing, and an unknown "
                       "overlap is treated as total"]},
        ],
    },
    {
        "group": "The alert inbox: four feeds, one row per event",
        "note": "The inbox reads sources that overlap ON PURPOSE. World Natural Disasters is an "
                "aggregator that already merges USGS, EMSC, GDACS, NASA EONET and FIRMS, "
                "NOAA/NWS, the WMO Alert Hub, MeteoAlarm and ReliefWeb; GDACS and USGS are then "
                "read DIRECTLY as well, so the room sees the primary agency's own record - its "
                "official alert level, its magnitude, its link - and not only an aggregator's "
                "copy of it. The cost of that is the same earthquake arriving three times, which "
                "in an operations room is worse than useless: it inflates how much appears to be "
                "happening and buries the events only one source saw. So the feeds are merged "
                "into one entry per real incident, carrying the list of sources that reported "
                "it - which is the more useful fact anyway, because several independent sources "
                "agreeing is a stronger signal than one. Nothing in the inbox sets a district's "
                "level; it raises attention only.",
        "rows": [
            {"what": "Merging the same event across feeds",
             "data": "Every event record from World Natural Disasters, GDACS and USGS inside the "
                     "region World Natural Disasters itself covers",
             "refresh": "Each board build, in memory. GDACS and USGS are cached for 10 minutes; "
                        "the aggregator is read in process and shares the 5-minute cache the map "
                        "layer already fills.",
             "formula": "This is record linkage and follows its standard three steps. BLOCKING: "
                        "records are bucketed by hazard kind and calendar day, each also entered "
                        "against the day either side so an event at 23:58 still meets the same "
                        "event timestamped 00:03, and only records inside a bucket are compared. "
                        "Measured 16 December 2026 at the live scale - about 160 records over 3 "
                        "days - that compares 13.8% of all possible pairs, and the saving grows "
                        "with the set (4.5% at 600 records, 2.2% at 1,200). COMPARISON: only "
                        "records from DIFFERENT feeds are compared, and a pair must agree on "
                        "every field of its rule. Earthquakes: origin time within 90 s, "
                        "epicentres within 100 km, magnitudes within 0.5. Everything else: same "
                        "kind, start within 24 h, within 150 km. MERGE: matching pairs are "
                        "unioned, so where two feeds each match a third all three become one "
                        "entry. The primary agency speaks for the merged event and the "
                        "aggregator is listed as corroboration, naming whom it was quoting.",
             "limits": "A fixed space-time window CANNOT tell a duplicate from an aftershock - "
                       "both are close in space and time, which is why the nearest-neighbour "
                       "method exists. Three things keep it tolerable and none removes the risk: "
                       "only records from different feeds are compared, magnitudes must agree to "
                       "within 0.5, and every row names what was merged. In a dense aftershock "
                       "sequence this will occasionally put two real earthquakes in one row. The "
                       "windows are wider than a catalogue-merge tool would use (60 s / 50 km) "
                       "because these are LIVE feeds that republish a refined origin time "
                       "minutes later and aggregators often carry a rounded epicentre. PMD "
                       "warnings are deliberately NOT merged into the event groups: a warning "
                       "says what is expected and an event record says what happened, so "
                       "collapsing one into the other would claim the event occurred.",
             "cites": ["Fellegi & Sunter (1969), J. Amer. Statist. Assoc. 64(328), 1183-1210 - "
                       "the theory of record linkage; the conjunction used here is its agreement "
                       "pattern with weights of 0 and 1",
                       "Christen (2012), Data Matching, Springer - blocking, comparison and "
                       "classification, and why blocking is what makes linkage affordable",
                       "Vorobieva et al. (2022), Front. Earth Sci. 10, doi:10.3389/feart.2022.820277 "
                       "- that a space-time window confuses duplicates with aftershocks",
                       "OASIS Common Alerting Protocol v1.2, the <incidents> element - a standard "
                       "whose stated purpose is collating multiple messages about one incident",
                       "NCOP rule: the 90 s / 100 km / 0.5 windows, and refusing to merge a "
                       "warning with an event"]},

            {"what": "How long a hazard stays in the inbox",
             "data": "The same merged events, with the most recent update any feed gave each one",
             "refresh": "Each board build",
             "formula": "The cut-off is PER HAZARD, because one window is wrong in both "
                        "directions - a magnitude-5 earthquake is news for hours and a drought "
                        "for months. Measured against GDACS's own regional list on 16 December "
                        "2026, a single flat window was absurd either way: at 3 days it kept 1 "
                        "of 41 alerts, at 90 days it kept cyclones that had ended seven weeks "
                        "earlier. Each window is instead that hazard's documented operational "
                        "life. Earthquake and wildfire 7 days (USGS issues aftershock forecasts "
                        "at 1 day, 1 week, 1 month and 1 year, and the first week carries most "
                        "of the aftershock probability and the active response; NASA FIRMS and "
                        "EFFIS detect active fire daily). Cyclone 14 days (a tropical cyclone's "
                        "lifetime is days to about a fortnight). Flood 30 days. Volcano and "
                        "drought 90 days (eruptive episodes run weeks to months, which is why "
                        "the Smithsonian reports them weekly; drought is defined on monthly "
                        "timescales, and 3 months is the standard agricultural-drought SPI "
                        "scale). An event is kept while the most recent thing any feed said "
                        "about it is inside its own window; a record with no time at all is "
                        "kept, because dropping it would hide it silently.",
             "limits": "GDACS publishes no statement of how long its own alerts stay active - "
                       "that was looked for and not found - so NONE of these windows is a GDACS "
                       "rule, and none of them is fitted to Pakistani data. They are the "
                       "hazard's physical and operational life, which is a different claim and a "
                       "weaker one. The effect is visible: GDACS keeps long-running alerts "
                       "listed for years, and one drought in the feed on 16 December 2026 had "
                       "started in 2022. Recency is therefore the last UPDATE, not the start, so "
                       "a long-running alert touched today is current and one touched in 2022 "
                       "is not.",
             "cites": ["USGS aftershock forecast horizons (1 day, 1 week, 1 month, 1 year)",
                       "WMO Standardized Precipitation Index User Guide, WMO-No. 1090 - SPI at "
                       "1, 3, 6 and 12 months; 3 months is the agricultural-drought scale",
                       "Smithsonian Institution Global Volcanism Program weekly activity reports",
                       "NASA FIRMS and the EU Copernicus EFFIS - daily active-fire detection",
                       "NCOP rule: the per-hazard windows, and that GDACS states no duration "
                       "of its own"]},
        ],
    },
    {
        "group": "Does a second model agree?",
        "note": "Until December 2026 rain was cross-checked against four other models while cold, "
                "heat and wind rested on ECMWF IFS alone - and wind had never been scored at all. "
                "Three more models now read them - NOAA GFS board-wide, PMD's own WRF and NOAA "
                "GEFS on the temperature lanes - and a six-centre meteogram is available for "
                "any one district. Snow was the last weather lane with no real second model, "
                "because the four models on the rain lane are compared on TOTAL precipitation and "
                "\"rain or snow as water agrees\" is not the statement \"it will snow\"; snow now "
                "has one for its FORM and one for WHETHER IT SNOWS AT ALL, and a measured refusal "
                "for how much. None can set a level: two models agreeing is not an "
                "observation. What they can do is say how settled a forecast is, which is the "
                "standard use of ensemble spread (WMO-No. 1091, 2012) and the reason more than one "
                "centre is worth carrying at all (Hagedorn, Doblas-Reyes & Palmer 2005, Tellus A "
                "57(3) 219-233; Park, Buizza & Leutbecher 2008, QJRMS 134(637) 2029-2050, on "
                "TIGGE; Bougeault et al. 2010, BAMS 91(8) 1059-1072).",
        "rows": [
            {"what": "How the models are combined: the ensembling rule itself",
             "data": "Every model this group lists, after each has been graded on NCOP's own bands "
                     "over NCOP's own district raster - ECMWF IFS, NOAA GFS, NOAA GEFS, PMD WRF, "
                     "Environment Canada GDPS and Meteoblue, per lane as each lane's rows set out",
             "refresh": "Each board build, in memory, from models already fetched. Combining them "
                        "costs no extra request.",
             "formula": "This is a POOR MAN'S ENSEMBLE - separate deterministic forecasts counted "
                        "as members, not a single centre's perturbed run - and it is combined by "
                        "COUNTING members, never by averaging fields. Averaging would invent a "
                        "forecast no centre issued and would smear a sharp rain band across the "
                        "districts either side of it. The arithmetic is one line: a member in ECMWF's "
                        "own band is an AGREEMENT (+0.08), one band away is half of one (+0.04 - on "
                        "the rain lane a full one, because that lane is graded on rain-or-snow as "
                        "water, where a single band is already coarse), and a member that sees "
                        "nothing above Normal while NCOP is at Advisory or worse is a DISAGREEMENT "
                        "(-0.12). The terms are ADDED, one per member, and confidence is multiplied "
                        "by 1 + their sum, then clamped to 0.30-0.95. Adding rather than "
                        "multiplying is itself a choice: three agreeing models must count for more "
                        "than one, where three factors multiplied together would compound. "
                        "Three design choices follow from the published work and each is deliberate. "
                        "(1) The result moves CONFIDENCE and never the level, because the agreed "
                        "spread of an ensemble is a statement about uncertainty, not an observation "
                        "(WMO-No. 1091). (2) Disagreement weighs MORE than agreement (0.12 against "
                        "0.08), because members share physics, boundary data and often ancestry, so "
                        "agreement is partly correlated error while a lone objection is new "
                        "information (Knutti, Masson & Gettelman 2013). (3) Raising a hazard "
                        "ECMWF does not see needs TWO members, and then takes the LOWER of the two "
                        "highest levels - a majority, read down. The clamp means no amount of "
                        "agreement ever reaches certainty.",
             "limits": "The members are NOT independent, so the counts are not a probability and "
                       "must not be read as one: three agreeing models can be wrong together, and "
                       "the share of centres agreeing is at best a rough frequency (Ebert 2001). "
                       "The weights were reasoned, not fitted - no Pakistani verification archive "
                       "long enough to fit them on is published - so the one claim the board makes "
                       "for them is the direction, not the size. Members are not equal and are not "
                       "pretended to be: where a model has a MEASURED bias on a lane the lane is "
                       "asymmetric about it, which is why a warm-running model gets only -0.04 for "
                       "being quiet about frost but +0.12 for being colder than ECMWF anyway. "
                       "Adding members has falling returns and can hurt: a weak member dilutes a "
                       "strong one, which is the measured reason Meteoblue may now only agree on "
                       "snow and never object, and the reason this board carries six models rather "
                       "than every feed it could reach (Weigel, Liniger & Appenzeller 2008). A lane "
                       "with one model gets no agreement term at all, and the board says 'one "
                       "model's opinion' rather than filling the gap.",
             "cites": ["WMO-No. 1091 (2012), Guidelines on Ensemble Prediction Systems and "
                       "Forecasting - spread as a confidence statement, not a level",
                       "Ebert (2001), Mon. Wea. Rev. 129(10), 2461-2480 - the poor man's ensemble, "
                       "and what counting members can and cannot be read as",
                       "Krishnamurti et al. (1999), Science 285(5433), 1548-1550 - combining "
                       "separate centres' forecasts beats any one of them",
                       "Hagedorn, Doblas-Reyes & Palmer (2005), Tellus A 57(3), 219-233 - why, and "
                       "what the gain depends on",
                       "Weigel, Liniger & Appenzeller (2008), QJRMS 134(630), 241-260 - when "
                       "another member makes a combination worse",
                       "Knutti, Masson & Gettelman (2013), Geophys. Res. Lett. 40(6), 1194-1199 - "
                       "shared ancestry, and why agreement counts for less than it looks",
                       "NCOP rule: the weights, the clamp and the two-member floor"]},

            {"what": "NOAA GFS as the board-wide second model",
             "data": "NOAA GFS 0.25 deg through Earth Engine (NOAA/GFS0P25), read by NCOP's own "
                     "district machinery: lowest temperature, heat index, strongest gust, mean "
                     "temperature and total precipitation, eight days ahead",
             "refresh": "Each board build, from whichever GFS run already reaches day 8 (steps run "
                        "hourly to +120 h and three-hourly to +384 h). It costs no external quota.",
             "formula": "The point of reading it this way is comparability. GFS is graded on the SAME "
                        "bands, by the SAME area rule - the worst band covering at least a tenth of "
                        "the district - and for heat by the SAME Rothfusz regression as ECMWF. Where "
                        "the two agree on the band, confidence rises 8%; within one band, 4%; where "
                        "GFS sees nothing at all and NCOP is at Advisory or worse, it falls 12%. It "
                        "never changes a level and never raises a hazard of its own.",
             "limits": "GFS publishes no snowfall band and no CAPE band in this collection, so snow "
                       "and thunderstorms get no second opinion here and the board says so rather "
                       "than deriving one. Total precipitation is NOT compared with the board's rain "
                       "lane, because that lane has the snow taken out and GFS has no snow field to "
                       "subtract - on 10 December 2026 that difference was 10.4 mm in Skardu, all of "
                       "it snow.",
             "cites": ["NOAA Global Forecast System 0.25 deg, via Google Earth Engine "
                       "(NOAA/GFS0P25)",
                       "Rothfusz (1990), NWS Technical Attachment SR 90-23 - the heat index "
                       "regression both models are read through"]},

            {"what": "How often the second model actually agrees",
             "data": "GFS 00Z against the same day's IFS run over 1,304 district-days (163 "
                     "districts, 8 days), measured 10 December 2026",
             "refresh": "Measured once and published; re-measure when either model changes.",
             "formula": "Agreement is reported CONDITIONED on at least one of the two models being "
                        "above Normal, because unconditional agreement over a dry Pakistan says "
                        "almost nothing - the same trap that once scored this board's rain at "
                        "99.97%. Conditional agreement on the same band: lowest temperature 52.6% "
                        "(90.2% within one band) · mean temperature 78.0% · heat index 68.8% · "
                        "gusts 9.4% (93.8% within one band) · rain 38.8%.",
             "limits": "Two findings carry real weight. GUSTS: when either model raises a gale the "
                       "two pick the same band 9.4% of the time, with a correlation of 0.557 - a "
                       "wind level on this board is almost always one model's opinion, which is now "
                       "a published number where the Accuracy tab said 'unscored'. COLD: the "
                       "correlation is 0.986 but GFS runs +2.47 degC WARMER on the night minimum, "
                       "and ECMWF already has a measured warm bias of +0.26 to +0.76 degC against "
                       "reanalysis - so GFS under-calls frost by more. The cold lane is therefore "
                       "deliberately asymmetric: a warmer, quieter GFS barely moves confidence, "
                       "while a GFS colder than ECMWF counts for more than a match. Treating the "
                       "two directions alike would have quietly talked the board out of frost "
                       "warnings.",
             "cites": ["Wilks (2019), Statistical Methods in the Atmospheric Sciences, 4th ed., "
                       "ch. 9 - the verification method",
                       "Jolliffe & Stephenson (2012), Forecast Verification, 2nd ed. - why a rate "
                       "without its base rate is uninterpretable"]},

            {"what": "PMD WRF and NOAA GEFS on the temperature lanes",
             "data": "PMD Monitor's WRFPRS 2 m temperature (about 5.6 km, hourly, roughly three "
                     "days) and the per-district GEFS ensemble-mean temperatures NCOP already "
                     "computes for the Weather Report (0.25-0.5 deg, out to 25 days)",
             "refresh": "WRF once an hour, from the newest run, cached per run on disk; its warped "
                        "GeoTIFFs are the same files the sidebar's 2m Temperature layer renders, so "
                        "a step either one has fetched is free to the other. GEFS costs one "
                        "dictionary read - measured: its district list is the SAME 163 districts in "
                        "the SAME order as the board's.",
             "formula": "For each UTC day WRF's hourly frames are reduced per pixel to that day's "
                        "minimum and mean, then read onto the board's own district raster and put on "
                        "the board's own thresholds. Each model contributes ONE term to confidence, "
                        "added the way the rain consensus already adds them (+0.08 for the same "
                        "band, +0.04 within one, -0.12 for seeing nothing), so three models agreeing "
                        "counts for more than one. Cold is asymmetric by measurement, per model: a "
                        "model measured to run warm on frost gets only -0.04 for being quiet and "
                        "+0.12 for being colder than ECMWF anyway, because that pushes against its "
                        "own bias; a model with no measured warm bias gets neither discount.",
             "limits": "Measured 11 Dec 2026 against the same day's IFS run, both sides read as the "
                       "district MEAN on NCOP's bands - these two publish a mean, not a grid the "
                       "area rule can be re-run over, so their figures are not directly comparable "
                       "with the GFS rows. On the lowest temperature WRF picked the same band 54.3% "
                       "of the time when either model was above Normal (89.7% within one) over 326 "
                       "district-days, at a bias of only +0.35 degC - the one model here that does "
                       "NOT run warm on frost, where GFS is +2.47 and GEFS +2.85. That is what a "
                       "5.6 km grid buys: it resolves the valley floors a 25 km grid averages "
                       "together with the ridges above them, and cold air pools on valley floors. "
                       "WRF reaches only two full days: a day needs 20 of its 24 hours before it is "
                       "reported at all, because taking the minimum from 00-06 UTC alone - the "
                       "hours around a Pakistani sunrise, which looked like enough - measured "
                       "+2.35 degC too warm on 11 Dec and up to +6.1 degC too warm in one district. "
                       "GEFS is an ensemble MEAN, which flattens extremes, and the run it was "
                       "measured against was itself 10 days old; a run more than two days old is "
                       "shown in the Sources tab and not used. NOT integrated, measured and "
                       "rejected: the 24-hour Extreme Low and High Temperature layers (GDFS TMIN2M "
                       "and TMAX2M) published 13 and 17 frames over nine days at irregular hours "
                       "with NO frames at all for 14 or 15 December, and do not state the 24-hour "
                       "window they apply to. They are good map layers and a bad daily series.",
             "cites": ["PMD Monitor model service (WRFPRS), Pakistan Meteorological Department",
                       "Mass et al. (2002), BAMS 83(3), 407-430 - what a finer grid does and does "
                       "not buy a forecast",
                       "Hagedorn, Doblas-Reyes & Palmer (2005), Tellus A 57(3), 219-233 - why a "
                       "multi-model set beats its best single member"]},

            {"what": "A second model for snow: is it snow, and does anyone else expect it",
             "data": "PMD Monitor's WRFPRS 3-hourly precipitation (HOURTPE) sorted by its own "
                     "hourly 2 m temperature on the same ~5.6 km grid; and the daily snowfall "
                     "every one of ECMWF, NOAA GFS, DWD ICON, Environment Canada GEM, UK Met "
                     "Office and JMA publishes for each district centre",
             "refresh": "WRF once an hour per run, cached on disk; the warped GeoTIFFs are shared "
                        "with the sidebar's 3h Precipitation and 2m Temperature layers, so each "
                        "warms the other's cache - measured 7.4 s for three full days on a warm "
                        "cache and 0.011 s from the cached document. The six centres are ONE "
                        "request for all 163 districts, 1.5 s and about 150 kB, cached three hours.",
             "formula": "Each 3-hour block of WRF precipitation is split into snow and rain by the "
                        "share of ITS OWN three hours at or below 1.0 degC (Jennings et al. 2018), "
                        "rather than switched on or off by a daily mean - a day averaging 3 degC "
                        "can still snow before dawn, and in these valleys it does. WRFPRS publishes "
                        "a frame every hour but each is a ROLLING three-hour total, so only the "
                        "eight blocks ending 03, 06 ... 00 UTC tile a day; VERIFIED against the "
                        "24-hour total for 12 Dec 2026 at a bias of 0.000 mm and r 1.0000 (summing "
                        "all 24 hourly frames instead would treble the day's rainfall). A day is "
                        "dropped unless all eight blocks are present. Confidence then takes one "
                        "ADDED term per check, on the same scale as the other lanes: +0.08 where "
                        "WRF agrees the precipitation falls as snow, -0.12 where WRF has the same "
                        "precipitation falling as rain, +0.08 where two or more of the five other "
                        "centres also expect snow (+0.04 more where four or five do), and -0.12 "
                        "where none of them does.",
             "limits": "It never sets a level, never changes a number and never adds an entry, and "
                       "each of those refusals was measured. Measured 11 Dec 2026: the FORM is the "
                       "strongest agreement anywhere on this board - WRF's share of the day's "
                       "precipitation falling as snow matched ECMWF's at r 0.928 over 29 "
                       "district-days where both had at least 1 mm, offset +4.9 percentage points, "
                       "and the two agreed on whether the day was MOSTLY snow 96.6% of the time. "
                       "WHETHER IT SNOWS AT ALL also holds: over 1,141 district-days, two or more "
                       "of the five other centres agreed on 61.5% of the days ECMWF had snow and "
                       "on 1.1% of the days it did not, a 56-fold separation; per centre, detection "
                       "ran 27-63% and false alarms 4-30%, UKMO strongest and GFS driest. HOW MUCH "
                       "SNOW is refused: where both models have snow the amounts barely correlate "
                       "at all - r 0.164 GFS, 0.162 ICON, 0.164 GEM, -0.014 UKMO, 0.024 JMA on "
                       "21-49 district-days each, and PMD WRF's own snow amount is no better "
                       "(19.6% same band, r 0.323) because it inherits WRF's disagreement with "
                       "ECMWF about the total precipitation underneath it. GDPS snow failed the "
                       "same test earlier at r 0.15-0.40. Five independent centres and two "
                       "Pakistan-specific models failing together is the answer, not a small "
                       "sample. The five centres are read at the district CENTROID, a point, while "
                       "the board's level is the worst band over a tenth of the district's AREA - "
                       "which is the other reason they are only ever asked the yes/no question. "
                       "CORRECTED here: Meteoblue's tile-read snow band used to answer the form "
                       "question on its own and take 15% off the confidence of every snow entry it "
                       "saw, and it had never been measured. It was measured: 0 agreements against "
                       "36 misses over 489 district-days, a detection rate of 0.0%, while ECMWF "
                       "crossed the same 2 cm threshold under the same area rule on 7.4% of them. "
                       "That penalty is gone and Meteoblue may now only agree, never object.",
             "cites": ["Jennings, Winchell, Livneh & Molotch (2018), Nature Communications 9:1148 - "
                       "the Northern-Hemisphere rain-snow air-temperature threshold, median 1.0 degC",
                       "PMD Monitor model service (WRFPRS HOURTPE and TEM), Pakistan Meteorological "
                       "Department",
                       "WMO-No. 1091 (2012), Guidelines on Ensemble Prediction Systems and "
                       "Forecasting - reading the share of centres that agree as a probability",
                       "Mass et al. (2002), BAMS 83(3), 407-430 - why a 5.6 km model is worth "
                       "keeping for terrain-driven precipitation"]},

            {"what": "Which roads and which ground the hazard lands on, per district (screening)",
             "data": "The Snowfall district report's own road model, sliced to one district: the "
                     "GCOP national road table (NHA) - national highways and motorways, 11,363 km - "
                     "sampled every 500 m into 66,737 points, each carrying terrain sampled once "
                     "from SRTM 90 m through Earth Engine (height, the mean hillside slope within "
                     "300 m, hollowness, and snow-slide release ground), together with ECMWF IFS "
                     "daily snowfall read at each point from its own 0.25 deg cell. Beside the "
                     "national table, OpenStreetMap's WHOLE vehicle network for Pakistan - 613,023 "
                     "km, fifty-four times as much road, with 94,141 km carrying a surface tag - "
                     "held per 2.8 km exposure pixel with NCOP's people, settlements, buildings, "
                     "bridges, schools, health centres, airports, railway stations and seaports. "
                     "For the ground itself, the 1.7 km national terrain grid: snow-slide release "
                     "ground and the mean hillside slope that rates landslide ground, and for fog "
                     "the Fog Stability Index on the forecast's own cells. And, since 14 December "
                     "2026, a SECOND rateable network beside the national one: OpenStreetMap's "
                     "through-traffic roads, sampled every 500 m along each way's own length and "
                     "carrying the same nine SRTM 90 m terrain fields at the same radii. That "
                     "network was deepened on 29 December 2026, when the sheets began naming the "
                     "individual stretches a hazard reaches: tertiary roads were added to the "
                     "trunk, primary and secondary ones, taking it from 67,021 km to 161,159 km "
                     "of the 627,623 km of vehicle road in the country - a quarter of it rather "
                     "than a tenth - at about 322,000 sampled points.",
             "refresh": "Nothing is computed for this. The classes are already in the Snowfall "
                        "report that the board's snow lane fetches anyway, and the terrain is "
                        "cached with the network on disk, so no Earth Engine call is made at "
                        "request time. One district-day is sliced on demand when an operator turns "
                        "the layer on - measured 0-48 ms and, since the network gained its tertiary "
                        "roads on 29 December 2026, 7.6 kB gzipped for the median district, 24.7 "
                        "at the 90th percentile and 51.8 for Lahore, the worst in the country. "
                        "Every rated stretch is sent rather than the longest few hundred: the "
                        "stretches a cap sheds are the SHORTEST ones, so capping Lahore at 400 "
                        "removed 64% of its affected roads from the map and saved 5.8 kB. Every layer of one hazard comes from ONE fetch "
                        "and ONE map source, so a second toggle costs nothing. The zone drawings "
                        "are PNGs of 0.1-3.7 kB built from the district's own cells, and the "
                        "per-day hazard zones are held as two packed bit planes per forecast frame "
                        "(98 kB a frame, under 0.9 MB for a whole report) rather than as grids.",
             "formula": "Seven hazards rate the road, and all seven read a class the district "
                        "report has ALREADY computed for every point - the module holds no "
                        "threshold of its own, which is what keeps the card and the map from "
                        "drifting apart. Water over roads and ice on roads were added on 29 "
                        "December 2026; both were being rated at every road point all along and "
                        "simply had no card to be drawn on, which is why they cost 11-20 ms and "
                        "no fetch. The road class is ECMWF's new snow in water equivalent at the road point: "
                        "1 mm slippery, 5 slow (chains or 4x4 needed), 10 likely closed on high "
                        "stretches, 20 blocked, on FHWA's snowfall-rate impact bands; stretches "
                        "above 2,000 m at slow or worse are counted separately because NHA closes "
                        "passes first. The snow-slide screen needs BOTH release ground - at least a "
                        "fifth of the land within 1 km sloping 25-50 deg, with ground reaching "
                        "2,500 m in that kilometre, scored on slope (peaking 30-45 deg), height, "
                        "aspect and hollowness and split low / medium / high on natural breaks - "
                        "AND a critical new-snow load over three days: 30 mm w.e. on ground rated "
                        "medium or high, or 10 mm where it is rated high, which is EAWS/Varsom's "
                        "30-50 cm and 10-20 cm at the ~100 kg/m3 density of fresh snow (Judson & "
                        "Doesken 2000). New snow alone is never enough and steep ground alone is "
                        "never enough. Consecutive points of the same road at the same class are "
                        "merged into one line, and a line is never drawn across a gap in the "
                        "sampling. LANDSLIDES read rain instead: 10 mm wet, 25 water on the road "
                        "in places, 50 floods and slides likely on steep stretches, 100 many roads "
                        "cut; and the advisory is an intensity-DURATION question, the day's rain, "
                        "the two-day and the three-day accumulation each against the threshold for "
                        "their own duration (Caine 1980; Guzzetti 2008; and for the Himalaya Dahal "
                        "& Hasegawa 2008's I = 73.90 D^-0.79), with a Warning needing the threshold "
                        "exceeded ON ground rated steep - under 15 deg gentle, 15-25 moderate, 25 "
                        "and over steep. FOG reads the Fog Stability Index at dawn behind a 94% "
                        "relative-humidity gate, under 31 high chance and 31-55 moderate. What is "
                        "inside a zone is counted by splitting each 2.8 km exposure pixel's weight "
                        "by the SHARE of its own area in each hazard class, not by reading the "
                        "nearest 1.7 km cell: the two were measured up to 15.7% apart on a "
                        "district's people and cost the same.",
             "limits": "A SCREENING assessment, not an observation and not a closure. NCOP carries "
                       "no live road-closure feed, so every class is what a forecast amount implies "
                       "for a road: a road crossing a susceptible stretch is not a closed road, and "
                       "the wording says 'potentially susceptible' and 'likely' throughout. The "
                       "snow-slide layer says where to look first, never that an avalanche will "
                       "run - NCOP holds no inventory of past avalanche paths to validate it "
                       "against, and a terrain screen without one identifies release ground, not "
                       "runout onto a specific kilometre of road. Snow is read at the road point "
                       "from a 25 km forecast cell, which cannot tell one valley from the next. "
                       "Only the national network is NAMED, so a district can show no susceptible "
                       "national road and still be cut off - six fog-prone districts, Bhakkar, "
                       "Layyah, Mianwali, Narowal, Sialkot and Khushab, carry no national road "
                       "point at all, which is why the kilometres beside the names count every "
                       "road OpenStreetMap holds - and why OpenStreetMap's trunk, primary and "
                       "secondary roads are now rated too, by the same function and the same "
                       "thresholds, reaching all 163 districts and all 47 that the national table "
                       "never enters. Those names are COMMUNITY names, not NHA codes, so they are "
                       "reported as a separate network and never added into the national total. "
                       "Tertiary roads joined them on 29 December 2026 because the question "
                       "changed from REACH, which trunk/primary/secondary had already answered, "
                       "to DEPTH, now that a sheet names the stretch rather than the district: "
                       "the fog belt is flat, densely roaded Punjab, where a tertiary road "
                       "carries real traffic. Unclassified, residential and service roads stay "
                       "drawn and counted but unrated - they hold 2.3 million sampled points, and "
                       "a lane between two fields is not something a 25 km forecast cell can say "
                       "anything useful about. The landslide thresholds are TRANSFERRED from "
                       "the Nepal Himalaya and global compilations; no Pakistani threshold has "
                       "been published, and that is the weakest link in the chain. Fog is a "
                       "forecast of conditions that favour fog, never a visibility measurement: "
                       "where a station is measuring visibility the board's fog lane leads with "
                       "that instead, and the index is not computed at all where the ground rises "
                       "above the 850 hPa level, so the share of each district it can assess is "
                       "published with it rather than letting a mountain read as a clear night. "
                       "Fog is also the one of these four whose kilometres are read for the WHOLE "
                       "country at once, so that the outlook and the alert sheets can say what a "
                       "snow or snow-slide alert has always said - which roads it lands on. For "
                       "fog the wider network is not an optional extra there: measured on the "
                       "28 Dec 2026 12Z run, the national table carried 187 km of high-chance fog "
                       "on day 0 and NOTHING on days 3 and 4, while OpenStreetMap's trunk, primary "
                       "and secondary roads carried 2,397 km, 333 km and 953 km on those same days, "
                       "because the winter fog belt is exactly where the national table is "
                       "thinnest. A figure under about ten kilometres is counted but not written "
                       "into a sentence: the index is computed on a 25 km cell, so below that the "
                       "only honest location is the district, which the sentence already names. "
                       "The ground "
                       "(static), the day (dynamic) and what is spatially on it (exposure) are "
                       "reported as three separate quantities and never added together; the "
                       "people, schools and health centres shown beside the kilometres are the "
                       "report's AREA counts for the whole district, a different measurement, and "
                       "are labelled so.",
             "cites": ["FHWA Road Weather Management Program - How do weather events impact roads? "
                       "(speed and capacity loss by snowfall rate)",
                       "EAWS - avalanche problem 'new snow': critical load commonly 30-50 cm, and "
                       "10-20 cm in unfavourable conditions; slab release on 30-45 deg slopes",
                       "Judson & Doesken (2000), BAMS 81(7), 1577-1587 - the ~100 kg/m3 fresh-snow "
                       "density behind the water-equivalent to new-snow-depth conversion",
                       "Schweizer, Jamieson & Schneebeli (2003), Reviews of Geophysics 41(4):1016 - "
                       "snow avalanche formation and release slope angles",
                       "McClung & Schaerer (2006), The Avalanche Handbook, 3rd ed. - release zones, "
                       "track and runout",
                       "WMO-No. 1150 (2015), Guidelines on Multi-hazard Impact-based Forecast and "
                       "Warning Services - hazard, exposure and vulnerability stay separate"]},

            {"what": "River flood swaths: which rivers can reach a district",
             "data": "Pakistan's own published river flood envelopes - High, Medium and Low flood "
                     "magnitude for the Upper Indus, Lower Indus, Jhelum, Chenab, Ravi, Sutlej and "
                     "Kabul, 20 layers in all - from the GeoServer hydrological_global workspace, "
                     "the same layers the sidebar's flood-extent group draws. Beside them, the "
                     "Global Flood Database (MODIS, 250 m): 44 events that touched Pakistan "
                     "between 2003 and 2018. Exposure from WorldPop 2025 (census-anchored), GHSL "
                     "built-up surface, OpenStreetMap roads, bridges, schools and health "
                     "facilities, and the NHA national network.",
             "refresh": "Never at request time. Each of the 20 shapes was rasterised once on a 10x "
                        "subdivided grid, about 270 m, so a district gets the SHARE of every cell "
                        "the swath covers rather than a cell counted whole - 9.6 s for all 20, "
                        "with no Earth Engine call at all, into a 106 kB file rebuilt by hand. A "
                        "district card is 7.0-10.2 kB and under 30 ms cold, 0 ms after, with no "
                        "GeoServer request: the swaths themselves are vector tiles the browser "
                        "fetches for the viewport only, at most three rivers and nine layers, "
                        "because no district is reached by more than three.",
             "formula": "There is no formula and no forecast in this lane. It answers only which "
                        "rivers can reach a district, how wide the corridor is there, and what is "
                        "inside it; which swath applies today is the board's flood lane, from the "
                        "Flood Forecasting Division. The three severities are flood MAGNITUDES, "
                        "not probabilities, and they NEST - measured across all 163 districts and "
                        "every river, 3,097 comparisons with no exception, the Low swath never "
                        "exceeds the Medium and the Medium never exceeds the High - so the "
                        "smallest, yellow swath is the land that floods even in a modest flood, "
                        "the most often inundated ground, and not the safest. Rivers are listed "
                        "widest-swath-first. What is inside each is counted by splitting each 2.8 "
                        "km exposure pixel's weight by the SHARE of its own area inside the swath, "
                        "not by reading the nearest cell.",
             "limits": "A susceptibility map, not a forecast and not an observation: nothing on "
                       "this card says a river is rising today, and it does not move with the day "
                       "picker. NCOP has not been given the return periods behind High, Medium and "
                       "Low, so they are an order and not probabilities. The envelopes are also "
                       "incomplete: of the 50,945.5 km2 satellites saw flooded in Pakistan between "
                       "2003 and 2018, only 27% fell inside any of these 20 swaths, so water "
                       "outside a swath is normal. Trust varies sharply by river and is published "
                       "per river rather than averaged - the Upper Indus 61%, Lower Indus 59% and "
                       "Chenab 56% of their swath area has been seen under water, the Ravi about "
                       "27%, which says that swath is less TESTED, not safer. Jhelum publishes "
                       "only High and Low. The observed record is optical, so flooding under "
                       "monsoon cloud is missed, and it ends in 2018 - the 2022 flood is absent "
                       "from it entirely; a place with no record was not OBSERVED flooded, which "
                       "is not the same as not flooding. 102 of 163 districts are reached by no "
                       "envelope at all, and for those the card says so rather than reading as no "
                       "risk: Shigar is reached by none and has still been seen with 247.6 km2 "
                       "under water. None of this covers urban drainage failure, hill-torrent or "
                       "flash flooding away from a main stem, or dam and barrage operation.",
             "cites": ["Directive 2007/60/EC, Article 6 - flood hazard maps are drawn for low, "
                       "medium and high probability scenarios; cited for the PRACTICE of "
                       "publishing a flood hazard as an ordered set of envelopes",
                       "Tellman et al. (2021), Nature 596: 80-86 - the Global Flood Database used "
                       "for the observed record, and its own statement that optical sensors miss "
                       "flooding under cloud",
                       "Rentschler, Salhab & Jafino (2022), Nature Communications 13: 3527 - "
                       "counting people and assets INSIDE a flood hazard extent as the exposure "
                       "measure",
                       "WMO-No. 1072 (2011), Manual on Flood Forecasting and Warning - hazard "
                       "mapping and flood forecasting are separate products",
                       "WMO-No. 1150 (2015), Guidelines on Multi-hazard Impact-based Forecast and "
                       "Warning Services - hazard, exposure and vulnerability stay separate"]},

            {"what": "The six-centre meteogram, one district at a time",
             "data": "ECMWF IFS, NOAA GFS, DWD ICON, Environment Canada GEM, UK Met Office and JMA "
                     "GSM at the district centroid: the past seven days and the next eight, for "
                     "lowest and highest temperature, total precipitation, new snow, gusts and "
                     "CAPE; plus, from ECMWF alone, the chance of precipitation, how many hours it "
                     "falls for, humidity (daily average and afternoon low), dew point, strongest "
                     "sustained wind, the wind's dominant direction and cloud cover",
             "refresh": "On request, for the district an operator has opened, cached three hours. "
                        "Measured 11 Dec 2026 at about 9.6 kB and 2.2-2.9 s for the whole page. The "
                        "detail quantities are one extra request to ONE centre (1.6 kB, 0.6 s): "
                        "asking six centres for them would have multiplied the cost of the page for "
                        "no extra reading, because they are texture, not a model comparison.",
             "formula": "Six lines on one shared axis, ECMWF solid and the others dotted, over a "
                        "filled band between the highest and lowest centre each day - the band IS "
                        "the spread, which is what the page is for, and six crossing lines are not. "
                        "Chance of snow is the share of those same six centres forecasting at least "
                        "0.1 cm that day, which is how a probability is made from a set of models at "
                        "all, and it costs nothing extra because the snow series are already "
                        "loaded; the dashed line beside it is the share whose day sits at or below "
                        "the 1.0 degC rain-snow threshold of Jennings et al. (2018), which is why a "
                        "day can carry precipitation and no snow. The "
                        "reported spread is the gap between the highest and lowest centre on a "
                        "TYPICAL day (the median), not the widest day, so it can be compared with "
                        "the measured sampling floor below; the widest day is quoted beside it.",
             "limits": "This is a POINT at the district centroid, while the board's own levels are an "
                       "area rule. Running ECMWF through both samplings measured that gap over 1,304 "
                       "district-days: 2.12 degC on the night minimum - as wide as a whole cold band "
                       "- 3.01 degC on daily maximum, 8.00 km/h on gusts, 0.54 mm on rain and 0.26 "
                       "on snow. A spread smaller than that is sampling, not disagreement, and the "
                       "panel only flags real disagreement. Fetching this for all 163 districts was "
                       "measured at about 12,500 units against a free daily allowance of 10,000 - a "
                       "single refresh would exhaust the day, and it answered 429 when tried - which "
                       "is why it is per district and why the board-wide tier uses GFS instead. The "
                       "days before today are each centre's own ANALYSIS, not a gauge reading. Fresh "
                       "snow in centimetres is read on NCOP's millimetres-of-water bands, which "
                       "holds because fresh snow is about a tenth the density of water (measured: "
                       "bias -0.08, MAE 0.26). CAPE is the weakest panel: NCOP grades most-unstable "
                       "CAPE and the point service does not publish which CAPE it serves, measured "
                       "-72 J/kg apart, about a quarter of the first band.",
             "cites": ["Open-Meteo multi-model forecast API (CC BY 4.0), api.open-meteo.com",
                       "WMO-No. 1091 (2012), Guidelines on Ensemble Prediction Systems and "
                       "Forecasting - reading spread as uncertainty, and its limits",
                       "Jennings, Winchell, Livneh & Molotch (2018), Nature Communications 9, 1148 - "
                       "the rain-snow temperature threshold, near 1.0 degC in the mean and varying "
                       "by several degrees between regions"]},

            {"what": "The normal for the time of year (NASA POWER)",
             "data": "NASA POWER monthly climatology at the district centroid: mean temperature, "
                     "precipitation, humidity and 10 m wind speed, from MERRA-2 over January 2001 "
                     "to December 2025",
             "refresh": "Once per district per month of cache (a 25-year normal does not change), "
                        "measured at 2.0 kB and 1.0-1.5 s.",
             "formula": "Drawn as a long-dashed reference line on the panels it was measured on, so "
                        "an operator can see whether the week ahead is unusual at all - the "
                        "anomaly-against-normal framing every national service uses. POWER serves "
                        "OBSERVED and reanalysed meteorology and is never read as a forecast.",
             "limits": "MERRA-2 runs on a 0.5 x 0.625 degree grid, so one cell averages a valley "
                       "together with the ridges above it. Measured 11 Dec 2026, POWER's own DAILY "
                       "temperature against ECMWF's analysis for the same ten days at the same "
                       "points: Karachi +1.6, Lahore +2.0, Multan +1.4 and Quetta +0.4 degC - but "
                       "Gilgit -16.6, Chitral -18.3, Skardu -13.6 and Murree +8.1 degC. The error "
                       "runs BOTH ways and height alone does not predict it: Quetta at 1,658 m is "
                       "fine while Chitral at 1,498 m is 18 degC out. So every district is checked "
                       "against what the centres on its own page analysed for the past week, and a "
                       "cell more than 5 degC away is dropped with the reason shown rather than "
                       "drawn - a wrong normal is worse than none. POWER's T2M_MAX and T2M_MIN are "
                       "deliberately not requested: they came back as 29.63 and 1.30 degC for a "
                       "Lahore December and 50.61 and -1.17 for the year, which are the extremes of "
                       "the record and not the mean daily maximum and minimum, and POWER's own "
                       "longname does not say which it is.",
             "cites": ["NASA POWER climatology API (MERRA-2), power.larc.nasa.gov - free, no key",
                       "Gelaro et al. (2017), J. Climate 30(14), 5419-5454 - MERRA-2, including "
                       "its resolution and what that means over complex terrain",
                       "WMO-No. 1203 (2017), Guidelines on the Calculation of Climate Normals - "
                       "reading a forecast against a normal"]},
        ],
    },
    {
        "group": "Blowing dust",
        "note": "Dust is the coarse half of air pollution, and the board's air lane grades the AQI of "
                "PM2.5, which is the fine half. Measured on 21 December 2026, Gwadar carried 2,384 "
                "ug/m3 of dust and 1,632 ug/m3 of PM10 while its PM2.5 AQI said little. PMD issues "
                "its own dust-storm warnings, so without this lane the board could show a PMD dust "
                "warning while its own air lane stayed quiet.",
        "rows": [
            {"what": "How much dust is in the air",
             "data": "CAMS global atmospheric composition forecast through Open-Meteo's air-quality "
                     "API, about 45 km, one point per district centroid",
             "refresh": "Every board build, cached for an hour; one request for all 163 districts, "
                        "measured at 506 KB in 1.9 s",
             "formula": "The dust concentration averaged over the PKT day. 45 ug/m3 gives Watch, 150 "
                        "Advisory, 350 Warning and 700 Severe. The day MEAN is used rather than the "
                        "peak hour because the WHO figures the first two come from are 24-hour values.",
             "limits": "Graded on an absolute concentration, not on how unusual the day is for that "
                       "district. Local percentile bands were tried first and MEASURED to flag a fixed "
                       "share of days by construction - 63 to 73 of 163 districts whatever the weather "
                       "was doing - so they were rejected; the fire lane can be graded that way "
                       "because 'dangerous for this place and season' is its actual question, and for "
                       "a dust storm it is not. The WHO figures are for PM10 as a whole and are "
                       "applied here to the dust part of it, which makes an exceedance a stronger "
                       "statement than the guideline's, not a weaker one. Nothing in Pakistan measures "
                       "dust to check this against: the PM10 stations are in cities, far from the "
                       "Sistan corridor. At 45 km one centroid speaks for a whole district. In western "
                       "Balochistan dust is CHRONIC rather than episodic - Washuk was above the "
                       "guideline on 78 of 92 days - so those districts should be read as a standing "
                       "condition. And this is a concentration, not the visibility that actually "
                       "closes a road or an airstrip; the link between the two is not published here. "
                       "CAMS dust reaches about four whole days, not the week. A GRIDDED dust forecast was then "
                       "looked for and the board already had one: Earth Engine's copy of CAMS "
                       "carries dust optical depth at 550 nm, about 44 km, 3-hourly to 120 h, and it "
                       "is already a sidebar map layer. It is NOT read by this lane, deliberately. "
                       "Optical depth is a measure of the whole air COLUMN and this lane is a "
                       "SURFACE concentration, so dust carried high over a district raises the first "
                       "without raising the second, and putting the two on one ladder would let a "
                       "plume passing overhead read as a dust storm on the ground. The grid is also "
                       "SHORTER: measured 31 December 2026, the newest CAMS run in Earth Engine was "
                       "2026-12-29 12Z, about 50 hours old, so the dust layer served three frames - "
                       "today and two days - against this lane's seven.",
             "cites": ["WHO (2021) Global Air Quality Guidelines: particulate matter, ozone, nitrogen "
                       "dioxide, sulfur dioxide and carbon monoxide - PM10 24-hour AQG level 45 ug/m3 "
                       "and Interim Target 1 of 150 ug/m3",
                       "Copernicus Atmosphere Monitoring Service (CAMS) global composition forecast, "
                       "via Open-Meteo (CC BY 4.0)",
                       "NCOP rule (the 350 and 700 ug/m3 steps, and the choice of an absolute band "
                       "over a local percentile, measured on 21 December 2026)"]},
        ],
    },
    {
        "group": "Earthquakes, and the tsunami screen",
        "note": "NCOP has read the USGS realtime earthquake feed since the alert inbox was built, and "
                "it carries long-term seismic hazard in MHVRA. Neither of those tells an operator "
                "which districts were shaken on a given morning, how hard, or who lives there. That "
                "is what these two rows add. They introduce no new feed and no Earth Engine call: "
                "the same USGS client, cache and backoff the inbox already uses, and one vectorised "
                "pass over the district raster NCOP already holds.",
        "rows": [
            {"what": "How hard a district was shaken",
             "data": "USGS realtime earthquakes (magnitude, depth, epicentre) near Pakistan, magnitude "
                     "5.0 and above, last 24 hours; shaking computed on NCOP's own 0.025 deg district grid",
             "refresh": "Every board build; the USGS answer is cached for 10 minutes",
             "formula": "Modified Mercalli intensity per pixel from the Allen, Wald & Worden (2012) "
                        "hypocentral-distance equation, MMI = c0 + c1*M + c2*ln(sqrt(Rhyp^2 + r_m^2)), "
                        "r_m = m1 + m2*exp(M-5), plus an anelastic term beyond 50 km. The district's "
                        "level is then the board's usual rule: the worst band covering at least a tenth "
                        "of its area. MMI V-VI gives Watch, VI-VII Advisory, VII-VIII Warning, VIII+ Severe.",
             "limits": "The equation's own standard deviation is 0.82 to 1.19 MMI units - most of a whole "
                       "degree - and it is reported as confidence rather than hidden. It has no site term, "
                       "so a district on soft valley fill and one on rock at the same distance get the same "
                       "answer. It treats the rupture as a point, so it reads LOW for a long fault: the "
                       "2005 Kashmir earthquake, which broke about 75 km, comes out at Warning rather than "
                       "Severe. Below magnitude 5.0 no level is set at all, because that is outside the "
                       "published range. Hindu Kush earthquakes at 150-250 km depth are a subducting slab, "
                       "not active shallow crust, so the model is outside its class there; those are marked "
                       "and their confidence cut, and a proper slab model is the right fix. Above all, "
                       "intensity is what the ground did, not what the buildings did - Pakistan's building "
                       "stock is the missing half and NCOP does not hold it per district.",
             "cites": ["Allen, T. I., Wald, D. J. and Worden, C. B. (2012) Intensity attenuation for "
                       "active crustal regions, Journal of Seismology 16: 409-433 (MMI, hypocentral form)",
                       "USGS Earthquake Hazards Program realtime feed (public domain, no key)",
                       "NCOP rule (the MMI band edges, placed on the whole degrees of the scale and "
                       "checked against the 2005 Kashmir and 2013 Awaran earthquakes)"]},
            {"what": "Whether to go and ask about a tsunami",
             "data": "The same USGS records: magnitude, depth, position, and the oceanic tsunami flag",
             "refresh": "Every board build",
             "formula": "A magnitude 7.0+ earthquake no deeper than 70 km that either carries USGS's "
                        "oceanic tsunami flag or lies in the Makran subduction zone puts the districts "
                        "whose shoreline fronts the sea on Advisory, or Warning from magnitude 7.5. "
                        "Never Severe.",
             "limits": "This is a screen and not a forecast. No source model, no wave propagation, no "
                       "arrival time, no run-up and no inundation mapping - NCOP holds none of those. "
                       "USGS states in its own documentation that the flag 'does not indicate if a "
                       "tsunami actually did or will exist', so this can raise on an event that produces "
                       "none. Only PMD and the national tsunami warning arrangements may issue a warning, "
                       "which is why the lane is capped below Severe, the same refusal the drought lane "
                       "makes for an official declaration. On the Makran coast the warning time is "
                       "minutes to about an hour, so natural warning - long or strong shaking felt on the "
                       "coast, or the sea withdrawing - stands on its own and does not wait for this.",
             "cites": ["USGS ComCat documentation, `tsunami` event term",
                       "Makran subduction zone: the destructive tsunami of 28 November 1945",
                       "NCOP rule (the magnitude, depth and zone screen, and the cap below Severe)"]},
        ],
    },
    {
        "group": "Pakistan's coast",
        "note": "Pakistan has about 1,050 km of coastline and the Karachi divisions alone hold "
                "roughly 24 million people, but until December 2026 the board watched no coastal "
                "hazard at all. Two were added, both from feeds NCOP already had or that cost "
                "nothing. A third candidate - detecting cyclones forming out in the Arabian Sea - "
                "was measured and deliberately not built; the row below says why.",
        "rows": [
            {"what": "Rough seas off the coast",
             "data": "Open-Meteo Marine forecast: highest wave of the day at eight points just "
                     "offshore, from Gwadar round to Sir Creek, seven days ahead",
             "refresh": "Each board build. All eight points come back in ONE request, so the whole "
                        "lane costs a single call; the service is free and needs no key or quota.",
             "formula": "Wave height is put on the ladder using the WMO sea state code, not a local "
                        "choice: 1.25-2.5 m moderate → Watch · 2.5-4 m rough → Advisory · 4-6 m very "
                        "rough → Warning · over 6 m high → Severe. Each point speaks for the districts "
                        "whose shoreline it sits off. A cyclone far out in the Arabian Sea raises these "
                        "waves days before any landfall, which is what this lane is for.",
             "limits": "A wave forecast at a point a few kilometres offshore, not a surge height at a "
                       "particular jetty, and it says nothing about what the sea does once it is over "
                       "land. Districts that do not front the sea are not reported at all, even where a "
                       "bounding box would place them in the south. Measured across all eight points on "
                       "9 December 2026 the whole week sat at 0.2-1.3 m, which is Normal to Watch - the "
                       "ladder does not fire spuriously out of season.",
             "cites": ["WMO-No. 306, Manual on Codes Vol. I.1, Code table 3700 (state of the sea) - "
                       "slight 0.5-1.25 m, moderate 1.25-2.5, rough 2.5-4, very rough 4-6, high 6-9",
                       "Open-Meteo Marine Weather API (CC BY 4.0), marine-api.open-meteo.com"]},
            {"what": "The sea pushing up into the Indus delta",
             "data": "How much water the Indus passes below Kotri barrage, the last barrage above the "
                     "delta. Already fetched twice a day for the river-flood lane, so it costs nothing.",
             "refresh": "Twice a day with the rest of the Flood Forecasting Division feed",
             "formula": "Today's outflow against 13,813 cusecs, which is what a steady 10 MAF a year "
                        "works out to: below it → Watch · under 5,000 cusecs → Advisory · under 1,000 "
                        "→ Warning · nothing at all → Severe. In the dry season, when barrages "
                        "routinely pass nothing downstream, the level is held at Advisory. Reported "
                        "for Thatta, Sujawal and Badin.",
             "limits": "THE REQUIREMENT IS DISPUTED AND IS NOT PRESENTED AS SETTLED. Published "
                       "estimates of what the delta needs run from 8.7 MAF a year (the 2005 escapages "
                       "study) through 10 (Sindh's position) to 35 (IUCN Pakistan), and the 1991 Water "
                       "Apportionment Accord recognises a need for minimum escapages without fixing "
                       "any figure. 10 MAF is used as a benchmark and named as one. This is also a "
                       "flow measurement standing in for a salt measurement: NCOP has no salinity "
                       "gauge in the delta, so it reports the cause and not the effect. Measured on "
                       "9 December 2026 at 06:00 PKT: inflow 7,755 cusecs and falling, outflow ZERO.",
             "cites": ["Final Report of the International Panel of Experts (IPOE) for Review of "
                       "Studies on Water Escapages Below Kotri Barrage (2005)",
                       "Pakistan Water Apportionment Accord (1991), para 7 - recognises minimum "
                       "escapages below Kotri without fixing a quantity",
                       "PMD Flood Forecasting Division, daily barrage inflow and outflow"]},
            {"what": "Why there is no cyclone-formation hazard",
             "data": "NOAA Optimum Interpolation SST v2.1, 0.25° daily, shown as a map layer only",
             "refresh": "Daily, about 3 days behind real time",
             "formula": "None. Sea temperature is drawn on the map with the 26.5 °C line marked and "
                        "is given no level on the ladder.",
             "limits": "Warm water is fuel, not a forecast. The sea off Pakistan measured 26.91 °C on "
                       "6 December 2026 - already above the genesis threshold in midwinter - so a "
                       "level driven by sea temperature would read Warning on most days of the year "
                       "and warn of nothing. Genesis also needs light wind shear aloft, moist air at "
                       "mid-levels and a spin to start from. A real offshore cyclone tracker would "
                       "have to be validated against storms, and there was none to validate against, "
                       "so it was not built on guesswork. The board's offshore signal is the wave "
                       "forecast above instead. HYCOM sea-surface salinity was also tested as a "
                       "direct intrusion measurement and rejected: its newest image is 5 September "
                       "2024, 825 days old.",
             "cites": ["Gray (1968) Global View of the Origin of Tropical Disturbances and Storms, "
                       "Mon. Wea. Rev. 96, 669 - the 26.5 °C empirical genesis threshold",
                       "Dare & McBride (2011) Mon. Wea. Rev. 139, 3798 - the global SST threshold "
                       "re-tested against 40 years of best-track data"]},
            {"what": "How low the coast lies, and what defends it",
             "data": "FABDEM terrain model at 30 m for ground height; MODIS MOD44W and the JRC Global "
                     "Surface Water record to remove sea and creeks; year-2000 global mangrove map",
             "refresh": "Static. These change over years, not days.",
             "formula": "Map layers only, with no level on the ladder: land is drawn in bands under "
                        "1 m, 1-2 m, 2-5 m and 5-10 m above sea level, and mangrove forest is drawn "
                        "over the same coast. About 62% of the Indus delta sits within 5 m of sea "
                        "level and about half of it within 2 m.",
             "limits": "Ground height is not a flood map: it says which land is low, never which land "
                       "will be wet. Sea level rise is shown this way rather than as a hazard level "
                       "because it is a trend of about 1-2 mm a year at Karachi (3.6 mm a year by "
                       "satellite) with the ground subsiding by a similar amount - decades of change "
                       "that a twice-daily 0-4 ladder cannot express. The mangrove map is a YEAR-2000 "
                       "baseline and not current extent; a newer survey is not in NCOP's Earth Engine "
                       "catalogue, so losses since are not shown. The sea has to be masked in two "
                       "steps because the terrain model reports a valid 0 m over open ocean: using "
                       "the surface-water record alone left 97% of a box of open sea painted as land "
                       "under 1 m.",
             "cites": ["McGranahan, Balk & Anderson (2007) The rising tide: assessing the risks of "
                       "climate change and human settlements in low elevation coastal zones, "
                       "Environment and Urbanization 19, 17 - defines the low-elevation coastal zone",
                       "Hawker et al. (2022) A 30 m global map of elevation with forests and "
                       "buildings removed, Environ. Res. Lett. 17, 024016 - the FABDEM terrain model",
                       "Giri et al. (2011) Status and distribution of mangrove forests of the world "
                       "using earth observation satellite data, Global Ecol. Biogeogr. 20, 154"]},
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
                       "is good at where people are, weaker on how many. Checked 1 Jan 2027: inside ground "
                       "observed flooded in 2003-2018, the other leading product (GHS-POP) counts 12% fewer "
                       "people nationally and differs by more than a quarter in 22 of 88 districts, so read "
                       "a flood headcount as good to about a fifth. Daytime and nighttime populations "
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
                       "not a probability of disaster. Two things about the seismic term in particular. "
                       "It is GEM's 475-year shaking ON ROCK, so it does not include the amplification "
                       "soft valley-fill and alluvium add - the ground most Pakistani cities are built "
                       "on - and a district can therefore shake harder than this layer says. And it is "
                       "NOT the Building Code of Pakistan: published hazard analyses for Peshawar and "
                       "for the Hazara-Kashmir syntaxis both conclude the code's own values UNDERSTATE "
                       "the hazard, and measured accelerations in the 2005 Kashmir earthquake were "
                       "higher than the published bedrock figures of the time. So a building compliant "
                       "with the code is not thereby safe against the shaking carried here, and this "
                       "layer must not be read as a design check.",
             "cites": ["INFORM (2024) INFORM Subnational Risk Index Methodology, European Commission JRC",
                       "Marin-Ferrer, Vernaccini & Poljansek (2017) INFORM Index for Risk Management "
                       "Concept and Methodology, JRC Technical Report",
                       "Pagani et al. (2020) The 2018 Version of the Global Earthquake Model, "
                       "Earthquake Spectra 36, 226",
                       "Khan et al. (2018) Probabilistic seismic hazard assessment of Peshawar "
                       "District, J. Earth Syst. Sci. 127:91 - the code values understate the hazard",
                       "Probabilistic seismic hazard analysis of the Hazara-Kashmir syntaxis and its "
                       "surroundings - the same conclusion for the 2005 rupture zone"]},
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
                       "both coefficients and thresholds for a single airport. Because of exactly that blindness the "
                       "fog card now PRINTS the air lane's reading for the same district beside the fog "
                       "level: particulate pollution is measured over the Indo-Gangetic Plain to make fog "
                       "form 1-2 hours earlier and clear later. The level itself is NOT adjusted for it, "
                       "because that effect has never been quantified for Pakistan and a number here would "
                       "be invented. It is not reported at all "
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
            {"what": "What PMD's own airport forecasters say",
             "data": "PMD aerodrome forecasts (TAF) for the airports that issue one - eight on 1 January 2027 - "
                     "through NOAA's Aviation Weather Center",
             "refresh": "Issued every six hours; read every 30 minutes",
             "formula": "Written as a note on a fog entry in the airport's own district: fog, how low the "
                        "visibility goes, the hours and the chance PMD gives it. Fog means visibility under "
                        "1 km that is not smoke, haze or dust. 'No fog' is quoted only when the forecast "
                        "covers the whole of 03:00 to 09:00 PKT that day.",
             "limits": "It never sets or changes a level or a confidence. One airport is not its district, "
                       "the forecast reaches 30 hours at most, and its skill has not been scored here.",
             "cites": ["WMO-No. 49, Technical Regulations, Volume II: Meteorological Service for "
                       "International Air Navigation (aerodrome forecasts)",
                       "NOAA Aviation Weather Center Data API, https://aviationweather.gov/data/api/"]},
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
            {"what": "The time window the board is ranking over",
             "data": "The per-day levels already in the document, plus the Pakistan Standard Time clock",
             "refresh": "Re-resolved every time the board redraws, so it follows the clock across midnight",
             "formula": "Two kinds of window. A CALENDAR window (Today, Next 3/7/10/15 days) covers whole "
                        "PKT calendar days. A ROLLING window (24, 48, 72 hours) is measured from now: it "
                        "covers every forecast day that OVERLAPS the next N hours, which is "
                        "ceil((hour_now + N) / 24) days. The 24/48/72 h set is the WMO short-range "
                        "forecast band, which runs from beyond 12 hours out to 72 hours.",
             "limits": "Every hazard on this board is bucketed by whole days, so a rolling window can only "
                       "say that a day at this level OVERLAPS the next N hours - not that the level occurs "
                       "inside them. The part of a day that earned the level may fall outside the window, "
                       "so a rolling window reads EARLY, never late. It also means a rolling and a calendar "
                       "window can select the same days: at 10:35 PKT, '48 hours' and '3 days' are "
                       "both days 0-2. That is arithmetic, not a fault. Hazards with no forecast day "
                       "(drought, food insecurity, GLOF, salt-water intrusion and the susceptibility lanes) "
                       "sit on day 0 and are therefore present in every window, including 24 hours.",
             "cites": ["WMO-No. 485, Manual on the Global Data-processing and Forecasting System, "
                       "Appendix I-4 (definitions of forecast ranges: nowcasting up to 2 h; very "
                       "short-range up to 12 h; short-range beyond 12 h to 72 h; medium-range beyond "
                       "72 h to 240 h)",
                       "NCOP rule (WINDOW_HOURS = [24, 48, 72]; the mapping from hours to day span)"]},
            {"what": "Playing a rolling hour window three hours at a time",
             "data": "ECMWF IFS open forecast, the same run the daily lanes use, read at its own "
                     "3-hourly steps; plus the run 24 h earlier to complete a rolling accumulation "
                     "that reaches back before this run began",
             "refresh": "Built on the first request for an hour window and cached for the run "
                        "(/api/decision-board/hourly/)",
             "formula": "Inside a 24, 48 or 72 hour window the day player steps every 3 HOURS "
                        "instead of every day, because a day is the wrong unit for a window that "
                        "may be shorter than one. Three hours is the IFS's own output step: ECMWF "
                        "publishes the open forecast at steps 0-144 h by 3, then by 6, so every "
                        "rolling window sits inside the 3-hourly part. NO THRESHOLD CHANGES. Lanes "
                        "whose bands are an intensity - cold (lowest 2 m temperature), wind "
                        "(strongest 10 m gust), storm (most-unstable CAPE), heat (heat index) - are "
                        "read from the IFS's own 3-hour window fields and graded on the SAME bounds "
                        "and the same 10% area-share rule as the daily lane, because a gale is "
                        "62 km/h whether it is a 3-hour maximum or a daily one. Lanes whose bands "
                        "are millimetres IN A DAY - rain and snow - are graded on a ROLLING 24-HOUR "
                        "total ending at each step, so the published band keeps its published "
                        "meaning while the window slides every three hours. Measured 21 Dec 2026 "
                        "against the live 00Z run: the rolling 24 h total at step 24 h gives the "
                        "same level as the daily lane for that day in 163 of 163 districts. Fog "
                        "is neither kind and is graded by its own hazard module at each step: a "
                        "94% humidity gate has to pass first and the published Fog Stability "
                        "Index classes then grade what passed, exactly as on the daily lane. It "
                        "is the lane that gains most from a step, because its daily value is "
                        "already only two steps - the daily lane reads the index at local dawn "
                        "and keeps the lowest, since radiation fog forms overnight - so the "
                        "series shows what a day cannot: fog forming, holding and clearing. Dust "
                        "is the one lane that is not Earth Engine at all: CAMS already arrives "
                        "from Open-Meteo as an hourly series per district centroid, which the "
                        "board was fetching and then averaging into whole days, so the lane reads "
                        "a ROLLING 24-hour mean of hours it already had. That window is not a "
                        "choice either - the WHO figures the bounds come from are 24-hour "
                        "guidelines, and a single hour graded against them would over-read a "
                        "passing dust front.",
             "limits": "Only eight lanes have a sub-daily series; every other hazard keeps the level "
                       "of the day the step falls in, and the player says so on screen, because "
                       "nothing sub-daily is published for them and repeating a day's level every "
                       "three hours would look like a finer forecast than there is. A rolling "
                       "24-hour window ending in the first day of the run reaches back before the "
                       "run started, and those hours are taken from the run 24 h earlier: both "
                       "halves are IFS forecasts but the earlier half is a staler one, and such "
                       "steps are marked `blended`. Nothing here is hourly: an hourly slider would "
                       "have to interpolate between published steps and would draw a curve ECMWF "
                       "never issued. Fog carries a limit the other lanes do not: the index's "
                       "class edges were fitted for radiation fog assessed on a cooling night, in "
                       "Germany and at US Air Force stations in the late 1970s, so read at 2pm "
                       "the index still states whether the column is fog-favourable at that "
                       "moment - a winter episode where fog never lifts is exactly the case that "
                       "closes a motorway - but those hours sit outside the calibration the "
                       "classes came from. Measured station visibility is deliberately kept out "
                       "of the series: it is a measurement of the past while the rest is one "
                       "run's forecast, and splicing the two would present a seam as one curve. The calendar windows (3, 7, 10 and 15 days) are untouched and "
                       "still step a day at a time.",
             "cites": ["ECMWF, 'ECMWF open data: real-time forecasts from IFS and AIFS', dataset "
                       "documentation (HRES steps 0 to 144 by 3, 150 to 360 by 6), "
                       "https://www.ecmwf.int/en/forecasts/datasets/open-data",
                       "WMO-No. 1072, Manual on Flood Forecasting and Warning (2011), section on "
                       "threshold alarms: an accumulation exceeding a figure within a given period",
                       "Hong Kong Observatory, Rainstorm Warning System (warnings defined on "
                       "rainfall in the preceding 24 hours - a rolling 24 h accumulation in "
                       "operational use), https://www.hko.gov.hk/en/wservice/warning/rainstor.htm",
                       "NCOP rule (STEP_H = 3, ROLL_H = 24, PREV_BACK_H = 24 in board_hourly.py; "
                       "which lanes are intensity and which are accumulation)"]},
        ],
    },
]


def catalogue():
    """The catalogue as the board serves it. Pure data; safe to call per build."""
    return CATALOG


def citation_count():
    return sum(len(r["cites"]) for g in CATALOG for r in g["rows"])
