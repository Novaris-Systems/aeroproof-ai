"""Workflow + approval-gate tests over the three shipped scenarios. Offline."""

from __future__ import annotations

from pathlib import Path

import pytest

from aeroproof.approvals import ApprovalError, ApprovalGate
from aeroproof.audit import AuditLog
from aeroproof.config import REPO_ROOT, Settings
from aeroproof.data import SCENARIO_DIR, load_flights, load_passengers, load_scenario
from aeroproof.ingest import ingest
from aeroproof.workflow import run_scenario


@pytest.fixture(scope="module")
def settings(tmp_path_factory):
    s = Settings(knowledge_base_dir=REPO_ROOT / "data" / "knowledge_base",
                 db_path=tmp_path_factory.mktemp("idx") / "index.sqlite",
                 embedder="tfidf", llm="none", top_k=5, min_score=0.0)
    ingest(s)
    return s


@pytest.fixture
def log(tmp_path: Path) -> AuditLog:
    return AuditLog(tmp_path / "audit.jsonl")


def _run(name, settings, log):
    return run_scenario(load_scenario(SCENARIO_DIR / name), settings, log)


def _by_kind(result, kind):
    return [a for a in result.actions if a.kind == kind]


def test_data_loads():
    assert len(load_flights()) == 12
    pax = load_passengers()
    assert len(pax) == 24
    assert any("UMNR" in p.ssr_codes for p in pax)


def test_scn001_cancellation_tech(settings, log):
    res = _run("scn-001-mx205-tech-cancellation.json", settings, log)
    c = res.classification
    assert c["disruption_type"] == "CNX" and c["within_carrier_control"] is True
    assert c["delay_band"] == "D" and c["overnight"] is True
    kinds = {a.kind for a in res.actions}
    assert kinds == {"rebooking", "compensation", "care", "notification"}

    comp = [a for a in _by_kind(res, "compensation") if "Group" not in a.summary][0]
    assert comp.details["credits_per_passenger"] == 400
    assert comp.required_tier == 2  # Tier 1 + escalation (212 pax, UMNR, MEDA)
    assert comp.escalated and "MX-GV-001 §4" in comp.policy_basis

    umnr = [a for a in _by_kind(res, "rebooking") if "UMNR" in a.summary]
    assert len(umnr) == 1 and umnr[0].required_tier == 3 and "MX-CS-006 §4" in umnr[0].policy_basis

    care = _by_kind(res, "care")[0]
    assert care.details["hotel_required"] is True

    notif = _by_kind(res, "notification")[0]
    assert notif.details["cause_stated"] is False
    assert "credits" not in notif.details["draft"].lower().replace("-credit voucher", "")  # no compensation amount

    # every action has a policy basis and retrieval evidence
    assert all(a.policy_basis and a.evidence_chunk_ids for a in res.actions)
    # all still pending — nothing executed
    assert all(a.status == "pending" for a in res.actions)


def test_regression_group_members_compensated_once(settings, log):
    """MX-CS-003 §7: group members are compensated in the group action, never
    also in the per-passenger action (double count found in review, 10 Dec 2026)."""
    res = _run("scn-001-mx205-tech-cancellation.json", settings, log)
    comp = [a for a in _by_kind(res, "compensation") if "Group" not in a.summary][0]
    group = [a for a in _by_kind(res, "compensation") if "Group" in a.summary]
    assert len(group) == 1 and group[0].details["group_size"] == 12
    group_members = {p.passenger_id for p in res.passengers if p.is_group}
    assert group_members and not group_members & set(comp.details["passenger_ids"])
    assert set(comp.details["group_members_excluded"]) == group_members
    assert comp.details["passengers"] == len(res.passengers) - len(group_members)


def _all_group(passengers, flight_number, date):
    """Every passenger on the flight re-booked as members of one 12-pax group."""
    from dataclasses import replace
    return [replace(p, pnr="GRPALL", group_size=12) if (p.flight_number, p.date) == (flight_number, date) else p
            for p in passengers]


def test_regression_all_group_skips_individual_action_and_logs_why(settings, log):
    """When every affected passenger is a group member there is no per-passenger
    compensation action; the audit log must say so explicitly (MX-GV-001 §6)."""
    sc = load_scenario(SCENARIO_DIR / "scn-001-mx205-tech-cancellation.json")
    pax = _all_group(load_passengers(), sc.event.flight_number, sc.event.date)
    res = run_scenario(sc, settings, log, passengers=pax)
    comp = _by_kind(res, "compensation")
    assert len(comp) == 1 and "Group GRPALL" in comp[0].summary and comp[0].details["group_size"] == 12
    skipped = [r for r in log.for_run(res.run_id) if r["event"] == "compensation_individual_skipped"]
    assert len(skipped) == 1 and skipped[0]["group_pnrs"] == {"GRPALL": 12}
    assert "MX-CS-003 §7" in skipped[0]["reason"]


def test_scn002_weather_delay_no_compensation_but_care(settings, log):
    res = _run("scn-002-mx310-weather-delay.json", settings, log)
    assert res.classification["delay_band"] == "C"
    assert res.classification["within_carrier_control"] is False
    assert _by_kind(res, "compensation") == []
    assert any(r["event"] == "compensation_not_applicable" for r in log.for_run(res.run_id))
    care = _by_kind(res, "care")[0]
    assert "30-credit" in care.summary and care.details["hotel_required"] is False
    assert set(care.details["priority_first"]) == {"PX0016", "PX0018"}  # WCHC, DEAF


def test_scn003_denied_boarding_protects_ssr(settings, log):
    res = _run("scn-003-mx412-downgauge-denied-boarding.json", settings, log)
    dnb = [a for a in _by_kind(res, "rebooking") if "Deny boarding" in a.summary][0]
    assert set(dnb.details["excluded_protected"]) == {"PX0020", "PX0022"}  # UMNR, INFT
    assert not set(dnb.details["selected"]) & set(dnb.details["excluded_protected"])
    comp = _by_kind(res, "compensation")[0]
    assert "held open" in comp.summary and comp.details["provisional_credits"] == 250
    assert "MX412 on 2026-03-14" in _by_kind(res, "notification")[0].details["draft"]
    assert "14:00" in _by_kind(res, "notification")[0].details["draft"]


def test_no_retrieval_escalates_to_tier1(settings, log):
    res = run_scenario(load_scenario(SCENARIO_DIR / "scn-002-mx310-weather-delay.json"), settings, log,
                       use_retrieval=False)
    assert all(a.evidence_chunk_ids == [] for a in res.actions)


def test_approval_gate_rules(settings, log):
    res = _run("scn-001-mx205-tech-cancellation.json", settings, log)
    gate = ApprovalGate(log)
    tier3 = [a for a in res.actions if a.required_tier == 3][0]

    with pytest.raises(ApprovalError, match="requires Tier 3"):
        gate.decide(tier3.action_id, "approved", "Ruba", 2)
    with pytest.raises(ApprovalError, match="identity is required"):
        gate.decide(tier3.action_id, "approved", "   ", 3)
    with pytest.raises(ApprovalError, match="unknown action"):
        gate.decide("nope", "approved", "Ruba", 3)
    with pytest.raises(ApprovalError):
        gate.decide(tier3.action_id, "maybe", "Ruba", 3)

    a = gate.decide(tier3.action_id, "approved", "Ruba", 3, "ok")
    assert a.status == "approved" and a.approver == "Ruba" and a.approver_tier == 3

    with pytest.raises(ApprovalError, match="already approved"):
        gate.decide(tier3.action_id, "rejected", "Someone", 3)

    other = [x for x in res.actions if x.action_id != tier3.action_id][0]
    gate.decide(other.action_id, "rejected", "Duty", 3, "no")

    # replayed state from the log, not from memory
    fresh = ApprovalGate(AuditLog(log.path))
    assert fresh.get(tier3.action_id).status == "approved"
    assert fresh.get(other.action_id).status == "rejected"
    assert len(fresh.pending(res.run_id)) == len(res.actions) - 2

    # log is append-only: approvals are additional lines, proposals untouched
    events = [r["event"] for r in log.for_run(res.run_id)]
    assert events.count("action_proposed") == len(res.actions)
    assert events[-2:] == ["action_approved", "action_rejected"]


def test_overdue_uses_the_tier_decision_window_with_injected_clock(settings, log):
    """MX-GV-001 §5: Tier 1 = 30 min, Tier 2 = 60 min, Tier 3 = 2 h; Tier 0 has no window.
    The clock is injected through ``overdue(at=...)`` so the check is deterministic."""
    from datetime import datetime, timedelta

    res = _run("scn-001-mx205-tech-cancellation.json", settings, log)
    gate = ApprovalGate(log)
    by_tier = {a.required_tier: a for a in res.actions}
    assert {1, 2, 3} <= set(by_tier)
    for tier, minutes in ((1, 30), (2, 60), (3, 120)):
        a = by_tier[tier]
        t0 = datetime.fromisoformat(a.proposed_at)
        assert not a.overdue(at=t0 + timedelta(minutes=minutes))        # at the limit: not yet
        assert a.overdue(at=t0 + timedelta(minutes=minutes, seconds=1))  # one second past: overdue
    # a decided action is never overdue, however late the clock
    done = gate.decide(by_tier[3].action_id, "approved", "Exec", 3, "ok")
    assert not done.overdue(at=datetime.fromisoformat(done.proposed_at) + timedelta(days=3))
    # replayed state carries proposed_at (the proposal record's ts), so the
    # overdue check survives a restart — regression: it used to replay as ''
    replayed = ApprovalGate(AuditLog(log.path)).get(by_tier[1].action_id)
    assert replayed.proposed_at == by_tier[1].proposed_at
    assert replayed.overdue(at=datetime.fromisoformat(replayed.proposed_at) + timedelta(hours=1))
    assert not replayed.overdue(at=datetime.fromisoformat(replayed.proposed_at) + timedelta(minutes=5))


def test_cli_roundtrip(settings, log, monkeypatch, capsys):
    from aeroproof import cli

    monkeypatch.setenv("AEROPROOF_DB_PATH", str(settings.db_path))
    monkeypatch.setenv("AEROPROOF_EMBEDDER", "tfidf")
    sc = str(SCENARIO_DIR / "scn-002-mx310-weather-delay.json")
    assert cli.main(["run", sc, "--audit", str(log.path)]) == 0
    out = capsys.readouterr().out
    run_id = out.split()[1]
    assert "Nothing has been executed" in out
    assert cli.main(["pending", "--run", run_id, "--audit", str(log.path)]) == 0
    aid = f"{run_id}-A01"
    assert cli.main(["approve", aid, "--approver", "R", "--tier", "0", "--audit", str(log.path)]) == 3
    assert cli.main(["approve", aid, "--approver", "R", "--tier", "3", "--audit", str(log.path)]) == 0
    assert cli.main(["audit", "--run", run_id, "--audit", str(log.path)]) == 0
    assert "action_approved" in capsys.readouterr().out
