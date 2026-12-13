# Acceptance record

Real results only. Each entry says what it ran against. Gates are listed in
`docs/plan/MAIN_BACKEND_FPGA_TASKS.md` section 15.

## 2026-11-14: contracts v1 + backend against the simulated controller

Environment: Windows 11, Python 3.10.11, `.venv` from `requirements-core.txt`. **No hardware, no NASA requests.**

| Check | Against | Result |
|---|---|---|
| CRC vector `123456789` -> `0x29B1`; golden frames encode/decode; schemas vs fixtures (`app/tests/contracts`) | reference codec | 71 passed |
| Protocol rules: golden replies byte-for-byte, retry not re-applied, conflict/stale sequence, bad session, guards, invalid frames counted, single fault, divergence, abort/clear, reset (`app/tests/integration`) | simulated controller | 19 passed |
| API: planets/info, plans, mission upload/arm/start to COMPLETE, SAFE -> uncaptured coast, controller reset -> lost, operator vs input token, schema rejection, stale/duplicate intents, brain disabled, heartbeat freshness, WebSocket (`app/tests/api`) | simulated controller, synthetic plan | 22 passed |
| Live process smoke test (`app/scripts/smoke_test.py`, `SIM_SPEED=100`) | simulated controller, synthetic plan | PASS: select planet, upload, arm, start, COMPLETE / captured at tick 12010 |

## Later: real hardware

Everything that was listed as pending here was later tested on the real hardware at the event
and demonstrated to the judges. For the board runs, see the board log in `app/hardware/fpga/README.md`.
