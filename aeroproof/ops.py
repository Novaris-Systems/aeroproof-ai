"""Operational routines over the audit log (M7): overdue sweep and chain anchoring."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .approvals import ApprovalGate, PendingAction
from .audit import AuditLog, now_iso
from .config import REPO_ROOT
from .identity import ApproverRegistry, verify_decision
from .policy_rules import TIER_DECISION_MINUTES

DEFAULT_ANCHORS_PATH = REPO_ROOT / ".aeroproof" / "anchors.jsonl"


# ---- overdue (MX-GV-001 §5) --------------------------------------------------
def sweep_overdue(log: AuditLog, now: datetime | None = None) -> list[PendingAction]:
    """Write one ``action_overdue`` event per pending action past its tier's time limit. Idempotent."""
    gate = ApprovalGate(log)
    already = {r["action_id"] for r in log.read() if r.get("event") == "action_overdue"}
    now = now or datetime.now(timezone.utc)
    flagged = []
    for a in gate.pending():
        if a.action_id in already or not a.overdue(now):
            continue
        log.append("action_overdue", run_id=a.run_id, action_id=a.action_id, required_tier=a.required_tier,
                   proposed_at=a.proposed_at, limit_minutes=TIER_DECISION_MINUTES[a.required_tier])
        flagged.append(a)
    return flagged


def overdue_ids(log: AuditLog) -> set[str]:
    return {r["action_id"] for r in log.read() if r.get("event") == "action_overdue"}


# ---- anchoring ----------------------------------------------------------------
@dataclass(frozen=True)
class Anchor:
    ts: str
    seq: int
    head: str


def anchor(log: AuditLog, anchors_path: Path | None = None) -> Anchor:
    """Record the chain head outside the log. The returned anchor is also what an operator would copy elsewhere."""
    v = log.verify()
    if not v.ok:
        raise RuntimeError(f"refusing to anchor a broken chain: {v.reason}")
    last_seq = max((int(r["seq"]) for r in log.read() if "seq" in r), default=-1)
    a = Anchor(now_iso(), last_seq, v.head)
    p = anchors_path or log.path.with_name("anchors.jsonl")
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(a.__dict__) + "\n")
    return a


def verify_anchors(log: AuditLog, anchors_path: Path | None = None) -> tuple[bool, int, str]:
    """Every anchored head must equal the hash of the record at that seq. (ok, anchors checked, reason)."""
    p = anchors_path or log.path.with_name("anchors.jsonl")
    if not p.exists():
        return True, 0, "no anchors"
    by_seq = {int(r["seq"]): r["hash"] for r in log.read() if "seq" in r and "hash" in r}
    n = 0
    for line in p.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        a = json.loads(line)
        n += 1
        if by_seq.get(int(a["seq"])) != a["head"]:
            return False, n, f"anchor {n} (seq {a['seq']}, {a['ts']}) does not match the log — history before it was rewritten"
    return True, n, f"{n} anchor(s) match"


# ---- signatures ---------------------------------------------------------------
def verify_signatures(log: AuditLog, registry: ApproverRegistry) -> tuple[bool, int, int, str]:
    """(ok, signed, unverified, reason) over all decision records."""
    signed = unverified = 0
    for r in log.read():
        if r.get("event") not in {"action_approved", "action_rejected"}:
            continue
        ok, why = verify_decision(r, registry)
        if not ok:
            return False, signed, unverified, f"seq {r.get('seq')}: {why}"
        if why == "signed":
            signed += 1
        else:
            unverified += 1
    return True, signed, unverified, f"{signed} signed, {unverified} unverified"
