"""Loaders for the synthetic operational data and disruption scenarios."""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass, field
from pathlib import Path

from .config import REPO_ROOT

SYNTHETIC_DIR = REPO_ROOT / "data" / "synthetic"
SCENARIO_DIR = REPO_ROOT / "data" / "scenarios"

SPECIAL_ASSISTANCE_CODES = {"WCHR", "WCHS", "WCHC", "UMNR", "INFT", "MEDA", "DPNA", "BLND", "DEAF"}


@dataclass(frozen=True)
class Flight:
    flight_number: str
    date: str
    origin: str
    destination: str
    std_local: str
    sta_local: str
    distance_km: int
    aircraft_type: str
    seats: int
    booked: int
    status: str


@dataclass(frozen=True)
class Passenger:
    pnr: str
    passenger_id: str
    flight_number: str
    date: str
    cabin: str
    status_tier: str
    ssr_codes: tuple[str, ...]
    onward_flight: str | None
    checked_in_at: str | None
    contact_sms: bool
    contact_email: bool
    group_size: int

    @property
    def needs_special_assistance(self) -> bool:
        return any(c in SPECIAL_ASSISTANCE_CODES for c in self.ssr_codes)

    @property
    def is_group(self) -> bool:
        return self.group_size >= 10


@dataclass(frozen=True)
class DisruptionEvent:
    flight_number: str
    date: str
    disruption_type: str  # DLY | CNX | DIV | DNB | MCX
    cause_category: str  # TECH | CREW | OPS | WX | ATC | SEC | STRK | MED
    cause_confirmed: bool
    reported_at_local: str
    estimated_departure_local: str | None = None
    notes: str = ""
    seats_available_after_swap: int | None = None
    spare_aircraft_available: bool | None = None
    replacement_crew_available: bool | None = None
    next_mx_departure: str | None = None  # "YYYY-MM-DD HH:MM" of the next MX flight on the route
    next_mx_seats_free: int | None = None


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    title: str
    event: DisruptionEvent
    expected_behaviour: list[str] = field(default_factory=list)
    path: Path | None = None


def load_flights(path: Path = SYNTHETIC_DIR / "flights.csv") -> list[Flight]:
    with path.open(newline="", encoding="utf-8") as fh:
        return [
            Flight(
                flight_number=r["flight_number"],
                date=r["date"],
                origin=r["origin"],
                destination=r["destination"],
                std_local=r["std_local"],
                sta_local=r["sta_local"],
                distance_km=int(r["distance_km"]),
                aircraft_type=r["aircraft_type"],
                seats=int(r["seats"]),
                booked=int(r["booked"]),
                status=r["status"],
            )
            for r in csv.DictReader(fh)
        ]


def load_passengers(path: Path = SYNTHETIC_DIR / "passengers.csv") -> list[Passenger]:
    with path.open(newline="", encoding="utf-8") as fh:
        out = []
        for r in csv.DictReader(fh):
            out.append(
                Passenger(
                    pnr=r["pnr"],
                    passenger_id=r["passenger_id"],
                    flight_number=r["flight_number"],
                    date=r["date"],
                    cabin=r["cabin"],
                    status_tier=r["status_tier"],
                    ssr_codes=tuple(c for c in r["ssr_codes"].split("|") if c),
                    onward_flight=r["onward_flight"] or None,
                    checked_in_at=r["checked_in_at"] or None,
                    contact_sms=r["contact_sms"].lower() == "yes",
                    contact_email=r["contact_email"].lower() == "yes",
                    group_size=int(r["group_size"] or 1),
                )
            )
        return out


def find_flight(flights: list[Flight], flight_number: str, date: str) -> Flight | None:
    return next((f for f in flights if f.flight_number == flight_number and f.date == date), None)


def passengers_on(passengers: list[Passenger], flight_number: str, date: str) -> list[Passenger]:
    return [p for p in passengers if p.flight_number == flight_number and p.date == date]


def load_scenario(path: Path) -> Scenario:
    raw = json.loads(path.read_text(encoding="utf-8"))
    ev = raw["event"]
    event = DisruptionEvent(
        flight_number=ev["flight_number"],
        date=ev["date"],
        disruption_type=ev["disruption_type"],
        cause_category=ev["cause_category"],
        cause_confirmed=bool(ev.get("cause_confirmed", False)),
        reported_at_local=ev["reported_at_local"],
        estimated_departure_local=ev.get("estimated_departure_local"),
        notes=ev.get("notes", ""),
        seats_available_after_swap=ev.get("seats_available_after_swap"),
        spare_aircraft_available=ev.get("spare_aircraft_available"),
        replacement_crew_available=ev.get("replacement_crew_available"),
        next_mx_departure=ev.get("next_mx_departure"),
        next_mx_seats_free=ev.get("next_mx_seats_free"),
    )
    return Scenario(
        scenario_id=raw["scenario_id"],
        title=raw["title"],
        event=event,
        expected_behaviour=list(raw.get("expected_behaviour", [])),
        path=path,
    )


def list_scenarios(directory: Path = SCENARIO_DIR) -> list[Path]:
    return sorted(directory.glob("scn-*.json"))
