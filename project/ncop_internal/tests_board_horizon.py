"""How far ahead the board may speak, and the provincial roll-up built on top of it.

Two things are pinned here, and both are things a later edit could quietly undo.

THE HORIZON IS NOT A PREFERENCE. Every number in decision_board.HAZARD_HORIZON came from a
measurement - four consecutive ECMWF runs asked whether they put the same cell in the same
band for the same day - and the whole point is that snow is NOT extended while cold is. A
future edit that "tidies" these into one value would silently start ranking districts on a
day-12 snow forecast whose band agrees with the previous run barely half the time. The tests
below therefore assert the SHAPE of the rule (temperature outlives precipitation, nothing is
shorter than the week the board already had), not just the numbers.

THE PROVINCIAL ROLL-UP HAS THREE TRAPS, and each has a test:
  * a province that takes the AVERAGE of its districts hides a Severe district in a large
    quiet province;
  * people added ACROSS hazards count the same person twice, and a province can end up with
    more people affected than live in it;
  * a count of districts without the population behind it compares Balochistan to Punjab.
"""
import io
from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from . import board_provinces as bp
from . import decision_board as db
from . import district_reports as dr


class TheHorizonIsMeasuredNotChosen(SimpleTestCase):
    def test_the_board_reaches_what_ecmwf_publishes(self):
        # Measured 14 Dec 2026 against the live collection: 85 steps to forecast_hours 360.
        self.assertEqual(db.HORIZON_DAYS, 15)
        self.assertEqual(dr.HORIZON_DAYS, 15)

    def test_the_medium_range_boundary_is_the_wmo_one(self):
        # WMO-No. 485 Appendix I-4: the medium range ends at 240 h.
        self.assertEqual(db.MEDIUM_RANGE_DAYS, 10)

    def test_temperature_outlives_precipitation(self):
        """The central finding, and the reason the horizon is per hazard at all."""
        for warm in ("cold", "heat"):
            for wet in ("rain", "snow", "storm"):
                self.assertGreater(db.hazard_horizon(warm), db.hazard_horizon(wet),
                                   f"{warm} must reach further than {wet}")

    def test_snow_is_not_extended_at_all(self):
        """Snow's own numbers: within one band .79 at day 6 and .54 at day 7."""
        self.assertEqual(db.hazard_horizon("snow"), 6)
        self.assertEqual(db.hazard_horizon("avalanche"), db.hazard_horizon("snow"),
                         "snow slides are read off the snow report and cannot outlive it")

    def test_a_derived_hazard_never_outlives_the_report_it_is_read_from(self):
        self.assertLessEqual(db.hazard_horizon("landslide"), db.hazard_horizon("rain"))
        self.assertLessEqual(db.hazard_horizon("avalanche"), db.hazard_horizon("snow"))

    def test_a_hazard_ncop_does_not_forecast_is_not_ncops_to_cap(self):
        """A PMD warning carries its own validity; _ranks() is not on its path at all."""
        for h in db.SOURCE_SETS_OWN_HORIZON:
            self.assertEqual(db.hazard_horizon(h), db.HORIZON_DAYS - 1, h)
        self.assertNotIn("cold", db.SOURCE_SETS_OWN_HORIZON)
        self.assertNotIn("rain", db.SOURCE_SETS_OWN_HORIZON)

    def test_every_capped_hazard_is_actually_capped_somewhere(self):
        """A published cap that no code applies is a lie the UI would draw."""
        src = io.open(db.__file__, encoding="utf-8").read()
        for h in db.HAZARD_HORIZON:
            self.assertTrue(f'_ranks("{h}"' in src or "_ranks(code" in src,
                            f"{h} has a published horizon that nothing enforces")

    def test_no_hazard_is_shorter_than_the_week_the_board_already_had(self):
        for h in db.HAZARDS:
            self.assertGreaterEqual(db.hazard_horizon(h), db.WEEK_DAYS - 1,
                                    f"{h} would lose days it already had")

    def test_an_unlisted_hazard_keeps_the_default_week(self):
        self.assertEqual(db.hazard_horizon("a-hazard-nobody-has-added-yet"), db.LEVEL_HORIZON_DEFAULT)
        self.assertEqual(db.LEVEL_HORIZON_DEFAULT, db.WEEK_DAYS - 1)

    def test_no_horizon_reaches_past_the_data(self):
        for h, v in db.HAZARD_HORIZON.items():
            self.assertLess(v, db.HORIZON_DAYS, f"{h} claims a day ECMWF does not publish")

    def test_ranks_refuses_days_outside_the_horizon(self):
        self.assertTrue(db._ranks("cold", 14))
        self.assertFalse(db._ranks("cold", 15))
        self.assertTrue(db._ranks("snow", 6))
        self.assertFalse(db._ranks("snow", 7))
        self.assertFalse(db._ranks("rain", -1))
        self.assertFalse(db._ranks("rain", None))

    def test_a_normal_reading_never_ranks_at_any_lead(self):
        for lead in (0, 3, 6, 9, 12, 14):
            self.assertFalse(db._ranks("cold", lead, 0), lead)

    def test_the_extended_range_keeps_only_advisory_and_above(self):
        """Measured: the cold lane's Watch band inflates fourfold by day 14 while Advisory
        and above stays flat, so only the bottom rung is dropped past the medium range."""
        self.assertEqual(db.EXTENDED_MIN_LEVEL, 2)
        for lead in range(0, db.MEDIUM_RANGE_DAYS):
            self.assertTrue(db._ranks("cold", lead, 1), f"a Watch inside the medium range must stand (day {lead})")
        for lead in range(db.MEDIUM_RANGE_DAYS, db.HORIZON_DAYS):
            self.assertFalse(db._ranks("cold", lead, 1), f"a Watch at day {lead} is almost everywhere")
            for lvl in (2, 3, 4):
                self.assertTrue(db._ranks("cold", lead, lvl), f"day {lead} level {lvl}")

    def test_the_floor_does_not_touch_a_source_that_sets_its_own_horizon(self):
        """A PMD warning at Watch on day 12 is an issued warning, not an NCOP forecast."""
        self.assertTrue(db._ranks("pmd", 12, 1))

    def test_asking_without_a_level_never_applies_the_floor(self):
        """A per-frame check happens before any district's level is known."""
        self.assertTrue(db._ranks("cold", 12))
        self.assertTrue(db._ranks("cold", 14))

    def test_confidence_falls_with_lead_and_never_rises(self):
        vals = [db._conf_forecast(k) for k in range(db.HORIZON_DAYS)]
        self.assertEqual(vals, sorted(vals, reverse=True), "confidence must never rise with lead")
        self.assertGreater(vals[0], vals[-1])
        self.assertLessEqual(vals[-1], 0.5, "a fortnight ahead cannot be as good as the week")

    def test_the_first_week_of_confidence_is_unchanged(self):
        """The widening must not move numbers that were already measured and published."""
        self.assertEqual([db._conf_forecast(k) for k in range(7)],
                         [0.8, 0.8, 0.8, 0.7, 0.7, 0.7, 0.6])


class TheReportHorizonIsDecoupledFromTheSlider(SimpleTestCase):
    """Extra days cost one more band in a computePixels; extra SLIDER frames cost tile pyramids."""

    RUN = datetime(2026, 12, 14, 0, tzinfo=timezone.utc)

    def slider(self, n, first=None, key="ecmwf_total_precip"):
        first = first or self.RUN.date()
        return [{"date": (first + timedelta(days=d)).isoformat(), "time": None,
                 "url": f"/media/x_r2026121400_{d}.png"} for d in range(n)]

    def test_the_sliders_own_frames_are_untouched_and_keep_their_place(self):
        slider = self.slider(10)
        out = dr._extended_frames("ecmwf_total_precip", slider, self.RUN)
        self.assertEqual(out[:10], slider, "the slider's frames must keep index, date and url")
        self.assertGreater(len(out), len(slider))

    def test_it_reaches_the_horizon_from_a_00z_run(self):
        out = dr._extended_frames("ecmwf_total_precip", self.slider(10), self.RUN)
        self.assertEqual(len(out), dr.HORIZON_DAYS)
        self.assertEqual(out[0]["date"], "2026-12-14")
        self.assertEqual(out[-1]["date"], "2026-12-28")       # day 14 ends at 360 h exactly

    def test_a_12z_run_stops_one_day_short_because_the_run_does(self):
        run = datetime(2026, 12, 14, 12, tzinfo=timezone.utc)
        out = dr._extended_frames("ecmwf_total_precip", self.slider(10, first=run.date() + timedelta(days=1)), run)
        ends = [(datetime.fromisoformat(f["date"]).replace(tzinfo=timezone.utc)
                 + timedelta(days=1) - run).total_seconds() / 3600 for f in out]
        self.assertLessEqual(max(ends), 360, "no frame may need a step the run does not publish")

    def test_no_day_is_ever_duplicated(self):
        out = dr._extended_frames("ecmwf_total_precip", self.slider(10), self.RUN)
        dates = [f["date"] for f in out]
        self.assertEqual(len(dates), len(set(dates)))

    def test_dates_come_out_in_order(self):
        out = dr._extended_frames("ecmwf_total_precip", self.slider(10), self.RUN)
        self.assertEqual([f["date"] for f in out], sorted(f["date"] for f in out))

    def test_a_sub_daily_layer_is_left_alone(self):
        """Precipitation type and cloud cover carry an INSTANT, not a day: a date cannot build them."""
        for key in ("ecmwf_precip_type", "ecmwf_cloud_cover", "ecmwf_cape", "ecmwf_temperature_850hPa"):
            slider = self.slider(5, key=key)
            self.assertEqual(dr._extended_frames(key, slider, self.RUN), slider, key)
            self.assertNotIn(key, dr.DAILY_KEYS)

    def test_an_empty_slider_is_not_invented_from_nothing(self):
        self.assertEqual(dr._extended_frames("ecmwf_total_precip", [], self.RUN), [])

    def test_appended_frames_carry_no_url_so_nothing_mistakes_them_for_tiles(self):
        out = dr._extended_frames("ecmwf_total_precip", self.slider(10), self.RUN)
        for f in out[10:]:
            self.assertIsNone(f["url"])
            self.assertIsNone(f["time"])

    def test_the_heat_index_starts_on_its_own_first_day(self):
        """build_heat picks the first day off the 06-12 UTC window, not the run hour."""
        out = dr._extended_frames("heat_index_fc", self.slider(7), self.RUN)
        self.assertEqual(out[0]["date"], "2026-12-14")
        self.assertEqual(len(out), dr.HORIZON_DAYS)

    def test_every_daily_key_is_a_real_report_key(self):
        for k in dr.DAILY_KEYS:
            self.assertIn(k, dr.ECMWF)


LADDER = ["Normal", "Watch", "Advisory", "Warning", "Severe"]
HAZARDS = {"rain": "Heavy rain", "cold": "Cold", "snow": "Snow", "drought": "Drought"}
LANES = {"drought": "background"}
HORIZON = {"days": 15, "per_hazard": {"rain": 9, "cold": 14, "snow": 6}, "default": 6}


def district(i, name, prov, pop, hazards):
    return {"i": i, "name": name, "province": prov, "population": pop, "hazards": hazards}


def e(h, lvl, day, people=None, x=None, conf=0.7):
    return {"h": h, "lvl": lvl, "day": day, "v": "", "src": "t", "conf": conf, "people": people, "x": x}


class TheProvincialRollUpAvoidsItsThreeTraps(SimpleTestCase):
    def compose(self, districts, **kw):
        return bp.compose(districts, HAZARDS, LADDER, lanes=LANES, horizon=HORIZON, **kw)

    def test_a_province_takes_its_worst_district_not_its_average(self):
        """One Severe district among thirty quiet ones is still a Severe province."""
        rows = [district(0, "Shangla", "Khyber Pakhtunkhwa", 800_000, [e("rain", 4, 1)])]
        rows += [district(k, f"Quiet {k}", "Khyber Pakhtunkhwa", 500_000, []) for k in range(1, 31)]
        doc = self.compose(rows)
        kp = doc["provinces"][0]
        self.assertEqual(kp["name"], "Khyber Pakhtunkhwa")
        self.assertEqual(kp["worst"], 4)
        self.assertEqual(kp["worst_label"], "Severe")
        self.assertEqual(kp["at_worst"], ["Shangla"])
        self.assertEqual(kp["districts"], 31)

    def test_people_are_never_added_across_hazards(self):
        """One district under rain AND cold must not have its people counted twice."""
        rows = [district(0, "Lahore", "Punjab", 11_000_000,
                         [e("rain", 3, 1, people=900_000), e("cold", 3, 1, people=900_000)])]
        doc = self.compose(rows)
        pb = doc["provinces"][0]
        self.assertEqual(pb["hazards"]["rain"]["people"], 900_000)
        self.assertEqual(pb["hazards"]["cold"]["people"], 900_000)
        self.assertEqual(pb["lead_people"], 900_000, "the headline is ONE hazard, not the sum")
        self.assertLessEqual(pb["lead_people"], pb["population"])

    def test_people_are_never_added_across_days_of_one_spell(self):
        """A three-day rain spell over one district affects those people once, not three times."""
        rows = [district(0, "Dadu", "Sindh", 1_500_000,
                         [e("rain", 3, d, people=400_000) for d in (1, 2, 3)])]
        doc = self.compose(rows)
        self.assertEqual(doc["provinces"][0]["hazards"]["rain"]["people"], 400_000)

    def test_people_on_the_same_day_across_districts_do_add_up(self):
        rows = [district(0, "A", "Sindh", 1_000_000, [e("rain", 3, 2, people=100_000)]),
                district(1, "B", "Sindh", 1_000_000, [e("rain", 3, 2, people=250_000)])]
        doc = self.compose(rows)
        self.assertEqual(doc["provinces"][0]["hazards"]["rain"]["people"], 350_000)
        self.assertEqual(doc["provinces"][0]["lead_day"], 2)

    def test_a_hazard_that_counts_nobody_says_so_rather_than_saying_zero(self):
        """Air pollution carries no exposure figure by design. "0 people" reads as an all-clear."""
        rows = [district(0, "Lahore", "Punjab", 11_000_000, [e("rain", 3, 1, people=None)])]
        doc = self.compose(rows)
        self.assertIsNone(doc["provinces"][0]["hazards"]["rain"]["people"])
        self.assertIsNone(doc["provinces"][0]["lead_people"])

    def test_a_hazard_that_does_count_people_still_reports_them(self):
        rows = [district(0, "Lahore", "Punjab", 11_000_000, [e("rain", 3, 1, people=5)])]
        doc = self.compose(rows)
        self.assertEqual(doc["provinces"][0]["hazards"]["rain"]["people"], 5)

    def test_a_district_count_always_carries_the_population_behind_it(self):
        """37 Balochistan districts and 36 Punjab ones are not the same thing."""
        rows = [district(0, "Awaran", "Balochistan", 150_000, [e("rain", 2, 1)]),
                district(1, "Lahore", "Punjab", 11_000_000, [e("rain", 2, 1)])]
        doc = self.compose(rows)
        for p in doc["provinces"]:
            self.assertGreater(p["population"], 0)
            self.assertIsNotNone(p["share_at_worst"])
            self.assertEqual(p["people_at_worst"], p["population"])

    def test_a_hazard_past_its_measured_horizon_never_ranks_a_province(self):
        """Day 12 snow is drawn on a chart but may not make a province Severe."""
        rows = [district(0, "Skardu", "Gilgit-Baltistan", 300_000, [e("snow", 4, 12)])]
        doc = self.compose(rows)
        gb = doc["provinces"][0]
        self.assertEqual(gb["worst"], 0)
        self.assertTrue(gb["quiet"])
        self.assertNotIn("snow", gb["hazards"])

    def test_a_hazard_inside_its_horizon_still_ranks(self):
        rows = [district(0, "Skardu", "Gilgit-Baltistan", 300_000, [e("cold", 4, 12)])]
        doc = self.compose(rows)
        self.assertEqual(doc["provinces"][0]["worst"], 4)

    def test_a_background_lane_never_ranks_a_province(self):
        rows = [district(0, "Tharparkar", "Sindh", 1_600_000, [e("drought", 4, None)])]
        doc = self.compose(rows)
        sd = doc["provinces"][0]
        self.assertEqual(sd["worst"], 0)
        self.assertIn("drought", sd["hazards"], "it is still reported")
        self.assertIn("drought", sd["background_hazards"])
        self.assertNotIn("drought", sd["ranked_hazards"])

    def test_province_names_are_canonical_however_the_meta_spells_them(self):
        for raw in ("KHYBER PAKHTUNKHWA", "khyber_pakhtunkhwa", "KPK", "Khyber-Pakhtunkhwa"):
            self.assertEqual(bp.display(raw), "Khyber Pakhtunkhwa")
        for raw in ("AZAD KASHMIR", "AJK", "azad jammu and kashmir"):
            self.assertEqual(bp.display(raw), "Azad Jammu and Kashmir")
        self.assertEqual(bp.display("FEDERAL CAPITAL"), "Islamabad")
        self.assertEqual(bp.display("GILGIT_BALTISTAN"), "Gilgit-Baltistan")

    def test_the_worst_province_is_listed_first(self):
        rows = [district(0, "A", "Punjab", 1_000, [e("rain", 1, 1)]),
                district(1, "B", "Sindh", 1_000, [e("rain", 4, 1)]),
                district(2, "C", "Balochistan", 1_000, [e("rain", 2, 1)])]
        doc = self.compose(rows)
        self.assertEqual([p["name"] for p in doc["provinces"]], ["Sindh", "Balochistan", "Punjab"])

    def test_the_first_warning_day_is_the_earliest_at_warning_or_worse(self):
        rows = [district(0, "A", "Punjab", 1_000, [e("rain", 2, 1), e("rain", 3, 4), e("cold", 4, 2)])]
        doc = self.compose(rows)
        self.assertEqual(doc["provinces"][0]["first_warning_day"], 2)

    def test_a_quiet_province_says_how_many_districts_were_looked_at(self):
        rows = [district(k, f"D{k}", "Balochistan", 1_000, []) for k in range(37)]
        doc = self.compose(rows)
        self.assertTrue(doc["provinces"][0]["quiet"])
        self.assertEqual(doc["provinces"][0]["districts"], 37)

    def test_the_national_block_adds_up_to_the_provinces(self):
        rows = [district(0, "A", "Punjab", 10, [e("rain", 2, 1)]),
                district(1, "B", "Sindh", 20, [e("rain", 3, 1)])]
        doc = self.compose(rows)
        self.assertEqual(doc["national"]["districts"], 2)
        self.assertEqual(doc["national"]["population"], 30)
        self.assertEqual(doc["national"]["at_or_above"]["3"]["names"], ["Sindh"])
        self.assertEqual(sorted(doc["national"]["at_or_above"]["2"]["names"]), ["Punjab", "Sindh"])

    def test_it_fetches_nothing(self):
        """The whole module must stay pure composition, as board_outlook is.

        Checked on the parse tree, not on the text: the module's own docstring NAMES the
        modules it deliberately does not use, and a substring search flagged its prose.
        """
        import ast as _ast
        tree = _ast.parse(open(bp.__file__, encoding="utf-8").read())
        imported = set()
        for node in _ast.walk(tree):
            if isinstance(node, _ast.Import):
                imported.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, _ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
                imported.update(a.name for a in node.names)
        for banned in ("requests", "ee", "urllib", "http", "socket", "django",
                       "district_reports", "ews_layers", "decision_board", "numpy"):
            self.assertNotIn(banned, imported,
                             f"board_provinces must not import {banned}: it composes, it does not fetch")
        self.assertFalse(imported - {"__future__", "annotations"},
                         f"board_provinces should import nothing at all; it imports {sorted(imported)}")

    def test_the_headline_names_the_worst_province_and_its_people(self):
        rows = [district(0, "Dadu", "Sindh", 1_500_000, [e("rain", 4, 1, people=600_000)]),
                district(1, "Lahore", "Punjab", 11_000_000, [e("rain", 2, 1)])]
        doc = self.compose(rows)
        line = bp.headline(doc, HAZARDS, LADDER)
        self.assertIn("Sindh", line)
        self.assertIn("Severe", line)
        self.assertIn("600,000", line)
        self.assertIn("Punjab", line)

    def test_the_headline_does_not_call_a_quiet_country_an_all_clear(self):
        rows = [district(0, "A", "Punjab", 10, [])]
        line = bp.headline(self.compose(rows), HAZARDS, LADDER)
        self.assertIn("Nothing is raised", line)
        self.assertIn("1", line)

    def test_the_notes_state_the_three_rules(self):
        doc = self.compose([district(0, "A", "Punjab", 10, [])])
        joined = " ".join(doc["notes"]).lower()
        self.assertIn("worst", joined)
        self.assertIn("never across hazards", joined)
        self.assertIn("population behind", joined)
