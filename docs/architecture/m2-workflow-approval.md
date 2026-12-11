# M2 — Workflow Orchestration and the Human-Approval Gate

**Status:** implemented, tested offline. Builds on M1 retrieval.

## What M2 claims, precisely

- The disruption workflow in README §2 runs end to end on a scenario file and produces recommendations.
- Every recommendation that would be a consequential action (rebook, compensate, issue care, notify) is written to an append-only audit log in a **pending** state with: the action, the policy clauses it rests on, the retrieved evidence chunks, the required approval tier, and who recommended it (the system).
- Only a human can move an action to **approved** or **rejected**, from the CLI, by stating identity and tier. The gate refuses under-tier approvals, blank identities and second decisions.
- **Nothing is executed.** An approved action is a record that a human said yes. There are no integrations to rebook, pay or message anyone, and none are planned for this prototype (README §4).

## Flow

```
scenario.json ──► run_scenario()
   1 run_started
   2 flight_retrieved              flights.csv
   3 passengers_identified         passengers.csv  (SSR flags, groups, onward connections)
   4 policies_retrieved            M1 retriever → evidence chunk ids per topic
     disruption_classified         MX-OP-001  (band, cause, within control?)
     compensation_not_applicable | compensation_individual_skipped   (logged reasons, no action)
     escalation_assessed           MX-GV-001 §4 (>150 pax, UMNR, MEDA)
   5 options_evaluated             MX-OP-007 §5 (operate / swap / crew / cancel+rebook / cancel+refund)
   6 action_proposed × n  ───────► approval gate (status: pending)
   8 run_completed
                                    │
   7 human:  python -m aeroproof approve|reject <id> --approver <name> --tier <n>
                                    ▼
                           action_approved | action_rejected   (append-only, replayable)
```

## Where the policy lives

| Layer | File | Role |
|---|---|---|
| Source of truth | `data/knowledge_base/*.md` | What a human reads and what retrieval cites |
| Executable encoding | `aeroproof/policy_rules.py` | Thresholds and tiers, each returned with its clause (`MX-CS-003 §3`) |
| Orchestration | `aeroproof/workflow.py` | Which rules apply to which event, in what order |
| Gate | `aeroproof/approvals.py` | Pending → approved/rejected, tier checks, replay from log |
| Evidence | `aeroproof/audit.py` | JSON Lines, append-only, one event per line |

The rules file and the markdown must agree. That is a known duplication, chosen on purpose: the markdown is for humans and retrieval; the rules are deterministic so the prototype's behaviour is testable and does not depend on an LLM reading a table correctly. M3 will cross-check the two (every clause cited in code must exist in the knowledge base, and retrieval for each rule's topic must return the chunk that clause lives in).

## Design decisions

1. **State is derived by replaying the log.** There is no separate approvals table. `ApprovalGate.all_actions()` replays `audit.jsonl`; the log is the system of record (MX-GV-001 §6, BR-08).
2. **Escalation is applied as written.** MX-GV-001 §4 says "escalated one tier above the normal requirement" when any trigger fires. With 212 booked passengers and a UMNR on board, Scenario 1 escalates everything, including Tier 0 rebooking to Tier 1 and UMNR rebooking to Tier 3. That is arguably heavier than a real airline would want; it is what the synthetic policy says, and changing it means changing the policy document, which is a reviewable edit.
3. **No evidence → Tier 1.** If retrieval returns nothing for an action's topic, the action is still proposed but raised to at least Tier 1 and marked, per MX-GV-001 §3.5.
4. **Notifications are drafts.** The system drafts from a template that omits cause and compensation amount (MX-CS-005 §4); a human sends it or doesn't.
5. **Arrival delay ≈ departure delay** for compensation on delays. Stated in the action details. Real flight-time modelling is out of scope.

## Scenario results (offline run)

| Scenario | Classification | Actions | Highest tier | Notable |
|---|---|---|---|---|
| SCN-001 MX205 CNX/TECH | Band D, overnight, within control | 7 | 3 | 400 cr × 10 individual pax; group G0R1P2 (12 pax) in one Tier 3 action; UMNR Tier 3; hotel |
| SCN-002 MX310 DLY/WX | Band C (270 min), outside control | 3 | 2 | No compensation (logged); care 30 cr still owed |
| SCN-003 MX412 DNB/OPS unconfirmed | DNB, cause under investigation | 4 | 2 | UMNR + INFT protected from DNB; claim held open at 250 cr |

## Known limitations

- Passenger CSV is a 24-row extract; counts use `booked` from `flights.csv` for escalation and the extract for per-passenger actions, and the run says so.
- Overdue flagging (`MX-GV-001 §5`) compares a clock with the proposal time. The clock is injectable (`PendingAction.overdue(at=...)`) and the tier windows are pinned in `test_overdue_uses_the_tier_decision_window_with_injected_clock`. A replay bug that left `proposed_at` empty after a restart (so nothing could ever be overdue from the CLI) was found by that test and fixed in Dec 2026 (see M5 note). The CLI still reads the wall clock; there is no scheduler that checks for overdue actions unattended.
- Group compensation (MX-CS-003 §7) is one action per group PNR. Affected passengers are partitioned into individual and group members **once, before the eligibility decision**, so the two kinds of action never overlap and the split does not depend on the outcome (double count found and fixed in review, 10 Dec 2026; partition moved up front 11 Dec 2026). The individual action lists `passenger_ids` and `group_members_excluded`. If every affected passenger is a group member, no individual action is proposed and the log records `compensation_individual_skipped` with the group PNRs, so a replay of the log explains the absence on its own (MX-GV-001 §6).
- The LLM is not used in M2. It can draft better notifications later; the rules deliberately do not depend on it.

## Next

**M3 — evaluation harness.** Retrieval hit-rate per rule clause, grounding of answers, citation coverage, and a policy-vs-rules consistency check; results table committed under `evals/`.
