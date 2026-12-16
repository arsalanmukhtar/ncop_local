"""Read Pakistan's road network from OpenStreetMap into NCOP's district exposure.

    python manage.py build_osm_roads                 # download the latest extract, then build
    python manage.py build_osm_roads --pbf PATH      # use an extract already on disk
    python manage.py build_osm_roads --keep          # keep the downloaded extract afterwards

About 160 MB to download and a single pass over the file. Monthly is enough: road geometry changes
slowly, and the web process only ever reads the small result. Nothing here touches Earth Engine.
"""

import logging
import os
import tempfile

from django.core.management.base import BaseCommand

log = logging.getLogger(__name__)


class Command(BaseCommand):
    help = "Build per-district road, unpaved-road and bridge exposure from an OpenStreetMap extract"

    def add_arguments(self, parser):
        parser.add_argument("--pbf", help="an .osm.pbf already on disk (skips the download)")
        parser.add_argument("--keep", action="store_true", help="keep the downloaded extract")
        parser.add_argument("--url", help="where to download the extract from")

    def handle(self, *args, **opts):
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        from ncop_internal import osm_roads

        pbf, downloaded = opts.get("pbf"), None
        if not pbf:
            pbf = downloaded = os.path.join(tempfile.gettempdir(), "ncop_pakistan-latest.osm.pbf")
            self.stdout.write(f"downloading {opts.get('url') or osm_roads.PBF_URL} ...")
            osm_roads.download(pbf, url=opts.get("url") or osm_roads.PBF_URL)
            self.stdout.write(f"  {os.path.getsize(pbf) / 1e6:.0f} MB")
        try:
            self.stdout.write("reading roads ...")
            res = osm_roads.build(pbf)
        finally:
            if downloaded and not opts.get("keep"):
                try:
                    os.remove(downloaded)
                except OSError:
                    pass
        t = res["totals"]
        self.stdout.write(self.style.SUCCESS(
            f"done in {res['seconds']:.0f}s: {res['roads_kept']:,} roads of {res['ways_read']:,} ways; "
            f"{t['roads_km']:,.0f} km of road, {t['roads_unpaved_km']:,.0f} km known unpaved, "
            f"{t['bridges']:,.0f} bridges"))
        self.stdout.write(
            f"Only {res['surface_tagged_pct']}% of those roads carry a surface tag in OpenStreetMap, so the "
            f"unpaved length is a floor (roads KNOWN to be unpaved), not the unpaved share of the network.")
        self.stdout.write("The district exposure file picks this up on its next rebuild "
                          "(or delete media/gefs/district_reports/_district_exposure_v2.npz to force one).")
