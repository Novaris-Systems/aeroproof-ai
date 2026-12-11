"""The evaluation harness must itself be trustworthy: these tests pin its behaviour."""

from __future__ import annotations

from pathlib import Path

import pytest

from aeroproof.config import REPO_ROOT, Settings
from aeroproof.evaluate import (
    CONSTANT_CHECKS,
    _index_kb,
    _load_cases,
    eval_consistency,
    eval_retrieval,
    eval_workflow,
    render_markdown,
    run_all,
    write_results,
)
from aeroproof.ingest import ingest


@pytest.fixture(scope="module")
def settings(tmp_path_factory):
    s = Settings(knowledge_base_dir=REPO_ROOT / "data" / "knowledge_base",
                 db_path=tmp_path_factory.mktemp("idx") / "index.sqlite",
                 embedder="tfidf", llm="none", top_k=5, min_score=0.05)
    ingest(s)
    return s


def test_cases_file_is_well_formed():
    cases = _load_cases()
    ids = [c["id"] for c in cases]
    assert len(ids) == len(set(ids))
    for c in cases:
        assert c["question"] and "must_contain" in c
        if not c.get("out_of_scope"):
            assert c["expected_chunks"], c["id"]


def test_kb_index_finds_every_document_and_sections():
    kb = _index_kb(REPO_ROOT / "data" / "knowledge_base")
    assert {"MX-OP-001", "MX-CS-002", "MX-CS-003", "MX-CS-004", "MX-CS-005", "MX-CS-006", "MX-OP-007", "MX-GV-001"} <= set(kb)
    assert "7" in kb["MX-CS-003"]  # approval requirements section


def test_consistency_suite_passes_fully(settings):
    s = eval_consistency(settings)
    assert s.passed == s.total, [c for c in s.cases if not c["passed"]]
    assert s.metrics["constants_checked"] == len(CONSTANT_CHECKS)


def test_consistency_detects_drift(settings, tmp_path):
    """If a policy document changes a number, the suite must fail."""
    kb = tmp_path / "kb"
    kb.mkdir()
    for p in (REPO_ROOT / "data" / "knowledge_base").glob("*.md"):
        text = p.read_text(encoding="utf-8")
        if "MX-CS-003" in text:
            text = text.replace("| Medium | 1,501 km to 3,500 km | 400 credits |", "| Medium | 1,501 km to 3,500 km | 450 credits |")
        (kb / p.name).write_text(text, encoding="utf-8")
    drifted = Settings(**{**settings.__dict__, "knowledge_base_dir": kb})
    s = eval_consistency(drifted)
    failed = {c["id"] for c in s.cases if not c["passed"]}
    assert "const:compensation Medium 400" in failed


def test_constant_check_ignores_markdown_markup(settings, tmp_path):
    """A constant check matches the policy sentence, not its bold/italic markers
    (review fix: a needle once matched the bare word 'not')."""
    kb = tmp_path / "kb"
    kb.mkdir()
    for p in (REPO_ROOT / "data" / "knowledge_base").glob("*.md"):
        text = p.read_text(encoding="utf-8")
        if "**Document ID:** MX-CS-002" in text:
            assert "**not** a rebooking priority factor" in text
            text = text.replace("**not** a rebooking priority factor", "_not_ a rebooking priority factor")
        (kb / p.name).write_text(text, encoding="utf-8")
    s = eval_consistency(Settings(**{**settings.__dict__, "knowledge_base_dir": kb}))
    assert all(c["passed"] for c in s.cases if c["id"] == "const:status tier not a priority")
    assert not any(needle.count("*") for *_, needle in CONSTANT_CHECKS)


def test_report_total_row(settings, tmp_path):
    rep = run_all(settings, tmp_log=tmp_path / "a.jsonl")
    d = rep.to_dict()
    assert d["total_cases"] == sum(s.total for s in rep.suites)
    assert d["total_passed"] == sum(s.passed for s in rep.suites)
    assert f"| **total** | **{d['total_cases']}** | **{d['total_passed']}** |" in render_markdown(rep)


def test_retrieval_suite_metrics(settings):
    s = eval_retrieval(settings, _load_cases())
    assert s.metrics["hit@5"] >= 0.95
    assert 0 < s.metrics["mrr"] <= 1


def test_workflow_suite_passes(settings, tmp_path):
    s = eval_workflow(settings, tmp_path / "audit.jsonl")
    assert s.passed == s.total == 3, [c["detail"] for c in s.cases if not c["passed"]]


def test_run_all_and_write(settings, tmp_path):
    rep = run_all(settings, tmp_log=tmp_path / "a.jsonl")
    assert [s.name for s in rep.suites] == ["retrieval", "grounding", "policy_consistency", "workflow"]
    md = render_markdown(rep)
    assert "| retrieval |" in md and "Public prototype" in md
    js, mdp = write_results(rep, tmp_path / "out")
    assert js.exists() and mdp.exists()
    assert len(list((tmp_path / "out").glob("*.md"))) == 2  # latest + dated
    import json
    badge = json.loads((tmp_path / "out" / "badge-eval.json").read_text(encoding="utf-8"))
    assert badge["schemaVersion"] == 1 and badge["message"].startswith(f"{rep.passed}/{rep.total}")
