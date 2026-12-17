# NCOP Decision Board — what it is, what it needs, and how to keep it running

Written for the engineers and duty operators who run NCOP in production. It assumes you
can reach the server over SSH and read a `journalctl` log, but not that you have read the
board's source code.

Measured on 16 December 2026 against `stage-arsalan`. Every number below was read out of
the running system or its artifacts, not estimated. Where a figure comes from a file on
disk, the file is named so you can check it yourself.

---

## 1. What the board is

The Decision Board answers one question for a duty officer: **which districts of Pakistan
need attention, for what, and when.** It is not a map layer. It is a ranking, rebuilt from
the forecast every time it is opened, over **163 districts** and **578 tehsils**
(`_district_raster_meta_v1.json`, `_tehsil_raster_meta_v1.json`).

It opens from the right-hand rail of the dashboard and appears as a draggable, resizable
dock, 720 x 620 px by default. It is a panel, not a page: the map stays live underneath
and the board can paint the districts on it.

### The grading ladder

Every district gets one of five levels per hazard:

| Level | Name | Colour |
|---:|---|---|
| 0 | Normal | `#9ca3af` grey |
| 1 | Watch | `#facc15` yellow |
| 2 | Advisory | `#f97316` orange |
| 3 | Warning | `#dc2626` red |
| 4 | Severe | `#7e1d6b` purple |

These colours are **never themed**. They are written inline from the server's answer so
that a screenshot taken under any of NCOP's 14 themes shows the same red for Warning.

### The one rule that matters most

A district takes **the worst level that covers at least 10% of its area**
(`AREA_SHARE = 0.10` in `decision_board.py`). It is *not* the level of the district's
average rainfall or average temperature. This distinction is the single most common
misreading of the board. A district whose mean rainfall is unremarkable but whose
north-east tenth is under a Warning cell is shown as Warning, because that is where the
people and the response are.

---

## 2. The 18 hazards

| Key | Shown as | Lane |
|---|---|---|
| `rain` | Heavy rain | ranking |
| `snow` | Snow | ranking |
| `heat` | Heat | ranking |
| `cold` | Cold | ranking |
| `wind` | Strong wind | ranking |
| `storm` | Thunderstorms | ranking |
| `landslide` | Landslides | ranking |
| `avalanche` | Snow slides | ranking |
| `air` | Air pollution | ranking |
| `fog` | Dense fog | ranking |
| `fire` | Forest and scrub fire danger | ranking |
| `flood` | River floods | ranking |
| `glof` | Glacial-lake floods | ranking |
| `pmd` | PMD warning | ranking |
| `coastal` | Rough seas | ranking |
| `food` | Food insecurity | **background** |
| `drought` | Drought | **background** |
| `intrusion` | Seawater in the delta | **background** |

The three **background** lanes change over months, not days. They appear in a district's
card for context but do not push a district up the ranking unless the operator switches
them on deliberately (`LANES` in `decision_board.py`).

### How far ahead each hazard is trusted

`HORIZON_DAYS = 15` is what ECMWF publishes. The board does **not** pretend every hazard is
credible that far out. Each hazard carries its own level horizon, measured from four model
runs, after which the board refuses to raise a level:

| Hazard | Level horizon |
|---|---:|
| cold, heat | 14 days |
| rain, landslide, wind | 9 days |
| snow, avalanche, storm, air | 6 days |
| everything else not listed | 6 days (`LEVEL_HORIZON_DEFAULT`) |

Past day 10 (`MEDIUM_RANGE_DAYS`, the end of the medium range under WMO-No. 485) nothing
is graded above Advisory (`EXTENDED_MIN_LEVEL = 2`). Hazards in
`SOURCE_SETS_OWN_HORIZON` — PMD warnings, GLOF, river floods, coastal, food, drought,
delta intrusion — set their own reach from their own feed instead.

---

## 3. The nine tabs

| Tab | What it answers |
|---|---|
| **Situation** | Which districts need attention now |
| **N days** | Level per district for each day of the chosen window |
| **Provinces** | The same districts rolled up by province: who is worst placed, how many people, and when |
| **Outlook** | The week in plain language: what is expected, where, what it does, what to do |
| **Inbox** | Alerts issued by PMD, NDMA and the Flood Forecasting Division |
| **District** | One district in detail: its week, its numbers, its charts |
| **Sources** | Sources and method, per hazard |
| **Accuracy** | How often the board has been right, measured — and which lanes nobody has checked |
| **Literature** | Data and literature behind each lane |

### Controls above the tabs

- **Window**: Today / Next 3 days / Next 7 days / Next 10 days / Next 15 days.
- **Method**: how a district's level is derived.
- **Province filter** and **district search**.
- **Hazard chips**: one per hazard. A chip whose data has not arrived is disabled rather
  than silently wrong — `HAZARD_SOURCES` lists, per hazard, which source groups can stand
  in for which. Thunderstorms, for example, needs *both* the CAPE report and the rain
  report, because the rule is "fuel AND at least 10 mm of rain on the same day".
- **Map switch**: paints the district ranking onto the live map.
- **Day player**: for hazards whose horizon is capped, plays the window day by day and
  moves only the map's day. It has play, pause, stop, step and a scrub bar.

---

## 4. The five API endpoints

| Route | Serves |
|---|---|
| `/api/decision-board/` | The whole board document |
| `/api/decision-board/progress/` | Build progress, for the loading task list |
| `/api/decision-board/tehsils/` | Tehsil drill-down profiles |
| `/api/decision-board/meteogram/` | The six-centre meteogram |
| `/api/decision-board/susceptibility/` | The five ground-susceptibility lanes |

---

## 5. What the board needs on disk — read this before deploying

**This is the part that breaks a new environment.** The board is cheap to serve and
expensive to prepare. Everything expensive is prepared once into
`project/media/`, and **none of it is in git** — `.gitignore` excludes
`project/media/gefs/` (line 281) and `project/media/floodwatch/`. A `git pull` on a fresh
server therefore delivers the code and **none of the data the board stands on**.

### `project/media/gefs/district_reports/` — 49 MB excluding the source zip

| File | Size | Built | What it is |
|---|---:|---|---|
| `_district_raster_v1.npz` + `_district_raster_meta_v1.json` | 13 KB + 24 KB | 2 Dec | The district grid: which pixel belongs to which of the 163 districts |
| `_district_exposure_v2.npz` | 1.4 MB | 3 Dec | **The one the board cannot run without.** People and assets per pixel |
| `_district_population_v1.npz` | 538 KB | 8 Dec | Census-anchored WorldPop 2025 population, versioned separately on purpose |
| `_tehsil_raster_v1.npz` + `_tehsil_raster_meta_v1.json` | 21 KB + 56 KB | 8 Dec | The 578-tehsil grid |
| `_villages_v1.npz` | 825 KB | 2 Dec | 150,978 settlements with their landslide index, for the landslide check |
| `_osm_road_points_v1.npz` + meta | 3.7 MB + 486 KB | 14 Dec | Road points for the road-susceptibility lanes |
| `_osm_roads_v1.npz` | 475 KB | 3 Dec | Road length per pixel |
| `_area_terrain_v1.npz` | 11 MB | 2 Dec | Terrain for the area hazards |
| `_road_terrain_*.npz`, `_road_points_v4.npz`, `_snap_relief_v1.npy` | ~9 MB | 2–14 Dec | Road and relief derivatives |
| `.tehsils-*.zip` | 83 MB | 8 Dec | Source shapefile download. **Not needed** once the tehsil raster exists |

What `_district_exposure_v2.npz` currently holds, read straight out of the file:

| Class | Total |
|---|---:|
| population | 223,865,584 people |
| settlements | 150,737 |
| schools | 33,808 |
| bridges | 30,019 |
| health facilities | 7,990 |
| railway stations | 519 |
| airports | 52 |
| seaports | 5 |
| national highways | 9,966 km |
| motorways | 1,376 km |
| roads (OSM, all paved classes) | 613,023 km |
| unpaved roads | 94,141 km |
| built-up area | 6,716 km² |

### `project/media/floodwatch/` — 26 MB

`ffd_v1.npz` (291 KB) is the Flood Forecasting Division history store. Without it
`flood_ews.build()` raises outright. Also `atlas.json`, `eo_v1.npz`, `ffd_site.json`,
`flood_history_v1.json`, `glofas_cells.json`.

### Smaller directories

`capacity/` 12 KB (warning reach), `flood_extents/` 108 KB (flood-extent exposure),
`fire/` 972 KB (the three Canadian FWI moisture codes).

### The 30-day clock

`EXPOSURE_MAX_AGE_S = 30 * 86400`. An exposure file older than 30 days is treated as stale
and a rebuild is started. A rebuild needs GeoServer `172.18.7.35`. So:

- `_district_exposure_v2.npz`, built 3 December 2026, **goes stale on 2 January 2027**.
- `_villages_v1.npz`, built 2 December 2026, **goes stale on 1 January 2027**.

Copying these files to a server buys roughly a month, not forever.

---

## 6. Upstream hosts

| Host | Carries | State on 16 Dec 2026 |
|---|---|---|
| `172.18.7.21:8080` GeoServer `admin_boundaries_global`, `infrastructure_global`, `hydrological_global` | Boundaries, infrastructure, flood extents | **Up.** Answers in 0.03 s, publishes 226 layers |
| `172.18.7.21:8000` | FFD live water levels | **Up.** Answers in 0.007 s |
| `172.18.7.35:8080` GeoServer `gcop`, `hydrology_pak` | Schools, settlements, airports, geology, old extent copies | **Down.** No connection in 6 s |
| `172.18.7.35:8000` `proxy_api_daily` | FFD history (`history-all`) | **Down.** No connection in 6 s |

Boundary **tiles** already have a three-tier fallback with a circuit breaker
(`boundary_tiles.py`): `.35` gcop, then `.21` `admin_boundaries_global`, then NCOP's own
seeded cache. The browser logs the switch and says the geometry is unchanged. The board's
**exposure build** has no such fallback — see §7.

---

## 7. Failure modes, with the fix

### `TehsilsUnavailable: district exposure is not ready` → HTTP 503 on `/api/decision-board/tehsils/`

**Symptom in the browser:** `[decision-board] tehsils Error: HTTP 503`.

**Cause:** `tehsil_profile._profiles()` calls `district_reports.exposure(block=True)`.
There is no exposure file, so the blocking build runs, the build needs `gcop:schools` from
`172.18.7.35`, that host is unreachable, the build fails, and `exposure()` returns nothing.

**Fix:** copy `_district_exposure_v2.npz` (and the rest of §5) to the server. There is
nothing to configure — the file's presence is the fix.

**Known defect worth fixing in code:** on the non-blocking path, a *stale* exposure file is
loaded and served while a rebuild runs in the background. On the **blocking** path it is
not: after a failed `run()`, `exposure(block=True)` returns `None` even when a perfectly
usable 31-day-old file is sitting on disk. So after 2 January 2027 the tehsil tab will 503
again even on a server that has the file. The repair is to re-read the stale file when the
build fails.

### `ConnectionError ... 172.18.7.35:8080 ... gcop:schools` during `_build_exposure`

**Cause:** the exposure build walks `ASSETS` in order — highways and motorways come from
`.21` and succeed, then `gcop:schools` from `.35` fails and takes the whole build with it.
One dead class costs all thirteen.

**Fix now:** ship the prebuilt file.

**Fix properly:** two of the three `gcop` layers already exist on the live `.21` server,
and this was verified by counting, not by assuming:

| Dead layer | Replacement on `.21` | Evidence |
|---|---|---|
| `gcop:airports` | `infrastructure_global:airports` | 52 features on `.21`; the built exposure also holds exactly 52 |
| `gcop:settlements` | `infrastructure_global:settlements` | 150,978 features on `.21`; `_villages_v1.npz`, built from the `gcop` copy, holds exactly 150,978 rows. The schema carries `geom`, `places` and `hi_landslide` — precisely the three properties the landslide check requests |
| `gcop:schools` | **none** | The `infrastructure_global` workspace publishes 9 layers and none is educational |

So settlements and airports can be re-homed to `.21` today with confidence, using the
same `SOURCES`-tuple pattern `flood_extent_exposure.py` already uses (preferred host
first, `.35` kept as an unverified fallback, and the build records which one answered).
Schools — 33,808 points — has no second source and needs either `.35` back or a new
supplier such as OSM `amenity=school`.

### Status of these repairs, and the two they do not cover

On 16 December 2026 three changes were applied to production's `district_reports.py`: the
asset loop now skips a failed class instead of abandoning the build, settlements and
airports were re-homed to `.21` behind an `ASSET_SOURCES` table, and `exposure(block=True)`
falls back to a stale file when a rebuild fails. Together these let a server rebuild the
exposure file without `.35`, with only `schools` absent.

Two gaps remain, and both are silent rather than loud:

1. **`_settlement_rows()` is still pinned to the dead host.** It is a separate function from
   the asset loop, so `ASSET_SOURCES` does not reach it, and it still asks
   `172.18.7.35` for `gcop:settlements`. It is what `landslide_check()` -> `_villages()`
   calls, so `area hazard for ... failed` keeps appearing in the log. The same re-home
   fixes it: `.21`'s `infrastructure_global:settlements` carries `geom`, `places` and
   `hi_landslide`, which are exactly the three properties this function requests.
2. **A missing road file costs three exposure classes with no error at all.**
   `osm_roads.exposure()` returns `{}` when `_osm_roads_v1.npz` is absent — by design, not
   by accident. An exposure file rebuilt on a server without it is therefore missing
   `roads_km` (613,023 km), `roads_unpaved_km` (94,141 km) and `bridges` (30,019), and
   nothing in the log says so. Every report that server produces understates road exposure.

This is why copying the prepared files is still preferred over letting a server rebuild
them: a rebuild on a host that cannot reach `.35` produces a *different*, quieter exposure
file than the one stage and dev report from, and NDMA's figures should not differ between
two environments showing the same country.

### `RuntimeError: no FFD history store: run manage.py flood_watch_data --backfill`

**Cause:** `project/media/floodwatch/ffd_v1.npz` is absent, and the command the message
recommends cannot help, because `flood_store.HISTORY_URL` points at
`http://172.18.7.35:8000/proxy_api_daily/api/history-all` — the dead host. The log shows
both halves of this every minute: the refresh fails, then the build fails.

**Fix:** copy `ffd_v1.npz` from a machine that has it. Live water levels are unaffected:
`flood_store.LIVE_URL` is on `.21`, which is up.

### `pmd_params network failed: PMD Parameters API is still warming up`

Benign. PMD's Parameters API answers that while its own cache fills. It clears by itself,
usually within a few minutes, and the board falls back to the previous reading.

### `Connection pool is full, discarding connection: earthengine.googleapis.com`

Benign. urllib3's default pool is 10 connections and the board opens more in parallel.
Nothing is lost — the connection is reopened. Raise the pool size only if the build is
visibly slow.

---

## 8. Bringing up a new environment

1. `git pull` the branch. This gives you code only.
2. Copy `project/media/gefs/district_reports/` from a working machine
   (49 MB; the 83 MB `.tehsils-*.zip` is not needed).
3. Copy `project/media/floodwatch/` (26 MB), and `capacity/`, `flood_extents/`, `fire/`.
4. Restart the service. The board builds its forecast layers on first open; those come from
   ECMWF, GFS and Earth Engine, which are reachable from the internet and need no
   internal host.
5. Confirm with: Decision Board opens, the District tab shows population figures, and
   `/api/decision-board/tehsils/` answers 200.

What you cannot do on a server with no route to `172.18.7.35`: rebuild district exposure,
rebuild the villages file, or backfill FFD history. Those three are the whole of the
dependency, and all three are satisfied by copying files.

---

## 9. Where the code is

| Concern | File |
|---|---|
| Board document, levels, horizons, hazard list | `project/ncop_internal/decision_board.py` |
| District grid, exposure, area hazards | `project/ncop_internal/district_reports.py` |
| Tehsil drill-down | `project/ncop_internal/tehsil_profile.py` |
| Ground susceptibility lanes | `project/ncop_internal/board_susceptibility.py` |
| Alert inbox | `project/ncop_internal/board_inbox.py` |
| Method and citations | `project/ncop_internal/board_method.py` |
| Flood early warning, FFD store | `project/ncop_internal/flood_ews.py`, `flood_store.py` |
| Boundary tile fallback | `project/ncop_internal/boundary_tiles.py` |
| The dock, tabs, player, map painting | `frontend/src/modules/decision-board.js` |
| Dock styling | `frontend/src/styles/dashboard/_decision-board.css` |

Tests live in `project/ncop_internal/tests_board_*.py` and run with
`manage.py test ncop_internal`.
