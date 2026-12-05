"""Adaptive tuning: learn from ``request_logs`` and adjust routing settings.

Rules for now (docs/DESIGN.md: "later with a small classifier"):
* If M1 keeps failing for a category, start that category on M2.
* If users dislike cached answers, raise the direct-answer threshold T2.
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..core.config import Settings
from ..steps.step7_logging.logging_store import RequestLogStore


@dataclass
class TuningChange:
    kind: str
    target: str
    old: object
    new: object
    reason: str


class AdaptiveTuner:
    def __init__(self, settings: Settings, store: RequestLogStore, min_samples: int = 20,
                 m1_failure_limit: float = 0.4, cache_dislike_limit: float = 0.15,
                 t2_step: float = 0.01, t2_max: float = 0.98) -> None:
        self.settings = settings
        self.store = store
        self.min_samples = min_samples
        self.m1_failure_limit = m1_failure_limit
        self.cache_dislike_limit = cache_dislike_limit
        self.t2_step = t2_step
        self.t2_max = t2_max

    def run(self, window_seconds: float = 7 * 24 * 3600) -> list[TuningChange]:
        since = time.time() - window_seconds
        changes: list[TuningChange] = []
        for s in self.store.category_tier_stats(since):
            if s["m1_started"] < self.min_samples:
                continue
            rate = s["m1_failed"] / s["m1_started"]
            current = self.settings.category_tier_overrides.get(s["category"], "M1")
            if rate > self.m1_failure_limit and current == "M1":
                self.settings.category_tier_overrides[s["category"]] = "M2"
                changes.append(TuningChange("category_tier", s["category"], current, "M2",
                                            f"M1 escalated on {rate:.0%} of {s['m1_started']} requests"))
        rated, disliked = self.store.cache_feedback(since)
        if rated >= self.min_samples and disliked / rated > self.cache_dislike_limit:
            th = self.settings.thresholds
            new_t2 = min(self.t2_max, round(th.cache_t2 + self.t2_step, 4))
            if new_t2 != th.cache_t2:
                changes.append(TuningChange("cache_t2", "global", th.cache_t2, new_t2,
                                            f"{disliked}/{rated} cached answers rated negative"))
                th.cache_t2 = new_t2
        return changes
