# Quantum extensions

Two tools that run real quantum circuits on this laptop with **PennyLane** (Xanadu). Both open
from the **Quantum lab** button in the app. They are optional: the core app, the FPGA and the
wire protocol do not depend on them.

## 1. Cargo dispatch with QAOA

**The question.** Cargo orders wait at several planets, each worth some priority points. A shuttle
can fly one order per launch window; fuel costs points. Which flights should go?

**How the quantum part works.**
1. Every flight that is legally possible becomes one **qubit**: the shuttle must be docked at the
   order's origin, the route catalogue must hold a validated NASA-based route for that shuttle
   class, and the route must arrive by the order's deadline. The default board gives 12 qubits.
2. The goal (deliver the most value for the least fuel, never two flights on one shuttle or one
   order) is written as a QUBO, then as an Ising Hamiltonian of Z and ZZ terms.
3. **QAOA** prepares every plan at once, then alternates cost and mixer layers. A classical
   optimiser (COBYLA) tunes the layer angles by measuring the expected cost.
4. The circuit is measured 500 times. The best valid plan among the measurements is the answer.

**How it is checked.** At 12 qubits a laptop can still try all 4,096 combinations, so every run
is compared with that exhaustive check, and with blind guessing using the same number of tries.

| Default board, fuel price 0.5, 500 measurements | 1 layer | 2 layers | 3 layers |
|---|---|---|---|
| Best measured plan = true optimum | yes | yes | yes |
| Measurements that are valid plans (blind guessing: 10 %) | 51 % | 78 % | 87 % |
| Chance the optimum appears in 500 measurements (blind guessing: 11.5 %) | 83.5 % | 96.2 % | > 99.9 % |
| Circuit size | 49 gates, depth 9 | 86 gates, depth 15 | 123 gates, depth 21 |
| Tuning time on this laptop | 1.5 to 2.5 s | 7 to 11 s | 14 to 21 s |

**Honest limits.** A state-vector simulator does exponential work, so this is not faster than the
exhaustive check at this size. What the circuit shows is the method: the number of gates grows
with the number of flights and conflicts (here 2 layers = 86 gates), while the number of
combinations doubles with every extra flight.

## 2. Bit-flip code next to the FPGA's triple vote

The FPGA keeps its critical values three times and takes a majority vote. The 3-qubit bit-flip
code is the quantum version: two helper qubits read only whether neighbouring qubits agree (the
**syndrome**), never the stored value, because reading would destroy a superposition.

- One bit flip on any qubit: found and undone (fidelity 1.000), like one corrupted copy being outvoted.
- Two or three flips: the code fails, exactly like two corrupted copies winning the vote (switches SW0 and SW1 on the board).
- A phase flip (Z) passes straight through: this code only protects against bit flips.
- Noise sweep from the circuit (density-matrix simulation) matches the classical formula 3p² − 2p³ to 1e-6.

## Run

```
py -3.14 -m venv .venv-quantum
.venv-quantum/Scripts/python.exe -m pip install -r app/quantum/requirements-quantum.txt
.venv-quantum/Scripts/python.exe -m app.quantum.service          # http://127.0.0.1:8767
.venv-quantum/Scripts/python.exe -m pytest app/tests/quantum      # 33 tests
```

Then start the backend and the frontend as usual; Vite forwards `/quantum` to the service.
Verified with Python 3.14.3 and PennyLane 0.45.1 on Windows.

| File | What |
|---|---|
| `qubo.py` | QUBO and Ising forms, exhaustive check |
| `dispatch.py` | Orders, fleet and the route catalogue turned into qubits and conflicts |
| `qaoa.py` | The QAOA circuit, tuning, sampling and the comparison with the exhaustive check |
| `repetition.py` | Bit-flip code, FPGA vote comparison, noise sweep |
| `service.py` | Local HTTP service for the app |
