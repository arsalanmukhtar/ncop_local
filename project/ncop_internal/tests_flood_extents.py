"""Flood-extent exposure: the invariants that stop it being quietly wrong.

These numbers are meant to be read out in a control room ("the Chenab at High covers N people"),
so the failure that matters is not a crash, it is a plausible-looking wrong number. The tests
below pin the three things that would produce one: a severity ordering that does not hold, a
resolution too coarse for a river corridor, and a shapefile in the wrong projection being
rasterised onto Pakistan's grid as if it belonged there.
"""

import io
import os
import tempfile
import zipfile
from unittest import mock

from django.test import SimpleTestCase

from . import flood_extent_exposure as fx


def _zip_bytes(names=("uihfex.shp", "uihfex.dbf")):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, b"stand-in for a shapefile")
    return buf.getvalue()


class _Resp:
    def __init__(self, body=b"", status=200):
        self.content, self.status_code = body, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_content(self, _n):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class CatalogueTests(SimpleTestCase):
    def test_twenty_extents_over_seven_rivers(self):
        self.assertEqual(len(fx.EXTENTS), 20)
        self.assertEqual(len({r for r, _ in fx.EXTENTS.values()}), 7)

    def test_jhelum_publishes_only_high_and_low(self):
        """Not an omission here - the source layer has no Jhelum medium."""
        jhelum = {s for r, s in fx.EXTENTS.values() if r == "Jhelum"}
        self.assertEqual(jhelum, {"High", "Low"})

    def test_every_other_river_has_three_severities(self):
        for river in ("Upper Indus", "Lower Indus", "Chenab", "Ravi", "Sutlej", "Kabul"):
            sev = {s for r, s in fx.EXTENTS.values() if r == river}
            self.assertEqual(sev, {"High", "Medium", "Low"}, river)

    def test_extent_key_finds_a_published_pair_and_rejects_an_unpublished_one(self):
        self.assertEqual(fx.extent_key("Chenab", "High"), "chfex")
        self.assertEqual(fx.extent_key("chenab", "high"), "chfex")   # case does not matter
        self.assertIsNone(fx.extent_key("Jhelum", "Medium"))         # genuinely not published

    def test_the_live_workspace_is_tried_before_the_historical_one(self):
        """These layers moved from .35/hydrology_pak to .21/hydrological_global.

        The documentation page did not follow, which already caused one wrong conclusion. The
        order here is the authority, so it is pinned.
        """
        self.assertEqual(fx.SOURCES[0][0], "hydrological_global")
        self.assertIn("172.18.7.21", fx.SOURCES[0][1])
        self.assertEqual(fx.SOURCES[1][0], "hydrology_pak")
        self.assertIn("172.18.7.35", fx.SOURCES[1][1])


class ResolutionTests(SimpleTestCase):
    def test_coverage_is_measured_at_the_resolution_that_was_shown_to_converge(self):
        """SUB=5 was the first guess and was 3% out on the narrowest extent.

        Measured on Kabul Low: 5 -> 151,466 at 10 is a 2.74% move, and 10 -> 16 -> 20 then moves
        0.07% and 0.55%. Dropping back below 10 would reintroduce an error larger than anything
        else in this calculation, so the floor is pinned rather than left to taste.
        """
        self.assertGreaterEqual(fx.SUB, 10)

    def test_the_convergence_evidence_is_recorded_next_to_the_constant(self):
        """A future reader must be able to see why SUB is what it is without re-measuring."""
        import pathlib

        src = pathlib.Path(fx.__file__).read_text(encoding="utf-8")
        head = src[:src.index("SOURCES = (")]
        self.assertIn("151,466", head)
        self.assertIn("0.07%", head)


class ProjectionGuardTests(SimpleTestCase):
    def test_a_shapefile_outside_pakistan_is_refused(self):
        """A layer served in EPSG:3857 has coordinates in the millions.

        Rasterised onto a degree grid it would silently produce an empty or nonsense extent, so
        it is rejected with a message naming the coordinates instead.
        """
        class _Layer:
            def GetExtent(self):
                return (7_514_065.0, 10_018_754.0, 2_504_688.0, 5_009_377.0)   # metres

        class _DS:
            def GetLayer(self, _i):
                return _Layer()

        with mock.patch.object(fx, "dr") as _dr:
            _dr.raster.return_value = {"shape": (580, 720), "d": [], "pos": []}
            with mock.patch("osgeo.ogr.Open", return_value=_DS()):
                with self.assertRaises(fx.ExtentsUnavailable) as cm:
                    fx.coverage("whatever.shp")
        self.assertIn("outside Pakistan", str(cm.exception))

    def test_the_sane_box_actually_contains_pakistan(self):
        w, s, e, n = fx.SANE_BBOX
        self.assertLessEqual(w, 60.9)      # westernmost Balochistan
        self.assertGreaterEqual(e, 77.9)   # easternmost Kashmir
        self.assertLessEqual(s, 23.8)      # Karachi coast
        self.assertGreaterEqual(n, 37.1)   # Khunjerab


class FetchTests(SimpleTestCase):
    def setUp(self):
        fd, self.dest = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        os.remove(self.dest)
        self.addCleanup(lambda: os.path.exists(self.dest) and os.remove(self.dest))

    def test_only_the_first_source_is_asked_when_it_answers(self):
        asked = []

        def get(url, **kw):
            asked.append(url)
            return _Resp(_zip_bytes())

        with mock.patch.object(fx.requests, "get", side_effect=get):
            self.assertEqual(fx.fetch_extent("uihfex", self.dest), "hydrological_global")
        self.assertEqual(len(asked), 1)

    def test_it_falls_through_when_the_first_source_is_down(self):
        def get(url, **kw):
            if "172.18.7.21" in url:
                raise OSError("connect timeout")
            return _Resp(_zip_bytes())

        with mock.patch.object(fx.requests, "get", side_effect=get):
            self.assertEqual(fx.fetch_extent("uihfex", self.dest), "hydrology_pak")

    def test_an_xml_exception_served_as_200_is_not_treated_as_data(self):
        def get(url, **kw):
            if "172.18.7.21" in url:
                return _Resp(b"<ows:ExceptionReport>no such layer</ows:ExceptionReport>")
            return _Resp(_zip_bytes())

        with mock.patch.object(fx.requests, "get", side_effect=get):
            self.assertEqual(fx.fetch_extent("uihfex", self.dest), "hydrology_pak")

    def test_both_sources_down_names_both(self):
        with mock.patch.object(fx.requests, "get", side_effect=OSError("down")):
            with self.assertRaises(fx.ExtentsUnavailable) as cm:
                fx.fetch_extent("uihfex", self.dest)
        self.assertIn("hydrological_global", str(cm.exception))
        self.assertIn("hydrology_pak", str(cm.exception))

    def test_a_failed_fetch_leaves_no_file_behind(self):
        with mock.patch.object(fx.requests, "get", side_effect=OSError("down")):
            with self.assertRaises(fx.ExtentsUnavailable):
                fx.fetch_extent("uihfex", self.dest)
        self.assertFalse(os.path.exists(self.dest))


class BuiltArtefactTests(SimpleTestCase):
    """Checks against the file this machine actually built, skipped where it has not been."""

    def setUp(self):
        self.doc = fx.load()
        if not self.doc:
            self.skipTest("extent exposure not built here "
                          "(manage.py build_flood_extent_exposure)")

    def test_a_worse_flood_never_covers_fewer_people(self):
        """The invariant that would catch a mislabelled or mis-rasterised polygon.

        High must reach at least as far as Medium, and Medium at least as far as Low, on the
        same river. Nothing in the build enforces this: it holds only if the polygons and the
        reduction are both right, which is exactly what makes it worth asserting.
        """
        order = {"Low": 0, "Medium": 1, "High": 2}
        by_river = {}
        for key, rec in self.doc["extents"].items():
            by_river.setdefault(rec["river"], []).append(
                (order[rec["severity"]], rec["severity"],
                 sum(rec["exposed"]["population"]), rec["total_area_km2"]))
        for river, rows in by_river.items():
            rows.sort()
            for (_, sa, pa, aa), (_, sb, pb, ab) in zip(rows, rows[1:]):
                self.assertLessEqual(pa, pb, f"{river}: {sb} covers fewer people than {sa}")
                self.assertLessEqual(aa, ab, f"{river}: {sb} is smaller than {sa}")

    def test_every_extent_lands_in_at_least_one_district(self):
        for key, rec in self.doc["extents"].items():
            self.assertGreater(rec["districts_touched"], 0, key)

    def test_exposure_arrays_are_one_value_per_district(self):
        n = len(self.doc["districts"])
        for key, rec in self.doc["extents"].items():
            self.assertEqual(len(rec["area_km2"]), n, key)
            for cls, vals in rec["exposed"].items():
                self.assertEqual(len(vals), n, f"{key}/{cls}")

    def test_population_is_carried(self):
        self.assertIn("population", self.doc["classes"])

    def test_for_district_reports_only_what_is_actually_there(self):
        rec = self.doc["extents"]["lihfex"]
        pop = rec["exposed"]["population"]
        hit = next(i for i, v in enumerate(pop) if v > 0)
        miss = next(i for i, v in enumerate(pop) if v == 0)
        self.assertIsNotNone(fx.for_district("lihfex", hit, self.doc))
        got = fx.for_district("lihfex", miss, self.doc)
        self.assertFalse(got and "population" in got)

    def test_it_records_which_server_supplied_the_polygons(self):
        self.assertTrue(self.doc["sources_used"])
