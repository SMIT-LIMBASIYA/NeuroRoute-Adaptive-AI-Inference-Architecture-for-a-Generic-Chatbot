"""Configuration: model prices, tier presets (Case 1 / Case 2), thresholds and request categories.

Prices are USD per 1M tokens and come from docs/DESIGN.md section 5. Re-check them before
committing to a budget: they change often.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class ModelSpec:
    """One priced model. ``cache_write_multiplier`` applies to tokens written to the prompt cache."""

    name: str
    provider: str  # "anthropic" | "xai" | "google" | "openai"
    model_id: str
    input_rate: float
    cache_read_rate: float
    output_rate: float
    cache_write_multiplier: float = 1.0
    min_cache_prefix_tokens: int = 0


# docs/DESIGN.md section 5. model_id values for non-Anthropic models are best guesses;
# override them with NEUROROUTE_M*_MODEL_ID env vars if your provider names differ.
MODEL_CATALOG: dict[str, ModelSpec] = {
    "haiku-5.5": ModelSpec("Haiku 5.5", "anthropic", "claude-haiku-5-5", 0.10, 0.01, 0.50, 1.25, 512),
    "sonnet-5.5": ModelSpec("Sonnet 5.5", "anthropic", "claude-sonnet-5-5", 2.00, 0.10, 10.0, 1.25, 1024),
    "opus-5.5": ModelSpec("Opus 5.5", "anthropic", "claude-opus-5-5", 4.00, 0.20, 20.0, 1.25, 1024),
    "gpt-6-luna": ModelSpec("GPT-6 Luna", "openai", "gpt-6-luna", 0.20, 0.02, 1.00, 1.0, 1024),
    "gpt-6.1-terra": ModelSpec("GPT-6.1 Terra", "openai", "gpt-6.1-terra", 2.00, 0.10, 10.0, 1.0, 1024),
    "gpt-6.1-sol": ModelSpec("GPT-6.1 Sol", "openai", "gpt-6.1-sol", 4.00, 0.20, 20.0, 1.0, 1024),
    "grok-4.1-fast": ModelSpec("Grok 4.1 Fast", "xai", "grok-4.1-fast", 0.20, 0.05, 0.50),
    "grok-4.3": ModelSpec("Grok 4.3", "xai", "grok-4.3", 1.25, 0.20, 2.50),
    "grok-4.7": ModelSpec("Grok 4.7", "xai", "grok-4.7", 2.00, 0.50, 6.00),
    "gemini-3.5-flash-lite": ModelSpec("Gemini 3.5 Flash-Lite", "google", "gemini-3.5-flash-lite", 0.30, 0.03, 2.50),
    "gemini-3.8-flash": ModelSpec("Gemini 3.8 Flash", "google", "gemini-3.8-flash", 1.50, 0.075, 7.50),
    "gemini-3.1-pro": ModelSpec("Gemini 3.1 Pro Preview", "google", "gemini-3.1-pro-preview", 2.00, 0.20, 12.0),
}

TIERS = ("M1", "M2", "M3")

CASE_PRESETS: dict[str, dict[str, str]] = {
    "case1": {"M1": "haiku-5.5", "M2": "grok-4.3", "M3": "grok-4.7"},
    "case2": {"M1": "haiku-5.5", "M2": "gemini-3.8-flash", "M3": "grok-4.7"},
}


@dataclass
class Thresholds:
    # Semantic cache: >= T2 answer directly, T1..T2 use as a hint, < T1 ignore.
    cache_t1: float = 0.80
    cache_t2: float = 0.92
    # Confidence needed to accept an answer without escalating.
    confidence_accept: float = 0.70
    # Confidence needed before an answer may be written to the shared cache.
    confidence_cache_write: float = 0.75
    max_escalations: int = 2
    # Tier selection boundaries on the 0..1 complexity score.
    m2_complexity: float = 0.35
    m3_complexity: float = 0.70
    # JEV calls the small router LLM when its rule margin is below this.
    jev_ambiguity_margin: float = 0.15
    # Minimum share of answer content words that must appear in the context (output guardrail).
    min_groundedness: float = 0.35


@dataclass
class CategoryConfig:
    """Request categories are configuration rows, not separate systems (docs/DESIGN.md section 4)."""

    name: str
    ttl_seconds: int
    default_tier: str = "M1"
    keywords: tuple[str, ...] = ()
    risky: bool = False


DEFAULT_CATEGORIES: list[CategoryConfig] = [
    CategoryConfig("policies", 7 * 24 * 3600, "M1", ("policy", "policies", "rule", "rules", "allowed", "leave", "refund", "privacy", "conduct")),
    CategoryConfig("events", 6 * 3600, "M1", ("event", "events", "schedule", "venue", "registration", "register", "ticket", "festival", "conference", "workshop")),
    CategoryConfig("onboarding", 14 * 24 * 3600, "M1", ("onboarding", "new", "joining", "setup", "account", "orientation", "getting started", "first day")),
    CategoryConfig("support", 24 * 3600, "M1", ("support", "help", "issue", "problem", "contact", "ticket")),
    CategoryConfig("legal", 24 * 3600, "M2", ("legal", "lawsuit", "contract", "liability", "appeal", "disciplinary", "harassment", "complaint"), risky=True),
    CategoryConfig("general", 24 * 3600, "M1", ()),
]


@dataclass
class Settings:
    case: str = "case1"
    tier_models: dict[str, ModelSpec] = field(default_factory=dict)
    router_model: ModelSpec = MODEL_CATALOG["haiku-5.5"]
    verifier_model: ModelSpec = MODEL_CATALOG["haiku-5.5"]
    thresholds: Thresholds = field(default_factory=Thresholds)
    categories: dict[str, CategoryConfig] = field(default_factory=dict)
    retrieval_top_k: int = 5  # chunks given to the model, after reranking
    retrieval_candidates: int = 20  # chunks fetched from the vector DB for the reranker to choose from
    reranker: str = "lexical"  # lexical | cross-encoder | none
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    # Conversation memory (step 2).
    memory_turns: int = 6  # turns kept per session
    memory_prompt_turns: int = 3  # most recent turns shown to the model as HISTORY
    memory_ttl_seconds: int = 30 * 60
    # Daily LLM budget (0 = no cap). Past soft_ratio the top tier is capped at M2; past 100% at M1.
    daily_budget_usd: float = 0.0
    budget_soft_ratio: float = 0.8
    # Run independent steps (cache lookup / retrieval, SQL / retrieval, verifier / output check) in parallel.
    parallel_steps: bool = True
    chunk_size: int = 120
    chunk_overlap: int = 20
    max_output_tokens: int = 400
    embedding_dim: int = 384
    # Spike handling (docs/DESIGN.md "Handling known traffic spikes").
    load_shedding: bool = False
    load_shedding_cache_delta: float = 0.03
    rate_limit_per_minute: int = 30
    # Overrides written by the adaptive tuner: category -> minimum tier.
    category_tier_overrides: dict[str, str] = field(default_factory=dict)
    support_contact: str = "the support team"

    def __post_init__(self) -> None:
        if not self.tier_models:
            self.tier_models = {t: MODEL_CATALOG[k] for t, k in CASE_PRESETS[self.case].items()}
        if not self.categories:
            self.categories = {c.name: c for c in DEFAULT_CATEGORIES}

    def category(self, name: str | None) -> CategoryConfig:
        return self.categories.get(name or "general", self.categories["general"])

    def effective_cache_thresholds(self) -> tuple[float, float]:
        """Under load shedding accept slightly less similar cache entries so more traffic skips the LLM."""
        t1, t2 = self.thresholds.cache_t1, self.thresholds.cache_t2
        if self.load_shedding:
            d = self.load_shedding_cache_delta
            return max(0.0, t1 - d), max(0.0, t2 - d)
        return t1, t2

    @classmethod
    def from_env(cls) -> "Settings":
        case = os.getenv("NEUROROUTE_CASE", "case1")
        settings = cls(case=case)
        for tier in TIERS:
            override = os.getenv(f"NEUROROUTE_{tier}_MODEL_ID")
            if override:
                settings.tier_models[tier] = replace(settings.tier_models[tier], model_id=override)
        th = settings.thresholds
        th.cache_t1 = float(os.getenv("NEUROROUTE_CACHE_T1", th.cache_t1))
        th.cache_t2 = float(os.getenv("NEUROROUTE_CACHE_T2", th.cache_t2))
        th.confidence_accept = float(os.getenv("NEUROROUTE_CONFIDENCE_ACCEPT", th.confidence_accept))
        settings.retrieval_top_k = int(os.getenv("NEUROROUTE_TOP_K", settings.retrieval_top_k))
        settings.retrieval_candidates = int(os.getenv("NEUROROUTE_CANDIDATES", settings.retrieval_candidates))
        settings.reranker = os.getenv("NEUROROUTE_RERANKER", settings.reranker)
        settings.reranker_model = os.getenv("NEUROROUTE_RERANKER_MODEL", settings.reranker_model)
        settings.memory_turns = int(os.getenv("NEUROROUTE_MEMORY_TURNS", settings.memory_turns))
        settings.daily_budget_usd = float(os.getenv("NEUROROUTE_DAILY_BUDGET_USD", settings.daily_budget_usd))
        settings.parallel_steps = os.getenv("NEUROROUTE_PARALLEL", "1").lower() not in ("0", "false")
        settings.chunk_size = int(os.getenv("NEUROROUTE_CHUNK_SIZE", settings.chunk_size))
        settings.chunk_overlap = int(os.getenv("NEUROROUTE_CHUNK_OVERLAP", settings.chunk_overlap))
        settings.support_contact = os.getenv("NEUROROUTE_SUPPORT_CONTACT", settings.support_contact)
        return settings
