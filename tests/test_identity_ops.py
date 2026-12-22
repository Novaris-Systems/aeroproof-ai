"""M7: approver registry, signed decisions, overdue sweep, anchoring."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aeroproof.approvals import ApprovalError, ApprovalGate, PendingAction
from aeroproof.audit import AuditLog
from aeroproof.identity import ApproverRegistry, IdentityError, sign_decision, verify_decision
from aeroproof.ops import anchor, overdue_ids, sweep_overdue, verify_anchors, verify_signatures


def _reg(tmp_path: Path) -> ApproverRegistry:
    ApproverRegistry.write_template(tmp_path / "approvers.json")
    return ApproverRegistry(tmp_path / "approvers.json")


def _action(log: AuditLog, tier: int = 1, aid: str = "RUN-X-A01") -> PendingAction:
    return ApprovalGate(log).propose(PendingAction(aid, "RUN-X", "SCN", "care", "voucher", tier, ["MX-CS-004 §2"], "why"))


def test_registry_template_and_auth(tmp_path):
    reg = _reg(tmp_path)
    assert reg.ids() == ["agent", "duty", "opsdir", "ruba"]
    assert reg.get("ruba").tier == 3 and reg.get("duty").tier == 1
    with pytest.raises(IdentityError, match="bad credential"):
        reg.authenticate("duty", "nope")
    with pytest.raises(IdentityError, match="unknown approver"):
        reg.get("ghost")
    with pytest.raises(IdentityError, match="exists"):
        ApproverRegistry.write_template(tmp_path / "approvers.json")
    assert not ApproverRegistry(tmp_path / "missing.json").available


def test_registry_rejects_bad_tier(tmp_path):
    (tmp_path / "r.json").write_text(json.dumps({"x": {"name": "X", "tier": 9, "secret": "s"}}))
    with pytest.raises(IdentityError, match="tier"):
        ApproverRegistry(tmp_path / "r.json")


def test_signed_decision_uses_registry_tier_and_verifies(tmp_path):
    reg = _reg(tmp_path)
    log = AuditLog(tmp_path / "a.jsonl")
    a = _action(log, tier=2)
    duty = reg.get("duty")
    with pytest.raises(ApprovalError, match="requires Tier 2"):
        ApprovalGate(log).decide(a.action_id, "approved", "TYPED NAME", 3, credential=duty)  # typed tier ignored
    ruba = reg.get("ruba")
    done = ApprovalGate(log).decide(a.action_id, "approved", "", 0, "ok", credential=ruba)
    assert done.approver == "Ruba Anwar" and done.approver_tier == 3
    rec = [r for r in log.read() if r["event"] == "action_approved"][0]
    assert rec["identity"] == "signed" and rec["approver_id"] == "ruba" and rec["signature"] == sign_decision(rec, ruba.secret)
    assert verify_decision(rec, reg) == (True, "signed")
    ok, signed, unverified, _ = verify_signatures(log, reg)
    assert ok and signed == 1 and unverified == 0
    # replay keeps the signed identity consistent
    assert ApprovalGate(AuditLog(log.path)).get(a.action_id).approver_tier == 3


def test_unverified_decision_is_labelled(tmp_path):
    reg = _reg(tmp_path)
    log = AuditLog(tmp_path / "a.jsonl")
    a = _action(log)
    ApprovalGate(log).decide(a.action_id, "rejected", "Someone", 3, "no")
    rec = [r for r in log.read() if r["event"] == "action_rejected"][0]
    assert rec["identity"] == "unverified" and "signature" not in rec
    ok, signed, unverified, _ = verify_signatures(log, reg)
    assert ok and unverified == 1


def test_forged_or_altered_signature_detected(tmp_path):
    reg = _reg(tmp_path)
    log = AuditLog(tmp_path / "a.jsonl")
    a = _action(log, tier=0)
    ApprovalGate(log).decide(a.action_id, "approved", "", 0, credential=reg.get("agent"))
    rec = [r for r in log.read() if r["event"] == "action_approved"][0]
    forged = {**rec, "approver_tier": 3}
    assert verify_decision(forged, reg)[0] is False
    forged = {**rec, "approver_id": "ruba"}
    assert verify_decision(forged, reg)[0] is False
    forged = {**rec, "approver_id": "ghost"}
    assert "unknown approver" in verify_decision(forged, reg)[1]


def test_overdue_sweep_is_idempotent_and_tier_aware(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    t1 = _action(log, tier=1, aid="RUN-X-A01")  # 30 min limit
    t2 = _action(log, tier=2, aid="RUN-X-A02")  # 60 min limit
    base = datetime.fromisoformat(t1.proposed_at)
    assert sweep_overdue(log, now=base + timedelta(minutes=10)) == []
    flagged = sweep_overdue(log, now=base + timedelta(minutes=45))
    assert [a.action_id for a in flagged] == ["RUN-X-A01"]
    assert sweep_overdue(log, now=base + timedelta(minutes=50)) == []  # not flagged twice
    flagged = sweep_overdue(log, now=base + timedelta(minutes=70))
    assert [a.action_id for a in flagged] == ["RUN-X-A02"]
    assert overdue_ids(log) == {"RUN-X-A01", "RUN-X-A02"}
    assert sum(1 for r in log.read() if r["event"] == "action_overdue") == 2
    assert log.verify().ok


def test_anchor_and_rewrite_detection(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(3):
        log.append("e", i=i)
    an = anchor(log, tmp_path / "anchors.jsonl")
    assert an.seq == 2 and an.head == log.verify().head
    log.append("e", i=3)
    assert verify_anchors(log, tmp_path / "anchors.jsonl") == (True, 1, "1 local anchor(s) match")
    # rewrite history: rebuild a consistent chain with different content
    fresh = AuditLog(tmp_path / "b.jsonl")
    for i in range(4):
        fresh.append("e", i=i * 10)
    (tmp_path / "a.jsonl").write_text((tmp_path / "b.jsonl").read_text())
    assert log.verify().ok  # chain alone cannot tell
    ok, n, why = verify_anchors(log, tmp_path / "anchors.jsonl")
    assert not ok and "rewritten" in why
    with pytest.raises(RuntimeError, match="broken"):
        lines = (tmp_path / "a.jsonl").read_text().splitlines()
        (tmp_path / "a.jsonl").write_text("\n".join(lines[:1] + lines[2:]) + "\n")
        anchor(log, tmp_path / "anchors.jsonl")


# ---------------------------------------------------------------- M8: anchor store
import socket
import threading
import urllib.error
import urllib.request

from aeroproof.anchor_server import AnchorStore, serve
from aeroproof.ops import RemoteAnchorSink, anchor_if_changed, verify_remote_anchors


@pytest.fixture
def anchor_store(tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = serve("127.0.0.1", port, tmp_path / "store.jsonl", token="t0k")
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}", tmp_path / "store.jsonl"
    server.shutdown()


def test_anchor_store_is_append_only_and_token_guarded(anchor_store, tmp_path):
    url, store_path = anchor_store
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(3):
        log.append("e", i=i)
    with pytest.raises(RuntimeError, match="401"):
        anchor(log, tmp_path / "anchors.jsonl", sink=RemoteAnchorSink(url, "wrong"))
    assert not (tmp_path / "anchors.jsonl").exists()  # local not written when the store refused
    sink = RemoteAnchorSink(url, "t0k")
    a = anchor(log, tmp_path / "anchors.jsonl", sink=sink)
    assert sink.list() == [{"ts": a.ts, "seq": 2, "head": a.head}]
    # same seq, same head → accepted idempotently; different head → conflict
    assert sink.put(a)["status"] == 200
    with pytest.raises(RuntimeError, match="409"):
        sink.put(type(a)(a.ts, a.seq, "0" * 64))
    assert len(store_path.read_text().splitlines()) == 1
    # DELETE is refused
    req = urllib.request.Request(url + "/anchors/2", method="DELETE")
    try:
        urllib.request.urlopen(req)
    except urllib.error.HTTPError as e:
        assert e.code == 405
    assert verify_remote_anchors(log, sink) == (True, 1, "1 remote anchor(s) match")


def test_remote_anchor_catches_rewrite_even_if_local_anchors_are_replaced(anchor_store, tmp_path):
    url, _ = anchor_store
    sink = RemoteAnchorSink(url, "t0k")
    log = AuditLog(tmp_path / "a.jsonl")
    for i in range(3):
        log.append("e", i=i)
    anchor(log, tmp_path / "anchors.jsonl", sink=sink)
    # attacker rewrites the log AND the local anchors file consistently
    fresh = AuditLog(tmp_path / "b.jsonl")
    for i in range(3):
        fresh.append("e", i=i * 7)
    (tmp_path / "a.jsonl").write_text((tmp_path / "b.jsonl").read_text())
    (tmp_path / "anchors.jsonl").unlink()
    anchor(log, tmp_path / "anchors.jsonl")  # local-only re-anchor of the forged chain
    assert verify_anchors(log, tmp_path / "anchors.jsonl")[0] is True  # local check fooled
    ok, n, why = verify_remote_anchors(log, sink)
    assert not ok and "rewritten" in why  # remote store still holds the real head


def test_anchor_if_changed_only_when_chain_grows(anchor_store, tmp_path):
    url, _ = anchor_store
    sink = RemoteAnchorSink(url, "t0k")
    log = AuditLog(tmp_path / "a.jsonl")
    assert anchor_if_changed(log, tmp_path / "anchors.jsonl", sink) is None  # empty log
    log.append("e")
    a1 = anchor_if_changed(log, tmp_path / "anchors.jsonl", sink)
    assert a1 is not None and a1.seq == 0
    assert anchor_if_changed(log, tmp_path / "anchors.jsonl", sink) is None  # unchanged
    log.append("e")
    assert anchor_if_changed(log, tmp_path / "anchors.jsonl", sink).seq == 1
    assert len(sink.list()) == 2


def test_unreachable_store_is_a_verification_failure(tmp_path):
    log = AuditLog(tmp_path / "a.jsonl")
    log.append("e")
    ok, n, why = verify_remote_anchors(log, RemoteAnchorSink("http://127.0.0.1:9", "x", timeout=0.5))
    assert not ok and "unreachable" in why


# ---------------------------------------------------------------- M9: gateway identity
import base64
import os

from aeroproof.auth_gateway import GatewayUsers, serve as serve_gateway


def test_registry_by_email_and_sso_decision_verifies(tmp_path):
    reg = _reg(tmp_path)
    a = reg.by_email("RUBA@example.test")
    assert a.approver_id == "ruba" and a.tier == 3
    with pytest.raises(IdentityError, match="not a registered approver"):
        reg.by_email("stranger@example.test")
    log = AuditLog(tmp_path / "a.jsonl")
    act = _action(log, tier=2)
    done = ApprovalGate(log).decide(act.action_id, "approved", "", 0, "via sso", credential=a, identity="sso")
    assert done.approver_tier == 3
    rec = [r for r in log.read() if r["event"] == "action_approved"][0]
    assert rec["identity"] == "sso" and rec["email"] == "ruba@example.test"
    assert verify_decision(rec, reg) == (True, "sso")
    assert verify_decision({**rec, "email": "other@example.test"}, reg)[0] is False  # email is signed too
    ok, signed, unverified, _ = verify_signatures(log, reg)
    assert ok and signed == 1
    other = _action(log, tier=0, aid="RUN-X-A02")
    with pytest.raises(ApprovalError, match="identity must be"):
        ApprovalGate(log).decide(other.action_id, "approved", "", 0, credential=a, identity="magic")


@pytest.fixture
def gateway(tmp_path):
    plain = GatewayUsers.write_template(tmp_path / "users.json", {"duty@example.test": "Duty Manager"})
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = serve_gateway("127.0.0.1", port, tmp_path / "users.json")
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{port}", plain["duty@example.test"]
    server.shutdown()


def _basic(url, email, pw):
    req = urllib.request.Request(url + "/verify", headers={"Authorization": "Basic " + base64.b64encode(f"{email}:{pw}".encode()).decode()})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers)


def test_mock_gateway_verify(gateway):
    url, pw = gateway
    st, h = _basic(url, "duty@example.test", pw)
    assert st == 200 and h["X-Forwarded-Email"] == "duty@example.test" and h["X-Forwarded-User"] == "Duty Manager"
    # Caddy forward_auth preserves the original query string on the sub-request
    req = urllib.request.Request(url + "/verify?run_id=RUN-1&x=1", headers={"Authorization": "Basic " + base64.b64encode(f"duty@example.test:{pw}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=5) as r:
        assert r.status == 200
    st, h = _basic(url, "duty@example.test", "wrong")
    assert st == 401 and "Basic" in h["WWW-Authenticate"]
    st, _ = _basic(url, "nobody@example.test", pw)
    assert st == 401
    req = urllib.request.Request(url + "/verify")
    try:
        urllib.request.urlopen(req, timeout=5)
    except urllib.error.HTTPError as e:
        assert e.code == 401


def test_api_gateway_headers_require_proxy_secret(tmp_path, monkeypatch):
    """Header identity is trusted only with the proxy secret; a direct client cannot spoof it."""
    pytest.importorskip("uvicorn")
    from aeroproof.service import create_app

    monkeypatch.setenv("AEROPROOF_PROXY_SECRET", "pxy")
    reg = _reg(tmp_path)
    log = AuditLog(tmp_path / "a.jsonl")
    import uvicorn

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(log, reg, sweep_seconds=0, anchor_seconds=0), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    base = f"http://127.0.0.1:{port}"
    import time
    for _ in range(50):
        try:
            urllib.request.urlopen(base + "/health", timeout=1)
            break
        except Exception:
            time.sleep(0.1)

    def who(headers):
        req = urllib.request.Request(base + "/whoami", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    try:
        st, body = who({"X-Forwarded-Email": "ruba@example.test"})            # spoof without proxy secret
        assert st == 401
        st, body = who({"X-Forwarded-Email": "ruba@example.test", "X-Aeroproof-Proxy-Secret": "nope"})
        assert st == 401
        st, body = who({"X-Forwarded-Email": "ruba@example.test", "X-Aeroproof-Proxy-Secret": "pxy"})
        assert st == 200 and body == {"approver_id": "ruba", "name": "Ruba Anwar", "tier": 3, "email": "ruba@example.test", "identity": "sso"}
        st, body = who({"X-Forwarded-Email": "stranger@example.test", "X-Aeroproof-Proxy-Secret": "pxy"})
        assert st == 401 and "not a registered approver" in body["error"]
        st, body = who({"Authorization": f"Bearer duty:{reg.get('duty').secret}"})   # bearer still works
        assert st == 200 and body["identity"] == "signed" and body["tier"] == 1
        st, h = 0, json.loads(urllib.request.urlopen(base + "/health").read())
        assert h["gateway_identity"] is True
    finally:
        server.should_exit = True
        t.join(timeout=5)
