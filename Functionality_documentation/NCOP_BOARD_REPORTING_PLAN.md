# NCOP Decision Board — Reporting Plan

**Status: BUILT, 15 December 2026 — Track 1, for all three products.** The products shipped are
not the three sketched in §1 of this plan; they are the three NDMA formats that were actually
asked for and prototyped first:

| Shipped | This plan's name | Where |
|---|---|---|
| **Advisory** — the NDMA weather-advisory letter, every hazard | closest to C | `frontend/src/modules/board-reports.js` |
| **Weekly weather report** — the NEOC Weekly Weather Watch, meteorological parameters only | closest to B | same |
| **Alert report** — the NDMA DEW one-pager, one hazard, one region | A | same |

All three are on the board's header in a **Reports** group beside *Brief*; print-to-PDF, or
Shift for Word. Documented on `/docs/` under *Three reports the board writes*. Track 2
(server-side ReportLab, scheduled delivery) remains unbuilt and unrequested — §4 still stands.

One board change was needed and made: `doc.districts[].area_km2`, counted on the board's own
raster with each cell weighted by cos(latitude), so "isolated / scattered / widespread" can be
measured as area rather than by counting districts. It validates within 0.3% of the published
provincial figures. §8's rule held otherwise — no new data source, no second copy of the hazard
logic.

The decisions in §6 are still NDMA's and are still unanswered; the products print the gaps on
the page rather than filling them. §6.1 (the ladder mapping) — the sheets print NCOP's own ladder
word and say whose ladder it is. §6.2 (the DEW reference) — left blank, as this plan insisted.
§6.3 (Urdu) — bilingual headings on the alert sheet, English body. §6.4 (who may issue) — a
DRAFT watermark that does not print away.

Two lanes have **no impact or action wording** in `board_outlook.copy`: `coastal` (rough seas)
and `intrusion` (seawater in the delta). Their alert sheets print a marked blank. That is a
content gap in the board, not in the reports, and filling it is drafting work for someone who
can ground it.

---

*Original plan below, drafted before any of this was built.*

**Drafted** 14 December 2026, against the NDMA/NEOC landslide alert sheets for Gilgit-Baltistan
and Khyber Pakhtunkhwa dated 02-12-26 (valid 3–6 December 2026).

---

## 1. What this has to produce

Three products, in rising order of length:

| # | Product | Who reads it | Length | Trigger |
|---|---|---|---|---|
| A | **Hazard alert one-pager** | NEOC / PDMA duty officer, press, public | 1 page | One hazard, one region, one validity window |
| B | **Provincial / national situation bulletin** | PDMA operations room, NDMA morning brief | 2–4 pages | Daily, or on demand |
| C | **Detailed forecast report** | Technical staff, post-event review | 8–20 pages | On demand, per district or per hazard |

Product A is the one modelled on the NDMA sheets supplied. B and C extend what the board
already exports.

---

## 2. What already exists (verified, not assumed)

This matters because it changes the size of the job from "build a reporting system" to "add
three templates to one that works".

**Client side** — `frontend/src/modules/`
- `ecmwf-report-export.js` (721 lines) — the shared engine. A4 `@page` CSS for both portrait
  and landscape, `printHtml()` (opens a window and calls `print()`, so the user saves as PDF),
  `wordMhtml()` (a real `.doc` with images inlined), `download()` for CSV, and `withSize()`
  for embedded map images.
- `decision-board-brief.js` (147 lines) — the board's daily brief. **Already has** a top-districts
  table, an embedded map image captured from the live Mapbox canvas, a *By province* level-count
  table, the alert inbox and a sources table. PDF, Word and CSV all work today.
- `district-hazard-report.js` (549 lines) — per-district hazard report.
- `ecmwf-plain.js` (220 lines) — the plain-language ECMWF report.

**Server side** — `project/ncop_internal/`
- `district_reports._base_map(box, title, subtitle)` — a PIL canvas with a title band, shaded
  relief, and district / province / national borders, at any bounding box.
- `district_reports.snapshot_png(key, index)` — a full map of one forecast frame: relief, the
  hazard raster, boundaries, **roads coloured by their rated level**, cities, passes, title,
  legend with units, scale bar and north arrow. Served at
  `GET /api/district-reports/<key>/snapshot/<index>.png`, cached to disk.
- `district_reports.extra_map_png(key, name)` and `area_map_png(key, name)` — per-district maps.
  Served at `GET /api/district-reports/<key>/map/<name>.png`.
- `board_outlook.py` — every sentence a warning needs, already composed server-side and already
  carrying **impact** and **action** as first-class fields.
- `board_provinces.py` — the provincial roll-up (new, live).
- `board_susceptibility.py` + `osm_road_points.py` — which road stretches a hazard lands on.

**Not present:** any server-side PDF library. `reportlab`, `weasyprint`, `fpdf`, `pypdf` and
`matplotlib` are all absent. `PIL` is present and is what the map renderers already use.

---

## 3. The NDMA sheet, field by field

Read off the supplied alert sheets. The right-hand column is where NCOP already holds the
answer — **this is the whole argument for building A on the board rather than beside it.**

| NDMA DEW field | NCOP source today | Ready? |
|---|---|---|
| Title — *LANDSLIDE ALERT of GB (3rd to 6th December 2026)* | `HAZARDS[h]` + province name + first/last day of the run of levels | ✅ |
| **Alert Level** pill (High) | `LADDER` level, worst district in the region | ⚠️ needs a ladder mapping — see §6.1 |
| **Reported** / **Updated** | `doc.generated_at`; per-source `as_of` | ✅ |
| **Early Warning** — *In accordance with DEW 4* | **nothing** — NDMA's own early-warning numbering | ❌ see §6.2 |
| **Category** — Landslide | hazard code | ✅ |
| **Description** — districts, corridors, severity | `board_outlook` `where` + `v`; road corridors from `board_susceptibility` | ✅ |
| **Impact** | `board_outlook` `impact` (keyed by level) | ✅ |
| **Action** — numbered 1–4 | `board_outlook` `action_by_level` | ✅ |
| **Location** map | `snapshot_png` / `_base_map` | ✅ |
| Hazard map with legend + districts + roads + RD points | `snapshot_png` already draws all four | ✅ |
| Inset circles on focus districts (*Shangla*, *Batagram*, *Kohistan Upper*) | `_base_map(box=…)` at a district bbox — a second render | 🔨 small |
| **Areas / Road sections at Risk** table (*N-35/KKH: Besham–Khwazakhela*) | `road_impacts` names the road and the RD range; `osm_road_levels` covers the 47 districts with no national road | ✅ |
| Urdu headings | **nothing** | ❌ see §6.3 |

Nine of thirteen rows are already answerable. Two are small build work. **Two are decisions
NDMA must make, not NCOP** — and both are in §6.

---

## 4. How to render the PDF

Five routes were considered. The constraint that decides it: NCOP runs on Windows in
development and in Docker in production, and adding native system libraries to both is a real
cost that must buy something.

| Option | New dependency | Server-side? | Reuses the HTML templates | Verdict |
|---|---|---|---|---|
| **Browser print-to-PDF** (what `printHtml` does now) | none | no — needs a human click | yes, entirely | **Track 1** |
| **ReportLab** | `reportlab` (pure Python, no native libs) | yes | no — programmatic layout | **Track 2** |
| WeasyPrint | Pango + Cairo + GDK-PixBuf native libs | yes | yes | rejected: native deps on Windows |
| Headless Chromium (Playwright) | a ~150 MB browser download | yes | yes, pixel-identical | rejected: weight, unless B must be scheduled |
| fpdf2 | `fpdf2` (pure Python) | yes | no | viable, but thinner than ReportLab for tables |

### Recommendation: two tracks, and start with Track 1

**Track 1 — no new dependency, delivers all three products.** Add the three templates to the
existing export engine. The user clicks *Export*, picks a format, and the browser saves the
PDF. This is how the board's brief already works, and it inherits the A4 CSS, the map
embedding, and the Word and CSV exports for free. **Do this first, for A, B and C.**

**Track 2 — server-side, only if bulletins must be produced without a human.** If NDMA wants a
06:00 bulletin emailed or pushed to the app every morning, a human click is not acceptable and
Track 1 cannot do it. Then add `reportlab` behind one new module, `board_report.py`, driven by
*the same dictionary* the Track-1 templates consume — so the two can never drift in content,
only in layout. **Do not start Track 2 until someone asks for scheduled delivery.** It is the
only part of this plan that costs a dependency, and it buys exactly one thing.

---

## 5. Phasing

Each phase is independently shippable and independently useful.

### Phase 1 — The one-pager (Product A) · Track 1
New: `frontend/src/modules/board-alert-sheet.js`, plus a server endpoint for the inset map.
- Operator picks a hazard, a region (province, division or a set of districts) and a day range.
- Composed from `board_outlook` records already in the board document — **no new fetch**.
- Layout follows the NDMA sheet: title, three-chip header (level / reported / updated), map
  with legend and the road-sections table, then Description → Impact → Action → Location.
- Map: `snapshot_png` for the hazard frame; up to three insets from `_base_map(box=district bbox)`.
- **Risk:** low. Everything is composition.
- **New data needed:** none.

### Phase 2 — Provincial and national bulletin (Product B) · Track 1
Extend `decision-board-brief.js` to consume the new `doc.provinces` block, replacing its
level-count table with the real roll-up: worst district and who lives there, the lead hazard and
its people, the first Warning day, and the per-hazard table. Add the national headline sentence
(`board_provinces.headline`) as the opening line.
- **Risk:** low. The block is already in the board document and already tested.
- **New data needed:** none.

### Phase 3 — Detailed forecast report (Product C) · Track 1
A per-district or per-hazard technical report: the 15-day series charts with the hollow
past-horizon bars, the second-model agreement, the measured run-to-run reproducibility table,
the exposure breakdown, the road and ground susceptibility slices, and the full source list with
each source's age and confidence. Reuses `district-hazard-report.js` as its base.
- **Risk:** medium — it is long, and every number must carry its unit and its basis.
- **New data needed:** none.

### Phase 4 — Scheduled delivery (Track 2) — only on request
`board_report.py` + `reportlab`, a management command, and a cron entry. Same data, server-side.

---

## 6. Decisions NCOP cannot make on its own

These are the reason this is a plan and not a pull request.

### 6.1 The ladder mapping
NDMA's sheets use **High / Medium / Low**. NCOP's board uses **0–4: Normal, Watch, Advisory,
Warning, Severe** — and that ladder is already flagged throughout NCOP as *an NCOP proposal that
NDMA has not approved*. Publishing a sheet that says "Alert Level: High" means asserting a
mapping between the two. The obvious guess (Severe+Warning → High, Advisory → Medium, Watch →
Low) is a guess. **This must be agreed with NDMA before any sheet is issued externally.** Until
then, Product A should print NCOP's own ladder word and say whose ladder it is.

### 6.2 The "DEW" reference
Every supplied sheet carries *Early Warning: In accordance with DEW 4*. That is NDMA's own
Disaster Early Warning numbering. NCOP has no equivalent and **must not invent one** — a
fabricated reference number on a warning is worse than a missing one. Either NDMA supplies the
number per alert, or the field is omitted.

### 6.3 Urdu
The NDMA sheets are bilingual: every heading appears as *Description / تفصیل*, *Impact / اثرات*,
*Action / عملی اقدامات*, *Location / مقام*. Two separable questions:
- **Headings** — a fixed set of about ten strings. Translate once, by hand, have NDMA check them,
  store them as constants. Safe, cheap, and should be done.
- **Body text** — the Description, Impact and Action paragraphs. NCOP has NLLB available, but
  **machine-translating a public safety warning is not acceptable without human review**, and
  the project's own rule already keeps NLLB out of data jobs. Recommendation: bilingual
  headings, English body, with a clearly marked slot for a human-supplied Urdu body.

### 6.4 Who may issue
A one-pager that looks like an NDMA alert *is* an NDMA alert to whoever receives it. Before
Product A leaves the building there needs to be an answer to: who presses the button, what
distinguishes an NCOP draft from an issued NDMA alert on the page itself, and what the footer
says about provenance. Suggest a visible **DRAFT — NOT AN ISSUED ALERT** watermark until an
issuing authority is agreed.

---

## 7. Standards the templates should follow

- **OASIS Common Alerting Protocol v1.2** — headline / description / instruction, plus `area`,
  `onset`, `expires`, `severity`, `certainty`. The NDMA sheet is already CAP-shaped, and
  `board_outlook` records already carry all five of Mileti & Sorensen's contents. Building
  Product A as a CAP record *rendered* as a page costs nothing extra now and makes machine
  distribution (app, SMS, CAP feed) a rendering choice later rather than a rewrite.
- **WMO-No. 1150**, *Guidelines on Multi-hazard Impact-based Forecast and Warning Services*,
  Part I (2015) and Part II (2021) — say what the weather will **do**, not only what it will be.
- **Sutton (2026)**, *Content Mapping: An Experimental Analysis of Missing Message Content*,
  J. Contingencies and Crisis Management, DOI 10.1111/1468-5973.70213 — **hazard impact** has a
  larger effect on understanding, belief and action than the hazard name or the guidance. Impact
  must get the most room on the page, which is how `board_outlook` already orders it.
- **Mileti & Sorensen**, ORNL-6609 (1990) — SOURCE, HAZARD, LOCATION, TIME, GUIDANCE. All five
  must appear; the NDMA sheet carries all five and so should every product here.
- **WMO-No. 485**, Manual on the GDPFS, Appendix I-4 — the validity window printed on a sheet
  must not exceed the hazard's level horizon. Product A must read
  `doc.horizon.per_hazard[hazard]` and refuse to print a window longer than that.

---

## 8. What this plan deliberately does not do

- **No new data source.** Every field in all three products comes from the board document that
  is already built every ten minutes. If a product needs something the board does not have, that
  is a change to the board, not to the reports.
- **No second copy of the hazard logic.** Reports render; they never decide a level. Same rule
  `board_outlook` and `board_provinces` already follow.
- **No server-side PDF library until Phase 4**, and then exactly one, pure-Python.
- **No automatic external distribution.** Generating a PDF and sending it to the public are
  different decisions, and only the first is in scope here.

---

## 9. Open question to settle before Phase 1

The one that changes the shape of the work: **is Product A an internal decision-support sheet,
or is it meant to be issued publicly in NDMA's name?** Internal means ship it now with NCOP's
own ladder and an English body. External means §6.1, §6.2 and §6.4 all have to be answered
first, by NDMA, and the page needs their branding rather than NCOP's.
