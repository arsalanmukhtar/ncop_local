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

Three smaller files under `project/media/` were already carried before this, and still are:

```
project/media/mhvra/gem_pga475_pakistan.tif                        812 KB   GEM seismic hazard,
                                                                            read by build_mhvra
project/media/imported_rasters/1786429953549_dwd_..._preview.png    708 KB   raster-import previews
project/media/imported_rasters/1786429986560_dwd_..._preview.png    708 KB
```

Everything ELSE under `project/media/` - 276 files, about 168 MB - is not carried, and
production rebuilds it at runtime. That is deliberate and is explained below. To see the
split for yourself on any branch:

```bash
git ls-files project/media/                                   # what git delivers: 5 files
git ls-files --others --ignored --exclude-standard project/media/gefs/ | wc -l   # rebuilt: 276
```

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
