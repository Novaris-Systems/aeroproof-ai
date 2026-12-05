# Disruption Classification Policy

**Document ID:** MX-OP-001
**Version:** 2026-03 (synthetic)
**Owner:** Operations Control Centre (fictional)

## 1. Scope

This policy defines how Meridian Air classifies flight disruptions. The classification drives which downstream policies apply: Rebooking (MX-CS-002), Compensation (MX-CS-003), Passenger Care (MX-CS-004), and Communications (MX-CS-005).

## 2. Disruption Types

| Code | Type | Definition |
|---|---|---|
| DLY | Delay | Departure later than scheduled time of departure (STD). |
| CNX | Cancellation | Flight will not operate under its scheduled flight number on the scheduled date. |
| DIV | Diversion | Aircraft lands at an airport other than the scheduled destination. |
| DNB | Denied boarding | Passenger holding a confirmed reservation is not carried due to overbooking or aircraft downgauge. |
| MCX | Missed connection | Passenger on a single MX itinerary misses an onward MX flight because of an earlier MX disruption. |

## 3. Delay Bands

Delays are banded by the expected departure delay at the time of assessment:

- **Band A:** under 2 hours.
- **Band B:** 2 hours to under 4 hours.
- **Band C:** 4 hours to under 6 hours.
- **Band D:** 6 hours or more, or a delay expected to push departure past 23:59 local time (overnight delay).

Band is re-assessed whenever the estimated time of departure changes by 30 minutes or more.

## 4. Cause Categories

Every disruption must be assigned exactly one primary cause category:

| Code | Category | Within carrier control? |
|---|---|---|
| TECH | Aircraft technical defect | Yes |
| CREW | Crew availability, duty-time limits, or crew scheduling | Yes |
| OPS | Carrier operational planning (ground handling, catering, scheduling) | Yes |
| WX | Weather at origin, destination, or en route | No |
| ATC | Air traffic control restrictions or airspace closure | No |
| SEC | Security incident or airport security closure | No |
| STRK | Third-party industrial action (not MX staff) | No |
| MED | Medical diversion or medical emergency on board | No |

Cause category determines compensation eligibility under MX-CS-003 section 3. Where cause is uncertain at the time of assessment, the disruption is provisionally recorded as "cause under investigation" and compensation is deferred, not denied.

## 5. Recording Requirements

The disruption record must contain: flight number, scheduled date, disruption type, delay band (if DLY), cause category, time of classification, and the identity of the person or system that classified it. Automated classifications must be marked as system-generated until confirmed by a duty manager.
