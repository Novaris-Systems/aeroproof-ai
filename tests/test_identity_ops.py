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
    assert verify_anchors(log, tmp_path / "anchors.jsonl") == (True, 1, "1 anchor(s) match")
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
