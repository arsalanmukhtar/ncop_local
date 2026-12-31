# project/ncop_internal/board_urban_runoff.py
# ---------------------------------------------------------------------------
# WHY THERE IS NO URBAN PLUVIAL LANE, measured rather than assumed.
#
# The upgrade plan (Tier 3, item 13) called for "an urban pluvial flood lane driven by impervious
# surface", on the grounds that it is a genuine gap, that GHSL built-up is already loaded, and
# that the literature names impervious surface as the controlling variable.
#
# Two of those three are true. The gap is not.
#
# Reproduce every number here with:
#   python manage.py measure_urban_runoff --runs 24 --start 2026-06-15 --end 2026-09-05
# ---------------------------------------------------------------------------

MEASURED_ON = "2026-12-31"

MEASURED_HOW = (
    "24 IFS 00Z runs from 12 August to 4 September 2026, lead days 1-3, read on the board's own "
    "0.25 degree grid through district_reports._ecmwf_images - the board's builder, not a second "
    "transcription of it. Rain and surface runoff come from the SAME computePixels call per run, "
    "so the pair can never be from different runs. Built-up share is GHSL 2020 built surface "
    "(100 m) summed per district over the district's own land area. Slope is SRTM, averaged onto "
    "the same forecast cells. 554 district-days carried more than 10 mm.")

# ---------------------------------------------------------------------------
# 1. WHAT ALREADY EXISTS. The plan asked for a capability NCOP has in three places.
ALREADY_BUILT = [
    {"what": "A laddered national runoff forecast",
     "where": "district_reports.RUNOFF, bounds [5, 10, 25, 50] mm",
     "note": "Surface runoff - water the ground cannot take in - is already a board field with "
             "its own ladder, its own method-table row under 'Water: rivers, runoff and melt', "
             "its own sidebar layer (ews_layers.build_runoff) and an outlook mapping. The "
             "variable that causes pluvial flooding is already forecast and already published."},
    {"what": "Impervious surface as a flood control",
     "where": "flood_suscept.py, MODIS MCD12Q1 land cover",
     "note": "The static flood susceptibility map already weights urban land cover 4 out of 5 for "
             "proneness. It is 500 m MODIS rather than 100 m GHSL, but imperviousness is not "
             "absent from NCOP's flood reasoning."},
    {"what": "An SCS-CN urban runoff chain",
     "where": "flood_discharge.py, TR-55 urban residential CN=85 on hydrologic soil group C",
     "note": "The exact impervious-surface method the literature names is already implemented, "
             "with published curve numbers - but scoped to ONE basin, the Lai Nullah, using a "
             "land-use split taken from a study of that basin. Generalising it nationally would "
             "need per-basin land-use and soil-group data NCOP does not have."},
]

# ---------------------------------------------------------------------------
# 2. THE MODEL DOES REPRESENT CITIES. The plan's implicit premise - that the IFS land-surface
# scheme has no impervious surface - was true of older cycles and is no longer true.
URBAN_TILE = {
    "cycle": "Cy49r1",
    "when": "autumn 2024",
    "what": "The IFS gained an urban tile. Built-up areas are handled by that tile and the "
            "residual fraction is treated as bare ground.",
    "cite": "ECMWF Forecast User Guide, Section 2.1.4.1 Modelling land surfaces - HTESSEL "
            "(https://confluence.ecmwf.int/display/FUG/Section+2.1.4.1+Modelling+land+surfaces+-+HTESSEL); "
            "McNorton et al. (2021), J. Adv. Model. Earth Syst. 13, e2020MS002375, "
            "doi:10.1029/2020MS002375",
    "caveat": "The ECLand paper that introduced the tile recommends the single-layer urban canopy "
              "model only at 9 km resolution or finer. NCOP reads IFS at 0.25 degrees, about "
              "28 km - three times coarser than that. See CELLS below for what that costs.",
    "caveat_cite": "Boussetta et al. (2021), Atmosphere 12, 723, doi:10.3390/atmos12060723",
}

# ---------------------------------------------------------------------------
# 3. THE CONFOUND THAT NEARLY PRODUCED A FALSE FINDING.
#
# The first measurement said runoff per mm of rain FALLS as a district gets more built up, with a
# correlation of -0.414 - physically backwards, and it would have been a striking result. It was
# terrain. Pakistan's built-up districts are its flattest, and slope drives runoff hard. Holding
# slope down collapses the built-up effect to nothing.
CONFOUND = {
    "naive_corr_built_up": -0.314,
    "corr_slope": +0.667,
    # AMENDED 31 Dec 2026, same day, after checking which DEM the control came from. SRTM is a
    # SURFACE model: it includes canopy and rooftops, so in flat built-up terrain its "slope" is
    # largely vegetation and roofs rather than ground. Measured on a 90 m Lahore box, SRTM gives
    # 2.14 deg of mean slope where FABDEM gives 0.22 - nearly ten times more. Since this whole
    # measurement is about flat built-up districts, the control was biased exactly where it mattered.
    "corr_built_up_flat_only": +0.069,
    "corr_by_dem": {
        "srtm":   {"corr": +0.001, "n": 334, "note": "surface model - canopy and buildings included"},
        "cop30":  {"corr": +0.069, "n": 286, "note": "Copernicus GLO-30, open licence"},
        "fabdem": {"corr": +0.069, "n": 286, "note": "bare earth; IDENTICAL to COP30 here"},
    },
    "dem_lesson": "COP30 and FABDEM give the SAME answer to three decimal places, so FABDEM's "
                  "non-commercial licence buys nothing for this question and Copernicus GLO-30 is "
                  "the right control. Published figures use COP30.",
    "flat_definition": "district mean slope below 1.0 degree on Copernicus GLO-30, 286 district-days",
    "lesson": "Report a correlation against terrain before reporting one against land use - and then "
              "check which DEM the terrain came from. The uncontrolled number was large and wrong in "
              "sign; the first controlled number was computed on a surface model that over-states "
              "slope in precisely the flat built-up districts under study, and it understated the "
              "residual effect by a factor of about seventy.",
}

# ---------------------------------------------------------------------------
# 4. THE SAMPLE CANNOT SETTLE THE HIGH-RAIN CASE, and saying so is the point.
#
# Imperviousness barely matters to a small storm: SCS-CN initial abstraction eats it. At 14 mm,
# TR-55's urban CN=85 gives a runoff ratio of 0.036. Urban and rural only separate above about
# 25 mm. Monsoon 2026 as the board forecast it never got there.
RAIN_IN_SAMPLE = {
    "district_days_over_10mm": 554,
    "district_days_over_25mm": 13,
    "district_days_over_40mm": 0,
    "max_district_day_mm": 35.4,
    "over_5pct_built_and_over_25mm": 2,
    "note": "Thirteen district-days in the whole sample passed 25 mm and two of those were in a "
            "district more than 5 per cent built up. Nothing here can prove or disprove how the "
            "field behaves in a Karachi cloudburst, because the sample contains none.",
}

# Flat districts only. IFS is the measured ratio; the SCS columns are what NCOP's own
# flood_discharge.scs_runoff_depth_mm predicts at that band's mean rain depth.
FLAT_BY_RAIN_BAND = [
    {"band": "10-25 mm", "built_up": "<2%",  "n": 86,  "ifs": 0.042, "scs_cn85": 0.033, "scs_cn80": 0.001},
    {"band": "10-25 mm", "built_up": "2-5%", "n": 182, "ifs": 0.059, "scs_cn85": 0.036, "scs_cn80": 0.002},
    {"band": "10-25 mm", "built_up": ">5%",  "n": 61,  "ifs": 0.057, "scs_cn85": 0.040, "scs_cn80": 0.003},
    {"band": "25-50 mm", "built_up": "<2%",  "n": 2,   "ifs": 0.070, "scs_cn85": 0.172, "scs_cn80": 0.082},
    {"band": "25-50 mm", "built_up": "2-5%", "n": 6,   "ifs": 0.153, "scs_cn85": 0.193, "scs_cn80": 0.098},
    {"band": "25-50 mm", "built_up": ">5%",  "n": 2,   "ifs": 0.241, "scs_cn85": 0.258, "scs_cn80": 0.152},
]

# ---------------------------------------------------------------------------
# 5. THE REAL LIMIT, AND IT IS NOT THE PHYSICS. A district smaller than a forecast cell has no
# urban-scale information in it to weight with anything.
CELLS = {
    "cell_km2_at_30N": 671,
    "districts": 163,
    "smaller_than_one_cell": 13,
    "on_one_cell": 3,
    "on_three_or_fewer": 6,
    "median_cells_per_district": 13,
    "max_cells_per_district": 174,
    "over_5pct_built_up": 12,
    "over_5pct_built_up_on_three_or_fewer": 5,
    "note": "Central Karachi is 53 km2 and draws on ONE 671 km2 forecast cell, which averages the "
            "city with the sea and the desert beside it. South Karachi and West Karachi are also "
            "one cell each; Korangi two; East Karachi three. Multiplying a single cell's runoff "
            "by a built-up fraction does not create information about city drainage - it only "
            "relabels the same number.",
}

# The most built-up districts, GHSL 2020 built surface over district land area.
BUILT_UP_SHARE = [
    {"district": "Central Karachi", "share": 0.4883, "cells": 1},
    {"district": "Korangi", "share": 0.3120, "cells": 2},
    {"district": "South Karachi", "share": 0.2959, "cells": 1},
    {"district": "East Karachi", "share": 0.2329, "cells": 3},
    {"district": "Lahore", "share": 0.1572, "cells": 9},
    {"district": "West Karachi", "share": 0.1389, "cells": 1},
    {"district": "Islamabad", "share": 0.1212, "cells": 5},
    {"district": "Peshawar", "share": 0.0854, "cells": 6},
    {"district": "Charsadda", "share": 0.0561, "cells": 6},
]
NATIONAL_SHARE = {"median": 0.0097, "p90": 0.0404, "max": 0.4883}

# A lane driven by this field would have been silent in Karachi for the whole season.
KARACHI = {
    # All seven, not the four whose names contain the word. Korangi, Keamari and Malir are Karachi
    # districts too, and a substring match drops them while still calling the answer "Karachi".
    "districts": ["Central Karachi", "East Karachi", "South Karachi", "West Karachi",
                  "Korangi", "Keamari", "Malir"],
    "all_present_in_boundaries": True,
    "district_days_over_10mm": 0,
    "runs": 24,
    "window": "2026-08-12 to 2026-09-04",
    "note": "Not one of the seven Karachi districts carried a forecast day over 10 mm across 24 "
            "monsoon runs. Whatever an urban lane on this field would have done elsewhere, in "
            "Karachi it would have published Normal all season.",
}

# ---------------------------------------------------------------------------
# 6. DRAINAGE DENSITY, which is the first thing anyone asks about. It is already here, it is
# already live, and NCOP has already MEASURED it as a weak predictor.
#
# Raised 31 December 2026. The objection is correct in principle - drainage density and stream
# frequency are controlling variables for runoff, and one Pakistani study NCOP cites weights them
# at 30 per cent each on flat terrain. But NCOP is not missing them.
DRAINAGE = {
    "implemented_as": "flood_ahp.drainage_density, a weighted AHP factor with terrain-conditioned "
                      "weights and a classify_riverine_drainage_density() split on median stream "
                      "elevation. On the alluvial-plain profile it carries real weight; on "
                      "moderate relief it is deliberately half the TWI weight.",
    "data_is_live": "flood_exposure pulls OpenStreetMap waterway=* - river, stream, canal, drain, "
                    "ditch - through a live Overpass query per catchment, reporting length inside "
                    "and outside the flood zone by subtype. It is as current as OSM itself, not a "
                    "frozen national snapshot, so there is no stale drainage layer to refresh.",
    "related_factors": "stream frequency and stream density are the two 30 per cent factors in the "
                       "Charsadda study NCOP cites; TWI and distance-to-river, both drainage-network "
                       "measures, are implemented factors in flood_suscept and flood_ahp.",
    # The part that matters, and it is NCOP's own validation, not a literature claim.
    "measured_skill": {
        "guddu_drainage_density_auc": 0.49,
        "guddu_distance_river_auc": 0.59,
        "guddu_hand_auc": 0.60,
        "chashma_profile_auc": 0.69,
        "guddu_profile_auc": 0.49,
        "note": "Tested in isolation against observed flooding at Guddu, drainage density scored "
                "AUC 0.49 - indistinguishable from a coin toss - and no factor was inverted, "
                "ruling out a sign error. flood_ahp records the reason: every one of these is a "
                "form of raw terrain proximity or relief, and large-scale Indus flooding is often "
                "breach-driven, reaching ground that an elevation difference cannot separate from "
                "disconnected high ground.",
    },
    "what_is_actually_missing": "For URBAN pluvial flooding the controlling variable is not natural "
                                "drainage density but STORM-DRAIN CAPACITY - the size, condition and "
                                "blockage of the nullah and sewer network. No open dataset publishes "
                                "that for any Pakistani city. OSM waterway=drain gives the lines "
                                "where they are mapped and nothing about capacity, and a blocked "
                                "nullah and a clear one are the same line. That is why Karachi floods "
                                "at rainfall depths its drainage was nominally built for, and it is "
                                "not a gap any satellite or reanalysis product closes.",
    "conclusion": "Adding drainage density to a BOARD lane would add a factor NCOP has already "
                  "measured at AUC 0.49, computed over districts whose forecast is one to three "
                  "cells wide. It belongs where it already is - in the catchment-scale flash-flood "
                  "modelling, where the geometry is resolved - and not in a national district lane.",
}
# ---------------------------------------------------------------------------
# 7. THE PAKISTANI EVIDENCE, which is what decides this rather than the global literature.
#
# Two things the Pakistani record establishes, and they point in opposite directions for design:
# the rainfall that floods a Pakistani city is far larger than anything this sample contains, and
# the thing that turns that rainfall into a flood is drain condition, which no dataset publishes.
PAKISTAN_EVIDENCE = {
    "observed_extreme": {
        "station": "Karachi-Faisal",
        "one_day_mm": 231.0,
        "date": "2020-08-28",
        "month_total_mm": 588.0,
        "other_karachi_stations_month_mm": {"Karachi-Masroor": 436.0, "Karachi-Airport": 367.0},
        "cite": "Pakistan Meteorological Department, Climate Data Processing Centre, Monsoon 2020 "
                "Rainfall Report (https://cdpc.pmd.gov.pk/Monsoon%202020%20Rainfall%20Report.pdf)",
        # Report the disagreement rather than picking the tidiest number.
        "disputed": "Sources disagree on the accumulation window and the exact depth. PMD's report "
                    "gives 231.0 mm as the heaviest one-day fall on record at Karachi-Faisal; a PMD "
                    "official quoted in the press gave 223.5 mm, and secondary accounts variously "
                    "describe the fall as over 12, 15 or 24 hours. The comparison below holds at "
                    "either depth and any of those windows.",
        "not_machine_verified": "PMD's own hosts refuse automated fetches, so this figure was taken "
                                "from PMD's published report as indexed rather than read off the "
                                "station record. A human can check it at the URL above.",
    },
    # THE POINT. This is why the verdict stays reopenable.
    "against_this_sample": {
        "sample_max_district_day_mm": 35.4,
        "karachi_observed_one_day_mm": 231.0,
        "ratio": 6.5,
        "note": "The wettest district-day anywhere in 24 monsoon-2026 forecast runs was 35.4 mm. "
                "Karachi's own record one-day fall is about six and a half times that. A sample "
                "that never approaches the depth at which a Pakistani city actually floods cannot "
                "be used to conclude that the field would behave well, or badly, when it does.",
    },
    # The Auditor-General audited exactly the question an impervious-surface lane assumes away.
    "why_capacity_not_imperviousness": {
        "cite": "Auditor-General of Pakistan, Special Audit Report on Preparedness of Government "
                "Agencies to Meet Rain Emergency in Karachi for the Period 2017-18 to 2019-20, "
                "Audit Year 2020-21 (Directorate General Audit, Local Councils, Sindh) "
                "(https://www.agp.gov.pk/SiteImage/Policy/Special%20Audit%20on%20Rain%20Emergency%20in%20Karachi%202020-21.pdf)",
        "findings": [
            "The audit's own stated objective included examining the capacity of the natural storm "
            "water drains and nullahs to discharge rain water - the Pakistani state itself treats "
            "drain capacity, not imperviousness, as the question worth auditing.",
            "Karachi's water and sewerage system dates to the early 1960s, has outlived its "
            "estimated life and is described as dysfunctional, having expanded in bits and pieces "
            "on a localised basis without a Master Plan that accounted for topography.",
            "Sewer pipelines were laid without the minimum gradient for self-cleaning velocity, so "
            "sludge settles and lines choke.",
            "All three waste-water treatment plants are non-functional, about 340 million gallons "
            "a day of untreated sewage goes to the Arabian Sea, and because there is no separate "
            "system the waste is dumped into the storm water drains, which the audit records as "
            "adversely affecting their carrying capacity.",
        ],
        # The decisive number for a geospatial argument: encroachment varies 15x BETWEEN drains.
        "encroachment_by_nullah_pct": {
            "Soldier Bazaar Nullah": 75, "Manzoor Colony Nullah": 60, "Gujjar Nullah": 50,
            "Orangi Nullah": 50, "Lalabad Nullah": 30, "Pitcher Nullah": 20,
            "Mahmoodabad Nullah": 15, "Mehran Highway Nullah": 5,
        },
        "what_that_means": "Encroachment on Karachi's named storm drains ranges from 5 per cent to "
                           "75 per cent - a fifteen-fold spread between drains in one city. That "
                           "spread is the difference between a drain that works and one that does "
                           "not, and OpenStreetMap draws both as the same line. No built-up "
                           "fraction, at any resolution, recovers it.",
    },
}
# ---------------------------------------------------------------------------
VERDICT = (
    "DO NOT build an urban pluvial lane on the IFS runoff field, and do not weight that field by "
    "built-up share. Four premises fail. The capability already exists in three places - a laddered "
    "national runoff forecast, urban land cover weighted in the static flood susceptibility map, and "
    "an SCS-CN chain with TR-55 urban curve numbers for the Lai Nullah. The IFS has had an urban tile "
    "since Cy49r1, autumn 2024, before any data NCOP reads. Drainage density is already an "
    "implemented AHP factor on live OSM data, and NCOP has already measured it at AUC 0.49. And the "
    "measurement shows no under-representation to correct: where imperviousness separates at all "
    "(25-50 mm) IFS runoff per mm RISES with built-up share, 0.070 to 0.241, within 7 per cent of "
    "TR-55 at urban CN=85. The binding limit is resolution - the most built-up districts resolve to "
    "one to three forecast cells, and Central Karachi to exactly one."
)

# This verdict is REOPENABLE, and the condition is specific rather than a gesture at future work.
REOPEN_IF = {
    "condition": "A monsoon sample that actually reaches the depths at which Pakistani cities flood.",
    "threshold": "At least 30 district-days above 50 mm, of which at least 10 in districts over "
                 "5 per cent built up.",
    "why": "Imperviousness barely separates below about 25 mm because SCS-CN initial abstraction "
           "absorbs the storm: at 14 mm even urban CN=85 yields a runoff ratio of 0.036. This "
           "sample never passed 35.4 mm in a district-day, while Karachi-Faisal's own record "
           "one-day fall is about 231 mm. The high-rain case is therefore untested, not settled, "
           "and a confident 'no signal' would be as unfounded as the lane would have been.",
    "what_would_still_not_change": "Resolution. Even a wet monsoon leaves Central Karachi on one "
                                   "forecast cell and leaves drain capacity unpublished, so a "
                                   "reopened measurement could justify a better runoff FIGURE but "
                                   "still not a district-level urban pluvial LEVEL.",
}

FINDINGS = [
    "The runoff lane already exists, laddered at 5/10/25/50 mm, with its own method row and map layer.",
    "The IFS gained an urban tile in Cy49r1 (autumn 2024), so the premise that it has no impervious "
    "surface describes an older model than the one NCOP reads.",
    "An SCS-CN chain with TR-55 urban curve numbers is already implemented - for the Lai Nullah only.",
    "The uncontrolled correlation (-0.314) was terrain, not land use. Slope correlates +0.667 with "
    "runoff per mm; on flat districts the built-up correlation is +0.069 - weak, but positive and in "
    "the direction physics expects.",
    "Which DEM supplies the slope control matters: SRTM, a surface model, gives +0.001 where "
    "Copernicus GLO-30 and FABDEM both give +0.069. SRTM over-states slope by nearly ten times over "
    "flat built-up ground, which is exactly the terrain this measurement is about.",
    "Where imperviousness should separate (25-50 mm), IFS rises 0.070 -> 0.153 -> 0.241 with built-up "
    "share against TR-55's 0.258 at urban CN=85 - suggestive agreement, on n = 2, 6 and 2.",
    "The sample cannot settle the high-rain case: 13 district-days over 25 mm, none over 40 mm.",
    "13 of 163 districts are smaller than one 671 km2 forecast cell; Central Karachi draws on one.",
    "All seven Karachi districts recorded no forecast district-day over 10 mm across 24 monsoon runs.",
    "Drainage density is already an implemented AHP factor fed by a LIVE OSM waterway query, and "
    "NCOP own validation scored it AUC 0.49 at Guddu - a coin toss - so adding it to a board lane "
    "would import a measured non-predictor.",
    "What urban pluvial flooding actually turns on - storm-drain capacity and blockage - is "
    "published by nobody for any Pakistani city, and no satellite product substitutes for it.",
]
