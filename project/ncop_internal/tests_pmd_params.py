"""
Tests for the live PMD glacier-lake / GLOF feed (pmd_params.py) and its Decision Board lane.

Synthetic feeds, no network, except one live check at the end that skips itself when PMD's API
is not reachable from the machine running the tests.

These pin the four things that were wrong when this feed was first read, every one of which
would have put a false alert on the board:

  1. PMD stamps a reading's time in Pakistan time but suffixes it `Z`. Read as UTC, the
     48-hour Inactive rule ran on a 53-hour clock and operators saw negative ages.
  2. PMD puts alarm bands on battery voltage too, so a flat battery was announced as a
     glacial-lake flood (Arkari_WLR_1 at 11.6 V, Reshun-Booni_WP_2 at 0.0 V).
  3. PMD passes a sensor fault through as 2147483.647 - INT32_MAX in milli-units - and had
     stamped one such water level "Warning".
  4. A station silent for days must be Inactive whatever state PMD last stamped on it. The
     older GCOP relay of this same network returns every reading null while 147 of its 185
     stations still carry a stale "WARNING"; that must never become an alert.
"""
from datetime import datetime, timedelta, timezone
from unittest import mock

from django.test import Client, SimpleTestCase

from . import decision_board as db, pmd_params as pp, situation as st

PKT = timezone(timedelta(hours=5))
# The reference instant for every fixture age below. It MUST follow the real clock, not be
# pinned to a date. Most tests here pass it explicitly to pp.classify/pp.stations, so a fixed
# instant looks harmless - but the view tests go over HTTP and the view reads the real clock.
# Pinned to 4 December 2026, the "reported half an hour ago" station in ViewTests aged past the
# 48-hour inactive cut-off three days later and the suite started failing on a calendar date
# rather than on a code change.
NOW = datetime.now(timezone.utc)


def _stamp(hours_ago, now=NOW):
    """A `lastUpdate` as PMD writes it: Pakistan time with a `Z` glued on the end."""
    return (now - timedelta(hours=hours_ago)).astimezone(PKT).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _feat(sid, name, value, state_id, hours_ago, lon=74.9, lat=36.5, element="Water Level",
          unit="m", threshold=None):
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": {"stationId": sid, "stationName": name, "element": element,
                           "value": value, "unit": unit, "stateId": state_id,
                           "stateDescr": None, "lastUpdate": None if hours_ago is None else _stamp(hours_ago),
                           "fetchedAt": NOW.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                           "crossedThreshold": threshold, "ourStateId": None}}


def _seed(by_element, units=None):
    """Put feeds straight into the module cache so nothing touches the network."""
    pp._S.clear()
    # Far enough ahead that nothing is ever due for a refresh, but still a real moment:
    # datetime.fromtimestamp() is asked to render this.
    at = 2.0e9                                               # some time in 2033
    pp._STATIONS.update(busy=False, at=at)
    pp._S["elements"] = {"data": [{"name": k, "unit": (units or {}).get(k, "m"),
                                   "stationCount": len(v)} for k, v in by_element.items()],
                         "at": at, "fail_at": 0.0, "busy": False, "error": None}
    for el, feats in by_element.items():
        pp._S[f"latest:{el}"] = {"data": feats, "at": at, "fail_at": 0.0,
                                 "busy": False, "error": None}
    for el in pp.STATION_ELEMENTS:
        pp._S.setdefault(f"latest:{el}", {"data": [], "at": at, "fail_at": 0.0,
                                          "busy": False, "error": None})


class ClassifyTests(SimpleTestCase):
    """PMD's stateId -> state, exactly as PMD_PARAMETERS_API.md section 3 defines it."""

    def test_the_documented_buckets(self):
        for sid, want in [(0, "normal"), (20, "error"), (40, "warning"), (69, "warning"),
                          (70, "prealarm"), (89, "prealarm"), (90, "alarm"), (100, "alarm")]:
            self.assertEqual(pp.classify(sid, _stamp(1), NOW), want, f"stateId {sid}")

    def test_values_that_are_not_pmd_states_are_not_guessed_at(self):
        for sid in (1, 19, 21, 39, -10):
            self.assertEqual(pp.classify(sid, _stamp(1), NOW), "inactive", f"stateId {sid}")

    def test_a_missing_state_is_inactive_not_normal(self):
        # A silent station comes back value: null, stateId: null. Calling that "Normal"
        # would paint a dead sensor green.
        self.assertEqual(pp.classify(None, _stamp(1), NOW), "inactive")
        self.assertEqual(pp.classify("", _stamp(1), NOW), "inactive")

    def test_a_stale_warning_label_can_never_become_an_alert(self):
        # The exact shape of the dead GCOP relay: a WARNING label with no reading behind it.
        self.assertEqual(pp.classify(40, _stamp(49), NOW), "inactive")
        self.assertEqual(pp.classify(90, _stamp(24 * 30), NOW), "inactive")
        self.assertEqual(pp.classify(40, None, NOW), "inactive")

    def test_the_48_hour_boundary(self):
        self.assertEqual(pp.classify(0, _stamp(47.9), NOW), "normal")
        self.assertEqual(pp.classify(0, _stamp(48.1), NOW), "inactive")


class StampTests(SimpleTestCase):
    """PMD's reading times are Pakistan time wearing a `Z`. Read as UTC they run 5 h fast."""

    def test_a_z_suffix_is_read_as_pakistan_time(self):
        t = pp._parse_stamp("2026-12-04T11:00:00.000Z")
        self.assertEqual(t.utcoffset(), timedelta(hours=5))
        self.assertEqual(t.astimezone(timezone.utc).hour, 6)

    def test_a_reading_is_not_dated_in_the_future(self):
        # The bug this guards: read as UTC, a reading taken 1 h ago came out 4 h ahead of now.
        age = (NOW - pp._parse_stamp(_stamp(1))).total_seconds() / 3600
        self.assertAlmostEqual(age, 1.0, places=2)

    def test_a_real_offset_is_trusted_as_given(self):
        self.assertEqual(pp._parse_stamp("2026-12-04T11:00:00+00:00").utcoffset(), timedelta(0))

    def test_nonsense_is_rejected_rather_than_guessed(self):
        for bad in (None, "", "yesterday", "2026-13-45T99:99:99Z"):
            self.assertIsNone(pp._parse_stamp(bad), repr(bad))


class ReadingTests(SimpleTestCase):
    """A reading has to be physically possible before it is allowed to mean anything."""

    def test_the_int32_sentinel_is_a_fault_not_a_flood(self):
        val, state, fault = pp._reading("Water Level", 2147483.647, "warning")
        self.assertIsNone(val)
        self.assertEqual(state, "error")        # Error ranks below Warning, so it raises nothing
        self.assertIn("out of range", fault)

    def test_a_plausible_stage_survives(self):
        self.assertEqual(pp._reading("Water Level", 8.5, "warning"), (8.5, "warning", None))

    def test_a_slightly_negative_stage_is_a_datum_not_a_fault(self):
        # 11 of 100 gauges read between -0.92 m and 0 m on 4 Dec 2026: a transducer's zero
        # is a datum, not the river bed.
        self.assertEqual(pp._reading("Water Level", -0.92, "normal"), (-0.92, "normal", None))

    def test_an_impossible_stage_is_a_fault(self):
        self.assertEqual(pp._reading("Water Level", 900.0, "alarm")[1], "error")

    def test_a_stale_reading_stays_inactive_rather_than_becoming_a_fault(self):
        self.assertEqual(pp._reading("Water Level", 2147483.647, "inactive")[1], "inactive")

    def test_an_unscreened_element_passes_through(self):
        self.assertEqual(pp._reading("Received Signal Strength", -70.0, "normal"),
                         (-70.0, "normal", None))


class StationStateTests(SimpleTestCase):
    """The worst *gauge* element decides a station. Station health never raises an alert."""

    def test_a_flat_battery_is_not_a_glacial_lake_flood(self):
        # Arkari_WLR_1, 4 Dec 2026: PMD's own alarm band on 11.6 V made it an "Alarm"
        # station while its water level sat at 0.37 m and perfectly Normal.
        _seed({"Water Level": [_feat(1, "Arkari_WLR_1", 0.37, 0, 0.5)],
               "Battery Voltage": [_feat(1, "Arkari_WLR_1", 11.6, 90, 0.5, unit="V")]},
              {"Battery Voltage": "V"})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertEqual(p["state"], "normal")   # PMD said Alarm; the gauge says Normal
        self.assertEqual(p["battery_v"], 11.6)   # the reading is still carried

    def test_a_genuinely_flat_battery_is_flagged_but_still_raises_nothing(self):
        # Reshun-Booni_WP_2 on 4 Dec 2026: 0.0 V, which PMD stamped Alarm.
        _seed({"Water Level": [_feat(1, "Reshun-Booni_WP_2", 0.8, 0, 0.5)],
               "Battery Voltage": [_feat(1, "Reshun-Booni_WP_2", 0.0, 90, 0.5, unit="V")]},
              {"Battery Voltage": "V"})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertEqual(p["state"], "normal")
        self.assertTrue(p["battery_low"])

    def test_a_gauge_in_prealarm_does_raise(self):
        _seed({"Water Level": [_feat(2, "Khaplu_DG_1", 1.956, 80, 1.0)]})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertEqual(p["state"], "prealarm")
        self.assertEqual(p["state_from"], "Water Level")
        self.assertEqual(p["role"], "lake gauge")
        self.assertEqual(p["state_color"], "#f97316")

    def test_weather_alarm_bands_do_not_speak_for_a_lake(self):
        # PMD bands air temperature too. NCOP already carries rain and temperature from
        # ECMWF, GEFS, IMERG and its own gauges, so letting these fire here would both
        # misname the hazard and count it twice.
        _seed({"Air Temperature": [_feat(3, "Gupis_AWS_1", 28.4, 90, 0.5, unit="C")],
               "Rain Intensity": [_feat(3, "Gupis_AWS_1", 1.7, 90, 0.5, unit="mm/h")]},
              {"Air Temperature": "C", "Rain Intensity": "mm/h"})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertEqual(p["state"], "normal")
        self.assertEqual(p["role"], "weather only")

    def test_a_station_reporting_nothing_is_inactive(self):
        _seed({"Water Level": [_feat(4, "Badswat_DG_2", None, None, 96)]})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertEqual(p["state"], "inactive")
        self.assertEqual(p["connectivity"], "OFFLINE")

    def test_a_reporting_station_with_no_gauge_reading_is_not_called_offline(self):
        # Its stage sensor is silent but the station is alive: neither an alert nor "offline".
        _seed({"Water Level": [_feat(5, "Yasin_DG_1", None, None, 96)],
               "Air Temperature": [_feat(5, "Yasin_DG_1", 3.2, 0, 0.4, unit="C")]},
              {"Air Temperature": "C"})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertEqual(p["state"], "normal")
        self.assertEqual(p["connectivity"], "ONLINE")

    def test_a_faulty_gauge_is_reported_as_error_and_raises_nothing(self):
        _seed({"Water Level": [_feat(6, "Gabral_DG_1", 2147483.647, 60, 0.3)]})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertEqual(p["state"], "error")
        e = next(x for x in p["elements"] if x["name"] == "Water Level")
        self.assertEqual(e["raw_val"], 2147483.647)
        self.assertIsNone(e["val"])

    def test_ages_are_positive_and_in_hours(self):
        _seed({"Water Level": [_feat(7, "Shimshal_DG_1", 8.5, 60, 3.0)]})
        p = pp.stations(now=NOW)["features"][0]["properties"]
        self.assertAlmostEqual(p["age_h"], 3.0, places=1)
        self.assertEqual(p["obs_time"], (NOW - timedelta(hours=3)).astimezone(PKT)
                         .strftime("%Y-%m-%d %H:%M"))


class ParameterViewTests(SimpleTestCase):
    def test_silent_stations_are_kept_and_shown_grey(self):
        # PMD_PARAMETERS_API.md section 6 is explicit: do not drop them. An operator needs
        # to see which sensors are down.
        _seed({"Water Level": [_feat(1, "A_DG_1", 1.0, 0, 0.5),
                               _feat(2, "B_DG_1", None, None, None)]})
        doc = pp.parameter("Water Level", now=NOW)
        self.assertEqual(doc["count"], 2)
        self.assertEqual(doc["counts"]["inactive"], 1)
        grey = next(f for f in doc["features"] if f["properties"]["name"] == "B_DG_1")
        self.assertEqual(grey["properties"]["state_color"], "#9ca3af")

    def test_pmds_own_threshold_band_is_carried_for_the_popup(self):
        thr = {"label": "NORMAL", "operator": "<", "min": 1.6, "max": 1.3,
               "condition": "value < 1.600"}
        _seed({"Water Level": [_feat(1, "Gulkin_WLR_3", 1.1, 0, 0.5, threshold=thr)]})
        p = pp.parameter("Water Level", now=NOW)["features"][0]["properties"]
        self.assertEqual(p["crossed_threshold"]["label"], "NORMAL")
        self.assertEqual(p["crossed_threshold"]["condition"], "value < 1.600")


class GlofStatusTests(SimpleTestCase):
    def test_it_keeps_the_keys_its_readers_rely_on(self):
        _seed({"Water Level": [_feat(1, "A_DG_1", 1.0, 0, 0.5)]})
        g = pp.glof_status(now=NOW)
        for k in ("status", "stations", "online", "alerts", "offline_with_label", "in_season"):
            self.assertIn(k, g)
        self.assertEqual(g["status"], "valid")

    def test_an_empty_network_is_not_available_rather_than_calm(self):
        _seed({})
        g = pp.glof_status(now=NOW)
        self.assertEqual(g["status"], "not available")
        self.assertEqual(g["online"], 0)

    def test_only_a_gauge_element_appears_as_an_alert(self):
        _seed({"Water Level": [_feat(1, "A_DG_1", 0.4, 0, 0.5)],
               "Battery Voltage": [_feat(1, "A_DG_1", 0.0, 90, 0.5, unit="V")]},
              {"Battery Voltage": "V"})
        self.assertEqual(pp.glof_status(now=NOW)["alerts"], [])

    def test_an_alert_names_the_element_value_and_age(self):
        _seed({"Water Level": [_feat(1, "Shimshal_DG_1", 8.5, 60, 2.0)]})
        a = pp.glof_status(now=NOW)["alerts"][0]
        self.assertEqual((a["name"], a["state"], a["element"], a["value"], a["unit"]),
                         ("Shimshal_DG_1", "warning", "Water Level", 8.5, "m"))
        self.assertAlmostEqual(a["age_h"], 2.0, places=1)

    def test_glof_season_is_may_to_september(self):
        self.assertEqual(pp.GLOF_SEASON, (5, 6, 7, 8, 9))
        _seed({"Water Level": [_feat(1, "A_DG_1", 1.0, 0, 0.5)]})
        self.assertFalse(pp.glof_status(now=NOW)["in_season"])          # December
        july = datetime(2026, 7, 4, 6, 0, tzinfo=timezone.utc)
        _seed({"Water Level": [_feat(1, "A_DG_1", 1.0, 0, 0.5)]})
        with mock.patch.object(pp, "_parse_stamp", lambda s: july - timedelta(hours=1)):
            self.assertTrue(pp.glof_status(now=july)["in_season"])


class BoardLaneTests(SimpleTestCase):
    """How a gauge's state becomes a level on the board."""

    def test_the_level_mapping_matches_what_the_board_publishes(self):
        self.assertEqual(db.GLOF_LEVEL, {"warning": 2, "prealarm": 3, "alarm": 4})
        # Error and Inactive are absent on purpose: a fault and a silence raise nothing.
        for state in ("error", "inactive", "normal"):
            self.assertNotIn(state, db.GLOF_LEVEL)

    def test_the_mapping_text_quotes_the_same_numbers_as_the_code(self):
        # So the board's own explanation cannot drift away from the thresholds it uses.
        text = db.MAPPINGS["glof"]
        for bit in ("40-69", "70-89", "90+", "48 hours"):
            self.assertIn(bit, text)

    def test_glof_is_a_hazard_a_lane_and_a_loader_task(self):
        self.assertEqual(db.HAZARDS["glof"], "Glacial-lake floods")
        self.assertIn("glof", dict(db.TASKS))
        self.assertEqual(db._TASK_OF["_glof"], "glof")

    def _run(self, status_doc):
        entries, status = [], []
        with mock.patch.object(pp, "glof_status", return_value=status_doc), \
             mock.patch.object(db, "_district_of_point", return_value=7):
            db._glof(entries, status)
        return entries, status

    def test_a_prealarm_gauge_raises_a_warning_level_in_its_district(self):
        entries, status = self._run({
            "stations": 250, "online": 180, "counts": {"error": 0},
            "water_level": {"stations": 101, "reporting": 67}, "network": {},
            "alert_count": 1, "as_of": NOW.isoformat(), "inactive_after_hours": 48,
            "alerts": [{"name": "Khaplu_DG_1", "city": "Khaplu", "state": "prealarm",
                        "element": "Water Level", "value": 1.956, "unit": "m", "band": None,
                        "obs_time": "2026-12-04 11:00", "age_h": 1.0, "coords": [76.3, 35.1]}]})
        self.assertEqual(status[0]["state"], "ok")
        self.assertEqual(len(entries), 1)
        i, e = entries[0]
        self.assertEqual((i, e["h"], e["lvl"]), (7, "glof", 3))
        self.assertIn("Pre-alarm", e["v"])
        self.assertIn("Khaplu_DG_1", e["v"])
        self.assertIn("1.956 m", e["v"])
        self.assertEqual(e["conf"], 0.8)

    def test_an_old_reading_still_counts_but_with_less_confidence_and_says_its_age(self):
        entries, _ = self._run({
            "stations": 250, "online": 180, "counts": {}, "water_level": {}, "network": {},
            "alert_count": 1, "as_of": None, "inactive_after_hours": 48,
            "alerts": [{"name": "Khaplu_DG_1", "city": "Khaplu", "state": "prealarm",
                        "element": "Water Level", "value": 1.956, "unit": "m", "band": None,
                        "obs_time": "2026-12-03 00:00", "age_h": 35.9, "coords": [76.3, 35.1]}]})
        self.assertEqual(entries[0][1]["conf"], 0.6)
        self.assertIn("35.9 h old", entries[0][1]["v"])

    def test_a_silent_network_is_reported_as_unavailable_and_raises_nothing(self):
        entries, status = self._run({"stations": 0, "online": 0, "alerts": [],
                                     "why": "no station reported"})
        self.assertEqual(entries, [])
        self.assertEqual(status[0]["state"], "unavailable")
        self.assertIn("without this warning", status[0]["detail"])

    def test_a_faulty_gauge_is_counted_in_the_status_line_not_as_an_alert(self):
        entries, status = self._run({
            "stations": 250, "online": 180, "counts": {"error": 1},
            "water_level": {"stations": 101, "reporting": 67}, "network": {},
            "alert_count": 0, "alerts": [], "as_of": None, "inactive_after_hours": 48})
        self.assertEqual(entries, [])
        self.assertIn("faulty reading, which raises nothing", status[0]["detail"])

    def test_a_board_failure_in_this_lane_is_reported_not_swallowed(self):
        entries, status = [], []
        with mock.patch.object(pp, "glof_status", side_effect=RuntimeError("boom")):
            db._glof(entries, status)
        self.assertEqual(status[0]["state"], "unavailable")
        self.assertIn("boom", status[0]["detail"])


class BlindnessTests(SimpleTestCase):
    """What NCOP says about how much of the glacial-lake network is actually watching."""

    def _melt(self, glof):
        return st._melt({}, {"glof": glof}, lambda d: 0, {})

    def test_a_dead_network_is_still_announced(self):
        out = self._melt({"stations": 185, "online": 0, "water_level": {}})
        sig = [s for _, s in out if s["k"] == "glof_blind"]
        self.assertEqual(len(sig), 1)
        self.assertIn("0 of 185", sig[0]["what"])

    def test_a_mostly_silent_network_is_called_partly_blind(self):
        out = self._melt({"stations": 250, "online": 180, "inactive_after_hours": 48,
                          "water_level": {"stations": 101, "reporting": 30}})
        sig = [s for _, s in out if s["k"] == "glof_blind"]
        self.assertEqual(len(sig), 1)
        self.assertIn("30 of 101", sig[0]["what"])
        self.assertIn("not a gauge that is calm", sig[0]["why"])

    def test_a_healthy_network_says_nothing(self):
        out = self._melt({"stations": 250, "online": 180, "inactive_after_hours": 48,
                          "water_level": {"stations": 101, "reporting": 69}})
        self.assertEqual([s for _, s in out if s["k"] == "glof_blind"], [])

    def test_the_blindness_notice_does_not_depend_on_a_snow_forecast(self):
        # It used to sit after an early return, so it vanished whenever snow or
        # temperature data was missing. The docs here carry neither.
        out = self._melt({"stations": 185, "online": 0, "water_level": {}})
        self.assertTrue(any(s["k"] == "glof_blind" for _, s in out))


class PayloadGuardTests(SimpleTestCase):
    """
    The disk cache outlives the process, so a wrong payload must never reach it.

    This is not hypothetical. `tests_flood_ews` used to patch `requests.get` to hand its
    own GCOP-shaped fixture to `glof_status`; that patch also answered this module's
    background refresh, and the fixture was written into the real cache under
    media/pmd_params/, where it stood in for the whole water-level network - one station
    instead of a hundred - on every later run until the file was deleted by hand.
    """

    def test_a_payload_without_station_ids_is_refused(self):
        poison = [{"properties": {"name": "x", "city": "Hunza", "alert_label": "WARNING",
                                  "connectivity": "OFFLINE"}}]
        with self.assertRaises(ValueError):
            pp._checked_latest("Water Level", poison)

    def test_a_refused_payload_is_neither_served_nor_written_to_disk(self):
        pp._S.clear()
        poison = {"features": [{"properties": {"name": "x", "connectivity": "OFFLINE"}}]}
        with mock.patch.object(pp, "_get", return_value=poison),                 mock.patch.object(pp, "_atomic_json") as wrote:
            pp._refresh("latest:Water Level")
        st = pp._st("latest:Water Level")
        self.assertFalse(wrote.called, "a refused payload must not reach the disk cache")
        self.assertIn("stationId", st["error"])
        self.assertGreater(st["fail_at"], 0)
        pp._S.clear()

    def test_a_real_payload_is_accepted(self):
        good = [_feat(955500, "Gulkin_DG_1", 1.1, 0, 0.5)]
        self.assertEqual(pp._checked_latest("Water Level", good), good)

    def test_an_empty_network_is_allowed_through(self):
        # A parameter no station currently reports is legitimately empty (API guide §7).
        self.assertEqual(pp._checked_latest("Depth", []), [])

    def test_a_non_list_payload_is_refused(self):
        with self.assertRaises(ValueError):
            pp._checked_latest("Water Level", {"nope": 1})

    def test_the_other_two_endpoints_are_checked_too(self):
        with mock.patch.object(pp, "_get", return_value={"elements": [{"unit": "m"}]}):
            with self.assertRaises(ValueError):
                pp._fetch("elements")
        with mock.patch.object(pp, "_get", return_value={"somethingElse": 1}):
            with self.assertRaises(ValueError):
                pp._fetch("network")


class ViewTests(SimpleTestCase):
    """The four endpoints the map and the parameter picker call."""

    def setUp(self):
        thr = {"label": "NORMAL", "operator": "<", "min": 1.6, "max": 1.3,
               "condition": "value < 1.600"}
        _seed({"Water Level": [_feat(955500, "Gulkin_DG_1", 1.117, 0, 0.5, threshold=thr),
                               _feat(955800, "Gulkin_WLR_3", None, None, None)],
               "Battery Voltage": [_feat(955500, "Gulkin_DG_1", 12.4, 0, 0.5, unit="V")]},
              {"Battery Voltage": "V"})
        pp._S["network"] = {"data": {"totalStations": 303, "totalActive": 272,
                                     "currentActive": 158, "windowMinutes": 600},
                            "at": 2.0e9, "fail_at": 0.0, "busy": False, "error": None}
        self.c = Client()

    def tearDown(self):
        pp._S.clear()
        pp._STATIONS.update(busy=False, at=0.0)

    def test_the_station_endpoint_serves_geojson_a_map_can_use(self):
        r = self.c.get("/api/pmd/glof/stations/")
        self.assertEqual(r.status_code, 200)
        j = r.json()
        self.assertEqual(j["type"], "FeatureCollection")
        self.assertEqual(j["count"], 2)
        self.assertIn("max-age", r["Cache-Control"])
        p = j["features"][0]["properties"]
        for k in ("state", "state_color", "role", "age_h", "elements"):
            self.assertIn(k, p)

    def test_the_element_endpoint_carries_the_states_and_the_network_badge(self):
        j = self.c.get("/api/pmd/glof/elements/").json()
        self.assertEqual({e["name"] for e in j["elements"]}, {"Water Level", "Battery Voltage"})
        self.assertEqual(j["states"]["alarm"]["color"], "#dc2626")
        self.assertEqual(j["state_order"][0], "normal")
        self.assertEqual(j["inactive_after_hours"], 48)
        self.assertEqual(j["network"]["active_now"], 158)

    def test_the_parameter_endpoint_keeps_silent_stations(self):
        j = self.c.get("/api/pmd/glof/parameter/?element=Water%20Level").json()
        self.assertEqual(j["count"], 2)
        self.assertEqual(j["unit"], "m")
        self.assertEqual(j["counts"]["inactive"], 1)

    def test_an_unknown_parameter_is_a_404_not_an_empty_map(self):
        r = self.c.get("/api/pmd/glof/parameter/?element=Nope")
        self.assertEqual(r.status_code, 404)
        self.assertIn("Nope", r.json()["detail"])

    def test_the_trend_endpoint_needs_a_station(self):
        r = self.c.get("/api/pmd/glof/trend/?element=Water%20Level")
        self.assertEqual(r.status_code, 400)
        self.assertIn("station", r.json()["detail"])

    def test_the_trend_endpoint_clamps_the_window_and_restamps_the_series(self):
        raw = {"element": "Water Level", "stationId": 955500, "days": 2,
               "points": [{"ts": _stamp(2), "value": 1.117}, {"ts": _stamp(1), "value": 1.102}]}
        with mock.patch.object(pp, "_get", return_value=raw):
            doc = pp.trend("Water Level", 955500, 9999)
        self.assertEqual(doc["days"], 365)                       # clamped to the API's limit
        self.assertEqual(doc["count"], 2)
        self.assertEqual(doc["change"], -0.015)
        self.assertEqual(doc["min"], 1.102)
        self.assertEqual(doc["max"], 1.117)
        # every point carries its real +05:00 offset, so a chart does not sit 5 h off
        self.assertTrue(all(p["ts"].endswith("+05:00") for p in doc["points"]))

    def test_an_unreadable_window_is_not_served_as_an_empty_success(self):
        with mock.patch.object(pp, "_get", side_effect=RuntimeError("upstream down")):
            doc = pp.trend("Water Level", 1, 1)
        self.assertEqual(doc["points"], [])
        self.assertIn("upstream down", doc["error"])


class LiveFeedTests(SimpleTestCase):
    """
    One check against the real API, skipped when it is not reachable.

    It exists to catch the day PMD fixes the `Z` suffix: if reading times become real UTC,
    treating them as Pakistan time would date every reading 5 h early, and this fails.
    """

    def test_reading_times_are_pakistan_time_not_utc(self):
        try:
            feats = pp._fetch(f"latest:{pp.GLOF_ELEMENT}")
        except Exception as e:                                   # no LAN, no PMD, no test
            self.skipTest(f"PMD Parameters API not reachable: {type(e).__name__}")
        stamps = [(f.get("properties") or {}).get("lastUpdate") for f in feats]
        stamps = [s for s in stamps if s]
        if not stamps:
            self.skipTest("no station carried a reading time")
        import statistics
        now = datetime.now(timezone.utc)
        # Individual stations drift, so judge the bulk, not the extreme: on 4 Dec 2026
        # 2 of 543 stamps ran ahead, the worst by 33 minutes, on a median age of 1.6 h.
        as_pkt = statistics.median((now - pp._parse_stamp(s)).total_seconds() / 3600
                                   for s in stamps)
        self.assertGreater(as_pkt, 0,
                           "the typical reading is dated in the future: PMD may have fixed "
                           "the `Z` suffix, in which case pmd_params.STAMP_TZ must be UTC")
        as_utc = statistics.median((now - pp._parse_ts(s)).total_seconds() / 3600
                                   for s in stamps)
        # The two readings of the same stamp must differ by exactly Pakistan's offset. This
        # holds whatever the feed is doing and is the part worth asserting unconditionally.
        self.assertAlmostEqual(as_pkt - as_utc, 5.0, places=1)
        # The "is it really shifted?" check only means something while the feed is fresher
        # than the offset itself. Once PMD stops updating for more than 5 h - which it does,
        # routinely, overnight - the newest reading is in the past on BOTH readings of the
        # stamp, and staleness is indistinguishable from a timezone fix. Asserting anyway
        # would just turn every quiet night into a red build. Measured 8 Dec 2026: newest
        # stamp 2026-12-07T21:20Z, 12.9 h old as Pakistan time and 7.9 h as UTC.
        # Guard on the SAME statistic the assertion below depends on. as_pkt - as_utc is
        # exactly 5 (asserted above), so `as_utc < 0` holds if and only if `as_pkt < 5` - and
        # the assertion is about the MEDIAN. Guarding on the newest stamp instead left a real
        # window, because newest <= median: on 21 Dec 2026 the newest reading was under 5 h
        # old so the test did not skip, while the median was 5.4 h old so as_utc was +0.4 and
        # it could not pass either. The feed being quiet overnight is not a regression, which
        # is the whole point of the skip.
        newest = min((now - pp._parse_stamp(s)).total_seconds() / 3600 for s in stamps)
        if as_pkt >= 5.0:
            self.skipTest(
                f"feed is stale (median reading {as_pkt:.1f} h old, newest {newest:.1f} h): a 5 h shift can no "
                "longer put it in the future, so this cannot tell staleness from a fix")
        self.assertLess(as_utc, 0, "reading times no longer look shifted; re-check STAMP_TZ")
