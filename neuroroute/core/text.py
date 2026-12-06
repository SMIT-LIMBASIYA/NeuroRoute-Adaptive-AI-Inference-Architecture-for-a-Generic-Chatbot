"""Small text helpers used by guardrails, confidence scoring and the mock models."""

from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9]+(?:'[a-z]+)?")

STOPWORDS = frozenset(
    """a an the and or but if then else of to in on at by for with from as is are was were be been being
    do does did doing have has had having i me my mine we our you your he she it its they them their this that
    these those what which who whom whose when where why how can could should would will shall may might must
    not no yes so than too very just about into over under again further once here there all any both each few
    more most other some such only own same s t don now please tell know want need get give am also
    isn aren wasn weren doesn didn hasn haven hadn won wouldn couldn shouldn
    explain describe summarize summarise list show outline detail details""".split()
)


def tokenize(text: str) -> list[str]:
    # Contractions and possessives keep their base word: "what's" -> "what", "team's" -> "team",
    # "don't" -> "don" (a stopword). Otherwise "team's" never matches "team".
    return [w.split("'", 1)[0] for w in _WORD.findall(text.lower())]


def content_words(text: str) -> set[str]:
    return {_stem(w) for w in tokenize(text) if w not in STOPWORDS and len(w) > 1}


def _stem(word: str) -> str:
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"  # "policies" -> "policy", "categories" -> "category"
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            word = word[: -len(suffix)]
            break
    # "close" / "closes" / "closed" / "closing" all become "clos".
    return word[:-1] if len(word) > 4 and word.endswith("e") else word


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip(" -\t") for p in parts if len(p.strip()) > 3]


def overlap(a: set[str], b: set[str]) -> float:
    """Share of ``a`` found in ``b``."""
    if not a:
        return 0.0
    return len(a & b) / len(a)


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)
