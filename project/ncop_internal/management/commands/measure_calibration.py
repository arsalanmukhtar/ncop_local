# project/ncop_internal/management/commands/measure_calibration.py
# ---------------------------------------------------------------------------
# Fits a rolling bias correction on one period of archived runs and scores it on a LATER one.
#
# See board_calibration for why this is a bias correction and not the EMOS the upgrade plan asked
# for (NCOP has no ensemble spread anywhere to regress a variance on), and for why cold is the
# right field to try it on first.
#
# The train/test split is the point of the whole command. A correction fitted and scored on the
# same days has seen its own answer.
#
#   python manage.py measure_calibration --hazard cold --train 30 --test 12
# ---------------------------------------------------------------------------

import json
import time

from django.core.management.base import BaseCommand, CommandError

from ncop_internal import board_archive as bar
from ncop_internal import board_area_rule as ar
from ncop_internal import board_calibration as bc
from ncop_internal import district_reports as dr


class Command(BaseCommand):
    help = "Fit a rolling bias correction on archived runs and score it on a later period."

    def add_arguments(self, p):
        p.add_argument("--hazard", default="cold", choices=sorted(bar.SPECS))
        p.add_argument("--train", type=int, default=bc.WINDOW_DAYS, help="runs to FIT on")
        p.add_argument("--test", type=int, default=12, help="later runs to SCORE on")
        p.add_argument("--leads", type=int, default=7)
        p.add_argument("--level", type=int, default=1)
        p.add_argument("--start", default=None)
        p.add_argument("--end", default=None)
        p.add_argument("--gap", type=int, default=0,
                       help="runs to DISCARD between fitting and scoring, to age the correction. "
                            "ERA5-Land lags real time by about 8 days, so in production the "
                            "newest day a correction can be fitted on is already that old.")
        p.add_argument("--min-cell-days", type=int, default=bc.MIN_CELL_DAYS)
        p.add_argument("--json", default=None)

    def handle(self, *a, **o):
        from ncop_internal import ews_layers as ews
        import numpy as np
        ee = ews._ee()
        hazard, leads = o["hazard"], o["leads"]
        spec = bar.SPECS[hazard]["spec"]
        want = o["train"] + o["gap"] + o["test"]

        runs = bar.runs(ee, want, leads, o.get("start"), o.get("end"))
        if len(runs) < want:
            raise CommandError(
                f"need {want} scoreable runs ({o['train']} to fit + {o['gap']} discarded + "
                f"{o['test']} to score) but the "
                f"archive window gave {len(runs)}; widen --start/--end")

        by_date = {run.date(): (ms, run) for ms, run in runs}
        train_days, test_days = bc.split(sorted(by_date), window_days=o["train"])
        test_days = test_days[o["gap"]:][:o["test"]]
        if set(train_days) & set(test_days):
            raise CommandError("train and test overlap - refusing to report a fitted-on-itself gain")
        how = "score" if not o["gap"] else f"discard {o['gap']} then score"
        self.stdout.write(
            f"hazard {hazard} ({bar.SPECS[hazard]['unit']}); fit on {len(train_days)} runs "
            f"{train_days[0]}..{train_days[-1]}, {how} on {len(test_days)} runs "
            f"{test_days[0]}..{test_days[-1]}")

        idx, t0 = bar.cell_idx(), time.time()

        def gather(days, what):
            out = {}
            for i, d in enumerate(days, 1):
                ms, run = by_date[d]
                for lead, pair in bar.grids_for_run(ee, hazard, ms, run, leads).items():
                    out.setdefault(lead, []).append(pair)
                if i % 10 == 0 or i == len(days):
                    self.stdout.write(f"  {what}: {i}/{len(days)} runs")
            return out

        train = gather(train_days, "fit  ")
        nat = bc.fit_bias(train)
        cell = bc.fit_cell_bias(train, min_days=o["min_cell_days"])
        ratio = (bc.fit_cell_ratio(train, min_days=o["min_cell_days"])
                 if hazard in bar.RATIO_OK else {})

        self.stdout.write("\nFITTED ON THE TRAINING WINDOW (positive = forecast too WARM)")
        self.stdout.write(f"  {'lead':>5}{'n':>11}{'national':>10}{'MAE':>8}"
                          f"{'cells fitted':>14}{'cell bias p5..p95':>22}")
        for lead, sm in bc.bias_summary(train).items():
            b = cell.get(lead)
            if b is None:
                cov, spread = "-", "-"
            else:
                c = bc.cell_coverage(b)
                f = b[np.isfinite(b)]
                cov = f"{c['fitted']}/{c['cells']}"
                spread = f"{np.percentile(f, 5):+.2f} .. {np.percentile(f, 95):+.2f}"
            n = nat.get(lead)
            self.stdout.write(f"  {lead:>5}{sm['n']:>11,}"
                              f"{(f'{n:+.3f}' if n is not None else '-'):>10}{sm['mae']:>8.3f}"
                              f"{cov:>14}{spread:>22}")

        test = gather(test_days, "score")
        variants = {"raw": [], "national": [], "per-cell": []}
        if ratio:
            variants["per-cell x"] = []
        for lead, items in test.items():
            bn, bc_ = nat.get(lead), cell.get(lead)
            for fc, ob in items:
                o_px = dr.pixel_values(ob, idx)
                variants["raw"].append((dr.pixel_values(fc, idx), o_px))
                variants["national"].append((dr.pixel_values(bc.apply_bias(fc, bn), idx), o_px))
                variants["per-cell"].append((dr.pixel_values(bc.apply_cell_bias(fc, bc_), idx), o_px))
                if ratio:
                    rg = bc.apply_cell_ratio(fc, ratio.get(lead))
                    variants["per-cell x"].append((dr.pixel_values(rg, idx), o_px))

        scored = {k: ar.compare(v, spec, at_level=o["level"]) for k, v in variants.items()}
        err = {k: _err(v) for k, v in variants.items()}

        self.stdout.write(f"\nSCORED ON THE HELD-OUT PERIOD - event = level >= {o['level']}")
        self.stdout.write(f"  {'variant':<10}{'bias':>8}{'MAE':>8}   then by district rule:")
        for k in [v for v in ("raw", "national", "per-cell", "per-cell x") if v in variants]:
            e = err[k]
            self.stdout.write(f"  {k:<10}{e['bias']:>+8.3f}{e['mae']:>8.3f}")
            for rule in ar.RULES:
                sc, base = scored[k][rule], scored["raw"][rule]
                d = sc["csi"] - base["csi"]
                tail = "" if k == "raw" else f"   CSI {d:+.3f} vs raw"
                self.stdout.write(f"      {rule:<7}base {sc['base']:.3f}  raised {sc['raised']:.3f}  "
                                  f"POD {sc['pod']:.3f}  FAR {sc['far']:.3f}  CSI {sc['csi']:.3f}  "
                                  f"PSS {sc['pss']:.3f}{tail}")

        self.stdout.write(self.style.WARNING(
            "\nThe base rate is read off TRUTH, so it must not move between variants. If it does, "
            "something other than the forecast was corrected. And a gain in CSI with the base rate "
            "near one half is cheap: check that MAE fell too, or the correction is only buying "
            "detection by raising more alerts everywhere."))
        self.stdout.write(f"\ntotal {time.time() - t0:.1f}s, {len(runs)} Earth Engine pixel requests")

        if o["json"]:
            with open(o["json"], "w", encoding="utf-8") as fh:
                json.dump({"hazard": hazard, "national": nat,
                           "train": [str(d) for d in train_days],
                           "test": [str(d) for d in test_days],
                           "min_cell_days": o["min_cell_days"],
                           "cell_coverage": {str(k): bc.cell_coverage(v) for k, v in cell.items()},
                           "fit": bc.bias_summary(train),
                           "error": err, "scored": scored}, fh, indent=2)
            self.stdout.write(f"wrote {o['json']}")


def _err(pairs):
    """Plain bias and MAE of a variant, so a CSI gain can be checked against the field itself."""
    import numpy as np
    d = []
    for fc, ob in pairs:
        ok = np.isfinite(fc) & np.isfinite(ob)
        if ok.any():
            d.append(np.asarray(fc, np.float64)[ok] - np.asarray(ob, np.float64)[ok])
    a = np.concatenate(d)
    return {"bias": float(a.mean()), "mae": float(np.abs(a).mean()), "n": int(a.size)}
