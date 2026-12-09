"""Builds a NeuroRoute pipeline either fully offline (in-memory + mock models) or against real services.

Environment variables (live mode):
  NEUROROUTE_MODE=live              offline (default) | live
  REDIS_URL                          redis://localhost:6379/0
  QDRANT_URL / QDRANT_API_KEY        http://localhost:6333
  DATABASE_URL                       postgresql://neuroroute:neuroroute@localhost:5432/neuroroute
  DATABASE_REPLICA_URL               optional read replica for personal-data lookups
  ANTHROPIC_API_KEY, XAI_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY
  NEUROROUTE_EMBEDDER                hashing (default) | sentence-transformers
  NEUROROUTE_RERANKER                lexical (default) | cross-encoder | none
  NEUROROUTE_MEMORY                  redis (default when the cache is Redis) | memory
  NEUROROUTE_REWRITER                router (default in live: the router model rewrites follow-ups) | rules
  NEUROROUTE_CACHE_VECTOR            1 (default: Redis vector search, falls back to a scan) | 0
  NEUROROUTE_DAILY_BUDGET_USD        0 = no cap
  NEUROROUTE_OFFLINE_KB              sample (default: the short built-in KB) | full (also docs/kb/*.md)
Each live component can be switched off individually: NEUROROUTE_CACHE=memory, NEUROROUTE_VECTOR=memory,
NEUROROUTE_DB=sqlite, NEUROROUTE_LLM=mock.
"""

from __future__ import annotations

import logging
import os
import sqlite3
from dataclasses import replace

from .core.config import Settings
from .core.embeddings import HashingEmbedder, SentenceTransformerEmbedder
from .ops.sample_data import KNOWLEDGE_BASE, create_demo_database
from .ops.seed import load_kb_documents
from .pipeline import NeuroRoute
from .steps.step1_guardrails.decisions import GatewayDecisionClient
from .steps.step2_memory import InMemoryConversationMemory, RedisConversationMemory
from .steps.step4_context.cache import InMemorySemanticCache
from .steps.step4_context.redis_vector_cache import build_redis_cache
from .steps.step4_context.reranker import HybridLexicalReranker, Reranker, build_reranker
from .steps.step4_context.retrieval import InMemoryVectorStore, QdrantRetriever
from .steps.step4_context.sql_tool import SQLTool
from .steps.step5_inference.llm import MockLLM, build_llm, mock_router_responder, mock_verifier_responder
from .steps.step7_logging.logging_store import RequestLogStore

log = logging.getLogger(__name__)

MOCK_STRENGTH = {"M1": 1, "M2": 2, "M3": 4}


def build_mock_llms(settings: Settings):
    tiers = {t: MockLLM(spec, MOCK_STRENGTH[t], latency_ms=40.0 * (i + 1))
             for i, (t, spec) in enumerate(settings.tier_models.items())}
    router = MockLLM(settings.router_model, responder=mock_router_responder(list(settings.categories)))
    verifier = MockLLM(settings.verifier_model, responder=mock_verifier_responder())
    return tiers, router, verifier


def make_reranker(settings: Settings) -> Reranker:
    try:
        return build_reranker(settings.reranker, settings.reranker_model)
    except ImportError:
        log.warning("sentence-transformers is not installed: using the lexical reranker instead")
        return HybridLexicalReranker()


def build_offline(settings: Settings | None = None, load_sample_data: bool = True,
                  full_kb: bool | None = None) -> NeuroRoute:
    """In-memory stores and mock models. ``full_kb`` adds docs/kb/*.md to the built-in sample KB
    (default from NEUROROUTE_OFFLINE_KB; the mock models answer best from the short sample KB)."""
    settings = settings or Settings()
    if full_kb is None:
        full_kb = os.getenv("NEUROROUTE_OFFLINE_KB", "sample") == "full"
    embedder = HashingEmbedder(settings.embedding_dim)
    retriever = InMemoryVectorStore(embedder, settings.chunk_size, settings.chunk_overlap)
    db = create_demo_database() if load_sample_data else sqlite3.connect(":memory:", check_same_thread=False)
    tiers, router, verifier = build_mock_llms(settings)
    pipeline = NeuroRoute(
        settings, embedder=embedder, cache=InMemorySemanticCache(), retriever=retriever,
        sql_tool=SQLTool(db), tier_llms=tiers, log_store=RequestLogStore(db),
        router_llm=router, verifier_llm=verifier, reranker=make_reranker(settings),
        memory=InMemoryConversationMemory(settings.memory_turns, settings.memory_ttl_seconds),
        components={"mode": "offline", "cache": "memory", "vector": "memory", "db": "sqlite", "llm": "mock",
                    "memory": "memory", "followup": "rules", "kb": "full" if full_kb else "sample"},
    )
    if load_sample_data:
        retriever.upsert(load_kb_documents() if full_kb else KNOWLEDGE_BASE)
    return pipeline


def database_url() -> str:
    return os.getenv("DATABASE_URL", "postgresql://neuroroute:neuroroute@localhost:5432/neuroroute")


def postgres_log_store() -> RequestLogStore:
    """request_logs in PostgreSQL (table from sql/schema.sql), on its own connection that reopens if it drops."""
    import psycopg  # optional dependency

    connect = lambda: psycopg.connect(database_url(), autocommit=True)  # noqa: E731
    return RequestLogStore(connect(), paramstyle="format", create_table=False, reconnect=connect)


def build_from_env(settings: Settings | None = None) -> NeuroRoute:
    if os.getenv("NEUROROUTE_MODE", "offline") != "live":
        return build_offline(settings or Settings.from_env())
    settings = settings or Settings.from_env()
    components = {"mode": "live"}

    if os.getenv("NEUROROUTE_EMBEDDER", "hashing") == "sentence-transformers":
        embedder = SentenceTransformerEmbedder(os.getenv("NEUROROUTE_EMBEDDING_MODEL", "intfloat/multilingual-e5-small"))
    else:
        embedder = HashingEmbedder(settings.embedding_dim)

    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    if os.getenv("NEUROROUTE_CACHE") == "memory":
        cache, components["cache"] = InMemorySemanticCache(), "memory"
    else:
        vector_search = os.getenv("NEUROROUTE_CACHE_VECTOR", "1").lower() not in ("0", "false")
        cache, components["cache"] = build_redis_cache(redis_url, len(embedder.embed("dimension probe")),
                                                       vector_search)

    memory_kind = os.getenv("NEUROROUTE_MEMORY", "memory" if components["cache"] == "memory" else "redis")
    if memory_kind == "redis":
        memory = RedisConversationMemory(redis_url, settings.memory_turns, settings.memory_ttl_seconds)
    else:
        memory = InMemoryConversationMemory(settings.memory_turns, settings.memory_ttl_seconds)
    components["memory"] = memory_kind

    if os.getenv("NEUROROUTE_VECTOR") == "memory":
        retriever = InMemoryVectorStore(embedder, settings.chunk_size, settings.chunk_overlap)
        retriever.upsert(load_kb_documents())
        components["vector"] = "memory"
    else:
        retriever = QdrantRetriever(embedder, os.getenv("QDRANT_URL", "http://localhost:6333"),
                                    api_key=os.getenv("QDRANT_API_KEY"),
                                    chunk_size=settings.chunk_size, chunk_overlap=settings.chunk_overlap)
        components["vector"] = "qdrant"

    if os.getenv("NEUROROUTE_DB") == "sqlite":
        db = create_demo_database()
        sql_tool = SQLTool(db)
        components["db"] = "sqlite"
        # The demo users live in sqlite, but the request log (dashboard, budget) can still go to
        # PostgreSQL so it is shared and survives restarts: NEUROROUTE_LOGS=postgres.
        if os.getenv("NEUROROUTE_LOGS") == "postgres":
            log_store, components["logs"] = postgres_log_store(), "postgres"
        else:
            log_store, components["logs"] = RequestLogStore(db), "sqlite"
    else:
        import psycopg  # optional dependency

        primary = psycopg.connect(database_url(), autocommit=True)
        # Personal-data lookups read from the replica when one is configured (spike step 2).
        replica = psycopg.connect(os.environ["DATABASE_REPLICA_URL"], autocommit=True) if os.getenv("DATABASE_REPLICA_URL") else primary
        sql_tool = SQLTool(replica, paramstyle="format")
        log_store = postgres_log_store()
        components["db"] = components["logs"] = "postgres"

    llm_mode = os.getenv("NEUROROUTE_LLM", "real")
    components["llm"] = llm_mode
    if llm_mode == "mock":
        tiers, router, verifier = build_mock_llms(settings)
    elif llm_mode in ("openrouter", "gemini"):
        provider = "openrouter" if llm_mode == "openrouter" else "google"
        router_id = os.getenv("NEUROROUTE_ROUTER_MODEL_ID", settings.tier_models["M1"].model_id)
        verifier_id = os.getenv("NEUROROUTE_VERIFIER_MODEL_ID", settings.tier_models["M1"].model_id)
        tiers = {t: build_llm(replace(spec, provider=provider)) for t, spec in settings.tier_models.items()}
        router = build_llm(replace(settings.router_model, provider=provider, model_id=router_id))
        verifier = build_llm(replace(settings.verifier_model, provider=provider, model_id=verifier_id))
    else:
        tiers = {t: build_llm(spec) for t, spec in settings.tier_models.items()}
        router = build_llm(settings.router_model, effort="low")
        verifier = build_llm(settings.verifier_model, effort="low")

    # Follow-up rewriting: the small router model, or rules only (free).
    rewriter = router if os.getenv("NEUROROUTE_REWRITER", "router") == "router" and llm_mode != "mock" else None
    components["followup"] = "llm" if rewriter else "rules"

    decision_client = None
    if os.getenv("AI_GATEWAY_API_KEY") and os.getenv("NEUROROUTE_DECISION_GATEWAY", "1").lower() not in ("0", "false"):
        decision_client = GatewayDecisionClient(model=os.getenv("NEUROROUTE_DECISION_MODEL", "typesafe-ai/jev"))

    return NeuroRoute(settings, embedder=embedder, cache=cache, retriever=retriever, sql_tool=sql_tool,
                      tier_llms=tiers, log_store=log_store, router_llm=router, verifier_llm=verifier,
                      decision_client=decision_client, reranker=make_reranker(settings), memory=memory,
                      rewriter_llm=rewriter, components=components)
