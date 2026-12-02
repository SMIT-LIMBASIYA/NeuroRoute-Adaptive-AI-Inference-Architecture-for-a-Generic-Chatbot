"""Shared core primitives: configuration, schemas, text utilities, and embeddings."""

from .config import CASE_PRESETS, DEFAULT_CATEGORIES, MODEL_CATALOG, TIERS, CategoryConfig, ModelSpec, Settings, Thresholds
from .embeddings import Embedder, HashingEmbedder, SentenceTransformerEmbedder, cosine
from .schemas import (
    ChatRequest,
    ChatResponse,
    Chunk,
    ConfidenceReport,
    Decision,
    GuardrailResult,
    LLMResult,
    Route,
    SQLResult,
    User,
    Visibility,
)

__all__ = [
    "CASE_PRESETS",
    "CategoryConfig",
    "ChatRequest",
    "ChatResponse",
    "Chunk",
    "ConfidenceReport",
    "DEFAULT_CATEGORIES",
    "Decision",
    "Embedder",
    "GuardrailResult",
    "HashingEmbedder",
    "LLMResult",
    "MODEL_CATALOG",
    "ModelSpec",
    "Route",
    "SQLResult",
    "SentenceTransformerEmbedder",
    "Settings",
    "TIERS",
    "Thresholds",
    "User",
    "Visibility",
    "cosine",
]
