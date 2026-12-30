# NCOP Assistant — serving plan for a no-GPU estate

**Written 29 December 2026. Nothing in this document is built.** It is the plan
that follows from one measured fact, and every number below was measured on this
machine rather than estimated.

---

## 1. The premise

| | measured |
|---|---|
| GPU | **none** — no `nvidia-smi`, `torch 2.13.0+cpu`, `cuda available: False` |
| RAM | 15.7 GiB total, **3.6 GiB free** with Django + Chroma + Earth Engine up |
| CPU | 20 logical cores |

The working assumption for this plan is that NDMA's production estate has **no
GPU, or so little that none can be dedicated to inference**.

Everything else here follows from that single fact: **the LLM stays hosted.**
The engineering goal is therefore not "which model do we run" but the two
questions a hosted model forces:

1. How few tokens can a turn cost?
2. How many answers can NCOP give **without calling the model at all**?

---

## 2. What this rules out, and the arithmetic that rules it out

The honest comparison is not against the spec sheet, it is against what NCOP
already self-hosts. The largest model in the project today is
**`facebook/nllb-200-distilled-600M` at fp16 — about 1.2 GB** — and
`translate.py` still unloads it after `IDLE_UNLOAD_SECONDS = 15 * 60` to give
the RAM back. That watchdog exists because 600M parameters is already heavy here.

| candidate | needs | against 3.6 GiB free |
|---|---|---|
| ONNX MiniLM embedder (**running**) | ~90 MB | fine |
| NLLB-600M fp16 (**running**) | ~1.2 GB | fits, and still unloads itself |
| Qwen3-30B-A3B / Qwen3-32B @ 4-bit | ~18 GB | **5× total RAM** |
| gpt-oss-120b @ MXFP4 | ~60–80 GB | **needs an 80 GB accelerator** |

Three further points, each decisive on its own:

- **Throughput, not just memory.** A 30B on 20 CPU cores generates roughly 1–2
  tokens/sec. A 300-token answer takes 150–300 s against
  `TURN_BUDGET_SECONDS = 45`. It misses the budget by 5×, during a flood.
- **vLLM and SGLang are Linux + CUDA.** There is no official Windows build, and
  no CUDA anywhere on this estate. The serving layer is unavailable before the
  model is.
- **NCOP already runs gpt-oss-120b.** `DEFAULT_MODEL = "openai/gpt-oss-120b"`,
  served by Groq. Model choice was never the constraint. The serving tier is.

**Conclusion: self-hosting a tool-calling LLM is off the table until an
accelerator exists.** This is not a quantization problem; there is no
quantization of a 120B that fits in 3.6 GiB.

---

## 3. The budget we actually have

Groq free tier: **8,000 tokens per minute**, consumed **per call**, and a turn
makes up to three calls.

Measured, per call:

| part | tokens |
|---|---|
| `SYSTEM_PROMPT_HEADER` | 1,054 |
| **21 tool schemas** | **3,064** |
| Retrieved context (8 chunks) | 88 (greeting) – 1,508 (real question) |
| **per call** | **~4,216 – 5,626** |

Observed failure, 29 December, for the word *"hey"*: call 1 used 2,786 tokens,
call 2 requested 5,732. **2,786 + 5,732 = 8,518 > 8,000.** The assistant cannot
greet twice in a minute. The tool schemas alone are **38% of the minute budget,
on every call, whether or not a tool is wanted.**

---

## 4. Tier 1 — the token diet (no new infrastructure)

> **BUILT 29 December 2026. Nothing committed.** All four items below, plus the
> docstring fix §4.1 identified. Suite: **2,056 tests OK on both dev and staging
> settings** (2,032 before, +24 new). `check --deploy` unchanged at 5 issues.
> Knowledge base re-ingested: 3,015 chunks.
>
> **Measured outcome, per call:**
>
> | question | before | after | saved | % of the 8,000 TPM minute |
> |---|---|---|---|---|
> | `hey` | 4,437 | **2,388** | 2,049 | 55.5% → **29.8%** |
> | "which districts are under a cold warning" | 5,834 | **3,952** | 1,882 | 72.9% → **49.4%** |
> | "every centre's forecast week for Chitral" | 5,668 | **3,750** | 1,918 | 70.9% → **46.9%** |
>
> **The docstring fix worked and is now the most interesting result here.**
> Rewriting `DecisionBoardMeteogramView`'s first docstring paragraph — the one
> line the derived tool surface uses as the description — moved **recall@5 from
> 0.952 to 1.000** and recall@3 from 0.857 to 0.905. The six centres were
> checked against `board_models.CENTRES` rather than guessed (ECMWF, GFS, ICON,
> GEM, UKMO, JMA). A test now asserts that question still finds the tool, so a
> future shortening of that docstring fails loudly instead of quietly losing it.
>
> **`TOOL_TOP_K` stays at 8 even though top-5 now also measures 1.000.** Twenty-
> one hand-written questions cannot distinguish 0.95 from 1.00 with any
> confidence, and the margin is worth more than the further ~500 tokens.
>
> **Not done, and deliberately: tools are NOT dropped on a weak context grade.**
> It is tempting — `hey` binds 8 tools it will never use — but tool need and
> knowledge-base match are different things. *"What is the weather in
> Islamabad"* can grade weak against NCOP's own prose while needing a data tool
> badly. Dropping tools on that signal would break exactly the questions the
> tools exist for. Narrowing further needs a threshold calibrated on the tool
> scores themselves, the same way `grade_context`'s was.


### 4.1 Retrieve tools instead of binding all 21 — **measured**

Embed each tool's name + description once; retrieve the relevant few per turn.
NCOP already has the embedder and the retriever, so this adds no dependency.

Measured against a **hand-written** golden set of 21 operator questions (hand-
written on purpose: a set extracted from the tool descriptions would score ~1.0
by construction, the same artefact the chunk eval harness already warns about):

| | |
|---|---|
| recall@1 | 0.762 |
| recall@3 | 0.857 |
| recall@5 | **0.952** (**1.000** after the docstring fix below) |
| recall@8 | **1.000** |
| index build | 0.89 s for 21 tools, one-off |
| query embed | **20 ms**, CPU |

| bound | schema cost | saving per call |
|---|---|---|
| all 21 (today) | ~3,064 tok | — |
| top-8 | ~1,538 tok | **~1,526 tok** |
| top-5 | ~1,013 tok | ~2,050 tok |

**Recommendation: top-8.** It is the point where recall reaches 1.000, and a
wrongly-dropped tool costs an answer, which is worth more than 500 tokens.

**The single miss is instructive and fixable at its source.**
`get_decision_board_meteogram` ranked 6th for *"show me every centre's forecast
week for Chitral"*, losing to the forecast tools. Its description is the terse
auto-derived one — 281 chars, the shortest of the 21 — because the derived tool
surface uses **the view's own docstring as the description**. So the fix is a
better docstring on `DecisionBoardMeteogramView`, not a change to the retriever.
That is the derived-tool design working as intended: tool quality is a
docstring edit next to the code.

**Guards:** `NAVIGATE_TOOL` and `SEARCH_KB_TOOL` bind unconditionally, whatever
they score. Retrieval decides the *data* tools only.

### 4.2 Stop binding 21 schemas on the two `tool_choice="none"` calls

[`chatbot.py:646`] and [`chatbot.py:1171`] bind all 21 tools **and** forbid their
use. That is ~3,064 tokens per call for schemas the model may not touch.

They bind rather than unbind for a documented, empirically-found reason
(`chatbot.py:1146-1158`): `tool_choice="none"` alone did not hold — the model
called `get_ffd_waterlevels` anyway and Groq rejected it with a 400, so the fix
was bind + none + an explicit textual nudge. **That guard never required all 21.**
The message history only ever references the one or two tools actually called, so
binding just those keeps the history valid and preserves the guard, nudge and
retry net intact. Saving: **~2,900 tokens on those calls.**

### 4.3 Do not send context the grader has already called weak

`grade_context` reads the dense distance and already separates in-domain from
out-of-domain with zero overlap. For *"hey"* it returned `weak` at distance
1.5614 — and NCOP then sent all 8 chunks anyway. When the grade is `weak` the
chunks are irrelevant **by measurement**; send the note and drop them. Saves up
to ~1,500 tokens on exactly the turns that are wasting them. Reuses the grader
already built rather than hardcoding a greeting list.

### 4.4 Honour Groq's own backoff instead of the SDK's

`get_llm` sets `max_retries=1`. On the 429 above the SDK slept
**15.000000 seconds** while the server's own message said *"try again in
3.885s"* — **33% of a 45-second turn budget burnt sleeping in-request**, and the
retry then failed anyway.

This is the same class of defect NCOP already fixed once for Open-Meteo, where a
`Retry-After: 49694` was slept on inside a request. The fix is the same shape:
`max_retries=0`, and honour the server's hint ourselves. `_friendly_llm_error`
already parses it — that is where the user-facing *"try again in 4s"* comes from.

### 4.5 Tier 1 projection

| turn | today | after Tier 1 |
|---|---|---|
| greeting | ~4,216 × 2 calls | **~1,200 × 1–2 calls** |
| tool question, round 1 | ~5,626 | **~2,600** |

Enough headroom to make the free tier usable. **It does not raise the ceiling:**
a three-round tool question still legitimately exceeds 8,000 TPM.

---

## 5. Tier 2 — answers that cost zero tokens

With no GPU this is where the real capacity is: **the cheapest call is the one
never made.**

### 5.1 Semantic response cache

Already specified in `NCOP_ASSISTANT_UPGRADE_PLAN.md` §9 (Caching row), including
the cautions that matter: GPTCache's default 0.7 is documented as unsafe,
production practice is 0.90–0.95, calibrate on NCOP query pairs, and
`distance_threshold` is cosine *distance* and runs opposite to similarity. Keep
the exact-match `RESPONSE_CACHE_TTL_SECONDS = 90` tier in front of it.

Why it matters more here than in a general chatbot: **during an event operators
ask the same few questions repeatedly**, which is precisely when TPM is scarcest.

### 5.2 Deterministic board answers — the lever unique to NCOP

*"Which districts are under a cold warning"* is a **lookup, not a generation.**
The board document already holds the answer; for a status question **a table is
the answer**, and a language model is being paid 5,600 tokens to retype one.

Serve such questions straight from the board tools with a fixed renderer, and
reserve the LLM for questions that genuinely need reasoning or phrasing. This is
not a degradation — for "which districts", deterministic output is *better*: it
cannot paraphrase a level, drop a district, or soften a warning.

This is the single largest capacity gain available on a no-GPU estate, and it
exists because NCOP is a data system with a chat surface, not a chat product.

### 5.3 A degraded mode that answers instead of apologising

Today a spent TPM budget produces *"I'm getting a lot of requests right now.
Please try again in 4s."* For any question that maps to a board tool, §5.2's
renderer can answer it with **no model at all**.

During a flood, an apology is the one unacceptable answer. This row is the reason
Tier 2 outranks Tier 1 in importance, even though Tier 1 is quicker to build.

---

## 6. Tier 3 — local models that actually fit

The resident budget is real: the embedder (~90 MB) and NLLB-600M (~1.2 GB) are
already in it, and NLLB unloads itself to stay inside it.

| candidate | size | verdict |
|---|---|---|
| `ms-marco-MiniLM-L-6-v2` cross-encoder reranker | ~90 MB ONNX | **Worth building.** Better precision → fewer chunks needed → fewer tokens. The one place a local model helps when there is no GPU |
| Qwen2.5-0.5B-Instruct as a router | ~1 GB | **No.** Competes for the 3.6 GiB and adds latency, and the dense distance already routes for free (§4.3) |
| anything ≥ 7B | ≥ 4.5 GB | **No** |

---

## 7. Decisions that are NDMA's, not engineering's

1. **Groq Dev Tier.** Needs no GPU and is the structural answer to a rate limit.
   No amount of the above makes 21 tools and three rounds fit in 8,000 TPM.
2. **A second hosted provider as a fallback** when Groq's budget is spent —
   architecturally the same pattern NCOP already uses when Open-Meteo's day runs
   out and MET Norway takes over. Note the constraint before choosing it:
   `translate.py` records that the assistant chatbot should be the project's
   **only** Groq consumer, and adding a second provider is a change of that
   policy, not a coding decision.
3. **If any production box does have ≥80 GB of VRAM**, revisit §2 immediately:
   gpt-oss-120b under vLLM becomes viable, ends the hosted dependency, and makes
   most of Tier 1 unnecessary.

---

## 8. Rejected, with the measurement that rejected it

| proposal | why not |
|---|---|
| Self-host Qwen3-32B / 30B-A3B | ~18 GB at 4-bit vs 3.6 GiB free; 1–2 tok/s on CPU vs a 45 s turn budget |
| Self-host gpt-oss-120b | ~60–80 GB; no quantization of a 120B fits in 3.6 GiB |
| vLLM / SGLang | Linux + CUDA only; no accelerator on the estate |
| GPU fine-tuning (plan §8, T2–T4) | unchanged — still no GPU |
| Cutting the 21 tools down | unnecessary: §4.1 keeps all 21 **registered** and sends 8 |
