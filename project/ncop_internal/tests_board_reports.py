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
        # horizon.capped is the SERVER's list of hazards NCOP forecasts and caps by lead. A
        # selection of PMD warnings, river swaths or the background lanes has no day to play.
        self.assertRegex(js, r"#playable\(\) \{[\s\S]{0,700}?horizon \|\| \{\}")
        self.assertRegex(js, r"#playable\(\) \{[\s\S]{0,700}?new Set\(hz\.capped \|\| \[\]\)")
        self.assertRegex(js, r"#playable\(\) \{[\s\S]{0,900}?if \(!chosen\.length\) return null;")

    def test_it_never_offers_a_day_past_what_the_hazards_may_speak_on(self):
        """Playing a snow selection out to day 14 would animate eight blank maps: snow may set
        a level to day 6. The reach is the furthest the SELECTED hazards reach, inside the
        window the operator chose - whichever is nearer."""
        js = self._board()
        self.assertRegex(js, r"const reach = Math\.min\(ui\.win, Math\.max\(\.\.\.chosen\.map\(\(h\) => per\[h\] \?\? def\)\)\);")
        self.assertRegex(js, r"return reach >= 1 \? \{ reach, chosen \} : null;")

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
        m = re.search(r"function rainKey\(foot\) \{(.*?)\n\}", self.src, re.S)
        self.assertIsNotNone(m)
        body = m.group(1)
        bounds = [float(x) for x in re.search(r"const B = \[(.*?)\];", body).group(1).split(",")]
        colors = re.findall(r'"(#[0-9a-fA-F]{6})"', re.search(r"const C = \[(.*?)\];", body, re.S).group(1))
        ramp = COLORSCALES["precip"]
        self.assertEqual(bounds, [float(b) for b in ramp["bounds"]],
                         "the sheet's key no longer matches the ramp the maps are drawn with")
        # the ramp's first colour is None: below the first bound nothing is painted at all
        self.assertEqual(colors, [c for c in ramp["colors"] if c],
                         "the sheet's key colours no longer match the ramp's")
        self.assertEqual(len(colors), len(bounds), "one colour per band, and no band unnamed")

    def test_the_panels_are_asked_for_bare(self):
        """A shared key is only honest if the panels carry no key of their own."""
        self.assertIn("snapshot/${d.day}.png?bare=1", self.src)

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
        m = re.search(r"snapshot/\$\{d\.day\}\.png\?([^`'\"]+)", self.src)
        self.assertIsNotNone(m, "the weekly no longer fetches panels by day")
        q = m.group(1)
        for flag in ("bare=1", "dark=1", "dlabels=1"):
            self.assertIn(flag, q, "the weekly panel request dropped %s" % flag)
