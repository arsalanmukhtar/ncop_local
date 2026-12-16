"""One inbox, many feeds, every event listed once.

The board's Inbox reads four things that overlap on purpose:

    World Natural Disasters   an aggregator that ALREADY merges USGS, EMSC, GDACS, NASA EONET
                              and FIRMS, NOAA/NWS, the WMO Alert Hub, MeteoAlarm and ReliefWeb
    GDACS                     the EC/UN global disaster alert system, read directly
    USGS                      the realtime earthquake feed, read directly
    PMD                       Pakistan's own warnings, already collected by decision_board._pmd

Reading the aggregator AND two of its own upstreams means the same earthquake arrives three
times. Showing it three times is worse than useless in an operations room: it inflates how much
is happening, and it buries the events that only one source saw. So the feeds are merged into
one event per real-world incident, carrying the list of sources that reported it - which is also
the more useful fact, because three independent sources agreeing is a stronger signal than one.

WHY READ THE UPSTREAMS AT ALL, IF THE AGGREGATOR ALREADY HAS THEM
An aggregator adds latency and can drop or rename things. Reading GDACS and USGS directly gives
the room the primary record - the official alert level, the magnitude, the agency's own link -
and makes "three sources agree" a statement about three sources rather than about one feed's
bookkeeping. Where only the aggregator has an event, it is still shown, and says so.

HOW THE MERGE WORKS, AND WHERE THE RULES COME FROM
This is record linkage, and it follows the standard shape of it (Fellegi & Sunter 1969; Christen
2012, Data Matching):

  1. BLOCKING. Comparing every record with every other is O(n^2) and most pairs are hopeless.
     Records are bucketed by hazard kind and calendar day (plus the day either side, so an event
     near midnight still meets its twin), and only records inside a bucket are compared. This is
     the standard efficiency step and is what keeps the merge cheap enough to run on every board
     build - roughly 900 records become a few thousand comparisons instead of 400,000.
  2. COMPARISON. Within a bucket, only records from DIFFERENT feeds are compared - one feed
     listing an event twice is that feed's business, not a cross-source duplicate - and a pair
     must agree on every field in the rule for its kind (below).
  3. CLASSIFICATION AND TRANSITIVE MERGE. Matching pairs are unioned, so USGS=WND and GDACS=WND
     makes one event of three records even where GDACS and USGS never matched each other
     directly.

THE MATCH RULES, AND WHY THESE NUMBERS
  EARTHQUAKES: origin time within 90 s, epicentres within 100 km, magnitudes within 0.5.
     The classic catalogue-merge window is "about a minute and on the order of 100 km", and a
     documented implementation of it requires all three of <=60 s, <=50 km and <=0.5 magnitude.
     The time is widened to 90 s here because these are LIVE feeds that republish a refined
     origin time minutes after the first report, and the distance to 100 km because an
     aggregator often carries a rounded epicentre rather than the agency's own.
  EVERYTHING ELSE: same hazard kind, start times within 24 h, within 150 km.
     A flood, cyclone or wildfire has no origin time to the second - feeds carry the day it was
     noticed - so a tight window would simply never match.

WHAT THIS CANNOT DO, STATED PLAINLY
A fixed space-time window cannot tell a DUPLICATE from an AFTERSHOCK: both are close in space
and time (see the nearest-neighbour method of Vorobieva et al. 2022, Front. Earth Sci. 10,
doi:10.3389/feart.2022.820277, which exists precisely because of this). Three things keep it
tolerable here and none of them removes the risk: only records from different feeds are ever
compared, the magnitudes must agree to within 0.5, and the merged event always names its
sources, so a reader can see what was actually merged. In a dense aftershock sequence this will
occasionally merge two real earthquakes into one row. It will not merge them into one LEVEL -
the inbox never sets a district's level.

WARNINGS ARE NOT EVENTS
PMD warnings are not merged into the event groups, and that is deliberate rather than an
omission. A CAP warning is a statement about what is EXPECTED; a GDACS or USGS record is a
statement about what HAS HAPPENED. Collapsing a forecast warning into an observed event would
claim the event occurred. They are shown in the same inbox, in their own group.

The grouping idea itself is the one the alerting standard already uses: OASIS CAP v1.2 carries
an <incidents> element whose whole purpose is "to collate multiple messages referring to
different aspects of the same incident".

COST
Two cached HTTP calls per board build, both through the project's own CachedJsonClient (the
policy hawanama_client established), so a build inside the TTL costs nothing. The World Natural
Disasters read is in-process and shares the 5-minute cache the map layer already fills, so it
costs nothing either. No Earth Engine, no new dependency.
"""

from __future__ import annotations

import json
import logging
import math
import re
from datetime import datetime, timedelta, timezone

from .cached_fetch import CachedJsonClient, Unavailable

log = logging.getLogger(__name__)

# The region is World Natural Disasters' own: its sea box, so the direct feeds cover the same
# ground the aggregator does and a reader is not shown an event from one that the other filtered
# out. Imported rather than copied, so the two can never drift apart.
from .wnd_hazards import SEA_BBOX

# Magnitudes. Every earthquake in Asia would bury the inbox, so the regional floor is the
# threshold USGS itself publishes a standard feed at. Near Pakistan the floor is lower, because
# a magnitude that is unremarkable regionally is felt, and reported, at home.
MAG_MIN_REGION = 4.5
MAG_MIN_HOME = 3.5
PAK_BOX = (60.5, 23.3, 78.0, 37.2)
HOME_PAD = 2.0                      # degrees around Pakistan that still count as "at home"

# Match rules - see the module docstring for where these come from.
QUAKE_DT_S = 90
QUAKE_KM = 100.0
QUAKE_DMAG = 0.5
OTHER_DT_S = 24 * 3600
OTHER_KM = 150.0

DAYS = 3                            # how far back the EVENT feeds are asked to look
MAX_ITEMS = 80                      # newest first, then cut: an inbox nobody scrolls is not read

# ---------------------------------------------------------------- how long a hazard stays news
# One cutoff for every hazard is wrong in both directions: a magnitude-5 earthquake is news for
# hours and a drought for months. Measured against GDACS's own regional list on 16 December 2026,
# a single flat window made the choice absurd either way - at 3 days it kept 1 of 41 alerts, and
# at 90 days it kept 21 including cyclones that ended seven weeks ago.
#
# So the window is per hazard, and each one is the DOCUMENTED operational life of that hazard
# rather than a number chosen to make the list a nice length. GDACS publishes no statement of how
# long its own alerts stay active - that was looked for and not found - so none of these is a
# GDACS rule, and that gap is stated here rather than papered over.
#
#   earthquake  7 d   USGS issues aftershock forecasts at 1 day, 1 week, 1 month and 1 year; the
#                     first week carries most of the aftershock probability and the active
#                     response. The shaking itself is over in seconds.
#   wildfire    7 d   NASA FIRMS and EFFIS detect active fire DAILY; a fire is news while it is
#                     still being detected.
#   cyclone    14 d   A tropical cyclone's lifetime is days to about a fortnight (WMO; IBTrACS
#                     best-track durations).
#   flood      30 d   Flood events persist days to weeks - the duration field of the Dartmouth
#                     Flood Observatory / Global Flood Database event records.
#   volcano    90 d   Eruptive episodes run weeks to months; the Smithsonian Global Volcanism
#                     Program reports activity WEEKLY for exactly that reason.
#   drought    90 d   Drought is defined on monthly timescales: the WMO Standardized
#                     Precipitation Index User Guide (WMO-No. 1090) computes SPI at 1, 3, 6 and
#                     12 months, and 3 months is the standard agricultural-drought scale.
#   other      14 d   The default, for a kind no feed named clearly.
#
# A record is kept when the most recent thing any feed said about it - its update, or its start
# if it has never been updated - is inside its hazard's window.
LIVE_DAYS = {"earthquake": 7, "wildfire": 7, "cyclone": 14, "storm": 14, "flood": 30,
             "landslide": 14, "avalanche": 7, "tsunami": 7, "volcano": 90, "drought": 90,
             "heat": 14, "cold": 14, "snow": 14, "other": 14}
LIVE_DEFAULT = 14

# Which source speaks for an event when several reported it. The primary agency for the hazard
# outranks the aggregator, so the row shows the official magnitude and the agency's own link.
SOURCE_RANK = {"USGS": 0, "GDACS": 1, "World Natural Disasters": 2}

# GDACS event types, as its own API names them.
# Semicolons, not commas, and the parameter is "eventlist". See _from_gdacs().
GDACS_TYPES = "EQ;TC;FL;DR;WF;VO"
# Explicit date bounds, rather than trusting GDACS's undocumented default. 365 days
# reproduces its unfiltered list exactly for all six hazard types - measured 16 December
# 2026 - so nothing is lost by asking, and asking for longer switches the API to a
# different, 100-capped set. What is still news is decided by _still_live(), not here.
GDACS_WINDOW_DAYS = 365
GDACS_KIND = {"EQ": "earthquake", "TC": "cyclone", "FL": "flood",
              "DR": "drought", "WF": "wildfire", "VO": "volcano"}
# GDACS alert colours onto the board's own 0-4 ladder. GDACS has three; it has no "Severe",
# so red maps to 4 and nothing maps to 3 - inventing a middle step would be a false precision.
GDACS_LVL = {"green": 1, "orange": 2, "red": 4}

_TYPE_WORDS = (
    ("earthquake", "earthquake"), ("quake", "earthquake"), ("seismic", "earthquake"),
    ("cyclone", "cyclone"), ("typhoon", "cyclone"), ("hurricane", "cyclone"), ("storm", "storm"),
    ("flood", "flood"), ("drought", "drought"), ("wildfire", "wildfire"), ("fire", "wildfire"),
    ("volcan", "volcano"), ("landslide", "landslide"), ("avalanche", "avalanche"),
    ("tsunami", "tsunami"), ("heat", "heat"), ("cold", "cold"), ("snow", "snow"),
)

# One client per host, because CachedJsonClient joins base_url with the path it is given.
# Both share the same cache directory and the same policy: a short TTL, memory then disk, a
# backoff after a failure, and the last good copy served stale rather than nothing.
_UA = "NCOP-NDMA/1.0 (National Common Operating Picture; hazard inbox)"

gdacs_client = CachedJsonClient(
    name="board_inbox_gdacs",
    base_url="https://www.gdacs.org/gdacsapi/api",
    ttl_seconds={"gdacs": 600},
    cache_subdir="board_inbox",
    user_agent=_UA, timeout_seconds=20, backoff_seconds=300,
)

usgs_client = CachedJsonClient(
    name="board_inbox_usgs",
    base_url="https://earthquake.usgs.gov/fdsnws/event/1",
    ttl_seconds={"usgs": 600},
    cache_subdir="board_inbox",
    user_agent=_UA, timeout_seconds=20, backoff_seconds=300,
)


# ---------------------------------------------------------------- small helpers
def _kind_of(*texts):
    """The hazard kind, from whatever words a feed gives. Blocking needs a shared vocabulary:
    'M 5.1 - 70km NE of ...' and 'Earthquake in ...' must land in the same bucket."""
    blob = " ".join(t for t in texts if t).lower()
    for word, kind in _TYPE_WORDS:
        if word in blob:
            return kind
    return "other"


def _iso(t):
    """Everything compared here is tz-aware UTC; feeds disagree about how they say so."""
    if not t:
        return None
    if isinstance(t, (int, float)):                      # epoch milliseconds (USGS)
        return datetime.fromtimestamp(t / 1000.0, tz=timezone.utc)
    s = str(t).strip().replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})", s)
        if not m:
            return None
        d = datetime(*(int(x) for x in m.groups()))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _km(lat1, lon1, lat2, lon2):
    """Great-circle distance. Haversine rather than a projected one: the region spans 70
    degrees of longitude and a flat approximation is wrong at its edges."""
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _tidy_countries(value):
    """GDACS country lists arrive with empty members - "Aruba, Brazil, Colombia, , French
    Guiana" - and can name nine countries. Cleaned, and cut to the first three."""
    parts = [x.strip() for x in str(value or "").split(",") if x.strip()]
    if not parts:
        return ""
    return ", ".join(parts[:3]) + (f" and {len(parts) - 3} more" if len(parts) > 3 else "")


def _home(lon, lat):
    if lon is None or lat is None:
        return False
    w, s, e, n = PAK_BOX
    return w - HOME_PAD <= lon <= e + HOME_PAD and s - HOME_PAD <= lat <= n + HOME_PAD


def _still_live(record, now=None):
    """Is this hazard still news? Judged against its OWN window (LIVE_DAYS), from the most
    recent thing any feed said about it. A record with no time at all is kept: dropping an
    event for having no timestamp would silently hide it."""
    t = record.get("updated") or record.get("t")
    if not t:
        return True
    now = now or datetime.now(timezone.utc)
    window = LIVE_DAYS.get(record.get("kind"), LIVE_DEFAULT)
    return (now - t).total_seconds() <= window * 86400


def _in_region(lon, lat, country=None):
    """The SAME extent World Natural Disasters uses, decided by WND's own code.

    Its rule is country-first - the Asia continent as its API lists it, plus a handful of
    neighbours - and the sea box only for an event that is offshore or whose country it does not
    recognise. Using the sea box ALONE, as a first cut of this did, sweeps in east Africa: a
    GDACS drought in Burundi sits at 30 degE, 3 degS and is inside that box. Calling WND's own
    function means the three feeds cannot drift apart as its region definition changes.
    """
    if lon is None or lat is None:
        return False
    from .wnd_hazards import _in_region as wnd_in_region, _region_countries
    names, known = _region_countries()
    if not known:                       # WND's country list is unreachable: fall back to the box
        w, s, e, n = SEA_BBOX
        return w <= lon <= e and s <= lat <= n
    # GDACS names EVERY country a long-running event touches, comma-joined: a drought row reads
    # "Burundi, Democratic Republic of Congo, ...". Passed whole, that matches no country WND
    # knows and quietly falls through to the sea box - which reaches east Africa, so the drought
    # arrived in a Pakistan operations inbox. Each name is tested on its own instead, and the
    # event counts if ANY of them is in the region: a flood across a border is still our flood.
    parts = [x.strip() for x in str(country or "").split(",") if x.strip()]
    if len(parts) > 1:
        if any(wnd_in_region({"country": c}, lon, lat, names, known) for c in parts
               if c.lower() in known):
            return True
        if any(c.lower() in known for c in parts):
            return False                # every named country is known, and none is in the region
    return wnd_in_region({"country": parts[0] if parts else ""}, lon, lat, names, known)


# ---------------------------------------------------------------- the three event feeds
def _from_wnd():
    """World Natural Disasters, in process. Shares the 5-minute cache the map layer fills, so
    on a board built just after a map refresh this costs nothing at all."""
    from django.test import RequestFactory
    from .wnd_hazards import WndHazardEventsView
    resp = WndHazardEventsView.as_view()(RequestFactory().get(f"/get-wnd-hazards/?days={DAYS}"))
    if resp.status_code != 200:
        raise Unavailable(f"WND returned {resp.status_code}")
    sev = {"minor": 1, "moderate": 2, "severe": 3, "extreme": 4}
    out = []
    for f in (json.loads(resp.content).get("features") or []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or [None, None]
        lon, lat = (g + [None, None])[:2]
        out.append({
            "feed": "World Natural Disasters",
            # The aggregator names its own upstream; carried through so a merged row can say
            # "WND, quoting USGS" rather than implying a fourth independent sighting.
            "via": p.get("source") or None,
            "kind": _kind_of(p.get("type_name"), p.get("type"), p.get("title")),
            "t": _iso(p.get("time")), "updated": _iso(p.get("time")), "lat": lat, "lon": lon, "mag": None,
            "title": p.get("title") or p.get("type_name") or "Event",
            "where": p.get("region") or p.get("country") or "",
            "lvl": sev.get(str(p.get("severity")).lower(), 1),
            "url": p.get("url"),
        })
    return out


def _from_gdacs():
    """GDACS, read directly: one call covering every hazard type it publishes.

    The endpoint is `geteventlist/SEARCH`, not `geteventlist/MAP`. MAP answers 400
    "Eventtype is required" even when eventtypes IS supplied - measured 16 December 2026.

    SEARCH reads `eventlist`, semicolon-joined, and silently ignores `eventtypes`: asked
    for "EQ,TC" it returns the same all-hazard list as if asked for nothing. Asking for
    all six types either way therefore gives the same 75 events today, but only one of the
    two is actually filtering, and a future narrowing of this feed to a subset of hazards
    would quietly have returned everything.
    """
    today = datetime.now(timezone.utc).date()
    payload, meta = gdacs_client.get("gdacs:all", "events/geteventlist/SEARCH", params={
        "eventlist": GDACS_TYPES,
        "fromdate": (today - timedelta(days=GDACS_WINDOW_DAYS)).isoformat(),
        "todate": today.isoformat(),
    })
    out = []
    for f in (payload.get("features") or []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or [None, None]
        lon, lat = (g + [None, None])[:2]
        if not _in_region(lon, lat, p.get("country")):
            continue
        # GDACS keeps long-running alerts listed for years - one drought in today's feed
        # started in 2022 - so recency is "when GDACS last touched it", while the event's own
        # start is what the merge compares. Both are carried; _still_live() does the cutting.
        start_t, updated = _iso(p.get("fromdate")), _iso(p.get("datemodified"))
        etype = str(p.get("eventtype") or "").upper()
        sev = p.get("severitydata") if isinstance(p.get("severitydata"), dict) else {}
        url = p.get("url") if isinstance(p.get("url"), dict) else {}
        out.append({
            "feed": "GDACS", "via": None,
            "kind": GDACS_KIND.get(etype) or _kind_of(p.get("eventname"), p.get("name")),
            "t": start_t, "updated": updated, "lat": lat, "lon": lon,
            # For an earthquake GDACS puts the magnitude in severitydata; for everything else
            # that field is an area or a wind speed, so it is not a magnitude and is not read.
            "mag": float(sev["severity"]) if etype == "EQ" and isinstance(sev.get("severity"), (int, float)) else None,
            "title": (p.get("name") or p.get("eventname")
                      or f"{GDACS_KIND.get(etype, 'Event').title()} {p.get('eventid') or ''}").strip(),
            "where": _tidy_countries(p.get("country")),
            "lvl": GDACS_LVL.get(str(p.get("alertlevel") or "").lower(), 1),
            "url": url.get("report") or url.get("details"),
        })
    return out, meta


def _from_usgs():
    """USGS realtime earthquakes over the same window the aggregator covers. The magnitude floor
    is applied by the API, not by us, so the response stays small on the wire."""
    end = datetime.now(timezone.utc)
    w, s, e, n = SEA_BBOX
    payload, meta = usgs_client.get("usgs:region", "query", params={
        "format": "geojson", "orderby": "time", "limit": 400,
        "starttime": (end - timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%S"),
        "endtime": end.strftime("%Y-%m-%dT%H:%M:%S"),
        "minmagnitude": MAG_MIN_HOME,
        "minlongitude": w, "maxlongitude": e, "minlatitude": s, "maxlatitude": n,
    })
    out = []
    for f in (payload.get("features") or []):
        p = f.get("properties") or {}
        g = (f.get("geometry") or {}).get("coordinates") or [None, None]
        lon, lat = (g + [None, None])[:2]
        mag = p.get("mag")
        if mag is None or (mag < MAG_MIN_REGION and not _home(lon, lat)):
            continue
        # USGS "place" reads "92 km SE of Gul'cha, Kyrgyzstan": the country is the last part.
        place = str(p.get("place") or "")
        if not _in_region(lon, lat, place.rsplit(",", 1)[-1].strip() if "," in place else None):
            continue
        # USGS publishes its own alert colour (PAGER). Where there is none, magnitude stands in:
        # it is the only scale the feed gives, and the inbox never sets a level anyway.
        lvl = {"green": 1, "yellow": 2, "orange": 3, "red": 4}.get(str(p.get("alert") or "").lower())
        out.append({
            "feed": "USGS", "via": None, "kind": "earthquake",
            "t": _iso(p.get("time")), "updated": _iso(p.get("updated") or p.get("time")),
            "lat": lat, "lon": lon, "mag": float(mag),
            "title": p.get("title") or f"M {mag} earthquake",
            "where": p.get("place") or "",
            "lvl": lvl if lvl else (4 if mag >= 7 else 3 if mag >= 6 else 2 if mag >= 5 else 1),
            "url": p.get("url"),
        })
    return out, meta


# ---------------------------------------------------------------- record linkage
def _pair_matches(a, b):
    """Does this pair describe one incident? Every field in the rule must agree - the
    conjunction IS the agreement pattern of Fellegi & Sunter, with weights of 0 or 1."""
    if a["kind"] != b["kind"]:
        return False
    ta, tb = a.get("t"), b.get("t")
    if not ta or not tb:
        return False                                  # no time, no claim: left as separate rows
    dt = abs((ta - tb).total_seconds())
    if None in (a.get("lat"), a.get("lon"), b.get("lat"), b.get("lon")):
        return False
    km = _km(a["lat"], a["lon"], b["lat"], b["lon"])
    if a["kind"] == "earthquake":
        if dt > QUAKE_DT_S or km > QUAKE_KM:
            return False
        ma, mb = a.get("mag"), b.get("mag")
        # Magnitudes are compared only when both feeds give one. The aggregator usually does
        # not, and refusing to merge for a field one side never publishes would defeat the
        # whole exercise; the time and distance windows still have to hold.
        return ma is None or mb is None or abs(ma - mb) <= QUAKE_DMAG
    return dt <= OTHER_DT_S and km <= OTHER_KM


def _blocks(records):
    """Bucket by hazard kind and day, each record also entered against the day before and after
    so an event at 23:58 can still meet the same event timestamped 00:03. Christen (2012): the
    blocking key decides how many comparisons the linkage actually costs."""
    buckets = {}
    for i, r in enumerate(records):
        if not r.get("t"):
            continue
        day = r["t"].date()
        for shift in (-1, 0, 1):
            buckets.setdefault((r["kind"], day + timedelta(days=shift)), []).append(i)
    return buckets


def _merge(records):
    """Union-find over matching pairs, so A=B and B=C puts all three in one group even when A
    and C never matched directly. Returns a list of groups, each a list of records."""
    parent = list(range(len(records)))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            parent[ry] = rx

    seen = set()
    for idx in _blocks(records).values():
        for ai in range(len(idx)):
            for bi in range(ai + 1, len(idx)):
                i, j = idx[ai], idx[bi]
                if records[i]["feed"] == records[j]["feed"]:
                    continue                          # one feed repeating itself is not our business
                pair = (i, j) if i < j else (j, i)
                if pair in seen:                      # the +/-1 day overlap sees some pairs twice
                    continue
                seen.add(pair)
                if _pair_matches(records[i], records[j]):
                    union(i, j)

    groups = {}
    for i in range(len(records)):
        groups.setdefault(find(i), []).append(records[i])
    return list(groups.values())


def _present(group):
    """One row from one group of records. The primary agency speaks for the event; the
    aggregator is listed as corroboration, never as the voice."""
    best = sorted(group, key=lambda r: (SOURCE_RANK.get(r["feed"], 9), -(r.get("mag") or 0)))[0]
    feeds, seen = [], set()
    for r in sorted(group, key=lambda r: SOURCE_RANK.get(r["feed"], 9)):
        name = r["feed"]
        if r["feed"] == "World Natural Disasters" and r.get("via"):
            name = f"World Natural Disasters (quoting {r['via']})"
        if name not in seen:
            seen.add(name)
            feeds.append(name)
    times = [r["t"] for r in group if r.get("t")]
    fresh = [r.get("updated") or r.get("t") for r in group if r.get("updated") or r.get("t")]
    return {
        # `t` is when the event happened or began; `updated` is when a feed last touched it.
        # They differ by years on a long-running GDACS drought, and the inbox orders on the
        # second - "latest" means latest news, not the most recent thing to have started.
        "t": (min(times).isoformat() if times else None),
        "updated": (max(fresh).isoformat() if fresh else None),
        "src": best["feed"],
        "feeds": feeds,
        "n_sources": len(feeds),
        "kind": best["kind"],
        "lvl": max(r.get("lvl") or 0 for r in group),       # the worst any source called it
        "mag": next((r["mag"] for r in sorted(group, key=lambda r: SOURCE_RANK.get(r["feed"], 9))
                     if r.get("mag") is not None), None),
        "title": best["title"],
        "where": best.get("where") or next((r.get("where") for r in group if r.get("where")), ""),
        "url": best.get("url") or next((r.get("url") for r in group if r.get("url")), None),
        "home": any(_home(r.get("lon"), r.get("lat")) for r in group),
        "kindly": "event",
    }


# ---------------------------------------------------------------- the public entry point
def build(inbox, status):
    """Fill `inbox` with merged events, and append one status row per feed.

    `inbox` arrives carrying the PMD warnings decision_board._pmd already collected. Those are
    kept as they are and NOT merged into the event groups - see the module docstring: a warning
    says what is expected, an event says what happened, and collapsing one into the other would
    claim the event occurred. A feed that fails costs its own rows and nothing else.
    """
    warnings, records, counts = [], [], {}

    for item in inbox:
        item.setdefault("kindly", "warning")
        item.setdefault("feeds", [item.get("src") or "PMD"])
        item.setdefault("n_sources", 1)
        warnings.append(item)
    inbox.clear()

    for label, reader in (("World Natural Disasters", _from_wnd),
                          ("GDACS", _from_gdacs),
                          ("USGS earthquakes", _from_usgs)):
        try:
            got = reader()
            rows, meta = got if isinstance(got, tuple) else (got, {})
            records.extend(rows)
            counts[label] = len(rows)
            status.append({"id": f"inbox_{label.split()[0].lower()}", "label": f"{label} (inbox)",
                           "state": "stale" if meta.get("stale") else "ok",
                           "as_of": None,
                           "detail": f"{len(rows)} events in region"
                                     + (f"; served from {meta['source']}" if meta.get("source") else "")})
        except Exception as e:                        # noqa: BLE001 - one dead feed is not a dead inbox
            log.warning("decision board inbox: %s failed", label, exc_info=True)
            counts[label] = 0
            status.append({"id": f"inbox_{label.split()[0].lower()}", "label": f"{label} (inbox)",
                           "state": "unavailable", "as_of": None,
                           "detail": f"{type(e).__name__}: {str(e)[:110]}"})

    # One cutoff pass over every feed, so an old event is dropped on the same rule whichever
    # feed carried it. Done BEFORE the merge: comparing records that are about to be discarded
    # is work for nothing, and blocking is cheaper on the smaller set.
    live = [r for r in records if _still_live(r)]
    aged_out = len(records) - len(live)

    groups = _merge(live)
    events = [_present(g) for g in groups]
    # Newest first, and when two land in the same minute the worse one leads. A corroborated
    # event is NOT promoted above a worse single-source one: how many feeds saw it is a
    # confidence statement, not a severity one.
    events.sort(key=lambda x: (x["updated"] or x["t"] or "", x["lvl"]), reverse=True)
    warnings.sort(key=lambda x: (str(x.get("t") or ""), x.get("lvl") or 0), reverse=True)

    inbox.extend(warnings + events[:MAX_ITEMS])
    merged = len(live) - len(groups)
    return {
        "days": DAYS,
        "read": sum(counts.values()),
        "aged_out": aged_out,
        "live_days": dict(LIVE_DAYS),
        "events": len(groups),
        "merged_away": merged,
        "warnings": len(warnings),
        "by_feed": counts,
        "shown": min(len(events), MAX_ITEMS),
        "corroborated": sum(1 for e in events if e["n_sources"] > 1),
        "mag_min_region": MAG_MIN_REGION,
        "mag_min_home": MAG_MIN_HOME,
        "cutoff_rule": ("How long a hazard stays in the inbox is its own documented operational "
                        "life, not one flat window: an earthquake 7 days, a wildfire 7, a cyclone "
                        "14, a flood 30, a volcano or a drought 90."),
        "rule": (f"Earthquakes merge within {QUAKE_DT_S} s, {QUAKE_KM:.0f} km and "
                 f"{QUAKE_DMAG} magnitude; other hazards within "
                 f"{OTHER_DT_S // 3600} h and {OTHER_KM:.0f} km."),
    }
