"""Step 6: Confidence scoring, risky-query verification, and the safe fallback message."""

from .confidence import ConfidenceScorer
from .fallback import FALLBACK_MESSAGES, choose_fallback, fallback_message

__all__ = ["ConfidenceScorer", "FALLBACK_MESSAGES", "choose_fallback", "fallback_message"]
