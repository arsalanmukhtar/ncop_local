"""
Tests for the three throttle and staleness guards added on 1 January 2027.

All three came out of one morning on the live system, and all three are about the board
telling the truth while something upstream is refusing or stalling:

  * Earth Engine rate-limits the thumbnail endpoint, and the board asks ten sliders for
    frames at once. Measured before the fix: eight of ten ECMWF rows read
    "Unavailable: HTTPError: 429 Too Many Requests" together. After: ten of ten built.
  * The same is true, more cheaply, of computePixels, which every district grid comes
    through.
  * PMD's station-parameters feed stopped delivering readings on 25 December while PMD's
    own network endpoint still reported 170 of 303 stations active. NCOP was right to
    refuse to warn from week-old readings; the row just did not say which feed stalled.

No network: every fetch is replaced.
"""
import threading
import time
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase

from . import decision_board as db
from . import district_reports as dr
from . import ews_layers as L

POPUP = (Path(settings.BASE_DIR).parent / "frontend" / "src" / "modules"
         / "layer-attribute-popup.js").read_text(encoding="utf-8")


class _Resp:
    """Just enough of a requests.Response for the retry path."""

    def __init__(self, status=200, content=b"png", retry_after=None):
        self.status_code = status
        self.content = content
        self.headers = {} if retry_after is None else {"Retry-After": str(retry_after)}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTPError: {self.status_code} Client Error: Too Many Requests")


# ============================================================ frame fetches (ews_layers)

class FrameFetchIsQueuedNotRefusedTests(SimpleTestCase):
    """A throttle is something to wait out; anything else is something to report."""

    def test_a_throttle_is_retried_and_then_succeeds(self):
        seen = []
        replies = [_Resp(429), _Resp(429), _Resp(200, b"the frame")]

        def fake_get(url, timeout=None):
            seen.append(url)
            return replies[len(seen) - 1]

        with mock.patch.object(L.requests, "get", fake_get), \
             mock.patch.object(L.time, "sleep") as slept:
            got = L._fetch_frame(lambda: "u", "a test frame")
        self.assertEqual(got, b"the frame")
        self.assertEqual(len(seen), 3)
        self.assertEqual(slept.call_count, 2)

    def test_a_failure_that_is_not_a_throttle_is_not_waited_out(self):
        """A missing asset fails again in ten seconds exactly as it failed now."""
        def fake_get(url, timeout=None):
            return _Resp(404)

        with mock.patch.object(L.requests, "get", fake_get), \
             mock.patch.object(L.time, "sleep") as slept:
            with self.assertRaises(RuntimeError):
                L._fetch_frame(lambda: "u", "a test frame")
        self.assertEqual(slept.call_count, 0, "a 404 must not be retried")

    def test_it_gives_up_and_surfaces_the_throttle_itself(self):
        calls = []

        def fake_get(url, timeout=None):
            calls.append(url)
            return _Resp(429)

        with mock.patch.object(L.requests, "get", fake_get), \
             mock.patch.object(L.time, "sleep"):
            with self.assertRaises(RuntimeError) as ctx:
                L._fetch_frame(lambda: "u", "a test frame")
        self.assertEqual(len(calls), L.THUMB_TRIES)
        self.assertIn("429", str(ctx.exception),
                      "the reason must reach get(), which decides whether to serve stale frames")

    def test_the_url_is_built_inside_the_gate(self):
        """getThumbURL is itself an Earth Engine request against the same limit."""
        free = []

        def make_url():
            free.append(L._THUMB_GATE._value)
            return "u"

        with mock.patch.object(L.requests, "get", lambda url, timeout=None: _Resp(200)):
            L._fetch_frame(make_url, "a test frame")
        self.assertEqual(free, [L.THUMB_WORKERS - 1],
                         "a slot must be held while the thumbnail is being created")


class AnUnwaitableThrottleIsNotWaitedOnTests(SimpleTestCase):
    """December 2026: Retry-After: 49694 was slept on in-request and hung the whole board."""

    def test_a_long_retry_after_is_capped(self):
        self.assertEqual(L._retry_after(_Resp(429, retry_after=49694), 2.0), L.THUMB_WAIT_MAX_S)

    def test_a_short_retry_after_is_honoured(self):
        self.assertEqual(L._retry_after(_Resp(429, retry_after=3), 2.0), 3.0)

    def test_no_header_falls_back_to_our_own_backoff(self):
        self.assertEqual(L._retry_after(_Resp(429), 7.0), 7.0)

    def test_a_nonsense_header_does_not_raise(self):
        self.assertEqual(L._retry_after(_Resp(429, retry_after="soon"), 5.0), 5.0)

    def test_the_total_wait_is_bounded(self):
        """Worst case must stay well inside the 30-minute board cache."""
        wait, total = L.THUMB_WAIT_S, 0.0
        for _ in range(L.THUMB_TRIES - 1):
            total += wait
            wait = min(wait * 2, L.THUMB_WAIT_MAX_S)
        self.assertLess(total, 120, "a slider must not wait minutes before reporting")


class TheGateIsProcessWideTests(SimpleTestCase):
    """WORKERS caps ONE slider. The board asks ten at once, which is what 429'd."""

    def test_it_admits_no_more_than_THUMB_WORKERS_at_once(self):
        peak, live, lock = [0], [0], threading.Lock()

        def fake_get(url, timeout=None):
            with lock:
                live[0] += 1
                peak[0] = max(peak[0], live[0])
            time.sleep(0.02)
            with lock:
                live[0] -= 1
            return _Resp(200)

        with mock.patch.object(L.requests, "get", fake_get):
            threads = [threading.Thread(target=L._fetch_frame, args=(lambda: "u", "f"))
                       for _ in range(L.THUMB_WORKERS * 4)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertGreater(peak[0], 1, "it must still be parallel, not serialised")
        self.assertLessEqual(peak[0], L.THUMB_WORKERS)

    def test_the_cap_is_lower_than_one_slider_times_the_boards_layers(self):
        """The bug was arithmetic: 4 workers x 10 board sliders = 40 requests in flight."""
        self.assertLess(L.THUMB_WORKERS, L.WORKERS * 10)

    def test_the_gate_is_one_object_shared_by_every_slider(self):
        self.assertIsInstance(L._THUMB_GATE, type(threading.Semaphore(1)))

    def test_render_no_longer_fetches_frames_itself(self):
        src = (Path(settings.BASE_DIR) / "ncop_internal" / "ews_layers.py").read_text(encoding="utf-8")
        body = src[src.index("def render(key, out):"):]
        body = body[:body.index("\nLAYERS.update(")]
        self.assertIn("_fetch_frame(", body)
        self.assertNotIn("requests.get(", body,
                         "an ungated fetch here puts the 429 storm straight back")


# ============================================================ grid reads (district_reports)

class GridReadsAreQueuedTooTests(SimpleTestCase):
    def test_every_compute_pixels_call_goes_through_the_helper(self):
        src = (Path(settings.BASE_DIR) / "ncop_internal" / "district_reports.py").read_text(encoding="utf-8")
        code = "\n".join(ln for ln in src.splitlines()
                         if not ln.lstrip().startswith("#") and '"""' not in ln)
        self.assertEqual(code.count("ee.data.computePixels"), 1,
                         "exactly one raw call, inside _compute_pixels")

    def test_a_throttle_is_retried(self):
        tries = []

        class FakeEE:
            class data:
                @staticmethod
                def computePixels(req):
                    tries.append(req)
                    if len(tries) < 3:
                        raise RuntimeError("429 Too Many Requests")
                    return {"b0": [[1.0]]}

        with mock.patch.object(dr.time, "sleep"):
            got = dr._compute_pixels(FakeEE, {"expression": None}, "a test grid")
        self.assertEqual(len(tries), 3)
        self.assertEqual(got, {"b0": [[1.0]]})

    def test_a_bad_geometry_is_not_retried(self):
        tries = []

        class FakeEE:
            class data:
                @staticmethod
                def computePixels(req):
                    tries.append(req)
                    raise RuntimeError("Image.load: asset not found")

        with mock.patch.object(dr.time, "sleep") as slept:
            with self.assertRaises(RuntimeError):
                dr._compute_pixels(FakeEE, {}, "a test grid")
        self.assertEqual(len(tries), 1)
        self.assertEqual(slept.call_count, 0)

    def test_the_backoff_waits_outside_the_gate(self):
        """A call that is backing off must not hold a slot another key could use.

        Measured by narrowing the gate to ONE slot and trying to take it from inside the sleep:
        that succeeds only if the backing-off call has released it. Reading the semaphore's own
        counter instead would be flaky, because the gate is process-wide and any background
        board thread holding a slot would fail an absolute comparison.
        """
        free = []

        class FakeEE:
            class data:
                @staticmethod
                def computePixels(req):
                    raise RuntimeError("429 Too Many Requests")

        def probe(_s):
            got = one_slot.acquire(blocking=False)
            free.append(got)
            if got:
                one_slot.release()

        one_slot = threading.Semaphore(1)
        with mock.patch.object(dr, "_EE_PIXEL_GATE", one_slot), \
             mock.patch.object(dr.time, "sleep", probe):
            with self.assertRaises(RuntimeError):
                dr._compute_pixels(FakeEE, {}, "a test grid")
        self.assertTrue(free, "it should have waited at least once")
        self.assertTrue(all(free), "the gate was still held while sleeping")

    def test_the_throttle_test_is_the_one_the_terrain_sampler_already_used(self):
        self.assertTrue(dr._is_throttle(RuntimeError("429 Too Many Requests")))
        self.assertTrue(dr._is_throttle(RuntimeError("Too Many Requests")))
        self.assertFalse(dr._is_throttle(RuntimeError("asset not found")))


# ============================================================ the stalled PMD feed

def _glof_detail(online=0, active_now=170, as_of="2026-12-25T10:50:00+05:00", stations=251):
    """Run the board's GLOF row against a canned glof_status and return its detail text."""
    status, entries = [], []
    fake = {
        "stations": stations, "online": online, "as_of": as_of, "inactive_after_hours": 48,
        "counts": {"normal": online, "inactive": stations - online, "error": 0},
        "water_level": {"stations": 101, "reporting": 0},
        "network": ({"total": 303, "active_now": active_now, "window_minutes": 600}
                    if active_now is not None else {}),
        "alerts": [],
    }
    # Patch the real module's functions, NOT sys.modules: _glof does `from . import
    # pmd_params`, which reads the attribute off the package, so a sys.modules entry is
    # ignored and the test silently reaches the live PMD API instead.
    from . import pmd_params as pp
    with mock.patch.object(pp, "glof_status", return_value=fake), \
         mock.patch.object(pp, "_st", return_value={"data": {"something": 1}}):
        db._glof(entries, status)
    return next(r for r in status if r["id"] == "glof")


class TheRowSaysWhichFeedStalledTests(SimpleTestCase):
    """0 of 251 reporting beside 'PMD's own count: 170 active' is not a contradiction to
    leave an operator holding."""

    def test_it_names_the_stalled_feed_and_the_date(self):
        row = _glof_detail()
        self.assertIn("parameters feed", row["detail"])
        self.assertIn("2026-12-25", row["detail"])

    def test_it_says_a_flood_would_arrive_unwarned(self):
        self.assertIn("without this warning", _glof_detail()["detail"])

    def test_it_still_reports_unavailable(self):
        """The gauges genuinely cannot warn, so the state must not be softened to ok."""
        self.assertEqual(_glof_detail()["state"], "unavailable")

    def test_it_keeps_both_original_counts(self):
        d = _glof_detail()["detail"]
        self.assertIn("0 of 251 stations reporting", d)
        self.assertIn("PMD's own count: 170 of 303", d)

    def test_it_is_silent_when_the_stations_are_reporting(self):
        row = _glof_detail(online=200)
        self.assertNotIn("parameters feed", row["detail"])
        self.assertEqual(row["state"], "ok")

    def test_it_is_silent_when_pmd_reports_nothing_either(self):
        """With both feeds quiet there is no contradiction to explain."""
        self.assertNotIn("parameters feed", _glof_detail(active_now=0)["detail"])

    def test_a_missing_network_count_does_not_break_the_row(self):
        row = _glof_detail(active_now=None)
        self.assertEqual(row["state"], "unavailable")
        self.assertNotIn("parameters feed", row["detail"])

    def test_a_missing_as_of_still_produces_a_sentence(self):
        d = _glof_detail(as_of=None)["detail"]
        self.assertIn("parameters feed", d)
        self.assertNotIn("since ,", d)


# ============================================================ the popup console flood

class ThePopupAsksBeforeItThrowsTests(SimpleTestCase):
    """Mapbox GL 3.x throws 'featuresets' from inside queryRenderedFeatures while a style is
    being applied. The catch already returned [], but it sat on a 16 ms mousemove."""

    def test_the_query_is_gated_on_the_style_being_ready(self):
        self.assertIn("#isStyleReady()", POPUP)
        body = POPUP[POPUP.index("#queryFeaturesAtPoint(point"):]
        body = body[:body.index("#isPopupEligible(")]
        guard = body.index("if (!this.#isStyleReady()) return [];")
        query = body.index("this.map.queryRenderedFeatures(")
        self.assertLess(guard, query, "the guard must come before the query, not after it")

    def test_readiness_checks_the_layers_array_too(self):
        """isStyleLoaded() can be true for a moment while getStyle() is still bare."""
        helper = POPUP[POPUP.index("#isStyleReady() {"):]
        helper = helper[:helper.index("#queryFeaturesAtPoint(point")]
        self.assertIn("isStyleLoaded()", helper)
        self.assertIn("Array.isArray(style.layers)", helper)

    def test_the_warning_cannot_repeat_on_every_mousemove(self):
        self.assertIn("let QUERY_WARNED = false;", POPUP)
        flood = POPUP.index("Popup feature query skipped")
        before = POPUP[:flood]
        self.assertIn("if (!QUERY_WARNED) {", before[before.rindex("catch (err) {"):],
                      "the warning must be behind the once-only flag")

    def test_a_new_style_may_warn_again(self):
        """Warning once per page would hide a genuinely new fault after a basemap switch."""
        hook = POPUP[POPUP.index('m.on("style.load"'):]
        self.assertIn("QUERY_WARNED = false;", hook[:400])

    def test_it_still_returns_an_empty_list_rather_than_throwing(self):
        """The behaviour must be unchanged: no features, no exception reaching the caller."""
        body = POPUP[POPUP.index("#queryFeaturesAtPoint(point"):]
        body = body[:body.index("#isPopupEligible(")]
        self.assertIn("return []; // return empty so popup stops silently", body)
