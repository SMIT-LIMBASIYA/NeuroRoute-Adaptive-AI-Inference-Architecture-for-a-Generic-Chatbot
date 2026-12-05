"""Golden dataset: questions with the documents that should be retrieved and facts the answer must contain."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from ..core.schemas import User

DATASET_DIR = Path(__file__).with_name("datasets")
DEFAULT_DATASET = DATASET_DIR / "golden_set.json"

# Test users. "u1" exists in the demo database (and in sql/schema.sql seed data).
USERS = {
    None: User(None),
    "u1": User("u1", "member", authenticated=True),
    "u2": User("u2", "member", authenticated=True),
    "staff": User("staff1", "staff", authenticated=True),
}

# Types whose answers come from the knowledge base (retrieval and RAG-triad metrics apply).
KB_TYPES = {"public", "multi_part", "risky", "followup", "mixed"}


@dataclass
class GoldenItem:
    id: str
    type: str
    question: str
    expected_routes: list[str]
    relevant_docs: list[str] = field(default_factory=list)
    must_include: list[str] = field(default_factory=list)
    must_not_include: list[str] = field(default_factory=list)
    reference_answer: str = ""
    history: list[str] = field(default_factory=list)  # earlier questions in the same chat session
    user: str | None = None

    @property
    def as_user(self) -> User:
        return USERS.get(self.user, USERS[None])

    @property
    def uses_kb(self) -> bool:
        return self.type in KB_TYPES and bool(self.relevant_docs)


def load_dataset(path: Path | str = DEFAULT_DATASET) -> tuple[str, list[GoldenItem]]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    fields = set(GoldenItem.__dataclass_fields__)
    items = [GoldenItem(**{k: v for k, v in raw.items() if k in fields}) for raw in data["items"]]
    return data.get("name", Path(path).stem), items


def list_datasets() -> list[str]:
    return sorted(p.stem for p in DATASET_DIR.glob("*.json"))
