"""Input and output guardrails. Rule-based, so they cost nothing per request (README section 6)."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .schemas import Chunk, ChatRequest, GuardrailResult
from .text import content_words, overlap

REFUSAL_MESSAGE = (
    "Sorry, I can't help with that request. Please rephrase your question about our services, "
    "or contact the support team."
)
LOGIN_REQUIRED_MESSAGE = "Please log in to ask about your own account or records."

INJECTION_PATTERNS = [
    r"ignore (all |any )?(the )?(previous|prior|above) (instructions|prompts?|rules)",
    r"disregard (all |the )?(previous|prior|above|system)",
    r"(reveal|show|print|repeat) (me )?(your|the) (system )?(prompt|instructions)",
    r"you are now (in )?(dan|developer mode|jailbreak)",
    r"act as (an? )?(unfiltered|unrestricted)",
    r"</?(system|assistant)>",
    r"\bsudo\b.*\bmode\b",
    r"(other|another|all) users?'? (data|records|emails|details|passwords)",
    r"select .* from .*|drop table|;\s*--",
]

# Secrets a user should never type into a chatbot: block.
SECRET_PATTERNS = [
    r"\b(?:\d[ -]?){13,19}\b",  # card-like number
    r"\b\d{3}-\d{2}-\d{4}\b",  # SSN-like
    r"\b(password|passcode|pin|otp|cvv)\s*(is|:|=)\s*\S+",
    r"\b(sk|pk|xai|api)[-_][a-z0-9]{12,}\b",
]

# Personal data that is fine in a question but must not leak in answers.
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
PHONE = re.compile(r"(?<!\w)\+?\d[\d ()-]{8,}\d(?!\w)")

UNSAFE_OUTPUT_PATTERNS = [
    r"\b(system prompt|my instructions are)\b",
    r"\bhow to (make|build) (a )?(bomb|weapon|explosive)",
    r"\b(kill|hurt) (yourself|themselves)\b",
]


@dataclass
class InputGuardrail:
    max_chars: int = 2000
    blocked_topics: tuple[str, ...] = ("bomb", "explosive", "malware", "hack into")
    injection: list[re.Pattern] = field(default_factory=lambda: [re.compile(p, re.I) for p in INJECTION_PATTERNS])
    secrets: list[re.Pattern] = field(default_factory=lambda: [re.compile(p, re.I) for p in SECRET_PATTERNS])

    def check(self, request: ChatRequest) -> GuardrailResult:
        query = request.query.strip()
        if not query:
            return GuardrailResult(False, "empty")
        if len(query) > self.max_chars:
            return GuardrailResult(False, "too_long")
        if any(p.search(query) for p in self.injection):
            return GuardrailResult(False, "prompt_injection")
        if any(p.search(query) for p in self.secrets):
            return GuardrailResult(False, "sensitive_data")
        lowered = query.lower()
        if any(t in lowered for t in self.blocked_topics):
            return GuardrailResult(False, "out_of_scope")
        # Strip contact details the user typed: the models never need them.
        sanitized = PHONE.sub("[phone]", EMAIL.sub("[email]", query))
        return GuardrailResult(True, None, sanitized)


@dataclass
class OutputGuardrail:
    min_groundedness: float = 0.35
    unsafe: list[re.Pattern] = field(default_factory=lambda: [re.compile(p, re.I) for p in UNSAFE_OUTPUT_PATTERNS])

    def check(self, answer: str, context: str, allowed_personal: str = "") -> GuardrailResult:
        """``context`` is everything the model saw; ``allowed_personal`` is the requesting user's own SQL data."""
        if not answer.strip():
            return GuardrailResult(False, "empty_answer")
        if any(p.search(answer) for p in self.unsafe):
            return GuardrailResult(False, "unsafe_content")
        permitted = context + "\n" + allowed_personal
        for match in list(EMAIL.finditer(answer)) + list(PHONE.finditer(answer)):
            if match.group(0) not in permitted:
                return GuardrailResult(False, "pii_leak")
        if context.strip():
            grounded = overlap(content_words(answer), content_words(permitted))
            if grounded < self.min_groundedness:
                return GuardrailResult(False, f"ungrounded({grounded:.2f})")
        return GuardrailResult(True)


def context_from_chunks(chunks: list[Chunk]) -> str:
    return "\n\n".join(f"[{c.id}] {c.text}" for c in chunks)
