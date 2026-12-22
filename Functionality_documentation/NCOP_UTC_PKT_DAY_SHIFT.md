# The UTC/PKT day shift: what it would really take

Written for NCOP engineers and whoever at NDMA signs off a change to every forecast number on
the board. Research only — **nothing in this document has been implemented.** Every figure was
measured on 21 December 2026 against the live IFS run (2026-12-20 12Z) and the code as it stands,
or is arithmetic shown in full. Where something was read from the code rather than measured, it
says so.

---

## 1. The defect, precisely

`district_reports._extended_frames` builds the daily aggregates over **whole UTC days**, and
`_ecmwf_images` indexes them as

```python
a = s0 + 24 * (day - first.date()).days
b = a + 24
```

`decision_board._lead()` then matches those buckets against **PKT calendar dates**
(`datetime.now(PKT).date()`, PKT = UTC+5, no DST). So a bucket the board labels "Monday" actually
runs **05:00 Monday to 05:00 Tuesday, Pakistan time**.

What that does, concretely, is not "the minimum is in the wrong bucket" — the dawn minimum of PKT
day D sits at about 01:00 UTC on day D, which *is* inside day D's window. The real contamination
is at the **other end**: the window also carries 19:00–24:00 UTC, which is **00:00–05:00 PKT of
day D+1**. The pre-dawn cooling of the *next* day is therefore attributed to today. That is why,
when the window is corrected below, the district minima get **warmer** rather than colder: the
correction removes cold hours that never belonged to the day in the first place.

Affected: every key in `DAILY_KEYS` except one —

| Key | How the day is formed | Shift-safe? |
|---|---|---|
| `ecmwf_total_precip` | `acc(b) - acc(a)` | yes, if the shift is on the step grid |
| `ecmwf_snowfall` | four sub-windows `a+6k → a+6k+6` | **only if the shift is a multiple of 6** |
| `ecmwf_cyclone` (gust) | `max` over `(a, b]` | yes |
| `ecmwf_min_temp` | `min` over `(a, b]` | yes |
| `ecmwf_temp_2m` | `mean` over `(a, b]` | yes |
| `ecmwf_runoff`, `ecmwf_soil_moisture` | accumulation difference | yes |
| `heat_index_fc` | fixed `06:00 UTC + 6 h` | **already correct — must NOT be shifted** |

`heat_index_fc` is the exception worth stating loudly: it is pinned to 06–12 UTC = **11:00–17:00
PKT**, deliberately the Pakistani afternoon, and it is built from an absolute timestamp rather
than from `a`. It is already right. Shifting it would break it.

---

## 2. The cost is NOT what the first critique said

The earlier critique asserted this needs `district_reports.VERSION` bumped and a full rebuild.
**That is wrong, and the error mattered**, because it is what made the fix look expensive enough
to defer. Read from the code:

- `VERSION` keys the **district boundary raster** only — `_district_raster_v{VERSION}.npz` and
  its meta JSON. Boundaries are static and must never be refetched. A time-window change does not
  touch them, so `VERSION` must **not** be bumped.
- The ECMWF district reports live in `district_reports._cache`, an **in-memory dict**
  (`key -> (at, doc)`) with a 30-minute TTL, plus `_reusable()`, which reuses a doc while the IFS
  run has not changed. There is **no versioned on-disk store of the reports** to migrate.
- `EXPOSURE_VERSION` and `POP_VERSION` key exposure and population. Untouched.

So the real deployment cost is: **the reports recompute on the next build** — which they already
do twice a day when the run changes. No boundary refetch, no cache migration, no artefact
shipping. The gitignored-artefacts problem and the 2 January 2027 exposure clock, both cited as
reasons to defer, **do not apply to this change at all**.

---

## 3. A 5-hour shift is impossible. 6 hours is the only one that works.

This is the finding that decides the design, and it is pure arithmetic.

The IFS open data collection publishes steps **3-hourly to 144 h, then 6-hourly**, and
`_ecmwf_images.step(h)` selects by exact `forecast_hours`. A true PKT day needs the window moved
back 5 hours, i.e. `forecast_hours = 24k - 5` → 19, 43, 67 … **None of those exist.**

| Shift | On the 3-hourly grid (to 144 h) | On the 6-hourly grid (past 144 h) | Snowfall sub-windows |
|---|---|---|---|
| 3 h | yes | **no** | `[-3, 3, 9, 15]` — off the grid |
| **5 h (a true PKT day)** | **no** | **no** | off the grid |
| **6 h** | **yes** | **yes** | `[-6, 0, 6, 12]` — on the grid |

So the achievable correction is a **6-hour shift**, giving a day boundary at **18:00 UTC = 23:00
PKT**. That is not a perfect PKT day; it is a day that **starts and ends at 23:00 the previous
evening**. The error against a true PKT calendar day falls from **5 hours to 1 hour**.

The snowfall loop is what makes 6 the only candidate rather than merely the best: it steps in
6-hour blocks from `a`, so a 3-hour shift would push every block off the 6-hourly grid past day 6.

---

## 4. What it actually changes — measured

Per-district minimum temperature, live run 2026-12-20 12Z, current window `(a, a+24]` against
shifted `(a-6, a+18]`, levels on `MINTEMP` bounds `[-4, 0, 2, 4]` by the usual ≥10%-of-area rule:

| Lead | Current window | Shifted window | Districts whose cold LEVEL changes | Mean change |
|---|---|---|---|---|
| day 0 | (12, 36] | (6, 30] | **12 of 163** | **+1.58 °C** |
| day 1 | (36, 60] | (30, 54] | 7 of 163 | +0.40 °C |
| day 2 | (60, 84] | (54, 78] | 5 of 163 | +0.23 °C |
| day 3 | (84, 108] | (78, 102] | 4 of 163 | +0.18 °C |
| day 4 | (108, 132] | (102, 126] | 4 of 163 | +0.27 °C |

**32 of 815 district-days change band — 3.9%.** Districts that moved on day 0 include Bagh,
Hattian, Muzaffarabad and Barkhan.

Read that honestly in both directions. It is **not** a catastrophe silently corrupting the board:
96% of district-days are unaffected and the mean change past day 0 is under half a degree. It is
also **not** nothing: a frost call that flips is the difference between warning a district and
not, 12 districts moved on the day operators act on, and the bias is systematic rather than
random — it always reads the day too cold, never too warm.

Day 0 is the largest because the 12Z run's day-0 window `(12, 36]` is already half in the past;
shifting it back 6 hours moves it further into hours that have already happened.

---

## 5. Everything that could go wrong

### 5.1 Day 0 of a 00Z run has no step to shift into — **this is a real blocker**
For a 00Z run, `first = run_dt` and `s0 = 0`, so day 0 has `a = 0` and the shifted window needs
`forecast_hours = -6`.

- For the filter-based keys (min temp, mean temp, gust) the window silently becomes 18 hours
  instead of 24 — a partial day, biased warm, with nothing saying so.
- For the accumulation keys it is worse: `acc(h)` returns `ee.Image(0)` only for `h == 0`, and
  otherwise calls `step(h)`, which for `h = -6` filters to an empty collection and yields a null
  image. **Precipitation and snowfall would fail outright on day 0 of every 00Z run.**

Confirmed by arithmetic: 00Z gives `day0 a=0 → a-6 = -6`; 12Z gives `day0 a=12 → a-6 = 6`, which
is fine. So the bug would appear on half the runs and only on the first day — the worst possible
failure shape, because it is intermittent and lands on the day that matters most.

Mitigations, in order of preference:
1. **Keep day 0 on the UTC window and shift only days 1 onward**, labelling day 0 as what it is.
   Day 0 is also the day where stations, PMD warnings and observations dominate the board, so the
   forecast bucket matters least there. Costs one `if`, and leaves one documented inconsistency.
2. Take the missing 6 hours from the **previous run**. More accurate, but mixes two runs inside
   one number, which is exactly the kind of thing this project has refused elsewhere.
3. Drop day 0 from the shifted series. Unacceptable: operators need today.

### 5.2 The second-opinion models would disagree *more*, not less
`build_gfs` buckets whole UTC days too (`_gfs_images`, read from the code). PMD WRF, GDPS, GEFS
and Meteoblue each carry their own day convention. Today the board and its cross-checks share one
(wrong) definition, so they are **consistently** comparable. Shift ECMWF alone and every
agreement figure on the Accuracy tab moves for a reason that has nothing to do with the weather —
the board would report falling confidence because its own days stopped lining up with its
checkers'.

**Anything that ships must shift GFS in the same change**, and must state that the other four
remain on their own conventions. This is the strongest argument for doing this as one deliberate
piece of work rather than a quick patch.

### 5.3 Every measured skill figure becomes stale
`board_accuracy` publishes numbers measured on UTC-day buckets — the cold lane's .89–.93
within-one-band figures, the rain FAR, the gust agreement. After a shift they describe a
definition that no longer exists. They are not *wrong* by much, but they are no longer
measurements of what the board now does, and this project's own rule is that a published figure
must match the thing it describes. They need re-measuring, which is more work than the shift.

### 5.4 The transition day compares two different definitions
The board carries `prev_day` and compares today's ranking with yesterday's. On the day of the
change, yesterday's stored numbers are UTC-day numbers and today's are shifted ones, so every
"changed since yesterday" arrow on that one day is partly an artefact of the change. Harmless if
expected, confusing if not. It should be suppressed or annotated for one build.

### 5.5 It does not fix the problem for anything that is not ECMWF
PMD warnings state their own validity in PKT (this shift brings NCOP *closer* to them — a real
benefit). But the air lane, the flood watch, GLOF gauges, the station readings and the new dust
lane each carry their own day definition, and the board already mixes them. A 6-hour shift
narrows the largest single mismatch; it does not make the board internally consistent.

### 5.6 Smaller things, each cheap but each a way to get it wrong
- `heat_index_fc` must be **excluded** (§1). Shifting it would break a window that is already right.
- The snowfall sub-window loop must keep its multiple-of-6 alignment (§3).
- The charts, outlook, series and `series_days` are keyed by date strings; a shift changes what
  each date *means* without changing the structure, so nothing breaks loudly — which is precisely
  why it needs saying in the Method tab rather than left to be noticed.
- The 15-day extended frames (`_extended_frames`) compute `end_h` from a UTC midnight; that must
  be shifted consistently or the horizon will be off by 6 hours at the far end.
- The assistant is RAG-fed from the docs and method catalogue, so the wording has to be re-ingested.

---

## 6. Recommendation

**Do it, as one deliberate change, scoped like this:**

1. A 6-hour shift (not 5 — it is impossible; not 3 — it breaks snowfall past day 6), applied to
   `ecmwf_total_precip`, `ecmwf_snowfall`, `ecmwf_cyclone`, `ecmwf_min_temp`, `ecmwf_temp_2m`,
   `ecmwf_runoff`, `ecmwf_soil_moisture`, and to `build_gfs` in the same commit.
2. `heat_index_fc` explicitly excluded, with the reason in the code.
3. Day 0 left on the UTC window (§5.1, option 1) until somebody decides the previous-run mixing is
   acceptable.
4. The board's Method tab to say that a "day" is 23:00–23:00 PKT and why it is not midnight.
5. The affected accuracy figures re-measured, or marked as measured on the old definition.
6. `prev_day` comparison suppressed for the one transition build.

**Do not** bump `VERSION`, refetch boundaries, or treat this as a production artefact problem. It
is not one.

**What NDMA has to decide**, because NCOP should not: whether a day on a national decision board
means midnight to midnight (unachievable from this data), 23:00 to 23:00 (achievable, 1 hour out),
or 05:00 to 05:00 (what it means today, 5 hours out). The current answer was never chosen — it is
what you get from aggregating UTC data and labelling it with a local date.

---

## 7. How to verify it afterwards

The checks that would actually catch a bad shift, in order:

1. **Both run hours.** Build on a 00Z run and a 12Z run. §5.1 fails only on 00Z, only on day 0.
2. **Precip conservation.** The 15-day total of daily precipitation must be unchanged to within
   one step's accumulation; a shift redistributes rain between days, it must not create or destroy it.
3. **The cold lane against stations.** The whole point is that dawn minima land on the right day.
   Compare the shifted day-0 and day-1 minima with PMD station minima for the same PKT dates — if
   the shift is right, agreement improves; if it does not improve, the premise is wrong.
4. **Snowfall past day 6**, where the steps go 6-hourly, to confirm the sub-windows still align.
5. **GFS agreement before and after**, to confirm §5.2 was handled and the Accuracy tab has not
   silently moved.
6. `heat_index_fc` byte-identical before and after.
