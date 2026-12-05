# NeuroRoute architecture

How one chat message moves through the system, where each piece of code lives, and how it is
measured. [DESIGN.md](DESIGN.md) explains *why* (costs, models, risks); this file explains *how*.

## 1. Request flow

Boxes side by side inside a dashed group run **at the same time** (`settings.parallel_steps`,
a shared thread pool in `pipeline.py`). Every box is timed by `core/trace.py`; the timeline comes
back with the answer and is stored in `request_logs.trace_json`. `POST /chat/stream` also sends each
step as it starts and ends, so the Chat tab draws this flow live, with the time of every box.

```mermaid
flowchart TD
    Q([User message + session id]) --> P1

    subgraph P1 ["① in parallel"]
        direction LR
        IG["Input guardrail<br/>rate limit · injection · secrets · unsafe topics"]
        MEM["Load memory<br/>last 6 turns of user + session"]
    end

    P1 -->|blocked| BLK([Refusal])
    P1 -->|greeting| GR([Canned greeting, no model])
    P1 --> FU["② Follow-up rewrite<br/>'and for members?' → standalone question<br/>rules, or the small router model"]
    FU --> P3

    subgraph P3 ["③ in parallel"]
        direction LR
        JEV["JEV routing<br/>personal / public / mixed<br/>complexity · risk · category"]
        EMB["Embed question → semantic cache<br/>Redis vector KNN (HNSW)"]
    end

    subgraph AG ["④ agentic, in parallel"]
        direction LR
        AGS["SQL tool"]
        AGR["Qdrant retrieval"]
    end

    P3 -->|personal and not logged in| LOGIN([Please log in])
    P3 -->|personal| SQL["SQL tool<br/>user-scoped templates"]
    P3 -->|mixed| AG
    P3 -->|public| CACHE{"cache similarity"}

    SQL -->|template answer| DONE
    SQL --> TIER
    CACHE -->|"≥ 0.92 + output check"| DONE
    CACHE -->|"0.80–0.92: hint"| RAG
    CACHE -->|"< 0.80"| RAG

    RAG["④ Qdrant top-20 candidates<br/>category + visibility filter"] --> RR["Reranker → top-5<br/>BM25+vector or cross-encoder"]
    AG --> RR
    RR --> TIER["⑤ Tier selection<br/>M1 / M2 / M3 by complexity, category, risk<br/>daily budget may cap the top tier"]
    TIER --> LLM["Model call<br/>cached static prompt → HISTORY → CONTEXT → QUESTION"]
    LLM --> P6

    subgraph P6 ["⑥ checks (parallel when the verifier runs)"]
        direction LR
        CONF["Confidence<br/>retrieval · groundedness · coverage<br/>+ verifier for risky"]
        OG["Output guardrail<br/>grounded · no PII leak · safe"]
    end

    P6 -->|"low confidence / failed check<br/>(max 2 escalations)"| TIER
    P6 -->|accepted| CW["⑦ Cache write<br/>public + confident + no personal data"]
    P6 -->|escalations used up| FB([Safe fallback])
    CW --> DONE([Answer + trace + checks])
    DONE --> SAVE["Save turn to memory · request_logs row · budget spend"]
```

### What runs in parallel and why

| Together | Why they are independent | What it saves |
|---|---|---|
| Input guardrail ∥ memory load | Memory is read by key; the guardrail only needs the text | One Redis round trip |
| JEV routing ∥ embed + cache lookup | The cache lookup needs only the question; its result is used only if the route is public | Embedding + Redis KNN hide behind the router-model call |
| SQL tool ∥ Qdrant retrieval (agentic route) | Retrieval for the question does not need the user's rows | One database round trip |
| Verifier ∥ output guardrail (risky questions) | Both judge the same answer | One model call |

Python threads help here because these steps wait on the network (Redis, Qdrant, Postgres, model
APIs). With the offline mocks everything is CPU work, so the timeline shows them back to back.

## 2. Components

```mermaid
flowchart LR
    UI["Browser UI<br/>neuroroute/frontend"] -->|HTTP| API["FastAPI<br/>neuroroute/api"]
    API --> PIPE["NeuroRoute pipeline<br/>neuroroute/pipeline.py"]
    API --> EVAL["Evaluation runner<br/>neuroroute/eval"]
    PIPE --> REDIS[("Redis 8<br/>semantic cache (vector index)<br/>conversation memory")]
    PIPE --> QDRANT[("Qdrant<br/>knowledge base")]
    PIPE --> PG[("PostgreSQL<br/>user records · request_logs")]
    PIPE --> MODELS["Models<br/>M1 Haiku · M2/M3 Grok or Gemini<br/>or OpenRouter"]
    EVAL -->|"own isolated pipeline"| MODELS
    EVAL --> JUDGE["LLM judge (OpenRouter)"]
```

## 3. Folder structure

```
neuroroute/
├── core/                      shared building blocks
│   ├── config.py              models, prices, tiers, thresholds, categories, Settings.from_env
│   ├── schemas.py             ChatRequest / ChatResponse / Chunk / Decision ...
│   ├── embeddings.py          hashing (offline) and sentence-transformers embedders
│   ├── text.py                tokenizing, stemming, overlap
│   └── trace.py               per-step timer (+ live step events) used for the UI flow, timeline and trace_json
├── steps/                     one folder per pipeline step, in order
│   ├── step1_guardrails/      input + output guardrails, AI Gateway decision client
│   ├── step2_memory/          memory.py (per-session turns) · followup.py (standalone rewrite)
│   ├── step3_routing/         jev.py (rules first, small model when unsure)
│   ├── step4_context/         cache.py · redis_vector_cache.py · retrieval.py · reranker.py
│   │                          search.py (retrieve → rerank) · sql_tool.py · agentic.py
│   ├── step5_inference/       tiers.py (selection + escalation + budget ceiling) · llm.py · prompts.py
│   ├── step6_verification/    confidence.py (score + verifier)
│   └── step7_logging/         logging_store.py (request_logs + dashboard aggregates)
├── ops/                       running it in production
│   ├── budget.py              daily budget cap → tier ceiling
│   ├── cost.py                DESIGN.md section 6 cost formulas
│   ├── spike.py · tuning.py   rate limiter, FAQ pre-load · adaptive tuner
│   └── seed.py · sample_data.py   load docs/kb into Qdrant · demo data
├── eval/                      golden-set evaluation (DESIGN.md section 8)
│   ├── datasets/golden_set.json   35 questions: public, multi-part, risky, follow-up, personal, mixed, unknown, blocked
│   ├── dataset.py · metrics.py · judge.py · baseline.py · setup.py · runner.py · store.py
│   └── __main__.py            python -m neuroroute.eval
├── api/                       HTTP layer
│   ├── app.py · deps.py · schemas.py
│   └── routes/                chat.py · dashboard.py · evaluation.py · admin.py
├── frontend/                  index.html · css/app.css · js/{main,api,format,charts,flow,trace,chat,dashboard,eval}.js
├── pipeline.py                the flow in section 1
└── factory.py                 builds the pipeline (offline or from .env)
sql/schema.sql, sql/migrations/   PostgreSQL tables (+ 002: trace / memory / budget columns)
docs/kb/                       knowledge-base documents seeded into Qdrant
tests/                         one test file per area
```

## 4. The added features

| Feature | Where | How it works |
|---|---|---|
| Conversation memory | `steps/step2_memory/memory.py` | Last `NEUROROUTE_MEMORY_TURNS` (6) turns per `user id + session id`, 30 min idle TTL. In-memory, or Redis lists when several API servers share sessions. Never enters the shared cache. |
| Follow-up rewrite | `steps/step2_memory/followup.py` | Detects follow-ups ("and…", "what about…", short fragments, "it/that"). Rewrites them with the router model in live mode, or appends the previous topic words with rules. Only follow-ups get a `HISTORY` block (after the cached prompt prefix), so ordinary questions cost no extra tokens. A follow-up of a personal conversation is never written to the cache. |
| Reranker | `steps/step4_context/reranker.py`, `search.py` | Qdrant returns 20 candidates; the reranker keeps the best 5. `lexical` (default) = BM25 over the candidates blended 60/40 with vector similarity; `cross-encoder` = `BAAI/bge-reranker-v2-m3` (multilingual, self-hosted). |
| Parallel steps | `pipeline.py` | See the table in section 1. `NEUROROUTE_PARALLEL=0` turns it off. |
| Redis vector cache | `steps/step4_context/redis_vector_cache.py` | HNSW index (`FT.CREATE … VECTOR HNSW … COSINE`) and `FT.SEARCH … KNN 1`. Entries are hashes with a native TTL; category invalidation is a TAG query. Falls back to the scan cache on Redis without the query engine. |
| Daily budget cap | `ops/budget.py`, `steps/step5_inference/tiers.py` | Spend is tracked per UTC day (reloaded from `request_logs` on restart). ≥ 80% of `NEUROROUTE_DAILY_BUDGET_USD` → highest tier M2; ≥ 100% → M1. Risky questions keep M2. |
| Dashboard | `steps/step7_logging/logging_store.py` (`dashboard()`), `api/routes/dashboard.py` | Cost per day, request mix (cache / SQL template / M1 / M2 / M3 / blocked), escalation rate, cache hit rate, reasoning tokens per call, model calls per request, p50/p95 latency, average time per step. |
| Live step flow + checks in the UI | `core/trace.py`, `api/routes/chat.py` (`/chat/stream`), `frontend/js/flow.js`, `trace.js` | While a question runs, each step appears as a box with its time, status, decision and cost; steps started together (`Tracer.parallel`) share an "in parallel" stage. Every answer also shows the guardrail, routing, cache, confidence, output-check, cache-write and budget results and a timeline of when each step ran. |
| Golden-set evaluation | `neuroroute/eval/` | See section 5. |

## 5. Evaluation

```bash
python -m neuroroute.eval                                            # offline mock models: free, seconds
python -m neuroroute.eval --llm openrouter --judge-model <openrouter model id>
python -m neuroroute.eval --llm openrouter --limit 10 --no-baselines   # quick, cheaper check
```

or the **Evaluation** tab in the UI. Each run builds an isolated pipeline (own cache, memory and
log), so it never touches the serving system. Results go to `eval_results/*.json`.

| Metric | Meaning |
|---|---|
| recall@k | share of a question's relevant documents found in the top-k chunks |
| precision@k | share of the top-k chunks that come from a relevant document (with one relevant document and k = 5, the best possible is 0.20) |
| MRR, hit@k | 1 / rank of the first relevant chunk; any relevant chunk in the top-k |
| vector only vs reranked | the same metrics before and after the reranker, so its effect is visible |
| context relevance | is the retrieved context about the question (RAG triad) |
| groundedness | is the answer supported by the context (RAG triad) |
| answer relevance | does the answer address every part of the question (RAG triad) |
| correctness / pass | share of required facts present / all present; unknown questions must fall back, blocked ones must be blocked |
| route accuracy | the route taken is one of the expected routes |
| latency, cost | p50 / p95 per question, cost per 1,000 requests, model calls per request, average time per step |

The RAG triad uses the LLM judge (`--judge-model`, any OpenRouter model) when set, otherwise a
word-overlap estimate. Baselines are the simple system from DESIGN.md (top-K + one fixed model) with
the M1 and M3 models, answering the same questions without memory, routing or guardrails.

OpenRouter model ids come from `NEUROROUTE_M1_MODEL_ID`, `NEUROROUTE_M2_MODEL_ID`,
`NEUROROUTE_M3_MODEL_ID` and `NEUROROUTE_ROUTER_MODEL_ID` (OpenRouter ids look like `provider/model`).
