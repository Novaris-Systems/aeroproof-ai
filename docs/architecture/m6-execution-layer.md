# M6 — Governed Execution Layer

**Status:** implemented, 8 new tests (69 total), API tested over a live socket. Docker image is built and smoke-tested by CI on GitHub's runners (not built in the author's environment, which has no Docker daemon).

## Why this milestone

The M3 gap list opened with three rows a reviewer weighs first: execution, audit integrity, deployment. The 10 December review also asked whether "approved = recorded, never executed" is a convincing human-in-the-loop demonstration. M6 answers by making execution *exist* and showing the gate block it, without calling anything real.

## What changed

| Area | Before | After |
|---|---|---|
| Execution | An approved action was a record | `SimulatedExecutor.execute(action_id, operator)` runs only when the replayed status is `approved`; refuses pending, rejected and unknown actions; idempotent on the action id; writes `action_executed` to the audit log and a line to `simulated_systems.jsonl` |
| Audit log | Append-only JSONL | Every record carries `seq`, `prev_hash`, `hash` (SHA-256 of canonical JSON). `AuditLog.verify()` reports the first edited, removed or reordered record. Pre-M6 lines are tolerated as *unchained* |
| Interface | CLI only | Starlette HTTP API (`python -m aeroproof serve`): health, scenarios, runs, pending, approve, reject, execute, audit, verify. Same functions as the CLI; no logic of its own |
| Packaging | Laptop | `Dockerfile` (index built at image build, `/health` healthcheck), `.dockerignore`, CI job that builds the image and curls `/health` |

## The contract an executor must keep

1. **Gate first.** `status == "approved"` from the replayed log, or refuse with the policy clause (MX-GV-001 §3.2). The executor does not trust any in-memory object.
2. **Once.** The action id is the idempotency key. A second call returns the first result with `already_executed: true` and writes nothing.
3. **Audited.** Execution is an event in the same chain as the proposal and the decision: system, key, operator, approver, approver tier, simulated response.
4. **Operator ≠ approver.** Both are recorded. A real deployment would require them to differ; the prototype records them so the policy can be checked later.

## Tamper evidence, precisely

`verify` recomputes the chain from the genesis hash. Three failures are distinguished and tested: content edited (hash mismatch), a line removed (sequence gap), lines reordered (prev_hash mismatch). This is tamper-*evident*: a party who can rewrite the whole file can rebuild the chain. Anchoring the head hash where the writer cannot change it is the production step and stays on the gap list.

## HTTP API

```
GET  /health                     liveness, version, audit chain status
GET  /scenarios
POST /runs                       {"scenario_id": "SCN-002"}               → 201, actions pending
GET  /runs/{run_id}/actions
GET  /actions/pending?run_id=
GET  /actions/{id}               includes overdue and executed flags
POST /actions/{id}/approve       {"approver": "...", "tier": 2, "comment": "..."}   409 on refusal
POST /actions/{id}/reject        same body
POST /actions/{id}/execute       {"operator": "..."}      201 executed · 200 already executed · 409 refused
GET  /audit?run_id=
GET  /audit/verify               200 intact · 409 broken
```

Refusals are HTTP 409 with the gate's own message, so a client sees the same words a CLI user sees.

## What M6 does not claim

- **No authentication.** Approver name and tier are still typed in the request body. Faking a login would be worse than having none; the gap-list row stands.
- **Nothing real is called.** Every executor writes to a local file. The word *simulated* is in every system name and in `/health`.
- **No scheduler.** Overdue actions are flagged on read; nobody is paged.

## Results

| Check | Result |
|---|---|
| Execute a pending action | refused, exit 5, no file written, no audit event |
| Execute a rejected action | refused |
| Execute an approved action | `action_executed` written, one line in `simulated_systems.jsonl` |
| Execute it again | first result returned, nothing written |
| Edit an approval record in the log | `verify` → BROKEN at that seq, "record was edited" |
| Delete a line | `verify` → BROKEN, "removed or reordered" |
| API round-trip (run → refused execute → refused under-tier approve → approve → execute → re-execute → verify) | passes over a live uvicorn socket in `tests/test_execution_layer.py` |

## Next

- **M5 (owner):** Anthropic-path verification with a key; results committed as `latest-anthropic.*`.
- **M7 candidates:** identity (signed decisions or an OIDC header check), overdue scheduler, chain-head anchoring, a small browser UI over the API for approvers.
