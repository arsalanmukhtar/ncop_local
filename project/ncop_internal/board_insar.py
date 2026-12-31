# project/ncop_internal/board_insar.py
# ---------------------------------------------------------------------------
# WHY THE ROAD LANE CARRIES NO InSAR GROUND-MOTION LAYER.
#
# The upgrade plan (Tier 3, item 14) asked for "InSAR line-of-sight velocity as a road-lane
# conditioning layer", on the grounds that two independent studies rank it a top control on
# Karakoram Highway landslide susceptibility, and that it is a static per-point attribute of the
# kind the OSM road network already carries.
#
# Both of those grounds are correct. The plan simply assumes the DATA can be had, and for Pakistan
# it cannot - not from any catalogue, at any price NCOP can pay. That was probed, not guessed.
#
# Audited 31 December 2026.
# ---------------------------------------------------------------------------

MEASURED_ON = "2026-12-31"

MEASURED_HOW = (
    "Eleven candidate Earth Engine asset ids were probed directly for an InSAR velocity or surface-"
    "displacement product, and the probe itself was validated against three assets NCOP already "
    "reads successfully, so an 'absent' result means absent and not a broken probe. Coverage "
    "footprints for the two real operational products were then read from their publishers.")

# ---------------------------------------------------------------------------
# 1. THE LITERATURE IS RIGHT, AND NCOP ALREADY RECORDS IT.
#
# This is not a case of weak evidence. Pakistani InSAR work on the Karakoram Highway is substantial
# and consistent, and landslide_model already names it: the Hunza-Nagar / Karakoram Highway corridor
# is a REGISTERED landslide pilot there, citing SBAS-InSAR KKH susceptibility mapping directly.
LITERATURE = [
    {"cite": "Ali et al. (2023) SBAS-InSAR based validated landslide susceptibility mapping along "
             "the Karakoram Highway: a case study of Gilgit-Baltistan, Pakistan, Scientific Reports "
             "13, doi:10.1038/s41598-023-30009-z",
     "says": "Ranks InSAR-derived deformation among the controlling factors for KKH landslide "
             "susceptibility, and validates the susceptibility map against it."},
    {"cite": "Khan et al. (2023) Landslide detection and inventory updating using the time-series "
             "InSAR approach along the Karakoram Highway, Northern Pakistan, Scientific Reports 13, "
             "doi:10.1038/s41598-023-34030-0",
     "says": "Uses time-series InSAR to detect active slides and UPDATE the inventory - i.e. the "
             "technique finds slides a static susceptibility map had missed."},
    {"cite": "Rehman et al. (2021) PS-InSAR-Based Validated Landslide Susceptibility Mapping along "
             "Karakorum Highway, Pakistan, Remote Sensing 13(20), 4129, doi:10.3390/rs13204129",
     "says": "Persistent-scatterer InSAR over Sentinel-1, January 2018 to January 2022, reporting "
             "line-of-sight velocities from 0 to 364 mm per year along the corridor."},
]

# Pakistani velocity ranges, for anyone who later has such a layer and needs a sanity check.
# These are OBSERVED RANGES from the studies above, not thresholds, and NCOP triggers nothing on
# them - the same standing as the normalised lake-depth GLOF figure, which is carried as a
# reference line and never as an operational trigger.
OBSERVED_VELOCITY = {
    "kkh_corridor_mm_per_year": [0, 364],
    "kkh_method": "PS-InSAR, Sentinel-1, Jan 2018 to Jan 2022",
    "hunza_valley_vlos_mm_per_year": [-114, 20],
    "hunza_method": "SBAS-InSAR line-of-sight, Hunza Valley",
    "is_a_trigger": False,
    "note": "Line-of-sight velocity is not ground velocity: the sign and magnitude depend on the "
            "satellite look direction, so a slope moving downhill away from the sensor and one "
            "moving towards it read with opposite signs. Any future layer must publish its track "
            "and look geometry, or the numbers mean nothing.",
}

# ---------------------------------------------------------------------------
# 2. THE DATA DOES NOT EXIST FOR PAKISTAN. This is the whole verdict.
#
# There are exactly two operational, free, ready-made surface-displacement products, and NEITHER
# covers Pakistan. Not "covers it coarsely" - does not cover it.
PRODUCTS = [
    {"product": "European Ground Motion Service (EGMS)",
     "covers": "Europe",
     "covers_pakistan": False,
     "note": "Built for the Copernicus participating states. Pakistan is outside its footprint by "
             "design, not by omission."},
    {"product": "OPERA Surface Displacement from Sentinel-1 (DISP-S1)",
     "covers": "North America - the United States, US territories within 200 km of the US border, "
               "Canada, and mainland countries from the southern US border to Panama",
     "covers_pakistan": False,
     "record_from": "2016-05",
     "posting_m": 30,
     "cite": "NASA JPL OPERA product page (https://www.jpl.nasa.gov/go/opera/products/) and the "
             "OPERA DISP-S1 Product Specification Document "
             "(https://d2pn8kiwq2w21t.cloudfront.net/documents/OPERA_DISP_S1_Final_Product_Spec.pdf)",
     "note": "This is the painful one. DISP-S1 is exactly the product item 14 wants, at exactly the "
             "posting NCOP would want, and its footprint stops at Panama. NCOP already reads OPERA "
             "DSWx-S1 for observed water, so the mission is familiar and the gap is not ours."},
    {"product": "COMET LiCSAR",
     "covers": "Tectonic belts globally, including the Himalaya and Karakoram",
     "covers_pakistan": True,
     "but": "LiCSAR distributes INTERFEROGRAMS and coherence through its own portal, not a ready "
            "velocity layer in any catalogue NCOP reads. Turning them into per-point velocity is "
            "the time-series processing step below, which is the part NCOP cannot do."},
]

# Probed directly rather than assumed. The controls matter: without them, a list of absences
# proves only that the probe was broken.
EE_PROBE = {
    "absent": ["COPERNICUS/EGMS/L3/VERTICAL", "COPERNICUS/EGMS", "EGMS/L3", "COMET/LiCSAR",
               "LiCSAR/velocity", "JPL/ARIA/DEFORMATION", "NASA/ARIA/GUNW", "ASF/HYP3/INSAR",
               "OPERA/DISP/L3_V1/S1", "OPERA/DISP/L3_V1", "OPERA/L3_DISP_S1/V1"],
    "controls_present": ["OPERA/DSWX/L3_V1/S1", "COPERNICUS/S1_GRD",
                         "ECMWF/NRT_FORECAST/IFS/OPER"],
    "conclusion": "No InSAR velocity or surface-displacement asset is reachable from Earth Engine "
                  "at all, for Pakistan or anywhere else. Sentinel-1 GRD is there, which is the "
                  "raw backscatter, not phase - and InSAR needs phase, which GRD has discarded.",
}

# ---------------------------------------------------------------------------
# 3. WHY NCOP CANNOT MAKE IT ITSELF.
#
# Every Pakistani study cited above processed Sentinel-1 from scratch. That is the honest measure of
# what this would cost: it is a research programme, not an integration.
SELF_PROCESSING = {
    "what_it_takes": "Sentinel-1 SLC scenes (phase preserved, not the GRD in Earth Engine), "
                     "co-registration, interferogram formation, unwrapping, and a persistent-"
                     "scatterer or small-baseline time-series inversion over four or more years "
                     "of acquisitions per track.",
    "why_not_here": "That is ISCE/MintPy-class work on machines NCOP does not have. This project is "
                    "explicitly built around having little to no GPU, and the step cannot be done "
                    "inside Earth Engine because Earth Engine does not serve Sentinel-1 phase.",
    "and_it_would_not_be_live": "A velocity field is an average over years of acquisitions. It is a "
                                "STATIC susceptibility attribute, not a forecast, so it would tell "
                                "the road lane which slopes creep - useful - and nothing at all "
                                "about which will fail this week.",
}

# ---------------------------------------------------------------------------
# 4. THE WIDER SWEEP: what open global LiDAR and elevation data IS reachable, probed 31 Dec 2026.
#
# Asked directly: is there any global open LiDAR or InSAR dataset worth integrating? Probed rather
# than recalled. The InSAR answer stays no. The LiDAR answer is "yes, but it is not terrain", and
# the genuinely useful finding turned out to be about the DEM NCOP already depends on.
LIDAR_PROBE = {
    "present": {
        "LARSE/GEDI/GEDI02_A_002_MONTHLY": "GEDI L2A, 140 bands - spaceborne LiDAR footprints, "
                                           "covers Pakistan (mission reaches 51.6 deg N/S)",
        "LARSE/GEDI/GEDI02_B_002_MONTHLY": "GEDI L2B canopy cover and profile, 109 bands",
        "LARSE/GEDI/GEDI04_A_002_MONTHLY": "GEDI L4A above-ground biomass, 170 bands",
        "NASA/JPL/global_forest_canopy_height_2005": "GLAS-derived canopy height, single band",
    },
    "absent": ["LARSE/GEDI/GEDI03_001", "projects/sat-io/open-datasets/icesat2/atl08",
               "projects/sat-io/open-datasets/ARIA", "COPERNICUS/S1_SLC"],
    "what_gedi_is_not": "GEDI is a sampling instrument, not a map. It fires along ISS ground tracks "
                        "and leaves 25 m footprints with large gaps between them, so it cannot give "
                        "a wall-to-wall terrain or slope surface. Its useful products here are "
                        "CANOPY quantities - height, cover, biomass - which bear on fuel load for "
                        "the fire lane, not on terrain for the road or landslide lanes.",
    "sentinel1_slc_absent": "COPERNICUS/S1_SLC is not in Earth Engine - only S1_GRD, which has "
                            "already discarded the interferometric phase. This is the same wall "
                            "the InSAR verdict above hits, confirmed from the other direction.",
}

# The real finding of the sweep. NCOP reads USGS/SRTMGL1_003 for terrain everywhere, and SRTM is a
# SURFACE model - canopy and rooftops included. Three better global DEMs are reachable right now.
DEM_OPTIONS = [
    {"asset": "USGS/SRTMGL1_003", "what": "SRTM 30 m, what NCOP uses today",
     "licence": "open", "kind": "surface (canopy and buildings included)", "in_gee": True},
    {"asset": "COPERNICUS/DEM/GLO30", "what": "Copernicus GLO-30, TanDEM-X derived, void-filled",
     "licence": "open", "kind": "surface, but far cleaner than SRTM", "in_gee": True},
    {"asset": "projects/sat-io/open-datasets/FABDEM",
     "what": "Forest And Buildings removed Copernicus DEM",
     "licence": "CC BY-NC-SA 4.0 - NON-COMMERCIAL, and ShareAlike",
     "kind": "bare earth", "in_gee": True,
     "cite": "Hawker et al. (2022) Environmental Research Letters - reports forested mean absolute "
             "error falling from 5.15 m (Copernicus GLO-30) to 2.88 m, and urban from 1.61 m to "
             "1.12 m",
     "licence_is_a_decision_for_ndma": "Non-commercial plus ShareAlike on a national system that "
                                       "publishes an API is a legal question, not an engineering "
                                       "one. Sources also conflict - the Bristol record lists a "
                                       "Non-Commercial Government Licence while the dataset text "
                                       "says CC BY-NC-SA 4.0."},
    {"asset": "JAXA/ALOS/AW3D30/V3_2", "what": "ALOS World 3D 30 m", "licence": "open",
     "kind": "surface", "in_gee": True},
]

# Measured over four 0.4-degree boxes at 90 m, mean elevation and mean slope. This is the number
# that decides whether a DEM swap is worth anything.
DEM_MEASURED = {
    "boxes": [
        {"box": "Karakoram / KKH (Hunza)", "srtm_slope": 32.14, "cop30_slope": 32.82,
         "fabdem_slope": 32.80, "srtm_elev": 3903.6, "cop30_elev": 3907.2},
        {"box": "Indus plain (Sukkur)", "srtm_slope": 1.61, "cop30_slope": 0.96,
         "fabdem_slope": 0.60, "srtm_elev": 62.7, "cop30_elev": 60.8},
        {"box": "Urban (Lahore)", "srtm_slope": 2.14, "cop30_slope": 0.71,
         "fabdem_slope": 0.22, "srtm_elev": 212.9, "cop30_elev": 215.2},
        {"box": "Potohar (Lai Nullah)", "srtm_slope": 3.75, "cop30_slope": 3.74,
         "fabdem_slope": 3.21, "srtm_elev": 530.6, "cop30_elev": 534.3},
    ],
    "in_the_mountains": "All three agree. Over the Karakoram the spread is 0.7 degrees on a 32 "
                        "degree slope and under 4 m of elevation. For the landslide, avalanche and "
                        "snow lanes, which live in that terrain, a DEM swap changes nothing worth "
                        "the revalidation.",
    "on_flat_ground": "They disagree badly, and in the direction physics predicts. Over Lahore SRTM "
                      "reports 2.14 degrees of mean slope where FABDEM reports 0.22 - nearly ten "
                      "times more - because SRTM is measuring rooftops and trees. Over the Indus "
                      "plain at Sukkur, 1.61 against 0.60. Flat terrain is where the error lives.",
    "it_already_bit_us": "This was not academic. The urban-runoff audit on the same day used SRTM "
                         "slope to decide which districts count as flat, and that control was "
                         "biased in exactly the flat built-up districts the audit was about. "
                         "Recomputed on Copernicus GLO-30 the residual built-up correlation moved "
                         "from +0.001 to +0.069 - still weak, but about seventy times larger and "
                         "positive. See board_urban_runoff.CONFOUND['corr_by_dem'].",
    "fabdem_buys_nothing_here": "COP30 and FABDEM returned the SAME correlation to three decimals "
                                "(+0.069, n=286). Where the two agree, the openly licensed one "
                                "wins and the non-commercial licence is not worth taking on.",
}

RECOMMENDATION = (
    "Integrate nothing blindly, and do not swap the DEM wholesale. The measured position: "
    "(1) InSAR - unavailable for Pakistan at any price NCOP can pay, confirmed twice. "
    "(2) GEDI - reachable and covers Pakistan, but it samples along tracks rather than mapping, so "
    "it is a canopy and fuel-load input for the fire lane, never a terrain surface. "
    "(3) The DEM - this is where the value is, and it is NARROW. In mountain terrain SRTM, "
    "Copernicus GLO-30 and FABDEM agree closely, so the landslide, avalanche and snow lanes should "
    "be left alone. On flat ground SRTM over-states slope by up to ten times because it includes "
    "canopy and rooftops, so anything computed on flat terrain - slope controls, HAND, flood "
    "susceptibility in the plains, and any future urban work - should read Copernicus GLO-30 "
    "instead. FABDEM is better still on paper but returned an identical answer here and carries a "
    "non-commercial ShareAlike licence, so it is not worth the legal cost on this evidence. "
    "The cheapest correct change is therefore a TARGETED one: use GLO-30 where the ground is flat, "
    "keep SRTM elsewhere until a measurement says otherwise, and re-measure before each move."
)
# ---------------------------------------------------------------------------
VERDICT = (
    "DO NOT attempt an InSAR road-lane layer, and the reason is availability, not merit. The "
    "literature behind item 14 is sound and NCOP already registers the Karakoram Highway corridor "
    "as a landslide pilot citing exactly that work. But the two free operational displacement "
    "products cover Europe and North America respectively - OPERA DISP-S1 stops at Panama - no "
    "InSAR velocity asset is reachable from Earth Engine at all, and Earth Engine serves Sentinel-1 "
    "GRD, which has thrown away the phase that InSAR needs. Producing it in-house means "
    "persistent-scatterer time-series processing of SLC scenes, which is a research programme on "
    "hardware NCOP does not have. The observed Pakistani velocity ranges are recorded here as a "
    "reference line so that a future layer can be sanity-checked, and nothing triggers on them."
)

REOPEN_IF = {
    "condition": "OPERA DISP-S1, or an equivalent, extends its footprint to South Asia - or EGMS-"
                 "style national processing becomes available for Pakistan.",
    "check": "Re-probe the Earth Engine ids in EE_PROBE['absent'] together with the controls in "
             "EE_PROBE['controls_present']. An absence is only meaningful while the controls pass.",
    "what_would_still_be_true": "It would remain a STATIC conditioning attribute. It could sharpen "
                                "which road segments are fragile; it could never give the lane a "
                                "day or an hour.",
}

FINDINGS = [
    "The literature behind item 14 is sound - three Pakistani KKH InSAR studies agree - and "
    "landslide_model already registers the Hunza-Nagar / KKH corridor as a pilot citing it.",
    "EGMS covers Europe only; OPERA DISP-S1 covers North America only, stopping at Panama.",
    "Eleven candidate Earth Engine ids were probed and all are absent, with three controls passing, "
    "so no InSAR velocity asset is reachable from Earth Engine at all.",
    "Earth Engine serves Sentinel-1 GRD, which has discarded the interferometric phase, so the raw "
    "ingredient is not there either.",
    "Every Pakistani study cited processed SLC scenes itself - a research programme, not an "
    "integration, and on hardware this project does not have.",
    "Even if obtained it would be a static attribute: it says which slopes creep, never which fails "
    "this week.",
    "Observed ranges are recorded for future sanity-checking: 0 to 364 mm/yr along the KKH, and "
    "-114 to +20 mm/yr line-of-sight in the Hunza Valley.",
]
