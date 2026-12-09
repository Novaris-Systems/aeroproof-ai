"""Query the index and return traceable hits."""

from __future__ import annotations

from .config import Settings, get_settings
from .embeddings import load_embedder
from .glossary import expand
from .ingest import embedder_path
from .store import ChunkStore, Hit


class Retriever:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.db_path.exists():
            raise FileNotFoundError(
                f"Index not found at {self.settings.db_path}. Run: python -m aeroproof ingest"
            )
        self.store = ChunkStore(self.settings.db_path)
        indexed_with = self.store.get_meta("embedder")
        if indexed_with and indexed_with != self.settings.embedder:
            raise RuntimeError(
                f"Index was built with embedder '{indexed_with}' but AEROPROOF_EMBEDDER='{self.settings.embedder}'. "
                "Re-run ingest or change the setting."
            )
        self.embedder = load_embedder(self.settings.embedder, embedder_path(self.settings))

    def search(self, query: str, top_k: int | None = None, min_score: float | None = None) -> list[Hit]:
        vec = self.embedder.embed([expand(query)])[0]
        return self.store.search(
            vec,
            top_k=top_k or self.settings.top_k,
            min_score=self.settings.min_score if min_score is None else min_score,
        )

    def close(self) -> None:
        self.store.close()
