"""The inbox merges four overlapping feeds into one row per incident. These check the merge
itself - with made-up records, never the live feeds - plus the per-hazard cutoffs and the one
distinction the whole design rests on: a warning is not an event.
"""
import io
import os
import re
from datetime import datetime, timedelta, timezone

from django.test import SimpleTestCase

from . import board_inbox as bi

_JS = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                   "frontend", "src", "modules", "decision-board.js")
T0 = datetime(2026, 12, 15, 10, 0, 0, tzinfo=timezone.utc)


def rec(feed, kind="earthquake", t=T0, lat=34.0, lon=73.0, mag=5.0, **kw):
    d = {"feed": feed, "via": None, "kind": kind, "t": t, "updated": t,
         "lat": lat, "lon": lon, "mag": mag, "title": f"{kind} from {feed}",
         "where": "", "lvl": 2, "url": None}
    d.update(kw)
    return d


class TheMergeFindsTheSameEventInDifferentFeeds(SimpleTestCase):
    def test_one_earthquake_three_feeds_becomes_one_row_naming_all_three(self):
        """The whole point: USGS, GDACS and the aggregator all see one quake. The room must be
        told once, and told that three sources agree."""
        groups = bi._merge([
            rec("USGS"),
            rec("GDACS", t=T0 + timedelta(seconds=40), lat=34.2, lon=73.1, mag=5.2),
            rec("World Natural Disasters", t=T0 + timedelta(seconds=70), mag=None, via="emsc"),
        ])
        self.assertEqual(len(groups), 1)
        out = bi._present(groups[0])
        self.assertEqual(out["n_sources"], 3)
        # The primary agency speaks for the event; the aggregator says whom it was quoting.
        self.assertEqual(out["src"], "USGS")
        self.assertEqual(out["feeds"][0], "USGS")
        self.assertIn("World Natural Disasters (quoting emsc)", out["feeds"])

    def test_the_merge_is_transitive(self):
        """A matches B and B matches C, but A and C are 80 s apart - over the 90 s window only
        because they sit at opposite ends of it. Union-find still makes one event of all three."""
        groups = bi._merge([
            rec("USGS", t=T0),
            rec("World Natural Disasters", t=T0 + timedelta(seconds=85)),
            rec("GDACS", t=T0 + timedelta(seconds=170)),
        ])
        self.assertEqual(len(groups), 1)
        self.assertEqual(bi._present(groups[0])["n_sources"], 3)

    def test_two_quakes_far_apart_in_time_or_space_stay_two_rows(self):
        far = bi._merge([rec("USGS"), rec("GDACS", lat=34.0, lon=80.0)])      # ~640 km
        self.assertEqual(len(far), 2)
        late = bi._merge([rec("USGS"), rec("GDACS", t=T0 + timedelta(minutes=10))])
        self.assertEqual(len(late), 2)

    def test_a_different_magnitude_is_a_different_earthquake(self):
        """Same minute, same place, magnitudes 5.0 and 6.4: two events, not one record twice.
        This is the guard that keeps a big aftershock from being swallowed by its mainshock."""
        self.assertEqual(len(bi._merge([rec("USGS", mag=5.0), rec("GDACS", mag=6.4)])), 2)

    def test_a_magnitude_only_one_feed_publishes_does_not_block_the_merge(self):
        """The aggregator usually carries no magnitude. Refusing to merge on a field one side
        never publishes would defeat the whole exercise - time and distance still have to hold."""
        self.assertEqual(len(bi._merge([rec("USGS", mag=5.0), rec("World Natural Disasters", mag=None)])), 1)

    def test_one_feed_repeating_itself_is_never_merged(self):
        """Two records from the SAME feed are that feed's business. Merging them would hide a
        real pair of events behind one source's bookkeeping."""
        self.assertEqual(len(bi._merge([rec("USGS"), rec("USGS")])), 2)

    def test_different_hazards_in_the_same_place_are_never_merged(self):
        self.assertEqual(len(bi._merge([rec("USGS", kind="earthquake"), rec("GDACS", kind="flood")])), 2)

    def test_a_flood_gets_the_slower_window_an_earthquake_does_not(self):
        """A flood has no origin time to the second - feeds carry the day it was noticed - so
        six hours apart is one flood but would be two earthquakes."""
        t2 = T0 + timedelta(hours=6)
        self.assertEqual(len(bi._merge([rec("USGS", kind="flood", t=t2 - timedelta(hours=6)),
                                        rec("GDACS", kind="flood", t=t2)])), 1)
        self.assertEqual(len(bi._merge([rec("USGS", t=t2 - timedelta(hours=6)),
                                        rec("GDACS", t=t2)])), 2)

    def test_a_record_with_no_time_is_never_merged_away(self):
        """No timestamp, no claim. Guessing would be worse than two rows."""
        self.assertEqual(len(bi._merge([rec("USGS"), rec("GDACS", t=None, updated=None)])), 2)

    def test_the_worst_level_any_source_called_it_is_the_one_shown(self):
        out = bi._present(bi._merge([rec("USGS", lvl=1), rec("GDACS", lvl=4)])[0])
        self.assertEqual(out["lvl"], 4)


class TheBlockingKeepsItCheap(SimpleTestCase):
    def test_a_record_is_entered_against_the_day_either_side(self):
        """An event at 23:58 and the same event at 00:03 fall on different calendar days. Without
        the overlap the blocking key itself would hide the duplicate."""
        late = datetime(2026, 12, 15, 23, 58, tzinfo=timezone.utc)
        self.assertEqual(len(bi._merge([rec("USGS", t=late),
                                        rec("GDACS", t=late + timedelta(seconds=60))])), 1)

    def test_blocking_compares_a_small_fraction_of_all_possible_pairs(self):
        """Blocking is the efficiency step, not a nicety: this runs on every board build.

        Measured 16 December 2026 at the live scale (about 160 records over 3 days from the
        three feeds) it compares 13.8% of all pairs, and the saving GROWS with the set -
        4.5% at 600 records over a fortnight, 2.2% at 1,200 over a month - which is the
        sub-quadratic behaviour the whole point of blocking (Christen 2012). The bound here is
        set well clear of the measurement so an ordinary change does not trip it.
        """
        kinds = ["earthquake", "flood", "cyclone", "wildfire", "volcano", "drought", "storm"]
        for n, days, bound in ((160, 3, 0.25), (600, 14, 0.10)):
            recs = [rec("USGS" if i % 2 else "GDACS", kind=kinds[i % len(kinds)],
                        t=T0 + timedelta(days=(i * days) // n, seconds=i * 37))
                    for i in range(n)]
            seen = set()
            for idx in bi._blocks(recs).values():
                for a in range(len(idx)):
                    for b in range(a + 1, len(idx)):
                        i, j = idx[a], idx[b]
                        seen.add((i, j) if i < j else (j, i))
            share = len(seen) / (n * (n - 1) / 2)
            self.assertLess(share, bound, f"{n} records: blocking compared {share:.1%} of all pairs")

    def test_the_day_overlap_never_compares_a_pair_twice(self):
        """Every record is entered against three day-buckets, so without a guard a pair inside
        the same kind would be compared two or three times over."""
        src = io.open(bi.__file__, encoding="utf-8").read()
        merge = src[src.index("def _merge("):src.index("def _present(")]
        self.assertIn("seen", merge)
        self.assertIn("if pair in seen:", merge)


class HowLongAHazardStaysNews(SimpleTestCase):
    def test_every_hazard_the_inbox_can_name_has_its_own_window(self):
        for kind in {k for _, k in bi._TYPE_WORDS} | {"other"}:
            self.assertIn(kind, bi.LIVE_DAYS, f"{kind} has no retention window")

    def test_the_windows_are_ordered_the_way_the_hazards_actually_last(self):
        """A flat cut-off was measured against GDACS's own regional list and was absurd either
        way - 3 days kept 1 of 41 alerts, 90 days kept cyclones seven weeks dead."""
        self.assertLess(bi.LIVE_DAYS["earthquake"], bi.LIVE_DAYS["cyclone"])
        self.assertLess(bi.LIVE_DAYS["cyclone"], bi.LIVE_DAYS["flood"])
        self.assertLess(bi.LIVE_DAYS["flood"], bi.LIVE_DAYS["drought"])
        self.assertEqual(bi.LIVE_DAYS["drought"], bi.LIVE_DAYS["volcano"])

    def test_an_old_quake_is_dropped_while_an_old_drought_is_kept(self):
        old = datetime.now(timezone.utc) - timedelta(days=30)
        self.assertFalse(bi._still_live(rec("USGS", kind="earthquake", t=old, updated=old)))
        self.assertTrue(bi._still_live(rec("GDACS", kind="drought", t=old, updated=old)))

    def test_recency_is_the_last_update_not_the_start(self):
        """GDACS lists a drought that began in 2022 and was touched today. It is current."""
        began = datetime.now(timezone.utc) - timedelta(days=1500)
        self.assertTrue(bi._still_live(rec("GDACS", kind="drought", t=began,
                                           updated=datetime.now(timezone.utc))))

    def test_a_record_with_no_time_at_all_is_kept(self):
        self.assertTrue(bi._still_live(rec("GDACS", t=None, updated=None)))


class WarningsAreNotEvents(SimpleTestCase):
    def test_pmd_warnings_survive_the_build_untouched_and_stay_warnings(self):
        """A CAP warning says what is EXPECTED; a GDACS or USGS record says what HAPPENED.
        Collapsing one into the other would claim the event occurred."""
        inbox = [{"t": T0.isoformat(), "src": "PMD", "lvl": 3, "title": "PMD rain warnings in force"}]
        status = []
        # the feeds are not reachable in a test run; build must still return the warning
        meta = bi.build(inbox, status)
        kinds = [x.get("kindly") for x in inbox]
        self.assertIn("warning", kinds)
        warn = next(x for x in inbox if x.get("kindly") == "warning")
        self.assertEqual(warn["title"], "PMD rain warnings in force")
        self.assertEqual(warn["feeds"], ["PMD"])
        self.assertEqual(meta["warnings"], 1)

    def test_a_dead_feed_costs_its_own_rows_and_nothing_else(self):
        """One upstream failing must not empty the inbox or break the build."""
        inbox, status = [], []
        meta = bi.build(inbox, status)
        self.assertEqual(len(status), 3)                 # one row per feed, whatever happened
        for row in status:
            self.assertIn(row["state"], ("ok", "stale", "unavailable"))
        self.assertIn("events", meta)


class TheRegionIsTheOneWorldNaturalDisastersUses(SimpleTestCase):
    def test_a_multi_country_event_is_tested_country_by_country(self):
        """GDACS names every country a long-running event touches, comma-joined. Passed whole it
        matches nothing and falls through to the sea box - which reaches east Africa, so a
        drought in Burundi arrived in a Pakistan operations inbox."""
        src = io.open(bi.__file__, encoding="utf-8").read()
        self.assertIn('str(country or "").split(",")', src)
        body = src[src.index("def _in_region("):src.index("def _from_wnd(")]
        self.assertIn("wnd_in_region", body)             # WND's own function, never a copy of it

    def test_the_sea_box_is_imported_and_not_copied(self):
        src = io.open(bi.__file__, encoding="utf-8").read()
        self.assertIn("from .wnd_hazards import SEA_BBOX", src)
        self.assertNotRegex(src, r"SEA_BBOX\s*=\s*\(")


class TheQuestionPutToGdacs(SimpleTestCase):
    """SEARCH reads `eventlist`, semicolon-joined, and silently ignores
    `eventtypes` - asked for "EQ,TC" it hands back the whole all-hazard list.
    Asking for all six types gives the same answer either way, so this would
    not have shown up until someone narrowed the feed to a subset of hazards
    and quietly got everything. See also tests_gdacs_events.py, which covers
    the six map layers that read the same API."""

    def test_the_types_are_joined_the_way_the_api_reads_them(self):
        self.assertNotIn(",", bi.GDACS_TYPES)
        self.assertEqual(set(bi.GDACS_TYPES.split(";")),
                         {"EQ", "TC", "FL", "DR", "WF", "VO"})

    def test_it_asks_on_the_parameter_the_api_actually_reads(self):
        src = io.open(bi.__file__, encoding="utf-8").read()
        feed = src[src.index("def _from_gdacs("):src.index("def _from_usgs(")]
        # Past the docstring, which names the dead endpoint in order to warn off it.
        feed = feed[feed.index('"""', feed.index('"""') + 3):]
        self.assertIn('"eventlist": GDACS_TYPES', feed)
        self.assertNotIn('"eventtypes"', feed)
        self.assertIn("geteventlist/SEARCH", feed)
        self.assertNotIn("geteventlist/MAP", feed)
        self.assertIn("fromdate", feed)          # explicit bounds, not a default
        self.assertIn("todate", feed)

    def test_freshness_is_still_decided_here_and_not_by_the_window(self):
        """GDACS keeps a long-running alert listed for years - a drought in
        today's feed started in 2022 - so the date window is not what makes
        something news. LIVE_DAYS is."""
        self.assertGreaterEqual(bi.GDACS_WINDOW_DAYS,
                                max(bi.LIVE_DAYS.values()))


class TheTabSaysWhatItDid(SimpleTestCase):
    def test_the_inbox_tab_shows_the_sources_and_the_method(self):
        js = io.open(_JS, encoding="utf-8").read()
        tab = js[js.index("  #inbox() {"):js.index("  #literature() {")]
        self.assertIn("db-ib-src", tab)                       # every source named on the row
        self.assertIn("sources agree", tab)
        self.assertIn("Fellegi", tab)                         # the method, on the tab itself
        self.assertIn("aftershock", tab)                      # and what it cannot do
        self.assertIn("db-lit-head", tab)                     # the shared chrome
        self.assertIn("inboxhome", tab)

    def test_the_level_colours_still_come_from_the_document(self):
        """Hazard and ladder colours are never themed and never written in the stylesheet."""
        js = io.open(_JS, encoding="utf-8").read()
        tab = js[js.index("  #inbox() {"):js.index("  #literature() {")]
        self.assertIn("doc.colors[x.lvl || 0]", tab)
        self.assertNotRegex(tab, r"#[0-9a-fA-F]{6}")
