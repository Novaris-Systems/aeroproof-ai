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


class RemoteAnchorSink:
    """PUTs each anchor to an anchor store (``aeroproof anchor-server`` or any receiver with the same contract).

    Configured by AEROPROOF_ANCHOR_URL (e.g. http://anchor-store:8090) and optional AEROPROOF_ANCHOR_TOKEN.
    """

    def __init__(self, base_url: str, token: str | None = None, timeout: float = 5.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.token:
            h["Authorization"] = f"Bearer {self.token}"
        return h

    def put(self, a: "Anchor") -> dict:
        import urllib.error
        import urllib.request

        req = urllib.request.Request(f"{self.base_url}/anchors/{a.seq}", data=json.dumps(a.__dict__).encode(),
                                     method="PUT", headers=self._headers())
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return {"status": r.status, **json.loads(r.read() or b"{}")}
        except urllib.error.HTTPError as e:
            body = e.read()
            raise RuntimeError(f"anchor store refused seq {a.seq}: HTTP {e.code} {body.decode(errors='replace')[:200]}") from None

    def list(self) -> list[dict]:
        import urllib.request

        req = urllib.request.Request(f"{self.base_url}/anchors", headers=self._headers())
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return [json.loads(l) for l in r.read().decode().splitlines() if l.strip()]

    @classmethod
    def from_env(cls) -> "RemoteAnchorSink | None":
        import os

        url = os.getenv("AEROPROOF_ANCHOR_URL")
        return cls(url, os.getenv("AEROPROOF_ANCHOR_TOKEN")) if url else None


def chain_head(log: AuditLog) -> tuple[int, str]:
    v = log.verify()
    if not v.ok:
        raise RuntimeError(f"refusing to anchor a broken chain: {v.reason}")
    last_seq = max((int(r["seq"]) for r in log.read() if "seq" in r), default=-1)
    return last_seq, v.head


def anchor(log: AuditLog, anchors_path: Path | None = None, sink: RemoteAnchorSink | None = None) -> Anchor:
    """Record the chain head outside the log: always to the local anchors file, and to the remote sink when configured.

    The remote write happens first; if the store refuses (conflict, bad token, unreachable) nothing is written locally
    either, so the local file never claims an anchor the store does not hold.
    """
    last_seq, head = chain_head(log)
    a = Anchor(now_iso(), last_seq, head)
    if sink is not None:
        sink.put(a)
    p = anchors_path or log.path.with_name("anchors.jsonl")
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(a.__dict__) + "\n")
    return a


def anchor_if_changed(log: AuditLog, anchors_path: Path | None = None, sink: RemoteAnchorSink | None = None) -> Anchor | None:
    """Anchor only when the chain has grown since the last local anchor. Used by the service's background task."""
    p = anchors_path or log.path.with_name("anchors.jsonl")
    last = None
    if p.exists():
        lines = [l for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
        last = json.loads(lines[-1]) if lines else None
    try:
        seq, head = chain_head(log)
    except RuntimeError:
        return None
    if seq < 0 or (last and int(last["seq"]) == seq and last["head"] == head):
        return None
    return anchor(log, p, sink)


def _check_anchors(log: AuditLog, anchors: list[dict], source: str) -> tuple[bool, int, str]:
    by_seq = {int(r["seq"]): r["hash"] for r in log.read() if "seq" in r and "hash" in r}
    n = 0
    for a in anchors:
        n += 1
        if by_seq.get(int(a["seq"])) != a["head"]:
            return False, n, f"{source} anchor {n} (seq {a['seq']}, {a['ts']}) does not match the log — history before it was rewritten"
    return True, n, f"{n} {source} anchor(s) match" if n else f"no {source} anchors"


def verify_anchors(log: AuditLog, anchors_path: Path | None = None) -> tuple[bool, int, str]:
    """Every locally anchored head must equal the hash of the record at that seq. (ok, anchors checked, reason)."""
    p = anchors_path or log.path.with_name("anchors.jsonl")
    if not p.exists():
        return True, 0, "no anchors"
    anchors = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
    return _check_anchors(log, anchors, "local")


def verify_remote_anchors(log: AuditLog, sink: RemoteAnchorSink) -> tuple[bool, int, str]:
    """Same check against what the anchor store holds — the copy the log writer cannot edit."""
    try:
        anchors = sink.list()
    except Exception as exc:  # unreachable store is a failure to verify, not a pass
        return False, 0, f"anchor store unreachable: {exc}"
    return _check_anchors(log, anchors, "remote")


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
        if why in {"signed", "sso"}:
            signed += 1
        else:
            unverified += 1
    return True, signed, unverified, f"{signed} signed, {unverified} unverified"
