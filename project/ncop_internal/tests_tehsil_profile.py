"""Tests for tehsil_profile.py — the Decision Board's tehsil drill-down.

These pin the properties that make the drill-down trustworthy rather than the
numbers themselves (which move with the boundary layer and the population
vintage):

  * every tehsil lands on exactly one district, chosen geometrically;
  * the layer's own free-text `district` column is NOT what decides that, and
    is known to be wrong for two tehsils;
  * tehsil figures reduce from the district exposure arrays, so they add up to
    the district totals;
  * the module never claims a tehsil-level forecast.

Anything needing the live boundary server or the built raster is skipped when
the artefacts are absent, so the suite still runs on a machine that has never
built them.
"""

import ast
import json
import os
import unittest

import numpy as np
from django.test import SimpleTestCase

from . import district_reports as dr
from . import tehsil_profile as tp

_HERE = os.path.dirname(os.path.abspath(__file__))


def _built():
    """True when the tehsil raster and the district exposure are both on disk."""
    try:
        return os.path.exists(tp._raster_path()) and os.path.exists(tp._meta_path())
    except Exception:                                # noqa: BLE001 - media root not configured
        return False


needs_raster = unittest.skipUnless(_built(), "tehsil raster not built on this machine")


class TehsilContract(SimpleTestCase):
    """What the module promises, readable without any data."""

    def test_the_source_list_puts_the_reachable_server_first(self):
        # .35 has been unreachable and times out after 300 s. This file is built
        # on demand, so a five-minute stall would be felt by whoever opened the
        # drill-down; .21 answers, so it leads.
        self.assertEqual(tp.SOURCES[0][0], "admin_boundaries_global")
        self.assertIn("172.18.7.21", tp.SOURCES[0][1])
        self.assertIn("tehsil_boundary", tp.SOURCES[0][1])
        # gcop stays as a fallback rather than being dropped.
        self.assertEqual(tp.SOURCES[1][0], "gcop")

    def test_every_reported_field_has_a_label(self):
        for key, label, _nd in tp.FIELDS:
            self.assertTrue(label, f"{key} has no label")
            self.assertEqual(tp.LABELS[key], label)

    def test_it_burns_on_the_same_grid_as_the_districts(self):
        # A tehsil pixel and a district pixel must be the same pixel, or the
        # exposure arrays cannot be reused.
        src = open(os.path.join(_HERE, "tehsil_profile.py"), encoding="utf-8").read()
        self.assertIn('dr._WIN["west"], dr._FINE', src)
        self.assertIn('dr._WIN["north"], 0, -dr._FINE', src)

    def test_all_touched_is_not_used(self):
        # Measured and rejected: ALL_TOUCHED loses three tehsils rather than one,
        # because neighbours overwrite each other at shared edges.
        src = open(os.path.join(_HERE, "tehsil_profile.py"), encoding="utf-8").read()
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.keyword) and node.arg and "ALL_TOUCHED" in node.arg.upper():
                self.fail("ALL_TOUCHED passed to RasterizeLayer")
        # Deliberately an AST check only: the module docstring explains WHY
        # ALL_TOUCHED was rejected, so a plain text search matches the prose.

    def test_the_note_refuses_to_claim_a_tehsil_forecast(self):
        # The honest limitation has to travel with the data, not live only in a
        # commit message: ECMWF is ~24 km, the median tehsil ~31 km.
        note = tp.document.__doc__ or ""
        src = open(os.path.join(_HERE, "tehsil_profile.py"), encoding="utf-8").read()
        self.assertIn("Not a tehsil forecast", src)
        self.assertIn("24 km", src)
        self.assertIsInstance(note, str)

    def test_profiles_are_not_served_inside_the_board_document(self):
        # The board is polled every ten minutes; these 578 records never change.
        # Sending them with it would be ~146 KB of unchanging payload per poll.
        board = open(os.path.join(_HERE, "decision_board.py"), encoding="utf-8").read()
        tree = ast.parse(board)
        # Module scope only (tree.body, not ast.walk): the view imports it
        # inside its own method on purpose, so a drill-down that is never
        # opened costs nothing.
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                mods = [a.name for a in node.names]
                if isinstance(node, ast.ImportFrom) and node.module:
                    mods.append(node.module)
                self.assertNotIn("tehsil_profile", [m.split(".")[-1] for m in mods],
                                 "tehsil_profile must not be imported at module scope in decision_board")
        self.assertIn("class DecisionBoardTehsilsView", board)


@needs_raster
class TehsilRaster(SimpleTestCase):
    """Properties of the burned index."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.T = tp.raster()

    def test_pakistan_has_578_tehsils(self):
        self.assertEqual(self.T["n"], 578)
        self.assertEqual(len(self.T["meta"]), 578)

    def test_every_tehsil_pixel_is_also_a_district_pixel(self):
        # The reduction indexes exposure arrays by district-pixel position, so a
        # tehsil pixel outside every district would read the wrong weight.
        self.assertTrue((self.T["pix"] >= 0).all())
        self.assertLess(int(self.T["pix"].max()), len(dr.raster()["d"]))

    def test_only_one_tehsil_is_unrepresentable_at_this_grid(self):
        zero = int((self.T["counts"] == 0).sum())
        self.assertLessEqual(zero, 1, "more than one tehsil missed the 0.025 deg grid")
        for i in self.T["tiny"]:
            self.assertEqual(int(self.T["counts"][i]), 0)

    def test_the_small_tehsils_are_a_known_handful(self):
        # 17 under 10 px when measured, nearly all Karachi towns. A big jump here
        # means the boundary layer changed and the drill-down needs re-checking.
        self.assertLess(int((self.T["counts"] < 10).sum()), 30)

    def test_each_tehsil_has_exactly_one_district_owner(self):
        owner = self.T["owner"]
        self.assertEqual(len(owner), self.T["n"])
        self.assertTrue((owner >= 0).all())
        self.assertLess(int(owner.max()), dr.raster()["n"])

    def test_the_free_text_district_column_is_not_trusted(self):
        # Geometry decides; the text column is only cross-checked. It disagrees
        # for exactly the misspellings "Bahwalnagar" and "Bahwalpur".
        a = tp.agreement()
        self.assertGreater(a["pct"], 99.0)
        names = {t[1] for t in a["disagree"]}
        self.assertTrue(names <= {"Bahwalnagar", "Bahwalpur"}, f"new disagreements: {a['disagree']}")


@needs_raster
class TehsilProfiles(SimpleTestCase):
    """What the browser is actually given."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.P, cls.cover = tp.profiles()

    def test_every_tehsil_is_filed_under_some_district(self):
        self.assertEqual(sum(len(v) for v in self.P.values()), 578)

    def test_no_district_key_is_an_artefact_of_the_text_column(self):
        # "na", "Bahwalnagar" and "Bahwalpur" are values the layer carries and
        # the board does not have. None may survive into the profiles.
        board = {m["name"] for m in dr.raster()["meta"]}
        self.assertTrue(set(self.P) <= board, f"unknown district keys: {sorted(set(self.P) - board)}")

    def test_tehsil_population_sums_to_the_district_population(self):
        E = dr.exposure(block=True)
        if not E or "population" not in E:
            self.skipTest("district exposure not available")
        R = dr.raster()
        pix, w = E["population"]
        dtot = np.bincount(R["d"][pix], weights=w, minlength=R["n"])
        tsum = sum(r.get("population") or 0 for v in self.P.values() for r in v)
        self.assertAlmostEqual(tsum / float(dtot.sum()), 1.0, places=3)

    def test_districts_the_tehsils_do_not_cover_are_declared(self):
        # The two boundary layers do not nest perfectly. Where they disagree by
        # more than 3%, the district is named so the card can say so rather than
        # implying the parts add up.
        for name, pct in self.cover.items():
            self.assertIn(name, self.P)
            self.assertTrue(pct < 97.0 or pct > 103.0)

    def test_shares_within_a_district_add_to_a_hundred(self):
        for name, lst in self.P.items():
            shares = [r["share"] for r in lst if r.get("share") is not None]
            if not shares:
                continue
            self.assertAlmostEqual(sum(shares), 100.0, delta=0.6, msg=name)

    def test_a_tehsil_with_no_pixels_reports_no_figures(self):
        for lst in self.P.values():
            for r in lst:
                if r.get("px") == 0:
                    self.assertTrue(r.get("tiny"))
                    self.assertIsNone(r.get("population"))

    def test_the_largest_tehsil_is_listed_first(self):
        for name, lst in self.P.items():
            pops = [r.get("population") or 0 for r in lst]
            self.assertEqual(pops, sorted(pops, reverse=True), name)

    def test_the_document_carries_the_limitation(self):
        d = tp.document()
        self.assertEqual(d["count"], 578)
        self.assertIn("Not a tehsil forecast", d["note"])
        self.assertIn("district level", d["note"])
        # Small enough to fetch once; big enough that keeping it out of the
        # ten-minute board poll was the right call.
        kb = len(json.dumps(d)) / 1024
        self.assertLess(kb, 400, f"payload grew to {kb:.0f} KB")
