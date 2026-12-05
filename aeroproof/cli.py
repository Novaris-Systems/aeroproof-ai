"""Command-line interface.

    python -m aeroproof ingest            # build the index from data/knowledge_base
    python -m aeroproof search "<query>"  # show top-k chunks with scores
    python -m aeroproof ask "<question>"  # retrieve + answer + trace
    python -m aeroproof status            # what is indexed, which backends are active
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .config import get_settings


def _cmd_ingest(args: argparse.Namespace) -> int:
    from .ingest import ingest

    report = ingest(get_settings())
    print(f"Indexed {report.documents} documents / {report.chunks} chunks")
    print(f"Embedder: {report.embedder}   DB: {report.db_path}")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from .store import ChunkStore

    s = get_settings()
    print(f"Knowledge base : {s.knowledge_base_dir}")
    print(f"Index          : {s.db_path} ({'present' if s.db_path.exists() else 'missing — run ingest'})")
    print(f"Embedder       : {s.embedder}")
    print(f"LLM            : {s.llm}" + (f" ({s.anthropic_model})" if s.llm == "anthropic" else " (extractive, no key needed)"))
    if s.db_path.exists():
        store = ChunkStore(s.db_path)
        for doc_id, source, title, n in store.list_documents():
            print(f"  - {doc_id:<34} {n:>3} chunks  {title}")
        store.close()
    return 0


def _cmd_search(args: argparse.Namespace) -> int:
    from .retrieve import Retriever

    r = Retriever(get_settings())
    try:
        hits = r.search(args.query, top_k=args.top_k)
    finally:
        r.close()
    if not hits:
        print("No passages above the minimum score.")
        return 1
    for i, h in enumerate(hits, start=1):
        c = h.chunk
        print(f"[S{i}] score={h.score:.3f}  {c.title} › {c.heading}  ({c.chunk_id})")
        preview = c.text.strip().replace("\n", " ")
        print(f"      {preview[:220]}{'…' if len(preview) > 220 else ''}")
    return 0


def _cmd_ask(args: argparse.Namespace) -> int:
    from .rag import ask, save_trace

    trace = ask(args.question, get_settings(), top_k=args.top_k)
    print(trace.answer)
    print()
    print("Sources:")
    for ref in trace.retrieved:
        flag = "" if ref.label in trace.citations_used else "  (retrieved, not cited)"
        print(f"  [{ref.label}] {ref.title} › {ref.heading}  score={ref.score}{flag}")
    if args.trace_dir:
        path = save_trace(trace, Path(args.trace_dir))
        print(f"\nTrace written: {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="aeroproof", description="AeroProof AI — governed enterprise-agent prototype")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("ingest", help="build the index from the knowledge base").set_defaults(fn=_cmd_ingest)
    sub.add_parser("status", help="show index and backend status").set_defaults(fn=_cmd_status)

    p = sub.add_parser("search", help="retrieve top-k chunks for a query")
    p.add_argument("query")
    p.add_argument("--top-k", type=int, default=None)
    p.set_defaults(fn=_cmd_search)

    p = sub.add_parser("ask", help="retrieve, answer, and emit a trace")
    p.add_argument("question")
    p.add_argument("--top-k", type=int, default=None)
    p.add_argument("--trace-dir", default=None, help="directory to write the JSON trace into")
    p.set_defaults(fn=_cmd_ask)

    args = parser.parse_args(argv)
    try:
        return int(args.fn(args))
    except (FileNotFoundError, RuntimeError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
