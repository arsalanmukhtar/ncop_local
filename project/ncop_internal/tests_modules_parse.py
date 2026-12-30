"""Every module in the app parses, and the catalogues nothing imports stay importable.

This file exists because of a real escape. controls_catalog.py - the plain-language description of
every control, read by `manage.py ingest_chat_knowledge` to feed the assistant - was left with an
unterminated string for a whole commit. Nothing caught it: no test imported it, `manage.py check`
does not import it, and no request path touches it, so the only way to find out was to run the
ingest by hand and watch it fail. A module that nothing imports is exactly the module that needs
a test to import it.
"""
import ast
import importlib
import io
import os

from django.test import SimpleTestCase

HERE = os.path.dirname(os.path.abspath(__file__))
# Modules no request path and no other module imports, so nothing else would notice them breaking.
ORPHANS = ("controls_catalog", "board_method")


class EveryModuleParses(SimpleTestCase):
    def test_every_python_file_in_the_app_parses(self):
        bad = []
        for root, dirs, files in os.walk(HERE):
            dirs[:] = [d for d in dirs if d not in {"__pycache__", "migrations"}]
            for f in files:
                if not f.endswith(".py"):
                    continue
                p = os.path.join(root, f)
                try:
                    ast.parse(io.open(p, encoding="utf-8").read(), filename=p)
                except SyntaxError as e:
                    bad.append(f"{os.path.relpath(p, HERE)}:{e.lineno}: {e.msg}")
        self.assertEqual(bad, [], "these modules do not parse")

    def test_the_catalogues_nobody_imports_still_import(self):
        for name in ORPHANS:
            mod = importlib.import_module(f"ncop_internal.{name}")
            self.assertTrue(mod.__file__)

    def test_the_control_catalogue_still_describes_every_control(self):
        from .controls_catalog import RAIL_CONTROLS
        self.assertGreater(len(RAIL_CONTROLS), 20)
        for c in RAIL_CONTROLS:
            self.assertTrue((c.get("label") or "").strip(), c)
            # Simple controls say little ("Zoom In"); the point is that none says nothing.
            self.assertGreater(len((c.get("description") or "").strip()), 15, c.get("label"))

    def test_the_board_control_names_every_susceptibility_hazard(self):
        """The assistant answers from this text, so a hazard missing here is a hazard the
        assistant will say NCOP does not have."""
        from .controls_catalog import RAIL_CONTROLS
        from . import board_susceptibility as bs
        board = [c for c in RAIL_CONTROLS if "Snow on roads" in (c.get("description") or "")]
        self.assertEqual(len(board), 1)
        text = board[0]["description"]
        for word in ("Snow slides", "Landslides", "Dense fog", "River floods",
                     "Water over roads", "Ice on roads"):
            self.assertIn(word, text)
        self.assertEqual(len(bs.HAZARDS), 7)
