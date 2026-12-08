"""
When each hazard is in season in Pakistan - and why that must never silence it.

Pakistan's hazards are strongly seasonal, and an operations room needs to know which season it
is standing in. A board that reads "no flood anywhere" in December is telling the truth about
today and nothing at all about July, and the room cannot tell those two apart unless the board
says which one it means.

So this module does two jobs, and the first one matters more:

  1. It never suppresses a hazard. An out-of-season flood is still a flood. 2022 settled that
     argument - the floods that put a third of the country under water began in mid-June, ahead
     of the monsoon's mean onset, and a calendar-based filter would have been arguing with the
     water. Nothing here gates, hides or lowers a level. It only ANNOTATES.
  2. It says, for a quiet hazard, whether quiet means "quiet" or "not the season" - and when the
     season returns. That is what turns a December board into something you can prepare from.

The month windows below are operational envelopes, deliberately wider than the climatological
mean, because the mean is not what you plan around. The monsoon's onset over Pakistan's core
monsoon region averages 1 July with a standard deviation of about 11-12 days, which already
reaches mid-June in one year out of six; the window here opens in June for that reason, and the
`why` text carries the mean so the two are never confused.

This module performs no I/O and holds no state.
"""

from datetime import date, timedelta

MONTHS = ("January", "February", "March", "April", "May", "June",
          "July", "August", "September", "October", "November", "December")

# hazard -> window. months: the operational season. peak: the months inside it to plan hardest for.
# why: plain words, carrying the measured figure where one exists. cites: where that figure is from.
SEASONS = {
    "flood": {
        "months": (6, 7, 8, 9), "peak": (7, 8),
        "why": "Pakistan's flood season runs with the summer monsoon. Onset over the core monsoon "
               "region averages 1 July, but varies by about 11-12 days either side, so one year in "
               "six begins in mean-June - and 2022's floods began in mid-June. Withdrawal is mid-"
               "September to early October.",
        "cites": ["Kazmi & Rasul (2012) Agrometeorological Wheat Yield Prediction / monsoon onset "
                  "over Pakistan's core monsoon region, 1971-2010 station analysis",
                  "Federal Flood Commission, Annual Flood Report (flood season 1 July - 30 September, "
                  "pre-flood readiness from 15 June)"]},
    "flash": {
        "months": (3, 4, 5, 6, 7, 8, 9), "peak": (7, 8),
        "why": "Flash floods have two seasons, not one: pre-monsoon convective storms from March to "
               "May, then the monsoon itself. The pre-monsoon window is the one most often "
               "forgotten, and it is when a dry channel fills fastest.",
        "cites": ["Pakistan Engineering Congress, Paper 707: Flash Flood Risk Assessment in Pakistan",
                  "WMO (2019) Flash Flood Guidance System with Global Coverage"]},
    "torrent": {
        "months": (6, 7, 8, 9), "peak": (7, 8),
        "why": "Hill torrents off the Sulaiman and Kirthar ranges run with monsoon rain falling on "
               "steep, bare catchments. They rise and fall in hours.",
        "cites": ["SDPI, Managing Hill Torrents in Pakistan"]},
    "urban": {
        "months": (6, 7, 8, 9), "peak": (7, 8),
        "why": "Urban flooding follows the monsoon, but needs far less rain than rural flooding "
               "because the surface is sealed. Karachi took about 484 mm in 72 hours in August 2020, "
               "its heaviest in 90 years, on a network built for a city of 2-3 million.",
        "cites": ["NDMA (2024) academic inputs on urban flooding in Pakistan",
                  "Karachi drainage capacity assessments following the August 2020 floods"]},
    "cloudburst": {
        "months": (7, 8, 9), "peak": (7, 8),
        "why": "Cloudbursts need deep monsoon moisture meeting mountain terrain. Buner's event of "
               "15 August 2025 delivered roughly 150 mm in one hour.",
        "cites": ["India Meteorological Department, definition of a cloudburst "
                  "(100 mm in one hour over 20-30 square kilometres)"]},
    "glof": {
        "months": (5, 6, 7, 8, 9), "peak": (7, 8),
        "why": "Glacial lakes fill and burst in the melt season, when meltwater is highest and a "
               "moraine dam is weakest.",
        "cites": ["ICIMOD (2011) Glacial Lakes and Glacial Lake Outburst Floods in Nepal (method "
                  "applied to the Upper Indus)"]},
    "fire": {
        "months": (4, 5, 6), "peak": (5, 6),
        "why": "Pakistan's forest and scrub fire season is the hot, dry gap before the monsoon "
               "arrives. May 2022, the worst recent season, was 48.4% drier than normal.",
        "cites": ["PMD monthly climate summaries, May 2022",
                  "Provincial forest department fire reports, Khyber Pakhtunkhwa and Balochistan 2022"]},
    "dust": {
        "months": (4, 5, 6), "peak": (5,),
        "why": "Dust storms peak before the monsoon, when soil is driest and pre-monsoon winds are "
               "strongest. Punjab is the most exposed province.",
        "cites": ["PMD, Analysis of Dust Storms Frequency over Pakistan (1961-2000)"]},
    "heat": {
        "months": (4, 5, 6, 7), "peak": (5, 6),
        "why": "Heat peaks before the monsoon breaks. Sindh's deadly June 2015 heatwave fell in this "
               "window, and humidity after onset keeps the feels-like temperature high into July.",
        "cites": ["PMD, Socio-Economic Impacts of Heat Wave in Sindh",
                  "GCISC, Heat Waves Assessment and Their Future Projections over Pakistan"]},
    "storm": {
        "months": (3, 4, 5, 6, 7, 8), "peak": (4, 5),
        "why": "Thunderstorms are most frequent in the pre-monsoon months, when strong surface "
               "heating meets incoming moisture, with a second monsoon peak. They are most frequent "
               "over Khyber Pakhtunkhwa and northern Punjab.",
        "cites": ["PMD, Frequency of Thunderstorms over Pakistan"]},
    "cyclone": {
        "months": (5, 6, 10, 11), "peak": (6, 11),
        "why": "The Arabian Sea has two cyclone seasons either side of the monsoon: pre-monsoon in "
               "May-June and post-monsoon in October-November. Sea temperatures in both windows now "
               "sit above the 26.5 degC a cyclone needs to form.",
        "cites": ["Dare & McBride (2011) The Threshold Sea Surface Temperature Condition for "
                  "Tropical Cyclogenesis, J. Climate 24, 4570"]},
    "snow": {
        "months": (12, 1, 2, 3), "peak": (1, 2),
        "why": "Winter snow over the northern mountains, carried in by western disturbances.",
        "cites": ["PMD seasonal climate outlooks, winter (December-February)"]},
    "avalanche": {
        "months": (12, 1, 2, 3, 4), "peak": (2, 3),
        "why": "Avalanche risk builds through the snow season and runs into the spring thaw, when a "
               "warm spell loosens a deep pack.",
        "cites": ["European Avalanche Warning Services, new-snow danger amounts"]},
    "cold": {
        "months": (12, 1, 2), "peak": (1,),
        "why": "The cold season over the plains and the northern valleys.",
        "cites": ["PMD seasonal climate outlooks, winter (December-February)"]},
    "fog": {
        "months": (11, 12, 1, 2), "peak": (12, 1),
        "why": "Dense fog forms over the Punjab plains on calm, humid winter nights, thickened by "
               "smoke held under a temperature inversion. It closes the M-2, M-3, M-4 and M-11 "
               "motorways most often in December and January.",
        "cites": ["PMD dense fog and smog advisories, Punjab plains (December-January)",
                  "National Highways and Motorway Police closure records attributed to low visibility"]},
    "air": {
        "months": (10, 11, 12, 1, 2), "peak": (11, 12),
        "why": "Pakistan's smog season. Still air and a low inversion trap crop-residue smoke, "
               "traffic and industrial emissions near the ground.",
        "cites": ["Punjab Environmental Protection Department smog action plans",
                  "US EPA (2018) Technical Assistance Document for the Reporting of Daily Air "
                  "Quality - the Air Quality Index"]},
    "landslide": {
        "months": (2, 3, 4, 7, 8, 9), "peak": (7, 8),
        "why": "Two seasons: monsoon rain on steep ground, and the late-winter to spring thaw, when "
               "snowmelt and western-disturbance rain arrive on already-saturated slopes.",
        "cites": ["Dahal & Hasegawa (2008) Representative rainfall thresholds for landslides in the "
                  "Nepal Himalaya, Geomorphology 100, 429"]},
    # Slow-moving hazards have no season: they are a running state of the land, not an event.
    "drought": {
        "months": tuple(range(1, 13)), "peak": (),
        "why": "Drought accumulates over months and is watched all year. Its impact lands hardest "
               "when a failed monsoon is followed by a failed winter rain.",
        "cites": ["PMD National Drought Monitoring Centre, monthly drought bulletins"]},
    "food": {
        "months": tuple(range(1, 13)), "peak": (),
        "why": "Food insecurity is a running state, watched all year, with lean seasons tied to the "
               "kharif and rabi harvests rather than to the weather of one week.",
        "cites": ["IPC Acute Food Insecurity Analysis, Pakistan"]},
}


def _m(when=None):
    return (when or date.today()).month


def in_season(hazard, when=None):
    """True when the hazard's operational season covers this date. An unknown hazard counts as
    always in season: a hazard nobody has given a window to must never be quietly annotated away."""
    w = SEASONS.get(hazard)
    return True if not w else _m(when) in w["months"]


def is_peak(hazard, when=None):
    w = SEASONS.get(hazard)
    return bool(w) and _m(when) in (w.get("peak") or ())


def year_round(hazard):
    w = SEASONS.get(hazard)
    return bool(w) and len(w["months"]) == 12


def months_txt(hazard):
    """The season as runs of months: "June to September", or "May-June and October-November"."""
    w = SEASONS.get(hazard)
    if not w:
        return ""
    if year_round(hazard):
        return "all year"
    ms = sorted(w["months"])
    # Group into consecutive runs, treating December-January as consecutive.
    runs, cur = [], [ms[0]]
    for a, b in zip(ms, ms[1:]):
        if b == a + 1:
            cur.append(b)
        else:
            runs.append(cur)
            cur = [b]
    runs.append(cur)
    if len(runs) > 1 and runs[0][0] == 1 and runs[-1][-1] == 12:
        runs = [runs[-1] + runs[0]] + runs[1:-1]        # the winter run wraps the year end
    out = []
    for r in runs:
        out.append(MONTHS[r[0] - 1] if len(r) == 1 else f"{MONTHS[r[0] - 1]} to {MONTHS[r[-1] - 1]}")
    return out[0] if len(out) == 1 else " and ".join((", ".join(out[:-1]), out[-1])) if len(out) > 2 else " and ".join(out)


def next_start(hazard, when=None):
    """(date, days away) when the season next opens, or (None, None) if in season or year-round."""
    w = SEASONS.get(hazard)
    if not w or year_round(hazard) or in_season(hazard, when):
        return None, None
    d = when or date.today()
    # Walk forward month by month to the first month in the window, then take its first day.
    y, m = d.year, d.month
    for _ in range(12):
        m += 1
        if m > 12:
            m, y = 1, y + 1
        if m in w["months"]:
            start = date(y, m, 1)
            return start, (start - d).days
    return None, None


def status(hazard, when=None):
    """Everything the board needs to say about a hazard's season, in one dict."""
    w = SEASONS.get(hazard)
    if not w:
        return {"known": False, "in_season": True}
    live, peak = in_season(hazard, when), is_peak(hazard, when)
    start, days = next_start(hazard, when)
    txt = months_txt(hazard)
    if year_round(hazard):
        note = "Watched all year."
    elif live:
        note = (f"In season now ({txt}), and this is the peak of it." if peak
                else f"In season now ({txt}).")
    else:
        note = (f"Out of season. The season runs {txt}, and the next one opens "
                f"{MONTHS[start.month - 1]} {start.year}, in {days} days.")
    return {"known": True, "in_season": live, "peak": peak, "year_round": year_round(hazard),
            "months": list(w["months"]), "months_txt": txt, "next_start": start.isoformat() if start else None,
            "days_to_start": days, "note": note, "why": w["why"], "cites": list(w["cites"])}


def readiness(when=None, horizon_days=120):
    """The seasons opening within the horizon, soonest first - the preparation list.

    This is the answer to "it is December, so what should we be getting ready for?". It is
    deliberately separate from the board's hazard entries: nothing here is a forecast, and no
    row here means anything is happening. It is a calendar with sources attached.
    """
    d = when or date.today()
    out = []
    for h, w in SEASONS.items():
        if year_round(h):
            continue
        if in_season(h, d):
            out.append({"hazard": h, "state": "in_season", "days": 0,
                        "months_txt": months_txt(h), "peak": is_peak(h, d), "why": w["why"]})
            continue
        start, days = next_start(h, d)
        if start and days is not None and days <= horizon_days:
            out.append({"hazard": h, "state": "opening", "days": days, "opens": start.isoformat(),
                        "months_txt": months_txt(h), "peak": False, "why": w["why"]})
    out.sort(key=lambda r: (r["state"] != "in_season", r["days"]))
    return out
