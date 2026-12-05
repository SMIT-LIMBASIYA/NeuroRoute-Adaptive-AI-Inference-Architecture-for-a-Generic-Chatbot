"""Semantic answer cache (Redis in production, in-memory for tests).

Only public, confident, guardrail-approved answers are written. Each category has its
own TTL, and admin updates clear a category's entries.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass
from typing import Callable, Protocol

from ...core.embeddings import cosine


@dataclass
class CacheEntry:
    id: str
    query: str
    answer: str
    category: str
    vector: list[float]
    expires_at: float
    sources: list[str]


@dataclass
class CacheHit:
    entry: CacheEntry
    similarity: float


class SemanticCache(Protocol):
    def lookup(self, vector: list[float], category: str | None = None) -> CacheHit | None: ...

    def store(self, query: str, vector: list[float], answer: str, category: str, ttl_seconds: int,
              sources: list[str] | None = None) -> str: ...

    def invalidate_category(self, category: str) -> int: ...


class InMemorySemanticCache:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._entries: dict[str, CacheEntry] = {}
        self._clock = clock

    def lookup(self, vector: list[float], category: str | None = None) -> CacheHit | None:
        now = self._clock()
        best: CacheHit | None = None
        for key, entry in list(self._entries.items()):
            if entry.expires_at <= now:
                del self._entries[key]
                continue
            if category and entry.category != category:
                continue
            sim = cosine(vector, entry.vector)
            if best is None or sim > best.similarity:
                best = CacheHit(entry, sim)
        return best

    def store(self, query, vector, answer, category, ttl_seconds, sources=None) -> str:
        entry_id = uuid.uuid4().hex
        self._entries[entry_id] = CacheEntry(entry_id, query, answer, category, vector,
                                             self._clock() + ttl_seconds, sources or [])
        return entry_id

    def invalidate_category(self, category: str) -> int:
        doomed = [k for k, e in self._entries.items() if e.category == category]
        for k in doomed:
            del self._entries[k]
        return len(doomed)

    def __len__(self) -> int:
        return len(self._entries)


class RedisSemanticCache:
    """Redis-backed cache. Entries are JSON strings with a native TTL; a set per category indexes them.

    Lookup is a brute-force cosine scan of the category's entries, which is fine for a few
    thousand FAQ-style answers. For larger caches switch to Redis vector search (FT.SEARCH KNN).
    """

    def __init__(self, url: str = "redis://localhost:6379/0", prefix: str = "nr:cache") -> None:
        import redis  # optional dependency

        self._r = redis.Redis.from_url(url, decode_responses=True)
        self._prefix = prefix

    def _key(self, entry_id: str) -> str:
        return f"{self._prefix}:entry:{entry_id}"

    def _index(self, category: str) -> str:
        return f"{self._prefix}:cat:{category}"

    def _categories(self) -> list[str]:
        return [k.rsplit(":", 1)[-1] for k in self._r.scan_iter(f"{self._prefix}:cat:*")]

    def lookup(self, vector, category=None) -> CacheHit | None:
        categories = [category] if category else self._categories()
        best: CacheHit | None = None
        for cat in categories:
            ids = list(self._r.smembers(self._index(cat)))
            if not ids:
                continue
            raw = self._r.mget([self._key(i) for i in ids])
            for entry_id, payload in zip(ids, raw):
                if payload is None:  # expired: prune the index
                    self._r.srem(self._index(cat), entry_id)
                    continue
                data = json.loads(payload)
                entry = CacheEntry(**data)
                sim = cosine(vector, entry.vector)
                if best is None or sim > best.similarity:
                    best = CacheHit(entry, sim)
        return best

    def store(self, query, vector, answer, category, ttl_seconds, sources=None) -> str:
        entry_id = uuid.uuid4().hex
        entry = CacheEntry(entry_id, query, answer, category, vector, time.time() + ttl_seconds, sources or [])
        pipe = self._r.pipeline()
        pipe.set(self._key(entry_id), json.dumps(entry.__dict__), ex=ttl_seconds)
        pipe.sadd(self._index(category), entry_id)
        pipe.execute()
        return entry_id

    def invalidate_category(self, category: str) -> int:
        ids = list(self._r.smembers(self._index(category)))
        if ids:
            self._r.delete(*[self._key(i) for i in ids])
        self._r.delete(self._index(category))
        return len(ids)
