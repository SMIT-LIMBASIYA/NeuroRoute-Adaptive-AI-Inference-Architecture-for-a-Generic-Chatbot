"""Follow-up resolution: turn "and what about refunds?" into a question that stands on its own.

Routing, the cache and retrieval all work on the standalone question, so a follow-up finds the
same documents a full question would. Rules run first (free); when a small rewriter model is
configured it rewrites detected follow-ups properly, and the rules remain the fallback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ...core.text import STOPWORDS, tokenize
from ..step5_inference.llm import LLMClient
from .memory import Turn

FOLLOWUP_START = re.compile(
    r"^\s*(and|also|but|so|then|or|plus|what about|how about|what if|and if|same for|ok and|okay and)\b", re.I)
BACK_REFERENCE = re.compile(r"\b(it|its|that|this|those|these|they|them|their|there|one|ones|same)\b", re.I)
# A short question that starts like a full question ("When is the Annual Summit?") is not a fragment.
QUESTION_START = re.compile(
    r"^\s*(who|what|when|where|why|how|which|is|are|am|can|could|do|does|did|will|would|should|may|tell|list|show)\b",
    re.I)

REWRITE_SYSTEM_PROMPT = """You rewrite a user's follow-up question so it can be understood without the
conversation. Use the HISTORY only to fill in what the follow-up refers to. Keep the user's wording and
intent, keep "my"/"I" if the user used them, and do not answer the question.
Reply with the rewritten question only, on one line."""


@dataclass
class Resolution:
    standalone: str
    is_followup: bool
    method: str  # none | rules | llm
    cost_usd: float = 0.0


def _content_tokens(text: str) -> list[str]:
    return [w for w in tokenize(text) if w not in STOPWORDS and len(w) > 2]


class FollowUpResolver:
    def __init__(self, rewriter: LLMClient | None = None, max_words_for_reference: int = 8) -> None:
        self.rewriter = rewriter
        self.max_words_for_reference = max_words_for_reference

    def is_followup(self, question: str, history: list[Turn]) -> bool:
        if not history:
            return False
        words = _content_tokens(question)
        if FOLLOWUP_START.search(question):
            return True
        if BACK_REFERENCE.search(question) and len(words) <= self.max_words_for_reference:
            return True
        return len(words) <= 2 and not QUESTION_START.search(question)  # "price?", "for non-members?"

    def resolve(self, question: str, history: list[Turn]) -> Resolution:
        if not self.is_followup(question, history):
            return Resolution(question, False, "none")
        if self.rewriter is not None:
            try:
                return self._rewrite_with_llm(question, history)
            except Exception:
                pass  # a rewriter failure must never fail the request: use the rules
        return Resolution(self._rewrite_with_rules(question, history), True, "rules")

    @staticmethod
    def _rewrite_with_rules(question: str, history: list[Turn]) -> str:
        """Append the previous question's topic words, which is enough for routing and retrieval."""
        last = history[-1].standalone.replace("(context:", " ")  # chain topics, not the marker word
        own = set(_content_tokens(question))
        topic: list[str] = []
        for word in _content_tokens(last):
            if word not in own and word not in topic:
                topic.append(word)
        clean = FOLLOWUP_START.sub("", question).strip(" ,") or question
        return f"{clean} (context: {' '.join(topic[:8])})" if topic else clean

    def _rewrite_with_llm(self, question: str, history: list[Turn]) -> Resolution:
        lines = []
        for turn in history[-3:]:
            lines.append(f"User: {turn.standalone}")
            lines.append(f"Assistant: {turn.answer[:300]}")
        message = "HISTORY\n" + "\n".join(lines) + f"\n\nFOLLOW-UP\n{question}"
        result = self.rewriter.complete(REWRITE_SYSTEM_PROMPT, message, max_tokens=120)
        text = result.text.strip().splitlines()[0].strip().strip('"') if result.text.strip() else ""
        if not text or len(text) > 400:
            return Resolution(self._rewrite_with_rules(question, history), True, "rules", result.cost_usd)
        return Resolution(text, True, "llm", result.cost_usd)


def history_for_prompt(history: list[Turn], turns: int = 3, max_chars: int = 400) -> str | None:
    """Recent turns for the model's HISTORY section (after the cached static prefix)."""
    if not history:
        return None
    lines = []
    for turn in history[-turns:]:
        lines.append(f"User: {turn.standalone}")
        answer = turn.answer if len(turn.answer) <= max_chars else turn.answer[:max_chars] + "..."
        lines.append(f"Assistant: {answer}")
    return "\n".join(lines)
