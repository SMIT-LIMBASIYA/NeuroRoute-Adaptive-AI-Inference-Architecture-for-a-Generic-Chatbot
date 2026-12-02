"""SQL tool for personal / record questions.

Every query is a fixed, parameterized template scoped to the requesting user's id. The model
never writes SQL and only sees the columns a template selects. Results never enter the shared cache.
Works with any DB-API connection: sqlite3 (``?`` placeholders) or psycopg (``%s``).
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from typing import Any, Callable

from ...core.schemas import SQLResult


@dataclass(frozen=True)
class SQLIntent:
    name: str
    patterns: tuple[str, ...]
    sql: str  # use {p} as the placeholder; it is replaced per driver
    template: Callable[[list[dict]], str] | None = None  # direct answer, no LLM


def _fmt_registrations(rows: list[dict]) -> str:
    if not rows:
        return "You have no event registrations."
    items = "; ".join(f"{r['event_name']} on {r['event_date']} ({r['status']})" for r in rows)
    return f"Your event registrations: {items}."


def _fmt_tickets(rows: list[dict]) -> str:
    if not rows:
        return "You have no support tickets."
    items = "; ".join(f"#{r['ticket_id']} '{r['subject']}' is {r['status']}" for r in rows)
    return f"Your support tickets: {items}."


def _fmt_profile(rows: list[dict]) -> str:
    if not rows:
        return "I couldn't find your profile."
    r = rows[0]
    return f"Your account: {r['full_name']}, member type {r['member_type']}, joined {r['joined_on']}."


DEFAULT_INTENTS: list[SQLIntent] = [
    SQLIntent(
        "event_registrations",
        (r"\bmy (event )?(registration|registrations|bookings?|events?)\b", r"\b(am i|i am|i'm) registered\b",
         r"\bwhich events\b.*\b(i|me)\b", r"\bregistered for\b"),
        "SELECT e.name AS event_name, e.event_date, r.status FROM event_registrations r "
        "JOIN events e ON e.id = r.event_id WHERE r.user_id = {p} ORDER BY e.event_date",
        _fmt_registrations,
    ),
    SQLIntent(
        "support_tickets",
        (r"\bmy (support )?(tickets?|requests?|complaints?|cases?)\b", r"\bstatus of my\b"),
        "SELECT id AS ticket_id, subject, status, updated_at FROM support_tickets "
        "WHERE user_id = {p} ORDER BY updated_at DESC LIMIT 5",
        _fmt_tickets,
    ),
    SQLIntent(
        "profile",
        (r"\bmy (account|profile) (details|info)\b", r"\bmy member(ship)? (type|status|details)\b",
         r"\bwhen did i join\b"),
        "SELECT full_name, member_type, joined_on FROM users WHERE id = {p}",
        _fmt_profile,
    ),
]


class SQLTool:
    def __init__(self, connection: Any, intents: list[SQLIntent] | None = None, paramstyle: str = "qmark") -> None:
        self._conn = connection
        self._lock = threading.Lock()
        self._intents = intents or DEFAULT_INTENTS
        self._placeholder = "?" if paramstyle == "qmark" else "%s"
        self._compiled = [(i, [re.compile(p, re.I) for p in i.patterns]) for i in self._intents]

    def match_intents(self, query: str) -> list[SQLIntent]:
        return [intent for intent, pats in self._compiled if any(p.search(query) for p in pats)]

    def has_intent(self, query: str) -> bool:
        return bool(self.match_intents(query))

    def run(self, intent: SQLIntent, user_id: str) -> SQLResult:
        sql = intent.sql.format(p=self._placeholder)
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(sql, (user_id,))
                cols = [d[0] for d in cur.description]
                rows = [dict(zip(cols, row)) for row in cur.fetchall()]
            finally:
                cur.close()
        direct = intent.template(rows) if intent.template else None
        return SQLResult(intent.name, rows, direct)

    def answer(self, query: str, user_id: str) -> list[SQLResult]:
        return [self.run(i, user_id) for i in self.match_intents(query)]
