"""Binary optimisation problems in the two forms a quantum optimiser needs.

QUBO (what the problem owner writes):   E(x) = c + sum_i a_i x_i + sum_{i<j} b_ij x_i x_j,   x_i in {0, 1}
Ising (what a qubit register measures): E(z) = k + sum_i h_i z_i + sum_{i<j} J_ij z_i z_j,  z_i in {+1, -1}

Qubit convention: measuring |0> gives z = +1 and means x = 0; |1> gives z = -1 and means x = 1,
so x = (1 - z) / 2. Both forms give the same energy for every bit string (tested).

`brute_force` checks every bit string. It is the classical reference the quantum answer is
compared with, and it is only possible because these problems are small.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass, field

import numpy as np

MAX_BRUTE_FORCE_VARIABLES = 22


@dataclass
class Qubo:
    """Minimise c + a.x + sum_{i<j} b_ij x_i x_j over bit vectors x."""

    n: int
    linear: np.ndarray                                  # a_i, shape (n,)
    quadratic: dict[tuple[int, int], float] = field(default_factory=dict)   # (i, j), i < j -> b_ij
    constant: float = 0.0

    def __post_init__(self) -> None:
        self.linear = np.asarray(self.linear, dtype=float)
        if self.linear.shape != (self.n,):
            raise ValueError("linear terms must have one entry per variable")
        clean: dict[tuple[int, int], float] = {}
        for (i, j), value in self.quadratic.items():
            if i == j or not (0 <= i < self.n and 0 <= j < self.n):
                raise ValueError(f"bad quadratic pair {(i, j)}")
            key = (min(i, j), max(i, j))
            clean[key] = clean.get(key, 0.0) + float(value)
        self.quadratic = {k: v for k, v in clean.items() if v != 0.0}

    def energy(self, bits) -> float:
        x = np.asarray(bits, dtype=float)
        total = self.constant + float(self.linear @ x)
        for (i, j), b in self.quadratic.items():
            total += b * x[i] * x[j]
        return total

    def energies(self, bit_matrix: np.ndarray) -> np.ndarray:
        """Energies of many bit strings at once; bit_matrix has shape (m, n)."""
        x = np.asarray(bit_matrix, dtype=float)
        total = self.constant + x @ self.linear
        for (i, j), b in self.quadratic.items():
            total = total + b * x[:, i] * x[:, j]
        return total

    def to_ising(self) -> "Ising":
        h = -self.linear / 2.0
        coupling: dict[tuple[int, int], float] = {}
        offset = self.constant + float(self.linear.sum()) / 2.0
        for (i, j), b in self.quadratic.items():
            coupling[(i, j)] = b / 4.0
            h[i] -= b / 4.0
            h[j] -= b / 4.0
            offset += b / 4.0
        return Ising(self.n, h, coupling, offset)


@dataclass
class Ising:
    """E(z) = offset + sum_i h_i z_i + sum_{i<j} J_ij z_i z_j with z_i = +1 for |0>, -1 for |1>."""

    n: int
    h: np.ndarray
    coupling: dict[tuple[int, int], float]
    offset: float

    def energy_of_bits(self, bits) -> float:
        z = 1.0 - 2.0 * np.asarray(bits, dtype=float)
        total = self.offset + float(self.h @ z)
        for (i, j), value in self.coupling.items():
            total += value * z[i] * z[j]
        return total

    def scale(self) -> float:
        """Largest coefficient: dividing by it keeps circuit angles in a sensible range."""
        values = [abs(v) for v in self.h] + [abs(v) for v in self.coupling.values()]
        return max(values) if values and max(values) > 0 else 1.0


@dataclass(frozen=True)
class BruteForceResult:
    best_bits: tuple[int, ...]
    best_energy: float
    states_checked: int
    ties: int                     # how many bit strings share the best energy
    energies: np.ndarray          # energy of every bit string, index = bits read with variable 0 first


def all_bit_strings(n: int) -> np.ndarray:
    """Every bit string of length n, variable 0 first, in the order |00..0>, |00..1>, ... of qubit 0 first."""
    if n > MAX_BRUTE_FORCE_VARIABLES:
        raise ValueError(f"brute force limited to {MAX_BRUTE_FORCE_VARIABLES} variables")
    return np.array(list(itertools.product((0, 1), repeat=n)), dtype=np.int8)


def brute_force(qubo: Qubo) -> BruteForceResult:
    bits = all_bit_strings(qubo.n)
    energies = qubo.energies(bits)
    best = int(np.argmin(energies))
    best_energy = float(energies[best])
    ties = int(np.sum(np.isclose(energies, best_energy, rtol=0, atol=1e-9)))
    return BruteForceResult(tuple(int(b) for b in bits[best]), best_energy, len(bits), ties, energies)


def bits_to_index(bits) -> int:
    """Position of a bit string in `all_bit_strings` order (variable 0 is the most significant bit)."""
    index = 0
    for b in bits:
        index = (index << 1) | int(b)
    return index
