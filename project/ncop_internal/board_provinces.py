"""Provincial analysis: the board's district rows added up the way a province acts on them.

WHAT THIS IS
    The Decision Board ranks 162 districts. A province is who actually moves: a PDMA has one
    operations room, one stock of relief goods and one set of roads, and it needs to know
    whether this is a provincial event or a district one. This module answers that from the
    board's OWN entries.

WHAT IT IS NOT
    It fetches nothing, computes no hazard and reads no raster. Every number here was already
    worked out by decision_board.build() and is already in the board document - exactly the
    discipline board_outlook keeps. If this module is deleted the board still builds.

THE THREE RULES THAT MATTER, AND WHY THEY ARE NOT THE OBVIOUS ONES
    1. A PROVINCE'S LEVEL IS ITS WORST DISTRICT, NOT ITS AVERAGE. Averaging would bury a
       Severe district inside a quiet province - Shangla sits in a Khyber Pakhtunkhwa of 34
       districts, and the December 2026 landslide alert was about Shangla. The same reasoning
       the board already applies inside a district, where a level is the worst band covering a
       tenth of the AREA rather than a band of the district mean, applies again one level up.
       So the headline is the worst district, and the SPREAD is given beside it: how many
       districts sit at each level, and what share of the province's people live in them.

    2. PEOPLE ARE NEVER ADDED ACROSS HAZARDS. A district under both heavy rain and a gale
       would otherwise have its population counted twice, and a province with eight hazards
       could report more people than live in it. Exposure is therefore summed WITHIN a hazard
       and never across, and the provincial headline quotes the largest single hazard, named.
       This is the same trap district_reports avoids when it anchors population to the census.

    3. SHARE OF PEOPLE, NOT SHARE OF DISTRICTS. Balochistan has 37 districts and 14.9 million
       people; Punjab has 36 districts and 127.7 million. "Nine districts affected" means
       something very different in each, so every count here carries the population behind it.
       Measured from the board's own exposure totals, not from a table typed here.

LITERATURE
    * WMO-No. 1150, "WMO Guidelines on Multi-hazard Impact-based Forecast and Warning
      Services", Part I (2015) and Part II (2021) - warnings are judged by what the weather
      will DO to people and infrastructure. The provincial roll-up therefore leads with people
      and exposure, not with the count of districts.
    * Mileti & Sorensen, ORNL-6609 (1990) - SOURCE, HAZARD, LOCATION, TIME, GUIDANCE. A
      provincial row carries all five, so it can be lifted into a bulletin unchanged.
    * UNDRR, "Hazard Definition and Classification Review" (2020) and the Sendai Framework
      monitoring indicators, which are reported at sub-national administrative level - the
      province is the unit national reporting is actually built on.

WHAT IS NOT APPROVED
    The 0-4 ladder is an NCOP proposal and so is the provincial roll-up rule above. NDMA has
    not approved either. Nothing here changes a district's level.
"""
from __future__ import annotations

VERSION = 1

# Province display names and the order a Pakistani bulletin lists them in (north to south,
# then the territories). Taken from the board's own meta values, normalised once.
ORDER = ["Punjab", "Sindh", "Khyber Pakhtunkhwa", "Balochistan",
         "Gilgit-Baltistan", "Azad Jammu and Kashmir", "Islamabad"]
DISPLAY = {
    "punjab": "Punjab", "sindh": "Sindh",
    "khyber pakhtunkhwa": "Khyber Pakhtunkhwa", "kpk": "Khyber Pakhtunkhwa",
    "balochistan": "Balochistan",
    "gilgit baltistan": "Gilgit-Baltistan", "gilgit-baltistan": "Gilgit-Baltistan",
    "azad kashmir": "Azad Jammu and Kashmir", "azad jammu and kashmir": "Azad Jammu and Kashmir",
    "ajk": "Azad Jammu and Kashmir", "kashmir": "Azad Jammu and Kashmir",
    "federal capital": "Islamabad", "islamabad": "Islamabad",
    "islamabad capital territory": "Islamabad", "ict": "Islamabad",
}
# Short forms for a bulletin headline, where the full names do not fit.
ABBR = {"Punjab": "PB", "Sindh": "SD", "Khyber Pakhtunkhwa": "KP", "Balochistan": "BA",
        "Gilgit-Baltistan": "GB", "Azad Jammu and Kashmir": "AJK", "Islamabad": "ICT"}

NOTES = [
    "A province's level is its WORST district, never an average: averaging hides a single "
    "Severe district inside a large quiet province.",
    "People are added up WITHIN a hazard and never across hazards, so nobody is counted twice. "
    "The headline figure is the largest single hazard, and it is named.",
    "Counts of districts are always given with the population behind them, because a district "
    "in Punjab and a district in Balochistan are not the same size.",
    "Nothing here changes a district's level, and nothing here is fetched: the whole roll-up is "
    "composed from the district rows already on the board.",
]


def display(raw) -> str:
    """Canonical province name for anything the district meta might hold."""
    key = str(raw or "").replace("_", " ").replace("-", " ").strip().lower()
    return DISPLAY.get(key, (str(raw or "Other").replace("_", " ").strip().title()))


def _order_key(name):
    try:
        return (ORDER.index(name), name)
    except ValueError:
        return (len(ORDER), name)


def compose(districts, hazards, ladder, lanes=None, horizon=None, infra_labels=None, days=None):
    """The provincial document.

    districts   the board's districts list (each with province, population, hazards)
    hazards     {code: label}
    ladder      ["Normal", "Watch", ...]
    lanes       {code: "background"} - background lanes are rolled up but never rank a province
    horizon     decision_board's horizon block, so a province never speaks past a hazard's reach
    days        how many days to roll up; defaults to the horizon's own span
    """
    lanes = dict(lanes or {})
    per_hazard_horizon = dict((horizon or {}).get("per_hazard") or {})
    span = int(days or (horizon or {}).get("days") or 7)
    top = len(ladder or []) - 1

    buckets = {}
    for d in districts:
        name = display(d.get("province"))
        b = buckets.setdefault(name, {"districts": [], "pop": 0})
        b["districts"].append(d)
        b["pop"] += int(d.get("population") or 0)

    out = []
    for name, b in buckets.items():
        rows = b["districts"]
        pop = b["pop"]
        n = len(rows)
        # ---- per hazard, per day: worst level, who is under it, what is under it
        by_hz = {}
        for d in rows:
            dp = int(d.get("population") or 0)
            for e in d.get("hazards") or []:
                h, lvl, day = e.get("h"), int(e.get("lvl") or 0), e.get("day")
                if not lvl or h not in hazards:
                    continue
                if day is not None and (day < 0 or day >= span):
                    continue
                cap = per_hazard_horizon.get(h)
                if day is not None and cap is not None and day > cap:
                    continue           # past this hazard's measured level horizon: it may not rank
                # people starts as None, NOT 0. Several hazards carry no exposure figure at all
                # (air pollution counts nobody by design, and a background lane has no area), and
                # printing "0 people affected" where the honest answer is "not counted" is a
                # statement the data does not support - it reads as an all-clear.
                slot = by_hz.setdefault(h, {"worst": 0, "days": {}, "names": {}, "people": None,
                                            "pop_at": {}, "x": {}, "conf": []})
                slot["worst"] = max(slot["worst"], lvl)
                dk = "static" if day is None else int(day)
                cur = slot["days"].get(dk, 0)
                slot["days"][dk] = max(cur, lvl)
                # A district is named once per hazard, at its worst level for that hazard.
                if slot["names"].get(d["name"], 0) < lvl:
                    slot["names"][d["name"]] = lvl
                if e.get("conf") is not None:
                    slot["conf"].append(float(e["conf"]))
        for h, slot in by_hz.items():
            # people: the largest single-day figure for this hazard, summed over the districts
            # that carry one on that day. Summing over days would count the same district on
            # consecutive days of one spell; summing over hazards would count a person twice.
            per_day = {}
            per_day_x = {}
            for d in rows:
                for e in d.get("hazards") or []:
                    if e.get("h") != h or not e.get("lvl"):
                        continue
                    day = e.get("day")
                    if day is not None and (day < 0 or day >= span):
                        continue
                    cap = per_hazard_horizon.get(h)
                    if day is not None and cap is not None and day > cap:
                        continue
                    dk = "static" if day is None else int(day)
                    if e.get("people"):
                        got = per_day.setdefault(dk, {})
                        got[d["name"]] = max(got.get(d["name"], 0), int(e["people"]))
                    for xk, xv in (e.get("x") or {}).items():
                        if xv:
                            gx = per_day_x.setdefault(dk, {}).setdefault(xk, {})
                            gx[d["name"]] = max(gx.get(d["name"], 0), xv)
            if per_day:
                peak_day = max(per_day, key=lambda k: sum(per_day[k].values()))
                slot["people"] = int(sum(per_day[peak_day].values()))
                slot["people_day"] = None if peak_day == "static" else peak_day
                slot["x"] = {k: round(sum(v.values()), 1) for k, v in (per_day_x.get(peak_day) or {}).items()}
            # population living in districts this hazard reaches, by level
            at = {}
            for d in rows:
                lvl = slot["names"].get(d["name"])
                if lvl:
                    a = at.setdefault(lvl, {"districts": 0, "people": 0})
                    a["districts"] += 1
                    a["people"] += int(d.get("population") or 0)
            slot["pop_at"] = {str(k): v for k, v in sorted(at.items(), reverse=True)}
            slot["conf"] = round(sum(slot["conf"]) / len(slot["conf"]), 2) if slot["conf"] else None
            slot["days"] = {str(k): v for k, v in sorted(slot["days"].items(), key=lambda kv: (kv[0] == "static", kv[0]))}
            slot["names"] = [{"d": k, "lvl": v} for k, v in sorted(slot["names"].items(), key=lambda kv: (-kv[1], kv[0]))]

        ranking = {h: s for h, s in by_hz.items() if h not in lanes}
        worst = max([s["worst"] for s in ranking.values()] or [0])
        # Which districts sit at the province's worst level, on any ranking hazard
        at_worst = sorted({x["d"] for s in ranking.values() for x in s["names"] if x["lvl"] == worst and worst})
        pop_at_worst = sum(int(d.get("population") or 0) for d in rows if d["name"] in set(at_worst))
        # The headline exposure: the single hazard that reaches the most people here.
        lead_h, lead = None, None
        for h, s in sorted(ranking.items(), key=lambda kv: (-(kv[1].get("people") or 0), -kv[1]["worst"], kv[0])):
            if s.get("people"):
                lead_h, lead = h, s
                break
        # The earliest day anything in this province reaches Warning or worse.
        first_bad = None
        for s in ranking.values():
            for dk, lvl in s["days"].items():
                if lvl >= 3 and dk != "static":
                    first_bad = int(dk) if first_bad is None else min(first_bad, int(dk))
        out.append({
            "name": name, "abbr": ABBR.get(name, name[:3].upper()),
            "districts": n, "population": pop,
            "worst": worst, "worst_label": (ladder or [])[worst] if worst < len(ladder or []) else None,
            "at_worst": at_worst, "people_at_worst": pop_at_worst,
            "share_at_worst": round(pop_at_worst / pop, 3) if pop else None,
            "first_warning_day": first_bad,
            "lead_hazard": lead_h,
            "lead_people": (lead or {}).get("people"),
            "lead_day": (lead or {}).get("people_day"),
            "lead_x": (lead or {}).get("x") or {},
            "hazards": {h: {k: v for k, v in s.items() if k != "conf" or v is not None}
                        for h, s in sorted(by_hz.items(), key=lambda kv: (-kv[1]["worst"], kv[0]))},
            "ranked_hazards": sorted(ranking, key=lambda h: (-ranking[h]["worst"], h)),
            "background_hazards": sorted(h for h in by_hz if h in lanes),
            "quiet": worst == 0,
        })
    out.sort(key=lambda p: (-p["worst"], -(p["people_at_worst"] or 0), _order_key(p["name"])))
    national = {
        "provinces": len(out),
        "districts": sum(p["districts"] for p in out),
        "population": sum(p["population"] for p in out),
        "at_or_above": {},
    }
    for lvl in range(1, (top + 1) or 1):
        hit = [p for p in out if p["worst"] >= lvl]
        if hit:
            national["at_or_above"][str(lvl)] = {"provinces": len(hit),
                                                 "names": [p["name"] for p in hit]}
    return {"version": VERSION, "order": list(ORDER), "provinces": out,
            "national": national, "span_days": span, "notes": list(NOTES)}


def headline(doc, hazards, ladder) -> str:
    """One sentence an operator can read out. Empty when nothing is raised anywhere."""
    provs = [p for p in (doc or {}).get("provinces") or [] if p["worst"] >= 1]
    if not provs:
        n = (doc or {}).get("national", {}).get("provinces") or 0
        return f"Nothing is raised in any of the {n} provinces and territories looked at." if n else ""
    top = provs[0]
    lab = (ladder or [])[top["worst"]] if top["worst"] < len(ladder or []) else str(top["worst"])
    bits = [f"{top['name']} is the worst placed at {lab}"]
    if top["at_worst"]:
        names = top["at_worst"]
        shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
        bits.append(f"in {shown}")
    if top.get("lead_hazard"):
        lh = hazards.get(top["lead_hazard"], top["lead_hazard"])
        if top.get("lead_people"):
            bits.append(f"with {int(top['lead_people']):,} people under {lh.lower()}")
    rest = [p["name"] for p in provs[1:]]
    tail = ""
    if rest:
        tail = (f" {len(rest)} other province{'s' if len(rest) > 1 else ''} also "
                f"{'have' if len(rest) > 1 else 'has'} something raised: {', '.join(rest)}.")
    return " ".join(bits).replace(" ,", ",") + "." + tail
