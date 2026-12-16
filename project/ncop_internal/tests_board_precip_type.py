"""Writing the FORM of the precipitation onto readings the board already made.

The point of this module is the one sentence the board could not say before: freezing rain.
It must never raise a level, because a precipitation type is not a quantity - "freezing rain"
says nothing about how much. These tests pin that promise, pin which hazards are told and
which are not, and pin the day-worst rule.

Measured 9 Dec 2026 (one IFS run, 163 districts): rain 35-97 districts a frame, snow or ice
pellets 18-25, mixed wet snow 1-2, freezing rain 1 district on 1 frame. The dangerous forms
are rare, which is why a lane counting only millimetres never surfaces them.
"""
from django.test import SimpleTestCase

from . import board_precip_type as bpt


def _doc(levels_by_frame, dates=None, run="2026-12-09T00:00:00Z"):
    """A precip-type report: levels_by_frame[f] = per-district level list."""
    dates = dates or [f"2026-12-{9 + i:02d}" for i in range(len(levels_by_frame))]
    return {"run": run,
            "frames": [{"date": d} for d in dates],
            "records": [{"level": lv} for lv in levels_by_frame]}


def _lead(date):
    """day offset from 2026-12-09, the way decision_board._lead behaves."""
    if not date:
        return None
    return int(date[-2:]) - 9


def _e(h, day=0, note=None):
    e = {"h": h, "lvl": 2, "day": day, "v": "x"}
    if note:
        e["note"] = note
    return e


class WhatItSays(SimpleTestCase):

    def test_freezing_rain_is_named_and_its_consequence_given(self):
        """The whole reason this module exists."""
        entries = [(0, _e("cold"))]
        bpt.annotate(entries, _doc([[4]]), _lead)
        note = entries[0][1]["note"]
        self.assertIn("freezing rain", note)
        self.assertIn("ice", note, "the room needs the consequence, not the term")

    def test_a_mix_of_rain_and_wet_snow_is_named(self):
        entries = [(0, _e("cold"))]
        bpt.annotate(entries, _doc([[2]]), _lead)
        self.assertIn("wet snow", entries[0][1]["note"])

    def test_a_cold_night_is_told_that_snow_is_falling(self):
        """The cold lane cannot see precipitation at all, so this is new information."""
        entries = [(0, _e("cold"))]
        bpt.annotate(entries, _doc([[3]]), _lead)
        self.assertIn("snow", entries[0][1]["note"])

    def test_it_is_in_plain_words_with_no_codes_or_jargon(self):
        for txt in bpt.FORM.values():
            self.assertNotIn("ptype", txt.lower())
            for code in ("1", "3", "5", "6", "7", "8", "12"):
                self.assertNotIn(f"code {code}", txt.lower())


class WhatItRefusesToSay(SimpleTestCase):

    def test_it_never_tells_a_snow_entry_that_it_is_snowing(self):
        entries = [(0, _e("snow"))]
        bpt.annotate(entries, _doc([[3]]), _lead)
        self.assertIsNone(entries[0][1].get("note"))

    def test_it_never_tells_a_rain_entry_that_it_is_raining(self):
        entries = [(0, _e("rain"))]
        bpt.annotate(entries, _doc([[1]]), _lead)
        self.assertIsNone(entries[0][1].get("note"))

    def test_but_a_snow_entry_IS_told_about_freezing_rain(self):
        """Snow and freezing rain are not the same road."""
        entries = [(0, _e("snow"))]
        bpt.annotate(entries, _doc([[4]]), _lead)
        self.assertIn("freezing rain", entries[0][1]["note"])

    def test_plain_rain_is_never_annotated_on_anything(self):
        """Level 1 carries no information for any lane."""
        for h in bpt.WEATHER_HAZARDS:
            entries = [(0, _e(h))]
            bpt.annotate(entries, _doc([[1]]), _lead)
            self.assertIsNone(entries[0][1].get("note"), f"{h} was told it is raining")

    def test_hazards_that_are_not_weather_are_left_alone(self):
        for h in ("glof", "flood", "air", "fire", "food", "drought", "pmd"):
            entries = [(0, _e(h))]
            bpt.annotate(entries, _doc([[4]]), _lead)
            self.assertIsNone(entries[0][1].get("note"), f"{h} must not be annotated")


class ItRaisesNothing(SimpleTestCase):
    """The promise. A type is not an amount, so it cannot move the ladder."""

    def test_it_adds_no_entry(self):
        entries = [(0, _e("cold")), (1, _e("rain")), (2, _e("snow"))]
        before = len(entries)
        bpt.annotate(entries, _doc([[4, 4, 4]]), _lead)
        self.assertEqual(len(entries), before)
        self.assertTrue(any("freezing rain" in (e.get("note") or "") for _, e in entries),
                        "if nothing was annotated the count above proves nothing")

    def test_it_changes_no_level(self):
        entries = [(0, _e("cold")), (1, _e("rain")), (2, _e("snow"))]
        levels = [e["lvl"] for _, e in entries]
        bpt.annotate(entries, _doc([[4, 4, 4]]), _lead)
        self.assertEqual([e["lvl"] for _, e in entries], levels)

    def test_it_changes_no_day_or_value_or_source(self):
        e = _e("cold")
        e["src"], e["conf"] = "ECMWF IFS", 0.9
        entries = [(0, e)]
        bpt.annotate(entries, _doc([[4]]), _lead)
        self.assertEqual((e["day"], e["v"], e["src"], e["conf"]), (0, "x", "ECMWF IFS", 0.9))

    def test_it_keeps_the_same_entry_objects(self):
        entries = [(0, _e("cold"))]
        same = entries[0][1]
        bpt.annotate(entries, _doc([[4]]), _lead)
        self.assertIs(entries[0][1], same)


class TheDayWorstRule(SimpleTestCase):

    def test_the_worst_form_of_the_day_wins(self):
        """A dawn of freezing rain is not cancelled by an afternoon of plain rain."""
        entries = [(0, _e("cold"))]
        bpt.annotate(entries, _doc([[4], [1], [3]], dates=["2026-12-09"] * 3), _lead)
        self.assertIn("freezing rain", entries[0][1]["note"])

    def test_the_order_of_the_frames_does_not_matter(self):
        entries = [(0, _e("cold"))]
        bpt.annotate(entries, _doc([[1], [3], [4]], dates=["2026-12-09"] * 3), _lead)
        self.assertIn("freezing rain", entries[0][1]["note"])

    def test_a_form_on_one_day_does_not_leak_onto_another(self):
        entries = [(0, _e("cold", day=0)), (0, _e("cold", day=1))]
        bpt.annotate(entries, _doc([[4], [0]], dates=["2026-12-09", "2026-12-10"]), _lead)
        self.assertIn("freezing rain", entries[0][1]["note"])
        self.assertIsNone(entries[1][1].get("note"), "day 1 had no dangerous form")

    def test_a_form_in_one_district_does_not_leak_into_another(self):
        entries = [(0, _e("cold")), (1, _e("cold"))]
        bpt.annotate(entries, _doc([[4, 0]]), _lead)
        self.assertIn("freezing rain", entries[0][1]["note"])
        self.assertIsNone(entries[1][1].get("note"))

    def test_past_days_are_ignored(self):
        entries = [(0, _e("cold", day=0))]
        bpt.annotate(entries, _doc([[4]], dates=["2026-12-08"]), _lead)
        self.assertIsNone(entries[0][1].get("note"), "yesterday's form is not today's")


class Robustness(SimpleTestCase):

    def test_it_is_idempotent(self):
        """The board may run a lane twice; the sentence must not be written twice."""
        entries = [(0, _e("cold"))]
        doc = _doc([[4]])
        bpt.annotate(entries, doc, _lead)
        once = entries[0][1]["note"]
        self.assertEqual(bpt.annotate(entries, doc, _lead), 0)
        self.assertEqual(entries[0][1]["note"], once)

    def test_it_appends_rather_than_overwriting_an_existing_note(self):
        entries = [(0, _e("cold", note="48 glacial lakes above this district"))]
        bpt.annotate(entries, _doc([[4]]), _lead)
        note = entries[0][1]["note"]
        self.assertIn("glacial lakes", note)
        self.assertIn("freezing rain", note)

    def test_a_missing_report_annotates_nothing_and_does_not_raise(self):
        entries = [(0, _e("cold"))]
        self.assertEqual(bpt.annotate(entries, None, _lead), 0)
        self.assertEqual(bpt.annotate(entries, {}, _lead), 0)
        self.assertIsNone(entries[0][1].get("note"))

    def test_an_entry_with_no_day_is_skipped(self):
        entries = [(0, _e("cold", day=None))]
        self.assertEqual(bpt.annotate(entries, _doc([[4]]), _lead), 0)

    def test_it_returns_the_number_it_annotated(self):
        entries = [(0, _e("cold")), (1, _e("cold")), (2, _e("snow"))]
        self.assertEqual(bpt.annotate(entries, _doc([[4, 4, 3]]), _lead), 2)

    def test_the_row_says_it_raises_no_level(self):
        row = bpt.row(_doc([[4]]), 7)
        self.assertEqual(row["state"], "ok")
        self.assertIn("7", row["detail"])
        self.assertIn("Raises no level", row["detail"])

    def test_the_row_is_unavailable_without_a_report(self):
        self.assertEqual(bpt.row(None, 0)["state"], "unavailable")

    def test_the_row_id_is_stable(self):
        """The board's source contract test reads this id."""
        self.assertEqual(bpt.row(None, 0)["id"], "precip_form")
        self.assertEqual(bpt.row(_doc([[4]]), 1)["id"], "precip_form")
