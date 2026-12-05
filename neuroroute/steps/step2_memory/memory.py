"""Conversation memory: the last few turns of each chat session.

Sessions are keyed by user id + session id, so one user can never read another user's history
even if they guess a session id. Memory is private to the session and never enters the shared
answer cache. In-memory storage for one server; Redis when several API servers share sessions.
"""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from dataclasses import asdict, dataclass, field
from typing import Callable, Protocol


@dataclass
class Turn:
    question: str  # what the user typed
    standalone: str  # the question after follow-up rewriting
    answer: str
    route: str
    category: str
    sources: list[str] = field(default_factory=list)
    personal: bool = False  # True when the answer used the user's own records
    created_at: float = field(default_factory=time.time)


def session_key(user_id: str | None, session_id: str | None) -> str | None:
    if not session_id:
        return None
    return f"{user_id or 'anonymous'}:{session_id}"


class ConversationMemory(Protocol):
    def history(self, key: str) -> list[Turn]: ...

    def append(self, key: str, turn: Turn) -> None: ...

    def clear(self, key: str) -> None: ...


class InMemoryConversationMemory:
    def __init__(self, max_turns: int = 6, ttl_seconds: int = 1800, max_sessions: int = 10_000,
                 clock: Callable[[], float] = time.time) -> None:
        self.max_turns = max_turns
        self.ttl_seconds = ttl_seconds
        self.max_sessions = max_sessions
        self._clock = clock
        self._sessions: OrderedDict[str, tuple[float, list[Turn]]] = OrderedDict()
        self._lock = threading.Lock()

    def history(self, key: str) -> list[Turn]:
        with self._lock:
            item = self._sessions.get(key)
            if item is None:
                return []
            touched, turns = item
            if self._clock() - touched > self.ttl_seconds:
                del self._sessions[key]
                return []
            return list(turns)

    def append(self, key: str, turn: Turn) -> None:
        with self._lock:
            _, turns = self._sessions.pop(key, (0.0, []))
            turns = (turns + [turn])[-self.max_turns:]
            self._sessions[key] = (self._clock(), turns)
            while len(self._sessions) > self.max_sessions:  # drop the least recently used session
                self._sessions.popitem(last=False)

    def clear(self, key: str) -> None:
        with self._lock:
            self._sessions.pop(key, None)


class RedisConversationMemory:
    """One Redis list per session, trimmed to ``max_turns`` and expiring after ``ttl_seconds`` idle."""

    def __init__(self, url: str = "redis://localhost:6379/0", max_turns: int = 6, ttl_seconds: int = 1800,
                 prefix: str = "nr:memory") -> None:
        import redis  # optional dependency

        self._r = redis.Redis.from_url(url, decode_responses=True)
        self.max_turns = max_turns
        self.ttl_seconds = ttl_seconds
        self._prefix = prefix

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{key}"

    def history(self, key: str) -> list[Turn]:
        return [Turn(**json.loads(raw)) for raw in self._r.lrange(self._key(key), 0, -1)]

    def append(self, key: str, turn: Turn) -> None:
        k = self._key(key)
        pipe = self._r.pipeline()
        pipe.rpush(k, json.dumps(asdict(turn)))
        pipe.ltrim(k, -self.max_turns, -1)
        pipe.expire(k, self.ttl_seconds)
        pipe.execute()

    def clear(self, key: str) -> None:
        self._r.delete(self._key(key))
