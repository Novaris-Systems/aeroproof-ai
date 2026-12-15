"""Simulated executors behind the approval gate (M6).

Until now an approved action was only a record. This module adds the
*shape* of execution so the gate can be seen doing its job: an executor
will run only for an action whose replayed status is ``approved``, exactly
once, and writes what it did to the audit log.

Everything here is simulated. Each executor writes a line to
``.aeroproof/simulated_systems.jsonl`` instead of calling a reservations,
payments or messaging system. No network, no side effects outside that
file. The point is the *contract*, which a real executor would have to
keep:

1. ``status == "approved"`` or refuse (pending, rejected, unknown).
2. Idempotent: the action id is the idempotency key; a second call is
   refused and the first result is returned.
3. The execution is itself an audit event (``action_executed``) with the
   system name, the idempotency key and the simulated response.
4. The operator who triggered execution is recorded, separately from the
   approver.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

from .approvals import ApprovalGate, PendingAction
from .audit import AuditLog
from .config import REPO_ROOT

DEFAULT_SYSTEMS_PATH = REPO_ROOT / ".aeroproof" / "simulated_systems.jsonl"

SYSTEM_FOR_KIND = {
    "rebooking": "reservations (simulated)",
    "compensation": "payments (simulated)",
    "care": "vouchers (simulated)",
    "notification": "messaging (simulated)",
}


class ExecutionError(Exception):
    pass


@dataclass(frozen=True)
class ExecutionResult:
    action_id: str
    system: str
    idempotency_key: str
    response: dict
    executed_at: str
    operator: str
    already_executed: bool = False


class SimulatedExecutor:
    def __init__(self, log: AuditLog, systems_path: Path | None = None) -> None:
        self.log = log
        self.gate = ApprovalGate(log)
        self.systems_path = systems_path or DEFAULT_SYSTEMS_PATH

    # ---- state from the log ----------------------------------------------
    def executed(self, action_id: str) -> dict | None:
        for rec in self.log.read():
            if rec.get("event") == "action_executed" and rec.get("action_id") == action_id:
                return rec
        return None

    # ---- the contract ------------------------------------------------------
    def execute(self, action_id: str, operator: str) -> ExecutionResult:
        if not operator.strip():
            raise ExecutionError("operator identity is required")
        action = self.gate.get(action_id)
        if action is None:
            raise ExecutionError(f"unknown action {action_id}")
        if action.status != "approved":
            raise ExecutionError(
                f"{action_id} is '{action.status}', not 'approved' — the gate blocks execution (MX-GV-001 §3.2)"
            )
        prior = self.executed(action_id)
        if prior:
            return ExecutionResult(action_id, prior["system"], prior["idempotency_key"], prior["response"],
                                   prior["ts"], prior["operator"], already_executed=True)
        system = SYSTEM_FOR_KIND.get(action.kind, "unknown system (simulated)")
        response = self._simulate(action, system)
        self.systems_path.parent.mkdir(parents=True, exist_ok=True)
        with self.systems_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"system": system, "idempotency_key": action_id, "request": action.details,
                                 "response": response}, ensure_ascii=False, default=str) + "\n")
        rec = self.log.append("action_executed", run_id=action.run_id, action_id=action_id, system=system,
                              idempotency_key=action_id, operator=operator, approver=action.approver,
                              approver_tier=action.approver_tier, response=response)
        return ExecutionResult(action_id, system, action_id, response, rec["ts"], operator)

    @staticmethod
    def _simulate(action: PendingAction, system: str) -> dict:
        d = action.details
        if action.kind == "rebooking":
            n = len(d.get("priority_order", d.get("selected", []))) or (1 if d.get("passenger_id") else 0)
            return {"status": "simulated_ok", "reference": f"SIM-RBK-{action.action_id[-6:]}", "passengers_rebooked": n}
        if action.kind == "compensation":
            per = d.get("credits_per_passenger") or d.get("provisional_credits") or 0
            n = d.get("passengers") or d.get("group_size") or 0
            return {"status": "simulated_ok", "reference": f"SIM-PAY-{action.action_id[-6:]}", "credits_total": per * n,
                    "note": "held open: no payment" if "held open" in action.summary else "payment instruction recorded"}
        if action.kind == "care":
            return {"status": "simulated_ok", "reference": f"SIM-VCH-{action.action_id[-6:]}",
                    "hotel_booked": bool(d.get("hotel_required"))}
        if action.kind == "notification":
            return {"status": "simulated_ok", "reference": f"SIM-MSG-{action.action_id[-6:]}",
                    "channels": ["sms", "email"], "in_person_required": d.get("in_person_required", [])}
        return {"status": "simulated_ok", "reference": f"SIM-{action.action_id[-6:]}"}
