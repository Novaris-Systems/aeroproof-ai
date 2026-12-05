"""SQLite-backed chunk store.

Every chunk is stored with its source document, heading path and a float32
embedding blob, so a retrieved passage can always be traced back to the
exact file and section it came from (traceability is a stated project
objective, BR-08).

Similarity search is cosine over L2-normalised vectors. For the current
corpus size (tens of documents) a NumPy dot product over all rows is
instant; the ``search`` method is the single seam where an ANN index
(sqlite-vec) can be swapped in later without touching callers.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    doc_id      TEXT PRIMARY KEY,
    source      TEXT NOT NULL,
    title       TEXT NOT NULL,
    sha256      TEXT NOT NULL,
    n_chunks    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS chunks (
    chunk_id    TEXT PRIMARY KEY,
    doc_id      TEXT NOT NULL REFERENCES documents(doc_id) ON DELETE CASCADE,
    ordinal     INTEGER NOT NULL,
    heading     TEXT NOT NULL,
    text        TEXT NOT NULL,
    embedding   BLOB NOT NULL,
    dim         INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS meta (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
"""


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    source: str
    title: str
    ordinal: int
    heading: str
    text: str


@dataclass(frozen=True)
class Hit:
    chunk: Chunk
    score: float


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class ChunkStore:
    def __init__(self, db_path: Path) -> None:
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = db_path
        self._conn = sqlite3.connect(str(db_path))
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._conn.executescript(SCHEMA)

    # ---- lifecycle -------------------------------------------------------
    def close(self) -> None:
        self._conn.close()

    def reset(self) -> None:
        self._conn.executescript("DELETE FROM chunks; DELETE FROM documents; DELETE FROM meta;")
        self._conn.commit()

    # ---- metadata --------------------------------------------------------
    def set_meta(self, key: str, value: str) -> None:
        self._conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
        self._conn.commit()

    def get_meta(self, key: str) -> str | None:
        row = self._conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row[0] if row else None

    # ---- writes ----------------------------------------------------------
    def add_document(
        self,
        doc_id: str,
        source: str,
        title: str,
        content_sha: str,
        chunks: Iterable[tuple[int, str, str]],
        embeddings: np.ndarray,
    ) -> int:
        """Insert a document and its chunks. ``chunks`` yields (ordinal, heading, text)."""
        chunk_list = list(chunks)
        if len(chunk_list) != embeddings.shape[0]:
            raise ValueError("chunk/embedding count mismatch")
        dim = int(embeddings.shape[1])
        self._conn.execute(
            "INSERT OR REPLACE INTO documents(doc_id, source, title, sha256, n_chunks) VALUES (?,?,?,?,?)",
            (doc_id, source, title, content_sha, len(chunk_list)),
        )
        self._conn.execute("DELETE FROM chunks WHERE doc_id = ?", (doc_id,))
        rows = [
            (
                f"{doc_id}#{ordinal:03d}",
                doc_id,
                ordinal,
                heading,
                text,
                embeddings[i].astype(np.float32).tobytes(),
                dim,
            )
            for i, (ordinal, heading, text) in enumerate(chunk_list)
        ]
        self._conn.executemany(
            "INSERT INTO chunks(chunk_id, doc_id, ordinal, heading, text, embedding, dim) VALUES (?,?,?,?,?,?,?)",
            rows,
        )
        self._conn.commit()
        return len(rows)

    # ---- reads -----------------------------------------------------------
    def count(self) -> tuple[int, int]:
        docs = self._conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]
        chunks = self._conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return int(docs), int(chunks)

    def list_documents(self) -> list[tuple[str, str, str, int]]:
        return [
            (r[0], r[1], r[2], int(r[3]))
            for r in self._conn.execute(
                "SELECT doc_id, source, title, n_chunks FROM documents ORDER BY doc_id"
            ).fetchall()
        ]

    def get_chunk(self, chunk_id: str) -> Chunk | None:
        row = self._conn.execute(
            """SELECT c.chunk_id, c.doc_id, d.source, d.title, c.ordinal, c.heading, c.text
               FROM chunks c JOIN documents d ON d.doc_id = c.doc_id WHERE c.chunk_id = ?""",
            (chunk_id,),
        ).fetchone()
        return Chunk(*row) if row else None

    def _all_vectors(self) -> tuple[list[Chunk], np.ndarray]:
        rows = self._conn.execute(
            """SELECT c.chunk_id, c.doc_id, d.source, d.title, c.ordinal, c.heading, c.text, c.embedding, c.dim
               FROM chunks c JOIN documents d ON d.doc_id = c.doc_id ORDER BY c.doc_id, c.ordinal"""
        ).fetchall()
        if not rows:
            return [], np.zeros((0, 0), dtype=np.float32)
        chunks = [Chunk(*r[:7]) for r in rows]
        dim = int(rows[0][8])
        matrix = np.vstack([np.frombuffer(r[7], dtype=np.float32).reshape(1, dim) for r in rows])
        return chunks, matrix

    def search(self, query_vec: np.ndarray, top_k: int = 5, min_score: float = 0.0) -> list[Hit]:
        """Cosine similarity search. Vectors are stored normalised, so dot == cosine."""
        chunks, matrix = self._all_vectors()
        if not chunks:
            return []
        q = query_vec.astype(np.float32).reshape(-1)
        if q.shape[0] != matrix.shape[1]:
            raise ValueError(
                f"query dim {q.shape[0]} != index dim {matrix.shape[1]}; re-run ingest with the same embedder"
            )
        scores = matrix @ q
        order = np.argsort(-scores)[:top_k]
        return [Hit(chunks[i], float(scores[i])) for i in order if float(scores[i]) >= min_score]
