# Decision Board: accuracy, visualization, performance, and a public API

Written for NCOP's engineers and for the NDMA technical staff who would consume the API.

This document has two halves, because it answers two questions asked together:

1. **What does the published literature say that should change the Decision Board?** Sections 1-3
   review the evidence by theme, then Section 4 turns it into a ranked, measured work order.
2. **What would a fully functional, integratable Decision Board API look like?** Sections 5-8
   measure what exists today, set the standards it should meet, and phase the build.

## 0. Method, and how to read the claims

Two kinds of statement appear below and they are deliberately not mixed:

- **Measured here.** A number taken from this repository or this machine on 30-31 December 2026.
  These are reproducible with the command given.
- **Cited.** A finding from published work, with an author and year or a URL, per the project's
  existing citation rule (`tests_board_outlook.BANNED` / `VAGUE`): a citation has to be checkable,
  and "studies show" is not a citation. Where the literature disagrees with itself, this document
  says so rather than picking the convenient side.

Roughly 290 sources were surfaced across 36 structured searches; the ones that change a decision
are cited in Section 9. **A caution that applies throughout:** search surfaces abstracts, and an
abstract is not a validated result. Several findings below rest on preprints, producer-run
evaluations, or single regional studies, and each is labelled as such. Nothing in Section 4 should
be implemented on the strength of a citation alone - every item names the measurement that would
justify it on Pakistani data.

## 1. Where the Decision Board stands today, measured

Run on this machine, 30-31 December 2026:

| Property | Measured value |
|---|---|
| Districts on the ladder | 163 (162 on a cold build) |
| Tehsils, static exposure only | 578 |
| Hazards | 21 |
| Susceptibility lanes | 7 - snow, avalanche, landslide, fog, rain, cold, flood |
| Ladder | 5 levels: Normal, Watch, Advisory, Warning, Severe |
| Area rule | `AREA_SHARE = 0.10` - a level counts when it covers >= 10% of the district |
| Horizon | `HORIZON_DAYS = 15`, `LEVEL_HORIZON_DEFAULT = 6` |
| Full board build, cold, in-process | 66.6 s, 1,245,282 bytes |
| Hourly payload after the values diet | 276 kB -> 92 kB |
| National road network | 11,343 km, reaching 117 of 163 districts |
| Local (OSM) road network | 161,159 km, 361,953 points, 13,521 roads, all 163 districts |
| Local network load | 0.11 s cold, 0.000 s cached |
| Worst local susceptibility block | Rawalpindi, 562 features, ~245 kB, 0.116 s |
| Exposure staleness limit | `EXPOSURE_MAX_AGE_S` = 30 days, but a file that exists is always served |
| Test suite | 2,178 tests, staging settings |

This is a capable system. The work below is not a rebuild; it is calibration, honesty about
uncertainty, and making the result reachable by other platforms.

## 2. Literature: Pakistan's hazards

### 2.1 Floods - the attribution is settled, the exposure data is not

The 2022 event has a published attribution. Otto et al. in *Environmental Research: Climate*
(iopscience.iop.org/article/10.1088/2752-5295/acbfd5) put the 60-day Indus basin rainfall at an
85-96 year return period and find climate change likely increased it. Hong et al. (*npj Climate
and Atmospheric Science*, 2023, climateattribution.org) attribute the record instead to
compounding factors and a stationary Rossby wave linking it to the China and Europe heatwaves -
they do not contradict the attribution, they explain the circulation.

**What this changes for the board:** nothing in the hazard model, but it supports the Outlook tab
quoting return periods rather than only levels. A 85-96 year return period is a sentence an
operator can act on; "Severe" is not.

Two findings bear directly on NCOP's exposure numbers:

- **Population product choice is not neutral.** A Sweden study (*Scientific Reports*,
  nature.com/articles/s41598-024-71330-5) found GHS-POP gave more accurate flood exposure than
  WorldPop on nearly all metrics. A Croatia comparison (*Geographies*,
  doi.org/10.3390/geographies6020043) found both within 2-10% on city totals but allocating
  people differently across space, with WorldPop tending to underestimate against census and
  GHS-POP to overestimate. The GHSL team's own evaluation favours GHS-POP, which is a
  producer-run result and should be weighted accordingly.
- **Global products overestimate flood exposure**, per the same Sweden paper.

**What this changes:** NCOP moved to census-anchored WorldPop 2025, which addresses the
*underestimate against census* failure mode the Croatia study names - so the current choice is
defensible, not wrong. But the allocation question is untested on Pakistani data. The honest next
step is a measured A/B on the 44 observed Global Flood Database events NCOP already holds, not a
switch.

### 2.2 GLOF - a documented warning failure, and a published threshold

Hunza is the most studied GLOF basin in Pakistan. An inventory of 45 lakes
(*Remote Sensing*, doi.org/10.3390/rs13091794) finds Passu, a moraine-dammed lake, highly
susceptible. A 1990-2021 Landsat study (*Journal of Mountain Science*,
doi.org/10.1007/s11629-025-0294-9) documents lake expansion raising downstream hazard along CPEC.

Two findings matter more than the inventories:

- **A quantitative warning threshold exists.** A Karakoram preprint built on 50 GLOF events
  (egusphere.copernicus.org/preprints/2024/egusphere-2024-565) proposes a normalized lake-depth
  warning level of 0.60. It is a preprint, so it is a candidate threshold, not an adopted one.
- **An installed early warning system failed.** Reporting on Shisper
  (foreignpolicy.com, 1 December 2026) states it was the only hard-hit site with a system in
  place and that it issued no warning. A 2026 Indus review
  (mdpi.com/2072-4292/19/1/119) notes that evidence on warning performance comes mainly from news
  reports, so formal evaluation is thin.

**What this changes:** NCOP's GLOF lane reads the PMD Parameters API with four guards against
false alerts. The literature says the harder failure mode is the opposite one - a system that is
present and silent. The board should carry, per glacial lake, *when the feed last produced a
reading at all*, distinct from *what the reading said*. A silent sensor and a calm lake must not
render identically.

### 2.3 Landslides - the transferred threshold is the weak link, and the literature agrees

The Karakoram Highway has a dense susceptibility literature: an SBAS-InSAR study in
Gilgit-Baltistan (*Scientific Reports*, nature.com/articles/s41598-023-30009-z) puts 10.67% of
the area in the extreme class from 303 landslide points; a hybrid CNN-LSTM-XGBoost study
(journal-rml.com/4/1/55) finds slope, InSAR line-of-sight velocity, annual rainfall and elevation
dominant; a 2025 integrated ML study (doi.org/10.3390/land14010172) covers the Pakistan-China
section.

**The decisive finding is a negative one.** Across this search, no study derives a
rainfall intensity-duration threshold for the Pakistani Karakoram or Himalaya. A KKH hazards
review (researchgate.net/publication/415922224) states that regional annual precipitation trends
do not establish changes in landslide frequency and calls for event-scale rainfall, antecedent
moisture and dated inventories. The Hunza vertical gradient - above 1,000 mm/yr on slopes above
5,000 m against a semi-arid valley floor - argues against any single regional threshold.

**What this changes:** this independently confirms what `board_method` already discloses as the
weakest link in the landslide chain. The board's disclosure is correct and should stay. What it
could add, cheaply, is InSAR line-of-sight velocity as a conditioning layer for the road lane -
two independent studies rank it among the top controls, and it is a static per-point attribute of
exactly the kind the OSM road network already carries.

### 2.4 Heat - the metric NCOP uses is not the metric the evidence uses

Jacobabad has crossed the 35 C wet-bulb survivability threshold more often than any other
recorded city (grist.org). But the 35 C figure is itself contested: experimental work puts the
limit for young healthy adults nearer 31 C wet-bulb. Karachi's 2015 heatwave killed about 1,233
people (aljazeera.com, 27 June 2015), and a 2026 EGU abstract (Saeed et al.,
meetingorganizer.copernicus.org/EGU26/session/57704) notes the official 2024 toll stayed near 55
while the government does not officially track heat deaths.

**What this changes:** NCOP's heat lane uses heat index. The evidence base for South Asian
mortality is built on wet-bulb and wet-bulb globe temperature. These are not interchangeable, and
heat index is known to behave poorly in very humid conditions. Adding wet-bulb as a second,
clearly-labelled heat metric is a small computation from fields the board already holds - and the
31 C / 35 C disagreement should be shown as a *band*, not resolved to one number.

### 2.5 Fog - the board's observation-first design is vindicated, with one gap

The Indo-Gangetic Plain fog literature is strong, and almost all of it is on the Indian side. Fog
frequency rose 118.4% in December-January across 1971-2015
(researchgate.net/publication/336200186), with Punjab showing a stronger December trend than most
IGP regions. Causes are not purely thermal: a 2025 *Geophysical Research Letters* study
(doi.org/10.1029/2024GL114095) finds particulate pollution increases fog duration via
aerosol-cloud interaction, and an Amritsar study (sciencedirect.com/science/article/abs/pii/
S3050475926006238) attributes fog to the interplay of irrigation practices, aerosol-fog
interaction and synoptic moisture rather than nocturnal cooling alone.

**What this changes:** NCOP's FSI already carries a 94% RH gate and leads with station visibility
where available - the right design. The gap the literature exposes is that **no Pakistani Punjab
fog trend study was found**, so the board's fog climatology rests on Indian IGP analogues. That
should be disclosed in the method note. The aerosol finding also suggests a real coupling the
board does not model: NCOP has both a fog lane and an air-pollution lane and treats them as
independent. They are not.

### 2.6 Earthquake, cyclone, drought, dust, urban flood - in brief

- **Earthquake.** The Building Code of Pakistan 2007 PGA map (475-year return, rock) is what
  NCOP's MHVRA uses. Multiple studies find it *underestimates*: a Peshawar PSHA
  (doi.org/10.1007/s12040-018-1028-y) and a Hazara-Kashmir PSHA
  (researchgate.net/publication/357857230) both conclude the code values are too low, and a
  geotechnical study (issmge.org) notes published bedrock PGA is inconsistent with accelerations
  observed in 2005. **Implication:** the board should label its seismic layer as *code values,
  which the literature disputes as low* - not as the hazard.
- **Cyclone and surge.** Surge modelling for the 1999 Pakistan cyclone put only ~0.5 m near
  southern Karachi (web.iitd.ac.in/~adrao/publications/2009(7).pdf). Karachi tide-gauge analysis
  2007-2016 (doi.org/10.3390/e22050549) gives 3.6 mm/yr mean and 2.1 mm/yr extreme sea level
  rise. **Implication:** this supports NCOP's decision to reject SLR and SST layers as not
  decision-relevant at a 15-day horizon, while the surge figures are modest enough that the
  coastal lane's "rough seas" framing is proportionate.
- **Drought.** Indices disagree. One Balochistan study finds SPI beats SPEI and aSPI
  (doi.org/10.2166/wcc.2023.602); others favour SPEI (doi.org/10.3390/atmos12101248). A
  Pakistan-wide composite drought index combining VCI, TCI, VHI, SPI and PDSI exists
  (doi.org/10.1007/s11069-026-08039-3). **Implication:** do not switch index; do show which index
  a drought level came from, because the choice measurably changes the answer.
- **Dust.** Sistan plumes reach Karachi and raise AOD above 1.2 within 1-2 days
  (doi.org/10.3390/geosciences9100453). WMO SDS-WAS publishes multi-model dust optical depth to
  72 h. **Implication:** the dust lane is currently district-level with no grid; SDS-WAS is the
  cheapest route to a real gridded 72 h dust forecast, and the 1-2 day transport time from Sistan
  makes it actionable.
- **Urban flood.** Karachi's 2022 pluvial flooding is attributed substantially to runoff off the
  Kirther Range (sciencedirect.com/science/article/abs/pii/S0022169425002434), and impervious
  surface growth is linked to worse pluvial flooding in Islamabad, Lahore and Karachi
  (researchgate.net/publication/375895208). **Implication:** NCOP's flood lanes are riverine and
  flash; urban pluvial is a genuine gap, and the literature says the controlling variable is
  impervious surface, which GHSL already provides and NCOP already loads.

## 3. Literature: decision support, verification, and visualization

### 3.1 A hard deadline the board must meet

WMO's Early Warning Services Technical Regulations (EWS-TR) were adopted at the 2025
Extraordinary Congress and **enter into force on 1 January 2027**
(meetings.wmo.int/cg-ext-2025, WMO-1381-2025). A WMO Bulletin article
(wmo.int/resources/wmo-bulletin/wmo-bulletin-vol-74-2-2025) states that a key feature is the
**requirement to use CAP for warning dissemination**. CAP entered the general Technical
Regulations in 2023, and the WMO Register of Alerting Authorities is how a recipient confirms an
alert came from a recognised authority.

**This is the single most consequential finding in this document for the API half.** NCOP already
consumes PMD CAP. It does not emit CAP. If any NCOP product is to count as a warning under the
regulations that take effect in a few days' time, CAP output is not a feature - it is a
conformance requirement. Section 6 treats it as Phase 1.

### 3.2 Impact-based forecasting: the evaluation problem is unsolved, and that is reassuring

WMO-No. 1150 remains the framework. The newer evidence is about whether impact-based warnings can
be *evaluated* at all:

- A 2025 *Advances in Science and Research* paper (doi.org/10.5194/asr-22-87-2025) argues current
  methods only check forecast parameters against measurements, and that preventive measures taken
  because of a warning confound verification - an averted impact looks like a false alarm.
- A Sinos River agent-based study (papers.ssrn.com/sol3/papers.cfm?abstract_id=6966611) models
  impact-based warnings reducing falsely warned households by 19.9-33.5% versus general flood
  warnings. This is modelled, not observed.
- An Australian Bureau of Meteorology study (arxiv.org/pdf/2407.10434) found that **deriving an
  area-based warning from a gridded forecast may lead to a biased forecast**, and proposes a
  statistical correction.

**What this changes:** the BoM finding lands squarely on `AREA_SHARE = 0.10`. NCOP's rule - a
level counts when it covers >= 10% of the district's area - is exactly the "area-based warning
derived from a gridded forecast" the paper shows to be biased. The board's District tab already
treats level as an area share rather than a band of the mean, which is the right instinct. What is
missing is the measured bias: for each hazard, how does the 10% area rule's hit rate compare with
a district-mean rule and a max-cell rule on the same archive? That is a tractable experiment with
the frames NCOP already stores, and the answer may differ per hazard.

### 3.3 Verification: the base-rate trap, confirmed from outside

The methods literature confirms what NCOP's Accuracy tab already encodes:

- FAR is conditioned on forecasts and **gives better scores for rarer events**
  (jwgfvr.github.io/forecastverification) - so a raw FAR is not comparable between hazards.
- The Brier score's uncertainty term depends on base rate, so raw Brier scores are not comparable
  across samples; the Brier *skill* score corrects for it.
- Reliability diagrams are conditioned on the forecasts and show what a forecast actually means.
- The operational cost of chasing FAR is documented: tornado warnings held FAR near 0.75 every
  year from 2008-2025, and **lowering FAR after 2011 also lowered probability of detection and
  lead time** (arxiv.org/pdf/2510.25011).

**What this changes:** NCOP measured IFS rain FAR near 50% and recorded the base-rate trap. The
tornado result is the argument to put in front of NDMA when someone asks for fewer false alarms:
the trade is not free, and it is paid in lead time. The Accuracy tab should show POD, FAR and lead
time together, never FAR alone, and should quote Brier *skill* against climatology rather than
Brier.

### 3.4 Calibration: EMOS is affordable, quantile mapping is not

This is the most directly actionable methods finding. Quantile mapping is the reference
post-processing method but needs long archives - the ECMWF dual-resolution precipitation study
used **20 years** of history. A censored shifted gamma EMOS, trained on a **30-day rolling
window**, was found "fully able to catch up with the state-of-the-art quantile mapping"
(arxiv.org/pdf/2212.12504; published as *Weather and Forecasting* 38(8),
journals.ametsoc.org/view/journals/wefo/38/8/WAF-D-23-0003.1.xml). EMOS is also described as
simple to implement operationally by national met services. Temperature adheres well to the
Gaussian assumption and is hard to beat with anything more complex; precipitation is harder
because it is zero-inflated.

**What this changes:** NCOP has no 20-year reforecast archive and will not get one. A 30-day
rolling EMOS is within reach of the data the board already keeps, and would attack the measured
rain FAR directly. Start with temperature, where the method is strongest and NCOP already measured
cold skill as strong - that gives a controlled test before touching precipitation.

### 3.5 Visualization: viewers systematically overestimate probability

The uncertainty-visualization evidence is consistent on three points and useful on a fourth:

- **Viewers overestimate.** Perceived probability exceeded actual density by a factor of about
  **2.53**, and this was *unaffected by the form* of the visualization
  (dspace.library.uu.nl, Public Understanding of Visual Representations of Uncertainty).
- **Denser fills read as higher probability** - an encoding effect independent of the value.
- **Ensemble / spaghetti displays may suit non-experts best**
  (stefvanbuuren.name/pdf/toet-2019-1.pdf), and ensemble features evoke judgments indicative of
  accurate interpretation of the underlying distribution (PMC5626802).
- **More forecasts is not better.** A 2025 study (mucollective.northwestern.edu) found viewers
  fail to distinguish uncertainty types, treat each forecast as equally likely, and **discount a
  forecast that appears as a visual outlier**. Trust rose with more forecasts then declined as
  visual complexity grew.

**What this changes:** two concrete things. First, the 2.53x overestimation means a 20% chance
rendered as a filled polygon is read as roughly half - the board should pair every probability
fill with the number, and should not rely on opacity alone to carry magnitude. Second, the
outlier-discounting finding is a direct warning about NCOP's 6-centre meteogram and multi-model
consensus: an operator shown six models will discount the one that disagrees, which is precisely
the model that matters when it is right. The consensus display should state agreement as a
*number* rather than leaving it to be read off the spread.

### 3.6 Data sources: what the evidence supports adding, and what it does not

- **Satellite precipitation.** IMERG outperformed CHIRPS and TMPA across all Indus sub-basins on
  59 gauges 2000-2013, and beat all products nationally on 61 gauges
  (doi.org/10.3390/rs14184680). But a separate Pakistan validation found CHIRPS better at basin
  scale with relative bias near 0 (tandfonline.com/doi/full/10.1080/02626667.2021.1957476), and
  GSMaP beat both in the Chenab (doi.org/10.1155/2023/1685720). **The literature does not agree.**
  Implication: use IMERG as the default verification reference, but record which product a
  verification used, because the ranking is scale- and basin-dependent.
- **NASA POWER.** Strongest for solar radiation; temperature and humidity accuracy is
  elevation- and coast-dependent, with a Sicily study attributing error to the ~1 degree
  resolution that cannot detect actual spatial variability
  (sciencedirect.com/science/article/abs/pii/S0168192317301880); bias correction is widely
  recommended. **Implication:** POWER is right for the board's per-district *climate normals*
  lane, which is how NCOP already gates it, and wrong for anything at district-scale detail in the
  mountains.
- **GloFAS.** Beats persistence in over 93% of catchments at short and medium range, and
  climatology in over 80% at extended range - but has **no or negative skill in snow- and
  ice-dominated high latitudes** (hess.copernicus.org/articles/27/1/2023/). **Implication:** the
  upper Indus is snow- and ice-dominated. GloFAS is a reasonable lower-Indus input and a poor
  upper-Indus one, and the board should not present one skill claim for both.
- **OPERA DSWx-S1.** Previously identified as NCOP's only real GEE catalogue gap. It maps inland
  water >3 ha and >200 m wide at 30 m through cloud, and uses HAND plus land cover and JRC water
  occurrence to suppress false detections
  (developers.google.com/earth-engine/datasets/catalog/OPERA_DSWX_L3_V1_S1). An independent
  evaluation put its pooled water IoU at 0.75, with an AlphaEarth-embedding model reaching 0.85
  (arxiv.org/pdf/2610.06704). **Implication:** adopt it for observed flood extent, and note the
  3 ha / 200 m floor means it will not see urban pluvial flooding - the gap Section 2.6 names.
- **AIFS.** Operational since 25 February 2025, with ECMWF reporting up to 20% gains on cyclone
  tracks and the 1.1.0 paper claiming 12-24 h of medium-range skill advantage over IFS. But an
  independent 2026 comparison found **raw IFS ensemble forecasts substantially superior to raw
  AIFS at all horizons** (arxiv.org/abs/2606.02508), and ECMWF's own v2 note says improvements
  "did not translate directly into better verification scores".
  **Implication: do not replace IFS with AIFS.** Add it as one more member of the consensus, where
  the disagreement is itself information.
- **Loss data.** DesInventar's public Pakistan profile covers **1980-2014 only**
  (desinventar.net/DesInventar/profiletab.jsp?countrycode=pak), with 7,277 data cards. It is the
  only global database offering municipal-level impact data
  (fujipress.co.jp/jdr, JDR 13(6):1007). **Implication:** this is the binding constraint on
  impact-based calibration. Without post-2014 district-level loss data, NCOP cannot calibrate
  impact thresholds against outcomes, and should say so rather than implying its thresholds are
  validated.

## 4. Ranked work order for the Decision Board

Ordered by (value to an operator) / (cost and risk). Each item names the measurement that would
prove or kill it, because none of these should ship on a citation alone.

### Tier 1 - AUDITED AGAINST THE CODE, 31 December 2026

**This section was wrong when first written, and is corrected here.** The original six items were
derived from the literature and from knowledge of the architecture, without checking each claim
against the source file that would have to change. Section 0 of this document demands exactly that
check and the first draft did not perform it. On audit, four of the six were already built - two of
them more thoroughly than proposed - and two rested on a false premise about which dataset NCOP
uses. What follows is the audited state.

| # | Original claim | Audited finding | Action |
|---|---|---|---|
| 1 | Pair probability fills with numbers | **Already done.** Every share-driven fill carries its figure: the level bar (`decision-board.js:1704`) sits directly under the level WORD, the risk bar (`:1744`) prints `<b>${v}</b>`, and the susceptibility legend prints km beside each swatch | none |
| 2 | State model agreement as a number | **Already done, twice.** `#modelAgreement()` renders measured conditional percentages with a "What agreement is not" note; the meteogram carries `db-mgspread` ("X apart on a typical day") against a *measured sampling floor*, and snow chance shows "N of M centres" | none |
| 3 | Show POD, FAR, lead together; Brier -> Brier skill | **Mostly done.** Base rate is already a column with the tooltip "Every rate to its right is meaningless without this", POD and FAR sit beside it per lead day, and Jolliffe & Stephenson is already cited for precisely that reason. Brier -> BSS was *already implemented* in the flood lane (`flood_routing.py` computes `brier`, `brier_usual`, `brier_same`; the flood report renders "Brier skill against the usual frequency"). The board's Accuracy tab correctly uses no Brier at all, because its forecasts are categorical, not probabilistic | **the trade-off note was genuinely missing - IMPLEMENTED** |
| 4 | Separate "feed silent" from "reading calm" | **Already done, better than proposed.** `_glof` publishes "N of M stations reporting in the last 48 hours", water-level gauges current, faulty-reading counts, PMD's own active count, per-alert `obs_time` and `age_h`, and drops confidence 0.8 -> 0.6 past 6 h. With no station reporting it says "a glacial-lake flood would arrive without this warning" | none |
| 5 | Label the seismic layer as disputed code values | **FALSE PREMISE.** NCOP does not carry BCP-2007 code values. MHVRA carries **GEM's 475-year rock PGA** (`board_quake.py:5`), which is itself a PSHA product - the literature's critique is *of the code, not of GEM*. Implementing this as drafted would have added a misleading caveat | **replaced with the correct note - IMPLEMENTED** |
| 6 | Disclose fog rests on Indian IGP analogues | **FALSE PREMISE.** `hazard_season.fog` is `"basis": "both"` and cites a **PMD R&D journal** paper on 2001-2010 Pakistani upper-Punjab visibility alongside the IGP climatology. The search found no Pakistani *trend* study, but NCOP claims a *climatology*, and for that it has a Pakistani source | none |

#### What was actually implemented, 31 December 2026

**T1-a. The price of lowering a false-alarm rate (`board_accuracy.TRADEOFF_NOTE`).** Detection,
false alarms and lead time are three readings of one decision threshold and cannot be improved
independently. The note records the clearest published measurement of the trade - US tornado
warnings held a false-alarm ratio near 0.75 in every year from 2008 to 2025, and the effort that
lowered it after 2011 lowered probability of detection and lead time with it (arXiv:2510.25011).
Rain's FAR of 0.42-0.62 is flagged in `TESTS` as "the single most important number on this page",
so it is the figure most likely to be challenged; the cost of moving that threshold is now on the
page *before* the request arrives rather than discovered afterwards in an event. Published in
`report()`, rendered in the Accuracy tab, cited in `CITES`.

**T1-b. What GEM's rock PGA does and does not mean (`board_method`, MHVRA row).** Two limits, both
pointing the dangerous way. It is shaking **on rock**, so it excludes the amplification that soft
valley-fill and alluvium add - the ground most Pakistani cities are built on - and a district can
therefore shake harder than the layer says. And it is **not** the Building Code of Pakistan:
published hazard analyses for Peshawar and for the Hazara-Kashmir syntaxis both conclude the
code's own values understate the hazard, and accelerations measured in the 2005 Kashmir earthquake
exceeded the published bedrock figures of the time. So a code-compliant building is not thereby
safe against the shaking carried here, and the layer must not be read as a design check.

*Tests:* 6 new in `tests_board_accuracy.LoweringFalseAlarmsHasAPriceAndItIsStated` and 5 in
`tests_hazards.MhvraSeismicTermTests`, including one that fails if the note is ever rewritten to
claim NCOP carries the code values. The render test was strengthened after a mutation run showed
the first version passed with the block disabled.

### Tier 2 - real work, strong evidence, measurable outcome

7. **Measure the `AREA_SHARE = 0.10` rule against alternatives.** (3.2) **MEASURED 31 December
   2026.** 12 complete 00Z IFS runs per hazard x 7 lead days = **13,692 district-days** each,
   scored against ERA5-Land; rain on monsoon runs (3-14 Sep 2026), cold on winter runs (4-15 Dec
   2026). Harness: `board_area_rule.py` (pure maths, no network) + `manage.py measure_area_rule`,
   12 Earth Engine requests per hazard, ~22 s.

   **VERDICT: do not change the share** - and the reason is worth more than a new number. **The
   share is not an empirically determinable parameter.** It encodes what NCOP MEANS by "this
   hazard affects this district", and verification against a reanalysis cannot choose a meaning.
   Every share-free truth available (worst cell, mean) is LOOSER than a 10% rule, so a sweep
   against either structurally rewards a smaller share; and PSS barely penalises false alarms
   while correct negatives dominate, so it recommends loosening almost regardless of the forecast.
   On CSI, which penalises both errors alike, **the four sweeps disagree: three decline with the
   share and the fourth peaks at 0.20, ABOVE today's value.** A change on that would be a change
   on noise - the more so because the 12 runs of each set are CONSECUTIVE days, not independent
   samples.

   **What it did show, and these three are real:**
   - The district-MEAN rule is clearly the worst for both hazards on every score (rain PSS 0.240
     vs 0.365; cold 0.598 vs 0.630). **Ruled out** - the one clean result.
   - **Aggregation costs rain accuracy**: FAR 0.418-0.621 on the grid becomes **0.665** after the
     10% rule. The BoM bias, now measured for NCOP.
   - **The cold rule is markedly conservative and it points the dangerous way**: it raises on
     30.2% of district-days when 47.2% qualify - **2,368 misses against 31 false alarms**. That
     compounds with the +0.26 to +0.76 degC warm bias already measured in the cold field itself.
   - The worst-cell rule edges the area rule (rain PSS 0.400 vs 0.365) but fires nearly twice as
     often (base 0.071 vs 0.039); a single 25 km cell setting a whole district's level is hard to
     defend operationally, and the margin is inside the sample's limits.

   *Published in the Accuracy tab; `GRID_NOTE` no longer says the step "is not taken". 22 tests,
   two mutation-confirmed - including a boundary case the random-grid check could not reach.*

8. **A 30-day rolling EMOS for temperature, then precipitation.** (3.4)
   **BUILT 31 December 2026 — but NOT as EMOS, and NOT switched on. This was the plan's THIRD
   false premise.** EMOS calibrates an *ensemble*: its mechanism is regressing predictive variance
   on ensemble **spread**. NCOP has no spread anywhere — the gridded fields are the single
   deterministic `IFS/OPER` run, GEFS arrives already averaged as `geavg`, and the only true
   members reachable are Open-Meteo's 17 seasonal members, which are *point* forecasts from a
   different model behind a quota that has already hung a board build. CRPS and reliability, which
   this item proposed as its measurement, are not computable without a predictive distribution.
   A plain rolling **bias correction** was built instead, and named honestly.

   *What the measurement found,* fitting on 30 consecutive runs and scoring on 12 strictly later
   ones:
   - **A national offset is the wrong instrument.** The IFS cold error is ~0 in the plains at
     4–20 °C, **+2.8 to +9.9 °C in the Gilgit-Baltistan valleys**, and **+3.5 to +5.0 °C over
     Karachi and Gwadar at *warm* temperatures** (a land/sea mask effect). Applied anyway it pushed
     MAE the **wrong way**, 2.683 → 2.965 °C, and multiplied false alarms thirteenfold *while
     scoring better on CSI* — the base-rate trap this plan's own §3 warns about.
   - **Per-cell works, and everything improves together:** MAE 2.683 → **1.673 °C**, bias +1.541 →
     **−0.077**, POD 0.711 → **0.957**, FAR 0.010 → 0.035, and the raised share lands on 0.468
     against a base rate of 0.472.
   - **Rain cannot be corrected by subtraction** (zero-bounded: FAR 0.497 → 0.430 but MAE 0.730 →
     1.081 mm). A **multiplier** improves both — FAR → **0.382**, MAE → **0.619 mm** — but POD
     falls 0.669 → 0.616 and PSS with it. That is `TRADEOFF_NOTE`'s trade arriving on schedule,
     and which error to prefer on rain is NDMA's decision, so rain is left uncorrected.
   - **Staleness is not the obstacle it looked like.** ERA5-Land lags ~8 days, so a correction can
     never be fitted on this week; aged 14 and 30 days it still gave 1.789 and 1.900 °C against
     2.714 uncorrected. A weekly refit is ample.

   *Why it is off:* the board draws cold **twice** from the same field — `district_reports`
   computes the district numbers, `ews_layers.build_cold` renders the raster in Earth Engine. The
   correction reaches only the first, so enabling it would leave the map disagreeing with the
   levels beside it by ~1.5 °C nationally and up to 25 °C in GB. Making the raster agree means
   uploading the fitted grid to Earth Engine as an asset — real work and a new external
   dependency, so `board_calibration.ENABLED` is empty until that is decided deliberately.
   The stored artifact is **114 kB**, small enough to track in git, so production needs no
   separate pull.

   *It also caught a bug in item 7.* The first cold measurement rebuilt the forecast field as a
   single IFS step's window minimum instead of the smallest across the day's steps, grading a
   3–6 h minimum against ERA5-Land's 24 h one. It invented a **+2.55 °C** warm bias and would have
   been published as a large calibration win. Every cold figure in item 7 was re-measured through
   the board's own builder: conclusions held, numbers moved (raised 30.2% → **33.9%**, misses
   2,368 → **1,869**, false alarms 31 → **47**). 47 tests, two mutation-confirmed.

9. **Add wet-bulb temperature as a second heat metric, shown as a 31-35 C band.** (2.4)
   **BUILT 31 December 2026.** The premise held and the cost estimate held: it is a function of
   the two bands the heat index already pulls, so it rides the SAME `computePixels` call -
   measured 3 bands 0.7 s, 6 bands 1.3 s, one round trip either way - and reuses the measured
   144 h afternoon-peak rule through a `heat_fn` parameter rather than a second transcription.
   It carries **no level**: the 31 and 35 are two published limits that disagree (Vecellio et al.
   2022 measured, Sherwood & Huber 2010 theoretical), and picking an end would invent a threshold.

   **One thing this item got wrong, and it is the part that matters most for Pakistan.** The band
   is drawn from HUMID-condition studies. The same measurement puts the limit *lower* in dry heat,
   roughly 25-28 C, because at a given wet bulb dry air means a far higher air temperature and a
   far heavier radiant load. So a 31-35 band read on its own **under-warns in Sindh and
   Balochistan** - the hottest and driest districts in the country. That sentence is now on the
   card itself, not in a tooltip. Stull (2011) is also fitted only to 50 C of air temperature,
   which Pakistan exceeds, so in the worst heat the value is an extrapolation; also published.

   *Verified:* transcription checked against an independent bisection on the psychrometer equation
   over 1,728 points (worst +2.09 C, at -14 C and 17% RH - the cold-dry corner the paper excludes
   itself); Earth Engine and Python agreed to 0.0000 C at five Pakistani points on a live run;
   `Tw <= T` held on all 4,307 cells. 35 tests, two of them mutation-confirmed (a second Earth
   Engine call, and a level sneaking in via `frame_record`).

10. **Adopt OPERA DSWx-S1 for observed flood extent.** (3.6)
    **BUILT 31 December 2026.** The dataset premise held - `OPERA/DSWX/L3_V1/S1` carried 5,331
    images over Pakistan in two months, the newest a day old. Two other premises did not.

    - *"The previously identified GEE gap" overstates it.* `flood_sar.build_sar_flood_extent`
      already derives Sentinel-1 flood extent by UN-SPIDER change detection. It is event-driven
      and per-catchment, needs a before/after pair, and exists as ground truth for validating the
      flood model - so it cannot answer "where is water this week", which is the actual gap.
    - *The obvious baseline fails.* Water is not flooding, so something must define normal. JRC
      Global Surface Water, which this project already uses, ends its record in 2021 while this
      sensor starts in 2024: **367 km2 of dry-December water sat where JRC says water has NEVER**
      **occurred**, and monsoon September 2025 beat dry December by only **15%**. Grading each
      cell against the SENSOR'S OWN record instead gave **6x** at a 30% threshold and **16x** at
      10%. Third independent arrival at the same conclusion, after the fire-danger lane and item
      8: a national constant is the wrong instrument for a country this varied.

    *Also measured:* a reprojected 1.1 km raster of this cost **122.6 s for one 2x2 degree box**
    (~2 hours nationally), while summing per district cost **1.3 s per district** and scale=100 m
    returns the identical area to native 30 m. So it is a number per district, never a map layer:
    **163 districts in 145 s**, built on a schedule by `build_flood_observed` and only read by a
    board build. Nationally **4,072 km2** unusually wet across 80 districts in September 2025
    against **573 km2** in dry December, and the September ranking is the Indus and Sutlej
    corridor - Bahawalpur, Rajanpur, Vehari, Multan, Okara, Pakpattan, Khairpur, Sukkur,
    Muzaffargarh - which is where the flooding was.

    *It sets NO level,* and the caveat this item asked for is one of three reasons why: the
    3 ha / 200 m floor means it cannot see urban pluvial flooding; the 6-12 day revisit means a
    district not observed reads like a dry one, so the area actually observed is published beside
    the water area; and the baseline starts in August 2024, so it has never seen 2022. A 10 km2
    noise floor keeps it quiet below the signal. 45 tests.

11. **WMO SDS-WAS dust optical depth to 72 h.** (2.6)
    **AUDITED 31 December 2026 and NOT ADOPTED. The premise is false.** "The dust lane is
    district-level with no grid" is true. "SDS-WAS is the cheapest path to a real gridded
    forecast" is not - it is the most expensive one.

    - **The board already has a gridded dust forecast.** Earth Engine's copy of CAMS carries
      `dust_aerosol_optical_depth_at_550nm` at ~44 km, 3-hourly to 120 h, on the stack every other
      gridded hazard already uses, and it is ALREADY a sidebar map layer with a time slider
      (`ews_layers.CAMS["dust"]`). SDS-WAS would be a new external integration delivering 72 h
      where NCOP publishes 120.
    - **Measured reach, which the published horizon overstates:** the newest CAMS run in Earth
      Engine was 2026-12-29 12Z, about **50 hours old**, so the dust layer served **three frames -
      today and two days**. The layer degrades honestly rather than passing old runs off as
      forecasts. But the grid's effective forward reach is ~72 h - precisely what SDS-WAS was
      wanted for, already in hand.
    - **The grid must NOT join the lane's ladder, and the reason is a unit.** Optical depth is a
      whole-COLUMN measure; the lane grades a SURFACE concentration. Dust carried high over a
      district raises the first without the second, so one ladder would let a plume passing
      overhead read as a dust storm on the ground. Earth Engine's CAMS copy has no surface dust
      concentration band at all, so the grid cannot replace the lane either - and the lane reaches
      **seven days against the grid's three**.

    *Nothing was built, and that is the deliverable* - the same shape as item 7's verdict on the
    10% area rule. The reasons are in `board_method`'s dust row, pinned by tests that fail if the
    claim is softened or if the grid ever outreaches the lane.

12. **Couple the fog and air-pollution lanes.** (2.5) **BUILT 31 December 2026.**

    The premise was half wrong. NCOP does not treat them as independent out of oversight: it
    separates them **deliberately** (`hazard_fog.NOT_FOG_WORDS` sets smoke, haze and dust aside
    so smog is not counted as fog and double-ranked against the air hazard), and the fog method
    row *already admitted* the interaction - FSI "has never been refitted for the Indo-Gangetic
    plain, where fog is thickened by crop-residue and vehicle smoke no meteorological index can
    see". What was missing was the cross-lane READING, not the knowledge. The separation stays.

    The mechanism is **duration, not formation** - pollution does not cause fog, the 94% dawn
    humidity gate decides that. WRF-Chem over the central and eastern IGP (Dec 2017): fog began
    1-2 h earlier and cleared later with aerosol-radiation interaction and aqueous-phase
    chemistry (Atmos. Chem. Phys. 24:6635, 2024); positive aerosol/fog-duration links hourly and
    monthly over the whole plain (Geophys. Res. Lett. 2025, doi:10.1029/2024GL114095).

    So the fog card prints the air lane's reading beside the level and says what to do about it
    (expect it to clear LATER; set road and airport timings accordingly). **The level is not
    adjusted** - the evidence is Indo-Gangetic rather than Pakistani, and one model case shows a
    mechanism, not a magnitude. Implemented as a POST-PASS over the finished entry list, not a
    lookup inside the fog lane: the task list runs the air lane first today, but a coupling
    resting on that order would go *silently* blank the day it is reordered.

    *Verified:* 16 tests, two mutation-confirmed - nudging the fog level in polluted air fails,
    and moving the pass before the lane loop fails. It fetches nothing; both readings exist.

### Tier 3 - worth doing, bigger or more uncertain

13. **Urban pluvial flood lane driven by impervious surface.** (2.6)
    **AUDITED 31 December 2026 and NOT BUILT. Four premises fail, and one measurement nearly
    produced a false finding of its own.** Reproduce with `python manage.py measure_urban_runoff
    --runs 24 --start 2026-06-15 --end 2026-09-05`; constants in `board_urban_runoff.py`.

    - **Not a gap.** The capability exists in three places already: surface runoff is a laddered
      national board field (`RUNOFF`, bounds 5/10/25/50 mm) with its own method row, map layer and
      outlook mapping; `flood_suscept` already weights urban land cover 4 of 5 for flood proneness;
      and `flood_discharge` already implements SCS-CN with TR-55 urban residential CN=85 - scoped
      to the Lai Nullah, with "Karachi Urban" among its six pilot catchments.
    - **The model has not treated cities as bare soil since 2024.** The IFS gained an **urban tile
      in Cy49r1, autumn 2024**, before any forecast NCOP reads. The real caveat is resolution: the
      scheme is recommended at 9 km or finer and NCOP reads IFS at ~28 km.
    - **The first result was a confound.** Runoff per mm appeared to FALL with built-up share
      (**-0.314**) - physically backwards. It was terrain: slope correlates **+0.657**, and on flat
      districts the built-up correlation is **+0.005** over 339 district-days. The command now
      prints slope before land use and warns when the two disagree.
    - **No under-representation to correct.** In the only band where imperviousness separates
      (25-50 mm), IFS runoff per mm **rises** 0.070 -> 0.153 -> **0.241** with built-up share,
      against **0.258** from TR-55 at urban CN=85 - within 7%, on n = 2, 6 and 2.
    - **The binding limit is district size.** One cell is ~671 km2; **13 of 163 districts are
      smaller than one cell**. Central Karachi (53 km2, 48.8% built up) draws on **exactly one**,
      averaging the city with the sea. South and West Karachi one each, Korangi two, East Karachi
      three. And **all seven Karachi districts had zero forecast days over 10 mm** in 24 monsoon
      runs - a lane on this field would have read Normal there all season.
    - **Drainage density (raised as an objection, and answered by existing code).**
      `flood_ahp.drainage_density` is an implemented, terrain-conditioned factor fed by a **live
      OSM `waterway` query**, so there is no stale layer to refresh - and NCOP has already measured
      it at **AUC 0.49 at Guddu**, a coin toss, with no factor inverted. For cities the controlling
      variable is **drain capacity**, which nobody publishes: the Auditor-General of Pakistan
      (2021) records encroachment on named Karachi nullahs from **5% (Mehran Highway) to 75%
      (Soldier Bazaar)**, a fifteen-fold spread, plus a 1960s system laid without self-cleaning
      gradient and ~340 MGD of untreated waste entering the storm drains. OSM draws a choked drain
      and a clear one as the same line.

    **REOPENABLE on a stated condition, because this sample cannot settle the case that matters.**
    Imperviousness barely separates below ~25 mm (SCS-CN initial abstraction: at 14 mm even CN=85
    gives 0.036). The wettest district-day in the sample was **35.4 mm**, none above 40 mm, against
    Karachi-Faisal's record one-day **~231 mm** (PMD). Revisit at **>=30 district-days above 50 mm,
    >=10 of them in districts over 5% built up**. Even then resolution does not change: a wetter
    sample could justify a better runoff *figure*, never a district-level urban pluvial *level*.

14. **InSAR line-of-sight velocity as a road-lane conditioning layer.** (2.3)
    **AUDITED 31 December 2026 and NOT BUILDABLE - refused on availability, not on merit.**
    Constants in `board_insar.py`. The literature is sound and `landslide_model` already registers
    the Hunza-Nagar / KKH corridor as a pilot citing exactly this work (Ali et al. 2023
    doi:10.1038/s41598-023-30009-z; Khan et al. 2023 doi:10.1038/s41598-023-34030-0; Rehman et al.
    2021 doi:10.3390/rs13204129). The data is the problem:

    - **No free operational displacement product covers Pakistan.** EGMS is Europe. **OPERA DISP-S1
      is North America only - its footprint stops at Panama**, which stings because it is otherwise
      exactly the product wanted, at 30 m, and NCOP already reads OPERA DSWx-S1 for observed water.
    - **Nothing is reachable from Earth Engine.** 11 candidate ids probed, all absent, with 3
      controls passing so the absence is real. `COPERNICUS/S1_SLC` is also absent - Earth Engine
      serves only S1 GRD, which has **already discarded the interferometric phase**.
    - **COMET LiCSAR does cover the Karakoram** but distributes interferograms, not velocity.
    - **Producing it in-house** means PS/SBAS time-series inversion over SLC scenes - ISCE/MintPy
      work on hardware this project is explicitly built around not having.
    - Even if obtained it is a **static** attribute: which slopes creep, never which fails this week.
    - Observed Pakistani ranges recorded as a **reference line, never a trigger** (same standing as
      the normalised lake-depth GLOF figure): **0-364 mm/yr** along the KKH, **-114 to +20 mm/yr**
      line-of-sight in the Hunza Valley.

    **Reopen if** OPERA DISP-S1 or an equivalent extends to South Asia - re-probe with the controls.

14b. **Open LiDAR / DEM sweep (asked 31 December 2026, in scope of item 14).** Probed empirically.
    - **GEDI is reachable and covers Pakistan** (L2A, L2B, L4A in Earth Engine; the mission reaches
      51.6 deg N/S). But it **samples along tracks** rather than mapping, so it is a **canopy and
      fuel-load input for the fire lane**, not a terrain surface. ICESat-2 is absent from GEE.
    - **The real finding is the DEM NCOP already depends on.** NCOP reads `USGS/SRTMGL1_003`, a
      SURFACE model including canopy and rooftops. Measured at 90 m over four boxes:
      *in the mountains all three DEMs agree* (Karakoram: SRTM 32.14 deg, COP30 32.82, FABDEM
      32.80) so the landslide/avalanche/snow lanes should be **left alone**; *on flat ground they
      do not* - **Lahore: SRTM 2.14 deg against FABDEM 0.22**, nearly ten times, and Sukkur 1.61
      against 0.60.
    - **It already bit us.** The item-13 audit used SRTM slope to classify flat districts. Redone on
      Copernicus GLO-30 the residual built-up correlation moved **+0.001 -> +0.069**. Still weak,
      but ~70x and positive. The published figure is now the COP30 one.
    - **FABDEM buys nothing here** - identical to COP30 (+0.069, n=286) - and is **CC BY-NC-SA 4.0,
      non-commercial with ShareAlike**, a licence decision for NDMA, not an engineering one.
      (Hawker et al. 2022, Environ. Res. Lett.: forested MAE 5.15 m -> 2.88 m, urban 1.61 -> 1.12.)
    - **Recommendation: a TARGETED change, not a swap.** Read Copernicus GLO-30 where the ground is
      flat (slope controls, HAND, plains flood susceptibility); keep SRTM in the mountains until a
      measurement says otherwise. Both are openly licensed and both are already in Earth Engine, so
      the cost is a line of code per call site plus revalidation of whatever depends on it.

15. **AIFS as an additional consensus member.** (3.6) Explicitly *not* a replacement for IFS - an
    independent comparison found raw IFS ENS superior at all horizons.

    **BUILT for rain only, 1 January 2027.** Not in Earth Engine; read from ECMWF open data
    (`aifs_open_data.py`, ~3 MB and 13 s per run, needs `eccodes`). Scored before wiring, on AIFS v2,
    leads 1/3/5, the board's own grid and area rule:

    | Share of IFS rain levels that verified | AIFS agreed | AIFS quiet |
    |---|---|---|
    | 24 monsoon runs, GPM IMERG | 65% | 30% |
    | same, ERA5-Land (AIFS is trained on ERA5) | 70% | 25% |
    | 26 runs Oct-Dec 2026, ERA5-Land | 84% | 20% |
    | GFS in the same role, monsoon, GPM IMERG | 48% | 47% |

    - Holds in every quarter of IFS rain amount, at each lead, and after conditioning on GFS.
    - Applied at half strength: +19% / -18% on confidence. Never a level, never one of the two
      models that can add a level (Advisory with IFS silent happened 6 times in 50 runs).
    - **Refused for cold**: 98% of IFS cold levels already verify, and AIFS has no true daily minimum.
    - **Impossible for wind and thunderstorms**: no gusts, no CAPE.
    - Side finding: against IMERG, GFS agreement says nothing about whether an IFS rain level verifies.

16. **A measured WorldPop / GHS-POP A/B on the 44 GFD events.** (2.1) The products allocate people
    differently; NCOP's census anchoring already addresses the failure mode the Croatia study
    names. Measure before considering any change.

    **MEASURED 1 January 2027: keep WorldPop.** Both census-scaled, 250 m, 44 GFD events.

    - People on ground flooded at least once: WorldPop 10.5 M, GHS-POP 9.3 M (-12%). Over all events -17%.
    - Ranking is unaffected (rank r 0.99, 18 of the top 20 shared); headcounts are not (22 of 88
      districts differ by more than 25%).
    - District shares against the 2017 census, 121 matched districts: median error 1.6% against 8.2%;
      WorldPop nearer in 98. Its largest misses are districts split since 2017 (Killa Abdullah/Chaman,
      Lasbela/Hub), which is the boundary and not the product.
    - **The limit of this test:** the GFD holds no exposed-population count, so neither product can be
      called accurate at flood-plain scale; and WorldPop probably ingests the same census, so the
      district test favours it. With district totals equalised, GHS-POP is still 8% lower.
    - GHS-POP does not repair Gilgit-Baltistan: both read 1.14 M raw, against 1.49 M in 2017.
    - **Follow-up:** `flood_atlas.py` still uses GHS-POP, so the Flood Watch and the board can quote
      different people for one district. Move it to WorldPop at its next rebuild, which needs .35 up.

### What I recommend against

- **Replacing IFS with AIFS.** The independent evidence contradicts the producer's claim (3.6).
- **Switching the drought index.** The Balochistan literature disagrees with itself; disclosing
  which index produced a level is worth more than changing it (2.6).
- **Switching precipitation reference product on the strength of one study.** Three studies give
  three different winners, scale- and basin-dependent (3.6).
- **Adopting the 0.60 normalized lake-depth GLOF threshold as an operational trigger.** It is a
  preprint built on 50 events (2.2). Carry it as a reference line, not a trigger.
- **Claiming NCOP's impact thresholds are validated.** DesInventar Pakistan stops at 2014 (3.6);
  there is no district-level loss series to validate against. Say so.

## 5. The API today, measured

Six endpoints exist, all under `/api/decision-board/`:

| Endpoint | Caching, as measured | Notes |
|---|---|---|
| `/api/decision-board/` | `ETag: "db-<generated_at>"`, `Cache-Control: private, no-cache` | 202 + `Retry-After: 10` while building |
| `/api/decision-board/progress/` | `no-store` | deliberately uncached |
| `/api/decision-board/tehsils/` | ETag keyed to module version, `private, max-age=86400` | static |
| `/api/decision-board/meteogram/` | `private, max-age=1800` | `no-store` on failure |
| `/api/decision-board/hourly/` | ETag on run + step + values flag, `private, max-age=900` | |
| `/api/decision-board/susceptibility/` | `private, max-age=1800` | |

What is already right, and should be kept:

- **ETags are keyed to build identity**, not to time. `"db-<generated_at>"` is exactly the correct
  validator - a client revalidates and gets a bodiless 304 when nothing changed.
- **Conditional requests work**, including on the heaviest resource.
- **GZip middleware is enabled**, and the payload diet precedent (276 kB -> 92 kB by dropping
  unread values) shows payload discipline is already part of the culture.
- **CORS is already permissive** (`CORS_ALLOW_ALL_ORIGINS`, default true, env-overridable).

What blocks integration by other platforms, each measured rather than assumed:

1. **Every cache header is `private`.** That is correct for a session-coupled dashboard and wrong
   for a shared API: `private` forbids any shared cache or CDN from storing the response, so every
   consumer pays full origin cost. A 1.2 MB board document fetched by twenty partner systems is
   twenty full builds' worth of transfer that a `public` directive would have served once.
2. **No authentication and no rate limit on these endpoints.** `REST_FRAMEWORK`
   `DEFAULT_THROTTLE_RATES` defines limits for the assistant, translation and flood-model
   endpoints - but **the board views are plain `django.views.View`, not DRF `APIView`**, so DRF
   throttling does not apply to any of them. There are 21 DRF classes in `views.py`; none of them
   is the board. An unauthenticated, unthrottled 1.2 MB endpoint whose cold build costs 66.6 s is
   a denial-of-service surface.
3. **No version in the path.** Any breaking change breaks every consumer simultaneously.
4. **No machine-readable description.** No OpenAPI document, so no generated clients, no contract
   tests, no discoverability.
5. **No CAP output.** See 3.1 - this becomes a conformance gap on 1 January 2027.
6. **No stable identifiers.** Districts are addressed by name string. Names are not stable keys:
   NCOP has already had to maintain a name index and a geometric assignment for tehsils.
7. **No bulk or archive access.** A consumer wanting yesterday's board, or a year of levels for
   one district, has no route to it. The saved daily documents are 2,123-byte summaries only.
8. **No field selection.** A consumer needing one district's rain level downloads all 163
   districts across 21 hazards.

## 6. Target design

### 6.1 Principles

- **Additive evolution, one major version.** Version in the path (`/api/v1/`), and then change the
  API by adding, not replacing. URI-path versioning is the common choice for public APIs and
  caches cleanly.
- **The board is the source of truth; the API is a projection of it.** No endpoint recomputes
  anything. This preserves the existing property that a request never triggers a build.
- **Standards where they exist, plain JSON where they do not.** CAP for alerts, OGC API - Features
  for geometry, OGC API - EDR for point-and-time queries, STAC for raster snapshots, OpenAPI 3.1
  to describe all of it. EDR was built by the UK Met Office and the US NWS precisely for
  retrieving small subsets from large environmental collections
  (docs.ogc.org/is/19-086r6/19-086r6.html), which is this exact problem.
- **Honesty travels with the data.** Every response carries the provenance, staleness and
  caveat fields the board already computes. An integrator who gets a level without its basis will
  present it as fact.

### 6.2 Resource model

```
/api/v1/
  /meta                     capabilities, versions, build identity, hazard taxonomy, ladder
  /districts                163 districts: stable id, name, province, centroid, area
  /districts/{id}           one district, all hazards, all days
  /districts/{id}/hazards/{hazard}
  /tehsils                  578 tehsils, static exposure only (no forecast - stated in payload)
  /hazards                  the 21 hazards: id, label, source readiness, horizon, method anchor
  /levels                   the ladder itself, colours, and the AREA_SHARE rule as data
  /board                    the full current document (what /api/decision-board/ serves today)
  /board/{date}             an archived board document
  /outlook                  the impact-first narrative, region- and window-filtered
  /susceptibility/{hazard}/{district}   road and ground lanes, both networks
  /hourly/{window}          24 / 48 / 72 h lanes, 3-hourly
  /meteogram/{district}     multi-centre series
  /accuracy                 measured skill: POD, FAR, lead time, Brier skill, per hazard
  /method/{hazard}          the basis-and-gap disclosure, as structured data
  /alerts                   CAP 1.2 feed (Atom), plus /alerts/{id} for a single alert
  /snapshots                STAC catalogue of rendered map frames
```

### 6.3 Conformance targets

| Concern | Standard | Why this one |
|---|---|---|
| Alerts | OASIS CAP 1.2, Atom feed, WMO RAA registration | Required by WMO EWS-TR from 1 Jan 2027 |
| Geometry | OGC API - Features Part 1 | District and tehsil boundaries, GeoJSON-native |
| Point/time queries | OGC API - EDR | Built for exactly this; NWS runs a public endpoint |
| Raster frames | STAC - an OGC Community Standard since Oct 2025 | NCOP already renders dated PNG frames |
| Description | OpenAPI 3.1 | Generated clients, contract tests, discoverability |
| Tiles | PMTiles | One file on object storage replaces a tile server |

**A deliberate scoping decision:** full OGC API - Features and EDR conformance is a large surface.
The plan below implements the *query grammar* of EDR (`position`, `area`, `datetime`, `parameter-
name`) on the NCOP resources where it pays - district and hazard time series - and does not claim
conformance until a validator passes. Claiming conformance that is not tested would be worse than
plain JSON honestly labelled.

### 6.4 Caching, the single biggest performance lever

Change the shared resources from `private` to `public`, keep the build-identity ETag, and let a
reverse proxy absorb the fan-out:

```
Cache-Control: public, max-age=60, stale-while-revalidate=600
ETag: "db-<generated_at>"
Vary: Accept-Encoding
```

`max-age=60` with `stale-while-revalidate` means a burst of partner requests collapses to one
origin fetch per minute while never serving anything a client cannot date from its ETag. The
board changes only when rebuilt, so `max-age` is bounded by build cadence, not guessed.

Static resources (`/tehsils`, `/levels`, `/hazards`) get long `max-age` with version-stamped
URLs - a new version is a new URL, so no purge is needed.

**Compression:** GZip is already on. Brotli at high levels gives roughly 20-30% over mid levels
but costs notably more CPU on both ends (arxiv.org/pdf/2610.25755). For a 1.2 MB JSON document
served to a handful of partners, Brotli at a *middle* level is the right trade; the high levels
are not worth the CPU on a shared VM.

### 6.5 Authentication and rate limiting

- **Anonymous read stays** for the public subset (`/meta`, `/levels`, `/hazards`, `/districts`).
  Warnings are a public good and the EW4All framing supports open access.
- **API key in a header** for the heavy and detailed resources. OpenAPI 3.1 describes API-key
  schemes natively; `api.data.gov` is the public-sector precedent, with a 1,000 req/hour default
  and `X-RateLimit-*` headers.
- **OAuth 2.0 later, if NDMA needs per-agency scopes.** GOV.UK guidance prefers OAuth 2.0 over
  plain keys and advises against API keys without HTTPS - which matters, because NCOP runs on an
  HTTP intranet today. **On that network a key is an identifier, not a secret**, and the plan
  should say so rather than implying the key provides confidentiality.
- **The throttle must be implemented where it actually applies.** Because the board views are
  plain `View`s, either move them to DRF `APIView` or add throttling middleware. Writing a DRF
  throttle rate for a plain `View` would silently do nothing - which is the current state.

### 6.6 Payload economy

Three mechanisms, in order of return:

1. **Sparse by default, dense on request.** The hourly lane already proved this: values were 67%
   of the payload and unread, and dropping them took 276 kB to 92 kB. Apply the same default to
   every collection - identifiers and levels by default, geometry and series only when asked.
2. **Field selection** via a `fields` parameter, following the STAC Fields-extension pattern,
   which Copernicus measured as reducing both response size and response time.
3. **Only index what is searched.** The STAC best-practice warning against bloated indices applies
   directly: do not make every hazard attribute filterable, only the ones consumers filter on.

A worked figure: a consumer wanting rain levels for Punjab's districts today should be able to
retrieve well under 10 kB, against the 1.2 MB full document - a ~99% reduction that costs nothing
but a query parameter.

## 7. Phased API build

Each phase is independently shippable and leaves the existing dashboard endpoints untouched. The
current six endpoints keep working throughout and are retired only when nothing calls them.

### Phase 1 - Conformance and safety (the deadline work)

1. `/api/v1/` namespace, with the existing six handlers re-exposed unchanged beneath it. No
   behaviour change; this only buys the ability to evolve.
2. **CAP 1.2 output** at `/api/v1/alerts`, as an Atom feed of alerts derived from board levels at
   Warning and Severe. Register the feed with the WMO Register of Alerting Authorities through
   Pakistan's WMO Permanent Representative.
   *Why first:* EWS-TR force date is 1 January 2027 (3.1).
   *Honest scoping:* CAP output does not make NCOP an alerting authority - that is NDMA's and
   PMD's legal standing, not a software property. The API emits CAP so that NDMA *can* be the
   authority; the registration decision is NDMA's.
3. **Throttling that actually applies** - move the board views to DRF `APIView` or add middleware
   (6.5). Pair with an API key for the heavy resources.
4. **`/api/v1/meta`** publishing build identity, hazard taxonomy, the ladder, and the
   `AREA_SHARE` rule as data, so a consumer can interpret a level without reading the source.

*Measurable exit:* a CAP validator accepts the feed; a load test confirms the throttle fires; the
board endpoint still returns 304 on a matching ETag.

### Phase 2 - Make it cheap to consume

5. **Switch shared resources to `public` caching** with `stale-while-revalidate` (6.4).
   *Measurable exit:* a burst of N partner requests produces one origin build, measured.
6. **Stable district and tehsil identifiers**, with name kept as a label and the existing name
   index exposed as an alias map so current consumers do not break.
7. **Sparse-by-default collections and a `fields` parameter** (6.6).
   *Measurable exit:* the Punjab-rain-today query returns under 10 kB.
8. **OpenAPI 3.1 document** at `/api/v1/openapi.json`, generated from the code rather than
   hand-written, with a contract test asserting it matches the routes. NCOP's assistant work
   already established that tool schemas derived from views beat hand-maintained ones.

### Phase 3 - Standards surface

9. **OGC API - Features** for district and tehsil geometry, served from PMTiles on disk rather
   than from the boundary servers - NCOP has already measured that district boundaries are static
   and has a three-tier fallback for them, so this removes a live dependency rather than adding
   one.
10. **EDR query grammar** (`position`, `area`, `datetime`, `parameter-name`) over district hazard
    series. Validate before claiming conformance (6.3).
11. **STAC catalogue** of the rendered snapshot frames NCOP already produces and prunes.
    *Note:* the snapshot prune is by run and the `_SNAP_VARIANTS` rule already bites - a STAC
    catalogue must be generated from the live directory, never cached independently, or it will
    advertise frames the prune has removed.

### Phase 4 - Archive and bulk

12. **`/board/{date}`** served from a real archive. Today's saved documents are 2,123-byte
    summaries, so this needs the full document retained - at 1.2 MB a day that is ~440 MB a year,
    which given the repo is already 1.22 GiB packed should live on disk under the existing
    gitignore discipline, not in git.
13. **Per-district level history** - the series an evaluator needs, and the one that would let
    NDMA calibrate thresholds if post-2014 loss data ever becomes available (3.6).

## 8. Risks, and the honest limits of this plan

- **The 1 January 2027 date is two days away.** Phase 1 cannot be complete by then. The realistic
  position to take to NDMA is that CAP emission is scoped and prioritised, not that NCOP is
  conformant. Claiming otherwise would be the kind of unvalidated conformance claim Section 6.3
  warns against.
- **An HTTP intranet undercuts API-key confidentiality** (6.5). This is stated rather than
  engineered around, because the fix is TLS and that is an infrastructure decision, not a code
  one. `check --deploy` already reports the five HTTPS warnings this implies.
- **`public` caching changes a security property.** Today every board response is `private`;
  making it shareable means anything in the payload is shareable. Before Phase 2, the payload
  needs an audit for anything district-identifying that should not sit in a shared cache. I have
  not done that audit.
- **The literature is thinner than it looks in several places.** No Pakistani Punjab fog trend
  study; no Pakistani Karakoram rainfall threshold; no recent Lahore source-apportionment and no
  Lahore-specific health burden; no formal evaluation of Pakistani trigger-threshold performance;
  no PDMA study quantifying warning reach. Where this document cites an analogue, it says so, and
  those gaps are themselves findings worth reporting to NDMA.
- **Several cited items are preprints or producer-run evaluations** - the GLOF 0.60 threshold, the
  AIFS skill claims, the GHSL self-evaluation, the CERES food-security system. Each is labelled.
- **Nothing here is implemented.** This is a plan. The measured figures in Sections 1 and 5 are
  real and reproducible; everything in Sections 4 and 7 is proposed work with a named test.

## 9. Sources

Grouped by theme. Items marked *(preprint)*, *(producer)*, *(abstract)* or *(grey)* are not
peer-reviewed primary literature and are weighted accordingly in the text above. Items reviewed
but not load-bearing on any recommendation are listed for completeness.

### 9.1 Pakistan floods, exposure and flood data

1. Otto et al., "Climate change increased extreme monsoon rainfall...", *Environ. Res.: Climate* - iopscience.iop.org/article/10.1088/2752-5295/acbfd5
2. Hong et al., "Causes of 2022 Pakistan flooding and its linkage with China and Europe heatwaves", 2023 - climateattribution.org/resources/causes-of-2022-pakistan-flooding-and-its-linkage-with-china-and-europe-heatwaves/
3. World Weather Attribution, Pakistan floods rapid analysis, Sept 2022 *(grey)* - imperial.ac.uk/news/239974/climate-change-likely-increased-heavy-rain/
4. "2022 Flood Impact in Pakistan: Remote Sensing Assessment of Agricultural and Urban Damage" - arxiv.org/pdf/2410.07126
5. "Impact of 2022 flood on socio-economic and health status...", *PMC11543238* - ncbi.nlm.nih.gov/pmc/articles/PMC11543238/
6. Comparative assessment of 2010 and 2022 KP floods (Jaccard / Noy-lifeyears) - elmi.hbku.edu.qa/en/publications/comparative-assessment-of-human-and-sectoral-impacts-of-the-2010-/
7. Cotterill et al., EGU24-3960, attribution plus inundation modelling *(abstract)* - meetingorganizer.copernicus.org/EGU24/EGU24-3960.html
8. "Understanding flood dynamics in the Indus River Basin: Lessons from the 2022 Pakistan deluge" - researchgate.net/publication/390746493
9. "Global population datasets overestimate flood exposure in Sweden", *Sci. Rep.* 2024 - nature.com/articles/s41598-024-71330-5
10. "Geospatial Analysis of Urban Population Model Discrepancies... Croatia", *Geographies* - doi.org/10.3390/geographies6020043
11. GHSL R2023A quality evaluation *(producer)* - digitalearth-isde.org/uploadfile/2024/1112/20241112015132926.pdf
12. "A comparative assessment of global building and settlement datasets" *(preprint)* - arxiv.org/pdf/2609.28154
13. Sirko et al., "Continental-scale building detection from high-resolution satellite imagery" - arxiv.org/pdf/1712.05839
14. "High-resolution Population Maps Derived from Sentinel-1 and Sentinel-2" - arxiv.org/pdf/2311.14006
15. "Population-Climate Exposure at Kilometre-Scale Resolution: Nigeria" *(preprint)* - arxiv.org/pdf/2612.15499

### 9.2 GLOF and the cryosphere

16. Ashraf et al., "Inventory and GLOF Susceptibility of Glacial Lakes in Hunza River Basin", *Remote Sensing* 13(9):1794 - doi.org/10.3390/rs13091794
17. "Anticipating the Hazard of Glacial Lake Outburst Floods in Karakoram" *(preprint)* - egusphere.copernicus.org/preprints/2024/egusphere-2024-565/egusphere-2024-565-ATC1.pdf
18. "Glacial lake expansion and outburst flood threat along the China-Pakistan Economic Corridor: Hunza Basin 1990-2021", *J. Mt. Sci.* - doi.org/10.1007/s11629-025-0294-9
19. "Multi-index remote sensing and GIS-based assessment of Shisper Glacier surge dynamics", *Environ. Monit. Assess.* - doi.org/10.1007/s10661-026-15552-2
20. "Glacier Change and GLOF Hazards in the Indus Basin Under 21st-Century Climate Scenarios", *Remote Sensing* 19(1):119 - mdpi.com/2072-4292/19/1/119
21. Borith and Passu lakes flood risk, *Proc. Pakistan Acad. Sci.* - paspk.org/wp-content/uploads/2025/08/5.-ES-865.pdf
22. "Pakistan Must Prepare for Melting Glaciers and Climate Disaster", Foreign Policy, 1 Dec 2026 *(grey)* - foreignpolicy.com/2026/12/01/pakistan-glacier-flood-disaster-risk-climate-change-himalayas/
23. ICIMOD HKH Snow Update Report 2025 *(producer)* - researchgate.net/publication/391495384
24. "Snow cover variability and trend over the HKH region using MODIS and SRTM", *Ann. Geophys.* 40:67 - angeo.copernicus.org/articles/40/67/2022/
25. "Revealing four decades of snow cover dynamics in the Hindu Kush Himalaya", *PMC9352756* - ncbi.nlm.nih.gov/pmc/articles/PMC9352756/
26. "Mapping seasonal glacier melt across the HKH with time series SAR" - researchgate.net/publication/354888181
27. Muhuri et al., snow mapping with RADARSAT-2 polarized fraction, Manali-Dhundi
28. "Prevailing climatic trends and runoff response from Hindukush-Karakoram-Himalaya, upper Indus basin" - arxiv.org/pdf/1503.06708
29. "Comparative Analysis on Snowmelt-Driven Streamflow Forecasting Using Machine Learning" - arxiv.org/pdf/2404.13327
30. ICIMOD, Snow-Cover Mapping and Monitoring in the Hindu Kush-Himalayas *(producer)* - lib.icimod.org/records/t0vzv-bar77

### 9.3 Landslides

31. "SBAS-InSAR based validated landslide susceptibility mapping along the KKH: Gilgit-Baltistan", *Sci. Rep.* - nature.com/articles/s41598-023-30009-z
32. "PS-InSAR-Based Validated Landslide Susceptibility Mapping along Karakorum Highway", *Remote Sensing* - doi.org/10.3390/rs13204129
33. "Landslide detection and inventory updating using time-series InSAR along the KKH", *PMC10170121* - pmc.ncbi.nlm.nih.gov/articles/PMC10170121/
34. "Integrated Machine Learning Approaches for Landslide Susceptibility Mapping Along the Pakistan-China KKH", *Land* 14(1):172 - doi.org/10.3390/land14010172
35. "Landslide Susceptibility and Runout Modelling Along the KKH Using PS-InSAR and Hybrid CNN-LSTM-XGBoost" - journal-rml.com/4/1/55
36. "Landslide Susceptibility Mapping Using Machine Learning Algorithm Validated by PS-InSAR", *Sensors* 22(9):3119 - mdpi.com/1424-8220/22/9/3119
37. "Geological Hazards along the Karakoram Highway: ... Risk Mitigation" - researchgate.net/publication/415922224
38. "Landslide susceptibility mapping by using a geographic information system", *NHESS* 19:999-1022 - nhess.copernicus.org/articles/19/999/2019/nhess-19-999-2019.pdf

### 9.4 Heat, fog, dust, air quality

39. Al Jazeera, Karachi 2015 heatwave toll 1,233, 27 June 2015 *(grey)* - aljazeera.com/news/2015/6/27/pakistan-heatwave-death-toll-climbs-past-1200
40. Saeed et al., EGU26 session ITS4.19/CL0.10, physiological impact attribution, Karachi *(abstract)* - meetingorganizer.copernicus.org/EGU26/session/57704
41. "A Burning Emergency: Extreme Heat and the Right to Health in Pakistan" *(grey)* - climatechange.issuelab.org/resources/44222/44222.pdf
42. Washington Post, Pakistan extreme heat health impacts *(grey)* - washingtonpost.com/climate-environment/interactive/2023/pakistan-extreme-heat-health-impacts-death/
43. Grist, the wet-bulb threshold the human body cannot survive *(grey)* - grist.org/climate/the-temperature-threshold-the-human-body-cant-survive/
44. "Return levels of temperature extremes in southern Pakistan" - researchgate.net/publication/322014205
45. "Climatic trends in fog occurrence over the Indo-Gangetic plains" - researchgate.net/publication/336200186
46. Arun et al., "Particulate Pollution Increases Fog Duration Over the Indo-Gangetic Plain", *GRL* 2025 - doi.org/10.1029/2024GL114095
47. "Observed fog characteristics over Amritsar, northwest India (2017-2025)" - sciencedirect.com/science/article/abs/pii/S3050475926006238
48. "Visibility challenges: characterizing fog events in the Indo-Gangetic plain for enhanced aviation operations" - doi.org/10.1007/s00703-025-01115-6
49. "Winter haze amplification by aerosol hygroscopic growth over eastern IGP", *Commun. Earth Environ.* - nature.com/articles/s43247-024-01792-y
50. "Fog persistence and dissipation over the Eastern Gangetic Plains ... Dec 2025" - doi.org/10.1007/s44288-026-00684-2
51. Saraf & Bora, "Winter fog over the Indo-Gangetic Plains: mapping and modelling" - semanticscholar.org/paper/938e4ca3ff18d0168859e9df4f571eb91b00aeac
52. "Spatial and Temporal Variability of Fog Over the Indo-Gangetic Plains, India" - academia.edu/89151017
53. "Atmospheric Dynamics ... Intense Frontal Dust Storm over the Sistan Basin in Winter 2019", *Geosciences* 9(10):453 - doi.org/10.3390/geosciences9100453
54. "Changes in aerosol optical properties due to dust storms in the Middle East and Southwest Asia", *RSE* - researchstudio.at/wp-content/uploads/2020/05/Alam-K.-Trautmann-T.-Blaschke-T.-Subhan-F.-2014.pdf
55. "On the relationship between air pollution indices and risk level of dust-related diseases and associated hospitalization" - sciencedirect.com/science/article/abs/pii/S1875963725000138
56. "Using Hybrid Deep Learning Models to Predict Dust Storm Pathways", *Climate* 13(1):16 - mdpi.com/2225-1154/13/1/16
57. WMO Airborne Dust Bulletin No. 1 / SDS-WAS *(producer)* - asdf-bj.net/publish/cms/view/30b307119b3f486db2e81499f19d8c5e.html
58. "Characteristics and optical properties of atmospheric aerosols based on long-term AERONET investigations in an urban environment of Pakistan", *PMC11014990* - ncbi.nlm.nih.gov/pmc/articles/PMC11014990/
59. "A Case Study of Dust Storm Events in Pakistan Using Normalized Dust Detection Index" - researchgate.net/publication/372486246
60. "Particulate matter (PM2.5) concentration and source apportionment in Lahore", *J. Braz. Chem. Soc.* - scielo.br/j/jbchs/a/pnMdfL5JWpDGPgXHG5Gkc5k/
61. "Source Apportionment of the Atmospheric Aerosol in Lahore, Pakistan" - researchgate.net/publication/226886622
62. "Chemical and source characterization of PM2.5 in summertime in severely polluted Lahore" - researchgate.net/publication/336815859
63. "Characteristics, sources, and exposure risk of the carbonaceous species of PM2.5 in Lahore" *(preprint)* - researchsquare.com/article/rs-2335442/v1
64. WWF, Situational Analysis of Air Quality in Lahore *(grey)* - wwfasia.awsassets.panda.org/downloads/situational-analysis-of-air-quality-of-lahore_1_1.pdf

### 9.5 Earthquake, cyclone, drought, urban flood

65. "Probabilistic seismic hazard assessment of Peshawar District, Pakistan", *J. Earth Syst. Sci.* - doi.org/10.1007/s12040-018-1028-y
66. "Probabilistic Seismic Hazard Analysis of Hazara Kashmir Syntaxes and its Surrounding" - researchgate.net/publication/357857230
67. EEFIT, The Kashmir, Pakistan Earthquake of 8 October 2005 field report *(grey)* - ueaeprints.uea.ac.uk/id/eprint/25475/1/
68. "Observations of damage due to the Kashmir earthquake ... and study of current seismic provisions for buildings in Pakistan" - researchgate.net/publication/225697467
69. 14WCEE paper on BCP macrozonation and PGA - iitk.ac.in/nicee/wcee/article/14_01-1310.PDF
70. "Application of BCP-2007 and UBC-97 in seismic vulnerability assessment of gravity designed RC buildings in Pakistan" - journal.hep.com.cn/fsce/EN/1159608997550547094
71. ISSMGE geotechnical note on low bedrock PGA inconsistency - issmge.org/uploads/publications/59/67/6.3.SHABY.pdf
72. Rao et al., "Storm surge modelling for the Bay of Bengal and Arabian Sea" - web.iitd.ac.in/~adrao/publications/2009(7).pdf
73. "Complex Extreme Sea Levels Prediction Analysis: Karachi Coast Case Study", *Entropy* 22(5):549 - doi.org/10.3390/e22050549
74. "The Impact of Sea Level Rise on Pakistan's Coastal Zones in a Climate Change Scenario" - researchgate.net/publication/266838504
75. "Sea Level Rise: A Preliminary Evaluation of Sindh Coast" - researchgate.net/publication/333419491
76. "Forecasting of Drought: A Case Study of Water-Stressed Region of Pakistan", *Atmosphere* 12(10):1248 - doi.org/10.3390/atmos12101248
77. "Spatio-temporal drought assessment and comparison of drought indices ... Pakistan", *J. Water Clim. Change* - doi.org/10.2166/wcc.2023.602
78. "Exploring the Evolution of Drought Characteristics in Balochistan", *Appl. Sci.* 10(3):913 - doi.org/10.3390/app10030913
79. "Regional characterization of meteorological and agricultural drought in Baluchistan", *PMC11332948* - pmc.ncbi.nlm.nih.gov/articles/PMC11332948/
80. "Estimation of regional meteorological aridity and drought characteristics in Baluchistan", *PMC10688865* - ncbi.nlm.nih.gov/pmc/articles/PMC10688865/
81. "Spatio-temporal analysis of climate-driven drought dynamics in Pakistan using geo-spatial and machine learning approaches", *Nat. Hazards* - doi.org/10.1007/s11069-026-08039-3
82. "Quantifying pluvial flood simulation in ungauged urban area: 2022 Karachi", *J. Hydrol.* - sciencedirect.com/science/article/abs/pii/S0022169425002434
83. "Geo-spatial assessment of pluvial floods in city district Lahore", *Environ. Monit. Assess.* - doi.org/10.1007/s10661-023-12291-6
84. "Drainage Network Generation for Urban Pluvial Flooding Using GANs and GIS Data", *Sustainability* 17(10):4380 - mdpi.com/2071-1050/17/10/4380
85. "Impact of urbanization on basin hydrology: Malir Basin, Karachi" - researchgate.net/publication/333654989
86. "Mapping impervious surface area increase and urban pluvial flooding using SNAP" - researchgate.net/publication/375895208
87. "Rainfall-driven machine learning models for accurate flood inundation mapping in Karachi" - academia.edu/104784901
88. "A Novel GIS-SWMM-ABM Approach for Flood Risk Assessment in Data-Scarce Urban Drainage Systems" - ouci.dntb.gov.ua/en/works/4rGY6zGl/

### 9.6 Decision support, warnings, verification, calibration

89. WMO-No. 1150, *Guidelines on Multi-hazard Impact-based Forecast and Warning Services* - etrp.wmo.int/pluginfile.php/16270/mod_resource/content/0/wmo_1150_en.pdf
90. WMO-1381-2025, *Early Warnings for All in Focus* (EWS-TR adoption, in force 1 Jan 2027) - meetings.wmo.int/cg-ext-2025/PublishingImages/SitePages/EW4All%20in%20Focus/WMO-1381-2025_en.pdf
91. WMO Bulletin 74(2) 2025, "Leveraging the Common Alerting Protocol and Cell Broadcast Technology" - wmo.int/resources/wmo-bulletin/wmo-bulletin-vol-74-2-2025/
92. WMO-No. 1109, *Guidelines for Implementation of Common Alerting Protocol* - etrp.wmo.int/pluginfile.php/17980/mod_resource/content/1/wmo_1109_en.pdf
93. WMO, "The Common Alerting Protocol, Milestones of Early Warnings for All" - wmo.int/media/magazine-article/common-alerting-protocol-milestones-of-early-warnings-all
94. WMO-No. 49 Vol I, *Technical Regulations* - cryo.met.no/sites/cryo/files/IceService_docs/WMO_49-I-2019_Technical_regulations_Duties.pdf
95. "Towards evaluation of impact-based warnings", *Adv. Sci. Res.* 22:87-95 (2025) - doi.org/10.5194/asr-22-87-2025
96. Pontman et al., "Assessing the value of impact-based forecasting and early action for floods" *(working paper)* - papers.ssrn.com/sol3/papers.cfm?abstract_id=6966611
97. "Evaluation and statistical correction of area-based heat index forecasts that drive a heatwave warning service" *(preprint)* - arxiv.org/pdf/2407.10434
98. "Warnings based on risk matrices: a coherent framework with consistent evaluation" *(preprint)* - arxiv.org/pdf/2502.08891
99. "A scoring framework for tiered warnings and multicategorical forecasts based on fixed risk measures" *(preprint)* - arxiv.org/pdf/2108.12814
100. "Reflecting on a Decade of Formalized Tornado Emergencies" *(preprint)* - arxiv.org/pdf/2510.25011
101. "A User-Focused Approach to Evaluating Probabilistic and Categorical Forecasts" *(preprint)* - arxiv.org/pdf/2311.18258
102. WWRP/WGNE Joint Working Group, Forecast Verification FAQ - jwgfvr.github.io/forecastverification/
103. ECMWF, Verification of probability forecasts, 3rd Int. Verification Methods Workshop - ecmwf.int/sites/default/files/elibrary/2007/15489-verification-probability-forecasts.pdf
104. Sharpe, "How well do Met Office post-processed site-specific probabilistic forecasts predict relative-extreme events?", *Met. Apps* - rmets.onlinelibrary.wiley.com/doi/full/10.1002/met.1665
105. "Parametric Postprocessing of Dual-Resolution Precipitation Forecasts", *Weather and Forecasting* 38(8) - journals.ametsoc.org/view/journals/wefo/38/8/WAF-D-23-0003.1.xml (preprint: arxiv.org/pdf/2212.12504)
106. "Novel multivariate quantile mapping methods for ensemble post-processing of medium-range forecasts" - sciencedirect.com/science/article/pii/S2212094721000086
107. "Calibrated Ensemble Forecasts Using Quantile Regression Forests and Ensemble Model Output Statistics", *MWR* 144(6) - journals.ametsoc.org/mwr/article/144/6/2375/70559/
108. "Calibration of ECMWF Seasonal Ensemble Precipitation Reforecasts in Java", *Weather and Forecasting* 36(4) - journals.ametsoc.org/view/journals/wefo/36/4/WAF-D-20-0124.1.pdf
109. "Comparison of multivariate post-processing methods using global ECMWF ensemble forecasts" - arxiv.org/html/2206.10237.pdf
110. "A GeoAI-Driven and Decision-Oriented Methodology for Multi-Hazard Early Warning System Development", *IJDRS* - doi.org/10.1007/s13753-026-00715-z
111. India MHEW-DSS, Press Information Bureau *(grey)* - pib.gov.in/PressReleasePage.aspx?PRID=2248147
112. MHEWC, AI and machine-learning-enabled automated EWS architecture *(grey)* - mhewc.org/ai-machine-learning-enabled-automated-ews-architecture/
113. UNDRR, Implementing early warning systems report *(grey)* - preventionweb.net/files/24259_implementingearlywarningsystems1108.pdf
114. "A Secure Multi-Layer Edge-Based Sensor Architecture for Building-Level Disaster Monitoring and Decision Support", *PMC13417406* - pmc.ncbi.nlm.nih.gov/articles/PMC13417406/
115. "AI-based Approach in Early Warning Systems: ... Nordic Countries" *(preprint)* - arxiv.org/pdf/2506.18926

### 9.7 Uncertainty visualization

116. Toet et al., "Graphical uncertainty representations for ensemble predictions" (2019) - stefvanbuuren.name/pdf/toet-2019-1.pdf
117. "Public Understanding of Visual Representations of Uncertainty in Temperature Forecasts" - dspace.library.uu.nl/server/api/core/bitstreams/d3a9d6c9-2d27-42e0-bb47-93134e095091/content
118. "Effects of ensemble and summary displays on interpretations of geospatial uncertainty data", *PMC5626802* - ncbi.nlm.nih.gov/pmc/articles/PMC5626802/
119. "More Forecasts, More (Decision) Problems: How Uncertainty Representations for Multiple Forecasts Impact Decision-Making" (2025) - mucollective.northwestern.edu/files/2025_possibilistic_uncertainty.pdf
120. Miller et al., "Visualizing Uncertainty in Dispersion Forecasting", *Risk Analysis* (2026) - onlinelibrary.wiley.com/doi/10.1111/risa.70383
121. "The Noisy Work of Uncertainty Visualisation Research: A Review" *(preprint)* - arxiv.org/pdf/2411.10482
122. "The Impact of Uncertainty Visualization on Trust in Thematic Maps" *(preprint)* - arxiv.org/pdf/2602.00248
123. "Communicating Uncertainty and Risk in Air Quality Maps" *(preprint)* - arxiv.org/pdf/2012.11109

### 9.8 Data sources and models

124. "Multiscale Ground Validation of Satellite and Reanalysis Precipitation Products over Diverse Climatic and Topographic Conditions", *Remote Sensing* 14(18):4680 - doi.org/10.3390/rs14184680
125. "Assessing the potential and hydrological usefulness of the CHIRPS precipitation dataset over a complex topography in Pakistan", *Hydrol. Sci. J.* - tandfonline.com/doi/full/10.1080/02626667.2021.1957476
126. "Validation of CHIRPS satellite-based precipitation dataset over Pakistan" - researchgate.net/publication/348555964
127. "Evaluation of Satellite Precipitation Products for Estimation of Floods in Data-Scarce Environment", *Adv. Meteorol.* - doi.org/10.1155/2023/1685720
128. "Performance assessment of multiple precipitation and temperature products for hydro-climatic applications over Pakistan" - researchgate.net/publication/372836311
129. "Evaluation of NASA POWER Reanalysis Products to Estimate Daily Weather Variables in a Hot Summer Mediterranean Climate", *Agronomy* 11(6):1207 - doi.org/10.3390/agronomy11061207
130. "Assessing the suitability of NASA agro-climatology archive to predict daily meteorological variables and reference evapotranspiration in Sicily", *Agric. For. Meteorol.* - sciencedirect.com/science/article/abs/pii/S0168192317301880
131. "Assessment of agroclimatology NASA POWER reanalysis datasets ... over Egypt", *Adv. Space Res.* - sciencedirect.com/science/article/abs/pii/S0273117719302133
132. "Validating NASA POWER meteorological data for applied climatology and agricultural modeling" - researchgate.net/publication/414217929
133. "Validation and bias correction of satellite and reanalysis solar radiation products for tropical agriculture", *Solar Energy* - sciencedirect.com/science/article/abs/pii/S0038092X26006730
134. "Assessing Climate Reanalysis Products in Tropical Lowlands: Colombian Oil Palm Regions" - researchgate.net/publication/392887727
135. Harrigan et al., "Daily ensemble river discharge reforecasts and real-time forecasts from the operational Global Flood Awareness System", *HESS* 27:1 (2023) - hess.copernicus.org/articles/27/1/2023/
136. Copernicus EWDS, GloFAS reforecast dataset documentation *(producer)* - ewds.climate.copernicus.eu/datasets/cems-glofas-reforecast
137. "Assessing the riverine flood forecast skill of GloFAS and Google Flood Hub with impact data and discharge observations ... Mali" - researchgate.net/publication/399555458
138. Nearing et al., "Global prediction of extreme floods in ungauged watersheds", *Nature* 627:559-563 (2024)
139. Earth Engine Data Catalog, OPERA DSWx-S1 V1 *(producer)* - developers.google.com/earth-engine/datasets/catalog/OPERA_DSWX_L3_V1_S1
140. "Extending Dynamic World Surface Water Mapping to Sentinel-1 with AlphaEarth Embeddings" *(preprint)* - arxiv.org/pdf/2610.06704
141. NASA Earthdata, "OPERA: Mapping Flood Waters in the Face of the Storm" *(producer)* - earthdata.nasa.gov/learn/data-in-action/opera-mapping-flood-waters-face-storm
142. "DeepSAR Flood Mapper: global flood mapping on Google Earth Engine ... with Sentinel-1 SAR and HAND" - tandfonline.com/doi/full/10.1080/15481603.2025.2612306
143. "Global Flood Mapper v2: Open-Access Flood Mapping" *(preprint)* - eartharxiv.org/repository/object/14183/download/24845/
144. ECMWF, "ECMWF's AI forecasts become operational" (25 Feb 2025) *(producer)* - ecmwf.int/en/about/media-centre/news/2025/ecmwfs-ai-forecasts-become-operational
145. "AIFS 1.1.0: An update to ECMWF's machine-learned weather forecast model" *(preprint)* - arxiv.org/html/2509.18994v1
146. ECMWF Newsletter 187, "Implementation of AIFS v2" *(producer)* - ecmwf.int/en/newsletter/187/news/implementation-aifs-v2
147. "AI and physics-based weather forecasting: A comparative study" *(preprint)* - arxiv.org/abs/2606.02508
148. "Hybrid weather prediction using spectral nudging toward machine-learning forecasts" *(preprint)* - arxiv.org/pdf/2604.22522
149. Bates, Horritt & Fewtrell, *J. Hydrology* 387:33-45 (2010); de Almeida et al., *WRR* 48:W05528 (2012) - the local-inertial scheme NCOP implements

### 9.9 Anticipatory action, loss data, last mile, food security

150. "Anticipatory action in the 2025 Pakistan floods: Multi-agency activations, early warning, cash assistance", *IJDSCR* (2026) - preventionweb.net/sites/default/files/2026-09/IJDSCR202610034.pdf
151. NDMA, *Anticipatory Action Strategy 2026-2030* (Oct 2026) *(producer)*
152. NDMA, *Anticipatory Action in Disaster Management: A Comprehensive Guide* (2024) *(producer)*
153. IFRC, Pakistan Riverine Flood Early Action Protocol *(producer)*
154. OCHA, Anticipatory Action Framework Bangladesh Monsoon Floods *(producer)* - anticipation-hub.org/Documents/Manuals_and_Guidelines/Anticipatory_Action_Framework_Bangladesh_Monsoon_Floods_OCHA.pdf
155. WFP, Forecast-based Financing: Anticipatory actions for food security *(producer)* - anticipation-hub.org/Documents/Manuals_and_Guidelines/WFP-FbF_Anticipatory_actions_for_food_security.pdf
156. OCHA Centre for Humanitarian Data, "Anticipatory action in Bangladesh before peak monsoon flooding" *(grey)* - centre.humdata.org/anticipatory-action-in-bangladesh-before-peak-monsoon-flooding/
157. JBA, "Flood impact forecasting and innovative financing for anticipatory action in Pakistan" *(grey)* - jbagr.com/insights/flood-impact-forecasting-and-innovative-financing-for-anticipatory-action-in-pakistan/
158. "Anticipatory Cash Transfers in Climate Disaster Response" *(working paper)* - static1.squarespace.com/static/61542ee0a87a394f7bc17b3a/t/616ad24fdbfca62188f8e614/1634390614711/
159. UNDRR, DesInventar Sendai 10.1.2 User Manual *(producer)* - desinventar.net/documentation/DISendai_DataManagement_2019-2.pdf
160. DesInventar Pakistan country profile, 1980-2014 *(producer)* - desinventar.net/DesInventar/profiletab.jsp?countrycode=pak
161. "Comparison of Global Databases for Disaster Loss and Damage Data", *JDR* 13(6):1007 (2018) - fujipress.co.jp/jdr/dr/dsstr001300061007/
162. UNDRR, What is the Sendai Framework for Disaster Risk Reduction *(producer)* - undrr.org/implementing-sendai-framework/what-sendai-framework
163. World Bank, "Preparing Better for Monsoons: Lessons from the 2025 Flash Floods in Pakistan" *(grey)* - worldbank.org/en/news/feature/2026/09/03/preparing-better-for-monsoons-lessons-from-the-2025-flash-floods-in-pakistan
164. UNESCO, "Beyond Forecasting: Strengthening Pakistan's Flood Early Warning System" *(grey)* - unesco.org/en/articles/beyond-forecasting-strengthening-pakistans-flood-early-warning-system-local-action
165. NDMA, Pakistan National Disaster Management Plan 2026-2030 *(producer)* - ndma.gov.pk/storage/publications/October2026/6abf543d3c284.pdf
166. NDMA, Post Monsoon Review 2025 *(producer)* - ndma.gov.pk/storage/publications/December2025/NUgyCMG8uMfYsFhVMXka.pdf
167. NDMA, National Monsoon Contingency Plan 2022 *(producer)* - ndma.gov.pk/public/storage/plans/July2024/obcmiDq1hDdodDRWYUQd.pdf
168. NDMA Centre of Excellence, Research Compendium Sept 2026 *(producer)* - library.ndma.gov.pk/storage/uploads/doc-files/Individual_Research_Papers__Research_CompendiumSeptember2026.pdf
169. Frontiers in Communication, PDMA Madadgar app case study - frontiersin.org/journals/communication/articles/10.3389/fcomm.2025.1593319/full
170. IPC, Pakistan Acute Food Insecurity Oct-Dec 2026 and projection Jan-Jun 2027 *(producer)* - ipcinfo.org/ipc-country-analysis/details-map/en/c/1165501
171. FAO-WFP, Hunger Hotspots early warnings on acute food insecurity *(producer)* - openknowledge.fao.org/server/api/core/bitstreams/65e8ea3a-dad1-4b9e-9eec-bde51e2f18a3/content
172. "CERES: A Probabilistic Early Warning System for Acute Food Insecurity" *(preprint)* - arxiv.org/pdf/2603.09425
173. "Predicting acute food crises and discovering actionable drivers with causal machine learning" *(preprint)* - arxiv.org/pdf/2611.34629
174. "Forecasting trends in food security with real time data" *(preprint)* - arxiv.org/pdf/2312.00626
175. NDMA, MHVRA atlas series, District Multan, Punjab (2018, ISBN 978-969-7672-00-8, with WFP) *(producer)*

### 9.10 API, standards and performance

176. OGC, *OGC API - Environmental Data Retrieval Standard* 19-086r6 - docs.ogc.org/is/19-086r6/19-086r6.html
177. OGC, *OGC API - EDR Sprint Engineering Report* 20-032 - docs.ogc.org/per/20-032.pdf
178. OGC, *Climate and Disaster Resilience Pilot 2024 Report* 24-043r1 - docs.ogc.org/per/24-043r1.html
179. NOAA MDL Virtual Lab, OGC API-EDR *(producer)* - vlab.noaa.gov/web/mdl/ogc-api-edr
180. Met Office, OGC EDR API Overview (2021) *(producer)* - events.ecmwf.int/event/211/contributions/1863/attachments/977/1716/Cloud-WS_Little.pdf
181. OGC, *SpatioTemporal Asset Catalog (STAC) API Community Standard* 25-005 - docs.ogc.org/cs/25-005/25-005.html
182. OGC, *SpatioTemporal Asset Catalog (STAC) Community Standard* 25-004 - docs.ogc.org/cs/25-004/25-004.html
183. radiantearth/stac-spec, best-practices.md - github.com/radiantearth/stac-spec/blob/master/best-practices.md
184. Copernicus Data Space, "Exploring CDSE STAC catalogue" *(producer)* - dataspace.copernicus.eu/news/2025-4-15-exploring-cdse-stac-catalogue-powerful-metadata-discovery-and-abstraction-tool
185. OpenAPI Initiative, *OpenAPI Specification v3.1.0* - spec.openapis.org/oas/v3.1.0
186. OpenAPI Initiative, Describing API Security - learn.openapis.org/specification/security.html
187. GOV.UK, API technical and data standards *(producer)* - gov.uk/guidance/gds-api-technical-and-data-standards
188. India MeitY, *Implementation Guidelines for Open API Policy for e-Governance* *(producer)* - egovstandards.gov.in/sites/default/files/2021-07/
189. "Does Tile Granularity Matter? An Empirical Study of Vector Tile Compression for Map Rendering with MapLibre Tiles" *(preprint)* - arxiv.org/pdf/2610.25755
190. "COMTiles: a case study of a cloud optimized tile archive format", *ISPRS Archives* XLVIII-4/W7-2023:231 - isprs-archives.copernicus.org/articles/XLVIII-4-W7-2023/231/2023/
191. Li et al., "Bringing Geospatial Data Closer to Mobile Users: A Caching Approach Based on Vector Tiles", *Mobile Information Systems* (2018) - onlinelibrary.wiley.com/doi/10.1155/2018/5186495
192. Kaltenberger, "Hydro Warnings in CAP / Meteoalarm", EFAS Annual Meeting 2022 *(producer)* - european-flood.emergency.copernicus.eu/sites/default/files/AM/AM2022/5-1_EFAS-Annual-Meeting-2022_Kaltenberger_Hydro-Warnings-and-CAP,Meteoalarm.pdf
193. OASIS, Common Alerting Protocol overview - en.wikipedia.org/wiki/Common_Alerting_Protocol (specification: docs.oasis-open.org)
194. WMO, Common Alerting Protocol programme page *(producer)* - wmo.int/activities/common-alerting-protocol-cap
195. WMO, CAP-101 Introducing the Common Alerting Protocol *(producer)* - etrp.wmo.int/pluginfile.php/16462/mod_resource/content/0/CAP-101-Notes.pdf
