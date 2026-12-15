# M9 — Credential Lifecycle, Dependency Scanning, Security Statement

**Status:** implemented, 7 new tests (87 total). Closes the "no rotation, no expiry" row the M7 threat model left open, and the "dependency scanning" and "threat model" items of the security-review row.

## Why

M7 made decisions signed and registry-backed, then said plainly: *shared secrets, no rotation, no expiry — not addressed.* A leaked secret therefore stayed valid forever and could not be retired without editing the file by hand — which would also break verification of every decision that key had signed. M9 makes a credential something with a lifetime, without touching history.

## What changed

| Area | Before (M7) | After (M9) |
|---|---|---|
| Registry shape | one `secret` per approver | a list of `keys`, each `{kid, secret, created, expires, revoked}`. The M7 shape still loads as one key `k0` with no expiry and is rewritten on the first `rotate`. |
| Authentication | secret matches | the matching key must be **active now**: not before `created`, not at/after `expires`, not at/after `revoked`. Comparison runs over every key in constant time. |
| Signing | signature only | the decision record also carries `key_id`. The signed payload is unchanged, so M7 signatures still verify. |
| Verification | signature + registry tier | signature with the key named by `key_id` (legacy records: `k0`, then any key), registry tier, **and** the decision's `ts` inside that key's validity window. A decision signed before a key expired or was revoked stays valid; one timestamped after is "signed with expired/revoked key". |
| Rotation | — | `approvers rotate <id> [--grace-hours H]`: issues `k<n+1>`, prints its secret once, and sets `expires = now + H` on every currently active key (0 = at once). |
| Revocation | — | `approvers revoke <id> --key <kid>`: immediate; cannot be undone; earlier decisions remain valid. |
| Running API | registry read at start | `refresh()` re-reads the file when its mtime changes, on every credential check, so a rotation made on the host takes effect without a restart. |
| `approvers list` | id, tier, name | plus each key's id and status (`active until …`, `expired`, `revoked`). |
| CI | tests, eval, container, compose | + `dependency-audit` job: `pip-audit --strict` over the installed set including the API extras. + `.github/dependabot.yml` for pip, GitHub Actions and Docker base images (weekly). |
| Repo | — | `SECURITY.md`: the consolidated threat table (M6–M9), the out-of-scope list, reporting. |

## Design decisions

1. **Time is part of the verdict.** A signature proves *which key* signed; the window proves the key was *allowed to* at that moment. Both are needed, otherwise a stolen-then-revoked key could still sign backdated-looking records. The window is checked against the record's own `ts`, which is inside the signed payload, so it cannot be moved without breaking the signature.
2. **Keys are never deleted.** Deleting a key would orphan every decision it signed. `revoked` is a timestamp, not a removal.
3. **Grace by default (24 h).** Rotation is meant to be routine. An approver gets the new secret, their old one keeps working until the grace ends, nothing is interrupted. `--grace-hours 0` is the emergency path.
4. **Legacy compatibility over a migration step.** Loading the M7 shape as `k0` means existing logs and registries keep working with no command to run.
5. **Dependency scanning fails the build.** `--strict` turns an advisory into a red CI; Dependabot proposes the fix. A false positive is handled by pinning, not by muting the job.

## What M9 does not claim

- Still a **shared-secret file**. No SSO, no hardware keys, no secrets manager; the registry's protection is file permissions. Rotation limits the damage of a leak; it does not detect one.
- No **automatic** rotation schedule and no **lockout** after failed attempts.
- `pip-audit` covers Python packages; the container's OS packages are covered only by Dependabot's base-image updates.

## Results

| Check | Result |
|---|---|
| rotate with 1 h grace; old secret at +30 min / +60 min | accepted (`k1`) / refused "expired" |
| rotate with 0 grace | previous key refused at once; new key is the only active one |
| decision signed by `k1`, then rotate, then revoke `k2` | `k1` and `k2` decisions still verify: `signed 2, unverified 0` |
| record with a valid `k1` HMAC but `ts` after `k1` expired | "signed with expired key k1" |
| record with a valid `k2` HMAC but `ts` after `k2` revoked | "signed with revoked key k2" |
| `key_id` the registry never issued / wrong key for the signature | "signed with unknown key" / "signature does not match" |
| M7-shaped registry and record without `key_id` | verifies against `k0`, before and after a rotation |
| API registry after a CLI revoke on the host | next credential check reloads; revoked key refused |
| compose smoke in CI | reads the secret from `keys[-1]` of the generated registry |

## Next

- **M5 (owner, needs key):** Anthropic-path verification; the injection suite then produces its first numbers.
- **Gap list, remaining:** SSO/OIDC, secrets manager, lockout/rate limiting, WORM-backed anchor store, PII retention policy, real executors, external security review.
