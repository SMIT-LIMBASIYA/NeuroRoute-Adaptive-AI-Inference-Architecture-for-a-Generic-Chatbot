"""Tier selector and escalation policy."""

from __future__ import annotations

from ...core.config import TIERS, Settings
from ...core.schemas import Decision


def _rank(tier: str) -> int:
    return TIERS.index(tier)


class TierSelector:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def select(self, decision: Decision, ceiling: str | None = None) -> str:
        """Pick the starting tier. ``ceiling`` (from the daily budget guard) caps the result."""
        th = self.settings.thresholds
        if decision.complexity >= th.m3_complexity:
            tier = "M3"
        elif decision.complexity >= th.m2_complexity:
            tier = "M2"
        else:
            tier = "M1"
        floor = self.settings.category(decision.category).default_tier
        floor = max(floor, self.settings.category_tier_overrides.get(decision.category, "M1"), key=_rank)
        if decision.risky:
            floor = max(floor, "M2", key=_rank)
        tier = max(tier, floor, key=_rank)
        if self.settings.load_shedding and not decision.risky and tier != "M1":
            # Favor the cheaper tier under load; escalation still exists if confidence is low.
            tier = TIERS[_rank(tier) - 1]
        if ceiling is not None and _rank(tier) > _rank(self.effective_ceiling(decision, ceiling)):
            tier = self.effective_ceiling(decision, ceiling)
        return tier

    @staticmethod
    def effective_ceiling(decision: Decision, ceiling: str | None) -> str | None:
        """Risky questions (legal, medical, safety...) keep M2 even when the budget is exhausted."""
        if ceiling is not None and decision.risky:
            return max(ceiling, "M2", key=_rank)
        return ceiling

    @staticmethod
    def escalate(tried: list[str], ceiling: str | None = None) -> str | None:
        """Next tier above the highest one tried, never above ``ceiling``. The same model is never retried."""
        nxt = _rank(max(tried, key=_rank)) + 1
        if nxt >= len(TIERS) or (ceiling is not None and nxt > _rank(ceiling)):
            return None
        return TIERS[nxt]
