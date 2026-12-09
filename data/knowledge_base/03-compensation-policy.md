# Compensation Policy

**Document ID:** MX-CS-003
**Version:** 2026-03 (synthetic)
**Owner:** Customer Services (fictional)

## 1. Scope

Defines when Meridian Air pays fixed-sum compensation for a disruption, how much, and who may approve it. Compensation is distinct from the refund and rebooking options in MX-CS-002 and from the care entitlements in MX-CS-004; a passenger may be entitled to more than one.

## 2. Compensation Amounts

Fixed-sum compensation is based on the great-circle distance of the affected flight:

| Band | Flight distance | Compensation per passenger |
|---|---|---|
| Short | up to 1,500 km | 250 credits |
| Medium | 1,501 km to 3,500 km | 400 credits |
| Long | over 3,500 km | 600 credits |

"Credits" are the fictional unit used throughout this knowledge base. Compensation is paid in the passenger's choice of travel credit or bank transfer; a travel-credit payment attracts a 20% uplift (for example, 250 credits becomes 300 travel credits).

## 3. Eligibility Conditions

Compensation is payable when **all** of the following hold:

1. The disruption type is CNX, DNB, or a DLY whose arrival delay at final destination is 3 hours or more.
2. The primary cause category (MX-OP-001 section 4) is one within carrier control: TECH, CREW, or OPS.
3. For cancellations, the passenger was notified fewer than 14 days before the scheduled departure.
4. The passenger held a confirmed reservation and presented for check-in on time, or the flight was cancelled before check-in opened.

Compensation is **not** payable when the primary cause is WX, ATC, SEC, STRK, or MED. Where cause is "under investigation", the claim is held open, not rejected.

## 4. Reductions

Compensation is reduced by 50% when the passenger is offered rerouting that arrives at the final destination:

- within 2 hours of the original arrival time for Short-band flights,
- within 3 hours for Medium-band flights,
- within 4 hours for Long-band flights.

## 5. Claim Window

Claims may be submitted up to 2 years after the scheduled date of the affected flight. Payment is made within 30 days of claim approval.

## 6. Involuntary Downgrade Refund

Separately from fixed-sum compensation, an involuntarily downgraded passenger receives a refund of:

- 30% of the segment fare for Short-band flights,
- 50% for Medium-band flights,
- 75% for Long-band flights.

## 7. Approval Requirements

| Action | Approval tier (MX-GV-001) |
|---|---|
| Record a compensation claim as "held open" | Tier 0 |
| Approve compensation up to 400 credits per passenger | Tier 1 |
| Approve compensation of 600 credits per passenger | Tier 2 |
| Approve any goodwill payment outside this policy | Tier 2 |
| Approve compensation for a group booking (10+ passengers) in one action | Tier 2 |

The AeroOps AI prototype never approves or pays compensation. It calculates provisional eligibility and amount from the policy above and presents the result for human decision.
