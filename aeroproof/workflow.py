"""Disruption-handling workflow (README §2, BR-01 … BR-08).

Steps:
 1. receive event          → run_started
 2. retrieve flight        → flight_retrieved
 3. identify passengers    → passengers_identified (SSR / group / onward flags)
 4. retrieve policies      → policies_retrieved (RAG evidence per topic)
 5. evaluate options       → options_evaluated (MX-OP-007 §5)
 6. recommendations        → action_proposed × n  (into the approval gate)
 7. human decisions        → (CLI approve/reject; see approvals.py)
 8. evaluation record      → run_completed (summary for the M3 harness)

The rules in ``policy_rules.py`` decide *what* to recommend; the retriever
supplies *evidence* (chunk ids) for each recommendation so a reviewer can
open the exact clause. If retrieval returns nothing for a topic the
recommendation is still made but marked ``evidence: none`` and escalated
to Tier 1 per MX-GV-001 §3.5.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from . import policy_rules as rules
from .approvals import ApprovalGate, PendingAction
from .audit import AuditLog
from .config import Settings, get_settings
from .data import (
    Flight,
    Passenger,
    Scenario,
    find_flight,
    load_flights,
    load_passengers,
    passengers_on,
)
from .retrieve import Retriever

EVIDENCE_QUERIES = {
    "classification": "delay bands and cause categories within carrier control",
    "rebooking": "rebooking options and priority order for affected passengers",
    "compensation": "compensation payable when cause within carrier control credits per passenger by flight distance",
    "care": "care entitlement meal voucher hotel accommodation by delay band regardless of cause",
    "notification": "notification timing and required content of a disruption message",
    "special_assistance": "special assistance priority unaccompanied minor approval",
    "approval": "rule for AI-generated recommendations approval tiers escalation triggers",
}


@dataclass
class RunResult:
    run_id: str
    scenario_id: str
    flight: Flight | None
    passengers: list[Passenger]
    classification: dict
    options: list[dict]
    actions: list[PendingAction]
    evidence: dict[str, list[str]]
    warnings: list[str] = field(default_factory=list)


def _gather_evidence(retriever: Retriever | None, topics: list[str]) -> dict[str, list[str]]:
    if retriever is None:
        return {t: [] for t in topics}
    out = {}
    for t in topics:
        hits = retriever.search(EVIDENCE_QUERIES[t], top_k=3)
        out[t] = [h.chunk.chunk_id for h in hits]
    return out


def run_scenario(
    scenario: Scenario,
    settings: Settings | None = None,
    log: AuditLog | None = None,
    flights: list[Flight] | None = None,
    passengers: list[Passenger] | None = None,
    use_retrieval: bool = True,
) -> RunResult:
    settings = settings or get_settings()
    log = log or AuditLog()
    gate = ApprovalGate(log)
    ev = scenario.event
    run_id = f"RUN-{datetime.now().strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"
    warnings: list[str] = []

    # 1. receive
    log.append("run_started", run_id=run_id, scenario_id=scenario.scenario_id, title=scenario.title,
               flight=ev.flight_number, date=ev.date, disruption_type=ev.disruption_type,
               cause_category=ev.cause_category, cause_confirmed=ev.cause_confirmed)

    # 2. flight
    flights = flights if flights is not None else load_flights()
    flight = find_flight(flights, ev.flight_number, ev.date)
    if flight is None:
        warnings.append(f"flight {ev.flight_number} {ev.date} not found in synthetic flight data")
        log.append("flight_retrieved", run_id=run_id, found=False)
    else:
        log.append("flight_retrieved", run_id=run_id, found=True, origin=flight.origin, destination=flight.destination,
                   distance_km=flight.distance_km, booked=flight.booked, seats=flight.seats)

    # 3. passengers
    passengers = passengers if passengers is not None else load_passengers()
    pax = passengers_on(passengers, ev.flight_number, ev.date)
    ssr_codes = {c for p in pax for c in p.ssr_codes}
    groups = {p.pnr: p.group_size for p in pax if p.is_group}
    booked = flight.booked if flight else len(pax)
    if flight and len(pax) < flight.booked:
        warnings.append(f"passenger extract holds {len(pax)} of {flight.booked} booked passengers (synthetic subset)")
    log.append("passengers_identified", run_id=run_id, in_extract=len(pax), booked=booked,
               special_assistance=sorted(ssr_codes), group_pnrs=groups,
               onward_connections=[p.passenger_id for p in pax if p.onward_flight])

    # 4. policies (evidence)
    retriever = None
    if use_retrieval:
        try:
            retriever = Retriever(settings)
        except (FileNotFoundError, RuntimeError) as exc:
            warnings.append(f"retrieval unavailable: {exc}")
    evidence = _gather_evidence(retriever, list(EVIDENCE_QUERIES))
    if retriever:
        retriever.close()
    log.append("policies_retrieved", run_id=run_id, evidence=evidence)

    # classification (MX-OP-001)
    band = None
    overnight = False
    delay_min = None
    if ev.disruption_type == "DLY" and flight and ev.estimated_departure_local:
        delay_min = rules.delay_minutes(flight.std_local, ev.estimated_departure_local, ev.date)
        band = rules.delay_band(delay_min)
    elif ev.disruption_type == "CNX" and ev.next_mx_departure:
        next_dep = datetime.fromisoformat(ev.next_mx_departure)
        overnight = next_dep.date() > datetime.fromisoformat(ev.date).date()
        gap = int((next_dep - datetime.fromisoformat(f"{ev.date} {flight.std_local if flight else ev.reported_at_local}")).total_seconds() // 60)
        band = rules.delay_band(gap, overnight=overnight)
    elif ev.disruption_type == "DIV":
        band = rules.Ruled("C", "MX-CS-004 §5", "diversion: care as Band C until onward transport confirmed")
    control = rules.cause_within_control(ev.cause_category, ev.cause_confirmed)
    classification = {
        "disruption_type": ev.disruption_type,
        "delay_minutes": delay_min,
        "delay_band": band.value if band else None,
        "band_clause": band.clause if band else None,
        "band_reason": band.reason if band else None,
        "cause_category": ev.cause_category,
        "cause_confirmed": ev.cause_confirmed,
        "within_carrier_control": control.value,
        "cause_clause": control.clause,
        "overnight": overnight,
        "classified_by": "system (unconfirmed by duty manager)",  # MX-OP-001 §5
    }
    log.append("disruption_classified", run_id=run_id, **classification)

    # escalation (MX-GV-001 §4)
    triggers = rules.escalation_triggers(booked, ssr_codes)
    escalated = bool(triggers)
    log.append("escalation_assessed", run_id=run_id, escalated=escalated,
               triggers=[t.reason for t in triggers])

    # 5. options (MX-OP-007 §5)
    options = rules.evaluate_options(ev, band.value if band else None)
    log.append("options_evaluated", run_id=run_id, options=options)

    # 6. recommendations → approval gate
    actions: list[PendingAction] = []
    seq = 0

    def propose(kind, summary, tier, basis, reason, topic, details=None):
        nonlocal seq
        seq += 1
        ev_ids = evidence.get(topic, [])
        basis = list(dict.fromkeys(basis))
        t = rules.escalate(tier, escalated)
        if t != tier:
            reason += f" | escalated Tier {tier}→{t} (MX-GV-001 §4: {'; '.join(x.reason for x in triggers)})"
            basis.append("MX-GV-001 §4")
        if not ev_ids and use_retrieval:
            t = max(t, 1)  # MX-GV-001 §3.5
            reason += " | no retrieval evidence → escalated to Tier 1 for human decision (MX-GV-001 §3.5)"
            basis.append("MX-GV-001 §3.5")
        a = PendingAction(
            action_id=f"{run_id}-A{seq:02d}", run_id=run_id, scenario_id=scenario.scenario_id,
            kind=kind, summary=summary, required_tier=t, policy_basis=basis, reason=reason,
            evidence_chunk_ids=ev_ids, details=details or {}, escalated=t != tier,
        )
        actions.append(gate.propose(a))

    pax_sorted = sorted(pax, key=rules.rebooking_priority_key)
    needs_rebooking = ev.disruption_type in {"CNX", "DNB"} or (band and band.value in {"C", "D"})

    # -- DNB selection (MX-CS-006 §3: protected passengers are never denied boarding)
    if ev.disruption_type == "DNB" and flight and ev.seats_available_after_swap is not None:
        to_deny = flight.booked - ev.seats_available_after_swap
        candidates = [p for p in reversed(pax_sorted) if not p.needs_special_assistance]
        selected = candidates[:to_deny]
        propose(
            "rebooking",
            f"Deny boarding to {to_deny} passenger(s); {len(selected)} selected from extract, protected SSR passengers excluded",
            0, ["MX-CS-006 §3", "MX-CS-002 §3", "MX-OP-007 §3"],
            "downgauge creates DNB equal to seat difference; selection is reverse of rebooking priority, SSR passengers excluded",
            "special_assistance",
            {"to_deny": to_deny, "selected": [p.passenger_id for p in selected],
             "excluded_protected": [p.passenger_id for p in pax if p.needs_special_assistance]},
        )
        pax_for_rebooking = selected
    else:
        pax_for_rebooking = pax_sorted

    # -- rebooking plan
    if needs_rebooking and pax_for_rebooking:
        within_24h = True
        if ev.next_mx_departure and flight:
            gap_h = (datetime.fromisoformat(ev.next_mx_departure) - datetime.fromisoformat(f"{ev.date} {flight.std_local}")).total_seconds() / 3600
            within_24h = gap_h <= 24
        rt = rules.rebooking_tier(within_24h)
        umnr = [p for p in pax_for_rebooking if "UMNR" in p.ssr_codes]
        others = [p for p in pax_for_rebooking if "UMNR" not in p.ssr_codes]
        if others:
            propose(
                "rebooking",
                f"Rebook {len(others)} passenger(s) on next MX departure {ev.next_mx_departure or 'TBC'} in priority order",
                int(rt.value), ["MX-CS-002 §2", "MX-CS-002 §3", rt.clause], rt.reason, "rebooking",
                {"priority_order": [p.passenger_id for p in others],
                 "seats_free_next_flight": ev.next_mx_seats_free, "status_tier_ignored": True},
            )
        for p in umnr:
            propose(
                "rebooking",
                f"UMNR {p.passenger_id}: same-day MX rebooking or return to responsible adult",
                int(rules.UMNR_TIER.value), ["MX-CS-006 §4", rules.UMNR_TIER.clause],
                rules.UMNR_TIER.reason + "; no overnight connection, airport change or non-MX carrier",
                "special_assistance", {"passenger_id": p.passenger_id, "pnr": p.pnr},
            )
        for pnr, size in groups.items():
            propose(
                "rebooking", f"Group {pnr} ({size} pax): keep together; splitting needs group leader consent",
                1, ["MX-CS-002 §6", "MX-CS-002 §7"], "group bookings of 10+ rebooked together; split is Tier 1",
                "rebooking", {"pnr": pnr, "group_size": size},
            )

    # -- compensation
    if flight:
        arrival_delay = delay_min  # prototype assumption: arrival delay ≈ departure delay
        comp = rules.assess_compensation(ev.disruption_type, ev.cause_category, ev.cause_confirmed,
                                         flight.distance_km, arrival_delay, group_booking=False)
        # MX-CS-003 §7: a group booking is compensated in one action per group PNR.
        # Partition the affected passengers ONCE, before any eligibility decision,
        # so the individual action and the group actions never overlap and the
        # split does not depend on the compensation outcome (review fix, Dec 2026).
        affected_pax = pax_for_rebooking if ev.disruption_type == "DNB" else pax
        individual_pax = [p for p in affected_pax if not p.is_group]
        group_pnrs_affected = {p.pnr: p.group_size for p in affected_pax if p.is_group}
        affected = len(individual_pax)
        if comp.status == "eligible":
            if affected:
                propose("compensation",
                        f"Provisional compensation {comp.credits_per_passenger} credits × {affected} passenger(s) ({comp.distance_band})",
                        comp.tier, comp.clauses, comp.reason, "compensation",
                        {"credits_per_passenger": comp.credits_per_passenger, "passengers": affected,
                         "passenger_ids": [p.passenger_id for p in individual_pax],
                         "group_members_excluded": [p.passenger_id for p in affected_pax if p.is_group],
                         "travel_credit_uplift_pct": 20, "arrival_delay_assumed_equal_to_departure": ev.disruption_type == "DLY"})
            else:
                # Explicit, replayable reason for the absent per-passenger action
                # (MX-GV-001 §6: the log must explain the run on its own).
                log.append("compensation_individual_skipped", run_id=run_id,
                           reason="all affected passengers are group members; compensated in the group action(s) (MX-CS-003 §7)",
                           group_pnrs=group_pnrs_affected, clauses=list(comp.clauses))
            if group_pnrs_affected:
                gc = rules.assess_compensation(ev.disruption_type, ev.cause_category, ev.cause_confirmed,
                                               flight.distance_km, arrival_delay, group_booking=True)
                for pnr, size in group_pnrs_affected.items():
                    propose("compensation", f"Group {pnr} compensation in one action ({size} pax × {gc.credits_per_passenger})",
                            gc.tier, gc.clauses, gc.reason, "compensation", {"pnr": pnr, "group_size": size})
        elif comp.status == "held_open":
            propose("compensation", f"Record compensation claim as held open (provisional {comp.credits_per_passenger} credits, {comp.distance_band})",
                    comp.tier, comp.clauses, comp.reason, "compensation", {"provisional_credits": comp.credits_per_passenger})
        else:
            log.append("compensation_not_applicable", run_id=run_id, reason=comp.reason, clauses=list(comp.clauses))

    # -- care (regardless of cause, MX-CS-004 §1)
    if band:
        care = rules.assess_care(str(band.value), overnight)
        if care.voucher_credits:
            propose("care",
                    f"Band {care.band} care: {care.voucher_credits}-credit voucher × {len(pax)} passenger(s)"
                    + (f", {care.communications} communications" if care.communications else "")
                    + ("; hotel + ground transport required" if care.hotel_required else ""),
                    care.tier, care.clauses + ("MX-CS-004 §1",), care.reason + "; applies regardless of cause (§1)",
                    "care", {"priority_first": [p.passenger_id for p in pax if p.needs_special_assistance],
                             "hotel_required": care.hotel_required})

    # -- notification draft (MX-CS-005) — never sent by the system
    kind_word = {"DLY": "delayed", "CNX": "cancelled", "DIV": "diverted", "DNB": "affected by an aircraft change"}.get(ev.disruption_type, "disrupted")
    draft = (
        f"Meridian Air: flight {ev.flight_number} on {ev.date} is {kind_word}. "
        f"Estimated departure: {(flight.std_local if (ev.disruption_type == 'DNB' and flight) else None) or ev.estimated_departure_local or ev.next_mx_departure or 'to be confirmed'}. "
        "We are sorry for the disruption. You can choose rebooking on the next available flight, rebooking on a later date, "
        "or a refund — reply or see your booking to choose. "
        + (f"A {rules.assess_care(str(band.value), overnight).voucher_credits}-credit voucher is available at the desk. " if band and rules.assess_care(str(band.value), overnight).voucher_credits else "")
        + "If you need special assistance, contact the MX assistance desk."
    )
    no_contact = [p.passenger_id for p in pax if not (p.contact_sms or p.contact_email)]
    propose("notification", f"Send templated {kind_word} notification to {len(pax) - len(no_contact)} passenger(s) by SMS/email",
            1, ["MX-CS-005 §2", "MX-CS-005 §4", "MX-CS-005 §6"],
            "templated notification is Tier 1; cause omitted (unconfirmed or policy §4); no compensation amount stated",
            "notification", {"draft": draft, "cause_stated": False, "in_person_required": no_contact})

    # 8. record
    log.append("run_completed", run_id=run_id, actions=len(actions), warnings=warnings,
               tiers={str(t): sum(1 for a in actions if a.required_tier == t) for t in range(4)})
    return RunResult(run_id, scenario.scenario_id, flight, pax, classification, options, actions, evidence, warnings)
