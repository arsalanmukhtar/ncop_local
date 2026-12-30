"""Contract tests for the weekly outlook.

Three things are pinned here, because all three are the kind of thing that rots quietly:

1. The outlook must stay a COMPOSITION. If it ever grows a network call, an Earth Engine import or
   a hazard calculation of its own, the board stops being the single place a level is decided.
2. Every hazard the board carries must have outlook copy, and every impact/action sentence must
   either carry a citation or admit in its gap note that it is NCOP's own drafting. This is the
   same discipline tests_hazard_season_evidence.py applies to the seasons.
3. The verb phrases in the JS must match the Python. They are duplicated on purpose (the browser
   composes the clipboard text), and a silent drift would put two different sentences in front of
   the operator and the person they paste it to.
"""
from __future__ import annotations

import ast
import json
import os
import re
from datetime import date

from django.test import SimpleTestCase

from . import board_outlook as bo

HERE = os.path.dirname(os.path.abspath(__file__))
JS = os.path.normpath(os.path.join(HERE, "..", "..", "frontend", "src", "modules", "decision-board.js"))

LADDER = ["Normal", "Watch", "Advisory", "Warning", "Severe"]
HAZARDS = {"rain": "Heavy rain", "snow": "Snow", "heat": "Heat", "cold": "Cold",
           "wind": "Strong wind", "storm": "Thunderstorms", "landslide": "Landslides",
           "avalanche": "Snow slides", "air": "Air pollution", "fog": "Dense fog",
           "fire": "Forest and scrub fire danger", "flood": "River floods",
           "glof": "Glacial-lake floods", "food": "Food insecurity", "drought": "Drought",
           "pmd": "PMD warning"}

# Citations the project has already measured and rejected, or that were attributed to the wrong
# author once and must not come back. Kept in step with tests_hazard_season_evidence.BANNED.
BANNED = ("Dahal & Hasegawa", "European Avalanche Warning Services", "Dare & McBride",
          "ICIMOD (2011)")
# A citation has to be checkable: an author and a year, a document number, or a URL.
VAGUE = (re.compile(r"^\s*(various|several|multiple|standard|common)\b", re.I),
         re.compile(r"\b(literature|studies|research)\b\s*$", re.I))


def _districts():
    return [
        {"i": 0, "name": "Chaman", "province": "Balochistan", "hazards": [
            {"h": "rain", "lvl": 3, "day": 0, "v": "62 mm rain on average", "src": "ECMWF IFS",
             "conf": 0.62, "people": 180000, "x": {"roads_km": 410.4, "schools": 220}},
            {"h": "landslide", "lvl": 2, "day": 1, "v": "possible", "src": "NCOP rule", "conf": 0.5}],
         "sit": [{"k": "landslide_road", "lvl": 3, "day": 1, "where": [], "why": "rain",
                  "detail": None, "conf": 0.5,
                  "what": "N25: 14 km of road under landslide risk"}]},
        {"i": 1, "name": "Pishin", "province": "Balochistan", "hazards": [
            {"h": "rain", "lvl": 3, "day": 0, "v": "55 mm rain on average", "src": "ECMWF IFS",
             "conf": 0.62, "people": 90000, "x": {"roads_km": 200.0}}]},
        {"i": 2, "name": "Lahore", "province": "Punjab", "hazards": [
            {"h": "fog", "lvl": 3, "day": 0, "v": "300 m visibility", "src": "PMD station",
             "conf": 0.9, "people": 11000000, "x": None},
            {"h": "air", "lvl": 2, "day": 0, "v": "AQI 210", "src": "Air Quality Watch",
             "conf": 0.8},
            {"h": "food", "lvl": 1, "day": None, "v": "Watch", "src": "Food Security Watch",
             "conf": 0.6}]},
    ]


def _doc():
    return bo.compose(_districts(), HAZARDS, LADDER, lanes={"food": "background"},
                      situation={"kinds": {"landslide_road": "Landslides onto a road"}},
                      infra_labels={"roads_km": "km of road", "schools": "schools"},
                      today=date(2026, 12, 8))


class Composition(SimpleTestCase):
    """It must word the board's numbers, never go and get its own."""

    def test_no_network_or_earth_engine(self):
        src = open(os.path.join(HERE, "board_outlook.py"), encoding="utf-8").read()
        tree = ast.parse(src)
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(a.name.split(".")[0] for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module.split(".")[0])
        for bad in ("requests", "urllib", "httpx", "ee", "socket", "http"):
            self.assertNotIn(bad, names,
                             f"board_outlook imports {bad}: the outlook must compose the board's "
                             "own numbers, not fetch anything")

    def test_imports_nothing_that_computes_a_hazard(self):
        """aqi_engine is the one exception, and only for the EPA health wording."""
        src = open(os.path.join(HERE, "board_outlook.py"), encoding="utf-8").read()
        rel = re.findall(r"from \.(\w+) import", src)
        self.assertEqual(set(rel), {"aqi_engine"},
                         "the outlook may quote aqi_engine's EPA wording and nothing else; a new "
                         "import here means a level is being decided in two places")

    def test_board_calls_it_without_letting_it_break_the_board(self):
        """Anchored on the compose CALL, not on the first import of the module. The board imports
        board_outlook in more than one place now - the situation block publishes its SIT_HAZARD
        map - and keying on the first import tested whichever one happened to come first."""
        src = open(os.path.join(HERE, "decision_board.py"), encoding="utf-8").read()
        i = src.index("board_outlook.compose(")
        head = src[max(0, i - 400):i]
        self.assertIn("try:", head,
                      "the outlook is composed inside a try: a wording bug must cost the Outlook "
                      "tab, not the whole board")
        self.assertIn("except Exception", src[i:i + 600],
                      "and the except has to be right there, not swallowed by an outer handler")

    def test_compose_is_deterministic(self):
        a, b = _doc(), _doc()
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))


class Shape(SimpleTestCase):
    def test_today_and_six_days_ahead_with_pmd_style_labels(self):
        """PMD's own weekly outlook runs today plus six: 8 December through 14 December."""
        doc = _doc()
        self.assertEqual(len(doc["days"]), 7)
        self.assertEqual(doc["days"][0]["label"], "8 December, 2026 Tuesday")
        self.assertEqual(doc["days"][0]["when"], "Today")
        self.assertEqual(doc["days"][1]["when"], "Tomorrow")
        self.assertEqual(doc["days"][3]["when"], "In 3 days")
        self.assertEqual(doc["days"][-1]["when"], "In 6 days")
        self.assertEqual([d["date"] for d in doc["days"]][-1], "2026-12-14")

    def test_the_outlook_never_starts_before_today(self):
        """A board document outliving its build date must not offer a past day as still ahead."""
        doc = _doc()
        self.assertEqual(doc["days"][0]["date"], doc["issued"])
        self.assertEqual([d["date"] for d in doc["days"]],
                         sorted(d["date"] for d in doc["days"]))
        self.assertTrue(all(d["date"] >= doc["issued"] for d in doc["days"]))

    def test_the_browser_drops_a_day_that_has_already_gone(self):
        with open(JS, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("ol.days.filter((d) => !d.date || d.date >= today)", src,
                      "a page left open across midnight would keep offering yesterday")

    def test_districts_group_by_province_and_level(self):
        rec = [r for r in _doc()["days"][0]["recs"] if r["h"] == "rain"][0]
        self.assertEqual(rec["lvl"], 3)
        self.assertEqual(rec["where"], [{"p": "Balochistan", "d": ["Chaman", "Pishin"], "more": 0}])
        self.assertEqual(rec["n"], 2)

    def test_people_and_infrastructure_are_summed_over_the_group(self):
        rec = [r for r in _doc()["days"][0]["recs"] if r["h"] == "rain"][0]
        self.assertEqual(rec["people"], 270000)
        self.assertEqual(rec["x"], {"roads_km": 610, "schools": 220})

    def test_a_dayless_entry_is_filed_under_today_not_dropped(self):
        """Background lanes and watch levels carry no forecast day; they still have to appear."""
        recs = _doc()["days"][0]["recs"]
        self.assertTrue(any(r["h"] == "food" for r in recs),
                        "a hazard with day=None vanished from the outlook")

    def test_worked_example_carries_a_real_reading_with_its_unit(self):
        rec = [r for r in _doc()["days"][0]["recs"] if r["h"] == "rain"][0]
        self.assertIn("mm rain", rec["eg"])
        self.assertTrue(rec["eg"].startswith("Chaman"))

    def test_the_example_does_not_repeat_a_district_name_the_reading_already_carries(self):
        """Air readings open with their own city name: "Peshawar: Peshawar: forecast PM2.5 ..."."""
        self.assertEqual(bo._example("Peshawar", "Peshawar: forecast PM2.5 247 ug/m3"),
                         "Peshawar: forecast PM2.5 247 ug/m3")
        self.assertEqual(bo._example("Lahore", "300 m visibility"), "Lahore: 300 m visibility")

    def test_a_long_reading_is_cut_at_a_clause_not_mid_number(self):
        long = ("forecast PM2.5 247 ug/m3 (hazardous; likely range AQI 258-520; right category "
                "71% of the time at this lead in the Watch's backtest)")
        got = bo._example("Peshawar", long)
        self.assertTrue(got.endswith("…"), got)
        self.assertLess(len(got), 120)
        self.assertIn("247 ug/m3", got, "the number itself was cut away")
        self.assertNotIn("(hazardous", got)

    def test_a_short_reading_is_left_exactly_as_the_source_wrote_it(self):
        v = "62 mm rain on average; 100 mm or more over at least 10% of the district"
        self.assertEqual(bo._example("Chaman", v), f"Chaman: {v}")

    def test_measured_knock_on_effects_are_quoted_for_the_same_day(self):
        doc = _doc()
        self.assertEqual(doc["days"][0]["recs"][0]["sit"], [],
                         "a day-1 effect was attached to day 0")
        rec = [r for r in doc["days"][1]["recs"] if r["h"] == "landslide"][0]
        self.assertEqual(rec["sit"][0]["label"], "Landslides onto a road")
        self.assertIn("N25", rec["sit"][0]["what"])

    def test_an_effect_is_quoted_only_under_the_hazard_it_belongs_to(self):
        """situation.build files by district, so without SIT_HAZARD a landslide-onto-a-road effect
        would appear under the same district's Air pollution paragraph."""
        ds = _districts()
        ds[2]["hazards"].append({"h": "rain", "lvl": 2, "day": 0, "v": "30 mm rain on average",
                                 "src": "ECMWF IFS", "conf": 0.6})
        ds[2]["sit"] = [{"k": "landslide_road", "lvl": 3, "day": 0, "where": [], "why": "rain",
                         "detail": None, "conf": 0.5, "what": "N5: 9 km under landslide risk"},
                        {"k": "runoff", "lvl": 2, "day": 0, "where": [], "why": "rain",
                         "detail": None, "conf": 0.5, "what": "28 mm running off the ground"}]
        recs = {r["h"]: r for r in bo.compose(ds, HAZARDS, LADDER,
                                              situation={"kinds": {"landslide_road": "Landslides onto a road",
                                                                   "runoff": "Water running off the ground"}},
                                              today=date(2026, 12, 8))["days"][0]["recs"]}
        self.assertEqual(recs["air"]["sit"], [], "a road effect was quoted under Air pollution")
        self.assertEqual(recs["fog"]["sit"], [], "a road effect was quoted under Dense fog")
        self.assertEqual([x["k"] for x in recs["rain"]["sit"]], ["runoff"])

    def test_every_situation_kind_is_filed_under_some_hazard(self):
        from . import situation
        missing = [k for k in situation.ORDER if k not in bo.SIT_HAZARD]
        self.assertEqual(missing, [], f"situation.ORDER grew {missing}: decide which hazard each "
                                      "belongs under, or it is silently dropped from the outlook")
        for k, h in bo.SIT_HAZARD.items():
            self.assertIn(h, HAZARDS, f"{k} is filed under {h}, which is not a board hazard")

    def test_records_are_ordered_worst_first_then_life_safety_first(self):
        recs = _doc()["days"][0]["recs"]
        self.assertEqual([r["lvl"] for r in recs], sorted([r["lvl"] for r in recs], reverse=True))
        same = [r["h"] for r in recs if r["lvl"] == 3]
        self.assertEqual(same, ["rain", "fog"],
                         "within a level, the hazard order must follow HAZARD_ORDER")

    def test_quiet_days_are_empty_rather_than_absent(self):
        doc = _doc()
        self.assertEqual(doc["days"][6]["recs"], [])
        self.assertEqual(doc["districts_total"], 3)

    def test_the_copy_is_sent_once_and_not_repeated_per_record(self):
        """Measured on a real 162-district board: days 19 kB, copy 18 kB, on a 318 kB document.

        The impact and action sentences are the longest strings here. Repeating them on each of the
        ~38 records a real build produces would multiply them by about forty, which is why records
        carry only the hazard code and the level and the wording is sent once in `copy`.
        """
        doc = _doc()
        for day in doc["days"]:
            for rec in day["recs"]:
                self.assertNotIn("impact", rec)
                self.assertNotIn("action", rec)
                self.assertNotIn("chain", rec)
        copy = json.dumps(doc["copy"], separators=(",", ":"))
        self.assertLess(len(copy), 30000,
                        "the outlook copy catalogue is growing. It rides on the board document, "
                        "which is polled every ten minutes; past about 30 kB it should move to its "
                        "own versioned endpoint the way tehsil_profile did.")


class Copy(SimpleTestCase):
    def test_every_hazard_has_impact_and_action(self):
        for h in HAZARDS:
            with self.subTest(h=h):
                c = bo.COPY.get(h)
                self.assertIsNotNone(c, f"{h} has no outlook copy: it would be named with no "
                                        "impact sentence, which is the element that matters most")
                self.assertTrue(c.get("impact"), f"{h} has no impact text")
                self.assertTrue(c.get("action") or c.get("action_by_level"),
                                f"{h} has no protective action")
                self.assertTrue(c.get("chain"), f"{h} says nothing about which hazards it drags "
                                                "along: interlinkage is the point of the tab")

    def test_air_quotes_the_aqi_engine_rather_than_restating_it(self):
        from . import aqi_engine
        self.assertTrue(bo.COPY["air"]["impact"], "the AQI wording did not load")
        self.assertIn(bo.COPY["air"]["impact"][2], aqi_engine._PLAIN.values())
        self.assertIn(bo.COPY["air"]["action_by_level"][4],
                      " ".join(aqi_engine._PM_STATEMENTS["hazardous"].values()))

    def test_every_hazard_either_cites_or_admits_it_is_ncop_drafting(self):
        for h in HAZARDS:
            with self.subTest(h=h):
                c = bo.COPY[h]
                self.assertTrue(c.get("cites") or c.get("gap"),
                                f"{h}: outlook copy with neither a citation nor a gap note. Say "
                                "where the wording comes from, or say that it is NCOP's own.")

    def test_citations_are_checkable(self):
        for h, c in bo.COPY.items():
            for cite in c.get("cites") or []:
                with self.subTest(h=h, cite=cite[:40]):
                    for bad in BANNED:
                        self.assertNotIn(bad, cite, f"{bad} was measured and rejected, or "
                                                    "misattributed once; it must not come back")
                    for pat in VAGUE:
                        self.assertIsNone(pat.search(cite),
                                          "a citation must name something checkable")
                    self.assertTrue(re.search(r"\(\d{4}\)|\b(19|20)\d{2}\b|WMO-No\.|http|ORNL|DOI",
                                              cite),
                                    "a citation needs a locator: a year, a document number or a URL")

    def test_the_message_research_is_cited_with_locators(self):
        ids = {r["id"] for r in bo.REFS}
        self.assertEqual(ids, {"ornl6609", "sutton2026", "wmo1150", "cap12"})
        joined = " ".join(r["text"] for r in bo.REFS)
        self.assertIn("ORNL-6609", joined)
        self.assertIn("10.1111/1468-5973.70213", joined)
        self.assertIn("WMO-No. 1150", joined)
        for r in bo.REFS:
            self.assertTrue(r["use"].strip(), f"{r['id']} is cited without saying what it is for")

    def test_impact_leads_the_paragraph_and_the_notes_say_why(self):
        doc = _doc()
        rec = [r for r in doc["days"][0]["recs"] if r["h"] == "rain"][0]
        para = bo.paragraph(rec, HAZARDS, LADDER, doc["copy"])
        impact = bo.COPY["rain"]["impact"][3]
        act = bo.COPY["rain"]["action"]
        self.assertLess(para.index(impact), para.index(act),
                        "the protective action came before the impact: Sutton (2026) measured "
                        "impact as the element that mattered most")
        self.assertTrue(any("Sutton" in n for n in bo.NOTES))

    def test_notes_refuse_to_read_silence_as_an_all_clear(self):
        joined = " ".join(bo.NOTES).lower()
        self.assertIn("all-clear", joined)
        self.assertIn("ndma has not approved", joined)

    def test_the_outlook_does_not_claim_to_be_pmds(self):
        joined = " ".join(bo.NOTES)
        self.assertIn("not PMD's outlook", joined)
        self.assertIn("is not re-graded", joined)


class DaySummary(SimpleTestCase):
    """The day's opening paragraph: PMD's cadence, regions not districts."""

    def test_it_names_hazards_and_provinces_worst_first(self):
        doc = _doc()
        txt = doc["days"][0]["summary"]
        # Rain and fog are both Warning here, so HAZARD_ORDER breaks the tie: life-safety and
        # fast-moving first, which puts rain ahead of fog.
        self.assertTrue(txt.startswith("Heavy rain is expected in Balochistan, Warning in 2 districts."), txt)
        self.assertLess(txt.index("Dense fog"), txt.index("Air pollution"), txt)
        self.assertLess(txt.index("Air pollution"), txt.index("Food insecurity"), txt)
        self.assertNotIn("Chaman", txt, "the opening paragraph names provinces, not districts")

    def test_it_follows_the_hazards_it_is_handed(self):
        """The operator's selection narrows the records, so the summary has to be recomposed."""
        recs = [r for r in _doc()["days"][0]["recs"] if r["h"] == "rain"]
        txt = bo.day_summary(recs, HAZARDS, LADDER)
        self.assertEqual(txt, "Heavy rain is expected in Balochistan, Warning in 2 districts.")

    def test_more_than_four_hazards_are_counted_not_listed(self):
        recs = [{"h": h, "lvl": 2, "n": 1, "where": [{"p": "Punjab", "d": ["Lahore"], "more": 0}]}
                for h in ("rain", "snow", "heat", "cold", "wind", "fog")]
        txt = bo.day_summary(recs, HAZARDS, LADDER)
        self.assertEqual(txt.count("."), 5)
        self.assertIn("2 further hazards are set out below.", txt)

    def test_many_provinces_become_and_elsewhere(self):
        where = [{"p": p, "d": ["x"], "more": 0} for p in bo.PROVINCE_ORDER]
        txt = bo.day_summary([{"h": "fog", "lvl": 2, "n": 9, "where": where}], HAZARDS, LADDER)
        self.assertIn("and elsewhere", txt)
        self.assertNotIn("and and", txt)
        self.assertNotIn("Sindh", txt, "the sixth province onwards is counted, not named")

    def test_the_provinces_named_are_the_ones_at_the_level_counted(self):
        """Naming a Watch-level province and then saying "Severe in 2 districts" is a lie."""
        recs = [{"h": "fog", "lvl": 4, "n": 2, "where": [{"p": "Punjab", "d": ["Lahore"], "more": 1}]},
                {"h": "fog", "lvl": 1, "n": 6, "where": [{"p": "Sindh", "d": ["Dadu"], "more": 5}]}]
        txt = bo.day_summary(recs, HAZARDS, LADDER)
        self.assertEqual(txt, "Dense fog is expected in Punjab, Severe in 2 districts.")
        self.assertNotIn("Sindh", txt)

    def test_a_quiet_day_has_no_summary_at_all(self):
        self.assertEqual(bo.day_summary([], HAZARDS, LADDER), "")
        self.assertEqual(_doc()["days"][6]["summary"], "")

    def test_the_browser_recomposes_it_rather_than_reading_the_stored_one(self):
        with open(JS, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("#olSummary(recs)", src)
        self.assertIn("this.#olSummary(day.recs)", src)
        self.assertNotIn("day.summary", src,
                         "the stored summary covers every hazard; rendering it would ignore the "
                         "operator's selection")


class Prose(SimpleTestCase):
    def test_every_lead_phrase_is_grammatical_with_its_hazard_name(self):
        for h, label in HAZARDS.items():
            with self.subTest(h=h):
                lead = bo.LEAD.get(h, bo.LEAD_DEFAULT)
                plural = label.endswith("s") and not label.endswith("ss") and h not in ("fire",)
                if plural:
                    self.assertFalse(lead.startswith("is "),
                                     f"'{label} {lead} ...' is not English")
                else:
                    self.assertFalse(lead.startswith("are "),
                                     f"'{label} {lead} ...' is not English")

    def test_a_paragraph_carries_all_five_ornl_contents(self):
        doc = _doc()
        rec = [r for r in doc["days"][0]["recs"] if r["h"] == "rain"][0]
        para = bo.paragraph(rec, HAZARDS, LADDER, doc["copy"],
                            infra_labels={"roads_km": "km of road", "schools": "schools"})
        self.assertIn("ECMWF IFS", para)                      # source
        self.assertIn("Heavy rain", para)                     # hazard
        self.assertIn("Chaman", para)                         # location
        self.assertIn("Warning", para)                        # severity
        self.assertIn("What to do:", para)                    # guidance
        self.assertIn("km of road", para)                     # impact, measured
        self.assertNotIn("roads_km", para, "a raw exposure key leaked into the prose")

    def test_a_level_with_no_wording_of_its_own_falls_back_downwards(self):
        """Storm never reaches Severe and drought never does either; a 4 must still read."""
        rec = {"h": "storm", "lvl": 4, "where": [{"p": "Punjab", "d": ["Lahore"], "more": 0}],
               "n": 1, "people": None, "x": None, "eg": None, "src": "ECMWF IFS", "conf": 0.5,
               "sit": []}
        para = bo.paragraph(rec, HAZARDS, LADDER)
        self.assertIn("Severe", para)
        self.assertIn("thunderstorms", para.lower())

    def test_where_text_names_districts_and_counts_the_rest(self):
        self.assertEqual(bo.where_text([{"p": "Punjab", "d": ["Lahore"], "more": 0}]),
                         "Punjab (Lahore)")
        self.assertEqual(bo.where_text([{"p": "Punjab", "d": ["Lahore", "Kasur"], "more": 3}]),
                         "Punjab (Lahore, Kasur and 3 more)")
        self.assertEqual(
            bo.where_text([{"p": "Punjab", "d": ["Lahore"], "more": 0},
                           {"p": "Sindh", "d": ["Dadu"], "more": 0}]),
            "Punjab (Lahore) and Sindh (Dadu)")

    def test_narrative_covers_the_whole_week_and_says_when_nothing_is_expected(self):
        doc = _doc()
        txt = bo.narrative(doc, HAZARDS, LADDER)
        for day in doc["days"]:
            self.assertIn(day["label"], txt)
        self.assertIn("Nothing above normal", txt)

    def test_province_order_is_the_bulletin_order_not_alphabetical(self):
        self.assertEqual(bo.PROVINCE_ORDER[0], "Gilgit Baltistan")
        self.assertEqual(bo.PROVINCE_ORDER[-1], "Sindh")
        self.assertNotEqual(bo.PROVINCE_ORDER, sorted(bo.PROVINCE_ORDER))


class FrontendParity(SimpleTestCase):
    """The browser composes the clipboard text, so it duplicates two things. Pin both."""

    def _js(self):
        with open(JS, encoding="utf-8") as f:
            return f.read()

    def test_lead_phrases_match_python_exactly(self):
        src = self._js()
        m = re.search(r"const OL_LEAD = \{(.*?)\n\};", src, re.S)
        self.assertIsNotNone(m, "OL_LEAD is gone from decision-board.js")
        js = dict(re.findall(r'(\w+):\s*"([^"]+)"', m.group(1)))
        self.assertEqual(js, bo.LEAD,
                         "the Outlook tab's verb phrases have drifted from board_outlook.LEAD: the "
                         "copied text and the screen would read differently")

    def test_the_tab_exists_and_needs_a_hazard_picked(self):
        src = self._js()
        self.assertIn('"outlook", "Outlook"', src)
        self.assertIn('tab === "outlook"', src)
        m = re.search(r"const ranked = ([^;]+);", src)
        self.assertIn('tab === "outlook"', m.group(1),
                      "the Outlook tab must show the pick prompt with nothing selected, like the "
                      "other ranked tabs: an empty selection is not a quiet week")

    def test_the_tab_uses_theme_variables_and_never_a_literal_colour(self):
        css = os.path.normpath(os.path.join(HERE, "..", "..", "frontend", "src", "styles",
                                            "dashboard", "_decision-board.css"))
        with open(css, encoding="utf-8") as f:
            block = f.read().split("weekly outlook (Outlook tab)")[-1]
        hits = [ln.strip() for ln in block.splitlines()
                if re.search(r":\s*(#[0-9a-fA-F]{3,8}|rgba?\()", ln)]
        self.assertEqual(hits, [], "the Outlook tab must take every colour from an NCOP theme "
                                   "variable; only the hazard-level colours are set directly, and "
                                   f"those arrive inline from the board document: {hits}")


class TheWorstKnockOnEffectIsTheOneQuoted(SimpleTestCase):
    """One sentence per kind per record, and it must be the WORST of them.

    Before this it was whichever district the loop met first. Measured on the 28 Dec 12Z run, the
    day-4 fog line came out as "3 km of trunk, primary and secondary road" while Narowal, further
    down the district list, had 219 km of it - the reader was shown the smallest example there
    was. `mag` is the signal's size in its own unit (situation._sig); a kind that has no size
    keeps first-come behaviour exactly as before.
    """

    def _dists(self, sigs):
        return [{"i": i, "name": n, "province": "Punjab",
                 "hazards": [{"h": "fog", "lvl": 2, "day": 0, "v": "fog", "src": "ECMWF IFS",
                              "conf": 0.7}],
                 "sit": [s]}
                for i, (n, s) in enumerate(sigs)]

    def _sig(self, what, mag=None, lvl=2, kind="fog_road", where=None):
        s = {"k": kind, "lvl": lvl, "day": 0, "where": where if where is not None else [],
             "why": "saturated air", "detail": None, "conf": 0.7, "what": what}
        if mag is not None:
            s["mag"] = mag
        return s

    def _fog_sit(self, dists):
        doc = bo.compose(dists, HAZARDS, LADDER,
                         situation={"kinds": {"fog_road": "Low visibility on roads"}},
                         today=date(2026, 12, 8))
        return [s for d in doc["days"] for r in d["recs"] if r["h"] == "fog" for s in r["sit"]]

    def test_the_biggest_one_wins_whatever_order_it_arrives_in(self):
        for order in ([("Small", 3.0), ("Narowal", 219.0)], [("Narowal", 219.0), ("Small", 3.0)]):
            sit = self._fog_sit(self._dists([(n, self._sig(f"{km:,.0f} km", mag=km)) for n, km in order]))
            self.assertEqual(len(sit), 1, "more than one sentence of a kind was kept")
            self.assertIn("219 km", sit[0]["what"], f"arrival order {order} chose the smaller one")

    def test_severity_still_beats_size(self):
        """A road likely to be BLOCKED outranks one likely to have low visibility however many
        kilometres of it there are, so the level leads and the size only separates equals."""
        dists = self._dists([("A", self._sig("260 km of low visibility", mag=260.0, lvl=2)),
                             ("B", self._sig("12 km likely blocked", mag=12.0, lvl=4))])
        # Both are the same kind here only so that one of them has to be dropped.
        sit = self._fog_sit(dists)
        self.assertEqual(len(sit), 1)
        self.assertIn("blocked", sit[0]["what"])

    def test_a_kind_with_no_size_keeps_the_order_it_had(self):
        sit = self._fog_sit(self._dists([("A", self._sig("first")), ("B", self._sig("second"))]))
        self.assertEqual(len(sit), 1)
        self.assertEqual(sit[0]["what"], "first")

    def test_the_effect_says_where_it_is(self):
        """A knock-on sentence used to arrive with no district on it, so a sheet filtered to one
        province could print a road in another and the reader had no way to tell. The names come
        off the signal, and board-reports.js filters and prefixes with them."""
        sit = self._fog_sit(self._dists([("Narowal", self._sig("219 km", mag=219.0,
                                                               where=["Narowal", "Sialkot"]))]))
        self.assertEqual(sit[0]["where"], ["Narowal", "Sialkot"])

    def test_how_the_choice_was_made_is_not_published(self):
        sit = self._fog_sit(self._dists([("Narowal", self._sig("219 km", mag=219.0))]))
        self.assertNotIn("_rank", sit[0])
        self.assertEqual(sit[0]["lvl"], 2)
        self.assertEqual(sit[0]["mag"], 219.0)

    def test_low_visibility_on_roads_is_filed_under_fog(self):
        self.assertEqual(bo.SIT_HAZARD["fog_road"], "fog")
