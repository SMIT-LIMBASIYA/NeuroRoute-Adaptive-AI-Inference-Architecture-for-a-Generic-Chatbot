"""Builds a NeuroRoute pipeline either fully offline (in-memory + mock models) or against real services.

Environment variables (live mode):
  NEUROROUTE_MODE=live              offline (default) | live
  REDIS_URL                          redis://localhost:6379/0
  QDRANT_URL / QDRANT_API_KEY        http://localhost:6333
  DATABASE_URL                       postgresql://neuroroute:neuroroute@localhost:5432/neuroroute
  DATABASE_REPLICA_URL               optional read replica for personal-data lookups
  ANTHROPIC_API_KEY, XAI_API_KEY, GEMINI_API_KEY
  NEUROROUTE_EMBEDDER                hashing (default) | sentence-transformers
Each live component can be switched off individually: NEUROROUTE_CACHE=memory, NEUROROUTE_VECTOR=memory,
NEUROROUTE_DB=sqlite, NEUROROUTE_LLM=mock.
"""

from __future__ import annotations

import os
import sqlite3

from .cache import InMemorySemanticCache, RedisSemanticCache
from .config import Settings
from .embeddings import HashingEmbedder, SentenceTransformerEmbedder
from .llm import MockLLM, build_llm, mock_router_responder, mock_verifier_responder
from .logging_store import RequestLogStore
from .pipeline import NeuroRoute
from .retrieval import InMemoryVectorStore, QdrantRetriever
from .sample_data import KNOWLEDGE_BASE, create_demo_database
from .sql_tool import SQLTool

MOCK_STRENGTH = {"M1": 1, "M2": 2, "M3": 4}


def build_mock_llms(settings: Settings):
    tiers = {t: MockLLM(spec, MOCK_STRENGTH[t], latency_ms=40.0 * (i + 1))
             for i, (t, spec) in enumerate(settings.tier_models.items())}
    router = MockLLM(settings.router_model, responder=mock_router_responder(list(settings.categories)))
    verifier = MockLLM(settings.verifier_model, responder=mock_verifier_responder())
    return tiers, router, verifier


def build_offline(settings: Settings | None = None, load_sample_data: bool = True) -> NeuroRoute:
    settings = settings or Settings()
    embedder = HashingEmbedder(settings.embedding_dim)
    retriever = InMemoryVectorStore(embedder)
    db = create_demo_database() if load_sample_data else sqlite3.connect(":memory:", check_same_thread=False)
    tiers, router, verifier = build_mock_llms(settings)
    pipeline = NeuroRoute(
        settings, embedder=embedder, cache=InMemorySemanticCache(), retriever=retriever,
        sql_tool=SQLTool(db), tier_llms=tiers, log_store=RequestLogStore(db),
        router_llm=router, verifier_llm=verifier,
    )
    if load_sample_data:
        retriever.upsert(KNOWLEDGE_BASE)
    return pipeline


def build_from_env(settings: Settings | None = None) -> NeuroRoute:
    if os.getenv("NEUROROUTE_MODE", "offline") != "live":
        return build_offline(settings)
    settings = settings or Settings.from_env()

    if os.getenv("NEUROROUTE_EMBEDDER", "hashing") == "sentence-transformers":
        embedder = SentenceTransformerEmbedder(os.getenv("NEUROROUTE_EMBEDDING_MODEL", "intfloat/multilingual-e5-small"))
    else:
        embedder = HashingEmbedder(settings.embedding_dim)

    cache = InMemorySemanticCache() if os.getenv("NEUROROUTE_CACHE") == "memory" else \
        RedisSemanticCache(os.getenv("REDIS_URL", "redis://localhost:6379/0"))

    if os.getenv("NEUROROUTE_VECTOR") == "memory":
        retriever = InMemoryVectorStore(embedder)
        retriever.upsert(KNOWLEDGE_BASE)
    else:
        retriever = QdrantRetriever(embedder, os.getenv("QDRANT_URL", "http://localhost:6333"),
                                    api_key=os.getenv("QDRANT_API_KEY"))

    if os.getenv("NEUROROUTE_DB") == "sqlite":
        db = create_demo_database()
        sql_tool, log_store = SQLTool(db), RequestLogStore(db)
    else:
        import psycopg  # optional dependency

        primary_url = os.getenv("DATABASE_URL", "postgresql://neuroroute:neuroroute@localhost:5432/neuroroute")
        primary = psycopg.connect(primary_url, autocommit=True)
        # Personal-data lookups read from the replica when one is configured (spike step 2).
        replica = psycopg.connect(os.environ["DATABASE_REPLICA_URL"], autocommit=True) if os.getenv("DATABASE_REPLICA_URL") else primary
        sql_tool = SQLTool(replica, paramstyle="format")
        log_store = RequestLogStore(primary, paramstyle="format", create_table=False)

    if os.getenv("NEUROROUTE_LLM") == "mock":
        tiers, router, verifier = build_mock_llms(settings)
    else:
        tiers = {t: build_llm(spec) for t, spec in settings.tier_models.items()}
        router = build_llm(settings.router_model, effort="low")
        verifier = build_llm(settings.verifier_model, effort="low")

    return NeuroRoute(settings, embedder=embedder, cache=cache, retriever=retriever, sql_tool=sql_tool,
                      tier_llms=tiers, log_store=log_store, router_llm=router, verifier_llm=verifier)
