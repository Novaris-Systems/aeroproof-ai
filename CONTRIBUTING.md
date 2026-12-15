# Contributing to AeroProof AI

AeroProof AI is a **public prototype, not a client delivery**, built in reviewed milestones by Novaris Systems. Contributions are welcome within that frame: everything stays synthetic, offline by default, and human-approved.

## Ground rules

- **Synthetic only.** No real airline data, passenger records, policies, or operational information. The carrier is fictional ("Meridian Air", code MX). A PR that adds real-world records is closed.
- **No keys in the repo.** `.env` is git-ignored; `.env.example` lists the variables. Never commit an API key, even to a branch.
- **Nothing is executed.** The approval gate records human decisions; it never calls a booking, payment or messaging system. Do not add integrations that act on the world. Executors are a deliberate non-goal (see the [production-readiness gap list](docs/architecture/m3-evaluation.md#production-readiness-gap-list)).
- **Policy text is canonical.** Thresholds and tiers live in `data/knowledge_base/*.md` and are mirrored in `aeroproof/policy_rules.py`. Change the document first; the policy-consistency suite fails if code and text disagree.

## Set up

```bash
git clone https://github.com/Novaris-Systems/aeroproof-ai.git
cd aeroproof-ai
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m aeroproof ingest
python -m pytest -q
python -m aeroproof eval --fail-under 0.9
```

Python 3.10+. The default configuration needs no credentials.

## Workflow

1. Branch from `main` (`m<N>-<topic>` for a milestone, `fix-<topic>` otherwise).
2. Keep the change small enough to review in one sitting.
3. Run `python -m pytest -q` and `python -m aeroproof eval --fail-under 0.9` locally. CI runs both on Python 3.10 and 3.12 on every push and fails any suite under 90 %.
4. If the change affects behaviour the harness measures, run `python -m aeroproof eval` and commit the regenerated `evals/results/` (`latest.md`, `latest.json`, `badge-eval.json`, dated copy). Results are generated, never typed.
5. If the change affects what the demo shows, run `python scripts/render_demo.py` and commit the regenerated `docs/demo/`.
6. Open a pull request against `main`. Describe what the change claims, how it was verified, and what it deliberately does not do. Each milestone has an architecture note in `docs/architecture/`; update or add one.

## Adding things

| To add… | Edit | Then |
|---|---|---|
| A retrieval / grounding question | `evals/retrieval_cases.json` (`id`, `question`, `expected_chunks`, `must_contain`; `out_of_scope: true` for questions the corpus must decline) | `python -m aeroproof eval`; commit results |
| A disruption scenario | `data/scenarios/scn-<nnn>-<slug>.json` with an `assertions` block | add a test in `tests/test_workflow_and_approvals.py`; eval picks it up automatically |
| A policy rule | the clause in `data/knowledge_base/` first, then `aeroproof/policy_rules.py` returning the clause id (`MX-CS-003 §7`); add the constant to `CONSTANT_CHECKS` in `aeroproof/evaluate.py` | tests + eval |
| A policy document | `data/knowledge_base/<nn>-<slug>.md` with a `**Document ID:** MX-XX-NNN` line and `## <n>. ` section headings | `python -m aeroproof ingest`; eval |
| A glossary alias | `data/glossary.json` | re-ingest |

## Reporting problems

Open an issue with the command you ran, the output, and the commit. If the harness shows a regression, paste the failing rows from `evals/results/latest.md`.

## Licence

No licence file has been added yet. Until the owner adds one, default copyright applies (all rights reserved); open an issue to ask about reuse.
