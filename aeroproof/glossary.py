"""Glossary-based query and document expansion.

Airline policy text mixes service codes (UMNR, WCHR, CNX) with the plain
phrases a human types ("unaccompanied minor", "wheelchair", "cancelled").
A lexical embedder such as TF-IDF treats those as unrelated tokens, so
retrieval can miss the right clause. The expansion step appends the
canonical term whenever an alias is found (and vice versa) to the text
that is embedded — never to the text that is stored or shown to a human,
so citations remain verbatim.

The glossary lives in ``data/glossary.json`` and is part of the controlled
knowledge base: changing it is a reviewable change, not hidden logic.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from .config import REPO_ROOT

DEFAULT_GLOSSARY = REPO_ROOT / "data" / "glossary.json"


@lru_cache(maxsize=4)
def _load(path: str) -> list[tuple[re.Pattern[str], str]]:
    p = Path(path)
    if not p.exists():
        return []
    raw = json.loads(p.read_text(encoding="utf-8"))
    rules: list[tuple[re.Pattern[str], str]] = []
    for canonical, aliases in raw.items():
        if canonical.startswith("_"):
            continue
        terms = [canonical, *aliases]
        for term in terms:
            # whole-word, case-insensitive; expansion text is the full alias set
            pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)
            rules.append((pattern, " ".join(t for t in terms if t.lower() != term.lower())))
    return rules


def expand(text: str, glossary_path: Path | None = None) -> str:
    """Return ``text`` plus a trailing block of glossary expansions for any matched terms."""
    rules = _load(str(glossary_path or DEFAULT_GLOSSARY))
    extras: list[str] = []
    for pattern, expansion in rules:
        if pattern.search(text):
            extras.append(expansion)
    if not extras:
        return text
    return f"{text}\n{' '.join(dict.fromkeys(extras))}"
