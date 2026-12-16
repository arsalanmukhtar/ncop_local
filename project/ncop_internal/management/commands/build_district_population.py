# project/ncop_internal/management/commands/build_district_population.py
# Rebuilds ONLY the per-district population overlay, from Earth Engine.
#
#   python manage.py build_district_population
#
# Deliberately separate from the rest of the district exposure: the other
# classes come from the GeoServer at 172.18.7.35, so they cannot be rebuilt
# while that host is down. Population comes from Earth Engine alone.
import json

import numpy as np
from django.core.management.base import BaseCommand

from ncop_internal import district_reports as dr


class Command(BaseCommand):
    help = "Build the per-district population overlay (WorldPop, scaled to the 2023 census)."

    def handle(self, *a, **o):
        self.stdout.write(f"source: {dr.POP_SOURCE}")
        pix, wts = dr.build_population()
        R = dr.raster()
        pop = np.bincount(R["d"][pix], weights=wts, minlength=R["n"])
        prov = {}
        for i, m in enumerate(R["meta"]):
            prov[m["province"]] = prov.get(m["province"], 0.0) + float(pop[i])
        self.stdout.write("\nprovince totals against the 2023 census:")
        for name, v in sorted(prov.items(), key=lambda x: -x[1]):
            c = dr.CENSUS_2023.get(name)
            note = f"  census {c:>13,}  {v / c:.4f}x" if c else "  (no CCI-approved census total)"
            self.stdout.write(f"  {name:42} {v:>14,.0f}{note}")
        self.stdout.write(f"  {'NATIONAL':42} {pop.sum():>14,.0f}")
        self.stdout.write(f"\nscale factors applied: {json.dumps(dr._POP_SCALE)}")
        dr._E["data"] = None          # drop the in-process cache so the next read picks it up
        self.stdout.write(self.style.SUCCESS(f"wrote {dr._population_path()}"))
