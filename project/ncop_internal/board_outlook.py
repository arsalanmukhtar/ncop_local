"""Weekly outlook: the board's numbers turned into sentences an operator can read out.

WHAT THIS IS
    The Decision Board ranks districts. It does not say, in words, what is going to happen and
    where. This module writes that: one narrative per day, per hazard, per level band, naming the
    affected districts, for all sixteen hazards NCOP carries.

WHAT IT IS NOT
    It fetches nothing. It computes no hazard. Every number in a sentence here was already worked
    out by decision_board.build() and is already in the board document; this module only groups and
    words it. If a hazard is quiet, it says nothing about it - absence is not an all-clear, which is
    why each day also carries how many districts were looked at.

    It is NOT the PMD fallback outlook. district_reports.ecmwf_outlook() already writes a
    PMD-shaped weekly outlook for the Weather Report panel, but that one covers four hazards
    (rain, snow, heat index, wind) and exists because PMD's own NWFC outlook cannot be reached
    through Cloudflare. This one covers all sixteen and is driven by the operator's hazard
    selection on the board.

WHY THE SENTENCES ARE SHAPED THE WAY THEY ARE
    Warning-message research is unusually consistent about what a message must contain, and the
    order is not a style choice:

    * Mileti & Sorensen, "Communication of Emergency Public Warnings: A Social Science Perspective
      and State-of-the-Art Assessment", ORNL-6609, Oak Ridge National Laboratory, August 1990
      (161 pp), prepared for FEMA/DOE - the five contents a warning must carry: SOURCE, HAZARD,
      LOCATION, TIME, GUIDANCE. Every record here carries all five: `src` (source), `h` (hazard),
      `where` (location), the day it sits under (time) and `action` (guidance).

    * Sutton, "Content Mapping: An Experimental Analysis of Missing Message Content", Journal of
      Contingencies and Crisis Management, published online 5 August 2026,
      DOI 10.1111/1468-5973.70213 - a 2x7 experiment removing one content element at a time.
      HAZARD IMPACT had the largest effect on whether people understood, believed, personalised and
      acted on a message - larger than the hazard name and larger than protective-action guidance.
      That is why `impact` is a first-class field on every record and why the UI gives it the most
      room, instead of leading with the hazard label and a number.

    * WMO-No. 1150, "WMO Guidelines on Multi-hazard Impact-based Forecast and Warning Services",
      Part I (2015) and Part II (December 2021) - the impact-based framing: say what the weather
      will DO to people and infrastructure, not only what the weather will BE. NCOP can do this
      honestly because it already measures who and what is inside each hazard area (`people`, `x`).

    * OASIS Common Alerting Protocol v1.2 - headline / description / instruction, which is the
      three-part shape each record renders in, so a record can be lifted into a CAP message
      without rewriting it.

INTERLINKAGE
    Hazards here are not independent and the outlook says so in two ways. `chain` is the standing
    physical link (rain -> landslides; new snow -> snow slides; drought -> fire and food). `sit` is
    the measured one: the knock-on effects situation.build() already worked out for those exact
    districts on that exact day, quoted as they were written.

WHAT IS NOT APPROVED
    The 0-4 ladder is an NCOP proposal, and so is every impact and action sentence in COPY below
    unless it carries a citation. NDMA has not approved them. Where a sentence is NCOP's own
    drafting rather than a published impact table, the hazard's `gap` says so, in the same style
    hazard_season.py uses for its seasons.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

log = logging.getLogger(__name__)

VERSION = 1

# Seven days: today and the six after it, which is the span PMD's own weekly outlook runs
# (Tuesday 8 December through Monday 14 December, for instance). The outlook always STARTS at the
# board's own today - a day already past is never shown, however old the document in memory is.
DAYS = 7
MAX_NAMES = 8            # district names spelled out per province before "and N more"
MAX_CHAIN_SIT = 2        # measured knock-on effects quoted per record
MAX_RECORDS_DAY = 60     # a hard stop, so a pathological build cannot bloat the document

# Province order: the way PMD and NDMA bulletins read the country, north to south, so an operator
# scanning the outlook finds a province where they expect it rather than alphabetically.
PROVINCE_ORDER = ["Gilgit Baltistan", "Azad Kashmir", "Khyber Pakhtunkhwa", "Islamabad",
                  "Punjab", "Balochistan", "Sindh"]

# ---------------------------------------------------------------------------------------- copy
# impact: what it DOES, by level (Sutton 2026: the element that mattered most).
# action: the protective action (ORNL-6609 "guidance").
# chain:  the standing physical link to other hazards on the board.
# cites:  published sources for the wording. Where there is none, `gap` says whose words these are.
COPY = {
    "dust": {
        "impact": {
            1: "Hazy air with coarse dust above the WHO 24-hour guideline. Noticeable to people "
               "with asthma or heart conditions.",
            2: "Thick dust. Visibility drops on open roads, outdoor work becomes unpleasant, and "
               "people with lung or heart conditions are affected.",
            3: "Heavy dust. Expect poor visibility on highways and at airstrips, grit in machinery "
               "and water, and a clear rise in breathing complaints.",
            4: "A dust storm. Visibility can fall to a few hundred metres, roads and airstrips "
               "become dangerous or unusable, and everyone outdoors is affected, not only the "
               "vulnerable.",
        },
        "action_by_level": {
            1: "Note it. Advise people with asthma or heart conditions to keep medication to hand.",
            2: "Advise masks and closed windows, and warn drivers on open highways.",
            3: "Warn road and airport operators. Keep outdoor workers, schoolchildren and "
               "livestock under cover where possible.",
            4: "Treat as a transport hazard first: warn highway and airstrip operators to expect "
               "closures, and keep people off open roads. Keep clinics ready for breathing cases.",
        },
        "chain": "Blowing dust is driven by strong wind over dry ground, so it follows the Strong "
                 "wind lane and the dry end of the Drought lane. It also pushes the coarse half of "
                 "air pollution up without moving the PM2.5 AQI much, which is why it is its own "
                 "lane - read Air pollution beside it, not instead of it.",
        "gap": "The concentrations are CAMS; the consequence wording is the board's own drafting. No "
               "NDMA or PDMA dust impact table was found to check it against, and the link from a "
               "concentration to a visibility in metres is not published here.",
    },
    "quake": {
        # Worded off the Modified Mercalli degrees each level is cut at: Watch is MMI V-VI,
        # Advisory VI-VII, Warning VII-VIII, Severe VIII and up.
        "impact": {
            1: "Shaking felt by nearly everyone indoors. Crockery and windows rattle, loose objects "
               "fall. Damage is unlikely.",
            2: "Strong shaking. Plaster cracks, weak chimneys and parapets fall, and poorly built "
               "mud-brick (kutcha) walls crack. Well-built houses are mostly unharmed.",
            3: "Very strong shaking. Kutcha and unreinforced masonry houses are likely to be damaged "
               "and some will collapse. Expect fallen walls, blocked lanes and people trapped.",
            4: "Severe shaking. Widespread collapse of kutcha and unreinforced masonry buildings, "
               "damage even to engineered structures, and landslides on steep slopes. Treat as a "
               "mass-casualty event until proven otherwise.",
        },
        "action_by_level": {
            1: "No action beyond noting it. Expect calls from the public asking what happened.",
            2: "Ask district administrations to check schools, hospitals and older masonry for "
               "cracks before reoccupation. Watch for aftershocks.",
            3: "Send assessment teams now and check hospitals, schools and bridges first. Keep "
               "people out of damaged buildings - aftershocks bring down what the first shock "
               "cracked. Open the district control room.",
            4: "Treat as a mass-casualty event: search and rescue, field medical, and route "
               "clearance in parallel. Assume roads and phones are cut and verify rather than "
               "assume. Aftershocks will continue for days.",
        },
        "chain": "Strong shaking triggers landslides and rockfall on steep ground, can dam or "
                 "breach streams, and damages the canals, roads and bridges every other response "
                 "depends on. In the north it can destabilise glacial-lake moraines. Read the same "
                 "districts under Landslides and Glacial-lake floods.",
        "gap": "The intensity is the published Allen, Wald & Worden (2012) equation. The "
               "consequence wording is the board's own drafting against the Modified Mercalli damage "
               "descriptions - no NDMA or PDMA earthquake impact table was found to check it "
               "against, and it is not calibrated to Pakistan's building stock.",
    },
    "tsunami": {
        "impact": {
            1: "An offshore earthquake large enough to be worth asking about. Nothing is known "
               "about a wave.",
            2: "A tsunami-capable earthquake has happened offshore. If a wave is generated, the "
               "Makran coast has little warning time - minutes to about an hour, not hours.",
            3: "A large, shallow offshore earthquake in the zone that has produced a destructive "
               "tsunami before. Low-lying fishing settlements, harbours and the delta are the "
               "exposed ground.",
            4: "Not used by this lane.",
        },
        "action_by_level": {
            1: "Note it and check the warning agency.",
            2: "Contact PMD and the national tsunami warning arrangements NOW and act on what they "
               "say, not on this screen. Alert district administrations along the coast to stand by.",
            3: "Contact PMD immediately and, pending their word, move people off beaches, harbours "
               "and low-lying shoreline to higher ground. Natural warning stands on its own: anyone "
               "on the coast who felt long or strong shaking, or sees the sea withdraw, should go "
               "inland and uphill without waiting to be told.",
            4: "Not used by this lane.",
        },
        "chain": "The earthquake that raises this screen is itself on the Earthquake shaking lane, "
                 "and the coastal districts it names are the same ones the Rough seas lane covers.",
        "gap": "This is a magnitude-depth-location screen, not a tsunami model. The board holds no "
               "source model, no propagation model and no inundation mapping, and USGS states its "
               "own oceanic flag does not mean a tsunami exists. Only PMD and the national tsunami "
               "warning arrangements can issue a warning; this lane cannot and does not.",
    },
    "rain": {
        "impact": {
            1: "Enough rain to wet the ground and slow traffic. Water stands in low spots.",
            2: "Water ponds on roads and in low ground. Unpaved roads turn soft, and small streams "
               "and nullahs start to rise.",
            3: "Local flooding of streets and fields is likely. Nullahs and hill torrents can fill "
               "within hours, and mud-brick (kutcha) walls soak and weaken.",
            4: "Rain at this rate has put towns under water and cut roads in Pakistan before. "
               "Expect flooded streets, roads cut and kutcha houses damaged.",
        },
        "action": "Clear drains and culverts before the rain. Keep people out of nullahs and dry "
                  "channels, which fill fastest. Move vehicles and livestock off low ground.",
        "chain": "Heavy rain is the common cause behind landslides, flash floods in hill torrents, "
                 "water over roads and, days later, river flood. Read the same days under "
                 "Landslides and River floods.",
        "gap": "The rain bands are ECMWF readings; the consequence wording is the board's own drafting. "
               "No NDMA or PDMA impact table for rainfall amounts was found to check it against.",
    },
    "snow": {
        "impact": {
            1: "A dusting that settles on high ground. Passes turn slippery.",
            2: "Snow settles on the roads. High passes become hard to use and link roads to valley "
               "villages can close.",
            3: "Roads over the passes are likely to close. Villages can be cut off, and roofs start "
               "to carry weight.",
            4: "Passes close and stay closed. Villages cut off for days, weak roofs and sheds at "
               "risk of collapse, and livestock exposed.",
        },
        "action": "Pre-position snow-clearing plant at the passes. Stock food, fuel and medicine in "
                  "valley villages before the fall, not after. Warn travellers off the passes.",
        "chain": "New snow feeds snow slides on steep ground within days, and melts into the "
                 "streams later. Read the same days under Snow slides, and the snowmelt lines in "
                 "the district card.",
        "gap": "The snow bands are ECMWF readings; the consequence wording is the board's own drafting.",
    },
    "heat": {
        "impact": {
            1: "Fatigue is possible with long exposure or hard work outdoors (Caution).",
            2: "Heat cramps and heat exhaustion are possible, and heat stroke is possible with long "
               "exposure or hard work outdoors (Extreme Caution).",
            3: "Heat cramps and heat exhaustion are likely, and heat stroke is probable with "
               "continued activity (Danger).",
            4: "Heat stroke is highly likely (Extreme Danger).",
        },
        "action": "Move outdoor work to the early morning and stop it in the afternoon. Water and "
                  "shade at every work site. Check on older people, infants and anyone working or "
                  "sleeping outside; open the cooling centres where the province has them.",
        "chain": "Heat and air pollution hit the same people - older adults, children and outdoor "
                 "workers - and often fall on the same districts. Read Air pollution with it.",
        "cites": ["US National Weather Service, Heat Index chart - effects by category "
                  "(Caution 80-90 degF, Extreme Caution 90-105, Danger 105-130, Extreme Danger "
                  "130+), https://www.weather.gov/safety/heat-index - the effect wording is NWS's",
                  "WMO-No. 1150 Part I (2015), Guidelines on Multi-hazard Impact-based Forecast "
                  "and Warning Services - the impact-based framing"],
        "gap": "NWS offices do not all use the same category boundaries: one published set runs "
               "90-103 degF and 103-124 instead. The board uses the 90-105/105-130/130+ set, which is "
               "what its degC bands match. The effects are for shade - in full sun the heat index "
               "runs several degrees higher.",
    },
    "cold": {
        "impact": {
            1: "A cold day for Pakistan, not just a cold night. Unheated rooms stay cold all day; "
               "infants, older people and anyone sleeping outside are the ones at risk.",
            2: "Standing water freezes and stays frozen through the day. Hand pumps and exposed "
               "pipes can freeze, and night frost settles on standing crops.",
            3: "A hard freeze lasting all day. Pipes burst, roads ice over in the shade, and "
               "livestock without shelter are at risk.",
            4: "Severe cold. With wind, exposed skin is at risk within minutes, and shelter and "
               "heating fuel become life-safety needs rather than comforts.",
        },
        "action": "Open shelters for people sleeping outside and get heating fuel to them. Warn "
                  "against unvented gas heaters and coal braziers in sealed rooms - carbon "
                  "monoxide kills indoors during cold spells. Lag pipes and shelter livestock.",
        "chain": "Cold nights and dense fog come from the same clear, still air over the plains, so "
                 "they usually fall on the same districts. Read Dense fog with it.",
        "gap": "This is the daily MEAN free-air temperature, not a frost forecast for a particular "
               "field, and the consequence wording is the board's own drafting.",
    },
    "wind": {
        "impact": {
            1: "Gale-force gusts. Loose sheets, hoardings and tree branches come down, and small "
               "boats should stay in harbour.",
            2: "Storm-force gusts. Trees uproot, tin roofs lift, and power and telephone lines come "
               "down.",
            3: "Hurricane-force gusts. Widespread damage to weak structures - roofs off, poles "
               "down, long power outages.",
            4: "Gusts beyond anything the Beaufort scale describes over land. Expect severe "
               "structural damage across the area affected.",
        },
        "action": "Secure loose sheeting, hoardings and scaffolding now, not during the gusts. Keep "
                  "boats in. Expect power cuts and have the line crews ready.",
        "chain": "The strongest gusts usually arrive with the thunderstorms or the cyclone that "
                 "brings the rain. Read Thunderstorms and Heavy rain for the same days.",
        "cites": ["WMO (1970) The Beaufort Scale of Wind Force - the effects observed on land, "
                  "which is what the wording describes"],
        "gap": "The board's gust bands sit on the gale / storm / cyclone-force steps; the damage "
               "wording is the Beaufort scale's own, but it describes open country, not a "
               "particular Pakistani building stock.",
    },
    "storm": {
        "impact": {
            1: "Thunderstorms with the rain. Lightning, sudden gusts and short bursts of very heavy "
               "rain; dust storms can run ahead of the cells across the plains.",
            2: "Strong thunderstorms. Lightning strikes, hail, squally gusts that take down trees "
               "and poles, and rainfall rates that flood streets within the hour.",
            3: "Severe thunderstorms. Large hail, damaging gusts and intense short-duration rain "
               "over small areas - the kind of rain a city drain cannot take.",
        },
        "action": "Get indoors and off open ground as soon as thunder is heard; lightning kills "
                  "people working in open fields. Keep away from trees, poles and metal sheds, and "
                  "secure loose material before the cells arrive.",
        "chain": "Thunderstorms are where Heavy rain, Strong wind and flash flooding arrive "
                 "together within an hour. Read all three for the same day.",
        "gap": "What makes a thunderstorm damaging rather than ordinary is deep-layer wind shear, "
               "which the board does not carry. A squall line therefore cannot be told apart from "
               "ordinary storms here, which is why Thunderstorms never reaches Severe.",
    },
    "landslide": {
        "impact": {
            1: "Slopes are wetting up. Loose stones and small slips on hill roads are possible.",
            2: "Slopes that slide easily are wet enough to move. Expect single boulders and small "
               "slips onto hill roads.",
            3: "Slides are likely on the steep, easily-moved slopes. Hill roads can be blocked, and "
               "a blocked hill road is what cuts a valley off from help.",
            4: "Widespread slope failure. Roads blocked in several places at once, and houses built "
               "on or below cut slopes are at risk.",
        },
        "action": "Keep clearing plant at the known slide points rather than at the depot. Do not "
                  "park or shelter below cut slopes. Expect to reopen the same stretch twice.",
        "chain": "Landslides are triggered by rain over one to three days, so they follow Heavy "
                 "rain by hours to days - read the rain for the days BEFORE, not only this one.",
        "gap": "Board drafting. The levels come from the rainfall-threshold rule and NASA LHASA2, "
               "but no published landslide impact table for Pakistan was found, and neither source "
               "predicts WHICH slope fails - only that the conditions for failure are met.",
    },
    "avalanche": {
        "impact": {
            1: "Fresh snow is loading the steep slopes. Small slides are possible in gullies.",
            2: "Enough new snow on steep snowy ground for slides to be possible. Open slopes and "
               "gullies are the places to stay out of.",
            3: "Slides are likely on steep snowy ground. Roads, tracks and houses below gullies are "
               "the exposed places.",
            4: "Large slides likely, able to reach the valley floor and the road.",
        },
        "action": "Close the tracks and roads that run below known avalanche gullies. Keep work "
                  "parties off steep open slopes until the snow settles.",
        "chain": "Snow slides follow new snow over about three days. Read Snow for the days before "
                 "this one.",
        "gap": "Board drafting. The new-snow amounts follow European avalanche-warning practice, "
               "which was developed for the Alps; Pakistan has no national avalanche danger scale "
               "to word these consequences against, and the level says nothing about which gully "
               "will run.",
    },
    "air": {
        # Filled from aqi_engine so the AQI wording lives in exactly one place. See _air_copy().
        "impact": {},
        "action": "",
        "chain": "Smog and dense fog are the same grey morning seen two ways, and both sit over the "
                 "plains in the cold, still air. Read Dense fog and Cold with it.",
        "cites": ["US EPA (2024) Technical Assistance Document for the Reporting of Daily Air "
                  "Quality (AQI), EPA-454/B-24-002, Table 5 PM2.5 column - the health statements "
                  "are EPA's, quoted as written"],
        "gap": "The AQI standard and its health advice are not yet approved for use by NDMA, "
               "and only PM2.5 is actually measured across Pakistan.",
    },
    "fog": {
        "impact": {
            1: "Visibility down to a kilometre or two. Traffic slows and the first flights start to "
               "slip.",
            2: "Fog by the WMO definition - under a kilometre. Motorway speeds are unsafe, "
               "rear-end collisions rise, and flights are delayed.",
            3: "Visibility down to a few hundred metres. Motorways in Punjab are commonly closed "
               "at this level, and pile-ups happen where fast traffic runs into the bank.",
            4: "Visibility under 200 metres. Road and air travel effectively stop.",
        },
        "action": "Lights on, speed down, following distance up, and never stop on the carriageway. "
                  "Expect motorway closures and flight delays; check before setting out.",
        "chain": "Dense fog forms in the same cold, still, humid air that brings the cold nights "
                 "and holds the smog in. Read Cold and Air pollution with it.",
        "cites": ["WMO (2018) Guide to Instruments and Methods of Observation (WMO-No. 8), "
                  "Volume I: definition of fog as visibility below 1 km"],
        "gap": "The motorway-closure consequence is Pakistani operational experience, not a "
               "published visibility-to-closure threshold. No National Highways & Motorway Police "
               "closure rule was found to cite.",
    },
    "fire": {
        "impact": {
            1: "The fuel is drier and the weather pushier than this place usually sees in this "
               "month. A fire that starts will run faster than it normally would here.",
            2: "Conditions well outside normal for this place and month. Expect fires to spread and "
               "to be harder to hold at the line.",
            3: "Among the worst conditions this place sees in this month. A single ignition can "
               "become a running fire in pine forest or scrub.",
            4: "At the extreme of what this place records for this month. Hold nothing back on "
                "first attack.",
        },
        "action": "Stop stubble and rubbish burning. Watch roadside and railside ignitions, which "
                  "are the common start. Pre-position water and spotters near pine forest and "
                  "scrub, and keep access tracks clear.",
        "chain": "Fire danger is built by Drought and Heat and is finished off by Strong wind, "
                 "which decides how fast a fire runs. Read all three.",
        "gap": "The level is this cell's own monthly percentile, not an absolute fire-danger class: "
               "EFFIS's absolute classes were measured against Pakistan and rejected. It means "
               "'unusual for here and now', not 'extreme in world terms'.",
    },
    "flood": {
        "impact": {
            1: "River levels are climbing towards the low flood limit. Nothing is out of bank yet.",
            2: "Low-level flooding along the reaches named. Riverbed (kacha) settlements, crops and "
               "livestock go first.",
            3: "Flooding above the low limit. Move people and livestock out of the kacha area now; "
               "link roads along the river can be cut.",
            4: "High to very high flood. Protective bunds are under load, and a breach puts a large "
               "area under water quickly.",
        },
        "action": "Evacuate the kacha area early rather than during the peak. Watch the bunds and "
                  "the barrage figures. Keep boats, rations and a route out ready for the "
                  "settlements between the bunds.",
        "chain": "River flood follows rain in the catchment by one to several days, so the rain that "
                 "causes it may have fallen upstream and outside the district. Read the barrage and "
                 "reservoir lines in the district card.",
        "gap": "Board drafting. The levels are the National Flood Watch's own; the consequence "
               "wording is the board's own and is not the Federal Flood Commission's or a PDMA's. A "
               "district carries the level of the reach that touches it, which does not mean the "
               "whole district floods.",
    },
    "glof": {
        "impact": {
            2: "A glacier-lake gauge is in its Warning band. Nullahs downstream can rise with no "
               "rain falling at all.",
            3: "Pre-alarm at the gauge. If the lake lets go, the wave reaches the valley floor in "
               "minutes to about an hour, and it carries boulders and ice with it.",
            4: "Alarm at the gauge. Clear the channel, the crossings and the bridge approaches "
                "downstream now.",
        },
        "action": "Clear the channel and the low bank downstream. Sound the valley alert. Do not "
                  "wait for rain as a cue - a glacial-lake flood does not need any.",
        "chain": "Glacial-lake floods are driven by melt, which is driven by Heat and by warm rain "
                 "on snow - not by rain alone. Read the snowmelt lines in the district card.",
        "gap": "One gauge speaks for one valley. A lake can burst above a gauge that never sees it "
               "coming, so a quiet gauge is not an all-clear for the valley.",
    },
    "food": {
        "impact": {
            1: "The Food Security Watch is flagging stress here. The things to watch are food "
               "prices and household stocks, not the weather.",
            3: "Warning level. Households are cutting meals or selling what they own to eat.",
            4: "Alert level. This needs a food-security response, not a weather response.",
        },
        "action": "Pass this to the food-security and social-protection side rather than the "
                  "weather desk. Check market prices and the standing transfer lists.",
        "chain": "Food insecurity is the slow consequence of Drought, River floods and lost "
                 "harvests. Read Drought with it, and the flood history for the district.",
        "gap": "A background lane: it is slow-moving context and does not rank districts unless "
               "the operator switches it on. Its thresholds are not approved, and part of the "
               "register behind it is hand-entered and expires.",
    },
    "drought": {
        "impact": {
            1: "Rain over the last 90 days is under three-quarters of normal. Rangeland and "
               "rain-fed (barani) crops feel it first.",
            2: "Dry, and the vegetation is showing it. Rain-fed sowing is at risk and drinking-water "
               "sources in the barani belt are drawing down.",
            3: "Rain under half of normal with the vegetation badly stressed. Crop failure and water "
               "shortage in the areas named.",
        },
        "action": "Check drinking-water supply and fodder before the crop. Watch the barani belt "
                  "and the rangelands, where there is no canal to fall back on.",
        "chain": "Drought is the standing background to Food insecurity and it is what raises "
                 "Forest and scrub fire danger. Read both with it.",
        "gap": "A background lane: it does not rank districts unless the operator switches it on, "
               "and it never reaches Severe, because that needs an official drought declaration.",
    },
    "pmd": {
        "impact": {
            1: "PMD has something out for this district.",
            2: "PMD has an advisory out for this district.",
            3: "PMD has a warning out for this district.",
            4: "PMD has its most serious warning out for this district.",
        },
        "action": "Follow PMD's own wording in the warning. PMD is the national authority for "
                  "weather warnings; the board shows what it issued and does not re-grade it.",
        "chain": "A PMD warning normally names the same hazard the forecast lanes are showing. "
                 "Where they disagree, PMD's wording is the official position.",
        "gap": "There is deliberately no board impact or advice text for this lane beyond pointing "
               "at PMD's own. PMD is the national authority for weather warnings, and putting "
               "board wording next to an official warning would invite the two to be read as "
               "equals.",
    },
}

# Which hazard each knock-on effect belongs under. situation.build() files its signals by DISTRICT,
# not by hazard, so without this a landslide-onto-a-road effect would be quoted under the district's
# Air pollution paragraph as readily as under its Landslides one - which is how a reader ends up
# believing smog closed the Karakoram Highway. A kind with no entry here is simply not quoted;
# tests_board_outlook.py fails if situation.ORDER grows a kind this map does not cover, so the
# choice has to be made deliberately rather than by default.
SIT_HAZARD = {
    "snow_road": "snow", "avalanche_road": "avalanche", "landslide_road": "landslide",
    "water_road": "rain", "runoff": "rain", "ice_road": "cold", "fog_road": "fog",
    "barrage": "flood", "reservoir": "flood", "glofas": "flood", "floodhub": "flood",
    "snowmelt": "flood", "glof_blind": "glof",
}

# The verb phrase that joins the hazard to its districts. PMD's own outlook reads
# "<Hazard> is expected in <where>", which is the cadence an operator already knows - but
# "Landslides is expected" is not English, and a PMD warning is not "expected", it is in force.
# One short phrase per hazard is cheaper than a grammar engine and reads better than either.
LEAD = {
    "rain": "is expected in", "snow": "is expected in", "heat": "is expected in",
    "cold": "is expected in", "wind": "is expected in", "storm": "are expected in",
    "landslide": "are likely in", "avalanche": "are possible in", "air": "is expected in",
    "fog": "is expected in", "fire": "is raised in", "flood": "are expected along the rivers in",
    "glof": "are a risk in", "food": "is flagged in", "drought": "conditions continue in",
    "pmd": "is in force for",
}
LEAD_DEFAULT = "is expected in"

# The order hazards are read out in: life-safety and fast-moving first, slow context last. This is
# NOT the ranking - the board's ladder does that. It is only the order of the paragraphs on a day,
# so an operator reads the thing that can kill someone this afternoon before the thing that will
# matter at harvest.
HAZARD_ORDER = ["glof", "flood", "storm", "rain", "wind", "landslide", "avalanche", "snow",
                "heat", "cold", "fog", "air", "fire", "pmd", "drought", "food"]

REFS = [
    {"id": "ornl6609",
     "text": "Mileti, D.S. & Sorensen, J.H. (1990) Communication of Emergency Public Warnings: "
             "A Social Science Perspective and State-of-the-Art Assessment. ORNL-6609, Oak Ridge "
             "National Laboratory, August 1990, 161 pp, prepared for FEMA and the US Department "
             "of Energy.",
     "use": "The five contents every warning must carry: source, hazard, location, time, "
            "guidance. Each outlook record carries all five."},
    {"id": "sutton2026",
     "text": "Sutton, J. (2026) Content Mapping: An Experimental Analysis of Missing Message "
             "Content. Journal of Contingencies and Crisis Management, published online "
             "5 August 2026, DOI 10.1111/1468-5973.70213.",
     "use": "A 2x7 experiment removing one message element at a time. Hazard IMPACT had the "
            "largest effect on understanding, believing, personalising and deciding - larger than "
            "the hazard name and larger than protective-action guidance. That is why impact leads "
            "each paragraph here instead of the hazard label."},
    {"id": "wmo1150",
     "text": "WMO-No. 1150, WMO Guidelines on Multi-hazard Impact-based Forecast and Warning "
             "Services, Part I (2015) and Part II (December 2021).",
     "use": "Say what the weather will do to people and infrastructure, not only what it will be. "
            "The board can do this because it measures who and what is inside each hazard area."},
    {"id": "cap12",
     "text": "OASIS Common Alerting Protocol (CAP) Version 1.2.",
     "use": "The headline / description / instruction shape each record renders in, so a record "
            "can be lifted into a CAP message without being rewritten."},
]

NOTES = [
    "Every number here was already worked out for the board. This tab fetches nothing and computes "
    "no hazard of its own; it groups the board's own district entries and words them.",
    "A hazard that says nothing is not an all-clear. Each day shows how many districts were looked "
    "at, and each hazard carries its season, so a quiet reading can be told apart from a hazard "
    "that is out of its season.",
    "Impact leads each paragraph on purpose. In Sutton's 2026 content-mapping experiment, hazard "
    "impact mattered more to whether people understood and acted than the hazard's name or even "
    "the protective action.",
    "The impact and action sentences are the board's drafting unless they carry a citation, and NDMA "
    "has not approved them. Where there is no published impact table to check against, the hazard "
    "says so in its own gap note.",
    "This is not PMD's outlook. PMD is the national authority for weather warnings; where a PMD "
    "warning is in force it is shown as issued and is not re-graded here.",
]


# Only used when paragraph() is called without the board's own INFRA_LABELS.
INFRA_FALLBACK = {"roads_km": "km of road", "schools": "schools", "health": "health facilities",
                  "bridges": "road bridges", "settlements": "settlements",
                  "built_up_km2": "km2 of built-up land"}


def _air_copy():
    """Air pollution impact and action, taken from aqi_engine so the EPA wording lives in one place."""
    try:
        from .aqi_engine import _PLAIN, _PM_STATEMENTS
    except Exception:                                   # noqa: BLE001 - a rename must not kill the board
        log.warning("board_outlook: AQI health wording unavailable", exc_info=True)
        return
    # The board's air levels map 1:1 onto the EPA categories above "moderate".
    cats = {1: "usg", 2: "unhealthy", 3: "very_unhealthy", 4: "hazardous"}
    impact, acts = {}, []
    for lvl, cat in cats.items():
        impact[lvl] = _PLAIN.get(cat) or ""
        st = _PM_STATEMENTS.get(cat) or {}
        line = " ".join(x for x in (st.get("sensitive"), st.get("everyone")) if x)
        if line:
            acts.append((lvl, line))
    COPY["air"]["impact"] = {k: v for k, v in impact.items() if v}
    COPY["air"]["action_by_level"] = dict(acts)
    COPY["air"]["action"] = ("Follow the advice for the level shown. Masks that filter PM2.5, not "
                            "surgical masks, are what help outdoors.")


_air_copy()


EG_LIMIT = 100           # characters of a worked reading before it is cut at a clause boundary


def _example(name: str, v: str, limit: int = EG_LIMIT):
    """'Peshawar: forecast PM2.5 247 ug/m3' from the district and the entry's own reading.

    Two things have to be handled. Some sources already open with a place name ("Peshawar:
    forecast PM2.5 ...", because the reading is a city station's), which would otherwise print as
    "Peshawar: Peshawar: ...". And some carry a whole paragraph of backtest detail after the
    number, which belongs in the district card, not in a one-line example.
    """
    v = (v or "").strip()
    if not v:
        return None
    low, nm = v.lower(), (name or "").strip()
    if nm and low.startswith(nm.lower() + ":"):
        v = v[len(nm) + 1:].strip()
    elif nm and low.startswith(nm.lower() + " "):
        v = v[len(nm):].strip()
    if len(v) > limit:
        # Prefer the opening bracket: what follows it is almost always the qualifier
        # ("(hazardous; likely range ...; right category 71% ...)"), and cutting at the LAST
        # clause break instead would keep half of that and drop the closing bracket.
        cut = v.find(" (")
        if cut < 12:                 # too early to be the qualifier: it is part of the reading
            cut = max(v.rfind("; ", 0, limit), v.rfind(", ", 0, limit))
        v = (v[:cut] if cut >= 12 else v[:limit].rsplit(" ", 1)[0]).rstrip(" ,;") + "…"
    return f"{nm}: {v}" if nm else v


def _label(d: date) -> str:
    """'8 December, 2026 Tuesday' - the form PMD's own outlook uses, which NCOP already renders."""
    return f"{d.day} {d:%B}, {d.year} {d:%A}"


def _when(day: int) -> str:
    return {0: "Today", 1: "Tomorrow"}.get(day) or f"In {day} days"


def _prov_key(p: str):
    try:
        return (PROVINCE_ORDER.index(p), p)
    except ValueError:
        return (len(PROVINCE_ORDER), p)


def _group_where(names_by_prov: dict) -> list:
    out = []
    for prov in sorted(names_by_prov, key=_prov_key):
        names = sorted(names_by_prov[prov])
        out.append({"p": prov or "Elsewhere", "d": names[:MAX_NAMES],
                    "more": max(0, len(names) - MAX_NAMES)})
    return out


def _join(names: list) -> str:
    names = [x for x in names if x]
    if not names:
        return ""
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def where_text(where: list) -> str:
    """'Balochistan (Chaman, Pishin and 2 more) and Sindh (Dadu)' - location, ORNL-6609."""
    parts = []
    for g in where or []:
        names = list(g.get("d") or [])
        if g.get("more"):
            names.append(f"{g['more']} more")
        inner = _join(names)
        parts.append(f"{g['p']} ({inner})" if inner else g["p"])
    return _join(parts)


def _exposure_text(people, x, infra_labels) -> str:
    """NCOP's measured exposure, in words. WMO-1150: impact, not only weather."""
    bits = []
    if people:
        bits.append(f"about {int(people):,} people")
    for key in ("roads_km", "schools", "health", "bridges", "settlements"):
        v = (x or {}).get(key)
        if v:
            lab = (infra_labels or {}).get(key) or key
            bits.append(f"{v:,.0f} {lab}" if isinstance(v, float) else f"{v:,} {lab}")
        if len(bits) >= 4:
            break
    if not bits:
        return ""
    return f"Inside the area at this level: {_join(bits)}."


SUMMARY_MAX = 4          # hazards spelled out in a day's opening paragraph
SUMMARY_PROVS = 5        # provinces named in one clause before "and elsewhere"


def day_summary(recs, hazards, ladder) -> str:
    """The day in one paragraph, in the cadence PMD's own weekly outlook uses.

    PMD writes a short sentence per hazard naming regions, not districts - "Rain (snowfall on
    hills) likely in North-East/South Balochistan, Khyber Pakhtunkhwa, Upper Punjab,
    Gilgit-Baltistan and Kashmir." This is that sentence, built from the day's records: worst
    hazard first, provinces only, four hazards at most, with the rest counted rather than listed.
    The detail - districts, impact, exposure, action - is in the paragraphs below it.

    Composed from whichever records it is handed, so it stays true when the operator has only
    some hazards switched on.
    """
    if not recs:
        return ""
    by = {}
    for r in recs:
        g = by.setdefault(r["h"], {"lvl": 0, "n": 0, "provs": []})
        n = int(r.get("n") or 0)
        # Provinces are taken from the WORST band only, so the places named and the district count
        # that follows them describe the same thing. Pooling every band would name a province that
        # is only at Watch and then say "Severe in 14 districts" in the same breath.
        if r["lvl"] > g["lvl"]:
            g["lvl"], g["n"], g["provs"] = r["lvl"], n, []
        elif r["lvl"] < g["lvl"]:
            continue
        else:
            g["n"] += n
        for grp in r.get("where") or []:
            if grp["p"] not in g["provs"]:
                g["provs"].append(grp["p"])
    order = {h: i for i, h in enumerate(HAZARD_ORDER)}
    ranked = sorted(by.items(), key=lambda kv: (-kv[1]["lvl"], order.get(kv[0], 99)))
    out = []
    for h, g in ranked[:SUMMARY_MAX]:
        provs = sorted(g["provs"], key=_prov_key)
        shown = provs[:SUMMARY_PROVS] + (["elsewhere"] if len(provs) > SUMMARY_PROVS else [])
        where = _join(shown)
        band = (ladder or [])[g["lvl"]] if g["lvl"] < len(ladder or []) else str(g["lvl"])
        name = (hazards or {}).get(h) or h
        tail = f", {band} in {g['n']} district{'' if g['n'] == 1 else 's'}" if g["n"] else f", {band}"
        out.append(f"{name} {LEAD.get(h, LEAD_DEFAULT)} {where}{tail}.")
    rest = len(ranked) - SUMMARY_MAX
    if rest > 0:
        out.append(f"{rest} further hazard{'' if rest == 1 else 's'} "
                   f"{'is' if rest == 1 else 'are'} set out below.")
    return " ".join(out)


def _records_for_day(districts, day, hazards, situation_kinds):
    """One record per hazard per level band on this day, with its districts grouped by province."""
    buckets = {}
    for d in districts:
        prov = d.get("province") or ""
        for e in d.get("hazards") or []:
            if int(e.get("lvl") or 0) < 1:
                continue
            eday = e.get("day")
            eday = 0 if eday is None else int(eday)
            if eday != day:
                continue
            h = e.get("h")
            if h not in hazards:
                continue
            b = buckets.setdefault((h, int(e["lvl"])), {"prov": {}, "n": 0, "people": 0, "x": {},
                                                        "src": {}, "conf": [], "eg": None, "sit": []})
            b["prov"].setdefault(prov, set()).add(d["name"])
            b["n"] += 1
            if e.get("people"):
                b["people"] += int(e["people"])
            for k, v in (e.get("x") or {}).items():
                try:
                    b["x"][k] = b["x"].get(k, 0) + float(v)
                except (TypeError, ValueError):
                    pass
            if e.get("src"):
                b["src"][e["src"]] = b["src"].get(e["src"], 0) + 1
            if e.get("conf") is not None:
                try:
                    b["conf"].append(float(e["conf"]))
                except (TypeError, ValueError):
                    pass
            # The worst single reading becomes the worked example, so the paragraph carries a real
            # measured number with its unit and not only a band name.
            if b["eg"] is None:
                b["eg"] = _example(d["name"], e.get("v"))
            # Measured knock-on effects for THIS district on THIS day, quoted as situation.py wrote
            # them. Deduplicated by kind so eight road rows do not become eight sentences.
            for s in (d.get("sit") or []):
                sday = s.get("day")
                if sday is not None and int(sday) != day:
                    continue
                if int(s.get("lvl") or 0) < 2:
                    continue
                kind = s.get("k")
                if SIT_HAZARD.get(kind) != h:
                    continue
                # One sentence per kind, and it should be the WORST one, not whichever district
                # came first in the loop. Before this the day-4 fog line read "3 km of trunk,
                # primary and secondary road" because that district sorted ahead of Narowal's
                # 219 km. `mag` is the signal's size in its own unit (situation._sig); a kind
                # with no size keeps first-come behaviour exactly as before.
                have = next((x for x in b["sit"] if x["k"] == kind), None)
                rank = (int(s.get("lvl") or 0), float(s.get("mag") or 0))
                if have is not None:
                    if rank <= have["_rank"]:
                        continue
                    b["sit"].remove(have)
                elif len(b["sit"]) >= MAX_CHAIN_SIT:
                    continue
                # WHERE the effect is, carried through. A knock-on sentence used to arrive with
                # no district on it at all, so an alert sheet filtered to one province could
                # print a road in another and the reader had no way to tell - the same defect
                # the worked example (`eg`) already had fixed. The names are the signal's own.
                b["sit"].append({"k": kind, "label": (situation_kinds or {}).get(kind) or kind,
                                 "what": s.get("what") or "",
                                 "where": [x for x in (s.get("where") or []) if x][:4],
                                 # How bad and how big, so a sheet collecting effects from several
                                 # days can read them worst-first instead of in day order. A
                                 # blocked road (level 4) must still outrank 260 km of low
                                 # visibility (level 2), which is why the level leads.
                                 "lvl": rank[0], "mag": rank[1] or None, "_rank": rank})
    recs = []
    for (h, lvl), b in buckets.items():
        src = max(b["src"].items(), key=lambda kv: kv[1])[0] if b["src"] else None
        conf = round(sum(b["conf"]) / len(b["conf"]), 2) if b["conf"] else None
        x = {k: (round(v, 1) if k.endswith("_km2") else int(round(v))) for k, v in b["x"].items()}
        # `_rank` is how the worst sentence of each kind was chosen above and is of no use to a
        # reader, so it is dropped rather than published on every record.
        sit = [{k: v for k, v in s.items() if k != "_rank"} for s in b["sit"]]
        recs.append({"h": h, "lvl": lvl, "where": _group_where(b["prov"]), "n": b["n"],
                     "people": b["people"] or None, "x": x or None, "eg": b["eg"],
                     "src": src, "conf": conf, "sit": sit})
    order = {h: i for i, h in enumerate(HAZARD_ORDER)}
    recs.sort(key=lambda r: (-r["lvl"], order.get(r["h"], 99)))
    return recs[:MAX_RECORDS_DAY]


def compose(districts, hazards, ladder, lanes=None, situation=None, infra_labels=None,
            today=None, days=DAYS):
    """The outlook document. Pure composition: no network, no Earth Engine, no hazard logic.

    Days run from `today` to `today` + DAYS - 1 and never backwards: day 0 is today by
    construction, so a board document that outlived its build date cannot show a past day as if
    it were still ahead. The browser checks the dates again before rendering, for the case where
    the board was built before midnight and the page is being read after it.

    districts     the board's own districts list, after _situation() has attached d["sit"]
    hazards       {code: label} - decision_board.HAZARDS
    ladder        ["Normal", "Watch", ...] - decision_board.LADDER
    """
    today = today or date.today()
    kinds = ((situation or {}).get("kinds")) or {}
    out_days = []
    for day in range(days):
        d = today + timedelta(days=day)
        recs = _records_for_day(districts, day, hazards, kinds)
        hit = {n for r in recs for g in r["where"] for n in g["d"]}
        out_days.append({"day": day, "date": d.isoformat(), "label": _label(d), "when": _when(day),
                         "summary": day_summary(recs, hazards, ladder), "recs": recs,
                         "districts_named": len(hit)})
    copy = {}
    for h in hazards:
        c = COPY.get(h) or {}
        copy[h] = {"impact": {str(k): v for k, v in (c.get("impact") or {}).items()},
                   "action": c.get("action") or "",
                   "action_by_level": {str(k): v for k, v in (c.get("action_by_level") or {}).items()},
                   "chain": c.get("chain") or "", "cites": list(c.get("cites") or []),
                   "gap": c.get("gap") or ""}
    return {"version": VERSION, "issued": today.isoformat(), "days": out_days, "copy": copy,
            "hazard_order": [h for h in HAZARD_ORDER if h in hazards],
            "districts_total": len(districts), "lanes": dict(lanes or {}),
            "refs": REFS, "notes": NOTES, "ladder": list(ladder or [])}


# ------------------------------------------------------------------------------------- narrative
def paragraph(rec, hazards, ladder, copy=None, infra_labels=None) -> str:
    """One record as plain prose, in the ORNL-6609 order with impact given the lead (Sutton 2026).

    This is the same grammar the Outlook tab renders in styled parts. It exists here so the wording
    is testable in one place and so a text brief can be written without the browser.
    """
    h, lvl = rec["h"], int(rec["lvl"])
    c = (copy or {}).get(h) or COPY.get(h) or {}
    imp = c.get("impact") or {}
    impact = imp.get(lvl) or imp.get(str(lvl)) or ""
    if not impact:                             # fall back to the nearest band below
        for k in range(lvl - 1, 0, -1):
            impact = imp.get(k) or imp.get(str(k)) or ""
            if impact:
                break
    band = (ladder or [])[lvl] if lvl < len(ladder or []) else str(lvl)
    name = (hazards or {}).get(h) or h
    where = where_text(rec.get("where"))
    lead = LEAD.get(h, LEAD_DEFAULT)
    s = [f"{name} - {band} - {lead} {where}." if where else f"{name} - {band}."]
    if impact:
        s.append(impact)
    if rec.get("eg"):
        s.append(f"Worst reading: {rec['eg']}.")
    ex = _exposure_text(rec.get("people"), rec.get("x"), infra_labels or INFRA_FALLBACK)
    if ex:
        s.append(ex)
    for sig in rec.get("sit") or []:
        if sig.get("what"):
            s.append(f"{sig.get('label') or ''}: {sig['what']}.".lstrip(": "))
    acts = c.get("action_by_level") or {}
    act = acts.get(lvl) or acts.get(str(lvl)) or c.get("action") or ""
    if act:
        s.append(f"What to do: {act}")
    if c.get("chain"):
        s.append(c["chain"])
    src = rec.get("src")
    if src:
        conf = rec.get("conf")
        s.append(f"Source: {src}" + (f", confidence {conf:.0%}." if conf is not None else "."))
    return " ".join(x for x in s if x)


def narrative(doc, hazards, ladder, picked=None, infra_labels=None) -> str:
    """The whole week as plain text, for a brief or a paste into a bulletin."""
    copy = doc.get("copy") or {}
    lines = [f"NDMA weekly outlook - issued {doc.get('issued')}", ""]
    for day in doc.get("days") or []:
        recs = [r for r in day.get("recs") or [] if not picked or r["h"] in picked]
        lines.append(f"{day['label']} ({day['when']})")
        # Recomposed rather than read off the day, because `picked` may have narrowed the records.
        summary = day_summary(recs, hazards, ladder)
        if summary:
            lines.append("  " + summary)
        if not recs:
            lines.append("  Nothing above normal in any of the "
                         f"{doc.get('districts_total')} districts for the hazards switched on.")
        for r in recs:
            lines.append("  " + paragraph(r, hazards, ladder, copy, infra_labels))
        lines.append("")
    return "\n".join(lines)
