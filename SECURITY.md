# Security

AeroProof AI is a **public prototype, not a client delivery**. All data is synthetic (fictional carrier "Meridian Air", MX). Nothing in this repository calls a real airline, payment or messaging system. This page states what the prototype defends against, what it does not, and how to report a problem.

## Reporting

Open a GitHub issue titled `security:` with the commit and the steps. For anything you would rather not post publicly, say so in the issue and the owner (Novaris Systems) will reply with a private channel. There is no bug bounty.

## Scope: what the gate protects

The property the prototype demonstrates is: **no consequential action is executed unless a human with the required tier approved it, and the record of that decision cannot be altered or removed without detection.**

| Threat | Defence | Since | Evidence |
|---|---|---|---|
| Execute an action nobody approved | `SimulatedExecutor` replays the log and refuses anything not `approved`; idempotent on action id | M6 | `tests/test_execution_layer.py` |
| Claim a tier one does not hold | Tier comes from the approver registry; the API never accepts a typed tier; CLI typed decisions are recorded `identity: unverified` | M7 | `tests/test_identity_ops.py` |
| Edit a decision's tier, comment or approver in the log | Hash chain (`seq`, `prev_hash`, `hash`) + HMAC-SHA256 signature over the decision | M6, M7 | `verify` → BROKEN |
| Delete or reorder log lines | Hash chain | M6 | `verify` → sequence gap / prev_hash mismatch |
| Rewrite the whole log consistently | Anchors: the chain head at seq *n* is stored where the writer cannot change it (separate `anchor-store` container; `PUT` only, no `DELETE`) | M7, M8 | `test_remote_anchor_catches_rewrite_even_if_local_anchors_are_replaced` |
| Reuse a signature on another action or time | Signed payload includes action id, run id and timestamp | M7 | `test_forged_or_altered_signature_detected` |
| Use a credential after it was rotated out or revoked | Keyed credentials with `created` / `expires` / `revoked`; `authenticate` accepts only a key active now; `verify` fails a decision timestamped after its key's window | M9 | `tests/test_credential_lifecycle.py` |
| Invalidate history by rotating a key | Decisions carry `key_id`; old keys stay in the registry and still verify decisions made while they were valid | M9 | same |
| Make the model follow text planted in a retrieved document | Injection suite (15 probes) in the evaluation harness for LLM back-ends; system prompt restricts answers to cited passages | M5 (prepared) | `eval --llm anthropic`, not yet run |
| Vulnerable dependency | `pip-audit --strict` job in CI; Dependabot for pip, GitHub Actions and Docker base images | M9 | CI `dependency-audit` |
| Plain-text transport | Caddy terminates TLS (internal CA in the compose stack; real certificate with one Caddyfile change); HTTP → HTTPS redirect; HSTS, nosniff, frame-deny; 64 KB body cap | M8 | CI `compose-smoke` |

## Out of scope: what is not addressed

These are listed so nobody mistakes the demo for a product. Each is a row of the [production-readiness gap list](docs/architecture/m3-evaluation.md#production-readiness-gap-list).

- **The registry is a file.** Secrets are shared secrets in `.aeroproof/approvers.json`, protected by file permissions only. No SSO/OIDC, no hardware keys, no secrets manager. Rotation (M9) limits the blast radius of a leak; it does not prevent one.
- **Anchor store is a reference receiver**, not WORM object storage. Append-only in code and in a separate container; a party with root on the host can still delete the volume. `verify` would then report the store unreachable or empty, which is a failure, not a pass.
- **No rate limiting, no lockout** on credential attempts. Caddy's body cap is a floor.
- **Operator ≠ approver is recorded, not enforced.**
- **No penetration test and no external review** have been performed. The threat model above is the author's.
- **Prompt injection** is measured only once the LLM path is run (M5); until then the extractive baseline echoes passages verbatim by design and is not a defence.
- **Metrics and logs:** `/metrics` carries only tiers, kinds, statuses and identity modes — no names or ids — and is reachable without a credential; restrict it at the proxy beyond a demo. The request log holds approver ids and paths, never the `Authorization` header or a body. Alert payloads name actions and tiers, not people.
- **PII:** the synthetic passenger extract contains no real people; the audit log stores passenger ids and contact *flags*, not contact details. No retention or deletion policy exists.

## Practices in this repository

- No credentials in git: `.env`, `.aeroproof/` and the registry are ignored; `approvers.example.json` holds placeholders only.
- Every push runs tests, the evaluation harness with a 90 % floor, `pip-audit`, a container build and the compose stack over HTTPS.
- Each milestone is a reviewed pull request with an architecture note stating what it claims and what it does not.
