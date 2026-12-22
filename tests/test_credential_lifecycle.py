"""M9: keyed approver credentials — rotation, expiry, revocation — without touching history."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from aeroproof.approvals import ApprovalGate, PendingAction
from aeroproof.audit import AuditLog
from aeroproof.identity import LEGACY_KEY_ID, ApproverRegistry, IdentityError, verify_decision
from aeroproof.ops import verify_signatures

T0 = datetime(2026, 12, 16, 10, 0, tzinfo=timezone.utc)


def _reg(tmp_path: Path) -> ApproverRegistry:
    path = tmp_path / "approvers.json"
    ApproverRegistry.write_template(path)
    # write_template stamps `created` with the wall clock; pin it before T0 so tests that
    # authenticate "at=T0" stay deterministic on any date (identity._now() is left untouched).
    data = json.loads(path.read_text())
    for entry in data.values():
        if isinstance(entry, dict):
            for key in entry.get("keys", []):
                key["created"] = (T0 - timedelta(days=1)).isoformat(timespec="seconds")
    path.write_text(json.dumps(data, indent=2))
    return ApproverRegistry(path)


def _decide(log: AuditLog, reg: ApproverRegistry, aid: str, secret: str, action_id: str, at: datetime, tier=1):
    ApprovalGate(log).propose(PendingAction(action_id, "RUN-X", "SCN", "care", "voucher", tier, ["MX-CS-004 §2"], "why"))
    cred = reg.authenticate(aid, secret, at=at)
    # decide() stamps wall-clock time; pin the record's ts to `at` so the window check is deterministic
    done = ApprovalGate(log).decide(action_id, "approved", "", 0, "ok", credential=cred)
    rows = [json.loads(l) for l in log.path.read_text().splitlines()]
    assert rows[-1]["key_id"] == cred.key_id and rows[-1]["approver_id"] == aid
    return done, rows[-1]


def test_template_has_keyed_shape_and_legacy_shape_still_loads(tmp_path):
    reg = _reg(tmp_path)
    assert [k.kid for k in reg.keys("duty")] == ["k1"]
    assert reg.get("duty").key_id == "k1" and reg.get("duty").tier == 1
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"x": {"name": "X", "tier": 2, "secret": "s3cret"}}))
    old = ApproverRegistry(legacy)
    assert [k.kid for k in old.keys("x")] == [LEGACY_KEY_ID]
    assert old.authenticate("x", "s3cret").key_id == LEGACY_KEY_ID
    (tmp_path / "e.json").write_text(json.dumps({"x": {"name": "X", "tier": 1, "keys": []}}))
    with pytest.raises(IdentityError, match="no keys"):
        ApproverRegistry(tmp_path / "e.json")
    (tmp_path / "d.json").write_text(json.dumps({"x": {"name": "X", "tier": 1, "keys": [
        {"kid": "k1", "secret": "a"}, {"kid": "k1", "secret": "b"}]}}))
    with pytest.raises(IdentityError, match="duplicate"):
        ApproverRegistry(tmp_path / "d.json")


def test_rotate_has_a_grace_window_then_old_key_stops_working(tmp_path):
    reg = _reg(tmp_path)
    old_secret = reg.get("duty").secret
    new = reg.rotate("duty", grace=timedelta(hours=1), at=T0)
    assert new.kid == "k2" and new.secret != old_secret

    reloaded = ApproverRegistry(tmp_path / "approvers.json")  # persisted
    assert reloaded.authenticate("duty", old_secret, at=T0 + timedelta(minutes=30)).key_id == "k1"  # grace
    assert reloaded.authenticate("duty", new.secret, at=T0 + timedelta(minutes=30)).key_id == "k2"
    with pytest.raises(IdentityError, match="expired"):
        reloaded.authenticate("duty", old_secret, at=T0 + timedelta(hours=1))
    assert reloaded.get("duty", at=T0 + timedelta(hours=2)).key_id == "k2"  # newest active key signs
    # rotate again with no grace: k2 expires at once, k3 is the only active key
    k3 = reloaded.rotate("duty", grace=timedelta(0), at=T0 + timedelta(hours=2))
    assert k3.kid == "k3"
    with pytest.raises(IdentityError, match="expired"):
        reloaded.authenticate("duty", new.secret, at=T0 + timedelta(hours=2))
    with pytest.raises(IdentityError, match="bad credential"):
        reloaded.authenticate("duty", "nope", at=T0)


def test_signatures_survive_rotation_and_revocation_but_not_post_revocation_use(tmp_path):
    reg = _reg(tmp_path)
    log = AuditLog(tmp_path / "a.jsonl")
    k1_secret = reg.get("duty").secret

    # 1. a decision signed with k1 while it is the only key
    _, rec1 = _decide(log, reg, "duty", k1_secret, "RUN-X-A01", at=T0)
    rec1_at = datetime.fromisoformat(rec1["ts"])
    assert verify_decision(rec1, reg) == (True, "signed")

    # 2. rotate (grace 1 h from the decision time) and sign one with k2
    k2 = reg.rotate("duty", grace=timedelta(hours=1), at=rec1_at)
    _, rec2 = _decide(log, reg, "duty", k2.secret, "RUN-X-A02", at=rec1_at + timedelta(minutes=1))
    assert rec2["key_id"] == "k2"
    # history signed by k1 still verifies after rotation
    reg2 = ApproverRegistry(tmp_path / "approvers.json")
    assert verify_decision(rec1, reg2) == (True, "signed") and verify_decision(rec2, reg2) == (True, "signed")
    ok, signed, unverified, _ = verify_signatures(log, reg2)
    assert ok and signed == 2 and unverified == 0

    # 3. a record claiming k1 signed it AFTER k1 expired is a failure, even with a valid HMAC
    late = {**rec1, "ts": (rec1_at + timedelta(hours=2)).isoformat(timespec="seconds")}
    from aeroproof.identity import sign_decision
    late["signature"] = sign_decision(late, k1_secret)
    ok, why = verify_decision(late, reg2)
    assert not ok and "expired key k1" in why

    # 4. revoke k2 now: its earlier decision stays valid; a later one does not; it cannot authenticate
    reg2.revoke("duty", "k2", at=rec1_at + timedelta(minutes=5))
    reg3 = ApproverRegistry(tmp_path / "approvers.json")
    assert verify_decision(rec2, reg3) == (True, "signed")
    later = {**rec2, "ts": (rec1_at + timedelta(minutes=6)).isoformat(timespec="seconds")}
    later["signature"] = sign_decision(later, k2.secret)
    assert "revoked key k2" in verify_decision(later, reg3)[1]
    with pytest.raises(IdentityError, match="revoked"):
        reg3.authenticate("duty", k2.secret, at=rec1_at + timedelta(minutes=6))
    with pytest.raises(IdentityError, match="already revoked"):
        reg3.revoke("duty", "k2")
    with pytest.raises(IdentityError, match="no key"):
        reg3.revoke("duty", "k9")

    # 5. a record naming a key the registry never had, or the wrong key for its signature
    assert "unknown key" in verify_decision({**rec2, "key_id": "k7"}, reg3)[1]
    assert verify_decision({**rec2, "key_id": "k1"}, reg3)[1] == "signature does not match"


def test_m7_records_without_key_id_verify_against_legacy_key(tmp_path):
    legacy = tmp_path / "legacy.json"
    legacy.write_text(json.dumps({"duty": {"name": "Duty Manager", "tier": 1, "secret": "old-secret"}}))
    reg = ApproverRegistry(legacy)
    log = AuditLog(tmp_path / "a.jsonl")
    _, rec = _decide(log, reg, "duty", "old-secret", "RUN-X-A01", at=T0)
    del rec["key_id"]  # as an M7 record would look
    assert verify_decision(rec, reg) == (True, "signed")
    # after a rotation the legacy key keeps its id and the old record still verifies
    reg.rotate("duty", grace=timedelta(hours=1), at=datetime.fromisoformat(rec["ts"]))
    assert verify_decision(rec, ApproverRegistry(legacy)) == (True, "signed")


def test_no_active_key_blocks_signing_and_api_style_auth(tmp_path):
    reg = _reg(tmp_path)
    kid = reg.get("agent").key_id
    reg.revoke("agent", kid, at=T0)
    with pytest.raises(IdentityError, match="no active key"):
        reg.get("agent", at=T0 + timedelta(seconds=1))
    assert reg.ids() == ["agent", "duty", "opsdir", "ruba"]  # the approver still exists; only the key is dead


def test_registry_refresh_picks_up_changes_made_by_another_process(tmp_path):
    import os
    reg = _reg(tmp_path)
    secret = reg.get("duty").secret
    assert reg.refresh() is False
    other = ApproverRegistry(tmp_path / "approvers.json")  # the CLI, in another process
    other.revoke("duty", "k1", at=T0)
    os.utime(tmp_path / "approvers.json", (T0.timestamp() + 1, T0.timestamp() + 1))  # ensure a distinct mtime
    assert reg.refresh() is True
    with pytest.raises(IdentityError, match="revoked"):
        reg.authenticate("duty", secret, at=T0 + timedelta(seconds=1))


def test_cli_rotate_list_revoke(tmp_path, capsys):
    from aeroproof import cli

    path = str(tmp_path / "approvers.json")
    assert cli.main(["approvers", "init", "--path", path]) == 0
    assert cli.main(["approvers", "rotate", "duty", "--grace-hours", "2", "--path", path]) == 0
    out = capsys.readouterr().out
    assert "New key k2 for duty" in out and "expire in 2.0 h" in out
    assert cli.main(["approvers", "list", "--path", path]) == 0
    out = capsys.readouterr().out
    assert "k1:active until" in out and "k2:active" in out
    assert cli.main(["approvers", "revoke", "duty", "--key", "k1", "--path", path]) == 0
    assert cli.main(["approvers", "list", "--path", path]) == 0
    assert "k1:revoked" in capsys.readouterr().out
    assert cli.main(["approvers", "revoke", "duty", "--key", "k1", "--path", path]) == 2
    assert cli.main(["approvers", "rotate", "ghost", "--path", path]) == 2
