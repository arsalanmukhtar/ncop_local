"""manage.py build_mhvra - rebuild the district MHVRA (about 70 small Earth Engine requests, ~20 min).
Run it monthly from a scheduled job in production, so the web process never does this work."""
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = "Rebuild the district Multi-Hazard Vulnerability and Risk Assessment (mhvra.json)."

    def handle(self, *args, **opts):
        from ncop_internal import district_reports as dr, mhvra
        doc = mhvra._build()
        dr._atomic_json(mhvra._path(), doc)
        self.stdout.write(f"MHVRA built for {len(doc['districts'])} districts -> {mhvra._path()}")
