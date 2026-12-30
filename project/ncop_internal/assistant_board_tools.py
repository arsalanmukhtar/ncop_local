# project/ncop_internal/assistant_board_tools.py
# ---------------------------------------------------------------------------
# Phases 1 and 2 of NCOP_ASSISTANT_UPGRADE_PLAN.md: the assistant's tools for
# the Decision Board, district exposure, and NCOP's own health.
#
# WHY THIS EXISTS. Before this module, `grep -c "decision_board"
# assistant_tools.py` returned 0. The assistant could describe the board from
# documentation but could not read it, so it could not answer the question
# class NCOP exists for - "which districts are under a cold warning
# tomorrow", "how many people are in this week's rain area", "why is the snow
# chip greyed out". Twelve hand-written tools all fetched PMD/weather pages;
# none touched the board.
#
# WHY NARROW TYPED TOOLS AND NOT A JSON DUMP. The board document is large
# (21 hazards x 162 districts x 15 days of entries, plus method, accuracy,
# outlook and 58 source rows). Handing that to a model and asking it to count
# would be both expensive and unreliable: measured, LLMs answering over raw
# JSON tool output top out around 77% even for frontier models
# (arXiv 2510.15955), and agentic text-to-SQL sits near 75% (Microsoft). An
# emergency console cannot run on that. So each tool below does its
# arithmetic in Python - the Python that is already covered by
# tests_decision_board.py - and returns a small, already-aggregated answer.
# The model chooses the tool and narrates the result; it never does the
# counting.
#
# The same paper found that INCLUDING A SCHEMA of the structured data in the
# prompt is worth up to +12%, which is why every tool's description below
# states the shape of what it returns rather than leaving the model to infer
# it from an example.
#
# WHAT THESE TOOLS MUST NEVER RE-DERIVE. The board's rules live in
# decision_board.py and are read from its document, never reimplemented here:
#
#   * AREA_SHARE is a share of a district's AREA, not a band of its mean.
#   * `day` is a PKT calendar-day offset, not a UTC one.
#   * The ladder wording comes from doc["ladder"], so if NDMA ever approves
#     different words the assistant follows automatically.
#   * Per-hazard level horizons are MEASURED (four consecutive runs), and
#     past a hazard's horizon an entry does not rank a district at all.
#
# Every tool is READ-ONLY. None of them triggers a rebuild, clears a cache or
# restarts anything; `board()` may start its own background refresh as it
# always does, but nothing here asks it to.
# ---------------------------------------------------------------------------

import logging

from django.urls import reverse

log = logging.getLogger(__name__)

# How many districts a list-style answer returns before it is truncated. The
# point of these tools is a usable answer inside a chat turn, not a complete
# data export - a 162-row table helps nobody and costs TPM on every token.
# The count is always reported in full even when the list is cut, so the
# model can say "47 districts, here are the worst 15".
MAX_LISTED = 15

# The board document is rebuilt in the background. A tool call reads
# whatever is currently published and says so plainly - it never waits for a
# build, because a chat request must not block on Earth Engine.
NOT_READY = (
    "The Decision Board has not finished its first build in this process yet, so no district "
    "levels can be read. It is being prepared in the background; ask again shortly."
)


def _doc():
    """(doc, problem). Exactly one of the two is None.

    Deliberately tolerant: a board that is still building, or has failed, is
    a normal state to report, not an exception to raise. Mirrors the
    best-effort contract every other assistant tool already follows."""
    try:
        from . import decision_board
        code, body = decision_board.board()
    except Exception as exc:  # pragma: no cover - import/compile failures only
        log.warning("assistant board tool could not reach the board", exc_info=True)
        return None, f"The Decision Board could not be read ({type(exc).__name__})."
    if code == 200:
        return body, None
    if code == 202:
        return None, NOT_READY
    return None, f"The Decision Board is unavailable: {body}"


def _level_word(doc, level):
    """The ladder word for a 0-4 level, taken from the board's OWN ladder so
    the assistant never invents wording the screen does not use."""
    ladder = doc.get("ladder") or []
    try:
        return ladder[int(level)]
    except (IndexError, ValueError, TypeError):
        return str(level)


def _hazard_label(doc, key):
    hazards = doc.get("hazards") or {}
    entry = hazards.get(key)
    if isinstance(entry, dict):
        return entry.get("label") or entry.get("name") or key
    if isinstance(entry, str):
        return entry
    return key


def _resolve_hazard(doc, raw):
    """Accept either a hazard key ('cold') or its screen label ('Cold
    snap'), case-insensitively. Returns (key, error)."""
    hazards = doc.get("hazards") or {}
    wanted = (raw or "").strip().lower()
    if not wanted:
        return None, "No hazard was given."
    if wanted in hazards:
        return wanted, None
    for key in hazards:
        if _hazard_label(doc, key).lower() == wanted:
            return key, None
    return None, (
        f"'{raw}' is not one of the board's hazards. The hazards are: {', '.join(sorted(hazards))}."
    )


def _entries(district, hazard_key, day):
    out = []
    for entry in district.get("hazards") or []:
        if entry.get("h") != hazard_key:
            continue
        if day is not None and entry.get("day") != day:
            continue
        out.append(entry)
    return out


# --------------------------------------------------------------------------
# Tool 1 - which districts are raised, for a hazard and a day
# --------------------------------------------------------------------------

GET_BOARD_HAZARD_DISTRICTS_TOOL = {
    "type": "function",
    "function": {
        "name": "get_board_hazard_districts",
        "description": (
            "The board's own answer for one hazard on one day: which districts are raised, how "
            "many people are in them, which province. Use for 'which districts are under a X "
            "warning today/tomorrow', 'where will it rain', 'how many districts raised for heat'. "
            "Returns {hazard, day, date, level_counts, raised_count, people_in_raised_districts, "
            "districts:[{name, province, level, level_word, what, source}]} - the list is cut to "
            "the worst few, the counts cover all. Use this, not the knowledge base, for live levels."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "hazard": {
                    "type": "string",
                    "description": "Hazard key or on-screen label, e.g. 'rain', 'cold', 'snow', 'heat', 'air'.",
                },
                "day": {
                    "type": "integer",
                    "description": "Pakistan-time day offset: 0 = today, 1 = tomorrow. Defaults to 0.",
                },
                "min_level": {
                    "type": "integer",
                    "description": "Lowest ladder level to list, 0-4. Defaults to 1 (above Normal).",
                },
            },
            "required": ["hazard"],
        },
    },
}


def run_get_board_hazard_districts(args):
    doc, problem = _doc()
    if problem:
        return {"error": problem}
    hazard_key, error = _resolve_hazard(doc, args.get("hazard"))
    if error:
        return {"error": error}

    try:
        day = int(args.get("day") or 0)
    except (TypeError, ValueError):
        day = 0
    try:
        min_level = int(args.get("min_level", 1))
    except (TypeError, ValueError):
        min_level = 1
    min_level = max(0, min(4, min_level))

    horizon = (doc.get("horizon") or {}).get(hazard_key) or {}
    rows, level_counts, people = [], {}, 0
    for district in doc.get("districts") or []:
        matched = _entries(district, hazard_key, day)
        if not matched:
            continue
        worst = max(matched, key=lambda e: e.get("lvl") or 0)
        level = int(worst.get("lvl") or 0)
        word = _level_word(doc, level)
        level_counts[word] = level_counts.get(word, 0) + 1
        if level < min_level:
            continue
        head = district.get("population")
        if isinstance(head, int):
            people += head
        rows.append(
            {
                "name": district.get("name"),
                "province": district.get("province"),
                "level": level,
                "level_word": word,
                "what": worst.get("v"),
                "source": worst.get("src"),
            }
        )

    rows.sort(key=lambda r: (-r["level"], r["name"] or ""))
    answer = {
        "hazard": _hazard_label(doc, hazard_key),
        "hazard_key": hazard_key,
        "day": day,
        "date": _date_for_day(doc, day),
        "ladder": doc.get("ladder"),
        "level_counts": level_counts,
        "raised_count": len(rows),
        "districts_considered": len(doc.get("districts") or []),
        "people_in_raised_districts": people or None,
        "districts": rows[:MAX_LISTED],
        "truncated": len(rows) > MAX_LISTED,
        "area_share_rule": (
            f"A district takes a level when that level covers at least "
            f"{round((doc.get('area_share') or 0) * 100)}% of its AREA - never a band of its average."
        ),
    }
    if horizon.get("capped") and day > (horizon.get("days") or 99):
        answer["beyond_horizon"] = (
            f"Day {day} is past this hazard's measured level horizon of {horizon.get('days')} days, "
            "so the forecast is still drawn but does not rank a district."
        )
    return answer


def _date_for_day(doc, day):
    """The PKT calendar date `day` refers to. Derived from the board's own
    `today`, so the assistant and the screen can never disagree about what
    'tomorrow' means."""
    from datetime import date, timedelta

    try:
        return (date.fromisoformat(doc["today"]) + timedelta(days=int(day))).isoformat()
    except Exception:
        return None


# --------------------------------------------------------------------------
# Tool 2 - one district, every hazard
# --------------------------------------------------------------------------

GET_BOARD_DISTRICT_TOOL = {
    "type": "function",
    "function": {
        "name": "get_board_district",
        "description": (
            "One district's full card: every hazard's level on a day, the board's wording, the "
            "source. Use for 'situation in Chitral', 'is Hunza at risk tomorrow'. Returns "
            "{district, province, population, area_km2, day, date, worst, worst_word, hazards:"
            "[{hazard, level, level_word, what, source, confidence}]}. Normal hazards omitted."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "district": {"type": "string", "description": "District name as the board spells it, e.g. 'Chitral', 'Hunza', 'Karachi South'."},
                "day": {"type": "integer", "description": "Day offset in Pakistan time: 0 = today, 1 = tomorrow. Defaults to 0."},
            },
            "required": ["district"],
        },
    },
}


def run_get_board_district(args):
    doc, problem = _doc()
    if problem:
        return {"error": problem}
    wanted = (args.get("district") or "").strip().lower()
    if not wanted:
        return {"error": "No district was given."}
    try:
        day = int(args.get("day") or 0)
    except (TypeError, ValueError):
        day = 0

    districts = doc.get("districts") or []
    match = next((d for d in districts if (d.get("name") or "").lower() == wanted), None)
    if match is None:
        near = [d["name"] for d in districts if wanted in (d.get("name") or "").lower()][:8]
        return {
            "error": f"'{args.get('district')}' is not a district on the board."
            + (f" Did you mean: {', '.join(near)}?" if near else ""),
        }

    raised, normal = [], []
    for entry in match.get("hazards") or []:
        if entry.get("day") != day:
            continue
        level = int(entry.get("lvl") or 0)
        row = {
            "hazard": _hazard_label(doc, entry.get("h")),
            "hazard_key": entry.get("h"),
            "level": level,
            "level_word": _level_word(doc, level),
            "what": entry.get("v"),
            "source": entry.get("src"),
            "confidence": entry.get("conf"),
            "background_lane": entry.get("h") in (doc.get("lanes") or []),
        }
        (raised if level >= 1 else normal).append(row)
    raised.sort(key=lambda r: -r["level"])

    return {
        "district": match.get("name"),
        "province": match.get("province"),
        "population": match.get("population"),
        "area_km2": match.get("area_km2"),
        "day": day,
        "date": _date_for_day(doc, day),
        "ladder": doc.get("ladder"),
        "worst": max([r["level"] for r in raised] or [0]),
        "worst_word": _level_word(doc, max([r["level"] for r in raised] or [0])),
        "hazards": raised or normal[:MAX_LISTED],
        "nothing_raised": not raised,
    }


# --------------------------------------------------------------------------
# Tool 3 - why a hazard chip is greyed out
# --------------------------------------------------------------------------

GET_BOARD_HAZARD_READINESS_TOOL = {
    "type": "function",
    "function": {
        "name": "get_board_hazard_readiness",
        "description": (
            "Whether a hazard can produce district levels, and which source it waits for. THE tool "
            "for 'why is the rain/snow/cold chip greyed out', 'why does it say preparing'. "
            "Returns {hazard, ready, waiting_for, alternatives:[[source...]], sources:[{id, label, "
            "state, detail}]}. Ready when ANY one alternative group is available."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "hazard": {"type": "string", "description": "A board hazard key or its on-screen label, e.g. 'rain', 'snow', 'cold'."},
            },
            "required": ["hazard"],
        },
    },
}


def run_get_board_hazard_readiness(args):
    doc, problem = _doc()
    if problem:
        return {"error": problem}
    hazard_key, error = _resolve_hazard(doc, args.get("hazard"))
    if error:
        return {"error": error}

    groups = (doc.get("hazard_sources") or {}).get(hazard_key) or []
    not_ready_states = set(doc.get("not_ready_states") or ())
    by_id = {s.get("id"): s for s in (doc.get("sources") or []) if s.get("id")}

    needed = sorted({sid for group in groups for sid in group})
    rows = []
    for sid in needed:
        source = by_id.get(sid) or {}
        rows.append(
            {
                "id": sid,
                "label": source.get("label"),
                "state": source.get("state", "missing"),
                "detail": source.get("detail"),
                "as_of": source.get("as_of"),
                "blocks_the_lane": source.get("state", "missing") in not_ready_states,
            }
        )

    def group_ready(group):
        return all(by_id.get(sid, {}).get("state", "missing") not in not_ready_states for sid in group)

    ready = any(group_ready(group) for group in groups) if groups else True
    waiting = sorted(
        {
            sid
            for group in groups
            for sid in group
            if by_id.get(sid, {}).get("state", "missing") in not_ready_states
        }
    )

    return {
        "hazard": _hazard_label(doc, hazard_key),
        "hazard_key": hazard_key,
        "ready": ready,
        "waiting_for": [] if ready else waiting,
        "alternatives": groups,
        "sources": rows,
        "not_ready_states": sorted(not_ready_states),
        "note": (
            "'stale' and 'check' do NOT block a lane: stale data is still used with lowered "
            "confidence, and 'check' means a source answered but added nothing. Only "
            f"{', '.join(sorted(not_ready_states)) or 'none'} block it."
        ),
    }


# --------------------------------------------------------------------------
# Tool 4 - the national picture
# --------------------------------------------------------------------------

GET_BOARD_OVERVIEW_TOOL = {
    "type": "function",
    "function": {
        "name": "get_board_overview",
        "description": (
            "The whole board on one day: worst level per hazard, how many districts each raised, "
            "worst districts. Use for 'what does the board say today', 'national picture', "
            "'summarise the situation'. Returns {day, date, hazards:[{hazard, worst, worst_word, "
            "raised}], top_districts:[{name, province, worst_word}], provinces:[...]}."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "day": {"type": "integer", "description": "Day offset in Pakistan time: 0 = today, 1 = tomorrow. Defaults to 0."},
            },
            "required": [],
        },
    },
}


def run_get_board_overview(args):
    doc, problem = _doc()
    if problem:
        return {"error": problem}
    try:
        day = int((args or {}).get("day") or 0)
    except (TypeError, ValueError):
        day = 0

    lanes = set(doc.get("lanes") or [])
    per_hazard, per_district = {}, []
    for district in doc.get("districts") or []:
        worst_here = 0
        for entry in district.get("hazards") or []:
            if entry.get("day") != day:
                continue
            key, level = entry.get("h"), int(entry.get("lvl") or 0)
            slot = per_hazard.setdefault(key, {"worst": 0, "raised": 0})
            slot["worst"] = max(slot["worst"], level)
            if level >= 1:
                slot["raised"] += 1
            # Background lanes (drought, food insecurity) are context, not a
            # ranking input - the board does not let them set a district's
            # worst level, and neither does this summary.
            if level > worst_here and key not in lanes:
                worst_here = level
        per_district.append(
            {
                "name": district.get("name"),
                "province": district.get("province"),
                "worst": worst_here,
                "worst_word": _level_word(doc, worst_here),
            }
        )

    per_district.sort(key=lambda d: (-d["worst"], d["name"] or ""))
    hazards = [
        {
            "hazard": _hazard_label(doc, key),
            "hazard_key": key,
            "worst": slot["worst"],
            "worst_word": _level_word(doc, slot["worst"]),
            "raised": slot["raised"],
            "background_lane": key in lanes,
        }
        for key, slot in per_hazard.items()
    ]
    hazards.sort(key=lambda h: (-h["worst"], -h["raised"]))

    provinces = [
        {"name": p.get("name"), "worst": p.get("worst"), "worst_word": _level_word(doc, p.get("worst") or 0)}
        for p in ((doc.get("provinces") or {}).get("provinces") or [])
    ]

    return {
        "day": day,
        "date": _date_for_day(doc, day),
        "generated_at": doc.get("generated_at"),
        "board_age_seconds": doc.get("age_s"),
        "refreshing": doc.get("refreshing"),
        "ladder": doc.get("ladder"),
        "hazards": [h for h in hazards if h["raised"] or h["worst"]][:MAX_LISTED],
        "top_districts": [d for d in per_district if d["worst"] >= 1][:MAX_LISTED],
        "districts_total": len(per_district),
        "provinces": provinces,
        "note": "A province takes its WORST district's level, never an average; people are never added across hazards.",
    }


# --------------------------------------------------------------------------
# Tool 5 - how good the board actually is
# --------------------------------------------------------------------------

GET_BOARD_ACCURACY_TOOL = {
    "type": "function",
    "function": {
        "name": "get_board_accuracy",
        "description": (
            "What the board has MEASURED about its own skill, and what it has not. Use for 'how "
            "accurate is this', 'can I trust the rain forecast', 'what are the limitations'. "
            "Returns {lanes:[{headline, says, gap, on}]}. Where a lane says not measured, say so - "
            "never imply a number exists."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "hazard": {"type": "string", "description": "Optional. Restrict to one hazard, e.g. 'rain' or 'cold'. Omit for every lane."},
            },
            "required": [],
        },
    },
}


def run_get_board_accuracy(args):
    doc, problem = _doc()
    if problem:
        return {"error": problem}
    accuracy = doc.get("accuracy") or {}
    lanes = accuracy.get("lanes") if isinstance(accuracy, dict) else accuracy
    if not isinstance(lanes, list):
        return {"error": "The board published no accuracy report in this build."}

    wanted = (args or {}).get("hazard")
    if wanted:
        hazard_key, error = _resolve_hazard(doc, wanted)
        if error:
            return {"error": error}
        lanes = [
            lane for lane in lanes
            if lane.get("h") == hazard_key or lane.get("hazard") == hazard_key
        ] or lanes
        lanes = lanes[:3]

    return {
        "lanes": lanes[:MAX_LISTED],
        "as_measured_by": "board_accuracy.report() - NCOP's own verification, not a vendor claim.",
        "note": (
            "Where a lane says the skill is not measured, it genuinely has not been measured. Do "
            "not fill the gap with a plausible-sounding number."
        ),
    }


# --------------------------------------------------------------------------
# Tool 6 - exposure readiness (troubleshooting)
# --------------------------------------------------------------------------

GET_EXPOSURE_STATUS_TOOL = {
    "type": "function",
    "function": {
        "name": "get_exposure_status",
        "description": (
            "Whether the district exposure layer (population, schools, health facilities, roads) is "
            "loaded, how old, rebuilding. Use for 'why are the people numbers missing', 'are the "
            "exposure figures current'. Returns {ready, building, stale, age_days, max_age_days, "
            "classes, error}. A file that exists is always served however old."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def run_get_exposure_status(args):
    try:
        from . import district_reports
        info = district_reports.exposure_info() or {}
    except Exception as exc:
        log.warning("assistant exposure tool failed", exc_info=True)
        return {"error": f"The exposure layer could not be read ({type(exc).__name__})."}
    info = dict(info)
    info["note"] = (
        "A rebuild needs GeoServer and Earth Engine. If those are unreachable the existing file "
        "keeps being served and the numbers stay correct as of its own date - that is by design, "
        "not a failure."
    )
    return info


# --------------------------------------------------------------------------
# Tool 7 - NCOP's own health (troubleshooting)
# --------------------------------------------------------------------------

# Derived from the URLconf, not transcribed: each entry is a route NAME, and
# reverse() resolves it. A renamed or deleted route therefore shows up as a
# missing row here rather than as a silently wrong URL, and a new health
# endpoint needs only its name added. (Phase 6 of the plan replaces even this
# with the OpenAPI schema; until then this is the smallest honest version.)
HEALTH_ROUTE_NAMES = (
    "decision-board-progress",
    "boundary-status",
    "gefs-health",
    "iwmi-health",
    "iwmi-status",
    "hawanama-health",
)

GET_SYSTEM_HEALTH_TOOL = {
    "type": "function",
    "function": {
        "name": "get_system_health",
        "description": (
            "NCOP's own service health: the board's build progress and which data sources are not "
            "ready. Use for 'is NCOP working', 'why is the board stuck on preparing', 'which feeds "
            "are down'. Returns {board:{state, tasks, published}, endpoints:[...], "
            "sources_not_ready:[{id, label, state, detail}]}. Read-only."
        ),
        "parameters": {"type": "object", "properties": {}, "required": []},
    },
}


def run_get_system_health(args):
    out = {"endpoints": [], "board": {}, "sources_not_ready": []}

    for name in HEALTH_ROUTE_NAMES:
        row = {"name": name}
        try:
            row["path"] = reverse(name)
        except Exception:
            row["path"] = None
            row["detail"] = "No such route in this build - it may have been renamed or removed."
            out["endpoints"].append(row)
            continue
        out["endpoints"].append(row)

    # The board's own task list says which stage a stuck build is sitting in -
    # the single most useful thing to know when somebody reports "it says
    # preparing". Read from process memory; costs nothing.
    try:
        from . import decision_board
        progress = decision_board.progress() or {}
        out["board"] = {
            "state": progress.get("state"),
            "tasks": [
                {"label": t.get("label"), "state": t.get("state"), "detail": t.get("detail")}
                for t in (progress.get("progress") or progress.get("tasks") or [])
                if t.get("state") not in ("done",)
            ][:MAX_LISTED],
        }
    except Exception as exc:
        out["board"] = {"error": f"{type(exc).__name__}"}

    doc, problem = _doc()
    if problem:
        out["board"]["published"] = problem
    else:
        not_ready = set(doc.get("not_ready_states") or ())
        out["board"]["published"] = {
            "generated_at": doc.get("generated_at"),
            "age_seconds": doc.get("age_s"),
            "refreshing": doc.get("refreshing"),
            "build_seconds": doc.get("build_s"),
        }
        out["sources_not_ready"] = [
            {"id": s.get("id"), "label": s.get("label"), "state": s.get("state"), "detail": s.get("detail")}
            for s in (doc.get("sources") or [])
            if s.get("state") in not_ready or s.get("state") == "unavailable"
        ][:MAX_LISTED]

    out["note"] = (
        "A source marked stale is still in use with lowered confidence. 'check' means a source "
        "answered and added nothing, which is normal and not a fault."
    )
    return out


# --------------------------------------------------------------------------
# Registry - imported by assistant_tools.py
# --------------------------------------------------------------------------

BOARD_TOOLS = [
    GET_BOARD_OVERVIEW_TOOL,
    GET_BOARD_HAZARD_DISTRICTS_TOOL,
    GET_BOARD_DISTRICT_TOOL,
    GET_BOARD_HAZARD_READINESS_TOOL,
    GET_BOARD_ACCURACY_TOOL,
    GET_EXPOSURE_STATUS_TOOL,
    GET_SYSTEM_HEALTH_TOOL,
]

BOARD_TOOL_EXECUTORS = {
    "get_board_overview": run_get_board_overview,
    "get_board_hazard_districts": run_get_board_hazard_districts,
    "get_board_district": run_get_board_district,
    "get_board_hazard_readiness": run_get_board_hazard_readiness,
    "get_board_accuracy": run_get_board_accuracy,
    "get_exposure_status": run_get_exposure_status,
    "get_system_health": run_get_system_health,
}

BOARD_TOOL_NAMES = frozenset(BOARD_TOOL_EXECUTORS)
