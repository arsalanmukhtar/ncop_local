"""The five PMD sidebar feeds the Decision Board had not been reading.

These tests are about ACCURACY rather than plumbing, because every fault found while
building this lane was a truthfulness fault, not a crash:

  * the ECMWF city forecast is the same model and the same run as the board's district
    reports, so a level from it would be the board agreeing with itself;
  * a measured visibility under 100 m was being annotated with the model's "46% humidity",
    which reads as though the measurement were wrong;
  * the board quotes fog humidity at dawn, while the city note was quoting whichever
    12-hour step happened to be more humid - often the afternoon;
  * "corrected to the city's height" was being printed next to rainfall and gusts, though
    the correction is a temperature correction;
  * two different days (20.7 °C and 20.6 °C) both printed as "21", which reads as a bug;
  * the NWFC feed is a strict subset of the station lane while PMD's own site is blocked,
    so letting it raise levels would count the same observations twice.

Each of those is pinned below. Nothing here touches the network.
"""
import ast
import os
import json

from django.test import SimpleTestCase

from . import board_pmd_layers as pl

HERE = os.path.dirname(os.path.abspath(__file__))


def _locate(lon, lat):
    """District 1 for the test city, district 2 for a second point, None off-grid."""
    if (lon, lat) == (73.0, 33.6):
        return 1
    if (lon, lat) == (74.3, 31.5):
        return 2
    return None


def _step(ft, **kw):
    s = {"ft": ft, "tem": 10.0, "tmax": 10.0, "tmin": 5.0, "rhu": 50.0, "wspd": 1.0,
         "wdir": "N", "wdesc": "calm", "gust": 1.0, "pre": 0.0, "pre24": 0.0,
         "prs": 1000.0, "vis": None, "tcc": None, "wx": "Dry"}
    s.update(kw)
    return s


def _city_fc(steps, name="Testabad", lon=73.0, lat=33.6, elev=500, model_elev=500, run="2026-12-08T12:00:00+00:00"):
    return {"type": "FeatureCollection", "run": run, "features": [{
        "type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {"name": name, "elevation_m": elev, "model_elevation_m": model_elev,
                       "fc": json.dumps(steps)}}]}


def _fetcher(**by_key):
    def fetch(which):
        if which not in by_key:
            raise AssertionError(f"unexpected fetch({which!r})")
        v = by_key[which]
        if isinstance(v, Exception):
            raise v
        return v
    return fetch


def _today():
    from datetime import datetime
    return datetime.now(pl.PKT).date()


def _ft(day, hhmm):
    from datetime import timedelta
    return f"{_today() + timedelta(days=day):%Y-%m-%d} {hhmm}"


def _e(h, lvl=2, day=0, src="ECMWF IFS", **kw):
    d = {"h": h, "lvl": lvl, "day": day, "v": f"seed {h}", "src": src, "conf": 1.0, "people": None}
    d.update(kw)
    return d


# =========================================================================== shape
class Declared(SimpleTestCase):
    """The ids are declared, because decision_board.HAZARD_SOURCES names them."""

    def _row_ids(self):
        src = open(os.path.join(HERE, "board_pmd_layers.py"), encoding="utf-8").read()
        ids = set()
        for node in ast.walk(ast.parse(src)):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "_row" and node.args
                    and isinstance(node.args[0], ast.Constant)):
                ids.add(node.args[0].value)
        return ids

    def test_source_ids_lists_exactly_the_rows_the_module_emits(self):
        self.assertEqual(self._row_ids(), set(pl.SOURCE_IDS),
                         "SOURCE_IDS and the rows actually emitted have drifted apart; "
                         "decision_board.HAZARD_SOURCES names these ids, so a stale list "
                         "would disable a hazard chip for ever or claim a source that never reports")

    def test_it_reaches_no_network_and_no_earth_engine_of_its_own(self):
        src = open(os.path.join(HERE, "board_pmd_layers.py"), encoding="utf-8").read()
        bad = []
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                bad += [a.name for a in node.names if a.name.split(".")[0] in ("requests", "ee", "urllib")]
            elif isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] in ("requests", "ee", "urllib"):
                bad.append(node.module)
        self.assertEqual(bad, [], f"this module must be handed its data, not fetch it: {bad}")


# ====================================================================== city feed
class CityForecast(SimpleTestCase):

    def test_it_never_raises_a_level(self):
        """Same ECMWF run as the district reports: a level here is the board agreeing with itself.

        Seeded with entries it WILL annotate and with weather extreme enough to deserve a
        Severe of its own, so the count is a real check and not a vacuous one - an earlier
        version of this test passed an empty list and so proved nothing.
        """
        seeded = [(1, _e(h)) for h in ("heat", "cold", "rain", "wind", "fog")]
        entries, status = list(seeded), []
        pl.cities(entries, status, _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"), tmax=48.0, tmin=-20.0,
                                                pre=200.0, gust=40.0),
                                          _step(_ft(0, "20:00"), rhu=100.0)])))
        self.assertEqual(len(entries), len(seeded),
                         "the city forecast must add no entry of its own, however extreme the "
                         "reading: it is the same ECMWF run the board has already banded")
        self.assertEqual([e for _, e in entries], [e for _, e in seeded],
                         "the entries must be the very same objects, annotated in place")
        self.assertTrue(any("ECMWF puts" in (e.get("note") or "") for _, e in entries),
                        "if nothing was annotated the count above proves nothing")
        self.assertEqual(status[-1]["id"], "city_forecast")

    def test_it_annotates_a_forecast_but_never_a_measurement(self):
        obs = _e("fog", src="PMD station (observed)")
        meas = _e("rain", src="PMD NWFC station (measured)")
        fore = _e("rain", src="ECMWF IFS")
        entries = [(1, obs), (1, meas), (1, fore)]
        pl.cities(entries, [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"), pre=12.0), _step(_ft(0, "20:00"), rhu=95.0)])))
        self.assertIsNone(obs.get("note"), "a measured reading must not be second-guessed by a model")
        self.assertIsNone(meas.get("note"), "'measured' marks an observation just as 'observed' does")
        self.assertIn("ECMWF puts", fore["note"] or "")

    def test_fog_humidity_comes_from_the_step_that_covers_dawn(self):
        # 08:00 is the following daytime; 20:00 runs 20:00 -> 08:00 and so covers dawn.
        fog = _e("fog")
        pl.cities([(1, fog)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"), rhu=20.0),
                                          _step(_ft(0, "20:00"), rhu=93.0)])))
        self.assertIn("93 % humidity", fog["note"])
        self.assertIn("overnight into dawn", fog["note"])
        self.assertNotIn("20 %", fog["note"],
                         "the daytime step must not be quoted against a dawn reading")

    def test_fog_is_not_annotated_when_only_the_daytime_step_exists(self):
        fog = _e("fog")
        pl.cities([(1, fog)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"), rhu=99.0)])))
        self.assertIsNone(fog.get("note"),
                          "with no overnight step there is no dawn humidity to quote")

    def test_the_height_correction_is_claimed_only_for_temperature(self):
        cold, rain, wind = _e("cold"), _e("rain"), _e("wind")
        pl.cities([(1, cold), (1, rain), (1, wind)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"), tmin=1.0, pre=30.0, gust=20.0)])))
        self.assertIn("corrected to the city's height", cold["note"])
        for e, what in ((rain, "rain"), (wind, "wind")):
            self.assertNotIn("corrected to the city's height", e["note"],
                             f"the 6.5 °C/km correction says nothing about {what}")

    def test_a_city_below_the_model_ground_means_the_grid_reads_too_cold(self):
        cold = _e("cold")
        # Skardu, measured: city 2235 m, model 4664 m -> 2429 m below -> grid ~15.8 °C too cold.
        pl.cities([(1, cold)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"))], name="Skardu",
                                         elev=2235, model_elev=4664)))
        self.assertIn("2429 m below", cold["note"])
        self.assertIn("15.8 °C too cold", cold["note"])

    def test_a_city_above_the_model_ground_means_the_grid_reads_too_warm(self):
        cold = _e("cold")
        pl.cities([(1, cold)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"))], elev=1500, model_elev=500)))
        self.assertIn("1000 m above", cold["note"])
        self.assertIn("too warm", cold["note"])

    def test_a_small_height_difference_is_not_mentioned(self):
        cold = _e("cold")
        pl.cities([(1, cold)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"))], elev=534, model_elev=479)))
        self.assertNotIn("the model's ground", cold["note"],
                         f"55 m is worth 0.4 °C and is noise, not news: {cold['note']}")

    def test_temperature_keeps_a_decimal_so_two_days_do_not_both_read_21(self):
        d0, d2 = _e("heat", day=0), _e("heat", day=2)
        pl.cities([(1, d0), (1, d2)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"), tmax=20.7),
                                          _step(_ft(2, "08:00"), tmax=20.6)])))
        self.assertIn("20.7 °C", d0["note"])
        self.assertIn("20.6 °C", d2["note"])

    def test_rain_and_gust_are_whole_numbers_and_gust_is_in_kmh(self):
        rain, wind = _e("rain"), _e("wind")
        pl.cities([(1, rain), (1, wind)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(0, "08:00"), pre=14.2, gust=10.0)])))
        self.assertIn("14 mm", rain["note"])
        self.assertIn("36 km/h", wind["note"], "gust arrives in m/s and must be shown in km/h")

    def test_it_picks_the_worst_step_of_the_right_day(self):
        hot, cold = _e("heat", day=1), _e("cold", day=1)
        steps = [_step(_ft(0, "08:00"), tmax=40.0, tmin=-9.0),       # wrong day, must be ignored
                 _step(_ft(1, "08:00"), tmax=21.0, tmin=8.0),
                 _step(_ft(1, "20:00"), tmax=16.0, tmin=3.0)]
        pl.cities([(1, hot), (1, cold)], [], _locate, _fetcher(city=_city_fc(steps)))
        self.assertIn("21.0 °C", hot["note"])      # highest max of day 1
        self.assertIn("3.0 °C", cold["note"])      # lowest min of day 1

    def test_running_it_twice_says_nothing_twice(self):
        rain = _e("rain")
        fc = _city_fc([_step(_ft(0, "08:00"), pre=12.0)])
        for _ in range(2):
            pl.cities([(1, rain)], [], _locate, _fetcher(city=fc))
        self.assertEqual(rain["note"].count("ECMWF puts"), 1)

    def test_past_days_are_ignored(self):
        old = _e("heat", day=0)
        pl.cities([(1, old)], [], _locate,
                  _fetcher(city=_city_fc([_step(_ft(-1, "08:00"), tmax=45.0)])))
        self.assertIsNone(old.get("note"), "yesterday's step must not be quoted for today")

    def test_a_dead_feed_is_reported_not_raised(self):
        status = []
        pl.cities([], status, _locate, _fetcher(city=RuntimeError("boom")))
        self.assertEqual(status[-1]["state"], "unavailable")
        self.assertIn("boom", status[-1]["detail"])


# ======================================================================= heat watch
class HeatWatch(SimpleTestCase):

    def _fc(self, tier, temp=42.0, name="Testabad", lon=73.0, lat=33.6):
        return {"type": "FeatureCollection", "features": [{
            "type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {"name": name, "alert_level": tier, "temperature": temp,
                           "apparent_temperature": temp + 2, "temp_max": temp + 1,
                           "updated": "2026-12-09T10:30"}}]}

    def test_all_normal_raises_nothing_and_says_so(self):
        entries, status = [], []
        pl.heat_watch(entries, status, _locate, _fetcher(heatwave=self._fc("Normal", 18.0)))
        self.assertEqual(entries, [])
        self.assertEqual(status[-1]["state"], "ok")
        self.assertIn("no heat level from this source", status[-1]["detail"])

    def test_on_its_own_it_is_held_to_advisory(self):
        for tier in ("Severe", "Extreme"):
            entries = []
            pl.heat_watch(entries, [], _locate, _fetcher(heatwave=self._fc(tier, 50.0)))
            self.assertEqual(len(entries), 1, tier)
            self.assertEqual(entries[0][1]["lvl"], pl.HEAT_ALONE_MAX,
                             f"{tier} must still be capped: it is one model's current value, "
                             f"not a station reading")
            self.assertIn("held at Advisory", entries[0][1]["note"])

    def test_the_lower_tiers_are_passed_through_uncapped(self):
        for tier, want in (("Elevated", 1), ("High", 2)):
            entries = []
            pl.heat_watch(entries, [], _locate, _fetcher(heatwave=self._fc(tier, 38.0)))
            self.assertEqual(entries[0][1]["lvl"], want, tier)
            self.assertIsNone(entries[0][1]["note"], "nothing was capped, so say nothing about capping")

    def test_it_names_the_city_the_temperature_and_the_tier_threshold(self):
        entries = []
        pl.heat_watch(entries, [], _locate, _fetcher(heatwave=self._fc("High", 41.0)))
        v = entries[0][1]["v"]
        for bit in ("41 °C", "Testabad", "high", "40 °C"):
            self.assertIn(bit, v, v)

    def test_a_city_outside_every_district_is_dropped_not_guessed(self):
        entries = []
        pl.heat_watch(entries, [], _locate, _fetcher(heatwave=self._fc("Severe", 46.0, lon=0.0, lat=0.0)))
        self.assertEqual(entries, [])

    def test_an_unknown_tier_raises_nothing(self):
        entries = []
        pl.heat_watch(entries, [], _locate, _fetcher(heatwave=self._fc("Catastrophic", 60.0)))
        self.assertEqual(entries, [], "an unrecognised tier must not be mapped by guesswork")


# ======================================================================== lightning
class Lightning(SimpleTestCase):

    def _fc(self, n, lon=73.0, lat=33.6):
        return {"type": "FeatureCollection", "window_hours": 1, "features": [
            {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
             "properties": {}} for _ in range(n)]}

    def test_no_strikes_is_the_normal_answer_not_a_failure(self):
        entries, status = [], []
        pl.lightning(entries, status, [], _locate, _fetcher(lightning=self._fc(0)))
        self.assertEqual(entries, [])
        self.assertEqual(status[-1]["state"], "ok",
                         "an empty sky is the true answer for most hours and must not read as broken")

    def test_a_few_strikes_give_advisory_and_many_give_warning(self):
        for n, want in ((1, 2), (9, 2), (10, 3), (50, 3)):
            entries = []
            pl.lightning(entries, [], [], _locate, _fetcher(lightning=self._fc(n)))
            self.assertEqual(entries[0][1]["lvl"], want, f"{n} strikes")

    def test_it_is_never_severe_because_the_storm_lane_never_is(self):
        entries = []
        pl.lightning(entries, [], [], _locate, _fetcher(lightning=self._fc(500)))
        self.assertLess(entries[0][1]["lvl"], 4)

    def test_it_says_observed_so_it_is_not_mistaken_for_a_forecast(self):
        entries, inbox = [], []
        pl.lightning(entries, [], inbox, _locate, _fetcher(lightning=self._fc(3)))
        e = entries[0][1]
        self.assertEqual(e["h"], "storm")
        self.assertIn("observed, not forecast", e["v"])
        self.assertTrue(inbox, "strikes overhead belong in the inbox")

    def test_strikes_outside_every_district_are_dropped(self):
        entries, status = [], []
        pl.lightning(entries, status, [], _locate, _fetcher(lightning=self._fc(4, lon=0.0, lat=0.0)))
        self.assertEqual(entries, [])


# ========================================================================== monsoon
class Monsoon(SimpleTestCase):

    def _provinces(self, name):
        return [7, 8] if str(name).strip().lower() == "punjab" else []

    def _fc(self, **props):
        p = {"province": "Punjab", "level": "orange", "rainfall_24h": 85.0, "forecast": "more rain tonight"}
        p.update(props)
        return {"type": "FeatureCollection", "features": [
            {"type": "Feature", "geometry": None, "properties": p}]}

    def test_an_empty_list_is_not_called_all_clear(self):
        entries, status = [], []
        pl.monsoon(entries, status, [], _locate, self._provinces,
                   _fetcher(monsoon={"type": "FeatureCollection", "features": []}))
        self.assertEqual(entries, [])
        self.assertEqual(status[-1]["state"], "check")
        for bit in ("Out of the monsoon months", "GCOP", "check PMD directly"):
            self.assertIn(bit, status[-1]["detail"])

    def test_a_province_warning_reaches_every_district_of_that_province(self):
        entries, status, inbox = [], [], []
        pl.monsoon(entries, status, inbox, _locate, self._provinces, _fetcher(monsoon=self._fc()))
        self.assertEqual(sorted(i for i, _ in entries), [7, 8])
        e = entries[0][1]
        self.assertEqual((e["h"], e["lvl"]), ("rain", 3))
        self.assertIn("85 mm in 24 h", e["v"])
        self.assertIn("more rain tonight", e["v"])
        self.assertTrue(inbox)

    def test_an_unrecognised_level_is_left_out_and_counted(self):
        entries, status = [], []
        pl.monsoon(entries, status, [], _locate, self._provinces,
                   _fetcher(monsoon=self._fc(level="puce")))
        self.assertEqual(entries, [], "a level this board cannot map must not be guessed")
        self.assertIn("does not recognise", status[-1]["detail"])

    def test_an_unknown_province_adds_nothing(self):
        entries = []
        pl.monsoon(entries, [], [], _locate, self._provinces, _fetcher(monsoon=self._fc(province="Atlantis")))
        self.assertEqual(entries, [])


# ============================================================================= nwfc
class Nwfc(SimpleTestCase):

    def _fc(self, fallback, rain=60.0, lon=73.0, lat=33.6):
        return {"type": "FeatureCollection", "fallback": fallback, "fetched_at": "2026-12-09T05:31:57+00:00",
                "features": [{"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
                              "properties": {"name": "TESTABAD", "rain_24h": rain}}]}

    def test_the_fallback_raises_nothing_because_it_duplicates_the_station_lane(self):
        entries, status = [], []
        pl.nwfc(entries, status, _locate, _fetcher(nwfc=self._fc(True)), {(73.0, 33.6)})
        self.assertEqual(entries, [], "counting NCOP's own SYNOP/METAR twice would inflate confidence")
        self.assertEqual(status[-1]["state"], "check")
        self.assertIn("same readings the station row above", status[-1]["detail"])

    def test_without_a_dedupe_set_it_adds_nothing_rather_than_guess(self):
        entries, status = [], []
        pl.nwfc(entries, status, _locate, _fetcher(nwfc=self._fc(False)), set())
        self.assertEqual(entries, [],
                         "an empty set means 'we could not find out', not 'nothing overlaps'")
        self.assertEqual(status[-1]["state"], "check")

    def test_pmds_own_feed_adds_only_stations_the_board_does_not_have(self):
        entries, status = [], []
        pl.nwfc(entries, status, _locate, _fetcher(nwfc=self._fc(False)), {(74.3, 31.5)})
        self.assertEqual(len(entries), 1)
        e = entries[0][1]
        self.assertEqual((e["h"], e["day"]), ("rain", 0))
        self.assertIn("measured", e["v"])
        self.assertIn("1 district rain reading(s) added", status[-1]["detail"])
        self.assertEqual(status[-1]["state"], "ok")

    def test_a_station_the_board_already_counts_is_skipped(self):
        entries, status = [], []
        pl.nwfc(entries, status, _locate, _fetcher(nwfc=self._fc(False)), {(73.0, 33.6)})
        self.assertEqual(entries, [])
        self.assertIn("1 station(s) skipped as already counted", status[-1]["detail"])

    def test_no_rain_reading_means_no_entry(self):
        entries = []
        pl.nwfc(entries, [], _locate, _fetcher(nwfc=self._fc(False, rain=None)), {(74.3, 31.5)})
        self.assertEqual(entries, [])
