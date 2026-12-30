"""The ratable local road network: OpenStreetMap trunk/primary/secondary/tertiary roads.

Three things here are worth protecting with tests, and everything below is one of them:

  1. the local network and the national one must be rated by the SAME rule. The whole claim of
     this feature is that a provincial road is judged by identical thresholds, so a single place
     decides a road level (district_reports._point_levels) and both networks call it;
  2. the two must never be MERGED. The national table's N- and M- codes are official and an OSM
     name is a community name; a card that added them into one total could not say which it was
     quoting, and the national figures the district reports print would change silently;
  3. the network being absent must change nothing. It is built by hand from a 160 MB extract, so
     until that has been run every path has to return the old answer rather than fail.
"""
import numpy as np
from django.test import SimpleTestCase

from . import board_susceptibility as bs
from . import district_reports as dr
from . import osm_road_points as orp


class OnlyThroughTrafficClassesAreRated(SimpleTestCase):
    def test_link_roads_fold_into_their_own_class(self):
        for c in orp.KEEP:
            self.assertEqual(orp._base_class(c), c)
            self.assertEqual(orp._base_class(f"{c}_link"), c)

    def test_the_last_mile_is_drawn_but_never_rated(self):
        """residential, service, unclassified and track are the great majority of the 626,872 km.
        Sampling them would multiply the point set by more than six for no new information: a 25 km
        forecast cell says nothing different about them than about the road they hang off."""
        for c in ("residential", "service", "unclassified", "living_street", "track", "road",
                  "footway", "path", "motorway"):
            self.assertIsNone(orp._base_class(c), c)
        # ... and they are still counted, by osm_roads.py, which does keep them.
        from . import osm_roads
        for c in ("residential", "service", "track", "tertiary"):
            self.assertIn(c, osm_roads.ROAD_CLASSES)

    def test_motorways_are_left_to_the_national_table_on_purpose(self):
        """A motorway is already in the GCOP table with its official M- code. Taking OSM's copy
        too would draw the same road twice and count it twice."""
        self.assertNotIn("motorway", orp.KEEP)
        self.assertIsNone(orp._base_class("motorway_link"))

    def test_tertiary_is_on_because_the_question_changed_from_reach_to_depth(self):
        """Measured 14 Dec 2026, when reach was the question: trunk+primary+secondary already
        reached 163/163 districts, so tertiary bought 2.3x the points for zero extra reach and
        was left off. Measured 29 Dec 2026, when DEPTH became the question - the alert sheets
        now name the individual stretches a hazard reaches, and the fog belt is flat, densely
        roaded Punjab where a tertiary road carries real traffic - it takes the national
        network's 25.7% of all vehicle road instead of 10.7%, 161,159 km of 627,623 km, and
        still fits under the ceiling.

        What must NOT change either way is the code. A stored `cls` array has to keep meaning
        the same thing across a rebuild, so the codes stay in the same order whatever is kept."""
        self.assertIn("tertiary", orp.KEEP)
        self.assertIn("tertiary", orp.CLASSES)
        self.assertEqual(orp._base_class("tertiary"), "tertiary")
        self.assertEqual(orp.CLASS_CODE["tertiary"], 3)
        self.assertEqual([orp.CLASS_CODE[c] for c in orp.KEEP], [0, 1, 2, 3],
                         "the codes must stay stable whatever is sampled")

    def test_the_classes_below_tertiary_are_still_refused(self):
        """Unclassified, residential and service are where 2.3 million points and 466,000 km
        live. They are also where a road is a lane between fields, which a 25 km forecast cell
        cannot say anything useful about."""
        for c in ("unclassified", "residential", "service", "track", "living_street"):
            self.assertNotIn(c, orp.KEEP)
            self.assertIsNone(orp._base_class(c))

    def test_every_kept_class_has_a_label_an_operator_would_recognise(self):
        for c in orp.KEEP:
            self.assertIn(c, orp.CLASS_LABEL)
            self.assertGreater(len(orp.CLASS_LABEL[c]), 4)


class TheTwoNetworksAreSampledTheSameWay(SimpleTestCase):
    def test_the_step_is_the_national_networks_own(self):
        """Different steps would mean the kilometres of one network could not be added to, or
        compared with, the other's without reweighting every point."""
        self.assertEqual(orp.STEP_KM, dr.ROAD_STEP_KM)

    def test_resampling_conserves_length_and_splits_long_segments(self):
        # A degree of longitude at 30 N is about 96 km, so this leg is far longer than the step.
        pts = [(70.0, 30.0), (71.0, 30.0)]
        lon, lat, km = orp._resample(pts)
        self.assertGreater(len(lon), 150, "a ~96 km leg must become many 0.5 km points")
        self.assertAlmostEqual(float(km.sum()), 1.0 * 111.32 * np.cos(np.radians(30.0)), places=2)
        self.assertTrue(np.all(np.diff(lon) > 0), "points must follow the way, in order")
        self.assertTrue(np.all(km > 0))

    def test_a_single_node_way_is_refused_not_guessed(self):
        self.assertEqual(orp._resample([(70.0, 30.0)]), (None, None, None))

    def test_a_short_way_still_becomes_one_point(self):
        lon, lat, km = orp._resample([(70.0, 30.0), (70.001, 30.0)])
        self.assertEqual(len(lon), 1)
        self.assertLess(float(km.sum()), 0.2)


class RoadsAreGroupedTheWayAnOperatorNamesThem(SimpleTestCase):
    def test_the_ref_wins_because_that_is_what_is_said_out_loud(self):
        self.assertEqual(orp._road_key("N-35", "Karakoram Highway", "trunk"), ("ref", "N-35", "trunk"))
        self.assertEqual(orp._road_key(" N-35 ;N-15 ", "", "trunk"), ("ref", "N-35", "trunk"))

    def test_the_name_is_used_when_there_is_no_ref(self):
        self.assertEqual(orp._road_key("", "Skardu Road", "secondary"), ("name", "Skardu Road", "secondary"))

    def test_a_way_with_neither_is_not_joined_to_every_other_one(self):
        """Grouping all unnamed ways together would make one impossible country-long 'road'."""
        self.assertIsNone(orp._road_key("", "", "tertiary"))
        self.assertIsNone(orp._road_key(None, None, "tertiary"))

    def test_two_classes_with_the_same_ref_stay_apart(self):
        a = orp._road_key("N-5", "", "trunk")
        b = orp._road_key("N-5", "", "primary")
        self.assertNotEqual(a, b)


class TheRefComesOutOfTheTagsNotOutOfAField(SimpleTestCase):
    """GDAL's OSM driver gives the `lines` layer only osm_id, name, highway, waterway, aerialway,
    barrier, man_made, z_order and other_tags. Asking it for "ref" returns an empty string for
    EVERY way, which silently threw away the one identifier an operator says out loud - measured
    on the 14 Dec 2026 extract, 772 of 2,556 sampled trunk/primary/secondary ways carry a ref."""

    def test_the_hstore_is_parsed(self):
        got = dict(orp._TAGS.findall('"oneway"=>"yes","ref"=>"N-5"'))
        self.assertEqual(got["ref"], "N-5")
        self.assertEqual(got["oneway"], "yes")

    def test_an_empty_or_absent_tag_string_is_not_an_error(self):
        self.assertEqual(dict(orp._TAGS.findall("")), {})

    def test_a_urdu_only_name_falls_back_to_the_latin_one(self):
        """A name read out over a radio and typed into a situation report has to be legible to the
        person typing it. Where OSM carries both, the Latin form is the useful one."""
        self.assertIsNone(orp._LATIN.search("\u06af\u0631\u06cc\u0646\u0688 \u0679\u0631\u0646\u06a9 \u0631\u0648\u0691"))
        self.assertIsNotNone(orp._LATIN.search("Grand Trunk Road"))
        # ... and a name that is ALREADY Latin is kept, not replaced by an alias.
        self.assertIsNotNone(orp._LATIN.search("Multan Road"))


class AnAbsentNetworkChangesNothing(SimpleTestCase):
    def test_points_returns_none_and_never_builds(self):
        real = orp._path
        orp._S["data"] = None
        try:
            orp._path = lambda: "D:/does/not/exist/_osm_road_points_v1.npz"
            self.assertIsNone(orp.points())
        finally:
            orp._path = real
            orp._S["data"] = None

    def test_the_report_asks_for_levels_and_accepts_none(self):
        real = orp.points
        try:
            orp.points = lambda: None
            self.assertIsNone(dr.osm_road_levels("ecmwf_snowfall", [np.zeros((4, 4), np.float32)]))
        finally:
            orp.points = real

    def test_an_unknown_report_key_has_no_local_levels_either(self):
        self.assertIsNone(dr.osm_road_levels("ecmwf_cloud_cover", [np.zeros((4, 4), np.float32)]))

    def test_the_board_block_is_empty_rather_than_broken(self):
        self.assertEqual(bs._local(None, None, None, [], [], "Swat", 7, 0), {})
        self.assertEqual(bs._local_from_report({}, 0, 7, "Swat", bs.LANES["snow"], [], [], []), {})


class BothNetworksAreRatedByTheSameRule(SimpleTestCase):
    """If this ever stops holding, a provincial road and a national highway are being judged by two
    different standards, and the figure on the card becomes meaningless."""

    def test_the_same_values_and_ground_give_the_same_levels(self):
        spec = dr.ROAD_SPECS["ecmwf_snowfall"]
        vals = [np.array([0.0, 2.0, 7.0, 12.0, 25.0], np.float32),
                np.array([0.0, 20.0, 7.0, 12.0, 25.0], np.float32),
                np.array([0.0, 20.0, 7.0, 12.0, 25.0], np.float32)]
        ls = np.array([0, 0, 3, 3, 3], np.int8)
        av = np.array([0, 3, 2, 1, 3], np.int8)
        a = dr._point_levels("ecmwf_snowfall", spec, vals, ls, av, None)
        b = dr._point_levels("ecmwf_snowfall", spec, vals, ls, av, None)
        for (lv1, ad1, _), (lv2, ad2, _) in zip(a, b):
            np.testing.assert_array_equal(lv1, lv2)
            np.testing.assert_array_equal(ad1, ad2)
        # ... and the levels really are the published bands, not something invented here.
        np.testing.assert_array_equal(a[0][0], np.array([0, 1, 2, 3, 4], np.int8))

    def test_the_snow_slide_advisory_still_needs_ground_as_well_as_snow(self):
        spec = dr.ROAD_SPECS["ecmwf_snowfall"]
        heavy = [np.full(3, 40.0, np.float32)] * 3
        av = np.array([0, 2, 3], np.int8)
        lv, adv, _ = dr._point_levels("ecmwf_snowfall", spec, heavy, np.zeros(3, np.int8), av, None)[2]
        self.assertEqual(int(adv[0]), 0, "no release ground means no advisory, however much snow")
        self.assertGreaterEqual(int(adv[1]), 1)
        self.assertEqual(int(adv[2]), 2)

    def test_the_level_rule_lives_in_exactly_one_place(self):
        """Both callers must go through _point_levels, or the two can drift apart."""
        import inspect
        src = inspect.getsource(dr.road_impacts)
        self.assertIn("_point_levels(", src)
        self.assertNotIn("np.searchsorted(np.asarray(spec[\"bounds\"]", src)
        self.assertIn("_point_levels(", inspect.getsource(dr.osm_road_levels))


class TheLocalNetworkIsNeverFoldedIntoTheNationalFigures(SimpleTestCase):
    """A fake local network of two roads in district 7, so the board block can be exercised
    without a 160 MB extract or an Earth Engine call."""

    def _fake(self, n=10, district=7):
        d = np.full(n, district, np.int32)
        return {
            "lon": np.linspace(72.0, 72.09, n).astype(np.float32),
            "lat": np.linspace(35.0, 35.09, n).astype(np.float32),
            "km": np.full(n, 0.5, np.float32),
            "road": np.array([0] * (n // 2) + [1] * (n - n // 2), np.int32),
            "cls": np.array([0] * (n // 2) + [2] * (n - n // 2), np.int8),
            "district": d,
            "elev": np.full(n, 2500.0, np.float32),
            "slope": np.full(n, 22.0, np.float32),
            "av_class": np.array([0, 0, 2, 3, 3] + [0] * (n - 5), np.int8),
            "ls_class": np.array([1, 1, 3, 3, 3] + [1] * (n - 5), np.int8),
            "place": np.full(n, 0, np.int32),
            "places": ["Shigar"],
            "roads": [{"code": "S-1", "name": "Skardu-Shigar Road", "kind": "trunk",
                       "named": "ref", "km": 2.5},
                      {"code": "", "name": "Shigar Valley Road", "kind": "secondary",
                       "named": "name", "km": 2.5}],
            "meta": {"step_km": 0.5, "total_km": 1234.5, "points": n},
        }

    def test_every_local_feature_says_which_network_it_came_from(self):
        Q = self._fake()
        lv = np.array([2] * 5 + [3] * 5, np.int8)
        out = bs._local(Q, lv, np.zeros(10, np.int8), dr.ROAD_SPECS["ecmwf_snowfall"]["labels"],
                        dr.ROAD_COLORS, "Shigar", 7, 0)
        feats = out["local"]["roads"]["features"]
        self.assertTrue(feats)
        for f in feats:
            self.assertEqual(f["properties"]["net"], "osm",
                             "a community name must never be presentable as an official one")

    def test_only_the_rated_stretches_are_sent_because_the_rest_is_already_drawn(self):
        """The board draws the whole OpenStreetMap network underneath from vector tiles, so a grey
        copy of an unaffected local road is payload for nothing."""
        Q = self._fake()
        lv = np.array([0, 0, 0, 0, 0, 2, 2, 2, 2, 2], np.int8)
        out = bs._local(Q, lv, np.zeros(10, np.int8), dr.ROAD_SPECS["ecmwf_snowfall"]["labels"],
                        dr.ROAD_COLORS, "Shigar", 7, 0)
        feats = out["local"]["roads"]["features"]
        self.assertTrue(feats)
        for f in feats:
            self.assertGreaterEqual(int(f["properties"]["lv"]), 1)
        self.assertTrue(out["local"]["drawn_only_rated"])
        # ... and the kilometres still count the WHOLE local network, not only what is drawn.
        self.assertEqual(out["local"]["stats"]["km_network"], 5.0)
        self.assertEqual(out["local"]["stats"]["km_affected"], 2.5)

    def test_a_quiet_day_draws_no_local_line_at_all(self):
        Q = self._fake()
        out = bs._local(Q, np.zeros(10, np.int8), np.zeros(10, np.int8),
                        dr.ROAD_SPECS["ecmwf_snowfall"]["labels"], dr.ROAD_COLORS, "Shigar", 7, 0)
        self.assertEqual(out["local"]["roads"]["features"], [])
        self.assertEqual(out["local"]["stats"]["km_network"], 5.0)

    def test_there_is_a_ceiling_on_how_many_stretches_one_card_draws(self):
        self.assertGreater(bs.LOCAL_MAX_FEATURES, 50)
        self.assertLess(bs.LOCAL_MAX_FEATURES, 5000)

    def test_the_national_only_fields_are_dropped_rather_than_served_as_zero(self):
        """km_motorway and km_highway mean nothing for this network. Serving them as 0.0 would
        read as 'no motorway here', which is a claim about the NHA table, not about OSM."""
        Q = self._fake()
        out = bs._local(Q, np.full(10, 2, np.int8), np.zeros(10, np.int8),
                        dr.ROAD_SPECS["ecmwf_snowfall"]["labels"], dr.ROAD_COLORS, "Shigar", 7, 0)
        st = out["local"]["stats"]
        self.assertNotIn("km_motorway", st)
        self.assertNotIn("km_highway", st)
        self.assertEqual(st["km_network"], 5.0)
        self.assertEqual(st["km_affected"], 5.0)

    def test_the_kilometres_are_split_by_the_class_an_operator_recognises(self):
        Q = self._fake()
        out = bs._local(Q, np.full(10, 2, np.int8), np.zeros(10, np.int8),
                        dr.ROAD_SPECS["ecmwf_snowfall"]["labels"], dr.ROAD_COLORS, "Shigar", 7, 0)
        by = {k["kind"]: k for k in out["local"]["by_kind"]}
        self.assertEqual(set(by), {"trunk", "secondary"},
                         "only the classes actually present may appear")
        self.assertEqual(by["trunk"]["km"], 2.5)
        self.assertEqual(by["secondary"]["km"], 2.5)
        self.assertEqual(by["trunk"]["km_affected"], 2.5)

    def test_a_district_the_local_network_does_not_reach_says_zero_not_nothing(self):
        Q = self._fake(district=9)
        out = bs._local(Q, np.zeros(10, np.int8), np.zeros(10, np.int8),
                        dr.ROAD_SPECS["ecmwf_snowfall"]["labels"], dr.ROAD_COLORS, "Swat", 7, 0)
        self.assertEqual(out["local"]["km_network"], 0.0)
        self.assertEqual(out["local"]["roads"]["features"], [])
        self.assertIsNone(out["local"]["stats"])

    def test_a_stale_level_array_is_refused_rather_than_misaligned(self):
        """If a report was built against an older vintage of the network, indexing one array with
        the other's positions would silently rate the wrong roads."""
        Q = self._fake(n=10)
        real = orp.points
        try:
            orp.points = lambda: Q
            doc = {"_osm_road_levels": [(np.zeros(4, np.int8), np.zeros(4, np.int8))]}
            self.assertEqual(
                bs._local_from_report(doc, 0, 7, "Shigar", bs.LANES["snow"],
                                      dr.ROAD_SPECS["ecmwf_snowfall"]["labels"],
                                      dr.ROAD_COLORS, dr.ROAD_SPECS["ecmwf_snowfall"]["labels"]),
                {})
        finally:
            orp.points = real

    def test_the_snow_slide_lane_colours_the_local_lines_by_the_advisory_too(self):
        Q = self._fake()
        lv = np.full(10, 3, np.int8)
        adv = np.array([0, 0, 2, 2, 1] + [0] * 5, np.int8)
        real = orp.points
        try:
            orp.points = lambda: Q
            doc = {"_osm_road_levels": [(lv, adv)]}
            out = bs._local_from_report(doc, 0, 7, "Shigar", bs.LANES["avalanche"],
                                        dr.ROAD_SPECS["ecmwf_snowfall"]["labels"],
                                        dr.ROAD_COLORS, dr.ROAD_SPECS["ecmwf_snowfall"]["labels"])
        finally:
            orp.points = real
        labels = {f["properties"]["lvl"] for f in out["local"]["roads"]["features"]}
        self.assertTrue(labels <= set(dr.ADVISORY), labels)
        # ... and the amount is carried beside it, as it is on the national lines.
        amts = {f["properties"]["amtl"] for f in out["local"]["roads"]["features"]}
        self.assertEqual(amts, {dr.ROAD_SPECS["ecmwf_snowfall"]["labels"][3]})


class TheTerrainCacheSurvivesAChangeToGrouping(SimpleTestCase):
    """Measured the hard way, 14 Dec 2026: sorting the points by road BEFORE sampling terrain made
    the cache key depend on how ways are joined into named roads, so fixing the `ref` lookup
    re-ran a 472-second Earth Engine job over geography that had not moved an inch."""

    def test_geometry_returns_way_order_and_build_sorts_afterwards(self):
        import inspect
        g = inspect.getsource(orp.geometry)
        self.assertNotIn("np.argsort", g, "geometry must not reorder: that is the cache key")
        b = inspect.getsource(orp.build)
        self.assertIn("_terrain_cached", b)
        self.assertIn("np.argsort", b)
        self.assertLess(b.index("_terrain_cached"), b.index("np.argsort"),
                        "terrain must be sampled BEFORE the grouping sort, or the cache is lost")

    def test_the_sort_is_applied_to_the_terrain_too(self):
        """Sorting the coordinates but not the terrain would attach every point's height and slope
        to a different point - silently, and wrongly."""
        import inspect
        b = inspect.getsource(orp.build)
        self.assertIn("terrain = {k: np.asarray(v)[order] for k, v in terrain.items()}", b)


class ItRefusesABuildThatWouldBeTooBig(SimpleTestCase):
    def test_there_is_a_ceiling_and_it_is_not_absurd(self):
        """Measured 29 December 2026 with tertiary on: 1,404,184 ways read, 97,608 kept, 13,521
        roads, 361,953 points. That is more than a kilometres-divided-by-step estimate predicts
        (322,318), because each way is sampled along its OWN length and keeps a point at both
        ends - so the ceiling has to be checked against the build, not against the estimate."""
        self.assertGreater(orp.MAX_POINTS, 361_953, "the measured build must fit under it")
        self.assertGreater(orp.MAX_POINTS, 361_953 * 1.25,
                           "and with room for a newer extract, or the next rebuild is refused")
        self.assertLess(orp.MAX_POINTS, 2_000_000,
                        "but still below the all-classes build this guard exists to refuse")

    def test_the_module_says_where_its_terrain_comes_from(self):
        text = " ".join(orp.SOURCES)
        self.assertIn("OpenStreetMap", text)
        self.assertIn("ODbL", text)
        self.assertIn("SRTM 90 m", text)
        self.assertIn("identical rules", text)


class ALongTerrainJobSurvivesAThrottle(SimpleTestCase):
    """Earth Engine puts a noncommercial project into Restricted Mode when it exceeds its
    concurrency limit, and then refuses whole requests rather than queueing them. Measured 29
    December 2026 on the tertiary rebuild: the SDK's own five quick retries ran out on one batch
    of 65 and the whole job died, losing every batch already fetched. A build this long must not
    be all-or-nothing."""

    def test_a_throttle_is_waited_out_in_minutes_not_seconds(self):
        self.assertGreaterEqual(dr.TERRAIN_TRIES, 5)
        self.assertGreaterEqual(dr.TERRAIN_WAIT_S, 10)
        total = sum(dr.TERRAIN_WAIT_S * 2 ** i for i in range(dr.TERRAIN_TRIES - 1))
        self.assertGreater(total, 300, "a batch must be able to wait out a multi-minute throttle")
        self.assertLess(total, 3600, "but not hold a build open for an hour on one batch")

    def test_every_wording_earth_engine_uses_for_a_rate_limit_is_recognised(self):
        for msg in ("Too Many Requests: Exceeded Earth Engine concurrency limit. Your project "
                    "is in Restricted Mode.",
                    "Earth Engine capacity exceeded: too many requests",
                    "429 Resource has been exhausted",
                    "Quota exceeded for quota metric",
                    "Rate limit exceeded"):
            self.assertTrue(dr._is_throttle(Exception(msg)), msg)

    def test_a_fault_that_will_not_heal_is_raised_at_once(self):
        # Waiting ten minutes to rediscover a typo'd asset id helps nobody.
        for msg in ("Image.load: Asset 'CGIAR/SRTM90_V5' not found.",
                    "Invalid GeoJSON geometry",
                    "Caller does not have required permission",
                    "Request had invalid authentication credentials"):
            self.assertFalse(dr._is_throttle(Exception(msg)), msg)

    def test_a_bigger_network_asks_earth_engine_for_less_at_once(self):
        """The limit is on CONCURRENCY, so the fix for a job that provokes it is fewer workers,
        not smaller batches - a batch is one request either way."""
        self.assertLess(dr.TERRAIN_WORKERS_BIG, dr.TERRAIN_WORKERS)
        self.assertGreater(dr.TERRAIN_BIG, 155_163, "the old network must not be slowed down")
        self.assertLess(dr.TERRAIN_BIG, 361_953, "the new one must be")
