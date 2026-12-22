"""M11: metrics derived from the audit log, structured request log, alert webhook."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from aeroproof.approvals import ApprovalGate, PendingAction
from aeroproof.audit import AuditLog
from aeroproof.config import REPO_ROOT, Settings
from aeroproof.data import SCENARIO_DIR, load_scenario
from aeroproof.identity import ApproverRegistry
from aeroproof.ingest import ingest
from aeroproof.observability import Alerter, RequestLogger, compute_metrics, render_prometheus
from aeroproof.ops import sweep_overdue
from aeroproof.workflow import run_scenario


@pytest.fixture(scope="module")
def settings(tmp_path_factory):
    s = Settings(knowledge_base_dir=REPO_ROOT / "data" / "knowledge_base",
                 db_path=tmp_path_factory.mktemp("idx") / "index.sqlite",
                 embedder="tfidf", llm="none", top_k=5, min_score=0.0)
    ingest(s)
    return s


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---- metrics -------------------------------------------------------------------
def test_metrics_from_a_real_run(settings, tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    res = run_scenario(load_scenario(SCENARIO_DIR / "scn-001-mx205-tech-cancellation.json"), settings, log)
    gate = ApprovalGate(log)
    by_tier = {a.required_tier: a for a in res.actions}
    gate.decide(by_tier[2].action_id, "approved", "Ops", 2, "ok")
    gate.decide(by_tier[3].action_id, "rejected", "Exec", 3, "no")

    m = compute_metrics(log)
    assert m["runs_total"] == 1 and m["audit_records_total"] == len(list(log.read()))
    assert sum(m["actions_proposed_total"].values()) == len(res.actions)
    assert set(k.split("|")[1] for k in m["actions_proposed_total"]) <= {"rebooking", "compensation", "care", "notification"}
    assert m["decisions_total"] == {"approved|2|unverified": 1, "rejected|3|unverified": 1}
    assert sum(m["pending_now"].values()) == len(res.actions) - 2
    assert m["pending_overdue_now"] == {"0": 0, "1": 0, "2": 0, "3": 0}  # just proposed
    lat = m["decision_latency_seconds"]
    assert lat["2"]["count"] == 1 and lat["3"]["count"] == 1 and lat["1"]["count"] == 0
    assert 0 <= lat["2"]["p50"] <= lat["2"]["max"] < 60 and lat["2"]["limit"] == 3600
    assert m["no_action_total"] == {}
    # names never appear in metrics
    assert "Ops" not in json.dumps(m) and "Exec" not in json.dumps(m)


def test_metrics_overdue_and_latency_window(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    gate = ApprovalGate(log)
    a1 = gate.propose(PendingAction("RUN-X-A01", "RUN-X", "SCN", "care", "voucher", 1, ["MX-CS-004 §2"], "why"))
    a2 = gate.propose(PendingAction("RUN-X-A02", "RUN-X", "SCN", "care", "voucher", 2, ["MX-CS-004 §2"], "why"))
    t0 = datetime.fromisoformat(a1.proposed_at)
    later = t0 + timedelta(minutes=45)
    assert [a.action_id for a in sweep_overdue(log, now=later)] == ["RUN-X-A01"]
    m = compute_metrics(log, now=later)
    assert m["pending_now"] == {"0": 0, "1": 1, "2": 1, "3": 0}
    assert m["pending_overdue_now"]["1"] == 1 and m["pending_overdue_now"]["2"] == 0
    assert m["overdue_flagged_total"] == {"1": 1}
    assert 2699 <= m["pending_age_seconds_max"]["1"] <= 2701
    assert m["pending_age_seconds_max"]["0"] == 0


def test_prometheus_exposition_format(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    gate = ApprovalGate(log)
    a = gate.propose(PendingAction("RUN-X-A01", "RUN-X", "SCN", "care", "voucher", 1, ["MX-CS-004 §2"], "why"))
    gate.decide(a.action_id, "approved", "Duty", 1, "ok")
    text = render_prometheus(compute_metrics(log, verify={"chain": True, "anchors": True, "signatures": False, "remote_anchors": None}),
                             alerts={"sent": 2, "failed": 1})
    lines = text.splitlines()
    assert text.endswith("\n")
    assert "# TYPE aeroproof_pending_actions gauge" in lines
    assert 'aeroproof_actions_proposed_total{tier="1",kind="care"} 1' in lines
    assert 'aeroproof_decisions_total{status="approved",tier="1",identity="unverified"} 1' in lines
    assert 'aeroproof_pending_actions{tier="1"} 0' in lines and 'aeroproof_pending_actions{tier="3"} 0' in lines
    assert 'aeroproof_decision_latency_seconds_count{tier="1"} 1' in lines
    assert 'aeroproof_decision_latency_seconds_limit{tier="1"} 1800' in lines
    assert any(l.startswith('aeroproof_decision_latency_seconds{tier="1",quantile="0.95"} ') for l in lines)
    assert 'aeroproof_audit_verified{check="signatures"} 0' in lines and 'aeroproof_audit_verified{check="chain"} 1' in lines
    assert not any("remote_anchors" in l for l in lines)  # None → not exposed
    assert 'aeroproof_alerts_total{outcome="failed"} 1' in lines
    # every sample line parses as <name>{labels} <number> or <name> <number>
    for l in lines:
        if l.startswith("#"):
            continue
        name_part, value = l.rsplit(" ", 1)
        float(value)
        assert name_part.startswith("aeroproof_")


# ---- alert webhook --------------------------------------------------------------
class _Receiver(BaseHTTPRequestHandler):
    received: list[dict] = []
    fail_next = False

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        body["_auth"] = self.headers.get("Authorization")
        if _Receiver.fail_next:
            _Receiver.fail_next = False
            self.send_response(500)
            self.end_headers()
            return
        _Receiver.received.append(body)
        self.send_response(204)
        self.end_headers()

    def log_message(self, *a):  # silence
        pass


@pytest.fixture
def webhook():
    _Receiver.received.clear()
    port = _free_port()
    srv = HTTPServer(("127.0.0.1", port), _Receiver)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}/hook"
    srv.shutdown()


def test_alerter_posts_dedupes_and_counts_failures(webhook, tmp_path):
    al = Alerter(url=webhook, token="hooksecret", timeout=2)
    log = AuditLog(tmp_path / "a.jsonl")
    gate = ApprovalGate(log)
    a = gate.propose(PendingAction("RUN-X-A01", "RUN-X", "SCN", "care", "voucher", 1, ["MX-CS-004 §2"], "why"))
    assert al.overdue([a]) == 1
    assert al.overdue([a]) == 0  # same action: deduplicated
    assert al.verify_failed({"chain": "record 3 was edited"}) is True
    assert al.verify_failed({"chain": "record 3 was edited"}) is False  # same condition: once
    assert al.verify_failed({"chain": "record 4 was edited"}) is True   # a new condition: alerted
    _Receiver.fail_next = True
    assert al.alert("test", nothing=True) is False
    assert al.alert("test", nothing=True) is True
    assert dict(al.counts) == {"sent": 4, "deduplicated": 2, "failed": 1}
    kinds = [r["kind"] for r in _Receiver.received]
    assert kinds == ["action_overdue", "audit_verify_failed", "audit_verify_failed", "test"]
    first = _Receiver.received[0]
    assert first["source"] == "aeroproof-ai" and first["action_id"] == "RUN-X-A01" and first["limit_minutes"] == 30
    assert first["_auth"] == "Bearer hooksecret"
    assert "secret" not in json.dumps(_Receiver.received).lower().replace("hooksecret", "")


def test_alerter_disabled_and_unreachable_never_raise(tmp_path):
    off = Alerter(url="")  # no webhook configured
    assert not off.enabled and off.alert("x") is False and off.counts["disabled"] == 1
    dead = Alerter(url="http://127.0.0.1:9/hook", timeout=0.3)
    assert dead.alert("x") is False and dead.counts["failed"] == 1 and dead.last_error


# ---- request log + endpoints over a live socket -----------------------------------
@pytest.fixture(scope="module")
def api(settings, tmp_path_factory):
    uvicorn = pytest.importorskip("uvicorn")
    pytest.importorskip("starlette")
    import os

    from aeroproof.service import create_app

    os.environ["AEROPROOF_DB_PATH"] = str(settings.db_path)
    d = tmp_path_factory.mktemp("api")
    log = AuditLog(d / "audit.jsonl")
    ApproverRegistry.write_template(d / "approvers.json")
    registry = ApproverRegistry(d / "approvers.json")
    lines: list[str] = []
    posted: list[dict] = []
    alerter = Alerter(poster=posted.append)
    port = _free_port()
    app = create_app(log, registry, sweep_seconds=0, anchor_seconds=0, verify_seconds=0,
                     alerter=alerter, log_format="json", log_sink=lines.append)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error", access_log=False))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(50):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1)
            break
        except Exception:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}", log, registry, lines, posted
    server.should_exit = True
    t.join(timeout=5)


def _call(base, path, body=None, method=None, auth=None, raw=False):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if auth:
        headers["Authorization"] = f"Bearer {auth}"
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data else "GET"), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            payload = r.read()
            return r.status, (payload.decode() if raw else json.loads(payload)), r.headers
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read()), e.headers


def test_metrics_endpoints_request_log_and_alerts(api):
    base, log, reg, lines, posted = api
    ruba = f"ruba:{reg.get('ruba').secret}"
    st, run, _ = _call(base, "/runs", {"scenario_id": "SCN-002"})
    assert st == 201
    care = [a for a in run["actions"] if a["kind"] == "care"][0]
    st, _, _ = _call(base, f"/actions/{care['action_id']}/approve", {"comment": "ci"}, auth=ruba)
    assert st == 200
    st, _, _ = _call(base, f"/actions/{care['action_id']}/approve", {"comment": "again"}, auth="ruba:wrong")
    assert st == 401

    # Prometheus text
    st, text, headers = _call(base, "/metrics", raw=True)
    assert st == 200 and headers["Content-Type"].startswith("text/plain; version=0.0.4")
    assert "aeroproof_runs_total 1" in text
    assert 'aeroproof_decisions_total{status="approved",tier="1",identity="signed"} 1' in text
    assert 'aeroproof_audit_verified{check="chain"} 1' in text and 'aeroproof_audit_verified{check="signatures"} 1' in text
    # JSON twin
    st, m, _ = _call(base, "/metrics.json")
    assert st == 200 and m["runs_total"] == 1 and m["verify"]["chain"] is True and "alerts" in m

    # structured request log: one JSON line per request, approver id on authenticated calls, never the secret
    recs = [json.loads(l) for l in lines]
    paths = [(r["method"], r["path"], r["status"]) for r in recs]
    assert ("POST", "/runs", 201) in paths and ("GET", "/metrics", 200) in paths
    approve = [r for r in recs if r["path"].endswith("/approve")]
    assert approve[0]["status"] == 200 and approve[0]["approver_id"] == "ruba" and approve[0]["action_id"] == care["action_id"]
    assert approve[1]["status"] == 401 and "approver_id" not in approve[1]
    assert all("duration_ms" in r and r["event"] == "http_request" and r["level"] == "info" for r in recs)
    assert reg.get("ruba").secret not in "\n".join(lines)

    # alerts: sweep finds nothing overdue yet → none; a broken chain → one audit_verify_failed
    st, flagged, _ = _call(base, "/actions/sweep", {}, method="POST")
    assert st == 200 and flagged == [] and posted == []
    rows = log.path.read_text().splitlines()
    tampered = json.loads(rows[1])
    tampered["title"] = "edited"
    rows[1] = json.dumps(tampered, ensure_ascii=False)
    log.path.write_text("\n".join(rows) + "\n")
    st, v, _ = _call(base, "/audit/verify")
    assert st == 409 and not v["ok"]
    assert len(posted) == 1 and posted[0]["kind"] == "audit_verify_failed" and "chain" in posted[0]["checks"]
    _call(base, "/audit/verify")
    assert len(posted) == 1  # same condition is not re-alerted
    st, text, _ = _call(base, "/metrics", raw=True)
    assert 'aeroproof_audit_verified{check="chain"} 0' in text and 'aeroproof_alerts_total{outcome="sent"} 1' in text


def test_request_logger_text_and_off(tmp_path):
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    import asyncio

    async def run(fmt):
        out = []
        mw = RequestLogger(app, fmt=fmt, sink=out.append)
        scope = {"type": "http", "method": "GET", "path": "/x", "client": ("127.0.0.1", 1), "path_params": {}}

        async def receive():
            return {"type": "http.request"}

        async def send(_):
            pass

        await mw(scope, receive, send)
        return out

    assert asyncio.run(run("off")) == []
    (line,) = asyncio.run(run("text"))
    assert " GET /x 204 " in line
    (line,) = asyncio.run(run("json"))
    assert json.loads(line)["route"] == "/x"
