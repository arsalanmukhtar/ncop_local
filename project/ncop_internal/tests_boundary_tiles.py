"""The boundary tile fallback: NCOP's cache, and the failover between its two GeoServers.

These matter because when they are wrong the whole map goes blank at once - the national,
provincial, district and tehsil layers and the Decision Board's own district source all come from
the same server.
"""

import os
import shutil
import tempfile
from unittest import mock

import requests
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from . import boundary_tiles as bt


class _Resp:
    def __init__(self, status, content=b""):
        self.status_code = status
        self.content = content


def _tmp():
    d = tempfile.mkdtemp(prefix="ncop-bt-")
    return d


class FetchTests(SimpleTestCase):
    def setUp(self):
        self.dir = _tmp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        bt._dead.clear()
        for k in ("fetched", "misses", "upstream_errors", "skipped_dead", "from_cache", "served"):
            bt._stats[k] = 0

    def test_the_first_upstream_that_has_the_tile_wins(self):
        calls = []

        def get(url, timeout=None):
            calls.append(url)
            return _Resp(200, b"tile")

        with mock.patch.object(bt.requests, "get", get):
            body, ws = bt.fetch("district_boundary", 4, 11, 9)
        self.assertEqual(body, b"tile")
        self.assertEqual(ws, bt.UPSTREAMS[0][1])
        self.assertEqual(len(calls), 1, "the second server must not be asked when the first answers")

    def test_a_dead_primary_falls_through_to_the_fallback(self):
        def get(url, timeout=None):
            if "172.18.7.35" in url:
                raise requests.ConnectionError("down")
            return _Resp(200, b"tile")

        with mock.patch.object(bt.requests, "get", get):
            body, ws = bt.fetch("district_boundary", 4, 11, 9)
        self.assertEqual(body, b"tile")
        self.assertEqual(ws, "admin_boundaries_global")

    def test_an_empty_two_hundred_is_an_empty_tile_not_a_failure(self):
        """GeoWebCache answers 200 with zero bytes for a tile inside the grid holding no features.

        Treating that as an error made half the tiles along Pakistan's edges look like failures.
        """
        with mock.patch.object(bt.requests, "get", lambda url, timeout=None: _Resp(200, b"")):
            body, ws = bt.fetch("national_boundary", 6, 42, 39)
        self.assertEqual(body, b"", "an empty 200 must mean 'no boundary here', not 'broken'")
        self.assertIsNone(ws)

    def test_a_404_is_an_empty_tile(self):
        with mock.patch.object(bt.requests, "get", lambda url, timeout=None: _Resp(404, b"Coverage")):
            body, _ws = bt.fetch("national_boundary", 6, 40, 40)
        self.assertEqual(body, b"")

    def test_both_servers_unreachable_is_distinguishable_from_an_empty_tile(self):
        def get(url, timeout=None):
            raise requests.ConnectionError("down")

        with mock.patch.object(bt.requests, "get", get):
            body, _ws = bt.fetch("national_boundary", 4, 11, 9)
        self.assertIsNone(body, "None means 'could not ask', which is not the same as 'nothing here'")

    def test_an_unexpected_status_is_an_error_not_an_empty_tile(self):
        with mock.patch.object(bt.requests, "get", lambda url, timeout=None: _Resp(500, b"boom")):
            body, _ws = bt.fetch("national_boundary", 4, 11, 9)
        self.assertIsNone(body)
        self.assertEqual(bt._stats["upstream_errors"], 2)


class CircuitBreakerTests(SimpleTestCase):
    def setUp(self):
        bt._dead.clear()
        bt._stats["skipped_dead"] = 0

    def test_a_host_that_refuses_to_connect_is_skipped_after_two_tries(self):
        """Without this, every tile pays the dead host's connect timeout: seeding four layers to
        zoom 6 took 404 seconds while the primary was down, against 75 seconds with it."""
        asked = []

        def get(url, timeout=None):
            asked.append(url)
            if "172.18.7.35" in url:
                raise requests.ConnectionError("down")
            return _Resp(200, b"tile")

        with mock.patch.object(bt.requests, "get", get):
            for i in range(5):
                bt.fetch("district_boundary", 6, 44, 37 + i)
        primary_calls = [u for u in asked if "172.18.7.35" in u]
        self.assertEqual(len(primary_calls), bt.DEAD_AFTER,
                         "the dead host must stop being asked once it is known to be dead")
        self.assertGreater(bt._stats["skipped_dead"], 0)

    def test_a_host_that_answers_again_clears_its_breaker(self):
        state = {"down": True}

        def get(url, timeout=None):
            if "172.18.7.35" in url and state["down"]:
                raise requests.ConnectionError("down")
            return _Resp(200, b"tile")

        with mock.patch.object(bt.requests, "get", get):
            for _ in range(bt.DEAD_AFTER):
                bt.fetch("district_boundary", 4, 11, 9)
            self.assertTrue(bt._is_dead("gcop"))
            bt._dead["gcop"]["until"] = 0.0          # pretend the cooldown has elapsed
            state["down"] = False
            _body, ws = bt.fetch("district_boundary", 4, 11, 9)
        self.assertEqual(ws, "gcop")
        self.assertFalse(bt._is_dead("gcop"))


class ValidationTests(SimpleTestCase):
    def test_only_the_four_boundary_layers_are_reachable(self):
        """This route must never become a general proxy onto an internal GeoServer."""
        self.assertEqual(set(bt.LAYERS), {"national_boundary", "provincial_boundary",
                                          "district_boundary", "tehsil_boundary"})
        for bad in ("airports", "world_boundaries", "geology", "", "../../etc/passwd"):
            self.assertFalse(bt._valid(bad, 4, 11, 9), f"{bad!r} must not be fetchable")

    def test_world_boundaries_is_deliberately_not_a_source(self):
        """It is Natural Earth: it holds India and no Pakistan, with the LoC as India's border."""
        self.assertNotIn("world_boundaries", bt.LAYERS)
        self.assertIn("no Pakistan feature at all", bt.__doc__)

    def test_tiles_outside_the_grid_are_refused(self):
        self.assertFalse(bt._valid("district_boundary", 2, 4, 0), "x must be under 2^z")
        self.assertFalse(bt._valid("district_boundary", 2, 0, 4), "y must be under 2^z")
        self.assertFalse(bt._valid("district_boundary", -1, 0, 0))
        self.assertFalse(bt._valid("district_boundary", bt.MAX_ZOOM + 1, 0, 0))
        self.assertTrue(bt._valid("district_boundary", 2, 3, 3))

    def test_both_upstreams_are_configured_primary_first(self):
        self.assertEqual([w for _b, w in bt.UPSTREAMS], ["gcop", "admin_boundaries_global"])
        self.assertIn("172.18.7.35", bt.UPSTREAMS[0][0])
        self.assertIn("172.18.7.21", bt.UPSTREAMS[1][0])

    def test_the_upstream_url_is_the_tms_form_geoserver_serves(self):
        u = bt.upstream_url(*bt.UPSTREAMS[1], "tehsil_boundary", 4, 10, 9)
        self.assertEqual(
            u,
            "http://172.18.7.21:8080/geoserver/gwc/service/tms/1.0.0/"
            "admin_boundaries_global:tehsil_boundary@EPSG:900913@pbf/4/10/9.pbf",
        )


class CacheTests(SimpleTestCase):
    def setUp(self):
        self.dir = _tmp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        bt._dead.clear()
        self.over = override_settings(MEDIA_ROOT=self.dir)
        self.over.enable()
        self.addCleanup(self.over.disable)

    def test_a_fetched_tile_is_served_from_disk_next_time(self):
        calls = []

        def get(url, timeout=None):
            calls.append(url)
            return _Resp(200, b"tile-bytes")

        with mock.patch.object(bt.requests, "get", get):
            b1, s1 = bt.get_tile("district_boundary", 4, 11, 9)
            b2, s2 = bt.get_tile("district_boundary", 4, 11, 9)
        self.assertEqual(b1, b"tile-bytes")
        self.assertEqual(b2, b"tile-bytes")
        self.assertEqual(s2, "cache")
        self.assertEqual(len(calls), 1, "a cached boundary tile must not be fetched twice")

    def test_an_empty_tile_is_remembered_so_it_is_not_refetched(self):
        calls = []

        def get(url, timeout=None):
            calls.append(url)
            return _Resp(404, b"Coverage")

        with mock.patch.object(bt.requests, "get", get):
            bt.get_tile("national_boundary", 6, 40, 40)
            before = len(calls)
            body, src = bt.get_tile("national_boundary", 6, 40, 40)
        self.assertEqual(body, b"")
        self.assertEqual(src, "cache")
        self.assertEqual(len(calls), before, "a known-empty tile must not be asked for again")

    def test_an_unreachable_uncached_tile_does_not_poison_the_cache(self):
        def get(url, timeout=None):
            raise requests.ConnectionError("down")

        with mock.patch.object(bt.requests, "get", get):
            body, src = bt.get_tile("district_boundary", 7, 90, 70)
        self.assertIsNone(body)
        self.assertIsNone(src)
        self.assertFalse(os.path.exists(bt.tile_path("district_boundary", 7, 90, 70)))
        self.assertFalse(os.path.exists(bt.tile_path("district_boundary", 7, 90, 70) + bt.MISS_SUFFIX),
                         "an outage must not be cached as 'this tile is empty'")

    def test_a_single_deep_tile_does_not_become_a_claim_of_coverage(self):
        """The frontend repeats this number to the user, so it must mean what it says.

        Lazy caching creates a zoom-12 directory the moment anybody looks at one zoom-12 tile.
        Reporting that as "zoom 0-12 cached" would promise a depth the cache does not have.
        """
        bt.record_seeded(8, bt.LAYERS)
        with mock.patch.object(bt.requests, "get", lambda url, timeout=None: _Resp(200, b"x")):
            bt.get_tile("district_boundary", 12, 2900, 2500)
        doc = bt.status()
        self.assertEqual(doc["max_cached_zoom"], 8, "the claim must stay at what was seeded")
        self.assertEqual(doc["deepest_tile_zoom"], 12, "but the deepest tile is still reported")

    def test_the_depth_is_minus_one_on_an_empty_cache(self):
        self.assertEqual(bt.status()["max_cached_zoom"], -1)
        self.assertEqual(bt.seeded_depth(), -1)

    def test_recording_a_depth_never_lowers_it(self):
        """Seeding one extra level must not erase the claim made by a wider earlier run."""
        bt.record_seeded(9, bt.LAYERS)
        bt.record_seeded(5, ["district_boundary"])
        self.assertEqual(bt.seeded_depth(), 9)

    def test_extending_the_cache_must_be_continuous(self):
        from .management.commands.warm_boundary_tiles import seeded_at_least

        self.assertFalse(seeded_at_least(9), "nothing seeded yet, so zoom 9 alone leaves a hole")
        bt.record_seeded(8, bt.LAYERS)
        self.assertTrue(seeded_at_least(9))
        self.assertFalse(seeded_at_least(11), "zoom 11 alone would skip zoom 10")


class ViewTests(SimpleTestCase):
    def setUp(self):
        self.dir = _tmp()
        self.addCleanup(shutil.rmtree, self.dir, True)
        bt._dead.clear()
        self.over = override_settings(MEDIA_ROOT=self.dir)
        self.over.enable()
        self.addCleanup(self.over.disable)

    def _url(self, layer="district_boundary", z=4, x=11, y=9):
        return f"/api/boundaries/tms/{layer}/{z}/{x}/{y}.pbf"

    def test_a_tile_is_served_as_a_vector_tile(self):
        with mock.patch.object(bt.requests, "get", lambda url, timeout=None: _Resp(200, b"pbf")):
            r = self.client.get(self._url())
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], bt.CONTENT_TYPE)
        self.assertEqual(r.content, b"pbf")
        self.assertIn("max-age", r["Cache-Control"])

    def test_an_empty_tile_is_204_so_mapbox_stays_quiet(self):
        with mock.patch.object(bt.requests, "get", lambda url, timeout=None: _Resp(404, b"")):
            r = self.client.get(self._url(z=6, x=40, y=40))
        self.assertEqual(r.status_code, 204)

    def test_an_unobtainable_tile_is_204_not_503(self):
        """Mapbox does not retry a 5xx, and a 503 per tile would only fill the console."""
        def get(url, timeout=None):
            raise requests.ConnectionError("down")

        with mock.patch.object(bt.requests, "get", get):
            r = self.client.get(self._url(z=7, x=90, y=70))
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r["X-NCOP-Boundary-Source"], "unavailable")

    def test_an_unknown_layer_is_refused_without_touching_the_network(self):
        def get(url, timeout=None):
            raise AssertionError("an unknown layer must never reach a GeoServer")

        with mock.patch.object(bt.requests, "get", get):
            for layer in ("airports", "world_boundaries", "geology"):
                r = self.client.get(self._url(layer=layer))
                self.assertEqual(r.status_code, 404, layer)

    def test_the_status_route_answers_without_probing_by_default(self):
        def get(url, timeout=None):
            raise AssertionError("the status route must not probe unless asked to")

        with mock.patch.object(bt.requests, "get", get):
            r = self.client.get("/api/boundaries/status/")
        self.assertEqual(r.status_code, 200)
        doc = r.json()
        self.assertEqual(doc["layers"], list(bt.LAYERS))
        self.assertEqual(doc["upstreams"], ["gcop", "admin_boundaries_global"])
        self.assertNotIn("probe", doc)

    def test_the_status_route_can_probe_on_request(self):
        with mock.patch.object(bt.requests, "get", lambda url, timeout=None: _Resp(200, b"x")):
            r = self.client.get("/api/boundaries/status/?probe=1")
        probe = r.json()["probe"]
        self.assertEqual([p["workspace"] for p in probe], ["gcop", "admin_boundaries_global"])
        self.assertTrue(all(p["ok"] for p in probe))

    def test_the_route_is_named(self):
        self.assertEqual(
            reverse("boundary-tile", kwargs={"layer": "district_boundary", "z": 4, "x": 11, "y": 9}),
            self._url(),
        )


class SeedingTests(SimpleTestCase):
    def test_the_seeded_range_covers_pakistan_and_kashmir(self):
        from .management.commands.warm_boundary_tiles import _xyz_range, BBOX

        self.assertAlmostEqual(BBOX[2], 79.3996, places=4,
                               msg="the extent must reach Jammu & Kashmir")
        xs, ys = _xyz_range(6)
        self.assertEqual(list(xs), [42, 43, 44, 45, 46])
        self.assertEqual(list(ys), [24, 25, 26, 27])

    def test_zoom_zero_is_a_single_tile(self):
        from .management.commands.warm_boundary_tiles import _xyz_range

        xs, ys = _xyz_range(0)
        self.assertEqual((list(xs), list(ys)), ([0], [0]))

    def test_the_default_depth_is_stated_in_the_help(self):
        """Each extra level is about four times the disk; the default must not be a surprise."""
        from .management.commands import warm_boundary_tiles as cmd

        self.assertIn("Zoom 8 is the default", cmd.__doc__)
