"""Safe fallback answers that say WHY no answer was given, so the user knows what to do next.

The pipeline falls back after the models fail, refuse, or stay below the confidence threshold
(max 2 escalations). ``choose_fallback`` looks at what happened and picks one reason; each reason
has its own message. The reason is also added to the response (``fallback:<reason>``) and the log.
"""

from __future__ import annotations

from ...core.schemas import ConfidenceReport
from ...core.text import content_words
from .confidence import SLOT_WORDS, _question_parts

FALLBACK_MESSAGES: dict[str, str] = {
    "unavailable": ("The AI service is temporarily unavailable, so I couldn't answer just now. Please try again "
                    "in a minute; if it keeps happening, contact {support}."),
    "refused": "I can't help with that request. If you think this is a mistake, please contact {support}.",
    "unverified": ("I drafted an answer, but it did not pass my accuracy and safety checks, so I won't show it. "
                   "Please rephrase your question, or contact {support}."),
    "no_records": ("I couldn't find any matching records on your account. If you expected to see something "
                   "here, please contact {support} and they can check it for you."),
    "not_found": ("I couldn't find this in NeuroRoute's documents, so I won't guess. Try rephrasing, or ask about "
                  "policies, events, onboarding, support or your account. For anything else, please contact "
                  "{support}."),
    "partial": ("I could only find part of what you asked in NeuroRoute's documents. Try asking each part as a "
                "separate question, or contact {support} for the rest."),
    "sensitive": ("This is a sensitive policy, legal or safety question, and I couldn't confirm an exact answer "
                  "from NeuroRoute's documents. Please contact {support} or the responsible NeuroRoute office "
                  "for an authoritative answer."),
    "budget_limited": ("Today's AI budget limit stopped me from asking a stronger model, and the answer I had "
                       "wasn't reliable enough. Please try again later, or contact {support}."),
    "low_confidence": ("I found related information but couldn't confirm an accurate answer, so I won't guess. "
                       "Try asking more specifically (for example, name the policy or event), or contact "
                       "{support}."),
}

_NO_ANSWER = {"error", "refused"}


def fallback_message(reason: str, support: str) -> str:
    template = FALLBACK_MESSAGES.get(reason, FALLBACK_MESSAGES["low_confidence"])
    return template.format(support=support)


def _parts_found(question: str, context: str) -> list[bool]:
    """Per question part: are all its topic words somewhere in the context? ("parking" never is.)"""
    ctx = content_words(context)
    found = []
    for part in _question_parts(question):
        topic = (part - SLOT_WORDS) or part
        found.append(topic <= ctx)
    return found


def choose_fallback(*, outcomes: list[str], report: ConfidenceReport | None, question: str, context: str,
                    personal: bool, no_records: bool, risky: bool, budget_capped: bool) -> str:
    """Pick the reason for a fallback, most specific first.

    ``outcomes``: each model attempt's outcome ("error", "refused", "low_confidence", "output_guardrail:..").
    ``report``: confidence of the last answer that was scored. ``no_records``: a personal SQL lookup
    returned no rows. ``budget_capped``: the daily budget ceiling stopped escalation to a stronger tier.
    """
    answered = [o for o in outcomes if o not in _NO_ANSWER]
    if not answered:
        return "refused" if "refused" in outcomes else "unavailable"
    if answered[-1].startswith("output_guardrail"):
        return "unverified"
    if personal and no_records:
        return "no_records"
    found = _parts_found(question, context)
    if (not context.strip() or report is None or report.hedged or report.coverage == 0
            or (found and not any(found))):
        return "not_found"
    if len(found) > 1 and not all(found):
        return "partial"
    if risky:
        return "sensitive"
    if budget_capped:
        return "budget_limited"
    return "low_confidence"
