# project/ncop_internal/management/commands/build_flood_observed.py
# ---------------------------------------------------------------------------
# Builds the board's observed surface-water reading and stores it.
#
# Run on a schedule, not per request: it costs about 1.3 s of Earth Engine time per district, so
# roughly three and a half minutes for all 163, plus one request to find which baseline windows
# carry images. The board reads the stored file and never computes this itself.
#
#   python manage.py build_flood_observed                 # the last 14 days
#   python manage.py build_flood_observed --from 2025-09-01 --to 2025-09-16
#   python manage.py build_flood_observed --top 15        # print the wettest districts
# ---------------------------------------------------------------------------

import time
from datetime import date, timedelta

from django.core.management.base import BaseCommand, CommandError

from ncop_internal import flood_observed as fo


class Command(BaseCommand):
    help = "Fit and store the board's observed surface-water reading from OPERA DSWx-S1."

    def add_arguments(self, p):
        p.add_argument("--from", dest="lo", default=None, help="window start, YYYY-MM-DD")
        p.add_argument("--to", dest="hi", default=None, help="window end, YYYY-MM-DD")
        p.add_argument("--days", type=int, default=fo.WINDOW_DAYS)
        p.add_argument("--top", type=int, default=10)
        p.add_argument("--force", action="store_true", help="rebuild even if the file is fresh")
        p.add_argument("--dry-run", action="store_true", help="measure but do not store")

    def handle(self, *a, **o):
        if not o["force"] and not o["dry_run"] and fo.is_fresh():
            age = fo.age_s() or 0
            self.stdout.write(f"still fresh ({age / 3600:.1f} h old), skipped - use --force")
            return
        hi = o["hi"] or str(date.today())
        lo = o["lo"] or str(date.fromisoformat(hi) - timedelta(days=o["days"]))
        if lo >= hi:
            raise CommandError(f"--from {lo} is not before --to {hi}")

        from ncop_internal import ews_layers as ews
        ee = ews._ee()
        t0 = time.time()
        wins = fo.baseline_windows(ee, lo)
        if not wins:
            self.stdout.write(self.style.WARNING(
                "no baseline windows before this date - the reading will carry water area but no "
                "'unusual' figure, because there is nothing to call it unusual against"))
        else:
            self.stdout.write(f"baseline: {len(wins)} sampled windows, "
                              f"{wins[0][0]} .. {wins[-1][0]}")

        doc = fo.measure(ee, lo, hi, windows=wins)
        rows = doc["districts"]
        if not rows:
            raise CommandError("no districts came back - refusing to store an empty reading")

        known = [r for r in rows if r["unusual_km2"] is not None]
        self.stdout.write(f"\n{lo} to {hi}: {len(rows)} districts, {time.time() - t0:.1f}s")
        self.stdout.write(f"  {'district':<26}{'water km2':>11}{'unusual km2':>13}{'observed':>11}")
        for r in rows[:o["top"]]:
            u = "-" if r["unusual_km2"] is None else f"{r['unusual_km2']:,.1f}"
            self.stdout.write(f"  {str(r['name'])[:26]:<26}{r['water_km2']:>11,.1f}{u:>13}"
                              f"{r['observed_km2']:>11,.0f}")
        if known:
            tot = sum(r["unusual_km2"] for r in known)
            hit = sum(1 for r in known if r["unusual_km2"] >= 1.0)
            self.stdout.write(f"  national unusual water {tot:,.0f} km2 across {hit} districts "
                              f"with at least 1 km2")
        self.stdout.write(self.style.WARNING(
            "\nObserved area is published per district on purpose: Sentinel-1 revisits every 6-12 "
            "days, so a district with little observed area has not been seen, which is NOT the "
            "same as having no water."))

        if o["dry_run"]:
            self.stdout.write("--dry-run, nothing stored")
            return
        self.stdout.write(self.style.SUCCESS(f"wrote {fo.save(doc)}"))
