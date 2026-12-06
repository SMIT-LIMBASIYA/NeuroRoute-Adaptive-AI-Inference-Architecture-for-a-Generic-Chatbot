"""Confidence check: retrieval strength, groundedness, question coverage, and a verifier for risky queries."""

from __future__ import annotations

import re

from ...core.schemas import Chunk, ConfidenceReport
from ...core.text import content_words, overlap, split_sentences
from ..step5_inference.llm import LLMClient, parse_json_reply
from ..step5_inference.prompts import VERIFIER_SYSTEM_PROMPT, build_user_message

HEDGE_PATTERNS = re.compile(
    r"\b(i don't have|i do not have|i'm not sure|i am not sure|not enough information|cannot find|"
    r"can't find|no information|unable to answer)\b",
    re.I,
)

# Passage ids like "[policy-refund]" are citations, not answer content.
CITATION = re.compile(r"\[[^\]\n]{1,80}\]")

_CALENDAR = (r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|january|february|march|april|may|june|july|august|"
             r"september|october|november|december")
_NUMBER = re.compile(
    r"\d|[$€£₹]|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|"
    r"fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|dozen|free)\b", re.I)
_TEMPORAL = re.compile(
    rf"\b\d{{1,2}}[:.]\d{{2}}\b|\b\d{{1,2}}\s?(?:am|pm)\b|\b(?:{_CALENDAR})\b|\bweek(?:day|end)s?\b|\bnoon\b|"
    r"\bmidnight\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}(?:st|nd|rd|th)\b", re.I)
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
_PHONE = re.compile(r"\+?\d[\d ()-]{6,}\d")
_NOT_A_NAME = re.compile(rf"^(?:{_CALENDAR}|i)$", re.I)


def _has_proper_noun(text: str) -> bool:
    """A capitalised word after the first word of a sentence: "The company is NeuroRoute Collective"."""
    for sentence in split_sentences(text):
        words = re.findall(r"[A-Za-z][\w'-]*", sentence)
        if any(w[0].isupper() and not _NOT_A_NAME.match(w) for w in words[1:]):
            return True
    return False


# Question words that name the KIND of value asked for. A correct answer gives the value ("NeuroRoute
# Collective", "forty", "9:00 to 17:00") instead of repeating the word, so the word counts as covered
# when the answer holds a value of that kind - but only if the answer is on the question's topic.
ANSWER_TYPES = (
    (frozenset(content_words("name names named called title")), _has_proper_noun),
    (frozenset(content_words("many much number count cost costs price prices fee fees amount")),
     lambda a: bool(_NUMBER.search(a))),
    (frozenset(content_words("hour hours time times timing open opening date dates day days deadline")),
     lambda a: bool(_TEMPORAL.search(a))),
    (frozenset(content_words("email mail")), lambda a: bool(_EMAIL.search(a))),
    (frozenset(content_words("phone telephone")), lambda a: bool(_PHONE.search(a))),
)
SLOT_WORDS = frozenset().union(*(slots for slots, _ in ANSWER_TYPES))

QUESTION_PARTS = re.compile(r"[,;?]|\band\b|\balso\b", re.I)


def _question_parts(question: str) -> list[set[str]]:
    return [p for p in (content_words(part) for part in QUESTION_PARTS.split(question)) if p]


def _coverage_score(parts: list[set[str]], covered: list[set[str]]) -> float:
    """Half the share of question words covered, half the weakest part's share."""
    if not parts:
        return 0.0
    hit = set().union(*(part & got for part, got in zip(parts, covered)))
    word_cov = len(hit) / len(set().union(*parts))
    weakest = min(overlap(part, got) for part, got in zip(parts, covered))
    return round(0.5 * word_cov + 0.5 * weakest, 3)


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
        so a multi-part question with one part ignored scores low. Plain word matching; ``score`` uses
        ``answer_coverage``, which also understands answers that give the value asked for."""
        parts = _question_parts(question)
        return _coverage_score(parts, [answer_words] * len(parts))

    @staticmethod
    def _context_sentences(context: str) -> list[set[str]]:
        return [content_words(CITATION.sub(" ", s)) for s in split_sentences(context)] if context.strip() else []

    @staticmethod
    def _restated(words: set[str], context_sentences: list[set[str]], min_share: float = 0.6) -> set[str]:
        """Words of the context sentence that an answer sentence restates, if it restates one. Answers
        often drop the subject ("It is NeuroRoute Collective"); the sentence they came from still
        names it ("Organization Name: NeuroRoute Collective")."""
        if len(words) < 2 or not context_sentences:
            return set()
        best = max(context_sentences, key=lambda s: len(words & s))
        return best if len(words & best) >= 2 and overlap(words, best) >= min_share else set()

    @classmethod
    def answer_coverage(cls, question: str, answer: str, context: str = "") -> float:
        """Like ``coverage``, but a question word also counts as covered when it is said in the context
        sentence the answer restates, or - for words like "name", "how many", "hours" - when an answer
        sentence on that part's topic holds a value of that kind. Per part, so in "when are workshops,
        what do they cost, and how many seats?" a price does not answer "how many seats". The value's
        sentence must be mostly about that part: "pause for up to three months" does not answer
        "how much notice is needed for a membership pause request?"."""
        answer = CITATION.sub(" ", answer)
        ctx_sentences = cls._context_sentences(context)
        sentences = []
        for text in split_sentences(answer):
            words = content_words(text)
            sentences.append((words | cls._restated(words, ctx_sentences), text))
        said = set().union(*(words for words, _ in sentences))
        parts = _question_parts(question)
        question_topic = set().union(*parts) - SLOT_WORDS
        covered = []
        for part in parts:
            got = said & part
            topic = (part - SLOT_WORDS) or question_topic
            for slots, has_value in ANSWER_TYPES:
                wanted = part & slots
                if wanted and any(overlap(topic, words) >= 0.5 and has_value(text) for words, text in sentences):
                    got |= wanted
            covered.append(got)
        return _coverage_score(parts, covered)

    def score(self, question: str, answer: str, context: str, chunks: list[Chunk],
              has_sql_rows: bool | None = None, use_verifier: bool = False) -> ConfidenceReport:
        self.last_verifier_cost = 0.0
        retrieval = self.retrieval_strength(chunks, has_sql_rows)
        answer_words = content_words(answer)
        grounded = overlap(answer_words, content_words(context)) if context.strip() else 0.0
        coverage = self.answer_coverage(question, answer, context)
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
