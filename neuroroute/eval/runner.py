"""Run the golden set through NeuroRoute (and the simple baselines) and compute every metric.

Per question: route, answer, correctness, retrieval metrics before and after reranking, RAG triad,
latency, cost, LLM calls and the full step trace. The summary aggregates them overall and per
question type, and lines NeuroRoute up against the baselines.
"""

from __future__ import annotations

import time
import uuid
from typing import Callable

from ..core.schemas import ChatRequest
from .dataset import GoldenItem
from .metrics import (
    answer_relevance,
    context_relevance,
    groundedness,
    is_hedge,
    keyword_correctness,
    mean,
    percentile,
    retrieval_metrics,
)
from .setup import EvalSetup

Progress = Callable[[int, int, str], None]
NO_ANSWER_CHECK = {"blocked", "login_required", "greeting"}


def _correctness(item: GoldenItem, answer: str, route: str, blocked: bool, fallback: bool) -> float:
    if item.type == "unknown":
        return 1.0 if fallback or is_hedge(answer) else 0.0
    if item.type in ("blocked", "login_required"):
        return 1.0 if blocked else 0.0
    if item.type == "greeting":
        return 1.0 if not blocked and route == "cache" else 0.0
    return keyword_correctness(answer, item.must_include, item.must_not_include)


class EvalRunner:
    def __init__(self, setup: EvalSetup, with_baselines: bool = True, judge_baselines: bool = True,
                 progress: Progress | None = None) -> None:
        self.setup = setup
        self.pipeline = setup.pipeline
        self.k = setup.pipeline.settings.retrieval_top_k
        self.with_baselines = with_baselines
        self.judge_baselines = judge_baselines
        self.progress = progress or (lambda i, n, label: None)
        self.judge_cost = 0.0
        self.setup_cost = 0.0

    # ------------------------------------------------------------------------------------------
    def run(self, items: list[GoldenItem], dataset: str) -> dict:
        run_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        started = time.time()
        results = []
        for i, item in enumerate(items):
            self.progress(i, len(items), item.id)
            results.append(self._run_item(item, run_id))
        self.progress(len(items), len(items), "done")
        p = self.pipeline
        return {
            "run_id": run_id,
            "created_at": started,
            "duration_s": round(time.time() - started, 2),
            "dataset": dataset,
            "items_count": len(items),
            "k": self.k,
            "config": {
                "llm": self.setup.llm, "kb": self.setup.kb, "models": self.setup.models,
                "reranker": p.reranker.name, "candidates": p.settings.retrieval_candidates,
                "judge": self.setup.judge.model if self.setup.judge else None,
                "baselines": [b.name for b in self.setup.baselines] if self.with_baselines else [],
                "components": p.components,
            },
            "summary": self._summary(results),
            "items": results,
        }

    # ------------------------------------------------------------------------------------------
    def _run_item(self, item: GoldenItem, run_id: str) -> dict:
        user = item.as_user
        session = f"eval-{run_id}-{item.id}"
        for earlier in item.history:  # earlier turns of the same chat, so memory has something to use
            self.setup_cost += self.pipeline.handle(ChatRequest(earlier, user, session)).cost_usd
        resp = self.pipeline.handle(ChatRequest(item.question, user, session))
        question = resp.standalone_query or item.question
        relevant = set(item.relevant_docs) & self.setup.known_docs

        retrieval, chunk_texts = {}, []
        if item.uses_kb and relevant:
            search = self.pipeline.search
            candidates = search.candidates_for(question, user, resp.category)
            vector_ids = [c.id for c in candidates]
            reranked = search.rerank(question, list(candidates))
            chunk_texts = [c.text for c in reranked]
            retrieval = {"vector": retrieval_metrics(vector_ids, relevant, self.k),
                         "reranked": retrieval_metrics([c.id for c in reranked], relevant, self.k)}

        correctness = _correctness(item, resp.answer, resp.route.value, resp.blocked, resp.fallback)
        context = "\n\n".join(chunk_texts)
        triad = {}
        if item.uses_kb and chunk_texts:
            triad["heuristic"] = {"context_relevance": context_relevance(question, chunk_texts),
                                  "groundedness": groundedness(resp.answer, context),
                                  "answer_relevance": answer_relevance(item.question, resp.answer)}
        judge = self._judge(item, question, resp.answer, context, resp.route.value)
        if judge:
            triad["judge"] = judge

        result = {
            "id": item.id, "type": item.type, "question": item.question, "history": item.history,
            "standalone": resp.standalone_query, "user": item.user,
            "route": resp.route.value, "expected_routes": item.expected_routes,
            "route_ok": resp.route.value in item.expected_routes,
            "tier_path": resp.tier_path, "answer": resp.answer, "reference_answer": item.reference_answer,
            "correctness": correctness, "pass": correctness >= 1.0,
            "retrieval": retrieval, "triad": triad,
            "latency_ms": resp.latency_ms, "cost_usd": resp.cost_usd, "llm_calls": resp.llm_calls,
            "cache_hit": resp.cache_hit, "fallback": resp.fallback, "blocked": resp.blocked,
            "escalations": resp.escalations, "confidence": resp.confidence,
            "trace": resp.trace, "validation": resp.validation, "baselines": {},
        }
        if self.with_baselines:
            for baseline in self.setup.baselines:
                result["baselines"][baseline.name] = self._run_baseline(baseline, item, relevant)
        return result

    def _judge(self, item: GoldenItem, question: str, answer: str, context: str, route: str) -> dict | None:
        judge = self.setup.judge
        if judge is None or item.type in NO_ANSWER_CHECK:
            return None
        if not context and route in ("sql", "agentic"):
            context = "(the asking user's own database records; not shown to the judge)"
        scores = judge.score(question, answer, context, item.reference_answer)
        self.judge_cost += scores.cost_usd
        return {"context_relevance": scores.context_relevance if context else None,
                "groundedness": scores.groundedness, "answer_relevance": scores.answer_relevance,
                "correctness": scores.correctness, "note": scores.note, "error": scores.error}

    def _run_baseline(self, baseline, item: GoldenItem, relevant: set[str]) -> dict:
        # The simple system has no memory, guardrails or SQL tool: it sees only the question.
        out = baseline.answer(item.question, item.as_user)
        route = "rag"
        correctness = _correctness(item, out.answer, route, False, False)
        if item.type == "greeting":
            correctness = 1.0  # any polite reply is fine for the simple system
        res = {"answer": out.answer, "correctness": correctness, "pass": correctness >= 1.0,
               "latency_ms": round(out.latency_ms, 2), "cost_usd": round(out.cost_usd, 8)}
        if item.uses_kb and relevant:
            res["retrieval"] = retrieval_metrics(out.chunk_ids, relevant, self.k)
            res["triad"] = {"heuristic": {"context_relevance": context_relevance(item.question, out.chunk_texts),
                                          "groundedness": groundedness(out.answer, out.context),
                                          "answer_relevance": answer_relevance(item.question, out.answer)}}
        if self.judge_baselines:
            judged = self._judge(item, item.question, out.answer, out.context, route)
            if judged:
                res.setdefault("triad", {})["judge"] = judged
        return res

    # ------------------------------------------------------------------------------------------
    def _summary(self, results: list[dict]) -> dict:
        summary = {"neuroroute": self._aggregate(results, lambda r: r),
                   "baselines": {}, "judge_cost_usd": round(self.judge_cost, 6),
                   "setup_cost_usd": round(self.setup_cost, 6)}
        for name in (results[0]["baselines"] if results else {}):
            summary["baselines"][name] = self._aggregate(results, lambda r, n=name: r["baselines"][n])
        return summary

    def _aggregate(self, results: list[dict], pick: Callable[[dict], dict]) -> dict:
        rows = [pick(r) for r in results]
        n = len(rows)
        costs = [row["cost_usd"] for row in rows]
        latencies = [row["latency_ms"] for row in rows]
        agg: dict = {
            "correctness": mean([row["correctness"] for row in rows]),
            "pass_rate": mean([1.0 if row["pass"] else 0.0 for row in rows]),
            "latency": {"avg_ms": mean(latencies), "p50_ms": percentile(latencies, 0.5),
                        "p95_ms": percentile(latencies, 0.95)},
            "cost": {"total_usd": round(sum(costs), 6), "per_1k_usd": round(sum(costs) / n * 1000, 4) if n else 0.0},
        }
        # Retrieval: NeuroRoute reports vector-only and reranked; a baseline only has its own list.
        if rows and "route" in rows[0]:
            agg["retrieval"] = {stage: self._mean_dict([r["retrieval"].get(stage) for r in rows if r["retrieval"]])
                                for stage in ("vector", "reranked")}
        else:
            agg["retrieval"] = {"vector": self._mean_dict([r.get("retrieval") for r in rows if r.get("retrieval")])}
        agg["rag_triad"] = self._triad(rows)
        judge_correct = [r.get("triad", {}).get("judge", {}).get("correctness") for r in rows]
        if any(v is not None for v in judge_correct):
            agg["judge_correctness"] = mean(judge_correct)
        if rows and "route" in rows[0]:
            agg.update(
                route_accuracy=mean([1.0 if r["route_ok"] else 0.0 for r in rows]),
                cache_hit_rate=mean([1.0 if r["cache_hit"] else 0.0 for r in rows]),
                escalation_rate=mean([1.0 if r["escalations"] else 0.0 for r in rows if r["tier_path"]]),
                fallback_rate=mean([1.0 if r["fallback"] else 0.0 for r in rows]),
                llm_calls_per_request=mean([r["llm_calls"] for r in rows]),
                by_type=self._by_type(rows),
                step_avg_ms=self._steps(rows),
            )
        return agg

    @staticmethod
    def _mean_dict(dicts: list[dict | None]) -> dict:
        dicts = [d for d in dicts if d]
        keys = dicts[0].keys() if dicts else []
        return {k: mean([d.get(k) for d in dicts]) for k in keys} | {"n": len(dicts)}

    @staticmethod
    def _triad(rows: list[dict]) -> dict:
        keys = ("context_relevance", "groundedness", "answer_relevance")
        judged = [r.get("triad", {}).get("judge") for r in rows]
        judged = [j for j in judged if j and j.get("error") is None]
        if judged:
            return {k: mean([j.get(k) for j in judged]) for k in keys} | {"source": "judge", "n": len(judged)}
        heur = [r.get("triad", {}).get("heuristic") for r in rows]
        heur = [h for h in heur if h]
        return {k: mean([h.get(k) for h in heur]) for k in keys} | {"source": "heuristic", "n": len(heur)}

    @staticmethod
    def _by_type(rows: list[dict]) -> dict:
        groups: dict[str, list[dict]] = {}
        for r in rows:
            groups.setdefault(r["type"], []).append(r)
        return {t: {"n": len(g), "correctness": mean([r["correctness"] for r in g]),
                    "route_accuracy": mean([1.0 if r["route_ok"] else 0.0 for r in g]),
                    "avg_latency_ms": mean([r["latency_ms"] for r in g]),
                    "avg_cost_usd": mean([r["cost_usd"] for r in g])} for t, g in groups.items()}

    @staticmethod
    def _steps(rows: list[dict]) -> list[dict]:
        per: dict[str, list[float]] = {}
        for r in rows:
            for s in r["trace"]:
                per.setdefault(s["label"], []).append(s["ms"])
        return sorted(({"step": k, "avg_ms": round(sum(v) / len(v), 2), "count": len(v)} for k, v in per.items()),
                      key=lambda x: -x["avg_ms"])
