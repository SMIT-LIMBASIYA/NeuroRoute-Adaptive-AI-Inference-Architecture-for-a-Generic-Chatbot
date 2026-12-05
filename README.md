# NeuroRoute: Adaptive AI Inference Architecture for a Generic Chatbot

An adaptive question-answering chatbot for any organization with a knowledge base and user accounts (about 10K–15K regular users plus staff and public enquirers). Instead of sending every question to one fixed model, NeuroRoute decides per request whether to answer from cache or SQL, whether retrieval is needed, which model tier to use, and when to escalate or stop. Every step is logged, so cost, latency, and confidence can be compared against a simple fixed pipeline.

---

## 1. Summary

| System | Monthly LLM cost* | Notes |
|---|---|---|
| Simple system, Grok 4.7 | $8,524 | Strong model for everything |
| Simple system, Grok 4.3 | $4,284 | Mid model for everything |
| Simple system, Haiku 5.5 | $511 | Cheapest, weakest on hard questions |
| **NeuroRoute Case 1** (Haiku 5.5 / Grok 4.3 / Grok 4.7) | **$2,680** (about $2,760 with router and verifier) | Chosen design |
| NeuroRoute Case 2 (Haiku 5.5 / Gemini 3.8 Flash / Grok 4.7) | $3,710 (about $3,790) | Fallback |

\*2.95M requests a month, 90% cache hit rate (assumption). Hosting is extra: about $200–$1,450 a month (estimate).

Case 1 is about **68% cheaper** than the simple system on Grok 4.7, and about 5× the cost of the simple system on Haiku, which buys stronger models where needed. Confirm this on your own evaluation set (section 8).

---

## 2. Assumptions

- **Traffic:** 24 days a month at 50K requests a day, plus 7 days at 250K a day = **2,950,000 requests a month**.
- **One request:** 1,536 input tokens (1,024 static and cacheable, 512 retrieved chunks plus question) and 200 output tokens.
- **Routing mix:** 10% answered by Redis or SQL with no LLM call, 50% M1, 30% M2, 10% M3.
- **Overhead:** +12% for retries and escalations. **Cache hit rate** on the static prefix: 90%. All three are assumptions; replace them with logged data.
- Users are legitimate and authorized; embedded documents hold little to medium private information.

---

## 3. Build path

**Simple system:** `user query → embed → Qdrant top-K → one fixed LLM → response`. Easy to build, but the same model answers everything. Cheap model = low accuracy on hard questions. Strong model = big-model prices on easy ones.

**NeuroRoute:** adds a decision engine, cache, SQL path, model tiers, confidence check, escalation, guardrails, and logging (next section).

---

## 4. Functionality

Each part in one or two lines:

| Part | What it does |
|---|---|
| **Input guardrail** | Checks login, prompt injection, personal data, and scope before anything costly runs. Blocked requests get a fixed reply. |
| **JEV decision engine** | Decides the route: personal or public, simple or complex, risky or not. Uses cheap rules first and a small LLM only when unsure. |
| **Redis semantic cache** | Returns a stored answer when a similar public question was answered before. High similarity (above T2): reply directly. Medium (T1 to T2): use as a hint and still retrieve. Low (below T1): ignore. |
| **SQL tool (PostgreSQL)** | Answers personal or record questions with parameterized queries. These answers are never stored in the shared cache. |
| **RAG (Qdrant)** | Finds the top-K matching chunks from the knowledge base, filtered by category and visibility. |
| **Agentic flow** | For mixed questions, runs several steps combining SQL and retrieval. |
| **Tier selector** | Picks M1 (easy), M2 (medium), or M3 (hard) based on complexity, risk, and budget. |
| **Confidence check** | Scores the answer from retrieval similarity, how well the answer matches the chunks, and a verifier check for risky queries. |
| **Escalation** | If confidence is low, moves to the next tier (max 2 times), then falls back to "contact support". Retrying the same model is avoided. |
| **Output guardrail** | Checks the answer is grounded, safe, and leaks no private data. |
| **Cache write** | Stores an answer only if it is public, confident, and passed all checks. Each category has its own expiry (TTL); admin updates clear related entries. |
| **Logging** | Saves route, tokens, cost, latency, confidence, cache hit, and feedback for every request in `request_logs`. |
| **Adaptive tuning** | Learns from the logs and adjusts thresholds (for example, send a category straight to M2 if M1 keeps failing), later with a small classifier. |
| **Request categories** | Topics such as policies, events, or onboarding are configuration rows (TTL, default tier), not separate systems. |

### Handling known traffic spikes (events)

We do not run a very large system, so we prepare for spikes we can predict instead of over-provisioning:

1. **Pre-load the cache.** Before a known event, add general event-related answers (schedules, rules, FAQs) to Redis so most spike traffic never reaches an LLM.
2. **Database read replicas.** Add PostgreSQL replicas before the event so personal-data lookups do not slow down.
3. **Server scaling.** Scale app servers up before the event and back down after (autoscaling or a scheduled increase).
4. **Load shedding.** If load still rises, raise the cache similarity thresholds, favor cheaper tiers, and rate-limit per user.

### Flow

```mermaid
flowchart TD
    U["User request"] --> IG{"Input guardrail"}
    IG -- blocked --> DET["Fixed refusal"]
    IG -- passed --> JEV["JEV decision engine"]
    JEV -- personal --> SQL["SQL tool"]
    JEV -- public --> RC{"Redis cache"}
    JEV -- complex --> AG["Agentic flow"]
    RC -- "above T2" --> OUTG
    RC -- "T1 to T2 or below T1" --> RAG["Qdrant top-K"]
    RAG --> SEL
    SQL --> SEL
    AG --> SEL
    SEL["Tier selector"] --> M1["M1 Haiku 5.5"]
    SEL --> M2["M2 Grok 4.3"]
    SEL --> M3["M3 Grok 4.7"]
    M1 --> CONF
    M2 --> CONF
    M3 --> CONF
    CONF{"Confidence"} -- high --> OUTG
    CONF -- "low, max 2 escalations" --> SEL
    CONF -- "still low" --> FB["Safe fallback"]
    OUTG{"Output guardrail"} -- passed --> CW["Cache write if public"]
    OUTG -- failed --> SEL
    CW --> R["Response plus log"]
    FB --> R
    DET --> R
```

### Components

| Component | Technology |
|---|---|
| Cache | Redis |
| Decision engine | JEV (rules first, small Haiku call for ambiguous cases) |
| Vector DB | Qdrant |
| Main DB | PostgreSQL (plus read replicas) and the `request_logs` table |
| Models | M1 Haiku 5.5, M2 Grok 4.3, M3 Grok 4.7; Haiku 5.5 also as verifier |
| Embeddings and reranker | Self-hosted open multilingual model, no per-call fee |

> JEV was not defined when this was drafted. It is treated as the routing engine; edit to match your implementation.

---

## 5. Model prices (USD per 1M tokens)

| Vendor | Tier | Model | Input | Cache read | Output |
|---|---|---|---|---|---|
| Claude | Small | Haiku 5.5 | $0.10 | $0.01 | $0.50 |
| Claude | Medium | Sonnet 5.5 | $2.00 | $0.10 | $10 |
| Claude | Large | Opus 5.5 | $4.00 | $0.20 | $20 |
| OpenAI | Small | GPT-6 Luna | $0.20 | $0.02 | $1.00 |
| OpenAI | Medium | GPT-6.1 Terra | $2.00 | $0.10 | $10 |
| OpenAI | Large | GPT-6.1 Sol | $4.00 | $0.20 | $20 |
| Grok | Small | Grok 4.1 Fast | $0.20 | $0.05 | $0.50 |
| Grok | Medium | Grok 4.3 | $1.25 | $0.20 | $2.50 |
| Grok | Large | Grok 4.7 | $2.00 | $0.50 | $6.00 |
| Gemini | Small | 3.5 Flash-Lite | $0.30 | $0.03 | $2.50 |
| Gemini | Medium | 3.8 Flash (2027 price) | $1.50 | $0.075 | $7.50 |
| Gemini | Large | 3.1 Pro Preview | $2.00 | $0.20 | $12 |

Notes: Gemini 3.8 Flash costs half this until 31 Dec 2026. Gemini 3.1 Pro is a preview model. OpenAI price listings conflict, so confirm in your dashboard.

### Prompt caching

| | Haiku 5.5 | Grok 4.3 / 4.7 | Gemini | OpenAI |
|---|---|---|---|---|
| Enable | `cache_control` | Automatic; set `x-grok-conv-id` | Implicit, automatic | Automatic |
| Minimum prefix | 512 tokens | None documented (128-token blocks) | About 1,024–2,048 (unconfirmed for 3.8 Flash) | 1,024 tokens |
| Write cost | 1.25× input | None | None (implicit) | None |
| Cached read rate | 10% of input | 16% (4.3) / 25% (4.7) | 5–10% | 5–10% |

Keep the static prefix identical and first; put user names, timestamps, and retrieved chunks after it. Log cached tokens on every call and track hit rate per tier.

---

## 6. Costs

### Simple system (one model for all 2.95M requests, 90% cache hit)

| Model | Per request | Monthly |
|---|---|---|
| Haiku 5.5 | $0.00017 | $511 |
| Grok 4.1 Fast | $0.00027 | $793 |
| GPT-6 Luna | $0.00034 | $1,007 |
| Gemini 3.5 Flash-Lite | $0.00071 | $2,100 |
| Grok 4.3 | $0.00145 | $4,284 |
| Gemini 3.8 Flash | $0.00249 | $7,348 |
| Grok 4.7 | $0.00289 | $8,524 |
| GPT-6.1 Terra | $0.00332 | $9,797 |
| Sonnet 5.5 | $0.00337 | $9,948 |
| Gemini 3.1 Pro | $0.00381 | $11,249 |
| GPT-6.1 Sol | $0.00664 | $19,594 |
| Opus 5.5 | $0.00674 | $19,896 |

### Why NeuroRoute and these models

- **Cheap model only:** about $511 a month, but weaker on hard, ambiguous, and high-risk questions.
- **Strong model only:** $8,524 (Grok 4.7) to $19,896 (Opus 5.5), mostly wasted on easy questions.
- **Routing:** easy traffic stays on a small model or skips the LLM; only about 10% reaches the large model.

| NeuroRoute Case 1 (about $2,760) vs | Result |
|---|---|
| Simple system, Grok 4.7 | about 68% cheaper |
| Simple system, Grok 4.3 | about 36% cheaper |
| Simple system, Opus 5.5 | about 86% cheaper |
| Simple system, Haiku 5.5 | about 5.4× more expensive |

If Haiku + RAG meets your accuracy target, the simple system wins on cost.

| Tier | Model | Reason |
|---|---|---|
| M1 (50%) | Haiku 5.5 | Low output price ($0.50), 512-token cache minimum |
| M2 (30%) | Grok 4.3 | Cheapest medium model shortlisted |
| M3 (10%) | Grok 4.7 | $6 output against $20 for Opus 5.5 |

Quality was not benchmarked; these picks are cost-led. **Case 2** swaps M2 to Gemini 3.8 Flash (about $1,030 a month more, but thinking effort is controllable). Switch if Grok 4.3's hidden reasoning averages above about 415 tokens per call.

### NeuroRoute monthly cost

| | 50K/day | 250K/day | Monthly |
|---|---|---|---|
| **Case 1** | $45 | $227 | **$2,680** |
| Case 2 | $63 | $314 | $3,710 |

Per request: M1 $0.00017, M2 $0.00145, M3 $0.00289. Blended across all requests (including the 10% with no LLM call and +12% overhead): **$0.91 per 1,000 requests**. Case 1 by model: Haiku about $290, Grok 4.3 about $1,440, Grok 4.7 about $960.

**Router and verifier (added from the architecture):**

| Item | Assumption | Monthly |
|---|---|---|
| JEV small-model fallback | 20% of requests, one Haiku call | about $41 |
| Verifier | 15% of requests, one Haiku call | about $40 |
| Guardrails, embeddings, reranker | Rule-based or self-hosted | $0 |
| **Total** | | **about $82** |

**Hosting (estimates):** Redis $20–$80, Qdrant $50–$600, PostgreSQL with replicas $30–$250, app servers $100–$500, extras $0–$200. Total about **$200–$1,450 a month**, so Case 1 all-in is about **$3,000–$4,200 a month**.

### Cache hit rate sensitivity (monthly LLM cost)

| Hit rate | Case 1 | Case 2 |
|---|---|---|
| 100% | $2,500 | $3,500 |
| **90%** | **$2,680** | **$3,710** |
| 70% | $3,030 | $4,140 |
| 50% | $3,390 | $4,570 |
| 0% | $4,230 | $5,600 |

Only 1,024 of 1,536 input tokens can be cached. Haiku should reach 90% under steady traffic; Grok caching is best-effort, so plan for 50–80% until measured (Case 1 about $3,000–$3,400).

**Cost formula:** `per request = (1024 × hit × cache_rate + 1024 × (1 − hit) × input_rate + 512 × input_rate + 200 × output_rate) / 1M`. `Monthly = (0.5 × M1 + 0.3 × M2 + 0.1 × M3) × 1.12 × 2,950,000`.

---

## 7. Risks

- **Quality is unverified:** only prices are known. Test accuracy before finalizing.
- **Routing mix is assumed** and drives most of the cost.
- **Hidden reasoning tokens:** Grok 4.3 reasons automatically and bills it as output; every extra 500 tokens per call adds about $2,230 a month. Measure `reasoning_tokens` early.
- **Cache behavior:** Grok and Gemini caching is best-effort.
- **Price changes:** Gemini 3.8 Flash doubles on 1 Jan 2027; prices change often, so recheck before committing.
- **Privacy:** personal answers use parameterized SQL, give the LLM only the fields it needs, and never enter the shared cache.

---

## 8. Evaluation plan

Build about 200 test queries (easy, moderate, high-risk, personal-data, mixed-language). Run them through the simple system (Grok 4.7), the simple system (Haiku 5.5), and NeuroRoute. Compare average and p95 latency, cost per 1,000 requests, accuracy (human or LLM judge), escalation rate, cache hit rate, and reasoning tokens per call. Target: accuracy close to the strong model at a fraction of the cost. For a demo, show an easy, a medium, and a hard query taking different paths.

---

## 9. Sources

- Claude: https://platform.claude.com/docs/en/about-claude/pricing and https://platform.claude.com/docs/en/build-with-claude/prompt-caching
- xAI: https://docs.x.ai/docs/pricing and https://docs.x.ai/developers/advanced-api-usage/prompt-caching
- Gemini: https://ai.google.dev/gemini-api/docs/pricing
- OpenAI: https://developers.openai.com/api/docs/pricing
- Redis and Qdrant cost references: https://www.activepieces.com/blog/redis-cloud-pricing-plans-compared-2026-guide and https://www.costbench.com/software/vector-databases/qdrant/hidden-costs/

---

## 10. Running the code

The `neuroroute/` package implements the flow in section 4. The core, the offline demo and the evaluation use only the Python standard library; real services are optional extras. **[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)** has the request-flow diagram (which steps run in parallel), the component diagram and the folder structure.

```bash
python -m neuroroute                     # offline demo: easy, medium, hard, personal, mixed and blocked queries
python -m unittest discover -s tests     # offline tests (also run under pytest)
python -m neuroroute.eval                # golden-set evaluation with mock models (free, seconds)
python -m neuroroute.eval --llm openrouter --judge-model <openrouter model id>   # real models + LLM judge
pip install ".[api]" && uvicorn neuroroute.api:app --reload    # API + web UI on http://localhost:8000, offline mode by default
cp .env.example .env && docker compose up -d                    # Redis 8 + Qdrant + PostgreSQL + API, live models
```

### Run the web UI (frontend + backend)

The FastAPI backend also serves the frontend (`neuroroute/frontend/`), so one command starts both and the page is already connected to the API: same address, no separate frontend server, no CORS setup. On Windows (PowerShell), from the project folder:

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -e ".[api]"
.venv\Scripts\python -m uvicorn neuroroute.api:app --reload --port 8000
```

Open **http://localhost:8000**. This is offline mode: mock models and in-memory stores, no keys needed. (macOS / Linux: use `.venv/bin/python` instead of `.venv\Scripts\python`.)

Ask a question (or click one under *Try these*) and the Chat tab draws the request as a flow while it runs:

- Each backend step is a box with its time, status (✓ passed, ● cache hit, – skipped, ! warning, ✕ failed/blocked), what it decided (route, cache similarity, candidates kept by the reranker, tokens, confidence vs threshold) and its cost. Hover a box for every detail.
- Boxes appear as the steps start, running ones count up, and steps the pipeline runs in parallel share a dashed "in parallel" stage (input guardrail ∥ memory, routing ∥ embed → cache, SQL ∥ retrieval, confidence + verifier ∥ output guardrail).
- The header gives the step count, total time and the slowest step. Offline answers take a few milliseconds, so the flow replays stage by stage; **▶ Replay** plays it again.
- Below the flow: the check chips (guardrails, memory, routing, cache, confidence, cache write, budget) and a collapsible timeline with the model attempts and the reranked chunks.

The page reads `POST /chat/stream`, which sends one JSON line per step as it starts and ends, then the full answer (the same body as `POST /chat`).

**Real models through OpenRouter, without Docker:** stop the server, copy `.env.example` to `.env`, and set these in `.env`:

```
NEUROROUTE_MODE=live
NEUROROUTE_LLM=openrouter
OPENROUTER_API_KEY=<your key>
NEUROROUTE_M1_MODEL_ID=<OpenRouter id, provider/model>
NEUROROUTE_M2_MODEL_ID=<OpenRouter id>
NEUROROUTE_M3_MODEL_ID=<OpenRouter id>
NEUROROUTE_CACHE=memory
NEUROROUTE_VECTOR=memory
NEUROROUTE_DB=sqlite
```

Then start it with `.venv\Scripts\python -m uvicorn neuroroute.api:app --port 8000 --env-file .env`. The model steps now take real time, so you can watch each box run live. With `docker compose up -d` (Redis, Qdrant, PostgreSQL) leave out the three `=memory` / `=sqlite` lines.

The web UI has four tabs: **Chat** (the live step flow above, the checks each answer passed, the model attempts and the reranked chunks), **Dashboard** (cost per day, request mix, escalation and cache-hit rates, reasoning tokens per call, budget), **Evaluation** (run the golden set and compare against the simple system) and **How it works**.

| README part | Code |
|---|---|
| Core config, schemas, text, embeddings, step timer | `neuroroute/core/` |
| Step 1 — Input / output guardrail | `neuroroute/steps/step1_guardrails/guardrails.py` |
| Step 2 — Conversation memory and follow-up rewrite | `neuroroute/steps/step2_memory/` |
| Step 3 — JEV decision engine (rules first, Haiku when unsure) | `neuroroute/steps/step3_routing/jev.py` |
| Step 4a — Redis semantic cache (vector index, T1 / T2, per-category TTL, invalidation) | `neuroroute/steps/step4_context/redis_vector_cache.py`, `cache.py` |
| Step 4b — SQL tool (parameterized, user-scoped templates; no-LLM answers) | `neuroroute/steps/step4_context/sql_tool.py` |
| Step 4c — RAG (Qdrant top-20, category and visibility filters) → reranker → top-5 | `neuroroute/steps/step4_context/retrieval.py`, `reranker.py`, `search.py` |
| Step 4d — Agentic flow (SQL ∥ retrieval) | `neuroroute/steps/step4_context/agentic.py` |
| Step 5a — Tier selector, escalation, budget ceiling | `neuroroute/steps/step5_inference/tiers.py` |
| Step 5b — Model clients (Haiku 5.5, Grok 4.3 / 4.7, Gemini 3.8 Flash, OpenRouter, offline mocks) | `neuroroute/steps/step5_inference/llm.py` |
| Step 5c — Cache-friendly prompt layout (static prefix → history → context → question) | `neuroroute/steps/step5_inference/prompts.py` |
| Step 6 — Confidence check and verifier | `neuroroute/steps/step6_verification/confidence.py` |
| Step 7 — `request_logs` and dashboard aggregates | `neuroroute/steps/step7_logging/logging_store.py`, `sql/schema.sql`, `sql/migrations/` |
| Orchestration (the flowchart, parallel steps) | `neuroroute/pipeline.py` |
| Daily budget cap | `neuroroute/ops/budget.py` |
| Adaptive tuning | `neuroroute/ops/tuning.py` |
| Spike handling (cache pre-load, load shedding, rate limits) | `neuroroute/ops/spike.py`, `NeuroRoute.preload_cache` |
| Cost formula (section 6) | `neuroroute/ops/cost.py` (reproduces every figure in section 6) |
| Evaluation plan (section 8): golden set, recall / precision, RAG triad, latency, cost, baselines | `neuroroute/eval/` |
| HTTP API | `neuroroute/api/` (`app.py`, `routes/`) |
| Web UI | `neuroroute/frontend/` |

API endpoints:
- Chat: `POST /chat` (`session_id` keeps the conversation memory), `POST /chat/stream` (same answer, with each step streamed as newline-delimited JSON), `POST /feedback`, `GET` / `DELETE /chat/sessions/{id}`.
- Info: `GET /health`, `GET /config`.
- Admin (`X-Admin-Token` header): `GET /dashboard?days=14`, `GET /stats`, `POST /admin/documents`, `POST /admin/cache/preload`, `POST /admin/cache/invalidate/{category}`, `POST /admin/load-shedding/{true|false}`, `POST /admin/tune`, `POST /admin/budget`.
- Evaluation (admin): `GET /eval/datasets`, `GET /eval/runs`, `GET /eval/runs/{id}`, `POST /eval/run`, `GET /eval/status`.

The `X-User-Id` header stands in for real authentication: set it in your gateway after verifying the login, never from the client. **Requests without it are treated as the logged-in demo user `NEUROROUTE_DEFAULT_USER_ID` (default `u1`)**, so anyone who can reach the API can read that user's records. Before exposing it, put a real login in front of it, or set `NEUROROUTE_DEFAULT_USER_ID=` (empty) so requests without the header are anonymous.

Notes:
- Offline mode uses a hashing embedder and extractive mock models, so its confidence scores and answers show the routing, not real quality. Run section 8 with real models (`--llm openrouter`) before trusting the thresholds.
- Load shedding here *lowers* the cache thresholds by `load_shedding_cache_delta`, so more spike traffic is answered from cache. Section 4 says "raise"; change the sign in `Settings.effective_cache_thresholds` if that was intended.
