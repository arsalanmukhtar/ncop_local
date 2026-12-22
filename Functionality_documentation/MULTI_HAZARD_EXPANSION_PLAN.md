# Decision Board: multi-hazard expansion — research, feasibility and plan

**Status:** fog and the seasonality engine are BUILT and validated (7 December 2026). The
remaining eleven hazards are researched and designed but not yet written.
**Written:** 4 December 2026. **Last updated:** 7 December 2026.

This plan covers the request to add wildfire, cloudburst, the several distinct kinds of
flood (riverine, flash, hill-torrent, urban), and Pakistan's other prevalent hazards to the
Decision Board — literature-backed, seasonally aware, and built from data NCOP already has.

---

## 1. The governing constraint, stated first

NCOP's forecast fields are **daily or 6-hourly**, not hourly. That single fact decides how
several of these hazards may honestly be expressed:

| Hazard as asked for | Literature criterion | Can NCOP evaluate it? |
|---|---|---|
| Cloudburst | IMD: **≥100 mm in one hour over 20–30 km²** | **No.** Daily totals cannot see an hourly rate. |
| Flash flood onset | 3-hour rainfall exceedance | Partly: 6-hourly ECMWF steps, not 3-hourly |
| Wildfire danger (FWI) | noon temperature, RH, 10 m wind, 24 h rain | **Yes** — see §3 |
| River flood | FFC discharge classes at gauges | **Yes** — already in NCOP via FFD |

So the cloudburst hazard must be named and framed as **"conditions favourable to a
cloudburst"** — an environment indicator (deep moisture, instability, orographic lift on
steep terrain) — never as a claim that 100 mm will fall in an hour. The Buner event of
15 August 2025 (≈150 mm in one hour, 200+ deaths, 85% of surveyed families warned by
nobody) is the reference case for why the environment is still worth flagging, and for why
overclaiming the rate would be worse than saying nothing.

This is the same discipline already applied to Meteoblue helicity and to the GLOF gauges.

---

## 2. What already exists and must be reused, not rebuilt

NCOP has far more of this built than a first look suggests. Nothing below should be
duplicated:

- **`flood_suscept.py`** — national flood susceptibility, 0.005° (~500 m), literature AHP
  weights (`flood_ahp.py`) + Frequency Ratio learned from NCOP's own mapped floods
  2010–2025, half-and-half ensemble. Factors: HAND, slope, distance to river, wetness
  index, monsoon rain, land cover. **This is the static layer that turns a rain forecast
  into a flood-type probability.**
- **`flood_model.py`** (4,758 lines) — HAND from Copernicus DEM 30 m, WhiteboxTools
  conditioning, D8 flow accumulation, SCS-CN rainfall–runoff, Manning's stage solving.
- **`flood_riverine.py`** — the same HAND + Manning engine driven by real gauge discharge.
- **`flood_glofas.py`** — GloFAS v4 via Open-Meteo, 50 members, status = worst level ≥30%
  of members reach.
- **`flood_eo.py`** — IMERG V07 observed rain, GFS and IFS forecast rain, **SMAP L4
  root-zone soil wetness**, MODIS snow cover, per watershed, since 2015/2016.
- **`mhvra.py`** — district risk index, GEM PGA seismic hazard, quintile classes.
- **`ews_layers.py`** — 29 layers, already including **`viirs_fires`**,
  **`biomass_burning_aod_550`**, `vegetation_cond`, `smap_rootzone`, `rain_vs_normal`.
- **`pmd_params.py`** — 543 live PMD stations: rain intensity, cumulated rain, water level.
- **`meteoblue_board.py`** — bands from tiles; CAPE, helicity, snow, CAMS AQI; PMD CAP.

The Multi-Hazard Early Warning rail panel is `flood-model-control.js` +
`flood_model_views.py` — the natural place to surface per-catchment results, as asked.

---

## 3. ECMWF IFS bands: measured, not assumed

Checked against the live GEE mirror on 4 Dec 2026 — **157 bands**. Decisive findings:

**Available and newly useful:**
- `dewpoint_temperature_2m_sfc` → **relative humidity** (Magnus/Tetens from T and Td).
  This is what makes the **canonical Canadian FWI computable**: it needs temperature, RH,
  10 m wind and 24 h rain, and all four are now in hand.
- `u_component_of_wind_10m_sfc`, `v_component_of_wind_10m_sfc` → 10 m wind speed (FWI needs
  10 m wind, not the gust `ecmwf_cyclone` already uses).
- `skin_temperature_sfc` → **over sea this is effectively SST; over land, land skin
  temperature.** One band answers the optional sea-vs-land difference request.
- `volumetric_soil_moisture_sol1..sol4` → four soil layers, not just the 0–7 cm NCOP reads
  today. Needed for an FFGS-style **soil water deficit**.
- `soil_temperature_sol1..4`, `surface_solar_radiation_downwards_sfc`, `relative_humidity_pl*`,
  `specific_humidity_pl*` (13 levels each).

**Confirmed absent** (so no hazard may depend on them): evaporation and latent/sensible heat
flux (0 bands); and, from earlier work, snow depth `sd`, snow density `rsn`, convective
precipitation `cp`, cloud cover `tcc/hcc/mcc/lcc`.

---

## 4. Proposed hazards

Each row: the rule, the literature behind it, the NCOP data it uses, its season, and what it
cannot tell you. Thresholds marked **(uncalibrated)** need a validation pass before they
drive a published level — see §6.

### 4.1 Wildfire danger — `fire` — **BUILT 7 December 2026** (`fire_weather.py`, `fire_danger.py`)
- **Rule:** Canadian Fire Weather Index at local noon (07:00 UTC) on the 0.25° grid, from
  temperature, RH from dewpoint, 10 m wind and the 24 h rain *ending at noon*. The FFMC/DMC/DC
  moisture codes are spun up over 75 days of **ERA5-Land**, persisted to disk, bridged across
  the ~7-day reanalysis lag on **GFS**, then run forward 5 days on **IFS** with **GFS as a
  second run**. Equations taken from Natural Resources Canada's own implementation, not the
  papers — the DMC drying coefficient there is `1e-04`, where the commonly reproduced equation
  reads `10^-6`. Verified against 48 days of Van Wagner & Pickett (1985) reference output,
  all seven components exact, on every test run.
- **Fuel mask:** the index says nothing about whether there is anything to burn. First run put
  **Washuk 57.9 and Chagai 56.3 ("extreme") at the top of the country in December, over bare
  rock**. Burnable fraction now measured once from ESA WorldCover (tree, shrub, grass, crop,
  herbaceous wetland, mangrove); under 10% burnable a cell reads *missing*, not safe. Five
  districts report nothing: Gwadar, Nushki, Panjgur, Korangi, South Karachi. Aggregation uses
  `bestEffort=True` (~160 m, not 10 m) — Earth Engine caps input pixels per output pixel at
  65535 and 10 m → 0.25° needs ~9 million. Checked against the native 10 m answer over five
  test boxes: within 0.03 everywhere.
- **Calibration — the main finding.** Scored against MODIS FIRMS detections over
  1 May – 30 Jun 2022 (9,638 reported district-days, 1,487 with a detection; 2022 held out of
  the climatology). **The EFFIS class edges do not transfer.** They sat at Warning+ on **66%**
  of district-days and their fire rate was **non-monotonic**: 1.8 / 8.2 / 21.0 / 26.0 / **18.0%**.
  Tharparkar and Bahawalpur topped the board with 0 and 6 fire days; Narowal (35/61), Kasur
  (35), Sialkot (33), Bhimber, Kotli and Mansehra (32 each) sat at "high".
  Four classings were measured; the one shipped is **percentile of the cell's own record for the
  calendar month** (p50 → Watch, p75 → Advisory, p90 → Warning, p95 → Severe), **gated** so
  nothing exceeds Watch below the EFFIS 'moderate' edge of 21.3. It scores **0.724 all /
  0.791 forest**, is monotonic (5.6 / 9.1 / 16.5 / 20.5 / 28.7%) and reaches Warning on
  **36%** of district-days. Cost, stated: 62% recall at Warning+ vs the absolute scale's 83%,
  which was bought by alarming two days in three. Reproducible: `fire_danger.validate()`.
- **Climatology:** `fwi_climatology_v1.npz`, 3,653 ERA5-Land days 2015–2024, **2022 held out
  of the shipped file on purpose** so the production calibration is exactly the validated one.
  Per cell, per month, at p50/p75/p90/p95/p98. ~9 minutes to rebuild via
  `fire_danger.build_climatology()`.
- **Literature:** Van Wagner (1987) CFFDRS structure; Van Wagner & Pickett (1985) reference
  series; the IOPscience review of fire-danger thresholds across 18 environmental zones; the
  global-use review (AUC 0.69 raw → 0.79 country-calibrated — **matched: 0.791 on forest
  ground**); Copernicus EFFIS class documentation.
- **NCOP data:** IFS + GFS + ERA5-Land + ESA WorldCover + MODIS FIRMS (validation only).
  `viirs_fires` remains a map layer for ignition confirmation; not wired into the lane.
- **Season:** April–June, peaking May–June. Out of season annotates, never suppresses.
- **Cannot tell you:** fire *weather*, not ignition — almost every Pakistani forest fire is
  human-lit. The level is a relative statement. Nine years is thin for a monthly p95. The fuel
  mask knows nothing of fuel load or curing. A FIRMS detection is not a fire report, and most
  May–June Punjab detections are deliberate wheat-stubble burning. IFS and GFS agreed on the
  class for only 81/163 districts at day 0, 40/163 at day 4 — reported as lowered confidence.

### 4.2 Flash flood — `flash`
- **Rule:** an NCOP implementation of **flash flood guidance**: the rainfall needed to
  overcome current soil and channel storage, compared against forecast rainfall; threat =
  forecast minus guidance. Uses the four IFS soil layers for the deficit, `ecmwf_runoff`,
  and `flood_suscept`/HAND for channel storage.
- **Literature:** Georgakakos (2006) on threshold runoff; WMO FFGS forecaster guide
  (threshold-runoff model per sub-basin + SAC-SMA soil moisture accounting); IMD's South
  Asia FFGS at 4 km with 6–12 h lead.
- **Why NCOP should do this at all:** **Pakistan is not a member of the South Asia FFGS**
  (members: Bangladesh, Bhutan, India, Nepal, Sri Lanka). There is no national flash-flood
  guidance product to defer to.
- **Season:** monsoon, plus pre-monsoon convective events.
- **Cannot tell you:** FFGS itself is explicitly *not a warning product*. A 6-hourly
  forecast cannot resolve a one-hour convective burst, and raw-precipitation thresholds
  false-alarm on roughly a third of non-flood heavy-rain episodes.

### 4.3 Hill-torrent flood — `torrent`
- **Rule:** rain over the **Sulaiman, Kirthar and Koh-e-Suleiman torrent catchments** with
  the steep-slope, low-infiltration signature, routed to the receiving districts (D.G. Khan,
  Rajanpur, Dera Bugti, Barkhan, Musakhel, Kohlu, Jhal Magsi, Kachhi).
- **Literature:** SDPI, *Managing Hill Torrents in Pakistan*; Pakistan Engineering Congress
  Paper 707, *Flash Flood Risk Assessment in Pakistan*.
- **Honest difficulty, to state in the catalogue:** SDPI records that there is **no
  established historical database for hill torrents and no specific early-warning system**,
  and the PEC paper notes peak flows are hard to measure, so almost no discharge data
  exists. This hazard therefore cannot be calibrated against observed events — it must be
  presented as *exposure of known torrent catchments to forecast rain*, nothing stronger.

### 4.4 Urban flood — `urban`
- **Rule:** forecast rain against **built-up fraction** (GHSL, already in district exposure
  v2) and drainage-deficient city extents; a lower rain threshold than rural flooding
  because the surface is sealed.
- **Literature:** Karachi — 484 mm in 72 h in August 2020, the heaviest in 90 years, on a
  network designed for 2–3 million people, 58 major nullahs plus 600 smaller drains;
  Lahore SWMM study where a **2-year storm already overwhelms** drainage across half a
  2.71 km² community; the Lahore-vs-Karachi comparison showing 288 mm in Lahore caused less
  disruption than 55 mm in Karachi — i.e. **drainage, not rainfall, is the variable**.
- **Cannot tell you:** NCOP has no drainage network data, so this is a sealed-surface
  proxy. It cannot rank one city's drainage against another's, which is the thing that
  actually decided those two events.

### 4.5 Conditions favourable to a cloudburst — `cloudburst`
- **Rule:** co-occurrence of deep moisture (precipitable water / 850–700 hPa RH), CAPE,
  and steep orography, on days with heavy forecast rain. Expressed as *favourable
  environment*, capped well below the top of the ladder.
- **Literature:** IMD's 100 mm/h over 20–30 km² definition; the "mini-cloudburst" variant
  (≥50 mm in two hours); Himalayan mechanism — monsoon moisture meeting cold mountain air
  with orographic lift. IMD's own caution that most media "cloudbursts" do not meet the
  scientific definition is worth quoting in the catalogue.
- **Cannot tell you:** the rate. See §1.

### 4.6 Riverine flood — extend existing `flood`
- **Rule:** keep FFD first (already the case), and map to the **FFC five-level discharge
  classification** explicitly. Measured values, lakh cusecs: Tarbela 2.5 / 3.75 / 5 / 6.5 / 8
  (design capacity 15); Guddu 2 / 3.5 / 5 / 7 / 9; Kotri 2 / 3 / 4.5 / 6.5 / 8.
- **Literature:** FFC flood-limit tables; FFD daily bulletins.
- **Note:** naming differs between sources ("Exceptionally High" vs "Exceptional"); the
  classes are the same. Verify against FFC's current page before publishing the numbers.

### 4.7 Landslide — recalibrate existing `landslide`
- **Rule:** add an intensity–duration threshold and an antecedent-rain term to the existing
  LHASA-2 nowcast.
- **Literature:** Dahal & Hasegawa (2008) Nepal Himalaya lower bound **I = 73.90·D^−0.79**
  (I mm/h, D h) from 193 events — 10 h needs >12 mm/h, while 100 h at 2 mm/h also triggers;
  Garhwal ~80 mm antecedent over 15 days; Kashmir 55 mm/15 days; Eastern Himalaya 80th
  percentile 3-day ≥89.2 mm and 5-day ≥118.8 mm.
- **Cannot tell you:** **no Pakistan-specific threshold study was found.** Every number
  above is a Himalayan analogue from India or Nepal. That must be stated in the catalogue
  and the confidence set accordingly — this is the weakest-evidence hazard in the set.

### 4.8 Dust storm — `dust`
- **Rule:** strong 10 m wind over dry bare soil (IFS soil moisture layer 1 + land cover),
  cross-checked against CAMS `dust` which is already a layer.
- **Literature:** PMD *Analysis of Dust Storms Frequency over Pakistan (1961–2000)* — peak
  in **pre-monsoon April–May**, Punjab most vulnerable; the 1986–2015 study tying frequency
  to highest seasonal temperature and lowest seasonal precipitation; PMD's thunderstorm
  frequency paper (highest in KP and northern Punjab) on squall-line triggering.
- **Season:** April–May primarily; a secondary monsoon peak in Punjab.

### 4.9 Heat wave — tighten existing `heat`
- **Rule:** adopt the definition PMD actually applies — **WMO: daily maximum >5 °C above
  the 1961–1990 normal for more than five consecutive days** — alongside the existing heat
  index. Add the Lahore city trigger (Tmax 42 °C with Tmin 30 °C for ≥2 consecutive days)
  as a separate urban criterion.
- **Literature:** WMO definition as applied by PMD; GCISC *Heat Waves Assessment and Their
  Future Projections over Pakistan*; Urban Unit *Heatwave Management Plan of Lahore*
  (2022 and 2025–2028); the 95th-percentile research definition for comparison.
- **Note:** the current board uses heat index only, which is a different quantity from the
  WMO persistence rule. Both are defensible; the board should say which it is using.

### 4.10 Fog — BUILT 7 December 2026 (`hazard_fog.py`)
Shipped as its own hazard rather than an extension of `cold`, because it is measured rather
than modelled. Full write-up is in the documentation page (`#fog-and-seasons`) and the method
catalogue; the design decisions that the *measurements* forced, and that the original plan did
not anticipate, are:

- **Observation-first.** `pmd_live.py` already decodes visibility from PMD SYNOP (hourly) and
  airport METAR (10-minutely); 57 of 88 stations were reporting it. Measurements set the level,
  the index only covers the days ahead. WMO fog is visibility under 1 km; the finer bands are
  the Indo-Gangetic categories.
- **The Fog Stability Index formula in circulation is wrong.** The Air Weather Service form is
  `FSI = 4·T_sfc − 2·(T_850 + Td_sfc) + W_850`; the dewpoint-depression coefficient is **2, not
  4**. Sources: USAF Handbook 15-101; AFWA TN-98/002; AWS Forecaster Memo 90/001.
- **Its published thresholds do not discriminate in Pakistan.** Measured: the index alone put
  **138 of 141** districts in its high-chance class. FSI is a sum, so a winter inversion drives
  it under 31 in dry air. Fix: gate on saturation first at **94% dawn relative humidity**, which
  caught **8 of 9** districts measuring fog and cut the footprint to 53 of 141. The gate is
  measured against Pakistani observations, not borrowed.
- **GFS 2 m humidity is dry-biased here and gets no vote.** Stations 94–100%, IFS 85–90%, GFS
  40–52%. GFS is read for cloud cover only — the one field the IFS open feed lacks.
- **Only recall is claimable.** 57 stations over 141 districts, so no false-alarm rate.
- **Smog is not fog.** Visibility cut as smoke/haze/dust below 80% RH belongs to `air`; that test
  set aside 31 of 57 reports.
- **Two traps**: FSI needs 850 hPa above ground (guard `surface_pressure > 860 hPa`, else the
  Karakoram scores most-fog-favourable in Pakistan); and `computePixels` returns **0** for a
  masked pixel, not NaN, so an explicit sentinel is required. Both will recur in later hazards.
- **Season:** November–February, peak December–January.

### 4.10b Cold and frost — still to do
- Extend the existing `cold` hazard with PMD's frost warnings for Islamabad, Pothohar, Kashmir
  and the isolated KP plains. Not started.

### 4.11 Tropical cyclone — extend existing `ecmwf_cyclone`
- **Rule:** add an Arabian Sea SST gate from `skin_temperature_sfc` over sea, at the
  **26.5 °C** genesis threshold, for the Makran and Sindh coasts.
- **Literature:** Dare & McBride (2011) *The Threshold Sea Surface Temperature Condition
  for Tropical Cyclogenesis* (practical threshold 26.5 °C sustained 24 h); the Arabian Sea
  1982–2021 activity study (post-monsoon SSTs consistently above 26.5 °C); the north Indian
  Ocean review on warming of the **western** Arabian Sea — the part off Pakistan — now
  crossing the genesis threshold.
- **Season:** pre-monsoon May–June and post-monsoon October–November.

### 4.12 Tsunami — static exposure only, `tsunami`
- **Rule:** no forecasting. A static exposure flag for the districts NDMA's own Makran
  Subduction Zone simulations identify: **Gwadar, Lasbela, Korangi, Malir, South Karachi,
  West Karachi, Thatta, Sujawal**.
- **Literature:** NDMA tsunami simulations and 2025 earthquake guidelines; national plan
  risk-mapping intervention.
- **Cannot tell you:** anything time-varying. It belongs in the MHVRA profile, not the
  forecast ladder.

---

## 5. Seasonality — the mechanism the board needs

The user's point stands: it is winter, but the board must be monsoon-ready. Proposal — a
single `SEASONS` table keyed by hazard, each entry giving the months in which the hazard is
*in season*, and a board that:

1. **Never suppresses an out-of-season hazard** that the data actually supports. An
   out-of-season flood is still a flood; 2022 proved the calendar is not a forecast.
2. Marks each hazard **in season / out of season** in its source row, so an operator knows
   whether a quiet reading means "quiet" or "not the season".
3. Shows a **readiness panel** for the next season: what will be watched, from which
   source, and whether that source is currently healthy — so monsoon gaps are found in
   December rather than in July.

Measured season windows to encode (from §4): monsoon **1 July ± 12 days** onset over the
Core Monsoon Region, shifting earlier toward late June, withdrawal mid-September to early
October; fire April–June; dust April–May; fog December–January; cyclone May–June and
October–November; GLOF May–September (already encoded).

---

## 6. Honesty and calibration rules for this work

1. **No threshold goes live uncalibrated and unlabelled.** Where a number is a Himalayan or
   global analogue rather than a Pakistani measurement (§4.7 especially), the catalogue row
   says so and the confidence reflects it.
2. **Every new hazard needs a `board_method.py` row** with a mandatory "what it cannot tell
   you", and tests pinning its quoted thresholds to the code constants — the existing rule.
3. **Hazard and level colours stay unthemed**, as now.
4. **Validate where observations exist:** flash flood and urban flood against NCOP's own
   mapped floods 2010–2025 (already used by `flood_suscept`'s Frequency Ratio); fire against
   `viirs_fires` detections and MCD64A1 burned area; dust against CAMS.
5. Prefer extending an existing hazard to inventing a new one — `heat`, `cold`, `flood`,
   `landslide` already exist and several requests are refinements of them.

## 7. Performance and production readiness

- **No new Earth Engine report per hazard.** FWI, RH and wind speed all derive from one
  additional IFS pull; `_reusable()` in `district_reports.py` already avoids recomputing on
  an unchanged run.
- FWI's moisture codes are **stateful** (carried day to day), so they need a small persisted
  file like `flood_eo.py`'s `eo_v1.npz` — not a recomputation from scratch each build.
- Static layers (HAND, susceptibility, torrent catchments, tsunami districts) are built
  **once** and cached, as `flood_suscept` and `build_mhvra` already do.
- Target: the board build must stay in the same order of magnitude it is now (~28 s warm).
  Each new lane gets its own `TASKS` entry so a slow one is visible rather than mysterious.

## 8. Order of work

1. ~~**Fog**~~ — **DONE 7 December 2026**, validated against 57 stations (§4.10). The
   seasonality engine of §5 shipped with it.
2. ~~**Fire danger**~~ — **DONE 7 December 2026**, validated against MODIS FIRMS over
   May–June 2022 and recalibrated off the EFFIS class edges as a result (§4.1).
3. **Flash flood guidance** — next. Biggest operational gain, and no national product exists.
4. **Urban, hill-torrent, cloudburst-environment** — all three lean on `flood_suscept` and
   GHSL built-up, so do them together.
5. **Riverine FFC class mapping, landslide ID thresholds, dust, cyclone SST gate.**
6. **Seasonality table and readiness panel** (§5) — once ≥2 seasonal hazards exist.
7. **Tsunami static exposure** into MHVRA.
8. Docs section, method catalogue rows, tour step, assistant re-ingest, tests throughout.

## 8b. A caution learned while building fog

Two of the three hazards still to build lean on `flood_suscept.py` and HAND, which read
GeoServer layers. The district-boundary raster is cached and permanently valid (boundaries are
static), but **any other GeoServer layer must be checked for a cache before it is relied on** —
the server at .35 was down on 7 December 2026. Fog was built entirely off cached and API data
for that reason.

## 9. Open questions for the user

- **Thresholds need approval before they warn.** Which of these may go live as advisory-only
  while uncalibrated, and which must wait for validation?
- ~~**Fire danger classes:** adopt the semi-arid-adjusted edges or calibrate against
  Pakistan's own detections first?~~ **Answered by measurement, 7 December 2026.** Neither set
  of absolute edges was usable; the level now comes from each cell's own monthly percentile,
  gated at the EFFIS 'moderate' edge (§4.1). What remains for the user is a *presentation*
  call, not a science one: the board can report a district at Severe on an index EFFIS would
  call "high", because it is the driest such month that cell has on record. The wording states
  both numbers. Confirm that is how the room should see it.
- **Hill torrents** have no historical database at all (§4.3). Is "exposure of known torrent
  catchments to forecast rain" acceptable, given it cannot be validated?

## 10. Sources

Roughly 40 distinct sources were reviewed for this plan, spanning: FWI and fire danger
(Van Wagner 1987; Wotton 2009; Keetch & Byram 1968; the 750-paper zone review; the global-use
review; Nature npj 2025; the Great Plains grassland-index study); flash flood guidance
(Georgakakos 2006; WMO FFGS guide and training programme; IMD South Asia FFGS); cloudbursts
(IMD definition and its own caution on media usage; Himalayan mechanism explainers);
landslide thresholds (Dahal & Hasegawa 2008; Garhwal and Kashmir antecedent studies; Eastern
Himalaya 2025 percentile work); Pakistan monsoon onset (Springer *Asia-Pac J Atmos Sci*
1971–2010 station study); heat waves (WMO/PMD definition; GCISC projections; Lahore Heatwave
Management Plans 2022 and 2025–2028; PMD *Socio-Economic Impacts of Heat Wave in Sindh*);
urban flooding (Karachi drainage studies; Lahore SWMM; NDMA 2024 academic inputs on urban
flooding); hill torrents (SDPI; PEC Paper 707); dust and thunderstorms (PMD 1961–2000 dust
climatology; PMD thunderstorm frequency 1961–; normalized dust detection index case study);
river floods (FFC flood-limit tables; FFD bulletins); cyclones (Dare & McBride 2011; Arabian
Sea 1982–2021 activity; north Indian Ocean air–sea review); drought (NDMA/PDMA Sindh alerts;
PMD National Drought Monitoring Centre classifications); fire in Pakistan (Margalla Landsat
and MODIS studies; 2022 KP and Balochistan chilgoza fire reports); and NDMA's own MHVRA,
National Disaster Management Plan 2026, tsunami simulations and 2025 earthquake guidelines.

**The full URL list is in the session transcript.** Before any threshold in §4 is published,
its primary source must be re-fetched and quoted in `board_method.py` — several figures above
came from secondary summaries, and §6.1 applies.
