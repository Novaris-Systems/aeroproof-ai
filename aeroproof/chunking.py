"""Markdown-aware chunking.

Documents are split first on headings (so a chunk never straddles two
policy sections) and then into overlapping windows of ~N characters. Each
chunk carries the heading path it came from, which is what makes citations
meaningful ("Compensation Policy › 3. Eligibility" rather than "chunk 7").
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^(#{1,6})\s+(.*)$")


@dataclass(frozen=True)
class Section:
    heading: str
    text: str


def split_sections(markdown: str) -> list[Section]:
    sections: list[Section] = []
    path: list[str] = []
    buffer: list[str] = []
    current = ""
    has_h1 = False

    def flush() -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append(Section(current or "(top)", body))
        buffer.clear()

    for line in markdown.splitlines():
        m = _HEADING.match(line)
        if m:
            flush()
            level = len(m.group(1))
            title = m.group(2).strip()
            if level == 1:
                has_h1 = True
            path = path[: level - 1] + [title]
            # The H1 is the document title (stored separately); heading path starts below it.
            below_title = path[1:] if has_h1 else path
            current = " › ".join(below_title) if below_title else "(introduction)"
        else:
            buffer.append(line)
    flush()
    return sections


def window(text: str, size: int, overlap: int) -> list[str]:
    if size <= 0:
        raise ValueError("size must be > 0")
    if overlap >= size:
        raise ValueError("overlap must be < size")
    text = text.strip()
    if len(text) <= size:
        return [text] if text else []
    out: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        # prefer breaking on a paragraph or sentence boundary
        if end < len(text):
            cut = max(text.rfind("\n\n", start, end), text.rfind(". ", start, end))
            if cut > start + size // 2:
                end = cut + 1
        out.append(text[start:end].strip())
        if end >= len(text):
            break
        start = max(end - overlap, start + 1)
    return [c for c in out if c]


def chunk_markdown(markdown: str, size: int, overlap: int) -> list[tuple[int, str, str]]:
    """Return (ordinal, heading, text) triples for a markdown document."""
    triples: list[tuple[int, str, str]] = []
    ordinal = 0
    for section in split_sections(markdown):
        for piece in window(section.text, size, overlap):
            triples.append((ordinal, section.heading, piece))
            ordinal += 1
    return triples
