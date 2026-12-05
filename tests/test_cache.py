"""Step 4a: semantic cache, in memory and on Redis (the Redis tests skip when no server is running)."""

from __future__ import annotations

import importlib.util
import os
import socket
import struct
import unittest
import uuid
from unittest import mock
from urllib.parse import urlparse

from neuroroute.core.embeddings import HashingEmbedder
from neuroroute.steps.step4_context import cache as cache_module
from neuroroute.steps.step4_context import redis_vector_cache as rvc
from neuroroute.steps.step4_context.cache import InMemorySemanticCache

REDIS_URL = os.getenv("NEUROROUTE_TEST_REDIS_URL", "redis://localhost:6379/15")
HAS_REDIS_PACKAGE = importlib.util.find_spec("redis") is not None
NO_REDIS_PACKAGE = 'needs the redis package: pip install -e ".[live]"'


def redis_available() -> bool:
    try:
        import redis  # noqa: F401
    except ImportError:
        return False
    url = urlparse(REDIS_URL)
    try:
        with socket.create_connection((url.hostname or "localhost", url.port or 6379), timeout=0.3):
            return True
    except OSError:
        return False


class InMemoryCacheTests(unittest.TestCase):
    def test_cache_ttl_expiry(self):
        now = [1000.0]
        cache = InMemorySemanticCache(clock=lambda: now[0])
        vec = HashingEmbedder().embed("summit date")
        cache.store("summit date", vec, "14 March", "events", ttl_seconds=60)
        self.assertIsNotNone(cache.lookup(vec))
        now[0] += 61
        self.assertIsNone(cache.lookup(vec))

    def test_invalidate_category(self):
        cache = InMemorySemanticCache()
        emb = HashingEmbedder()
        cache.store("summit date", emb.embed("summit date"), "14 March", "events", 60)
        cache.store("refund", emb.embed("refund"), "14 days", "policies", 60)
        self.assertEqual(cache.invalidate_category("events"), 1)
        self.assertEqual(len(cache), 1)


class RedisVectorCacheUnitTests(unittest.TestCase):
    def test_vectors_are_packed_as_float32(self):
        packed = rvc._pack([0.5, -1.0, 2.0])
        self.assertEqual(len(packed), 12)
        self.assertEqual(struct.unpack("<3f", packed), (0.5, -1.0, 2.0))

    def test_tag_values_are_escaped(self):
        self.assertEqual(rvc._tag("events"), "events")
        self.assertEqual(rvc._tag("on-boarding 2"), "on\\-boarding\\ 2")

    @unittest.skipUnless(HAS_REDIS_PACKAGE, NO_REDIS_PACKAGE)
    def test_falls_back_to_scan_cache_without_the_query_engine(self):
        with mock.patch.object(rvc, "RedisVectorCache", side_effect=RuntimeError("unknown command FT.INFO")):
            cache, kind = rvc.build_redis_cache("redis://localhost:6379/0", 384)
        self.assertEqual(kind, "redis-scan")
        self.assertIsInstance(cache, cache_module.RedisSemanticCache)

    @unittest.skipUnless(HAS_REDIS_PACKAGE, NO_REDIS_PACKAGE)
    def test_vector_search_can_be_switched_off(self):
        with mock.patch.object(rvc, "RedisVectorCache") as vector_cache:
            _, kind = rvc.build_redis_cache("redis://localhost:6379/0", 384, vector_search=False)
        vector_cache.assert_not_called()
        self.assertEqual(kind, "redis-scan")


@unittest.skipUnless(redis_available(), "no Redis server at NEUROROUTE_TEST_REDIS_URL / localhost:6379")
class RedisVectorCacheIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.tag = uuid.uuid4().hex[:8]
        self.emb = HashingEmbedder()
        try:
            self.cache = rvc.RedisVectorCache(REDIS_URL, dim=len(self.emb.embed("x")),
                                              prefix=f"nrtest:{self.tag}", index=f"nrtest_idx_{self.tag}")
        except Exception as exc:  # plain Redis without the query engine
            self.skipTest(f"Redis has no vector search: {exc}")

    def tearDown(self):
        self.cache.invalidate_category("events")
        self.cache.invalidate_category("policies")
        self.cache._r.ft(self.cache._index).dropindex(delete_documents=True)

    def test_knn_lookup_and_category_invalidation(self):
        self.cache.store("When is the summit?", self.emb.embed("When is the summit?"), "14 March", "events", 60,
                         ["events-summit"])
        self.cache.store("What is the refund policy?", self.emb.embed("What is the refund policy?"), "14 days",
                         "policies", 60)
        hit = self.cache.lookup(self.emb.embed("When is the summit?"))
        self.assertIsNotNone(hit)
        self.assertEqual(hit.entry.answer, "14 March")
        self.assertEqual(hit.entry.sources, ["events-summit"])
        self.assertGreater(hit.similarity, 0.99)
        self.assertEqual(self.cache.lookup(self.emb.embed("When is the summit?"), "policies").entry.answer, "14 days")
        self.assertEqual(self.cache.invalidate_category("events"), 1)
        self.assertEqual(len(self.cache), 1)


if __name__ == "__main__":
    unittest.main()
