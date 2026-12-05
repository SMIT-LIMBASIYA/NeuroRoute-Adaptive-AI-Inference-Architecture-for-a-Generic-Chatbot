"""Known-spike handling: cache pre-loading, load shedding and per-user rate limiting.

Read replicas and server scaling (steps 2 and 3 in docs/DESIGN.md) are infrastructure, configured in
docker-compose / your deployment, not here.
"""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from typing import Callable


@dataclass
class FAQ:
    question: str
    answer: str
    category: str
    sources: tuple[str, ...] = ()


class RateLimiter:
    """Sliding-window limiter: at most ``limit`` requests per user per ``window`` seconds."""

    def __init__(self, limit: int, window: float = 60.0, clock: Callable[[], float] = time.monotonic) -> None:
        self.limit = limit
        self.window = window
        self._clock = clock
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self._clock()
        with self._lock:
            q = self._hits[key]
            while q and now - q[0] >= self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            return True
