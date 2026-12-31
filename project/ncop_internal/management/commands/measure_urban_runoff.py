# project/ncop_internal/management/commands/measure_urban_runoff.py
# ---------------------------------------------------------------------------
# Reproduces every number in board_urban_runoff: does the IFS surface-runoff field carry an
# urban signal at the resolution the board reads it, and is a district even big enough to hold
# one?
#
# It reports slope BEFORE land use, deliberately. Measuring built-up share against runoff without
# holding terrain down gives -0.414 - large, wrong in sign, and an argument for building exactly
# the wrong lane. See board_urban_runoff.CONFOUND.
#
#   python manage.py measure_urban_runoff --runs 24 --start 2026-06-15 --end 2026-09-05
# ---------------------------------------------------------------------------

import json
import time
from datetime import timedelta

import numpy as np
from django.core.management.base import BaseCommand, CommandError

from ncop_internal import board_archive as bar
from ncop_internal import district_reports as dr
from ncop_internal import ews_layers as ews
from ncop_internal import flood_discharge as fd

# The Karachi division. Three of its districts do not carry the word "Karachi", so a substring
# match quietly measures four of the seven and calls the answer "Karachi".
KARACHI_DISTRICTS = {"Central Karachi", "East Karachi", "South Karachi", "West Karachi",
                     "Korangi", "Keamari", "Malir"}


class Command(BaseCommand):
    help = "Measure whether IFS surface runoff carries an urban signal at 0.25 degrees."

    def add_arguments(self, p):
        p.add_argument("--runs", type=int, default=24, help="archived 00Z runs to read")
        p.add_argument("--leads", type=int, default=3, help="lead days per run")
        p.add_argument("--start", default="2026-06-15")
        p.add_argument("--end", default="2026-09-05")
        p.add_argument("--min-rain", type=float, default=10.0,
                       help="district-days below this are dropped")
        p.add_argument("--flat-slope", type=float, default=1.0,
                       help="district mean slope, degrees, below which a district counts as flat")
        p.add_argument("--json", help="write the result to this path")
        p.add_argument("--dem", default="srtm", choices=("srtm", "cop30", "fabdem"),
                       help="which DEM the slope control is computed from. SRTM is a SURFACE "
                            "model and over-states slope in flat vegetated and built-up terrain, "
                            "which is exactly where this measurement lives - so the conclusion "
                            "must be checked against a bare-earth DEM before it is trusted.")

    def handle(self, *a, **o):
        ee = ews._ee()
        leads = int(o["leads"])
        out = self._measure(ee, o, leads)
        if o.get("json"):
            with open(o["json"], "w", encoding="utf-8") as f:
                json.dump(out, f, indent=2)
            self.stdout.write(f"wrote {o['json']}")

    # -- the geography, which needs no Earth Engine beyond one terrain read ---
    def _geography(self, ee, dem="srtm"):
        r = dr.raster()
        meta = r["meta"]
        nd = len(meta)
        d = np.asarray(r["d"])
        lat = np.asarray(r["lat"], dtype="float64")
        res = (lat.max() - lat.min()) / (r["shape"][0] - 1)
        px = (111.32 * res) * (111.32 * res * np.cos(np.radians(lat)))
        area = np.bincount(d, weights=px, minlength=nd)
        pair = np.asarray(dr.exposure()["built_up_km2"])
        built = np.bincount(d[pair[0].astype(np.int64)],
                            weights=np.asarray(pair[1], dtype="float64"), minlength=nd)
        share = built / np.maximum(area, 1e-9)
        ci = np.asarray(bar.cell_idx())
        starts, counts = np.asarray(r["starts"]), np.asarray(r["counts"])
        ncell = np.zeros(nd, dtype=int)
        for i in range(nd):
            sub = ci[starts[i]:starts[i] + counts[i]] if counts[i] else np.array([], dtype=int)
            ncell[i] = len(np.unique(sub[sub >= 0]))
        # SRTM includes canopy and rooftops. Measured 31 Dec 2026 over a 90 m Lahore box, SRTM
        # reports 2.14 deg of mean slope where FABDEM reports 0.22 - nearly ten times more - so
        # which DEM supplies the control is not a detail here.
        if dem == "cop30":
            base = ee.ImageCollection("COPERNICUS/DEM/GLO30").select("DEM").mosaic()
        elif dem == "fabdem":
            base = ee.ImageCollection("projects/sat-io/open-datasets/FABDEM").select("b1").mosaic()
        else:
            base = ee.Image("USGS/SRTMGL1_003").select("elevation")
        base = base.setDefaultProjection(crs="EPSG:4326", scale=30)
        slope_img = ee.Terrain.slope(base).rename("b0")
        g = dr._compute_stack(ee, [slope_img])
        slp = np.asarray(dr.district_mean_max(
            dr.pixel_values(np.asarray(g[0], dtype="float64"), bar.cell_idx()))[0])
        return meta, area, share, ncell, slp, ci

    def _measure(self, ee, o, leads):
        meta, area, share, ncell, slp, ci = self._geography(ee, o.get("dem", "srtm"))
        nd = len(meta)
        ec = dr._EC
        cell_km2 = (111.32 * ec["res"]) * (111.32 * ec["res"] * np.cos(np.radians(30.0)))
        self.stdout.write(self.style.MIGRATE_HEADING(
            "1. Can a district even hold a forecast cell?"))
        self.stdout.write(f"  one {ec['res']} degree cell at 30N = {cell_km2:.0f} km2")
        self.stdout.write(f"  districts smaller than one cell : {int((area < cell_km2).sum())} of {nd}")
        for k in (1, 2, 3, 5):
            self.stdout.write(f"  districts on {k} cell(s) or fewer : {int((ncell <= k).sum())}")
        self.stdout.write(f"  median cells per district : {int(np.median(ncell))}"
                          f"  (max {int(ncell.max())})")
        hb = share >= 0.05
        self.stdout.write(f"  districts over 5% built up : {int(hb.sum())}, of which "
                          f"{int((ncell[hb] <= 3).sum())} draw on 3 cells or fewer")
        order = np.argsort(-np.nan_to_num(share))
        self.stdout.write("  most built-up districts:")
        for i in order[:9]:
            self.stdout.write(f"    {meta[i]['name']:<22} {100 * share[i]:5.2f}%  "
                              f"{int(ncell[i]):3d} cell(s)  slope {slp[i]:4.1f} deg")

        runs = bar.runs(ee, int(o["runs"]), leads, start=o["start"], end=o["end"])
        if not runs:
            raise CommandError("no archived runs in that window")
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"2. Reading {len(runs)} runs, lead days 1-{leads}"))
        rain_l, ro_l, di_l = [], [], []
        t0 = time.time()
        for _ms, run in runs:
            frames = [{"date": (run.date() + timedelta(days=k - 1)).isoformat(), "time": None}
                      for k in range(1, leads + 1)]
            # Rain and runoff in ONE call, so the pair can never come from different runs.
            imgs = (dr._ecmwf_images(ee, "ecmwf_total_precip", frames, run)
                    + dr._ecmwf_images(ee, "ecmwf_runoff", frames, run))
            arr = [np.asarray(g, dtype="float64") for g in dr._compute_stack(ee, imgs)]
            for k in range(leads):
                rain_l.append(np.asarray(dr.district_mean_max(
                    dr.pixel_values(arr[k], ci))[0], dtype="float64"))
                ro_l.append(np.asarray(dr.district_mean_max(
                    dr.pixel_values(arr[leads + k], ci))[0], dtype="float64"))
                di_l.append(np.arange(nd))
        self.stdout.write(f"  {len(runs)} runs in {time.time() - t0:.0f} s")

        rain = np.concatenate(rain_l)
        ro = np.concatenate(ro_l)
        di = np.concatenate(di_l)
        sh, sl = share[di], slp[di]
        ok = (np.isfinite(rain) & np.isfinite(ro) & np.isfinite(sh) & np.isfinite(sl)
              & (rain > float(o["min_rain"])))
        ratio = np.where(ok, ro / np.maximum(rain, 1e-9), np.nan)
        self.stdout.write(self.style.MIGRATE_HEADING(
            f"3. Terrain FIRST, land use second (slope from {o.get('dem', 'srtm').upper()})"))
        flat = ok & (sl < float(o["flat_slope"]))
        c_naive = float(np.corrcoef(sh[ok], ratio[ok])[0, 1])
        c_slope = float(np.corrcoef(sl[ok], ratio[ok])[0, 1])
        c_flat = float(np.corrcoef(sh[flat], ratio[flat])[0, 1]) if flat.sum() > 10 else float("nan")
        self.stdout.write(f"  correlation(built-up, runoff/rain), ALL districts = {c_naive:+.3f}")
        self.stdout.write(f"  correlation(slope,    runoff/rain), ALL districts = {c_slope:+.3f}")
        self.stdout.write(f"  correlation(built-up, runoff/rain), FLAT only     = {c_flat:+.3f}"
                          f"   (n={int(flat.sum())})")
        if abs(c_naive) > 0.2 and abs(c_flat) < 0.1:
            self.stdout.write(self.style.WARNING(
                "  the uncontrolled correlation is terrain, not land use - do not report it alone"))

        self.stdout.write(self.style.MIGRATE_HEADING(
            "4. How much rain is in the sample at all?"))
        for thr in (10, 25, 40, 50, 75, 100):
            s = ok & (rain > thr)
            self.stdout.write(f"  over {thr:3d} mm : {int(s.sum()):5d} district-days"
                              f"  ({int((s & (sh >= 0.05)).sum())} over 5% built up)")
        self.stdout.write(f"  wettest district-day in the sample : {np.nanmax(rain[ok]):.1f} mm")
        if int((ok & (rain > 40)).sum()) == 0:
            self.stdout.write(self.style.WARNING(
                "  nothing above 40 mm: imperviousness barely separates below ~25 mm, so this "
                "sample CANNOT settle the high-rain case"))

        self.stdout.write(self.style.MIGRATE_HEADING(
            "5. Runoff per mm by rain band, flat districts, against NCOP own SCS-CN"))
        self.stdout.write(f"  {'band':<12}{'built-up':<10}{'n':>6}{'IFS':>9}{'CN=85':>9}{'CN=80':>9}")
        rows = []
        for lo, hi in ((10, 25), (25, 50), (50, 10 ** 9)):
            for blo, bhi, blab in ((0, 0.02, "<2%"), (0.02, 0.05, "2-5%"), (0.05, 1.0, ">5%")):
                s = flat & (rain >= lo) & (rain < hi) & (sh >= blo) & (sh < bhi)
                if not s.sum():
                    continue
                mr = float(rain[s].mean())
                row = {"band": f"{lo}-{hi if hi < 10 ** 9 else 999} mm", "built_up": blab,
                       "n": int(s.sum()), "ifs": round(float(np.nanmean(ratio[s])), 3),
                       "scs_cn85": round(fd.scs_runoff_depth_mm(mr, 85) / mr, 3),
                       "scs_cn80": round(fd.scs_runoff_depth_mm(mr, 80) / mr, 3)}
                rows.append(row)
                self.stdout.write(f"  {row['band']:<12}{blab:<10}{row['n']:>6}"
                                  f"{row['ifs']:>9.3f}{row['scs_cn85']:>9.3f}{row['scs_cn80']:>9.3f}")

        # Karachi division by NAME, not by substring: Korangi, Keamari and Malir are Karachi
        # districts that do not carry the word, and matching "Karachi" alone silently drops them
        # and then reports four districts as the whole city.
        kar = [i for i, m in enumerate(meta) if (m.get("name") or "").strip() in KARACHI_DISTRICTS]
        kd = int(sum(int((ok & (di == i)).sum()) for i in kar))
        self.stdout.write(self.style.MIGRATE_HEADING("6. Karachi"))
        found = {(meta[i].get("name") or "").strip() for i in kar}
        missing = sorted(KARACHI_DISTRICTS - found)
        self.stdout.write(f"  {len(kar)} of {len(KARACHI_DISTRICTS)} Karachi districts present"
                          + (f", absent from the boundary set: {', '.join(missing)}" if missing else ""))
        self.stdout.write(f"  {kd} district-days over {o['min_rain']:.0f} mm across them")
        if kd == 0:
            self.stdout.write(self.style.WARNING(
                "  a lane driven by this field would have published Normal in Karachi all season"))

        return {"cell_km2_at_30N": round(float(cell_km2)), "districts": nd,
                "smaller_than_one_cell": int((area < cell_km2).sum()),
                "on_one_cell": int((ncell <= 1).sum()),
                "on_three_or_fewer": int((ncell <= 3).sum()),
                "median_cells_per_district": int(np.median(ncell)),
                "over_5pct_built_up": int(hb.sum()),
                "corr_naive": round(c_naive, 3), "corr_slope": round(c_slope, 3),
                "corr_flat": round(c_flat, 3),
                "district_days": int(ok.sum()),
                "max_district_day_mm": round(float(np.nanmax(rain[ok])), 1),
                "bands": rows, "karachi_district_days": kd}
