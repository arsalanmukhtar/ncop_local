"""Air pollution that is not PM2.5.

The US EPA defines the AQI as the MAXIMUM of the per-pollutant sub-indices. The board's air
hazard read only PM2.5, although `aqi_watch` already computed the full set and stored it in
every snapshot's `pollutants` block. These tests pin what the new reader may and may not say.

MEASURED 9 Dec 2026, 12 Pakistani cities, through aqi_watch.cams_days:
  30 days (winter)        PM2.5 drives 97.9% of city-days, ozone 2.1%, category changes 0/420
  92 days (back to Sept)  PM2.5 73.9%, OZONE 25.6%, PM10 0.5%; category changes 139/1164
                          (11.9%); PM2.5-only understates by a median 22 AQI points, max 95
Lahore 8 Sep 2026: ozone AQI 212 (very unhealthy) against PM2.5 162 (unhealthy).
The winter answer and the year-round answer differ, and the winter one is the misleading one.
"""
from django.test import SimpleTestCase

from . import board_air_pollutants as bap

LEVEL = {"usg": 1, "unhealthy": 2, "very_unhealthy": 3, "hazardous": 4}
WORD = ["", "unhealthy for sensitive groups", "unhealthy", "very unhealthy", "hazardous"]
PLACES = {(74.3, 31.5): 7, (67.0, 24.9): 11}


def _locate(lon, lat):
    if lon is None or lat is None:
        return None
    for (x, y), i in PLACES.items():
        if abs(x - lon) < 0.02 and abs(y - lat) < 0.02:
            return i
    return None


def _lead(date):
    return None if not date else int(str(date)[-2:]) - 9


def _snap(slots, city="Lahore", lon=74.3, lat=31.5, measured=None):
    c = {"city": city, "lon": lon, "lat": lat}
    c.update(slots)
    return {"generated_at": "2026-12-09T06:00:00Z",
            "pollutants": {"cities": [c],
                           "measured": measured or {"pm25": True, "pm10": False, "o3": False,
                                                    "no2": False, "so2": False, "co": False}}}


def _slot(date="2026-12-09", dom="o3", aqi=212, pm=162, conc=0.095, unit="ppm",
          avg="max 8-h mean"):
    return {"date": date, "dominant": dom, "pm25_station_aqi": pm,
            "sub": {dom: {"aqi": aqi, "conc": conc, "unit": unit, "avg": avg},
                    "pm25": {"aqi": pm, "conc": 70.0, "unit": "µg/m³", "avg": "24-h mean"}}}


def _run(aq, stale=False):
    return bap.readings(aq, _locate, _lead, lambda c: LEVEL.get(c, 0),
                        lambda l: WORD[l], stale)


class WhenOzoneIsTheWorstPollutant(SimpleTestCase):
    """The case the board could not express. Lahore, September."""

    def test_it_raises_a_reading(self):
        out, _ = _run(_snap({"last": _slot()}))
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0][0], 7)
        self.assertEqual(out[0][1]["h"], "air")

    def test_the_level_is_the_epa_category_of_the_ozone_sub_index(self):
        """AQI 212 is 'very unhealthy', which is Warning on the board's ladder."""
        out, _ = _run(_snap({"last": _slot(aqi=212)}))
        self.assertEqual(out[0][1]["lvl"], 3)

    def test_it_names_the_pollutant_rather_than_saying_air_is_bad(self):
        out, _ = _run(_snap({"last": _slot()}))
        self.assertIn("ozone", out[0][1]["v"])
        self.assertIn("not PM2.5", out[0][1]["v"])

    def test_it_says_what_pm25_alone_would_have_read(self):
        """So the room can see what the old number was hiding."""
        out, _ = _run(_snap({"last": _slot(aqi=212, pm=162)}))
        self.assertIn("162", out[0][1]["v"])
        self.assertIn("212", out[0][1]["v"])

    def test_it_carries_the_concentration_with_its_unit_and_averaging_period(self):
        out, _ = _run(_snap({"last": _slot(conc=0.095, unit="ppm", avg="max 8-h mean")}))
        v = out[0][1]["v"]
        self.assertIn("0.095", v)
        self.assertIn("ppm", v)
        self.assertIn("max 8-h mean", v)

    def test_ozone_advice_differs_from_the_pm25_advice(self):
        """Ozone peaks in afternoon sunlight, so "stay in" is the wrong instruction."""
        out, _ = _run(_snap({"last": _slot()}))
        self.assertIn("afternoon", out[0][1]["v"])


class WhatItAdmitsAboutItself(SimpleTestCase):
    """It is raw model output for pollutants nobody measures here, and must say so."""

    def test_every_reading_says_it_is_modelled_only(self):
        out, _ = _run(_snap({"last": _slot()}))
        note = out[0][1]["note"]
        self.assertIn("modelled only", note)
        self.assertIn("no ground station in Pakistan", note)

    def test_it_admits_it_has_no_station_correction_or_backtest(self):
        out, _ = _run(_snap({"last": _slot()}))
        note = out[0][1]["note"]
        self.assertIn("no station correction", note)
        self.assertIn("backtest", note)

    def test_its_confidence_sits_below_the_pm25_forecasts_worst_lead(self):
        """The PM2.5 forecast's measured hit rate bottoms out at 0.61. This must be lower."""
        out, _ = _run(_snap({"last": _slot()}))
        self.assertLess(out[0][1]["conf"], 0.61)
        self.assertEqual(out[0][1]["conf"], bap.MODEL_ONLY_CONF)

    def test_a_stale_snapshot_lowers_confidence_further(self):
        fresh, _ = _run(_snap({"last": _slot()}), stale=False)
        old, _ = _run(_snap({"last": _slot()}), stale=True)
        self.assertLess(old[0][1]["conf"], fresh[0][1]["conf"])
        self.assertTrue(old[0][1]["stale"])

    def test_the_source_names_the_measurement_gap(self):
        out, _ = _run(_snap({"last": _slot()}))
        self.assertIn("no ground station in Pakistan measures this", out[0][1]["src"])

    def test_the_row_lists_which_pollutants_are_unmeasured(self):
        _, row = _run(_snap({"last": _slot()}))
        for p in ("o3", "no2", "so2", "co", "pm10"):
            self.assertIn(p, row["detail"])

    def test_the_row_states_the_epa_definition(self):
        _, row = _run(_snap({"last": _slot()}))
        self.assertIn("highest sub-index", row["detail"])


class WhenPm25IsTheWorstPollutant(SimpleTestCase):
    """Most of the year. It must then add nothing at all."""

    def test_a_pm25_dominant_slot_adds_nothing(self):
        out, row = _run(_snap({"last": _slot(dom="pm25")}))
        self.assertEqual(out, [])
        self.assertEqual(row["state"], "ok", "adding nothing is a healthy answer, not a failure")

    def test_it_never_reports_pm25_itself(self):
        """The station-corrected lane owns PM2.5; raw CAMS here would be worse."""
        self.assertIn("pm25", bap.SKIP)
        out, _ = _run(_snap({"last": _slot(dom="pm25", aqi=400)}))
        self.assertEqual(out, [])

    def test_a_gas_that_does_not_beat_the_station_pm25_adds_nothing(self):
        """If PM2.5 already reads higher, the better lane says everything this one could."""
        out, _ = _run(_snap({"last": _slot(aqi=120, pm=180)}))
        self.assertEqual(out, [])

    def test_equal_to_the_station_pm25_is_not_enough(self):
        out, _ = _run(_snap({"last": _slot(aqi=160, pm=160)}))
        self.assertEqual(out, [])

    def test_a_clean_ozone_day_raises_nothing(self):
        """AQI 40 is 'good'; there is no level 0 entry on this board."""
        out, _ = _run(_snap({"last": _slot(aqi=40, pm=None)}))
        self.assertEqual(out, [])


class PlacingTheCity(SimpleTestCase):
    """How the city becomes a district. This is where the first version broke.

    The `pollutants` block carried only the city NAME - no coordinates - because
    aqi_watch built it as `{"city": c["city"]}`. The first version of this reader passed
    those missing coordinates straight into the district locator and crashed. aqi_watch now
    carries lon/lat, but every snapshot already on disk does not, so the name must still work.
    """

    def _no_coords_snap(self):
        """The real shape of a snapshot written before 9 Dec 2026."""
        return {"generated_at": "2026-12-09T06:00:00Z",
                "observed": {"cities": [{"city": "Lahore", "lon": 74.3, "lat": 31.5}]},
                "pollutants": {"cities": [{"city": "Lahore", "last": _slot()}],
                               "measured": {"pm25": True, "o3": False}}}

    def test_a_city_with_no_coordinates_does_not_crash(self):
        out, row = _run(self._no_coords_snap())
        self.assertEqual(row["state"], "ok")
        self.assertEqual(len(out), 1)

    def test_it_is_placed_from_the_observed_block_by_name(self):
        out, _ = _run(self._no_coords_snap())
        self.assertEqual(out[0][0], 7, "Lahore's coordinates come from the observed block")

    def test_the_name_match_ignores_case_and_padding(self):
        snap = self._no_coords_snap()
        snap["pollutants"]["cities"][0]["city"] = "  lahore  "
        self.assertEqual(_run(snap)[0][0][0], 7)

    def test_the_forecast_block_can_supply_the_coordinates_too(self):
        snap = self._no_coords_snap()
        snap["forecast"] = {"cities": snap.pop("observed")["cities"]}
        self.assertEqual(_run(snap)[0][0][0], 7)

    def test_its_own_coordinates_win_when_it_has_them(self):
        """aqi_watch now carries them; they must not be overridden by a name match."""
        snap = self._no_coords_snap()
        snap["pollutants"]["cities"][0].update(lon=67.0, lat=24.9)
        self.assertEqual(_run(snap)[0][0][0], 11, "Karachi's own coordinates must be used")

    def test_a_city_that_cannot_be_placed_at_all_is_skipped_quietly(self):
        snap = self._no_coords_snap()
        snap["observed"]["cities"] = []
        out, row = _run(snap)
        self.assertEqual(out, [])
        self.assertEqual(row["state"], "ok")

    def test_non_numeric_coordinates_are_not_trusted(self):
        snap = self._no_coords_snap()
        snap["pollutants"]["cities"][0].update(lon="east", lat="north")
        self.assertEqual(_run(snap)[0][0][0], 7, "it must fall back, not crash or misplace")

    def test_aqi_watch_now_writes_the_coordinates(self):
        """So later snapshots need no name match at all."""
        import os
        src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "aqi_watch.py"),
                   encoding="utf-8").read()
        self.assertIn('row = {"city": c["city"], "lon": c["lon"], "lat": c["lat"]}', src)


class Robustness(SimpleTestCase):

    def test_a_snapshot_with_no_pollutant_block_is_survivable(self):
        for aq in (None, {}, {"pollutants": {}}, {"pollutants": {"cities": []}}):
            out, row = _run(aq)
            self.assertEqual(out, [])
            self.assertEqual(row["state"], "unavailable")
            self.assertEqual(row["id"], "aq_pollutants")

    def test_a_city_outside_every_district_is_counted_but_not_placed(self):
        out, row = _run(_snap({"last": _slot()}, lon=0.0, lat=0.0))
        self.assertEqual(out, [])
        self.assertIn("1 where a pollutant other than", row["detail"])

    def test_a_missing_sub_index_is_skipped(self):
        slot = _slot()
        slot["sub"]["o3"]["aqi"] = None
        self.assertEqual(_run(_snap({"last": slot}))[0], [])

    def test_a_non_numeric_sub_index_is_skipped(self):
        slot = _slot()
        slot["sub"]["o3"]["aqi"] = "high"
        self.assertEqual(_run(_snap({"last": slot}))[0], [])

    def test_a_concentration_it_does_not_have_is_simply_left_out(self):
        slot = _slot(conc=None)
        out, _ = _run(_snap({"last": slot}))
        self.assertEqual(len(out), 1)
        self.assertIn("ozone", out[0][1]["v"])

    def test_days_beyond_the_boards_window_are_dropped(self):
        self.assertEqual(_run(_snap({"last": _slot(date="2026-12-08")}))[0], [],
                         "yesterday is not on the board")
        self.assertEqual(_run(_snap({"last": _slot(date="2026-12-20")}))[0], [],
                         "day 11 is past the board's seven days")

    def test_both_slots_are_read(self):
        out, _ = _run(_snap({"last": _slot(date="2026-12-09"),
                             "next": _slot(date="2026-12-10")}))
        self.assertEqual({e["day"] for _, e in out}, {0, 1})

    def test_the_same_pollutant_day_and_district_is_not_added_twice(self):
        out, _ = _run(_snap({"last": _slot(date="2026-12-09"),
                             "next": _slot(date="2026-12-09")}))
        self.assertEqual(len(out), 1)

    def test_an_unknown_pollutant_key_still_produces_a_readable_sentence(self):
        out, _ = _run(_snap({"last": _slot(dom="benzene", aqi=200, pm=100)}))
        self.assertEqual(len(out), 1)
        self.assertIn("benzene", out[0][1]["v"])
