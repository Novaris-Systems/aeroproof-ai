"""Human-approval gate (MX-GV-001 §3).

Every consequential action the workflow recommends becomes a
``PendingAction`` written to the audit log with status ``pending``. The
only transitions are ``approved`` and ``rejected``, and only a human can
make them, from the CLI, by stating their identity and tier. The gate
checks:

* the action exists and is still pending (no double decisions),
* the approver's declared tier meets the action's required tier,
* the decision is recorded with approver, tier, time and comment.

There is no auto-approve, no timeout-approve, and nothing in this module
executes anything. An approved action is a *record that a human said yes*;
executing it against a real system is explicitly out of scope (README §4).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from .audit import AuditLog
from .identity import Approver
from .policy_rules import TIER_APPROVER, TIER_DECISION_MINUTES


@dataclass
class PendingAction:
    action_id: str
    run_id: str
    scenario_id: str
    kind: str  # rebooking | compensation | care | notification | escalation
    summary: str
    required_tier: int
    policy_basis: list[str]
    reason: str
    evidence_chunk_ids: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)
    escalated: bool = False
    recommended_by: str = "aeroproof-ai (system)"
    status: str = "pending"
    proposed_at: str = ""
    decided_at: str | None = None
    approver: str | None = None
    approver_tier: int | None = None
    comment: str | None = None

    @property
    def approver_role(self) -> str:
        return TIER_APPROVER[self.required_tier]

    def overdue(self, at: datetime | None = None) -> bool:
        if self.status != "pending" or not self.proposed_at:
            return False
        at = at or datetime.now(tz=datetime.fromisoformat(self.proposed_at).tzinfo)
        limit = timedelta(minutes=TIER_DECISION_MINUTES[self.required_tier])
        return at - datetime.fromisoformat(self.proposed_at) > limit if limit else False

    def to_dict(self) -> dict:
        return asdict(self)


class ApprovalError(Exception):
    pass


class ApprovalGate:
    def __init__(self, log: AuditLog) -> None:
        self.log = log

    # ---- write side -------------------------------------------------------
    def propose(self, action: PendingAction) -> PendingAction:
        rec = self.log.append("action_proposed", **{**action.to_dict(), "proposed_at": None})
        action.proposed_at = rec["ts"]
        return action

    def decide(self, action_id: str, decision: str, approver: str, approver_tier: int, comment: str = "",
               credential: "Approver | None" = None, identity: str = "signed") -> PendingAction:
        """Record a human decision.

        ``credential``: an :class:`~aeroproof.identity.Approver` from the registry. When given, the
        approver's name and tier come from the registry (the typed values are ignored) and the record
        is HMAC-signed (``identity: "signed"``). Without it the typed values are used and the record
        says ``identity: "unverified"`` so a reviewer can tell the two apart.
        """
        if decision not in {"approved", "rejected"}:
            raise ApprovalError("decision must be 'approved' or 'rejected'")
        if credential is not None:
            approver, approver_tier = credential.name, credential.tier
        if not approver.strip():
            raise ApprovalError("approver identity is required (MX-GV-001 §3.3)")
        action = self.get(action_id)
        if action is None:
            raise ApprovalError(f"unknown action {action_id}")
        if action.status != "pending":
            raise ApprovalError(f"{action_id} already {action.status} by {action.approver} at {action.decided_at}")
        if approver_tier < action.required_tier:
            raise ApprovalError(
                f"{action_id} requires Tier {action.required_tier} ({action.approver_role}); "
                f"approver declared Tier {approver_tier}"
            )
        from .audit import now_iso
        from .identity import sign_decision

        fields = dict(action_id=action_id, run_id=action.run_id, approver=approver, approver_tier=approver_tier,
                      comment=comment, required_tier=action.required_tier)
        if credential is not None:
            ts = now_iso()
            if identity not in {"signed", "sso"}:
                raise ApprovalError("identity must be 'signed' or 'sso'")
            fields.update(identity=identity, approver_id=credential.approver_id, key_id=credential.key_id)
            if identity == "sso":
                fields["email"] = credential.email
            fields["signature"] = sign_decision({"event": f"action_{decision}", "ts": ts, **fields}, credential.secret)
            rec = self.log.append(f"action_{decision}", ts=ts, **fields)
        else:
            rec = self.log.append(f"action_{decision}", identity="unverified", **fields)
        action.status = decision
        action.decided_at = rec["ts"]
        action.approver = approver
        action.approver_tier = approver_tier
        action.comment = comment
        return action

    # ---- read side (replay) ----------------------------------------------
    def all_actions(self) -> dict[str, PendingAction]:
        actions: dict[str, PendingAction] = {}
        for rec in self.log.read():
            ev = rec.get("event")
            if ev == "action_proposed":
                data = {k: v for k, v in rec.items() if k not in {"ts", "event"}}
                # The proposal record is written before the timestamp is known, so
                # its own proposed_at is empty; the record's ts is the proposal time.
                # (Found by the overdue test, Dec 2026: replayed actions could never be overdue.)
                if not data.get("proposed_at"):
                    data["proposed_at"] = rec["ts"]
                known = PendingAction.__dataclass_fields__.keys()
                actions[data["action_id"]] = PendingAction(**{k: v for k, v in data.items() if k in known})
            elif ev in {"action_approved", "action_rejected"}:
                a = actions.get(rec["action_id"])
                if a is None:
                    continue
                a.status = ev.removeprefix("action_")
                a.decided_at = rec["ts"]
                a.approver = rec.get("approver")
                a.approver_tier = rec.get("approver_tier")
                a.comment = rec.get("comment")
        return actions

    def get(self, action_id: str) -> PendingAction | None:
        return self.all_actions().get(action_id)

    def pending(self, run_id: str | None = None) -> list[PendingAction]:
        return [
            a for a in self.all_actions().values()
            if a.status == "pending" and (run_id is None or a.run_id == run_id)
        ]

    def for_run(self, run_id: str) -> list[PendingAction]:
        return [a for a in self.all_actions().values() if a.run_id == run_id]
