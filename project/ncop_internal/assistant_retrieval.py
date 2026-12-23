# project/ncop_internal/assistant_retrieval.py
# ---------------------------------------------------------------------------
# Phase 3 of NCOP_ASSISTANT_UPGRADE_PLAN.md: a LEXICAL retrieval channel
# beside the existing dense (ONNX MiniLM) one, fused with Reciprocal Rank
# Fusion.
#
# WHY, measured rather than assumed. assistant_eval.py's derived golden set
# scored the dense-only retriever on this very knowledge base:
#
#     label       recall@8 0.975   MRR 0.908     (human labels: already good)
#     heading     recall@8 0.825   MRR 0.700
#     identifier  recall@8 0.375   MRR 0.202     <-- the hole
#     overall     recall@8 0.725   MRR 0.603
#
# An embedding blurs an exact token, and NCOP's vocabulary is full of exact
# tokens that carry the whole meaning of a question: ecmwf_min_temp,
# STALE_RETRY_S, gcop:water_shed, HOURTPE, heat_index_fc. Two thirds of
# those queries could not find the one chunk that defines them. That is what
# this module fixes, and the same harness is what proves it.
#
# WHY NO NEW DEPENDENCY. rank_bm25 is not installed and package installs
# need approval (and requirements.txt is UTF-16 LE with a BOM, so editing it
# is not free either). Over ~2.4k chunks a BM25 index is a few hundred
# kilobytes and builds in about a second, so the whole thing is ~80 lines of
# numpy, which is already a dependency. If the corpus ever grows by an order
# of magnitude the right move is Postgres full-text search, not a bigger
# pure-Python index.
#
# WHY RRF AND NOT SCORE BLENDING. BM25 scores are unbounded sums of idf
# terms; cosine distances live in [0, 2]. Normalising one against the other
# needs a per-corpus calibration that drifts the moment the corpus changes.
# RRF sidesteps the question entirely by fusing on RANK:
#
#     score(d) = sum over channels of 1 / (RRF_K + rank_channel(d))
#
# k=60 is the value the literature uses as default; it is deliberately large
# relative to the result depth, which makes the fusion forgiving about
# exactly where in the top-20 something landed and firm about whether it
# appeared at all. A document found by BOTH channels outranks one found
# brilliantly by only one — which is precisely the behaviour wanted here,
# where the two channels fail in uncorrelated ways.
#
# The dense channel is untouched. This module adds a second opinion; it
# never replaces the first.
# ---------------------------------------------------------------------------

import math
import re
import threading

import numpy as np

from . import chat_engine

# BM25 saturation and length-normalisation. The Robertson/Sparck-Jones
# defaults - deliberately not tuned, because tuning them against the golden
# set that also measures the result would be fitting the test.
BM25_K1 = 1.5
BM25_B = 0.75

# Reciprocal Rank Fusion constant.
RRF_K = 60

# How deep each channel is read before fusing. Fusing only the top-8 of each
# wastes the main benefit of RRF - a chunk the dense channel ranked 14th and
# the lexical channel ranked 2nd should surface, and it cannot if neither
# list goes past 8.
FUSE_DEPTH_MIN = 24
FUSE_DEPTH_FACTOR = 3

# Tokenisation. NCOP identifiers must survive as WHOLE tokens, so the
# pattern keeps runs of letters/digits/underscore together; the splitting
# into parts happens afterwards, deliberately, in _tokenize.
_RE_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_RE_SPLIT = re.compile(r"_+")

# Very common English words carry no retrieval signal and inflate every
# posting list. Kept short on purpose: this is a technical corpus, and
# aggressive stopword removal would eat real query terms ("no data", "not
# ready").
_STOPWORDS = frozenset(
    """a an and are as at be by for from has have in into is it its of on or
    that the their there these this to was were when which will with""".split()
)

MIN_TOKEN_CHARS = 2


def _tokenize(text):
    """Lowercased tokens, with identifiers emitted BOTH whole and in parts.

    'ecmwf_min_temp' yields ecmwf_min_temp, ecmwf, min, temp. The whole form
    is what makes an exact-identifier query land on the one chunk that
    defines it; the parts are what let 'minimum temperature' still find it,
    and what stops the index being a pile of singleton terms. CamelCase is
    left alone - NCOP's Python and JS identifiers are overwhelmingly
    snake_case, and splitting camel case would mangle real words."""
    out = []
    for raw in _RE_TOKEN.findall(text or ""):
        token = raw.lower()
        if len(token) < MIN_TOKEN_CHARS or token in _STOPWORDS:
            continue
        out.append(token)
        if "_" in token:
            out.extend(p for p in _RE_SPLIT.split(token) if len(p) >= MIN_TOKEN_CHARS and p not in _STOPWORDS)
    return out


class _Bm25Index:
    """An in-memory BM25 index over the KB, built once per worker process.

    Built lazily and guarded by a lock, for the same reason chat_engine's
    singletons are lazy: a worker that never receives a chat request should
    never pay for this."""

    def __init__(self, ids, documents, metadatas):
        self.ids = ids
        self.documents = documents
        self.metadatas = metadatas
        n = len(ids)

        postings = {}
        doc_len = np.zeros(n, dtype=np.float32)
        for index, document in enumerate(documents):
            tokens = _tokenize(document)
            doc_len[index] = len(tokens)
            counts = {}
            for token in tokens:
                counts[token] = counts.get(token, 0) + 1
            for token, count in counts.items():
                postings.setdefault(token, ([], []))
                postings[token][0].append(index)
                postings[token][1].append(count)

        self.doc_len = doc_len
        self.avgdl = float(doc_len.mean()) if n else 0.0
        # Freeze each posting list into arrays: scoring then becomes
        # vectorised adds instead of a Python loop per matching document.
        self.postings = {
            token: (np.asarray(docs, dtype=np.int32), np.asarray(freqs, dtype=np.float32))
            for token, (docs, freqs) in postings.items()
        }
        # Robertson/Sparck-Jones idf with the +1 inside the log, which keeps
        # it non-negative for a term that appears in more than half the
        # corpus (the classic BM25 pitfall - a bare idf goes negative there
        # and starts PENALISING documents for containing a common term).
        self.idf = {
            token: math.log(1.0 + (n - len(docs) + 0.5) / (len(docs) + 0.5))
            for token, (docs, _) in self.postings.items()
        }

    def search(self, query, top_k):
        """Top-k (index, score), best first. Terms absent from the corpus
        contribute nothing rather than erroring, so a query of pure novel
        words returns [] and the dense channel simply carries the turn."""
        tokens = [t for t in _tokenize(query) if t in self.postings]
        if not tokens:
            return []
        scores = np.zeros(len(self.ids), dtype=np.float32)
        norm = BM25_K1 * (1.0 - BM25_B + BM25_B * self.doc_len / (self.avgdl or 1.0))
        for token in tokens:
            docs, freqs = self.postings[token]
            scores[docs] += self.idf[token] * (freqs * (BM25_K1 + 1.0)) / (freqs + norm[docs])
        hits = int(min(top_k, np.count_nonzero(scores)))
        if hits == 0:
            return []
        top = np.argpartition(-scores, hits - 1)[:hits]
        top = top[np.argsort(-scores[top])]
        return [(int(i), float(scores[i])) for i in top]


_index = None
_index_count = None
_index_lock = threading.Lock()


def get_index(force=False):
    """Lazy per-process BM25 index, rebuilt when the collection's size
    changes.

    `count()` is the cheap version check available here - re-ingestion
    upserts with deterministic ids, so an edit that rewrites chunks without
    changing their number will not be noticed until the process restarts.
    That is an accepted trade: ingestion is a manual, rare, operator-run
    command, and the alternative (hashing 2.4k documents on every request)
    costs more than it protects."""
    global _index, _index_count
    try:
        count = chat_engine.get_collection().count()
    except Exception:
        return None
    if _index is not None and not force and count == _index_count:
        return _index
    with _index_lock:
        if _index is not None and not force and count == _index_count:
            return _index
        ids, documents, metadatas = _snapshot()
        if not ids:
            return None
        _index = _Bm25Index(ids, documents, metadatas)
        _index_count = count
    return _index


def _snapshot():
    try:
        result = chat_engine.get_collection().get(
            limit=100000, include=["documents", "metadatas"]
        )
        return (
            list(result.get("ids") or []),
            list(result.get("documents") or []),
            list(result.get("metadatas") or []),
        )
    except Exception:
        return ([], [], [])


def lexical_retrieve(query, top_k=8):
    """BM25-only retrieval, in chat_engine.retrieve()'s shape.

    Exposed on its own so assistant_eval.py can score the channels
    separately - a fused number that cannot be decomposed hides which half
    of the system regressed."""
    index = get_index()
    if index is None:
        return []
    return [
        {
            "id": index.ids[i],
            "text": index.documents[i],
            "metadata": index.metadatas[i] or {},
            "distance": None,
            "bm25": score,
        }
        for i, score in index.search(query, top_k)
    ]


def hybrid_retrieve(query, top_k=8):
    """Dense + BM25, fused with RRF. The assistant's retrieval entry point.

    Degrades to whichever channel still works: if the BM25 index cannot be
    built the result is exactly today's dense-only behaviour, and if the
    dense channel fails (Chroma unreadable) the lexical channel answers
    alone. Retrieval stays best-effort and never raises - same contract as
    chat_engine.retrieve()."""
    depth = max(FUSE_DEPTH_MIN, top_k * FUSE_DEPTH_FACTOR)
    try:
        dense = chat_engine.retrieve(query, top_k=depth)
    except Exception:
        dense = []
    lexical = lexical_retrieve(query, top_k=depth)
    if not dense:
        return lexical[:top_k]
    if not lexical:
        return dense[:top_k]

    fused = {}
    for channel, results in (("dense", dense), ("lexical", lexical)):
        for rank, chunk in enumerate(results, 1):
            cid = chunk.get("id")
            if not cid:
                continue
            entry = fused.get(cid)
            if entry is None:
                # Keep the first chunk object seen for this id, so the text
                # and metadata handed back are unchanged from whichever
                # channel produced them - they are identical either way.
                entry = fused[cid] = {"chunk": chunk, "score": 0.0, "ranks": {}}
            entry["score"] += 1.0 / (RRF_K + rank)
            entry["ranks"][channel] = rank

    ordered = sorted(fused.values(), key=lambda e: -e["score"])[:top_k]
    out = []
    for entry in ordered:
        chunk = dict(entry["chunk"])
        # Carried for observability and for the eval harness's miss report:
        # which channel actually found this, and where.
        chunk["rrf"] = round(entry["score"], 6)
        chunk["ranks"] = entry["ranks"]
        out.append(chunk)
    return out

# ---------------------------------------------------------------------------
# GRADING THE RETRIEVAL (Phase 8's CRAG step, reduced to what is measurable)
# ---------------------------------------------------------------------------
# CRAG (arXiv 2401.15884) grades the retrieval and picks an action. The paper
# TRAINS a T5 evaluator for the grading; there is no GPU here, and an LLM call
# per turn would spend the latency budget chatbot.TURN_BUDGET_SECONDS exists to
# protect. So the question was whether a score already in hand can do the job.
#
# MEASURED 23 December 2026, 10 in-domain NCOP questions against 10 deliberately
# out-of-domain ones ("what is the capital of France", "how do I bake sourdough
# bread"), on the live 3,013-chunk collection:
#
#   signal          in-domain        out-of-domain      usable
#   fused RRF       0.0290-0.0325    0.0164-0.0328      NO  - overlaps ABOVE
#   BM25 top        8.89-22.49       7.86-11.17         NO  - heavy overlap
#   dense distance  0.5296-1.1663    1.3271-1.6681      YES - zero overlap
#
# THE FUSED SCORE CANNOT GRADE ANYTHING, and that is structural rather than bad
# luck: RRF is a function of RANK, score(d) = sum 1/(RRF_K + rank_i(d)), so a
# document ranked first in both channels scores 2/61 = 0.0328 no matter how poor
# the match is. "translate hello into Japanese" scored 0.03279, higher than every
# single in-domain question. RRF discards the magnitude of agreement by design -
# which is exactly what makes it a robust fuser and a useless confidence signal.
# BM25 is no better alone: "what is the capital of France" (9.42) outscores "what
# is the exposure version" (8.89), because a long query always finds SOME term.
#
# The dense cosine distance separates with a gap of 1.1663 -> 1.3271. The
# threshold sits in the middle of it.
#
# ONE THRESHOLD, NOT A LADDER. Twenty queries support exactly one boundary. A
# three-state grade would need a second boundary there is no evidence for, so
# there are two states and the stricter reading of the data.
CONTEXT_WEAK_DISTANCE = 1.25

# Which way to err: a false "weak" costs a hedged answer to a question NCOP could
# have answered confidently; a false "strong" costs an answer confabulated from
# eight irrelevant chunks, in an operational system, during an event. The second
# is far worse, so the threshold is placed toward the in-domain side of the gap
# rather than the middle of the whole range.


def grade_context(chunks):
    """("strong" | "weak", best_distance) for a set of retrieved chunks.

    "weak" does NOT mean re-retrieve. It means tell the model plainly that
    nothing in the knowledge base closely matches, so it says so instead of
    stretching what it found - the cheapest of CRAG's actions, and the only one
    that costs neither an LLM call nor a second retrieval.
    """
    best = None
    for c in chunks or ():
        d = c.get("distance")
        if isinstance(d, (int, float)) and (best is None or d < best):
            best = float(d)
    if best is None:
        # Retrieval returned nothing, or nothing carrying a distance (the lexical
        # channel alone can do that). Unknown is not the same as good.
        return "weak", None
    return ("strong" if best <= CONTEXT_WEAK_DISTANCE else "weak"), best


# The line handed to the model when the grade is "weak". Phrased as an
# instruction about honesty rather than a score, because the model does not need
# to know about cosine distance to act on it correctly.
WEAK_CONTEXT_NOTE = (
    "RETRIEVAL NOTE: nothing in NCOP's knowledge base closely matches this "
    "question. Do not stretch the context above to fit it. Either answer only "
    "the part the context genuinely covers and say which part you cannot answer, "
    "or say plainly that NCOP's documentation does not cover it."
)
