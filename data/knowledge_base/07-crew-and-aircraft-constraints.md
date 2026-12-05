# Crew and Aircraft Constraints

**Document ID:** MX-OP-007
**Version:** 2026-03 (synthetic)
**Owner:** Operations Control Centre (fictional)

## 1. Scope

Summarises the operational constraints the disruption workflow must respect when evaluating response options. These are simplified for the prototype; they are not a flight-operations manual.

## 2. Crew Duty Limits

- A crew's maximum flight duty period is 13 hours from report time.
- A delay that would push the scheduled arrival beyond the duty limit requires a replacement crew; if none is available within 2 hours, the flight is classified CNX with cause CREW.
- Standby crew at a hub can be called with 90 minutes' notice. Outstations have no standby crew.

## 3. Aircraft Availability

- A TECH disruption is first assessed for aircraft swap. A swap is possible when a spare aircraft of the same or larger type is on the ground at the origin with at least 60 minutes' turnaround available.
- A swap to a smaller aircraft (downgauge) creates DNB passengers equal to the seat difference; those passengers are handled under MX-CS-002 and MX-CS-003.

## 4. Curfews

Airports in the synthetic network with a night curfew:

| Airport | Curfew (local) |
|---|---|
| NVR (Novaris Hub) | none |
| LNX (Lennox) | 23:30 – 06:00 |
| SRA (Serrano) | 23:00 – 06:30 |
| KTB (Kotaba) | none |
| MLD (Meridian Island) | 00:00 – 05:30 |

A delayed departure that would arrive during a curfew must be either held until the curfew lifts (Band D, likely overnight) or cancelled.

## 5. Response Option Evaluation

For each disruption, the workflow evaluates the following options in order and records why each was accepted or rejected:

1. Operate with delay (no change).
2. Aircraft swap.
3. Replacement crew.
4. Cancel and rebook passengers.
5. Cancel and refund.

The workflow recommends; the duty manager decides. The recommendation must show the expected delay band, affected passenger count, and estimated care and compensation exposure for each option considered.
