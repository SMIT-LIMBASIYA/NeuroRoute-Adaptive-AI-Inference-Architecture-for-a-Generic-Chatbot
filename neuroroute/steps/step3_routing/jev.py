"""JEV decision engine: decides personal vs public vs mixed, complexity, risk and category.

Cheap rules run first. Only when the rules are unsure (small margin between personal and public
signals, or no signal at all) does it make one small-model call (Haiku 5.5) for a JSON verdict.
"""

from __future__ import annotations

import re

from ...core.config import Settings
from ...core.schemas import Decision, Route
from ...core.text import tokenize
from ..step4_context.sql_tool import SQLTool
from ..step5_inference.llm import LLMClient, parse_json_reply
from ..step5_inference.prompts import ROUTER_SYSTEM_PROMPT, build_user_message

PERSONAL_PATTERNS = [re.compile(p, re.I) for p in (
    r"\bmy\b", r"\bmine\b", r"\bam i\b", r"\bdid i\b", r"\bhave i\b", r"\bi'm\b", r"\bi am\b",
    r"\bme\b", r"\bi (registered|signed|booked|applied|joined|submitted)\b",
)]
KNOWLEDGE_PATTERNS = [re.compile(p, re.I) for p in (
    r"\bpolicy\b", r"\bpolicies\b", r"\brules?\b", r"\ballowed\b", r"\beligib", r"\bhow (do|does|can|to)\b",
    r"\bwhat (is|are|happens)\b", r"\bwhen (is|are|does)\b", r"\bwhere (is|are|do)\b", r"\bdeadline\b",
    r"\bschedule\b", r"\brequirements?\b", r"\bprocess\b",
)]
REASONING_MARKERS = (
    "why", "explain", "compare", "difference", "versus", "vs", "pros", "cons", "should i", "step by step",
    "what happens if", "implications", "trade-off", "tradeoff", "evaluate", "recommend", "best way",
)
# Knowledge signals strong enough that a records question also needs the KB (mixed -> agentic).
MIXED_KNOWLEDGE_PATTERNS = [re.compile(p, re.I) for p in (
    r"\bpolic(y|ies)\b", r"\brules?\b", r"\ballowed\b", r"\beligib", r"\bdeadline\b", r"\brequirements?\b",
    r"\bprocess\b", r"\bcan i\b", r"\bwhat happens\b",
    # How-to and change requests about a record: "how do I change my email?" needs the KB's steps,
    # not just the current value.
    r"\bhow (do|can|should) i\b", r"\b(change|update|edit|correct|delete|remove|reset)\s+my\b",
)]
RISK_TERMS = (
    "legal", "lawsuit", "appeal", "disciplinary", "harassment", "complaint", "medical", "injury", "refund",
    "fraud", "security breach", "discrimination", "terminate", "termination", "liability", "safety",
)


class JEVDecisionEngine:
    def __init__(self, settings: Settings, sql_tool: SQLTool | None = None, router_llm: LLMClient | None = None) -> None:
        self.settings = settings
        self.sql_tool = sql_tool
        self.router_llm = router_llm

    # --- rule features -------------------------------------------------------------------------
    def _category(self, q: str) -> str:
        best, best_hits = "general", 0
        for cat in self.settings.categories.values():
            hits = sum(1 for k in cat.keywords if re.search(rf"\b{re.escape(k)}\b", q))
            if hits > best_hits:
                best, best_hits = cat.name, hits
        return best

    @staticmethod
    def complexity(q: str) -> float:
        words = tokenize(q)
        score = 0.1 + min(0.3, len(words) / 60)
        score += 0.15 * sum(1 for m in REASONING_MARKERS if re.search(rf"\b{re.escape(m)}\b", q))
        score += 0.1 * max(0, q.count("?") - 1)
        score += 0.08 * len(re.findall(r"\b(and also|as well as|in addition|and then)\b", q))
        return round(min(1.0, score), 3)

    def decide(self, query: str) -> Decision:
        q = query.lower()
        reasons: list[str] = []
        sql_hit = bool(self.sql_tool and self.sql_tool.has_intent(q))
        personal = sum(1 for p in PERSONAL_PATTERNS if p.search(q)) + (2 if sql_hit else 0)
        knowledge = sum(1 for p in KNOWLEDGE_PATTERNS if p.search(q))
        category = self._category(q)
        complexity = self.complexity(q)
        risky = self.settings.category(category).risky or any(t in q for t in RISK_TERMS)
        if sql_hit:
            reasons.append("sql_intent")

        p_norm, k_norm = min(1.0, personal / 3), min(1.0, knowledge / 2)
        if sql_hit and any(p.search(q) for p in MIXED_KNOWLEDGE_PATTERNS):
            route, is_personal = Route.AGENTIC, True
            reasons.append("mixed: records + knowledge")
        elif sql_hit or (p_norm > 0 and k_norm == 0 and personal >= 2):
            route, is_personal = Route.SQL, True
            reasons.append("personal")
        else:
            route, is_personal = Route.RAG, False
            reasons.append("public")

        margin = abs(p_norm - k_norm)
        unsure = (not sql_hit and personal > 0 and margin < self.settings.thresholds.jev_ambiguity_margin) or \
                 (personal == 0 and knowledge == 0 and category == "general")
        decision = Decision(route, is_personal, complexity, risky, category, reasons)
        if unsure and self.router_llm is not None:
            decision = self._ask_router(query, decision)
        if risky:
            decision.reasons.append("risky")
        return decision

    # --- small-model fallback ------------------------------------------------------------------
    def _ask_router(self, query: str, rule_decision: Decision) -> Decision:
        system = ROUTER_SYSTEM_PROMPT.replace("CATEGORY_LIST", ", ".join(self.settings.categories))
        try:
            result = self.router_llm.complete(system, build_user_message(query, ""), max_tokens=100)
            verdict = parse_json_reply(result.text)
        except Exception as exc:  # router failure must never break a request: keep the rule decision
            rule_decision.reasons.append(f"router_error:{type(exc).__name__}")
            return rule_decision
        route_name = verdict.get("route", "public")
        is_personal = route_name in ("personal", "mixed")
        route = {"personal": Route.SQL, "mixed": Route.AGENTIC}.get(route_name, Route.RAG)
        if is_personal and not (self.sql_tool and self.sql_tool.has_intent(query)):
            # The router thinks it is personal but no SQL template matches: answer from the KB instead.
            route, is_personal = Route.RAG, False
        category = verdict.get("category") if verdict.get("category") in self.settings.categories else rule_decision.category
        complexity = max(rule_decision.complexity, float(verdict.get("complexity", 0)))
        decision = Decision(route, is_personal, round(min(1.0, complexity), 3),
                            rule_decision.risky or bool(verdict.get("risky")), category,
                            rule_decision.reasons + [f"router_llm:{route_name}"], used_router_llm=True,
                            router_cost_usd=result.cost_usd)
        return decision
