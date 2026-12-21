"""Snow's second models: the form check, the occurrence check, and the two refusals.

Every refusal in board_snow_models is there because a measurement said so, so these tests
exist mostly to stop the refusals being quietly undone - by someone who reads "it has snow
data, why not use the amount" and does the obvious thing.
"""
import re
from datetime import date, timedelta

import numpy as np

from django.test import SimpleTestCase

from . import board_models as bmo
from . import board_snow_models as bsm
from . import decision_board as db
from . import district_reports as dr

TODAY = date(2026, 12, 11)


def entry(h="snow", lvl=1, day=0, conf=0.8, src="ECMWF IFS"):
    return {"h": h, "lvl": lvl, "day": day, "v": "x", "src": src, "conf": conf, "people": None}


def note(e, txt):
    e["note"] = f"{e['note']} · {txt}" if e.get("note") else txt


def form_doc(share=92.0, total=3.0, day=TODAY, n=3, i=0):
    sh = [None] * n
    tt = [None] * n
    sh[i], tt[i] = share, total
    return "ok", {"model": "PMD WRF", "run": "20261211000000", "stale_days": 0,
                  "share": {day.isoformat(): sh}, "total": {day.isoformat(): tt},
                  "blocks": {day.isoformat(): 8}}


def cent_doc(count=5, day=TODAY, n=3, i=0, of=5):
    names = ["GFS", "ICON", "GEM", "UKMO", "JMA"][:of]
    col = [0] * n
    col[i] = count
    per = {}
    for k, nm in enumerate(names):
        vals = [None] * n
        vals[i] = 1.0 if k < count else 0.0
        per[nm] = {day.isoformat(): vals}
    return "ok", {"model": "Five other centres", "run": "202612110000", "stale_days": 0, "of": of,
                  "names": names, "count": {day.isoformat(): col}, "ecmwf_pt": {}, "per": per}


def run(entries, form=None, cent=None):
    status = []
    touched = bsm.second_opinion(entries, status, TODAY, note,
                                 form=form if form is not None else ("preparing", {}),
                                 cent=cent if cent is not None else ("preparing", {}))
    return touched, status


class TheThreeHourBlocksTileTheDay(SimpleTestCase):
    """WRFPRS publishes a rolling 3-hour total every hour. Only one tiling of a day works."""

    def test_the_blocks_cover_a_whole_day_exactly_once(self):
        ends = bsm.BLOCK_ENDS
        self.assertEqual(len(ends), 8)
        self.assertEqual(list(ends), sorted(ends))
        hours = []
        for e in ends:
            hours += [e - 2, e - 1, e]
        self.assertEqual(sorted(hours), list(range(1, 25)),
                         "the eight blocks must cover hours 1..24 of a UTC day once each")

    def test_the_rolling_total_trap_is_written_down(self):
        src = open(bsm.__file__, encoding="utf-8").read()
        self.assertIn("ROLLING", src)
        self.assertIn("0.000 mm", src, "the verification against DAYTPE must stay recorded")

    def test_a_part_day_is_dropped_not_scaled_up(self):
        src = open(bsm.__file__, encoding="utf-8").read()
        guard = re.search(r"if blocks\[day\] < len\(BLOCK_ENDS\):\s*\n(\s*)(\S[^\n]*)", src)
        self.assertIsNotNone(guard, "the all-eight-blocks guard must still be there")
        self.assertTrue(guard.group(2).startswith("continue"),
                        "an incomplete day must be skipped outright, not partially summed; "
                        f"found {guard.group(2)!r}")

    def test_a_part_day_really_produces_nothing(self):
        """Behavioural: a run whose frames cover only part of a day yields no split for it."""
        import datetime as _dt
        from unittest import mock
        part = _dt.datetime(2026, 12, 14, 3)      # only the 03 and 06 blocks exist
        precip = {part: {}, part + _dt.timedelta(hours=3): {}}
        with mock.patch.object(bsm, "_frames", side_effect=[("20261211000000", precip),
                                                            ("20261211000000", {})]), \
             mock.patch.object(bsm, "_days", return_value=["2026-12-14"]), \
             mock.patch.object(bsm, "_utc_today", return_value=_dt.date(2026, 12, 11)), \
             mock.patch.object(bsm.os.path, "exists", return_value=False), \
             mock.patch.object(bsm.dr, "raster", return_value={
                 "n": 1, "d": np.zeros(1, np.int32), "lon": np.zeros(1), "lat": np.zeros(1),
                 "meta": []}), \
             mock.patch.object(bsm.dr, "_atomic_json"), \
             mock.patch.object(bsm.os, "listdir", return_value=[]):
            doc = bsm._build_wrf()
        self.assertEqual(doc["share"], {}, "a part-day must not reach the board at all")
        self.assertEqual(doc["blocks"], {"2026-12-14": 2}, "but it must be reported as a part-day")


class TheSplitIsTheJenningsThreshold(SimpleTestCase):
    def test_one_degree(self):
        self.assertEqual(bsm.RAIN_SNOW_C, 1.0)

    def test_the_board_tells_one_story_about_where_snow_starts(self):
        self.assertEqual(bsm.RAIN_SNOW_C, bmo.RAIN_SNOW_C,
                         "the meteogram's chance-of-snow line and this module must agree")

    def test_the_trace_threshold_matches_the_meteogram(self):
        self.assertEqual(bsm.TRACE_CM, bmo.SNOW_TRACE_CM)

    def test_jennings_is_cited(self):
        self.assertTrue(any("Jennings" in c for c in bsm.CITES))


class TemperatureIsNotRainfall(SimpleTestCase):
    """mc._read_tif erases everything below 0: a rain guard that would erase every frost."""

    def test_the_cold_share_reads_temperatures_with_the_temperature_reader(self):
        src = re.search(r"def _cold_share\(.*?\n(?=def )", open(bsm.__file__, encoding="utf-8").read(),
                        re.S).group(0)
        self.assertIn("btm.read_temp_tif", src)
        self.assertNotIn("mc._read_tif", src,
                         "mc._read_tif clamps below 0 to NaN and would erase every freezing hour")

    def test_precipitation_still_uses_the_precipitation_reader(self):
        src = re.search(r"def _build_wrf\(.*?\n(?=def )", open(bsm.__file__, encoding="utf-8").read(),
                        re.S).group(0)
        self.assertIn("mc._read_tif", src)


class MissingTemperatureIsNotSnow(SimpleTestCase):
    """Where WRF publishes no temperature, its precipitation may not be called snow."""

    class _Views:
        _MON_PRED_GDAL_LOCK = __import__("threading").Lock()

        @staticmethod
        def _mon_pred_ensure_warped(_element, it):
            return it["path"]

    def _share(self, hours):
        """hours: {offset -> temperature array}. Returns the cold share grid."""
        import datetime as _dt
        from unittest import mock
        end = _dt.datetime(2026, 12, 11, 6)
        frames = {end - _dt.timedelta(hours=k): {"path": f"f{k}"} for k in hours}
        reads = {f"f{k}": (np.array(v, np.float32), None) for k, v in hours.items()}
        with mock.patch.object(bsm.btm, "read_temp_tif", side_effect=lambda pth: reads[pth]):
            return bsm._cold_share(frames, end, self._Views)

    def test_a_cell_with_no_temperature_gets_no_snow(self):
        out = self._share({0: [-5.0, 10.0, np.nan], 1: [-5.0, 10.0, np.nan],
                           2: [-5.0, 10.0, np.nan]})
        self.assertAlmostEqual(float(out[0]), 1.0, places=5, msg="-5 degC is snow")
        self.assertAlmostEqual(float(out[1]), 0.0, places=5, msg="+10 degC is rain")
        self.assertAlmostEqual(float(out[2]), 0.0, places=5,
                               msg="no temperature means no claim of snow, not snow")

    def test_the_share_is_per_hour_not_all_or_nothing(self):
        out = self._share({0: [-2.0], 1: [5.0], 2: [5.0]})
        self.assertAlmostEqual(float(out[0]), 1.0 / 3.0, places=5,
                               msg="one cold hour in three is a third of the block's precipitation")

    def test_the_threshold_is_inclusive_at_one_degree(self):
        out = self._share({0: [bsm.RAIN_SNOW_C], 1: [bsm.RAIN_SNOW_C], 2: [bsm.RAIN_SNOW_C]})
        self.assertAlmostEqual(float(out[0]), 1.0, places=5)
        warm = self._share({0: [bsm.RAIN_SNOW_C + 0.1]} | {1: [9.0], 2: [9.0]})
        self.assertAlmostEqual(float(warm[0]), 0.0, places=5)

    def test_a_block_with_no_temperature_at_all_cannot_be_split(self):
        import datetime as _dt
        self.assertIsNone(bsm._cold_share({}, _dt.datetime(2026, 12, 11, 6), self._Views),
                          "an unsplittable block must drop the day, not assume rain")

    def test_only_the_blocks_own_three_hours_are_read(self):
        import datetime as _dt
        from unittest import mock
        end = _dt.datetime(2026, 12, 11, 6)
        frames = {end - _dt.timedelta(hours=k): {"path": f"f{k}"} for k in (0, 1, 2, 3, 4)}
        seen = []

        def read(pth):
            seen.append(pth)
            return np.array([-5.0], np.float32), None

        with mock.patch.object(bsm.btm, "read_temp_tif", side_effect=read):
            bsm._cold_share(frames, end, self._Views)
        self.assertEqual(sorted(seen), ["f0", "f1", "f2"],
                         "reading hour 03 or 04 here would double-count it in the 03 block")


class ASilentModelClaimsNothing(SimpleTestCase):
    def test_a_feed_that_is_not_ok_moves_nothing(self):
        for state in ("preparing", "stale", "unavailable"):
            e = entry()
            entries = [(0, e)]
            _t, status = run(entries, form=(state, form_doc()[1]), cent=(state, cent_doc()[1]))
            self.assertEqual(e["conf"], 0.8, f"{state} must not move a confidence")
            self.assertIsNone(e.get("note"))
            self.assertEqual(len(status), 2, "but it must still be reported in the Sources tab")

    def test_a_day_with_no_numbers_says_nothing(self):
        e = entry(day=4)
        run([(0, e)], form=form_doc(), cent=cent_doc())
        self.assertEqual(e["conf"], 0.8)

    def test_a_trace_of_precipitation_is_not_a_form_opinion(self):
        e = entry()
        run([(0, e)], form=form_doc(share=100.0, total=bsm.MIN_TOTAL_MM - 0.1))
        self.assertEqual(e["conf"], 0.8, "0.2 mm split 70/30 says nothing anyone can act on")
        e2 = entry()
        run([(0, e2)], form=form_doc(share=100.0, total=bsm.MIN_TOTAL_MM))
        self.assertGreater(e2["conf"], 0.8)


class TheFormCheckSpeaksBothWays(SimpleTestCase):
    def test_wrf_agreeing_raises_confidence(self):
        e = entry()
        run([(0, e)], form=form_doc(share=92.0, total=3.1))
        self.assertGreater(e["conf"], 0.8)
        self.assertIn("falls as snow", e["note"])
        self.assertIn("92%", e["note"])

    def test_wrf_calling_it_rain_lowers_confidence(self):
        e = entry()
        run([(0, e)], form=form_doc(share=24.0, total=1.8))
        self.assertLess(e["conf"], 0.8)
        self.assertIn("rain, not snow", e["note"])

    def test_the_boundary_is_mostly(self):
        hi = entry()
        run([(0, hi)], form=form_doc(share=bsm.MOSTLY * 100.0, total=2.0))
        self.assertGreater(hi["conf"], 0.8)
        lo = entry()
        run([(0, lo)], form=form_doc(share=bsm.MOSTLY * 100.0 - 1, total=2.0))
        self.assertLess(lo["conf"], 0.8)


class TheOccurrenceCheckCountsCentres(SimpleTestCase):
    def test_two_or_more_raises(self):
        e = entry()
        run([(0, e)], cent=cent_doc(count=2))
        self.assertGreater(e["conf"], 0.8)
        self.assertIn("2 of the 5", e["note"])

    def test_four_or_more_raises_further(self):
        two, four = entry(), entry()
        run([(0, two)], cent=cent_doc(count=2))
        run([(0, four)], cent=cent_doc(count=4))
        self.assertGreater(four["conf"], two["conf"],
                           "four centres agreeing was measured at 17.9% against 0.0% - it is worth more")

    def test_none_of_them_lowers(self):
        e = entry()
        run([(0, e)], cent=cent_doc(count=0))
        self.assertLess(e["conf"], 0.8)
        self.assertIn("none of the 5", e["note"])

    def test_one_centre_is_stated_and_changes_nothing(self):
        e = entry()
        run([(0, e)], cent=cent_doc(count=1))
        self.assertEqual(e["conf"], 0.8, "one of five is neither agreement nor disagreement")
        self.assertIn("only GFS", e["note"])

    def test_the_centres_that_agree_are_named(self):
        e = entry()
        run([(0, e)], cent=cent_doc(count=3))
        for nm in ("GFS", "ICON", "GEM"):
            self.assertIn(nm, e["note"])
        self.assertNotIn("UKMO", e["note"], "a centre that is dry must not be listed as agreeing")


class TheSnowSlideLaneBorrowsTheSameAnswers(SimpleTestCase):
    """Snow slides are read off the same ECMWF snowfall field, so the centres already fetched for
    snow say something about them too - but at the district centre, not on the slope."""

    def test_a_snow_slide_entry_is_annotated_at_all(self):
        e = entry(h="avalanche")
        touched, _ = run([(0, e)], cent=cent_doc(count=4))
        self.assertEqual(touched, 1, "snow slides had no second opinion of any kind before this")
        self.assertIn("4 of the 5", e["note"])

    def test_it_counts_for_half_of_what_the_snow_lane_gets(self):
        snow, slide = entry(h="snow", conf=0.6), entry(h="avalanche", conf=0.6)
        run([(0, snow)], cent=cent_doc(count=2))
        run([(0, slide)], cent=cent_doc(count=2))
        self.assertGreater(slide["conf"], 0.6, "agreement still counts for something")
        self.assertLess(slide["conf"], snow["conf"], "but less than on the snow lane")
        # Confidence is rounded to two decimals, so the halving is exact BEFORE rounding and
        # only approximate after it: 0.6 x 1.08 = 0.648 -> 0.65, while 0.6 x 1.04 = 0.624 ->
        # 0.62. Assert the value the code actually publishes rather than an exact half of it.
        self.assertEqual(slide["conf"],
                         round(0.6 * (1.0 + bsm.CENTRES_AGREE * bsm.AVALANCHE_SCALE), 2))

    def test_a_quiet_centre_lowers_it_only_half_as_far(self):
        snow, slide = entry(h="snow", conf=0.6), entry(h="avalanche", conf=0.6)
        run([(0, snow)], cent=cent_doc(count=0))
        run([(0, slide)], cent=cent_doc(count=0))
        self.assertLess(slide["conf"], 0.6)
        self.assertGreater(slide["conf"], snow["conf"],
                           "a dry district centre says little about the steep ground above it")

    def test_the_note_admits_the_centre_is_not_the_slope(self):
        e = entry(h="avalanche")
        run([(0, e)], cent=cent_doc(count=4))
        self.assertIn("not the steep ground", e["note"],
                      "an operator reading a raised confidence must be told where it was measured")

    def test_the_snow_lane_is_left_exactly_as_it_was(self):
        e = entry(h="snow")
        run([(0, e)], cent=cent_doc(count=4))
        self.assertNotIn("not the steep ground", e["note"], "the caveat belongs to snow slides only")

    def test_no_other_hazard_is_touched(self):
        for h in ("rain", "cold", "landslide", "fog"):
            e = entry(h=h)
            touched, _ = run([(0, e)], form=form_doc(), cent=cent_doc(count=4))
            self.assertEqual(touched, 0, f"{h} is not read off the snowfall field")
            self.assertIsNone(e.get("note"))

    def test_the_scale_really_is_a_reduction(self):
        self.assertGreater(bsm.AVALANCHE_SCALE, 0.0)
        self.assertLess(bsm.AVALANCHE_SCALE, 1.0, "a borrowed answer must count for less than its own")


class TheModelsAddUpRatherThanCompound(SimpleTestCase):
    def test_two_checks_agreeing_is_worth_more_than_one(self):
        one, both = entry(conf=0.6), entry(conf=0.6)
        run([(0, one)], form=form_doc())
        run([(0, both)], form=form_doc(), cent=cent_doc(count=2))
        self.assertGreater(both["conf"], one["conf"])

    def test_the_terms_are_small(self):
        for v in (bsm.FORM_AGREES, bsm.FORM_DIFFERS, bsm.CENTRES_AGREE,
                  bsm.CENTRES_STRONG, bsm.CENTRES_QUIET):
            self.assertLess(abs(v), 0.2, "these are nudges, not verdicts")

    def test_they_are_on_the_same_scale_as_every_other_lane(self):
        self.assertEqual(bsm.FORM_AGREES, bmo.UP_SAME)
        self.assertEqual(bsm.CENTRES_QUIET, bmo.DOWN_QUIET)

    def test_confidence_can_never_leave_its_bounds(self):
        high = entry(conf=0.95)
        run([(0, high)], form=form_doc(), cent=cent_doc(count=5))
        self.assertLessEqual(high["conf"], bmo.CONF_MAX)
        low = entry(conf=bmo.CONF_MIN)
        run([(0, low)], form=form_doc(share=5.0, total=4.0), cent=cent_doc(count=0))
        self.assertGreaterEqual(low["conf"], bmo.CONF_MIN)


class ItNeverSetsALevelOrAddsAnEntry(SimpleTestCase):
    def test_the_level_is_untouched(self):
        e = entry(lvl=2)
        run([(0, e)], form=form_doc(), cent=cent_doc(count=5))
        self.assertEqual(e["lvl"], 2)

    def test_five_centres_agreeing_does_not_add_an_entry(self):
        entries = [(0, entry())]
        run(entries, form=form_doc(), cent=cent_doc(count=5))
        self.assertEqual(len(entries), 1,
                         "the amount does not agree, so nothing here may raise snow where "
                         "ECMWF is quiet")

    def test_it_never_writes_a_value(self):
        e = entry()
        run([(0, e)], form=form_doc(), cent=cent_doc(count=5))
        self.assertEqual(e["v"], "x")

    def test_only_snow_entries_are_touched(self):
        others = [(0, entry(h=h)) for h in ("rain", "cold", "heat", "wind")]
        run(others, form=form_doc(), cent=cent_doc(count=5))
        for _i, e in others:
            self.assertEqual(e["conf"], 0.8)
            self.assertIsNone(e.get("note"))


class TheRefusedAmountStaysRefused(SimpleTestCase):
    def test_the_measurement_is_published(self):
        am = bsm.MEASURED["amount"]
        self.assertIn("REFUSED", am["what"])
        self.assertIn("0.164", am["r"])
        self.assertIn("0.323", am["r"], "PMD WRF's own amount failed too, and that is the point")

    def test_the_gaps_list_says_the_amount_has_no_second_model(self):
        gaps = " ".join(bmo.report()["gaps"])
        self.assertIn("snow AMOUNT", gaps)
        self.assertIn("0.164", gaps)

    def test_the_module_never_bands_an_amount(self):
        src = open(bsm.__file__, encoding="utf-8").read()
        self.assertNotIn("SNOW[\"bounds\"]", src)
        self.assertNotIn("dr.SNOW", src,
                         "reading the snow bands here would be the first step to grading an amount")


class TheMeteobluePenaltyIsGone(SimpleTestCase):
    """Measured at 0% detection over 489 district-days. It may agree; it may not object."""

    def _snow(self, level, day, n=3, i=0):
        lv = [0] * n
        lv[i] = level
        return {"dates": {day: {"level": lv, "coverage": [1] * n}}}

    def test_a_quiet_meteoblue_no_longer_costs_confidence(self):
        day = (db._today() + timedelta(days=0)).isoformat()
        e = entry()
        touched, quiet = db._mb_snow([(0, e)], self._snow(0, day))
        self.assertEqual(e["conf"], 0.8, "0 hits against 36 misses is not evidence against snow")
        self.assertIsNone(e.get("note"))
        self.assertEqual((touched, quiet), (0, 1), "it is still counted and reported")

    def test_meteoblue_may_still_agree(self):
        day = (db._today() + timedelta(days=0)).isoformat()
        e = entry(lvl=1)
        touched, quiet = db._mb_snow([(0, e)], self._snow(1, day))
        self.assertGreater(e["conf"], 0.8)
        self.assertIn("Meteoblue agrees", e["note"])
        self.assertEqual((touched, quiet), (1, 0))

    def test_the_measurement_is_published_beside_the_change(self):
        mb = bsm.MEASURED["meteoblue"]
        self.assertEqual(mb["pod"], 0.0)
        self.assertEqual((mb["hits"], mb["misses"]), (0, 36))
        self.assertIn("0 hits", mb["says"])
        self.assertIn("36 misses", mb["says"])
        self.assertEqual(mb["ecmwf_rate"], 7.36,
                         "the comparison is only meaningful beside what ECMWF did on the same days")

    def test_the_old_penalty_sentence_is_gone(self):
        src = open(db.__file__, encoding="utf-8").read()
        live = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn('_note(e, "Meteoblue shows almost no new snow here', live)


class TheCentresAreReadPositionally(SimpleTestCase):
    def test_a_different_location_count_is_an_error_not_a_shift(self):
        src = open(bsm.__file__, encoding="utf-8").read()
        self.assertIn("raise ValueError(f\"Open-Meteo returned {len(locs)} locations", src)
        self.assertIn("silently shifted snow forecast is worse than none", src)

    def test_a_negative_snowfall_is_clamped(self):
        self.assertEqual(bsm._cm([-0.1], 0), 0.0)
        self.assertEqual(bsm._cm([2.4], 0), 2.4)

    def test_a_missing_value_stays_missing(self):
        self.assertIsNone(bsm._cm(None, 0))
        self.assertIsNone(bsm._cm([], 0))
        self.assertIsNone(bsm._cm([None], 0))
        self.assertIsNone(bsm._cm([1.0], 5))

    def test_a_point_is_never_read_as_an_area(self):
        src = open(bsm.__file__, encoding="utf-8").read()
        self.assertIn("centroid", src)
        self.assertIn("0.26 mm", src, "the measured point-vs-area floor must stay stated")


class TheSourcesTabAlwaysSaysWhatHappened(SimpleTestCase):
    def test_both_rows_are_always_appended(self):
        _t, status = run([(0, entry())], form=form_doc(), cent=cent_doc())
        ids = [r["id"] for r in status]
        self.assertEqual(ids, ["snow_form_wrf", "snow_centres"])
        for r in status:
            self.assertTrue(r["label"])
            self.assertIn(r["state"], ("ok", "stale", "preparing", "unavailable"))

    def test_a_stale_run_says_it_is_not_used(self):
        doc = form_doc()[1]
        doc["stale_days"] = 9
        _t, status = run([(0, entry())], form=("stale", doc))
        self.assertIn("not used", status[0]["detail"])

    def test_the_rows_name_the_question_not_just_the_model(self):
        _t, status = run([(0, entry())], form=form_doc(), cent=cent_doc())
        self.assertIn("falling as snow", status[0]["label"])
        self.assertIn("expect snow", status[1]["label"])


class TheBoardWiresItIn(SimpleTestCase):
    def test_the_task_is_listed(self):
        ids = [t[0] for t in db.TASKS]
        self.assertIn("snow_model", ids)
        self.assertEqual(db._TASK_OF["_snow_model"], "snow_model")

    def test_it_runs_in_the_build(self):
        src = open(db.__file__, encoding="utf-8").read()
        self.assertIn("_second_model, _snow_model,", src)

    def test_the_accuracy_tab_carries_the_snow_block(self):
        rep = bmo.report()
        self.assertIn("snow", rep)
        for k in ("form", "occurrence", "meteoblue", "amount"):
            self.assertIn(k, rep["snow"])
        self.assertEqual(rep["snow"]["form"]["r"], 0.928)
        self.assertEqual(rep["snow"]["occurrence"]["n"], 1141)

    def test_snow_is_not_forced_into_the_band_agreement_table(self):
        rep = bmo.report()
        self.assertFalse([r for r in rep["rows"] if r["h"] == "snow"],
                         "its two checks are not band agreement on an amount and must not be "
                         "printed in those columns")


class TheWholeDayIsRequired(SimpleTestCase):
    def test_the_minimum_total_is_a_millimetre(self):
        self.assertEqual(bsm.MIN_TOTAL_MM, 1.0)

    def test_the_run_age_limit_matches_the_temperature_module(self):
        from . import board_temp_models as btm
        self.assertEqual(bsm.WRF_MAX_RUN_AGE_D, btm.WRF_MAX_RUN_AGE_D)

    def test_the_cached_files_are_bounded(self):
        self.assertLessEqual(bsm.WRF_KEEP_FILES, 8)
        src = open(bsm.__file__, encoding="utf-8").read()
        self.assertIn("keep[:-WRF_KEEP_FILES]", src)
