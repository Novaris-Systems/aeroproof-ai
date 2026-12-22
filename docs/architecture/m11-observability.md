# M11 — Observability: Metrics, Structured Request Log, Alert Webhook

**Status:** implemented, 7 new tests (97 total). The compose smoke job in CI reads `/metrics` over HTTPS and checks the api's request log is JSON without credentials.

## Why

The gap list's Observability row read "CLI output and the audit log" against a production need of "structured logs, traces per run, metrics on approval latency and overdue actions, alerting". Everything in that need can be derived from the audit log, which already is the trace per run. M11 adds the three missing surfaces without a second store that could disagree with the log.

## What changed

| Surface | What | Where |
|---|---|---|
| Metrics | `compute_metrics(log)` replays the audit log: runs, actions proposed by tier × kind, decisions by status × tier × identity mode (`signed` / `sso` / `unverified`), executions by system, overdue flags by tier, logged no-action reasons, pending actions and the oldest pending age by tier, pending-overdue by tier, and decision latency per tier (count, sum, max, p50, p95) next to the tier's MX-GV-001 §5 limit. Plus the last verification's chain / anchors / signatures / remote flags and alert delivery counts. | `aeroproof/observability.py` |
| Exposition | `GET /metrics` — Prometheus text format 0.0.4, hand-rolled (no client library). `GET /metrics.json` — the same as JSON. `python -m aeroproof metrics [--json]` — the same from the CLI. | `service.py`, `cli.py` |
| Request log | Pure-ASGI middleware around the app: one JSON line per request — `ts`, `method`, `route`, `path`, `status`, `duration_ms`, `client`, and `approver_id` when a credential was accepted, `run_id` / `action_id` from the path. The `Authorization` header and request bodies are never logged. `AEROPROOF_LOG_FORMAT=json` (default) \| `text` \| `off`. `serve` turns uvicorn's access log off so there is one log, not two. | `observability.RequestLogger` |
| Alerts | `Alerter` POSTs a JSON document to `AEROPROOF_ALERT_WEBHOOK` (optional `AEROPROOF_ALERT_TOKEN` as bearer). Two sources: the overdue sweep (one `action_overdue` per newly late action) and verification (`audit_verify_failed` with the failing checks), run on `/audit/verify`, and by a periodic verifier every `verify_seconds` (default 300). Repeats of the same condition are suppressed for the life of the process. Delivery failures are counted (`aeroproof_alerts_total{outcome="failed"}`) and never raised: an alerting outage must not stop the gate. | `observability.Alerter`, `service.py` |
| Compose | `AEROPROOF_LOG_FORMAT`, `AEROPROOF_ALERT_WEBHOOK`, `AEROPROOF_ALERT_TOKEN` pass through to the api container. | `docker-compose.yml`, `.env.example` |

## Design decisions

1. **Derived, not collected.** Metrics are recomputed from the audit log on each scrape. There is no counter that can drift from the record, no state lost on restart, and the numbers on `/metrics` are the numbers `verify` protects. At this scale (hundreds of lines) a replay per scrape is milliseconds; a cache keyed on the chain head is the obvious step if the log grows.
2. **No names in labels.** Labels are tiers, kinds, statuses, identity modes, systems. Approver names and ids appear in the request log (which stays on the host) but not on the metrics endpoint, which a scraper may reach.
3. **Latency is reported next to its limit.** `aeroproof_decision_latency_seconds_limit{tier}` carries the MX-GV-001 §5 window so a dashboard can draw p95 against the policy without knowing the policy.
4. **Alerts are a webhook, not a pager.** The prototype does not page anyone. The webhook is where a pager, chat channel or ticketing hook would be attached; the payload is small, self-describing JSON with `source: aeroproof-ai` and `kind`.
5. **Summary, not histogram.** p50/p95 are computed exactly from the replayed values; a histogram with fixed buckets would be the Prometheus-native choice for aggregation across instances, and there is one instance.

## What M11 does not claim

- No dashboards, no Prometheus or Grafana in the compose stack; `/metrics` is scrapeable and that is all. The endpoint is reachable through Caddy with no credential — acceptable because it carries no personal data; restrict it at the proxy for anything beyond a demo.
- No distributed tracing. The audit log *is* the per-run trace; there is no span model.
- Alert deduplication is per process: a restart re-alerts open conditions once. That is the safer failure mode.
- Delivery is best-effort over HTTPS with a bearer token; no signing of alert payloads, no retry queue.

## Results

| Check | Result |
|---|---|
| Metrics after SCN-001 with one approval and one rejection | runs 1; proposed = number of actions; `approved\|2\|unverified` 1, `rejected\|3\|unverified` 1; pending = actions − 2; latency count 1 for tiers 2 and 3; no names in the output |
| Sweep at +45 min on Tier-1 and Tier-2 actions | `pending_overdue_now{1}` 1, `{2}` 0; `overdue_flagged_total{1}` 1; oldest pending age 2 700 s |
| Exposition | every sample parses as `<name>{labels} <number>`; summary carries `_count`, `_sum`, `_max`, `_limit`; `remote_anchors` omitted when not configured |
| Webhook (local receiver) | overdue alerted once per action; same verification failure alerted once, a new one again; 500 from the receiver counted as `failed`, next delivery `sent`; bearer token sent; no secret in any payload |
| Live API | `/metrics` text with `signed` approval counted; `/metrics.json`; request log has `approver_id` on the accepted approval and none on the 401; the secret is absent from the log; editing a log line → `/audit/verify` 409 and exactly one `audit_verify_failed` alert; `aeroproof_audit_verified{check="chain"} 0` |
| CI compose smoke | `/metrics` over HTTPS shows the run and the signed approval and `remote_anchors` 1; api log contains `http_request` lines and not the registry secret |

## Next

- **M5 (owner, needs key):** Anthropic-path verification.
- **Gap list, remaining:** SSO/OIDC in substance, secrets manager, WORM anchor store, real executors, PII retention, external security review.
