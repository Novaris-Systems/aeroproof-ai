# M7 — Identity, Overdue Handling, Chain Anchoring, Approver UI

**Status:** implemented, 7 new tests (76 total), API round-trip covers bearer auth, signed decisions, anchoring and the page.

## Why

After M6 the gate blocked execution, but it still trusted a typed tier. Four gap-list rows remained open that can be closed offline: who the approver is, what happens when nobody decides, whether a whole-file rewrite can be detected, and whether an approver needs a terminal.

## What changed

| Area | Before | After |
|---|---|---|
| Identity | `--approver "Name" --tier 3`, trusted | **Registry** (`.aeroproof/approvers.json`, git-ignored; `approvers init` writes one with fresh secrets). `approve --as duty` authenticates against it; name and tier come from the registry; the decision record carries `identity: "signed"`, `approver_id`, and an **HMAC-SHA256 signature** over event, action, run, approver, tier, comment, required tier and timestamp. Typed mode still works and is recorded as `identity: "unverified"` so a reviewer can tell. The API accepts **only** `Authorization: Bearer <approver_id>:<secret>`; a typed tier in the body is ignored. |
| Overdue (MX-GV-001 §5) | Flag computed on read | `overdue` command and `POST /actions/sweep` write one `action_overdue` event per late action (idempotent, in the chain); the service sweeps every 60 s; `GET /actions/overdue` lists them; the page shows an OVERDUE pill. Nothing is auto-approved. |
| Anchoring | — | `anchor` records `{ts, seq, head}` in `anchors.jsonl` next to the log (and prints it for copying elsewhere). `verify` checks every anchor against the record at its seq, so a **rebuilt** chain — which the hash check alone cannot detect — is caught. Anchoring a broken chain is refused. |
| `verify` | chain only | chain + anchors + signatures, three lines, exit 6 if any fails |
| UI | — | `GET /` serves a single static page: pending actions with tier, escalation, basis, evidence and overdue state; approve/reject with credential; run scenario; sweep; anchor; verify. No build step, no framework. |

## Threat model, stated plainly

| Threat | Caught by |
|---|---|
| Edit a decision's tier, comment or approver in the log | chain (`hash` mismatch) and signature (payload mismatch) |
| Delete or reorder log lines | chain (sequence gap / `prev_hash`) |
| Rewrite the entire log consistently | anchors (head at seq N no longer matches) — provided the anchor was stored outside the writer's reach |
| Claim a tier one does not hold | registry: tier is never typed on the API; CLI typed mode is labelled `unverified` |
| Reuse a signature on another action | payload includes action id, run id and timestamp |
| Steal a secret | **partly addressed later**: M8 adds TLS; M9 adds rotation, expiry and revocation ([note](m9-credential-lifecycle.md)) so a leaked key can be retired without invalidating history. Still shared secrets in a file; SSO/OIDC and a secrets manager stay on the gap list |

## Results

| Check | Result |
|---|---|
| `approve --as duty` on a Tier-2 action | refused: requires Tier 2, approver (registry) is Tier 1 |
| wrong secret | refused, exit 7 |
| signed decision replayed | approver name and tier from the registry; `verify` → 1 signed |
| typed decision | recorded `identity: unverified`; `verify` counts it separately |
| edit `approver_tier` on a signed record | chain BROKEN at that seq **and** signature does not match |
| rewrite the whole log consistently after an anchor | chain OK, anchors BROKEN ("history before it was rewritten") |
| sweep at +10 / +45 / +50 / +70 min on Tier-1 and Tier-2 actions | 0 / 1 / 0 / 1 flagged — once each, tier-aware |
| API without credential / bad credential / Tier-0 approver on a Tier-1 action | 401 / 401 / 409 |

## Gap list after M7

Closed or narrowed: identity (registry-backed, signed), audit integrity (chain + anchors), scheduler (overdue sweep), operator interface (page). Still open: SSO/OIDC and secret rotation, TLS and rate limits, anchoring to WORM storage automatically, real executors, PII handling, security review. The M3 note's table is updated.

## Next

- **M5 (owner, needs key):** Anthropic-path verification.
- **M8 candidates:** OIDC header auth behind a reverse proxy; automatic anchor to an object store; a `docker compose` with TLS termination; load test of the sweep at scale.
