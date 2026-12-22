"""The earthquake lane: the intensity model, the bands, and the tsunami screen's refusals."""
import math
import time

import numpy as np
from django.test import SimpleTestCase

from . import board_quake as bq
from . import decision_board as db
from . import district_reports as dr

NOW_MS = int(time.time() * 1000)


def ev(lon=73.588, lat=34.539, depth=26.0, mag=7.6, mmi=None, tsunami=0, place="near Muzaffarabad"):
    return {"lon": lon, "lat": lat, "depth": depth, "mag": mag, "magtype": "Mww",
            "t": NOW_MS - 30 * 60000, "place": place, "usgs_mmi": mmi, "alert": None,
            "tsunami": tsunami, "url": None, "id": "test"}


class TheIntensityEquationIsThePublishedOne(SimpleTestCase):
    """Allen, Wald & Worden (2012), MMI row of the hypocentral form."""

    def test_the_coefficients_are_the_published_mmi_row(self):
        self.assertEqual((bq.C0, bq.C1, bq.C2, bq.C4), (2.085, 1.428, -1.402, 0.078))
        self.assertEqual((bq.M1, bq.M2), (-0.209, 2.042))
        self.assertEqual((bq.S1, bq.S2, bq.S3), (0.82, 0.37, 22.9))

    def test_it_matches_the_formula_worked_by_hand(self):
        M, r = 7.0, 30.0
        r_m = bq.M1 + bq.M2 * math.exp(M - 5.0)
        want = bq.C0 + bq.C1 * M + bq.C2 * math.log(math.sqrt(r * r + r_m * r_m))
        self.assertAlmostEqual(float(bq.mmi_at(r, M)), want, places=10)

    def test_the_anelastic_term_switches_on_beyond_fifty_km(self):
        M = 7.0
        r_m = bq.M1 + bq.M2 * math.exp(M - 5.0)
        r = 120.0
        plain = bq.C0 + bq.C1 * M + bq.C2 * math.log(math.sqrt(r * r + r_m * r_m))
        want = plain + bq.C4 * math.log(r / bq.ANELASTIC_KM)
        self.assertAlmostEqual(float(bq.mmi_at(r, M)), want, places=10)
        self.assertEqual(bq.ANELASTIC_KM, 50.0)

    def test_intensity_falls_off_with_distance(self):
        v = [float(bq.mmi_at(r, 7.0)) for r in (10, 50, 100, 200, 400)]
        self.assertEqual(v, sorted(v, reverse=True), "shaking cannot grow with distance")

    def test_a_deeper_earthquake_shakes_the_surface_less(self):
        shallow = float(bq.mmi_at(bq.hypocentral_km(70.0, 35.0, 10.0, 70.0, 35.0), 7.5))
        deep = float(bq.mmi_at(bq.hypocentral_km(70.0, 35.0, 212.0, 70.0, 35.0), 7.5))
        self.assertGreater(shallow, deep + 2.0,
                           "depth is why the 2015 Hindu Kush M7.5 did not flatten Chitral")

    def test_the_sigma_is_the_published_one_and_never_small(self):
        for r in (0, 10, 50, 300):
            self.assertGreaterEqual(float(bq.sigma_at(r)), bq.S1)
            self.assertLessEqual(float(bq.sigma_at(r)), bq.S1 + bq.S2)
        self.assertAlmostEqual(float(bq.sigma_at(0.0)), bq.S1 + bq.S2, places=10)


class TheBandsWereCheckedAgainstEarthquakesPakistanKnows(SimpleTestCase):
    def test_the_bands_sit_on_whole_mercalli_degrees(self):
        self.assertEqual(bq.MMI_BOUNDS, [5.0, 6.0, 7.0, 8.0])

    def test_2005_kashmir_names_the_districts_that_were_devastated(self):
        out, _s, _d = bq.entries(events=[ev()])
        meta = dr.districts_meta()
        worst = {meta[i]["name"] for i, e in out if e["h"] == "quake" and e["lvl"] >= 3}
        for name in ("Muzaffarabad", "Bagh", "Mansehra", "Batagram"):
            self.assertIn(name, worst, f"{name} was among the worst hit in 2005")
        self.assertLess(len(worst), 15, "a floor that flags half the country tells nobody anything")

    def test_a_point_source_reads_low_for_a_long_rupture(self):
        """2005 broke about 75 km of fault. A point source cannot express that, so the lane
        tops out at Warning - this is recorded as a known under-read, not a surprise."""
        out, _s, _d = bq.entries(events=[ev()])
        self.assertLessEqual(max(e["lvl"] for _i, e in out if e["h"] == "quake"), 3)

    def test_2013_awaran_puts_awaran_itself_worst(self):
        out, _s, _d = bq.entries(events=[ev(lon=65.501, lat=26.951, depth=15.0, mag=7.7,
                                           place="Awaran, Balochistan")])
        meta = dr.districts_meta()
        worst = {meta[i]["name"] for i, e in out if e["h"] == "quake" and e["lvl"] >= 3}
        self.assertIn("Awaran", worst)

    def test_a_small_earthquake_sets_no_level_at_all(self):
        out, _s, _d = bq.entries(events=[ev(mag=4.4)])
        self.assertEqual(out, [], "below magnitude 5 the equation is outside its published range")
        self.assertEqual(bq.MAG_MIN_LEVEL, 5.0)

    def test_the_district_level_uses_the_boards_own_area_rule(self):
        v = bq.shaking(73.588, 34.539, 26.0, 7.6).astype(np.float32)
        rec = dr.frame_record(v, {"bounds": bq.MMI_BOUNDS, "unit": "MMI", "value": "max",
                                  "exposure_from": bq.LEVEL_FROM})
        self.assertEqual(len(rec["level"]), len(dr.districts_meta()),
                         "one level per district, by the same >=10% of area rule as every other hazard")


class ADeepEarthquakeIsMarkedNotTrusted(SimpleTestCase):
    def test_confidence_is_cut_outside_the_shallow_crust_class(self):
        shallow, _s, _d = bq.entries(events=[ev(depth=20.0, mag=7.5)])
        deep, _s2, _d2 = bq.entries(events=[ev(depth=212.0, mag=7.5)])
        self.assertTrue(shallow and deep)
        self.assertLess(max(e["conf"] for _i, e in deep), max(e["conf"] for _i, e in shallow))
        self.assertLess(bq.CONF_SLAB, bq.CONF_SHALLOW)

    def test_the_entry_says_the_model_is_out_of_class(self):
        out, _s, _d = bq.entries(events=[ev(depth=212.0, mag=7.5)])
        self.assertIn("outside", out[0][1]["v"])


class ShakeMapIsASecondOpinion(SimpleTestCase):
    def test_agreement_raises_confidence_and_disagreement_lowers_it(self):
        v = bq.shaking(73.588, 34.539, 26.0, 7.6)
        mine = float(np.nanmax(v))
        agree, _s, _d = bq.entries(events=[ev(mmi=mine + 0.3)])
        differ, _s2, _d2 = bq.entries(events=[ev(mmi=mine + 3.0)])
        self.assertGreater(max(e["conf"] for _i, e in agree),
                           max(e["conf"] for _i, e in differ))

    def test_it_is_quoted_so_the_operator_can_see_both_numbers(self):
        out, _s, _d = bq.entries(events=[ev(mmi=8.2)])
        self.assertIn("ShakeMap", out[0][1]["v"])

    def test_confidence_is_never_certain(self):
        out, _s, _d = bq.entries(events=[ev(mmi=7.8)])
        for _i, e in out:
            self.assertLessEqual(e["conf"], 0.95, "a 0.8-1.2 MMI sigma is never certainty")


class TheTsunamiLaneIsAScreenAndSaysSo(SimpleTestCase):
    def test_a_makran_event_raises_the_coastal_districts(self):
        out, _s, diag = bq.entries(events=[ev(lon=63.0, lat=24.5, depth=20.0, mag=7.8,
                                              tsunami=1, place="off Makran")])
        tsu = [(i, e) for i, e in out if e["h"] == "tsunami"]
        self.assertTrue(tsu)
        self.assertEqual(diag["tsunami"], 1)
        meta = dr.districts_meta()
        names = {meta[i]["name"] for i, _e in tsu}
        self.assertIn("Gwadar", names)
        self.assertNotIn("Lahore", names, "a tsunami screen must not reach inland districts")

    def test_it_never_reaches_severe(self):
        out, _s, _d = bq.entries(events=[ev(lon=63.0, lat=24.5, depth=10.0, mag=9.0, tsunami=1)])
        for _i, e in out:
            if e["h"] == "tsunami":
                self.assertLessEqual(e["lvl"], bq.TSU_LEVEL_MAX)
        self.assertLess(bq.TSU_LEVEL_MAX, 4, "only the warning agency may say a wave is coming")

    def test_the_text_refuses_to_call_itself_a_warning(self):
        out, _s, _d = bq.entries(events=[ev(lon=63.0, lat=24.5, depth=20.0, mag=7.8, tsunami=1)])
        txt = [e["v"] for _i, e in out if e["h"] == "tsunami"][0]
        self.assertIn("SCREEN", txt)
        self.assertIn("PMD", txt)

    def test_a_deep_offshore_earthquake_does_not_raise_it(self):
        out, _s, diag = bq.entries(events=[ev(lon=63.0, lat=24.5, depth=300.0, mag=8.0, tsunami=1)])
        self.assertEqual(diag["tsunami"], 0, "too deep to move enough sea floor")
        self.assertFalse([e for _i, e in out if e["h"] == "tsunami"])

    def test_an_inland_earthquake_does_not_raise_it(self):
        out, _s, diag = bq.entries(events=[ev(lon=73.588, lat=34.539, mag=7.8, tsunami=0)])
        self.assertEqual(diag["tsunami"], 0)

    def test_the_coast_list_is_the_one_the_sea_lane_already_curated(self):
        from .board_coastal import COAST
        want = {n for _p, _lon, _lat, names in COAST for n in names}
        meta = dr.districts_meta()
        got = {meta[i]["name"] for i in bq._coast_districts()}
        self.assertEqual(got, want & {d["name"] for d in meta},
                         "the two sea lanes must not disagree about which districts are coastal")


class TheCacheKeyCarriesTheWindow(SimpleTestCase):
    """CachedJsonClient keys on its `key` argument and IGNORES params, and it writes through to
    disk. A window that lived only in the params was answered with the previous window's
    records - measured: a 24 h call followed by a 60-day call returned the 24 h answer."""

    def test_two_windows_ask_under_two_different_keys(self):
        seen = []

        class FakeClient:
            def get(self, key, path, params=None, **kw):
                seen.append((key, params.get("starttime")))
                return {"features": []}, {"fetched_at": 0}

        from . import board_inbox
        real = board_inbox.usgs_client
        board_inbox.usgs_client = FakeClient()
        try:
            bq.recent(hours=24)
            bq.recent(hours=24 * 60)
        finally:
            board_inbox.usgs_client = real
        self.assertEqual(len(seen), 2)
        self.assertNotEqual(seen[0][0], seen[1][0],
                            "both windows asked under one cache key, so the second got the first's answer")
        self.assertNotEqual(seen[0][1], seen[1][1], "and they must really ask for different windows")

    def test_the_key_still_resolves_to_the_usgs_ttl(self):
        """The client reads its TTL from the part of the key before the colon."""
        from .board_inbox import usgs_client
        self.assertIn("usgs", usgs_client.ttl_seconds)


class TheLaneIsWiredIntoTheBoardHonestly(SimpleTestCase):
    def test_both_hazards_are_declared(self):
        for h in ("quake", "tsunami"):
            self.assertIn(h, db.HAZARDS)
            self.assertIn(h, db.HAZARD_SOURCES)
            self.assertIn(h, db.MAPPINGS)

    def test_the_declared_source_ids_are_the_ones_emitted(self):
        """The promise board_quake's SOURCE_IDS makes to tests_decision_board's scan."""
        _out, rows, _d = bq.entries(events=[ev()])
        self.assertEqual({r["id"] for r in rows}, set(bq.SOURCE_IDS))

    def test_shaking_is_observed_so_it_is_not_capped_like_a_forecast(self):
        for h in ("quake", "tsunami"):
            self.assertIn(h, db.SOURCE_SETS_OWN_HORIZON)

    def test_every_entry_is_dated_today_because_it_already_happened(self):
        out, _s, _d = bq.entries(events=[ev()])
        for _i, e in out:
            self.assertEqual(e["day"], 0, "this is a record of what the ground did, not a forecast")

    def test_a_quiet_day_still_reports_a_source_row(self):
        out, rows, diag = bq.entries(events=[])
        self.assertEqual(out, [])
        self.assertEqual(diag["events"], 0)
        self.assertEqual(rows[0]["state"], "ok", "no earthquakes is working, not broken")
