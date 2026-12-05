"""Shared users and a small helper for the offline tests."""

from __future__ import annotations

from neuroroute import ChatRequest, User

ASHA = User("u1", "member", authenticated=True)  # demo member with event registrations and tickets
BEN = User("u2", "member", authenticated=True)  # another member: must never see Asha's records
VISITOR = User(None)  # not logged in


def ask(nr, query, user=VISITOR, session_id=None):
    return nr.handle(ChatRequest(query, user, session_id=session_id))
