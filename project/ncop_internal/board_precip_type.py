"""What is actually falling out of the sky, written onto readings the board already made.

WHY
---
The board can say "rain" and it can say "snow". It has no way to say FREEZING RAIN - the one
winter condition that neither lane expresses and the one that glazes a road with ice. ECMWF's
precipitation-type field carries it, and `district_reports` has reported that field for the
reports page all along, so nothing new is fetched here: this module reads the report the board
is already paying for and turns it into one sentence on the entries above it.

WHAT IT IS ALLOWED TO DO
------------------------
Annotate only. It never raises a level, never adds an entry and never changes one. The reason
is not caution for its own sake - a precipitation TYPE is not a quantity. "Freezing rain" says
nothing about how much is falling, so it cannot be put on a 0-4 ladder that means severity.
The amount is already on the board from the rain and snow lanes; this says what form it takes.

MEASURED 9 Dec 2026 (one IFS run, 163 districts, the frames of the first four dates)
------------------------------------------------------------------------------------
  Rain                  35-97 districts per frame
  Snow / ice pellets    18-25 districts per frame
  Mixed / wet snow      1-2 districts per frame
  Freezing rain         1 district, on one frame
The dangerous categories are rare, which is exactly why a lane that only counts millimetres
will never surface them: they are lost in a national view and they matter locally.

WHAT IT DOES NOT SAY
--------------------
It does not tell a snow entry that it is snowing, or a rain entry that it is raining - those
carry no information. It annotates where the FORM is not what the hazard already implies.
The report's frames are sub-daily (3-hourly out to 144 h), so a day takes the WORST form seen
in it: a dawn of freezing rain is not cancelled by an afternoon of plain rain.
"""
import logging

log = logging.getLogger(__name__)

# district_reports.PTYPE bands these: 1 Rain, 2 Mixed / wet snow, 3 Snow / ice pellets,
# 4 Freezing rain or drizzle. Level 1 is never annotated - "it is raining" is not news.
FORM = {
    2: "some of it falling as wet snow mixed with rain",
    3: "falling as snow or ice pellets",
    4: "some of it falling as freezing rain, which glazes roads and power lines with ice",
}
MIN_FORM = 2                      # below this the form adds nothing to what the lane says
# A hazard is not told the form it already means.
REDUNDANT = {"snow": (3,), "rain": (1,)}
# The hazards worth telling. Cold is first on purpose: a frost with freezing rain on it is a
# different night from a dry frost, and the cold lane cannot see precipitation at all.
WEATHER_HAZARDS = ("cold", "snow", "rain")
MARK = "falling as"              # idempotence: never write the same sentence twice


def _worst_by_day(doc, lead_of):
    """{(district index, day) -> worst precipitation-type level seen that day}."""
    worst = {}
    for fi, f in enumerate(doc.get("frames") or []):
        day = lead_of(f.get("date"))
        if day is None or day < 0:
            continue
        for i, lvl in enumerate((doc.get("records") or [{}])[fi].get("level") or []):
            lvl = int(lvl)
            if lvl < MIN_FORM:
                continue
            key = (i, day)
            if lvl > worst.get(key, 0):
                worst[key] = lvl
    return worst


def annotate(entries, doc, lead_of):
    """Add the form of the precipitation to entries the board has already made.

    Returns how many entries were annotated. Mutates the dicts in `entries` in place and
    adds nothing to the list - a caller can rely on len(entries) being unchanged.
    """
    if not doc:
        return 0
    worst = _worst_by_day(doc, lead_of)
    if not worst:
        return 0
    n = 0
    for i, e in entries:
        h = e.get("h")
        if h not in WEATHER_HAZARDS or e.get("day") is None:
            continue
        lvl = worst.get((i, int(e["day"])))
        if lvl is None or lvl in REDUNDANT.get(h, ()):
            continue
        if MARK in (e.get("note") or ""):
            continue                       # already said, on an earlier pass
        e["note"] = ((e["note"] + " · ") if e.get("note") else "") + FORM[lvl]
        n += 1
    return n


def row(doc, annotated, state=None):
    """The board's status row for this annotator.

    `state` is the precipitation-type report's own state. Without it this row called a report
    that was merely still building "unavailable", which reads as broken: the report takes a
    few minutes on a cold start and then arrives perfectly well.
    """
    if not doc:
        preparing = state == "preparing"
        return {"id": "precip_form", "label": "What is falling (ECMWF precipitation type)",
                "state": "preparing" if preparing else "unavailable", "as_of": None,
                "detail": ("the precipitation-type report is still being built; the form of the "
                           "precipitation is written on as soon as it lands"
                           if preparing else "the precipitation-type report could not be built")}
    return {"id": "precip_form", "label": "What is falling (ECMWF precipitation type)",
            "state": "ok", "as_of": doc.get("run"),
            "detail": (f"wrote the form of the precipitation onto {annotated} reading(s). "
                       "Raises no level - a type is not an amount, and the amount is already "
                       "on the rain and snow rows")}
