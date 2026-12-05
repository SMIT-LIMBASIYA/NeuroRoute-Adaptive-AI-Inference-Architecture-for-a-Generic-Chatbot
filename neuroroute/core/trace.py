"""Per-request step tracing: how long each pipeline step took, what it decided, and whether it passed.

The trace is returned with every chat response (the frontend draws it as a flow and a timeline)
and is stored in ``request_logs.trace_json`` so the dashboard can show average time per step.
Steps may run in parallel threads, so recording is lock-protected and each step keeps its
start offset from the beginning of the request. An optional listener gets an event when each
step starts and ends; ``/chat/stream`` uses it to show the flow live.
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Iterator

StepListener = Callable[[dict[str, Any]], None]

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
    group: str | None = None  # steps started together share a group ("p1", "p2", ...)
    lane: int | None = None  # which parallel lane of that group this step runs in


class Tracer:
    def __init__(self, listener: StepListener | None = None) -> None:
        self._t0 = time.perf_counter()
        self._lock = threading.Lock()
        self._listener = listener
        self._planned: dict[str, tuple[str, int]] = {}
        self._groups = 0
        self.steps: list[StepTrace] = []

    def elapsed_ms(self) -> float:
        return (time.perf_counter() - self._t0) * 1000

    def parallel(self, *lanes: list[str]) -> None:
        """Declare, before starting them, steps that run at the same time; each lane runs its steps in
        order. The UI draws them side by side even when they finish too fast to overlap on the clock."""
        with self._lock:
            self._groups += 1
            for i, lane in enumerate(lanes):
                for name in lane:
                    self._planned[name] = (f"p{self._groups}", i)

    def _new(self, step: str, label: str, status: str, detail: dict[str, Any]) -> StepTrace:
        with self._lock:
            group, lane = self._planned.pop(step, (None, None))
        return StepTrace(step, label, status, start_ms=round(self.elapsed_ms(), 2), detail=dict(detail),
                         group=group, lane=lane)

    def _emit(self, kind: str, trace: StepTrace) -> None:
        """Tell the listener a step started (``ms`` is None) or ended. A broken listener never fails the request."""
        if self._listener is None:
            return
        event = {"type": kind, **asdict(trace)}
        if kind == "step_start":
            event["ms"] = None
        try:
            self._listener(event)
        except Exception:
            pass

    @contextmanager
    def step(self, step: str, label: str, **detail: Any) -> Iterator[StepTrace]:
        """Time a block. Set ``s.status`` / ``s.detail`` / ``s.cost_usd`` inside it; errors mark it failed."""
        trace = self._new(step, label, OK, detail)
        self._emit("step_start", trace)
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
            self._emit("step_end", trace)

    def add(self, step: str, label: str, status: str = OK, **detail: Any) -> StepTrace:
        """Record an instant step (a decision with no measurable work)."""
        trace = self._new(step, label, status, detail)
        with self._lock:
            self.steps.append(trace)
        self._emit("step_end", trace)
        return trace

    def as_list(self) -> list[dict[str, Any]]:
        with self._lock:
            ordered = sorted(self.steps, key=lambda s: s.start_ms)
        return [asdict(s) for s in ordered]
