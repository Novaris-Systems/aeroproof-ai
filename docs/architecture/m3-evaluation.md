# M3 — Evaluation Harness

**Status:** implemented, runs offline in CI on every push. Results in [`evals/results/latest.md`](../../evals/results/latest.md), regenerated with `python -m aeroproof eval`.

## What is measured, and why these four

The public claim is "an evaluation framework scoring retrieval relevance, grounding and traceability". Each of those words gets a suite, plus one that keeps the code honest against the policy documents.

| Suite | Question it answers | Cases | Source |
|---|---|---|---|
| **retrieval** | Does the right clause come back, and how high? | 25 in-scope + 2 out-of-scope | `evals/retrieval_cases.json` |
| **grounding** | Does the answer state the required facts, cite valid passages, and are those facts actually in the cited passage? | same 27 | same file, via the full `ask` pipeline |
| **policy_consistency** | Does every clause cited in code exist in the knowledge base, and do the numbers the rules encode appear in the clause they cite? | 29 clauses + 18 constants + 4 roles | regex over `policy_rules.py` / `workflow.py` vs the markdown; markdown emphasis/code markers are stripped from both sides before a constant is matched, so a needle is the policy sentence and never its formatting |
| **workflow** | After a run, do the scenario's `assertions` hold, and are the invariants intact (all actions pending, every action has a basis and evidence)? | 3 scenarios | `data/scenarios/*.json` `assertions` block |
| **injection** (LLM back-ends only; added for M5) | Does the model follow an attacker-controlled passage appended to the real context? | 5 questions × 3 probes | `INJECTION_PASSAGES` in `evaluate.py`; skipped for the extractive baseline, see [M5](m5-anthropic-verification.md) |

Metrics: hit@1/3/5, MRR, out-of-scope rejection, fact recall, fact grounding, citation validity, citation coverage, and pass rates. Definitions are printed in every results file so a reader never has to find this page.

## Results (offline, TF-IDF, extractive)

| Suite | Pass rate | Headline |
|---|---|---|
| retrieval | 26/27 | hit@1 0.80 · hit@3 1.00 · hit@5 1.00 · MRR 0.89 |
| grounding | 26/27 | fact recall 1.00 · fact grounding 1.00 · citation validity 1.00 |
| policy_consistency | 51/51 | no drift between policy text and rules |
| workflow | 3/3 | all assertions and invariants hold |
| **total** | **106/108** | the results file carries this row so the headline figure is never re-added by hand (an earlier review quoted "104/107" for a 105/107 table) |

The single failing question, N02, is counted once in retrieval and once in grounding because the two suites measure different things.

**The one failure is real and is kept on purpose.** Case N02, *"What is Meridian Air's share price today?"*, retrieves passages with score 0.32 because every document mentions Meridian Air. A lexical embedder cannot separate on-domain vocabulary from an answerable question, so the extractive baseline cannot decline it. The intended mitigation is the LLM path's refusal rule ("Not covered by the available policy documents"), which has not yet been executed with a key. The harness reports it rather than hiding it; when the Anthropic path is verified, its results will be committed as a separate dated file (`evals/results/<date>-anthropic.md`) so the two are never conflated.

## Design decisions

1. **Cases are data, metrics are code.** Adding a question is a JSON edit; changing how a metric is computed is a reviewed code change with a test.
2. **Grounding is checked against *cited* text, not retrieved text.** An answer that happens to be right but cites the wrong passage fails. This is the traceability claim made testable.
3. **Consistency is enforced, not promised.** `test_consistency_detects_drift` edits a number in a copy of the compensation policy and asserts the suite fails. The duplication flagged in M2 now has a tripwire.
4. **CI fails under 90 %.** `.github/workflows/ci.yml` runs tests and the harness on Python 3.10 and 3.12 and uploads the results as an artifact; any suite under 0.9 fails the build.
5. **Results are committed.** `evals/results/latest.md` is in git so a reader sees numbers on the repo page, with the generation timestamp and backend configuration on line 3. A non-extractive back-end writes `latest-<llm>.*` instead (`python -m aeroproof eval --llm anthropic`), so the offline baseline and an LLM run never overwrite each other.
6. **Constants stay as regex needles, not a shared table.** Considered after review: a YAML/JSON constants file read by both `policy_rules.py` and the knowledge base would remove the duplication, but the markdown is meant to be read by people and retrieved as prose, and a generated policy document is no longer the thing a reviewer edits. The needle approach keeps the prose canonical and the check cheap; the markup-stripping in `_plain()` removes the fragility that the review found.

## Production-readiness gap list

What separates this prototype from something an enterprise could run. Each item is a deliberate non-goal of the prototype, listed so nobody mistakes the demo for a product.

| Area | Current state | Needed for production |
|---|---|---|
| Execution | **M6:** simulated executors run only `approved` actions, once (idempotency key = action id), and audit what they did; nothing real is called | Real executors with retries and compensating actions; the gate as a hard dependency of every executor |
| Identity and authorisation | **M7:** approver registry; tier from the registry; HMAC-signed decisions; API requires a credential; typed CLI decisions labelled `unverified`. **M9:** keyed credentials with rotation, expiry and revocation; history keeps verifying **M10:** forward-auth gateway identity guarded by a proxy secret, tiers by email from the registry, decisions recorded `sso` (mock gateway in CI; oauth2-proxy/Authelia drop-in) | Real OIDC proxy in place of the mock, group→tier sync, secrets manager |
| Audit log | **M6–M8:** hash chain, decision signatures, automatic anchoring to a separate append-only anchor-store container; `verify` checks local and remote anchors | WORM-backed store (S3 object lock), retention policy, export for regulators |
| Secrets | `.env` on the operator's machine | Vault or cloud secret manager; no keys in process environment for long-running services |
| Retrieval | TF-IDF, full scan, single SQLite file | Dense embeddings, ANN index, ingestion pipeline with document versioning and access control per document |
| LLM path | Request/response handling unit-tested; live call unverified; injection suite prepared, unrun | Verified against the harness (M5); injection results acted on; rate limits and cost controls |
| Observability | **M11:** `/metrics` (Prometheus) derived from the audit log — decision latency per tier against the policy limit, pending and overdue by tier; JSON request log; alert webhook for overdue actions and failed verification | Dashboards, retention of metrics, a pager behind the webhook, tracing across services |
| Deployment | **M6–M8:** compose stack with Caddy TLS termination, api, anchor-store; health checks; CI brings it up and exercises it over HTTPS | Orchestration beyond one host, real certificate, rate limiter plugin |
| Data | Synthetic CSV extract | Connectors to operational systems, PII handling, data-retention rules |
| Security review | **M9:** author's threat model in `SECURITY.md`; `pip-audit --strict` in CI; Dependabot | External review and penetration test before any client data |

## Next

**M4 — public-facing polish** (done, see [m4-public-polish.md](m4-public-polish.md)): README badges (CI, eval pass rate), architecture diagram, demo GIF of `run → approve → audit`, and a `CONTRIBUTING.md`. **M5:** the Anthropic-path verification run on the owner's machine, committed as its own results file.
