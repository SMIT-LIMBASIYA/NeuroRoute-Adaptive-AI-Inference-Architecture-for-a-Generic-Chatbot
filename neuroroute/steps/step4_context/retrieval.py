"""Knowledge-base retrieval (Qdrant in production, in-memory for tests).

Search is filtered by category and by the visibility scopes the user is allowed to see.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from ...core.embeddings import Embedder, cosine
from ...core.schemas import Chunk


@dataclass
class Document:
    id: str
    text: str
    category: str = "general"
    visibility: str = "public"
    source: str | None = None


class Retriever(Protocol):
    def search(self, query: str, top_k: int, visibility: list[str],
               categories: list[str] | None = None, vector: list[float] | None = None) -> list[Chunk]: ...
    # ``vector`` lets the pipeline embed the query once and share it with the cache lookup.

    def upsert(self, documents: list[Document]) -> None: ...


def chunk_text(text: str, max_words: int = 120, overlap_words: int = 20) -> list[str]:
    words = text.split()
    if len(words) <= max_words:
        return [text]
    chunks, start = [], 0
    while start < len(words):
        chunks.append(" ".join(words[start:start + max_words]))
        start += max_words - overlap_words
    return chunks


class InMemoryVectorStore:
    def __init__(self, embedder: Embedder, chunk_size: int = 120, chunk_overlap: int = 20) -> None:
        self._embedder = embedder
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._items: dict[str, tuple[Document, list[float]]] = {}

    def upsert(self, documents: list[Document]) -> None:
        for doc in documents:
            for i, piece in enumerate(chunk_text(doc.text, self._chunk_size, self._chunk_overlap)):
                chunk_id = doc.id if i == 0 else f"{doc.id}#{i}"
                part = Document(chunk_id, piece, doc.category, doc.visibility, doc.source or doc.id)
                self._items[chunk_id] = (part, self._embedder.embed(piece))

    def search(self, query, top_k, visibility, categories=None, vector=None) -> list[Chunk]:
        qv = vector if vector is not None else self._embedder.embed(query)
        scored = []
        for doc, vec in self._items.values():
            if doc.visibility not in visibility:
                continue
            if categories and doc.category not in categories:
                continue
            scored.append(Chunk(doc.id, doc.text, cosine(qv, vec), doc.category, doc.visibility, doc.source))
        scored.sort(key=lambda c: c.score, reverse=True)
        return scored[:top_k]

    def __len__(self) -> int:
        return len(self._items)


class QdrantRetriever:
    def __init__(self, embedder: Embedder, url: str = "http://localhost:6333",
                 collection: str = "knowledge_base", api_key: str | None = None,
                 chunk_size: int = 120, chunk_overlap: int = 20) -> None:
        from qdrant_client import QdrantClient, models  # optional dependency

        self._models = models
        self._client = QdrantClient(url=url, api_key=api_key)
        self._embedder = embedder
        self._collection = collection
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap
        self._ensure_collection()

    def _ensure_collection(self) -> None:
        if not self._client.collection_exists(self._collection):
            self._client.create_collection(
                self._collection,
                vectors_config=self._models.VectorParams(size=self._embedder.dim, distance=self._models.Distance.COSINE),
            )
        for field in ("visibility", "category"):
            self._client.create_payload_index(
                collection_name=self._collection,
                field_name=field,
                field_schema=self._models.PayloadSchemaType.KEYWORD,
            )

    def reset_collection(self) -> None:
        """Delete the Qdrant collection and recreate it with fresh payload indexes."""
        if self._client.collection_exists(self._collection):
            self._client.delete_collection(self._collection)
        self._ensure_collection()

    def upsert(self, documents: list[Document]) -> None:
        import uuid

        points = []
        for doc in documents:
            for i, piece in enumerate(chunk_text(doc.text, self._chunk_size, self._chunk_overlap)):
                chunk_id = doc.id if i == 0 else f"{doc.id}#{i}"
                points.append(self._models.PointStruct(
                    id=str(uuid.uuid5(uuid.NAMESPACE_URL, chunk_id)),
                    vector=self._embedder.embed(piece),
                    payload={"chunk_id": chunk_id, "text": piece, "category": doc.category,
                             "visibility": doc.visibility, "source": doc.source or doc.id},
                ))
        if points:
            self._client.upsert(self._collection, points=points)

    def search(self, query, top_k, visibility, categories=None, vector=None) -> list[Chunk]:
        m = self._models
        must = [m.FieldCondition(key="visibility", match=m.MatchAny(any=visibility))]
        if categories:
            must.append(m.FieldCondition(key="category", match=m.MatchAny(any=categories)))
        result = self._client.query_points(
            self._collection, query=vector if vector is not None else self._embedder.embed(query), limit=top_k,
            query_filter=m.Filter(must=must), with_payload=True,
        )
        return [
            Chunk(p.payload["chunk_id"], p.payload["text"], float(p.score), p.payload.get("category", "general"),
                  p.payload.get("visibility", "public"), p.payload.get("source"))
            for p in result.points
        ]
