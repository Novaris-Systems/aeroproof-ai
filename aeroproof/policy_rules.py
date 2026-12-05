"""Deterministic encodings of the Meridian Air policies.

Each function returns a value *and* the clause it is derived from, so a
recommendation can always say "because MX-CS-003 §3". These rules are the
single place where policy numbers live in code; if a policy document in
``data/knowledge_base`` changes, the matching rule here must change too
(the M3 evaluation harness will cross-check the two).

Tier arithmetic follows MX-GV-001. The AI never executes anything, at any
tier — see ``approvals.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

WITHIN_CARRIER_CONTROL = {"TECH", "CREW", "OPS"}  # MX-OP-001 §4
OUTSIDE_CARRIER_CONTROL = {"WX", "ATC", "SEC", "STRK", "MED"}

TIER_APPROVER = {  # MX-GV-001 §2
    0: "Customer service agent (logged)",
    1: "Duty manager",
    2: "Operations director",
    3: "Executive on call",
}
TIER_DECISION_MINUTES = {0: 0, 1: 30, 2: 60, 3: 120}  # MX-GV-001 §5


@dataclass(frozen=True)
class Ruled:
    """A value with the clause that justifies it."""

    value: object
    clause: str
    reason: str


# ---- MX-OP-001: classification ----------------------------------------------
def delay_minutes(std_local: str, estimated_departure_local: str, date: str) -> int:
    std = datetime.fromisoformat(f"{date} {std_local}")
    etd = datetime.fromisoformat(f"{date} {estimated_departure_local}")
    if etd < std:  # estimated departure rolled past midnight
        etd += timedelta(days=1)
    return int((etd - std).total_seconds() // 60)


def delay_band(minutes: int, overnight: bool = False) -> Ruled:
    if overnight or minutes >= 360:
        return Ruled("D", "MX-OP-001 §3", f"{minutes} min ≥ 6 h or overnight")
    if minutes >= 240:
        return Ruled("C", "MX-OP-001 §3", f"{minutes} min is 4 h to under 6 h")
    if minutes >= 120:
        return Ruled("B", "MX-OP-001 §3", f"{minutes} min is 2 h to under 4 h")
    return Ruled("A", "MX-OP-001 §3", f"{minutes} min is under 2 h")


def cause_within_control(cause: str, confirmed: bool) -> Ruled:
    if not confirmed:
        return Ruled(None, "MX-OP-001 §4", "cause under investigation; compensation deferred, not denied")
    if cause in WITHIN_CARRIER_CONTROL:
        return Ruled(True, "MX-OP-001 §4", f"{cause} is within carrier control")
    if cause in OUTSIDE_CARRIER_CONTROL:
        return Ruled(False, "MX-OP-001 §4", f"{cause} is outside carrier control")
    raise ValueError(f"unknown cause category {cause!r}")


# ---- MX-CS-003: compensation ------------------------------------------------
def distance_band(distance_km: int) -> Ruled:
    if distance_km <= 1500:
        return Ruled("Short", "MX-CS-003 §2", f"{distance_km} km ≤ 1,500 km")
    if distance_km <= 3500:
        return Ruled("Medium", "MX-CS-003 §2", f"{distance_km} km is 1,501–3,500 km")
    return Ruled("Long", "MX-CS-003 §2", f"{distance_km} km > 3,500 km")


COMPENSATION_CREDITS = {"Short": 250, "Medium": 400, "Long": 600}  # MX-CS-003 §2


@dataclass(frozen=True)
class CompensationAssessment:
    status: str  # "eligible" | "not_eligible" | "held_open"
    credits_per_passenger: int | None
    distance_band: str
    tier: int
    clauses: tuple[str, ...]
    reason: str


def assess_compensation(
    disruption_type: str,
    cause: str,
    cause_confirmed: bool,
    distance_km: int,
    arrival_delay_minutes: int | None,
    group_booking: bool = False,
) -> CompensationAssessment:
    band = distance_band(distance_km)
    amount = COMPENSATION_CREDITS[str(band.value)]
    clauses = ["MX-CS-003 §3", band.clause]

    # §3.1 — disruption type gate
    if disruption_type == "DLY":
        if arrival_delay_minutes is None or arrival_delay_minutes < 180:
            return CompensationAssessment(
                "not_eligible", None, str(band.value), 0, tuple(clauses),
                "DLY with arrival delay under 3 h is not compensable (§3.1)",
            )
    elif disruption_type not in {"CNX", "DNB"}:
        return CompensationAssessment(
            "not_eligible", None, str(band.value), 0, tuple(clauses),
            f"{disruption_type} is not a compensable disruption type (§3.1)",
        )

    # §3.2 — cause gate
    control = cause_within_control(cause, cause_confirmed)
    clauses.append(control.clause)
    if control.value is None:
        return CompensationAssessment(
            "held_open", amount, str(band.value), 0, tuple(clauses),
            f"cause unconfirmed → claim held open at provisional {amount} credits (§3, MX-OP-001 §4)",
        )
    if control.value is False:
        return CompensationAssessment(
            "not_eligible", None, str(band.value), 0, tuple(clauses),
            f"cause {cause} is outside carrier control → not payable (§3.2)",
        )

    # §7 — approval tier
    if group_booking:
        tier, why = 2, "group booking compensation in one action is Tier 2 (§7)"
    elif amount >= 600:
        tier, why = 2, "600 credits per passenger is Tier 2 (§7)"
    else:
        tier, why = 1, f"{amount} credits per passenger is Tier 1 (§7)"
    clauses.append("MX-CS-003 §7")
    return CompensationAssessment(
        "eligible", amount, str(band.value), tier, tuple(clauses),
        f"{disruption_type} with cause {cause} within control → {amount} credits ({band.value}); {why}",
    )


# ---- MX-CS-004: care --------------------------------------------------------
@dataclass(frozen=True)
class CareEntitlement:
    band: str
    voucher_credits: int
    communications: int
    hotel_required: bool
    transport_required: bool
    tier: int
    clauses: tuple[str, ...]
    reason: str


def assess_care(band: str, overnight: bool) -> CareEntitlement:
    base = ("MX-CS-004 §2",)
    if band == "A":
        return CareEntitlement("A", 0, 0, False, False, 0, base, "Band A: keep passengers informed, no voucher")
    if band == "B":
        return CareEntitlement("B", 15, 0, False, False, 0, base, "Band B: refreshment voucher 15 credits (Tier 0, §6)")
    if band == "C":
        return CareEntitlement("C", 30, 2, False, False, 0, base, "Band C: meal voucher 30 credits + 2 communications (Tier 0, §6)")
    hotel = overnight
    return CareEntitlement(
        "D", 30, 2, hotel, hotel, 1 if hotel else 0, base + (("MX-CS-004 §3", "MX-CS-004 §6") if hotel else ()),
        "Band D: meal voucher 30 credits" + ("; overnight → hotel + ground transport (Tier 1, §3/§6)" if hotel else ""),
    )


# ---- MX-CS-002 / MX-CS-006: rebooking ---------------------------------------
def rebooking_priority_key(p) -> tuple:
    """MX-CS-002 §3: special assistance → onward connection → check-in time. Status tier ignored."""
    return (
        0 if p.needs_special_assistance else 1,
        0 if p.onward_flight else 1,
        p.checked_in_at or "99:99",
    )


def rebooking_tier(on_mx_within_24h: bool, non_partner: bool = False) -> Ruled:
    if non_partner:
        return Ruled(2, "MX-CS-002 §4", "non-partner carrier rebooking is Tier 2")
    if on_mx_within_24h:
        return Ruled(0, "MX-CS-002 §7", "next available MX flight, same cabin: Tier 0 (still reviewed in prototype)")
    return Ruled(1, "MX-CS-002 §4", "no MX flight within 24 h → alternative hub or partner carrier: Tier 1")


UMNR_TIER = Ruled(2, "MX-CS-006 §4", "all UMNR rebooking decisions require Tier 2")


# ---- MX-GV-001: escalation --------------------------------------------------
def escalation_triggers(passenger_count: int, ssr_codes: set[str]) -> list[Ruled]:
    out = []
    if passenger_count > 150:
        out.append(Ruled(True, "MX-GV-001 §4", f"{passenger_count} passengers affected > 150"))
    if "UMNR" in ssr_codes:
        out.append(Ruled(True, "MX-GV-001 §4", "UMNR passenger on affected flight"))
    if "MEDA" in ssr_codes:
        out.append(Ruled(True, "MX-GV-001 §4", "MEDA passenger on affected flight"))
    return out


def escalate(tier: int, triggered: bool) -> int:
    return min(3, tier + 1) if triggered else tier


# ---- MX-OP-007: option evaluation --------------------------------------------
def evaluate_options(event, band: str | None) -> list[dict]:
    """Return the ordered option list with accept/reject reasons (MX-OP-007 §5)."""
    opts = []
    t = event.disruption_type

    def add(name, status, reason, clause="MX-OP-007 §5"):
        opts.append({"option": name, "status": status, "reason": reason, "clause": clause})

    if t == "DLY":
        add("Operate with delay", "considered", f"delay Band {band}")
    else:
        add("Operate with delay", "rejected", f"disruption type {t} — flight is not operating as scheduled")

    if event.spare_aircraft_available is True:
        add("Aircraft swap", "accepted" if t == "DNB" else "considered", "spare aircraft available at origin", "MX-OP-007 §3")
    elif event.spare_aircraft_available is False:
        add("Aircraft swap", "rejected", "no spare aircraft of same or larger type at origin", "MX-OP-007 §3")
    else:
        add("Aircraft swap", "not_assessed", "spare aircraft availability not provided in event")

    if event.replacement_crew_available is True:
        add("Replacement crew", "considered", "standby crew can be called with 90 min notice at hub", "MX-OP-007 §2")
    elif event.replacement_crew_available is False:
        add("Replacement crew", "rejected", "no replacement crew within 2 h → CNX cause CREW", "MX-OP-007 §2")
    else:
        add("Replacement crew", "not_assessed", "crew availability not provided in event")

    if t in {"CNX", "DNB"}:
        add("Cancel and rebook passengers", "recommended", "passengers must be offered rebooking or refund", "MX-CS-002 §2")
        add("Cancel and refund", "offered", "refund is one of the three passenger options", "MX-CS-002 §2")
    else:
        add("Cancel and rebook passengers", "not_required", "flight still operating")
        add("Cancel and refund", "not_required", "flight still operating")
    return opts
