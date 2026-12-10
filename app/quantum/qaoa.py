"""QAOA (Quantum Approximate Optimisation Algorithm) on PennyLane.

How it works, in short:
  1. Put every qubit in an equal superposition: every possible plan at once.
  2. Repeat p times: a "cost" step that turns each plan's phase by an amount set by its score
     (Z and ZZ rotations built from the Ising form of the problem), then a "mixer" step
     (X rotations) that lets amplitude flow between plans.
  3. Tune the 2p angles so the measured average cost is as low as possible. The cost is
     measured as an expectation of Pauli Z terms, the way it would be on real hardware, and a
     classical optimiser (COBYLA, no gradients) adjusts the angles between circuit runs.
  4. Measure the qubits many times (shots). Good plans come out far more often than chance.

The circuit runs on PennyLane's `default.qubit` state-vector device on this laptop.
"""
from __future__ import annotations

import time
from collections import Counter
from dataclasses import dataclass

import numpy as np
import pennylane as qml
from scipy.optimize import minimize

from .qubo import BruteForceResult, Qubo, all_bit_strings, bits_to_index


@dataclass(frozen=True)
class QaoaConfig:
    layers: int = 2
    evaluations: int = 80                   # circuit runs the optimiser may use per layer
    shots: int = 500
    seed: int = 7
    ramps: tuple[float, ...] = (0.3, 0.5, 0.7, 0.9, 1.2)   # starting schedules; the best one is refined

    def check(self) -> None:
        if not 1 <= self.layers <= 5:
            raise ValueError("layers must be 1..5")
        if not 10 <= self.evaluations <= 1000:
            raise ValueError("evaluations must be 10..1000")
        if not 100 <= self.shots <= 100_000:
            raise ValueError("shots must be 100..100000")


def cost_hamiltonian(qubo: Qubo):
    """Ising Hamiltonian scaled to coefficients in [-1, 1]; returns (H, scale, offset)."""
    ising = qubo.to_ising()
    scale = ising.scale()
    coeffs, ops = [], []
    for i, h in enumerate(ising.h):
        if h != 0:
            coeffs.append(float(h) / scale)
            ops.append(qml.Z(i))
    for (i, j), value in sorted(ising.coupling.items()):
        coeffs.append(float(value) / scale)
        ops.append(qml.Z(i) @ qml.Z(j))
    return qml.Hamiltonian(coeffs, ops), ising, scale


def _layers(params, ising, scale, n):
    """The QAOA circuit body: superposition, then p rounds of cost and mixer."""
    gammas, betas = params[0], params[1]
    for wire in range(n):
        qml.Hadamard(wires=wire)
    for gamma, beta in zip(gammas, betas):
        for i, h in enumerate(ising.h):
            if h != 0:
                qml.RZ(2 * gamma * h / scale, wires=i)          # exp(-i gamma h Z)
        for (i, j), value in sorted(ising.coupling.items()):
            qml.IsingZZ(2 * gamma * value / scale, wires=[i, j])   # exp(-i gamma J ZZ)
        for wire in range(n):
            qml.RX(2 * beta, wires=wire)                       # exp(-i beta X)


def run_qaoa(qubo: Qubo, config: QaoaConfig = QaoaConfig()) -> dict:
    config.check()
    n = qubo.n
    if n < 1:
        raise ValueError("the problem has no variables")
    hamiltonian, ising, scale = cost_hamiltonian(qubo)

    analytic = qml.device("default.qubit", wires=n)

    @qml.qnode(analytic, diff_method=None)
    def expected_cost(params):
        _layers(params, ising, scale, n)
        return qml.expval(hamiltonian)

    @qml.qnode(analytic, diff_method=None)
    def probabilities(params):
        _layers(params, ising, scale, n)
        return qml.probs(wires=range(n))

    sampler_device = qml.device("default.qubit", wires=n, seed=config.seed)

    @qml.qnode(sampler_device, diff_method=None)
    def measure(params):
        _layers(params, ising, scale, n)
        return qml.sample(wires=range(n))

    def to_energy(value: float) -> float:
        return float(value) * scale + ising.offset

    p = config.layers
    fractions = (np.arange(p) + 0.5) / p

    def schedule(ramp: float) -> np.ndarray:
        # "Linear ramp" start: gamma grows and beta shrinks layer by layer, like a slow anneal.
        return np.array([ramp * fractions, ramp * (1 - fractions)])

    started = time.perf_counter()
    history: list[float] = []

    def objective(flat: np.ndarray) -> float:
        value = float(expected_cost(flat.reshape(2, p)))
        history.append(to_energy(value))
        return value

    ramp = min(config.ramps, key=lambda r: objective(schedule(r).ravel()))
    result = minimize(objective, schedule(ramp).ravel(), method="COBYLA",
                      options={"maxiter": config.evaluations * p, "rhobeg": 0.15})
    best = {"params": result.x.reshape(2, p), "history": history, "ramp": ramp}
    optimise_s = time.perf_counter() - started

    params = best["params"]
    started = time.perf_counter()
    samples = np.asarray(qml.set_shots(measure, shots=config.shots)(params), dtype=int).reshape(config.shots, n)
    sample_s = time.perf_counter() - started
    exact = np.asarray(probabilities(params), dtype=float)

    counts = Counter(tuple(int(b) for b in row) for row in samples)
    specs = qml.specs(expected_cost)(params).resources
    return {
        "toolkit": f"PennyLane {qml.__version__}",
        "device": "default.qubit (state vector, this laptop)",
        "qubits": n,
        "layers": config.layers,
        "shots": config.shots,
        "seed": config.seed,
        "angles": {"gamma": [float(g) for g in params[0]], "beta": [float(b) for b in params[1]]},
        "start_schedule": best["ramp"],
        "expected_cost_history": [round(v, 6) for v in best["history"]],
        "circuit_runs_while_tuning": len(best["history"]),
        "counts": counts,
        "exact_probabilities": exact,
        "circuit": {"gates": int(specs.num_gates), "depth": int(specs.depth),
                    "gate_counts": {k: int(v) for k, v in specs.gate_counts.items()},
                    "hamiltonian_terms": len(hamiltonian.operands) if hasattr(hamiltonian, "operands") else None},
        "timing_s": {"optimise": round(optimise_s, 3), "sample": round(sample_s, 3)},
    }


def summarise(qubo: Qubo, qaoa: dict, brute: BruteForceResult, conflicts, decode, top: int = 12) -> dict:
    """Compare the sampled answers with the classical optimum. decode(bits) describes a plan."""
    shots = qaoa["shots"]
    counts: Counter = qaoa["counts"]
    exact = qaoa["exact_probabilities"]
    optimal = np.isclose(brute.energies, brute.best_energy, rtol=0, atol=1e-9)

    ranked = []
    for bits, hits in counts.most_common():
        index = bits_to_index(bits)
        ranked.append({"bits": "".join(map(str, bits)), "shots": hits, "frequency": hits / shots,
                       "exact_probability": float(exact[index]), "energy": round(float(brute.energies[index]), 6),
                       "is_optimal": bool(optimal[index]), **decode(bits)})
    valid = [r for r in ranked if r["valid"]]
    recommended = min(valid, key=lambda r: r["energy"]) if valid else None

    # The same questions asked of blind guessing, for comparison.
    every = all_bit_strings(qubo.n)
    valid_mask = np.ones(len(every), dtype=bool)
    for i, j in conflicts:
        valid_mask &= ~((every[:, i] == 1) & (every[:, j] == 1))
    return {
        "top": ranked[:top],
        "distinct_answers_seen": len(ranked),
        "recommended": recommended,
        "matches_classical_optimum": bool(recommended and recommended["is_optimal"]),
        "optimal_frequency": sum(r["shots"] for r in ranked if r["is_optimal"]) / shots,
        "optimal_exact_probability": float(exact[optimal].sum()),
        "valid_frequency": sum(r["shots"] for r in valid) / shots,
        "valid_exact_probability": float(exact[valid_mask].sum()),
        "random_guess": {"optimal": float(optimal.mean()), "valid": float(valid_mask.mean())},
        # The fair question: with this many measurements, how likely is the best plan to show up at
        # least once? Asked of the circuit and of blind guessing with the same number of tries.
        "chance_best_plan_seen": {
            "qaoa": 1.0 - (1.0 - float(exact[optimal].sum())) ** shots,
            "random_guessing": 1.0 - (1.0 - float(optimal.mean())) ** shots,
        },
    }
