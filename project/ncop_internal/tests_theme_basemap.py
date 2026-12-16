"""Each Theme Studio preset names a default basemap, and the basemap switcher has to be able to
honour it.

Two silent-failure modes this pins down, both of which we have actually been bitten by:

1. ``applyMapStyle()`` reaches the basemap by clicking a tile in the switcher's own DOM
   (``.basemap-item[data-style="..."]``). A preset whose ``mapStyle`` is not in
   ``BASEMAP_STYLES`` finds nothing to click, so picking the theme leaves the map where it was
   with no error anywhere - the basemap just quietly does not change.

2. The theme card prints the basemap's friendly name from ``BASEMAP_NAMES``. A missing entry
   degrades the card's subtitle to "current basemap", which reads as though the theme has no
   basemap of its own.

Nothing here talks to Mapbox; it only reads the two frontend modules on disk.
"""
import os
import re

from django.test import SimpleTestCase

HERE = os.path.dirname(os.path.abspath(__file__))
MODULES = os.path.normpath(os.path.join(HERE, "..", "..", "frontend", "src", "modules"))
THEME_JS = os.path.join(MODULES, "theme-studio.js")
PANEL_JS = os.path.join(MODULES, "map-display-panels.js")


def _read(path):
    with open(path, encoding="utf-8") as fh:
        return fh.read()


class ThemeBasemapParity(SimpleTestCase):
    """Every preset's default basemap must exist in the switcher and have a display name."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        theme, panel = _read(THEME_JS), _read(PANEL_JS)
        # P("indus", "Indus Command", ... mapStyle: "navigation-night-v1" ...)
        cls.presets = re.findall(r'P\("([a-z]+)",\s*"([^"]+)".*?mapStyle: "([^"]+)"', theme, re.S)
        block = theme.split("const BASEMAP_NAMES = {")[1].split("};")[0]
        cls.names = dict(re.findall(r'"([^"]+)":\s*"([^"]+)"', block))
        cls.registry = set(re.findall(r'\{\s*id:\s*"([^"]+)"', panel))

    def test_the_modules_still_parse_the_way_this_test_expects(self):
        self.assertGreaterEqual(len(self.presets), 12,
                                "the preset catalogue stopped matching: this whole file is then "
                                "checking nothing, so fix the pattern, not the assertion")
        self.assertGreaterEqual(len(self.registry), 15, "BASEMAP_STYLES stopped matching")
        self.assertTrue(self.names, "BASEMAP_NAMES stopped matching")

    def test_every_preset_basemap_is_in_the_switcher(self):
        missing = [(key, style) for key, _name, style in self.presets
                   if style not in self.registry]
        self.assertEqual(missing, [],
                         "these themes name a basemap the switcher does not offer, so picking the "
                         f"theme would leave the map unchanged and say nothing: {missing}")

    def test_every_preset_basemap_has_a_display_name(self):
        missing = [(key, style) for key, _name, style in self.presets
                   if style not in self.names]
        self.assertEqual(missing, [],
                         "these themes would show 'current basemap' on their card instead of the "
                         f"basemap they actually switch to: {missing}")

    def test_the_four_operator_chosen_bindings_are_the_ones_asked_for(self):
        # Picked by the user on 9 Dec 2026, against the theme's own palette; changing one of these
        # is a decision, not a refactor.
        want = {
            "indus": "navigation-night-v1",       # Night, under the deep navy glass
            "monsoon": "openfreemap/liberty",
            "military": "stadia/stamen_satellite",  # Hybrid, under Tactical Ops
            "retro": "satellite-v9",
        }
        got = {key: style for key, _name, style in self.presets if key in want}
        self.assertEqual(got, want)


class BasemapLoadDetection(SimpleTestCase):
    """The switcher must settle on whichever completion signal Mapbox GL actually sends.

    Measured on a real map: ``styledata`` arrives with ``isStyleLoaded()`` still false (NCOP is
    re-adding its own sources at that moment) and ``style.load`` lands about 2 ms later. Waiting
    for ``isStyleLoaded()`` inside ``styledata`` alone therefore waits for ever, times out,
    retries, and finally discards the operator's basemap - for every basemap, Mapbox or not.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.src = _read(PANEL_JS)
        cls.handler = cls.src.split("#handleBasemapSelection")[-1]

    def test_it_listens_for_style_load_and_idle_not_only_styledata(self):
        for event in ('"style.load"', '"idle"', '"styledata"'):
            self.assertIn(f"this.#map.on({event}", self.handler,
                          f"the basemap switcher no longer listens for {event}; if styledata is "
                          "the only signal it waits on, every basemap times out and falls back")

    def test_a_loaded_style_is_never_reported_as_a_failure(self):
        self.assertIn("isStyleLoaded()", self.handler)
        self.assertRegex(
            self.handler, r"if \(this\.#map\.isStyleLoaded\(\)\) return succeed\(\);",
            "the timeout path must check isStyleLoaded() before giving up, or a style that did "
            "load gets thrown away when a completion event is missed")

    def test_tile_and_source_errors_do_not_fail_the_basemap(self):
        self.assertIn("e?.sourceId", self.handler,
                      "a failing tile or source must not count against the basemap itself: one "
                      "404 tile would otherwise drag the whole style back to streets")

    def test_the_style_is_always_rebuilt_rather_than_diffed(self):
        # setStyle's default diff path emits "Unimplemented: setSprite.. Rebuilding the style from
        # scratch." and then rebuilds anyway, so we ask for the rebuild up front.
        code = [ln for ln in self.src.splitlines()
                if not ln.lstrip().startswith(("*", "//", "/*"))]  # skip the doc comments
        calls = [ln.strip() for ln in code if ".setStyle(" in ln]
        self.assertTrue(calls, "setStyle is gone from the basemap switcher")
        undiffed = [c[:70] for c in calls if "diff: false" not in c]
        self.assertEqual(undiffed, [],
                         f"every setStyle must pass {{ diff: false }}: {undiffed}")
