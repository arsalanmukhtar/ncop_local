# project/ncop_internal/management/commands/build_response_capacity.py
# Builds the EW4All pillar 3 and 4 indicators - warning reach and response
# capacity per district (see response_capacity.py).
#
#   python manage.py build_response_capacity [--force]
from django.core.management.base import BaseCommand, CommandError

from ncop_internal import district_reports as dr
from ncop_internal import response_capacity as rc


class Command(BaseCommand):
    help = "Build per-district warning reach (base stations) and response capacity (PDMA offices)."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="rebuild even if cached")

    def handle(self, *a, **o):
        if rc.load() and not o["force"]:
            self.stdout.write(f"already built {rc.load().get('built')} - use --force to rebuild")
            return
        try:
            doc = rc._build(log_to=lambda s: self.stdout.write(s))
        except rc.CapacityUnavailable as e:
            raise CommandError(str(e)) from e
        dr._atomic_json(rc._path(), doc)
        nat = doc["national"]
        self.stdout.write(self.style.SUCCESS(
            f"wrote {rc._path()}\n"
            f"  {nat['bts_sites']:,} base stations, {len(nat['operators_seen'])} operators, "
            f"{nat['pdma_offices']} disaster-authority offices\n"
            f"  {nat['districts_with_no_bts_site']} districts with no base station; "
            f"{nat['districts_with_one_operator']} served by a single operator; "
            f"{nat['districts_with_no_pdma_office']} with no office on record\n"
            f"  built in {doc['seconds']} s"))
