"""Semantic cache on Redis vector search (RediSearch HNSW index, ``FT.SEARCH ... KNN``).

Same interface as ``RedisSemanticCache`` but the nearest cached answer is found by the
Redis query engine instead of a Python scan, so lookups stay ~1 ms with 100k+ entries.

Needs Redis 8 (query engine built in) or redis-stack. Each entry is a HASH with a native TTL;
RediSearch drops expired keys from the index on its own. ``build_redis_cache`` falls back to
the brute-force cache when the server has no search module.
"""

from __future__ import annotations

import json
import re
import struct
import time
import uuid

from .cache import CacheEntry, CacheHit, RedisSemanticCache, SemanticCache


def _pack(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _tag(value: str) -> str:
    """Escape a TAG value for a RediSearch query."""
    return re.sub(r"([^A-Za-z0-9_])", r"\\\1", value)


class RedisVectorCache:
    def __init__(self, url: str = "redis://localhost:6379/0", dim: int = 384, prefix: str = "nr:vcache",
                 index: str = "nr_cache_idx", m: int = 16, ef_construction: int = 200) -> None:
        import redis  # optional dependency

        self._r = redis.Redis.from_url(url)
        self._prefix = prefix
        self._index = index
        self.dim = dim
        self._ensure_index(m, ef_construction)

    def _ensure_index(self, m: int, ef_construction: int) -> None:
        from redis.commands.search.field import NumericField, TagField, TextField, VectorField

        try:
            from redis.commands.search.index_definition import IndexDefinition, IndexType  # redis-py >= 6
        except ImportError:  # pragma: no cover - redis-py 5
            from redis.commands.search.indexDefinition import IndexDefinition, IndexType

        ft = self._r.ft(self._index)
        try:
            ft.info()
            return
        except Exception:  # index does not exist yet
            pass
        ft.create_index(
            [
                TextField("query"),
                TagField("category"),
                NumericField("expires_at"),
                VectorField("vector", "HNSW", {"TYPE": "FLOAT32", "DIM": self.dim, "DISTANCE_METRIC": "COSINE",
                                               "M": m, "EF_CONSTRUCTION": ef_construction}),
            ],
            definition=IndexDefinition(prefix=[f"{self._prefix}:"], index_type=IndexType.HASH),
        )

    def lookup(self, vector: list[float], category: str | None = None) -> CacheHit | None:
        from redis.commands.search.query import Query

        scope = f"(@category:{{{_tag(category)}}})" if category else "*"
        q = (Query(f"{scope}=>[KNN 1 @vector $vec AS dist]").sort_by("dist")
             .return_fields("query", "answer", "category", "sources", "expires_at", "dist").dialect(2))
        res = self._r.ft(self._index).search(q, query_params={"vec": _pack(vector)})
        if not res.docs:
            return None
        doc = res.docs[0]

        def s(v):
            return v.decode() if isinstance(v, bytes) else v

        entry = CacheEntry(
            id=s(doc.id).rsplit(":", 1)[-1], query=s(doc.query), answer=s(doc.answer), category=s(doc.category),
            vector=[], expires_at=float(s(doc.expires_at)), sources=json.loads(s(doc.sources) or "[]"),
        )
        return CacheHit(entry, 1.0 - float(s(doc.dist)))  # cosine distance -> similarity

    def store(self, query, vector, answer, category, ttl_seconds, sources=None) -> str:
        entry_id = uuid.uuid4().hex
        key = f"{self._prefix}:{entry_id}"
        pipe = self._r.pipeline()
        pipe.hset(key, mapping={
            "query": query, "answer": answer, "category": category, "sources": json.dumps(sources or []),
            "expires_at": time.time() + ttl_seconds, "vector": _pack(vector),
        })
        pipe.expire(key, ttl_seconds)
        pipe.execute()
        return entry_id

    def invalidate_category(self, category: str) -> int:
        from redis.commands.search.query import Query

        removed = 0
        while True:
            res = self._r.ft(self._index).search(
                Query(f"@category:{{{_tag(category)}}}").no_content().paging(0, 500).dialect(2))
            if not res.docs:
                return removed
            self._r.delete(*[d.id for d in res.docs])
            removed += len(res.docs)

    def __len__(self) -> int:
        return int(self._r.ft(self._index).info()["num_docs"])


def build_redis_cache(url: str, dim: int, vector_search: bool = True) -> tuple[SemanticCache, str]:
    """Return (cache, kind). Uses vector search when the server supports it, else the brute-force cache."""
    if vector_search:
        try:
            return RedisVectorCache(url, dim), "redis-vector"
        except Exception:  # noqa: BLE001 - no search module (plain Redis 7) or connection problem
            pass
    return RedisSemanticCache(url), "redis-scan"
