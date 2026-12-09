# Escalation and Approval Matrix

**Document ID:** MX-GV-001
**Version:** 2026-03 (synthetic)
**Owner:** Governance Office (fictional)

## 1. Purpose

Defines the approval tiers referenced by every other policy in this knowledge base and the rule that governs how the AeroOps AI prototype interacts with them. This is the policy the human-approval gate implements.

## 2. Approval Tiers

| Tier | Approver | Typical actions |
|---|---|---|
| Tier 0 | Customer service agent; action is logged | Standard rebooking on MX, vouchers within policy, recording a claim |
| Tier 1 | Duty manager | Refunds, partner-carrier rebooking, hotel accommodation, templated notifications, compensation up to 400 credits |
| Tier 2 | Operations director (or delegate) | Non-partner carrier rebooking, compensation of 600 credits, group compensation, goodwill payments, free-text passenger messages, all UMNR rebooking decisions |
| Tier 3 | Executive on call | Any action affecting more than 500 passengers in a single event, or any action not covered by policy |

## 3. Rule for AI-Generated Recommendations

1. An AI system may **recommend** any action and **must** state the policy clause the recommendation is based on.
2. An AI system may **not execute** any action, at any tier, including Tier 0. Every recommended action is placed in a pending state until a human with the required tier approves or rejects it.
3. The approval record must contain: the action, the recommended-by identity (system), the policy basis, the approver identity, the decision, the time, and any comment.
4. A rejected recommendation is retained in the record. It is not deleted.
5. If the AI system cannot ground a recommendation in a policy clause, it must say so and the action is escalated to Tier 1 for a human to decide without a recommendation.

## 4. Escalation Triggers

The disruption is escalated one tier above the normal requirement when any of the following apply:

- More than 150 passengers affected by a single flight.
- Any UMNR or MEDA passenger on the affected flight.
- Media or regulator enquiry received.
- The same flight number has been disrupted on 3 or more of the preceding 7 days.

## 5. Time Limits for Decisions

| Tier | Decision expected within |
|---|---|
| Tier 0 | immediate |
| Tier 1 | 30 minutes |
| Tier 2 | 60 minutes |
| Tier 3 | 2 hours |

If a pending approval exceeds its time limit, it is flagged as overdue. It is not auto-approved.

## 6. Audit

All approval records are append-only. The prototype writes them to an audit log in JSON Lines format; each line is one event.
