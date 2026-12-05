"""LLM judge for the RAG triad and correctness (any LLMClient; usually an OpenRouter model).

One call per answer returns all four scores, so judging 35 answers costs 35 small calls.
Use a judge model from a different family than the models being judged where you can.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..steps.step5_inference.llm import LLMClient, parse_json_reply

JUDGE_SYSTEM_PROMPT = """You grade a chatbot answer. Reply with JSON only:
{"context_relevance": 0-1, "groundedness": 0-1, "answer_relevance": 0-1, "correctness": 0-1, "note": "<10 words"}
context_relevance: how much of CONTEXT is about the QUESTION (1 = all of it is relevant).
groundedness: share of the ANSWER's claims supported by CONTEXT (1 = fully supported; an honest
  "I don't know" is fully grounded).
answer_relevance: how directly the ANSWER addresses every part of the QUESTION.
correctness: agreement of the ANSWER with the REFERENCE answer (1 = same facts; ignore wording).
"""


@dataclass
class JudgeScores:
    context_relevance: float | None
    groundedness: float | None
    answer_relevance: float | None
    correctness: float | None
    note: str = ""
    cost_usd: float = 0.0
    error: str | None = None


def _clip(value) -> float | None:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return None


class LLMJudge:
    def __init__(self, llm: LLMClient, max_context_chars: int = 6000) -> None:
        self.llm = llm
        self.max_context_chars = max_context_chars
        self.model = getattr(getattr(llm, "spec", None), "model_id", "judge")

    def score(self, question: str, answer: str, context: str, reference: str) -> JudgeScores:
        message = (f"QUESTION\n{question}\n\nCONTEXT\n{context[:self.max_context_chars] or '(none)'}\n\n"
                   f"REFERENCE\n{reference or '(none)'}\n\nANSWER\n{answer}")
        try:
            result = self.llm.complete(JUDGE_SYSTEM_PROMPT, message, max_tokens=200)
        except Exception as exc:  # a judge failure must not stop the evaluation
            return JudgeScores(None, None, None, None, error=f"{type(exc).__name__}: {exc}"[:200])
        try:
            data = parse_json_reply(result.text)
        except Exception:
            return JudgeScores(None, None, None, None, cost_usd=result.cost_usd, error="unparseable judge reply")
        return JudgeScores(_clip(data.get("context_relevance")), _clip(data.get("groundedness")),
                           _clip(data.get("answer_relevance")), _clip(data.get("correctness")),
                           str(data.get("note", ""))[:120], result.cost_usd)
