"""Tier selector and escalation policy."""

from __future__ import annotations

from ...core.config import TIERS, Settings
from ...core.schemas import Decision


def _rank(tier: str) -> int:
    return TIERS.index(tier)


class TierSelector:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def select(self, decision: Decision) -> str:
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
        return tier

    @staticmethod
    def escalate(tried: list[str]) -> str | None:
        """Next tier above the highest one tried. The same model is never retried."""
        nxt = _rank(max(tried, key=_rank)) + 1
        return TIERS[nxt] if nxt < len(TIERS) else None
