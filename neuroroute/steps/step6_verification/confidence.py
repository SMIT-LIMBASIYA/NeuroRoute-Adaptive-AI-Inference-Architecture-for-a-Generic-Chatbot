"""Confidence check: retrieval strength, groundedness, question coverage, and a verifier for risky queries."""

from __future__ import annotations

import re

from ...core.schemas import Chunk, ConfidenceReport
from ...core.text import content_words, overlap
from ..step5_inference.llm import LLMClient, parse_json_reply
from ..step5_inference.prompts import VERIFIER_SYSTEM_PROMPT, build_user_message

HEDGE_PATTERNS = re.compile(
    r"\b(i don't have|i do not have|i'm not sure|i am not sure|not enough information|cannot find|"
    r"can't find|no information|unable to answer)\b",
    re.I,
)


class ConfidenceScorer:
    def __init__(self, verifier: LLMClient | None = None, retrieval_good: float = 0.5,
                 weights: tuple[float, float, float] = (0.2, 0.3, 0.5)) -> None:
        self.verifier = verifier
        self.retrieval_good = retrieval_good
        self.weights = weights
        self.last_verifier_cost = 0.0

    def retrieval_strength(self, chunks: list[Chunk], has_sql_rows: bool | None) -> float:
        if has_sql_rows is not None and not chunks:
            return 1.0 if has_sql_rows else 0.5
        if not chunks:
            return 0.0
        top = sorted((c.score for c in chunks), reverse=True)[:3]
        strength = min(1.0, top[0] / self.retrieval_good)
        if has_sql_rows:
            strength = max(strength, 0.8)
        return round(strength, 3)

    @staticmethod
    def coverage(question: str, answer_words: set[str]) -> float:
        """How much of the question the answer addresses: half word coverage, half its weakest part,
        so a multi-part question with one part ignored scores low."""
        parts = [content_words(p) for p in re.split(r"[,;?]|\band\b|\balso\b", question, flags=re.I)]
        parts = [p for p in parts if p]
        if not parts:
            return 0.0
        word_cov = overlap(set().union(*parts), answer_words)
        weakest = min(overlap(p, answer_words) for p in parts)
        return round(0.5 * word_cov + 0.5 * weakest, 3)

    def score(self, question: str, answer: str, context: str, chunks: list[Chunk],
              has_sql_rows: bool | None = None, use_verifier: bool = False) -> ConfidenceReport:
        self.last_verifier_cost = 0.0
        retrieval = self.retrieval_strength(chunks, has_sql_rows)
        answer_words = content_words(answer)
        grounded = overlap(answer_words, content_words(context)) if context.strip() else 0.0
        coverage = self.coverage(question, answer_words)
        w_r, w_g, w_c = self.weights
        score = w_r * retrieval + w_g * grounded + w_c * coverage
        hedged = bool(HEDGE_PATTERNS.search(answer))
        if hedged:
            score = min(score, 0.2)
        verifier_score, verifier_cost = None, 0.0
        if use_verifier and self.verifier is not None and not hedged:
            verifier_score, verifier_cost = self._verify(answer, context)
            self.last_verifier_cost = verifier_cost
            if verifier_score is not None:
                score = 0.5 * score + 0.5 * verifier_score
        return ConfidenceReport(round(score, 3), retrieval, round(grounded, 3), round(coverage, 3),
                                verifier_score, hedged, verifier_cost)

    def _verify(self, answer: str, context: str) -> tuple[float | None, float]:
        try:
            # The answer goes in the QUESTION slot: the verifier judges it against CONTEXT.
            result = self.verifier.complete(VERIFIER_SYSTEM_PROMPT, build_user_message(answer, context), 100)
        except Exception:
            return None, 0.0
        try:
            verdict = parse_json_reply(result.text)
            return float(verdict.get("score", 1.0 if verdict.get("supported") else 0.0)), result.cost_usd
        except Exception:
            return None, result.cost_usd
