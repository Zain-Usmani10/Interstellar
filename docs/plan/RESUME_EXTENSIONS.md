# Extensions after the hackathon: quantum + real brain signals

Local work on branch `resume-extensions`. **Nothing is committed or pushed until Abderrahmene says so.**
Core app, FPGA and wire protocol stay untouched; everything here is optional and off unless started.

## Environments
- Core backend: `.venv` (Python 3.10), unchanged.
- Quantum + brain extensions: `.venv-quantum` (Python 3.14, `py -3.14 -m venv .venv-quantum`), packages in `app/quantum/requirements-quantum.txt`. PennyLane 0.45.1 verified on it.
- g.tec datasets live OUTSIDE the repo in `../datasets/gtec/` (g.tec asks that the files are not reposted). Code takes the folder as an argument.

## Tasks
- [x] Q1 `app/quantum/qubo.py` QUBO <-> Ising, brute force
- [x] Q2 `app/quantum/dispatch.py` cargo dispatch problem from the real route catalogue + fleet
- [x] Q3 `app/quantum/qaoa.py` QAOA on PennyLane `default.qubit`, sampled answer vs brute force
- [x] Q4 `app/quantum/repetition.py` 3-qubit bit-flip code vs the FPGA's triple-copy vote
- [x] Q5 `app/quantum/service.py` FastAPI side service on 127.0.0.1:8767 (Vite proxies `/quantum`)
- [x] Q6 frontend `app/frontend/src/quantum/` panel (dispatch + code explainer)
- [x] B1 `app/brain/gtec_ssvep.py` recorded-EEG evaluation: CCA, filter-bank CCA, TRCA (cross-session)
- [x] B2 `app/brain/replay.py` stream a recorded trial into the app's input path (source `replay`)
- [x] B3 `app/brain/alpha.py` eyes-closed alpha switch with calibration
- [x] B4 `app/brain/live.py` live runner (source `live_eeg`): Octopus 16 BLE, g.tec Unicorn (UnicornPy), any LSL stream
- [x] D1 tests in `app/tests/quantum/` and `app/tests/brain/`; core suite still green on `.venv`
- [x] D2 README section

## Wording rules
- Recorded data = "recorded EEG (g.tec SSVEP dataset)". Device data = "live EEG". The generator = "synthetic test signal". Do not use "simulated" for brain inputs.
- Live hardware: the team ran Octopus 16 and Unicorn control on another laptop at the event; the rewritten code here is untested on the devices until someone runs it. Say so.
- Quantum: say plainly that a laptop can still check every option at this size; show both answers.

Next: human review in the browser (Quantum lab button), then a real-device run of app.brain.live (Octopus 16 and Unicorn) and record the result in app/brain/README.md. Nothing committed yet.
