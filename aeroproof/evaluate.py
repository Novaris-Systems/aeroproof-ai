"""Evaluation harness (M3).

Four suites, all offline by default, all producing numbers a reader can
reproduce with ``python -m aeroproof eval``:

1. **Retrieval** — for each case in ``evals/retrieval_cases.json``: is an
   expected chunk in the top-1 / top-3 / top-5, and its reciprocal rank.
   Out-of-scope cases must return *no* passage above the score threshold.
2. **Grounding** — run the full ``ask`` pipeline; check that (a) every
   ``[S<n>]`` citation in the answer refers to a retrieved passage,
   (b) every required fact appears in the answer, and (c) that fact also
   appears in a *cited* passage (so the answer is supported, not just
   correct by luck). Citation coverage = cited / retrieved.
3. **Policy consistency** — every clause cited in ``policy_rules.py`` and
   ``workflow.py`` (``MX-CS-003 §7``) must resolve to a real document and
   section in the knowledge base, and the numeric constants the rules
   encode must appear in the clause they cite.
4. **Workflow** — run each scenario and check the machine-readable
   ``assertions`` block in its JSON file.

Results are written to ``evals/results/latest.json`` and ``latest.md``
(plus a dated copy) so the table in the README is regenerable, not typed.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import policy_rules as rules
from .audit import AuditLog
from .config import REPO_ROOT, Settings, get_settings
from .data import SCENARIO_DIR, load_scenario
from .rag import ask
from .retrieve import Retriever
from .store import ChunkStore
from .workflow import run_scenario

EVALS_DIR = REPO_ROOT / "evals"
RESULTS_DIR = EVALS_DIR / "results"
CASES_PATH = EVALS_DIR / "retrieval_cases.json"

_CLAUSE = re.compile(r"MX-[A-Z]{2}-\d{3} §\d+(?:\.\d+)?")
_CITATION = re.compile(r"\[S(\d+)\]")


# ---------------------------------------------------------------------------
@dataclass
class CaseResult:
    id: str
    question: str
    passed: bool
    detail: str
    rank: int | None = None
    hit1: bool = False
    hit3: bool = False
    hit5: bool = False
    citations_valid: bool = True
    citation_coverage: float | None = None
    facts_in_answer: int = 0
    facts_grounded: int = 0
    facts_total: int = 0


@dataclass
class SuiteResult:
    name: str
    total: int
    passed: int
    metrics: dict = field(default_factory=dict)
    cases: list = field(default_factory=list)

    @property
    def pass_rate(self) -> float:
        return self.passed / self.total if self.total else 0.0


@dataclass
class EvalReport:
    generated_at: str
    embedder: str
    llm: str
    model: str
    suites: list[SuiteResult]

    @property
    def total(self) -> int:
        return sum(s.total for s in self.suites)

    @property
    def passed(self) -> int:
        return sum(s.passed for s in self.suites)

    def to_dict(self) -> dict:
        d = asdict(self)
        for s in d["suites"]:
            s["pass_rate"] = round(s["passed"] / s["total"], 4) if s["total"] else 0.0
        # one unambiguous headline figure: a case failing in two suites counts twice,
        # because the suites measure different things (retrieval vs grounding)
        d["total_cases"] = self.total
        d["total_passed"] = self.passed
        d["pass_rate"] = round(self.passed / self.total, 4) if self.total else 0.0
        return d


# ---------------------------------------------------------------------------
def _load_cases() -> list[dict]:
    return json.loads(CASES_PATH.read_text(encoding="utf-8"))["cases"]


def eval_retrieval(settings: Settings, cases: list[dict]) -> SuiteResult:
    r = Retriever(settings)
    results: list[CaseResult] = []
    try:
        for c in cases:
            hits = r.search(c["question"], top_k=5)
            ids = [h.chunk.chunk_id for h in hits]
            if c.get("out_of_scope"):
                ok = len(hits) == 0
                results.append(CaseResult(c["id"], c["question"], ok,
                                          "no passage above threshold" if ok else f"returned {ids[:2]} (scores {[round(h.score,3) for h in hits[:2]]})"))
                continue
            rank = next((i + 1 for i, cid in enumerate(ids) if cid in c["expected_chunks"]), None)
            results.append(CaseResult(c["id"], c["question"], rank is not None,
                                      f"rank {rank}" if rank else f"expected {c['expected_chunks'][0]}, got {ids}",
                                      rank=rank, hit1=rank == 1, hit3=bool(rank and rank <= 3), hit5=bool(rank and rank <= 5)))
    finally:
        r.close()
    in_scope = [x for x in results if x.id.startswith("R")]
    n = len(in_scope) or 1
    metrics = {
        "hit@1": round(sum(x.hit1 for x in in_scope) / n, 4),
        "hit@3": round(sum(x.hit3 for x in in_scope) / n, 4),
        "hit@5": round(sum(x.hit5 for x in in_scope) / n, 4),
        "mrr": round(sum(1 / x.rank for x in in_scope if x.rank) / n, 4),
        "out_of_scope_rejected": f"{sum(x.passed for x in results if x.id.startswith('N'))}/{sum(1 for x in results if x.id.startswith('N'))}",
    }
    return SuiteResult("retrieval", len(results), sum(x.passed for x in results), metrics, [asdict(x) for x in results])


def eval_grounding(settings: Settings, cases: list[dict]) -> SuiteResult:
    store = ChunkStore(settings.db_path)
    results: list[CaseResult] = []
    try:
        for c in cases:
            trace = ask(c["question"], settings, top_k=5)
            answer_l = trace.answer.lower()
            labels = {r.label for r in trace.retrieved}
            cited = {f"S{m}" for m in _CITATION.findall(trace.answer)}
            citations_valid = cited <= labels
            coverage = (len(cited & labels) / len(labels)) if labels else None
            cited_text = " ".join(
                (store.get_chunk(r.chunk_id).text.lower()) for r in trace.retrieved if r.label in cited
            )
            facts = c.get("must_contain", [])
            in_answer = [f for f in facts if f.lower() in answer_l]
            grounded = [f for f in in_answer if f.lower() in cited_text or c.get("out_of_scope")]
            if c.get("out_of_scope"):
                ok = trace.answer.startswith("Not covered") and not trace.retrieved
                detail = "declined correctly" if ok else f"answered with {len(trace.retrieved)} passages"
            else:
                ok = citations_valid and len(in_answer) == len(facts) and len(grounded) == len(facts)
                missing = [f for f in facts if f not in in_answer]
                ungrounded = [f for f in in_answer if f not in grounded]
                detail = "all facts stated and cited" if ok else (
                    (f"missing from answer: {missing}; " if missing else "") +
                    (f"stated but not in cited passage: {ungrounded}; " if ungrounded else "") +
                    ("" if citations_valid else "invalid citation label"))
            results.append(CaseResult(c["id"], c["question"], ok, detail.strip("; "),
                                      citations_valid=citations_valid, citation_coverage=coverage,
                                      facts_in_answer=len(in_answer), facts_grounded=len(grounded), facts_total=len(facts)))
    finally:
        store.close()
    in_scope = [x for x in results if x.id.startswith("R")]
    tot = sum(x.facts_total for x in in_scope) or 1
    cov = [x.citation_coverage for x in in_scope if x.citation_coverage is not None]
    metrics = {
        "fact_recall": round(sum(x.facts_in_answer for x in in_scope) / tot, 4),
        "fact_grounding": round(sum(x.facts_grounded for x in in_scope) / tot, 4),
        "citation_validity": round(sum(x.citations_valid for x in in_scope) / (len(in_scope) or 1), 4),
        "citation_coverage_mean": round(sum(cov) / len(cov), 4) if cov else None,
    }
    return SuiteResult("grounding", len(results), sum(x.passed for x in results), metrics, [asdict(x) for x in results])


# ---------------------------------------------------------------------------
# constants the rules encode → (doc id, section, substring that must appear)
CONSTANT_CHECKS = [
    ("compensation Short 250", "MX-CS-003", "2", "250 credits"),
    ("compensation Medium 400", "MX-CS-003", "2", "400 credits"),
    ("compensation Long 600", "MX-CS-003", "2", "600 credits"),
    ("distance band 1,500 km", "MX-CS-003", "2", "1,500 km"),
    ("distance band 3,500 km", "MX-CS-003", "2", "3,500 km"),
    ("compensation DLY threshold 3 h", "MX-CS-003", "3", "3 hours or more"),
    ("care Band B 15", "MX-CS-004", "2", "15 credits"),
    ("care Band C 30", "MX-CS-004", "2", "30 credits"),
    ("delay band C from 4 h", "MX-OP-001", "3", "4 hours to under 6 hours"),
    ("delay band D from 6 h", "MX-OP-001", "3", "6 hours or more"),
    ("escalation >150 pax", "MX-GV-001", "4", "150 passengers"),
    ("tier 1 decision 30 min", "MX-GV-001", "5", "30 minutes"),
    ("tier 2 decision 60 min", "MX-GV-001", "5", "60 minutes"),
    ("tier 3 decision 2 h", "MX-GV-001", "5", "2 hours"),
    ("UMNR tier 2", "MX-CS-006", "4", "Tier 2"),
    ("status tier not a priority", "MX-CS-002", "3", "not a rebooking priority factor"),
    ("non-partner carrier tier 2", "MX-CS-002", "4", "Tier 2"),
    ("within control TECH/CREW/OPS", "MX-OP-001", "4", "TECH"),
]


_MD_MARKUP = re.compile(r"[*_`]+")


def _plain(text: str) -> str:
    """Strip markdown emphasis/code markers and collapse whitespace so a
    constant check matches the policy *sentence*, not its formatting."""
    return re.sub(r"\s+", " ", _MD_MARKUP.sub("", text)).strip().lower()


def _index_kb(kb_dir: Path) -> dict[str, dict[str, str]]:
    """doc id → {section number → section text}."""
    out: dict[str, dict[str, str]] = {}
    for p in sorted(kb_dir.glob("*.md")):
        text = p.read_text(encoding="utf-8")
        m = re.search(r"\*\*Document ID:\*\*\s*(MX-[A-Z]{2}-\d{3})", text)
        if not m:
            continue
        sections: dict[str, str] = {}
        current = None
        for line in text.splitlines():
            h = re.match(r"^##\s+(\d+)\.\s", line)
            if h:
                current = h.group(1)
                sections[current] = ""
            elif current:
                sections[current] += line + "\n"
        out[m.group(1)] = sections
    return out


def eval_consistency(settings: Settings) -> SuiteResult:
    kb = _index_kb(settings.knowledge_base_dir)
    code = "".join((REPO_ROOT / "aeroproof" / f).read_text(encoding="utf-8") for f in ("policy_rules.py", "workflow.py"))
    cited = sorted(set(_CLAUSE.findall(code)))
    results = []
    for clause in cited:
        doc, sec = clause.split(" §")
        top = sec.split(".")[0]
        ok = doc in kb and top in kb[doc]
        results.append(CaseResult(clause, "clause cited in code exists in knowledge base", ok,
                                  "found" if ok else ("document missing" if doc not in kb else f"section {top} missing")))
    for name, doc, sec, needle in CONSTANT_CHECKS:
        body = kb.get(doc, {}).get(sec, "")
        ok = _plain(needle) in _plain(body)
        results.append(CaseResult(f"const:{name}", f"{doc} §{sec} contains '{needle}'", ok, "found" if ok else "NOT FOUND — rules and policy text disagree"))
    # tier approver roles in code match MX-GV-001 §2
    body = kb.get("MX-GV-001", {}).get("2", "").lower()
    for tier, role in rules.TIER_APPROVER.items():
        key = role.split(" (")[0].lower()
        ok = key in body
        results.append(CaseResult(f"tier{tier}:{key}", "approver role named in MX-GV-001 §2", ok, "found" if ok else "role wording differs"))
    return SuiteResult("policy_consistency", len(results), sum(x.passed for x in results),
                       {"clauses_cited_in_code": len(cited), "constants_checked": len(CONSTANT_CHECKS)}, [asdict(x) for x in results])


# ---------------------------------------------------------------------------
def eval_workflow(settings: Settings, tmp_log: Path) -> SuiteResult:
    results = []
    for path in sorted(SCENARIO_DIR.glob("scn-*.json")):
        sc = load_scenario(path)
        raw = json.loads(path.read_text(encoding="utf-8"))
        a = raw.get("assertions", {})
        res = run_scenario(sc, settings, AuditLog(tmp_log))
        c = res.classification
        kinds = {x.kind for x in res.actions}
        comp = [x for x in res.actions if x.kind == "compensation" and "Group" not in x.summary]
        care = [x for x in res.actions if x.kind == "care"]
        notif = [x for x in res.actions if x.kind == "notification"]
        checks: list[tuple[str, bool, str]] = []

        def chk(name, cond, got):
            checks.append((name, bool(cond), str(got)))

        for key in ("disruption_type", "delay_band", "within_carrier_control", "overnight"):
            if key in a:
                chk(key, c.get(key) == a[key], c.get(key))
        if "action_kinds" in a:
            chk("action_kinds", kinds == set(a["action_kinds"]), sorted(kinds))
        if "min_actions" in a:
            chk("min_actions", len(res.actions) >= a["min_actions"], len(res.actions))
        if "escalated" in a:
            chk("escalated", any(x.escalated for x in res.actions) == a["escalated"], any(x.escalated for x in res.actions))
        if "compensation_status" in a:
            if a["compensation_status"] == "not_applicable":
                chk("compensation_status", not comp, "no compensation action")
            elif a["compensation_status"] == "held_open":
                chk("compensation_status", bool(comp) and "held open" in comp[0].summary, comp[0].summary if comp else None)
            else:
                chk("compensation_status", bool(comp) and "Provisional compensation" in comp[0].summary, comp[0].summary if comp else None)
        if "compensation_credits_per_passenger" in a:
            got = comp[0].details.get("credits_per_passenger") if comp else None
            chk("compensation_credits_per_passenger", got == a["compensation_credits_per_passenger"], got)
        if "compensation_provisional_credits" in a:
            got = comp[0].details.get("provisional_credits") if comp else None
            chk("compensation_provisional_credits", got == a["compensation_provisional_credits"], got)
        if "hotel_required" in a:
            got = care[0].details.get("hotel_required") if care else None
            chk("hotel_required", got == a["hotel_required"], got)
        if "care_voucher_credits" in a:
            chk("care_voucher_credits", bool(care) and f"{a['care_voucher_credits']}-credit" in care[0].summary, care[0].summary if care else None)
        if "care_priority_first" in a:
            got = care[0].details.get("priority_first") if care else None
            chk("care_priority_first", got is not None and set(got) == set(a["care_priority_first"]), got)
        if "umnr_action_min_tier" in a:
            um = [x for x in res.actions if "UMNR" in x.summary]
            chk("umnr_action_min_tier", bool(um) and um[0].required_tier >= a["umnr_action_min_tier"], um[0].required_tier if um else None)
        if "notification_cause_stated" in a:
            got = notif[0].details.get("cause_stated") if notif else None
            chk("notification_cause_stated", got == a["notification_cause_stated"], got)
        if "dnb_protected" in a:
            dnb = [x for x in res.actions if "Deny boarding" in x.summary]
            got = dnb[0].details.get("excluded_protected") if dnb else None
            sel = dnb[0].details.get("selected", []) if dnb else []
            chk("dnb_protected", got is not None and set(got) == set(a["dnb_protected"]) and not set(sel) & set(got), got)
        # universal invariants
        chk("all_pending", all(x.status == "pending" for x in res.actions), "nothing executed")
        chk("all_have_policy_basis", all(x.policy_basis for x in res.actions), True)
        chk("all_have_evidence", all(x.evidence_chunk_ids for x in res.actions), True)

        failed = [f"{n} (got {g})" for n, ok, g in checks if not ok]
        results.append(CaseResult(sc.scenario_id, sc.title, not failed,
                                  f"{len(checks)} checks passed" if not failed else "failed: " + "; ".join(failed)))
    return SuiteResult("workflow", len(results), sum(x.passed for x in results),
                       {"scenarios": len(results)}, [asdict(x) for x in results])


# ---------------------------------------------------------------------------
def run_all(settings: Settings | None = None, tmp_log: Path | None = None) -> EvalReport:
    settings = settings or get_settings()
    cases = _load_cases()
    tmp_log = tmp_log or (REPO_ROOT / ".aeroproof" / "eval-audit.jsonl")
    if tmp_log.exists():
        tmp_log.unlink()
    suites = [
        eval_retrieval(settings, cases),
        eval_grounding(settings, cases),
        eval_consistency(settings),
        eval_workflow(settings, tmp_log),
    ]
    model = settings.anthropic_model if settings.llm == "anthropic" else "extractive"
    return EvalReport(datetime.now(timezone.utc).isoformat(timespec="seconds"), settings.embedder, settings.llm, model, suites)


def render_markdown(report: EvalReport) -> str:
    lines = [
        "# AeroProof AI — Evaluation Results",
        "",
        f"Generated: {report.generated_at} · embedder: `{report.embedder}` · LLM: `{report.llm}` ({report.model}) · "
        "regenerate with `python -m aeroproof eval`",
        "",
        "Synthetic Meridian Air corpus (9 documents, ~61 chunks). Public prototype, not a client delivery.",
        "",
        "| Suite | Cases | Passed | Pass rate | Key metrics |",
        "|---|---|---|---|---|",
    ]
    for s in report.suites:
        m = ", ".join(f"{k}={v}" for k, v in s.metrics.items())
        lines.append(f"| {s.name} | {s.total} | {s.passed} | {s.pass_rate:.0%} | {m} |")
    rate = report.passed / report.total if report.total else 0.0
    lines.append(f"| **total** | **{report.total}** | **{report.passed}** | **{rate:.0%}** | "
                 "a case that fails in two suites is counted once per suite |")
    lines += ["", "## Metric definitions", "",
              "- **hit@k** — an expected chunk is within the top-k retrieved passages. **mrr** — mean reciprocal rank of the first expected chunk.",
              "- **out_of_scope_rejected** — questions outside the corpus return no passage above `AEROPROOF_MIN_SCORE` and the answer is \"Not covered\".",
              "- **fact_recall** — required facts present in the answer. **fact_grounding** — those facts also present in a *cited* passage.",
              "- **citation_validity** — every `[S<n>]` in the answer refers to a retrieved passage. **citation_coverage_mean** — share of retrieved passages that were cited.",
              "- **policy_consistency** — every clause cited in `policy_rules.py` / `workflow.py` exists in the knowledge base, and the numeric constants the rules encode appear in the clause they cite.",
              "- **workflow** — each scenario's `assertions` block holds after a run, plus invariants: all actions pending, every action has a policy basis and retrieval evidence.",
              ""]
    for s in report.suites:
        failed = [c for c in s.cases if not c["passed"]]
        lines += [f"## {s.name} — {s.passed}/{s.total}", ""]
        if failed:
            lines += ["| Case | Detail |", "|---|---|"]
            lines += [f"| {c['id']} | {c['detail']} |" for c in failed]
        else:
            lines.append("All cases passed.")
        lines.append("")
    return "\n".join(lines)


def write_results(report: EvalReport, directory: Path = RESULTS_DIR) -> tuple[Path, Path]:
    directory.mkdir(parents=True, exist_ok=True)
    js = directory / "latest.json"
    md = directory / "latest.md"
    js.write_text(json.dumps(report.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    md.write_text(render_markdown(report), encoding="utf-8")
    stamp = report.generated_at[:10]
    (directory / f"{stamp}-{report.llm}.md").write_text(render_markdown(report), encoding="utf-8")
    # README badge (shields.io "endpoint" schema) — generated with the results, never typed
    rate = report.passed / report.total if report.total else 0.0
    badge = {"schemaVersion": 1, "label": f"eval ({report.llm}, {report.embedder})",
             "message": f"{report.passed}/{report.total} · {rate:.0%}",
             "color": "brightgreen" if rate >= 0.9 else "yellow" if rate >= 0.75 else "red"}
    (directory / "badge-eval.json").write_text(json.dumps(badge, ensure_ascii=False) + "\n", encoding="utf-8")
    return js, md
