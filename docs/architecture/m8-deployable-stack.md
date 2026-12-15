# M8 — Deployable Stack: TLS, Anchor Store, Automatic Anchoring

**Status:** implemented; 4 new tests (80 total). The compose stack is brought up and exercised over HTTPS by CI on every push (`compose-smoke` job); the author's environment has no Docker daemon, so CI is the verification.

## Why

M7 left three practical gaps: anchors lived next to the log they protect, anchoring was a manual command, and the API ran plain HTTP. M8 closes them with the smallest honest stack: one reverse proxy for TLS, one API container, and one **separate** container holding the anchors.

## The trust boundary

```
browser ──HTTPS──▶ caddy ──HTTP──▶ api  (audit-data volume: audit.jsonl, index, registry)
                                    │ PUT /anchors/<seq>   GET /anchors
                                    ▼
                               anchor-store (anchor-data volume: anchor-store.jsonl)
```

The `api` container can **send** a chain head to the store and **read** the store back; it cannot open the store's file. A party who can rewrite `audit.jsonl` and the local `anchors.jsonl` consistently fools the local check — the test `test_remote_anchor_catches_rewrite_even_if_local_anchors_are_replaced` does exactly that — and is still caught by `verify_remote_anchors`, because the store holds the original head for that sequence number.

## What changed

| Area | Change |
|---|---|
| Anchor store (`anchor_server.py`) | Stdlib HTTP receiver: `PUT /anchors/<seq>` (201 stored · 200 identical · 409 different head for the same seq), `GET /anchors` (JSON Lines), `GET /health`, `DELETE` → 405. Optional shared token. Append-only by construction. |
| Remote sink (`ops.RemoteAnchorSink`) | Configured by `AEROPROOF_ANCHOR_URL` / `AEROPROOF_ANCHOR_TOKEN`. `anchor()` writes to the store **first**; if the store refuses, nothing is written locally, so the local file never claims an anchor the store lacks. |
| Automatic anchoring | `anchor_if_changed()` anchors only when the chain has grown; the service runs it every 5 minutes (configurable). Manual `anchor` and `POST /audit/anchor` still work. |
| Verification | `verify` prints a fourth line, `remote`, when a store is configured; an unreachable store is a verification **failure**, not a pass. `/health` and `/audit/verify` carry `remote_anchors`. |
| TLS | `deploy/Caddyfile`: Caddy terminates TLS with its internal CA (`tls internal`), redirects HTTP→HTTPS, adds HSTS/nosniff/frame-deny headers, caps request bodies at 64 KB. For a real hostname: replace the site address, drop `tls internal`. |
| Compose | `docker-compose.yml`: caddy, api, anchor-store; three volumes; health checks; the api ingests the index and generates the approver registry on first start. |
| CI | `compose-smoke`: `docker compose up --wait`, then over HTTPS: health with `remote_anchors.ok`, approver page, HTTP→HTTPS redirect, run → refused execute → approve with the generated registry → execute → anchor (`remote: true`) → verify; finally reads the anchor file **inside the anchor-store container**. |

## What M8 does not claim

- **The anchor store is a reference receiver**, not WORM storage. It is append-only in code and in a separate container, which is enough to demonstrate the property; an S3 bucket with object lock is the production equivalent and the client contract is the same (PUT a small JSON per sequence number).
- **TLS is self-signed** (Caddy internal CA). Browsers warn once; `curl -k` in CI. A public hostname gets a real certificate from the same Caddyfile minus one line.
- **No SSO, no secret rotation, no real rate limiter** — Caddy's rate-limit module is a plugin; the body-size cap is a floor, not a limiter. These rows stay on the gap list.
- **Not run by the author.** CI's `compose-smoke` job is the evidence; its log shows the anchor file read from the store container.

## Results (from CI on this branch)

See the `compose-smoke` job on the PR. Locally, the unit tests cover the store contract (append-only, token, idempotent PUT, conflict on a different head, DELETE refused), the remote sink's refusal path, `anchor_if_changed`, the rewrite-catching property, and the unreachable-store failure.

## Next

- **M5 (owner):** Anthropic-path verification — now also runnable inside the stack with `AEROPROOF_LLM=anthropic ANTHROPIC_API_KEY=… docker compose up`.
- **Gap list, remaining:** SSO/OIDC via a Caddy forward-auth module, secret rotation, WORM-backed anchor store, PII handling, real executors, external security review.
