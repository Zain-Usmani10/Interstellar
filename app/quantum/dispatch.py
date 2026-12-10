"""Cargo dispatch: which flights should this launch window fly?

The situation: cargo orders are waiting at several planets, each worth some priority points.
Shuttles are docked at planets. A shuttle can fly one order this window and an order needs
one shuttle. Fuel costs points. Pick the set of flights with the best total.

Every number comes from the app's own data: routes, dates, trip lengths and fuel from the
validated NASA route catalogue (`app/data/plans/`), shuttles and where they are docked from
the fleet. Each (order, shuttle) pair that can legally fly becomes one qubit:

  * the shuttle must be docked at the order's origin,
  * the catalogue must hold a route for that origin, destination and shuttle class,
  * if the order has a deadline, the route must arrive by it. Among the routes that qualify
    the one with the least fuel is used.

Objective (minimised): sum over chosen flights of  fuel_price * fuel_tonnes - value,
plus a penalty for any two chosen flights that need the same shuttle or serve the same
order. That is a weighted maximum independent set on the "conflict graph", a standard QUBO.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .qubo import Qubo

APP_DIR = Path(__file__).resolve().parents[1]
PLANS_DIR = APP_DIR / "data" / "plans"
INITIAL_FLEET = APP_DIR / "backend" / "fleet" / "initial_fleet.json"
BODY_NAMES = {"199": "Mercury", "299": "Venus", "399": "Earth", "499": "Mars",
              "599": "Jupiter", "699": "Saturn", "799": "Uranus", "899": "Neptune"}
CLASS_LABELS = {"standard": "Standard shuttle", "long_range": "Long-range shuttle"}
MAX_QUBITS = 16
PENALTY_MARGIN = 1.5


def shuttle_class_of_plan(plan: dict) -> str:
    """Same rule as the backend's fleet (app/backend/runtime/mission.py): Isp >= 900 s is long range."""
    return "long_range" if plan["vehicle"]["isp_s"] >= 900 else "standard"


@dataclass(frozen=True)
class Route:
    plan_id: str
    origin_body_id: str
    destination_body_id: str
    shuttle_class: str
    objectives: tuple[str, ...]
    departure_utc: str
    arrival_utc: str
    trip_days: int
    fuel_kg: float


@dataclass(frozen=True)
class Order:
    id: str
    cargo: str
    origin_body_id: str
    destination_body_id: str
    value: float
    deadline_utc: str | None = None


@dataclass(frozen=True)
class Shuttle:
    id: str
    name: str
    shuttle_class: str
    docked_at: str | None          # body id, or None when in flight or lost


@dataclass(frozen=True)
class Candidate:
    qubit: int
    order_id: str
    cargo: str
    shuttle_id: str
    shuttle_name: str
    shuttle_class: str
    route: Route
    value: float
    fuel_tonnes: float
    net: float                     # value - fuel cost: what choosing this flight adds to the score


@dataclass(frozen=True)
class Rejected:
    order_id: str
    reason: str


@dataclass
class DispatchProblem:
    candidates: list[Candidate]
    conflicts: list[tuple[int, int]]
    rejected: list[Rejected]
    fuel_price: float
    penalty: float                 # largest rule-break penalty used
    qubo: Qubo

    def decode(self, bits) -> dict:
        """What a bit string means: flights chosen, rule breaks, score."""
        chosen = [c for c, b in zip(self.candidates, bits) if int(b)]
        broken = [(i, j) for i, j in self.conflicts if int(bits[i]) and int(bits[j])]
        return {
            "flights": [c.qubit for c in chosen],
            "valid": not broken,
            "conflicts": broken,
            "value": round(sum(c.value for c in chosen), 6),
            "fuel_tonnes": round(sum(c.fuel_tonnes for c in chosen), 6),
            "score": round(sum(c.net for c in chosen), 6),
        }

    def to_json(self) -> dict:
        return {
            "fuel_price": self.fuel_price,
            "penalty": self.penalty,
            "qubits": len(self.candidates),
            "candidates": [{**asdict(c), "route": asdict(c.route),
                            "origin": BODY_NAMES[c.route.origin_body_id],
                            "destination": BODY_NAMES[c.route.destination_body_id],
                            "shuttle_label": CLASS_LABELS[c.shuttle_class]} for c in self.candidates],
            "conflicts": [list(pair) for pair in self.conflicts],
            "rejected": [asdict(r) for r in self.rejected],
        }


def load_routes(plans_dir: Path = PLANS_DIR) -> list[Route]:
    """Validated NASA-based routes from the catalogue. Synthetic test plans are left out."""
    routes = []
    for path in sorted(Path(plans_dir).glob("*.json")):
        plan = json.loads(path.read_text(encoding="utf-8"))
        if plan.get("data_mode") != "nasa_cached":
            continue
        routes.append(Route(
            plan_id=plan["plan_id"], origin_body_id=plan["origin_body_id"],
            destination_body_id=plan["destination_body_id"], shuttle_class=shuttle_class_of_plan(plan),
            objectives=tuple(plan["objectives_won"]), departure_utc=plan["departure"]["utc"],
            arrival_utc=plan["arrival"]["utc"], trip_days=int(round(plan["tof_s"] / 86400.0)),
            fuel_kg=float(plan["masses"]["propellant_required_kg"])))
    return routes


def fleet_from_api(body: dict) -> list[Shuttle]:
    """Shuttles from the backend's GET /api/v1/fleet."""
    return [Shuttle(s["id"], s["name"], s["class"],
                    s["location"]["body_id"] if s["location"]["kind"] == "docked" else None)
            for s in body["shuttles"]]


def starting_fleet(path: Path = INITIAL_FLEET) -> list[Shuttle]:
    """The fleet every new game starts with, for when the backend is not running."""
    return [Shuttle(s["id"], s["name"], s["class"], s["body_id"])
            for s in json.loads(Path(path).read_text(encoding="utf-8"))]


DEFAULT_ORDERS = (
    Order("medical", "Medical supplies", "399", "499", 10, "2027-06-01T00:00:00Z"),
    Order("water", "Water recyclers", "399", "499", 9),
    Order("sensors", "Cloud-station sensors", "399", "299", 6),
    Order("probe", "Probe parts", "399", "599", 7),
    Order("rocks", "Rock samples", "499", "399", 8),
    Order("habitat", "Habitat modules", "499", "299", 4),
    Order("gases", "Atmosphere gases", "299", "499", 5),
    Order("arrays", "Solar arrays", "199", "399", 6),
    Order("helium", "Helium-3", "599", "399", 8),
)


def build_problem(orders, fleet, routes, fuel_price: float = 0.5) -> DispatchProblem:
    """Turn orders, shuttles and routes into qubits, conflicts and a QUBO.

    fuel_price is in priority points per tonne of propellant.
    """
    if not np.isfinite(fuel_price) or fuel_price < 0:
        raise ValueError("fuel_price must be a finite number >= 0")
    ids = [o.id for o in orders]
    if len(set(ids)) != len(ids):
        raise ValueError("order ids must be unique")

    candidates: list[Candidate] = []
    rejected: list[Rejected] = []
    for order in orders:
        if order.origin_body_id == order.destination_body_id:
            rejected.append(Rejected(order.id, "origin and destination are the same planet"))
            continue
        here = [s for s in fleet if s.docked_at == order.origin_body_id]
        if not here:
            rejected.append(Rejected(order.id, f"no shuttle docked at {BODY_NAMES[order.origin_body_id]}"))
            continue
        found_any = False
        for shuttle in here:
            options = [r for r in routes if r.origin_body_id == order.origin_body_id
                       and r.destination_body_id == order.destination_body_id
                       and r.shuttle_class == shuttle.shuttle_class]
            if not options:
                continue
            if order.deadline_utc:
                options = [r for r in options if r.arrival_utc <= order.deadline_utc]
                if not options:
                    continue
            route = min(options, key=lambda r: (r.fuel_kg, r.arrival_utc))
            fuel_t = route.fuel_kg / 1000.0
            net = order.value - fuel_price * fuel_t
            found_any = True
            if net <= 0:
                rejected.append(Rejected(order.id, f"{shuttle.name}: fuel would cost more than the order is worth"))
                continue
            candidates.append(Candidate(len(candidates), order.id, order.cargo, shuttle.id, shuttle.name,
                                        shuttle.shuttle_class, route, float(order.value), fuel_t, net))
        if not found_any:
            why = "no route in the catalogue for the shuttles docked there"
            if order.deadline_utc:
                why += " that arrives by the deadline"
            rejected.append(Rejected(order.id, why))

    if len(candidates) > MAX_QUBITS:
        raise ValueError(f"{len(candidates)} possible flights; at most {MAX_QUBITS} qubits are allowed here")

    conflicts = [(a.qubit, b.qubit) for i, a in enumerate(candidates) for b in candidates[i + 1:]
                 if a.order_id == b.order_id or a.shuttle_id == b.shuttle_id]
    # A rule break between flights i and j costs more than either flight earns, so dropping one
    # of them always improves a plan: the best plan can never break a rule. Keeping the penalty
    # this small (instead of one huge number) leaves the real score differences visible to QAOA.
    weights = {(i, j): PENALTY_MARGIN * max(candidates[i].net, candidates[j].net) for i, j in conflicts}
    qubo = Qubo(len(candidates), np.array([-c.net for c in candidates]), weights)
    penalty = max(weights.values(), default=0.0)
    return DispatchProblem(candidates, conflicts, rejected, fuel_price, penalty, qubo)
