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
