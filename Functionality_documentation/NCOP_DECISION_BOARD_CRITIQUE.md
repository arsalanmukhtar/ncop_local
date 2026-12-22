# Decision Board — critique, 21 December 2026

Written for NCOP engineers and the NDMA duty desk. Every number below was measured on
21 Dec 2026 against the live board document and the live feeds, not estimated. Where
something is a proposal rather than a measurement it says so.

---

## 1. The accuracy finding that matters most: the board's "day" is a UTC day wearing a PKT label

`district_reports._extended_frames` (`district_reports.py:738`) builds the ECMWF daily
aggregates over **whole UTC days** (`district_reports.py:756-757`):

```python
end_h = int(((datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
              + timedelta(days=1)) - run_dt).total_seconds() // 3600)
```

and precipitation is `acc(b) - acc(a)` with `a = s0 + 24 * (day - first.date()).days`.

`decision_board._lead()` then indexes those buckets against **PKT calendar days**:

```python
def _today():
    return datetime.now(PKT).date()
```

Pakistan is UTC+5 with no DST, so a bucket the board calls "Thursday" actually runs
**05:00 Thursday to 05:00 Friday, Pakistan time**. Consequences, in order of how much they
matter:

- **Night-time hazards are attributed to the wrong day.** Cold is the day's *minimum*, and
  the minimum falls around dawn — 05:00–08:00 PKT, i.e. right at the bucket boundary. A frost
  that an operator experiences on Friday morning can be carried in Thursday's bucket.
- **Rain totals split across the boundary.** A storm from 02:00–08:00 PKT is divided between
  two buckets, and because the level is the highest band covering ≥10% of the district, a
  single 60 mm event split 30/30 can read as two Advisories instead of one Warning.
- **Heat is unaffected**, because the heat window is read off 06:00 UTC + 6 h
  (`district_reports.py:786-788`) = 11:00–17:00 PKT, deliberately the afternoon, and sits
  inside one PKT day.
- **The second-opinion models had a related but milder problem, now fixed.** `_gfs_images`
  buckets whole UTC days too (`district_reports.py:1150-1151`, consistent, good), but
  `build_gfs` indexed them from `datetime.now(timezone.utc).date()` while the board indexes
  from `datetime.now(PKT).date()` (`decision_board.py:317-318`), and those two dates differ
  for the five hours each night between 00:00 and 05:00 PKT.

  **An earlier draft of this document claimed that misaligned the comparison. It did not.**
  `board_models.second_opinion` looks GFS frames up by their real ISO date
  (`by_day.get(day, ...)`), not by lead number, so every comparison it made was against the
  correct day. The actual cost was narrower: during those five hours the first GFS frame sat
  on a day the board never asks about — one day of wasted Earth Engine work per quantity —
  and the board's furthest day had no GFS opinion at all.

  **Fixed:** `build_gfs` now indexes from the PKT date, and keeps only the days the run covers
  to the end of the day, so a day is never half-sampled (which would bias a daily minimum low)
  or empty. Measured over 144 times of day x 3 run lengths: PKT today is the first frame at
  **every** hour, and the number of days kept never falls below **7**. Dropping the eighth on
  some nights is safe because `second_opinion` already tolerates a missing date.

**This was researched in full on 21 Dec 2026 — see
[NCOP_UTC_PKT_DAY_SHIFT.md](NCOP_UTC_PKT_DAY_SHIFT.md). Two claims made here first were wrong:**

- A 5-hour shift is **not** arithmetically free — it is **impossible**. IFS publishes steps
  3-hourly to 144 h then 6-hourly, so `24k - 5` (hours 19, 43, 67 …) does not exist. The only
  shift that lands on the grid at every lead is **6 hours**, giving a 23:00–23:00 PKT day and
  cutting the error from 5 hours to 1.
- It does **not** need `district_reports.VERSION` bumped. `VERSION` keys the district boundary
  raster; the ECMWF reports live in an in-memory 30-minute cache reused within a run, with no
  versioned store to migrate. The gitignored-artefact problem and the 2 Jan 2027 exposure clock,
  both cited here as reasons to defer, do not apply to this change.

Measured impact: **32 of 815 district-days change cold band (3.9%)**, worst on day 0 at 12
districts and +1.58 °C. The real blocker is not cost but a 00Z-run edge case that would make
precipitation fail on day 0 of half the runs, and the need to shift GFS in the same change so the
Accuracy tab does not move for a non-weather reason. The research document covers both.

**Recommendation:** fix it as its own change, 6 hours not 5, with GFS shifted in the same
commit, `heat_index_fc` explicitly excluded, and day 0 left on the UTC window until the 00Z edge
case is settled. Verify against PMD station minima — if agreement does not improve, the premise
is wrong. Full plan and verification checklist in
[NCOP_UTC_PKT_DAY_SHIFT.md](NCOP_UTC_PKT_DAY_SHIFT.md).

---

## 2. What the longer windows actually add (and the 15-day button)

Measured on the live document, districts at **Warning or above**:

| Window | Days | Warning+ |
|---|---|---|
| Today | 0 | 108 |
| 24 h (rolling) | 0–1 | 113 |
| 48 h (rolling) | 0–2 | 114 |
| 72 h (rolling) | 0–3 | 115 |
| Next 3 days | 0–2 | 114 |
| Next 7 days | 0–6 | 130 |
| Next 15 days | 0–14 | **130** |

And per hazard, districts at **Watch or above**, which is where the detail lives:

| Hazard | day-less | max day | 24 h | 48 h | 72 h | Today | 3 d | 7 d | 15 d |
|---|---|---|---|---|---|---|---|---|---|
| air | 0/525 | 4 | 160 | 160 | 160 | 159 | 160 | 160 | 160 |
| avalanche | 0/143 | 6 | 19 | 19 | 19 | 19 | 19 | 28 | 28 |
| **cold** | 0/879 | 13 | 64 | 66 | 66 | 61 | 66 | **92** | **123** |
| drought | 0/79 | 0 | 79 | 79 | 79 | 79 | 79 | 79 | 79 |
| fire | 0/304 | 4 | 64 | 72 | 81 | 62 | 72 | 89 | 89 |
| fog | 0/186 | 4 | 99 | 100 | 100 | 81 | 100 | 103 | 103 |
| food | 0/161 | 0 | 161 | 161 | 161 | 161 | 161 | 161 | 161 |
| glof | 0/4 | 0 | 4 | 4 | 4 | 4 | 4 | 4 | 4 |
| landslide | 0/41 | 6 | 6 | 6 | 6 | 6 | 6 | 24 | 24 |
| pmd | 0/712 | 6 | 141 | 141 | 141 | 128 | 141 | 144 | 144 |
| rain | 0/71 | 5 | 16 | 16 | 16 | 16 | 16 | 39 | 39 |
| snow | 0/117 | 6 | 24 | 24 | 24 | 24 | 24 | 28 | 28 |
| wind | 0/85 | 6 | 17 | 17 | 17 | 17 | 17 | 31 | 31 |

Three things follow.

**a. The rolling windows discriminate, and they discriminate differently per hazard.** Fire
climbs 64 → 72 → 81 across 24/48/72 h, fog 99 → 100 → 100, cold 64 → 66 → 66. The triplet is
not cosmetic: a fire lane that grows 27% between tomorrow and three days out is exactly the
kind of thing a duty officer should be able to see without changing to a calendar window.

**b. Beyond day 7, only cold adds anything — and never at Warning.** Cold gains 31 districts
at Watch/Advisory between the 7-day and 15-day windows (92 → 123); every other hazard is
identical, and the Warning+ total does not move at all (130 → 130). Cold is one of only two
lanes whose data reaches that far (max day 13, cap 14). So the 15-day button is not useless,
but it is **a cold-weather button wearing a general label**, and nothing it reveals is ever
more serious than Advisory.

**Recommendation — DONE.** The window now says what it covers. `#winNote()` reads the caps the
server already publishes (`horizon.per_hazard`: rain 9, snow/storm/avalanche/air 6,
cold/heat/fog/fire 14) and names the hazards that **stop** inside the chosen window, grouped by
the day they stop on. No extra request, no extra compute, no new CSS — it reuses the existing
`.db-pnote` style, which is already `flex: 1 1 100%` inside a wrapping row, so it takes its own
line and cannot collide with the controls.

An earlier draft named the hazards that *reach* instead. That was the wrong half: with all 18
picked, 14 reach day 14 and listing those says nothing, while the 4 that stop at day 6 are the
operator's actual problem. Measured on the live document, the 15-day window now reads:

> snow, thunderstorms, snow slides +1 more stop at day 7; heavy rain, strong wind and landslides
> stop at day 10 – later days repeat the last day forecast

It stays silent inside the week, and when every picked hazard stops early it says so instead.

**c. Every hazard carries a day, including the static lanes.** The `day-less` column is 0/N
for all fifteen: drought, food, GLOF, heat and intrusion all sit on **day 0** with max day 0.
Because the filter is `(e.day ?? 0) <= win`, those lanes are present in **every** window
including 24 h, and the susceptibility lanes behave the same way. This is what makes the
rolling windows safe to apply board-wide: narrowing to 24 hours never hides a standing
condition, it only narrows the forecast lanes. Confirmed on all 15 hazards above.

## 3. Ensemble coverage is real but uneven

The board already does far more multi-model work than most operational dashboards. What it
actually has, read from `SOURCES` and the agreement passes:

| Lane | Level set by | Cross-checked against | Verdict |
|---|---|---|---|
| Rain | ECMWF IFS | PMD WRF, GDPS, GEFS, Meteoblue (4) | **Strong** — can even add an entry on 2+ agreement |
| Cold | ECMWF min temp | NOAA GFS, PMD WRF, GEFS | **Strong** — PMD WRF the only one unbiased on frost |
| Heat | ECMWF heat index | Open-Meteo heat watch, GEFS Tmax | Good |
| Snow | ECMWF | PMD WRF (form, r 0.928), 5 centres (occurrence) | Good — amount correctly refused |
| Air | AQ stations | AQ pollutants, Hawanama, Meteoblue | Good |
| Storm | ECMWF CAPE + rain | Meteoblue, PMD lightning | Fair — no deep-layer shear, correctly capped below Severe |
| Fire | FWI (ECMWF) | GFS FWI | Fair |
| **Wind** | **ECMWF `ecmwf_cyclone` alone** | GFS/WRF/GEFS via `_second_model` (confidence only) | **Weakest meteorological lane** |
| **Avalanche** | **ECMWF snowfall alone** | none | **No second opinion at all** |
| **Coastal** | **Open-Meteo Marine alone** | none | **Single point of failure** |
| Fog | Station visibility | FSI (ECMWF) | Obs-first, correct |

**Recommendation, in priority order:**
1. **Wind** — gusts are the lane with the worst published agreement on this board (9.4%
   IFS/GFS on gusts, already on the Accuracy tab) and the thinnest ensemble. It deserves the
   same treatment the cold lane got.
2. **Avalanche — DONE.** It inherited whatever snowfall error ECMWF has with no check of any
   kind. `board_snow_models.second_opinion` now annotates snow-slide entries from the same five
   centres already fetched for snow, at **half weight** (`AVALANCHE_SCALE = 0.5`): they are
   sampled at the district centre, which is not the steep high ground a slide starts on, and
   they cover one day where the level is built from three accumulation days. Confidence only —
   it sets no level and adds no entry, the same refusal the snow lane makes. The note tells the
   operator where the number was measured. Zero extra network or compute; 7 tests added.
3. **Coastal** — one free provider with no fallback. Open-Meteo has already caused one board
   hang (14 Dec, Retry-After 49694 s).

---

## 4. Hazards that are missing

Ranked by what they would actually change for NDMA.

### 4.1 Earthquake — the largest gap
NCOP carries static seismic risk inside MHVRA but **no live earthquake feed**. For NDMA this
is the single hazard with the largest historical loss in Pakistan (2005 Kashmir), and it is
the cheapest possible integration:

- `https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/{mag}_{period}.geojson`
- magnitude ∈ {significant, 4.5, 2.5, 1.0, all}, period ∈ {hour, day, week, month}
- No key, no quota, updated every few minutes, GeoJSON with magnitude, depth and location.

It is an **event** lane, not a forecast lane: it sets a level from observed magnitude and
depth against the district it falls in, and the board already has exactly the machinery for
that in the GLOF and PMD-warning lanes. Exposure (population, schools, health facilities)
is already per district, so "M5.8 at 12 km under Mirpur, 441 k people" is available the
moment the feed is parsed.

**Caveat to check before building:** GDACS, which NCOP already reads, carries earthquake
alerts too. The first job is to measure the overlap — USGS is faster and finer, GDACS is
impact-scored — and decide which is the level-setter rather than running both.

### 4.2 Dust storm as its own lane
PMD already issues `DUST` warnings and the board now animates them, but NCOP has **no dust
hazard of its own** — dust is folded into the PM2.5 air lane, which is a health measure and
a poor proxy for a visibility-and-wind event. Verified available in Earth Engine:

- `NASA/GSFC/MERRA/aer/2` (MERRA-2 M2T1NXAER, hourly, 1980–present) carries **`DUCMASS`**,
  dust column mass density.

That is reanalysis, not forecast, so it supports a nowcast and a climatology, not a warning
3 days out. A forecast lane would need CAMS — **the Earth Engine asset ID for CAMS was not
confirmed and must be looked up in the catalogue before anyone plans around it.**

### 4.3 Tsunami (Makran)
Follows directly from 4.1 and shares its feed. The Makran subduction zone produced a
destructive tsunami in 1945, and Gwadar, Pasni and Ormara are on NCOP's coastal lane already.
A magnitude-and-depth-and-offshore test on the same USGS feed is nearly free once 4.1 exists.

### 4.4 Lower priority
- **Night heat / tropical nights** — the heat lane reads the afternoon only; health impact is
  driven by nights that do not cool. `ecmwf_min_temp` is already fetched for the cold lane.
- **Locust** — FAO desert locust bulletins; historically significant for Pakistan, slow-moving,
  would belong in the background lanes beside food insecurity.
- **Cyclone track** — SST genesis was correctly rejected (26.91 °C in December is above the
  threshold year-round), but that argument does not apply to *track* products from IMD/JTWC
  once a system exists. The coastal lane currently infers cyclones only through wave height.

---

## 5. Optimization notes

- **The rolling windows added in this change cost zero compute.** They resolve to a span of
  day indices on the client from the PKT clock; no new request, no new Earth Engine work, no
  change to the cached document. Verified: 1,440 of 1,440 minutes of the day produce a span
  that is monotonic in window length, never shorter than the hours promised, and never one
  day wider than needed.
- **Do not bump `district_reports.VERSION` casually.** It invalidates every cached district
  report; production rebuilds them from Earth Engine, and the board artefacts are gitignored
  so production cannot be handed a prebuilt copy. Any change in §1 must be planned with that.
- **Earthquake and dust are both cheap.** USGS is a small GeoJSON poll. MERRA-2 `DUCMASS` is
  one more band through machinery that already exists.
- **The expensive thing nobody should do** is recompute ECMWF aggregates per window. A
  rolling 24 h total is `acc(now+24) - acc(now)` and is arithmetically free *per request*, but
  the board does not call Earth Engine per request by design — it serves a cached document.
  Keeping it that way is worth more than exact hour alignment.

---

## 6. One test was repaired, not silenced

`tests_pmd_params.test_reading_times_are_pakistan_time_not_utc` failed during this work and
is **unrelated to any change here** — `pmd_params.py` is untouched, and the failing value
drifted between consecutive runs (0.3975 → 0.4155) because it tracks the live clock.

It is a provable inconsistency in the test's own skip guard. The test asserts
`as_pkt - as_utc == 5.0`, so `as_utc < 0` holds **if and only if** `as_pkt < 5`. The
assertion is about the *median* stamp age, but the skip guard was written against the
*newest* stamp. Since `newest <= median`, there is a window — `newest < 5 <= median`, which
is where the feed sat on 21 Dec — in which the test can neither skip nor pass. The guard now
uses the same statistic the assertion depends on. Nothing about what it checks was weakened.

---

## 7. What was implemented from this critique, and what was deliberately left

Implemented on 21 Dec 2026, all under the rule that **no level-setting logic changes**:

| # | Fix | Where | Cost |
|---|---|---|---|
| 1 | GFS days indexed from the PKT date, and only days the run covers to the end of the day are kept | `district_reports.build_gfs` | **Negative** \u2014 removes one wasted Earth Engine day per quantity |
| 2 | The window says which picked hazards stop inside it | `decision-board.js` `#winNote()` | Zero \u2014 reads caps already in the document |
| 3 | Snow slides get the snow lane's five-centre check at half weight, confidence only | `board_snow_models.second_opinion` | Zero \u2014 the answer is already fetched |

Verification: **1,659 backend tests pass** (1,652 before, 7 added for fix 3); Vite build clean;
fix 1's day selection proven over **144 times of day x 3 run lengths** (PKT today is the first
frame at every hour, never fewer than 7 days kept); fix 2's text checked against the live
document at every window and for several hazard selections.

**Deliberately NOT implemented**, because each would change level-setting logic or add a lane,
which is outside what was asked for here:

- **The §1 UTC\u2192PKT aggregation shift.** The 5-hour fix itself is free arithmetic, but it changes
  every cached district report, so it needs `district_reports.VERSION` bumped and a full
  rebuild. Production's board artefacts are gitignored and the exposure clock expires
  2 Jan 2027 \u2014 this must be scheduled, with the before/after measured on the cold lane and
  checked against PMD station minima. **It remains the single largest accuracy item on the
  board.**
- **Wind's ensemble (§3.1).** Giving wind a second level-setter means changing what sets the
  level, which is exactly the line this round of work did not cross. It is still the top
  priority once that is sanctioned.
- **Coastal fallback (§3.3).** Needs a second marine provider chosen and measured first;
  guessing one would be worse than the single point of failure it replaces.
- **Night heat, locust and cyclone track (§4.4).** Still new lanes, still not fixes.

### Added since: three of the §4 hazards are now built (21 Dec 2026)

Earthquake, the tsunami screen and blowing dust were implemented. Two things §4 said were wrong
and the build corrected them:

- **§4.1 claimed NCOP had "no live earthquake feed". It has read one since the Inbox was built**
  (`board_inbox`, USGS realtime, with GDACS de-duplication). The Inbox states that it "never sets
  a district's level", so what was missing was the LANE, not the feed — which made this far
  cheaper than estimated: no new endpoint, no new cache, no new backoff.
- **§4.2 proposed MERRA-2 `DUCMASS` for dust. Measured and rejected on latency:** the Earth
  Engine collection was **19 days behind** on 21 Dec 2026 (newest image 1 Dec). That is a
  climatology, not an operational feed. Dust instead comes from CAMS through the same keyless
  Open-Meteo service the air lane already uses.

| Lane | Level from | Cost, measured | Tests |
|---|---|---|---|
| `quake` — Earthquake shaking | MMI per district pixel, Allen/Wald/Worden (2012), then the usual ≥10%-of-area rule | 30 ms per earthquake, no new request, no Earth Engine | 30 |
| `tsunami` — Tsunami threat | A magnitude/depth/zone **screen** on the same records, capped below Severe | nil — same records | (in the 30) |
| `dust` — Blowing dust | CAMS dust, day mean, WHO PM10 24-hour guideline and Interim Target 1 | 0.8 s, one request for all 163 districts | 17 |

Both lanes were calibrated against things Pakistan already knows the answer to, not by taste:

- The MMI band edges were **chosen by testing**. With a floor at MMI IV the 2005 Kashmir
  earthquake put 32 districts at Warning or worse, including Mirpur and Kotli, which were not
  devastated; with the floor at V it puts 8 there — Muzaffarabad, Bagh, Hattian, Neelam Valley,
  Batagram, Mansehra, Abbottabad and Kolai Palas — against the nine worst-affected districts of
  the real event. 2013 Awaran reduces from 7 districts to 2, the worst being Awaran itself.
- Dust was first tried on **local percentiles**, the way the fire lane works, and that was
  **measured and rejected**: percentile bands flag a fixed share of days by construction and put
  63–73 of 163 districts on the board whatever the weather was doing.

Known limits, recorded in the code, the Method tab and the Accuracy tab rather than discovered
later: the intensity model has no site term and treats the rupture as a point, so 2005 Kashmir
tops out at **Warning rather than Severe**; Hindu Kush earthquakes at 150–250 km depth are a
subducting slab, not the shallow crust the model was fitted for, so they are marked and their
confidence cut; intensity is not damage, and Pakistan's building stock is the missing half. For
dust, western Balochistan is **chronic rather than episodic** — Washuk exceeded the WHO guideline
on 78 of 92 days — so those districts are a standing condition, not an event.

The tsunami lane models no wave, no arrival time and no run-up, and says so in its own entry text:
USGS states its oceanic flag "does not indicate if a tsunami actually did or will exist", so the
lane is capped below Severe exactly as the drought lane is capped pending an official declaration.

One caveat for whoever deploys this: `board_method.py` and `board_snow_models.py` are read at
import, so **the running server must be restarted** before fix 3's wording and the new citations
appear.
