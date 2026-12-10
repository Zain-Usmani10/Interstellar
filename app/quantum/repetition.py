"""The 3-qubit bit-flip code next to the FPGA's triple-copy vote.

The FPGA keeps its critical values three times and takes a majority vote (triple modular
redundancy). One corrupted copy is outvoted; two corrupted copies win the vote and the
answer is wrong. Switches SW0 and SW1 on the board demonstrate exactly that.

The bit-flip code is the quantum version of the same idea, with one twist: you may not read
the qubits to compare them, because measuring a superposition destroys it. Instead two helper
qubits (ancillas) record only the *parities* q0 xor q1 and q1 xor q2, the "syndrome". The
syndrome says which qubit flipped without revealing the stored value, and the flip is undone.

Honest limits: this code corrects one bit flip (an X error). Two flips defeat it, just as two
corrupted copies defeat the FPGA's vote. It does nothing against phase flips (Z errors); full
quantum error correction combines bit-flip and phase-flip protection (e.g. Shor's 9-qubit code).

Wires: 0, 1, 2 hold the logical qubit; 3, 4 are the syndrome ancillas.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pennylane as qml

DATA = (0, 1, 2)
ANCILLAS = (3, 4)
# Syndrome (q0^q1, q1^q2) -> which data qubit to flip back.
SYNDROME_TABLE = {(0, 0): None, (1, 0): 0, (1, 1): 1, (0, 1): 2}


def _encode(theta: float) -> None:
    qml.RY(theta, wires=0)                     # logical state cos(theta/2)|0> + sin(theta/2)|1>
    qml.CNOT(wires=[0, 1])
    qml.CNOT(wires=[0, 2])                     # -> cos|000> + sin|111>: three "copies" in one state


def _syndrome_and_correct() -> None:
    qml.CNOT(wires=[0, 3]); qml.CNOT(wires=[1, 3])      # ancilla 3 = q0 xor q1
    qml.CNOT(wires=[1, 4]); qml.CNOT(wires=[2, 4])      # ancilla 4 = q1 xor q2
    # Coherent correction (no mid-circuit measurement): flip the qubit the syndrome points at.
    qml.MultiControlledX(wires=[3, 4, 0], control_values=[1, 0])
    qml.MultiControlledX(wires=[3, 4, 1], control_values=[1, 1])
    qml.MultiControlledX(wires=[3, 4, 2], control_values=[0, 1])


def _decode() -> None:
    qml.CNOT(wires=[0, 2])
    qml.CNOT(wires=[0, 1])


def _ideal_state(theta: float) -> np.ndarray:
    return np.array([np.cos(theta / 2), np.sin(theta / 2)])


def _fidelity(rho: np.ndarray, psi: np.ndarray) -> float:
    return float(np.clip(np.real(np.conj(psi) @ rho @ psi), 0.0, 1.0))


_device = qml.device("default.mixed", wires=5)


@qml.qnode(_device)
def _protected(theta, bit_flips, phase_flips):
    _encode(theta)
    for w in bit_flips:
        qml.PauliX(wires=w)
    for w in phase_flips:
        qml.PauliZ(wires=w)
    _syndrome_and_correct()
    _decode()
    return qml.density_matrix(wires=0), qml.probs(wires=list(ANCILLAS))


_single = qml.device("default.mixed", wires=1)


@qml.qnode(_single)
def _unprotected(theta, bit_flip, phase_flip):
    qml.RY(theta, wires=0)
    if bit_flip:
        qml.PauliX(wires=0)
    if phase_flip:
        qml.PauliZ(wires=0)
    return qml.density_matrix(wires=0)


@dataclass(frozen=True)
class RunRequest:
    theta: float = np.pi / 3
    bit_flips: tuple[int, ...] = ()
    phase_flips: tuple[int, ...] = ()

    def check(self) -> None:
        for name, wires in (("bit_flips", self.bit_flips), ("phase_flips", self.phase_flips)):
            if len(set(wires)) != len(wires) or not all(w in DATA for w in wires):
                raise ValueError(f"{name} must be distinct data qubits from {DATA}")
        if not np.isfinite(self.theta):
            raise ValueError("theta must be finite")


def majority_vote(stored_bit: int, flipped_copies) -> dict:
    """What the FPGA's voter does with three copies of one bit."""
    copies = [stored_bit ^ (1 if i in flipped_copies else 0) for i in range(3)]
    voted = 1 if sum(copies) >= 2 else 0
    return {"copies": copies, "voted": voted, "correct": voted == stored_bit}


def run(request: RunRequest) -> dict:
    """One shot of the code with the chosen errors, next to the triple-copy vote."""
    request.check()
    rho, syndrome_probs = _protected(request.theta, list(request.bit_flips), list(request.phase_flips))
    rho = np.asarray(rho)
    psi = _ideal_state(request.theta)
    index = int(np.argmax(syndrome_probs))
    syndrome = (index >> 1 & 1, index & 1)
    # Without the code the value lives on one qubit, and that qubit takes the hit.
    plain = np.asarray(_unprotected(request.theta, bool(request.bit_flips), bool(request.phase_flips)))
    fidelity = _fidelity(rho, psi)
    drawing = qml.draw(_protected, decimals=2)(request.theta, list(request.bit_flips), list(request.phase_flips))
    return {
        "theta": float(request.theta),
        "stored_state": {"amplitude_0": float(psi[0]), "amplitude_1": float(psi[1])},
        "bit_flips": list(request.bit_flips),
        "phase_flips": list(request.phase_flips),
        "syndrome": list(syndrome),
        "syndrome_certain": bool(np.isclose(np.max(syndrome_probs), 1.0)),
        "points_at_qubit": SYNDROME_TABLE[syndrome],
        "protected_fidelity": fidelity,
        "recovered": bool(fidelity > 0.999),
        "unprotected_fidelity": _fidelity(plain, psi),
        "fpga_vote": majority_vote(1, set(request.bit_flips)),
        "circuit": drawing,
        "toolkit": f"PennyLane {qml.__version__}",
        "device": "default.mixed (density matrix, this laptop)",
    }


_noisy_device = qml.device("default.mixed", wires=5)


@qml.qnode(_noisy_device)
def _noisy(theta, p):
    _encode(theta)
    for w in DATA:
        qml.BitFlip(p, wires=w)                # each qubit flips independently with probability p
    _syndrome_and_correct()
    _decode()
    return qml.density_matrix(wires=0)


def sweep(points: int = 21, theta: float = 0.0) -> dict:
    """Failure rate against flip probability: no protection, FPGA vote, quantum code.

    With theta = 0 the stored value is a plain |0>, so "failure" means reading 1. The quantum
    curve is computed by the circuit; the other two are the textbook formulas p and 3p^2 - 2p^3.
    """
    if not 3 <= points <= 201:
        raise ValueError("points must be 3..201")
    psi = _ideal_state(theta)
    ps = np.linspace(0.0, 0.5, points)
    quantum = [1.0 - _fidelity(np.asarray(_noisy(theta, float(p))), psi) for p in ps]
    return {
        "p": [float(p) for p in ps],
        "unprotected": [float(p) for p in ps],
        "fpga_triple_vote": [float(3 * p**2 - 2 * p**3) for p in ps],
        "quantum_code": [float(q) for q in quantum],
        "theta": float(theta),
        "note": "Below p = 0.5 both three-copy schemes fail less often than one copy. "
                "For bit flips alone the quantum code matches the classical vote; its extra power "
                "is that it protects a superposition without ever reading it.",
    }
