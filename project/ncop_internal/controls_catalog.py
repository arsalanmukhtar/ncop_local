# project/ncop_internal/controls_catalog.py
# ---------------------------------------------------------------------------
# NCOP Assistant knowledge base — a curated catalog of NCOP's UI controls,
# so the assistant can explain what a control DOES, not just what a layer
# shows. Hand-authored, not statically parsed from source, unlike
# layer_catalog_parser.py — this is a small, stable set where hand-curation
# is lower-risk and higher-quality than parsing scattered markup across a
# dozen different module files, each with its own button markup shape.
# Mostly `.map-right-rail` (the vertical button rail on the right edge of
# the map — cross-referenced against dashboard.js's buttonOrder construction,
# buildUnifiedRightRail), plus a few important controls that live OUTSIDE
# the rail entirely (e.g. the day/night theme toggle, top-left corner) —
# every entry's own module is where its real id/title/behavior was
# confirmed, not guessed. Several descriptions below are lifted directly
# from nav-controls.js's own guided-tour step content (NCOP_TOUR_STEPS) —
# already-written, already-accurate onboarding copy for that exact control,
# reused here rather than re-describing it from scratch.
#
# `frontend_id` matches the real DOM id — Phase 2's navigation feature keys
# off this the same way it keys off a layer's itemKey, so this schema is
# deliberately shaped like a layer_catalog record (id/label/description/
# category) even though the underlying source (hand-authored vs. parsed) is
# different.
# ---------------------------------------------------------------------------

RAIL_CONTROLS = [
    {
        "frontend_id": "menuToggle",
        "label": "Sidebar Menu",
        "category": "navigation",
        "description": (
            "Opens the main sidebar — the full catalog of every layer in NCOP, "
            "organized by category (GIS Layers, Weather Systems, Flood, Air "
            "Quality, Agriculture Monitoring, Ocean/Coastal, Disaster Early "
            "Warning) and subcategory. Layers are toggled on/off from here; "
            "temporal layers (e.g. Meteoblue forecasts) are selected here too. "
            "Includes an in-sidebar search box that filters items by name."
        ),
    },
    {
        "frontend_id": "navToggleBtn",
        "label": "Collapse/Expand Rail",
        "category": "navigation",
        "description": "Collapses the right-side control rail down to just this toggle, or expands it back to show every button.",
    },
    {
        "frontend_id": "userToggle",
        "label": "User Panel",
        "category": "account",
        "description": "Opens the logged-in user's account panel (profile info, logout).",
    },
    {
        "frontend_id": "geocoderToggle",
        "label": "Search Location",
        "category": "navigation",
        "description": "Opens a location search box — type a place name or address to fly the map to it.",
    },
    {
        "frontend_id": "layerOrderToggle",
        "label": "Layer Order",
        "category": "layer-management",
        "description": "Lists every currently-active (toggled-on) layer and lets the operator drag-reorder their stacking order on the map (which layer draws on top of which).",
    },
    {
        "frontend_id": "layerStyleToggle",
        "label": "Layer Style",
        "category": "layer-management",
        "description": "Lets the operator adjust an active layer's visual style — opacity, and other paint properties depending on the layer's geometry type.",
    },
    {
        "frontend_id": "layerInfoToggle",
        "label": "Layer Info",
        "category": "layer-management",
        "description": "Shows metadata about every currently-active layer — source, geometry type, and the same descriptive text shown in the sidebar.",
    },
    {
        "frontend_id": "weatherReportToggle",
        "label": "Weather Report",
        "category": "analysis",
        "description": (
            "Generates a PMD (Pakistan Meteorological Department) weather report for the "
            "current map view or a selected province/district — provincial daily "
            "forecast text, precipitation forecast sampling, and related PMD Monitor "
            "products, assembled into one readable panel."
        ),
    },
    {
        "frontend_id": "splitCompareToggle",
        "label": "Split Compare View",
        "category": "analysis",
        "description": "Splits the map into two side-by-side panes so two different temporal layers (e.g. two different forecast times, or two different datasets) can be visually compared at once, with synced playback controls.",
    },
    {
        "frontend_id": "floodModelToggle",
        "label": "Flash-Flood Early Warning",
        "category": "analysis",
        "description": (
            "A real, on-demand flood model — not a fixed pre-computed layer. Covers "
            "two flood types: flash flood (small basin, local runoff) and riverine "
            "(major river reach). Four modes: fixed HAND (Height Above Nearest "
            "Drainage) threshold susceptibility; rainfall-scenario discharge-driven "
            "(SCS-CN runoff through Manning's equation, giving a spatially-varying "
            "flood stage instead of one uniform cutoff); AHP susceptibility "
            "(literature-weighted overlay of terrain, land cover, soil, rainfall, "
            "NDVI, and connectivity factors into a low/medium/high zone map); and "
            "live gauge-driven riverine flood-fill (a real water-surface elevation, "
            "either from a named PMD/FFD barrage gauge or, for a custom area, a "
            "GeoGLOWS discharge forecast converted via a synthetic rating curve). "
            "The area to model can be a curated catchment (6 flash-flood pilots — "
            "Nullah Lai, Bhudni Nullah, Karachi Urban, Swat-Mingora, Lasbela-Uthal, "
            "Hunza-Karimabad, one real documented small-basin case per major region — "
            "plus 31 real FFD gauge/barrage stations spanning every province along the "
            "Indus, Jhelum, Chenab, Ravi, Sutlej, and Kabul rivers), a polygon drawn "
            "directly on the map, or an uploaded shapefile/GeoJSON/KML file. Every "
            "run reports real computed exposure (buildings, population by age/sex, "
            "roads, drainage, schools, bridges, hospitals, administrative context), "
            "an honest accuracy figure (a calibrated AUC for the curated catchments, "
            "or a live AHP-vs-observed-flood cross-check for a custom area when real "
            "ground truth is nearby), and can be downloaded as a self-contained "
            "GeoJSON file with every attribute attached."
        ),
    },
    {
        "frontend_id": "gisExportToggle",
        "label": "GIS Export",
        "category": "data",
        "description": (
            "Export tab: lists every currently-active NCOP layer and exports each as "
            "the most appropriate GIS format (GeoJSON, GeoTIFF, or a source manifest) "
            "without asking the operator to pick a format. Import tab: drag-and-drop "
            "(or browse) a GeoJSON, zipped Shapefile, or GeoTIFF onto the map, or "
            "connect to an external WMS server and add its layers."
        ),
    },
    {
        "frontend_id": "ncopAssistantToggle",
        "label": "NCOP Assistant",
        "category": "assistant",
        "description": "This chatbot — answers questions about NCOP, its layers, and its documentation using retrieval-augmented generation (RAG) grounded in NCOP's own docs and layer catalog.",
    },
    {
        "frontend_id": "basemapToggle",
        "label": "Basemap",
        "category": "navigation",
        "description": "Switches the underlying map basemap style (e.g. satellite, streets, dark, light).",
    },
    {
        "frontend_id": "ncopTourToggle",
        "label": "NCOP Guided Tour",
        "category": "help",
        "description": "Starts a guided, step-by-step walkthrough of NCOP's own interface for new users.",
    },
    {
        "frontend_id": "projectionSwitch",
        "label": "Map Projections",
        "category": "navigation",
        "description": (
            "Cycles between Mercator (default flat), Globe (spherical), and other "
            "Mapbox map projections. Globe mode gives a Google Earth-style rotating "
            "view, useful for a briefing look."
        ),
    },
    {
        "frontend_id": "toggle3D",
        "label": "3D Toggle",
        "category": "navigation",
        "description": (
            "Switches between a standard flat 2D view and a tilted 3D view with "
            "terrain relief — useful for visualizing mountain flooding, glacial "
            "catchments, and topographic hazard exposure."
        ),
    },
    {
        "frontend_id": "themeToggleBtn",
        "label": "Day/Night Theme Toggle",
        "category": "appearance",
        "description": (
            "Switches the whole NCOP interface between day (light) and night "
            "(dark) theme. Night mode is designed for dark operations rooms and "
            "reduces eye strain during long shifts. Lives at the top-left of the "
            "screen, outside the main right-hand control rail."
        ),
    },
    {
        "frontend_id": "windParticles",
        "label": "Wind Animation",
        "category": "visualization",
        "description": "Toggles an animated wind-particle overlay showing live wind flow direction and speed across the map.",
    },
    {
        "frontend_id": "oceanParticles",
        "label": "Ocean Currents Animation",
        "category": "visualization",
        "description": "Toggles an animated particle overlay showing ocean current flow.",
    },
    {
        "frontend_id": "geoglowsForecast",
        "label": "GeoGLOWS River Forecast",
        "category": "analysis",
        "description": "Opens a panel for looking up GeoGLOWS' simulated river-discharge forecast (streamflow, daily/monthly/annual historical averages) for any river reach, by clicking a location on the map or searching.",
    },
    {
        "frontend_id": "locate",
        "label": "Find My Location",
        "category": "navigation",
        "description": "Centers/zooms the map to the operator's current location (defaults to Islamabad if geolocation is unavailable).",
    },
    {
        "frontend_id": "localNews",
        "label": "Local News Panel",
        "category": "context",
        "description": "Toggles a panel/ticker of recent local news relevant to the current hazard/disaster context.",
    },
    {
        "frontend_id": "geeChat",
        "label": "GEE Data Assistant",
        "category": "assistant",
        "description": (
            "A separate chatbot (Earth Engine Data Assistant) scoped specifically to "
            "creating Google Earth Engine dynamic layers from a natural-language "
            "request — e.g. \"show snow cover in Gilgit Baltistan\". Distinct from the "
            "NCOP Assistant (this one): the GEE assistant creates map layers on "
            "request, the NCOP Assistant answers questions and (in later phases) "
            "navigates the existing UI."
        ),
    },
    {
        "frontend_id": "homeExtent",
        "label": "Zoom to South Asia",
        "category": "navigation",
        "description": "Resets the map view to its home extent, framing Pakistan/South Asia.",
    },
    {
        "frontend_id": "storyBtn",
        "label": "Story Panel",
        "category": "story",
        "description": (
            "Opens NCOP's cinematic Story Mode — narrated, chapter-based hazard "
            "briefings that fly the camera through the map, activating real layers "
            "and reading live data as they go (e.g. the Dynamic Weather Report "
            "story, the Provincial Forecast story)."
        ),
    },
    {
        "frontend_id": "decisionBoardToggle",
        "label": "Decision Board",
        "category": "early warning",
        "description": (
            "Opens the Decision Board: one ranked list of which districts need attention over the "
            "next 15 days, built on the server from 18 sources and placed on a single 0-4 ladder "
            "(Normal, Watch, Advisory, Warning, Severe). Each district card gives the hazard, the "
            "level, what was measured or forecast, how confident NCOP is, the people and "
            "infrastructure exposed, and the source. Rain and snow from ECMWF are cross-checked "
            "against PMD's WRF model, Canada's GDPS, NOAA's GEFS and ECMWF's machine-learned AIFS, so agreement raises confidence "
            "and disagreement lowers it. A Risk profile (MHVRA) per district adds hazard exposure, "
            "vulnerability and coping capacity, and scales the priority order so the same storm "
            "ranks higher where people are poorer and further from help. The board can colour the "
            "district map by level for any day of the window or by risk class. A DAY PLAYER under "
            "the hazard chips steps the map through every day of the window and loops until it is "
            "stopped, with a slider to scrub to any day, arrows to step one at a time, a speed and "
            "a coloured scale of the days showing the worst level anywhere on each - so the week "
            "can be watched arriving and clearing. It fetches nothing: every frame is the board "
            "document already in the browser, and it moves only the same setting the map dropdown "
            "sets by hand. It is offered ONLY for hazards whose level moves from day to day, so a "
            "selection of nothing but PMD warnings, river swaths, glacial-lake gauges or the "
            "background lanes gets no player rather than the same map five times, and it never "
            "offers a day past the furthest the selected hazards may still set a level - a snow "
            "selection stops at day 6. Pausing, scrubbing or picking a day by hand takes the wheel "
            "from it, and stopping puts the map back to the worst of the whole window. "
            "A Reports group "
            "writes three documents in "
            "NDMA's own formats: an ADVISORY (the NDMA weather-advisory letter, covering every "
            "hazard the board carries), a WEATHER WATCH (the NEOC Weekly Weather Watch, "
            "meteorological parameters only - rain, snow, temperature, wind, thunderstorms; the button "
            "renames itself to a 24, 48 or 72 Hour Watch, in the same format, when an hour window is "
            "chosen on the timescale) and an "
            "ALERT REPORT (an NDMA District Early Warning sheet, for one hazard over one region, taking "
            "the worst of the hazards currently ticked and the province filter in force; its heading, "
            "wording and map layer all change with the hazard, it frames the map on the provinces that "
            "hazard actually reaches, and it grades in plain words - Low, Medium, High, Very high - "
            "with the mapping to the board's own ladder printed at the foot). The reader picks "
            "the FORMAT first from a dropdown beside the buttons - PDF (opens the print dialogue), "
            "Word (a .doc with the maps inside) or Web page (one self-contained .html) - and the "
            "last two are FULLY EDITABLE after download, in Word, LibreOffice or any editor, "
            "because a draft advisory a duty officer cannot amend before issuing is of no use. "
            "The reports render the board and never "
            "decide a level, so a new hazard appears in them with no new template; the PMD lane is "
            "never carried into any of them; no product prints a day beyond that hazard's measured "
            "horizon; and the weekly report's rainfall sentences are gated at the legend's own "
            "first class (0.5 mm) so the prose can never name a district the map leaves blank. "
            "Background lanes (food security, drought, seawater in the "
            "Indus delta) are listed but left out of the ranking by default. "
            "The window can be set to today, 3, 7, 10 or 15 days. 15 days is as far as the ECMWF "
            "open run reaches, but HOW FAR EACH HAZARD MAY SET A LEVEL was measured rather than "
            "chosen: four consecutive ECMWF runs were asked whether they put the same place in the "
            "same band for the same day. Temperature still lands within one band nine times in ten "
            "at a fortnight, so cold and heat reach 15 days; rain and wind reach 10; snow and "
            "thunderstorms keep 7, because snow's agreement falls from 79% at day 6 to 54% at day 7. "
            "Past a hazard's horizon its forecast is still drawn in the charts, as a hollow bar, and "
            "still written in the outlook, but it does not rank a district, does not count towards "
            "the priority index and does not count people. "
            "Tabs: Situation (the "
            "ranked list and one district's card), Week (level per hazard per day), Provinces (the "
            "same districts rolled up by province: who is worst placed, how many people, when it "
            "starts; a province takes its WORST district's level and never an average, and people "
            "are added up within a hazard and never across hazards so nobody is counted twice), Outlook (the "
            "week written out in plain language), Inbox (alerts and events, see below), District view (type "
            "a district name to see its whole week as charts, a level grid and every reading with "
            "its source), Sources & method (every feed, its state, and how each hazard's own scale "
            "becomes 0-4), Accuracy (measured forecast skill lane by lane, and the lanes nobody has "
            "scored yet) and Literature. The INBOX reads four overlapping feeds - World Natural "
            "Disasters (itself an aggregator of USGS, EMSC, GDACS, NASA, NOAA and the WMO Alert "
            "Hub), GDACS and USGS read DIRECTLY as well, and Pakistan's own PMD warnings - over "
            "the same region the World Natural Disasters map layer covers. An event several of "
            "them report is shown ONCE, naming every source that saw it, because the same "
            "earthquake printed three times inflates how much appears to be happening and buries "
            "the events only one source saw. The merge is record linkage (Fellegi & Sunter 1969; "
            "Christen 2012): records are blocked by hazard and day, only records from different "
            "feeds are compared, earthquakes must agree within 90 seconds, 100 km and 0.5 "
            "magnitude and other hazards within 24 hours and 150 km, and matches are merged "
            "transitively. PMD warnings are never merged into the event groups, because a warning "
            "says what is EXPECTED and an event record says what HAPPENED. How long a hazard "
            "stays in the inbox is PER HAZARD and set by that hazard's own operational life - "
            "earthquake and wildfire 7 days, cyclone 14, flood 30, volcano and drought 90 - "
            "because one flat cut-off measured against GDACS's regional list kept 1 of 41 alerts "
            "at 3 days and seven-week-dead cyclones at 90. Nothing in the inbox sets a district's "
            "level. Literature carries a dedicated entry on HOW the models are "
            "combined - a poor man's ensemble counted by members rather than averaged, moving "
            "confidence and never the level, with disagreement weighing more than agreement because "
            "the models share physics and ancestry - with the published work behind each of those "
            "choices. Two reading aids sit in the dock itself: the Week grid carries a legend, "
            "because a colour with a number in it does not explain itself, and the Situation and "
            "Outlook tabs each have an Auto-scroll toggle that runs the list past the screen as a "
            "continuously looping vertical script, for a wall display nobody is standing at. It is "
            "off by default, pauses under the pointer, does not start when the list already fits, "
            "and does not run at all for anyone who has asked for reduced motion. The charts in District view and on the Situation card draw "
            "bar height from the forecast number and bar colour from that day's level, because a "
            "district's level is the worst band covering at least a tenth of its area and is not a "
            "band of its average. Cold, heat and wind are cross-checked against NOAA GFS, and the "
            "temperature lanes against PMD's own WRF (about 5.6 km, two days) and NOAA GEFS as "
            "well - all read on the board's own bands, each adding one term to confidence and none "
            "ever setting a level. The Accuracy tab publishes how often each model actually agrees, "
            "counting only the days when at least one of them is above Normal (gusts: 9.4%; WRF on "
            "frost: 54.3%, at a bias of +0.35 degC against GFS's +2.47). Snow is cross-checked on "
            "the two questions the models were measured to agree on: whether it is really falling "
            "as snow (PMD WRF splits its own precipitation at the 1.0 degC rain-snow threshold and "
            "matched ECMWF's split at r 0.928) and whether anyone else expects snow at all (two or "
            "more of the five other centres agree on 61.5% of the days ECMWF has snow and 1.1% of "
            "the days it does not). How MUCH snow stays ECMWF's alone, because the amounts do not "
            "agree: r 0.164 or less across five centres. District view also offers "
            "a six-centre meteogram - ECMWF, GFS, ICON, GEM, UK Met Office and JMA - over the past "
            "week and the week ahead, with a Play control: every centre's line over a filled spread "
            "band, the chance of snow as the share of centres forecasting it, and a folded detail "
            "section with the chance of precipitation, how many hours it falls for, humidity, dew "
            "point, sustained wind with direction arrows and cloud cover. Where NASA POWER's grid "
            "cell was measured to sit at the district's own elevation, the normal for the time of "
            "year is drawn as a dashed reference line; where it was not, it is dropped and the "
            "reason is shown."
            " The city heat watch normally comes from Open-Meteo, whose free allowance is a DAILY "
            "one shared with the popup charts and the board's six-centre meteogram. When it is "
            "spent the same layer answers from MET Norway (api.met.no, keyless, NLOD / CC BY 4.0) "
            "and, failing that, from NCOP's own ECMWF IFS city forecast, which costs no external "
            "call. The board names whichever source actually answered and marks every value as a "
            "FORECAST, never a station observation. NCOP does not retry a daily-allowance 429: it "
            "records when the allowance resets and stops calling until then."
            " When Snow, Snow slides, Landslides, Dense fog or River floods is selected, "
            "the district card "
            "offers road and ground layers that are OFF until asked for. 'Snow on roads' draws the "
            "national highways and motorways "
            "through that district coloured by what the day's snow implies for them (1 mm w.e. "
            "slippery, 5 slow and needing chains or 4x4, 10 likely closed on high stretches, 20 "
            "blocked, on FHWA's impact bands), and 'Snow-slide screening' draws the snow-slide "
            "release ground along the road as a dashed line plus the stretches where three days of "
            "new snow reach a critical load (30 mm w.e. on medium or high ground, 10 mm on high - "
            "EAWS's 30-50 cm and 10-20 cm at the density of fresh snow). Snow slides also draw "
            "the release ground itself as a shaded zone and the day's screening advisory over it, "
            "with the people, roads, bridges, schools and health centres inside each. Landslides "
            "draw the road coloured by the day's rain (10 mm wet, 25 water on the road in places, "
            "50 floods and slides likely on steep stretches, 100 many roads cut), the slope classes "
            "that rate the ground (under 15 deg gentle, 15-25 moderate, 25 and over steep - slides "
            "easily) and the rainfall intensity-duration advisory, which needs the threshold for "
            "the day, two days or three days exceeded ON steep ground. Dense fog draws where "
            "saturated, stable air is forecast at dawn and the stretches of road standing in it, "
            "and prints what share of the district the index can be computed for at all, because "
            "it does not apply where the ground rises above the 850 hPa level. The figures beside "
            "them "
            "are the kilometres by class, the motorway and national-highway split, the kilometres "
            "above 2,000 m, and the places nearest those stretches; then, counted separately, "
            "everything inside the hazard zone itself - people, settlements, built-up land, all "
            "roads, roads known to be unpaved, bridges, schools, health centres, airports, railway "
            "stations and seaports - and, labelled as a different measurement again, the report's "
            "own area count for the whole district's forecast band. Clicking a stretch names the road, its length, its class, its highest point "
            "and its hillside slope. It is a screening assessment and never a reported closure: "
            "NCOP has no live road-closure feed, and only the national network is NAMED - six "
            "fog-prone districts carry no national road point at all - which is why the kilometres "
            "beside the names cover every road OpenStreetMap holds, 613,023 km against the national "
            "table's 11,363. Beyond the national network, and reported apart from it, the card now "
            "also RATES OpenStreetMap's through-traffic roads - trunk, primary, secondary and, "
            "since 29 December 2026, tertiary: 161,159 km, about 322,000 points sampled every "
            "500 m and carrying the same nine SRTM terrain fields, rated by the same function "
            "and the same thresholds as a national highway. That "
            "reaches all 163 districts and gives a nameable, rateable road to all 47 districts "
            "that have no national road point at all, so Shigar now answers with 81.8 km of local "
            "network, Bhakkar with 645.1 km and Layyah with 463.5 km where the old answer was a "
            "blank card. Those lines are drawn thinner and their names come from OpenStreetMap, "
            "not from NHA, so they are never added into the national total. Tertiary roads were "
            "left out until 29 December 2026, when the question changed from reach - which "
            "trunk, primary and secondary had already answered, 163 districts out of 163 - to "
            "DEPTH, because the alert sheets now name the individual stretch a hazard reaches "
            "and the fog belt is flat, densely roaded Punjab where a tertiary road carries real "
            "traffic. That took the rated network from a tenth of the country's vehicle road to "
            "a quarter, 161,159 km of 627,623 km. Everything below tertiary - unclassified, "
            "residential, service, track - stays drawn and counted but is not rated: it holds "
            "2.3 million sampled points, and a lane between two fields is not something a 25 km "
            "forecast cell can say anything useful about. Two more lanes were added the same "
            "day, both of them hazards the report had been rating at every road point all along "
            "with no card to draw them on: 'Water over roads' colours the road by the day's "
            "forecast rain on the same bands the landslide lane reads, and 'Ice on roads' "
            "colours it by the FORM the precipitation is forecast to reach the ground as - dry, "
            "wet, slushy, snow, or the freezing-rain glaze that is the most slippery case of "
            "all - with the high stretches flagged first, because pavement holds the day's "
            "warmth after the air has dropped and loses it first on a bridge deck, which is the "
            "one thing that lane cannot measure. River floods is the one lane with NO day and no road line: it draws "
            "the published river flood envelopes that reach the district - High, Medium and Low "
            "flood magnitude for the Upper and Lower Indus, Jhelum, Chenab, Ravi, Sutlej and "
            "Kabul, the same 20 layers as the sidebar's flood-extent group - with the area of each "
            "inside that district and the people, roads, highways, motorways, built-up land, "
            "settlements, schools, health centres and bridges inside it, plus what share of each "
            "river's swath satellites have actually caught under water. The three swaths NEST, so "
            "the smallest is the land that floods most often, not the safest. Beside them, kept "
            "apart on purpose, is the observed record: how much of the district has ever been seen "
            "flooded in the Global Flood Database's 44 events between 2003 and 2018, and the fact "
            "that only 27% of all the flooding seen in that period fell inside any of the 20 "
            "swaths. Which swath applies today is the River floods lane itself, from the Flood "
            "Forecasting Division."
        ),
    },
    {
        "frontend_id": "zoomIn",
        "label": "Zoom In",
        "category": "navigation",
        "description": "Zooms the map in one step.",
    },
    {
        "frontend_id": "zoomOut",
        "label": "Zoom Out",
        "category": "navigation",
        "description": "Zooms the map out one step.",
    },
    {
        "frontend_id": "resetBearing",
        "label": "Reset Bearing & Tilt",
        "category": "navigation",
        "description": "Resets the map's compass bearing and pitch back to north-up, flat.",
    },
]
