"""``request_logs``: one row per request with route, tokens, cost, latency, confidence, cache hit, feedback.

Works with sqlite3 (default, ``qmark``) or a psycopg connection (``paramstyle="format"``).
The PostgreSQL DDL lives in ``sql/schema.sql``.
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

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
    feedback INTEGER,
    llm_calls INTEGER DEFAULT 0,
    session_id TEXT,
    is_followup INTEGER DEFAULT 0,
    budget_level TEXT,
    trace_json TEXT
)
"""

# Columns added after the first release: added to an existing sqlite table on startup
# (PostgreSQL: run sql/migrations/002_trace_and_memory.sql).
ADDED_COLUMNS = {
    "llm_calls": "INTEGER DEFAULT 0",
    "session_id": "TEXT",
    "is_followup": "INTEGER DEFAULT 0",
    "budget_level": "TEXT",
    "trace_json": "TEXT",
}

COLUMNS = [
    "request_id", "created_at", "user_id", "route", "category", "tier_path", "final_tier", "input_tokens",
    "cached_tokens", "cache_write_tokens", "output_tokens", "reasoning_tokens", "cost_usd", "latency_ms",
    "confidence", "cache_hit", "cache_similarity", "escalations", "blocked", "block_reason", "fallback",
    "used_router_llm", "verifier_used", "complexity", "risky", "llm_calls", "session_id", "is_followup",
    "budget_level", "trace_json",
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
    llm_calls: int = 0
    session_id: str | None = None
    is_followup: bool = False
    budget_level: str | None = None
    trace_json: str | None = None
    created_at: float = field(default_factory=time.time)

    def add_call(self, llm_result) -> None:
        self.input_tokens += llm_result.input_tokens
        self.cached_tokens += llm_result.cached_tokens
        self.cache_write_tokens += llm_result.cache_write_tokens
        self.output_tokens += llm_result.output_tokens
        self.reasoning_tokens += llm_result.reasoning_tokens
        self.cost_usd += llm_result.cost_usd
        self.llm_calls += 1

    def add_side_call(self, cost_usd: float) -> None:
        """Router / verifier / rewriter / guardrail-decision calls: counted in cost and call count."""
        self.cost_usd += cost_usd
        self.llm_calls += 1


class RequestLogStore:
    def __init__(self, connection: Any, paramstyle: str = "qmark", create_table: bool = True,
                 reconnect: Callable[[], Any] | None = None) -> None:
        """``reconnect`` (PostgreSQL): opens a new connection; used once when a query fails because the
        old one dropped (database restart, idle timeout), so logging carries on without an API restart."""
        self._conn = connection
        self._reconnect = reconnect
        self._p = "?" if paramstyle == "qmark" else "%s"
        self._lock = threading.Lock()
        if create_table and paramstyle == "qmark":
            self._conn.execute(SQLITE_DDL)
            existing = {row[1] for row in self._conn.execute("PRAGMA table_info(request_logs)")}
            for name, ddl in ADDED_COLUMNS.items():
                if name not in existing:
                    self._conn.execute(f"ALTER TABLE request_logs ADD COLUMN {name} {ddl}")
            self._conn.commit()

    def _run(self, sql: str, params: tuple) -> list[tuple]:
        cur = self._conn.cursor()
        try:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
            self._conn.commit()
            return rows
        finally:
            cur.close()

    def _execute(self, sql: str, params: tuple = ()) -> list[tuple]:
        with self._lock:
            try:
                return self._run(sql, params)
            except Exception:
                if self._reconnect is None or not getattr(self._conn, "closed", False):
                    raise
                self._conn = self._reconnect()
                return self._run(sql, params)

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

    def spent_since(self, since: float) -> float:
        """Total cost since a unix time (the budget guard reloads today's spend with this)."""
        rows = self._execute(f"SELECT COALESCE(SUM(cost_usd),0) FROM request_logs WHERE created_at >= {self._p}",
                             (since,))
        return float(rows[0][0])

    def dashboard(self, days: int = 14, now: float | None = None) -> dict:
        """Aggregates for the dashboard: cost/day, tier mix, escalation rate, cache hit rate,
        reasoning tokens per call and average time per pipeline step.

        Computed in Python so it works the same on sqlite and PostgreSQL. At high volume, move the
        per-day part to a SQL view or a nightly rollup table.
        """
        now = now or time.time()
        since = now - days * 86400
        rows = self._execute(
            "SELECT created_at, route, final_tier, cost_usd, latency_ms, cache_hit, escalations, "
            "reasoning_tokens, output_tokens, llm_calls, blocked, fallback, feedback, tier_path, trace_json "
            f"FROM request_logs WHERE created_at >= {self._p} ORDER BY created_at", (since,))
        per_day: dict[str, dict] = {}
        tier_mix = {"cache": 0, "sql_template": 0, "blocked": 0, "M1": 0, "M2": 0, "M3": 0}
        latencies: list[float] = []
        step_ms: dict[str, list[float]] = {}
        totals = {"requests": 0, "cost": 0.0, "cache_hits": 0, "llm_requests": 0, "escalated": 0,
                  "reasoning": 0, "output": 0, "llm_calls": 0, "blocked": 0, "fallback": 0, "up": 0, "down": 0}
        for (created_at, route, final_tier, cost, latency, cache_hit, escalations, reasoning, output, llm_calls,
             blocked, fallback, feedback, tier_path, trace_json) in rows:
            day = time.strftime("%Y-%m-%d", time.gmtime(created_at))
            d = per_day.setdefault(day, {"day": day, "requests": 0, "cost_usd": 0.0, "cache_hits": 0,
                                         "llm_requests": 0, "escalated": 0, "latency_sum": 0.0})
            d["requests"] += 1
            d["cost_usd"] += cost or 0.0
            d["latency_sum"] += latency or 0.0
            totals["requests"] += 1
            totals["cost"] += cost or 0.0
            totals["reasoning"] += reasoning or 0
            totals["output"] += output or 0
            totals["llm_calls"] += llm_calls or 0
            totals["blocked"] += int(bool(blocked))
            totals["fallback"] += int(bool(fallback))
            if feedback is not None:
                totals["up" if feedback > 0 else "down"] += int(feedback != 0)
            latencies.append(latency or 0.0)
            if blocked:
                tier_mix["blocked"] += 1
            elif cache_hit:
                tier_mix["cache"] += 1
                d["cache_hits"] += 1
                totals["cache_hits"] += 1
            elif final_tier in ("M1", "M2", "M3"):
                tier_mix[final_tier] += 1
                d["llm_requests"] += 1
                totals["llm_requests"] += 1
                if escalations:
                    d["escalated"] += 1
                    totals["escalated"] += 1
            elif route == "sql":
                tier_mix["sql_template"] += 1
            if trace_json:
                for step in json.loads(trace_json):
                    step_ms.setdefault(step["label"], []).append(step["ms"])

        def rate(a: int, b: int) -> float:
            return round(a / b, 4) if b else 0.0

        latencies.sort()

        def pct(p: float) -> float:
            return round(latencies[min(len(latencies) - 1, int(p * len(latencies)))], 1) if latencies else 0.0

        n = totals["requests"]
        return {
            "days": days,
            "totals": {
                "requests": n,
                "cost_usd": round(totals["cost"], 6),
                "cost_per_1k_requests_usd": round(totals["cost"] / n * 1000, 4) if n else 0.0,
                "cache_hit_rate": rate(totals["cache_hits"], n),
                "escalation_rate": rate(totals["escalated"], totals["llm_requests"]),
                "reasoning_tokens_per_call": round(totals["reasoning"] / totals["llm_calls"], 1)
                if totals["llm_calls"] else 0.0,
                "output_tokens_per_call": round(totals["output"] / totals["llm_calls"], 1)
                if totals["llm_calls"] else 0.0,
                "llm_calls_per_request": round(totals["llm_calls"] / n, 3) if n else 0.0,
                "p50_latency_ms": pct(0.50), "p95_latency_ms": pct(0.95),
                "blocked_rate": rate(totals["blocked"], n), "fallback_rate": rate(totals["fallback"], n),
                "feedback_up": totals["up"], "feedback_down": totals["down"],
            },
            "per_day": [
                {"day": d["day"], "requests": d["requests"], "cost_usd": round(d["cost_usd"], 6),
                 "cache_hit_rate": rate(d["cache_hits"], d["requests"]),
                 "escalation_rate": rate(d["escalated"], d["llm_requests"]),
                 "avg_latency_ms": round(d["latency_sum"] / d["requests"], 1)}
                for d in per_day.values()
            ],
            "tier_mix": tier_mix,
            "step_avg_ms": sorted(
                ({"step": k, "avg_ms": round(sum(v) / len(v), 2), "count": len(v)} for k, v in step_ms.items()),
                key=lambda x: -x["avg_ms"]),
        }
