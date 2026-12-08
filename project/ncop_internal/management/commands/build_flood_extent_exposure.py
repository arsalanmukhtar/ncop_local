"""manage.py build_flood_extent_exposure - who and what is inside each flood-extent polygon.

Reduces NCOP's 20 pre-computed flood-extent polygons (7 river systems x up to 3 severities)
onto the district grid and counts the population and infrastructure inside each one.

No Earth Engine and no new measurement: the extents are static local polygons and the per-pixel
exposure weights already exist. Run once; re-run only if the extent polygons themselves are
replaced. Never run from the web process.

    python manage.py build_flood_extent_exposure
    python manage.py build_flood_extent_exposure --force    # rebuild an existing file
"""
import os

from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Compute population and infrastructure inside each river flood-extent polygon."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true",
                            help="rebuild even if the cached file is already there")

    def handle(self, *args, **opts):
        from ncop_internal import district_reports as dr, flood_extent_exposure as fx

        path = fx._path()
        if os.path.exists(path) and not opts["force"]:
            self.stdout.write(f"already built: {path}\nUse --force to rebuild.")
            return

        self.stdout.write("reducing 20 flood extents onto the district grid...")
        doc = fx._build(log_to=lambda s: self.stdout.write(s))
        dr._atomic_json(path, doc)

        size = os.path.getsize(path) / 1e3
        self.stdout.write(self.style.SUCCESS(
            f"built {len(doc['extents'])} extents in {doc['seconds']}s "
            f"-> {path} ({size:.0f} kB); source: {', '.join(doc['sources_used'])}"))
