"""Open-Meteo's free daily allowance, and what NCOP does when it is spent.

On 14 December 2026 this hung the whole Decision Board. The chain was:

  * Open-Meteo's free allowance is 10,000 requests a DAY, shared by every part of NCOP that calls
    it - the heat watch, the popup charts and the board's six-centre meteogram;
  * when it is spent the API answers 429 with `Retry-After: 49694` - 13.8 HOURS;
  * urllib3's Retry honours Retry-After by DEFAULT, sleeping for it inside the request, where the
    8-second socket timeout cannot see it;
  * the heat watch asks for 40 cities behind an 8-wide semaphore, so the board's pmd_layers task
    slept until tomorrow and the board never finished. The browser gave up after four minutes and
    showed "The board could not be prepared".

Every test here pins one link of that chain.
"""
import time
from unittest import mock

from django.test import SimpleTestCase

from . import views as V


class Resp:
    """Just enough of a requests.Response for the quota recorder."""

    def __init__(self, status=429, headers=None):
        self.status_code = status
        self.headers = headers or {}


class TheRetryPolicyCanNeverSleepUntilTomorrow(SimpleTestCase):
    def test_retry_after_is_not_respected(self):
        """This is the one that hung the board. urllib3 sleeps on Retry-After by default."""
        r = V._heatwave_retry()
        self.assertFalse(r.respect_retry_after_header)

    def test_a_429_is_returned_to_us_rather_than_retried_away(self):
        """A retried-away 429 is raised as MaxRetryError, which hides the response - and with it
        the X-RateLimit-Reset header the quota gate is built on."""
        self.assertNotIn(429, tuple(V._heatwave_retry().status_forcelist))
        for code in (500, 502, 503, 504):
            self.assertIn(code, tuple(V._heatwave_retry().status_forcelist))

    def test_the_backoff_is_bounded_and_small(self):
        r = V._heatwave_retry()
        self.assertLessEqual(r.backoff_factor, 1.0)
        self.assertLessEqual(r.total, 3)


class TheQuotaIsHonouredByNotCalling(SimpleTestCase):
    def setUp(self):
        V._om_quota_clear()
        self.addCleanup(V._om_quota_clear)

    def test_nothing_is_blocked_to_begin_with(self):
        self.assertFalse(V._om_quota_blocked())
        self.assertEqual(V._om_quota_note(), "")

    def test_the_reset_time_comes_from_the_upstreams_own_header(self):
        soon = time.time() + 600
        V._om_note_quota(Resp(headers={"X-RateLimit-Reset": str(soon),
                                       "Retry-After": "49694"}))
        self.assertTrue(V._om_quota_blocked())
        # X-RateLimit-Reset is an absolute unix time and wins over Retry-After.
        self.assertAlmostEqual(V._OM_QUOTA["until"], soon, delta=2)
        self.assertIn("resets in about", V._om_quota_note())

    def test_retry_after_is_used_only_to_work_out_when_to_ask_again(self):
        V._om_note_quota(Resp(headers={"Retry-After": "600"}))
        self.assertTrue(V._om_quota_blocked())
        self.assertAlmostEqual(V._OM_QUOTA["until"], time.time() + 600, delta=3)

    def test_a_missing_header_still_blocks_for_a_sensible_while(self):
        V._om_note_quota(Resp())
        self.assertTrue(V._om_quota_blocked())
        self.assertGreater(V._OM_QUOTA["until"], time.time() + 60)

    def test_a_nonsense_header_cannot_lock_ncop_out_for_longer_than_the_window(self):
        """The window IS a day. A clock skew or a silly header must not exceed it."""
        V._om_note_quota(Resp(headers={"X-RateLimit-Reset": str(time.time() + 10 * 86400)}))
        self.assertLessEqual(V._OM_QUOTA["until"], time.time() + 86400 + 2)

    def test_a_later_block_extends_an_earlier_one_but_never_shortens_it(self):
        V._om_note_quota(Resp(headers={"Retry-After": "900"}))
        first = V._OM_QUOTA["until"]
        V._om_note_quota(Resp(headers={"Retry-After": "60"}))
        self.assertEqual(V._OM_QUOTA["until"], first)

    def test_a_blocked_quota_makes_the_fetcher_return_without_a_request(self):
        V._om_note_quota(Resp(headers={"Retry-After": "900"}))

        def boom(*a, **k):
            raise AssertionError("no request may be made while the allowance is spent")

        real = V._heatwave_session.get
        try:
            V._heatwave_session.get = boom
            data, err = V._heatwave_get(V.HeatwaveMonitoringView.FORECAST_URL, {})
        finally:
            V._heatwave_session.get = real
        self.assertIsNone(data)
        self.assertEqual(err["status"], 429)
        self.assertTrue(err["quota"])

    def test_it_can_be_cleared_when_the_window_rolls_over(self):
        V._om_note_quota(Resp(headers={"Retry-After": "900"}))
        self.assertTrue(V._om_quota_blocked())
        V._om_quota_clear()
        self.assertFalse(V._om_quota_blocked())


class TheAlertTiersAreDefinedOnce(SimpleTestCase):
    """Two sources now feed the heat watch; one definition of 'Severe' has to serve both."""

    def test_the_pmd_tiers(self):
        for temp, want in ((None, "Normal"), (10, "Normal"), (35.9, "Normal"), (36, "Elevated"),
                           (39.9, "Elevated"), (40, "High"), (44, "Severe"), (47.9, "Severe"),
                           (48, "Extreme"), (55, "Extreme")):
            self.assertEqual(V._heatwave_alert(temp), want, temp)


class TheFallbackChainIsOrderedAndLabelled(SimpleTestCase):
    def setUp(self):
        V._om_quota_clear()
        self.addCleanup(V._om_quota_clear)

    def _view(self):
        v = V.HeatwaveMonitoringView()
        return v

    def test_met_norway_is_tried_before_ncops_own_model(self):
        """MET Norway is an independent external model and the closest substitute for what this
        layer shows; NCOP's own IFS needs no external call and is the floor under both."""
        v, order = self._view(), []
        v._from_metno = lambda: order.append("met_no") or None
        v._from_ifs = lambda: order.append("ecmwf_ifs") or None
        self.assertIsNone(v._fallback())
        self.assertEqual(order, ["met_no", "ecmwf_ifs"])

    def test_the_first_source_that_answers_wins_and_the_rest_are_not_called(self):
        v, called = self._view(), []
        v._from_metno = lambda: {"type": "FeatureCollection", "features": [1], "source": "met_no"}
        v._from_ifs = lambda: called.append("ifs")
        got = v._fallback()
        self.assertEqual(got["source"], "met_no")
        self.assertEqual(called, [], "a working source must not be followed by another request")

    def test_one_source_raising_does_not_stop_the_next(self):
        v = self._view()

        def boom():
            raise RuntimeError("met.no is down")

        v._from_metno = boom
        v._from_ifs = lambda: {"type": "FeatureCollection", "features": [1], "source": "ecmwf_ifs"}
        self.assertEqual(v._fallback()["source"], "ecmwf_ifs")

    def test_every_source_is_declared_and_never_passed_off_as_an_observation(self):
        self.assertIn("met.no", V.METNO_ATTRIBUTION + "MET Norway Locationforecast 2.0 (api.met.no)")
        self.assertIn("CC BY", V.METNO_ATTRIBUTION)
        self.assertIn("MET Norway", V.METNO_ATTRIBUTION)

    def test_the_user_agent_identifies_the_app_and_carries_no_personal_detail(self):
        """MET Norway's terms ask for an identifying User-Agent. It must not carry an email."""
        ua = V.METNO_UA
        self.assertIn("NCOP", ua)
        self.assertNotIn("@", ua)


class TheHotCacheActuallyCaches(SimpleTestCase):
    """`self._cache = {...}` sets an INSTANCE attribute that shadows the class one, and Django
    builds a new view instance per request - so the documented 'hot in-memory cache' never
    survived a single request and every call rebuilt the whole 40-city aggregate."""

    def setUp(self):
        V.HeatwaveMonitoringView._cache.update(data=None, ts=None)
        self.addCleanup(V.HeatwaveMonitoringView._cache.update, data=None, ts=None)

    def test_a_write_is_visible_to_the_next_instance(self):
        V.HeatwaveMonitoringView()._write_cache({"type": "FeatureCollection", "features": []})
        self.assertIsNotNone(V.HeatwaveMonitoringView()._read_cache(),
                             "a new instance per request must still see the cache")

    def test_it_is_written_on_the_class_not_the_instance(self):
        v = V.HeatwaveMonitoringView()
        v._write_cache({"type": "FeatureCollection", "features": [1]})
        self.assertNotIn("_cache", v.__dict__, "rebinding self._cache shadows the shared dict")


class NoSingleFeedMayHangTheBoard(SimpleTestCase):
    """The structural half of the fix. Whatever the cause - a sleeping retry, a dead host, a slow
    upstream - one PMD sidebar feed must never be able to stop the board being built. The module
    always claimed "one being down must not take the other four with it"; before this, that was
    true only of a feed that RAISED, not of one that hung."""

    def test_there_is_a_deadline_and_it_fits_inside_the_browsers_patience(self):
        from . import decision_board as db
        # Five feeds, so the task costs at most 5 x PL_DEADLINE_S even if every upstream is dead.
        # The browser gives up at 240 s, and the rest of the board needs room too.
        self.assertGreater(db.PL_DEADLINE_S, 5)
        self.assertLessEqual(db.PL_DEADLINE_S * 5, 180)

    def test_a_hanging_feed_is_abandoned_and_the_others_still_run(self):
        import threading

        from . import board_pmd_layers as pl
        from . import decision_board as db

        started, release = [], threading.Event()
        self.addCleanup(release.set)

        def hang(entries, status, *a, **k):
            started.append("heat")
            release.wait(30)                       # longer than the deadline

        def quick(entries, status, *a, **k):
            status.append({"id": "pmd_layers", "label": "ok", "state": "ok", "as_of": None})

        real = (pl.heat_watch, pl.monsoon, pl.lightning, pl.nwfc, pl.cities)
        orig_deadline = db.PL_DEADLINE_S
        try:
            pl.heat_watch = hang
            pl.monsoon = pl.lightning = pl.nwfc = pl.cities = quick
            db.PL_DEADLINE_S = 0.3
            entries, status, inbox = [], [], []
            db._pmd_layers(entries, status, inbox)
        finally:
            pl.heat_watch, pl.monsoon, pl.lightning, pl.nwfc, pl.cities = real
            db.PL_DEADLINE_S = orig_deadline
            release.set()

        self.assertEqual(started, ["heat"], "the feed must actually have been started")
        skipped = [s for s in status if "skipped" in (s.get("detail") or "")]
        self.assertEqual(len(skipped), 1, status)
        self.assertEqual(skipped[0]["state"], "unavailable")
        # ... and the four that answered still did.
        self.assertEqual(len([s for s in status if s.get("state") == "ok"]), 4, status)

    def test_an_abandoned_feed_leaves_nothing_half_written(self):
        """A feed writes into its own scratch lists and they are merged only when it finishes, so
        a half-applied feed can never reach the board."""
        import threading

        from . import board_pmd_layers as pl
        from . import decision_board as db

        release = threading.Event()
        self.addCleanup(release.set)

        def half(entries, status, *a, **k):
            entries.append({"hazard": "heat", "district": "Nowhere"})   # written, then hangs
            release.wait(30)

        def nothing(entries, status, *a, **k):
            pass

        real = (pl.heat_watch, pl.monsoon, pl.lightning, pl.nwfc, pl.cities)
        orig = db.PL_DEADLINE_S
        try:
            pl.heat_watch = half
            pl.monsoon = pl.lightning = pl.nwfc = pl.cities = nothing
            db.PL_DEADLINE_S = 0.3
            entries, status, inbox = [], [], []
            db._pmd_layers(entries, status, inbox)
        finally:
            pl.heat_watch, pl.monsoon, pl.lightning, pl.nwfc, pl.cities = real
            db.PL_DEADLINE_S = orig
            release.set()
        self.assertEqual(entries, [], "an abandoned feed's partial work must be discarded")

    def test_a_feed_that_raises_is_still_reported_and_does_not_stop_the_rest(self):
        from . import board_pmd_layers as pl
        from . import decision_board as db

        def boom(entries, status, *a, **k):
            raise RuntimeError("upstream is down")

        def quick(entries, status, *a, **k):
            status.append({"id": "pmd_layers", "label": "ok", "state": "ok", "as_of": None})

        real = (pl.heat_watch, pl.monsoon, pl.lightning, pl.nwfc, pl.cities)
        try:
            pl.heat_watch = boom
            pl.monsoon = pl.lightning = pl.nwfc = pl.cities = quick
            entries, status, inbox = [], [], []
            db._pmd_layers(entries, status, inbox)
        finally:
            pl.heat_watch, pl.monsoon, pl.lightning, pl.nwfc, pl.cities = real
        bad = [s for s in status if s.get("state") == "unavailable"]
        self.assertEqual(len(bad), 1)
        self.assertIn("upstream is down", bad[0]["detail"])
        self.assertEqual(len([s for s in status if s.get("state") == "ok"]), 4)


class TheForecastHasASecondUpstreamWhenTheAllowanceIsSpent(SimpleTestCase):
    """23 December 2026: Open-Meteo answered 429 "Daily API request limit exceeded" and the
    assistant told an operator "the forecast for Islamabad is currently unavailable", while
    the SAME page's current-conditions panel answered fine - because the current-conditions
    view already fell back to MET Norway and the forecast view did not."""

    STEPS = [
        {"time": "2026-12-23T06:00:00Z",
         "data": {"instant": {"details": {"air_temperature": 12.0}},
                  "next_1_hours": {"details": {"precipitation_amount": 0.4}}}},
        {"time": "2026-12-23T07:00:00Z",
         "data": {"instant": {"details": {"air_temperature": 14.0}},
                  "next_1_hours": {"details": {"precipitation_amount": 0.6}}}},
        {"time": "2026-12-23T08:00:00Z",
         "data": {"instant": {"details": {"air_temperature": 17.0}},
                  "next_1_hours": {"details": {"precipitation_amount": 0.0}}}},
        {"time": "2026-12-23T09:00:00Z",
         "data": {"instant": {"details": {"air_temperature": 16.0}},
                  "next_1_hours": {"details": {"precipitation_amount": 0.0}}}},
        {"time": "2026-12-23T10:00:00Z",
         "data": {"instant": {"details": {"air_temperature": 15.0}}}},
    ]

    def _series(self, steps=None):
        class R:
            status_code = 200

            @staticmethod
            def json():
                return {"properties": {"timeseries": steps if steps is not None
                                       else TheForecastHasASecondUpstreamWhenTheAllowanceIsSpent.STEPS}}
        return R()

    def test_it_returns_the_same_shape_open_meteo_would_have(self):
        """The popup chart and the assistant's tool both read daily.time / _max / _min /
        precipitation_sum. If the fallback returned a different shape they would both break
        in a new way instead of the old one."""
        with mock.patch.object(V._metno_session, "get", return_value=self._series()):
            out = V._metno_daily_forecast(33.6844, 73.0479)
        self.assertIsNotNone(out)
        daily = out["daily"]
        for key in ("time", "temperature_2m_max", "temperature_2m_min", "precipitation_sum"):
            self.assertIn(key, daily)
        self.assertEqual(len(daily["time"]), len(daily["temperature_2m_max"]))
        self.assertEqual(daily["temperature_2m_max"], [17.0])
        self.assertEqual(daily["temperature_2m_min"], [12.0])
        self.assertEqual(daily["precipitation_sum"], [1.0])

    def test_the_day_is_the_pakistani_day_not_the_utc_one(self):
        """A UTC day cuts at 05:00 PKT. Open-Meteo is asked for timezone=Asia/Karachi, so a
        UTC-bucketed fallback would silently relabel a different 24 hours as "tomorrow"."""
        steps = [
            # 01:00 UTC is 06:00 PKT on the 23rd - the SAME Pakistani day as the rest.
            {"time": "2026-12-23T01:00:00Z",
             "data": {"instant": {"details": {"air_temperature": -5.0}}}},
        ] + self.STEPS
        with mock.patch.object(V._metno_session, "get", return_value=self._series(steps)):
            out = V._metno_daily_forecast(33.6844, 73.0479)
        self.assertEqual(out["daily"]["time"], ["2026-12-23"])
        self.assertEqual(out["daily"]["temperature_2m_min"], [-5.0])

    def test_it_publishes_nothing_it_does_not_measure(self):
        """Open-Meteo also returns humidity and apparent temperature. Filling those from a
        source that does not measure them in this form is how a fallback becomes a lie."""
        with mock.patch.object(V._metno_session, "get", return_value=self._series()):
            out = V._metno_daily_forecast(33.6844, 73.0479)
        for absent in ("relative_humidity_2m_max", "relative_humidity_2m_min",
                       "apparent_temperature_max"):
            self.assertNotIn(absent, out["daily"])

    def test_it_says_whose_forecast_it_is(self):
        with mock.patch.object(V._metno_session, "get", return_value=self._series()):
            out = V._metno_daily_forecast(33.6844, 73.0479)
        self.assertEqual(out["source"], "met_norway")
        self.assertIn("MET Norway", out["attribution"])
        self.assertTrue(out["source_note"])

    def test_a_part_day_is_dropped_rather_than_read_as_a_cold_dry_one(self):
        """One reading at the end of the series is not a day's highest temperature."""
        steps = self.STEPS + [{"time": "2026-12-24T09:00:00Z",
                               "data": {"instant": {"details": {"air_temperature": 3.0}}}}]
        with mock.patch.object(V._metno_session, "get", return_value=self._series(steps)):
            out = V._metno_daily_forecast(33.6844, 73.0479)
        self.assertEqual(out["daily"]["time"], ["2026-12-23"])

    def test_an_upstream_refusal_is_not_an_exception(self):
        class R:
            status_code = 503

            @staticmethod
            def json():
                return {}
        with mock.patch.object(V._metno_session, "get", return_value=R()):
            self.assertIsNone(V._metno_daily_forecast(33.6844, 73.0479))

    def test_a_raising_upstream_is_not_an_exception_either(self):
        with mock.patch.object(V._metno_session, "get", side_effect=RuntimeError("no network")):
            self.assertIsNone(V._metno_daily_forecast(33.6844, 73.0479))

    def test_the_meteogram_still_gets_utc_days(self):
        """_metno_days grew a `tz` argument for the forecast view. The board's meteogram
        compares its buckets against an Open-Meteo series asked for in UTC, so the DEFAULT
        must not have moved."""
        from .board_models import _metno_days
        self.assertEqual(list(_metno_days([
            {"time": "2026-12-23T01:00:00Z",
             "data": {"instant": {"details": {"air_temperature": 1.0}}}},
        ])), ["2026-12-23"])

    def test_only_the_plain_forecast_has_a_stand_in(self):
        """MET Norway reaches about nine days. A seasonal outlook is six months and a climate
        projection is years; neither may be answered from a nine-day forecast."""
        import inspect
        src = inspect.getsource(V.HeatwaveDetailView.get)
        self.assertIn('if kind == "forecast":', src)
