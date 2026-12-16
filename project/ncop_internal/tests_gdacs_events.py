"""The six GDACS hazard-event layers: how they are asked for, and what happens
when the answer is empty, slow or missing.

All six layers were drawing nothing. Three separate reasons, each measured
live against the GDACS API on 16 December 2026 and each locked down here:

  * the endpoint NCOP called, `geteventlist/MAP`, is dead - it answers 400
    "Eventtype is required." whatever it is sent;
  * `geteventlist/SEARCH`, the one that works, silently ignores `eventtypes`
    and reads `eventlist`, semicolon-joined;
  * the list gives one point per event, while everything the map paints -
    Poly_Green/Poly_Orange/Poly_Red bands, cyclone tracks, shaking rings,
    fire perimeters - lives in a second call per event.

The last one is the easiest to regress silently: the layer still returns
200 and still draws icons, so only the fill and outline sublayers go blank.
"""

import io
import json
import os
from unittest import mock

from django.core.cache import cache
from django.test import RequestFactory, SimpleTestCase

from . import views

_HERE = os.path.dirname(os.path.abspath(__file__))
_JS = os.path.join(_HERE, "..", "..", "frontend", "src", "modules", "map-layers.js")


def _resp(payload, status=200, body=None):
    """A stand-in for a requests response, with a real body so that the
    empty-body checks are exercised rather than stubbed over."""
    r = mock.Mock()
    r.status_code = status
    r.content = body if body is not None else json.dumps(payload).encode()
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


def _event(event_id, geometry_url="https://gdacs.test/geom/1"):
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": [70.0, 30.0]},
        "properties": {
            "eventid": event_id,
            "eventtype": "TC",
            "alertlevel": "Orange",
            "url": {"geometry": geometry_url, "report": "https://gdacs.test/r/1"},
        },
    }


def _band(cls):
    return {
        "type": "Feature",
        "geometry": {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]]},
        "properties": {"Class": cls, "polygonlabel": "TS"},
    }


class _GdacsTestCase(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.rf = RequestFactory()

    def call(self, slug="TC"):
        return views.GdacsEventsGeojsonApi.as_view()(
            self.rf.get(f"/get-gdacs-events/{slug}/"), event_slug=slug
        )


class TheQuestionPutToGdacs(_GdacsTestCase):
    def test_it_asks_search_and_never_the_dead_map_endpoint(self):
        calls = []

        def fake(url, **kw):
            calls.append((url, kw.get("params") or {}))
            return _resp({"type": "FeatureCollection", "features": []})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            self.assertEqual(self.call().status_code, 200)

        url, params = calls[0]
        self.assertIn("geteventlist/SEARCH", url)
        self.assertNotIn("geteventlist/MAP", url)
        # The parameter SEARCH ignores must not be the one we rely on.
        self.assertNotIn("eventtypes", params)
        self.assertEqual(params["eventlist"], "TC")

    def test_it_sends_explicit_date_bounds_rather_than_trusting_a_default(self):
        calls = []

        def fake(url, **kw):
            calls.append(kw.get("params") or {})
            return _resp({"type": "FeatureCollection", "features": []})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            self.call()

        params = calls[0]
        self.assertIn("fromdate", params)
        self.assertIn("todate", params)
        self.assertLess(params["fromdate"], params["todate"])

    def test_the_window_is_the_one_that_was_measured_to_return_anything(self):
        """A 20-day window returned nothing at all for five of the six hazard
        types on the day this was measured, because GDACS's list is "the most
        recent few per hazard" and the newest cyclone on it had started 45 days
        earlier. Anything under a couple of months re-blanks the layers."""
        self.assertGreaterEqual(views.GDACS_EVENTS_MAX_AGE_DAYS, 90)
        # Past a year GDACS switches to a different, 100-capped set.
        self.assertLessEqual(views.GDACS_EVENTS_MAX_AGE_DAYS, 365)

    def test_every_hazard_type_gets_its_geometry_expanded(self):
        """Not just floods and droughts. Cyclone tracks, shaking rings and fire
        perimeters were being flattened to bare points."""
        self.assertEqual(set(views.GDACS_EVENT_TYPES), {"EQ", "TC", "FL", "DR", "WF", "VO"})

        for slug in views.GDACS_EVENT_TYPES:
            cache.clear()
            seen = []

            def fake(url, **kw):
                seen.append(url)
                if "geteventlist" in url:
                    return _resp({"type": "FeatureCollection", "features": [_event(1)]})
                return _resp({"type": "FeatureCollection", "features": [_band("Poly_Red")]})

            with mock.patch.object(views.requests, "get", side_effect=fake):
                body = json.loads(self.call(slug).content)

            self.assertTrue(
                any("geom" in u for u in seen), f"{slug} never fetched its geometry"
            )
            self.assertEqual(body["_geometry_events"], 1)

    def test_an_unknown_hazard_type_is_refused_outright(self):
        self.assertEqual(self.call("XX").status_code, 400)


class WhatTheMapIsGivenToPaint(_GdacsTestCase):
    def test_the_points_and_the_polygons_arrive_in_one_collection(self):
        def fake(url, **kw):
            if "geteventlist" in url:
                return _resp({"type": "FeatureCollection", "features": [_event(1), _event(2, "https://gdacs.test/geom/2")]})
            return _resp({"type": "FeatureCollection",
                          "features": [_band("Poly_Green"), _band("Poly_Orange"), _band("Poly_Red")]})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            body = json.loads(self.call().content)

        kinds = [f["geometry"]["type"] for f in body["features"]]
        self.assertEqual(kinds.count("Point"), 2)        # one marker per event
        self.assertEqual(kinds.count("Polygon"), 6)      # three bands per event
        self.assertEqual(body["type"], "FeatureCollection")

    def test_the_classes_the_stylesheet_paints_come_from_the_geometry_call(self):
        """The frontend colours fills by Class == Poly_Green/Poly_Orange/Poly_Red
        and labels them by polygonlabel. Neither exists on a list feature, so if
        the fan-out ever goes away these sublayers silently go blank again."""
        js = io.open(_JS, encoding="utf-8").read()
        for painted in ("Poly_Green", "Poly_Orange", "Poly_Red", "polygonlabel"):
            self.assertIn(painted, js)

        def fake(url, **kw):
            if "geteventlist" in url:
                return _resp({"type": "FeatureCollection", "features": [_event(1)]})
            return _resp({"type": "FeatureCollection", "features": [_band("Poly_Green")]})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            body = json.loads(self.call().content)

        classes = [f["properties"].get("Class") for f in body["features"]]
        self.assertIn("Poly_Green", classes)


class WhenGdacsHasNothingToSay(_GdacsTestCase):
    def test_an_empty_body_is_an_empty_answer_and_not_a_crash(self):
        """GDACS reports a quiet window with 204 No Content and no body at all.
        Calling .json() on that raises, which would have read as an outage."""
        with mock.patch.object(views.requests, "get",
                               return_value=_resp(None, status=204, body=b"")):
            response = self.call()
        body = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(body["features"], [])
        self.assertNotIn("_stale", body)          # quiet is not the same as broken

    def test_a_quiet_window_is_cached_like_any_other_answer(self):
        calls = []

        def fake(url, **kw):
            calls.append(url)
            return _resp(None, status=204, body=b"")

        with mock.patch.object(views.requests, "get", side_effect=fake):
            self.call()
            self.call()

        self.assertEqual(len(calls), 1, "a genuinely quiet period was refetched")


class WhenGdacsOrTheNetworkFails(_GdacsTestCase):
    def test_a_failed_fetch_serves_the_last_good_answer_instead_of_a_blank_layer(self):
        good = {"type": "FeatureCollection", "features": [_event(1)]}

        def ok(url, **kw):
            if "geteventlist" in url:
                return _resp(good)
            return _resp({"type": "FeatureCollection", "features": [_band("Poly_Red")]})

        with mock.patch.object(views.requests, "get", side_effect=ok):
            first = json.loads(self.call().content)
        self.assertEqual(len(first["features"]), 2)

        # Expire the freshness marker but not the answer itself.
        cache.delete("gdacs:events:TC:v2:fresh")

        with mock.patch.object(views.requests, "get", side_effect=RuntimeError("upstream down")):
            second = json.loads(self.call().content)

        self.assertTrue(second["_stale"])
        self.assertEqual(len(second["features"]), 2)

    def test_a_failure_is_never_stored_as_nothing_is_happening(self):
        """Caching a failed fetch as "0 events" for the full term is
        indistinguishable from a calm day, and blanks the layer until it
        expires. The next request has to be free to try again."""
        calls = []

        def boom(url, **kw):
            calls.append(url)
            raise RuntimeError("upstream down")

        with mock.patch.object(views.requests, "get", side_effect=boom):
            self.assertTrue(json.loads(self.call().content)["_stale"])
            self.assertTrue(json.loads(self.call().content)["_stale"])

        self.assertEqual(len(calls), 2, "the failure was cached instead of retried")

    def test_one_slow_event_costs_its_polygons_and_nothing_else(self):
        """A single flood event's geometry call measured 103 seconds on its own
        while its twelve siblings were quick. The event keeps its marker; the
        rest of the layer is not held up behind it."""
        def fake(url, **kw):
            if "geteventlist" in url:
                return _resp({"type": "FeatureCollection",
                              "features": [_event(1, "https://gdacs.test/geom/slow"),
                                           _event(2, "https://gdacs.test/geom/2")]})
            if url.endswith("slow"):
                raise RuntimeError("timed out")
            return _resp({"type": "FeatureCollection", "features": [_band("Poly_Red")]})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            body = json.loads(self.call().content)

        self.assertEqual(body["_geometry_dropped"], 1)
        self.assertEqual(len([f for f in body["features"] if f["geometry"]["type"] == "Point"]), 2)
        self.assertEqual(len([f for f in body["features"] if f["geometry"]["type"] == "Polygon"]), 1)

    def test_no_single_event_can_hold_a_request_open_indefinitely(self):
        self.assertLessEqual(views.GDACS_GEOMETRY_TIMEOUT, 30)
        self.assertLessEqual(views.GDACS_GEOMETRY_BUDGET, 60)
        self.assertGreater(views.GDACS_GEOMETRY_BUDGET, views.GDACS_GEOMETRY_TIMEOUT)


class TheMarkersTheFeedPointsAt(_GdacsTestCase):
    """Every event in the feed points its marker at GDACS's own image host, and
    that host rejects the request outright - 200 with a 244-byte "Request
    Rejected" page from a firewall rather than an image, which the browser
    reports as ERR_TOO_MANY_REDIRECTS. It refused a browser user agent, a
    referer, a bare request and curl alike, so the images can be neither
    hotlinked nor proxied, and NCOP serves its own."""

    def _one(self, icon):
        def fake(url, **kw):
            if "geteventlist" in url:
                event = _event(1)
                event["properties"]["icon"] = icon
                event["properties"]["iconoverall"] = icon
                return _resp({"type": "FeatureCollection", "features": [event]})
            return _resp({"type": "FeatureCollection", "features": []})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            body = json.loads(self.call().content)
        return body["features"][0]["properties"]

    def test_no_blocked_url_reaches_the_browser(self):
        props = self._one("https://www.gdacs.org/images/gdacs_icons/maps/Red/TC.png")
        for key in ("icon", "iconoverall"):
            self.assertNotIn("gdacs.org", props[key])
            self.assertIn("/img/gdacs/Red/TC.png", props[key])

    def test_the_level_and_hazard_survive_the_move(self):
        for level in ("Green", "Orange", "Red"):
            cache.clear()
            props = self._one(
                f"https://www.gdacs.org/images/gdacs_icons/maps/{level}/EQ.png"
            )
            self.assertTrue(props["icon"].endswith(f"/img/gdacs/{level}/EQ.png"))

    def test_the_marker_is_absolute_because_the_browser_keys_on_the_url(self):
        """The map registers each image under the URL the feature carries, and
        the loader only picks up URLs it recognises as absolute."""
        props = self._one("https://www.gdacs.org/images/gdacs_icons/maps/Red/TC.png")
        self.assertTrue(props["icon"].startswith("http"))

    def test_an_unreadable_marker_url_still_gets_a_marker(self):
        props = self._one("https://www.gdacs.org/images/something/else.png")
        self.assertTrue(props["icon"].endswith("/img/gdacs/unknown.png"))

    def test_a_feature_with_no_marker_is_not_given_one(self):
        """Inventing an icon would put a pin on the map GDACS never asked for -
        the wind bands and track lines are not events in their own right."""
        def fake(url, **kw):
            if "geteventlist" in url:
                return _resp({"type": "FeatureCollection", "features": [_event(1)]})
            return _resp({"type": "FeatureCollection", "features": [_band("Poly_Red")]})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            body = json.loads(self.call().content)

        bands = [f for f in body["features"] if f["geometry"]["type"] == "Polygon"]
        self.assertTrue(bands)
        for band in bands:
            self.assertNotIn("icon", band["properties"])

    def test_every_marker_the_feed_can_name_is_actually_on_disk(self):
        """Six hazard types, three alert levels, plus one for anything
        unreadable. A missing file is a silent blank pin on the map."""
        from django.contrib.staticfiles import finders

        from .management.commands.make_gdacs_icons import LEVELS, TYPES

        for level in LEVELS:
            for code in TYPES:
                self.assertIsNotNone(
                    finders.find(f"img/gdacs/{level}/{code}.png"),
                    f"no marker drawn for {level}/{code}",
                )
        self.assertIsNotNone(finders.find("img/gdacs/unknown.png"))

    def test_one_cached_answer_serves_every_hostname(self):
        """The marker is made absolute per request, so the stored copy stays
        host-independent - an expanded earthquake answer is 14 MB and should
        not be held once per name the site answers to."""
        def fake(url, **kw):
            if "geteventlist" in url:
                event = _event(1)
                event["properties"]["icon"] = \
                    "https://www.gdacs.org/images/gdacs_icons/maps/Red/TC.png"
                return _resp({"type": "FeatureCollection", "features": [event]})
            return _resp({"type": "FeatureCollection", "features": []})

        with mock.patch.object(views.requests, "get", side_effect=fake):
            self.call()

        stored = cache.get("gdacs:events:TC:v2")
        self.assertTrue(stored["features"][0]["properties"]["icon"].startswith("/"))


class TheSharedCachedClientAgrees(SimpleTestCase):
    def test_an_empty_body_is_not_treated_as_an_outage(self):
        """board_inbox reads GDACS through CachedJsonClient, which used to parse
        every body as JSON. A 204 would have raised, tripped the backoff, and
        made one quiet window look like a dead feed for five minutes."""
        from .cached_fetch import CachedJsonClient

        client = CachedJsonClient(name="t_gdacs_204", base_url="https://gdacs.test",
                                  ttl_seconds={"t": 60}, cache_subdir="t_gdacs_204",
                                  user_agent="NCOP test")
        with mock.patch.object(client, "session") as session:
            session.return_value.get.return_value = _resp(None, status=204, body=b"")
            self.assertEqual(client.http_get("anything"), {})
