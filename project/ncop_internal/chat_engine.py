# project/ncop_internal/chat_engine.py
# ---------------------------------------------------------------------------
# Shared, process-level singletons for the NCOP Assistant (Phase 1 RAG Q&A):
# the Chroma persistent client/collection, its embedding function, and the
# Groq LLM handle. Imported by BOTH the ingestion management command
# (management/commands/ingest_chat_knowledge.py, run rarely/manually) and
# the request-time view (chatbot.py, run on every chat message) so the
# ~90MB ONNX embedding model and the on-disk Chroma index are each opened
# exactly ONCE per worker process, never once per request.
#
# Deliberately LAZY, not eager-at-import: unlike views.py's
# `GEE_INITIALIZED = initialize_earth_engine()` (a real network/auth call
# that runs the instant that module is first imported, regardless of
# whether any Earth Engine feature is ever used in a given process's
# lifetime), nothing here touches disk/network/CPU until the first actual
# call — a worker that never receives a chat request never pays the ONNX
# model's load cost at all.
# ---------------------------------------------------------------------------

from django.conf import settings

CHROMA_DB_DIR = settings.BASE_DIR / "cache" / "chroma_db"
COLLECTION_NAME = "ncop_assistant_kb"
LLM_TIMEOUT_SECONDS = 20

# Model picker (chatbot.py's NcopAssistantModelsView / the frontend's header
# dropdown) — every entry here is a real, live-verified Groq model id that
# accepts tool binding (confirmed via a direct bind_tools().invoke() call
# against each, not just assumed from Groq's docs). `kwargs` are the exact
# constructor kwargs get_llm() passes to ChatGroq for that model — only the
# openai/gpt-oss family exposes `reasoning_effort` (Groq/OpenAI's own
# extended param, matching the reference config confirmed with the user:
# temperature=1, top_p=1, reasoning_effort="medium", max_completion_tokens
# =2048); the Llama models don't support it, so it's simply omitted for
# them rather than sent as a meaningless null.
DEFAULT_MODEL = "openai/gpt-oss-120b"
SUPPORTED_MODELS = {
    "openai/gpt-oss-120b": {
        "label": "GPT-OSS 120B",
        "provider": "OpenAI (open-weight)",
        "description": "Default — strongest reasoning, best for complex or ambiguous questions.",
        "kwargs": {
            "temperature": 1,
            "reasoning_effort": "medium",
            "model_kwargs": {"top_p": 1, "max_completion_tokens": 2048},
        },
    },
    "openai/gpt-oss-20b": {
        "label": "GPT-OSS 20B",
        "provider": "OpenAI (open-weight)",
        "description": "Smaller/faster GPT-OSS variant — quicker replies, still reasoning-capable.",
        "kwargs": {
            "temperature": 1,
            "reasoning_effort": "medium",
            "model_kwargs": {"top_p": 1, "max_completion_tokens": 2048},
        },
    },
    "llama-3.3-70b-versatile": {
        "label": "Llama 3.3 70B",
        "provider": "Meta",
        "description": "Meta's versatile 70B — fast, well-rounded general-purpose answers.",
        "kwargs": {"temperature": 0.7, "max_tokens": 2048, "model_kwargs": {"top_p": 1}},
    },
    "llama-3.1-8b-instant": {
        "label": "Llama 3.1 8B Instant",
        "provider": "Meta",
        "description": "Smallest/fastest option — good for quick lookups, less nuanced on complex questions.",
        "kwargs": {"temperature": 0.7, "max_tokens": 1024, "model_kwargs": {"top_p": 1}},
    },
}

_embedding_fn = None
_client = None
_collection = None
_llm_cache = {}


def get_embedding_function():
    """Lazy singleton — Chroma's bundled ONNX MiniLM-L6-v2 default embedder.
    No torch/sentence-transformers: onnxruntime (already an installed
    dependency) is all this needs, keeping the process footprint small."""
    global _embedding_fn
    if _embedding_fn is None:
        from chromadb.utils.embedding_functions import DefaultEmbeddingFunction
        _embedding_fn = DefaultEmbeddingFunction()
    return _embedding_fn


def get_collection():
    """Lazy singleton — the persistent on-disk Chroma collection. Both
    ingestion and query-time retrieval use this SAME collection/embedding
    function pairing, so a query embedding is always compatible with what
    was indexed."""
    global _client, _collection
    if _collection is None:
        import chromadb
        from chromadb.config import Settings
        CHROMA_DB_DIR.mkdir(parents=True, exist_ok=True)
        # anonymized_telemetry defaults to True — Chroma phones home to
        # PostHog (us.i.posthog.com) on collection operations otherwise.
        # Purely unrelated background noise for this app (confirmed live:
        # its DNS failures were showing up in chat logs next to genuine
        # Groq connection errors, making them harder to tell apart), and
        # one less outbound dependency/retry-with-backoff cost on every
        # retrieval when the network is flaky.
        _client = chromadb.PersistentClient(
            path=str(CHROMA_DB_DIR), settings=Settings(anonymized_telemetry=False)
        )
        _collection = _client.get_or_create_collection(
            COLLECTION_NAME, embedding_function=get_embedding_function()
        )
    return _collection


def has_fallback_key():
    """Whether a second Groq account's key (GROQ_API_KEY_FALLBACK) is
    configured — chatbot.py's retry logic only attempts the key-switch
    when this is true, so an unconfigured fallback just surfaces the
    primary key's 429 as before, unchanged behavior."""
    return bool(getattr(settings, "GROQ_API_KEY_FALLBACK", ""))


def get_llm(model_name=None, key_index=0, timeout=None):
    """Lazy, per-(model, key) singleton — Groq via langchain-groq's
    ChatGroq, which wraps the same Groq Cloud chat-completions endpoint the
    raw `groq` SDK hits (confirmed live: identical `api.groq.com/openai/v1/
    chat/completions` calls either way). `model_name` selects from
    SUPPORTED_MODELS (the chat panel's model picker); an unrecognized or
    omitted value falls back to DEFAULT_MODEL, never errors.

    `key_index`: 0 (default) uses GROQ_API_KEY; 1 switches to
    GROQ_API_KEY_FALLBACK — a second Groq account's key, used automatically
    by chatbot.py's `_invoke_with_tool_retry` when the primary key hits its
    daily token-per-day cap (a real 429 observed live: "Rate limit reached
    ... on tokens per day (TPD)"). Falls back to key_index=0's cached
    instance if no fallback key is configured, so callers never need to
    check `has_fallback_key()` themselves before calling this.

    Each distinct (model, key) pair gets its OWN cached ChatGroq instance
    (a worker process ends up holding at most 2x len(SUPPORTED_MODELS) of
    these, all lightweight client handles, not model weights). `top_p`/
    `max_completion_tokens` aren't declared ChatGroq fields, but its own
    `build_extra` validator routes any unrecognized constructor kwarg into
    `model_kwargs`, which `_default_params()` then merges straight into the
    request body sent to Groq — passing them explicitly (rather than
    letting build_extra silently absorb them with a warning) sends the
    exact params each model's SUPPORTED_MODELS entry declares. Bounded
    timeout + a single retry, matching the `TIMEOUT` convention already
    used on every external-API view in views.py (e.g.
    NwfcRainfallReportAPIView), so a hung upstream call can't pin a
    request/worker indefinitely."""
    if model_name not in SUPPORTED_MODELS:
        model_name = DEFAULT_MODEL
    use_fallback = key_index == 1 and has_fallback_key()
    # TIMEOUT IS PART OF THE CACHE KEY because it is baked into the ChatGroq
    # handle at construction. A caller running out of turn budget needs a SHORTER
    # call than the default, and silently getting the cached 20-second handle
    # instead would defeat the whole budget (see chatbot.TURN_BUDGET_SECONDS).
    # Quantised to whole seconds so the cache cannot grow one entry per
    # microsecond of remaining budget: at most LLM_TIMEOUT_SECONDS distinct
    # values per model and key slot, all lightweight client handles.
    secs = LLM_TIMEOUT_SECONDS if timeout is None else max(1, int(timeout))
    cache_key = (model_name, 1 if use_fallback else 0, secs)
    if cache_key not in _llm_cache:
        from langchain_groq import ChatGroq
        api_key = settings.GROQ_API_KEY_FALLBACK if use_fallback else settings.GROQ_API_KEY
        _llm_cache[cache_key] = ChatGroq(
            model=model_name,
            api_key=api_key,
            timeout=secs,
            # max_retries=0 — the SDK must NOT back off inside the call.
            #
            # Measured 29 December 2026: on a tokens-per-minute 429 the groq
            # SDK slept "15.000000 seconds" while the server's own body said
            # "try again in 3.885s", then failed again anyway. That sleep is a
            # third of TURN_BUDGET_SECONDS, and it is invisible to the budget:
            # `timeout=secs` above is per REQUEST, so an SDK retry makes the
            # real wall time ~2x the timeout plus backoff and silently breaks
            # the contract chatbot._round_limits computed the number from.
            #
            # Retrying is not being given up, it is being moved somewhere that
            # can see the clock. chatbot._invoke_with_tool_retry already owns
            # it, and handles a 429 BETTER than a sleep can: it switches to
            # GROQ_API_KEY_FALLBACK, a separate Groq account with its own
            # allowance, instead of waiting for this one to refill. It also
            # keeps its own 1 s pause for bare connection blips.
            #
            # Known trade-off, recorded honestly: _invoke_with_tool_retry's
            # docstring notes one live case where the SDK's own 8 s backoff let
            # a 429 through. With no fallback key configured, such a request now
            # fails where it might have waited and won. That is the intended
            # exchange - a bounded turn that answers or says it cannot, over an
            # unbounded one that might answer - and it is the same judgement
            # NCOP already made for Open-Meteo's Retry-After.
            max_retries=0,
            **SUPPORTED_MODELS[model_name]["kwargs"],
        )
    return _llm_cache[cache_key]


def retrieve(query, top_k=5):
    """Embeds `query` (same ONNX model used at ingestion) and returns up to
    `top_k` chunks as a list of {id, text, metadata, distance} dicts,
    nearest first. Returns [] on any failure — retrieval is best-effort,
    never a hard dependency for the chat view (see chatbot.py's fallback).

    `id` is the chunk's deterministic ingest id. It costs nothing to carry
    (Chroma returns ids with every query whether or not they are asked
    for) and it is what assistant_eval.py scores retrieval against, so a
    retrieval change can be stated as a number."""
    try:
        result = get_collection().query(query_texts=[query], n_results=top_k)
    except Exception:
        return []
    ids = (result.get("ids") or [[]])[0]
    docs = (result.get("documents") or [[]])[0]
    metadatas = (result.get("metadatas") or [[]])[0]
    distances = (result.get("distances") or [[]])[0]
    return [
        {"id": cid, "text": doc, "metadata": meta or {}, "distance": dist}
        for cid, doc, meta, dist in zip(ids, docs, metadatas, distances)
    ]
