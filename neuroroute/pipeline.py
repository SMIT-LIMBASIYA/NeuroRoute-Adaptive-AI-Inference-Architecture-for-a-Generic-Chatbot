"""The NeuroRoute request pipeline (docs/DESIGN.md section 4, "Flow"; diagram in docs/ARCHITECTURE.md).

  1. input guardrail            || load conversation memory
  2. follow-up rewrite          (uses memory: "and for members?" -> a standalone question)
  3. JEV routing                || embed the question -> semantic cache lookup
  4. context:  SQL  |  cache hit / hint + Qdrant retrieval -> rerank  |  agentic (SQL || retrieval -> rerank)
  5. tier selection (daily budget ceiling) -> M1 / M2 / M3
  6. confidence (|| output guardrail when the verifier runs) -> escalate up to 2x
  7. cache write (public only) -> save the turn to memory -> request log

``||`` marks steps that run at the same time when ``settings.parallel_steps`` is on. Every step
is timed by a ``Tracer``; the timeline is returned with the response and stored in request_logs.
"""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from .core.config import Settings
from .core.embeddings import Embedder
from .core.schemas import ChatRequest, ChatResponse, Chunk, ConfidenceReport, Decision, GuardrailResult, Route, SQLResult
from .core.trace import BLOCKED, FAIL, HIT, SKIP, WARN, StepListener, StepTrace, Tracer
from .ops.budget import CEILING, BudgetGuard
from .ops.spike import FAQ, RateLimiter
from .steps.step1_guardrails.decisions import DecisionClient
from .steps.step1_guardrails.guardrails import (
    GENERIC_GREETING_MESSAGE,
    LOGIN_REQUIRED_MESSAGE,
    InputGuardrail,
    OutputGuardrail,
    block_message,
    context_from_chunks,
)
from .steps.step2_memory import (
    ConversationMemory,
    FollowUpResolver,
    InMemoryConversationMemory,
    Resolution,
    Turn,
    history_for_prompt,
    session_key,
)
from .steps.step3_routing.jev import JEVDecisionEngine
from .steps.step4_context.agentic import AgenticFlow
from .steps.step4_context.cache import CacheHit, SemanticCache
from .steps.step4_context.reranker import Reranker, build_reranker
from .steps.step4_context.retrieval import Document, Retriever
from .steps.step4_context.search import KnowledgeSearch
from .steps.step4_context.sql_tool import SQLTool
from .steps.step5_inference.llm import LLMClient
from .steps.step5_inference.prompts import STATIC_SYSTEM_PROMPT, build_user_message
from .steps.step5_inference.tiers import TierSelector
from .steps.step6_verification.confidence import ConfidenceScorer
from .steps.step6_verification.fallback import choose_fallback, fallback_message
from .steps.step7_logging.logging_store import RequestLog, RequestLogStore

RATE_LIMITED_MESSAGE = "You're sending messages very quickly. Please wait a minute and try again."


logger = logging.getLogger(__name__)


@dataclass
class PreparedContext:
    context: str
    chunks: list[Chunk]
    sql_results: list[SQLResult]
    hint: str | None = None

    @property
    def personal_text(self) -> str:
        return "\n".join(r.as_context() for r in self.sql_results)


@dataclass
class CacheProbe:
    """Result of the speculative embed + cache lookup that runs while JEV decides the route."""

    vector: list[float]
    hit: CacheHit | None
    step: StepTrace


class NeuroRoute:
    def __init__(self, settings: Settings, *, embedder: Embedder, cache: SemanticCache, retriever: Retriever,
                 sql_tool: SQLTool, tier_llms: dict[str, LLMClient], log_store: RequestLogStore,
                 router_llm: LLMClient | None = None, verifier_llm: LLMClient | None = None,
                 decision_client: DecisionClient | None = None, system_prompt: str = STATIC_SYSTEM_PROMPT,
                 reranker: Reranker | None = None, memory: ConversationMemory | None = None,
                 rewriter_llm: LLMClient | None = None, budget: BudgetGuard | None = None,
                 components: dict[str, str] | None = None) -> None:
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
        self.reranker = reranker or build_reranker(settings.reranker, settings.reranker_model)
        self.search = KnowledgeSearch(retriever, self.reranker, settings.retrieval_candidates,
                                      settings.retrieval_top_k)
        self.agentic = AgenticFlow(sql_tool, self.search)
        self.memory = memory or InMemoryConversationMemory(settings.memory_turns, settings.memory_ttl_seconds)
        self.followups = FollowUpResolver(rewriter_llm)
        self.budget = budget or BudgetGuard(settings.daily_budget_usd, settings.budget_soft_ratio,
                                            log_store.spent_since)
        self.rate_limiter = RateLimiter(settings.rate_limit_per_minute)
        self.pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="neuroroute") \
            if settings.parallel_steps else None
        # Which backend each component uses (shown by /health and the UI header).
        self.components = {"reranker": self.reranker.name, **(components or {})}

    # ------------------------------------------------------------------------------------------
    def handle(self, request: ChatRequest, on_step: StepListener | None = None) -> ChatResponse:
        """Answer one question. ``on_step`` (optional) gets an event as each step starts and ends."""
        tracer = Tracer(on_step)
        th = self.settings.thresholds
        log = RequestLog(request_id=request.request_id, route=Route.BLOCKED.value, user_id=request.user.id,
                         session_id=request.session_id)
        mem_key = session_key(request.user.id, request.session_id)
        budget_level = self.budget.level()
        validation: dict = {"budget": {"level": budget_level, "tier_ceiling": CEILING[budget_level]}}
        resolution = Resolution(request.query, False, "none")
        history: list[Turn] = []

        def finish(resp: ChatResponse, personal: bool = False, remember: bool = True) -> ChatResponse:
            resp.session_id = request.session_id
            resp.is_followup = resolution.is_followup
            resp.standalone_query = resolution.standalone if resolution.is_followup else None
            resp.validation = {**validation, **resp.validation}
            resp.budget_level = budget_level
            if remember and mem_key and not resp.blocked:
                with tracer.step("memory_save", "Save turn to memory") as s:
                    try:
                        self.memory.append(mem_key, Turn(request.query, resolution.standalone, resp.answer,
                                                         resp.route.value, resp.category, resp.sources, personal))
                    except Exception as exc:  # memory is best effort; never fail the answer
                        s.status, s.detail["error"] = WARN, type(exc).__name__
            resp.latency_ms = round(tracer.elapsed_ms(), 2)
            resp.cost_usd = round(log.cost_usd, 8)
            resp.llm_calls = log.llm_calls
            resp.trace = tracer.as_list()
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
            log.is_followup = resolution.is_followup
            log.budget_level = budget_level
            log.trace_json = json.dumps([{k: s[k] for k in ("step", "label", "status", "start_ms", "ms", "cost_usd")}
                                         for s in resp.trace])
            try:
                self.log_store.record(log)
            except Exception as exc:  # the log is for analytics; never fail the answer over it
                logger.warning("request log not saved: %s", exc)
            self.budget.add(log.cost_usd)
            return resp

        # 1. Input guardrail (with the per-user rate limit)  ||  load conversation memory.
        history_future = None
        if self.pool and mem_key:
            tracer.parallel(["input_guardrail"], ["memory"])
            history_future = self.pool.submit(self._load_history, mem_key, tracer)
        with tracer.step("input_guardrail", "Input guardrail") as s:
            limiter_key = request.user.id or request.session_id or "anonymous"
            if not self.rate_limiter.allow(limiter_key):
                guard = GuardrailResult(False, "rate_limited")
            else:
                guard = self.input_guard.check(request)
            s.cost_usd = guard.decision_cost_usd
            s.detail.update(passed=guard.passed, reason=guard.reason, greeting=guard.is_greeting,
                            personal_info=guard.has_personal_info)
            if not guard.passed:
                s.status = BLOCKED
        if guard.decision_cost_usd > 0:
            log.add_side_call(guard.decision_cost_usd)
        validation["input_guardrail"] = {"passed": guard.passed, "reason": guard.reason,
                                         "personal_info": guard.has_personal_info}
        if not guard.passed:
            log.block_reason = guard.reason
            message = RATE_LIMITED_MESSAGE if guard.reason == "rate_limited" else block_message(guard.reason)
            reason = "rate_limited" if guard.reason == "rate_limited" else f"input_guardrail:{guard.reason}"
            return finish(ChatResponse(request.request_id, message, Route.BLOCKED, "general", blocked=True,
                                       reasons=[reason]))
        query = guard.sanitized_text or request.query
        if guard.is_greeting:
            return finish(ChatResponse(request.request_id, GENERIC_GREETING_MESSAGE, Route.CACHE, "general",
                                       confidence=1.0, reasons=["input_guardrail:generic_greeting"]),
                          remember=False)
        history = history_future.result() if history_future else self._load_history(mem_key, tracer)

        # 2. Follow-up rewrite: routing, cache and retrieval all use the standalone question.
        with tracer.step("followup", "Follow-up rewrite") as s:
            resolution = self.followups.resolve(query, history) if history else Resolution(query, False, "none")
            s.cost_usd = resolution.cost_usd
            s.detail.update(is_followup=resolution.is_followup, method=resolution.method,
                            standalone=resolution.standalone, history_turns=len(history))
            if not resolution.is_followup:
                s.status = SKIP
        if resolution.method == "llm":
            log.add_side_call(resolution.cost_usd)
        question = resolution.standalone
        # Coverage is judged against what the user actually asked; the rules rewrite only adds topic words.
        coverage_question = query if resolution.method == "rules" else question
        prompt_history = None
        history_personal = False
        if resolution.is_followup:
            recent = history[-self.settings.memory_prompt_turns:]
            prompt_history = history_for_prompt(recent, self.settings.memory_prompt_turns)
            history_personal = any(t.personal for t in recent)

        # 3. JEV routing  ||  embed + semantic cache lookup (used only if the route is public RAG).
        probe_future = None
        if self.pool:
            tracer.parallel(["routing"], ["embed", "cache"])
            probe_future = self.pool.submit(self._probe_cache, question, tracer)
        with tracer.step("routing", "JEV routing") as s:
            decision = self.jev.decide(question)
            s.cost_usd = decision.router_cost_usd
            s.detail.update(route=decision.route.value, category=decision.category,
                            complexity=decision.complexity, risky=decision.risky, personal=decision.is_personal,
                            router_llm=decision.used_router_llm)
        if decision.used_router_llm:
            log.add_side_call(decision.router_cost_usd)
        log.used_router_llm = decision.used_router_llm
        log.complexity, log.risky = decision.complexity, decision.risky
        validation["routing"] = {"route": decision.route.value, "category": decision.category,
                                 "complexity": decision.complexity, "risky": decision.risky,
                                 "personal": decision.is_personal, "router_llm": decision.used_router_llm}
        if decision.is_personal and not request.user.authenticated:
            if probe_future:
                self._discard_probe(probe_future, "personal question")
            log.block_reason = "login_required"
            tracer.add("auth", "Login check", BLOCKED, reason="personal question needs login")
            return finish(ChatResponse(request.request_id, LOGIN_REQUIRED_MESSAGE, Route.BLOCKED,
                                       decision.category, blocked=True, reasons=decision.reasons + ["login_required"]))

        # 4. Context: SQL, cache + RAG, or agentic.
        probe: CacheProbe | None = None
        if decision.route == Route.SQL:
            if probe_future:
                self._discard_probe(probe_future, "personal route: the shared cache is never used")
            with tracer.step("sql", "SQL tool (user records)") as s:
                sql_results = self.sql_tool.answer(question, request.user.id)
                s.detail.update(intents=[r.intent for r in sql_results], rows=sum(len(r.rows) for r in sql_results))
            direct = [r.direct_answer for r in sql_results if r.direct_answer]
            if direct and len(direct) == len(sql_results) and decision.complexity < th.m2_complexity:
                # Simple record lookup: a template answers it with no LLM call.
                tracer.add("sql_template", "SQL template answer", HIT, note="no model call needed")
                return finish(ChatResponse(request.request_id, " ".join(direct), Route.SQL, decision.category,
                                           confidence=1.0, reasons=decision.reasons + ["sql_template"],
                                           validation={"confidence": {"score": 1.0, "note": "SQL template"}}),
                              personal=True)
            ctx = PreparedContext("USER RECORDS\n" + "\n".join(r.as_context() for r in sql_results), [], sql_results)
        elif decision.route == Route.AGENTIC:
            if probe_future:
                self._discard_probe(probe_future, "personal route: the shared cache is never used")
            agent = self.agentic.run(question, request.user, decision.category, tracer, self.pool)
            decision.reasons.extend(agent.steps)
            ctx = PreparedContext(agent.context, agent.chunks, agent.sql_results)
        else:
            probe = probe_future.result() if probe_future else self._probe_cache(question, tracer)
            t1, t2 = self.settings.effective_cache_thresholds()
            hint = None
            hit = probe.hit
            cache_info = {"similarity": round(hit.similarity, 4) if hit else None, "t1": t1, "t2": t2,
                          "matched_question": hit.entry.query if hit else None, "decision": "miss"}
            validation["cache"] = cache_info
            if hit is not None:
                log.cache_similarity = round(hit.similarity, 4)
                if hit.similarity >= t2:
                    # Cached answers were grounded when written; re-check only for unsafe content.
                    with tracer.step("output_guardrail", "Output guardrail (cached answer)") as s:
                        out = self.output_guard.check(hit.entry.answer, hit.entry.answer, question=question)
                        s.cost_usd = out.decision_cost_usd
                        s.detail.update(passed=out.passed, reason=out.reason)
                        if not out.passed:
                            s.status = FAIL
                    if out.decision_cost_usd > 0:
                        log.add_side_call(out.decision_cost_usd)
                    if out.passed:
                        cache_info["decision"] = "direct"
                        probe.step.status = HIT
                        return finish(ChatResponse(
                            request.request_id, hit.entry.answer, Route.CACHE, decision.category, cache_hit=True,
                            confidence=round(hit.similarity, 3), sources=hit.entry.sources,
                            reasons=decision.reasons + [f"cache_direct:{hit.similarity:.3f}"],
                            validation={"output_guardrail": {"passed": True, "reason": None}}))
                elif hit.similarity >= t1:
                    hint = hit.entry.answer
                    cache_info["decision"] = "hint"
                    probe.step.status = HIT
                    decision.reasons.append(f"cache_hint:{hit.similarity:.3f}")
            chunks = self.search.search(question, request.user, decision.category, probe.vector, tracer)
            ctx = PreparedContext(context_from_chunks(chunks), chunks, [], hint)

        # 5-6. Tier selection, generation, confidence and escalation.
        response, out_allow_cache = self._generate(request, question, coverage_question, decision, ctx, log,
                                                   tracer, CEILING[budget_level], prompt_history)
        response.retrieved = [c.summary() for c in ctx.chunks]
        validation.update(response.validation)
        response.validation = {}

        # 7. Cache write: public, confident, passed every check (strictly never cache personal info).
        if response.route == Route.RAG and probe is not None:
            with tracer.step("cache_write", "Cache write") as s:
                skipped = []
                if response.fallback:
                    skipped.append("fallback answer")
                if decision.is_personal or not guard.allow_cache or guard.has_personal_info:
                    skipped.append("personal information")
                if not out_allow_cache:
                    skipped.append("output guardrail said no")
                if history_personal:
                    skipped.append("follow-up of a personal conversation")
                if response.confidence is None or response.confidence < th.confidence_cache_write:
                    skipped.append(f"confidence below {th.confidence_cache_write}")
                if skipped:
                    s.status = SKIP
                    s.detail["skipped"] = skipped
                else:
                    cat = self.settings.category(decision.category)
                    self.cache.store(question, probe.vector, response.answer, cat.name, cat.ttl_seconds,
                                     response.sources)
                    s.detail.update(category=cat.name, ttl_seconds=cat.ttl_seconds)
                    response.reasons.append("cache_write")
            validation["cache_write"] = {"written": not skipped, "skipped": skipped}
        personal = decision.is_personal or any(r.rows for r in ctx.sql_results)
        return finish(response, personal=personal)

    # ------------------------------------------------------------------------------------------
    def _load_history(self, key: str | None, tracer: Tracer) -> list[Turn]:
        with tracer.step("memory", "Load conversation memory") as s:
            if not key:
                s.status = SKIP
                s.detail["note"] = "no session id"
                return []
            try:
                turns = self.memory.history(key)
            except Exception as exc:  # memory is best effort; answer without history
                s.status, s.detail["error"] = WARN, type(exc).__name__
                return []
            s.detail["turns"] = len(turns)
            if not turns:
                s.status = SKIP
        return turns

    def _probe_cache(self, question: str, tracer: Tracer) -> CacheProbe:
        with tracer.step("embed", "Embed question") as s:
            vector = self.embedder.embed(question)
            s.detail["dim"] = len(vector)
        with tracer.step("cache", "Semantic cache lookup") as s:
            # Similarity decides a hit; the category only drives TTL and invalidation.
            hit = self.cache.lookup(vector)
            s.detail.update(result="miss" if hit is None else "nearest entry found",
                            similarity=round(hit.similarity, 4) if hit else None,
                            matched_question=hit.entry.query if hit else None)
        return CacheProbe(vector, hit, s)

    @staticmethod
    def _discard_probe(future, reason: str) -> None:
        """The speculative cache lookup is not used on personal routes: wait for it and grey it out."""
        try:
            probe = future.result()
        except Exception:
            return
        probe.step.status = SKIP
        probe.step.detail["ignored"] = reason

    def _validate(self, coverage_question: str, question: str, answer: str, ctx: PreparedContext,
                  decision: Decision, tracer: Tracer, tier: str) -> tuple[ConfidenceReport, GuardrailResult | None]:
        """Confidence score and output guardrail. With a verifier (risky questions) both make network
        calls, so they run in parallel; otherwise the guardrail runs only if confidence passed."""
        accept = self.settings.thresholds.confidence_accept
        use_verifier = decision.risky and self.scorer.verifier is not None
        has_sql = any(r.rows for r in ctx.sql_results) if ctx.sql_results else None

        def confidence() -> ConfidenceReport:
            label = "Confidence check + verifier" if use_verifier else "Confidence check"
            with tracer.step(f"confidence:{tier}", label) as s:
                report = self.scorer.score(coverage_question, answer, ctx.context, ctx.chunks, has_sql,
                                           use_verifier=decision.risky)
                s.cost_usd = report.verifier_cost_usd
                s.detail.update(report.as_dict(), threshold=accept, tier=tier)
                if report.score < accept:
                    s.status = WARN
            return report

        def output() -> GuardrailResult:
            with tracer.step(f"output_guardrail:{tier}", "Output guardrail") as s:
                out = self.output_guard.check(answer, ctx.context, ctx.personal_text, question=question)
                s.cost_usd = out.decision_cost_usd
                s.detail.update(passed=out.passed, reason=out.reason, allow_cache=out.allow_cache, tier=tier)
                if not out.passed:
                    s.status = FAIL
            return out

        if self.pool is not None and use_verifier:
            tracer.parallel([f"confidence:{tier}"], [f"output_guardrail:{tier}"])
            future = self.pool.submit(output)
            report = confidence()
            return report, future.result()
        report = confidence()
        return report, (output() if report.score >= accept else None)

    def _generate(self, request: ChatRequest, question: str, coverage_question: str, decision: Decision,
                  ctx: PreparedContext, log: RequestLog, tracer: Tracer, ceiling: str | None,
                  prompt_history: str | None) -> tuple[ChatResponse, bool]:
        th = self.settings.thresholds
        ceiling = self.selector.effective_ceiling(decision, ceiling)
        tier: str | None = self.selector.select(decision, ceiling)
        tracer.add("tier_select", "Tier selection", tier=tier, complexity=decision.complexity,
                   budget_ceiling=ceiling, risky=decision.risky)
        tried: list[str] = []
        attempts: list[dict] = []
        user_message = build_user_message(question, ctx.context, ctx.hint, history=prompt_history)
        reasons = list(decision.reasons)
        best_conf = None
        last_report: ConfidenceReport | None = None
        last_out: GuardrailResult | None = None

        while tier is not None and len(tried) <= th.max_escalations:
            tried.append(tier)
            spec = self.settings.tier_models.get(tier)
            attempt = {"tier": tier, "model": spec.name if spec else tier}
            attempts.append(attempt)
            try:
                with tracer.step(f"llm:{tier}", f"{tier} · {attempt['model']}") as s:
                    result = self.tier_llms[tier].complete(self.system_prompt, user_message,
                                                           self.settings.max_output_tokens,
                                                           conversation_id=f"neuroroute-{tier}")
                    s.cost_usd = result.cost_usd
                    s.detail.update(model=result.model, input_tokens=result.input_tokens,
                                    cached_tokens=result.cached_tokens, output_tokens=result.output_tokens,
                                    reasoning_tokens=result.reasoning_tokens, refused=result.refused)
                    if result.refused:
                        s.status = WARN
            except Exception as exc:  # provider error: escalate instead of failing the request
                attempt.update(outcome="error", error=type(exc).__name__)
                reasons.append(f"{tier}:error({type(exc).__name__})")
                tier = self.selector.escalate(tried, ceiling)
                continue
            result.tier = tier
            log.add_call(result)
            attempt.update(cost_usd=round(result.cost_usd, 8), output_tokens=result.output_tokens,
                           ms=s.ms)
            if result.refused:
                attempt["outcome"] = "refused"
                reasons.append(f"{tier}:refused")
                tier = self.selector.escalate(tried, ceiling)
                continue
            report, out = self._validate(coverage_question, question, result.text, ctx, decision, tracer, tier)
            last_report, last_out = report, out
            if report.verifier is not None or report.verifier_cost_usd > 0:
                log.verifier_used = True
                log.add_side_call(report.verifier_cost_usd)
            if out is not None and out.decision_cost_usd > 0:
                log.add_side_call(out.decision_cost_usd)
            attempt["confidence"] = report.score
            best_conf = report.score if best_conf is None else max(best_conf, report.score)
            if report.score < th.confidence_accept:
                attempt["outcome"] = "low_confidence"
                reasons.append(f"{tier}:low_confidence({report.score:.2f})")
                tier = self.selector.escalate(tried, ceiling)
                continue
            if out is not None and not out.passed:
                attempt["outcome"] = f"output_guardrail:{out.reason}"
                reasons.append(f"{tier}:output_guardrail({out.reason})")
                tier = self.selector.escalate(tried, ceiling)
                continue
            attempt["outcome"] = "accepted"
            return (
                ChatResponse(request.request_id, result.text, decision.route, decision.category, tier=tier,
                             tier_path=tried, confidence=report.score, escalations=len(tried) - 1,
                             sources=sorted({c.source or c.id for c in ctx.chunks}), reasons=reasons,
                             validation=self._validation(report, out, attempts)),
                out.allow_cache if out is not None else False,
            )

        # Safe fallback once escalations are exhausted, with a message for the reason it failed.
        budget_capped = (ceiling is not None and bool(tried) and len(tried) <= th.max_escalations
                         and self.selector.escalate(tried) is not None)
        reason = choose_fallback(
            outcomes=[a.get("outcome", "") for a in attempts], report=last_report, question=coverage_question,
            context=ctx.context, personal=decision.is_personal,
            no_records=bool(ctx.sql_results) and not any(r.rows for r in ctx.sql_results),
            risky=decision.risky, budget_capped=budget_capped)
        tracer.add("fallback", "Safe fallback answer", WARN, tried=tried, reason=reason)
        validation = self._validation(last_report, last_out, attempts)
        validation["fallback"] = {"reason": reason}
        return (
            ChatResponse(request.request_id, fallback_message(reason, self.settings.support_contact), decision.route,
                         decision.category, tier=tried[-1] if tried else None, tier_path=tried, confidence=best_conf,
                         escalations=max(0, len(tried) - 1), fallback=True,
                         reasons=reasons + ["fallback", f"fallback:{reason}"], validation=validation),
            False,
        )

    def _validation(self, report: ConfidenceReport | None, out: GuardrailResult | None, attempts: list[dict]) -> dict:
        v: dict = {"attempts": attempts}
        if report is not None:
            v["confidence"] = {**report.as_dict(), "threshold": self.settings.thresholds.confidence_accept,
                               "passed": report.score >= self.settings.thresholds.confidence_accept}
        if out is not None:
            v["output_guardrail"] = {"passed": out.passed, "reason": out.reason, "allow_cache": out.allow_cache}
        return v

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

    def clear_session(self, user_id: str | None, session_id: str) -> None:
        key = session_key(user_id, session_id)
        if key:
            self.memory.clear(key)

    def close(self) -> None:
        if self.pool is not None:
            self.pool.shutdown(wait=False)
