"""``request_logs``: one row per request with route, tokens, cost, latency, confidence, cache hit, feedback.

Works with sqlite3 (default, ``qmark``) or a psycopg connection (``paramstyle="format"``).
The PostgreSQL DDL lives in ``sql/schema.sql``.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any

SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS request_logs (
    request_id TEXT PRIMARY KEY,
    created_at REAL NOT NULL,
    user_id TEXT,
    route TEXT NOT NULL,
    category TEXT,
    tier_path TEXT,
    final_tier TEXT,
    input_tokens INTEGER DEFAULT 0,
    cached_tokens INTEGER DEFAULT 0,
    cache_write_tokens INTEGER DEFAULT 0,
    output_tokens INTEGER DEFAULT 0,
    reasoning_tokens INTEGER DEFAULT 0,
    cost_usd REAL DEFAULT 0,
    latency_ms REAL DEFAULT 0,
    confidence REAL,
    cache_hit INTEGER DEFAULT 0,
    cache_similarity REAL,
    escalations INTEGER DEFAULT 0,
    blocked INTEGER DEFAULT 0,
    block_reason TEXT,
    fallback INTEGER DEFAULT 0,
    used_router_llm INTEGER DEFAULT 0,
    verifier_used INTEGER DEFAULT 0,
    complexity REAL,
    risky INTEGER DEFAULT 0,
    feedback INTEGER
)
"""

COLUMNS = [
    "request_id", "created_at", "user_id", "route", "category", "tier_path", "final_tier", "input_tokens",
    "cached_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens", "cost_usd", "latency_ms",
    "confidence", "cache_hit", "cache_similarity", "escalations", "blocked", "block_reason", "fallback",
    "used_router_llm", "verifier_used", "complexity", "risky",
]


@dataclass
class RequestLog:
    request_id: str
    route: str
    user_id: str | None = None
    category: str | None = None
    tier_path: list[str] = field(default_factory=list)
    final_tier: str | None = None
    input_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    confidence: float | None = None
    cache_hit: bool = False
    cache_similarity: float | None = None
    escalations: int = 0
    blocked: bool = False
    block_reason: str | None = None
    fallback: bool = False
    used_router_llm: bool = False
    verifier_used: bool = False
    complexity: float | None = None
    risky: bool = False
    created_at: float = field(default_factory=time.time)

    def add_call(self, llm_result) -> None:
        self.input_tokens += llm_result.input_tokens
        self.cached_tokens += llm_result.cached_tokens
        self.cache_write_tokens += llm_result.cache_write_tokens
        self.output_tokens += llm_result.output_tokens
        self.reasoning_tokens += llm_result.reasoning_tokens
        self.cost_usd += llm_result.cost_usd


class RequestLogStore:
    def __init__(self, connection: Any, paramstyle: str = "qmark", create_table: bool = True) -> None:
        self._conn = connection
        self._p = "?" if paramstyle == "qmark" else "%s"
        self._lock = threading.Lock()
        if create_table and paramstyle == "qmark":
            self._conn.execute(SQLITE_DDL)
            self._conn.commit()

    def _execute(self, sql: str, params: tuple = ()) -> list[tuple]:
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(sql, params)
                rows = cur.fetchall() if cur.description else []
                self._conn.commit()
                return rows
            finally:
                cur.close()

    def record(self, log: RequestLog) -> None:
        data = asdict(log)
        data["tier_path"] = json.dumps(log.tier_path)
        values = tuple(int(v) if isinstance(v, bool) else v for v in (data[c] for c in COLUMNS))
        placeholders = ", ".join([self._p] * len(COLUMNS))
        self._execute(f"INSERT INTO request_logs ({', '.join(COLUMNS)}) VALUES ({placeholders})", values)

    def set_feedback(self, request_id: str, rating: int) -> None:
        self._execute(f"UPDATE request_logs SET feedback = {self._p} WHERE request_id = {self._p}",
                      (rating, request_id))

    def summary(self) -> dict:
        rows = self._execute(
            "SELECT COUNT(*), COALESCE(SUM(cost_usd),0), COALESCE(AVG(latency_ms),0), "
            "COALESCE(AVG(cache_hit),0), COALESCE(AVG(escalations),0), COALESCE(AVG(blocked),0), "
            "COALESCE(AVG(fallback),0) FROM request_logs"
        )
        n, cost, latency, hit, esc, blocked, fallback = rows[0]
        by_route = dict(self._execute("SELECT route, COUNT(*) FROM request_logs GROUP BY route"))
        by_tier = dict(self._execute(
            "SELECT final_tier, COUNT(*) FROM request_logs WHERE final_tier IS NOT NULL GROUP BY final_tier"))
        latencies = sorted(r[0] for r in self._execute("SELECT latency_ms FROM request_logs"))
        p95 = latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))] if latencies else 0.0
        return {
            "requests": n, "total_cost_usd": round(cost, 6),
            "cost_per_1k_requests_usd": round(cost / n * 1000, 4) if n else 0.0,
            "avg_latency_ms": round(latency, 1), "p95_latency_ms": round(p95, 1),
            "cache_hit_rate": round(hit, 3), "avg_escalations": round(esc, 3),
            "blocked_rate": round(blocked, 3), "fallback_rate": round(fallback, 3),
            "by_route": by_route, "by_final_tier": by_tier,
        }

    def category_tier_stats(self, since: float = 0.0) -> list[dict]:
        """Per category: how often requests started on M1 and how often they had to escalate."""
        rows = self._execute(
            f"SELECT category, tier_path, feedback FROM request_logs WHERE created_at >= {self._p} "
            f"AND tier_path IS NOT NULL AND tier_path != '[]'", (since,))
        stats: dict[str, dict] = {}
        for category, tier_path, feedback in rows:
            path = json.loads(tier_path)
            s = stats.setdefault(category, {"category": category, "m1_started": 0, "m1_failed": 0,
                                            "negative_feedback": 0, "requests": 0})
            s["requests"] += 1
            if path and path[0] == "M1":
                s["m1_started"] += 1
                if len(path) > 1:
                    s["m1_failed"] += 1
            if feedback is not None and feedback < 0:
                s["negative_feedback"] += 1
        return list(stats.values())

    def cache_feedback(self, since: float = 0.0) -> tuple[int, int]:
        rows = self._execute(
            f"SELECT COUNT(*), COALESCE(SUM(CASE WHEN feedback < 0 THEN 1 ELSE 0 END),0) FROM request_logs "
            f"WHERE cache_hit = 1 AND feedback IS NOT NULL AND created_at >= {self._p}", (since,))
        return int(rows[0][0]), int(rows[0][1])
