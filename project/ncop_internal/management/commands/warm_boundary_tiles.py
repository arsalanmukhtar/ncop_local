"""Seed NCOP's boundary tile cache from whichever GeoServer is answering.

The cache fills by itself as people use the map, but only for tiles somebody has already looked
at - which is no use on the day both boundary servers are down. Run this once while at least one
of them is up and the fallback can draw the country without either of them.

Boundaries are static, so this never needs repeating unless the source geometry is replaced.

    python manage.py warm_boundary_tiles                 # zoom 0-8, every boundary layer
    python manage.py warm_boundary_tiles --max-zoom 10   # finer, and much larger
    python manage.py warm_boundary_tiles --layers district_boundary --max-zoom 11

Zoom 8 is the default because Mapbox over-zooms past a source's own maximum: the boundaries stay
on screen at every zoom level, drawn from the deepest tile that exists, just with less detail
than the live server would give. That is the right trade for a last-resort tier - the tehsil layer
alone is about 195 kB a tile at low zoom, so each extra level costs roughly four times the disk.
"""

import math
import time

import requests
from django.core.management.base import BaseCommand

from ...boundary_tiles import (LAYERS, get_tile, record_seeded, status, tile_path,
                               MISS_SUFFIX)
import os

# The boundary layers' own published extent, which is the same on both servers. Includes Jammu &
# Kashmir, which is why it reaches 79.4 E.
BBOX = (60.7795, 23.7445, 79.3996, 37.1575)


def _xyz_range(z, bbox=BBOX):
    """The XYZ tile columns and rows covering a lon/lat box at one zoom."""
    west, south, east, north = bbox
    n = 1 << z

    def col(lon):
        return int((lon + 180.0) / 360.0 * n)

    def row(lat):
        rad = math.radians(max(min(lat, 85.05112878), -85.05112878))
        return int((1.0 - math.asinh(math.tan(rad)) / math.pi) / 2.0 * n)

    x0, x1 = col(west), col(east)
    y0, y1 = row(north), row(south)          # north is the smaller row in XYZ
    return range(max(x0, 0), min(x1, n - 1) + 1), range(max(y0, 0), min(y1, n - 1) + 1)


def seeded_at_least(z):
    """True when the cache already claims every zoom below `z`, so extending it is continuous."""
    from ...boundary_tiles import seeded_depth

    return seeded_depth() >= z - 1


class Command(BaseCommand):
    help = "Download Pakistan's boundary vector tiles into NCOP's own cache."

    def add_arguments(self, parser):
        parser.add_argument("--max-zoom", type=int, default=8,
                            help="deepest zoom to seed (default 8; each level is ~4x the disk)")
        parser.add_argument("--min-zoom", type=int, default=0)
        parser.add_argument("--layers", nargs="*", default=list(LAYERS),
                            help=f"which layers to seed (default all of {', '.join(LAYERS)})")
        parser.add_argument("--force", action="store_true",
                            help="refetch tiles already on disk")

    def handle(self, *args, **opts):
        layers = [L for L in opts["layers"] if L in LAYERS]
        bad = [L for L in opts["layers"] if L not in LAYERS]
        if bad:
            self.stderr.write(f"ignoring unknown layer(s): {', '.join(bad)}")
        if not layers:
            self.stderr.write("nothing to do: no known layer selected")
            return

        # The TMS scheme the frontend uses flips Y, but the cache is keyed by whatever the
        # frontend asks for, so the tiles are seeded in the same TMS convention.
        t0 = time.time()
        session = requests.Session()
        got = empty = skipped = failed = 0
        for layer in layers:
            for z in range(opts["min_zoom"], opts["max_zoom"] + 1):
                xs, ys = _xyz_range(z)
                n = 1 << z
                for x in xs:
                    for y in ys:
                        tms_y = n - 1 - y          # the frontend requests TMS, so cache TMS
                        if not opts["force"] and (
                            os.path.exists(tile_path(layer, z, x, tms_y))
                            or os.path.exists(tile_path(layer, z, x, tms_y) + MISS_SUFFIX)
                        ):
                            skipped += 1
                            continue
                        body, src = get_tile(layer, z, x, tms_y, session=session)
                        if body is None:
                            failed += 1
                        elif body:
                            got += 1
                        else:
                            empty += 1
                self.stdout.write(
                    f"  {layer} z{z}: {len(xs)}x{len(ys)} tiles  "
                    f"[{got} held data, {empty} empty, {skipped} already cached, {failed} failed]"
                )
        # Record how deep the cache now reaches, so the frontend can tell the user honestly
        # where the boundaries will thin out if it ever has to fall back to this cache. Only
        # recorded when a complete range was seeded from zoom 0.
        if opts["min_zoom"] == 0 or seeded_at_least(opts["max_zoom"]):
            record_seeded(opts["max_zoom"], layers)
        s = status()
        self.stdout.write(self.style.SUCCESS(
            f"seeded in {time.time() - t0:.0f}s - {s['tiles_cached']} tiles, "
            f"{s['megabytes']} MB on disk; last upstream used: {s['last_upstream']}"
        ))
        self.stdout.write(f"cache now claims zoom 0-{s['max_cached_zoom']} for the fallback")
        if failed:
            self.stderr.write(
                f"{failed} tile(s) could not be fetched from any boundary server. "
                "Re-run this when one of them is back; already-cached tiles are skipped."
            )
