# Production artifacts: what git carries, and what it does not

Written for whoever deploys NCOP to the production box. It answers one question: after
`git pull`, is production complete, or does something still have to be copied by hand?

## The short answer

For the **road network**, nothing has to be copied any more. As of 29 December 2026 the two
files below are carried in the repository, so `git pull` is enough:

```
project/media/gefs/district_reports/_osm_road_points_v1.npz        8.2 MB
project/media/gefs/district_reports/_osm_road_points_meta_v1.json  1.0 MB
```

For **everything else under `project/media/`**, nothing is carried, and production rebuilds it
at runtime. That is deliberate and is explained below.

## Why these two are in git when nothing else in that folder is

`project/media/gefs/` is ignored wholesale because it holds 169 MB of runtime churn: GEFS run
frames, rendered forecast rasters, per-run values. None of it should be in a repository.

The road network sitting inside it is a different kind of file:

- **It is not reproducible.** Building it needs a 160 MB Geofabrik extract, and OpenStreetMap
  changes every day. Rebuilding on production gives a *different* network from the one that was
  tested, which is the opposite of what a deployment wants.
- **It is expensive.** The terrain pass is an Earth Engine job over 361,953 points and took
  1,328 s on a working quota. On a throttled one it takes considerably longer, and Earth Engine
  will put a noncommercial project into Restricted Mode for trying.
- **It barely changes.** Twice in December 2026, both times a deliberate decision about which
  road classes to sample.
- **It is small in context.** 9.2 MB against a pack that is already 1.22 GiB.

So it is version-controlled, and production runs the exact network that was tested here.

### The gitignore trap, if this ever needs changing

Git **will not re-include a file whose parent directory has been excluded.** The rule used to
read `project/media/gefs/` with a trailing slash, which excludes the directory itself; git then
never descends into it and a `!path/to/file` negation is never even consulted. It has to match
the *contents* instead, and every parent has to be re-included on the way down:

```gitignore
project/media/gefs/*
!project/media/gefs/district_reports/
project/media/gefs/district_reports/*
!project/media/gefs/district_reports/_osm_road_points_v1.npz
!project/media/gefs/district_reports/_osm_road_points_meta_v1.json
```

A negation written without that scaffolding fails **silently** - the file simply stays ignored
and `git add` says nothing. Check the result, do not assume it:

```bash
git status --porcelain -uall project/media/     # must list exactly the two files
git check-ignore -v project/media/gefs/district_reports/_area_terrain_v1.npz   # must still be ignored
```

There is also a **local** copy of these rules in `.git/info/exclude`, which does not travel with
the repository and is invisible to production. If a file is ignored and `.gitignore` says it
should not be, look there before concluding anything.

## If you ever do need to rebuild the network on production

Only do this if the extract genuinely needs refreshing. It replaces a tested artifact with an
untested one.

```bash
cd project
python manage.py build_osm_road_points --dry-run    # prints the class table, no Earth Engine
python manage.py build_osm_road_points              # 160 MB download + the terrain job
```

The write is atomic (`.tmp` then `os.replace`), so a failure part-way leaves the previous
network in place rather than a half-written file. Keep a copy of the old `.npz` and `.json`
anyway: the build is not reproducible, so a bad one cannot be undone by rebuilding.

## Everything else production rebuilds by itself

| Artifact | Built by | Notes |
|---|---|---|
| District exposure | runtime, on demand | 30-day age limit triggers a rebuild, but a file that exists is **always** served even when stale - see `EXPOSURE_MAX_AGE_S` |
| District reports, forecast rasters | runtime, per run | ephemeral by design |
| Terrain caches (`_road_terrain_*.npz`) | runtime | keyed by point set, so they accumulate - never commit these |
| Tehsil boundaries (79 MB zip) | first request | a download cache |

## Known gap, not caused by any deployment

`place` and `hi_landslide` are `-1` for every point in the local road network, on the
14 December build as well as the 29 December one. `gcop:settlements` on **172.18.7.35** has been
unreachable throughout, so the local network has never carried place names. The national network
has them. Nothing in a deployment fixes this; the GeoServer has to come back.

## Artifacts that need a SCHEDULE, not a pull and not a runtime rebuild

Added 31 December 2026. These two are unlike everything above: nothing builds them on demand,
so if no job runs them they are simply never there, and the board carries on without them
**silently**. That silence is deliberate - the alternative is a board that refuses to load
because a satellite reading is missing - but it does mean an unscheduled production box loses a
feature with no error anywhere to tell you so.

| Artifact | Command | Cadence | If it never runs |
|---|---|---|---|
| `_flood_observed_v1.json` (14 kB) | `python manage.py build_flood_observed` | daily | The river-flood entries lose the observed-water note. Nothing else changes. |
| `_calibration_cold_v1.npz` (112 kB) | `python manage.py build_calibration --hazard cold` | **do not schedule yet** | Nothing. See below. |

### The observed-water reading

```bash
cd project
python manage.py build_flood_observed --dry-run   # prints the districts, stores nothing
python manage.py build_flood_observed             # ~145 s, 163 districts, Earth Engine
```

It reads OPERA DSWx-S1 over the last 14 days and is **stale after 3 days**
(`flood_observed.MAX_AGE_S`). Stale does not hide the reading - a stored reading is always
served, the same rule district exposure follows - it marks it `stale: true` so the board can say
the radar has not been read recently rather than implying it has.

It is not in git because it is a *daily* reading. A committed copy would be stale on arrival and
would keep claiming a fortnight that had already passed. 145 s of Earth Engine a day is far
cheaper than shipping yesterday's satellite pass as today's.

### The cold calibration, and why not to schedule it

`build_calibration` works and its artifact is measured (national MAE 2.68 -> 1.67 degC on
held-out days), but `board_calibration.ENABLED` is an **empty tuple**, so the board applies
nothing and the file is inert. The reason is consistency, not doubt: `ews_layers.build_cold`
renders the cold raster independently inside Earth Engine, and correcting only the board's copy
would put the map and the figures up to 25 degC apart in Gilgit-Baltistan. Enabling it needs the
fitted grid uploaded to Earth Engine as an asset first. Until then, running the command on
production spends an hour of quota to produce a file nothing reads.
