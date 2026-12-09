"""Pakistan's coast: rough seas off the shore, and the sea pushing up into the Indus delta.

The Decision Board watched sixteen hazards and not one of them was coastal, even though
Pakistan has about 1,050 km of coastline and the Karachi divisions alone hold roughly
24 million people.  This module adds the two coastal conditions that can actually be
measured today, every day, from feeds NCOP already pays for or that cost nothing:

  1. ROUGH SEAS ("coastal").  Daily maximum wave height for the next seven days at eight
     points just offshore, from the Open-Meteo Marine forecast.  Free, no key, no quota,
     and ALL EIGHT POINTS COME BACK IN ONE REQUEST (measured 9 Dec 2026: HTTP 200, one
     call, ~0.08 deg grid, every point resolved to water rather than land).  One request
     per board build is the whole cost.

  2. THE SEA PUSHING INTO THE DELTA ("intrusion").  How much water the Indus is passing
     below Kotri barrage - the last barrage above the delta.  NCOP already fetches Kotri
     twice a day for the flood lane (flood_store.SITES["kotri"]), so this costs nothing
     at all.  Measured 9 Dec 2026 06:00 PKT: inflow 7,755 cusecs and falling, OUTFLOW
     ZERO.  The river was passing nothing to the sea.

WHAT IS DELIBERATELY NOT BUILT HERE
-----------------------------------
CYCLONE GENESIS DETECTION.  Sea-surface temperature off Pakistan was measured at 26.91
deg C on 6 Dec 2026 (NOAA OISST v2.1, 3-day lag) - already above the ~26.5 deg C
empirical genesis threshold, in December.  The north Arabian Sea sits above that
threshold for most of the year, so a level driven by SST would read "Warning" almost
always and warn of nothing.  Fuel is not a forecast: genesis also needs low shear,
mid-level humidity and a vorticity seed.  Building a real offshore cyclone tracker would
need validation against storms, and there is no storm to validate against in December,
so it is not built on guesswork.

Instead: SST is shown on the MAP as context, with the 26.5 deg C line drawn on it
(ews_layers.build_coastal_sst), and the board's offshore signal is the WAVE FORECAST -
a cyclone in the Arabian Sea lifts wave heights off Pakistan days before any landfall,
which is exactly what the marine forecast carries.  HYCOM salinity was also measured and
REJECTED: its newest image is 2024-09-05, 825 days stale.

SEA LEVEL RISE is not a ladder entry either.  Karachi runs about 1.1 mm/yr over
1856-2000 and 3.6 mm/yr by satellite altimetry (1993-2019), with local subsidence of
comparable size.  That is a trend over decades; a twice-daily 0-4 ladder can say nothing
useful about it.  It belongs on the exposure map (ews_layers.build_coastal_lowland,
which draws the land within 5 m of sea level), not in a chip.

LITERATURE
----------
Sea state bands are the WMO sea state code, not invented:
  WMO-No. 306, Manual on Codes, Vol. I.1, Code table 3700 ("state of the sea"):
    slight 0.5-1.25 m, moderate 1.25-2.5 m, rough 2.5-4 m, very rough 4-6 m, high 6-9 m.
  The same manual is already cited in NCOP for the precipitation-type code table.
NCOP's ladder is pinned straight onto those boundaries, so the bands are a published
standard rather than a local choice.  Sea state 4 (moderate) upward is where small craft
- which is most of Pakistan's fishing fleet - are at risk.

The delta's water requirement, and why it is labelled as disputed:
  The 1991 Water Apportionment Accord recognises a need for "minimum escapages to the sea
  below Kotri" but FIXES NO NUMBER; the Federal Flood Commission's own summary of the
  Accord commissioned studies instead.  The widely-quoted "10 MAF" is the Sindh position,
  not Accord text.  Published estimates of what the delta needs span:
    Study II (2005), water escapages below Kotri: at least 8.7 MAF/yr
    Sindh position / IPOE review: 10 MAF/yr (12.3 billion m3) as the optimum
    IUCN Pakistan: 35 MAF/yr
  Because the requirement is genuinely contested, this module reports the 10 MAF figure
  as a BENCHMARK and names it as disputed in its own wording.  It does not present any
  one number as approved.
  Arithmetic for the benchmark: 10 MAF/yr = 10e6 x 43,560 ft3 / 31,536,000 s = 13,813
  cusecs sustained year-round.  8.7 MAF = 12,017 cusecs; 35 MAF = 48,345 cusecs.
"""

import logging
from datetime import date, datetime, timedelta, timezone

import requests

log = logging.getLogger(__name__)

# The status-row ids this module can put on the board. Declared rather than left implicit
# so decision_board.HAZARD_SOURCES can name them and a test can check that the two never
# drift apart - the same arrangement board_pmd_layers uses.
SOURCE_IDS = ("sea_state", "intrusion")

MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
MARINE_TIMEOUT = 40
DAYS = 7

# WMO-No. 306 Code table 3700 upper bounds, in metres of significant wave height.
# level 0 = calm/smooth/slight (under 1.25 m), 1 = moderate, 2 = rough, 3 = very rough, 4 = high.
SEA_STATE_BOUNDS = [1.25, 2.5, 4.0, 6.0]
SEA_STATE_WORD = ["slight or calm", "moderate", "rough", "very rough", "high"]
# Why each level matters to somebody, in plain words with the WMO name kept.
SEA_STATE_WHAT = [
    "",
    "Moderate sea (WMO sea state 4). Small fishing boats should take care.",
    "Rough sea (WMO sea state 5). Dangerous for small craft, and most of Pakistan's fishing fleet is small craft.",
    "Very rough sea (WMO sea state 6). Small boats should stay in harbour, and landing jetties can be overtopped.",
    "High sea (WMO sea state 7 or above). Dangerous for all but large vessels; expect damage along the shore.",
]
SEA_SRC = "Open-Meteo Marine forecast (wave height, WMO sea state code)"

# Eight points just offshore, each checked on 9 Dec 2026 to resolve to water and return a
# forecast.  Each serves the districts whose shoreline it sits off.  Districts that do NOT
# front the sea are deliberately absent: Central Karachi and East Karachi are inland of the
# port, and Kech, Awaran, Hyderabad, Sanghar, Matiari, Mirpur Khas, Umer Kot and Tando
# Allahyar only reach far enough south to appear in a bounding-box test, not to touch water.
COAST = [
    ("Gwadar",                 62.33, 25.05, ["Gwadar"]),
    ("Ormara",                 64.60, 25.15, ["Gwadar"]),
    ("Sonmiani Bay",           66.40, 25.20, ["Lasbela"]),
    ("Gadani",                 66.70, 24.80, ["Hub"]),
    ("Karachi harbour",        66.95, 24.72, ["Keamari", "West Karachi", "South Karachi"]),
    ("Korangi Creek",          67.20, 24.68, ["Korangi", "Malir"]),
    ("the Indus delta mouth",  67.60, 23.90, ["Thatta", "Sujawal"]),
    ("Sir Creek",              68.40, 23.85, ["Badin"]),
]

# ------------------------------------------------------------------ the sea pushing into the delta
# 10 MAF/yr expressed as a sustained flow; see the module docstring for the arithmetic and
# for why this figure is a disputed benchmark rather than an approved threshold.
KOTRI_BENCHMARK_CUSECS = 13_813
INTRUSION_CUTS = [1_000, 5_000, KOTRI_BENCHMARK_CUSECS]   # outflow below these -> level 3, 2, 1
# The delta districts the sea actually reaches.  Thatta and Badin are the two documented
# worst-hit; Sujawal was split out of Thatta and shares its shoreline.  Hyderabad and
# Jamshoro appear in flood_ews.REACH["kotri"] because that list is about flood ROUTING -
# a different question - and the sea does not reach them.
DELTA = ["Thatta", "Sujawal", "Badin"]
# In the dry season the barrages routinely pass nothing downstream; flood_ews already says
# so in as many words. That is a real driver of intrusion but it is NOT an emergency of the
# day, so the dry-season level is capped at Advisory and the wording names the season.
# Zero outflow during the monsoon, when the river is high, is a different matter and is
# allowed the full ladder.
DRY_MONTHS = (11, 12, 1, 2, 3, 4, 5)
DRY_CAP = 2
INTRUSION_SRC = "PMD Flood Forecasting Division, Kotri barrage (daily outflow)"


def sea_state_level(metres):
    """Wave height in metres -> 0-4 on NCOP's ladder, using the WMO sea state boundaries."""
    if metres is None:
        return None
    lvl = 0
    for b in SEA_STATE_BOUNDS:
        if metres >= b:
            lvl += 1
    return lvl


def intrusion_level(outflow_cusecs, month):
    """Kotri outflow -> 0-4. None when the barrage did not report."""
    if outflow_cusecs is None:
        return None
    lvl = 0
    for cut in INTRUSION_CUTS:
        if outflow_cusecs < cut:
            lvl += 1
    # Three cuts can only ever reach 3, so the top of the ladder has to be stated outright:
    # a barrage passing NOTHING to the sea is the whole hazard, not a degree of it.
    if outflow_cusecs <= 0:
        lvl = 4
    if lvl and month in DRY_MONTHS:
        lvl = min(lvl, DRY_CAP)
    return lvl


def _fetch(session=None):
    """One request for all eight offshore points. Returns (blocks, error)."""
    get = (session or requests).get
    try:
        r = get(MARINE_URL, params={
            "latitude": ",".join(str(p[2]) for p in COAST),
            "longitude": ",".join(str(p[1]) for p in COAST),
            "daily": "wave_height_max,swell_wave_height_max,wave_period_max",
            "forecast_days": DAYS, "timezone": "UTC"}, timeout=MARINE_TIMEOUT)
        r.raise_for_status()
        j = r.json()
    except Exception as e:                               # noqa: BLE001 - any failure is "no marine data"
        return None, f"{type(e).__name__}: {str(e)[:120]}"
    blocks = j if isinstance(j, list) else [j]
    if len(blocks) != len(COAST):
        return None, f"asked for {len(COAST)} points, got {len(blocks)}"
    return blocks, None


def sea_state(index_of, lead_of, session=None):
    """Entries for the "coastal" hazard, plus one status row.

    index_of(name) -> district index or None; lead_of(iso_day) -> days ahead or None.
    """
    blocks, err = _fetch(session)
    if err:
        return [], {"id": "sea_state", "label": "Rough seas (Open-Meteo Marine wave forecast)",
                    "state": "unavailable", "as_of": None, "detail": err}
    out, raised, newest = [], 0, None
    for (place, lon, lat, names), b in zip(COAST, blocks):
        d = b.get("daily") or {}
        days = d.get("time") or []
        waves = d.get("wave_height_max") or []
        swell = d.get("swell_wave_height_max") or []
        period = d.get("wave_period_max") or []
        for n, day in enumerate(days):
            h = waves[n] if n < len(waves) else None
            if h is None:
                continue
            newest = max(newest or day, day)
            lvl = sea_state_level(float(h))
            if not lvl:
                continue
            lead = lead_of(day)
            if lead is None or lead < 0 or lead >= DAYS:
                continue
            bits = [f"Waves up to {float(h):.1f} m offshore at {place}.", SEA_STATE_WHAT[lvl]]
            sw = swell[n] if n < len(swell) else None
            pd = period[n] if n < len(period) else None
            if sw is not None and pd is not None:
                bits.append(f"Swell {float(sw):.1f} m, longest wave period {float(pd):.0f} s.")
            txt = " ".join(b for b in bits if b)
            for name in names:
                i = index_of(name)
                if i is None:
                    continue
                raised += 1
                out.append((i, {"h": "coastal", "lvl": lvl, "day": lead, "v": txt,
                                "src": SEA_SRC, "conf": _conf(lead), "people": None}))
    return out, {"id": "sea_state", "label": "Rough seas (Open-Meteo Marine wave forecast)",
                 "state": "ok", "as_of": newest,
                 "detail": (f"{len(COAST)} points just offshore, {DAYS} days, fetched in one request; "
                            f"{raised} district-days at moderate sea (1.25 m) or above. "
                            "Bands are the WMO sea state code (WMO-No. 306, table 3700).")}


def _conf(lead):
    """Wave forecasts decay with lead time much as wind forecasts do."""
    return 0.85 if lead <= 1 else 0.75 if lead <= 3 else 0.6


def intrusion(index_of, rows, as_of=None, today=None):
    """Entries for the "intrusion" hazard from the Kotri row NCOP already holds, plus a status row.

    rows is flood_store.live()[0]; as_of is its timestamp.
    """
    k = (rows or {}).get("kotri") or {}
    out = k.get("outflow")
    # The barrage stamps its own reading time; prefer it over the name of the feed it came in on.
    as_of = k.get("time") or as_of
    label = "Sea pushing into the Indus delta (Kotri barrage outflow)"
    if out is None:
        return [], {"id": "intrusion", "label": label, "state": "unavailable", "as_of": as_of,
                    "detail": "Kotri barrage did not report an outflow"}
    out = float(out)
    d = today or datetime.now(timezone.utc).date()
    lvl = intrusion_level(out, d.month)
    share = out / KOTRI_BENCHMARK_CUSECS
    season = "dry season" if d.month in DRY_MONTHS else "wet season"
    if out <= 0:
        head = "The Indus is passing nothing to the sea below Kotri barrage"
    else:
        head = (f"The Indus is passing {out:,.0f} cusecs to the sea below Kotri barrage - "
                f"{share * 100:.0f}% of the {KOTRI_BENCHMARK_CUSECS:,} cusecs that a steady "
                "10 MAF a year would mean")
    detail = (f"{head}. Studies of what the delta needs disagree, from 8.7 to 35 MAF a year, and the "
              f"1991 Water Accord sets no figure at all, so this is a benchmark and not an approved "
              f"limit. With little or no river water coming down, salt water moves up the delta "
              f"channels and into farmland and drinking wells. This is the {season}, when barrages "
              "routinely pass nothing downstream"
              + (f", so the level is held at {['Normal', 'Watch', 'Advisory'][DRY_CAP]} rather than rising further."
                 if lvl and d.month in DRY_MONTHS else "."))
    entries = []
    if lvl:
        for name in DELTA:
            i = index_of(name)
            if i is None:
                continue
            entries.append((i, {"h": "intrusion", "lvl": lvl, "day": 0, "v": detail,
                                "src": INTRUSION_SRC, "conf": 0.7, "people": None}))
    return entries, {"id": "intrusion", "label": label, "state": "ok", "as_of": as_of,
                     "detail": (f"Kotri outflow {out:,.0f} cusecs ({share * 100:.0f}% of a steady 10 MAF a year); "
                                f"{len(entries)} delta district(s) raised. Inflow {k.get('inflow')} cusecs, "
                                f"trend {str(k.get('trend') or 'unknown').lower()}.")}
