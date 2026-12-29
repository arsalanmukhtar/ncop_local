"""District area, and the contract the three board reports depend on.

The Advisory, the Weekly weather report and the Alert report are rendered in the browser from
the board document (`frontend/src/modules/board-reports.js`). They add no hazard logic: every
level, district, day, impact and action is read from the document. That makes the DOCUMENT the
thing worth pinning here, because a change to it breaks all three products silently.

THREE THINGS ARE PINNED.

AREA IS NOT A PIXEL COUNT. "Isolated", "scattered" and "widespread" are areal coverage terms,
and the reports measure them as the share of a region's AREA that a lane covers. A district is
counted on the board's own 0.025 degree raster with every cell weighted by cos(latitude): a cell
at Khunjerab covers about 13% less ground than one at Karachi, and an unweighted count would
hand the northern districts an area they do not have - which would move Gilgit-Baltistan's
coverage word up a band. The test below checks the result against the published provincial
figures, not against itself.

EVERY HAZARD MUST HAVE SOMETHING TO SAY. The alert sheet and the advisory write impact and
action from `board_outlook.copy[h]`, so a hazard with no copy prints a marked blank. That is the
honest behaviour and it is deliberate, but it should be a KNOWN list, not a surprise: the test
names the two lanes that are currently empty and fails if a third appears without anyone
noticing.

THE PMD LANE IS NEVER REPORTED. The board carries it; the products must not, because that row
re-publishes a warning someone else issued and NCOP's own sentences must not be attributed to
PMD. The test reads the JavaScript and fails if the exclusion is removed.
"""
import io
import os
import re

from django.test import SimpleTestCase

from . import district_reports as dr
from .decision_board import _district_area_km2
from .board_outlook import COPY
from .decision_board import HAZARDS

_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                   "frontend", "src", "modules", "board-reports.js")

# Published areas, km2. Provincial totals are the official figures; NCOP's boundaries are the
# same ones it maps, so these should agree closely without being identical.
PROVINCE_KM2 = {"Balochistan": 347190, "Punjab": 205344, "Sindh": 140914,
                "Khyber Pakhtunkhwa": 101741, "Federal Capital": 906}


class DistrictAreaTests(SimpleTestCase):
    def setUp(self):
        self.area = _district_area_km2()
        self.meta = dr.raster()["meta"]

    def test_every_district_has_a_positive_area(self):
        self.assertEqual(len(self.area), len(self.meta))
        for a, m in zip(self.area, self.meta):
            self.assertGreater(a, 0, f"{m['name']} has no area")

    def test_provincial_totals_match_the_published_figures(self):
        """Within 2% for the provinces; 4% for ICT.

        This is the test that would catch an unweighted count or a flipped axis. Islamabad gets
        the looser bar for a reason that is about the grid, not the method: at 906 km2 it is six
        thousandths the size of Balochistan, and the board's 0.025 degree cell is about 2.75 km
        across, so a handful of edge cells is already 2% of the territory. A province-sized area
        averages that quantisation away; a city-sized one cannot.
        """
        got = {}
        for a, m in zip(self.area, self.meta):
            got[(m.get("province") or "").replace("_", " ")] = got.get(
                (m.get("province") or "").replace("_", " "), 0) + a
        for prov, want in PROVINCE_KM2.items():
            self.assertIn(prov, got)
            err = abs(got[prov] - want) / want
            bar = 0.04 if prov == "Federal Capital" else 0.02
            self.assertLess(err, bar, f"{prov}: {got[prov]:.0f} km2 vs published {want} ({err:.1%})")

    def test_latitude_weighting_is_actually_applied(self):
        """An unweighted count overstates the north. Compare the two directly rather than
        trusting that the cos() line is still there."""
        import numpy as np
        R = dr.raster()
        h, w = R["shape"]
        did = np.where(R["pos"] >= 0, R["d"][np.maximum(R["pos"], 0)] + 1, 0).reshape(h, w)
        flat = np.bincount(did.ravel(), minlength=len(self.meta) + 1)[1:]
        north = [i for i, m in enumerate(self.meta) if (m.get("province") or "").startswith("Gilgit")]
        south = [i for i, m in enumerate(self.meta) if (m.get("province") or "") == "Sindh"]
        self.assertTrue(north and south)
        # Cells per km2: the weighting must make a northern cell cover LESS ground than a southern one.
        cells_per_km2 = lambda ix: sum(flat[i] for i in ix) / sum(self.area[i] for i in ix)
        self.assertGreater(cells_per_km2(north), cells_per_km2(south) * 1.05)

    def test_a_large_district_is_right(self):
        """Chagai is the largest district in Pakistan at about 44,748 km2."""
        d = {m["name"]: a for a, m in zip(self.area, self.meta)}
        self.assertIn("Chagai", d)
        self.assertLess(abs(d["Chagai"] - 44748) / 44748, 0.03)


class ReportContractTests(SimpleTestCase):
    def test_the_lanes_without_impact_or_action_are_the_known_two(self):
        """Rough seas and seawater in the delta have no wording yet, and their alert sheets say
        so on the page. A THIRD empty lane means a hazard was added without its copy."""
        # Over the BOARD's hazards, not COPY's keys: a lane with no entry at all is exactly the
        # case this is here to catch, and iterating COPY would step straight past it.
        empty = sorted(h for h in HAZARDS
                       if not ((COPY.get(h) or {}).get("impact") or {})
                       or not ((COPY.get(h) or {}).get("action") or (COPY.get(h) or {}).get("action_by_level")))
        self.assertEqual(empty, ["coastal", "intrusion"],
                         "a hazard gained or lost its impact/action wording: the alert sheet and the "
                         "advisory render these directly, so this changes what the products can say")

    def test_every_other_hazard_can_be_reported(self):
        for h in HAZARDS:
            if h in ("coastal", "intrusion", "pmd"):
                continue                      # pmd is never reported; see NOT_REPORTED
            c = COPY.get(h) or {}
            self.assertTrue((c.get("impact") or {}), f"{h} has no impact wording")
            self.assertTrue(c.get("action") or (c.get("action_by_level") or {}), f"{h} has no action wording")


class ReportJavaScriptTests(SimpleTestCase):
    """The products are JavaScript, but three of their rules are promises to the reader and are
    cheap to pin from here."""

    def setUp(self):
        if not os.path.exists(_JS):
            self.skipTest("frontend sources are not present in this checkout")
        self.src = io.open(_JS, encoding="utf-8").read()

    def test_the_pmd_lane_is_excluded(self):
        self.assertRegex(self.src, r'NOT_REPORTED\s*=\s*new Set\(\["pmd"\]\)')
        self.assertIn("if (NOT_REPORTED.has(r.h)) continue;", self.src)

    def test_the_rain_gate_is_the_legends_own_first_class(self):
        """0.5 mm. Lower, and the prose names districts the panel leaves blank; higher, and a
        province reads 'dry' beside a coloured map."""
        self.assertRegex(self.src, r"WET_MM\s*=\s*0\.5")

    def test_no_product_outruns_the_hazard_horizon(self):
        self.assertIn("doc.horizon?.per_hazard?.[h]", self.src)
        self.assertIn("horizonFor", self.src)

    def test_coverage_is_measured_as_area(self):
        self.assertIn("area_km2", self.src)
        self.assertRegex(self.src, r'COVER\s*=\s*\[\[0\.25,\s*"isolated"\]')

    def test_two_of_the_three_formats_are_editable(self):
        """A draft a duty officer cannot amend before issuing is of no use, so Word and a plain
        web page are both offered and the page carries no scripting that would block editing."""
        m = re.search(r"export const REPORT_FORMATS = \[(.*?)\];", self.src, re.S)
        self.assertIsNotNone(m)
        self.assertEqual(re.findall(r'\["(\w+)"', m.group(1)), ["pdf", "word", "html"])
        self.assertIn("function editableHtml(html)", self.src)
        self.assertNotIn("<script", self.src.lower().replace("<scripting", ""))

    def test_every_method_that_reads_ui_binds_it(self):
        """A bare `ui.` in a method that never wrote `const ui = this.#ui` is a ReferenceError
        that only fires when that branch renders - and it took the whole board down to a spinner
        when the report-format dropdown was added to #header(). There is no linter on this
        project, so nothing else would catch it. Cheap, exact, and it has already happened once.
        """
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        # Method bodies at class level: "  #name(args) {" ... up to the next "\n  }" at that indent.
        bad = []
        for m in re.finditer(r"\n  (?:async )?(#?\w+)\(([^)]*)\) \{\n(.*?)\n  \}\n", board, re.S):
            name, args, body = m.group(1), m.group(2), m.group(3)
            uses = re.search(r"(?<![\w.#])ui\.", body)
            if not uses:
                continue
            # `const doc = this.#doc, ui = this.#ui;` and `const { ui } = this;` both bind it.
            binds = (re.search(r"\b(?:const|let|var)\b[^;\n]*(?<![\w.])ui\s*=", body)
                     or re.search(r"\b(?:const|let|var)\s*\{[^}]*\bui\b[^}]*\}\s*=", body)
                     or re.search(r"(?<![\w.])ui\b", args))
            if not binds:
                bad.append(name)
        self.assertEqual(bad, [], f"these methods read `ui.` without binding it: {bad}")

    def test_the_format_is_not_hidden_behind_a_modifier_key(self):
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        self.assertIn('data-db-ui="rptfmt"', board)
        self.assertNotIn("e.shiftKey", board)

    def test_the_week_grid_carries_a_legend(self):
        """A grid of coloured numbers says nothing on its own: the figure is a rung and only the
        ladder names it. The legend must be built FROM the document's ladder, so a change to the
        ladder cannot leave the key behind."""
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        self.assertIn('class="db-wkleg"', board)
        self.assertRegex(board, r"doc\.ladder \|\| \[\]\)\.map")
        # the colour must never be the only carrier of the level
        self.assertRegex(board, r'class="db-cell"[\s\S]{0,420}?aria-label=')

    def test_auto_scroll_is_off_by_default_and_tears_down(self):
        """A doubled list that outlives the panel is a leak, and motion nobody asked for is a
        problem for anyone who has set 'reduce motion'."""
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        # Every tab that offers the control must start with it off, the inbox included.
        self.assertRegex(
            board,
            r"auto:\s*\{\s*situation:\s*false,\s*outlook:\s*false,\s*inbox:\s*false\s*\}")
        self.assertIn("this.#stopScroll();", board)
        self.assertRegex(board, r"#teardown\(\) \{[\s\S]{0,260}?this\.#stopScroll\(\);")
        self.assertIn("this.#syncScroll();", board)       # re-attached after every redraw

    def test_the_inbox_can_run_its_alerts_past_the_room(self):
        """The same control as the other two tabs, on the list that is actually long - 60
        alerts, where the other tabs have a week or a ranking."""
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        self.assertRegex(board, r'AUTOSCROLL_TARGET = \{[^}]*inbox:\s*"\.db-ibs\.ev"')
        self.assertIn('this.#autoToggle("inbox"', board)
        # the list it scrolls has to be the one the selector names, and has to become a panel
        self.assertRegex(board, r'class="db-ibs ev\$\{this\.#ui\.auto\.inbox \? " db-scroll" : ""\}"')

    def test_the_inbox_list_lays_its_copies_out_like_itself(self):
        """.db-ibs is its own grid with its own gap. Dropping the two marquee divs in without
        repeating that would make each copy a single grid item and collapse every gap in it -
        the mistake already made once on the ranked list."""
        css = io.open(os.path.join(os.path.dirname(_JS), "..", "styles", "dashboard",
                                   "_decision-board.css"), encoding="utf-8").read()
        self.assertRegex(css, r"\.db-ibs > \.db-mq,\s*\n\s*\.decision-board \.db-ibs > \.db-mq > \.db-mq-half \{[^}]*grid")

    def test_the_running_script_loops_without_a_seam(self):
        """The marquee only reads as continuous if the lap distance is the MEASURED height of the
        first copy, margins and gaps included. offsetTop gives that; scrollHeight does not, and a
        percentage would be wrong whenever the two copies lay out differently."""
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        self.assertIn("echo.offsetTop - half.offsetTop", board)
        self.assertIn("--db-mq-span", board)
        self.assertIn("--db-mq-dur", board)
        # The copy must not be announced twice, must not be in the tab order, and must carry no ids.
        self.assertIn('echo.setAttribute("aria-hidden", "true")', board)
        self.assertRegex(board, r'echo\.querySelectorAll\("\[id\]"\)')
        self.assertRegex(board, r"n\.tabIndex = -1")
        # ... and the panel must be put back the way it was rendered, or a redraw inherits the copy.
        self.assertRegex(board, r"#stopScroll\(\) \{[\s\S]{0,420}?while \(half\.firstChild\) el\.appendChild")

    def test_the_running_script_honours_reduced_motion(self):
        """Someone who has asked for less motion gets the list standing still AND scrollable by
        hand - a frozen marquee with its second copy still showing would read as a bug."""
        css = io.open(os.path.join(os.path.dirname(os.path.dirname(_JS)),
                                   "styles", "dashboard", "_decision-board.css"), encoding="utf-8").read()
        m = re.findall(r"@media \(prefers-reduced-motion: reduce\) \{([\s\S]*?)\n\}", css)
        blob = "\n".join(m)
        self.assertIn("db-mq-echo", blob)
        self.assertRegex(blob, r"db-mq-on[^{]*\{[^}]*animation:\s*none")
        self.assertRegex(blob, r"db-mq-on\s*\{[^}]*overflow-y:\s*auto")

    def test_the_accuracy_tab_keeps_the_base_rate_beside_every_rate(self):
        """A hit rate without its base rate is uninterpretable - the trap that once scored this
        board's rain at 99.97%. The base rate is marked in the summary tiles AND in the table."""
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        acc = board[board.index("  #accuracy() {"):board.index("  #modelAgreement() {")]
        self.assertIn('class="base"', acc)                       # the tile
        self.assertIn('<th class="db-acc-base"', acc)             # the column header
        self.assertIn('<td class="db-acc-base">', acc)            # and every cell under it
        # Every lane says what it would take to settle it, whatever its status.
        self.assertIn('class="db-acc-gap"', acc)
        for st in ("measured", "published", "not-checked"):
            self.assertIn(st, acc)

    def test_the_board_stylesheet_has_no_fixed_colours_at_all(self):
        """The board follows day, night and every Theme Studio preset, and the night theme is
        LIGHT - a fixed hex survives the switch and looks wrong in one of them.

        This used to check only a handful of new selectors, and twelve fixed colours were living
        happily outside them: an amber #d97706 on the source-state text, #16a34a on the task
        ticks, and five `var(--accent-primary, #2563eb)` / `var(--ndma-amber, #d97706)` fallbacks
        where the token named does not exist in _variables.css at all, so the hex ALWAYS won.
        The whole file is checked now. Level and hazard colours are the single exception and are
        written inline from the server document in JS, never in this stylesheet."""
        css = io.open(os.path.join(os.path.dirname(os.path.dirname(_JS)),
                                   "styles", "dashboard", "_decision-board.css"), encoding="utf-8").read()
        css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)        # a hex named in prose is not a colour
        stray = []
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css):
            sel, body = m.group(1).strip(), m.group(2)
            stray += [f"{sel.splitlines()[-1].strip()}: {h}" for h in re.findall(r"#[0-9a-fA-F]{3,8}\b", body)]
        self.assertEqual(stray, [], f"fixed colours where a theme token belongs: {stray}")

    # Custom properties the board sets on an element itself - inline from JS, or on a parent
    # rule - rather than theme tokens. They are SUPPOSED to be undeclared in the stylesheets.
    LOCAL_PROPS = {"--db-scheme", "--db-ol-c", "--db-mc", "--db-mq-dur", "--db-mq-span", "--c"}

    def test_no_rule_reads_a_theme_token_that_does_not_exist(self):
        """`var(--accent-primary, #2563eb)` reads as 'themed, with a safety net'. It is not: the
        token was never declared anywhere, so every theme drew the raw hex. Worse without a
        fallback - `background: var(--bg-elevated, var(--bg-secondary))` on the report-format
        dropdown named TWO tokens that do not exist, so it rendered with no background at all,
        and its focus outline used a third and never drew. Six phantom tokens were found this
        way (--accent-primary, --bg-elevated, --bg-secondary, --surface-raised, --ndma-amber,
        --border-color). Every token the board reads must be declared in the dashboard styles."""
        base = os.path.join(os.path.dirname(os.path.dirname(_JS)), "styles", "dashboard")
        css = io.open(os.path.join(base, "_decision-board.css"), encoding="utf-8").read()
        known = set()
        for name in os.listdir(base):
            if name.endswith(".css"):
                known |= set(re.findall(r"(--[\w-]+)\s*:", io.open(os.path.join(base, name), encoding="utf-8").read()))
        used = set(re.findall(r"var\(\s*(--[\w-]+)", css))
        self.assertEqual(sorted(used - known - self.LOCAL_PROPS), [],
                         "the board reads a custom property nothing declares")

    def test_the_prose_tables_are_allowed_to_scroll_instead_of_being_crushed(self):
        """A nine-column table in a 720px dock squeezed 'what that means' to about 20px, which
        turned one row into 200px of vertical stripe. Tables carrying a prose column get a
        minimum width and scroll sideways inside their frame instead."""
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        css = io.open(os.path.join(os.path.dirname(os.path.dirname(_JS)),
                                   "styles", "dashboard", "_decision-board.css"), encoding="utf-8").read()
        self.assertRegex(css, r"\.db-table\.db-wide\s*\{[^}]*min-width")
        self.assertRegex(css, r"\.db-table\.db-wide td:last-child\s*\{[^}]*min-width")
        # Every table that prints a sentence must carry the class, and must sit inside a wrapper.
        self.assertGreaterEqual(board.count("db-table db-src db-wide"), 4)
        for m in re.finditer(r'<table class="db-table([^"]*)"', board):
            if "db-tasktable" in m.group(1):
                continue          # three narrow columns inside the loading card; nothing to scroll
            start = board.rfind("<div", 0, m.start())
            self.assertIn("db-tablewrap", board[start:m.start()],
                          "a table outside a db-tablewrap cannot scroll and will overflow the dock")

    def test_the_sources_tab_uses_the_same_chrome_as_literature_and_accuracy(self):
        """The three reference tabs answer one question between them - where a number came from,
        how it became a level, how often it has been right - so they share one visual grammar.
        Sources are ordered problems-first: with 54 feeds, 'which one is down' is the question."""
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        meth = board[board.index("  #method() {"):board.index("  // ------------------------------------------------------------"
                                                              "---- events")]
        for cls in ("db-lit-head", "db-lit-stats", "db-lit-group", "db-lit-gh", "db-lit-count", "db-tablewrap"):
            self.assertIn(cls, meth, f"the Sources tab does not use {cls}")
        self.assertIn("RANK", meth)                       # problems first
        self.assertIn("db-state st-", meth)               # state as a chip
        # Every heading sits inside a group header; none is left loose in the panel body.
        for head in re.findall(r"<h4>([^<]+)</h4>", meth):
            self.assertRegex(meth, r'<header class="db-lit-gh"><h4>' + re.escape(head),
                             f"heading {head!r} is not inside a group header")

    def test_the_weekly_report_is_weather_only(self):
        """It is a WEATHER sheet. Air pollution, fire danger, food insecurity and drought belong
        to the advisory; putting them here would make it a different product."""
        m = re.search(r'export const WX = \[(.*?)\];', self.src, re.S)
        self.assertIsNotNone(m)
        wx = set(re.findall(r'"(\w+)"', m.group(1)))
        self.assertEqual(wx, {"rain", "snow", "heat", "cold", "wind", "storm"})


class ThePlayerThatWalksTheMapThroughTheDays(SimpleTestCase):
    """The Decision Board's day player. It owns no data: it moves `#ui.mapDay`, which is the
    same thing the "Map:" dropdown sets by hand, so what these guard is that it cannot offer a
    day the board would refuse to stand behind, and cannot keep running once it no longer
    applies. A slider that paints an empty map is worse than no slider: it reads as a forecast
    of nothing happening rather than as an absence of forecast."""

    def _board(self):
        return io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()

    def test_only_hazards_whose_level_moves_by_day_get_a_player(self):
        js = self._board()
        # A hazard earns a day player by having a reach of at least one day, so a selection of
        # nothing but standing assessments (drought, food insecurity, seawater intrusion: one
        # day-0 entry each) or quiet lanes still gets none.
        self.assertRegex(js, r"#playable\(\) \{[\s\S]{0,2600}?horizon \|\| \{\}")
        self.assertRegex(js, r"#playable\(\) \{[\s\S]{0,2600}?new Set\(hz\.capped \|\| \[\]\)")
        self.assertIn("const chosen = reaches.filter(([, r]) => r >= 1).map(([h]) => h);", js)
        self.assertRegex(js, r"#playable\(\) \{[\s\S]{0,3200}?if \(!chosen\.length\) return null;")

    def test_the_hour_player_is_gated_on_the_published_lanes_not_on_the_lead_cap(self):
        """Inside a rolling window the question is not "does NCOP cap this hazard by lead" but
        "does the server publish a 3-hourly series for it". Fog separates the two: it sets its
        own horizon, so it is NOT in horizon.capped, yet board_hourly publishes a gate lane for
        it and it is the hazard that moves most within a night. Gating the hour player on
        `capped` left a fog-only selection with no player at all while #hourLevelAt was already
        stepping it correctly."""
        js = self._board()
        self.assertIn("const fine = this.#hourSplit().fine;", js)
        self.assertRegex(js, r"const chosen = \[\.\.\.new Set\(\[\.\.\.fine, \.\.\.\[\.\.\.ui\.hazards\]"
                             r"\.filter\(\(h\) => capped\.has\(h\)\)\]\)\];")
        # #hourSplit reads the lanes the server actually published, which is what makes this
        # self-maintaining: a lane added to board_hourly.LANES gets a player with no edit here.
        self.assertRegex(js, r"#hourSplit\(\) \{[\s\S]{0,260}?this\.#hourly\?\.lanes \|\| \{\}")

    def test_it_never_offers_a_day_past_what_the_hazards_may_speak_on(self):
        """Playing a snow selection out to day 14 would animate eight blank maps: snow may set
        a level to day 6. The reach is the furthest the SELECTED hazards reach, inside the
        window the operator chose - whichever is nearer.

        For a hazard whose SOURCE sets its own horizon the published cap cannot answer this:
        hazard_horizon() returns HORIZON_DAYS-1 for every one of them, which means only "NCOP
        does not cap this". Fog is published as 14 and hazard_fog computes five days, so the
        cap would have offered a fifteen-day player and animated eleven empty maps. Those are
        measured off the document instead - which is the one place that knows."""
        js = self._board()
        self.assertRegex(js, r"if \(capped\.has\(h\)\) return Math\.min\(this\.#ui\.win, per\[h\] \?\? def\);")
        self.assertRegex(js, r"return Math\.min\(this\.#ui\.win, this\.#lastDay\(h\)\);")
        self.assertRegex(js, r"const reach = Math\.max\(\.\.\.reaches\.map\(\(\[, r\]\) => r\)\);")
        self.assertRegex(js, r"return reach >= 1 \? \{ reach, chosen \} : null;")
        # The measurement itself: the furthest day an entry actually exists on, under the same
        # province and PMD-type filters the strip below the slider is drawn with, cached per
        # document so a running player does not walk 163 districts a frame.
        self.assertRegex(js, r"#lastDay\(h\) \{[\s\S]{0,1800}?if \(k > \(m\.get\(e\.h\) \?\? -1\)\) m\.set\(e\.h, k\);")
        self.assertRegex(js, r"#lastDay\(h\) \{[\s\S]{0,1900}?this\.#lastDayCache = \{ doc: this\.#doc, key, m \};")

    def test_the_player_stops_itself_when_it_stops_applying(self):
        """Untick the last day-varying hazard, turn the map off, narrow the window to today, or
        close the dock, and a running interval would keep recolouring on a range that no longer
        exists."""
        js = self._board()
        self.assertRegex(js, r"#playTick\(\) \{[\s\S]{0,220}?if \(!p \|\| !this\.#isOpen\(\)\) return this\.#playStop\(false\);")
        self.assertRegex(js, r"#teardown\(\) \{[\s\S]{0,120}?this\.#playStop\(false\);")
        for hook in ('this.#playClamp();\n      return this.#draw();',
                     'this.#ui.hazards.clear(); this.#playClamp();'):
            self.assertIn(hook, js)
        self.assertIn('if (k === "map") { this.#ui.mapOn = e.target.checked; this.#playClamp();', js)

    def test_the_operator_can_always_take_the_wheel(self):
        """Stop, pause, step and scrub must each beat the animation rather than fight it - and
        stop puts the map back where it started, not on whatever frame it died on."""
        js = self._board()
        self.assertIn('if (t.dataset.dbAct === "playstop") return this.#playStop(true);', js)
        self.assertRegex(js, r"#playStop\(reset = true\) \{[\s\S]{0,220}?if \(reset\) this\.#posSet\(\"win\"\);")
        self.assertRegex(js, r"#playStep\(by\) \{[\s\S]{0,320}?this\.#playPause\(\);")
        self.assertRegex(js, r"#playGo\(k\) \{[\s\S]{0,160}?this\.#playPause\(\);")
        # Dragging the slider, and choosing a day from the dropdown, both stop playback.
        self.assertIn('dbUi === "playday") { this.#playPause(); this.#posSet(Number(e.target.value), true); return; }', js)
        self.assertIn('if (k === "mapday") { this.#playPause();', js)
        # Leaving the player by hand must also leave the 3-hourly step behind, or the map
        # stays frozen on a step the player is no longer on.
        self.assertIn('if (k === "mapday") { this.#playPause(); this.#ui.mapStep = null;', js)

    def test_a_frame_is_the_document_already_in_the_browser(self):
        """No fetch per day. Every frame is the same board document, so the player cannot cost
        a request, cannot fail, and cannot disagree with the list beside it."""
        js = self._board()
        body = js[js.index("#playTick() {"):js.index("#playStep(by) {")]
        for forbidden in ("fetch(", "#load(", "await "):
            self.assertNotIn(forbidden, body)
        # And one place where the day moves, so map, legend, dropdown and slider stay in step.
        self.assertRegex(js, r"#setMapDay\(v, light = false\) \{[\s\S]{0,320}?this\.#syncMap\(\);")

    def test_level_colours_on_the_day_scale_come_from_the_document(self):
        """Hazard and ladder colours are never themed anywhere in NCOP, so the ticks under the
        slider take theirs from the server document inline, not from a CSS variable."""
        js = self._board()
        self.assertRegex(js, r'db-pseg[\s\S]{0,200}?style="--c:\$\{f\.worst \? doc\.colors\[f\.worst\] : "transparent"\}"')
        css = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                   "frontend", "src", "styles", "dashboard", "_decision-board.css"),
                      encoding="utf-8").read()
        self.assertIn(".decision-board .db-pseg i", css)
        self.assertIn("background: var(--c);", css)
        # The rest of the control is theme tokens, like every other control row.
        self.assertIn(".decision-board .db-play {", css)
        self.assertIn("var(--ndma-blue)", css[css.index(".decision-board .db-play {"):])


class AKnockOnEffectSaysWhereItIsAndStaysInsideTheRegion(SimpleTestCase):
    """An alert sheet is ONE hazard over ONE region, and its Impact section quotes the measured
    knock-on effects the board attached - a road likely to be blocked, likely to have low
    visibility, with water over it.

    Those arrived with no district on them. A record spans the whole country, so a sheet filtered
    to Punjab was free to print "N-35: 64 km passable only with chains or 4x4" about Mansehra, in
    a province the sheet does not speak for, with nothing on the line to say so. The worked
    example (`eg`) had exactly this defect and had it fixed; this is the same fix for the
    effects, and it also puts the district ON the sentence, because "219 km of road likely to have
    low visibility" with no place on it is not a usable statement."""

    def _src(self):
        return io.open(_JS, encoding="utf-8").read()

    def test_an_effect_outside_the_region_is_dropped(self):
        js = self._src()
        self.assertIn('.filter((t) => !(t.where || []).length || (t.where || []).some((n) => out.d.has(n)))', js)

    def test_an_effect_that_stays_is_prefixed_with_its_district(self):
        js = self._src()
        self.assertRegex(js, r"const here = \(t\.where \|\| \[\]\)\.filter\(\(n\) => out\.d\.has\(n\)\);")
        self.assertRegex(js, r"return here\.length \? \{ \.\.\.t, what: `\$\{listed\(here\)\} \\u2014 \$\{t\.what\}` \} : t;")

    def test_an_effect_with_no_district_is_kept_rather_than_lost(self):
        """An older board document, or a national signal, carries no `where`. Dropping it would
        lose a true statement over a missing field."""
        js = self._src()
        i = js.index("out.sit = out.sit")
        self.assertIn("!(t.where || []).length ||", js[i:i + 400])

    def test_the_effects_read_worst_first(self):
        """The sheet puts impact before guidance and the worst first everywhere else (Sutton 2026,
        WMO-No. 1150); effects collected across several days arrived in day order."""
        js = self._src()
        self.assertRegex(js, r"\.sort\(\(a, b\) => \(\(b\.lvl \|\| 0\) - \(a\.lvl \|\| 0\)\) \|\| \(\(b\.mag \|\| 0\) - \(a\.mag \|\| 0\)\)\);")


class ZoomCurvesSitAtTheTopOfTheirPaintProperty(SimpleTestCase):
    """Mapbox GL accepts `["zoom"]` ONLY as the input of a top-level "step" or "interpolate".

    Nest a zoom curve inside anything else - a `case` picking between two width curves, say -
    and the style spec rejects the property, Mapbox DROPS it whole, and the layer silently
    falls back to the spec default. That is how this was found: every rated susceptibility road
    was drawing at the 1 px default while the console carried one line,

        layers.decision-board-sus-road.paint.line-width: "zoom" expression may only be used as
        input to a top-level "step" or "interpolate" expression, or in the properties of
        atmosphere.

    The fix is to turn the expression inside out - interpolate at the top, the per-feature
    `case` inside each stop output - which evaluates identically and is what the hover outline
    a few layers up was already doing. This walks the whole module so the next zoom curve
    cannot be written the wrong way round: a reviewer reading `["case", ..., ["interpolate",
    ["linear"], ["zoom"], ...]]` has no reason to suspect it, since it is valid JavaScript,
    valid JSON, and wrong only by a rule that lives in the renderer."""

    FILES = ("decision-board.js", "road-layers.js")

    @staticmethod
    def _strip_comments(js):
        """Comments out, so the rule written DOWN beside the fix is not read as a violation of
        it. `//` is only taken as a comment when it is not part of a URL, so a line carrying a
        tile template keeps its brackets and stays in the scan."""
        js = re.sub(r"/\*.*?\*/", lambda m: " " * (m.end() - m.start()), js, flags=re.S)
        return re.sub(r"(?<![:/])//[^\n]*", lambda m: " " * (m.end() - m.start()), js)

    def _modules(self):
        base = os.path.dirname(_JS)
        for name in self.FILES:
            path = os.path.join(base, name)
            if os.path.exists(path):
                # Offsets are preserved (comments become spaces), so a failure still points at
                # the real place in the file.
                yield name, self._strip_comments(io.open(path, encoding="utf-8").read())

    @staticmethod
    def _open_bracket_before(js, pos):
        """Index of the innermost `[` still open at `pos`, or -1."""
        depth, i = 0, pos - 1
        while i >= 0:
            if js[i] == "]":
                depth += 1
            elif js[i] == "[":
                if depth == 0:
                    return i
                depth -= 1
            i -= 1
        return -1

    def test_every_zoom_curve_is_the_whole_property_and_not_a_branch_of_one(self):
        seen = 0
        for name, js in self._modules():
            for m in re.finditer(r'\["zoom"\]', js):
                seen += 1
                i = self._open_bracket_before(js, m.start())
                self.assertGreaterEqual(i, 0, f"{name}: unbalanced brackets around a zoom curve")
                head = js[i:i + 20]
                self.assertRegex(head, r'^\["(interpolate|step)"',
                                 f'{name}: ["zoom"] is the input of {head!r}, which Mapbox rejects '
                                 'unless it is "step" or "interpolate"')
                # The curve itself must not be a BRANCH of a second expression. A factory that
                # returns one is fine - road-layers.js builds its widths that way, and the curve
                # still lands whole on the property at the call site - so what is checked is
                # whether the curve has an expression array around it, not what precedes it.
                parent = self._open_bracket_before(js, i)
                if parent >= 0:
                    self.assertNotRegex(
                        js[parent:parent + 16], r'^\["',
                        f'{name}: the zoom curve at offset {i} is a branch of the expression at '
                        f'{parent} ({js[parent:parent + 60]!r}). Mapbox drops the WHOLE property '
                        'when it is, and the layer draws at the spec default. Turn it inside out: '
                        'the interpolate goes on top and the per-feature case inside its stops.')
        self.assertGreater(seen, 0, "no zoom curves found: has the scan stopped looking?")

    def test_the_susceptibility_road_keeps_both_widths_it_was_drawn_with(self):
        """The two curves differ on purpose - a community-named provincial road should not read
        as loudly as a national highway an operator can call in - and turning the expression
        inside out must not have flattened them into one."""
        js = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        self.assertIn('const byNet = (osm, nat) => ["case", ["==", ["get", "net"], "osm"], osm, nat];', js)
        self.assertRegex(js, r'"line-width": \["interpolate", \["linear"\], \["zoom"\],\s*'
                             r'6, byNet\(0\.9, 1\.6\), 10, byNet\(2\.0, 3\.4\), 13, byNet\(3\.2, 5\)\]')
        # The shape that was rejected must not come back.
        self.assertNotIn('"line-width": ["case"', js)


class TheTourExplainsTheBoardOnTheBoard(SimpleTestCase):
    """The guided tour used to describe the Decision Board from the rail button, with the board
    shut. Pointing at the real controls is the point: an operator reading 'this dropdown' has to
    be able to see the dropdown."""

    def _nav(self):
        return io.open(os.path.join(os.path.dirname(_JS), "nav-controls.js"), encoding="utf-8").read()

    def test_the_tour_can_open_the_board_and_shut_it_again(self):
        js = self._nav()
        for action in ("openDecisionBoard", "openBoardHazards", "openBoardTab"):
            self.assertIn('case "%s": {' % action, js)
        self.assertIn('const boardActions = new Set(["openDecisionBoard", "openBoardHazards", "openBoardTab"]);', js)
        self.assertRegex(js, r"if \(isBoardStep\(previousStep\) && !isBoardStep\(nextStep\)\) \{[\s\S]{0,320}?closeDecisionBoardPanel\(\);")
        # and on the way out of the tour entirely
        self.assertRegex(js, r"endTour\(completed = false\) \{[\s\S]{0,900}?closeDecisionBoardPanel\(\);")

    def test_it_never_overwrites_a_selection_the_operator_made(self):
        """The panels it is about to describe are empty with no hazard ticked, so the tour ticks
        them - but only if the operator had picked none, and it puts that back."""
        js = self._nav()
        self.assertRegex(js, r"function selectBoardHazards\(\) \{[\s\S]{0,400}?if \(!el \|\| el\.querySelector\(\"\.db-hz\.on\"\)\) return false;")
        self.assertIn("if (selectBoardHazards()) this.boardHazardsPickedByTour = true;", js)
        self.assertRegex(js, r"if \(this\.boardHazardsPickedByTour\) \{\s*\n\s*clearBoardHazards\(\);")

    def test_every_board_step_points_at_something_that_exists(self):
        """A step whose target cannot be resolved is silently skipped, so a typo would quietly
        drop a step from the tour. Each board selector must be one the board actually renders."""
        js = self._nav()
        board = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8").read()
        css = io.open(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                                   "frontend", "src", "styles", "dashboard", "_decision-board.css"),
                      encoding="utf-8").read()
        targets = re.findall(r"target: ['\"]#decisionBoardModal ([^'\"]+)['\"]", js)
        self.assertGreaterEqual(len(targets), 20, "the board walkthrough lost its steps")
        for sel in targets:
            if sel.startswith("["):                       # [data-db-act="refresh"] and friends
                attr = sel.strip("[]").replace('"', "")
                self.assertTrue(attr in board or attr.split("=")[0] in board, sel)
            else:                                         # .db-title, .db-grip, .db-tabs, ...
                cls = sel.split(".")[1].split(" ")[0]
                self.assertTrue(cls in board or cls in css, sel)

    def test_the_tour_waits_for_a_board_that_is_still_building(self):
        """The first build after a restart reads every source and can take about a minute;
        pointing at a control that is not rendered yet would skip the step."""
        js = self._nav()
        self.assertRegex(js, r"function waitForBoardReady\(timeoutMs = 15000\)")
        self.assertIn('getBoardEl()?.querySelector(".db-tabs")', js)
        self.assertIn("await waitForBoardReady();", js)


class TheWeeklyWatchSheet(SimpleTestCase):
    """The Weekly Weather Watch is a one-page bulletin sheet: a navy masthead, six day maps in
    a 3x2 grid, one rain key, and the provinces down the side. Three things make it fragile in
    ways a reader would not notice, so they are pinned here.

    THE KEY MUST DESCRIBE THE MAPS. The panels used to carry the renderer's own legend, one
    copy each. Six copies of the same key at a sixth of the size is unreadable, so the sheet
    now asks for BARE panels and prints the key once itself. That trade only holds while the
    key's stops are the renderer's stops: if the ramp moved and the sheet's copy did not, the
    sheet would be a map of one scale under the key of another, and nobody reading it could
    tell. The test compares the two lists directly.

    IT HAS TO SURVIVE WORD. The same markup is printed to PDF, saved as a web page and packed
    into a .doc, and Word's renderer supports neither CSS grid nor flexbox nor absolute
    positioning. A grid would stack the six maps into one column and throw the sheet away.
    So the layout is tables, and the test fails if grid or flex is reintroduced.

    IT IS ONE PAGE OF A FIXED SIZE. 297 x 142 mm, clipped. Anything inserted into the sheet
    pushes the masthead off the top, which is how the 'this file is editable' note has to sit
    OUTSIDE it rather than at the top of it."""

    def setUp(self):
        self.src = io.open(_JS, encoding="utf-8").read()

    def _watch_css(self):
        m = re.search(r"const WATCH_CSS = `(.*?)`;", self.src, re.S)
        self.assertIsNotNone(m, "WATCH_CSS is gone")
        return m.group(1)

    def test_the_rain_key_is_the_renderers_own_ramp(self):
        from .gefs_client import COLORSCALES
        m = re.search(r"function rainKey\(foot[^)]*\) \{(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        bounds = [float(x) for x in re.search(r"const EB = \[(.*?)\];", body).group(1).split(",")]
        colors = re.findall(r'"(#[0-9a-fA-F]{6})"', re.search(r"const EC = \[(.*?)\];", body, re.S).group(1))
        ramp = COLORSCALES["precip"]
        self.assertEqual(bounds, [float(b) for b in ramp["bounds"]],
                         "the sheet's key no longer matches the ramp the maps are drawn with")
        # the ramp's first colour is None: below the first bound nothing is painted at all
        self.assertEqual(colors, [c for c in ramp["colors"] if c],
                         "the sheet's key colours no longer match the ramp's")
        self.assertEqual(len(colors), len(bounds), "one colour per band, and no band unnamed")

    def test_the_panels_are_asked_for_bare(self):
        """A shared key is only honest if the panels carry no key of their own. The PMD
        endpoint takes no flag: it serves nothing but bare panels."""
        self.assertIn("snapshot/${p.day}.png?bare=1", self.src)
        self.assertIn("/api/district-reports/pmd/${p.el}/snapshot/${p.stamp}.png", self.src)

    def test_the_sheet_is_laid_out_in_tables_because_word_has_to_read_it(self):
        css = self._watch_css()
        for banned in ("display:grid", "display: grid", "display:flex", "display: flex",
                       "position:absolute", "position: absolute"):
            self.assertNotIn(banned, css, f"{banned} in the Watch sheet: Word drops it")
        self.assertIn('<table class="b-grid"', self.src)
        self.assertIn('<table class="b-head"', self.src)

    def test_the_page_is_declared_for_the_browser_and_for_word(self):
        css = self._watch_css()
        self.assertIn("@page { size:297mm 142mm; margin:0; }", css)
        self.assertIn("@page WordSection1 { size:297mm 142mm;", css)
        # Word only applies that paper to content that claims the section
        self.assertIn('<div class="WordSection1">', self.src)

    def test_the_editable_note_sits_outside_the_sheet(self):
        """The sheet is a fixed 142 mm and clips what overflows. A note pushed in at the top
        would shove the masthead off it in the saved file."""
        m = re.search(r"\.replace\(/\(<div class=\"rpt\[\^\"\]\*\">\)/, `(.*?)`\)", self.src)
        self.assertIsNotNone(m, "the note is no longer inserted at the sheet div")
        self.assertEqual(m.group(1), "${note}$1", "the note is being inserted INSIDE the sheet")

    def test_the_maps_are_measured_rather_than_assumed(self):
        """Two rows of near-square maps in a 142 mm page: height binds, not width. The panel
        ratio is read off the real picture, because a guess would either squash the maps or
        push the second row off the bottom."""
        self.assertIn("panels[0]?.w && panels[0]?.h ? panels[0].w / panels[0].h", self.src)


class TheAlertButtonFollowsTheSelection(SimpleTestCase):
    """The Alert report is written about ONE hazard, so it is disabled until one is picked.

    The trap it fell into is worth a test of its own. The board renders its header once, in
    #drawAll(); every later redraw (#draw) rewrites only the controls and the body. So anything
    in the header that depends on the selection is frozen at the moment the board opened - and
    the board opens with nothing picked. The button was therefore born disabled and STAYED
    disabled for the whole session however many hazards were ticked, while its tooltip went on
    telling the operator to pick a hazard they had already picked.
    """

    def setUp(self):
        self.js = io.open(os.path.join(os.path.dirname(_JS), "decision-board.js"),
                          encoding="utf-8").read()

    def test_the_header_is_patched_on_every_draw(self):
        self.assertIn("#syncHeader() {", self.js)
        self.assertRegex(self.js, r"this\.#syncHeader\(\);[\s\S]{0,400}?this\.#syncMap\(\);")

    def test_it_is_the_selection_that_decides_and_the_button_is_really_enabled(self):
        self.assertRegex(self.js, r"#syncHeader\(\) \{[\s\S]{0,420}?const noPick = this\.#nothingPicked\(\);")
        self.assertRegex(self.js, r"#syncHeader\(\) \{[\s\S]{0,520}?btn\.disabled = noPick;")
        self.assertRegex(self.js, r"#syncHeader\(\) \{[\s\S]{0,560}?btn\.toggleAttribute\(\"data-nopick\", noPick\);")

    def test_the_tooltip_cannot_drift_from_the_state(self):
        """One helper writes the tooltip for the first render and for every patch, so the
        button can never say 'pick a hazard first' while being enabled, or the reverse."""
        self.assertIn("#alertTip(noPick) {", self.js)
        self.assertIn("btn.title = this.#alertTip(noPick);", self.js)
        self.assertIn('title="${esc(this.#alertTip(!!noPick))}"', self.js)

class TheWatchAsksForDarkLabelledPanels(SimpleTestCase):
    """The sheet is navy, so a white panel sits on it like a hole, and the panels are the only
    place the sheet names a district on a map. Both are server-side flags, so the sheet has to
    ask for them: without the query the export silently goes back to white, unlabelled maps."""

    def setUp(self):
        with open(_JS, encoding="utf-8") as fh:
            self.src = fh.read()

    def test_the_weekly_panel_request_carries_all_three_flags(self):
        m = re.search(r"snapshot/\$\{p\.day\}\.png\?([^`'\"]+)", self.src)
        self.assertIsNotNone(m, "the weekly no longer fetches panels by day")
        q = m.group(1)
        for flag in ("bare=1", "dark=1", "dlabels=1"):
            self.assertIn(flag, q, "the weekly panel request dropped %s" % flag)


class TheWeatherSheetFollowsTheTimescale(SimpleTestCase):
    """Pick 24, 48 or 72 hours on the board and the Weekly Weather Watch comes out as a
    24/48/72-Hour Weather Watch over the days that window touches, in the same format. Every
    calendar window keeps the week. These pin the parts that fail SILENTLY: a sheet that
    quietly reverts to a week still prints, and still looks right."""

    def setUp(self):
        with open(_JS, encoding="utf-8") as fh:
            self.src = fh.read()
        with open(os.path.join(os.path.dirname(_JS), "decision-board.js"), encoding="utf-8") as fh:
            self.board = fh.read()

    def test_a_calendar_window_is_still_the_week(self):
        m = re.search(r"export function watchScope\(win\) \{(.+?)\n\}", self.src, re.S)
        self.assertIsNotNone(m, "watchScope is gone")
        self.assertIn('days: 6, label: "Weekly", title: "Weekly Weather Watch", slug: "weekly"', m.group(1))

    def test_an_hour_window_is_named_for_its_hours(self):
        m = re.search(r"export function watchScope\(win\) \{(.+?)\n\}", self.src, re.S)
        body = m.group(1)
        self.assertIn('title: `${hours}-Hour Weather Watch`', body)
        self.assertIn('slug: `${hours}h`', body)          # the file is not named "weekly"
        self.assertIn("Math.min(6, Math.max(1,", body)    # the day span is clamped, never 0 or 20

    def test_the_board_hands_the_window_to_the_report(self):
        self.assertIn("win: ui.winH", self.board)
        self.assertIn("hours: ui.winH, days: ui.win + 1", self.board)
        # a TRUE epoch, not one pre-shifted to Pakistan time: board-reports shifts it itself,
        # and shifting twice would move every printed time five hours
        self.assertIn("const now = Date.now();", self.board)
        self.assertNotIn("from: +this.#pktNow()", self.board)

    def test_the_button_is_renamed_when_the_window_changes(self):
        # the header is rendered ONCE, so this has to be patched on every draw - the same trap
        # that left the Alert button disabled for a whole session
        m = re.search(r"#syncHeader\(\) \{(.+?)\n  \}", self.board, re.S)
        self.assertIsNotNone(m)
        self.assertIn('data-kind="weekly"', m.group(1))
        self.assertIn("wk.textContent = s.label", m.group(1))

    def test_only_an_hour_sheet_pays_for_the_hourly_lanes(self):
        # the payload is 266 kB and a week has nothing to time to the hour
        self.assertIn("scope.hours ? fetchHourly() : Promise.resolve(null)", self.src)


class TheHourSheetTalksInHours(SimpleTestCase):
    """The whole point of picking 24 hours is that the answer is not three day names. The
    sheet times its clauses off the board's own 3-hourly lanes, and labels each panel with the
    hours of its day that the window actually covers."""

    def setUp(self):
        with open(_JS, encoding="utf-8") as fh:
            self.src = fh.read()

    def test_a_step_is_the_end_of_its_period_so_a_run_starts_earlier(self):
        m = re.search(r"export function hourRanges\(hourly, scope\) \{(.+?)\n\}\n", self.src, re.S)
        self.assertIsNotNone(m, "hourRanges is gone")
        body = m.group(1)
        self.assertIn("const a = Math.max(t0, lo - stepMs);", body)   # back one step, never before t0
        self.assertIn("if (!Number.isFinite(t) || t > t1) continue;", body)   # nothing past the window

    def test_a_group_of_hazards_is_timed_all_or_nothing(self):
        # one member without a 3-hourly lane must not have an hour invented for it
        m = re.search(r"export function hourRanges\(hourly, scope\) \{(.+?)\n\}\n", self.src, re.S)
        self.assertIn("lanes.some((l) => !l?.levels)) return null", m.group(1))

    def test_the_level_a_sentence_is_written_about_is_advisory(self):
        self.assertRegex(self.src, r"const HOUR_LEVEL = 2;")

    def test_a_clause_falls_back_to_its_day_when_there_is_no_lane(self):
        m = re.search(r"const when = \(hs\) => \{(.+?)\n  \};", self.src, re.S)
        self.assertIsNotNone(m, "when() no longer chooses between hours and days")
        self.assertIn("if (r) return r;", m.group(1))
        self.assertIn("return dayRuns(", m.group(1))

    def test_the_panel_chip_states_the_period_and_the_model(self):
        """On an hour sheet a panel is six, twelve or twenty-four hours of one model, and the
        caption has to say WHICH - two models sit on the 72-hour sheet."""
        m = re.search(r"export function planPanels\(doc, scope, pmd\) \{(.+?)\n\}", self.src, re.S)
        body = m.group(1)
        self.assertIn("${span} \\u00b7 PMD", body)                     # period, then the model
        self.assertIn("whole day \\u00b7 ECMWF", body)
        self.assertIn("${clock(from)}\\u2013${clock(to)}", body)        # hours, not just a day
        # and a period crossing midnight names both days
        self.assertIn("${plainDay(a)} ${clock(from)} \\u2013 ${plainDay(b)} ${clock(to)}", body)

    def test_markup_never_reaches_the_escaped_caveat(self):
        """pktStamp superscripts its ordinal. The caveat is printed through esc(), so using it
        there put a literal <sup>st</sup> on the sheet."""
        m = re.search(r"const caveat = scope\.hours\n(.+?)\n    : \"\";", self.src, re.S)
        self.assertIsNotNone(m, "the caveat line is gone")
        self.assertIn("pktPlain(", m.group(1))
        self.assertNotIn("pktStamp(", m.group(1))

    def test_the_sheet_prints_what_the_panels_actually_are(self):
        self.assertIn("WHOLE forecast day overlapping the window", self.src)
        self.assertIn("PMD WRF totals for the period printed on each", self.src)


class TheSheetReshapesItselfForFewerDays(SimpleTestCase):
    """Two maps held in a three-column grid would print small beside an empty cell. The
    column count is costed rather than fixed, so a 24-hour outlook prints two large maps and
    the week still prints its 3 x 2."""

    def setUp(self):
        with open(_JS, encoding="utf-8") as fh:
            self.src = fh.read()

    def test_the_layout_is_searched_not_hardcoded(self):
        self.assertNotIn("const COLS = 3, GAP", self.src)
        self.assertIn("const best = (keyMm) =>", self.src)
        self.assertIn("Array.from({ length: N }, (_, i) => fit(i + 1, keyMm))", self.src)

    def test_ties_go_to_the_grid_without_a_hole_in_it(self):
        m = re.search(r"const best = \(keyMm\) =>(.+?);\n", self.src, re.S)
        self.assertIn("(b.pw - a.pw) || (a.empty - b.empty) || (a.cols - b.cols)", m.group(1))

    def test_the_caveats_height_is_measured_not_guessed(self):
        """It wraps against a column whose width depends on the layout, which depends on this
        height. A guess pushed the credit line off the 72-hour sheet."""
        self.assertIn("for (let i = 0; i < 3; i++)", self.src)
        self.assertIn("CAVEAT_MM_PER_CH", self.src)
        self.assertIn("keyMm = keyBase + Math.max(1, Math.ceil(caveat.length * CAVEAT_MM_PER_CH / leftW))", self.src)

    def test_the_province_text_is_budgeted_against_the_column_it_gets(self):
        # 78 mm beside two maps, about 133 beside six: one budget would overflow one of them
        self.assertIn("Math.round(WATCH_BUDGET * sideW / 126)", self.src)


class TheHourSheetDrawsSubDailyMaps(SimpleTestCase):
    """ECMWF publishes its rain raster once a day. PMD WRF publishes rolling totals hourly, so
    the hour sheets draw those where the run reaches and fall back to ECMWF days where it does
    not - per PANEL, not per sheet, because the run ages and reaches less each hour."""

    def setUp(self):
        with open(_JS, encoding="utf-8") as fh:
            self.src = fh.read()

    def test_each_window_gets_three_or_four_panels(self):
        m = re.search(r"const PMD_FOR = \{(.+?)\};", self.src)
        self.assertIsNotNone(m, "the accumulation table is gone")
        body = m.group(1)
        for win, el, acc in ((24, "sixtpe", 6), (48, "twelvetpe", 12), (72, "daytpe", 24)):
            self.assertIn('%d: ["%s", %d]' % (win, el, acc), body)
            self.assertEqual(win // acc, 4 if win < 72 else 3)   # the readable range on one sheet

    def test_the_fallback_is_per_panel_not_per_sheet(self):
        m = re.search(r"export function planPanels\(doc, scope, pmd\) \{(.+?)\n\}", self.src, re.S)
        self.assertIsNotNone(m, "planPanels is gone")
        body = m.group(1)
        self.assertIn("const stamp = byEnd.get(to);", body)      # asked per period
        self.assertIn('out.push({ kind: "ecmwf"', body)          # and answered per period
        self.assertIn('kind: "pmd"', body)

    def test_a_calendar_window_never_asks_pmd_for_anything(self):
        m = re.search(r"export function planPanels\(doc, scope, pmd\) \{(.+?)\n\}", self.src, re.S)
        self.assertIn('if (!scope.hours) {', m.group(1))

    def test_the_grid_is_aligned_to_a_whole_hour_before_the_window_opens(self):
        """So the panels together cover the window and a little before it, never a little
        after: the board's rule throughout is that it reads early, never late."""
        self.assertIn("const t0 = Math.floor(scope.from / 36e5) * 36e5;", self.src)

    def test_the_caption_is_decided_with_the_picture(self):
        """A caption built anywhere else could describe a different model or period from the
        panel it sits on, and nothing on the sheet would reveal it."""
        self.assertIn('<div class="chip" style="width:${pw.toFixed(1)}mm">${p.chip || ""}</div>', self.src)

    def test_one_colour_key_per_ramp_actually_on_the_sheet(self):
        m = re.search(r"function rainKey\(foot[^)]*\) \{(.+?)\n\}", self.src, re.S)
        body = m.group(1)
        self.assertIn('const hasP = panels.some((p) => p.kind === "pmd") && pmd?.stops?.length;', body)
        self.assertIn('const hasE = !panels.length || panels.some((p) => p.kind !== "pmd");', body)

    def test_the_pmd_key_is_read_from_the_server_not_copied(self):
        """A second copy of the stops would drift from the PNGs with nothing revealing it."""
        self.assertIn("pmd.stops.map((x) => x[0])", self.src)

    def test_the_pmd_key_says_millimetres_and_never_probability(self):
        """unit is "mm" and the stops are millimetre thresholds up to 100+. Called a
        probability, an operator reads the top band as a percentage."""
        self.assertIn("PMD WRF expected rain in ${acc} hours (mm)", self.src)
        self.assertNotRegex(self.src, r"(?i)PMD WRF[^`\n]*probability")

    def test_the_caveat_describes_the_panels_the_sheet_actually_has(self):
        """"Each panel is a whole forecast day" over four six-hour PMD maps is a plain
        untruth, and saying nothing over an ECMWF fallback panel hides what it is."""
        self.assertIn('const anyEc = panels.some((p) => p.kind !== "pmd");', self.src)
        self.assertIn('anyPmd ?', self.src)
        self.assertIn('anyEc ?', self.src)

    def test_the_foot_names_both_runs_when_both_models_are_on_the_sheet(self):
        self.assertIn("maps marked PMD: PMD WRF, run ${esc(wrfStamp(ctx.pmd.run))}", self.src)

    def test_a_mixed_sheet_pays_for_its_second_key(self):
        self.assertIn("const keyBase = KEY_MM + (twoKeys ? KEY_ROW_MM : 0);", self.src)

    def test_the_caption_bar_height_is_measured_from_the_longest_caption(self):
        """A caption that wraps where one line was assumed takes that height off every map."""
        self.assertIn("CHIP = CHIP1 * Math.max(1, Math.ceil(longest * CHIP_MM_PER_CH", self.src)

    def test_a_clause_with_no_sub_daily_series_still_gets_hours(self):
        """Fog and glacial-lake outburst flooding are held by the day, so the most that can be
        said is which hours of the WINDOW their days occupy - not a bare day name, which is
        what the operator already picked."""
        self.assertIn("clipDays(dates) {", self.src)
        self.assertIn("const c = hours.clipDays(dates);", self.src)
        m = re.search(r"clipDays\(dates\) \{(.+?)\n    \},", self.src, re.S)
        self.assertIn("Math.max(t0, Math.min(...ts))", m.group(1))     # never before the window
        self.assertIn("Math.min(t1, Math.max(...ts) + 864e5)", m.group(1))   # never after it


class TheAlertSheetTalksAboutTheHazardItIsAbout(SimpleTestCase):
    """The Alert report is NDMA's DEW one-pager, and a DEW sheet is named for its hazard.

    Three things are pinned here, all of them things a new hazard can break silently.

    EVERY HAZARD HAS ITS OWN HEADING AND ITS OWN FIRST SENTENCE. "Landslides alert of KP" is
    not what a landslide alert is called, and an opening line reading "Dense fog is expected"
    has to be written somewhere. `ALERT_COPY` is where; the sheet still falls back to the
    hazard's own name if a lane is missing from it, so this test fails loudly rather than the
    product failing quietly.

    THE LEVEL IS PRINTED IN PLAIN WORDS. The board's ladder - Watch, Advisory, Warning,
    Severe - says what a duty office should DO. A district administration reading an alert
    needs to know HOW BAD, so the sheet prints Low / Medium / High / Very high, one-to-one
    with the board's levels, and states the mapping at the foot. The board's own ladder word
    must not appear as the level on this sheet.

    THE MAP IS THE HAZARD'S OWN FIELD. An alert about rain and an alert about cold should not
    print the same picture. `ALERT_MAP` says which layer each hazard draws, and every entry
    has to be a layer the renderer can actually draw, by the board's DAY number, with a colour
    key to read it by - otherwise the sheet prints a blank, a wrong frame, or a field with no
    legend.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        with io.open(_JS, encoding="utf-8") as fh:
            cls.src = fh.read()
        cls.alert = re.search(r"export function buildAlertHtml\(ctx\) \{(.+?)\n/\* -", cls.src, re.S).group(1)

    def _keys(self, name):
        m = re.search(r"export const %s = \{(.+?)\n\};" % name, self.src, re.S)
        self.assertIsNotNone(m, f"{name} is gone")
        return set(re.findall(r"^\s{2}\"?([a-z_]+)\"?:", m.group(1), re.M))

    def test_every_hazard_the_board_carries_has_a_heading_and_a_lead_sentence(self):
        want = {h for h in HAZARDS if h != "pmd"}       # the PMD lane is never reported
        missing = sorted(want - self._keys("ALERT_COPY"))
        self.assertEqual(missing, [], "these hazards would print a heading built from their "
                                      "board label: add them to ALERT_COPY in board-reports.js")

    def test_each_entry_carries_a_heading_a_lead_phrase_and_a_noun(self):
        body = re.search(r"export const ALERT_COPY = \{(.+?)\n\};", self.src, re.S).group(1)
        for line in [l_ for l_ in body.splitlines() if re.match(r"\s{2}\"?[a-z_]+\"?:", l_)]:
            self.assertEqual(line.count('", "'), 2, f"ALERT_COPY needs three strings: {line.strip()}")
            self.assertRegex(line, r'\["[A-Z][A-Z \-]*ALERT"', f"the heading is not a heading: {line.strip()}")

    def test_the_sheet_prints_plain_level_words_not_the_boards_ladder(self):
        self.assertIn('export const ALERT_LEVEL = ["None", "Low", "Medium", "High", "Very high"];', self.src)
        self.assertIn("const word = alertLevel(s.lvl);", self.alert)
        self.assertNotIn("doc.ladder[s.lvl]", self.alert)

    def test_the_mapping_back_to_the_boards_ladder_is_printed(self):
        """Plain words instead of the ladder is a RENAMING, so the sheet says what it renamed."""
        self.assertIn("Low = Watch, Medium = Advisory,", self.alert)
        self.assertIn("High = Warning, Very high = Severe.", self.alert)

    def test_every_hazard_map_is_a_layer_the_renderer_can_draw(self):
        for key in self._keys("ALERT_MAP"):
            self.assertIn(key, {h for h in HAZARDS}, f"{key} is not a board hazard")
        for layer in re.findall(r'\[\"(ecmwf_[a-z_0-9]+|heat_index_fc)\"', 
                                re.search(r"export const ALERT_MAP = \{(.+?)\n\};", self.src, re.S).group(1)):
            self.assertIn(layer, dr.ECMWF, f"{layer} is not a renderable snapshot layer")
            # The sheet asks for a frame by the board's DAY number. A sub-daily layer's frame 3
            # is not day 3, so only whole-day layers may be listed.
            self.assertIn(layer, dr.DAILY_KEYS, f"{layer} frames are not whole days")
            self.assertTrue(dr._snap_legend(layer), f"{layer} has no colour key to print")

    def test_the_map_is_asked_for_bare_and_framed_on_the_region(self):
        self.assertIn("/snapshot/${day}.png?bare=1&dlabels=1&bbox=${bbox}", self.src)
        self.assertIn("const key = await fetch(`${base}/legend.json`)", self.src)

    def test_a_map_without_a_key_is_not_printed(self):
        """A coloured field with no legend cannot be read, so the sheet takes the board's own
        map instead, where the reader at least knows the five levels."""
        self.assertIn("if (!key?.legend?.length) return shot();", self.src)

    def test_the_region_is_the_provinces_the_hazard_reaches(self):
        """Heading "of Pakistan" over four Gilgit-Baltistan districts overstates the alert."""
        self.assertIn("const provs = filter || (reach.length && reach.length <= 3 ? new Set(reach) : null);", self.src)

    def test_every_province_in_the_data_has_a_short_name(self):
        short = re.search(r"export const PROV_SHORT = \{(.+?)\n\};", self.src, re.S).group(1)
        for m in dr.raster()["meta"]:
            p = (m.get("province") or "").replace("_", " ")
            if p.lower().startswith("indian illegally"):
                continue
            self.assertIn(f'"{p}"' if " " in p else p, short, f"{p} has no heading name")

    def test_the_worked_example_cannot_come_from_another_province(self):
        """A record spans the country; a sheet filtered to one province was quoting Loralai."""
        self.assertIn('if (out.eg && !out.d.has(String(out.eg).split(":")[0].trim())) out.eg = null;', self.src)

class TheProductsCarryNdmasNameAndNotTheSystems(SimpleTestCase):
    """A sheet printed from the board goes out under NDMA's letterhead.

    "NCOP" is the system that built it, not the authority that issues it, and the room an
    alert lands in has never heard the name. So nothing a product PRINTS may say NCOP -
    neither the letterhead and the document titles, which say NDMA, nor the provenance and
    caveat sentences, which refer to "the board".

    Those caveats are the reason the board does not simply say NDMA everywhere: sentences
    like "the consequence wording is the board's own drafting" and "the level ladder has not
    been approved by NDMA" exist to DISCLAIM NDMA's authorship. Swapping NDMA's name into
    them would assert the opposite of what they are for, so the system's name comes out and
    the board refers to itself instead. Both halves are checked here.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.js = io.open(_JS, encoding="utf-8").read()

    def test_no_printed_line_of_a_product_says_ncop(self):
        """Code comments may; printed text may not. A comment line is one that starts //, * or /*."""
        bad = []
        for n, line in enumerate(self.js.splitlines(), 1):
            if "NCOP" not in line:
                continue
            if line.lstrip().startswith(("//", "*", "/*")):
                continue
            bad.append(f"{n}: {line.strip()[:110]}")
        self.assertFalse(bad, "board-reports.js prints NCOP:\n" + "\n".join(bad))

    def test_the_letterhead_is_ndmas(self):
        self.assertIn("<div class=\"o1\">Government of Pakistan</div>", self.js)
        self.assertIn("<div class=\"o2\">National Disaster Management Authority</div>", self.js)

    def test_the_text_the_backend_supplies_says_ncop_nowhere_either(self):
        """methodNote prints accuracy.lanes[].says/gap and outlook.copy[h].gap verbatim, and
        the alert's Early Warning line prints an entry's `src`. They are backend strings, so
        the frontend check above cannot see them."""
        from . import board_accuracy as ba, board_outlook as bo
        bad = []
        for lane in ba.report()["lanes"]:
            for k in ("says", "gap", "on"):
                if "NCOP" in str(lane.get(k) or ""):
                    bad.append(f"accuracy[{lane.get('h')}].{k}")
        if "NCOP" in ba.report()["headline"]:
            bad.append("accuracy.headline")
        for h, c in bo.COPY.items():
            for k, v in c.items():
                if "NCOP" in str(v):
                    bad.append(f"outlook.copy[{h}].{k}")
        self.assertFalse(bad, "these printed fields still say NCOP: " + ", ".join(bad))

    def test_the_board_never_claims_ndma_approved_its_ladder(self):
        """The one sentence that must survive every rebrand."""
        self.assertIn("has not been approved by NDMA", self.js)


class TheRoadAnnexSitsBehindThePageBreak(SimpleTestCase):
    """Page one of a DEW sheet is read standing up: one map, short sections, the worst of each
    kind. Dispatching needs the rest - every stretch, district by district - so it goes behind
    the break beside the method, where the weekly sheet puts its own long tables."""

    def setUp(self):
        self.js = io.open(_JS, encoding="utf-8").read()
        i = self.js.index("function roadAnnex(")
        self.fn = self.js[i:self.js.index("\n}\n", i)]

    def test_the_annex_is_rendered_inside_the_annex_block(self):
        i = self.js.index('<div class="annex">')
        j = self.js.index("${methodNote(doc, [h])}", i)
        self.assertIn("${roadAnnex(doc, h, days, sc)}", self.js[i:j],
                      "the road annex must sit inside the annex block, not on page one")

    def test_page_one_is_not_where_the_table_goes(self):
        head = self.js[self.js.index("function buildAlertHtml"):self.js.index('<div class="annex">')]
        self.assertNotIn("roadAnnex", head)

    def test_a_hazard_with_no_road_effect_renders_nothing_at_all(self):
        # An empty table with a caveat under it is worse than silence: it reads as "no roads
        # affected" when the truth is "this hazard has no road model".
        self.assertIn('if (!rows.length) return "";', self.fn)

    def test_it_is_a_table_because_word_has_to_read_it(self):
        self.assertIn("<table class=\"rx\">", self.fn)
        self.assertIn("<thead>", self.fn)
        self.assertIn("table.rx { width:100%; border-collapse:collapse;", self.js)

    def test_the_caveat_under_it_is_not_optional(self):
        low = self.fn.lower()
        self.assertIn("screening assessment", low)
        self.assertIn("no live", low)
        self.assertIn("road-closure feed", low)

    def test_it_says_the_two_networks_are_never_added(self):
        """The national NHA table and the wider OSM network overlap. A reader who adds 187 km
        and 2,397 km gets a number that describes no road on the ground."""
        low = self.fn.lower()
        self.assertIn("counted separately", low)
        self.assertIn("never added", low)

    def test_the_sampling_step_is_read_from_the_document(self):
        # A hard-coded 0.5 would survive a change to ROAD_STEP_KM and quietly start lying.
        self.assertIn("doc.situation?.step_km", self.fn)
        self.assertNotIn("every 0.5 km", self.fn)

    def test_the_effect_names_come_from_the_published_labels(self):
        self.assertIn("doc.situation?.kinds", self.fn)


class TheAnnexRowsAreScopedLikeEverythingElseOnTheSheet(SimpleTestCase):
    def setUp(self):
        self.js = io.open(_JS, encoding="utf-8").read()
        i = self.js.index("export function roadDetail(")
        self.fn = self.js[i:self.js.index("\n}\n", i)]

    def test_a_district_outside_the_region_is_dropped(self):
        self.assertIn("if (provinces && !provinces.has(d.province)) continue;", self.fn)

    def test_a_dated_effect_outside_the_window_is_dropped(self):
        self.assertIn("if (s.day != null && !inWindow.has(s.day)) continue;", self.fn)

    def test_a_standing_effect_belongs_to_every_window(self):
        """A river swath or a susceptibility class carries no day. Dropping it for want of one
        would empty the annex on a Today sheet, which is the sheet most likely to be read."""
        self.assertIn("s.day != null", self.fn)
        self.assertNotIn("if (s.day == null) continue;", self.fn)

    def test_only_this_hazards_effects_are_collected(self):
        self.assertIn("if (of[s.k] !== h || !road.has(s.k)) continue;", self.fn)

    def test_the_kind_to_hazard_map_is_the_published_one(self):
        # Not a copy in the frontend: a second copy drifts the first time a kind is added.
        self.assertIn("doc?.situation?.hazard", self.fn)

    def test_worst_first_then_longest(self):
        self.assertIn("(b.lvl - a.lvl)", self.fn)
        self.assertIn("((b.km || 0) - (a.km || 0))", self.fn)

    def test_it_reads_the_payload_the_board_already_sends(self):
        """No fetch, no second pass over the rasters: every row comes out of doc.districts[].sit,
        which the board already ships for the Impact line on page one."""
        self.assertIn("doc?.districts", self.fn)
        for banned in ("fetch(", "await ", "api/"):
            self.assertNotIn(banned, self.fn, "the annex must cost no request")


class TheBoardPublishesWhatTheSheetNeedsToReadIt(SimpleTestCase):
    def test_every_road_effect_maps_to_a_hazard(self):
        from .board_outlook import SIT_HAZARD
        from . import situation as sit
        roads = [k for k in sit.ORDER if k.endswith("_road")]
        self.assertTrue(roads)
        for k in roads:
            self.assertIn(k, SIT_HAZARD, f"{k} has no hazard, so no sheet can claim it")
            self.assertIn(SIT_HAZARD[k], HAZARDS, f"{k} maps to a hazard the board does not have")

    def test_every_mapped_kind_has_a_label_to_print(self):
        from .board_outlook import SIT_HAZARD
        from . import situation as sit
        for k in SIT_HAZARD:
            self.assertIn(k, sit.KIND_LABEL, f"{k} would print as a bare slug")


class TheAnnexListsRoadsAndOnlyRoads(SimpleTestCase):
    """The hazard map also carries barrage readings, reservoir storage and river outlooks, all of
    which belong to flood. Printing a barrage level under a heading that says "roads this hazard
    reaches" would be a plain mistake, so the road kinds are DECLARED rather than guessed from
    the "_road" suffix by a second copy of the rule in the browser."""

    def test_the_road_kinds_are_declared_in_one_place(self):
        from . import situation as sit
        self.assertTrue(sit.ROAD_KINDS)
        self.assertEqual(sit.ROAD_KINDS, [k for k in sit.ORDER if k.endswith("_road")])
        for k in sit.ROAD_KINDS:
            self.assertIn(k, sit.KIND_LABEL)

    def test_the_water_effects_that_are_not_roads_are_not_road_kinds(self):
        from . import situation as sit
        for k in ("barrage", "reservoir", "runoff", "snowmelt", "glofas", "floodhub",
                  "glof_blind"):
            self.assertIn(k, sit.ORDER, "fixture drift: this kind no longer exists")
            self.assertNotIn(k, sit.ROAD_KINDS)

    def test_the_board_publishes_them(self):
        from . import situation as sit
        self.assertIn("road_kinds", sit.labels())

    def test_the_sheet_filters_on_the_published_list(self):
        js = io.open(_JS, encoding="utf-8").read()
        i = js.index("export function roadDetail(")
        fn = js[i:js.index("\n}\n", i)]
        self.assertIn("doc?.situation?.road_kinds", fn)
        self.assertIn("!road.has(s.k)", fn)
        self.assertNotIn('endsWith("_road")', fn, "the rule lives on the server, not here")
