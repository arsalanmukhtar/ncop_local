# project/ncop_internal/tests_board_insar.py
# ---------------------------------------------------------------------------
# Pins the InSAR / LiDAR / DEM availability audit. The job of these tests is to stop two things:
# someone building an InSAR layer on data that does not cover Pakistan, and someone swapping the
# DEM wholesale on the strength of a mountain comparison where all three DEMs agree.
# ---------------------------------------------------------------------------

import re
from django.test import SimpleTestCase

from ncop_internal import board_insar as bi


class TheDataDoesNotCoverPakistanTests(SimpleTestCase):

    def test_neither_operational_product_covers_pakistan(self):
        ops = [p for p in bi.PRODUCTS if p["product"].startswith(("European", "OPERA"))]
        self.assertEqual(len(ops), 2, "EGMS and OPERA DISP-S1 must both still be assessed")
        for p in ops:
            self.assertFalse(p["covers_pakistan"], f"{p['product']} coverage changed - reopen")

    def test_opera_disp_footprint_is_recorded_precisely(self):
        d = [p for p in bi.PRODUCTS if p["product"].startswith("OPERA")][0]
        self.assertIn("Panama", d["covers"], "the footprint must say where it stops")
        self.assertIn("http", d["cite"], "a coverage claim needs a checkable source")

    def test_licsar_covers_pakistan_but_is_not_a_velocity_layer(self):
        l = [p for p in bi.PRODUCTS if "LiCSAR" in p["product"]][0]
        self.assertTrue(l["covers_pakistan"])
        self.assertIn("but", l, "if it covers Pakistan, say why it still cannot be used")
        self.assertIn("INTERFEROGRAM", l["but"].upper())


class TheProbeIsValidatedNotJustNegativeTests(SimpleTestCase):
    """A list of absences proves nothing unless a known-good asset was probed the same way."""

    def test_the_probe_carries_controls(self):
        self.assertTrue(bi.EE_PROBE["controls_present"],
                        "absences are meaningless without controls")
        self.assertIn("OPERA/DSWX/L3_V1/S1", bi.EE_PROBE["controls_present"],
                      "the control should be an asset NCOP demonstrably reads")

    def test_more_candidates_were_probed_than_controls(self):
        self.assertGreater(len(bi.EE_PROBE["absent"]), len(bi.EE_PROBE["controls_present"]))

    def test_the_phase_problem_is_stated(self):
        """GRD is in Earth Engine; SLC is not. InSAR needs the phase GRD threw away."""
        self.assertIn("phase", bi.EE_PROBE["conclusion"].lower())
        self.assertIn("COPERNICUS/S1_SLC", bi.LIDAR_PROBE["absent"])


class TheLiteratureIsCreditedNotDismissedTests(SimpleTestCase):
    """This is a refusal on availability, not on merit, and the module must read that way."""

    CHECKABLE = re.compile(r"doi:|https?://|\(\d{4}\)")

    def test_three_pakistani_studies_are_cited_checkably(self):
        self.assertGreaterEqual(len(bi.LITERATURE), 3)
        for row in bi.LITERATURE:
            self.assertTrue(self.CHECKABLE.search(row["cite"]), f"not checkable: {row['cite'][:60]}")
            self.assertTrue(row["says"].strip(), "say what each study actually found")

    def test_the_verdict_blames_availability_not_the_evidence(self):
        v = bi.VERDICT.lower()
        self.assertIn("availability, not merit", v)

    def test_observed_velocity_is_a_reference_not_a_trigger(self):
        o = bi.OBSERVED_VELOCITY
        self.assertFalse(o["is_a_trigger"])
        self.assertEqual(len(o["kkh_corridor_mm_per_year"]), 2)
        self.assertLess(o["hunza_valley_vlos_mm_per_year"][0], 0,
                        "line-of-sight velocity is signed; a negative end must survive")

    def test_the_look_geometry_caveat_is_kept(self):
        self.assertIn("look", bi.OBSERVED_VELOCITY["note"].lower())


class LidarIsNotTerrainTests(SimpleTestCase):

    def test_gedi_is_present_and_its_limit_is_stated(self):
        self.assertTrue(any("GEDI02_A" in k for k in bi.LIDAR_PROBE["present"]))
        t = bi.LIDAR_PROBE["what_gedi_is_not"].lower()
        self.assertIn("footprint", t)
        self.assertTrue("canopy" in t and ("fuel" in t or "fire" in t),
                        "GEDI belongs to the fire lane, not the terrain lanes")

    def test_icesat2_is_recorded_as_absent(self):
        self.assertTrue(any("icesat2" in a for a in bi.LIDAR_PROBE["absent"]))


class TheDemFindingIsNarrowAndMeasuredTests(SimpleTestCase):
    """The useful result of the sweep - and the one most likely to be over-applied."""

    def test_the_mountains_show_no_reason_to_switch(self):
        m = [b for b in bi.DEM_MEASURED["boxes"] if "Karakoram" in b["box"]][0]
        self.assertLess(abs(m["cop30_slope"] - m["srtm_slope"]), 1.0,
                        "in the mountains the DEMs agree - do not disturb those lanes")
        self.assertLess(abs(m["fabdem_slope"] - m["srtm_slope"]), 1.0)

    def test_flat_ground_shows_a_large_disagreement(self):
        for name in ("Urban (Lahore)", "Indus plain (Sukkur)"):
            b = [x for x in bi.DEM_MEASURED["boxes"] if x["box"] == name][0]
            self.assertGreater(b["srtm_slope"], b["cop30_slope"],
                               f"{name}: SRTM must still over-state slope on flat ground")
            self.assertGreater(b["srtm_slope"], b["fabdem_slope"])

    def test_lahore_is_the_worst_case_and_is_quantified(self):
        b = [x for x in bi.DEM_MEASURED["boxes"] if x["box"] == "Urban (Lahore)"][0]
        self.assertGreater(b["srtm_slope"] / b["fabdem_slope"], 5,
                           "the Lahore ratio is the whole argument for a targeted swap")

    def test_fabdem_licence_is_flagged_as_ndma_decision(self):
        f = [d for d in bi.DEM_OPTIONS if "FABDEM" in d["asset"]][0]
        self.assertIn("NON-COMMERCIAL", f["licence"].upper())
        self.assertIn("ShareAlike", f["licence"])
        self.assertIn("licence_is_a_decision_for_ndma", f,
                      "a licence constraint is not an engineering call")

    def test_the_recommendation_is_targeted_not_wholesale(self):
        r = bi.RECOMMENDATION.lower()
        self.assertIn("do not swap the dem wholesale", r)
        self.assertIn("targeted", r)
        self.assertIn("flat", r)

    def test_it_records_that_the_bias_already_affected_a_conclusion(self):
        t = bi.DEM_MEASURED["it_already_bit_us"]
        self.assertIn("0.069", t, "the corrected correlation must be named here too")
        from ncop_internal import board_urban_runoff as bu
        self.assertEqual(bu.CONFOUND["corr_by_dem"]["cop30"]["corr"], 0.069,
                         "the two modules must quote the same corrected figure")

    def test_the_open_licence_dem_wins_where_they_agree(self):
        self.assertIn("openly licensed", bi.DEM_MEASURED["fabdem_buys_nothing_here"])


class ItStaysReopenableOnACheckableTestTests(SimpleTestCase):

    def test_the_reopen_check_names_the_probe_and_its_controls(self):
        c = bi.REOPEN_IF["check"]
        self.assertIn("controls", c, "re-probing without controls repeats the original error")

    def test_it_says_what_would_still_be_true(self):
        t = bi.REOPEN_IF["what_would_still_be_true"].lower()
        self.assertIn("static", t)

    def test_self_processing_is_costed_honestly(self):
        sp = bi.SELF_PROCESSING
        self.assertIn("SLC", sp["what_it_takes"])
        self.assertIn("GPU", sp["why_not_here"])
