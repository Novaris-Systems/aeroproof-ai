# M10 — Gateway Identity (the SSO shape)

**Status:** implemented; 3 new tests (83 total). CI runs a second compose job (`compose-smoke-sso`) that puts the auth gateway in front and proves identity comes from the gateway, not the client.

## Why

M7 gave the gate registry-backed identity, but the credential was still a shared secret typed by the approver. Enterprises do not want another secret: they want the approver's existing login. The standard way to get there without teaching the application about OIDC is **forward auth**: the reverse proxy asks an identity gateway on every request, and passes the verified identity to the application as headers. oauth2-proxy, Authelia, Pomerium and cloud identity-aware proxies all speak this contract.

## The contract

```
browser ──HTTPS──▶ caddy ──(sub-request GET /verify)──▶ auth-gateway
                     │ 200 + X-Forwarded-User / X-Forwarded-Email
                     ▼
                    api   trusts those headers ONLY when caddy also sends
                          X-Aeroproof-Proxy-Secret == AEROPROOF_PROXY_SECRET
```

Three guarantees, each tested:

1. **A client cannot forge identity.** Sending `X-Forwarded-Email` without the proxy secret → 401 (`test_api_gateway_headers_require_proxy_secret`). Through Caddy the client's copy is overwritten by `copy_headers` from the gateway's answer, and the proxy secret is added by Caddy, never by the client (`compose-smoke-sso`).
2. **The tier still comes from the registry.** The gateway says *who*; `ApproverRegistry.by_email()` says *what tier*. An authenticated user who is not a registered approver is refused with `not a registered approver`.
3. **The decision is still signed.** Records carry `identity: "sso"`, `approver_id`, `email`, and an HMAC over the same payload as before plus the email. `verify` counts sso and signed decisions together; a changed email breaks the signature.

## What changed

| Area | Change |
|---|---|
| `identity.py` | Registry entries may carry `email`; `by_email()`; the template includes example emails; `SIGNED_FIELDS` gains `identity` and `email` |
| `approvals.decide(identity=…)` | `"signed"` (bearer) or `"sso"` (gateway); anything else refused |
| `service.py` | `_credential()` tries gateway headers (proxy-secret guarded) first, then bearer; `GET /whoami` shows what the API sees; `/health.gateway_identity` |
| `auth_gateway.py` | Mock forward-auth gateway (stdlib): `GET /verify` with Basic auth → 200 + identity headers, else 401 + `WWW-Authenticate`. `auth-gateway init` writes a users file with random passwords printed once |
| `deploy/Caddyfile.sso` | `forward_auth auth-gateway:8091 { uri /verify; copy_headers … }`, `header_up X-Aeroproof-Proxy-Secret {env.…}`; `/health` stays open for probes |
| `docker-compose.yml` | `CADDYFILE` selector; `auth-gateway` service under profile `sso`; proxy secret passed to caddy and api |
| Approver page | Calls `/whoami`; behind a gateway it hides the secret fields and shows "Signed in via gateway as …" |

## Replacing the mock with a real identity provider

Swap the `auth-gateway` service for oauth2-proxy (or similar) configured against the organisation's OIDC issuer, keep `forward_auth` pointing at it, and set `copy_headers` to the header names it emits. The API does not change. Approver tiers stay in the registry, keyed by email — which is the right place for an authorisation decision an identity provider should not own.

## What M10 does not claim

- **The mock gateway is not an identity provider.** Basic auth against a file, passwords printed to the log at init. Dev and CI only; the compose file says so.
- **Still one proxy secret**, shared between Caddy and the API. Rotation is manual.
- **No session management, no MFA, no group→tier sync.** Those belong to the real IdP and to a future registry-sync job.

## Gap list after M10

Identity row: closed in shape (gateway identity, registry tiers, signed records); open in substance until a real OIDC proxy replaces the mock. Remaining rows: secret rotation, WORM anchor store, real executors, PII handling, external security review, and the owner's M5 verification run.
