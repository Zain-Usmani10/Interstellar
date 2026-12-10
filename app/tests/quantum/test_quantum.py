"""Quantum extension tests. Run with the extension environment:

    .venv-quantum/Scripts/python.exe -m pytest app/tests/quantum

They are skipped in the core's .venv, which does not install PennyLane.
"""
import itertools

import numpy as np
import pytest

pytest.importorskip("pennylane")

from app.quantum.dispatch import (DEFAULT_ORDERS, PENALTY_MARGIN, Order, Route, Shuttle, build_problem,  # noqa: E402
                                  load_routes, starting_fleet)
from app.quantum.qaoa import QaoaConfig, run_qaoa, summarise  # noqa: E402
from app.quantum.qubo import Qubo, all_bit_strings, bits_to_index, brute_force  # noqa: E402
from app.quantum import repetition  # noqa: E402


# ---------------------------------------------------------------- QUBO and Ising

def random_qubo(n, seed):
    rng = np.random.default_rng(seed)
    pairs = {(i, j): float(rng.normal()) for i, j in itertools.combinations(range(n), 2) if rng.random() < 0.6}
    return Qubo(n, rng.normal(size=n), pairs, float(rng.normal()))


@pytest.mark.parametrize("seed", range(5))
def test_ising_form_gives_the_same_energy_for_every_bit_string(seed):
    qubo = random_qubo(5, seed)
    ising = qubo.to_ising()
    for bits in all_bit_strings(5):
        assert ising.energy_of_bits(bits) == pytest.approx(qubo.energy(bits), abs=1e-12)
    assert np.allclose(qubo.energies(all_bit_strings(5)), [qubo.energy(b) for b in all_bit_strings(5)])


def test_brute_force_finds_the_optimum_and_counts_ties():
    # Two variables that each earn 1 but may not both be on: optimum is either one alone (a tie).
    qubo = Qubo(2, np.array([-1.0, -1.0]), {(0, 1): 3.0})
    result = brute_force(qubo)
    assert result.best_energy == -1.0 and result.ties == 2 and result.states_checked == 4
    assert result.best_bits in ((0, 1), (1, 0))


def test_bit_order_matches_the_index_helper():
    for index, bits in enumerate(all_bit_strings(4)):
        assert bits_to_index(bits) == index


def test_quadratic_terms_are_normalised_and_checked():
    qubo = Qubo(3, np.zeros(3), {(2, 0): 1.0, (0, 2): 2.0})
    assert qubo.quadratic == {(0, 2): 3.0}
    with pytest.raises(ValueError):
        Qubo(2, np.zeros(2), {(1, 1): 1.0})


# ---------------------------------------------------------------- dispatch rules

def route(origin, destination, cls, fuel, arrival, objective="least_fuel"):
    return Route(f"{origin}-{destination}-{cls}-{objective}", origin, destination, cls, (objective,),
                 "2027-01-01T00:00:00Z", arrival, 100, fuel)


ROUTES = [
    route("399", "499", "standard", 2000, "2029-09-01T00:00:00Z"),
    route("399", "499", "standard", 9000, "2027-05-01T00:00:00Z", "earliest_arrival"),
    route("399", "499", "long_range", 700, "2029-09-01T00:00:00Z"),
    route("499", "399", "standard", 1900, "2029-07-01T00:00:00Z"),
]
FLEET = [Shuttle("e-std", "Earth Standard", "standard", "399"),
         Shuttle("e-lr", "Earth Long-range", "long_range", "399"),
         Shuttle("m-std", "Mars Standard", "standard", "499"),
         Shuttle("flying", "Somewhere", "standard", None)]


def test_least_fuel_route_unless_a_deadline_forces_the_fast_one():
    problem = build_problem([Order("a", "A", "399", "499", 10),
                             Order("b", "B", "399", "499", 10, "2027-06-01T00:00:00Z")], FLEET, ROUTES, 0.5)
    by = {(c.order_id, c.shuttle_id): c for c in problem.candidates}
    assert by[("a", "e-std")].route.fuel_kg == 2000
    assert by[("b", "e-std")].route.fuel_kg == 9000          # only the fast route arrives in time
    assert ("b", "e-lr") not in by                            # no long-range route arrives in time
    assert by[("a", "e-lr")].net == pytest.approx(10 - 0.5 * 0.7)


def test_conflicts_cover_shared_shuttles_and_shared_orders():
    problem = build_problem([Order("a", "A", "399", "499", 10), Order("b", "B", "399", "499", 9)],
                            FLEET, ROUTES, 0.5)
    q = {(c.order_id, c.shuttle_id): c.qubit for c in problem.candidates}
    pairs = {tuple(sorted(p)) for p in problem.conflicts}
    assert tuple(sorted((q["a", "e-std"], q["a", "e-lr"]))) in pairs      # same order
    assert tuple(sorted((q["a", "e-std"], q["b", "e-std"]))) in pairs     # same shuttle
    assert tuple(sorted((q["a", "e-std"], q["b", "e-lr"]))) not in pairs  # compatible


def test_orders_that_cannot_fly_are_explained_not_dropped_silently():
    problem = build_problem([Order("x", "X", "299", "399", 5), Order("y", "Y", "499", "399", 1),
                             Order("z", "Z", "399", "399", 5)], FLEET, ROUTES, 1.0)
    reasons = {r.order_id: r.reason for r in problem.rejected}
    assert "no shuttle docked" in reasons["x"]
    assert "fuel would cost more" in reasons["y"]
    assert "same planet" in reasons["z"]
    assert problem.candidates == []


@pytest.mark.parametrize("fuel_price", [0.0, 0.3, 0.5, 1.0, 2.0])
def test_the_best_plan_never_breaks_a_rule(fuel_price):
    problem = build_problem(DEFAULT_ORDERS, starting_fleet(), load_routes(), fuel_price)
    best = brute_force(problem.qubo)
    plan = problem.decode(best.best_bits)
    assert plan["valid"] and best.best_energy == pytest.approx(-plan["score"])
    for i, j in problem.conflicts:
        assert problem.qubo.quadratic[(i, j)] == pytest.approx(
            PENALTY_MARGIN * max(problem.candidates[i].net, problem.candidates[j].net))


def test_default_scenario_uses_the_real_catalogue():
    routes = load_routes()
    assert routes and all(r.shuttle_class in ("standard", "long_range") for r in routes)
    problem = build_problem(DEFAULT_ORDERS, starting_fleet(), routes, 0.5)
    assert len(problem.candidates) == 12 and not problem.rejected
    medical = [c for c in problem.candidates if c.order_id == "medical"]
    assert medical and all(c.route.arrival_utc <= "2027-06-01T00:00:00Z" for c in medical)
    assert all("earliest_arrival" in c.route.objectives for c in medical)


# ---------------------------------------------------------------- QAOA

@pytest.fixture(scope="module")
def default_problem():
    return build_problem(DEFAULT_ORDERS, starting_fleet(), load_routes(), 0.5)


@pytest.fixture(scope="module")
def one_layer_result(default_problem):
    qaoa = run_qaoa(default_problem.qubo, QaoaConfig(layers=1, shots=500, seed=7))
    best = brute_force(default_problem.qubo)
    return qaoa, summarise(default_problem.qubo, qaoa, best, default_problem.conflicts, default_problem.decode)


def test_qaoa_lowers_the_expected_cost_while_tuning(one_layer_result):
    qaoa, _ = one_layer_result
    history = qaoa["expected_cost_history"]
    assert min(history) < history[0] and qaoa["circuit"]["gates"] > 0 and qaoa["circuit"]["depth"] > 0


def test_qaoa_answer_matches_checking_every_combination(one_layer_result):
    _, summary = one_layer_result
    assert summary["recommended"]["valid"] and summary["matches_classical_optimum"]


def test_qaoa_beats_blind_guessing(one_layer_result):
    _, summary = one_layer_result
    guess = summary["random_guess"]
    assert summary["optimal_exact_probability"] > 5 * guess["optimal"]
    assert summary["valid_exact_probability"] > 3 * guess["valid"]
    assert summary["chance_best_plan_seen"]["qaoa"] > summary["chance_best_plan_seen"]["random_guessing"]


def test_qaoa_probabilities_add_up_and_samples_are_reproducible(default_problem, one_layer_result):
    qaoa, _ = one_layer_result
    assert qaoa["exact_probabilities"].sum() == pytest.approx(1.0)
    again = run_qaoa(default_problem.qubo, QaoaConfig(layers=1, shots=500, seed=7))
    assert again["counts"] == qaoa["counts"]


def test_qaoa_rejects_bad_settings(default_problem):
    with pytest.raises(ValueError):
        run_qaoa(default_problem.qubo, QaoaConfig(layers=0))


# ---------------------------------------------------------------- bit-flip code

THETA = np.pi / 3           # a superposition that a stray X visibly damages


@pytest.mark.parametrize("qubit", [0, 1, 2])
def test_one_bit_flip_is_found_and_undone(qubit):
    result = repetition.run(repetition.RunRequest(THETA, (qubit,)))
    assert result["points_at_qubit"] == qubit and result["syndrome_certain"]
    assert result["recovered"] and result["fpga_vote"]["correct"]
    assert result["unprotected_fidelity"] < 0.9


@pytest.mark.parametrize("flips", [(0, 1), (1, 2), (0, 1, 2)])
def test_two_or_three_flips_defeat_the_code_like_the_vote(flips):
    result = repetition.run(repetition.RunRequest(THETA, flips))
    assert not result["recovered"] and not result["fpga_vote"]["correct"]


def test_no_error_means_no_syndrome():
    result = repetition.run(repetition.RunRequest(THETA))
    assert result["syndrome"] == [0, 0] and result["recovered"] and result["points_at_qubit"] is None


def test_a_phase_flip_is_not_corrected():
    result = repetition.run(repetition.RunRequest(np.pi / 2, (), (1,)))
    assert not result["recovered"] and result["syndrome"] == [0, 0]


def test_noise_sweep_matches_the_triple_vote_formula():
    data = repetition.sweep(11)
    assert np.allclose(data["quantum_code"], data["fpga_triple_vote"], atol=1e-6)
    assert all(v < p for p, v in zip(data["p"][1:-1], data["quantum_code"][1:-1]))


def test_bad_flip_requests_are_refused():
    with pytest.raises(ValueError):
        repetition.run(repetition.RunRequest(THETA, (3,)))
    with pytest.raises(ValueError):
        repetition.run(repetition.RunRequest(THETA, (1, 1)))


# ---------------------------------------------------------------- service

def test_service_endpoints(monkeypatch):
    from fastapi.testclient import TestClient
    from app.quantum import service
    monkeypatch.setattr(service, "CORE_URL", "http://127.0.0.1:9")          # nothing listens there
    client = TestClient(service.create_app())
    assert client.get("/quantum/health").json()["ok"]
    scenario = client.get("/quantum/dispatch/scenario").json()
    assert scenario["fleet_source"].startswith("starting fleet") and len(scenario["orders"]) == len(DEFAULT_ORDERS)
    solved = client.post("/quantum/dispatch/solve", json={"layers": 1, "shots": 300}).json()
    assert solved["problem"]["qubits"] == 12 and solved["classical"]["combinations"] == 4096
    assert solved["comparison"]["recommended"]["valid"]
    assert "counts" not in solved["quantum"]
    run = client.post("/quantum/repetition/run", json={"bit_flips": [2]}).json()
    assert run["recovered"] and run["points_at_qubit"] == 2
    assert client.post("/quantum/repetition/run", json={"bit_flips": [7]}).status_code == 422
    assert client.get("/quantum/repetition/sweep", params={"points": 2}).status_code == 422
    bad = client.post("/quantum/dispatch/solve", json={"orders": [{"id": "x", "cargo": "X", "origin_body_id": "1",
                                                                   "destination_body_id": "399", "value": 3}]})
    assert bad.status_code == 422
