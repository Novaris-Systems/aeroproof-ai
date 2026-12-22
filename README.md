# AeroProof AI

[![CI](https://github.com/Novaris-Systems/aeroproof-ai/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Novaris-Systems/aeroproof-ai/actions/workflows/ci.yml)
[![Evaluation](https://img.shields.io/endpoint?url=https%3A%2F%2Fraw.githubusercontent.com%2FNovaris-Systems%2Faeroproof-ai%2Fmain%2Fevals%2Fresults%2Fbadge-eval.json)](evals/results/latest.md)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.12-blue)](.github/workflows/ci.yml)
[![Offline by default](https://img.shields.io/badge/API%20keys-none%20required-informational)](#quick-start)

Enterprise Agent Intelligence, Evaluation & Reliability Platform

An independent initiative by Novaris Systems

> **Status: public prototype, not a client delivery.** Built in milestones; each milestone is a reviewed pull request. All data is synthetic (fictional carrier "Meridian Air", code MX). Nothing here is a production system or a certified airline process.

| Component | Milestone | State |
|---|---|---|
| Retrieval-augmented generation over a controlled document store | M1 | **Done** — runs offline ([architecture](docs/architecture/m1-rag.md)) |
| Workflow orchestration (multi-step disruption handling) | M2 | **Done** — 8-step run over scenario files ([architecture](docs/architecture/m2-workflow-approval.md)) |
| Human-approval gate before any action is executed | M2 | **Done** — pending → approved/rejected by a human with the required tier; append-only JSONL audit log per [MX-GV-001](data/knowledge_base/08-escalation-and-approval-matrix.md). Nothing is ever executed. |
| Evaluation framework (retrieval relevance, grounding, traceability) | M3 | **Done** — 4 suites, 108 cases, 106 pass, runs in CI; [latest results](evals/results/latest.md) · [architecture](docs/architecture/m3-evaluation.md) |
| Public-facing polish (badges, architecture diagram, scripted demo, contributing guide) | M4 | **Done** — [diagram](#architecture) · [demo](#demo-run--approve--audit) · [CONTRIBUTING.md](CONTRIBUTING.md) · [note](docs/architecture/m4-public-polish.md) |
| Anthropic-path verification (results committed as a separate dated file) | M5 | **Prepared, not run** — request/response handling unit-tested against a fake client; prompt-injection suite ready; `python -m aeroproof eval --llm anthropic` writes `latest-anthropic.*`. The live run needs an `ANTHROPIC_API_KEY` on the owner's machine; [procedure](docs/architecture/m5-anthropic-verification.md) |
| Governed execution layer (simulated executors behind the gate, hash-chained audit log, HTTP API, container) | M6 | **Done** — `execute` runs only approved actions, once; `verify` detects edits/deletions/reordering; `serve` exposes the same gate over HTTP; Docker image built and smoke-tested in CI ([architecture](docs/architecture/m6-execution-layer.md)) |
| Identity and operations (approver registry with HMAC-signed decisions, overdue sweep, chain anchoring, approver web page) | M7 | **Done** — tier comes from a registry, never typed on the API; `verify` checks chain + anchors + signatures; `GET /` is the approver page ([architecture](docs/architecture/m7-identity-and-operations.md)) |
| Deployable stack (TLS via Caddy, separate append-only anchor store, automatic anchoring, compose smoke test in CI) | M8 | **Done** — `docker compose up` → https://localhost/; the api cannot write the anchor store's file, so a rewritten audit log is caught by `verify` ([architecture](docs/architecture/m8-deployable-stack.md)) |
| Credential lifecycle and security statement (keyed approver credentials with rotation / expiry / revocation, `pip-audit` in CI, Dependabot, `SECURITY.md`) | M9 | **Done** — a leaked key can be retired without invalidating the decisions it signed; `verify` fails any decision timestamped outside its key's validity window ([architecture](docs/architecture/m9-credential-lifecycle.md) · [SECURITY.md](SECURITY.md)) |
| Gateway identity — the SSO shape (forward-auth headers guarded by a proxy secret, tiers from the registry, decisions recorded as `sso` and signed; mock gateway for dev/CI, drop-in for oauth2-proxy/Authelia) | M10 | **Done** — `CADDYFILE=Caddyfile.sso docker compose --profile sso up`; CI proves a client cannot forge identity ([architecture](docs/architecture/m10-gateway-identity.md)) |
| Observability (Prometheus metrics derived from the audit log, JSON request log, alert webhook for overdue actions and failed verification) | M11 | **Done** — `GET /metrics` · `python -m aeroproof metrics` · `AEROPROOF_ALERT_WEBHOOK` ([architecture](docs/architecture/m11-observability.md)) |

## Architecture

```mermaid
flowchart TB
    classDef data fill:#f3f6fa,stroke:#8a97a8,color:#1f2933
    classDef m1 fill:#e7f1fb,stroke:#2f6fb3,color:#10243d
    classDef m2 fill:#e9f7ee,stroke:#2e8b57,color:#0f3320
    classDef m3 fill:#fdf3e2,stroke:#c77d12,color:#3d2600
    classDef human fill:#fff,stroke:#333,stroke-width:2px,color:#000

    subgraph KB["Synthetic data — fictional carrier Meridian Air (MX)"]
        direction LR
        POL["knowledge_base/*.md<br/>9 policy documents"]:::data
        OPS["flights.csv · passengers.csv<br/>scenarios/*.json"]:::data
    end

    subgraph M1["M1 — RAG over a controlled document store"]
        direction TB
        ING["ingest · chunk by heading<br/>+ glossary expansion"]:::m1
        IDX[("SQLite index<br/>TF-IDF (Voyage optional)<br/>stable chunk ids")]:::m1
        RET["retrieve · cosine top-k"]:::m1
        ANS["answer · extractive (Claude optional)<br/>cites [S&lt;n&gt;] or says 'Not covered'"]:::m1
        ING --> IDX --> RET --> ANS
    end

    subgraph M2["M2 — Disruption workflow + human-approval gate"]
        direction TB
        WF["run_scenario · 8 steps<br/>policy_rules give tier + clause per action"]:::m2
        GATE["ApprovalGate<br/>pending → approved / rejected by a human<br/>refuses under-tier, blank identity, second decision"]:::m2
        LOG[("audit.jsonl · append-only<br/>state replayed from the log<br/>nothing is ever executed")]:::m2
        WF -- "actions proposed as pending" --> GATE --> LOG
    end

    subgraph M3["M3 — Evaluation harness · CI on every push · fail-under 0.9"]
        direction LR
        EV["retrieval · grounding<br/>policy consistency · workflow"]:::m3
        RES["evals/results/latest.md<br/>committed, dated"]:::m3
        EV --> RES
    end

    HUM(["Human approver<br/>CLI approve / reject<br/>with identity + tier"]):::human

    POL --> ING
    OPS --> WF
    RET -- "evidence chunk ids" --> WF
    HUM --> GATE
    M1 -. "27 questions" .-> EV
    M2 -. "3 scenarios · clauses vs policy text" .-> EV
```

Source: [`docs/architecture/overview.mmd`](docs/architecture/overview.mmd) · rendered [SVG](docs/architecture/aeroproof-architecture.svg) · one design note per milestone in [`docs/architecture/`](docs/architecture/).

## Demo: run → approve → audit

![Scripted demo: a disruption scenario runs, a human approves one action and rejects another, an under-tier approval is refused, and the audit log is printed](docs/demo/aeroproof-demo.gif)

The recording is generated from real command output by `python scripts/render_demo.py` (which runs [`scripts/demo.sh`](scripts/demo.sh) against a throw-away audit log). Full text: [`docs/demo/transcript.md`](docs/demo/transcript.md).

Latest offline evaluation (TF-IDF embeddings, extractive baseline, no API keys — see `evals/results/latest.md` for the generation timestamp and the one known failure):

| Suite | Pass rate | Key metrics |
|---|---|---|
| retrieval | 26/27 | hit@1 0.80 · hit@3 1.00 · hit@5 1.00 · MRR 0.89 |
| grounding | 26/27 | fact recall 1.00 · fact grounding 1.00 · citation validity 1.00 |
| policy consistency | 51/51 | 29 clauses + 18 constants cross-checked between code and policy text |
| workflow | 3/3 | all scenario assertions and invariants hold |
| injection | skipped | applies to LLM back-ends only; the extractive baseline echoes passages by design |
| **total** | **106/108** | the one failing question is counted once per suite it fails in |

The known failure (an out-of-scope question that mentions the airline's name is not rejected by the lexical baseline) is documented in the M3 note and left in the results deliberately. What still separates this prototype from production is listed in [the production-readiness gap list](docs/architecture/m3-evaluation.md#production-readiness-gap-list).

## Execution layer and API (M6)

```bash
python -m aeroproof execute <RUN-id>-A02 --operator "ops-desk"   # refused unless the action is approved
python -m aeroproof verify                                        # audit hash chain intact?
python -m aeroproof serve --port 8080                             # HTTP API (pip install starlette uvicorn)
docker build -t aeroproof-ai . && docker run -p 8080:8080 aeroproof-ai
```

Executors are simulated: they write to `.aeroproof/simulated_systems.jsonl`, never to a real system. The gate is a hard dependency of execution — see [the M6 note](docs/architecture/m6-execution-layer.md).

## Identity and operations (M7)

```bash
python -m aeroproof approvers init                    # writes .aeroproof/approvers.json with fresh secrets (git-ignored)
AEROPROOF_APPROVER_SECRET=... python -m aeroproof approve <id> --as duty --comment "agreed"   # signed; tier from registry
python -m aeroproof approvers rotate duty --grace-hours 24   # M9: new key, old one expires after the grace window
python -m aeroproof approvers revoke duty --key k1           # M9: immediate; decisions it signed before stay valid
python -m aeroproof approvers list                           # keys and their status per approver
python -m aeroproof overdue                           # flag actions past their tier's time limit (MX-GV-001 §5)
python -m aeroproof anchor                            # record the chain head outside the log
python -m aeroproof verify                            # chain + anchors + signatures
python -m aeroproof serve                             # then open http://127.0.0.1:8080/  (approver page)
python -m aeroproof metrics                           # M11: Prometheus text from the audit log (--json for JSON); also GET /metrics
```

## Full stack (M8)

```bash
docker compose up --build            # caddy (TLS) + api + anchor-store, three volumes
curl -k https://localhost/health     # remote_anchors.ok must be true
docker compose exec api cat /app/.aeroproof/approvers.json   # generated secrets — replace before sharing
AEROPROOF_ANCHOR_URL=http://127.0.0.1:8090 python -m aeroproof anchor    # outside compose: point at any anchor store

# Gateway identity (M10): sign in at the gateway; the API never sees a password or a typed tier
CADDYFILE=Caddyfile.sso docker compose --profile sso up --build
docker compose --profile sso logs auth-gateway | grep example.test    # mock passwords, printed once (dev/CI only)
curl -k https://localhost/whoami -u ruba@example.test:<password>
```

Over HTTP a decision needs `Authorization: Bearer <approver_id>:<secret>`; a typed tier is ignored. Decisions made with `--approver/--tier` instead of `--as` are still accepted on the CLI and recorded as `identity: unverified`. See [SECURITY.md](SECURITY.md) for the consolidated threat model and what is still not addressed.

## Quick start

Requires Python 3.10+. No API keys needed for the default configuration.

```bash
git clone https://github.com/Novaris-Systems/aeroproof-ai.git
cd aeroproof-ai
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

python -m aeroproof ingest                               # index data/knowledge_base → .aeroproof/index.sqlite
python -m aeroproof status
python -m aeroproof search "is compensation payable for a weather delay"
python -m aeroproof ask "Which approval tier is needed to rebook an unaccompanied minor?" --trace-dir traces/
python -m pytest -q
```

Run a disruption through the workflow and act as the human approver:

```bash
python -m aeroproof scenarios
python -m aeroproof run data/scenarios/scn-001-mx205-tech-cancellation.json
python -m aeroproof pending
python -m aeroproof approve RUN-...-A04 --approver "Your Name" --tier 2 --comment "agreed"
python -m aeroproof reject  RUN-...-A07 --approver "Your Name" --tier 2 --comment "hold until cause wording confirmed"
python -m aeroproof audit --run RUN-...
```

The gate refuses an approver whose declared tier is below the action's required tier, refuses a second decision on the same action, and records every proposal and decision as a line in `.aeroproof/audit.jsonl`. No action is executed by the system at any tier.

Run the evaluation harness (offline; writes `evals/results/latest.md`, `latest.json` and the README badge):

```bash
python -m aeroproof eval
python -m aeroproof eval --fail-under 0.9    # non-zero exit if any suite is below 90 %, as CI runs it
```

Or watch the whole loop in one go, against a throw-away audit log:

```bash
bash scripts/demo.sh                           # ingest → run → approve/reject → refused approval → audit
python scripts/render_demo.py                  # regenerate docs/demo/ (transcript + GIF) from real output
```

To answer with Claude instead of returning passages verbatim: `pip install anthropic`, copy `.env.example` to `.env`, set `AEROPROOF_LLM=anthropic` and your `ANTHROPIC_API_KEY`. The system prompt restricts answers to retrieved passages and requires `[S<n>]` citations; the trace records which passages were cited and which were retrieved but unused. To evaluate that path without touching the offline baseline: `python -m aeroproof eval --llm anthropic` (writes `evals/results/latest-anthropic.*`, including the prompt-injection suite — see the [M5 procedure](docs/architecture/m5-anthropic-verification.md)).

---

1. Overview

AeroProof AI is an enterprise-focused initiative exploring how AI agents can support structured business workflows through controlled information retrieval, policy-grounded reasoning, human oversight, and measurable evaluation.

The platform is intended to demonstrate how enterprise AI workflows can be designed and assessed for reliability, traceability, and responsible human-supervised operation.

2. Demonstration Use Case: AeroOps AI

AeroOps AI is the proposed aviation demonstration environment for AeroProof AI.

It will use a simulated airline flight-disruption management scenario to explore how an AI-assisted workflow can:

1. Receive a simulated flight-disruption event.
2. Retrieve relevant synthetic flight information.
3. Identify affected synthetic passenger records.
4. Retrieve applicable policies from a controlled knowledge base.
5. Evaluate possible response options.
6. Present recommendations for human review.
7. Record human decisions and workflow activity.
8. Evaluate the workflow against defined quality and reliability criteria.

3. Project Objectives

- Explore enterprise agent workflow design.
- Demonstrate controlled retrieval from structured and policy-based information sources.
- Evaluate response quality, consistency, and traceability.
- Establish human approval as a mandatory control for consequential actions.
- Develop repeatable testing and evaluation methods.
- Document architectural decisions, limitations, and development evidence.

4. Responsible AI and Operational Boundaries

This project is an independent research and development initiative by Novaris Systems.

- All demonstration records and scenarios will be synthetic.
- Integrations will be simulated unless separately authorised.
- The system will provide decision support, not autonomous operational authority.
- Human review and approval will remain mandatory.
- No live passenger bookings, rebookings, or operational changes will be performed.
- No safety-critical decisions or production-readiness claims are made.

Organisation disclaimer: This initiative is not commissioned, endorsed, approved, sponsored by, or contractually associated with any airline. The aviation scenario is illustrative and does not imply access to any airline's systems, personnel, operational information, or passenger data.

5. Development Approach

Development will proceed through documented stages:

1. Business requirements and use-case definition.
2. Technical architecture and design.
3. Synthetic data and controlled knowledge-base preparation.
4. Prototype workflow development.
5. Testing and evaluation.
6. Demonstration and documentation.
7. Technical review and refinement.

Technology choices and implementation details are documented in `docs/architecture/` as each milestone is approved.

Current stack (M1): Python 3.10+, SQLite index, scikit-learn TF-IDF embeddings by default (Voyage AI optional), Anthropic Claude optional for generation. Chosen so the prototype runs on a laptop with no credentials.

6. Repository Layout

```
aeroproof/                 application package
  chunking, glossary, embeddings, store, ingest, retrieve, llm, rag   (M1: RAG)
  data, policy_rules, workflow, approvals, audit                      (M2: workflow + gate)
  evaluate                                                            (M3: evaluation harness)
  executors, service                                                  (M6: gated execution, HTTP API)
  identity, ops, static/approver.html                                 (M7: registry, signed decisions, overdue, anchors, UI; M9: key lifecycle)
  observability                                                       (M11: metrics, request log, alert webhook)
  anchor_server                                                       (M8: append-only anchor store)
  auth_gateway                                                        (M10: mock forward-auth gateway)
deploy/Caddyfile, Caddyfile.sso, docker-compose.yml                   (M8/M10: TLS stack; sso profile)
  cli
evals/retrieval_cases.json  evaluation questions with expected clauses and required facts
evals/results/             committed results (latest.md / latest.json / badge-eval.json + dated copies)
.github/workflows/ci.yml   tests + evaluation on every push, Python 3.10 and 3.12
scripts/demo.sh            scripted run → approve/reject → audit session (throw-away audit log)
scripts/render_demo.py     regenerates docs/demo/ from the demo's real output
data/knowledge_base/       synthetic Meridian Air policies (the controlled document store)
data/synthetic/            flights.csv, passengers.csv
data/scenarios/            disruption events with expected behaviour (M2 inputs, M3 eval cases)
data/glossary.json         domain-code aliases used for retrieval expansion
docs/business-requirements/  BR baseline
docs/architecture/         one design note per milestone + overview.mmd / aeroproof-architecture.svg
docs/demo/                 transcript.md and aeroproof-demo.gif (generated)
tests/                     pytest suite (offline)
CONTRIBUTING.md            ground rules, workflow, how to add cases / scenarios / rules
SECURITY.md                threat model (what the gate defends against, what it does not), reporting
```

The repository is the controlled development workspace for AeroProof AI and will also hold evaluation artefacts, demonstration materials and development decisions as later milestones land.

7. Project Ownership

Novaris Systems
Independent initiative owner

Project Owner: Ruba Anwar
Designation: Founder & Brand Director, Novaris Systems

---

Connect. Structure. Transform. Scale.
