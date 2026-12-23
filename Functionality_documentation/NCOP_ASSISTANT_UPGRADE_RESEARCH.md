# NCOP Assistant — upgrade research

**Status: RESEARCH ONLY. Nothing in this document is built.** It is a survey of the
literature and of the assistant as it stands today, with a costed, phased proposal.
Decisions marked **[NDMA]** are not ours to take.

**Written for:** NCOP engineers working on `ncop-assistant-modal`, and the user reviewing
the plan before any of it is built.

Date: 23 December 2026. Measurements in §1 were taken on this machine on that date.

---

## 0. The governing constraint: nothing hardcoded

The user's instruction. It is not a style preference — it is the thing that decides most
of the architecture below, so it goes first.

Today the assistant knows NCOP through **hand-authored text**: a 441-line
`controls_catalog.py` with 30 hand-written rail-control entries, a 4,500-line
`documentation.html` written by hand, and 12 hand-written tool schemas in
`assistant_tools.py`. Every one of those is a copy of something the application already
knows, and every copy can drift. The `controls_catalog.py` header admits it —
"hand-authored, one entry per rail button (`frontend_id` must match the real DOM id)".

**The rule this document follows:** the assistant's knowledge and its tools are
*derived from the running system*, never transcribed from it. Where a fact exists in
code, a route table, a DOM tree or a live API response, that is the source. Prose is
written only for things the code genuinely does not contain — why a threshold was
chosen, what a lane deliberately does not do.

This is also the only answer that scales to the user's point 3 ("every corner of NCOP").
NCOP has **124 registered API routes** and the assistant's tools reach **12** of them.
Hand-writing the other 112 is not a plan.

---

## 1. Where the assistant actually is today (measured)

Worth stating plainly, because the assistant is further along than a reader might assume.

| Piece | Current state |
|---|---|
| Retrieval | Chroma, bundled ONNX MiniLM-L6-v2, **2,280 chunks**, `TOP_K = 8`, **dense only** |
| KB sources | 6 collectors: docs (1,030), docs page (674), graph report (411), layer catalog (136), rail controls (29) |
| Generation | Groq, 4 selectable models, default `openai/gpt-oss-120b` |
| Tools | 12 data tools (all PMD/weather fetches) + `navigate_to` (client-side) + `search_knowledge_base` (one agentic re-retrieval per turn) |
| Resilience | Rate-limit detection, fallback API key, response cache, 20 s LLM timeout |
| Transport | **Single `fetch()`, no streaming** |
| Panel | 517-line CSS, already on theme variables; one `[data-theme="night"]` override |

### The four real gaps

1. **The Decision Board is invisible to it.** `grep` for `decision-board`, `decision_board`
   or `district-report` in `assistant_tools.py` returns **0**. The assistant cannot answer
   "which districts are under a cold warning tomorrow", "how many people are in the rain
   area this week", or "write me the alert sheet for Gilgit-Baltistan" — the questions NCOP
   exists to answer.
2. **Dense-only retrieval.** No lexical channel, no reranker. A query naming an exact
   identifier — `ecmwf_min_temp`, `?bbox=`, `STALE_RETRY_S`, "Kotri" — has only the
   embedding to find it with.
3. **No streaming.** The user waits for the whole answer.
4. **Knowledge is transcribed, not derived** (§0).

---

## 2. Research findings, and what each one is worth

I have marked every figure as **[measured]** (peer-reviewed or first-party experiment),
**[vendor]** (unreviewed blog or marketing) or **[unverified]**. The project's own
citation discipline — see `board_method.py` — says a claim without a checkable source is
not allowed, and the same standard applies here.

### 2.1 Retrieval is where the cheapest wins are

Anthropic's contextual-retrieval work is the strongest single result I found, and it is
first-party with published numbers **[measured]**:

| Technique | Top-20 retrieval failure rate |
|---|---|
| Baseline embeddings | 5.7 % |
| + contextual embeddings | 3.7 % (**−35 %**) |
| + contextual BM25 | 2.9 % (**−49 %**) |
| + reranking | **−67 %** |

Two caveats worth carrying. The 67 % is an average across codebases, fiction and research
papers, and it measures *retrieval failure*, not answer quality — a critique the Almond AI
response makes fairly. And the method costs an LLM call per chunk at ingest time
(Anthropic used Claude 3 Haiku with prompt caching).

**Hybrid search + Reciprocal Rank Fusion** is the consensus baseline. RRF fuses on *rank*,
not score, which sidesteps the fact that BM25 scores and cosine similarities have
incompatible ranges — `score(d) = Σ 1/(k + rank_i(d))`, `k = 60`. The Chronicles of RAG
**[measured]** found its best configuration was BM25 + a custom embedder at MRR@10 0.850.
Vendor claims of +26–31 % NDCG **[vendor]** should be discounted.

**Reranking.** `bge-reranker-v2-m3` is Apache-2.0 with ONNX CPU builds, but the latency
evidence is contradictory and none of it is like-for-like: one unreviewed wiki measured
**~20 s for 30 candidates at 256 tokens on CPU** and estimated a 3–4 s floor for an
XLM-R-base cross-encoder **[unverified]**; an arXiv paper reports **~275 ms** at batch 128
on unstated hardware **[measured, but not CPU-comparable]**. **We must benchmark on the
NCOP box before committing** — a 3 s reranker is not shippable on an operations console.

**Query rewriting is not a free win.** DMQR-RAG **[measured]** beats HyDE by 1.30 EM /
3.74 F1 on AmbigNQ, but AutoRAG **[measured]** found HyDE *lowers* precision and fails to
improve retrieval, and an astrophysics study found it lifted candidate recall with no
ranking gain. The honest reading, which the agentic-RAG comparison also reaches, is that
**rewriting must be routed per query type and measured against a no-rewrite baseline**.

**Chunking for code.** cAST (EMNLP 2025 Findings) **[measured]** parses with tree-sitter
and merges AST nodes greedily, measuring chunk size in non-whitespace characters:
**+4.3 Recall@5** on RepoEval, **+2.67 Pass@1** on SWE-bench. SWE-QA **[measured]**
(720 questions, 3.4 M lines, 15 repos) is the benchmark for repository-level QA. This
matters directly for §4.2.

### 2.2 Agentic patterns — adopt the cheap ones, skip the fashionable ones

The arXiv survey on Agentic RAG (2501.09136) concludes that **no single architecture is
universally optimal**, and the 2026 vendor guides do not even agree on a taxonomy. What
*does* recur across the credible sources:

- **Adaptive routing.** A cheap classifier sends the easy majority down a fast path and
  reserves the agentic loop for hard questions. "Is Agentic RAG worth it?" **[measured]**
  reaches the same conclusion: the adaptive approach that decides case-by-case wins.
- **Bounded execution.** Explicit iteration / token / wall-clock / retrieval budgets.
- **CRAG** (arXiv 2401.15884) **[measured]** — a lightweight evaluator grades retrieval and
  picks one of three actions, with a decompose-then-recompose filter. Plug-and-play on top
  of existing RAG, which suits us.
- **Self-RAG** (arXiv 2310.11511) **[measured]** requires *training* the LM to emit
  reflection tokens. **Not available to us** — we call Groq-hosted models. Worth knowing
  about; not worth planning around.

**MCP.** Several guides report tool selection degrading **past roughly 30 tools per
server** **[vendor]**, and advise pruning aggressively. We are at 14 and §4.3 would add
more — this is a real ceiling to design against, not a distant one.

### 2.3 Driving the UI is a solved pattern, and the safe end of it is the right end

Google Cloud frames generative UI as a *spectrum* chosen by brand-safety and security
needs. LangChain's **controlled generative UI** is the safe end: the agent picks a
component and supplies data; the frontend maps that to code written in advance. Vercel's
RSC approach is still labelled experimental, and the guidance is to use tool-call parts
rendered as client components for production.

For NCOP this is decisive. An emergency console must never have its UI generated
free-form by a model. `navigate_to` is already exactly this pattern — the backend
validates and never executes; the client does. **The plan extends that pattern rather
than replacing it**, which is both safer and less work.

AG-UI (CopilotKit) and MCP Apps are the emerging protocols here if we ever want the
interaction to be bidirectional.

### 2.4 Security: retrieved text is untrusted input

OWASP's LLM Top 10 (2025) ranks prompt injection first. The RAG-specific finding across
LlamaFirewall (2505.03574), PromptArmor (2507.15219), InjecGuard (2410.22770) and the
layered-framework paper (2606.19660) is consistent: **prompt-level guards alone are not
enough for RAG**, because the injection arrives inside a retrieved document.

Red Hat's **dual-LLM pattern** is the architecturally sound answer: a privileged model
handles trusted requests; a quarantined model with **no tool access** parses untrusted
content into fixed schemas.

InjecGuard's entire contribution is a warning we should heed — **over-defense**, i.e.
false positives on benign inputs. An assistant that refuses legitimate operational
questions during a flood is worse than no assistant.

Our specific exposure: NCOP ingests **third-party text** — PMD bulletins, GDACS event
descriptions, NWFC press releases, FFD bulletins. That is attacker-reachable surface, and
`_strip_html` is not a defence against it.

### 2.5 Production plumbing

- **Streaming:** SSE, not WebSockets. Token streaming is one-directional; Django's
  `StreamingHttpResponse` is the standard mechanism; the known trap is **nginx buffering**,
  fixed with `X-Accel-Buffering: no`.
- **Semantic caching:** GPTCache's default threshold of **0.7 is unsafe** — MeanCache
  **[measured]** found it suboptimal and model-dependent; production practice is
  **0.90–0.95** **[vendor]**, with a verification step after a vector hit. And the
  classic bug: `distance_threshold` is cosine *distance*, which runs opposite to
  similarity. Our existing exact-match cache is safe and should stay as the first tier.
- **Observability:** Langfuse accepts OTLP at `/api/public/otel` and self-hosts. The
  `gen_ai.*` OpenTelemetry semantic conventions are still **experimental**, so expect
  churn.
- **Vector store:** every source agrees Chroma is a prototyping store with a single-node
  ceiling, and that pgvector is the sane default for teams already on Postgres. **NCOP is
  already on PostGIS.** At 2,280 chunks — and even at 50× that — this is not urgent, but
  when it is, the answer is pgvector, not a new service to operate.
- **Embeddings:** MiniLM-L6-v2 is old. Current CPU-friendly options with permissive
  licences are **Qwen3-Embedding-0.6B** (Apache-2.0, MTEB-multilingual 64.34),
  **granite-embedding-97m-r2** (60.3 on retrieval tasks) and **EmbeddingGemma** (~300 M).
  `bge-m3` (MIT) is interesting because one model yields dense, sparse *and* ColBERT-style
  vectors — a hybrid index without a second model. Jina v5 is **non-commercial weights —
  unusable here**.
- **Evaluation:** RAGAS (reference-free: faithfulness, answer relevancy, context
  precision/recall) or DeepEval (pytest-native, fits the 1,829-test suite we already run).
  Both use an LLM judge, so both cost tokens per sample — RAGAS runs ~2 judge calls for
  faithfulness, ~3 + 2 embeddings for answer relevancy, 1 per chunk for context precision.
  Their faithfulness definitions differ and **are not comparable without calibration**
  (arXiv 2412.12148).

---

## 3. Point 1 — the front end, per theme, without hardcoding

### The constraint everyone misses

NCOP themes are **not a fixed list**. `theme-studio.js` lets a user *create* them at
runtime; `applyThemeObject()` injects CSS variables and sets
`data-ncop-theme`, `-glass`, `-font`, `-numbers`, `-radius`, `-texture`, plus a `day`/
`night` mode and an FX layer. There is exactly one hardcoded theme hook in the panel
today (`[data-theme="night"]`).

So "unique for each NCOP theme" **cannot** mean a stylesheet per theme — the set is
unbounded and user-authored. It must mean: **the panel derives its own appearance from
whatever the active theme declares.** That is the only reading that is both achievable
and consistent with §0.

### Proposal

1. **Consume the theme contract, don't branch on theme names.** Style every surface from
   the same tokens Theme Studio writes. The panel is already close — measured, it holds
   **1 hardcoded hex, 11 `rgba()` literals and 1 `[data-theme="night"]` rule** in 517
   lines. The work is retiring those 13 fixed values and honouring `data-ncop-glass`,
   `-radius`, `-numbers` and `-font` on the panel, bubbles, code blocks and citation chips.
2. **Derive, don't duplicate.** Message bubbles, the typing indicator, tool-call chips and
   citation pills take their accent from the theme's accent variable with CSS
   `color-mix()` for the tints, so a new user theme restyles the assistant for free.
3. **Respect `data-ncop-texture` and the FX layer** so the panel belongs to the theme
   rather than floating above it.
4. **Hazard colours stay fixed.** Standing project rule — hazard and level colours are
   never themed. If the assistant ever renders a level chip, it uses `doc.colors`.
5. **Contrast is computed, not assumed.** A user-authored theme can produce an
   unreadable pairing. Compute WCAG contrast from the resolved tokens at render time and
   fall back to the theme's own ink colour when a pairing fails.
6. **Alignment and rhythm:** one spacing scale, one radius token, one type ramp — all
   from the theme, so the panel lines up with the Decision Board dock beside it.

**Explicitly not proposed:** a per-theme stylesheet, a theme allow-list, or any `if theme
=== 'x'` in the panel. All three are the hardcoding the user ruled out.

---

## 4. Points 2, 3, 5, 7 — knowledge, agency, semantic search, operating the UI

### 4.1 Derive the tool surface from the route table

**Replace 12 hand-written schemas with generation from the live API.** `drf-spectacular`
produces an OpenAPI 3 schema from DRF by introspection (`manage.py spectacular`), and
converting OpenAPI operations into function-calling schemas is a solved, library-supported
step — Cloudflare's `createToolsFromOpenAPISpec`, Haystack's `OpenAPIServiceToFunctions`,
`openapi2callables` (Python), `@samchon/openapi` (TS). One tool per operation, named from
`operationId`, with a separate execution layer that makes the HTTP call.

Two things make this *safe* rather than merely clever, and both are necessary:

- **An explicit allow-list of exposed operations, kept in the route definitions
  themselves** (a flag on the view, not a second list that drifts). Exposing all 124
  routes would blow straight through the ~30-tool degradation ceiling (§2.2) and hand the
  model write endpoints.
- **Read-only by construction.** Only `GET` operations are eligible.

This is the change that makes point 3 reachable: when someone adds a board endpoint, the
assistant gains the tool without anyone writing a schema.

### 4.2 Derive the knowledge base from the code, not from prose

Add collectors that read what already exists:

| New source | Derived from | Replaces hand-writing |
|---|---|---|
| Route catalogue | `urls.py` + view docstrings + OpenAPI | — |
| Hazard method | `board_method.py`, `decision_board.MAPPINGS`, `HAZARD_SOURCES` | Docs prose about thresholds |
| Accuracy & gaps | `board_accuracy.LANES`, `board_outlook.COPY` | Docs prose about limits |
| Code structure | tree-sitter AST chunks (cAST) over `ncop_internal/` and `frontend/src/modules/` | — |
| Controls | **DOM introspection at runtime** (see below) | `controls_catalog.py` (30 entries) |

**On `controls_catalog.py`:** the honest replacement is for the *frontend* to enumerate its
own controls — every `[data-db-act]`, `[data-db-hz]`, `[data-layer-id]`, every rail button
— with their live labels and tooltips, and post that inventory to the backend. The DOM is
the truth about what controls exist; the catalogue is a copy of it. This also fixes the
drift the file's own header warns about.

**Retain prose only for the irreducible part:** why a threshold was chosen, what a lane
deliberately refuses to do, which decisions are NDMA's. That is roughly the `basis`/`gap`
discipline the board already enforces, and it is not derivable from code.

### 4.3 Make the Decision Board answerable

The single highest-value addition, and mostly free once §4.1 exists. The board already
serves a complete JSON document — 21 hazards, 162 districts, 58 sources, exposure,
accuracy, outlook copy, horizons. What is missing is a *query* layer over it.

Evidence on how to do this is mixed and worth respecting. LLMs answering over JSON tool
output reach only **77 % for GPT-4o** **[measured]**, but **including a schema in the
prompt gains up to +12 %** **[measured]**. Agentic text-to-SQL sits around **75 %**
**[measured]**. Neither is good enough to let a model free-associate over a 2 MB board
document on an emergency console.

**So: narrow, typed, server-side board tools, not a JSON dump into the context.**
Each returns a small, already-aggregated answer with its own provenance — districts at a
level for a hazard and day, exposure totals for a selection, the accuracy row for a lane,
the horizon for a hazard. The arithmetic stays in Python where it is already tested; the
model chooses and narrates. This is also the only way to keep the board's own rules
(`AREA_SHARE`, PKT day offsets, per-hazard horizons) from being silently re-derived wrong.

### 4.4 Hybrid retrieval and an honest reranker

- Add a **lexical channel** (BM25) beside the dense one and fuse with **RRF, k = 60**.
  This is the fix for exact identifiers — `ecmwf_min_temp`, `?bbox=`, "Kotri".
- Add **contextual retrieval** at ingest: a short generated context prepended to each
  chunk before both embedding and BM25 indexing. One-off cost at ingest; 2,280 chunks is
  small enough that this is affordable.
- **Reranking only if it benchmarks under budget on our CPU** (§2.1). If
  `bge-reranker-v2-m3` cannot clear ~300 ms for 30 candidates on the NCOP box, drop it —
  the latency is not worth the recall on a console.
- Replace MiniLM-L6-v2 with a current small model **only after** measuring on NCOP
  queries; a leaderboard score is not evidence for our corpus.

### 4.5 Agency, bounded

Point 4 — "kind of like you, Claude". The honest version of that is a **bounded tool loop**,
not an open-ended one:

- Multi-step: retrieve → grade → act → re-retrieve, with the **CRAG** evaluator deciding
  whether retrieval was good enough.
- **Adaptive routing**: the cheap path for lookups, the loop for compound questions.
- **Hard budgets**: max iterations, max tool calls, wall-clock ceiling. An assistant that
  thinks for 40 s during a flood has failed regardless of the answer.
- **Every claim carries its source** — the chunk or the tool response. The board's whole
  design philosophy is that an unsourced number is not allowed, and the assistant must not
  be the exception.

### 4.6 Operating the UI (point 7)

Extend the existing validated-intent pattern rather than inventing a second one:

- Generalise `navigate_to` into a small set of **declared, client-executed UI intents** —
  select hazard, set window/day, filter province, toggle a layer, open a tab, export a
  report — each validated server-side against the **live DOM inventory** from §4.2 and
  executed only on the client.
- **Render tool calls as first-class UI events**, with their lifecycle (pending →
  complete/failed) visible, which is the production recommendation from the generative-UI
  sources.
- **Confirm before acting** on anything outward-facing. Generating a draft DEW sheet is
  fine; the standing rule that NDMA signs and numbers its own alerts does not change
  because a model asked.

---

## 5. Point 6 — production readiness

| Area | Action |
|---|---|
| Streaming | SSE via `StreamingHttpResponse`; `X-Accel-Buffering: no`; stop/retry controls; keepalive comments |
| Security | Treat every retrieved chunk and every third-party bulletin as untrusted; quarantine parsing with no tool access; measure false-positive rate before enabling any detector |
| Caching | Keep the exact-match tier. Semantic tier only with a threshold calibrated on NCOP query pairs (**not** 0.7) and a post-hit verification step |
| Observability | Self-hosted Langfuse over OTLP; expect `gen_ai.*` churn |
| Evaluation | A golden set of real operator questions; DeepEval in the existing pytest suite so assistant quality regresses loudly, like everything else here |
| Vector store | Chroma is fine at 2,280 chunks; the migration path when it is not is pgvector on the PostGIS we already run |
| Failure modes | Already good (fallback key, timeouts). Add: degrade to retrieval-only when the LLM is unavailable, rather than failing the turn |

**Deployment reality, from this session's experience:** `project/cache/` is gitignored, so
the KB does not travel with a pull — production must run `ingest_chat_knowledge` itself,
and the Chroma ONNX embedder downloads **167 MB** to `~/.cache/chroma/` on first use. Any
model change inherits that constraint.

---

## 6. Suggested order (highest value per unit of work first)

| Phase | Work | Why first |
|---|---|---|
| 1 | Board tools (§4.3) | The assistant cannot answer NCOP's core questions today |
| 2 | Hybrid BM25 + RRF (§4.4) | Cheapest measured retrieval win; no new infrastructure |
| 3 | SSE streaming (§2.5) | Largest perceived-quality change for the work |
| 4 | Theme derivation (§3) | Self-contained; no backend risk |
| 5 | Derived tools + DOM control inventory (§4.1, §4.2) | Removes the hand-authored surface for good |
| 6 | Contextual retrieval + reranker *if it benchmarks* (§4.4) | Real gains, real cost — needs the §5 eval set to prove |
| 7 | CRAG loop + adaptive routing (§4.5) | Only measurable once the eval set exists |
| 8 | Observability, semantic cache, embedding swap | Optimisation, once there is something to optimise against |

**Benchmark before building** in two places specifically: the reranker's CPU latency, and
any embedding-model swap. Both have literature numbers that do not transfer to our box.

---

## 7. Open questions **[NDMA / user]**

1. May the assistant *draft* an alert sheet, or only navigate to the board and let an
   operator press the button?
2. What is the acceptable answer latency on a console during an event?
3. Does the assistant answer in Urdu as well as English? The DEW sheets are bilingual;
   the KB is not, and the embedding choice depends on the answer.
4. Is an LLM-judge evaluation harness acceptable given it sends NCOP content to a model
   provider?

---

## Sources

**Peer-reviewed / arXiv**
1. [Agentic RAG: A Survey (2501.09136)](https://arxiv.org/pdf/2501.09136)
2. [Corrective Retrieval Augmented Generation (2401.15884)](https://arxiv.org/pdf/2401.15884)
3. [Self-RAG (2310.11511)](https://arxiv.org/html/2310.11511)
4. [The Chronicles of RAG (2401.07883)](https://arxiv.org/pdf/2401.07883)
5. [AutoRAG (2410.20878)](https://arxiv.org/pdf/2410.20878)
6. [DMQR-RAG: Diverse Multi-Query Rewriting (2411.13154)](https://arxiv.org/pdf/2411.13154)
7. [cAST: Structural Chunking via AST (2506.15655)](https://arxiv.org/pdf/2506.15655)
8. [SWE-QA: Repository-level Code Questions (2509.14635)](https://arxiv.org/pdf/2509.14635)
9. [AstraAI: AST-Guided Assistance for HPC Codebases (2603.27423)](https://arxiv.org/pdf/2603.27423)
10. [LlamaFirewall (2505.03574)](https://arxiv.org/pdf/2505.03574)
11. [PromptArmor (2507.15219)](https://arxiv.org/pdf/2507.15219)
12. [InjecGuard: Over-defense in Prompt Injection Guardrails (2410.22770)](https://arxiv.org/pdf/2410.22770)
13. [A Layered Security Framework Against Prompt Injection in RAG Chatbots (2606.19660)](https://arxiv.org/pdf/2606.19660)
14. [Persona Guardrail (2610.03434)](https://arxiv.org/pdf/2610.03434)
15. [Securing LLM-as-a-Service for Small Businesses (2601.15528)](https://arxiv.org/pdf/2601.15528)
16. [Hidden-in-Plain-Text: Social-Web Indirect Prompt Injection in RAG (2601.10923)](https://arxiv.org/pdf/2601.10923)
17. [GPT Semantic Cache (2411.05276)](https://arxiv.org/html/2411.05276v2)
18. [MeanCache: User-Centric Semantic Caching (2403.02694)](https://arxiv.org/pdf/2403.02694)
19. [LLM-based Q&A on Heterogeneous Data / siwarex (2409.05735)](https://arxiv.org/html/2409.05735v1)
20. [How Good Are LLMs at Processing Tool Outputs? (2510.15955)](https://arxiv.org/html/2510.15955v1)
21. [Declarative Techniques for NL Queries over Heterogeneous Data / SQL-API-Bench (2510.16470)](https://arxiv.org/html/2510.16470v1)
22. [Choosing a Threshold for an LLM Evaluation Metric (2412.12148)](https://arxiv.org/pdf/2412.12148)
23. [EmbeddingGemma (2509.20354)](https://arxiv.org/pdf/2509.20354)
24. [Choosing a Text Embedding Model: Benchmarking and Decision Framework (2607.23507)](https://arxiv.org/pdf/2607.23507)
25. [Is Agentic RAG worth it? An experimental comparison (2601.07711)](https://arxiv.org/pdf/2601.07711)
26. [The Hitchhiker's Guide to Agentic AI (2606.24937)](https://arxiv.org/pdf/2606.24937)
27. [BIT.UA at BioASQ 14B: Modular Retrieval (2609.04999)](https://arxiv.org/pdf/2609.04999)
28. [Semantic Caching and Intent-Driven Context Optimization (2601.11687)](https://arxiv.org/pdf/2601.11687)
29. [MemReranker: Reasoning-Aware Reranking (2605.06132)](https://arxiv.org/pdf/2605.06132)
30. [Recall What Is Missing: Composing Evidence from Agent Memory (2610.15642)](https://arxiv.org/pdf/2610.15642)
31. [AstroGenesis: Domain-Specific Multi-Agent AI (2609.28579)](https://arxiv.org/pdf/2609.28579)
32. [Agentic Large Language Models (2610.13455)](https://arxiv.org/pdf/2610.13455)
33. [RFG Framework: Retrieval-Feedback-Grounded Multi-Query](https://scitepress.org/publishedPapers/2025/138369/pdf/index.html)
34. [cAST at Findings of EMNLP 2025](https://aclanthology.org/2025.findings-emnlp.430)

**First-party engineering / official documentation**
35. [Anthropic — Introducing Contextual Retrieval](https://www.anthropic.com/engineering/contextual-retrieval)
36. [Anthropic — Contextual Retrieval (research)](https://anthropic.com/research/contextual-retrieval)
37. [Claude cookbook — contextual embeddings guide](https://platform.claude.com/cookbook/capabilities-contextual-embeddings-guide)
38. [LangChain — Controlled Generative UI](https://docs.langchain.com/oss/langchain/frontend/controlled-generative-ui)
39. [LangChain JS — Generative UI](https://js.langchain.com/docs/how_to/generative_ui)
40. [LangChain — Agentic RAG with LangGraph](https://www.langchain.com/blog/agentic-rag-with-langgraph)
41. [CrewAI — Generative UI](https://docs.crewai.com/edge/en/guides/frontend/generative-ui)
42. [Google Cloud — What is Generative UI?](https://cloud.google.com/discover/generative-ui)
43. [drf-spectacular — documentation](https://drf-spectacular.readthedocs.io/en/latest/readme.html)
44. [drf-spectacular — customization](https://drf-spectacular.readthedocs.io/en/latest/customization.html)
45. [drf-spectacular — FAQ](https://drf-spectacular.readthedocs.io/en/stable/faq.html)
46. [Django REST framework — schemas](https://sources.debian.org/src/djangorestframework/3.16.1-1/docs/api-guide/schemas.md)
47. [Haystack — OpenAPIServiceToFunctions](https://docs.haystack.deepset.ai/docs/openapiservicetofunctions)
48. [Cloudflare Workers AI — function calling from OpenAPI](https://developers.cloudflare.com/workers-ai/function-calling/embedded/examples/openapi/)
49. [Langfuse — OpenTelemetry for LLM observability](https://langfuse.com/docs/opentelemetry/overview)
50. [Langfuse — OTEL Python SDK cookbook](https://langfuse.com/guides/cookbook/otel_integration_python_sdk)
51. [Datadog — OTel instrumentation for LLM observability](https://docs.datadoghq.com/llm_observability/instrument/otel_instrumentation.md)
52. [Microsoft — Optimize Azure OpenAI applications with semantic caching](https://techcommunity.microsoft.com/blog/azurearchitectureblog/optimize-azure-openai-applications-with-semantic-caching/4106867)
53. [Microsoft DevBlogs — LLM SQL query generation](https://devblogs.microsoft.com/frontier-engineering/llm-sql-query-generation/)
54. [Red Hat — Defending against prompt injection and unsafe actions](https://www.redhat.com/en/blog/ai-security-defending-against-prompt-injection-and-unsafe-actions)

**GitHub / model cards / packages**
55. [LLMEasyTools — OpenAI tools and function calls](https://github.com/zby/LLMEasyTools)
56. [@samchon/openapi — OpenAPI → LLM function schemas](https://unpkg.com/@samchon/openapi@6.0.1/README.md)
57. [openapi2callables (Python)](https://openapi2callables.readthedocs.io/en/latest/)
58. [brainwires-tools — OpenAPI → tools (Rust)](https://docs.rs/crate/brainwires-tools/0.9.0/source/src/openapi.rs)
59. [EmbeddedLLM — bge-reranker-v2-m3 ONNX O3 CPU](https://huggingface.co/EmbeddedLLM/bge-reranker-v2-m3-onnx-o3-cpu/tree/main)
60. [EmbeddedLLM — bge-reranker-base ONNX O3 CPU](https://huggingface.co/EmbeddedLLM/bge-reranker-base-onnx-o3-cpu)
61. [newtechstudio — bge-reranker-v2-m3 ONNX dynamic axes](https://huggingface.co/newtechstudio/bge-reranker-v2-m3-onnx)
62. [OneBrain Rerank v1 — int8 ONNX](https://huggingface.co/onebrain-ai/onebrain-rerank-v1)
63. [Bekko Embedding — how small can a multilingual retrieval model be?](https://huggingface.co/blog/hotchpotch/bekko-embedding)
64. [Jina Embeddings v5 — sub-1B multilingual](https://jina.ai/news/jina-embeddings-v5-text-distilling-4b-quality-into-sub-1b-multilingual-embeddings)
65. [RAGS — evaluation README](https://github.com/SauceCat/RAGS/blob/main/evaluation/README.md)

**Practitioner articles and comparisons** *(unreviewed; used for implementation detail only)*
66. [InfoQ — Vector search and hybrid retrieval for RAG](https://infoq.com/articles/vector-search-hybrid-retrieval-rag)
67. [InfoQ — Anthropic contextual retrieval](https://www.infoq.com/news/2024/09/anthropic-contextual-retrieval/)
68. [freeCodeCamp — contextual embeddings and hybrid search](https://freecodecamp.org/news/how-contextual-embeddings-and-hybrid-search-fix-retrieval-failures)
69. [Almond AI — Why context is NOT all you need](https://medium.com/almond-ai/responding-to-anthropics-contextual-retrieval-for-rag-apps-why-context-is-not-all-you-need-af503985aa55)
70. [ragwise — Hybrid Search guide](https://ragwise.readthedocs.io/en/latest/guides/hybrid-search/)
71. [Atlan — Hybrid RAG](https://atlan.com/know/hybrid-rag/)
72. [Atlan — LLM evaluation frameworks compared](https://atlan.com/know/llm-evaluation-frameworks-compared/)
73. [Analytics Vidhya — RAGAS vs TruLens vs DeepEval](https://www.analyticsvidhya.com/blog/2026/07/rag-evaluation-frameworks/)
74. [DataCamp — RAG evaluation with RAGAS](https://www.datacamp.com/tutorial/rag-evaluation-with-ragas)
75. [Modal — Top embedding models on the MTEB leaderboard](https://frontend.modal.com/blog/mteb-leaderboard-article)
76. [Supermemory — Best open source embedding models benchmarked](https://supermemory.ai/blog/best-open-source-embedding-models-benchmarked-and-ranked/)
77. [Reranker cost optimization — not size, trigger rate](https://myforgelabs.github.io/myforge-vault-1111/wiki/reranker-cost-optimization-not-size.en/)
78. [Render — SSE vs WebSockets for LLM streaming](https://render.com/articles/sse-vs-websockets-llm-streaming)
79. [Streaming LLM responses in Django + React](https://dev.to/lycore/streaming-llm-responses-in-django-react-the-full-implementation-4881)
80. [End-to-end SSE streaming from LLM to browser through nginx](https://dev.to/martin_palopoli/how-i-implemented-end-to-end-sse-streaming-from-llm-to-browser-through-nginx-4bjo)
81. [websocket.org — Why LLMs are moving beyond SSE](https://websocket.org/guides/websockets-and-ai/)
82. [Smashing Magazine — Designing stable interfaces for streaming content](https://shop.smashingmagazine.com/2026/05/designing-stable-interfaces-streaming-content/)
83. [patterns.dev — AI UI patterns](https://patterns.dev/react/ai-ui-patterns)
84. [MetaCTO — AI chat UX patterns in production](https://www.metacto.com/blogs/ai-chat-ux-patterns-production)
85. [Setproduct — AI chat interface UI design and the states users never see](https://www.setproduct.com/blog/ai-chat-interface-ui-design)
86. [DZone — LLM semantic caching](https://dzone.com/articles/llm-semantic-caching)
87. [Teleport — What is the Model Context Protocol?](https://goteleport.com/learn/model-context-protocol/)
88. [ByteByteGo — Tool use, function calling and MCP](https://blog.bytebytego.com/p/connecting-llms-to-the-real-world)
89. [Vector databases in 2026 — Qdrant vs Chroma vs pgvector and others](https://buttondown.com/ultradune/archive/eval-002-vector-databases-in-2026-qdrant-vs)
90. [techsy — Qdrant vs Chroma vs pgvector](https://techsy.io/en/blog/qdrant-vs-chroma-vs-pgvector)
