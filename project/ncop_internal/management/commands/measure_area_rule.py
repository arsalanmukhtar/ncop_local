# project/ncop_internal/management/commands/measure_area_rule.py
# ---------------------------------------------------------------------------
# Measures the 10% AREA rule against the district MEAN and the district WORST CELL, on real
# archived ECMWF IFS runs scored against ERA5-Land. See board_area_rule for the maths and for
# why each rule is graded on its own reading of truth.
#
# This is a MEASUREMENT, run by hand, never on a board build. It is the step board_accuracy's
# GRID_NOTE says has not been taken: "A district's level is the highest band covering at least
# 10% of it, which is a further step this check does not take."
#
# Cost: one computePixels request per run, carrying every lead day and its ERA5-Land truth as
# bands of one image - so cost scales with RUNS, not runs x leads.
#
#   python manage.py measure_area_rule --list
#   python manage.py measure_area_rule --hazard rain --runs 4 --leads 7
#   python manage.py measure_area_rule --hazard rain --runs 12 --leads 7 --json out.json
# ---------------------------------------------------------------------------

import json
import time
from datetime import datetime, timedelta, timezone

import numpy as np
from django.core.management.base import BaseCommand, CommandError

from ncop_internal import board_archive as bar
from ncop_internal import board_area_rule as ar
from ncop_internal import district_reports as dr

class Command(BaseCommand):
    help = "Measure NCOP's 10% area rule against a district-mean and a worst-cell rule."

    def add_arguments(self, p):
        p.add_argument("--hazard", default="rain", choices=sorted(bar.SPECS))
        p.add_argument("--runs", type=int, default=4, help="how many archived 00Z runs to score")
        p.add_argument("--leads", type=int, default=7, help="lead days per run")
        p.add_argument("--level", type=int, default=1, help="level that counts as an event")
        p.add_argument("--area-share", type=float, default=None, help="override AREA_SHARE")
        p.add_argument("--list", action="store_true", help="just list scoreable archived runs")
        p.add_argument("--json", default=None, help="write the full result here")
        # WHICH runs matters as much as how many. board_accuracy scores rain on MONSOON runs and
        # cold on WINTER runs for a measured reason: over a dry November rain scored 99.97%
        # "correct band" because forecasting nothing everywhere is almost always right. Without
        # these, a rain measurement here would repeat that mistake exactly.
        p.add_argument("--start", default=None, help="earliest run date, YYYY-MM-DD (use monsoon dates for rain)")
        p.add_argument("--end", default=None, help="latest run date, YYYY-MM-DD")
        p.add_argument("--sweep", action="store_true",
                       help="vary the forecast area share against a share-free truth (see board_area_rule.sweep)")
        p.add_argument("--truth", default="worst", choices=("worst", "mean"),
                       help="the share-free truth rule used by --sweep")

    # ----------------------------------------------------------------- main
    def handle(self, *a, **o):
        from ncop_internal import ews_layers as ews
        ee = ews._ee()
        hazard, leads = o["hazard"], o["leads"]
        cfg = bar.SPECS[hazard]
        spec = cfg["spec"]
        share = o["area_share"] if o["area_share"] is not None else 0.10

        runs = bar.runs(ee, o["runs"], leads, o.get("start"), o.get("end"))
        if o["list"]:
            self.stdout.write(f"{len(runs)} scoreable 00Z runs (ERA5-Land needs ~{bar.ERA5_LAG_DAYS} days):")
            for ms, run in runs:
                self.stdout.write(f"  {run:%Y-%m-%d %HZ}  ({ms})")
            return
        if not runs:
            raise CommandError(
                f"no archived 00Z run is old enough: ERA5-Land lags ~{bar.ERA5_LAG_DAYS} days and "
                f"{leads} lead days must also have passed")

        R = dr.raster()
        idx = bar.cell_idx()
        self.stdout.write(f"hazard {hazard} ({cfg['unit']}); {len(runs)} runs x {leads} lead days; "
                          f"{R['n']} districts; area share {share:g}")

        frames, per_lead, t0 = [], {}, time.time()
        for ms, run in runs:
            t1 = time.time()
            got = bar.pairs_for_run(ee, hazard, ms, run, leads, idx)   # ONE request per run
            took = time.time() - t1
            for lead, pair in got.items():
                frames.append(pair)
                per_lead.setdefault(lead, []).append(pair)
            self.stdout.write(f"  {run:%Y-%m-%d %HZ}: {2 * leads} bands in {took:.1f}s")

        res = ar.compare(frames, spec, at_level=o["level"], area_share=share)
        self.stdout.write(f"\nALL LEADS POOLED - event = level >= {o['level']}")
        self._table(res)

        by_lead = {}
        for lead in sorted(per_lead):
            by_lead[lead] = ar.compare(per_lead[lead], spec, at_level=o["level"], area_share=share)
        self.stdout.write("\nBY LEAD DAY (PSS - the one score the base rate does not flatter)")
        head = "  lead  " + "".join(f"{r:>12}" for r in ar.RULES)
        self.stdout.write(head)
        for lead in sorted(by_lead):
            cells = "".join(f"{(by_lead[lead][r]['pss'] if by_lead[lead][r]['pss'] is not None else float('nan')):>12.3f}"
                            for r in ar.RULES)
            self.stdout.write(f"  {lead:>4}  {cells}")

        if o["sweep"]:
            shares = [0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50]
            sw = ar.sweep(frames, spec, shares, truth_rule=o["truth"], at_level=o["level"])
            self.stdout.write(f"\nSHARE SWEEP - forecast share varied, truth held at the "
                              f"share-free {o['truth'].upper()} rule (base rate therefore fixed)")
            self.stdout.write(f"  {'share':>7}{'base':>8}{'raised':>8}{'POD':>8}{'FAR':>8}{'CSI':>8}{'PSS':>8}")
            for sh in shares:
                r = sw["by_share"][round(float(sh), 4)]
                f = lambda v: f"{v:>8.3f}" if isinstance(v, float) else f"{'-':>8}"
                mark = "  <- NCOP today" if abs(sh - 0.10) < 1e-9 else ""
                self.stdout.write(f"  {sh:>7.2f}{f(r['base'])}{f(r['raised'])}{f(r['pod'])}"
                                  f"{f(r['far'])}{f(r['csi'])}{f(r['pss'])}{mark}")
        x = ar.cross(frames, spec, at_level=o["level"], area_share=share)
        self.stdout.write("\nCROSS-CHECK - each forecast rule against each reading of truth (PSS)")
        self.stdout.write("  forecast \\ truth" + "".join(f"{r:>12}" for r in ar.RULES))
        for fr in ar.RULES:
            cells = "".join(
                f"{(x[f'{fr}_vs_{tr}']['pss'] if x[f'{fr}_vs_{tr}']['pss'] is not None else float('nan')):>12.3f}"
                for tr in ar.RULES)
            self.stdout.write(f"  {fr:>16}{cells}")

        self.stdout.write(self.style.WARNING(
            "\nREAD THE BASE RATE FIRST. A rule that fires more often buys detection with false "
            "alarms; POD and FAR are not comparable across rules without it. ERA5-Land is a "
            "reanalysis, not a gauge."))
        self.stdout.write(f"\ntotal {time.time() - t0:.1f}s, {len(runs)} Earth Engine pixel requests")

        if o["json"]:
            with open(o["json"], "w", encoding="utf-8") as fh:
                json.dump({"hazard": hazard, "level": o["level"], "area_share": share,
                           "runs": [r.isoformat() for _, r in runs], "leads": leads,
                           "pooled": res, "by_lead": by_lead, "cross": x}, fh, indent=2)
            self.stdout.write(f"wrote {o['json']}")

    def _table(self, res):
        self.stdout.write(f"  {'rule':<7}{'n':>9}{'base':>8}{'raised':>8}{'POD':>8}{'FAR':>8}{'CSI':>8}{'PSS':>8}")
        for r in ar.RULES:
            s = res[r]
            f = lambda v: f"{v:>8.3f}" if isinstance(v, float) else f"{'-':>8}"
            self.stdout.write(f"  {r:<7}{s['n']:>9}{f(s['base'])}{f(s['raised'])}"
                              f"{f(s['pod'])}{f(s['far'])}{f(s['csi'])}{f(s['pss'])}")
