"""The Cold hazard, read from the day's LOWEST temperature rather than its average.

WHY THIS EXISTS
---------------
The board raised Cold from `ecmwf_temp_2m`, the daily MEAN. Measured on one IFS run over
163 districts (9 Dec 2026), the mean runs a median 5.3 deg C warmer than the minimum of the
same day, same run, same window - max 9.5 deg C. On day 2 of that run the minimum put 33
districts below freezing where the mean saw 20, so 13 districts were going below 0 deg C
with the board unable to say so. An average of +4 deg C hides a -4 deg C dawn.

`ecmwf_min_temp` already existed as a map layer with no district report, so the board could
not read it. These tests pin the report's bands to the published schemes they come from, and
pin the two findings that decided the shape of this lane.

THE BANDS, AND WHERE THEY COME FROM
-----------------------------------
  <= +4 C  Cold night    IMD's absolute cold-wave threshold for plain stations - the South
                         Asian convention PMD shares.
  <=  0 C  Frost         Water freezes. US NWS / WRCC "light freeze" (29-32 F): tender
                         plants killed, little harm to the rest.
  <= -2 C  Hard frost    WRCC "moderate freeze" (25-28 F): widely destructive to most
                         vegetation, heavy damage to fruit blossom and semi-hardy plants.
  <= -4 C  Severe frost  WRCC "severe freeze" (<= 24 F): heavy damage to most plants.
Both schemes are defined on shelter-height air temperature, which is what the IFS 2 m field is.

WHAT WAS MEASURED AND REJECTED
------------------------------
PMD's own "24h Extreme Low Temperature" (GDFS/TMIN2M) was tested as a second, national
source and rejected: the product is FLOORED AT ZERO. Across all 80 steps of the 00Z run on
9 Dec 2026 there is not one negative cell, and the coldest district reads 0.0-0.3 deg C on
days 0-2 while ECMWF puts 21, 20 and 30 districts below freezing on those same days. Above
freezing it tracks ECMWF closely (r = 0.86-0.91, median bias -0.3 to +0.6 deg C), so it is a
real temperature field - it just cannot express frost, the only thing this lane needed. A
test below keeps it out, because wiring it in would create confident false negatives.
"""
import ast
import os
import re

import numpy as np
from django.test import SimpleTestCase

from . import district_reports as dr
from . import decision_board as db

HERE = os.path.dirname(os.path.abspath(__file__))


def _src(fn):
    return open(os.path.join(HERE, fn), encoding="utf-8").read()


class TheBands(SimpleTestCase):
    """The ladder itself. Changing a number here changes who gets warned about frost."""

    def test_the_bands_are_the_published_ones(self):
        # Held negated, because colder is worse (see frame_record). -4, 0, 2, 4 negated is
        # +4, 0, -2, -4 degrees C, which is IMD's cold wave then WRCC's three freeze classes.
        self.assertEqual(dr.MINTEMP["bounds"], [-4, 0, 2, 4])

    def test_the_thresholds_in_real_degrees_are_4_0_minus2_minus4(self):
        """The reading the room gets. This is the assertion a reviewer should check first."""
        self.assertEqual([-b for b in dr.MINTEMP["bounds"]], [4, 0, -2, -4])

    def test_it_is_flagged_as_a_cold_field(self):
        """Without this the ladder runs the wrong way and +30 C would read as severe."""
        self.assertIs(dr.MINTEMP.get("cold"), True)

    def test_every_band_is_named_for_what_it_does_to_plants_or_people(self):
        self.assertEqual(dr.MINTEMP["labels"],
                         ["Mild", "Cold night", "Frost", "Hard frost", "Severe frost"])

    def test_people_are_counted_from_frost_down_not_from_a_cold_night(self):
        """A +3 C night is not an exposure event; a frost is."""
        self.assertEqual(dr.MINTEMP["exposure_from"], 2)
        self.assertEqual(dr.MINTEMP["labels"][dr.MINTEMP["exposure_from"]], "Frost")

    def test_it_reuses_the_existing_cold_colours_rather_than_inventing_any(self):
        """Hazard and level colours are never themed and never improvised."""
        self.assertEqual(dr.MINTEMP["colors"], dr.TEMP2M["colors"])

    def test_it_says_lowest_not_average(self):
        what = dr.MINTEMP["what"].lower()
        self.assertIn("lowest", what)
        self.assertNotIn("average", what)
        self.assertEqual(dr.MINTEMP["unit"], "°C")


class LevelFromTemperature(SimpleTestCase):
    """The negation convention, exercised through the real banding code.

    frame_record bands a cold field as `_level_of(-v, bounds)`, so these go through the
    same call with the same spec the report uses.
    """

    def _level(self, celsius):
        v = np.array([celsius], np.float32)
        return int(dr._level_of(-v, dr.MINTEMP["bounds"])[0])

    def test_a_mild_night_is_level_zero(self):
        for c in (30.0, 10.0, 4.1):
            self.assertEqual(self._level(c), 0, f"{c} C should not be a cold reading")

    def test_the_imd_cold_wave_threshold_opens_level_one(self):
        self.assertEqual(self._level(4.0), 1)
        self.assertEqual(self._level(0.1), 1)

    def test_freezing_point_is_frost(self):
        """0 C exactly must be frost, not a cold night: water freezes at the boundary."""
        self.assertEqual(self._level(0.0), 2)
        self.assertEqual(self._level(-1.9), 2)

    def test_the_wrcc_moderate_freeze_is_hard_frost(self):
        self.assertEqual(self._level(-2.0), 3)
        self.assertEqual(self._level(-3.9), 3)

    def test_the_wrcc_severe_freeze_is_the_top_level(self):
        self.assertEqual(self._level(-4.0), 4)
        self.assertEqual(self._level(-27.7), 4, "Hunza measured -27.7 C on 9 Dec 2026")

    def test_the_ladder_never_exceeds_the_boards_own_scale(self):
        """The board has five levels, 0-4. A sixth would break every consumer."""
        for c in (-100.0, -40.0, 50.0):
            self.assertLessEqual(self._level(c), 4)
            self.assertGreaterEqual(self._level(c), 0)
        self.assertEqual(len(dr.MINTEMP["bounds"]) + 1, len(db.LADDER))

    def test_no_data_is_not_a_cold_reading(self):
        """NaN must come back as -1, never as the coldest band."""
        v = np.array([np.nan], np.float32)
        self.assertEqual(int(dr._level_of(-v, dr.MINTEMP["bounds"])[0]), -1)

    def test_the_average_and_the_minimum_do_not_share_a_ladder(self):
        """Deliberate: +4 C average is a mild day, +4 C minimum is a cold night."""
        self.assertNotEqual(dr.MINTEMP["bounds"], dr.TEMP2M["bounds"])


class TheReport(SimpleTestCase):
    """That the report exists, is registered, and reads the minimum field."""

    def test_it_is_registered_so_the_board_can_ask_for_it(self):
        self.assertIn("ecmwf_min_temp", dr.ECMWF)
        self.assertIs(dr.ECMWF["ecmwf_min_temp"], dr.MINTEMP)

    def test_the_map_layer_it_is_built_from_exists(self):
        from . import ews_layers as ews
        self.assertIn("ecmwf_min_temp", ews.LAYERS)

    def test_it_reduces_the_minimum_band_with_min_not_mean(self):
        """A mean of the per-step minima is not the day's minimum."""
        src = _src("district_reports.py")
        branch = re.search(r'elif key == "ecmwf_min_temp":(.*?)\n        elif ', src, re.S)
        self.assertIsNotNone(branch, "the ecmwf_min_temp branch is gone")
        body = branch.group(1)
        self.assertIn("min_2m_temperature", body, "it must read the IFS minimum band")
        self.assertIn(".min()", body)
        self.assertNotIn(".mean()", body)

    def test_it_matches_the_step_band_by_pattern(self):
        """The band is named per step; naming the 3 h one outright fails at step 150 h."""
        src = _src("district_reports.py")
        branch = re.search(r'elif key == "ecmwf_min_temp":(.*?)\n        elif ', src, re.S).group(1)
        self.assertIn('min_2m_temperature.*', branch)

    def test_it_covers_the_same_day_window_as_the_average_it_replaces(self):
        """Like for like, or the 5.3 C figure above means nothing."""
        src = _src("district_reports.py")
        branch = re.search(r'elif key == "ecmwf_min_temp":(.*?)\n        elif ', src, re.S).group(1)
        self.assertIn('ee.Filter.gt("forecast_hours", a)', branch)
        self.assertIn('ee.Filter.lte("forecast_hours", b)', branch)


class TheBoardWiring(SimpleTestCase):

    def test_cold_prefers_the_minimum_and_keeps_the_average_as_a_fallback(self):
        self.assertEqual(db.HAZARD_SOURCES["cold"], [["ecmwf_min_temp"], ["ecmwf_temp_2m"]])

    def test_the_minimum_is_listed_first(self):
        """Order is the preference. The better field must not sit behind the weaker one."""
        self.assertEqual(db.HAZARD_SOURCES["cold"][0], ["ecmwf_min_temp"])

    def test_the_board_labels_the_row_in_plain_words(self):
        """The room reads this label; "min_temp" is not a sentence."""
        src = _src("decision_board.py")
        self.assertIn('"ecmwf_min_temp": "ECMWF lowest temperature of the day"', src)

    def test_it_emits_cold_entries(self):
        src = _src("decision_board.py")
        self.assertIn('("ecmwf_min_temp", "cold", "°C at its coldest")', src)

    def test_the_average_is_skipped_whenever_the_minimum_is_available(self):
        """One honest row, not two. Emitting both put "-1.0 C at its coldest" beside
        "+6.2 C average for the day" on the same district and day - confusing rather than
        corroborating - and cost 127 extra rows for no new information."""
        src = _src("decision_board.py")
        self.assertIn('if key == "ecmwf_temp_2m" and docs.get("ecmwf_min_temp"):', src)
        self.assertIn("continue", src.split('if key == "ecmwf_temp_2m" and docs.get("ecmwf_min_temp"):')[1][:40])

    def test_cold_values_carry_a_decimal_place(self):
        """Whole degrees cannot say which side of freezing a district is on."""
        src = _src("decision_board.py")
        self.assertIn("1 if code == 'cold' else 0", src)

    def test_both_cold_sources_are_still_emitted_so_neither_chip_goes_dark(self):
        tree = ast.parse(_src("decision_board.py"))
        tup = [n for n in ast.walk(tree) if isinstance(n, ast.Tuple)
               and "ecmwf_total_precip" in [e.value for e in n.elts if isinstance(e, ast.Constant)]
               and "hawanama_pm25_forecast" in [e.value for e in n.elts if isinstance(e, ast.Constant)]]
        self.assertTrue(tup, "the ECMWF report list is gone")
        vals = [e.value for e in tup[0].elts if isinstance(e, ast.Constant)]
        self.assertIn("ecmwf_min_temp", vals)
        self.assertIn("ecmwf_temp_2m", vals)


class PmdsOwnLowWasRejected(SimpleTestCase):
    """A regression guard, not a style rule.

    PMD's GDFS/TMIN2M is floored at zero: no negative cell in any of the 80 steps of the
    00Z run on 9 Dec 2026, coldest district 0.0-0.3 deg C while ECMWF had 21/20/30 districts
    below freezing on days 0/1/2. If someone wires it into the Cold lane, the board will
    answer "0 deg C" over a district at -6 deg C and mean it.
    """

    def test_it_is_not_a_cold_source(self):
        flat = [i for g in db.HAZARD_SOURCES["cold"] for i in g]
        for bad in ("pmd_cold_low", "ext_low_temp", "pmd_pred_ext_low_temp", "tmin2m"):
            self.assertNotIn(bad, flat)

    def test_it_is_not_a_source_for_any_hazard(self):
        flat = {i for groups in db.HAZARD_SOURCES.values() for g in groups for i in g}
        self.assertNotIn("pmd_cold_low", flat)

    def test_the_reason_is_written_down_where_the_decision_lives(self):
        """Measured rejections must leave a record, or the next person redoes the work."""
        src = _src("decision_board.py")
        self.assertIn("TMIN2M", src)
        self.assertIn("floored at zero", src)
