"""The daily series behind the Decision Board's charts, and the loader rows above them.

WHY THIS EXISTS
---------------
The District view and the Situation card now draw a bar per day for rain, snow, heat, cold
and wind. A chart is read faster than a sentence and trusted more, so a chart that disagrees
with the chip beside it is worse than no chart at all. Building this found four ways it can
disagree, every one of them measured on the real 10 Dec 2026 run:

  1. THE WRONG STATISTIC. Heat and gusts are scored on the district's hottest / windiest
     CELL ("value": "max" in the district_reports spec); everything else on the district
     mean. Charting the mean for all six put Badin's heat curve at 31.3 degC under a chip
     that read 32 degC and one level higher.

  2. COLD BOUNDS ARE HELD NEGATED. district_reports reads a cold level off the negated
     field, so MINTEMP's [-4, 0, 2, 4] means "+4 degC or below is a cold night, -4 or below
     is severe frost". Published raw, a chart draws its dashed lines at the wrong
     temperatures and bands +1 degC as Frost.

  3. A LEVEL IS NOT A BAND OF THE NUMBER. A district's level is the worst band covering at
     least a tenth of its AREA, so Haveli can sit at severe frost on its high ground while
     its mean is -0.7 degC. Re-banding the mean disagreed with the chip on 281 of 625
     day/hazard pairs, so the series carries the board's own daily level instead.

  4. RAIN IS NOT TOTAL PRECIPITATION. Snow is its own hazard and is taken out of the total.
     Charting total precipitation's level read a band high in the snow districts - Hattian,
     Swat, Mansehra, Upper Dir, Lower Kohistan: 5 of 625 pairs.

With all four fixed the measured agreement is 625 of 625. These tests pin each rule so it
cannot quietly come apart again.

The loader rows are here too, for the same reason: a task that reported "fail" because one
of eleven sources was late put a red cross next to work that had in fact succeeded.
"""

from datetime import timedelta

from django.test import SimpleTestCase

from . import board_precip_type as bpt
from . import decision_board as db
from . import district_reports as dr


class SeriesIsWiredToTheRealSpecs(SimpleTestCase):
    """Every chart's unit, bands and colours come from district_reports, never retyped."""

    def test_every_series_names_a_real_report(self):
        for name, key, label, hazard in db.SERIES:
            self.assertIn(key, dr.ECMWF, f"{name} charts {key}, which district_reports does not build")
            self.assertTrue(label.strip(), f"{name} has no chart label")

    def test_every_series_hazard_is_a_board_hazard(self):
        for name, _key, _label, hazard in db.SERIES:
            if hazard is not None:
                self.assertIn(hazard, db.HAZARDS, f"{name} claims hazard {hazard!r}, which the board cannot raise")

    def test_meta_copies_the_spec_rather_than_restating_it(self):
        for name, key, label, hazard in db.SERIES:
            m = db._series_meta(name, key, label, hazard)
            sp = dr.ECMWF[key]
            self.assertEqual(m["unit"], sp["unit"])
            self.assertEqual(m["colors"], sp["colors"])
            self.assertEqual(m["labels"], sp["labels"])
            self.assertEqual(m["what"], sp.get("what"))

    def test_bands_and_colours_line_up(self):
        """Five colours and five labels for four thresholds, or a bar gets no colour."""
        for name, key, label, hazard in db.SERIES:
            m = db._series_meta(name, key, label, hazard)
            self.assertEqual(len(m["colors"]), len(m["bounds"]) + 1, f"{name}: colours do not match its bands")
            self.assertEqual(len(m["labels"]), len(m["bounds"]) + 1, f"{name}: labels do not match its bands")

    def test_the_statistic_is_published_so_the_chart_can_say_which_it_is(self):
        stats = {m["k"]: m["stat"] for m in
                 (db._series_meta(n, k, l, h) for n, k, l, h in db.SERIES)}
        self.assertEqual(stats["heat"], "max", "the heat chip quotes the hottest cell; the chart must say so")
        self.assertEqual(stats["wind"], "max", "the gust chip quotes the windiest cell; the chart must say so")
        self.assertEqual(stats["rain"], "mean")
        self.assertEqual(stats["snow"], "mean")
        self.assertEqual(stats["tmin"], "mean")


class TheOneChartWhoseBandIsNotTheLevel(SimpleTestCase):
    """CAPE. Every other chart's colour is the level the board assigned; this one's is not."""

    def test_thunderstorm_fuel_carries_a_caution(self):
        m = db._series_meta("cape", "ecmwf_cape", "Thunderstorm fuel", "storm")
        self.assertTrue(m["caution"], "a fuel band drawn in hazard colours must say it is not a level")
        c = m["caution"].lower()
        self.assertIn("not the thunderstorm level", c)
        self.assertIn("10 mm", c, "the rain requirement is what makes the fuel band misleading alone")
        self.assertIn("shear", c, "the reason the lane is capped must travel with it")

    def test_no_other_series_needs_a_caution(self):
        """If a second series ever needs one, the chart's promise has been broken twice."""
        for name, key, label, hazard in db.SERIES:
            if name == "cape":
                continue
            self.assertIsNone(db._series_meta(name, key, label, hazard)["caution"],
                              f"{name} now disagrees with its own chip and nothing says so")

    def test_storm_has_a_chart_at_all(self):
        """It was the only weather hazard with a single infographic."""
        self.assertIn("storm", [h for _n, _k, _l, h in db.SERIES])


class ColdBoundsAreRealTemperatures(SimpleTestCase):
    """Bug 2: the stored cold bounds are negated, and a chart must not draw them raw."""

    def test_cold_bounds_are_turned_back_into_temperatures(self):
        m = db._series_meta("tmin", "ecmwf_min_temp", "Lowest temperature", "cold")
        self.assertTrue(m["cold"])
        self.assertEqual(m["bounds"], [4, 0, -2, -4],
                         "a frost threshold of -4 degC must not be published as +4")

    def test_a_warm_series_is_left_alone(self):
        m = db._series_meta("rain", "ecmwf_total_precip", "Rain", "rain")
        self.assertFalse(m["cold"])
        self.assertEqual(m["bounds"], list(dr.RAIN["bounds"]))

    def test_the_cold_bands_run_downwards(self):
        """Each cold threshold must be colder than the one before, or the chart bands backwards."""
        for key in ("ecmwf_min_temp", "ecmwf_temp_2m"):
            m = db._series_meta("x", key, "x", None)
            b = m["bounds"]
            self.assertEqual(b, sorted(b, reverse=True), f"{key}: published cold bands are not descending")

    def test_freezing_sits_on_a_real_threshold(self):
        """Frost at 0 degC is the one band an operator will check by eye."""
        self.assertIn(0, db._series_meta("tmin", "ecmwf_min_temp", "x", "cold")["bounds"])


class RainIsTotalPrecipitationMinusSnow(SimpleTestCase):
    """Bug 4: one rule, used by both the chip and the chart."""

    def test_snow_is_taken_out_of_the_total(self):
        rain, _lvl, _mr = db._rain_only(30.0, 12.0, 2)
        self.assertAlmostEqual(rain, 18.0)

    def test_a_mostly_rain_day_keeps_the_area_level(self):
        """Where almost none of it is snow, total precipitation's own area level is the honest one."""
        _rain, lvl, mostly = db._rain_only(40.0, 1.0, 3)
        self.assertTrue(mostly)
        self.assertEqual(lvl, 3)

    def test_a_snowy_day_is_graded_on_the_rain_that_is_left(self):
        """Hattian, 10 Dec 2026: 17.7 mm of rain under a total whose area level was Heavy."""
        _rain, lvl, mostly = db._rain_only(26.0, 8.3, 2)
        self.assertFalse(mostly)
        self.assertEqual(lvl, 1, "the snow's level must not be charged to the rain")

    def test_rain_never_goes_negative(self):
        rain, lvl, _mr = db._rain_only(3.0, 9.0, 1)
        self.assertEqual(rain, 0.0)
        self.assertEqual(lvl, 0)

    def test_a_dry_day_is_level_zero(self):
        self.assertEqual(db._rain_only(0.0, 0.0, 0)[1], 0)

    def test_the_rule_matches_the_published_rain_bands(self):
        for mm, want in ((9.9, 0), (10.0, 1), (24.9, 1), (25.0, 2), (50.0, 3), (100.0, 4), (260.0, 4)):
            # Half of it snow, so the rule bands the rain that is left rather than the total.
            rain, lvl, mostly = db._rain_only(mm * 2 + 1.0, mm + 1.0, 0)
            self.assertFalse(mostly)
            self.assertAlmostEqual(rain, mm)
            self.assertEqual(lvl, want, f"{mm} mm of rain banded {lvl}, expected {want}")


class ALevelIsNotABandOfTheNumber(SimpleTestCase):
    """Bug 3: the series must carry the level, not leave the chart to work it out."""

    def test_series_rows_carry_both_a_number_and_a_level(self):
        src = (db.__file__ or "")
        self.assertTrue(src)
        with open(src, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('{"v": vals, "l": levels}', text,
                      "_series must publish the board's own daily level beside the number")

    def test_the_area_rule_is_still_the_one_being_followed(self):
        """If district_reports stops using an area share, this test's premise is gone."""
        with open(dr.__file__, encoding="utf-8") as fh:
            text = fh.read()
        self.assertIn('spec.get("area_share", 0.1)', text,
                      "the district level is no longer an area share; the chart note is now wrong")


class LoaderRowsTellPartialFromBroken(SimpleTestCase):
    """Bug: ten of eleven sources ready was drawn as a failed task."""

    @staticmethod
    def rows(*states):
        return [{"id": f"s{i}", "label": f"Source {i}", "state": st} for i, st in enumerate(states)]

    def test_all_ready_is_done(self):
        self.assertEqual(db._task_state(self.rows("ok", "ok", "ok")), "done")

    def test_one_late_source_is_a_warning_not_a_failure(self):
        self.assertEqual(db._task_state(self.rows(*(["ok"] * 10 + ["unavailable"]))), "warn")

    def test_everything_unavailable_is_a_failure(self):
        self.assertEqual(db._task_state(self.rows("unavailable", "unavailable")), "fail")

    def test_a_task_with_no_sources_is_not_a_failure(self):
        self.assertEqual(db._task_state([]), "done")

    def test_being_prepared_is_a_warning(self):
        self.assertEqual(db._task_state(self.rows("ok", "preparing")), "warn")

    def test_the_detail_says_how_many_are_ready(self):
        d = db._task_detail(self.rows(*(["ok"] * 10 + ["unavailable"])))
        self.assertIn("10 of 11 ready", d)
        self.assertIn("Source 10", d)

    def test_nothing_to_report_when_all_are_ready(self):
        self.assertIsNone(db._task_detail(self.rows("ok", "ok")))


class ThePrecipitationFormRowDoesNotCryWolf(SimpleTestCase):
    """'could not be built' and 'not in yet' are different things to tell an operator."""

    def test_still_building_says_so(self):
        row = bpt.row(None, None, state="preparing")
        self.assertEqual(row["state"], "preparing")
        self.assertIn("still being built", row["detail"])

    def test_actually_broken_says_that_instead(self):
        row = bpt.row(None, None, state="unavailable")
        self.assertEqual(row["state"], "unavailable")
        self.assertIn("could not be built", row["detail"])

    def test_no_news_is_treated_as_broken_rather_than_hidden(self):
        """A missing code must not quietly read as 'fine'."""
        self.assertEqual(bpt.row(None, None)["state"], "unavailable")


class TheRiskProfileIsActuallyCalled(SimpleTestCase):
    """_risk had been written, given a loader row, and never invoked - the tab was blank."""

    def test_build_runs_the_risk_lane(self):
        with open(db.__file__, encoding="utf-8") as fh:
            text = fh.read()
        # The call site, not the definition: searching for the bare name matched `def _risk`
        # and so passed with the call deleted, which is exactly the bug being guarded.
        calls = [l for l in text.splitlines()
                 if l.strip().startswith("_risk(") and not l.lstrip().startswith("def ")]
        self.assertTrue(calls, "nothing calls _risk; the MHVRA tab will be empty")

    def test_the_risk_lane_has_a_loader_task_of_its_own(self):
        self.assertIn("mhvra", [t[0] for t in db.TASKS],
                      "the MHVRA step must appear in the loader, or a slow build looks stalled")

    def test_the_series_step_runs_before_the_board_is_published(self):
        with open(db.__file__, encoding="utf-8") as fh:
            text = fh.read()
        calls = [l for l in text.splitlines()
                 if "= _series(districts)" in l and not l.lstrip().startswith("def ")]
        self.assertTrue(calls, "nothing calls _series; every chart will be empty")


class SeriesReadsTheGradedStatistic(SimpleTestCase):
    """Bug 1, exercised end to end: _series must take max where the spec says max.

    This runs the real _series over a two-district, three-day stand-in for the ECMWF
    documents, which is the only way to catch a chart that silently falls back to the mean
    for a spec graded on its hottest cell.
    """

    @staticmethod
    def doc(key, means, maxes, levels):
        days = [(db._today() + timedelta(days=k)).isoformat() for k in range(len(means))]
        return {"spec": dr.ECMWF[key], "run": "x",
                "frames": [{"date": d} for d in days],
                "records": [{"mean": means[k], "max": maxes[k], "level": levels[k]}
                            for k in range(len(means))]}

    def run_series(self, docs):
        saved = dict(db._DOCS)
        db._DOCS.clear()
        db._DOCS.update(docs)
        try:
            districts = [{"i": 0, "name": "A"}, {"i": 1, "name": "B"}]
            days = db._series(districts)
            return days, districts
        finally:
            db._DOCS.clear()
            db._DOCS.update(saved)

    def test_heat_takes_the_hottest_cell_not_the_average(self):
        docs = {
            # Rain has to be present: it is the series' day axis.
            "ecmwf_total_precip": self.doc("ecmwf_total_precip", [[0.0, 0.0]], [[0.0, 0.0]], [[0, 0]]),
            "heat_index_fc": self.doc("heat_index_fc", [[20.0, 20.0]], [[33.0, 28.0]], [[2, 1]]),
        }
        days, districts = self.run_series(docs)
        self.assertEqual(len(days), 1)
        self.assertEqual(districts[0]["series"]["heat"]["v"], [33.0],
                         "the heat chart must quote the cell the chip quotes, not the district mean")
        self.assertEqual(districts[1]["series"]["heat"]["v"], [28.0])

    def test_gusts_take_the_windiest_cell(self):
        docs = {
            "ecmwf_total_precip": self.doc("ecmwf_total_precip", [[0.0, 0.0]], [[0.0, 0.0]], [[0, 0]]),
            "ecmwf_cyclone": self.doc("ecmwf_cyclone", [[30.0, 30.0]], [[95.0, 40.0]], [[2, 0]]),
        }
        _days, districts = self.run_series(docs)
        self.assertEqual(districts[0]["series"]["wind"]["v"], [95.0])

    def test_cold_takes_the_district_average(self):
        docs = {
            "ecmwf_total_precip": self.doc("ecmwf_total_precip", [[0.0, 0.0]], [[0.0, 0.0]], [[0, 0]]),
            "ecmwf_min_temp": self.doc("ecmwf_min_temp", [[-3.0, 6.0]], [[1.0, 9.0]], [[3, 0]]),
        }
        _days, districts = self.run_series(docs)
        self.assertEqual(districts[0]["series"]["tmin"]["v"], [-3.0],
                         "a frost chart must not be drawn from the district's warmest cell")

    def test_the_level_comes_from_the_record_not_from_the_number(self):
        """Haveli's case: a mild average over high ground that is at severe frost."""
        docs = {
            "ecmwf_total_precip": self.doc("ecmwf_total_precip", [[0.0, 0.0]], [[0.0, 0.0]], [[0, 0]]),
            "ecmwf_min_temp": self.doc("ecmwf_min_temp", [[-0.7, 6.0]], [[2.0, 9.0]], [[4, 0]]),
        }
        _days, districts = self.run_series(docs)
        self.assertEqual(districts[0]["series"]["tmin"], {"v": [-0.7], "l": [4]})

    def test_the_rain_chart_has_the_snow_taken_out(self):
        docs = {
            "ecmwf_total_precip": self.doc("ecmwf_total_precip", [[26.0, 30.0]], [[40.0, 44.0]], [[2, 2]]),
            "ecmwf_snowfall": self.doc("ecmwf_snowfall", [[8.3, 0.1]], [[12.0, 0.2]], [[3, 0]]),
        }
        _days, districts = self.run_series(docs)
        self.assertEqual(districts[0]["series"]["rain"], {"v": [17.7], "l": [1]},
                         "snow must come out of the rain chart, and take its level with it")
        self.assertEqual(districts[1]["series"]["rain"], {"v": [29.9], "l": [2]},
                         "a day that is almost all rain keeps total precipitation's area level")

    def test_no_rain_report_means_no_charts_rather_than_an_empty_axis(self):
        days, districts = self.run_series({})
        self.assertEqual(days, [])
        self.assertNotIn("series", districts[0])

    def test_a_missing_day_is_a_gap_not_a_zero(self):
        """The heat report runs one frame short of the rain report, as it really does."""
        docs = {
            "ecmwf_total_precip": self.doc("ecmwf_total_precip", [[1.0, 1.0], [2.0, 2.0]],
                                           [[1.0, 1.0], [2.0, 2.0]], [[0, 0], [0, 0]]),
            "heat_index_fc": self.doc("heat_index_fc", [[20.0, 20.0]], [[30.0, 30.0]], [[1, 1]]),
        }
        _days, districts = self.run_series(docs)
        self.assertEqual(districts[0]["series"]["heat"]["v"], [30.0, None],
                         "a day the report does not cover must be left blank, not drawn as zero")
