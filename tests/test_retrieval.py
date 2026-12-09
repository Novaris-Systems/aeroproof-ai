"""End-to-end retrieval tests over the real synthetic knowledge base.

These run with no network and no API keys (tfidf embedder, extractive LLM).
Each case states the policy clause a correct retriever must surface in the
top-k; they double as the seed for the M3 evaluation set.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from aeroproof.config import REPO_ROOT, Settings
from aeroproof.ingest import ingest
from aeroproof.rag import ask, save_trace
from aeroproof.retrieve import Retriever


@pytest.fixture(scope="module")
def settings(tmp_path_factory: pytest.TempPathFactory) -> Settings:
    db = tmp_path_factory.mktemp("index") / "index.sqlite"
    s = Settings(
        knowledge_base_dir=REPO_ROOT / "data" / "knowledge_base",
        db_path=db,
        embedder="tfidf",
        llm="none",
        top_k=5,
        min_score=0.0,
    )
    report = ingest(s)
    assert report.documents == 9
    assert report.chunks > 40
    return s


# (question, chunk_id that must appear in the top-5)
CASES = [
    ("Is compensation payable when the delay is caused by weather?", "03-compensation-policy#003"),
    ("Does Gold or Platinum status give rebooking priority?", "02-rebooking-policy#003"),
    ("Which approval tier is needed to rebook an unaccompanied minor?", "06-special-assistance-policy#004"),
    ("Can the AI system execute a Tier 0 action on its own?", "08-escalation-and-approval-matrix#003"),
    ("What meal voucher applies to a Band C delay?", "04-passenger-care-policy#002"),
    ("Compensation amount for a flight over 3500 km", "03-compensation-policy#002"),
    ("Maximum crew flight duty period", "07-crew-and-aircraft-constraints#002"),
    ("Within how many minutes must passengers be told about a cancellation?", "05-communications-policy#002"),
    ("What are the delay bands?", "01-disruption-classification#003"),
    ("Rebooking on a non-partner carrier approval", "02-rebooking-policy#004"),
]


@pytest.mark.parametrize("question,expected_chunk", CASES)
def test_expected_clause_is_retrieved(settings: Settings, question: str, expected_chunk: str) -> None:
    r = Retriever(settings)
    try:
        hits = r.search(question)
    finally:
        r.close()
    ids = [h.chunk.chunk_id for h in hits]
    assert expected_chunk in ids, f"expected {expected_chunk} in top-{settings.top_k}, got {ids}"


def test_scores_are_descending_and_bounded(settings: Settings) -> None:
    r = Retriever(settings)
    try:
        hits = r.search("compensation")
    finally:
        r.close()
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True)
    assert all(-1.0001 <= s <= 1.0001 for s in scores)


def test_ask_produces_trace_with_citations(settings: Settings, tmp_path: Path) -> None:
    trace = ask("What approval tier approves compensation of 600 credits?", settings, top_k=3)
    assert trace.model == "extractive"
    assert len(trace.retrieved) == 3
    # extractive mode cites every passage it returns
    assert trace.citations_used == ["S1", "S2", "S3"]
    assert trace.uncited_labels == []
    path = save_trace(trace, tmp_path)
    assert path.exists() and path.suffix == ".json"


def test_no_hits_returns_not_covered(settings: Settings) -> None:
    strict = Settings(**{**settings.__dict__, "min_score": 0.99})
    trace = ask("quantum chromodynamics lattice spacing", strict)
    assert trace.answer.startswith("Not covered")
    assert trace.retrieved == []


def test_embedder_mismatch_is_detected(settings: Settings) -> None:
    other = Settings(**{**settings.__dict__, "embedder": "voyage"})
    with pytest.raises(RuntimeError, match="built with embedder"):
        Retriever(other)
