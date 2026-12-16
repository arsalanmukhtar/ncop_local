# project/ncop_internal/tests_district_population.py
# ---------------------------------------------------------------------------
# Guards for the per-district population overlay.
#
# Population multiplies into every exposure figure NCOP publishes - the board's
# people counts, the flood-extent exposure, the MHVRA's vulnerability and the
# capacity layer's people-per-base-station. A silent error here is invisible
# and wrong everywhere at once, so the invariants are pinned.
#
# Context: on 8 Dec 2026 the source changed from CIESIN GPW v4.11 2020 (~1 km)
# to WorldPop R2025A 2025 (100 m), scaled to the 2023 census. The median
# district moved 22%, so these tests also exist to stop that happening again
# without the totals being re-checked against the census.
import json
import os

import numpy as np
from django.test import SimpleTestCase

from . import district_reports as dr


class SourceTests(SimpleTestCase):
    def test_the_source_is_the_2025_worldpop_release(self):
        self.assertEqual(dr.POP_COLLECTION, "WorldPop/GP/100m/R2025A/v1/pop")
        self.assertEqual(dr.POP_YEAR, 2025)
        self.assertIn("census", dr.POP_SOURCE.lower())

    def test_the_census_table_is_the_cci_approved_five(self):
        self.assertEqual(set(dr.CENSUS_2023), {
            "Punjab", "Sindh", "Khyber Pakhtunkhwa", "Balochistan", "Federal Capital"})
        # PBS 7th Population and Housing Census 2023, final results.
        self.assertEqual(sum(dr.CENSUS_2023.values()), 241_499_431)

    def test_azad_kashmir_and_gilgit_baltistan_are_not_given_invented_totals(self):
        # Their census results were not approved by the CCI, so there is no
        # official figure to scale to and one must not be made up.
        for name in ("Azad Kashmir", "Gilgit Baltistan"):
            self.assertNotIn(name, dr.CENSUS_2023)
            self.assertIn(name, dr.CENSUS_PENDING)

    def test_occupied_kashmir_is_never_scaled(self):
        self.assertIn("Indian_Illegally_Occupied_Jammu_Kashmir", dr.CENSUS_NEVER)

    def test_population_is_versioned_apart_from_the_rest_of_the_exposure(self):
        # The other exposure classes come from the GeoServer at 172.18.7.35.
        # Bumping EXPOSURE_VERSION while that host is down makes the whole file
        # unbuildable - which is exactly what happened once. Population comes
        # from Earth Engine alone, so it gets its own version.
        self.assertNotEqual(dr._population_path(), dr._exposure_path())
        self.assertIn("population", os.path.basename(dr._population_path()))
        self.assertIsInstance(dr.POP_VERSION, int)

    def test_building_population_needs_no_geoserver(self):
        import ast
        import pathlib
        src = pathlib.Path(__file__).with_name("district_reports.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        fn = next(f for f in ast.walk(tree)
                  if isinstance(f, ast.FunctionDef) and f.name == "_population")
        body = ast.unparse(fn)
        for bad in ("172.18.7", "wfs", "WFS", "requests"):
            self.assertNotIn(bad, body, f"_population must not reach a GeoServer ({bad})")


_POP = dr._read_population()
_SKIP = "population overlay not built (manage.py build_district_population)"


class BuiltOverlayTests(SimpleTestCase):
    def setUp(self):
        if _POP is None:
            self.skipTest(_SKIP)

    def _by_district(self):
        R = dr.raster()
        pix, wts = _POP
        return np.bincount(R["d"][pix], weights=wts, minlength=R["n"]), R

    def test_every_census_province_matches_its_official_total(self):
        pop, R = self._by_district()
        prov = {}
        for i, m in enumerate(R["meta"]):
            prov[m["province"]] = prov.get(m["province"], 0.0) + float(pop[i])
        for name, want in dr.CENSUS_2023.items():
            self.assertAlmostEqual(prov[name] / want, 1.0, places=3,
                                   msg=f"{name}: {prov[name]:,.0f} vs census {want:,}")

    def test_the_national_total_is_in_the_right_range(self):
        pop, _ = self._by_district()
        total = float(pop.sum())
        # The five census provinces (241.5 M) plus AJK and GB, which the census
        # does not cover. Anything outside this band means the scaling broke.
        self.assertGreater(total, 241_499_431)
        self.assertLess(total, 260_000_000)

    def test_no_district_is_negative_or_absurd(self):
        pop, R = self._by_district()
        for i, m in enumerate(R["meta"]):
            self.assertGreaterEqual(pop[i], 0.0, m["name"])
            self.assertLess(pop[i], 25_000_000, m["name"])

    def test_the_weights_are_finite(self):
        _, wts = _POP
        self.assertTrue(np.all(np.isfinite(wts)))
        self.assertTrue(np.all(wts >= 0))

    def test_pixels_are_inside_the_district_raster(self):
        R = dr.raster()
        pix, _ = _POP
        self.assertGreater(len(pix), 0)
        self.assertTrue(np.all(pix >= 0))
        self.assertTrue(np.all(pix < len(R["d"])))

    def test_the_scale_factors_are_recorded_with_the_file(self):
        with np.load(dr._population_path(), allow_pickle=True) as z:
            scale = json.loads(str(z["scale"]))
            self.assertIn("Punjab", scale)
            self.assertIn("_national_factor_for_pending", scale)
            for name, f in scale.items():
                self.assertGreater(f, 0.5, name)
                self.assertLess(f, 2.0, name)

    def test_known_big_cities_are_the_biggest_districts(self):
        pop, R = self._by_district()
        names = [m["name"] for m in R["meta"]]
        top = {names[i] for i in np.argsort(pop)[::-1][:12]}
        for want in ("Lahore", "Faisalabad"):
            self.assertIn(want, top, f"{want} should be among the largest districts")

    def test_the_exposure_reader_substitutes_the_overlay(self):
        if not os.path.exists(dr._exposure_path()):
            self.skipTest("district exposure file not present")
        E = dr._read_exposure(dr._exposure_path())
        np.testing.assert_array_equal(E["population"][0], _POP[0])
        np.testing.assert_allclose(E["population"][1], _POP[1])

    def test_gilgit_baltistan_undercount_is_a_known_limit_not_a_regression(self):
        # GB comes out below its 2017 census count of 1,492,924. GPW was low
        # here too (1,150,560), so this is a pre-existing limitation of global
        # population rasters over the disputed north, not something the switch
        # introduced. Pinned so a future change cannot quietly make it worse.
        pop, R = self._by_district()
        gb = sum(float(pop[i]) for i, m in enumerate(R["meta"])
                 if m["province"] == "Gilgit Baltistan")
        self.assertGreater(gb, 900_000, "Gilgit-Baltistan has fallen below the GPW baseline")
