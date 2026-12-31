# project/ncop_internal/management/commands/build_calibration.py
# ---------------------------------------------------------------------------
# Fits the board's per-cell forecast correction from the archive and stores it.
#
# Separate from measure_calibration on purpose: that command exists to GRADE a correction on
# held-out days and prints a verdict, this one exists to PRODUCE the file the board reads. They
# share board_archive and board_calibration, so the thing graded and the thing shipped are fitted
# by the same code.
#
#   python manage.py build_calibration                 # every hazard that has a method
#   python manage.py build_calibration --hazard cold
#
# Costs one Earth Engine pixel request per run in the window (about 30), and roughly 60 s.
# ---------------------------------------------------------------------------

import time

from django.core.management.base import BaseCommand

from ncop_internal import board_archive as bar
from ncop_internal import board_calibration as bc


class Command(BaseCommand):
    help = "Fit and store the board's per-cell forecast correction."

    def add_arguments(self, p):
        p.add_argument("--hazard", default=None, choices=sorted(bar.SPECS),
                       help="default: every hazard in board_archive.SPECS")
        p.add_argument("--runs", type=int, default=bc.WINDOW_DAYS)
        p.add_argument("--leads", type=int, default=7)
        p.add_argument("--min-cell-days", type=int, default=bc.MIN_CELL_DAYS)
        p.add_argument("--force", action="store_true", help="refit even if the file is still fresh")

    def handle(self, *a, **o):
        from ncop_internal import ews_layers as ews
        ee = ews._ee()
        hazards = [o["hazard"]] if o["hazard"] else sorted(bar.SPECS)
        for hazard in hazards:
            t0 = time.time()
            if not o["force"] and bc.is_fresh(hazard):
                self.stdout.write(f"{hazard}: still fresh, skipped (use --force to refit)")
                continue
            try:
                runs = bar.runs(ee, o["runs"], o["leads"])
            except Exception as exc:
                self.stderr.write(f"{hazard}: could not read the archive ({exc})")
                continue
            if len(runs) < o["runs"]:
                self.stdout.write(self.style.WARNING(
                    f"{hazard}: only {len(runs)} of {o['runs']} runs available; fitting on those"))
            if not runs:
                self.stderr.write(f"{hazard}: no scoreable runs, nothing written")
                continue
            train = {}
            for i, (ms, run) in enumerate(runs, 1):
                for lead, pair in bar.grids_for_run(ee, hazard, ms, run, o["leads"]).items():
                    train.setdefault(lead, []).append(pair)
                if i % 10 == 0 or i == len(runs):
                    self.stdout.write(f"  {hazard}: {i}/{len(runs)} runs")
            how = "ratio" if hazard in bar.RATIO_OK else "bias"
            fit = (bc.fit_cell_ratio(train, min_days=o["min_cell_days"]) if how == "ratio"
                   else bc.fit_cell_bias(train, min_days=o["min_cell_days"]))
            if not fit:
                self.stderr.write(f"{hazard}: fitted nothing, nothing written")
                continue
            meta = {
                "hazard": hazard, "how": how, "leads": sorted(fit),
                "runs": sorted(str(r.date()) for _, r in runs),
                "min_cell_days": o["min_cell_days"],
                "coverage": {str(k): bc.cell_coverage(v) for k, v in fit.items()},
            }
            path = bc.save_cells(hazard, fit, meta)
            cov = bc.cell_coverage(fit[sorted(fit)[0]])
            self.stdout.write(self.style.SUCCESS(
                f"{hazard}: {how} for {len(fit)} leads, {cov['fitted']}/{cov['cells']} cells "
                f"({cov['share']:.0%}), {len(runs)} runs, {time.time() - t0:.1f}s -> {path}"))
            if hazard not in bc.ENABLED:
                self.stdout.write(self.style.WARNING(
                    f"  note: {hazard} is NOT in board_calibration.ENABLED, so the board will not "
                    f"apply this file. See the comment there for why."))
