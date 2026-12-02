"""Vercel AI Gateway decision client (POST /v1/decisions) for input & output guardrails."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


@dataclass
class DecisionOutcome:
    answers: dict[str, bool] = field(default_factory=dict)
    cost_usd: float = 0.0
    error: str | None = None


class DecisionClient(Protocol):
    def evaluate(self, text: str, questions: list[dict[str, str]]) -> DecisionOutcome: ...


def _extract_bool(entry: Any, threshold: float = 0.5) -> bool:
    if isinstance(entry, bool):
        return entry
    if isinstance(entry, (int, float)):
        return float(entry) >= threshold
    if isinstance(entry, dict):
        for key in ("value", "answer", "result", "supported"):
            if key in entry and isinstance(entry[key], bool):
                return entry[key]
        for key in ("probability", "score", "confidence", "value"):
            if key in entry and isinstance(entry[key], (int, float)):
                return float(entry[key]) >= threshold
    return False


class GatewayDecisionClient:
    """Calls Vercel AI Gateway ``POST https://ai-gateway.vercel.sh/v1/decisions``."""

    def __init__(
        self,
        api_key: str | None = None,
        model: str = "typesafe-ai/jev",
        base_url: str = "https://ai-gateway.vercel.sh/v1",
        timeout: float = 15.0,
        threshold: float = 0.5,
    ) -> None:
        import httpx  # optional dependency

        key = api_key or os.environ["AI_GATEWAY_API_KEY"]
        self.model = model
        self.threshold = threshold
        self._http = httpx.Client(
            base_url=base_url,
            timeout=timeout,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )

    def evaluate(self, text: str, questions: list[dict[str, str]]) -> DecisionOutcome:
        try:
            resp = self._http.post(
                "/decisions",
                json={"model": self.model, "input": text, "questions": questions},
            )
            resp.raise_for_status()
            body = resp.json()
        except Exception as exc:
            return DecisionOutcome(error=f"{type(exc).__name__}:{exc}")

        raw_answers = body.get("answers", [])
        parsed: dict[str, bool] = {}
        if isinstance(raw_answers, dict):
            for q in questions:
                name = q["name"]
                if name in raw_answers:
                    parsed[name] = _extract_bool(raw_answers[name], self.threshold)
        elif isinstance(raw_answers, list):
            for q, item in zip(questions, raw_answers):
                name = (item.get("name") if isinstance(item, dict) else None) or q["name"]
                parsed[name] = _extract_bool(item, self.threshold)

        gateway_meta = (body.get("provider_metadata") or {}).get("gateway") or {}
        cost = float(gateway_meta.get("cost") or (body.get("usage") or {}).get("cost") or 0.0)
        return DecisionOutcome(answers=parsed, cost_usd=cost)


class MockDecisionClient:
    """Deterministic offline decision client for tests."""

    def __init__(self, responder: Callable[[str, list[dict[str, str]]], dict[str, bool]]) -> None:
        self._responder = responder

    def evaluate(self, text: str, questions: list[dict[str, str]]) -> DecisionOutcome:
        return DecisionOutcome(answers=self._responder(text, questions))
