"""Tests for board_area_rule.py: the 10% area rule measured against its alternatives."""
import inspect
import os
from unittest import mock

import numpy as np
from django.test import SimpleTestCase

from . import board_area_rule as ar
from . import district_reports as dr

RAIN = {k: v for k, v in dr.RAIN.items() if k != "exposure_from"}
COLD = {k: v for k, v in dr.MINTEMP.items() if k != "exposure_from"}


def _fixture(n=4, per=25):
    """n districts of `per` pixels each, so a 10% share is a real threshold."""
    d = np.repeat(np.arange(n), per).astype(np.int32)
    return {"meta": [{"name": f"D{i}"} for i in range(n)], "d": d, "n": n,
            "counts": np.full(n, per), "starts": np.arange(0, n * per, per),
            "pos": np.arange(n * per, dtype=np.int32), "shape": (n, per),
            "lon": np.zeros(n * per, np.float32), "lat": np.zeros(n * per, np.float32)}


class TheAreaRuleIsTheBoardsOwnRule(SimpleTestCase):
    """The measurement is worthless unless the rule under test IS the rule that ships."""

    def setUp(self):
        p = mock.patch.dict(dr._R, {"data": _fixture()})
        p.start()
        self.addCleanup(p.stop)

    def test_it_reproduces_frame_record_exactly(self):
        rng = np.random.default_rng(7)
        for spec, gen in ((RAIN, lambda k: rng.gamma(0.6, 40, k)),
                          (COLD, lambda k: rng.normal(3, 8, k))):
            for _ in range(150):
                v = gen(100).astype(np.float32)
                v[rng.random(100) < 0.05] = np.nan
                mine = ar.district_levels(v, spec)["area"]
                theirs = np.array(dr.frame_record(v, spec)["level"], np.int16)
                k = mine >= 0
                if k.any():
                    self.assertTrue(np.array_equal(mine[k], theirs[k]),
                                    "the 'area' rule has drifted from frame_record")

    def test_cold_inverts_because_colder_is_worse(self):
        v = np.full(100, 10.0, np.float32)
        v[:3] = -9.0                      # 12% of district 0, past the 10% share
        lv = ar.district_levels(v, COLD)
        self.assertGreater(lv["area"][0], 0)
        self.assertGreater(lv["worst"][0], 0)
        self.assertEqual(lv["mean"][0], 0)   # its average is +7.7 degC: no cold band
        self.assertEqual(lv["area"][1], 0)

    def test_a_district_with_no_data_is_minus_one_under_every_rule(self):
        v = np.full(100, np.nan, np.float32)
        v[:25] = 30.0
        lv = ar.district_levels(v, RAIN)
        for rule in ar.RULES:
            self.assertGreaterEqual(lv[rule][0], 0)
            self.assertEqual(lv[rule][1], -1, f"{rule} invented a level for an empty district")

    def test_a_district_exactly_on_the_share_counts(self):
        """The boundary, which the random-grid check above cannot reach.

        frame_record uses `>=`, so a district sitting EXACTLY on the share is raised. Found by
        mutation on 31 Dec 2026: changing that one character to `>` passed every other test in
        this class, because with 25 pixels a share is a multiple of 0.04 and never lands on 0.10.
        This fixture uses 20 pixels, so two of them are exactly a tenth.
        """
        with mock.patch.dict(dr._R, {"data": _fixture(n=2, per=20)}):
            v = np.zeros(40, np.float32)
            v[:2] = 200.0                      # exactly 10% of district 0
            mine = ar.district_levels(v, RAIN, 0.10)["area"]
            theirs = np.array(dr.frame_record(v, RAIN)["level"], np.int16)
            self.assertGreater(mine[0], 0, "a district exactly on the share must be raised")
            self.assertEqual(int(mine[0]), int(theirs[0]))
            v[:1], v[1:2] = 200.0, 0.0         # 5% - under it
            self.assertEqual(int(ar.district_levels(v, RAIN, 0.10)["area"][0]), 0)

    def test_the_share_actually_bites(self):
        v = np.zeros(100, np.float32)
        v[:2] = 200.0                     # 8% of district 0 - under the 10% share
        self.assertEqual(ar.district_levels(v, RAIN, 0.10)["area"][0], 0)
        self.assertGreater(ar.district_levels(v, RAIN, 0.05)["area"][0], 0)


class TheContingencyMathsIsRight(SimpleTestCase):
    def test_scores_match_a_table_worked_by_hand(self):
        t = ar.Tally()
        t.add(np.array([True, True, False, False]), np.array([True, False, True, False]))
        s = t.scores()
        self.assertEqual((s["hit"], s["false_alarm"], s["miss"], s["correct_negative"]), (1, 1, 1, 1))
        self.assertEqual(s["n"], 4)
        self.assertAlmostEqual(s["pod"], 0.5)
        self.assertAlmostEqual(s["far"], 0.5)
        self.assertAlmostEqual(s["csi"], 1 / 3, places=4)
        self.assertAlmostEqual(s["base"], 0.5)
        self.assertAlmostEqual(s["raised"], 0.5)
        self.assertAlmostEqual(s["pss"], 0.0)

    def test_nothing_observed_leaves_pod_none_rather_than_zero(self):
        t = ar.Tally()
        t.add(np.array([True, False]), np.array([False, False]))
        self.assertIsNone(t.scores()["pod"])
        self.assertEqual(t.scores()["far"], 1.0)


class TheSweepCannotGradeARuleAgainstItself(SimpleTestCase):
    """The methodological guard. A sweep whose truth moves with the share answers confidently
    and wrongly - measured on cold, the base rate ran 0.507 at share 0.02 and 0.439 at 0.20."""

    def setUp(self):
        p = mock.patch.dict(dr._R, {"data": _fixture()})
        p.start()
        self.addCleanup(p.stop)
        rng = np.random.default_rng(3)
        self.frames = [(rng.gamma(0.5, 20, 100).astype(np.float32),
                        rng.gamma(0.5, 20, 100).astype(np.float32)) for _ in range(40)]

    def test_a_share_dependent_truth_is_refused(self):
        with self.assertRaises(AssertionError):
            ar.sweep(self.frames, RAIN, [0.1], truth_rule="area")

    def test_the_base_rate_is_held_fixed_across_the_sweep(self):
        out = ar.sweep(self.frames, RAIN, [0.02, 0.10, 0.50], truth_rule="worst")["by_share"]
        bases = {v["base"] for v in out.values()}
        self.assertEqual(len(bases), 1, f"truth moved with the share: {bases}")

    def test_raising_the_share_can_only_fire_less_often(self):
        out = ar.sweep(self.frames, RAIN, ar.SWEEP_SHARES, truth_rule="worst")["by_share"]
        raised = [out[round(float(s), 4)]["raised"] for s in ar.SWEEP_SHARES]
        self.assertEqual(raised, sorted(raised, reverse=True))


class WhatTheMeasurementConcluded(SimpleTestCase):
    def test_the_published_scores_are_internally_consistent(self):
        for hz in (ar.RAIN_RULES, ar.COLD_RULES):
            for rule, s in hz.items():
                h, m, f = s["hit"], s["miss"], s["false_alarm"]
                self.assertAlmostEqual(s["pod"], h / (h + m), places=3, msg=f"{rule} POD")
                self.assertAlmostEqual(s["far"], f / (h + f), places=3, msg=f"{rule} FAR")
                self.assertAlmostEqual(s["csi"], h / (h + m + f), places=3, msg=f"{rule} CSI")

    def test_the_mean_rule_is_the_worst_for_both_hazards(self):
        """The one clean result: it can be ruled out."""
        for hz in (ar.RAIN_RULES, ar.COLD_RULES):
            self.assertLess(hz["mean"]["pss"], hz["area"]["pss"])
            self.assertLess(hz["mean"]["pss"], hz["worst"]["pss"])

    def test_the_verdict_is_to_leave_the_share_alone_and_says_why(self):
        v = ar.VERDICT
        self.assertIn("Do NOT change AREA_SHARE", v)
        self.assertIn("not an empirically determinable parameter", v)
        self.assertIn("cannot agree on a direction", v)

    def test_the_verdict_matches_the_code_that_ships(self):
        """If somebody changes the share, this verdict becomes a lie and must be re-measured."""
        from . import decision_board as db
        self.assertEqual(db.AREA_SHARE, 0.10)

    def test_the_csi_sweeps_really_do_disagree(self):
        """The evidence behind the verdict, not just the claim of it: three of the four decline
        with the share and the fourth peaks ABOVE today's value."""
        falling = [k for k, v in ar.SWEEP_CSI.items() if v == sorted(v, reverse=True)]
        peaking = [k for k, v in ar.SWEEP_CSI.items() if v != sorted(v, reverse=True)]
        self.assertEqual(len(falling), 3)
        self.assertEqual(len(peaking), 1)
        v = ar.SWEEP_CSI[peaking[0]]
        self.assertGreater(ar.SWEEP_SHARES[v.index(max(v))], 0.10)

    def test_the_three_findings_are_published(self):
        joined = " ".join(ar.FINDINGS)
        self.assertIn("MEAN rule is clearly the worst", joined)
        self.assertIn("0.665", joined)                  # rain FAR after aggregation
        self.assertIn("33.9%", joined)                  # cold raises this often
        self.assertIn("47.2%", joined)                  # ... when this many qualify
        self.assertIn("1,869 misses against just 47 false alarms", joined)

    def test_the_consecutive_run_limit_is_admitted(self):
        self.assertIn("CONSECUTIVE days", ar.SAMPLE_LIMIT)
        self.assertIn("not 12 independent samples", ar.SAMPLE_LIMIT)

    def test_rain_was_scored_on_monsoon_runs_and_cold_on_winter_runs(self):
        self.assertIn("MONSOON", ar.MEASURED_HOW)
        self.assertIn("September 2026", ar.MEASURED_HOW)
        self.assertIn("December 2026", ar.MEASURED_HOW)


class TheAccuracyTabPublishesIt(SimpleTestCase):
    def test_the_report_carries_the_section(self):
        from . import board_accuracy as ba
        a = ba.area_rule()
        self.assertIsNotNone(a)
        for k in ("measured_on", "how", "sample_limit", "rain", "cold", "verdict", "findings",
                  "sweep_shares", "sweep_csi"):
            self.assertIn(k, a)
        self.assertIn("area_rule", ba.report())

    def test_the_grid_note_no_longer_says_the_step_is_untaken(self):
        from . import board_accuracy as ba
        self.assertNotIn("a further step this check does not take", ba.GRID_NOTE)
        self.assertIn("0.665", ba.GRID_NOTE)

    def test_the_tab_draws_it(self):
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(ar.__file__))))
        with open(os.path.join(root, "frontend", "src", "modules", "decision-board.js"),
                  encoding="utf-8") as f:
            body = f.read()
        self.assertIn("#areaRule()", body)
        self.assertIn("accuracy?.area_rule", body)
        self.assertIn("${this.#areaRule()}", body)
        self.assertIn("Is the 10% area rule the right rule?", body)

    def test_it_never_runs_on_a_board_build(self):
        """12 Earth Engine requests per hazard. The results are baked in; only the management
        command may measure, and board_area_rule must not reach the network at all."""
        src = inspect.getsource(ar)
        for banned in ("_ee(", "ee.Image", "requests.", "urlopen", "getInfo"):
            self.assertNotIn(banned, src, f"board_area_rule touched {banned}")
