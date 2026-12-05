"""Cost accounting: per-call cost from real token usage, plus the docs/DESIGN.md section 6 planning formula."""

from __future__ import annotations

from dataclasses import dataclass

from ..core.config import CASE_PRESETS, MODEL_CATALOG, ModelSpec


def call_cost(spec: ModelSpec, input_tokens: int, cached_tokens: int, cache_write_tokens: int,
              output_tokens: int, reasoning_tokens: int = 0) -> float:
    """USD for one call. ``input_tokens`` excludes cached and cache-write tokens; reasoning is billed as output."""
    return (
        input_tokens * spec.input_rate
        + cached_tokens * spec.cache_read_rate
        + cache_write_tokens * spec.input_rate * spec.cache_write_multiplier
        + (output_tokens + reasoning_tokens) * spec.output_rate
    ) / 1_000_000


@dataclass
class TrafficAssumptions:
    """docs/DESIGN.md section 2. Replace with logged values once you have them."""

    static_tokens: int = 1024
    dynamic_tokens: int = 512
    output_tokens: int = 200
    cache_hit_rate: float = 0.90
    mix: tuple[float, float, float] = (0.5, 0.3, 0.1)  # M1, M2, M3; the remaining 10% skip the LLM
    overhead: float = 1.12
    monthly_requests: int = 24 * 50_000 + 7 * 250_000  # 2,950,000


def planned_request_cost(spec: ModelSpec, a: TrafficAssumptions = TrafficAssumptions()) -> float:
    hit = a.cache_hit_rate
    return (
        a.static_tokens * hit * spec.cache_read_rate
        # A cache miss rewrites the prefix: 1.25x input on Claude, plain input elsewhere.
        + a.static_tokens * (1 - hit) * spec.input_rate * spec.cache_write_multiplier
        + a.dynamic_tokens * spec.input_rate
        + a.output_tokens * spec.output_rate
    ) / 1_000_000


def planned_monthly_cost(case: str = "case1", a: TrafficAssumptions = TrafficAssumptions()) -> dict[str, float]:
    specs = [MODEL_CATALOG[CASE_PRESETS[case][t]] for t in ("M1", "M2", "M3")]
    per_tier = {
        spec.name: share * planned_request_cost(spec, a) * a.overhead * a.monthly_requests
        for spec, share in zip(specs, a.mix)
    }
    per_tier["total"] = sum(per_tier.values())
    return per_tier


def planned_simple_system_cost(model_key: str, a: TrafficAssumptions = TrafficAssumptions()) -> float:
    return planned_request_cost(MODEL_CATALOG[model_key], a) * a.monthly_requests
