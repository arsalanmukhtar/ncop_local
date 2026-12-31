"""The Accuracy tab: how often the board has been right, and where nobody has checked.

WHY THIS EXISTS
---------------
An early-warning system that cannot state its own error rate is asking to be trusted on
faith. The Accuracy tab reports measured skill for the lanes NCOP has verified and an
explicit blank for the lanes it has not. These tests guard the two ways that page could
quietly become a lie:

  1. A LANE GOES MISSING. Every hazard the board can raise must appear with a status, or an
     unverified lane would simply not be mentioned and would read as fine.
  2. A HIT RATE LOSES ITS BASE RATE. The first verification run scored rain at 99.97%
     "correct band" over late November - worthless, because Pakistan was dry and forecasting
     "nothing" everywhere scores almost perfectly. Rain is therefore verified over MONSOON
     runs, cold over WINTER runs, and the base rate is carried next to every rate so it can
     never be quoted alone.

THE MEASUREMENT
---------------
24 archived ECMWF IFS runs (12 monsoon for rain, 12 winter for cold), 7 lead days each,
scored against ERA5-Land over Pakistan at 0.25 deg on NCOP's own level bands. Method is
standard: Wilks (2019) ch. 9 and Jolliffe & Stephenson (2012) - a continuous part and a 2x2
contingency table giving POD, FAR, CSI and the Peirce skill score.

The headline findings these tests pin:
  COLD  r 0.96-0.97 flat to day 7, POD 0.89-0.92, FAR 0.04-0.10 - genuinely skilful, but a
        WARM bias of +0.26 to +0.76 deg C, so it under-calls frost. The error points the
        dangerous way and the tab has to say so.
  RAIN  r falls 0.64 -> 0.47 by day 5; POD 0.52-0.60 and FAR 0.42-0.62. Roughly half the
        rain alerts do not verify, and that is the most important number on the page.
"""

from django.test import SimpleTestCase

from . import board_accuracy as ba
from . import decision_board as db


class EveryLaneIsAccountedFor(SimpleTestCase):
    """A lane that is missing from this page reads as a lane that is fine."""

    def test_every_hazard_the_board_can_raise_has_an_accuracy_record(self):
        covered = {l["h"] for l in ba.LANES}
        missing = sorted(set(db.HAZARDS) - covered)
        self.assertFalse(missing, f"hazards with no accuracy record: {missing}")

    def test_no_record_invents_a_hazard_the_board_does_not_have(self):
        extra = sorted({l["h"] for l in ba.LANES} - set(db.HAZARDS))
        self.assertFalse(extra, f"accuracy records for unknown hazards: {extra}")

    def test_every_lane_declares_one_of_the_three_honest_states(self):
        for l in ba.LANES:
            self.assertIn(l["status"], ("measured", "published", "not-checked"), l["h"])

    def test_every_lane_says_what_it_is_built_on(self):
        for l in ba.LANES:
            self.assertGreater(len(l["on"]), 20, l["h"])

    def test_every_lane_declares_a_gap_including_the_measured_ones(self):
        # Being measured does not mean being complete. A measured lane still has limits.
        for l in ba.LANES:
            self.assertTrue(l.get("gap"), f"{l['h']} declares no gap")
            self.assertGreater(len(l["gap"]), 20, l["h"])

    def test_a_lane_claiming_to_be_measured_has_to_show_a_number(self):
        # Relabelling an unverified lane "measured" is the cheapest way to flatter this page.
        # A measurement without a figure is not a measurement.
        import re
        for l in ba.LANES:
            if l["status"] == "measured":
                self.assertRegex(l["says"], r"\d",
                                 f"{l['h']} claims to be measured but quotes no figure")

    def test_a_measured_lane_points_at_a_test_or_its_own_backtest(self):
        # "Measured" covers two honest kinds. A SKILL score (rain, cold, air, fire) and a
        # DIAGNOSTIC measurement that drove a fix - fog's index flagged 138 of 141 districts
        # on one day, which is why the humidity gate exists. Both are real measurements NCOP
        # made and acted on; neither is an assertion. What this rejects is a lane relabelled
        # "measured" while still saying nothing was checked.
        for l in ba.LANES:
            if l["status"] == "measured":
                self.assertRegex(l["says"].lower(),
                                 r"pod|r 0\.|backtest|scored|runs|flagged",
                                 f"{l['h']} claims to be measured but names no measurement")

    def test_a_lane_nobody_checked_says_so_in_plain_words(self):
        for l in ba.LANES:
            if l["status"] == "not-checked":
                self.assertRegex(l["says"].lower(), r"no verification|no skill figure|not .*scor|repeated")

    def test_the_counts_match_the_lanes(self):
        c = ba.counts()
        self.assertEqual(sum(c.values()), len(ba.LANES))
        self.assertEqual(c["measured"], sum(1 for l in ba.LANES if l["status"] == "measured"))


class TheBaseRateIsNeverLost(SimpleTestCase):
    """The failure that matters: a hit rate quoted without the base rate that makes it mean something."""

    def test_every_lead_row_carries_its_base_rate(self):
        for t in ba.TESTS:
            for k in t["skill"]:
                self.assertIn("base", k, f"{t['name']} lead {k['lead']}")
                self.assertGreater(k["base"], 0, f"{t['name']} lead {k['lead']}: a zero base rate scores nothing")

    def test_rain_is_verified_where_rain_actually_happens(self):
        rain = [t for t in ba.TESTS if t["hazard"] == "rain"][0]
        self.assertIn("monsoon", rain["sample"].lower())

    def test_cold_is_verified_where_cold_actually_happens(self):
        cold = [t for t in ba.TESTS if t["hazard"] == "cold"][0]
        self.assertIn("winter", cold["sample"].lower())

    def test_the_dry_season_trap_is_recorded_so_it_is_not_repeated(self):
        self.assertIn("99.97", ba.__doc__)

    def test_every_rate_is_a_share_not_a_percentage(self):
        for t in ba.TESTS:
            for k in t["skill"]:
                for key in ("exact", "within1", "base", "pod", "far", "csi"):
                    self.assertGreaterEqual(k[key], 0.0, f"{t['name']} {key}")
                    self.assertLessEqual(k[key], 1.0, f"{t['name']} {key}")


class WhatTheMeasurementFound(SimpleTestCase):
    """Pin the findings, so a later edit cannot quietly flatter the board."""

    def _skill(self, hazard):
        return [t for t in ba.TESTS if t["hazard"] == hazard][0]["skill"]

    def test_there_are_seven_lead_days_for_each_test(self):
        for t in ba.TESTS:
            self.assertEqual([k["lead"] for k in t["skill"]], list(range(1, 8)), t["name"])

    def test_cold_holds_its_correlation_for_a_full_week(self):
        r = [k["r"] for k in self._skill("cold")]
        self.assertGreater(min(r), 0.95)
        self.assertLess(r[0] - r[-1], 0.05, "cold skill should barely decay across the week")

    def test_cold_runs_warm_which_means_it_under_calls_frost(self):
        for k in self._skill("cold"):
            self.assertGreater(k["bias"], 0, f"lead {k['lead']}: a warm bias is the measured finding")

    def test_the_cold_warm_bias_is_called_out_as_the_dangerous_direction(self):
        cold = [t for t in ba.TESTS if t["hazard"] == "cold"][0]
        self.assertRegex(cold["worst"].lower(), r"under-call|warm")

    def test_rain_skill_decays_with_lead_time(self):
        r = [k["r"] for k in self._skill("rain")]
        self.assertGreater(r[0], r[4], "day 1 should beat day 5")

    def test_rain_misses_a_large_share_of_wet_days(self):
        for k in self._skill("rain"):
            self.assertLess(k["pod"], 0.65, f"lead {k['lead']}: the measured POD is middling, not good")

    def test_about_half_of_rain_alerts_do_not_verify(self):
        far = [k["far"] for k in self._skill("rain")]
        self.assertGreater(min(far), 0.40)
        self.assertLess(max(far), 0.70)

    def test_the_rain_false_alarm_rate_is_named_as_the_worst_number(self):
        rain = [t for t in ba.TESTS if t["hazard"] == "rain"][0]
        self.assertRegex(rain["worst"].lower(), r"did not verify|false")

    def test_cold_detects_far_more_than_rain_does(self):
        self.assertGreater(min(k["pod"] for k in self._skill("cold")),
                           max(k["pod"] for k in self._skill("rain")))


class TheMethodIsStatedNotAsserted(SimpleTestCase):

    def test_the_verification_names_its_reference_field(self):
        self.assertIn("ERA5-Land", ba.MEASURED_HOW)

    def test_it_admits_the_reference_is_a_reanalysis_and_not_truth(self):
        # The denial has to survive, not merely the word "reanalysis" - which appears again
        # later in the same note and let a "ERA5-Land is ground truth" edit through once.
        self.assertIn("not a rain gauge", ba.TRUTH_NOTE)
        self.assertNotIn("ground truth", ba.TRUTH_NOTE)
        self.assertIn("not forecast-versus-truth", ba.TRUTH_NOTE)

    def test_it_admits_it_scored_the_grid_and_not_the_districts(self):
        self.assertRegex(ba.GRID_NOTE.lower(), r"not per district")

    def test_the_standard_verification_texts_are_cited(self):
        joined = " ".join(ba.CITES)
        self.assertIn("Wilks", joined)
        self.assertIn("Jolliffe", joined)

    def test_the_reanalysis_used_as_truth_is_cited(self):
        self.assertIn("ERA5-Land", " ".join(ba.CITES))

    def test_the_kelvin_trap_is_recorded_so_it_is_not_repeated(self):
        # IFS min_2m_temperature is already degC here while ERA5-Land is Kelvin; converting
        # the wrong side produced a -272 degC bias on the first attempt.
        self.assertIn("272", ba.__doc__)

    def test_the_report_is_pure_data_and_safe_to_call_repeatedly(self):
        self.assertEqual(ba.report(), ba.report())

    def test_the_report_carries_everything_the_tab_draws(self):
        r = ba.report()
        for k in ("version", "measured_on", "how", "truth_note", "grid_note",
                  "tradeoff_note", "headline", "tests", "lanes", "cites"):
            self.assertIn(k, r)


class TheHeadlineMatchesTheNumbers(SimpleTestCase):
    """The summary line is the only thing some readers will take away."""

    def test_it_does_not_claim_more_lanes_are_measured_than_are(self):
        n = ba.counts()["measured"]
        self.assertEqual(n, sum(1 for l in ba.LANES if l["status"] == "measured"))
        self.assertGreater(n, 0)

    def test_it_admits_that_most_lanes_are_unmeasured(self):
        c = ba.counts()
        self.assertGreater(c["published"] + c["not-checked"], c["measured"],
                           "if this ever flips, rewrite the headline rather than the test")

    def test_the_headline_names_the_weakest_lanes(self):
        self.assertRegex(ba.headline().lower(), r"avalanche")

    def test_the_headline_does_not_oversell_rain(self):
        self.assertRegex(ba.headline().lower(), r"half")

    def test_the_headline_admits_the_lanes_with_no_record_at_all(self):
        # An edit once turned the closing clause into praise and nothing noticed, because
        # "avalanche" still appeared in the sentence. Pin the admission itself.
        h = ba.headline().lower()
        self.assertIn("never been scored", h)
        self.assertIn("no pakistani record", h)

    def test_the_headline_counts_are_the_real_counts_not_hand_typed(self):
        # The first version of this line said "nine lanes have never been scored" when the
        # true figure was six. The sentence is now built from the table.
        c = ba.counts()
        h = ba.headline()
        self.assertIn(f"{c['measured']} have been measured", h)
        self.assertIn(f"{c['not-checked']} have never been scored", h)
        self.assertIn(f"{len(ba.LANES)} lanes in all", h)

class LoweringFalseAlarmsHasAPriceAndItIsStated(SimpleTestCase):
    """Detection, false alarms and lead time are three readings of ONE threshold.

    Rain's false-alarm rate is flagged in TESTS as the single most important number on the page,
    so it is the number most likely to be challenged. The cost of lowering it has to be on the
    page BEFORE that request arrives - otherwise a threshold gets moved and the lost detection
    and lost lead time are discovered afterwards, in an event.
    """

    def test_the_tradeoff_is_published(self):
        self.assertIn("tradeoff_note", ba.report())
        self.assertGreater(len(ba.TRADEOFF_NOTE), 200)

    def test_it_names_all_three_quantities_that_move_together(self):
        t = ba.TRADEOFF_NOTE.lower()
        for word in ("detection", "false alarm", "lead time"):
            self.assertIn(word, t, f"the trade-off note must name {word}")

    def test_it_does_not_promise_the_tradeoff_away(self):
        """It must not read as "this can be fixed". It is a choice between errors."""
        t = ba.TRADEOFF_NOTE.lower()
        self.assertIn("not a repair", t)
        for banned in ("eliminate", "no cost", "without cost", "free"):
            self.assertNotIn(banned, t)

    def test_it_keeps_the_base_rate_attached(self):
        """Every other rate on the page is guarded by the base rate; this one too."""
        self.assertIn("base rate", ba.TRADEOFF_NOTE.lower())

    def test_the_measurement_behind_it_is_cited(self):
        """A claim this load-bearing needs a checkable source, per the project's citation rule."""
        joined = " ".join(ba.CITES)
        self.assertIn("2510.25011", joined)
        self.assertRegex(joined, r"0\.75")

    def test_the_tab_actually_draws_it(self):
        """A field nothing renders is a field nobody reads."""
        import os
        js = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(ba.__file__)))),
                          "frontend", "src", "modules", "decision-board.js")
        with open(js, encoding="utf-8") as f:
            body = f.read()
        # Both halves: the GUARD that decides whether to draw it, and the value itself.
        # Checking only for the field name passes even when the block has been disabled,
        # because the name survives inside the dead branch - measured, 31 Dec 2026.
        self.assertIn("a.tradeoff_note ?", body)
        self.assertIn("esc(a.tradeoff_note)", body)
        self.assertIn("Fewer false alarms costs detection and lead time", body)


class TheDocsPageDoesNotDriftFromTheLaneTable(SimpleTestCase):
    """The docs page quotes the lane counts in words, and it HAD drifted.

    Measured 31 December 2026: the page said "eighteen lanes ... five measured, seven published,
    six never scored" while counts() gave 21 at 5/9/7. The headline sentence is computed from the
    table so it cannot drift; the docs page is hand-written, so it needs this guard instead. The
    docs page is also what feeds the assistant's retrieval, so a stale number there is answered
    back to operators as fact.
    """

    WORDS = {18: "eighteen", 19: "nineteen", 20: "twenty", 21: "twenty-one", 22: "twenty-two",
             23: "twenty-three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight",
             9: "nine", 10: "ten", 11: "eleven", 12: "twelve"}

    def _page(self):
        import os
        root = os.path.dirname(os.path.dirname(os.path.abspath(ba.__file__)))
        with open(os.path.join(root, "templates", "documentation.html"), encoding="utf-8") as f:
            return f.read()

    def test_the_total_lane_count_on_the_page_is_current(self):
        page = self._page()
        total = len(ba.LANES)
        self.assertIn(f"{self.WORDS[total]}</strong> lanes the board carries", page,
                      f"the docs page must say there are {total} lanes")

    def test_the_three_state_counts_on_the_page_are_current(self):
        page, c = self._page(), ba.counts()
        want = (f"<strong>{self.WORDS[c['measured']]} have been measured by NCOP, "
                f"{self.WORDS[c['published']]} rest on published work, and "
                f"{self.WORDS[c['not-checked']]} have never been scored</strong>")
        self.assertIn(want, page,
                      "the docs page's measured/published/unscored split is stale")

    def test_the_page_documents_the_tradeoff(self):
        page = self._page()
        self.assertIn("2510.25011", page)
        self.assertIn("one decision threshold", page)
