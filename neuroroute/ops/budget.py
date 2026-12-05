"""Daily budget cap: past a spend limit, favour cheaper tiers.

Levels (``daily_budget_usd`` = 0 turns the guard off):

* ``normal`` - spend below ``soft_ratio`` x limit: tiers are chosen as usual.
* ``soft``   - spend at or above ``soft_ratio`` x limit: the highest tier is capped at M2.
* ``hard``   - spend at or above the limit: everything is capped at M1 (cache hits still cost nothing).

The guard keeps a running total for the current UTC day. At startup (and at each day change)
it reloads the day's spend from ``request_logs`` so a restart does not reset the cap.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Callable

OFF, NORMAL, SOFT, HARD = "off", "normal", "soft", "hard"
CEILING = {OFF: None, NORMAL: None, SOFT: "M2", HARD: "M1"}


def utc_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def day_start(ts: float) -> float:
    d = datetime.fromtimestamp(ts, tz=timezone.utc)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


class BudgetGuard:
    def __init__(self, daily_usd: float = 0.0, soft_ratio: float = 0.8,
                 spent_since: Callable[[float], float] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.daily_usd = daily_usd
        self.soft_ratio = soft_ratio
        self._spent_since = spent_since
        self._clock = clock
        self._lock = threading.Lock()
        self._day = ""
        self._spent = 0.0

    def _roll(self) -> None:
        now = self._clock()
        today = utc_day(now)
        if today != self._day:
            self._day = today
            self._spent = self._spent_since(day_start(now)) if self._spent_since else 0.0

    def add(self, usd: float) -> None:
        if usd <= 0:
            return
        with self._lock:
            self._roll()
            self._spent += usd

    def spent_today(self) -> float:
        with self._lock:
            self._roll()
            return self._spent

    def level(self) -> str:
        if self.daily_usd <= 0:
            return OFF
        ratio = self.spent_today() / self.daily_usd
        if ratio >= 1.0:
            return HARD
        if ratio >= self.soft_ratio:
            return SOFT
        return NORMAL

    def ceiling(self) -> str | None:
        """Highest tier allowed right now, or None for no cap."""
        return CEILING[self.level()]

    def status(self) -> dict:
        spent = self.spent_today()
        level = self.level()
        return {
            "day": self._day, "limit_usd": self.daily_usd, "spent_usd": round(spent, 6),
            "used_ratio": round(spent / self.daily_usd, 4) if self.daily_usd > 0 else None,
            "level": level, "tier_ceiling": CEILING[level], "soft_ratio": self.soft_ratio,
        }
