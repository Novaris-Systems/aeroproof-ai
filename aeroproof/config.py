"""Runtime configuration, loaded from environment variables / .env.

Nothing here requires an API key. The defaults run fully offline so the
prototype can be exercised without credentials; the Anthropic path is
enabled only when ANTHROPIC_API_KEY is present and AEROPROOF_LLM=anthropic.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parent.parent


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value not in (None, "") else default


@dataclass(frozen=True)
class Settings:
    # Paths
    knowledge_base_dir: Path = field(
        default_factory=lambda: Path(_env("AEROPROOF_KB_DIR", str(REPO_ROOT / "data" / "knowledge_base")))
    )
    db_path: Path = field(
        default_factory=lambda: Path(_env("AEROPROOF_DB_PATH", str(REPO_ROOT / ".aeroproof" / "index.sqlite")))
    )

    # Chunking
    chunk_chars: int = field(default_factory=lambda: int(_env("AEROPROOF_CHUNK_CHARS", "900")))
    chunk_overlap: int = field(default_factory=lambda: int(_env("AEROPROOF_CHUNK_OVERLAP", "150")))

    # Embeddings: "tfidf" (local, no key) or "voyage" (needs VOYAGE_API_KEY)
    embedder: str = field(default_factory=lambda: _env("AEROPROOF_EMBEDDER", "tfidf"))
    voyage_model: str = field(default_factory=lambda: _env("VOYAGE_MODEL", "voyage-3"))

    # LLM: "none" (extractive, no key) or "anthropic" (needs ANTHROPIC_API_KEY)
    llm: str = field(default_factory=lambda: _env("AEROPROOF_LLM", "none"))
    anthropic_model: str = field(default_factory=lambda: _env("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    max_tokens: int = field(default_factory=lambda: int(_env("AEROPROOF_MAX_TOKENS", "800")))

    # Retrieval
    top_k: int = field(default_factory=lambda: int(_env("AEROPROOF_TOP_K", "5")))
    min_score: float = field(default_factory=lambda: float(_env("AEROPROOF_MIN_SCORE", "0.05")))


def get_settings() -> Settings:
    return Settings()
