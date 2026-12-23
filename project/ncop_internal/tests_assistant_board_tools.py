# project/ncop_internal/tests_assistant_board_tools.py
# ---------------------------------------------------------------------------
# Tests for the assistant's Decision Board / exposure / health tools
# (assistant_board_tools.py), Phases 1 and 2 of
# NCOP_ASSISTANT_UPGRADE_PLAN.md.
#
# These run against a SYNTHETIC board document, not a real build. A real
# build needs Earth Engine, GeoServer and about a minute, none of which
# belongs in a unit test - and a synthetic document can hold the states that
# matter but are hard to provoke on demand (a source stuck on "preparing", a
# day past a hazard's horizon, a district with nothing raised).
#
# What the synthetic document must NOT do is invent a different shape from
# the real one. The keys used here were read off decision_board.build()'s
# own return statement, and the live document produced by a real build was
# checked against them.
# ---------------------------------------------------------------------------

import unittest.mock

from django.test import SimpleTestCase

from . import assistant_board_tools as abt


def _doc(**over):
    """A small board document in the real one's shape."""
    doc = {
        "generated_at": "2026-12-23T06:00:00+00:00",
        "today": "2026-12-23",
        "ladder": ["Normal", "Watch", "Advisory", "Warning", "Severe"],
        "area_share": 0.10,
        "hazards": {
            "rain": {"label": "Heavy rain"},
            "cold": {"label": "Cold"},
            "snow": {"label": "Snow"},
            "drought": {"label": "Drought"},
        },
        "lanes": ["drought"],
        "not_ready_states": ["preparing", "unavailable"],
        "hazard_sources": {
            "rain": [["ecmwf_total_precip"]],
            "cold": [["ecmwf_min_temp"], ["ecmwf_temp_2m"]],
            "snow": [["ecmwf_snowfall"]],
        },
        "sources": [
            {"id": "ecmwf_total_precip", "label": "ECMWF rain", "state": "ok", "detail": "fine"},
            {"id": "ecmwf_min_temp", "label": "ECMWF lowest temp", "state": "preparing", "detail": "being prepared"},
            {"id": "ecmwf_temp_2m", "label": "ECMWF temperature", "state": "ok", "detail": "fine"},
            {"id": "ecmwf_snowfall", "label": "ECMWF snow", "state": "stale", "detail": "a bit old"},
        ],
        "horizon": {"rain": {"days": 10, "capped": True}, "snow": {"days": 7, "capped": True}},
        "provinces": {"provinces": [{"name": "Punjab", "worst": 2}, {"name": "Sindh", "worst": 0}]},
        "accuracy": {"lanes": [{"h": "rain", "headline": "Rain", "says": "FAR about half", "gap": "x", "on": "y"}]},
        "districts": [
            {
                "i": 0, "name": "Chitral", "province": "Khyber Pakhtunkhwa",
                "population": 500000, "area_km2": 1000,
                "hazards": [
                    {"h": "rain", "lvl": 3, "day": 0, "v": "40 mm rain", "src": "ECMWF IFS", "conf": 0.8},
                    {"h": "cold", "lvl": 2, "day": 0, "v": "-4 C", "src": "ECMWF IFS", "conf": 0.9},
                    {"h": "drought", "lvl": 4, "day": 0, "v": "severe", "src": "CHIRPS", "conf": 0.5},
                    {"h": "rain", "lvl": 1, "day": 1, "v": "5 mm rain", "src": "ECMWF IFS", "conf": 0.7},
                ],
            },
            {
                "i": 1, "name": "Hunza", "province": "Gilgit-Baltistan",
                "population": 100000, "area_km2": 2000,
                "hazards": [
                    {"h": "rain", "lvl": 1, "day": 0, "v": "3 mm rain", "src": "ECMWF IFS", "conf": 0.6},
                ],
            },
            {
                "i": 2, "name": "Karachi South", "province": "Sindh",
                "population": 2000000, "area_km2": 120,
                "hazards": [
                    {"h": "rain", "lvl": 0, "day": 0, "v": "dry", "src": "ECMWF IFS", "conf": 0.9},
                ],
            },
        ],
    }
    doc.update(over)
    return doc


def _ok(doc=None):
    return unittest.mock.patch.object(abt, "_doc", lambda: (doc or _doc(), None))


def _unready(message=abt.NOT_READY):
    return unittest.mock.patch.object(abt, "_doc", lambda: (None, message))


class TheHazardNameCanBeGivenEitherWay(SimpleTestCase):
    def test_a_hazard_key_resolves(self):
        self.assertEqual(abt._resolve_hazard(_doc(), "rain"), ("rain", None))

    def test_the_on_screen_label_resolves_too(self):
        # An operator reads "Heavy rain" off the chip, not "rain".
        self.assertEqual(abt._resolve_hazard(_doc(), "Heavy rain"), ("rain", None))

    def test_resolution_ignores_case_and_padding(self):
        self.assertEqual(abt._resolve_hazard(_doc(), "  COLD "), ("cold", None))

    def test_an_unknown_hazard_is_told_what_the_real_ones_are(self):
        key, error = abt._resolve_hazard(_doc(), "volcano")
        self.assertIsNone(key)
        self.assertIn("rain", error)


class TheLadderWordingComesFromTheBoardNotFromUs(SimpleTestCase):
    def test_level_words_are_read_from_the_document(self):
        self.assertEqual(abt._level_word(_doc(), 3), "Warning")

    def test_a_board_that_renamed_its_ladder_is_followed(self):
        # If NDMA ever approves different words, the assistant must follow
        # the board rather than keep saying the old ones.
        renamed = _doc(ladder=["None", "Low", "Medium", "High", "Very high"])
        self.assertEqual(abt._level_word(renamed, 3), "High")

    def test_an_out_of_range_level_does_not_explode(self):
        self.assertEqual(abt._level_word(_doc(), 9), "9")


class WhichDistrictsAreRaised(SimpleTestCase):
    def test_it_counts_and_lists_the_raised_districts(self):
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "rain", "day": 0})
        self.assertEqual(out["raised_count"], 2)          # Chitral 3, Hunza 1; Karachi 0 excluded
        self.assertEqual(out["districts"][0]["name"], "Chitral")
        self.assertEqual(out["districts"][0]["level_word"], "Warning")

    def test_people_are_summed_over_every_raised_district(self):
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "rain", "day": 0})
        self.assertEqual(out["people_in_raised_districts"], 600000)

    def test_min_level_filters_but_the_counts_still_cover_everything(self):
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "rain", "day": 0, "min_level": 3})
        self.assertEqual(out["raised_count"], 1)
        # level_counts is built before the filter, so the model can still say
        # how many sat at each level.
        self.assertEqual(out["level_counts"]["Normal"], 1)

    def test_the_day_offset_selects_a_different_day(self):
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "rain", "day": 1})
        self.assertEqual(out["raised_count"], 1)
        self.assertEqual(out["date"], "2026-12-24")

    def test_the_date_is_derived_from_the_boards_own_today(self):
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "rain", "day": 0})
        self.assertEqual(out["date"], "2026-12-23")

    def test_the_answer_states_the_area_share_rule(self):
        # The single most misread thing about the board: a level is an AREA
        # share, not a band of the district's mean.
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "rain"})
        self.assertIn("AREA", out["area_share_rule"])
        self.assertIn("10%", out["area_share_rule"])

    def test_a_day_past_the_hazards_horizon_is_flagged(self):
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "snow", "day": 12})
        self.assertIn("beyond_horizon", out)
        self.assertIn("7 days", out["beyond_horizon"])

    def test_a_nonsense_day_falls_back_to_today_rather_than_erroring(self):
        with _ok():
            out = abt.run_get_board_hazard_districts({"hazard": "rain", "day": "soon"})
        self.assertEqual(out["day"], 0)


class OneDistrictsCard(SimpleTestCase):
    def test_it_returns_every_raised_hazard_worst_first(self):
        with _ok():
            out = abt.run_get_board_district({"district": "Chitral"})
        self.assertEqual(out["hazards"][0]["hazard"], "Drought")   # lvl 4
        self.assertEqual(out["province"], "Khyber Pakhtunkhwa")

    def test_a_background_lane_is_marked_as_one(self):
        # Drought is a LANE: context in the card, never a ranking input.
        with _ok():
            out = abt.run_get_board_district({"district": "Chitral"})
        drought = next(h for h in out["hazards"] if h["hazard_key"] == "drought")
        self.assertTrue(drought["background_lane"])

    def test_the_district_name_is_matched_case_insensitively(self):
        with _ok():
            out = abt.run_get_board_district({"district": "hunza"})
        self.assertEqual(out["district"], "Hunza")

    def test_an_unknown_district_suggests_near_matches(self):
        with _ok():
            out = abt.run_get_board_district({"district": "karachi"})
        self.assertIn("error", out)
        self.assertIn("Karachi South", out["error"])

    def test_a_district_with_nothing_raised_says_so(self):
        with _ok():
            out = abt.run_get_board_district({"district": "Karachi South"})
        self.assertTrue(out["nothing_raised"])
        self.assertEqual(out["worst_word"], "Normal")


class WhyIsTheChipGreyedOut(SimpleTestCase):
    """The readiness tool. This is the question operators actually ask, and
    the rule behind it is subtle enough to be worth pinning hard."""

    def test_a_hazard_whose_only_source_is_ready_is_ready(self):
        with _ok():
            out = abt.run_get_board_hazard_readiness({"hazard": "rain"})
        self.assertTrue(out["ready"])
        self.assertEqual(out["waiting_for"], [])

    def test_a_hazard_is_ready_when_ANY_alternative_group_is_available(self):
        # Cold has two alternatives; ecmwf_min_temp is preparing but
        # ecmwf_temp_2m is ok, so the lane can still carry.
        with _ok():
            out = abt.run_get_board_hazard_readiness({"hazard": "cold"})
        self.assertTrue(out["ready"])

    def test_a_stale_source_does_not_block_a_lane(self):
        # Snow's only source is stale. Stale data is still used, with lowered
        # confidence - it is deliberately NOT in not_ready_states.
        with _ok():
            out = abt.run_get_board_hazard_readiness({"hazard": "snow"})
        self.assertTrue(out["ready"])

    def test_a_preparing_source_does_block_when_it_is_the_only_option(self):
        doc = _doc()
        doc["hazard_sources"]["cold"] = [["ecmwf_min_temp"]]   # drop the alternative
        with _ok(doc):
            out = abt.run_get_board_hazard_readiness({"hazard": "cold"})
        self.assertFalse(out["ready"])
        self.assertEqual(out["waiting_for"], ["ecmwf_min_temp"])

    def test_each_source_says_whether_it_is_the_blocker(self):
        doc = _doc()
        doc["hazard_sources"]["cold"] = [["ecmwf_min_temp"]]
        with _ok(doc):
            out = abt.run_get_board_hazard_readiness({"hazard": "cold"})
        blocker = next(s for s in out["sources"] if s["id"] == "ecmwf_min_temp")
        self.assertTrue(blocker["blocks_the_lane"])

    def test_the_answer_explains_that_stale_and_check_are_not_faults(self):
        with _ok():
            out = abt.run_get_board_hazard_readiness({"hazard": "rain"})
        self.assertIn("stale", out["note"])
        self.assertIn("check", out["note"])


class TheNationalPicture(SimpleTestCase):
    def test_a_background_lane_never_sets_a_districts_worst_level(self):
        # Chitral's drought is 4, its worst real hazard is rain at 3. The
        # board does not let a lane rank a district, and neither does this.
        with _ok():
            out = abt.run_get_board_overview({})
        chitral = next(d for d in out["top_districts"] if d["name"] == "Chitral")
        self.assertEqual(chitral["worst"], 3)
        self.assertEqual(chitral["worst_word"], "Warning")

    def test_it_still_reports_the_lane_in_the_hazard_list(self):
        with _ok():
            out = abt.run_get_board_overview({})
        drought = next(h for h in out["hazards"] if h["hazard_key"] == "drought")
        self.assertTrue(drought["background_lane"])

    def test_provinces_carry_their_worst_districts_word(self):
        with _ok():
            out = abt.run_get_board_overview({})
        punjab = next(p for p in out["provinces"] if p["name"] == "Punjab")
        self.assertEqual(punjab["worst_word"], "Advisory")

    def test_districts_with_nothing_raised_are_left_out_of_the_top_list(self):
        with _ok():
            out = abt.run_get_board_overview({})
        self.assertNotIn("Karachi South", [d["name"] for d in out["top_districts"]])
        self.assertEqual(out["districts_total"], 3)


class AccuracyIsReportedNotInvented(SimpleTestCase):
    def test_the_lanes_come_straight_from_the_boards_own_report(self):
        with _ok():
            out = abt.run_get_board_accuracy({})
        self.assertEqual(out["lanes"][0]["says"], "FAR about half")

    def test_the_answer_forbids_filling_an_unmeasured_gap(self):
        with _ok():
            out = abt.run_get_board_accuracy({})
        self.assertIn("not measured", out["note"].lower())


class WhenTheBoardIsNotReadyEveryToolSaysSoPlainly(SimpleTestCase):
    """A board still building is a normal state. Every tool must report it as
    such - not raise, not invent, not claim the country is quiet."""

    TOOLS = (
        ("run_get_board_overview", {}),
        ("run_get_board_hazard_districts", {"hazard": "rain"}),
        ("run_get_board_district", {"district": "Chitral"}),
        ("run_get_board_hazard_readiness", {"hazard": "rain"}),
        ("run_get_board_accuracy", {}),
    )

    def test_each_tool_returns_an_error_rather_than_raising(self):
        with _unready():
            for name, args in self.TOOLS:
                out = getattr(abt, name)(args)
                self.assertIn("error", out, name)
                self.assertIn("being prepared", out["error"], name)

    def test_no_tool_claims_zero_districts_are_raised(self):
        # The dangerous failure: answering "nothing is raised" when the truth
        # is "nothing is known yet".
        with _unready():
            out = abt.run_get_board_hazard_districts({"hazard": "rain"})
        self.assertNotIn("raised_count", out)


class TheHealthToolIsDerivedFromTheUrlconf(SimpleTestCase):
    def test_every_named_health_route_actually_exists(self):
        from django.urls import reverse
        for name in abt.HEALTH_ROUTE_NAMES:
            reverse(name)   # raises NoReverseMatch if the route was renamed

    def test_a_renamed_route_is_reported_not_silently_wrong(self):
        with unittest.mock.patch.object(abt, "HEALTH_ROUTE_NAMES", ("no-such-route",)), _unready():
            out = abt.run_get_system_health({})
        row = out["endpoints"][0]
        self.assertIsNone(row["path"])
        self.assertIn("renamed", row["detail"])

    def test_it_lists_the_sources_that_are_not_ready(self):
        with _ok():
            out = abt.run_get_system_health({})
        self.assertIn("ecmwf_min_temp", [s["id"] for s in out["sources_not_ready"]])

    def test_a_stale_source_is_not_listed_as_not_ready(self):
        with _ok():
            out = abt.run_get_system_health({})
        self.assertNotIn("ecmwf_snowfall", [s["id"] for s in out["sources_not_ready"]])


class TheToolsAreRegisteredConsistently(SimpleTestCase):
    def test_every_declared_tool_has_an_executor(self):
        declared = {t["function"]["name"] for t in abt.BOARD_TOOLS}
        self.assertEqual(declared, set(abt.BOARD_TOOL_EXECUTORS))

    def test_they_are_all_reachable_through_the_main_registry(self):
        from .assistant_tools import ALL_TOOLS, DATA_TOOL_NAMES, TOOL_EXECUTORS
        names = {t["function"]["name"] for t in ALL_TOOLS}
        for name in abt.BOARD_TOOL_NAMES:
            self.assertIn(name, names)
            self.assertIn(name, TOOL_EXECUTORS)
            self.assertIn(name, DATA_TOOL_NAMES)

    def test_the_bound_tool_count_stays_under_the_degradation_ceiling(self):
        """Multiple sources report tool selection degrading past roughly 30
        tools. 19 data tools + navigate_to + search_knowledge_base = 21.
        This test is the tripwire for that budget, not a style rule."""
        from .assistant_tools import ALL_TOOLS
        self.assertLessEqual(len(ALL_TOOLS) + 2, 30)

    def test_no_tool_schema_is_bloated(self):
        """Every schema is paid for on EVERY request. This file's tools were
        trimmed from 1455 to 1127 tokens for exactly that reason; the ceiling
        keeps a future addition from quietly undoing it."""
        import json
        for tool in abt.BOARD_TOOLS:
            approx_tokens = len(json.dumps(tool)) / 4
            self.assertLess(approx_tokens, 260, tool["function"]["name"])
