# AeroProof AI

Enterprise Agent Intelligence, Evaluation & Reliability Platform

An independent initiative by Novaris Systems

> **Status: public prototype, not a client delivery.** Built in milestones; each milestone is a reviewed pull request. All data is synthetic (fictional carrier "Meridian Air", code MX). Nothing here is a production system or a certified airline process.

| Component | Milestone | State |
|---|---|---|
| Retrieval-augmented generation over a controlled document store | M1 | **Done** — runs offline ([architecture](docs/architecture/m1-rag.md)) |
| Workflow orchestration (multi-step disruption handling) | M2 | **Done** — 8-step run over scenario files ([architecture](docs/architecture/m2-workflow-approval.md)) |
| Human-approval gate before any action is executed | M2 | **Done** — pending → approved/rejected by a human with the required tier; append-only JSONL audit log per [MX-GV-001](data/knowledge_base/08-escalation-and-approval-matrix.md). Nothing is ever executed. |
| Evaluation framework (retrieval relevance, grounding, traceability) | M3 | **Done** — 4 suites, 108 cases, 106 pass, runs in CI; [latest results](evals/results/latest.md) · [architecture](docs/architecture/m3-evaluation.md) |

Latest offline evaluation (TF-IDF embeddings, extractive baseline, no API keys — see `evals/results/latest.md` for the generation timestamp and the one known failure):

| Suite | Pass rate | Key metrics |
|---|---|---|
| retrieval | 26/27 | hit@1 0.80 · hit@3 1.00 · hit@5 1.00 · MRR 0.89 |
| grounding | 26/27 | fact recall 1.00 · fact grounding 1.00 · citation validity 1.00 |
| policy consistency | 51/51 | 29 clauses + 18 constants cross-checked between code and policy text |
| workflow | 3/3 | all scenario assertions and invariants hold |
| **total** | **106/108** | the one failing question is counted once per suite it fails in |

The known failure (an out-of-scope question that mentions the airline's name is not rejected by the lexical baseline) is documented in the M3 note and left in the results deliberately. What still separates this prototype from production is listed in [the production-readiness gap list](docs/architecture/m3-evaluation.md#production-readiness-gap-list).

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

Run the evaluation harness (offline; writes `evals/results/latest.md`):

```bash
python -m aeroproof eval
python -m aeroproof eval --fail-under 0.9    # non-zero exit if any suite is below 90 %, as CI runs it
```

To answer with Claude instead of returning passages verbatim: `pip install anthropic`, copy `.env.example` to `.env`, set `AEROPROOF_LLM=anthropic` and your `ANTHROPIC_API_KEY`. The system prompt restricts answers to retrieved passages and requires `[S<n>]` citations; the trace records which passages were cited and which were retrieved but unused.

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
  cli
evals/retrieval_cases.json  evaluation questions with expected clauses and required facts
evals/results/             committed results (latest.md / latest.json + dated copies)
.github/workflows/ci.yml   tests + evaluation on every push, Python 3.10 and 3.12
data/knowledge_base/       synthetic Meridian Air policies (the controlled document store)
data/synthetic/            flights.csv, passengers.csv
data/scenarios/            disruption events with expected behaviour (M2 inputs, M3 eval cases)
data/glossary.json         domain-code aliases used for retrieval expansion
docs/business-requirements/  BR baseline
docs/architecture/         one design note per milestone
tests/                     pytest suite (offline)
```

The repository is the controlled development workspace for AeroProof AI and will also hold evaluation artefacts, demonstration materials and development decisions as later milestones land.

7. Project Ownership

Novaris Systems
Independent initiative owner

Project Owner: Ruba Anwar
Designation: Founder & Brand Director, Novaris Systems

---

Connect. Structure. Transform. Scale.
