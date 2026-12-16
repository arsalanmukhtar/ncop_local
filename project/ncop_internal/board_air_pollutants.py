"""Air pollution that is NOT PM2.5: the sub-index the board was not reading.

WHY THIS EXISTS
---------------
The board's air hazard is the US EPA AQI, and the EPA defines the AQI as the MAXIMUM of the
per-pollutant sub-indices - not as the PM2.5 sub-index. `aqi_engine` implements the full
definition, and `aqi_watch.outlook` already computes it: every snapshot carries a
`pollutants` block with each pollutant's sub-index and the `dominant` one, worked out from
CAMS data that `aqi_watch.cams_days` fetches for all six pollutants in a single request.

The Decision Board never read that block. `_air` read `observed` and `forecast`, both of
which are PM2.5. So nothing new is fetched or computed here - this reads a block the system
was already building and throwing away.

WHY IT MATTERS, MEASURED
------------------------
Measured 9 Dec 2026 over 12 Pakistani cities through aqi_watch.cams_days:

  30-day window (winter only)   PM2.5 drives 97.9% of city-days, ozone 2.1%,
                                EPA category changes on 0 of 420.
  92-day window (back to Sept)  PM2.5 drives 73.9%, OZONE 25.6%, PM10 0.5%.
                                The EPA category changes on 139 of 1164 city-days (11.9%).
                                The PM2.5-only number understates the AQI by a median of 22
                                points, up to 95.

So the winter answer and the year-round answer are different, and the winter answer is the
misleading one. Lahore on 8 Sep 2026: ozone drives AQI 212 (very unhealthy) where PM2.5
alone reads 162 (unhealthy) - the board would have shown Advisory where the EPA says Warning.
This is not a model artefact: CAMS's own 2026 assessment ranks Lahore among the cities with
"extremely poor" ground-level ozone, and ozone forms from heat and sunlight, which is why it
peaks before the smog season rather than during it.

WHAT IT IS ALLOWED TO CLAIM
---------------------------
Much less than the PM2.5 lane, and the wording says so every time:

  * NO ground station in Pakistan measures ozone, NO2, SO2, CO or PM10 - the snapshot's own
    `measured` flags record this. These sub-indices are raw CAMS model output with no station
    correction and no local backtest, where the PM2.5 forecast has both (hit rate 61-71% by
    lead over 2,446 city-days). Confidence is therefore fixed low and the text says
    "modelled" and "no ground station measures it in Pakistan".
  * It only ever ADDS a reading. The caller keeps the worst per district and day, so a
    measured PM2.5 reading at the same or a higher level always wins.
  * It never reports PM2.5. That lane is station-corrected and better; duplicating it here
    with raw CAMS would make the board worse.
"""
import logging

log = logging.getLogger(__name__)

# Raw CAMS, no station correction, no local skill record. The PM2.5 forecast's own
# confidence runs 0.61-0.71 from a measured backtest; this must sit below that.
MODEL_ONLY_CONF = 0.45
SRC = "CAMS model (no ground station in Pakistan measures this)"
NAME = {"o3": "ozone", "no2": "nitrogen dioxide", "so2": "sulphur dioxide",
        "co": "carbon monoxide", "pm10": "coarse particles (PM10)"}
# Ozone is a midday-sunlight pollutant, so the advice differs from the PM2.5 advice.
ADVICE = {"o3": "worst in the afternoon sun, so shift outdoor work to early morning"}
SKIP = ("pm25",)                 # the station-corrected lane owns PM2.5


def _num(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f else None


def readings(aq, locate, lead_of, level_of, word_of, stale=False):
    """Air entries driven by a pollutant other than PM2.5.

    Returns (list of (district index, entry dict), status row). `level_of` maps an EPA
    category key to the board's 0-4 ladder; `word_of` turns that level into plain words.
    Adds nothing when the dominant pollutant is PM2.5, which is most of the year.
    """
    pol = ((aq or {}).get("pollutants") or {})
    cities = pol.get("cities") or []
    if not cities:
        return [], {"id": "aq_pollutants", "label": "Pollutants other than PM2.5 (CAMS)",
                    "state": "unavailable", "as_of": None,
                    "detail": ("the Air Quality Watch snapshot carries no pollutant block; "
                               "open the Air Quality Watch story once to build it")}
    measured = pol.get("measured") or {}
    # Snapshots written before 9 Dec 2026 carry no lon/lat in this block, so the city is
    # placed by name from the blocks that do. Without this the feature would do nothing at
    # all until every snapshot had been rebuilt - and would have crashed on None.
    where = {}
    for blk in ("observed", "forecast"):
        for oc in ((aq or {}).get(blk) or {}).get("cities") or []:
            nm = str(oc.get("city") or "").strip().lower()
            if nm and _num(oc.get("lon")) is not None and _num(oc.get("lat")) is not None:
                where.setdefault(nm, (oc["lon"], oc["lat"]))
    out, driven, seen = [], 0, set()
    for c in cities:
        lon, lat = _num(c.get("lon")), _num(c.get("lat"))
        if lon is None or lat is None:
            lon, lat = where.get(str(c.get("city") or "").strip().lower(), (None, None))
        i = None if lon is None or lat is None else locate(lon, lat)
        for slot in ("last", "next"):
            blk = c.get(slot)
            if not blk:
                continue
            dom = blk.get("dominant")
            if not dom or dom in SKIP:
                continue
            driven += 1
            if i is None:
                continue
            sub = (blk.get("sub") or {}).get(dom) or {}
            aqi = _num(sub.get("aqi"))
            if aqi is None:
                continue
            # The sub-index must beat the station PM2.5 number, or the better lane already
            # says everything this one could.
            pm = _num(blk.get("pm25_station_aqi"))
            if pm is not None and aqi <= pm:
                continue
            day = lead_of(blk.get("date"))
            if day is None or day < 0 or day > 6:
                continue
            from . import aqi_engine as ae
            lvl = level_of(ae.category(int(round(aqi))))
            if not lvl:
                continue
            if (i, day, dom) in seen:
                continue
            seen.add((i, day, dom))
            conc, unit = sub.get("conc"), sub.get("unit") or ""
            avg = sub.get("avg") or ""
            bits = [f"{NAME.get(dom, dom)} is the worst pollutant here, not PM2.5"]
            if conc is not None:
                bits.append(f"{conc:g} {unit} ({avg})".strip())
            bits.append(f"AQI {int(round(aqi))} ({word_of(lvl)})")
            if pm is not None:
                bits.append(f"PM2.5 alone would read AQI {int(round(pm))}")
            if ADVICE.get(dom):
                bits.append(ADVICE[dom])
            note = ("modelled only - no ground station in Pakistan measures "
                    f"{NAME.get(dom, dom)}, and this figure has no station correction and no "
                    "local backtest behind it, unlike the PM2.5 numbers")
            out.append((i, {"h": "air", "lvl": lvl, "day": day, "v": "; ".join(bits),
                            "src": SRC, "conf": MODEL_ONLY_CONF * (0.7 if stale else 1),
                            "people": None, "note": note, "stale": stale}))
    unmeasured = sorted(k for k, v in measured.items() if not v)
    return out, {
        "id": "aq_pollutants", "label": "Pollutants other than PM2.5 (CAMS)",
        "state": "ok",
        "as_of": (aq or {}).get("generated_at"),
        "detail": (f"{len(cities)} city slot(s) checked; {driven} where a pollutant other than "
                   f"PM2.5 is the worst; {len(out)} reading(s) added. The US EPA AQI is the "
                   "highest sub-index across pollutants, not the PM2.5 one. Raises a level only "
                   "where it beats the station PM2.5 figure, always at low confidence: "
                   + (f"no ground station in Pakistan measures {', '.join(unmeasured)}"
                      if unmeasured else "measurement coverage unknown")),
    }
