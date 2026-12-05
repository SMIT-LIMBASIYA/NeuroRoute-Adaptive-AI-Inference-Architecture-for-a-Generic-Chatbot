"""Per-request step tracing: how long each pipeline step took, what it decided, and whether it passed.

The trace is returned with every chat response (the frontend draws it as a timeline) and is
stored in ``request_logs.trace_json`` so the dashboard can show average time per step.
Steps may run in parallel threads, so recording is lock-protected and each step keeps its
start offset from the beginning of the request.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Iterator

# Status values the frontend colours: ok (green), hit (green), skip (grey), warn (amber), fail/blocked (red).
OK, HIT, SKIP, WARN, FAIL, BLOCKED = "ok", "hit", "skip", "warn", "fail", "blocked"


@dataclass
class StepTrace:
    step: str  # machine name, e.g. "retrieval" or "llm:M1"
    label: str  # human label shown in the UI
    status: str = OK
    start_ms: float = 0.0  # offset from request start
    ms: float = 0.0
    cost_usd: float = 0.0
    detail: dict[str, Any] = field(default_factory=dict)


class Tracer:
    def __init__(self) -> None:
        self._t0 = time.perf_counter()
        self._lock = threading.Lock()
        self.steps: list[StepTrace] = []

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000

    @contextmanager
    def step(self, step: str, label: str, **detail: Any) -> Iterator[StepTrace]:
        """Time a block. Set ``s.status`` / ``s.detail`` / ``s.cost_usd`` inside it; errors mark it failed."""
        trace = StepTrace(step, label, start_ms=round(self.elapsed_ms(), 2), detail=dict(detail))
        start = time.perf_counter()
        try:
            yield trace
        except Exception as exc:
            trace.status = FAIL
            trace.detail["error"] = f"{type(exc).__name__}: {exc}"
            raise
        finally:
            trace.ms = round((time.perf_counter() - start) * 1000, 2)
            with self._lock:
                self.steps.append(trace)

    def add(self, step: str, label: str, status: str = OK, **detail: Any) -> StepTrace:
        """Record an instant step (a decision with no measurable work)."""
        trace = StepTrace(step, label, status, start_ms=round(self.elapsed_ms(), 2), detail=dict(detail))
        with self._lock:
            self.steps.append(trace)
        return trace

    def as_list(self) -> list[dict[str, Any]]:
        with self._lock:
            ordered = sorted(self.steps, key=lambda s: s.start_ms)
        return [asdict(s) for s in ordered]
