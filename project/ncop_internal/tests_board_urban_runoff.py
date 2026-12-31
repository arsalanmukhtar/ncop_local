# project/ncop_internal/tests_board_urban_runoff.py
# ---------------------------------------------------------------------------
# Pins the urban-runoff audit. The point of these tests is not that the numbers are pretty - it is
# that nobody can quietly build the lane this measurement argues against, or quote the correlation
# that terrain produced, without a test going red.
# ---------------------------------------------------------------------------

import re
from django.test import SimpleTestCase

from ncop_internal import board_urban_runoff as bu
from ncop_internal import district_reports as dr
from ncop_internal import flood_discharge as fd


class TheCapabilityItSaysExistsActuallyExistsTests(SimpleTestCase):
    """Every "already built" claim is checked against the code, not taken on trust."""

    def test_the_runoff_lane_is_real_and_laddered(self):
        self.assertIn("ecmwf_runoff", dr.ECMWF, "the spec registry must still carry it")
        spec = dr.ECMWF["ecmwf_runoff"]
        self.assertEqual(spec["bounds"], [5, 10, 25, 50],
                         "the audit quotes these bounds; if they moved, requote them")
        self.assertEqual(spec["unit"], "mm")
        self.assertEqual(spec["value"], "mean")

    def test_the_runoff_lane_has_a_published_method_row(self):
        from ncop_internal import board_method as bm
        rows = [r for g in bm.CATALOG for r in (g.get("rows") or [])
                if "runoff" in (r.get("data") or "").lower()
                or "runoff" in (r.get("formula") or "").lower()]
        self.assertTrue(rows, "board_method must still document the runoff field")
        self.assertTrue(any("H-TESSEL" in (r.get("data") or "") for r in rows),
                        "the row must still name the land-surface scheme the audit discusses")

    def test_the_scs_cn_chain_is_real_and_carries_an_urban_curve_number(self):
        self.assertTrue(hasattr(fd, "scs_runoff_depth_mm"))
        self.assertEqual(fd._CN_RESIDENTIAL, 85,
                         "the audit compares IFS against TR-55 urban residential CN=85")

    def test_it_names_three_places_the_capability_already_lives(self):
        self.assertEqual(len(bu.ALREADY_BUILT), 3)
        for row in bu.ALREADY_BUILT:
            self.assertTrue(row["where"].strip(), "every claim must name where it lives")
            self.assertTrue(row["note"].strip())


class TerrainIsReportedBeforeLandUseTests(SimpleTestCase):
    """The confound that nearly produced a false finding stays on the record."""

    def test_the_naive_correlation_is_recorded_as_a_trap_not_a_result(self):
        c = bu.CONFOUND
        self.assertLess(c["naive_corr_built_up"], 0, "the uncontrolled number was NEGATIVE")
        self.assertGreater(c["corr_slope"], 0.5, "slope is what actually drove it")
        self.assertLess(abs(c["corr_built_up_flat_only"]), 0.2,
                        "holding terrain down must leave the built-up effect WEAK")
        self.assertGreater(c["corr_built_up_flat_only"], 0,
                           "and positive: a bare-earth control puts it in the direction physics "
                           "expects, which is why the verdict is not 'no signal'")

    def test_the_slope_control_comes_from_a_bare_earth_dem(self):
        """SRTM over-states slope over flat built-up ground - the terrain this is about."""
        by = bu.CONFOUND["corr_by_dem"]
        self.assertIn("srtm", by)
        self.assertIn("cop30", by)
        self.assertEqual(bu.CONFOUND["corr_built_up_flat_only"], by["cop30"]["corr"],
                         "the headline figure must be the bare-earth one, not the SRTM one")
        self.assertGreater(abs(by["cop30"]["corr"]), abs(by["srtm"]["corr"]),
                           "SRTM understated the residual effect; if that flips, remeasure")

    def test_fabdem_buys_nothing_so_the_open_licence_dem_is_used(self):
        """FABDEM is CC BY-NC-SA. It is only worth that cost if it changes an answer."""
        by = bu.CONFOUND["corr_by_dem"]
        self.assertEqual(by["fabdem"]["corr"], by["cop30"]["corr"],
                         "measured identical - so Copernicus GLO-30 is the right control")
        self.assertIn("licence", bu.CONFOUND["dem_lesson"].lower())

    def test_the_command_can_reproduce_each_dem(self):
        from ncop_internal.management.commands import measure_urban_runoff as cmd
        import inspect
        src = inspect.getsource(cmd)
        for dem in ("srtm", "cop30", "fabdem"):
            self.assertIn(dem, src, f"--dem {dem} must still be reproducible")
        self.assertIn("COPERNICUS/DEM/GLO30", src)

    def test_the_lesson_is_written_down(self):
        self.assertIn("terrain", bu.CONFOUND["lesson"].lower())

    def test_the_controlled_correlation_is_the_smaller_one(self):
        self.assertLess(abs(bu.CONFOUND["corr_built_up_flat_only"]),
                        abs(bu.CONFOUND["naive_corr_built_up"]),
                        "if these ever swap, the confound story is wrong and must be remeasured")


class TheMeasurementDoesNotOverclaimTests(SimpleTestCase):
    """The sample cannot settle the high-rain case, and the module must keep saying so."""

    def test_it_admits_the_sample_has_no_heavy_rain(self):
        r = bu.RAIN_IN_SAMPLE
        self.assertEqual(r["district_days_over_40mm"], 0)
        self.assertLess(r["max_district_day_mm"], 50)
        blob = (r["note"] + " " + bu.REOPEN_IF["why"]).lower()
        self.assertTrue(any(k in blob for k in ("cannot", "can not", "untested",
                                                "neither prove", "prove or disprove")),
                        "the module must say in words that the sample cannot settle this")

    def test_the_verdict_does_not_claim_there_is_no_urban_signal(self):
        v = bu.VERDICT.lower()
        self.assertNotIn("no urban signal", v)
        self.assertNotIn("carries no urban", v)

    def test_the_high_band_shows_the_signal_RISING_not_falling(self):
        band = [r for r in bu.FLAT_BY_RAIN_BAND if r["band"] == "25-50 mm"]
        self.assertEqual(len(band), 3)
        order = {r["built_up"]: r["ifs"] for r in band}
        self.assertLess(order["<2%"], order["2-5%"])
        self.assertLess(order["2-5%"], order[">5%"],
                        "where imperviousness separates, IFS runoff per mm RISES with built-up share")

    def test_the_small_n_is_not_hidden(self):
        for row in bu.FLAT_BY_RAIN_BAND:
            if row["band"] == "25-50 mm":
                self.assertLess(row["n"], 10, "these are tiny samples and must be shown as tiny")

    def test_the_scs_comparison_reproduces_from_ncop_own_function(self):
        """The SCS columns must be what flood_discharge actually computes, not transcribed."""
        for mm, cn, want in ((14.0, 85, 0.036), (14.0, 80, 0.002)):
            got = fd.scs_runoff_depth_mm(mm, cn) / mm
            self.assertAlmostEqual(got, want, places=3,
                                   msg=f"SCS at {mm} mm CN={cn} no longer gives {want}")

    def test_imperviousness_barely_separates_at_low_rain(self):
        """The reason the sample cannot answer the question, checked rather than asserted."""
        low = fd.scs_runoff_depth_mm(14.0, 85) / 14.0
        high = fd.scs_runoff_depth_mm(75.0, 85) / 75.0
        self.assertLess(low, 0.05)
        self.assertGreater(high, 0.4)


class ResolutionIsTheBindingLimitTests(SimpleTestCase):
    """A district smaller than a forecast cell has no urban-scale information to weight."""

    def test_the_cell_size_matches_the_grid_the_board_reads(self):
        import numpy as np
        res = dr._EC["res"]
        km2 = (111.32 * res) * (111.32 * res * np.cos(np.radians(30.0)))
        self.assertAlmostEqual(km2, bu.CELLS["cell_km2_at_30N"], delta=1.0,
                               msg="the published cell area must follow _EC, not a stale constant")

    def test_some_districts_are_smaller_than_one_cell(self):
        self.assertGreater(bu.CELLS["smaller_than_one_cell"], 0)
        self.assertGreaterEqual(bu.CELLS["on_one_cell"], 1)

    def test_the_most_built_up_district_is_the_worst_resolved(self):
        top = bu.BUILT_UP_SHARE[0]
        self.assertEqual(top["district"], "Central Karachi")
        self.assertEqual(top["cells"], 1,
                         "the whole argument rests on this: the most built-up district is one cell")

    def test_built_up_shares_are_ordered_and_plausible(self):
        shares = [r["share"] for r in bu.BUILT_UP_SHARE]
        self.assertEqual(shares, sorted(shares, reverse=True))
        for r in bu.BUILT_UP_SHARE:
            self.assertTrue(0 < r["share"] <= 1, f"{r['district']} share must be a fraction")
            self.assertGreaterEqual(r["cells"], 1)


class KarachiIsCountedWholeTests(SimpleTestCase):
    """A substring match on "Karachi" measures four districts and calls them the city."""

    def test_all_seven_karachi_districts_are_named(self):
        self.assertEqual(len(bu.KARACHI["districts"]), 7)
        for name in ("Korangi", "Keamari", "Malir"):
            self.assertIn(name, bu.KARACHI["districts"],
                          f"{name} is a Karachi district without the word in its name")

    def test_the_command_uses_the_same_seven(self):
        from ncop_internal.management.commands import measure_urban_runoff as cmd
        self.assertEqual(set(bu.KARACHI["districts"]), set(cmd.KARACHI_DISTRICTS),
                         "the module and the command must count the same city")

    def test_a_lane_would_have_been_silent_there(self):
        self.assertEqual(bu.KARACHI["district_days_over_10mm"], 0)


class DrainageDensityIsAlreadyHereAndAlreadyMeasuredTests(SimpleTestCase):
    """Raised as an objection, and it is answered by code that predates the question."""

    def test_drainage_density_is_a_real_ahp_factor(self):
        from ncop_internal import flood_ahp
        src = open(flood_ahp.__file__, encoding="utf-8", errors="replace").read()
        self.assertIn("drainage_density", src)
        self.assertTrue(hasattr(flood_ahp, "classify_riverine_drainage_density"),
                        "the terrain-conditioned split must still exist")

    def test_the_drainage_data_is_live_not_a_frozen_layer(self):
        from ncop_internal import flood_exposure
        src = open(flood_exposure.__file__, encoding="utf-8", errors="replace").read()
        self.assertIn('waterway', src, "drainage comes from a live OSM waterway query")
        self.assertIn("overpass", src.lower())

    def test_its_measured_skill_is_recorded_as_a_coin_toss(self):
        m = bu.DRAINAGE["measured_skill"]
        self.assertAlmostEqual(m["guddu_drainage_density_auc"], 0.49, places=2)
        self.assertLess(m["guddu_drainage_density_auc"], 0.55,
                        "if this ever improves, the conclusion must be revisited")

    def test_it_distinguishes_natural_drainage_from_storm_drain_capacity(self):
        t = bu.DRAINAGE["what_is_actually_missing"].lower()
        self.assertIn("capacity", t)
        self.assertIn("blockage", t)


class ThePakistaniEvidenceIsSpecificAndCheckableTests(SimpleTestCase):
    """NCOP citation policy: a citation a reader cannot check is not a citation."""

    #                 author+year          |  a URL             |  a named official document
    CHECKABLE = re.compile(r"\(\d{4}\)|https?://|Audit Year|Special Audit Report|Forecast User Guide")
    VAGUE = re.compile(r"^(various|several|multiple|standard|common)\b|"
                       r"(literature|studies|research)\s*$", re.I)

    def _cites(self):
        out = [bu.URBAN_TILE["cite"], bu.URBAN_TILE["caveat_cite"],
               bu.PAKISTAN_EVIDENCE["observed_extreme"]["cite"],
               bu.PAKISTAN_EVIDENCE["why_capacity_not_imperviousness"]["cite"]]
        return out

    def test_every_citation_is_checkable(self):
        for c in self._cites():
            self.assertTrue(self.CHECKABLE.search(c), f"not checkable: {c[:70]}")

    def test_no_citation_is_vague(self):
        for c in self._cites():
            self.assertIsNone(self.VAGUE.search(c.strip()), f"too vague: {c[:70]}")

    def test_the_pmd_figure_carries_its_disagreement(self):
        o = bu.PAKISTAN_EVIDENCE["observed_extreme"]
        self.assertIn("223.5", o["disputed"], "the competing depth must be stated")
        self.assertTrue(o["not_machine_verified"].strip(),
                        "say plainly that PMD blocked the fetch rather than implying it was read")

    def test_the_audit_findings_are_quoted_with_numbers(self):
        w = bu.PAKISTAN_EVIDENCE["why_capacity_not_imperviousness"]
        enc = w["encroachment_by_nullah_pct"]
        self.assertGreaterEqual(len(enc), 8)
        self.assertEqual(max(enc.values()), 75)
        self.assertEqual(min(enc.values()), 5)
        self.assertEqual(enc["Manzoor Colony Nullah"], 60)

    def test_the_spread_between_drains_is_the_argument(self):
        enc = bu.PAKISTAN_EVIDENCE["why_capacity_not_imperviousness"]["encroachment_by_nullah_pct"]
        self.assertGreaterEqual(max(enc.values()) / min(enc.values()), 10,
                                "a ten-fold-plus spread between drains in one city is the point")

    def test_the_observed_extreme_dwarfs_the_sample(self):
        a = bu.PAKISTAN_EVIDENCE["against_this_sample"]
        self.assertGreater(a["karachi_observed_one_day_mm"] / a["sample_max_district_day_mm"], 5,
                           "this ratio is why the verdict stays reopenable")
        self.assertEqual(a["sample_max_district_day_mm"], bu.RAIN_IN_SAMPLE["max_district_day_mm"],
                         "the two places that quote the sample maximum must agree")


class TheVerdictIsReopenableOnStatedTermsTests(SimpleTestCase):

    def test_the_reopen_condition_is_numeric_not_a_gesture(self):
        t = bu.REOPEN_IF["threshold"]
        self.assertTrue(re.search(r"\d+", t), "a reopen condition without a number is a wish")
        self.assertIn("50 mm", t)

    def test_it_says_what_would_still_not_change(self):
        t = bu.REOPEN_IF["what_would_still_not_change"].lower()
        self.assertIn("resolution", t)
        self.assertIn("one", t)

    def test_the_verdict_refuses_the_lane_and_the_weighting_separately(self):
        v = bu.VERDICT.lower()
        self.assertIn("do not build", v)
        self.assertIn("built-up share", v)


class NobodyCanQuietlyBuildTheLaneTests(SimpleTestCase):
    """Guards. If the board ever grows an urban lane, these fail and force a remeasurement."""

    def test_the_board_has_no_urban_hazard(self):
        from ncop_internal import decision_board as db
        hz = {h.lower() for h in db.HAZARDS}
        for banned in ("urban", "pluvial", "urban_flood"):
            self.assertNotIn(banned, hz,
                             f"a {banned!r} lane appeared - rerun measure_urban_runoff first")

    def test_built_up_is_not_used_to_scale_a_forecast_field(self):
        """built_up_km2 is EXPOSURE. If it starts multiplying a hazard grid, say why here."""
        src = open(dr.__file__, encoding="utf-8", errors="replace").read()
        for bad in ("built_up_km2 *", "* built_up_km2", "built_up_share *"):
            self.assertNotIn(bad, src, f"{bad!r} looks like built-up weighting a forecast field")

    def test_the_findings_list_stays_populated(self):
        self.assertGreaterEqual(len(bu.FINDINGS), 8)
        for f in bu.FINDINGS:
            self.assertGreater(len(f.strip()), 20)
