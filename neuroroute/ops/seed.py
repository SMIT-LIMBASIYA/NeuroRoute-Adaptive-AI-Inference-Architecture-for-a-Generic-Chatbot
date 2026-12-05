"""Seed Qdrant (knowledge base + docs/kb/*.md) and optionally Redis (event FAQs) from .env.

Usage:
    python -m neuroroute.ops.seed
    python -m neuroroute.ops.seed --reset --with-faqs
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from ..core.config import Settings
from ..core.embeddings import HashingEmbedder, SentenceTransformerEmbedder
from ..steps.step4_context.cache import RedisSemanticCache
from ..steps.step4_context.retrieval import Document, QdrantRetriever, chunk_text
from .sample_data import EVENT_FAQS, KNOWLEDGE_BASE

KB_FILE_CATEGORIES = {
    "01_company_general.md": "general",
    "02_policies.md": "policies",
    "03_events.md": "events",
    "04_onboarding.md": "onboarding",
    "05_support.md": "support",
    "06_legal_conduct.md": "legal",
}


def load_dotenv(path: Path = Path(".env")) -> None:
    """Minimal .env loader using only the standard library."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_KB_DIR = PROJECT_ROOT / "docs" / "kb"


def load_kb_documents(kb_dir: Path = DEFAULT_KB_DIR) -> list[Document]:
    """The built-in sample knowledge base plus every Markdown file in ``docs/kb``."""
    docs: list[Document] = list(KNOWLEDGE_BASE)
    if kb_dir.is_dir():
        for file in sorted(kb_dir.glob("*.md")):
            category = KB_FILE_CATEGORIES.get(file.name, "general")
            text = file.read_text(encoding="utf-8").strip()
            if text:
                docs.append(Document(id=file.stem, text=text, category=category, visibility="public", source=file.name))
    return docs


def clear_redis_cache(redis_url: str, prefix: str = "nr:cache") -> int:
    import redis

    client = redis.Redis.from_url(redis_url, decode_responses=True)
    keys = list(client.scan_iter(f"{prefix}:*"))
    if keys:
        client.delete(*keys)
    return len(keys)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Qdrant and Redis from docs/kb and sample_data.")
    parser.add_argument("--env", default=".env", help="Path to .env file (default: .env)")
    parser.add_argument("--kb-dir", default=str(DEFAULT_KB_DIR), help="Directory of Markdown KB documents")
    parser.add_argument("--with-faqs", action="store_true", help="Also preload EVENT_FAQS into Redis")
    parser.add_argument("--reset", action="store_true", help="Remove all previous Qdrant vectors and Redis cache first")
    args = parser.parse_args()

    load_dotenv(Path(args.env))
    settings = Settings.from_env()

    if os.getenv("NEUROROUTE_EMBEDDER", "hashing") == "sentence-transformers":
        embedder = SentenceTransformerEmbedder(
            os.getenv("NEUROROUTE_EMBEDDING_MODEL", "intfloat/multilingual-e5-small")
        )
    else:
        embedder = HashingEmbedder(settings.embedding_dim)

    docs = load_kb_documents(Path(args.kb_dir))
    total_chunks = sum(len(chunk_text(d.text, settings.chunk_size, settings.chunk_overlap)) for d in docs)

    qdrant_url = os.getenv("QDRANT_URL", "http://localhost:6333")
    qdrant_key = os.getenv("QDRANT_API_KEY") or None
    retriever = QdrantRetriever(
        embedder,
        qdrant_url,
        api_key=qdrant_key,
        chunk_size=settings.chunk_size,
        chunk_overlap=settings.chunk_overlap,
    )
    if args.reset:
        retriever.reset_collection()
        print("Cleared previous Qdrant collection and recreated indexes.")

    retriever.upsert(docs)
    print(
        f"Upserted {len(docs)} documents ({total_chunks} chunks, "
        f"size={settings.chunk_size}, overlap={settings.chunk_overlap}) into Qdrant ({qdrant_url})."
    )

    redis_url = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    if args.reset:
        removed = clear_redis_cache(redis_url)
        print(f"Cleared {removed} previous Redis cache keys.")

    if args.with_faqs:
        cache = RedisSemanticCache(redis_url)
        for faq in EVENT_FAQS:
            cat = settings.category(faq.category)
            cache.store(
                faq.question,
                embedder.embed(faq.question),
                faq.answer,
                cat.name,
                cat.ttl_seconds,
                list(faq.sources),
            )
        print(f"Preloaded {len(EVENT_FAQS)} FAQs into Redis.")


if __name__ == "__main__":
    main()
