# project/ncop_internal/assistant_eval.py
# ---------------------------------------------------------------------------
# Phase 0 of NCOP_ASSISTANT_UPGRADE_PLAN.md: a measurement harness for the
# assistant's RETRIEVAL, so every later retrieval change can be stated as a
# number instead of an impression.
#
# The golden set is DERIVED from the live Chroma collection, never
# hand-written. That is the plan's governing constraint ("nothing
# hardcoded") applied to the test data itself, and it has a practical
# payoff: re-ingesting (new docs, new layers, a new control) regrows the
# golden set automatically, so the harness cannot silently go stale the way
# a checked-in list of questions would.
#
# Three case kinds, each probing a different retrieval weakness:
#
#   label       The human label of a layer or a control, asked as a bare
#               query ("National Boundary"). Dense embeddings are GOOD at
#               this — it is the baseline capability, included so a change
#               that improves identifiers while wrecking normal questions
#               cannot pass.
#
#   heading     A documentation section heading. Mid-difficulty: real
#               wording, but competing against 1800 sibling doc chunks.
#
#   identifier  A code/config identifier that occurs in EXACTLY ONE chunk
#               (ecmwf_min_temp, STALE_RETRY_S, gcop:water_shed). This is
#               the case dense-only retrieval is structurally bad at — an
#               embedding blurs the exact token — and it is the specific
#               thing hybrid lexical retrieval is being added to fix. There
#               is no ambiguity about the right answer: the identifier
#               appears in one chunk and nowhere else, by construction.
#
# KNOWN BIAS OF THIS SET - READ BEFORE QUOTING ITS NUMBERS.
# Every query here is EXTRACTED FROM the chunk it points at: a label is that
# chunk's own label, an identifier is a token occurring in that chunk, a
# heading is that chunk's own heading. So the set is structurally
# favourable to lexical matching, and measured proof of that is that
# BM25-only scores a perfect 1.000 recall / 0.965 MRR on it (2026-12-23).
# That 1.000 is an ARTEFACT OF HOW THE SET IS BUILT, not evidence that the
# dense channel is unnecessary - the set contains no paraphrase, which is
# the dense channel's entire job and the majority of real operator
# questions. Do not use these numbers to argue for dropping dense
# retrieval; they cannot support that conclusion.
#
# What the set CAN support, and what Phase 3 was accepted on:
#   - dense-only genuinely fails on exact identifiers (0.375 recall@8)
#   - adding a lexical channel genuinely fixes that (0.900), while leaving
#     label retrieval untouched (0.975 -> 1.000)
# Both are statements about identifier queries, which the set measures
# fairly, because for those the correct answer is unambiguous by
# construction: the token occurs in exactly one chunk and nowhere else.
#
# A paraphrase tier needs generated queries (plan section 8, T1 - which
# needs API calls but NO GPU, so it is reachable). Until that exists, this
# harness measures identifier recall and guards against regression on
# labels; it does not rank retrievers overall.
#
# NOTE ON WHICH METRIC MATTERS HERE. recall@k is the one to optimise, not
# MRR: all k retrieved chunks are concatenated into the prompt's CONTEXT
# block, so a chunk ranked 7th helps the answer exactly as much as one
# ranked 1st. MRR is reported because a collapse in it is a useful early
# warning, not because the system rewards precise ordering.
#
# This module only MEASURES. It is deliberately free of any opinion about
# which retriever is better; `evaluate()` takes the retrieve function as an
# argument so the same cases can score dense-only, lexical-only and hybrid
# without the harness itself changing.
# ---------------------------------------------------------------------------

import random
import re
from collections import Counter, defaultdict

from . import chat_engine

# A chunk id is stable and deterministic across re-ingests (see
# ingest_chat_knowledge.py), so it is safe to use as the expected answer.
SNAPSHOT_LIMIT = 10000

# Identifiers worth asking about. Two shapes, matching how NCOP actually
# names things: snake_case fields/layer keys (ecmwf_min_temp, heat_index_fc)
# and UPPER_SNAKE constants (STALE_RETRY_S, EXPOSURE_MAX_AGE_S). Both need
# at least one underscore and a minimum length, which is what keeps ordinary
# prose words ("air", "flood") out of the set.
_RE_SNAKE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_RE_CONST = re.compile(r"\b[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+\b")
MIN_IDENTIFIER_CHARS = 9

# Identifier-shaped tokens that are not NCOP identifiers — generic Python,
# Django and JS vocabulary that happens to be snake_case. Matching these
# would measure nothing about NCOP's own naming.
_IDENTIFIER_STOPLIST = frozenset(
    {
        "source_type", "source_file", "section_heading", "chunk_index",
        "item_key", "category_key", "subcategory_key", "item_type",
        "control_category", "frontend_id",
        "__init__", "__name__", "__main__", "setup_py", "requirements_txt",
    }
)

_snapshot = None


def collection_snapshot(force=False):
    """(ids, documents, metadatas) for the whole KB, read once per process.

    One `get()` over ~2.4k chunks is far cheaper than per-case lookups, and
    holding it lets the golden set be built without touching Chroma again.
    Returns empty lists if the collection is missing or unreadable — a
    machine that has never run `ingest_chat_knowledge` should SKIP these
    tests, not fail them (see tests_assistant_eval.py)."""
    global _snapshot
    if _snapshot is None or force:
        try:
            result = chat_engine.get_collection().get(
                limit=SNAPSHOT_LIMIT, include=["documents", "metadatas"]
            )
            _snapshot = (
                list(result.get("ids") or []),
                list(result.get("documents") or []),
                list(result.get("metadatas") or []),
            )
        except Exception:
            _snapshot = ([], [], [])
    return _snapshot


def _label_of(text):
    """'Layer: National Boundary. The National Boundary layer ...' ->
    'National Boundary'. Returns None for a chunk that isn't in that shape,
    which is every chunk except the layer-catalog and control ones."""
    if not text:
        return None
    match = re.match(r"\s*(?:Layer|Control)\s*:\s*([^.\n]{3,80})\.", text)
    return match.group(1).strip() if match else None


def _identifiers_in(text):
    out = set()
    for pattern in (_RE_SNAKE, _RE_CONST):
        for token in pattern.findall(text or ""):
            if len(token) >= MIN_IDENTIFIER_CHARS and token not in _IDENTIFIER_STOPLIST:
                out.add(token)
    return out


def build_golden_set(per_kind=40, seed=20261223):
    """Derive evaluation cases from the collection.

    `per_kind` caps each kind so a run stays quick and the three kinds stay
    balanced — with 136 layers, 29 controls and ~1800 doc chunks, an
    uncapped set would be almost entirely documentation and would say very
    little about the other two. Sampling is seeded and taken from a SORTED
    pool, so the same KB always yields the same cases and two runs are
    comparable; re-ingesting changes the pool, and the set moves with it on
    purpose.

    Each case is {query, expect, kind}, where `expect` is the set of chunk
    ids that count as correct."""
    ids, docs, metas = collection_snapshot()
    if not ids:
        return []
    rng = random.Random(seed)

    # --- label cases: layers and controls, by their own human label -------
    labels = []
    for cid, doc, meta in zip(ids, docs, metas):
        if (meta or {}).get("source_type") not in ("layer_catalog", "control"):
            continue
        label = _label_of(doc)
        if label:
            labels.append((label, cid))
    # A label is only a fair question if it identifies ONE chunk; duplicate
    # labels (the same layer surfaced under two categories) are dropped
    # rather than scored against an arbitrary one of them.
    label_counts = Counter(label for label, _ in labels)
    label_cases = sorted({(label, cid) for label, cid in labels if label_counts[label] == 1})

    # --- heading cases: documentation sections ----------------------------
    by_heading = defaultdict(set)
    for cid, meta in zip(ids, metas):
        heading = (meta or {}).get("section_heading")
        if heading and len(heading) >= 8:
            by_heading[heading].add(cid)
    # Strip markdown heading marks and anything parenthetical, so the query
    # reads like something a person would type.
    heading_cases = []
    for heading, chunk_ids in sorted(by_heading.items()):
        query = re.sub(r"^#+\s*", "", heading).strip()
        if len(query) >= 8:
            heading_cases.append((query, frozenset(chunk_ids)))

    # --- identifier cases: tokens unique to one chunk ----------------------
    owner = defaultdict(set)
    for cid, doc in zip(ids, docs):
        for token in _identifiers_in(doc):
            owner[token].add(cid)
    identifier_cases = sorted(
        (token, next(iter(chunk_ids))) for token, chunk_ids in owner.items() if len(chunk_ids) == 1
    )

    def take(pool, kind, to_expect):
        chosen = pool if len(pool) <= per_kind else rng.sample(pool, per_kind)
        return [
            {"query": query, "expect": to_expect(target), "kind": kind}
            for query, target in sorted(chosen)
        ]

    return (
        take(label_cases, "label", lambda cid: frozenset({cid}))
        + take(heading_cases, "heading", lambda chunk_ids: frozenset(chunk_ids))
        + take(identifier_cases, "identifier", lambda cid: frozenset({cid}))
    )


def evaluate(retrieve_fn, cases, k=8):
    """Score `retrieve_fn` over `cases`.

    `retrieve_fn(query, top_k)` must return a list of chunk dicts carrying
    an "id" (chat_engine.retrieve's shape). Returns overall and per-kind
    recall@k and MRR, plus the individual misses — the misses are the point
    of the harness in practice, because they name the queries a change still
    does not answer."""
    totals = Counter()
    hits = Counter()
    recip = defaultdict(float)
    misses = []

    for case in cases:
        found = retrieve_fn(case["query"], top_k=k) or []
        ranked = [c.get("id") for c in found]
        kind = case["kind"]
        totals[kind] += 1
        rank = next((i for i, cid in enumerate(ranked, 1) if cid in case["expect"]), None)
        if rank:
            hits[kind] += 1
            recip[kind] += 1.0 / rank
        else:
            misses.append({"kind": kind, "query": case["query"], "got": ranked[:3]})

    def block(kind_totals, kind_hits, kind_recip):
        return {
            "n": kind_totals,
            "recall": round(kind_hits / kind_totals, 4) if kind_totals else None,
            "mrr": round(kind_recip / kind_totals, 4) if kind_totals else None,
        }

    per_kind = {
        kind: block(totals[kind], hits[kind], recip[kind]) for kind in sorted(totals)
    }
    return {
        "k": k,
        "overall": block(sum(totals.values()), sum(hits.values()), sum(recip.values())),
        "per_kind": per_kind,
        "misses": misses,
    }
