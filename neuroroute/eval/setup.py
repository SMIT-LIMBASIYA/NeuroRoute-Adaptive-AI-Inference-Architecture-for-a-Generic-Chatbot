"""Build an isolated pipeline for an evaluation run, plus the baselines and the optional judge.

Each run gets its own in-memory cache, vector store, conversation memory and sqlite request log,
so evaluating never touches the serving system. Only the models change:

* ``mock``       - offline extractive models (free, seconds; shows routing, not real quality)
* ``openrouter`` - every model through OpenRouter (needs OPENROUTER_API_KEY; costs real money)
* ``live``       - whatever .env configures (Qdrant, Redis, Postgres, provider APIs)

OpenRouter model ids come from NEUROROUTE_M1/M2/M3_MODEL_ID, NEUROROUTE_ROUTER_MODEL_ID,
NEUROROUTE_JUDGE_MODEL_ID (or --judge-model) - OpenRouter names look like "provider/model".
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace

from ..core.config import ModelSpec, Settings
from ..core.embeddings import HashingEmbedder, SentenceTransformerEmbedder
from ..factory import build_from_env, build_offline, make_reranker
from ..ops.sample_data import KNOWLEDGE_BASE, create_demo_database
from ..ops.seed import load_kb_documents
from ..pipeline import NeuroRoute
from ..steps.step2_memory import InMemoryConversationMemory
from ..steps.step4_context.cache import InMemorySemanticCache
from ..steps.step4_context.retrieval import InMemoryVectorStore
from ..steps.step4_context.sql_tool import SQLTool
from ..steps.step5_inference.llm import OpenRouterLLM
from ..steps.step7_logging.logging_store import RequestLogStore
from .baseline import SimplePipeline
from .judge import LLMJudge

LLM_MODES = ("mock", "openrouter", "live")


@dataclass
class EvalSetup:
    pipeline: NeuroRoute
    llm: str
    kb: str
    known_docs: set[str]
    baselines: list[SimplePipeline] = field(default_factory=list)
    judge: LLMJudge | None = None

    @property
    def models(self) -> dict[str, str]:
        return {t: getattr(getattr(llm, "spec", None), "model_id", t) for t, llm in self.pipeline.tier_llms.items()}


def _openrouter(spec: ModelSpec, model_id: str | None = None) -> OpenRouterLLM:
    return OpenRouterLLM(replace(spec, provider="openrouter", model_id=model_id or spec.model_id))


def _openrouter_pipeline(settings: Settings, full_kb: bool) -> NeuroRoute:
    if not os.getenv("OPENROUTER_API_KEY"):
        raise RuntimeError("OPENROUTER_API_KEY is not set (put it in .env)")
    if os.getenv("NEUROROUTE_EMBEDDER", "hashing") == "sentence-transformers":
        embedder = SentenceTransformerEmbedder(os.getenv("NEUROROUTE_EMBEDDING_MODEL", "intfloat/multilingual-e5-small"))
    else:
        embedder = HashingEmbedder(settings.embedding_dim)
    retriever = InMemoryVectorStore(embedder, settings.chunk_size, settings.chunk_overlap)
    retriever.upsert(load_kb_documents() if full_kb else KNOWLEDGE_BASE)
    db = create_demo_database()
    m1_id = settings.tier_models["M1"].model_id
    tiers = {t: _openrouter(spec) for t, spec in settings.tier_models.items()}
    router = _openrouter(settings.router_model, os.getenv("NEUROROUTE_ROUTER_MODEL_ID", m1_id))
    verifier = _openrouter(settings.verifier_model, os.getenv("NEUROROUTE_VERIFIER_MODEL_ID", m1_id))
    return NeuroRoute(
        settings, embedder=embedder, cache=InMemorySemanticCache(), retriever=retriever, sql_tool=SQLTool(db),
        tier_llms=tiers, log_store=RequestLogStore(db), router_llm=router, verifier_llm=verifier,
        reranker=make_reranker(settings), rewriter_llm=router,
        memory=InMemoryConversationMemory(settings.memory_turns, settings.memory_ttl_seconds),
        components={"mode": "eval", "cache": "memory", "vector": "memory", "db": "sqlite", "llm": "openrouter",
                    "memory": "memory", "followup": "llm", "kb": "full" if full_kb else "sample"},
    )


def build_eval_setup(llm: str = "mock", kb: str = "full", judge_model: str | None = None,
                     baseline_tiers: tuple[str, ...] = ("M1", "M3"), settings: Settings | None = None) -> EvalSetup:
    if llm not in LLM_MODES:
        raise ValueError(f"llm must be one of {LLM_MODES}")
    settings = settings or Settings.from_env()
    settings.rate_limit_per_minute = 1_000_000  # the evaluation is not testing the rate limiter
    full_kb = kb == "full"
    if llm == "mock":
        pipeline = build_offline(settings, full_kb=full_kb)
    elif llm == "openrouter":
        pipeline = _openrouter_pipeline(settings, full_kb)
    else:
        pipeline = build_from_env(settings)
        full_kb = True
    known = {d.id for d in (load_kb_documents() if full_kb else KNOWLEDGE_BASE)}

    baselines = [SimplePipeline(pipeline.retriever, pipeline.tier_llms[t], settings.retrieval_top_k,
                                name=f"simple · {t} ({settings.tier_models[t].name})")
                 for t in baseline_tiers if t in pipeline.tier_llms]

    judge = None
    judge_model = judge_model or (os.getenv("NEUROROUTE_JUDGE_MODEL_ID") if llm != "mock" else None)
    if judge_model:
        if not os.getenv("OPENROUTER_API_KEY"):
            raise RuntimeError("The LLM judge runs on OpenRouter: set OPENROUTER_API_KEY")
        judge = LLMJudge(OpenRouterLLM(ModelSpec("Judge", "openrouter", judge_model, 0.0, 0.0, 0.0)))
    return EvalSetup(pipeline, llm, "full" if full_kb else "sample", known, baselines, judge)
