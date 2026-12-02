"""The NeuroRoute request pipeline (README section 4, "Flow").

user -> input guardrail -> JEV -> {SQL | Redis cache -> Qdrant | agentic} -> tier selector -> M1/M2/M3
     -> confidence (escalate up to 2x) -> output guardrail -> cache write (public only) -> response + log
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from .core.config import Settings
from .core.embeddings import Embedder
from .core.schemas import ChatRequest, ChatResponse, Chunk, Decision, Route, SQLResult
from .ops.spike import FAQ, RateLimiter
from .steps.step1_guardrails.decisions import DecisionClient
from .steps.step1_guardrails.guardrails import (
    GENERIC_GREETING_MESSAGE,
    LOGIN_REQUIRED_MESSAGE,
    REFUSAL_MESSAGE,
    InputGuardrail,
    OutputGuardrail,
    context_from_chunks,
)
from .steps.step2_routing.jev import JEVDecisionEngine
from .steps.step3_context.agentic import AgenticFlow
from .steps.step3_context.cache import SemanticCache
from .steps.step3_context.retrieval import Document, Retriever
from .steps.step3_context.sql_tool import SQLTool
from .steps.step4_inference.llm import LLMClient
from .steps.step4_inference.prompts import STATIC_SYSTEM_PROMPT, build_user_message
from .steps.step4_inference.tiers import TierSelector
from .steps.step5_verification.confidence import ConfidenceScorer
from .steps.step6_logging.logging_store import RequestLog, RequestLogStore

RATE_LIMITED_MESSAGE = "You're sending messages very quickly. Please wait a minute and try again."


@dataclass
class PreparedContext:
    context: str
    chunks: list[Chunk]
    sql_results: list[SQLResult]
    hint: str | None = None

    @property
    def personal_text(self) -> str:
        return "\n".join(r.as_context() for r in self.sql_results)


class NeuroRoute:
    def __init__(self, settings: Settings, *, embedder: Embedder, cache: SemanticCache, retriever: Retriever,
                 sql_tool: SQLTool, tier_llms: dict[str, LLMClient], log_store: RequestLogStore,
                 router_llm: LLMClient | None = None, verifier_llm: LLMClient | None = None,
                 decision_client: DecisionClient | None = None,
                 system_prompt: str = STATIC_SYSTEM_PROMPT) -> None:
        self.settings = settings
        self.embedder = embedder
        self.cache = cache
        self.retriever = retriever
        self.sql_tool = sql_tool
        self.tier_llms = tier_llms
        self.log_store = log_store
        self.system_prompt = system_prompt
        self.input_guard = InputGuardrail(decision_client=decision_client)
        self.output_guard = OutputGuardrail(settings.thresholds.min_groundedness, decision_client=decision_client)
        self.jev = JEVDecisionEngine(settings, sql_tool, router_llm)
        self.selector = TierSelector(settings)
        self.scorer = ConfidenceScorer(verifier_llm)
        self.agentic = AgenticFlow(sql_tool, retriever, settings.retrieval_top_k)
        self.rate_limiter = RateLimiter(settings.rate_limit_per_minute)

    # ------------------------------------------------------------------------------------------
    def handle(self, request: ChatRequest) -> ChatResponse:
        start = time.perf_counter()
        log = RequestLog(request_id=request.request_id, route=Route.BLOCKED.value, user_id=request.user.id)

        def finish(resp: ChatResponse) -> ChatResponse:
            resp.latency_ms = round((time.perf_counter() - start) * 1000, 2)
            resp.cost_usd = round(log.cost_usd, 8)
            log.latency_ms = resp.latency_ms
            log.route = resp.route.value
            log.category = resp.category
            log.final_tier = resp.tier
            log.tier_path = resp.tier_path
            log.confidence = resp.confidence
            log.cache_hit = resp.cache_hit
            log.escalations = resp.escalations
            log.blocked = resp.blocked
            log.fallback = resp.fallback
            self.log_store.record(log)
            return resp

        # 1. Input guardrail (and per-user rate limit, part of load shedding).
        limiter_key = request.user.id or request.session_id or "anonymous"
        if not self.rate_limiter.allow(limiter_key):
            log.block_reason = "rate_limited"
            return finish(ChatResponse(request.request_id, RATE_LIMITED_MESSAGE, Route.BLOCKED, "general",
                                       blocked=True, reasons=["rate_limited"]))
        guard = self.input_guard.check(request)
        log.cost_usd += guard.decision_cost_usd
        if not guard.passed:
            log.block_reason = guard.reason
            return finish(ChatResponse(request.request_id, REFUSAL_MESSAGE, Route.BLOCKED, "general",
                                       blocked=True, reasons=[f"input_guardrail:{guard.reason}"]))
        query = guard.sanitized_text or request.query
        if guard.is_greeting:
            return finish(ChatResponse(request.request_id, GENERIC_GREETING_MESSAGE, Route.CACHE, "general",
                                       confidence=1.0, reasons=["input_guardrail:generic_greeting"]))

        # 2. JEV decision.
        decision = self.jev.decide(query)
        log.used_router_llm = decision.used_router_llm
        log.cost_usd += decision.router_cost_usd
        log.complexity, log.risky = decision.complexity, decision.risky
        if decision.is_personal and not request.user.authenticated:
            log.block_reason = "login_required"
            return finish(ChatResponse(request.request_id, LOGIN_REQUIRED_MESSAGE, Route.BLOCKED,
                                       decision.category, blocked=True, reasons=decision.reasons + ["login_required"]))

        # 3. Context: SQL, cache + RAG, or agentic.
        query_vector = None
        if decision.route == Route.SQL:
            sql_results = self.sql_tool.answer(query, request.user.id)
            direct = [r.direct_answer for r in sql_results if r.direct_answer]
            if direct and len(direct) == len(sql_results) and decision.complexity < self.settings.thresholds.m2_complexity:
                # Simple record lookup: a template answers it with no LLM call.
                return finish(ChatResponse(request.request_id, " ".join(direct), Route.SQL, decision.category,
                                           confidence=1.0, reasons=decision.reasons + ["sql_template"]))
            ctx = PreparedContext("USER RECORDS\n" + "\n".join(r.as_context() for r in sql_results), [], sql_results)
        elif decision.route == Route.AGENTIC:
            agent = self.agentic.run(query, request.user, decision.category)
            decision.reasons.extend(agent.steps)
            ctx = PreparedContext(agent.context, agent.chunks, agent.sql_results)
        else:
            query_vector = self.embedder.embed(query)
            t1, t2 = self.settings.effective_cache_thresholds()
            # Similarity decides a hit; the category only drives TTL and invalidation.
            hit = self.cache.lookup(query_vector)
            hint = None
            if hit is not None:
                log.cache_similarity = round(hit.similarity, 4)
                if hit.similarity >= t2:
                    # Cached answers were already grounded when written; re-check only for unsafe content.
                    out = self.output_guard.check(hit.entry.answer, hit.entry.answer, question=query)
                    log.cost_usd += out.decision_cost_usd
                    if out.passed:
                        return finish(ChatResponse(request.request_id, hit.entry.answer, Route.CACHE,
                                                   decision.category, cache_hit=True,
                                                   confidence=round(hit.similarity, 3),
                                                   sources=hit.entry.sources,
                                                   reasons=decision.reasons + [f"cache_direct:{hit.similarity:.3f}"]))
                elif hit.similarity >= t1:
                    hint = hit.entry.answer
                    decision.reasons.append(f"cache_hint:{hit.similarity:.3f}")
            chunks = self._retrieve(query, request, decision)
            ctx = PreparedContext(context_from_chunks(chunks), chunks, [], hint)

        # 4. Tier selection, generation, confidence and escalation.
        response, out_allow_cache = self._generate(request, query, decision, ctx, log)

        # 5. Cache write: public, confident, passed every check (strictly never cache personal info).
        if (response.route == Route.RAG and not response.fallback and not decision.is_personal
                and guard.allow_cache and out_allow_cache and not guard.has_personal_info
                and response.confidence is not None
                and response.confidence >= self.settings.thresholds.confidence_cache_write
                and query_vector is not None):
            cat = self.settings.category(decision.category)
            self.cache.store(query, query_vector, response.answer, cat.name, cat.ttl_seconds, response.sources)
            response.reasons.append("cache_write")
        return finish(response)

    # ------------------------------------------------------------------------------------------
    def _retrieve(self, query: str, request: ChatRequest, decision: Decision) -> list[Chunk]:
        categories = [decision.category] if decision.category != "general" else None
        chunks = self.retriever.search(query, self.settings.retrieval_top_k, request.user.visibility_scopes, categories)
        if categories and (not chunks or chunks[0].score < 0.2):
            chunks = self.retriever.search(query, self.settings.retrieval_top_k, request.user.visibility_scopes)
        return chunks

    def _generate(self, request: ChatRequest, query: str, decision: Decision, ctx: PreparedContext,
                  log: RequestLog) -> tuple[ChatResponse, bool]:
        th = self.settings.thresholds
        tier: str | None = self.selector.select(decision)
        tried: list[str] = []
        user_message = build_user_message(query, ctx.context, ctx.hint)
        has_sql = any(r.rows for r in ctx.sql_results) if ctx.sql_results else None
        reasons = list(decision.reasons)
        best_conf = None

        while tier is not None and len(tried) <= th.max_escalations:
            tried.append(tier)
            llm = self.tier_llms[tier]
            result = llm.complete(self.system_prompt, user_message, self.settings.max_output_tokens,
                                  conversation_id=f"neuroroute-{tier}")
            result.tier = tier
            log.add_call(result)
            if result.refused:
                reasons.append(f"{tier}:refused")
                tier = self.selector.escalate(tried)
                continue
            report = self.scorer.score(query, result.text, ctx.context, ctx.chunks, has_sql,
                                       use_verifier=decision.risky)
            if report.verifier is not None:
                log.verifier_used = True
                log.cost_usd += self.scorer.last_verifier_cost
            best_conf = report.score if best_conf is None else max(best_conf, report.score)
            if report.score < th.confidence_accept:
                reasons.append(f"{tier}:low_confidence({report.score:.2f})")
                tier = self.selector.escalate(tried)
                continue
            out = self.output_guard.check(result.text, ctx.context, ctx.personal_text, question=query)
            log.cost_usd += out.decision_cost_usd
            if not out.passed:
                reasons.append(f"{tier}:output_guardrail({out.reason})")
                tier = self.selector.escalate(tried)
                continue
            return (
                ChatResponse(request.request_id, result.text, decision.route, decision.category, tier=tier,
                             tier_path=tried, confidence=report.score, escalations=len(tried) - 1,
                             sources=sorted({c.source or c.id for c in ctx.chunks}), reasons=reasons),
                out.allow_cache,
            )

        # Safe fallback once escalations are exhausted.
        fallback = (f"I'm not confident I can answer that correctly. Please contact {self.settings.support_contact} "
                    "and they will help you.")
        return (
            ChatResponse(request.request_id, fallback, decision.route, decision.category,
                         tier=tried[-1] if tried else None, tier_path=tried, confidence=best_conf,
                         escalations=max(0, len(tried) - 1), fallback=True, reasons=reasons + ["fallback"]),
            False,
        )

    # --- admin operations --------------------------------------------------------------------
    def ingest_documents(self, documents: list[Document]) -> dict[str, int]:
        """Add or update KB documents and clear cached answers in the affected categories."""
        self.retriever.upsert(documents)
        cleared = {}
        for category in {d.category for d in documents}:
            cleared[category] = self.cache.invalidate_category(category)
        return cleared

    def preload_cache(self, faqs: list[FAQ]) -> int:
        """Before a known event, store approved answers so spike traffic never reaches an LLM."""
        for faq in faqs:
            cat = self.settings.category(faq.category)
            self.cache.store(faq.question, self.embedder.embed(faq.question), faq.answer, cat.name,
                             cat.ttl_seconds, list(faq.sources))
        return len(faqs)

    def set_load_shedding(self, enabled: bool) -> None:
        self.settings.load_shedding = enabled
