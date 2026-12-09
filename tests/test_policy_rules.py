import pytest

from aeroproof import policy_rules as r


def test_delay_bands():
    assert r.delay_band(90).value == "A"
    assert r.delay_band(120).value == "B"
    assert r.delay_band(239).value == "B"
    assert r.delay_band(240).value == "C"
    assert r.delay_band(359).value == "C"
    assert r.delay_band(360).value == "D"
    assert r.delay_band(30, overnight=True).value == "D"
    assert r.delay_band(240).clause == "MX-OP-001 §3"


def test_delay_minutes_handles_midnight_rollover():
    assert r.delay_minutes("23:30", "00:30", "2026-03-14") == 60
    assert r.delay_minutes("09:30", "14:00", "2026-03-14") == 270


def test_distance_bands_and_amounts():
    assert r.distance_band(1500).value == "Short"
    assert r.distance_band(1501).value == "Medium"
    assert r.distance_band(3500).value == "Medium"
    assert r.distance_band(3501).value == "Long"
    assert r.COMPENSATION_CREDITS == {"Short": 250, "Medium": 400, "Long": 600}


@pytest.mark.parametrize(
    "dtype,cause,confirmed,km,arr_delay,group,status,credits,tier",
    [
        ("CNX", "TECH", True, 2460, None, False, "eligible", 400, 1),
        ("CNX", "TECH", True, 4890, None, False, "eligible", 600, 2),
        ("CNX", "TECH", True, 2460, None, True, "eligible", 400, 2),
        ("DLY", "WX", True, 4890, 270, False, "not_eligible", None, 0),
        ("DLY", "TECH", True, 4890, 170, False, "not_eligible", None, 0),
        ("DLY", "TECH", True, 4890, 180, False, "eligible", 600, 2),
        ("DNB", "OPS", False, 740, None, False, "held_open", 250, 0),
        ("DIV", "MED", True, 740, None, False, "not_eligible", None, 0),
    ],
)
def test_compensation_matrix(dtype, cause, confirmed, km, arr_delay, group, status, credits, tier):
    c = r.assess_compensation(dtype, cause, confirmed, km, arr_delay, group_booking=group)
    assert (c.status, c.credits_per_passenger, c.tier) == (status, credits, tier)
    assert "MX-CS-003 §3" in c.clauses


def test_care_by_band():
    assert r.assess_care("A", False).voucher_credits == 0
    assert r.assess_care("B", False).voucher_credits == 15
    c = r.assess_care("C", False)
    assert (c.voucher_credits, c.communications, c.tier) == (30, 2, 0)
    d = r.assess_care("D", True)
    assert d.hotel_required and d.transport_required and d.tier == 1
    assert r.assess_care("D", False).tier == 0


def test_escalation():
    assert r.escalation_triggers(10, set()) == []
    assert len(r.escalation_triggers(151, {"UMNR", "MEDA"})) == 3
    assert r.escalate(0, True) == 1
    assert r.escalate(3, True) == 3
    assert r.escalate(2, False) == 2


def test_rebooking_priority_ignores_status_tier():
    from aeroproof.data import Passenger

    def mk(pid, ssr=(), onward=None, chk=None, tier="none"):
        return Passenger("P", pid, "MX1", "d", "Y", tier, tuple(ssr), onward, chk, True, True, 1)

    plat = mk("plat", chk="06:00", tier="Platinum")
    wchr = mk("wchr", ssr=("WCHR",), chk="07:30")
    conn = mk("conn", onward="MX9", chk="07:00")
    late = mk("late", chk="07:20")
    nochk = mk("nochk")
    order = [p.passenger_id for p in sorted([late, plat, nochk, conn, wchr], key=r.rebooking_priority_key)]
    assert order == ["wchr", "conn", "plat", "late", "nochk"]
