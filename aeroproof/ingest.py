"""Ingest the controlled knowledge base into the SQLite index."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from .chunking import chunk_markdown
from .config import Settings, get_settings
from .embeddings import build_embedder
from .glossary import expand
from .store import ChunkStore, sha256_text


@dataclass(frozen=True)
class IngestReport:
    documents: int
    chunks: int
    embedder: str
    db_path: Path


def _title_of(markdown: str, fallback: str) -> str:
    for line in markdown.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return fallback


def _doc_id(path: Path) -> str:
    return re.sub(r"[^a-z0-9]+", "-", path.stem.lower()).strip("-")


def embedder_path(settings: Settings) -> Path:
    return settings.db_path.with_suffix(f".{settings.embedder}.embedder")


def ingest(settings: Settings | None = None, reset: bool = True) -> IngestReport:
    settings = settings or get_settings()
    kb_dir = settings.knowledge_base_dir
    files = sorted(p for p in kb_dir.rglob("*.md") if p.is_file())
    if not files:
        raise FileNotFoundError(f"No markdown documents found under {kb_dir}")

    docs: list[tuple[Path, str, list[tuple[int, str, str]]]] = []
    for path in files:
        text = path.read_text(encoding="utf-8")
        docs.append((path, text, chunk_markdown(text, settings.chunk_chars, settings.chunk_overlap)))

    def embed_text(title: str, heading: str, body: str) -> str:
        # Prepend title + heading so section context (e.g. "Unaccompanied Minors")
        # contributes to the vector even when the body only uses the code (UMNR),
        # then add glossary expansions. Stored/cited text is untouched.
        return expand(f"{title}. {heading}.\n{body}")

    embedder = build_embedder(settings.embedder, settings.voyage_model)
    embedder.fit(
        [embed_text(_title_of(text, path.stem), h, t) for path, text, triples in docs for _, h, t in triples]
    )

    store = ChunkStore(settings.db_path)
    if reset:
        store.reset()
    total_chunks = 0
    for path, text, triples in docs:
        if not triples:
            continue
        title = _title_of(text, path.stem)
        vectors = embedder.embed([embed_text(title, h, t) for _, h, t in triples])
        total_chunks += store.add_document(
            doc_id=_doc_id(path),
            source=str(path.relative_to(kb_dir)),
            title=title,
            content_sha=sha256_text(text),
            chunks=triples,
            embeddings=vectors,
        )
    embedder.save(embedder_path(settings))
    store.set_meta("embedder", settings.embedder)
    store.set_meta("chunking", json.dumps({"chars": settings.chunk_chars, "overlap": settings.chunk_overlap}))
    n_docs, n_chunks = store.count()
    store.close()
    return IngestReport(n_docs, n_chunks, settings.embedder, settings.db_path)
