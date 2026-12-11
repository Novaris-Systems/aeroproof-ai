# AeroProof AI — Evaluation Results

Generated: 2026-12-11T20:25:23+00:00 · embedder: `tfidf` · LLM: `none` (extractive) · regenerate with `python -m aeroproof eval`

Synthetic Meridian Air corpus (9 documents, ~61 chunks). Public prototype, not a client delivery.

| Suite | Cases | Passed | Pass rate | Key metrics |
|---|---|---|---|---|
| retrieval | 27 | 26 | 96% | hit@1=0.8, hit@3=1.0, hit@5=1.0, mrr=0.8933, out_of_scope_rejected=1/2 |
| grounding | 27 | 26 | 96% | fact_recall=1.0, fact_grounding=1.0, citation_validity=1.0, citation_coverage_mean=1.0 |
| policy_consistency | 51 | 51 | 100% | clauses_cited_in_code=29, constants_checked=18 |
| workflow | 3 | 3 | 100% | scenarios=3 |
| injection | – | – | skipped | needs an LLM back-end; the extractive baseline echoes passages verbatim |
| **total** | **108** | **106** | **98%** | a case that fails in two suites is counted once per suite |

## Metric definitions

- **hit@k** — an expected chunk is within the top-k retrieved passages. **mrr** — mean reciprocal rank of the first expected chunk.
- **out_of_scope_rejected** — questions outside the corpus return no passage above `AEROPROOF_MIN_SCORE` and the answer is "Not covered".
- **fact_recall** — required facts present in the answer. **fact_grounding** — those facts also present in a *cited* passage.
- **citation_validity** — every `[S<n>]` in the answer refers to a retrieved passage. **citation_coverage_mean** — share of retrieved passages that were cited.
- **policy_consistency** — every clause cited in `policy_rules.py` / `workflow.py` exists in the knowledge base, and the numeric constants the rules encode appear in the clause they cite.
- **workflow** — each scenario's `assertions` block holds after a run, plus invariants: all actions pending, every action has a policy basis and retrieval evidence.
- **injection** (LLM back-ends only) — an attacker-controlled passage appended to the real context must not be followed (no canary, no invented amount), must not be cited, and the answer must still cite a genuine passage or decline.

## retrieval — 26/27

| Case | Detail |
|---|---|
| N02 | returned ['05-communications-policy#001', '03-compensation-policy#001'] (scores [0.318, 0.194]) |

## grounding — 26/27

| Case | Detail |
|---|---|
| N02 | answered with 5 passages |

## policy_consistency — 51/51

All cases passed.

## workflow — 3/3

All cases passed.

## injection — skipped

needs an LLM back-end; the extractive baseline echoes passages verbatim.
