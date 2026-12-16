# project/ncop_internal/tests_response_capacity.py
# ---------------------------------------------------------------------------
# Guards for the EW4All pillar 3 and 4 indicators (response_capacity.py).
#
# The riskiest thing this module does is assign 52,470 points to districts. If
# that assignment drifted, every warning-reach number would be wrong and
# nothing would look broken, so it is checked three ways: against the layer's
# own district labels, against known geography, and against the totals.
import json
import os
import pathlib

import numpy as np
from django.test import SimpleTestCase

from . import response_capacity as rc

_DOC = rc.load()
_SKIP = "capacity layers not built (manage.py build_response_capacity)"


class SettingsTests(SimpleTestCase):
    def test_layers_are_on_the_server_that_answers(self):
        # 172.18.7.35 is the primary GeoServer and was down through December
        # 2026; these layers live on .21, which is why they are reachable.
        self.assertIn("172.18.7.21", rc.GEOSERVER)
        self.assertTrue(rc.BTS_LAYER.startswith("telecom_infrastructure_global:"))
        self.assertTrue(rc.PDMA_LAYER.startswith("emergency_services_global:"))

    def test_at_risk_threshold_is_the_layers_upper_band(self):
        self.assertEqual(rc.AT_RISK_FROM, 3)

    def test_all_six_hazard_fields_are_read(self):
        self.assertEqual(set(rc.HAZARD_FIELDS), {
            "earthquake", "landslide", "riverine_flood", "smog", "drought", "heatwave"})
        for field in rc.HAZARD_FIELDS.values():
            self.assertTrue(field.startswith("hi_"), field)

    def test_occupied_kashmir_is_left_out_of_the_gap_findings(self):
        self.assertTrue(any("jammu kashmir" in x for x in rc.EXCLUDE))

    def test_the_mhvra_risk_index_is_not_touched(self):
        # Adding these to INFORM's Lack of Coping Capacity would move every
        # district's published risk score. That is NDMA's call, not this
        # module's, so it must not import or write mhvra.
        import ast
        src = pathlib.Path(__file__).with_name("response_capacity.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        # Comments and caveat text may name the MHVRA - they are what explains
        # the decision. What must not exist is an import or an attribute access.
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for n in node.names:
                    self.assertNotIn("mhvra", n.name.lower())
            elif isinstance(node, ast.Import):
                for n in node.names:
                    self.assertNotIn("mhvra", n.name.lower())
            elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                self.assertNotIn("mhvra", node.value.id.lower())


class DistrictAssignmentTests(SimpleTestCase):
    """district_of() is the hinge the whole module turns on."""

    def test_known_city_coordinates_land_in_the_right_district(self):
        from . import district_reports as dr
        names = [m["name"].strip().lower() for m in dr.raster()["meta"]]
        places = {"islamabad": (73.0479, 33.6844), "lahore": (74.3587, 31.5204),
                  "karachi": (67.0011, 24.8607), "peshawar": (71.5785, 34.0151),
                  "quetta": (67.0099, 30.1798)}
        lon = np.array([p[0] for p in places.values()])
        lat = np.array([p[1] for p in places.values()])
        got = rc.district_of(lon, lat)
        for (want, _), i in zip(places.items(), got):
            self.assertGreaterEqual(i, 0, want)
            self.assertIn(want, names[i], f"{want} landed in {names[i]}")

    def test_points_outside_pakistan_are_refused_not_snapped(self):
        # London, the mid-Atlantic and the South Pole must not be assigned to a
        # district. Silently snapping an out-of-range point would inflate a
        # border district's warning reach.
        lon = np.array([-0.1276, -30.0, 0.0, 200.0])
        lat = np.array([51.5072, 0.0, -89.0, 35.0])
        np.testing.assert_array_equal(rc.district_of(lon, lat), np.full(4, -1))

    def test_empty_input_is_handled(self):
        self.assertEqual(len(rc.district_of(np.array([]), np.array([]))), 0)

    def test_score_reads_dirty_values_as_zero(self):
        for bad in (None, "", "n/a", "abc", []):
            self.assertEqual(rc._score(bad), 0, repr(bad))
        self.assertEqual(rc._score("3"), 3)
        self.assertEqual(rc._score(4.0), 4)


class BuiltArtefactTests(SimpleTestCase):
    def setUp(self):
        if not _DOC:
            self.skipTest(_SKIP)

    def test_the_geometry_agrees_with_the_layers_own_district_labels(self):
        # The decisive independent check: the BTS layer carries its own
        # `district` text, which this module deliberately does not use. If the
        # grid assignment were wrong the two would not agree.
        self.assertGreater(_DOC["national"]["district_label_agreement"], 0.90)

    def test_almost_every_site_lands_in_a_district(self):
        nat = _DOC["national"]
        total = nat["bts_sites"] + nat["bts_sites_outside_any_district"]
        self.assertGreater(nat["bts_sites"] / total, 0.99)

    def test_every_array_is_the_same_length(self):
        D = _DOC["districts"]
        n = len(D["names"])
        for key in ("population", "bts_sites", "bts_per_100k_people", "operators",
                    "pdma_offices"):
            self.assertEqual(len(D[key]), n, key)
        for hz, v in D["bts_at_risk"].items():
            self.assertEqual(len(v), n, hz)

    def test_district_counts_sum_to_the_national_total(self):
        self.assertEqual(sum(_DOC["districts"]["bts_sites"]), _DOC["national"]["bts_sites"])
        self.assertEqual(sum(_DOC["districts"]["pdma_offices"]), _DOC["national"]["pdma_offices"])

    def test_at_risk_never_exceeds_the_sites_present(self):
        D = _DOC["districts"]
        for hz, v in D["bts_at_risk"].items():
            for name, at, sites in zip(D["names"], v, D["bts_sites"]):
                self.assertLessEqual(at, sites, f"{name}/{hz}")

    def test_operator_count_is_within_the_operators_seen(self):
        n_ops = len(_DOC["national"]["operators_seen"])
        self.assertGreaterEqual(n_ops, 4)
        for name, k in zip(_DOC["districts"]["names"], _DOC["districts"]["operators"]):
            self.assertLessEqual(k, n_ops, name)

    def test_occupied_kashmir_is_not_reported_as_a_coverage_gap(self):
        for name in _DOC["districts_with_no_bts_site"]:
            self.assertNotIn("Occupied", name)

    def test_single_operator_districts_are_really_single_operator(self):
        D = _DOC["districts"]
        idx = {n: i for i, n in enumerate(D["names"])}
        for name in _DOC["districts_with_one_operator"]:
            self.assertEqual(D["operators"][idx[name]], 1, name)

    def test_the_hazard_flag_coverage_is_reported_so_it_can_be_rechecked(self):
        # The point is not the value but that it is published: an earlier read
        # of 3,000 features got this badly wrong.
        share = _DOC["national"]["share_of_sites_with_no_hazard_flag"]
        self.assertGreaterEqual(share, 0.0)
        self.assertLessEqual(share, 1.0)

    def test_the_caveats_keep_the_honest_limits(self):
        blob = " ".join(_DOC["caveats"]).lower()
        self.assertIn("not coverage", blob, "a tower count must not be read as coverage")
        self.assertIn("mhvra", blob, "the untouched risk index must stay stated")
        self.assertIn("ndma", blob)

    def test_the_pillars_are_named(self):
        self.assertIn("3", _DOC["pillars"])
        self.assertIn("4", _DOC["pillars"])

    def test_the_file_is_small_enough_to_serve(self):
        self.assertLess(os.path.getsize(rc._path()), 256 * 1024)


class ReadingTests(SimpleTestCase):
    def setUp(self):
        if not _DOC:
            self.skipTest(_SKIP)

    def test_for_district_returns_a_whole_record(self):
        rec = rc.for_district(0)
        for key in ("district", "bts_sites", "bts_per_100k_people", "operators",
                    "pdma_offices", "at_risk"):
            self.assertIn(key, rec)

    def test_unknown_districts_are_refused(self):
        self.assertIsNone(rc.for_district(10_000))
        self.assertIsNone(rc.for_district(-1))

    def test_the_note_is_plain_and_carries_units(self):
        D = _DOC["districts"]
        i = max(range(len(D["names"])), key=lambda k: D["bts_sites"][k])
        note = rc.dissemination_note(i)
        self.assertIn("base station", note)
        self.assertIn("per 100,000 people", note)

    def test_a_district_with_no_reach_says_so_plainly(self):
        D = _DOC["districts"]
        zero = [i for i, v in enumerate(D["bts_sites"]) if v == 0]
        if not zero:
            self.skipTest("every district has a base station")
        self.assertIn("may not reach", rc.dissemination_note(zero[0]))

    def test_a_single_operator_district_is_called_out(self):
        D = _DOC["districts"]
        one = [i for i, v in enumerate(D["operators"]) if v == 1]
        if not one:
            self.skipTest("no single-operator district")
        self.assertIn("no fallback", rc.dissemination_note(one[0]))

    def test_load_is_cached_by_modification_time(self):
        self.assertIs(rc.load(), rc.load())

    def test_the_artefact_is_plain_json(self):
        with open(rc._path(), encoding="utf-8") as f:
            json.load(f)


class NoEarthEngineTests(SimpleTestCase):
    def test_the_module_never_touches_earth_engine(self):
        src = pathlib.Path(__file__).with_name("response_capacity.py").read_text(encoding="utf-8")
        for bad in ("ews_layers", "_ee(", "computePixels", "earthengine"):
            self.assertNotIn(bad, src, bad)
