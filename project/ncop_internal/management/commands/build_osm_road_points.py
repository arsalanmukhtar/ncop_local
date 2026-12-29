"""Build the ratable local road network from the monthly OpenStreetMap extract.

  --dry-run   measure the kilometres of every highway class and stop. No Earth Engine call, no
              sampling, no file written. This is how the class cut-off in osm_road_points.KEEP is
              checked against the data instead of assumed.
  --pbf FILE  use an extract already on disk instead of downloading 160 MB again.
  --keep-pbf  do not delete a downloaded extract afterwards.
"""
import os
import tempfile
import time

from django.core.management.base import BaseCommand

from ncop_internal import osm_road_points as orp
from ncop_internal import osm_roads


class Command(BaseCommand):
    help = "Sample Pakistan's trunk/primary/secondary/tertiary roads into a ratable point network."

    def add_arguments(self, parser):
        parser.add_argument("--pbf", default=None, help="an .osm.pbf already on disk")
        parser.add_argument("--dry-run", action="store_true",
                            help="measure the classes and stop; nothing is written")
        parser.add_argument("--keep-pbf", action="store_true",
                            help="keep a downloaded extract instead of deleting it")

    def handle(self, *args, **o):
        pbf, downloaded = o["pbf"], None
        if not pbf:
            pbf = downloaded = os.path.join(tempfile.gettempdir(),
                                            f"pakistan-{int(time.time())}.osm.pbf")
            self.stdout.write(f"downloading {osm_roads.PBF_URL} -> {pbf}")
            t0 = time.time()
            # osm_roads.download() returns the PATH it wrote, not a byte count - this divided a
            # str by 1e6 and died AFTER pulling 160 MB, so the download path of this command had
            # never actually completed. The extract itself was fine; only the progress line was.
            osm_roads.download(pbf)
            self.stdout.write(f"  {os.path.getsize(pbf) / 1e6:.0f} MB in {time.time() - t0:.0f} s")
        try:
            if o["dry_run"]:
                m = orp.measure(pbf)
                self.stdout.write(f"\nread {m['ways_read']:,} ways in {m['seconds']:.0f} s\n")
                self.stdout.write(f"{'class':24s}{'km':>12s}{'ways':>10s}  kept")
                for cls, km in m["km_by_class"].items():
                    kept = "yes" if cls in m["kept_classes"] else ""
                    self.stdout.write(f"{cls:24s}{km:>12,.0f}{m['ways_by_class'][cls]:>10,}  {kept}")
                self.stdout.write(
                    f"\nkept {m['kept_km']:,.0f} km of {m['all_vehicle_km']:,.0f} km of vehicle "
                    f"road = {100 * m['kept_km'] / max(m['all_vehicle_km'], 1):.1f}%")
                self.stdout.write(
                    f"at a {orp.STEP_KM} km step that is about {m['points_at_step']:,} points "
                    f"(the national network is 66,737)")
                return
            r = orp.build(pbf)
            self.stdout.write(self.style.SUCCESS(
                f"built {r['points']:,} points on {r['roads']:,} roads, {r['km']:,.0f} km, "
                f"in {r['seconds']:.0f} s (extract {r['extract_seconds']:.0f} s, "
                f"terrain {r['terrain_seconds']:.0f} s)"))
        finally:
            if downloaded and not o["keep_pbf"] and os.path.exists(downloaded):
                os.remove(downloaded)
