"""Tests for situation awareness (situation.py) and the Decision Board's thunderstorm rule.

Small synthetic documents, no network and no Earth Engine. These exist mainly to pin the rules
that live data cannot exercise on a given day: in December Pakistan has no CAPE worth the name and
the flood season is closed, so the storm, barrage and runoff paths would otherwise never run in a
test. They also pin the limits that were got wrong once and must not come back - melt read off
850 hPa, melt over bright desert, and the same signal filed twice.
"""
from datetime import date, timedelta
from unittest import mock

from django.test import SimpleTestCase

from . import board_method, decision_board as db, situation as st

TODAY = date(2026, 12, 4)


def _lead(day_iso):
    """Stand-in for decision_board._lead: days from TODAY."""
    if not day_iso:
        return None
    return (date.fromisoformat(day_iso[:10]) - TODAY).days


def _doc(key, per_day, field="mean", n=2, extra=None):
    """A district report with one frame a day, each holding `n` district values."""
    frames, records = [], []
    for i, vals in enumerate(per_day):
        day = (TODAY + timedelta(days=i)).isoformat()
        frames.append({"date": day})
        rec = {"mean": list(vals), "max": list(vals)}
        if field == "max":
            rec["mean"] = [None] * len(vals)
            rec["max"] = list(vals)
        records.append(rec)
    out = {"key": key, "frames": frames, "records": records, "spec": {}}
    if extra:
        out.update(extra)
    return out


def _snow_cover(by_elev, elev_mean, modis_to=None):
    """A snow-cover document whose map is THREE REAL DAYS OLD, not three days before the
    fixture's frozen TODAY.

    This default is dated from date.today() for the same reason the two staleness tests
    below already are (see test_a_stale_snow_map_is_not_melted_at_all): _melt reads the
    map's age with date.today(), so a default dated from TODAY aged by one day for every
    real day that passed. On 22 December 2026 it crossed MELT_SNOW_MAX_AGE_D = 21, _melt
    started returning early, and three tests that have nothing to do with staleness began
    failing - a date-rotted fixture, not a broken rule.

    A test that wants a stale or ageing map still passes modis_to explicitly, so those
    cases are unaffected.
    """
    return {"snow_cover": {"elev_bin_m": 500, "by_elev": by_elev, "elev_mean": elev_mean,
                           "by_district": {k: 50.0 for k in by_elev},
                           "modis_to": modis_to or (date.today() - timedelta(days=3)).isoformat()}}


META = [{"name": "Alpha"}, {"name": "Beta"}]


class TheFixturesDoNotRotWithTheCalendar(SimpleTestCase):
    """This file mixes a FROZEN date for forecast offsets with the REAL clock for data
    ages, because situation.py does the same: a forecast day is relative to the run, while
    a MODIS map's age is absolute. Mixing them is correct and also fragile - on 22 December
    2026 the default snow map silently aged past MELT_SNOW_MAX_AGE_D and three unrelated
    melt tests began failing. These two assertions make that failure immediate and legible
    instead of mysterious."""

    def test_the_default_snow_map_is_fresh_by_the_real_clock(self):
        got = _snow_cover({"0": [0, 0, 300]}, {"0": 1500})["snow_cover"]["modis_to"]
        age = (date.today() - date.fromisoformat(got)).days
        self.assertLess(age, st.MELT_SNOW_FRESH_D,
                        "the default snow map has aged - date it from date.today(), not TODAY")

    def test_an_explicitly_stale_map_is_still_stale(self):
        """The fix must not have made every map fresh regardless of what a test asked for."""
        old = (date.today() - timedelta(days=st.MELT_SNOW_MAX_AGE_D + 1)).isoformat()
        got = _snow_cover({"0": [0]}, {"0": 1500}, modis_to=old)["snow_cover"]["modis_to"]
        self.assertEqual(got, old)


class SnowBelowTests(SimpleTestCase):
    def test_counts_whole_bands_and_shares_the_one_the_cap_falls_in(self):
        hist = [0, 0, 100, 100]                      # 1,000-1,500 m and 1,500-2,000 m hold 100 km2 each
        self.assertEqual(st._snow_below(hist, 500, 1000), 0.0)
        self.assertEqual(st._snow_below(hist, 500, 1500), 100.0)
        self.assertEqual(st._snow_below(hist, 500, 1750), 150.0)     # half of the next band
        self.assertEqual(st._snow_below(hist, 500, 9000), 200.0)

    def test_bad_values_are_skipped_not_fatal(self):
        self.assertEqual(st._snow_below([None, "x", 50], 500, 9000), 50.0)


class MeltTests(SimpleTestCase):
    """The melt rule, including the three mistakes it must never make again."""

    def _docs(self, t_mean, by_elev, elev_mean, modis_to=None):
        return {"ecmwf_temp_2m": _doc("ecmwf_temp_2m", [t_mean]),
                "ecmwf_snowfall": _snow_cover(by_elev, elev_mean, modis_to)}

    def test_warm_air_over_low_snow_melts(self):
        # District 0: 300 km2 of snow at 1,000-1,500 m, ground averaging 1,500 m, +6 degC.
        # Freezing level = 1,500 + 6/6.5*1000 = 2,423 m, so all of it is below freezing level.
        docs = self._docs([6.0, -20.0], {"0": [0, 0, 300]}, {"0": 1500})
        out = st._melt(docs, None, _lead, META)
        self.assertEqual(len(out), 1)
        idx, sig = out[0]
        self.assertEqual(idx, 0)
        self.assertEqual(sig["k"], "snowmelt")
        self.assertIn("300 km²", sig["what"])
        self.assertIn("2,423 m", sig["why"])

    def test_cold_air_over_high_snow_says_nothing(self):
        # The Karakoram case: deep cold over snow at 4,000-4,500 m. Reading this off 850 hPa once
        # produced a thaw here; from the 2 m field it must be silent.
        docs = self._docs([-14.4, -14.4], {"0": [0] * 8 + [900]}, {"0": 4000})
        self.assertEqual(st._melt(docs, None, _lead, META), [])

    def test_bright_desert_below_1000_m_is_never_melted(self):
        # MODIS read 112 km2 of "snow" in Bahawalnagar, a Punjab desert district at about 150 m.
        docs = self._docs([18.0, 18.0], {"0": [112, 0, 0]}, {"0": 150})
        self.assertEqual(st._melt(docs, None, _lead, META), [])

    def test_a_stale_snow_map_is_not_melted_at_all(self):
        # Measured against the REAL clock, not the fixture's frozen TODAY: _melt reads the map's
        # age with date.today(), so dating the map from TODAY made these two tests drift apart by
        # a day for every day that passed - and the ageing one started failing on 14 Dec 2026,
        # when the ten days of drift pushed its twelve-day-old map past the 21-day cutoff.
        old = (date.today() - timedelta(days=st.MELT_SNOW_MAX_AGE_D + 1)).isoformat()
        docs = self._docs([6.0, -20.0], {"0": [0, 0, 300]}, {"0": 1500}, modis_to=old)
        self.assertEqual(st._melt(docs, None, _lead, META), [])

    def test_an_ageing_snow_map_lowers_confidence_and_says_so(self):
        old = (date.today() - timedelta(days=st.MELT_SNOW_FRESH_D + 4)).isoformat()
        docs = self._docs([6.0, -20.0], {"0": [0, 0, 300]}, {"0": 1500}, modis_to=old)
        sig = st._melt(docs, None, _lead, META)[0][1]
        self.assertEqual(sig["conf"], 0.4)
        self.assertIn("days ago", sig["why"])

    def test_a_sliver_of_snow_is_ignored(self):
        docs = self._docs([6.0, -20.0], {"0": [0, 0, int(st.MELT_KM2_MIN) - 5]}, {"0": 1500})
        self.assertEqual(st._melt(docs, None, _lead, META), [])

    def test_one_signal_per_district_not_one_per_day(self):
        docs = {"ecmwf_temp_2m": _doc("ecmwf_temp_2m", [[6.0, -20.0]] * 5),
                "ecmwf_snowfall": _snow_cover({"0": [0, 0, 300]}, {"0": 1500})}
        out = st._melt(docs, None, _lead, META)
        self.assertEqual([i for i, _ in out], [0])
        self.assertEqual(out[0][1]["day"], 0, "the earliest melting day should be the one reported")

    def test_glof_sensors_offline_is_reported_without_forecasting_an_outburst(self):
        flood = {"glof": {"stations": 185, "online": 0, "offline_with_label": 7}}
        out = st._melt({}, flood, _lead, META)
        kinds = [s["k"] for _, s in out]
        self.assertEqual(kinds, ["glof_blind"])
        self.assertNotIn("outburst", out[0][1]["what"].lower())


class MeltFilingTests(SimpleTestCase):
    """A melt signal names its own district, so it must not also be filed by that name."""

    def test_melt_is_filed_once_per_district(self):
        docs = {"ecmwf_temp_2m": _doc("ecmwf_temp_2m", [[6.0, -20.0]]),
                "ecmwf_snowfall": _snow_cover({"0": [0, 0, 300]}, {"0": 1500})}
        per, national, _ = st.build(docs, None, _lead, META, {"alpha": 0, "beta": 1})
        self.assertEqual(len(per.get(0, [])), 1)
        self.assertEqual(national, [])


class RunoffTests(SimpleTestCase):
    def test_runoff_over_the_threshold_is_reported_with_soil_as_context(self):
        docs = {"ecmwf_runoff": _doc("ecmwf_runoff", [[30.0, 0.0]]),
                "ecmwf_soil_moisture": _doc("ecmwf_soil_moisture", [[0.45, 0.1]])}
        out = st._runoff(docs, _lead, META)
        self.assertEqual(len(out), 1)
        idx, sig = out[0]
        self.assertEqual((idx, sig["k"], sig["lvl"]), (0, "runoff", 2))
        self.assertIn("already wet", sig["why"])
        self.assertIn("not a river-flow forecast", sig["why"])

    def test_dry_ground_is_said_to_soak_some_up(self):
        docs = {"ecmwf_runoff": _doc("ecmwf_runoff", [[12.0, 0.0]]),
                "ecmwf_soil_moisture": _doc("ecmwf_soil_moisture", [[0.08, 0.1]])}
        sig = st._runoff(docs, _lead, META)[0][1]
        self.assertEqual(sig["lvl"], 1)
        self.assertIn("dry", sig["why"])

    def test_small_runoff_is_ignored_and_missing_soil_is_survivable(self):
        self.assertEqual(st._runoff({"ecmwf_runoff": _doc("ecmwf_runoff", [[1.0, 0.0]])}, _lead, META), [])
        out = st._runoff({"ecmwf_runoff": _doc("ecmwf_runoff", [[30.0, 0.0]])}, _lead, META)
        self.assertEqual(len(out), 1)


class WaterTests(SimpleTestCase):
    @staticmethod
    def _station(**kw):
        s = {"name": "Guddu", "river": "Indus", "districts": ["Alpha"], "tier": 0,
             "limits": {"low": 200000}, "q": 20000, "of_low": 0.1, "trend": "steady"}
        s.update(kw)
        return {"stations": [s]}

    def test_a_barrage_near_its_low_limit_is_reported(self):
        out = st._water(self._station(of_low=0.95, q=190000))
        sigs = [s for _, s in out if s["k"] == "barrage"]
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0]["lvl"], 2, "at 95% of the low limit this should be the higher level")

    def test_a_quiet_barrage_says_nothing(self):
        self.assertEqual([s for _, s in st._water(self._station()) if s["k"] == "barrage"], [])

    def test_a_site_without_published_limits_is_skipped(self):
        # 3 of FFD's 25 sites publish no flood limits; NCOP must not invent one.
        out = st._water(self._station(limits=None, of_low=0.99, q=999999))
        self.assertEqual([s for _, s in out if s["k"] == "barrage"], [])

    def test_a_reservoir_with_little_freeboard_is_reported(self):
        flood = {"reservoirs": [{"name": "Mangla", "room_ft": 4.0, "inflow": 50000, "outflow": 40000,
                                 "inflow_outlook": {"pct": 130}}]}
        sigs = [s for _, s in st._water(flood) if s["k"] == "reservoir"]
        self.assertEqual(len(sigs), 1)
        self.assertEqual(sigs[0]["lvl"], 2, "a rising inflow should raise it")

    def test_a_full_reservoir_is_not_reported(self):
        flood = {"reservoirs": [{"name": "Tarbela", "room_ft": 80.0, "inflow": 1, "outflow": 1}]}
        self.assertEqual([s for _, s in st._water(flood) if s["k"] == "reservoir"], [])


class StormTests(SimpleTestCase):
    """CAPE is fuel, not a forecast: the board must need rain alongside it."""

    def _docs(self, cape, rain):
        return {"ecmwf_cape": _doc("ecmwf_cape", [cape], field="max"),
                "ecmwf_total_precip": _doc("ecmwf_total_precip", [rain])}

    def _entries(self, cape, rain):
        out = []
        with mock.patch.object(db, "_lead", _lead):
            db._storm(out, self._docs(cape, rain))
        return out

    def test_instability_with_rain_raises_a_storm(self):
        out = self._entries([3000.0, 0.0], [20.0, 20.0])
        self.assertEqual(len(out), 1)
        i, e = out[0]
        self.assertEqual((i, e["h"], e["lvl"]), (0, "storm", 2))

    def test_instability_without_rain_raises_nothing(self):
        self.assertEqual(self._entries([3000.0, 5000.0], [0.0, 1.0]), [])

    def test_rain_without_instability_raises_nothing(self):
        self.assertEqual(self._entries([50.0, 0.0], [80.0, 80.0]), [])

    def test_storm_is_never_severe_however_large_the_cape(self):
        # No wind-shear field, so an organised, damaging storm cannot be told from an ordinary one.
        out = self._entries([25000.0, 0.0], [100.0, 0.0])
        self.assertEqual(out[0][1]["lvl"], 3)
        self.assertLess(out[0][1]["lvl"], 4)

    def test_the_days_peak_is_used_across_six_hourly_frames(self):
        # CAPE frames are 6-hourly, so several share one date; the day's peak must win.
        day = TODAY.isoformat()
        cape = {"key": "ecmwf_cape", "spec": {},
                "frames": [{"date": day}, {"date": day}, {"date": day}],
                "records": [{"max": [200.0, 0.0]}, {"max": [2600.0, 0.0]}, {"max": [100.0, 0.0]}]}
        out = []
        with mock.patch.object(db, "_lead", _lead):
            db._storm(out, {"ecmwf_cape": cape, "ecmwf_total_precip": _doc("ecmwf_total_precip", [[15.0, 0.0]])})
        self.assertEqual(out[0][1]["lvl"], 2)


class MethodCatalogueTests(SimpleTestCase):
    """The catalogue is what the room is asked to trust; it must stay complete and in step."""

    def test_every_row_says_what_it_cannot_tell_you_and_cites_something(self):
        for g in board_method.CATALOG:
            for r in g["rows"]:
                for field in ("what", "data", "refresh", "formula", "limits"):
                    self.assertTrue(str(r.get(field, "")).strip(), f"{r.get('what')}: {field} is empty")
                self.assertTrue(r.get("cites"), f"{r.get('what')}: no citation")

    def test_the_quoted_thresholds_match_the_code(self):
        rows = {r["what"]: r for g in board_method.CATALOG for r in g["rows"]}
        storm = rows["Thunderstorms"]["formula"]
        for b in db.STORM_CAPE:
            self.assertIn(f"{b:,}", storm, f"CAPE band {b} is not quoted in the catalogue")
        self.assertIn(f"{db.STORM_RAIN_MM:.0f} mm", storm)
        runoff = rows["Water running off the ground"]["formula"]
        self.assertIn(f"{st.RUNOFF_WATCH_MM:.0f} mm", runoff)
        self.assertIn(f"{st.RUNOFF_ALERT_MM:.0f} mm", runoff)
        self.assertIn(f"{st.SOIL_WET}", runoff)
        self.assertIn(f"{int(db.AREA_SHARE * 100)}%", rows["A district's level for an area hazard"]["formula"])
        melt = rows["Snowmelt into streams"]["limits"]
        self.assertIn(f"{st.MELT_MIN_ELEV_M:,}", melt)
        self.assertIn("6.5 °C/km", rows["Snowmelt into streams"]["formula"])

    def test_every_signal_kind_the_board_can_emit_has_a_label(self):
        for kind in st.ORDER:
            self.assertIn(kind, st.KIND_LABEL, kind)
        for kind in st.KIND_LABEL:
            self.assertIn(kind, st.ORDER, kind)

    def test_every_hazard_on_the_ladder_explains_how_it_maps(self):
        for key in db.HAZARDS:
            self.assertIn(key, db.MAPPINGS, f"{key} has no entry in MAPPINGS")


class FogOnTheRoads(SimpleTestCase):
    """The fog lane's road statement - the one road signal with no district report behind it.

    Snow, snow slides, landslides and ice all ride on ROAD_SPECS + road_impacts(), which the ECMWF
    reports build. Fog has no report, so board_susceptibility.fog_road_summary() prepares the
    kilometres and this module only writes the sentence. What these guard is the WORDING, because
    NCOP has no road-closure feed and the whole lane is a forecast of conditions that favour fog:
    a road likely to have low visibility is not a closed road, and the sheet must never say it is.
    """

    def _row(self, **kw):
        row = {"i": 1, "district": "Narowal", "day": 3, "cls": 2, "date": "2027-01-01",
               "national_km": 0.0, "national_roads": [], "local_km": 0.0, "local_roads": []}
        row.update(kw)
        return row

    def test_it_never_says_a_road_is_closed_or_blocked(self):
        rows = [self._row(cls=c, local_km=km, national_km=nk,
                          local_roads=["Narowal - Zafarwal Road (primary)"],
                          national_roads=["Karachi-Lahore-Peshawar-Torkham (highway)"] if nk else [])
                for c in (1, 2) for km, nk in ((219.0, 0.0), (219.0, 43.0), (0.0, 43.0))]
        sigs = st._fog_roads(rows, 94.0, 31.0)
        self.assertTrue(sigs)
        for s in sigs:
            txt = f"{s['what']} {s['why']}".lower()
            for banned in ("closed", "closure", "blocked", "impassable", "shut"):
                self.assertNotIn(banned, txt, f"{banned!r} asserted about a road: {s['what']}")
            self.assertIn("low visibility", s["what"].lower())

    def test_the_two_classes_keep_the_boards_own_two_words(self):
        high = st._fog_roads([self._row(cls=2, local_km=219.0)], 94.0, 31.0)[0]
        mod = st._fog_roads([self._row(cls=1, local_km=219.0)], 94.0, 31.0)[0]
        self.assertIn("likely", high["what"])
        self.assertIn("possible", mod["what"])
        # And they are filed where the board's own fog lane puts them: the high-chance class is an
        # Advisory, the weaker evidence only a Watch. board_outlook quotes nothing under 2, which
        # is why a moderate row is written but almost never read - deliberately.
        self.assertEqual(high["lvl"], 2)
        self.assertEqual(mod["lvl"], 1)

    def test_a_figure_too_small_to_locate_is_counted_but_not_written(self):
        """The index is computed on a 25 km cell, so "2 km of road" cannot be placed any better
        than "somewhere in this district" - which the sentence already says by naming it."""
        self.assertEqual(st._fog_roads([self._row(local_km=2.0)], 94.0, 31.0), [])
        self.assertEqual(st._fog_roads([self._row(local_km=st.FOG_ROAD_SAY_KM - 0.1)], 94.0, 31.0), [])
        self.assertTrue(st._fog_roads([self._row(local_km=st.FOG_ROAD_SAY_KM)], 94.0, 31.0))

    def test_the_two_networks_are_never_added_together(self):
        """OpenStreetMap's trunk/primary/secondary set COVERS the national corridors - the N-5 is
        in it as "Grand Trunk Road" - so the counts overlap. The named national stretch leads
        because it has an official code and an operator who can be called; the wider figure
        follows as its own count, and the reason says so."""
        s = st._fog_roads([self._row(national_km=43.0, local_km=680.0,
                                     national_roads=["Karachi-Lahore-Peshawar-Torkham (highway)"],
                                     local_roads=["Grand Trunk Road"])], 94.0, 31.0)[0]
        self.assertIn("Karachi-Lahore-Peshawar-Torkham (highway): 43 km", s["what"])
        self.assertIn("680 km on the wider", s["what"])
        self.assertNotIn("a further", s["what"])
        self.assertIn("not added", s["why"])

    def test_without_a_national_road_the_wider_network_answers_instead(self):
        """Narowal, Sialkot, Mandi Bahauddin and Bhimber carry no national road point at all, and
        they are the heart of the winter fog belt. If this fell silent there the statement would
        be missing from exactly the districts it is for."""
        s = st._fog_roads([self._row(local_km=219.0,
                                     local_roads=["Sialkot - Pasrur - Narowal Road (primary)",
                                                  "Narowal - Zafarwal Road (primary)"])], 94.0, 31.0)[0]
        self.assertIn("219 km", s["what"])
        self.assertIn("Sialkot - Pasrur - Narowal Road (primary)", s["what"])
        self.assertIn("Narowal", s["where"])

    def test_the_reason_quotes_the_live_thresholds_rather_than_a_copy(self):
        from . import hazard_fog as hfog
        s = st._fog_roads([self._row(local_km=219.0)], hfog.RH_GATE, hfog.FSI_HIGH)[0]
        self.assertIn(f"{hfog.RH_GATE:g}%", s["why"])
        self.assertIn(f"{hfog.FSI_HIGH:g}", s["why"])
        # And it still reads when the thresholds are not handed in at all.
        self.assertTrue(st._fog_roads([self._row(local_km=219.0)])[0]["why"])

    def test_it_carries_its_size_so_a_sheet_can_quote_the_worst(self):
        s = st._fog_roads([self._row(national_km=43.0, local_km=680.0)], 94.0, 31.0)[0]
        self.assertEqual(s["mag"], 680.0)

    def test_a_class_the_index_does_not_have_is_ignored(self):
        """-1 is "the ground is above 850 hPa and the index cannot be computed", and 0 is "assessed,
        no fog". Neither is a fog class and neither may produce a sentence."""
        for cls in (-1, 0, 3):
            self.assertEqual(st._fog_roads([self._row(cls=cls, local_km=219.0)], 94.0, 31.0), [],
                             f"class {cls} produced a sentence")

    def test_every_road_signal_reports_how_big_it_is(self):
        """`mag` is what lets board_outlook quote the worst effect of a kind rather than the first
        district it meets. A road signal without one would silently keep the old behaviour."""
        import inspect
        src = inspect.getsource(st._road_signals)
        for kind in ("snow_road", "avalanche_road", "landslide_road", "water_road", "ice_road"):
            i = src.index(f'_sig("{kind}"')
            self.assertIn("mag=", src[i:i + 500], f"{kind} does not report its size")
