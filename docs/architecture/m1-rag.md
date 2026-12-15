# M1 — Retrieval-Augmented Generation over a Controlled Knowledge Base

**Status:** implemented, tested offline (no API keys). Anthropic path: request shape and response parsing verified against a fake client (`tests/test_llm.py`, Dec 2026); the live call is not yet exercised — see [M5](m5-anthropic-verification.md). Voyage path wired, not verified.

## Why this shape

The business requirements (BR-04, BR-08) ask for retrieval from a *controlled* knowledge base with *traceable* outputs. Three design choices follow directly:

1. **Every chunk is traceable to a file and a heading.** The index stores `source`, `title`, `heading path` and `ordinal` for each chunk, and the chunk id (`03-compensation-policy#003`) is stable across re-ingests. A citation always resolves to a clause a human can open.
2. **The pipeline runs with no model at all.** `AEROPROOF_LLM=none` returns the retrieved passages verbatim. That gives a grounded baseline for evaluation and means retrieval quality can be tested without an LLM blurring the picture.
3. **Expansion is data, not code.** Domain codes (UMNR, WCHR, CNX…) are mapped to plain phrases in `data/glossary.json`. It is applied to the text that is *embedded*, never to the text that is *stored or cited*.

## Flow

```
data/knowledge_base/*.md
        │  split on headings → window(900 chars, 150 overlap)
        ▼
  chunks (ordinal, heading path, text)
        │  embed( title + heading + text + glossary expansion )
        ▼
  SQLite  documents / chunks(embedding BLOB) / meta
        │
query ──┤  expand(query) → embed → cosine over all chunks → top-k ≥ min_score
        ▼
  LLM (none | anthropic)  ← system prompt: answer only from [S1..Sn], cite, else "Not covered"
        ▼
  AnswerTrace { question, answer, model, retrieved[], citations_used[], uncited_labels[] }
```

## Components

| Module | Responsibility |
|---|---|
| `aeroproof/config.py` | All settings from env / `.env`; offline defaults |
| `aeroproof/chunking.py` | Markdown heading-aware splitting and overlapping windows |
| `aeroproof/glossary.py` | Alias expansion from `data/glossary.json` |
| `aeroproof/embeddings.py` | `TfidfEmbedder` (local) · `VoyageEmbedder` (API, optional) |
| `aeroproof/store.py` | SQLite schema, chunk persistence, cosine search |
| `aeroproof/ingest.py` | Build the index; records embedder + chunking params in `meta` |
| `aeroproof/retrieve.py` | Load index, refuse embedder mismatch, search |
| `aeroproof/llm.py` | `ExtractiveLLM` (no model) · `AnthropicLLM` (Messages API) |
| `aeroproof/rag.py` | `ask()` → `AnswerTrace`; `save_trace()` to JSON |
| `aeroproof/cli.py` | `ingest` · `status` · `search` · `ask` |

## Knowledge base

Nine synthetic policy documents for the fictional carrier **Meridian Air (MX)**: classification, rebooking, compensation, care, communications, special assistance, crew/aircraft constraints, and the escalation & approval matrix that the M2 approval gate implements. Plus `flights.csv`, `passengers.csv` and three disruption scenarios under `data/scenarios/` with expected behaviour spelled out — those become M2 workflow inputs and M3 evaluation cases.

## Known limitations (deliberate for M1)

- TF-IDF is lexical. It is good enough for a 61-chunk corpus with glossary expansion; a dense embedder (Voyage) is the intended upgrade and the seam is already there.
- Search is a full scan (NumPy dot product). Fine at this scale; `ChunkStore.search` is the single place to introduce sqlite-vec or another ANN index.
- The Anthropic and Voyage code paths have not been run against the live APIs. The Anthropic request and response handling is unit-tested with an injected fake client; the SDK call itself follows the vendor's documented `messages.create` and is "wired, not verified" until the M5 run on a machine with a key. Voyage is wired only.

## Next

- **M2** — workflow orchestration over `data/scenarios/`, pending-action records, CLI approve/reject, JSONL audit log per MX-GV-001 §6.
- **M3** — evaluation harness: retrieval hit-rate, grounding, citation coverage; results table committed to `evals/`.
