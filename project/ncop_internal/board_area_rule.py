# project/ncop_internal/board_area_rule.py
# ---------------------------------------------------------------------------
# Does the 10% AREA rule give a district the right level?
#
# NCOP turns a gridded forecast into one level per district with AREA_SHARE: the level is the
# highest band covering at least a tenth of the district. That step has never been verified, and
# the board says so itself - board_accuracy.GRID_NOTE: "A district's level is the highest band
# covering at least 10% of it, which is a further step this check does not take."
#
# A Bureau of Meteorology study (arxiv.org/pdf/2407.10434) found that deriving an AREA-based
# warning from a gridded forecast is biased, which is exactly this step. So this module scores the
# 10% rule against the two obvious alternatives - the district's MEAN and its WORST cell - on the
# same grids, so the three can be compared instead of argued about.
#
# Nothing here touches Earth Engine or the network: it is pure array maths over grids the caller
# supplies, so it is testable on a fixture. The command that fetches real archived runs is
# management/commands/measure_area_rule.py.
#
# THE TRAP THIS MODULE EXISTS TO AVOID. The three rules do not fire equally often. A worst-cell
# rule raises something almost everywhere, so it scores a high probability of detection and a low
# false-alarm ratio for the same reason a forecast of "rain every day" does in the monsoon - the
# BASE RATE moved, not the skill. Every figure here is therefore reported with its base rate
# beside it, and a comparison that quotes POD without it is meaningless. That is the same trap
# board_accuracy already walked into once, when rain scored 99.97% "correct band" over a dry
# November.
# ---------------------------------------------------------------------------

import numpy as np

from . import district_reports as dr

# ===================================================== what was measured, 31 December 2026
# Baked in deliberately, exactly as board_accuracy bakes in its skill tables: the measurement
# costs 12 Earth Engine pixel requests per hazard and must never run on a board build. Re-run it
# with `python manage.py measure_area_rule`.
# The COLD half of every figure below was measured twice. The first measurement read the forecast
# as a single IFS step's window minimum instead of the smallest across the day's steps, which is
# what the board itself takes, and so graded a 3-6 h minimum against ERA5-Land's 24 h one. The
# numbers here are the second measurement, taken through district_reports' own field builder. The
# conclusions did not change - the mean rule is still worst, the cold rule still under-calls, and
# both sweeps still decline - but every cold number did. Rain was never affected.
MEASURED_ON = "2026-12-31"
MEASURED_HOW = (
    "12 complete 00Z ECMWF IFS runs per hazard, 7 lead days each, scored against ERA5-Land over "
    "Pakistan: 13,692 district-days per hazard. Rain on MONSOON runs (3-14 September 2026), cold "
    "on WINTER runs (4-15 December 2026), for the reason board_accuracy already records - rain "
    "scored over a dry month flatters itself. Event = anything raised (level 1 or worse). Each "
    "rule is graded against truth read by the SAME rule, which is the only comparison that asks "
    "each the question it exists to answer."
)
SAMPLE_LIMIT = (
    "The 12 runs of each set are CONSECUTIVE days, so they are not 12 independent samples - "
    "adjacent days share weather. Differences of a few hundredths in these scores are inside "
    "that, and nothing here should be read as separating two rules by a small margin."
)

# rule -> measured scores. `base` is how often the event actually happened and `raised` how often
# the rule fired; POD and FAR cannot be compared across rules without both.
RAIN_RULES = {
    "area":  {"base": 0.0394, "raised": 0.0467, "pod": 0.3970, "far": 0.6651, "csi": 0.2220, "pss": 0.3647,
              "hit": 214, "miss": 325, "false_alarm": 425},
    "mean":  {"base": 0.0130, "raised": 0.0161, "pod": 0.2528, "far": 0.7955, "csi": 0.1275, "pss": 0.2399,
              "hit": 45, "miss": 133, "false_alarm": 175},
    "worst": {"base": 0.0706, "raised": 0.0754, "pod": 0.4467, "far": 0.5814, "csi": 0.2757, "pss": 0.3996,
              "hit": 432, "miss": 535, "false_alarm": 600},
}
COLD_RULES = {
    "area":  {"base": 0.4725, "raised": 0.3394, "pod": 0.7111, "far": 0.0101, "csi": 0.7060, "pss": 0.7046,
              "hit": 4600, "miss": 1869, "false_alarm": 47},
    "mean":  {"base": 0.3885, "raised": 0.2669, "pod": 0.6786, "far": 0.0123, "csi": 0.6729, "pss": 0.6732,
              "hit": 3610, "miss": 1710, "false_alarm": 45},
    "worst": {"base": 0.5472, "raised": 0.4092, "pod": 0.7341, "far": 0.0184, "csi": 0.7242, "pss": 0.7175,
              "hit": 5500, "miss": 1992, "false_alarm": 103},
}

SWEEP_SHARES = [0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.50]
SWEEP_CSI = {
    "rain_vs_worst": [0.269, 0.251, 0.229, 0.216, 0.195, 0.154, 0.113],   # declines
    "rain_vs_mean":  [0.105, 0.113, 0.122, 0.126, 0.129, 0.124, 0.117],   # PEAKS at 0.20
    "cold_vs_worst": [0.694, 0.667, 0.615, 0.597, 0.580, 0.544, 0.481],   # declines
    "cold_vs_mean":  [0.786, 0.774, 0.762, 0.762, 0.754, 0.738, 0.664],   # declines
}

VERDICT = (
    "Do NOT change AREA_SHARE on this evidence, and the reason is more useful than the number "
    "would have been: the share is not an empirically determinable parameter. It encodes what "
    "NCOP MEANS by 'this hazard affects this district', and no amount of verification against a "
    "reanalysis can choose a meaning. Two things make that concrete. Every share-free definition "
    "of truth available - the district's worst cell, or its mean - is LOOSER than a 10% rule, so "
    "a sweep against either structurally rewards a smaller share; and the Peirce skill score, "
    "which is the base-rate-resistant one, barely penalises false alarms while correct negatives "
    "dominate, so it recommends loosening almost regardless of the forecast underneath. Where "
    "that pressure is removed - the critical success index, which penalises misses and false "
    "alarms alike - the four sweeps disagree outright: three decline with the share and the "
    "fourth peaks at 0.20, ABOVE today's value. Evidence that cannot agree on a direction cannot "
    "be used to pick a value, and a change made on it would be a change made on noise."
)

# What the measurement CAN say, and these three are worth acting on.
FINDINGS = [
    "The district MEAN rule is clearly the worst of the three, for both hazards and on every "
    "score (rain PSS 0.240 against 0.365 for the area rule; cold 0.673 against 0.705). It "
    "under-detects badly - a district average almost never crosses a rain band when rain is "
    "convective and patchy. It can be ruled out, which is the one clean result here.",

    "Turning the grid into district levels COSTS rain accuracy, and that had never been measured. "
    "On the grid, rain's false-alarm ratio runs 0.418-0.621 by lead day; after the 10% area rule "
    "it is 0.665 over the same kind of runs. The aggregation step is not free, which is exactly "
    "what the Bureau of Meteorology study (arxiv.org/pdf/2407.10434) predicted for area-based "
    "warnings derived from gridded forecasts.",

    "The COLD rule is markedly conservative at district level, and this is the finding that "
    "points the dangerous way. It raises on 33.9% of district-days when 47.2% of them qualify: "
    "1,869 misses against just 47 false alarms. It is almost never wrong when it speaks, and it "
    "stays silent a third of the time it should not. That compounds with the warm bias "
    "board_accuracy already measured in the cold field itself (+0.26 to +0.76 degC), which "
    "under-calls frost for a separate reason. Two conservative errors in series.",
]


# The rules under test. "area" is what NCOP does today.
RULES = ("area", "mean", "worst")

RULE_WHAT = {
    "area": "the highest band covering at least AREA_SHARE of the district (what NCOP does today)",
    "mean": "the band the district's own area-weighted mean value falls in",
    "worst": "the band the district's worst single cell falls in",
}


def _worse_is_larger(v, spec):
    """The field with 'worse' always meaning 'larger'.

    Cold runs downwards - colder is worse - and district_reports holds its bounds NEGATED for
    that reason (see TEMP2M). Flipping the field here instead of special-casing every rule below
    means the three rules are one piece of code rather than three, and cannot drift apart.
    """
    return -np.asarray(v, np.float32) if spec.get("cold") else np.asarray(v, np.float32)


def district_levels(v, spec, area_share=0.10):
    """One level per district for each of the three rules, from one grid of per-pixel values.

    `v` is already district-ordered pixels (dr.pixel_values output), not a 2-D grid.
    Returns {rule: int16 array of levels}. A district with no data is -1 under every rule.
    """
    w = _worse_is_larger(v, spec)
    bounds = spec["bounds"]
    L = len(bounds) + 1

    # 1. The area rule, exactly as frame_record computes it.
    per_pixel = dr._level_of(w, bounds)
    share = dr.district_level_share(per_pixel, L)
    cum = np.cumsum(share[:, ::-1], axis=1)[:, ::-1]
    area = np.zeros(share.shape[0], np.int16)
    for k in range(1, L):
        area = np.where(cum[:, k] >= area_share, k, area)

    # 2 and 3. The mean and the worst cell, read off the district's own summary.
    mean_w, worst_w, cover = dr.district_mean_max(w)
    empty = ~np.isfinite(mean_w)
    out = {
        "area": np.where(empty, -1, area).astype(np.int16),
        "mean": np.where(empty, -1, dr._level_of(mean_w, bounds)).astype(np.int16),
        "worst": np.where(empty, -1, dr._level_of(worst_w, bounds)).astype(np.int16),
    }
    return out


class Tally:
    """A 2x2 contingency table per rule, accumulated over many (district, run, lead) triples."""

    def __init__(self):
        self.hit = 0
        self.miss = 0
        self.false = 0
        self.correct = 0

    def add(self, fc_event, ob_event):
        self.hit += int(np.sum(fc_event & ob_event))
        self.miss += int(np.sum(~fc_event & ob_event))
        self.false += int(np.sum(fc_event & ~ob_event))
        self.correct += int(np.sum(~fc_event & ~ob_event))

    @property
    def n(self):
        return self.hit + self.miss + self.false + self.correct

    def scores(self):
        """POD, FAR, CSI, the base rate, and how often the rule fires at all.

        `base` and `raised` are not decoration. A rule that fires more often buys detection with
        false alarms, so POD and FAR can only be read against them.
        """
        h, m, f, c = self.hit, self.miss, self.false, self.correct
        n = self.n or 1
        return {
            "n": self.n,
            "hit": h, "miss": m, "false_alarm": f, "correct_negative": c,
            "base": round((h + m) / n, 4),
            "raised": round((h + f) / n, 4),
            "pod": round(h / (h + m), 4) if (h + m) else None,
            "far": round(f / (h + f), 4) if (h + f) else None,
            "csi": round(h / (h + m + f), 4) if (h + m + f) else None,
            "pss": (round(h / (h + m) - f / (f + c), 4) if (h + m) and (f + c) else None),
        }


def compare(frames, spec, at_level=1, area_share=0.10):
    """Score the three rules over a list of (forecast_pixels, observed_pixels) pairs.

    Each rule is scored against truth read by THE SAME rule. That is the only comparison that
    asks each rule the question it exists to answer - "does the forecast reproduce what happened,
    under this reading of what happened?" - rather than grading two rules on a third's definition.
    The cross-rule matrix is a separate question and `cross` below answers it.

    `at_level` is the level that counts as an event: 1 = anything raised at all, 2 = Advisory or
    worse, and so on.
    """
    tallies = {r: Tally() for r in RULES}
    for fc_v, ob_v in frames:
        fc = district_levels(fc_v, spec, area_share)
        ob = district_levels(ob_v, spec, area_share)
        for r in RULES:
            known = (fc[r] >= 0) & (ob[r] >= 0)
            tallies[r].add(fc[r][known] >= at_level, ob[r][known] >= at_level)
    return {r: tallies[r].scores() | {"what": RULE_WHAT[r]} for r in RULES}


def cross(frames, spec, at_level=1, area_share=0.10):
    """Every forecast rule against every truth rule.

    The sensitivity check behind `compare`. If a rule only wins when graded on its own definition
    of truth, that is worth seeing rather than hiding, because the choice of truth definition is
    itself a judgement and not a measurement.
    """
    t = {(a, b): Tally() for a in RULES for b in RULES}
    for fc_v, ob_v in frames:
        fc = district_levels(fc_v, spec, area_share)
        ob = district_levels(ob_v, spec, area_share)
        for a in RULES:
            for b in RULES:
                known = (fc[a] >= 0) & (ob[b] >= 0)
                t[(a, b)].add(fc[a][known] >= at_level, ob[b][known] >= at_level)
    return {f"{a}_vs_{b}": t[(a, b)].scores() for a in RULES for b in RULES}


def sweep(frames, spec, shares, truth_rule="worst", at_level=1):
    """Vary the forecast's area share against a share-FREE truth, and score each.

    This is the only valid form of the question "is 0.10 the right share?", and the reason is
    worth writing down because the obvious version of this measurement answers confidently and
    wrongly. If truth is read with the same share as the forecast, then changing the share
    changes WHAT COUNTS AS AN EVENT as well as what is predicted: measured 31 Dec 2026 on cold,
    a share of 0.02 gave a base rate of 0.507 and 0.20 gave 0.439. A looser threshold then scores
    better largely because it is easier to reproduce itself, not because it is a better warning.

    So truth is held to a rule that has no share in it at all - the district's WORST cell (did
    the hazard happen anywhere in the district) or its MEAN - and only the forecast moves. The
    base rate is then fixed across the whole sweep, which is what makes the rows comparable.
    """
    assert truth_rule in ("worst", "mean"), "truth must be share-free"
    out = {}
    for sh in shares:
        t = Tally()
        for fc_v, ob_v in frames:
            fc = district_levels(fc_v, spec, sh)["area"]
            ob = district_levels(ob_v, spec, 0.10)[truth_rule]   # share plays no part in truth
            known = (fc >= 0) & (ob >= 0)
            t.add(fc[known] >= at_level, ob[known] >= at_level)
        out[round(float(sh), 4)] = t.scores()
    return {"truth_rule": truth_rule, "at_level": at_level, "by_share": out}
