"""M6: hash-chained audit log, gated simulated executors, HTTP API."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from aeroproof.approvals import ApprovalGate
from aeroproof.audit import GENESIS, AuditLog, record_hash
from aeroproof.config import REPO_ROOT, Settings
from aeroproof.data import SCENARIO_DIR, load_scenario
from aeroproof.executors import ExecutionError, SimulatedExecutor
from aeroproof.ingest import ingest
from aeroproof.workflow import run_scenario


@pytest.fixture(scope="module")
def settings(tmp_path_factory):
    s = Settings(knowledge_base_dir=REPO_ROOT / "data" / "knowledge_base",
                 db_path=tmp_path_factory.mktemp("idx") / "index.sqlite",
                 embedder="tfidf", llm="none", top_k=5, min_score=0.0)
    ingest(s)
    return s


# ---------------------------------------------------------------- audit chain
def test_chain_links_and_verifies(tmp_path: Path):
    log = AuditLog(tmp_path / "a.jsonl")
    r0 = log.append("one", x=1)
    r1 = log.append("two", x=2)
    assert r0["seq"] == 0 and r0["prev_hash"] == GENESIS
    assert r1["seq"] == 1 and r1["prev_hash"] == r0["hash"]
    assert record_hash(r1) == r1["hash"]
    v = log.verify()
    assert v.ok and v.chained == 2 and v.unchained == 0 and v.head == r1["hash"]


def test_chain_continues_across_instances(tmp_path: Path):
    p = tmp_path / "a.jsonl"
    AuditLog(p).append("one")
    r = AuditLog(p).append("two")  # fresh instance must read the tail from disk
    assert r["seq"] == 1
    assert AuditLog(p).verify().ok


def test_edit_is_detected(tmp_path: Path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    for i in range(4):
        log.append("e", i=i)
    lines = p.read_text().splitlines()
    rec = json.loads(lines[2])
    rec["i"] = 99
    lines[2] = json.dumps(rec)
    p.write_text("\n".join(lines) + "\n")
    v = log.verify()
    assert not v.ok and v.first_break == 2 and "edited" in v.reason


def test_removed_and_reordered_lines_are_detected(tmp_path: Path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(p)
    for i in range(4):
        log.append("e", i=i)
    lines = p.read_text().splitlines()
    p.write_text("\n".join(lines[:1] + lines[2:]) + "\n")
    v = log.verify()
    assert not v.ok and "removed or reordered" in v.reason
    p.write_text("\n".join([lines[0], lines[2], lines[1], lines[3]]) + "\n")
    assert not AuditLog(p).verify().ok


def test_legacy_unchained_lines_are_tolerated(tmp_path: Path):
    p = tmp_path / "a.jsonl"
    p.write_text(json.dumps({"ts": "2026-01-01T00:00:00+00:00", "event": "legacy"}) + "\n")
    log = AuditLog(p)
    log.append("new")
    v = log.verify()
    assert v.ok and v.unchained == 1 and v.chained == 1


# ------------------------------------------------------------------ executors
@pytest.fixture
def approved_run(settings, tmp_path):
    log = AuditLog(tmp_path / "audit.jsonl")
    res = run_scenario(load_scenario(SCENARIO_DIR / "scn-002-mx310-weather-delay.json"), settings, log)
    gate = ApprovalGate(log)
    care = [a for a in res.actions if a.kind == "care"][0]
    notif = [a for a in res.actions if a.kind == "notification"][0]
    rebook = [a for a in res.actions if a.kind == "rebooking"][0]
    gate.decide(care.action_id, "approved", "Ruba", 3, "ok")
    gate.decide(notif.action_id, "rejected", "Ruba", 3, "no")
    return log, res, care, notif, rebook


def test_executor_refuses_pending_and_rejected(approved_run, tmp_path):
    log, res, care, notif, rebook = approved_run
    ex = SimulatedExecutor(log, tmp_path / "sys.jsonl")
    with pytest.raises(ExecutionError, match="'pending', not 'approved'"):
        ex.execute(rebook.action_id, "ops")
    with pytest.raises(ExecutionError, match="'rejected', not 'approved'"):
        ex.execute(notif.action_id, "ops")
    with pytest.raises(ExecutionError, match="unknown action"):
        ex.execute("nope", "ops")
    with pytest.raises(ExecutionError, match="operator"):
        ex.execute(care.action_id, "  ")
    assert not (tmp_path / "sys.jsonl").exists()
    assert not any(r["event"] == "action_executed" for r in log.read())


def test_executor_runs_approved_once_and_is_audited(approved_run, tmp_path):
    log, res, care, notif, rebook = approved_run
    ex = SimulatedExecutor(log, tmp_path / "sys.jsonl")
    r1 = ex.execute(care.action_id, "ops-desk")
    assert not r1.already_executed and r1.system.startswith("vouchers") and r1.idempotency_key == care.action_id
    r2 = ex.execute(care.action_id, "someone-else")
    assert r2.already_executed and r2.executed_at == r1.executed_at and r2.operator == "ops-desk"
    executed = [r for r in log.read() if r["event"] == "action_executed"]
    assert len(executed) == 1
    assert executed[0]["approver"] == "Ruba" and executed[0]["operator"] == "ops-desk"
    assert len((tmp_path / "sys.jsonl").read_text().splitlines()) == 1
    assert log.verify().ok


# ------------------------------------------------------------------------ API
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def api(settings, tmp_path_factory, request):
    uvicorn = pytest.importorskip("uvicorn")
    pytest.importorskip("starlette")
    from aeroproof.service import create_app

    import os

    os.environ["AEROPROOF_DB_PATH"] = str(settings.db_path)
    from aeroproof.identity import ApproverRegistry

    d = tmp_path_factory.mktemp("api")
    log = AuditLog(d / "audit.jsonl")
    ApproverRegistry.write_template(d / "approvers.json")
    registry = ApproverRegistry(d / "approvers.json")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(create_app(log, registry, sweep_seconds=0), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", log, registry
    server.should_exit = True
    t.join(timeout=5)


def _call(base, path, body=None, method=None, auth=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = f"Bearer {auth}"
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data else "GET"), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_api_end_to_end(api):
    base, log, reg = api
    ruba = f"ruba:{reg.get('ruba').secret}"
    agent = f"agent:{reg.get('agent').secret}"
    st, h = _call(base, "/health")
    assert st == 200 and h["status"] == "ok" and h["audit"]["ok"]

    st, scen = _call(base, "/scenarios")
    assert st == 200 and any(s["scenario_id"] == "SCN-002" for s in scen)

    st, run = _call(base, "/runs", {"scenario_id": "SCN-002"})
    assert st == 201 and run["actions"]
    rid = run["run_id"]
    care = [a for a in run["actions"] if a["kind"] == "care"][0]["action_id"]

    st, _ = _call(base, "/runs", {"scenario_id": "SCN-999"})
    assert st == 404

    st, pend = _call(base, f"/actions/pending?run_id={rid}")
    assert st == 200 and len(pend) == len(run["actions"])

    # execution before approval is refused by the gate
    st, err = _call(base, f"/actions/{care}/execute", {"operator": "ops"})
    assert st == 409 and "not 'approved'" in err["error"]

    # no credential / bad credential / typed tier is ignored
    st, err = _call(base, f"/actions/{care}/approve", {"tier": 3})
    assert st == 401
    st, err = _call(base, f"/actions/{care}/approve", {}, auth="duty:wrong")
    assert st == 401 and "bad credential" in err["error"]
    # agent is Tier 0 in the registry; the care action is escalated to Tier 1 → refused even if a tier is typed
    st, err = _call(base, f"/actions/{care}/approve", {"tier": 3}, auth=agent)
    assert st == 409 and "requires Tier" in err["error"]

    st, a = _call(base, f"/actions/{care}/approve", {"comment": "ok"}, auth=ruba)
    assert st == 200 and a["status"] == "approved" and a["approver"] == "Ruba Anwar" and a["approver_tier"] == 3

    st, ex = _call(base, f"/actions/{care}/execute", {"operator": "ops"})
    assert st == 201 and ex["already_executed"] is False
    st, ex2 = _call(base, f"/actions/{care}/execute", {"operator": "ops"})
    assert st == 200 and ex2["already_executed"] is True

    st, one = _call(base, f"/actions/{care}")
    assert st == 200 and one["executed"] is True

    st, v = _call(base, "/audit/verify")
    assert st == 200 and v["ok"] and v["chain"]["chained"] >= 10 and v["signatures"]["signed"] == 1

    st, an = _call(base, "/audit/anchor", {}, auth=ruba)
    assert st == 201 and an["head"] == v["chain"]["head"]
    st, _ = _call(base, "/audit/anchor", {})
    assert st == 401
    st, ov = _call(base, "/actions/overdue")
    assert st == 200 and ov == []
    st, h = _call(base, "/health")
    assert h["audit"]["anchors"] == 1 and h["audit"]["signed_decisions"] == 1

    req = urllib.request.Request(base + "/")
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200 and b"AeroProof AI" in r.read()
    st, rows = _call(base, f"/audit?run_id={rid}")
    assert st == 200 and [r["event"] for r in rows][-1] == "action_executed"
