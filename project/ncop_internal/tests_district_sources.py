"""The district boundaries have a fallback server, and it must be invisible when unused.

Every hazard the Decision Board reports is reduced onto a district raster and named by the
district's *position* in that index. A fallback that returned the same districts in a different
order would therefore not fail loudly - it would attribute each hazard to the wrong district.
These tests pin the behaviour that stops that happening: the primary is always tried first, a
response that is not a shapefile is refused rather than rasterised, and the index records which
server built it.
"""

import io
import os
import tempfile
import zipfile
from unittest import mock

from django.test import SimpleTestCase, override_settings

from . import gefs_districts as gd


def _zip_bytes(names=("district_boundary.shp", "district_boundary.dbf")):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, b"not really a shapefile, but the right name")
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


class SourceOrderTests(SimpleTestCase):
    def test_the_authoritative_server_is_first(self):
        self.assertEqual(gd.DISTRICT_SOURCES[0][0], "gcop")
        self.assertIn("172.18.7.35", gd.DISTRICT_SOURCES[0][1])

    def test_the_fallback_is_ncops_other_geoserver(self):
        self.assertEqual(gd.DISTRICT_SOURCES[1][0], "admin_boundaries_global")
        self.assertIn("172.18.7.21", gd.DISTRICT_SOURCES[1][1])

    def test_every_source_asks_for_the_district_layer_as_a_shapefile(self):
        for _, url in gd.DISTRICT_SOURCES:
            self.assertIn("district_boundary", url)
            self.assertIn("SHAPE-ZIP", url)

    def test_wfs_url_still_names_the_primary(self):
        self.assertEqual(gd.wfs_url(), gd.DISTRICT_SOURCES[0][1])

    @override_settings(NCOP_DISTRICTS_SHAPE_URL="http://example.invalid/d.zip")
    def test_a_configured_url_wins_but_keeps_the_others_as_fallbacks(self):
        pairs = gd.wfs_urls()
        self.assertEqual(pairs[0], ("configured", "http://example.invalid/d.zip"))
        self.assertEqual([w for w, _ in pairs[1:]], ["gcop", "admin_boundaries_global"])


class FetchTests(SimpleTestCase):
    def setUp(self):
        fd, self.dest = tempfile.mkstemp(suffix=".zip")
        os.close(fd)
        os.remove(self.dest)
        self.addCleanup(lambda: os.path.exists(self.dest) and os.remove(self.dest))

    def test_a_working_primary_is_the_only_server_asked(self):
        asked = []

        def get(url, **kw):
            asked.append(url)
            return _Resp(_zip_bytes())

        with mock.patch.object(gd.requests, "get", side_effect=get):
            self.assertEqual(gd.fetch_shapezip(self.dest), "gcop")
        self.assertEqual(len(asked), 1)
        self.assertIn("172.18.7.35", asked[0])

    def test_a_dead_primary_falls_through_to_the_second_server(self):
        def get(url, **kw):
            if "172.18.7.35" in url:
                raise OSError("connect timeout")
            return _Resp(_zip_bytes())

        with mock.patch.object(gd.requests, "get", side_effect=get):
            self.assertEqual(gd.fetch_shapezip(self.dest), "admin_boundaries_global")
        with zipfile.ZipFile(self.dest) as z:
            self.assertTrue(any(n.endswith(".shp") for n in z.namelist()))

    def test_an_error_page_served_as_200_is_not_mistaken_for_a_shapefile(self):
        """GeoServer reports some failures as a 200 carrying an XML exception report."""
        asked = []

        def get(url, **kw):
            asked.append(url)
            if "172.18.7.35" in url:
                return _Resp(b"<ows:ExceptionReport>no such layer</ows:ExceptionReport>")
            return _Resp(_zip_bytes())

        with mock.patch.object(gd.requests, "get", side_effect=get):
            self.assertEqual(gd.fetch_shapezip(self.dest), "admin_boundaries_global")
        self.assertEqual(len(asked), 2)

    def test_a_zip_without_a_shapefile_is_refused(self):
        def get(url, **kw):
            return _Resp(_zip_bytes(names=("readme.txt",)))

        with mock.patch.object(gd.requests, "get", side_effect=get):
            with self.assertRaises(gd.DistrictsUnavailable):
                gd.fetch_shapezip(self.dest)

    def test_both_servers_down_raises_the_error_callers_already_handle(self):
        with mock.patch.object(gd.requests, "get", side_effect=OSError("down")):
            with self.assertRaises(gd.DistrictsUnavailable) as cm:
                gd.fetch_shapezip(self.dest)
        # The message must name both servers, or an operator cannot tell a one-server
        # outage from a network problem.
        self.assertIn("gcop", str(cm.exception))
        self.assertIn("admin_boundaries_global", str(cm.exception))

    def test_a_failed_attempt_leaves_no_half_written_file_behind(self):
        def get(url, **kw):
            if "172.18.7.35" in url:
                return _Resp(b"truncated nonsense")
            raise OSError("down")

        with mock.patch.object(gd.requests, "get", side_effect=get):
            with self.assertRaises(gd.DistrictsUnavailable):
                gd.fetch_shapezip(self.dest)
        self.assertFalse(os.path.exists(self.dest))


class CallerTests(SimpleTestCase):
    def test_every_district_download_goes_through_the_fallback_helper(self):
        """A caller fetching gd.wfs_url() directly would have no fallback at all."""
        import pathlib

        root = pathlib.Path(__file__).parent
        for name in ("district_reports.py", "flood_atlas.py", "foodsec_eo.py",
                     "gefs_districts.py"):
            text = (root / name).read_text(encoding="utf-8")
            for line in text.splitlines():
                if "wfs_url()" in line and "requests.get" in line:
                    self.fail(f"{name} downloads districts without a fallback: {line.strip()}")

    def test_the_district_index_records_which_server_built_it(self):
        """Which server drew the boundaries is part of the answer, not a detail."""
        import pathlib

        from . import district_reports as dr

        text = pathlib.Path(dr.__file__).read_text(encoding="utf-8")
        self.assertIn('"source": source', text)
        self.assertIn("gd.fetch_shapezip(tmp_zip", text)
