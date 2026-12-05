"""Model clients for the three tiers, the router and the verifier.

* ``AnthropicLLM`` - Claude (Haiku 5.5 for M1, router and verifier) through the official SDK, with
  ``cache_control`` on the static system prefix.
* ``GrokLLM`` - xAI Grok (M2 / M3) over its REST chat-completions endpoint with ``x-grok-conv-id``
  so its automatic prompt cache can match the prefix.
* ``MockLLM`` - deterministic offline model for tests and demos. Stronger tiers combine more
  context sentences, so weak tiers fail the confidence check on multi-part questions and escalate.
"""

from __future__ import annotations

import json
import os
import time
from typing import Callable, Protocol

from ...core.config import ModelSpec
from ...core.schemas import LLMResult
from ...core.text import content_words, estimate_tokens, overlap, split_sentences
from ...ops.cost import call_cost
from .prompts import parse_user_message


class LLMClient(Protocol):
    spec: ModelSpec

    def complete(self, system: str, user_message: str, max_tokens: int = 400,
                 conversation_id: str | None = None) -> LLMResult: ...


class AnthropicLLM:
    def __init__(self, spec: ModelSpec, effort: str = "low", client=None) -> None:
        import anthropic  # optional dependency

        self.spec = spec
        self._effort = effort
        self._client = client or anthropic.Anthropic()

    def complete(self, system, user_message, max_tokens=400, conversation_id=None) -> LLMResult:
        start = time.perf_counter()
        response = self._client.messages.create(
            model=self.spec.model_id,
            max_tokens=max_tokens,
            # Static prefix first and marked for caching; everything per-request goes in the user turn.
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user_message}],
            output_config={"effort": self._effort},
        )
        latency = (time.perf_counter() - start) * 1000
        refused = response.stop_reason == "refusal"
        text = "" if refused else "".join(b.text for b in response.content if b.type == "text")
        u = response.usage
        cached = u.cache_read_input_tokens or 0
        written = u.cache_creation_input_tokens or 0
        result = LLMResult(text=text, model=self.spec.name, input_tokens=u.input_tokens, cached_tokens=cached,
                           cache_write_tokens=written, output_tokens=u.output_tokens, latency_ms=latency,
                           refused=refused)
        result.cost_usd = call_cost(self.spec, result.input_tokens, cached, written, result.output_tokens)
        return result


class GrokLLM:
    def __init__(self, spec: ModelSpec, api_key: str | None = None, base_url: str = "https://api.x.ai/v1",
                 timeout: float = 60.0) -> None:
        import httpx  # optional dependency

        self.spec = spec
        key = api_key or os.environ["XAI_API_KEY"]
        self._http = httpx.Client(base_url=base_url, timeout=timeout,
                                  headers={"Authorization": f"Bearer {key}"})

    def complete(self, system, user_message, max_tokens=400, conversation_id=None) -> LLMResult:
        headers = {"x-grok-conv-id": conversation_id} if conversation_id else {}
        start = time.perf_counter()
        resp = self._http.post("/chat/completions", headers=headers, json={
            "model": self.spec.model_id,
            "max_tokens": max_tokens,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user_message}],
        })
        resp.raise_for_status()
        latency = (time.perf_counter() - start) * 1000
        body = resp.json()
        text = body["choices"][0]["message"].get("content") or ""
        usage = body.get("usage", {})
        prompt = usage.get("prompt_tokens", 0)
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0
        completion = usage.get("completion_tokens", 0)
        # If total_tokens shows reasoning already counted inside completion_tokens, don't bill it twice.
        total = usage.get("total_tokens", prompt + completion + reasoning)
        visible_output = completion - reasoning if total == prompt + completion and completion >= reasoning \
            else completion
        result = LLMResult(text=text, model=self.spec.name, input_tokens=max(0, prompt - cached),
                           cached_tokens=cached, output_tokens=visible_output, reasoning_tokens=reasoning,
                           latency_ms=latency)
        result.cost_usd = call_cost(self.spec, result.input_tokens, cached, 0, visible_output, reasoning)
        return result


class GeminiLLM:
    """Gemini (Case 2 M2) over the generateContent REST endpoint. Implicit caching is automatic."""

    def __init__(self, spec: ModelSpec, api_key: str | None = None,
                 base_url: str = "https://generativelanguage.googleapis.com/v1beta", timeout: float = 60.0) -> None:
        import httpx  # optional dependency

        self.spec = spec
        key = api_key or os.environ["GEMINI_API_KEY"]
        self._http = httpx.Client(base_url=base_url, timeout=timeout, headers={"x-goog-api-key": key})

    def complete(self, system, user_message, max_tokens=400, conversation_id=None) -> LLMResult:
        start = time.perf_counter()
        payload = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user_message}]}],
            "generationConfig": {"maxOutputTokens": max_tokens},
        }
        resp = None
        for attempt in range(3):
            resp = self._http.post(f"/models/{self.spec.model_id}:generateContent", json=payload)
            if resp.status_code not in (429, 503) or attempt == 2:
                break
            time.sleep(1.0 * (attempt + 1))
        resp.raise_for_status()
        latency = (time.perf_counter() - start) * 1000
        body = resp.json()
        candidates = body.get("candidates") or []
        parts = candidates[0].get("content", {}).get("parts", []) if candidates else []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        usage = body.get("usageMetadata", {})
        cached = usage.get("cachedContentTokenCount", 0)
        prompt = usage.get("promptTokenCount", 0)
        output = usage.get("candidatesTokenCount", 0)
        thoughts = usage.get("thoughtsTokenCount", 0)
        result = LLMResult(text=text, model=self.spec.name, input_tokens=max(0, prompt - cached), cached_tokens=cached,
                           output_tokens=output, reasoning_tokens=thoughts, latency_ms=latency,
                           refused=not candidates)
        result.cost_usd = call_cost(self.spec, result.input_tokens, cached, 0, output, thoughts)
        return result


class OpenRouterLLM:
    """OpenRouter over its OpenAI-compatible chat-completions endpoint."""

    def __init__(self, spec: ModelSpec, api_key: str | None = None,
                 base_url: str = "https://openrouter.ai/api/v1", timeout: float = 60.0) -> None:
        import httpx  # optional dependency

        self.spec = spec
        key = api_key or os.environ["OPENROUTER_API_KEY"]
        self._http = httpx.Client(base_url=base_url, timeout=timeout,
                                  headers={"Authorization": f"Bearer {key}"})

    def complete(self, system, user_message, max_tokens=400, conversation_id=None) -> LLMResult:
        start = time.perf_counter()
        resp = self._http.post("/chat/completions", json={
            "model": self.spec.model_id,
            "max_tokens": max(max_tokens, 1024),
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user_message}],
        })
        resp.raise_for_status()
        latency = (time.perf_counter() - start) * 1000
        body = resp.json()
        text = body["choices"][0]["message"].get("content") or ""
        usage = body.get("usage", {})
        prompt = usage.get("prompt_tokens", 0)
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0) or 0
        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens", 0) or 0
        completion = usage.get("completion_tokens", 0)
        result = LLMResult(text=text, model=self.spec.model_id, input_tokens=max(0, prompt - cached),
                           cached_tokens=cached, output_tokens=completion, reasoning_tokens=reasoning,
                           latency_ms=latency)
        result.cost_usd = float(usage["cost"]) if "cost" in usage else call_cost(
            self.spec, result.input_tokens, cached, 0, completion, reasoning
        )
        return result


def build_llm(spec: ModelSpec, effort: str = "low") -> LLMClient:
    """Real client for a model spec, chosen by provider."""
    if spec.provider == "anthropic":
        return AnthropicLLM(spec, effort=effort)
    if spec.provider == "xai":
        return GrokLLM(spec)
    if spec.provider == "google":
        return GeminiLLM(spec)
    if spec.provider == "openrouter":
        return OpenRouterLLM(spec)
    raise NotImplementedError(f"No client for provider {spec.provider!r}; add one in neuroroute/steps/step5_inference/llm.py")


Responder = Callable[[str, str], str]


class MockLLM:
    """Offline extractive model. ``max_sentences`` stands in for model strength."""

    HEDGE = "I don't have that information in the material I can see. Please contact the support team."

    def __init__(self, spec: ModelSpec, max_sentences: int = 1, latency_ms: float = 50.0,
                 responder: Responder | None = None) -> None:
        self.spec = spec
        self.max_sentences = max_sentences
        self.latency_ms = latency_ms
        self._responder = responder
        self._cached_prefixes: set[str] = set()
        self.calls = 0

    def complete(self, system, user_message, max_tokens=400, conversation_id=None) -> LLMResult:
        self.calls += 1
        text = self._responder(system, user_message) if self._responder else self._answer(user_message)
        static = estimate_tokens(system)
        cacheable = static >= self.spec.min_cache_prefix_tokens
        if cacheable and system in self._cached_prefixes:
            cached, written, fresh = static, 0, 0
        elif cacheable:
            self._cached_prefixes.add(system)
            cached, written, fresh = 0, static if self.spec.cache_write_multiplier > 1 else 0, \
                0 if self.spec.cache_write_multiplier > 1 else static
        else:
            cached, written, fresh = 0, 0, static
        inp = fresh + estimate_tokens(user_message)
        out = estimate_tokens(text)
        result = LLMResult(text=text, model=self.spec.name, input_tokens=inp, cached_tokens=cached,
                           cache_write_tokens=written, output_tokens=out, latency_ms=self.latency_ms)
        result.cost_usd = call_cost(self.spec, inp, cached, written, out)
        return result

    def _answer(self, user_message: str) -> str:
        sections = parse_user_message(user_message)
        question = sections.get("QUESTION", user_message)
        context = sections.get("CONTEXT", "")
        # A rules-rewritten follow-up ends with "(context: topic words)": like a real model, treat
        # those words as background and rank sentences by what is actually being asked.
        own, _, background = question.partition("(context:")
        q_words = content_words(own)
        bg_words = content_words(background) - q_words
        ranked = []
        for sentence in split_sentences(context):
            clean = sentence.split("] ", 1)[-1] if sentence.startswith("[") else sentence
            if clean.startswith("[") or clean.isupper():  # section headers, not content
                continue
            words = content_words(clean)
            score = overlap(q_words, words) + (0.25 * overlap(bg_words, words) if bg_words else 0.0)
            if score > 0:
                ranked.append((score, clean))
        if not ranked:
            return self.HEDGE
        ranked.sort(key=lambda x: x[0], reverse=True)
        picked = []
        for _, sentence in ranked:
            if sentence not in picked:
                picked.append(sentence)
            if len(picked) >= self.max_sentences:
                break
        return " ".join(s if s.endswith((".", "!", "?")) else s + "." for s in picked)


def mock_router_responder(categories: list[str]) -> Responder:
    """Heuristic JSON the offline router 'model' returns for ambiguous requests."""

    def respond(system: str, user_message: str) -> str:
        q = parse_user_message(user_message).get("QUESTION", user_message).lower()
        personal = any(w in q for w in (" my ", " i ", " me ", "mine")) or q.startswith(("my ", "i "))
        public = any(w in q for w in ("policy", "rule", "event", "how", "what", "when", "where"))
        route = "mixed" if personal and public else "personal" if personal else "public"
        category = next((c for c in categories if c in q), "general")
        risky = any(w in q for w in ("legal", "appeal", "complaint", "harass", "disciplin", "refund"))
        return json.dumps({"route": route, "complexity": min(1.0, len(q.split()) / 40), "risky": risky,
                           "category": category})

    return respond


def mock_verifier_responder() -> Responder:
    def respond(system: str, user_message: str) -> str:
        sections = parse_user_message(user_message)
        answer = sections.get("QUESTION", "")  # verifier puts the answer in QUESTION
        score = overlap(content_words(answer), content_words(sections.get("CONTEXT", "")))
        return json.dumps({"supported": score >= 0.6, "score": round(score, 3)})

    return respond


def parse_json_reply(text: str) -> dict:
    """Pull the first JSON object out of a model reply."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise ValueError("no JSON object in reply")
    return json.loads(text[start:end + 1])
