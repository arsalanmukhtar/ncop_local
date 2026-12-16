# project/ncop_internal/management/commands/build_flood_history.py
# Builds Pakistan's observed flood history, 2000-2018, from the Global Flood
# Database (see flood_history.py for what it is and what it is not).
#
#   python manage.py build_flood_history [--force]
#
# One Earth Engine pass. Run it once; the collection does not change.
from django.core.management.base import BaseCommand, CommandError

from ncop_internal import district_reports as dr
from ncop_internal import flood_history as fh


class Command(BaseCommand):
    help = "Build the observed flood history (Global Flood Database) per district."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true",
                            help="rebuild even when a cached history already exists")

    def handle(self, *a, **o):
        if fh.load() and not o["force"]:
            doc = fh.load()
            self.stdout.write(f"already built {doc.get('built')} "
                              f"({doc.get('event_count')} events) - use --force to rebuild")
            return
        try:
            doc = fh._build(log_to=lambda s: self.stdout.write(s))
        except fh.HistoryUnavailable as e:
            raise CommandError(str(e)) from e
        dr._atomic_json(fh._path(), doc)
        nat = doc["national"]
        self.stdout.write(self.style.SUCCESS(
            f"wrote {fh._path()}\n"
            f"  {doc['event_count']} events, {len(doc['years_covered'])} years "
            f"({doc['years_covered'][0]}-{doc['years_covered'][-1]})\n"
            f"  {nat['observed_flooded_km2']:,.0f} km2 observed flooded; "
            f"{nat['share_of_observed_inside_an_envelope'] or 0:.0%} of it falls "
            f"inside one of NCOP's own flood extents\n"
            f"  built in {doc['seconds']} s"))
