# Turning NCOP into a full disaster early-warning decision-support system

Research note, 8 December 2026. Companion to `MULTI_HAZARD_EXPANSION_PLAN.md`, which covers the
*hazards* still to be added. This one covers the *system*: where NCOP sits against the standards a
national EWS is judged by, how the tehsil layer can be brought in, and which datasets already on
NCOP's own network are being left on the table.

Everything numeric below was measured on this machine on 8 December 2026, not assumed. Where a
figure comes from literature rather than measurement it is marked as such.

---

## 1. The one-line answer

NCOP's **science is ahead of its plumbing**. The hazard models are genuinely strong — a verified
Canadian FWI engine, a local-inertial 2D hydraulic solver from the Bates (2010) equations,
percentile-calibrated fire danger, an INFORM-structured MHVRA. What is missing is almost entirely
at the edges:

- data NCOP already owns, sitting unused on its own GeoServer (§4) — **the largest single win**
- the step from *hazard* warning to *impact* warning (§3), which is what WMO calls the difference
  between a forecast and a warning service
- the administrative resolution the responders actually work at (§5)

None of the top recommendations need a new model. Most need a few hundred lines and no new
external dependency.

---

## 2. What was measured

| Thing measured | Result |
|---|---|
| Tehsils in NCOP's boundary layer | **578** (vs 163 districts) |
| Tehsil rasterisation onto the existing 0.025° grid | **2 seconds**, 578 units |
| Tehsils too small for that grid | **1 of 578** — Keti Bunder only |
| Tehsils under 10 pixels | 17 (2.9%), almost all Karachi towns |
| Median tehsil footprint | 128 pixels ≈ 989 km² |
| `ALL_TOUCHED` rasterisation | **tested and rejected** — made it worse (3 lost, not 1) |
| Burn order smallest-last | no change; tehsils are a clean partition, not overlapping |
| MHVRA aggregation mechanism | `np.bincount(d, weights=…)` on a per-pixel index |
| Extra Earth Engine cost of tehsil MHVRA | **zero** — same pixels, different roll-up |

The last two rows are the important ones and are explained in §5.

---

## 3. Where NCOP stands against the standards

### 3.1 WMO's three paradigms (WMO-No. 1150)

WMO separates three things, and the distinction decides what a control room can act on:

1. **Hazard forecast** — "150 mm of rain is expected."
2. **Impact-based forecast** — hazard + vulnerability.
3. **Impact forecast/warning** — hazard + vulnerability + **exposure**.

NCOP is at **level 2 going on 3**. The Decision Board already prints a `people` field per entry and
the district exposure layer (v2) carries population, built-up area, roads, schools and health
facilities. What it does not yet do is state the *consequence*: WMO's own worked example contrasts
a flood warning that names a river level with one that names road closures.

**Recommendation (cheap, high value):** add an `impact` string to each board entry, derived from
exposure that NCOP already computes — "about 41,000 people and 23 km of national highway inside
the forecast extent". No new data; it is a formatting and joining job on numbers already in hand.

### 3.2 Early Warnings for All — the four pillars

The UN/WMO EW4All framing splits an EWS into four pillars, each with a lead agency: risk knowledge
(UNDRR), detection and forecasting (WMO), **warning dissemination (ITU)**, preparedness and
response (IFRC).

- Pillar 1, risk knowledge — **strong**. MHVRA, INFORM structure, exposure v2.
- Pillar 2, detection and forecasting — **strong**. Multi-model consensus, FFD/PMD, GloFAS, GEE.
- Pillar 3, **dissemination — essentially absent**. NCOP draws a picture; it does not reach anyone.
- Pillar 4, preparedness and response — **absent**. No capacity layer, no action triggers.

This is the honest structural gap. NCOP is two strong pillars and two missing ones. Both missing
pillars have data already sitting on `.21` (§4): 52,470 mobile base stations for pillar 3, and 39
PDMA/DDMA offices plus 8,269 health facilities for pillar 4.

### 3.3 Anticipatory action — the national policy has moved

NDMA published an **Anticipatory Action Strategy 2026–2030** (October 2026) which sets up
trigger-based decision processes and pre-agreed financing. Pakistan already has operational
triggers in the field: IFRC's riverine Early Action Protocol activates on FFD/PMD bulletins
forecasting very high flooding **with flow above 150,000 cusecs at Nowshera on the Kabul**, at a
3–5 day lead; NDMA's own guide puts the flood anticipation window at 3–7 days.

A 2025 review of the Pakistan flood activations found the main weakness was **variation in
forecast sources and trigger thresholds between agencies**, and recommended alignment.

**This is the strategic opening for NCOP.** NCOP already ingests FFD, GloFAS, Google Flood Hub and
its own GEFS outlook in one place, with a documented order of authority (`flood_ews.py`). It is
the natural place to host *the* agreed national trigger table rather than one more opinion. That
is a decision-support function no other Pakistani system is positioned to offer.

Concretely: a `triggers.py` holding named, versioned, approved trigger definitions
(hazard, threshold, lead time, geography, owning agency, action), evaluated every board build,
with the board showing which triggers are met and which are close. The thresholds themselves must
come from NDMA/PDMA, not from us — NCOP's job is to evaluate and evidence them, not invent them.

---

## 4. NDMA resources already on NCOP's own network and unused

This is the highest-value finding in this note, and it is a **correction to what was recorded
earlier**: the fallback GeoServer at `172.18.7.21` was documented as mirroring only the admin
boundaries. It does not. It carries ten workspaces, and several hold data NCOP has never touched.
All counts below were queried live on 8 December 2026 and answered.

| Workspace / layer | Features | Why it matters |
|---|---|---|
| `natural_resources_global:vul_glacier_lakes` | **35** | **The vulnerable glacier-lake inventory.** Points with `lake_no` (e.g. `Swat_gl_20`, `Chi_gl_108` — PMD GLOF-II naming), elevation, lake area in m², aspect, moraine type, drainage status. |
| `telecom_infrastructure_global:bts_site_details` | **52,470** | Mobile base stations — EW4All **pillar 3**. Who a cell-broadcast warning would actually reach, and which warnings would land in a coverage hole. |
| `emergency_services_global:pdma` | **39** | PDMA/DDMA offices — **pillar 4** response capacity, and a real input to MHVRA's Lack of Coping Capacity dimension. |
| `emergency_services_global:health_facilities` | 8,269 | Second health set, independent of the `infrastructure_global` one already used. |
| `hydrological_global:streams_nullahs` | **3,671** | Named streams and nullahs — the drainage skeleton for the hill-torrent and urban-flood hazards that are next in the expansion plan. OSM-derived (`osm_id` present), so verify before treating as authoritative. |
| `hydrological_global:barrages` | **15** | The control structures FFD actually reports against. |
| `hydrological_global:river_headworks` | **11** | Same — these are where the official readings are taken. |
| `hydrological_global:hydel_power_stations` | — | Critical infrastructure exposure. |
| `neoc_projections:*` | ~140 layers | **NEOC's own monthly climate projections, 2025–2027**: air temperature, land-surface temperature, precipitation, relative humidity, surface snow amount, surface wind speed. |

### 4.1 Two immediate consequences

**(a) CORRECTED 8 December 2026 — the hydrology layers are already served from `.21`.** An earlier
draft of this note claimed they sat on `.35` and were blank during the current outage, and
recommended extending the failover to them as the cheapest high-value item. That was wrong, and
the source of the error is worth recording: `documentation.html` still documents these layers
under the `hydrology_pak:` workspace on `.35`, but `map-layers.js` contains **zero references to
`hydrology_pak`** and ten to `hydrological_global` on `172.18.7.21`. The code moved; the docs did
not. All 20 flood extents were confirmed live on `.21` on 8 December 2026.

So there is no hydrology outage to fix. The real gap is the mirror image: **the hydrology layers
now depend on `.21` alone and have no fallback of their own.** `.35` carries the same set as
`hydrology_pak:*`, so the failover could run in that direction — but `.35` is down, so that
equivalence cannot be verified today, and the rule applied to the district boundaries (compare
geometry before trusting a substitute) must apply here too. **Deferred until `.35` answers.**

**(b) The GLOF lane can name the lake.** NCOP's GLOF warning currently rests on the PMD station
feed. With 35 vulnerable lakes carrying elevation, area and moraine type, a GLOF entry could say
*which* lake is the concern and how big it is, and the MHVRA could carry a real GLOF exposure
band instead of none.

### 4.2 The 20 flood-extent polygons are decoration

`uihfex`, `uimfex`, `uilfex`, `lihfex`… — 7 river systems × High/Medium/Low, one dissolved polygon
each — appear in the sidebar and **are used by nothing**. Not the board, not MHVRA, not district
exposure. MHVRA instead derives its flood band from JRC/GloFAS's 1-in-100-year global floodplain.

That is backwards for a Pakistani system. These extents are the national, river-specific,
severity-banded product; the GloFAS layer is a global model. §6 sets out how to couple them.

---

## 5. Integrating the tehsil boundary — measured, and cheaper than it looks

### 5.1 Why it is nearly free

NCOP's district machinery works by rasterising boundaries onto a fixed 0.025° grid once, then
reducing every hazard with `np.bincount(d, weights=…)` where `d` is the per-pixel unit index.
**Every Earth Engine call produces per-pixel arrays and is completely independent of which
administrative units those pixels are later grouped into.**

So a tehsil MHVRA costs **zero additional Earth Engine requests**. The monthly `build_mhvra` job
(~70 small EE requests, ~20 minutes) does not get longer. What changes:

- one extra raster build — **measured at 2 seconds** for all 578 tehsils
- `bincount` over 578 bins instead of 163 — microseconds
- a bigger output JSON, roughly 3.5× (~200 KB → ~700 KB)
- one extra `_district_raster`-shaped file on disk (int16, 580 × 720 ≈ 835 KB)

### 5.2 The one real limitation, stated plainly

At 0.025° (~2.7 km) pixels:

- **577 of 578 tehsils are representable.** Median 128 pixels (~989 km²).
- **Keti Bunder gets zero pixels** and would be missing entirely.
- **17 tehsils (2.9%) get under 10 pixels** — Liaqatabad, Shah Faisal, North Nazimabad, Malir,
  Baldia, New Karachi, Qasimabad. These are *urban* towns, which is exactly where urban flood and
  heat matter most, so the weakness lands in the worst place.

Two fixes were tested and **both rejected on measurement**:

- `ALL_TOUCHED=TRUE` rasterisation: worse, not better — 3 tehsils lost instead of 1, because
  neighbouring polygons then overwrite each other at shared edges.
- Burning smallest-last: no change at all. Tehsils are a clean partition with no overlap, so burn
  order is irrelevant. (Useful to know, and it rules out a whole class of "fix".)

**What to do instead** — in order of cost:

1. **Centroid fallback.** Any tehsil with no pixels claims the pixel under its centroid. One line;
   solves Keti Bunder exactly; cannot affect any other tehsil.
2. **Report small tehsils at district level,** flagged in the output, rather than publishing a
   figure derived from 1–3 pixels. Honesty over coverage — the same rule already applied to fire
   danger on districts with no burnable ground.
3. **Only if urban hazards demand it:** a separate finer grid for the ~17 urban tehsils. This is a
   genuine cost (0.005° over Karachi alone is ~25× the pixels) and should not be done speculatively.

### 5.3 Recommended shape

Do **not** move the Decision Board to tehsils. The board is a national-scale triage surface and
578 rows is unreadable; the lanes, consensus logic and confidence rules are all tuned to 163
districts.

Instead: **district on the board, tehsil on drill-down.** Click a district, get its tehsils for the
same hazard. This matches how NDMA's own MHVRA atlases are laid out — the 2018 Multan atlas
publishes tehsil-wise tables (area by elevation band, settlements vulnerable by Low/Medium/High/
Very High) beneath a district-level assessment.

It also keeps the production risk near zero: the board's hot path is untouched, and the tehsil
index is built by the same offline command that already builds the district one.

---

## 6. Flood: coupling the extents, catchments, FFD, GloFAS and Flood Hub

The user's instinct here is right, and the pieces are all present but not joined.

**What exists today:** FFD first (authority up to SEVERE), then NCOP river outlook, GloFAS and
Google Flood Hub as assisting sources capped at ALERT — and only ELEVATED unless two agree. That
ordering is sound and should not be disturbed; it is a defensible authority model.

**What is missing is the geography.** The chain currently ends at a *level* per station or reach.
It does not end at *ground*. The 20 flood-extent polygons are exactly the missing link:

```
FFD station level  ─┐
GloFAS ensemble    ─┼─► agreed severity (existing logic, unchanged)
Flood Hub          ─┤        │
NCOP rain outlook  ─┘        ▼
                      pick the river's High / Medium / Low extent polygon
                             │
                             ▼
                reduce onto the 0.025° pixel grid NCOP already has
                             │
                             ▼
          people, built-up area, highways, schools, health facilities
                  inside that extent, per district AND per tehsil
```

Every step after the first already exists. The exposure reducer is the same `bincount` machinery
MHVRA uses; the extents are single dissolved polygons, so rasterising all 20 is a one-off offline
job of the same shape as the district raster (seconds, not minutes), cached forever because the
extents are static.

That turns "Chenab at Marala is at High flood" into "Chenab High flood extent covers N people and
M km of highway across these tehsils" — which is the WMO level-3 impact warning from §3.1, built
from Pakistan's own national flood extents rather than a global model.

**Watershed/catchment layer:** `water_shed` is already read by `flood_eo.py` for the six basins.
Catchment-level rainfall accumulation against those polygons is the natural input to flash-flood
guidance, which is the next item in the expansion plan.

**Google Flood Hub — one correction worth knowing.** NCOP consumes Flood Hub **via IWMI**, not from
Google. Google does run a Flood Forecasting API, but access is reported as limited to pilot
participants with a waiting list, and its inundation maps appear only during active flooding at
supported gauges. Going direct would cut the IWMI lag — but it is an access-request task, not an
engineering task, and should not be planned as if the endpoint were open. The underlying model
(Nearing et al., *Nature* 627:559–563, 2024) is open-sourced, but running it is a research project,
not an integration.

---

## 7. More Earth Engine datasets worth adding

NCOP already uses a lot: ERA5/ERA5-Land, IFS, GFS, IMERG, CHIRPS-adjacent SPEI, S1 GRD, S2, S5P,
GHSL (built-up, pop, SMOD), GPW, WorldPop, WorldCover, MODIS (snow, NDVI, land cover), FIRMS,
VIIRS, SMAP, FLDAS, GloFAS flood hazard, Global Surface Water, MERIT Hydro, SRTM, Copernicus
GLO-30, Open Buildings, Dynamic-World-adjacent products.

Genuinely additive, ranked by value per unit of effort:

| Dataset | Use | Note |
|---|---|---|
| **GFPLAIN250m** global floodplain | Independent cross-check on flood extents | Added to the GEE catalogue **27 January 2026** — new since NCOP's flood work was done |
| **JRC Global Human Settlement SMOD + GHS-POP 2025** | Urban flood, heat exposure | SMOD already used; the 2025 population epoch replaces GPW 2020, which MHVRA flags as a known limit |
| **MODIS/VIIRS land surface temperature (day/night)** | Urban heat island, the SST−LST difference the plan lists as optional | LST is the cheapest route to that item |
| **ESA CCI / Copernicus soil moisture, or SMAP L4 (already used)** | Flash-flood antecedent wetness | The single biggest missing predictor for flash flood |
| **GSMaP Operational V9** | Precipitation cross-check against IMERG | Added November 2026; gives a second satellite rainfall opinion for consensus |
| **MODIS MCD64A1 / VIIRS VJ214A1 burned area** | Fire *validation*, not warning | Closes the loop on the fire-danger calibration already done against FIRMS |
| **Global Landslide Catalog / COOLR** | Landslide validation | Already referenced in the codebase; worth promoting to a validation lane |

**Deliberately not recommended:** AlphaEarth/Custom Satellite Embeddings (enterprise preview, not
suitable for a production dependency), and anything requiring per-request EE compute on the web
path — NCOP's rule that heavy work belongs in offline management commands is correct and should
hold.

---

## 7A. Audit of the supplied GEE data catalogue (8 Dec 2026)

A separate catalogue document was supplied recommending 25 Earth Engine assets
across four implementation phases. **It was checked asset by asset against the
codebase, not taken on trust. 20 of the 25 are already in NCOP.** The catalogue
describes most of its own Phases 1-3 as work to be done; that work exists.

Already present (file where it is used):

| Asset | Where |
|---|---|
| `COPERNICUS/S1_GRD` | `flood_sar.py` (UN-SPIDER method, own thresholding) |
| `NASA/GPM_L3/IMERG_V07` | `flood_eo.py`, `pmd_nwfc.py` |
| `UCSB-CHC/CHIRPS/*` | 19 files |
| `MERIT/Hydro/v1_0_1` | `flood_suscept.py` (HAND, drainage) |
| `JRC/GSW1_4/GlobalSurfaceWater` | `flood_hydraulic.py`, `flood_sar.py` |
| `GLOBAL_FLOOD_DB/MODIS_EVENTS/V1` | `accuracy_assessment.py`, now `flood_history.py` |
| `JRC/CEMS_GLOFAS/FloodHazard` | `flood_atlas.py`, `mhvra.py` |
| `JRC/GHSL/P2023A/GHS_POP`, `GHS_BUILT_S` | `flood_atlas.py`, `district_reports.py`, `mhvra.py` |
| `ESA/WorldCover/v200` | 5 files |
| `NASA/SMAP/*` | 6 files |
| `ECMWF/ERA5_LAND/HOURLY` | `fire_danger.py`, `views.py` |
| `MODIS/061/MOD10A1`, `MOD11A1`, `MCD64A1`, `MOD13Q1` | `flood_eo.py`, `views.py` |
| `USGS/SRTMGL1_003`, `COPERNICUS/DEM/GLO30`, `COPERNICUS/S2_SR_HARMONIZED` | `flood_model.py`, `views.py` |

Five were absent. All five were probed over Pakistan and all five exist and
have coverage, including the three the catalogue itself marked "candidate -
verify the asset ID":

| Asset | Probe result over Pakistan | Verdict |
|---|---|---|
| `OPERA/DSWX/L3_V1/S1` | 86,736 scenes all-time, 14,541 in Jun-Sep 2025; bands incl. `CONF_Confidence` | **Worth adding.** The one real gap. |
| `OPERA/DSWX/L3_V1/HLS` | 407,036 scenes all-time | Optional second opinion; optical, so weak in monsoon. |
| `GOOGLE/DYNAMICWORLD/V1` | 285,071 scenes; has a `flooded_vegetation` band | Worth adding for flooded cropland. |
| `IAHS/GFPLAIN250/v0` | exists, band `flood` | Low value - duplicates HAND work already in `flood_suscept.py`. |
| `MERIT/DEM/v1_0_3` | exists, band `dem` | **Recommend against.** NCOP already uses FABDEM, Copernicus GLO30 and SRTM. |
| `NASA/VIIRS/002/VNP14A1` | 5,351 scenes, 122 in Jun-Sep 2025 | Marginal - 375 m vs MODIS 1 km, but NCOP already has MOD14A1/MYD14A1. |

**Recommendation.** Add OPERA DSWx-S1 as a second, independent observed-water
source next to `flood_sar.py`'s own Sentinel-1 thresholding - it is
preprocessed and carries a confidence band, so it costs almost no processing
and is the cheapest honest cross-check available for an operational flood map.
Add Dynamic World's `flooded_vegetation` only if flooded-cropland exposure is
wanted. Skip MERIT DEM, GFPLAIN and VIIRS: each duplicates something NCOP
already has, and every added asset is another thing to keep current.

The catalogue's architectural advice - keep Earth Engine out of the request
path, cache offline, keep observed / forecast / susceptibility / historical /
scenario / exposure strictly separate - is **already how NCOP is built**, and
is the right rule. It is restated here because it is the part most easily lost.

## 7B. Historical flood intelligence - built, with one uncomfortable result

`flood_history.py` (new, 8 Dec 2026) reduces the Global Flood Database to
Pakistan: 44 events, 2003-2018, each with a date, cause, severity, deaths
and displacement, plus a per-district recurrence grid. One Earth Engine pass
(44 events summed server-side before a single fetch), 469 s once, 19 kB file.

It is deliberately **not** positioned as a better extent map. NCOP's own 2010
SUPARCO extent is ~76,000 km2; the Global Flood Database sees 10,866 km2 of
the same flood, because MODIS is optical and the monsoon is cloudy. Its value
is the years NCOP has no extent for (2003-2009, 2016-2018 - the national set
skips 2016-2021 and 2024), the event attributes NCOP has nowhere else, and
that it does not depend on the GeoServer at 172.18.7.35, which is down.

**The result that should change a design decision.** Pakistan was observed
flooding over 50,946 km2 in that period. All twenty river envelopes together
cover 29,839 km2, and only 13,886 km2 of the observed flooding falls inside
one - **27%**. The seven-river envelopes describe what the rivers do;
they do not describe how Pakistan floods. The remainder is hill torrents,
urban drainage failure and Balochistan flash flooding. This is direct,
measured support for the hill-torrent and flash-flood work in
`MULTI_HAZARD_EXPANSION_PLAN.md`, and an argument that the Decision Board's
flood lane should not be built on river severity alone.

A second finding worth acting on: the **Ravi and Sutlej envelopes have been
observed under water across only 8-33% of their area, against 51-67% on the
Indus and Chenab.** Both are rivers whose flow is largely diverted upstream.
Their envelopes should not carry the same confidence as an Indus envelope, and
the board should not present them as if they do.

## 8. More open data worth adding

- **Copernicus EMS Rapid Mapping** and **UNOSAT** flood delineations — authoritative observed
  extents for *validating* NCOP's modelled extents after an event. Free, event-driven.
- **HOT / OSM building footprints** for Pakistan — already partly used via OSM roads; buildings
  would improve urban exposure where Open Buildings cannot scale (a limit already recorded).
- **GDACS** alerts — a cross-check that NCOP's own severity is not wildly out of step
  internationally.
- **FABDEM** (bare-earth DEM derived from Copernicus GLO-30) — removes buildings and trees from
  the terrain, which measurably improves HAND and 2D hydraulic results in built-up valleys.
  Licence is free for non-commercial/research use; **check the licence against NCOP's status
  before adopting** — this is the one item here with a real legal caveat.
- **INFORM Subnational** reference values — NCOP's MHVRA already follows INFORM's structure;
  comparing against INFORM's published subnational scores would be an external sanity check on
  the index, which it currently lacks.

---

## 9. Ranked work order

Ordered by (value to a control room) ÷ (cost and production risk).

1. **Couple the 20 flood extents to exposure** (§6). Uses only existing machinery; turns the flood
   lane into an impact warning. *Promoted to first after the item below turned out to be already
   done.*
1b. ~~Extend the boundary failover to the hydrology workspace.~~ **Already served from `.21`; no
   outage to fix** (§4.1a). A fallback in the other direction, to `.35`, is worth adding once
   `.35` answers and its geometry can be compared.
3. **Tehsil drill-down** (§5). Measured at 2 s to build, zero extra Earth Engine cost.
4. **Add an `impact` sentence to board entries** (§3.1). Pure presentation over numbers already
   computed.
5. **Glacier-lake inventory into the GLOF lane** (§4.1b). 35 points; lets the warning name the lake.
6. **Trigger table** (§3.3), aligned to NDMA's Anticipatory Action Strategy 2026–2030.
   *Thresholds must be supplied and approved by NDMA/PDMA — not invented here.*
7. **Capacity and dissemination layers** (PDMA offices, BTS sites) into MHVRA's coping-capacity
   dimension — the first real move on EW4All pillars 3 and 4.
8. Continue the hazard expansion already planned: flash-flood guidance, hill torrent, urban flood.

Items 1–5 add no new external dependency and no new web-path compute.

---

## 9A. Delivered 8 Dec 2026 (work order items 4, 7 and two unplanned)

**Item 7, capacity and dissemination (EW4All pillars 3-4) - DONE.**
`response_capacity.py`: 52,425 mobile base stations and 39 PDMA/DDMA offices
from `.21`, reduced per district. 5 s, 11 kB, no Earth Engine. The base-station
layer carries its own per-site hazard scores, so it answers which part of the
warning channel may fail in the event it is needed for: 65.7% of sites scored
in the top two bands for heatwave, 61.5% smog, 12.0% earthquake, 1.9% riverine
flood. 3 districts (Haveli, Neelam Valley, Tor Ghar) are served by a single
operator - no fallback for a cell-broadcast warning. 123 of 162 districts have
no disaster-authority office in this layer. District assignment is from point
coordinates on NCOP's grid and agrees with the layer's own district text on
96.8% of sites. **The MHVRA risk index is deliberately untouched**; the LCC
extension is proposed, not applied, because it would move every published risk
score.

**Flood history on the board - DONE, gated.** `flood_history.context()` attaches
a district's observed flood history to a board entry **only where a flood level
is actually raised** (Watch or above). While FFD, GloFAS and the rest read
normal there is nothing to contextualise and the board stays quiet. The season
sets prominence, never the gate - the board's standing rule is that a raised
hazard is never hidden for being early, and 2022's floods began in mid-June.

**Hazard-season citations - CORRECTED.** An audit found several windows resting
on evidence that did not support them: Dahal & Hasegawa (2008) is a *Nepal*
rainfall-threshold study, used for Pakistan's landslide season; European
Avalanche Warning Services tables, used for the Karakoram; Dare & McBride
(2011), a global SST threshold, used for Arabian Sea cyclone seasonality; the
US EPA's AQI reporting document, used for Pakistan's smog season; ICIMOD's
Nepal GLOF work; and three "citations" naming no checkable document. Replaced
with verified Pakistan/region literature (npj Natural Hazards 2026 on HKH
GLOFs; ESPR 2022 on Pakistani landslides 2003-2019; Oceans 5(4):48 on Arabian
Sea cyclones 1982-2021; Weather and Climate Dynamics 6, 43 (2025) on western
disturbances; Urban Climate 2023 on Indo-Gangetic fog; Scientific Reports 13
(2023) on Punjab PM2.5; NDMA's own fire and avalanche windows). Every hazard
now declares a `basis` of peer-reviewed / official / both, and any window
resting on practice rather than published work must fill in `gap`. Two windows
changed on the evidence: avalanche peak 2-3 -> 2-4 (NDMA puts highest incidence
February-April), and the removed citations cannot return - a test bans them by
name.

**Population - REPLACED.** GPW v4.11 2020 (~1 km) -> WorldPop R2025A 2025
(100 m), scaled to the 2023 census provincial totals. Latest release, ten times
finer, inside Earth Engine so nothing is downloaded. Measured first: WorldPop
2023 summed to 0.82-0.96 of the census by province (0.85 nationally), so raw
counts would have understated every exposure figure by a sixth. All five
census-approved provinces now reconcile exactly. National 223.9 M -> 247.4 M;
**median district moved 22%**, Balochistan most (Chaman +359%, Quetta +227%).
AJK and Gilgit-Baltistan are absent from the census table on purpose - their
2023 results were not CCI-approved, so there is no official total and one was
not invented.

Known limits, both pinned by tests: Gilgit-Baltistan comes out at 1.11 M against
its 2017 census 1.49 M (GPW was also low at 1.15 M, so this is a pre-existing
limitation of global rasters over the disputed north, and it matters because GB
is where the GLOF hazard is); and IIOJK drops from 15.0 M to 42,000 because
WorldPop's Pakistan raster does not cover India-administered territory, which is
operationally irrelevant since NCOP excludes that district from ranking.

**A design lesson worth keeping.** The first attempt bumped `EXPOSURE_VERSION`,
which keys the whole exposure file - including schools, health, bridges and
roads, all fetched from `.35`, which is down. That made the entire exposure
layer unbuildable rather than just the part being improved. Population is now
versioned separately as its own Earth-Engine-only overlay, so it can be
improved without `.35` and leaves the previous file valid underneath.

## 9C. Delivered 8 Dec 2026 (work order item 3: the impact sentence, as an Outlook tab)

**Status: built and tested.** `project/ncop_internal/board_outlook.py`, 44 tests in
`tests_board_outlook.py`, rendered as a new **Outlook** tab on the Decision Board. Full suite
**799 passing, 1 skipped**.

Item 3 of the work order was "an impact sentence". It shipped as a whole tab, because an impact
sentence with nowhere to live is a tooltip. The tab writes one narrative per day for **today and
the six days after it** - the same seven-day span PMD's own weekly outlook runs - for all
**sixteen** hazards, naming affected districts by province, with the people and infrastructure
NCOP already measures inside the hazard area, the protective action, and the other hazards this
one drags along with it.

**It composes; it does not compute.** Every number was already worked out for the board. A test
asserts the module imports no HTTP library and no Earth Engine, and the board composes it inside a
`try`, so a wording bug costs the tab and not the board.

**The ordering is a measured decision, not a style choice.** Sutton (2026), *Content Mapping: An
Experimental Analysis of Missing Message Content* (JCCM, online 5 Aug 2026, DOI
10.1111/1468-5973.70213), ran a 2x7 experiment removing one message element at a time and found
**hazard impact had the largest effect** on understanding, believing, personalising and deciding -
larger than the hazard's name, larger than the protective-action guidance. So the impact sentence
is the largest, highest-contrast text in every record, and the hazard label and the reading are
support around it. The five contents each record carries are Mileti & Sorensen's (ORNL-6609, Oak
Ridge National Laboratory, Aug 1990) - source, hazard, location, time, guidance - laid out in
CAP v1.2's headline / description / instruction shape, under WMO-No. 1150's impact-based framing.

**Two bugs the first render caught, both worth recording:**

| found | why it mattered |
|---|---|
| A landslide-onto-a-road effect was quoted under the district's **Air pollution** paragraph | `situation.build()` files its signals by *district*, not by hazard. Fixed with an explicit `SIT_HAZARD` map; a test fails if `situation.ORDER` grows a kind without a decision. |
| The day's opening paragraph pooled provinces across all levels, then printed the worst level's count | "Air pollution in Khyber Pakhtunkhwa, Punjab, Balochistan, Sindh and Federal Capital, **Severe in 14 districts**" named provinces that were only at Advisory. Provinces now come from the worst band only. |

**What is not approved.** Every impact and action sentence is NCOP drafting unless it carries a
citation, and NDMA has not approved them. A test fails any hazard with neither a citation nor a gap
note, and any citation without a locator - which is what forced the gap notes for landslide,
avalanche, flood and the PMD lane. Where a published source exists it is used verbatim: NWS heat
index category effects, EPA health statements (quoted through `aqi_engine`, not restated), the
Beaufort scale for wind, WMO-No. 8 for fog. The PMD lane deliberately carries **no** NCOP impact or
advice text beyond pointing at PMD's own, because putting NCOP wording beside an official warning
would invite the two to be read as equals.

---

## 9B. Delivered 8 Dec 2026 (work order item 2: tehsil drill-down)

**Status: built and tested.** `project/ncop_internal/tehsil_profile.py`, 20 tests, served at
`/api/decision-board/tehsils/`, rendered as a disclosure in the Decision Board's district card.
Full suite 746 passing, 1 skipped.

**The research's recommendation was followed exactly, and then narrowed on a second measurement.**
The note said "district on the board, tehsil on drill-down". That is what shipped - but the
drill-down carries *static exposure only*, not a tehsil hazard level, for a reason worth recording:

| | resolution |
|---|---|
| ECMWF IFS (drives rain, snow, heat, wind, storm) | 0.25 deg = **~24 km** at Pakistan's latitudes |
| median tehsil | ~989 km2 = **~31 km** across |

The median tehsil is about **one ECMWF grid cell**. Splitting a district's forecast level across its
tehsils would repeat the same number in most of them and manufacture differences in the rest. The
ranking stays where the model resolves; the tehsil answers the different question - *of the people
in this district, where are they*. The limitation travels with the payload (`document()["note"]`)
and a test pins it.

**Every measured figure in section 7 reproduced exactly on the live layer:** 578 tehsils, median
128 px, 17 (2.9%) under 10 px, exactly one (Keti Bunder) unrepresentable, `ALL_TOUCHED` correctly
rejected. Raster build 29 s including the WFS download; profiles 0.07 s from cache; 146 kB payload.
Zero Earth Engine requests, as predicted - the figures are bincounts over the per-pixel exposure
arrays the district numbers already use.

**One thing the research did not anticipate.** The tehsil layer's own `district` text column is
wrong for three of 578 - `Bahwalnagar` and `Bahwalpur` are misspelt and one reads `na` - which
produced 166 district keys for a 163-district board. District assignment is therefore **geometric**
(the district most of a tehsil's pixels fall in), with the text column kept only as a cross-check:
they agree on **99.7%**, and the only disagreements are those misspellings. `tp.agreement()`
re-measures this whenever the boundary layer is replaced.

Validation: the tehsil population sum and the district population sum agree to **11 people in 247
million**. One district, **Ghotki at 96.6%**, is short because the district and tehsil boundary
layers do not nest there; it is reported rather than smoothed over.

Also delivered alongside it: the **Decision Board rebuilt as a 720x620 draggable dock** (it was a
1060 px full-height rail), with the native-dropdown and `.db-infra` theming bugs fixed. See the
documentation page, sections *The Decision Board, rebuilt as a dock* and *Tehsils: the drill-down*.

**Work order remaining:** (3) impact sentence, (4) glacier lakes into GLOF, (5) trigger table from
NDMA/PDMA thresholds, (6) capacity/dissemination layers.

## 10. What I recommend against

- **Moving the Decision Board to tehsils.** 578 rows is not a triage surface, and the consensus and
  confidence logic is tuned to districts.
- **A finer national grid.** 0.025° is adequate for 577 of 578 tehsils; going finer nationally to
  fix 17 urban towns would multiply every raster and every reduction for a 3% gain.
- **Building on the Google Flood Forecasting API as if it were open.** Request access first.
- **Treating `streams_nullahs` as authoritative.** It carries `osm_id` — it is an OSM extract, and
  for hill-torrent work the provenance matters.
- **Replacing the FFD-first authority order** with any model, however good. It is the legally
  mandated source; the current design correctly caps models below it.

---

## 11. Sources

- WMO-No. 1150, *Guidelines on Multi-hazard Impact-based Forecast and Warning Services*
  (2015; Part II, implementation) — the three paradigms and the hazard/vulnerability/exposure split.
- UN / WMO / UNDRR / ITU / IFRC, *Early Warnings for All* — four-pillar framework and lead agencies.
- NDMA, *Multi Hazard Vulnerability & Risk Assessment (MHVRA)* atlas series, District Multan,
  Punjab (2018, ISBN 978-969-7672-00-8, with WFP) — tehsil-wise tables, Low/Medium/High/Very High
  classing, and NDMA's hazard taxonomy (riverine / flash / hill torrent / urban flood, GLOF,
  avalanche, landslide, debris flow, drought, earthquake, cyclone, storm surge, tsunami).
- NDMA, *Anticipatory Action Strategy 2026–2030* (October 2026); NDMA, *Anticipatory Action in
  Disaster Management: A Comprehensive Guide* (2024) — 3–7 day flood window, trigger types.
- IFRC, *Pakistan Riverine Flood Early Action Protocol* — Nowshera 150,000 cusecs, 3–5 day lead.
- *Anticipatory action in the 2025 Pakistan floods* (Anticipation Hub, 2025) — divergence of
  trigger thresholds between agencies.
- Nearing et al., "Global prediction of extreme floods in ungauged watersheds", *Nature*
  627(8004):559–563 (2024) — the Google Flood Hub model.
- Bates, Horritt & Fewtrell, *J. Hydrology* 387:33–45 (2010); de Almeida et al., *WRR* 48:W05528
  (2012) — the local-inertial scheme NCOP already implements.
- Google Earth Engine Data Catalog release notes — GFPLAIN250m (27 Jan 2026), GSMaP V9
  (17 Nov 2026), VJ214A1 (4 Nov 2026).
