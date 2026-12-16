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
# Every window below carries its evidence. `basis` says what kind of evidence it
# is, and `gap` is filled in wherever the window rests on official practice
# rather than on a published seasonality study for Pakistan - an honest label is
# worth more than a citation that does not say what it is cited for.
#
#   "peer-reviewed"  a published study, named with its journal and DOI
#   "official"       a mandated or published position of FFC, NDMA, PMD or IPC
#   "both"           both of the above
#
# Citations removed on 8 Dec 2026 because they did not support the window they
# were attached to, and should not come back: Dahal & Hasegawa (2008) was a
# NEPAL rainfall-threshold study used for Pakistan's landslide season; European
# Avalanche Warning Services new-snow tables were used for the Karakoram; Dare
# & McBride (2011) is a global SST threshold for cyclogenesis, not Arabian Sea
# seasonality; US EPA's AQI document describes how to report an index, not when
# Pakistan's smog season runs; ICIMOD (2011) is Nepal; and "provincial forest
# department fire reports", "Karachi drainage capacity assessments" and
# "Motorway Police closure records" named no document anyone could check.
SEASONS = {
    "flood": {
        "months": (6, 7, 8, 9), "peak": (7, 8), "basis": "both",
        "why": "Pakistan's flood season runs with the summer monsoon. The Federal Flood Commission "
               "fixes it at 1 July to 30 September, with pre-flood readiness from 15 June. It can "
               "start early: the 2022 floods began with mid-June rainfall.",
        "cites": ["Federal Flood Commission, Annual Flood Report - official flood season "
                  "1 July to 30 September, pre-flood readiness from 15 June",
                  "World Weather Attribution (2022) Climate change intensified heavy monsoon rain "
                  "in Pakistan - the 2022 floods began with mid-June rainfall"]},
    "flash": {
        "months": (3, 4, 5, 6, 7, 8, 9), "peak": (7, 8), "basis": "official",
        "gap": "The pre-monsoon March-May limb is operational practice, not a published Pakistan "
               "seasonality study. It is the window most often forgotten and the one in which a dry "
               "channel fills fastest, so it is kept - but it is not claimed as literature.",
        "why": "Flash floods have two seasons, not one: pre-monsoon convective storms from March to "
               "May, then the monsoon itself.",
        "cites": ["WMO (2019) Flash Flood Guidance System with Global Coverage - the method, and "
                  "the source of NCOP's flash-flood guidance framing"]},
    "torrent": {
        "months": (6, 7, 8, 9), "peak": (7, 8), "basis": "official",
        "gap": "No published seasonality study for Pakistan's hill torrents was found. The window "
               "is inherited from the monsoon, which is what drives them.",
        "why": "Hill torrents off the Sulaiman and Kirthar ranges run with monsoon rain falling on "
               "steep, bare catchments. They rise and fall in hours.",
        "cites": ["Sustainable Development Policy Institute, Managing Hill Torrents in Pakistan"]},
    "urban": {
        "months": (6, 7, 8, 9), "peak": (7, 8), "basis": "official",
        "gap": "No published seasonality study for Pakistan's urban flooding was found. The window "
               "is the monsoon's; the August 2020 Karachi total is a single documented event, not a "
               "climatology.",
        "why": "Urban flooding follows the monsoon, but needs far less rain than rural flooding "
               "because the surface is sealed. Karachi took about 484 mm in 72 hours in August 2020, "
               "its heaviest in 90 years, on a network built for a much smaller city.",
        "cites": ["NDMA, National Monsoon Contingency Plan - urban flooding of Karachi, Lahore and "
                  "Rawalpindi treated as a monsoon-season hazard"]},
    "cloudburst": {
        "months": (7, 8, 9), "peak": (7, 8), "basis": "official",
        "gap": "The citation below defines what a cloudburst IS; it is not evidence for the months. "
               "Those are inherited from the monsoon's core, when deep moisture meets the terrain.",
        "why": "Cloudbursts need deep monsoon moisture meeting mountain terrain. Buner's event of "
               "15 August 2025 delivered roughly 150 mm in one hour.",
        "cites": ["India Meteorological Department, definition of a cloudburst "
                  "(100 mm in one hour over 20-30 square kilometres)"]},
    "glof": {
        "months": (5, 6, 7, 8, 9), "peak": (7, 8), "basis": "both",
        "why": "Glacial lakes fill and burst in the melt season, when meltwater is highest and a "
               "moraine dam is weakest. Most Himalaya-Karakoram outbursts whose date is known fall "
               "in June, July and August, and the glacier-fed upper Indus basins peak in August.",
        "cites": ["Glacial lakes and GLOFs in a warming Himalaya-Karakoram region: current "
                  "understanding, challenges, and the way forward, npj Natural Hazards (2026), "
                  "doi:10.1038/s44304-026-00168-w - most dated HKH GLOFs occur in June-August",
                  "Pakistan Meteorological Department, Glaciers and Glacial Lakes under Changing "
                  "Climate in Pakistan, PMD R&D journal vol 8 issue 15"]},
    "fire": {
        "months": (4, 5, 6), "peak": (5, 6), "basis": "both",
        "why": "Pakistan's forest and scrub fire season is the hot, dry gap before the monsoon "
               "arrives. NDMA puts it at April to the end of June; a Margalla Hills inventory of "
               "299 fires found all of them in May, June and July.",
        "cites": ["NDMA, Forest Fires in Pakistan: A Threat to Nature - fire season April to the "
                  "end of June",
                  "Forest fire monitoring using spatial-statistical and geo-spatial analysis of "
                  "factors determining forest fire in Margalla Hills, Islamabad, Pakistan, "
                  "Geomatics, Natural Hazards and Risk 12 (2021), "
                  "doi:10.1080/19475705.2021.1920477 - 299 fires, all in May, June and July"]},
    "dust": {
        "months": (4, 5, 6), "peak": (5,), "basis": "official",
        "gap": "The PMD frequency analysis is a departmental technical report rather than "
               "peer-reviewed literature, and its record ends in 2000. The window is well "
               "supported for that period; no newer Pakistan dust-storm climatology was found.",
        "why": "Dust storms peak before the monsoon, when soil is driest and pre-monsoon winds are "
               "strongest. Punjab is the most exposed province.",
        "cites": ["Pakistan Meteorological Department, Analysis of Dust Storms Frequency over "
                  "Pakistan (1961-2000)"]},
    "heat": {
        "months": (4, 5, 6, 7), "peak": (5, 6), "basis": "official",
        "gap": "Both citations are published institutional assessments (PMD, GCISC) rather than "
               "peer-reviewed seasonality studies. The June 2015 Sindh heatwave is a documented "
               "event inside the window, not a climatology of it.",
        "why": "Heat peaks before the monsoon breaks. Sindh's deadly June 2015 heatwave fell in this "
               "window, and humidity after onset keeps the feels-like temperature high into July.",
        "cites": ["Pakistan Meteorological Department, Socio-Economic Impacts of Heat Wave in Sindh",
                  "Global Change Impact Studies Centre, Heat Waves Assessment and Their Future "
                  "Projections over Pakistan"]},
    "storm": {
        "months": (3, 4, 5, 6, 7, 8), "peak": (4, 5), "basis": "official",
        "gap": "The PMD thunderstorm frequency study is a departmental technical report rather "
               "than peer-reviewed literature. The pre-monsoon peak is well established in it; "
               "the secondary monsoon peak rests on weaker evidence.",
        "why": "Thunderstorms are most frequent in the pre-monsoon months, when strong surface "
               "heating meets incoming moisture, with a second monsoon peak. They are most frequent "
               "over Khyber Pakhtunkhwa and northern Punjab.",
        "cites": ["Pakistan Meteorological Department, Frequency of Thunderstorms over Pakistan"]},
    "cyclone": {
        "months": (5, 6, 10, 11), "peak": (6, 11), "basis": "peer-reviewed",
        "why": "The Arabian Sea has two cyclone seasons either side of the monsoon: pre-monsoon in "
               "May-June and post-monsoon in October-November. Over 1982-2021 those four months "
               "carried the strongest activity, with none at all in February or April.",
        "cites": ["Characterizing the Tropical Cyclones Activity over Arabian Sea (1982-2021), "
                  "Oceans 5(4):48, doi:10.3390/oceans5040048 - May, June, October and November are "
                  "the active months; no activity in February or April",
                  "Review of tropical cyclones impacting the Western Arabian Sea and Oman, Journal "
                  "of Operational Oceanography (2024), doi:10.1080/1755876X.2024.2444753 - bimodal "
                  "season; about 70% of Arabian Sea cyclones fall in May, June and November"]},
    # Rough seas off Pakistan's own coast, which is a different question from where
    # cyclones form in the basin. The cyclone months are carried over from the "cyclone"
    # entry above and rest on the same two papers. The monsoon months are declared as a
    # gap rather than dressed up: the southwest monsoon drives the high-wave period off
    # Makran and Sindh, but no Pakistan-specific wave climatology was found to pin it.
    "coastal": {
        "months": (5, 6, 7, 8, 9, 10, 11), "peak": (6, 11), "basis": "peer-reviewed",
        "why": "Two things lift the sea off Pakistan. Cyclones either side of the monsoon, in "
               "May-June and October-November, and the southwest monsoon itself, which blows "
               "steadily up the Arabian Sea from June to September and raises waves along the "
               "whole coast without any storm being present.",
        "gap": "The cyclone months are from published work on the Arabian Sea. The monsoon "
               "months rest on the monsoon wind season rather than on a published wave "
               "climatology for Pakistan's coast, which was looked for and not found.",
        "cites": ["Characterizing the Tropical Cyclones Activity over Arabian Sea (1982-2021), "
                  "Oceans 5(4):48, doi:10.3390/oceans5040048 - May, June, October and November are "
                  "the active months; no activity in February or April",
                  "Review of tropical cyclones impacting the Western Arabian Sea and Oman, Journal "
                  "of Operational Oceanography (2024), doi:10.1080/1755876X.2024.2444753 - bimodal "
                  "season; about 70% of Arabian Sea cyclones fall in May, June and November"]},
    # Seawater intrusion is the mirror image of the flood season: it is worst when the river
    # is lowest. The barrages pass least downstream at the end of the dry season, just before
    # the monsoon refills the system, which is when the sea reaches furthest up the delta.
    "intrusion": {
        "months": (11, 12, 1, 2, 3, 4, 5), "peak": (4, 5), "basis": "official",
        "why": "Salt water moves up the Indus delta when little or no river water is coming down "
               "to hold it back. That is the dry season, and it is worst in April and May, at the "
               "end of the dry season before the monsoon refills the river.",
        "gap": "The months follow the irrigation year and the recorded pattern of escapages below "
               "Kotri, not a published study of when intrusion reaches furthest inland. How much "
               "water the delta actually needs is itself disputed: published estimates run from "
               "8.7 to 35 MAF a year and the 1991 Water Apportionment Accord fixes no figure.",
        "cites": ["Final Report of the International Panel of Experts (IPOE) for Review of Studies "
                  "on Water Escapages Below Kotri Barrage (2005) - records Sindh's position that "
                  "10 MAF a year is the optimum and reviews the studies that disagree",
                  "Pakistan Water Apportionment Accord (1991), para 7 - recognises the need for "
                  "minimum escapages to the sea below Kotri without fixing a quantity, and refers "
                  "the question to further study"]},
    "snow": {
        "months": (12, 1, 2, 3), "peak": (1, 2), "basis": "both",
        "why": "Winter snow over the northern mountains, carried in by western disturbances, which "
               "peak December to March and deliver over 70% of central Pakistan's winter "
               "precipitation.",
        "cites": ["Western disturbances and climate variability: a review of recent developments, "
                  "Weather and Climate Dynamics 6, 43 (2025) - western disturbances peak December "
                  "to March; over 70% of central Pakistan's winter precipitation and 90% of its "
                  "extreme winter precipitation",
                  "Pakistan Meteorological Department, winter (December-February) seasonal climate "
                  "outlooks"]},
    "avalanche": {
        "months": (12, 1, 2, 3, 4), "peak": (2, 3, 4), "basis": "both",
        "why": "Avalanche risk builds through the snow season and runs into the spring thaw, when a "
               "warm spell loosens a deep pack. NDMA puts the highest incidence in February to "
               "April; Gilgit-Baltistan's snow cover peaks in January-February and melt begins in "
               "early April.",
        "cites": ["NDMA, Winter Contingency Plan (January to March) and avalanche guidance - "
                  "highest avalanche incidence February to April, after heavy snowfall followed by "
                  "temperature swings, wind and added snow load",
                  "Snow cover variability assessment and its interplay with hydro-climatic "
                  "characteristics in a data scarce region of Gilgit-Baltistan, Pakistan, Journal "
                  "of Environmental Management (2025) - snow-covered area peaks in January and "
                  "February at about 85-89%, melt begins in early April"]},
    "cold": {
        "months": (12, 1, 2), "peak": (1,), "basis": "both",
        "why": "The cold season over the plains and the northern valleys, set by the same western "
               "disturbances that bring the winter snow.",
        "cites": ["Western disturbances and climate variability: a review of recent developments, "
                  "Weather and Climate Dynamics 6, 43 (2025) - December to March peak season",
                  "Pakistan Meteorological Department, winter (December-February) seasonal climate "
                  "outlooks"]},
    "fog": {
        "months": (11, 12, 1, 2), "peak": (12, 1), "basis": "both",
        "why": "Dense fog forms over the Punjab plains on calm, humid winter nights, thickened by "
               "smoke held under a temperature inversion. Measured visibility in upper Punjab falls "
               "to about 200 m and at times to 50 m, which is what closes the motorways.",
        "cites": ["Impact of Aerosols on Winter Fog of Pakistan, PMD R&D journal vol 8 issue 16 - "
                  "2001-2010 surface visibility; dense fog cuts visibility to about 200 m and at "
                  "times 50 m in upper Punjab, under calm wind",
                  "Event-based fog climatology and typology for cities in the Indo-Gangetic plains, "
                  "Urban Climate (2023), doi:10.1016/j.uclim.2023.101652 - fog runs November to "
                  "February, with January the most fog-prone month"]},
    "air": {
        "months": (10, 11, 12, 1, 2), "peak": (11, 12), "basis": "both",
        "why": "Pakistan's smog season. Still air and a low inversion trap crop-residue smoke, "
               "traffic and industrial emissions near the ground. Punjab's PM2.5 climbs from late "
               "September into November, tracking satellite-detected fire counts.",
        "cites": ["Scientific Reports 13 (2023), doi:10.1038/s41598-023-39471-1 - Punjab PM2.5 "
                  "rises from late September into November, tracking crop-residue fire counts",
                  "Punjab Environmental Protection Department, smog action plans"]},
    "landslide": {
        "months": (2, 3, 4, 7, 8, 9), "peak": (7, 8), "basis": "both",
        "why": "Two seasons: monsoon rain on steep ground, and the late-winter to spring thaw, when "
               "snowmelt and western-disturbance rain arrive on already-saturated slopes. Across "
               "2003-2019 most recorded Pakistani landslides fell in the monsoon, and heavy "
               "rainfall was more than half of all triggers.",
        "cites": ["The impact of environmental change on landslides, fatal landslides, and their "
                  "triggers in Pakistan (2003-2019), Environmental Science and Pollution Research "
                  "(2022), doi:10.1007/s11356-022-24291-z - most landslides fall in the monsoon; "
                  "heavy rainfall is over half of all triggers",
                  "Western disturbances and climate variability: a review of recent developments, "
                  "Weather and Climate Dynamics 6, 43 (2025) - western disturbances bring 90% of "
                  "extreme winter precipitation over northern Pakistan, the late-winter limb"]},
    # Slow-moving hazards have no season: they are a running state of the land, not an event.
    "drought": {
        "months": tuple(range(1, 13)), "peak": (), "basis": "official",
        "why": "Drought accumulates over months and is watched all year. Its impact lands hardest "
               "when a failed monsoon is followed by a failed winter rain.",
        "cites": ["Pakistan Meteorological Department, National Drought Monitoring Centre, monthly "
                  "drought bulletins"]},
    "food": {
        "months": tuple(range(1, 13)), "peak": (), "basis": "official",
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
            "days_to_start": days, "note": note, "why": w["why"], "cites": list(w["cites"]),
            # What kind of evidence the window rests on, and - where it rests on
            # practice rather than a published study - an explicit admission.
            "basis": w.get("basis", "unstated"), "gap": w.get("gap")}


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
