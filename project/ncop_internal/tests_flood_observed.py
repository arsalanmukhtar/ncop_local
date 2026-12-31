# project/ncop_internal/tests_flood_observed.py
import inspect
import json
import os
from unittest import mock

from django.test import SimpleTestCase

from ncop_internal import flood_observed as fo


class _Img:
    """A recording stand-in for ee.Image - enough algebra to see what wet_mask asks for."""

    REGIONS = None

    def __init__(self, tag):
        self.tag = tag

    def select(self, b):
        return _Img(f"{self.tag}.select({b})")

    def mosaic(self):
        return _Img(f"{self.tag}.mosaic()")

    def eq(self, v):
        return _Img(f"{self.tag}.eq({v})")

    def lte(self, v):
        return _Img(f"{self.tag}.lte({v})")

    def Or(self, other):
        return _Img(f"({self.tag} or {other.tag})")

    def And(self, other):
        return _Img(f"({self.tag} and {other.tag})")

    def lt(self, v):
        return _Img(f"{self.tag}.lt({v})")

    def unmask(self, v):
        return _Img(f"{self.tag}.unmask({v})")

    def rename(self, n):
        return _Img(f"{self.tag}->{n}")

    def addBands(self, other):
        return _Img(f"{self.tag}+{other.tag}")

    def multiply(self, other):
        return _Img(f"{self.tag}*{getattr(other, 'tag', other)}")

    def reduceRegions(self, fc, reducer, scale=None):
        rows = _Img.REGIONS or []
        return mock.Mock(getInfo=lambda: {"features": [{"properties": p} for p in rows]})


class _Col:
    def __init__(self, *a):
        self.imgs = a[0] if a and isinstance(a[0], list) else []
        self.dates = None

    def filterDate(self, lo, hi):
        c = _Col()
        c.dates = (lo, hi)
        return c

    def select(self, b):
        return _Img(f"col.select({b})")

    def size(self):
        return f"size{self.dates}"

    def mean(self):
        return _Img(f"mean({len(self.imgs)} windows)")


class _List:
    def __init__(self, items, answers):
        self.items, self.answers = items, answers

    def getInfo(self):
        return self.answers


class _EE:
    """The smallest fake Earth Engine that flood_observed actually touches."""

    def __init__(self, sizes=None, regions=None):
        self.sizes, self.regions = sizes, regions
        self.Image = _EE._ImageFactory()
        self.Reducer = mock.Mock()
        self.Reducer.sum = lambda: "sum"

    def ImageCollection(self, arg):
        return _Col(arg) if isinstance(arg, list) else _Col()

    class _ImageFactory:
        """ee.Image is both callable and a namespace - the fake has to be both too."""

        def __call__(self, v):
            return _Img(f"Image({v})")

        @staticmethod
        def pixelArea():
            return _Img("pixelArea")

    def List(self, items):
        return _List(items, self.sizes)


class TheProductIsReadTheWayItsDocumentationSaysTests(SimpleTestCase):
    def test_only_open_and_partial_water_count_as_wet(self):
        self.assertEqual(fo.WET_CLASSES, (1, 3))

    def test_fill_and_nodata_classes_are_not_treated_as_dry_land(self):
        self.assertEqual(fo.VALID_MAX, 200)
        self.assertIn("NOT dry land", inspect.getsource(fo)[:4000])

    def test_wet_mask_asks_for_every_wet_class_and_nothing_else(self):
        wet, seen = fo.wet_mask(_EE(), "2026-12-01", "2026-12-15")
        for c in fo.WET_CLASSES:
            self.assertIn(f".eq({c})", wet.tag)
        self.assertNotIn(".eq(2)", wet.tag)
        self.assertIn(f".lte({fo.VALID_MAX})", seen.tag)

    def test_observed_is_separate_from_wet_so_unseen_is_not_dry(self):
        wet, seen = fo.wet_mask(_EE(), "2026-12-01", "2026-12-15")
        self.assertNotEqual(wet.tag, seen.tag)


class TheBaselineIsSampledAndNeverEmptyTests(SimpleTestCase):
    def test_a_window_with_no_images_is_dropped(self):
        ee = _EE(sizes=None)
        wins_all = [(f"2025-{m:02d}-05", f"2025-{m:02d}-15") for m in fo.BASELINE_MONTHS]
        ee.sizes = [0, 5, 0, 7, 9, 2]
        got = fo.baseline_windows(ee, "2026-01-01", years=(2025,))
        self.assertEqual(len(got), 4)
        self.assertNotIn(wins_all[0], got)
        self.assertIn(wins_all[1], got)

    def test_it_never_looks_at_or_after_the_window_being_measured(self):
        ee = _EE(sizes=[1] * 99)
        got = fo.baseline_windows(ee, "2025-08-10", years=(2024, 2025))
        self.assertTrue(all(w[0][:7] < "2025-08" for w in got), got)

    def test_it_starts_no_earlier_than_the_products_own_record(self):
        ee = _EE(sizes=[1] * 99)
        got = fo.baseline_windows(ee, "2026-12-01", years=(2024, 2025, 2026))
        self.assertTrue(all(w[0][:7] >= fo.BASELINE_FROM for w in got), got)

    def test_it_spans_monsoon_and_dry_months_alike(self):
        self.assertTrue({6, 8}.issubset(set(fo.BASELINE_MONTHS)), "no monsoon window")
        self.assertTrue({2, 12}.issubset(set(fo.BASELINE_MONTHS)), "no dry window")

    def test_no_baseline_at_all_returns_empty_not_an_error(self):
        self.assertEqual(fo.baseline_windows(_EE(sizes=[]), "2024-09-01", years=(2024,)), [])


class TheReadingDistinguishesZeroFromUnknownTests(SimpleTestCase):
    def _measure(self, windows, props):
        # REGIONS is a CLASS attribute because measure() calls reduceRegions on the result of
        # multiply(), which is a fresh _Img - an instance attribute would not survive the chain.
        ee = _EE(sizes=[1, 1])
        img = _Img("bands")
        with mock.patch.object(_Img, "REGIONS", props), \
             mock.patch.object(fo, "districts_fc", return_value="FC"), \
             mock.patch.object(fo, "wet_mask", return_value=(img, img)), \
             mock.patch.object(fo, "baseline_freq", return_value=img):
            return fo.measure(ee, "2026-12-17", "2026-12-31", windows=windows)

    def test_with_no_baseline_the_unusual_area_is_none_not_zero(self):
        doc = self._measure([], [{"name": "Sukkur", "water": 1e8, "observed": 5e9}])
        self.assertIsNone(doc["districts"][0]["unusual_km2"])
        self.assertEqual(doc["districts"][0]["water_km2"], 100.0)

    def test_with_a_baseline_a_genuinely_dry_district_reads_zero(self):
        doc = self._measure([("2025-02-05", "2025-02-15")],
                            [{"name": "Chagai", "water": 0.0, "observed": 4e9, "unusual": 0.0}])
        self.assertEqual(doc["districts"][0]["unusual_km2"], 0.0)

    def test_rows_are_ordered_by_unusual_water(self):
        doc = self._measure([("2025-02-05", "2025-02-15")], [
            {"name": "A", "water": 1e8, "observed": 1e9, "unusual": 5e6},
            {"name": "B", "water": 1e8, "observed": 1e9, "unusual": 9e7},
        ])
        self.assertEqual([r["name"] for r in doc["districts"]], ["B", "A"])

    def test_observed_area_is_always_published(self):
        doc = self._measure([], [{"name": "Sukkur", "water": 1e8, "observed": 5e9}])
        self.assertEqual(doc["districts"][0]["observed_km2"], 5000.0)

    def test_the_threshold_is_published_as_a_window_count_not_just_a_ratio(self):
        """10% of six windows is zero, not one - the ratio alone would hide that."""
        six = [(f"2025-{m:02d}-05", f"2025-{m:02d}-15") for m in (2, 4, 6, 8, 10, 12)]
        doc = self._measure(six, [{"name": "A", "water": 1e8, "observed": 1e9, "unusual": 1e6}])
        self.assertEqual(doc["baseline_n"], 6)
        self.assertEqual(doc["unusual_max_windows"], 0)

    def test_fourteen_windows_allow_one_wet_window(self):
        many = [(f"20{y}-{m:02d}-05", f"20{y}-{m:02d}-15")
                for y in (24, 25, 26) for m in (2, 4, 6, 8, 10)][:14]
        doc = self._measure(many, [{"name": "A", "water": 1e8, "observed": 1e9, "unusual": 1e6}])
        self.assertEqual(doc["baseline_n"], 14)
        self.assertEqual(doc["unusual_max_windows"], 1)

    def test_with_no_baseline_the_threshold_is_none_not_zero(self):
        doc = self._measure([], [{"name": "A", "water": 1e8, "observed": 1e9}])
        self.assertEqual(doc["baseline_n"], 0)
        self.assertIsNone(doc["unusual_max_windows"])


class TheBoardSurvivesWithoutItTests(SimpleTestCase):
    def test_a_missing_file_reads_as_nothing_rather_than_raising(self):
        with mock.patch.object(fo, "_path", return_value=os.path.join(
                os.path.dirname(__file__), "_no_such_flood_observed.json")):
            self.assertIsNone(fo.load())
            self.assertEqual(fo.by_district(), {})
            self.assertIsNone(fo.age_s())
            self.assertFalse(fo.is_fresh())

    def test_a_corrupt_file_reads_as_nothing_rather_than_raising(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "broken.json")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("{not json")
            with mock.patch.object(fo, "_path", return_value=p):
                fo._CACHE["doc"] = None
                self.assertIsNone(fo.load())

    def test_by_district_keys_on_the_district_name(self):
        doc = {"districts": [{"name": "Sukkur", "unusual_km2": 4.0}, {"name": None}]}
        with mock.patch.object(fo, "load", return_value=doc):
            d = fo.by_district()
        self.assertEqual(set(d), {"Sukkur"})


class WhatItRefusesToClaimTests(SimpleTestCase):
    def test_it_says_outright_that_it_cannot_see_urban_flooding(self):
        self.assertIn("CANNOT see urban street flooding", fo.LIMITS)

    def test_it_says_that_not_seen_is_not_the_same_as_not_flooded(self):
        self.assertIn("no observation is not the same as no", fo.LIMITS)

    def test_it_admits_the_baseline_has_never_seen_2022(self):
        self.assertIn("2022", fo.LIMITS)

    def test_it_admits_the_boundary_is_the_coarse_part(self):
        self.assertIn("simplified", fo.LIMITS)
        self.assertIn("either side", fo.LIMITS)

    def test_the_source_is_checkable(self):
        self.assertIn("OPERA_DSWX_L3_V1_S1", fo.SOURCE)
        self.assertIn("NASA JPL", fo.SOURCE)

    def test_it_records_that_a_static_baseline_was_tried_and_failed(self):
        src = inspect.getsource(fo)
        self.assertIn("JRC Global Surface Water as the baseline FAILS", src)
        self.assertIn("367 km2", src)

    def test_it_records_why_this_is_not_a_raster(self):
        src = inspect.getsource(fo)
        self.assertIn("122.6 s", src)
        self.assertIn("reduceResolution", src)

    def test_it_does_not_claim_to_be_a_gap_nobody_had_filled(self):
        src = inspect.getsource(fo)
        self.assertIn("flood_sar.build_sar_flood_extent already derives", src)


class ItIsAStoredArtifactNotARequestTests(SimpleTestCase):
    def test_the_board_path_only_ever_reads(self):
        for name in ("load", "by_district"):
            src = inspect.getsource(getattr(fo, name))
            self.assertNotIn("reduceRegions", src)
            self.assertNotIn("ImageCollection", src)

    def test_the_builder_command_exists_and_can_refuse_an_empty_result(self):
        from ncop_internal.management.commands import build_flood_observed as cmd
        src = inspect.getsource(cmd)
        self.assertIn("refusing to store an empty reading", src)
        self.assertIn("--dry-run", src)

    def test_a_stale_file_is_still_served(self):
        """MAX_AGE_S triggers a rebuild; it is not a use-by date, as everywhere else on this board."""
        with mock.patch.object(fo, "age_s", return_value=fo.MAX_AGE_S * 10):
            self.assertFalse(fo.is_fresh())
        doc = {"districts": [{"name": "Sukkur", "unusual_km2": 4.0}]}
        with mock.patch.object(fo, "load", return_value=doc):
            self.assertEqual(set(fo.by_district()), {"Sukkur"})
