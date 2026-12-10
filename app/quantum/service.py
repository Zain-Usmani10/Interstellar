"""Quantum side service: http://127.0.0.1:8767, reached by the GUI through Vite's /quantum proxy.

Separate process and environment from the core backend. If it is not running, the app works
exactly as before and the Quantum panel says so. It never talks to the FPGA and never sends
mission commands: it only reads the route catalogue and the fleet.

    .venv-quantum/Scripts/python.exe -m app.quantum.service
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import asdict

import httpx
import numpy as np
import pennylane as qml
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .dispatch import (BODY_NAMES, DEFAULT_ORDERS, Order, build_problem, fleet_from_api, load_routes,
                       starting_fleet)
from .qaoa import QaoaConfig, run_qaoa, summarise
from .qubo import brute_force
from . import repetition

CORE_URL = os.environ.get("QUANTUM_CORE_URL", "http://127.0.0.1:8000")
HOST, PORT = "127.0.0.1", int(os.environ.get("QUANTUM_PORT", "8767"))


class OrderIn(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    cargo: str = Field(min_length=1, max_length=60)
    origin_body_id: str
    destination_body_id: str
    value: float = Field(gt=0, le=100)
    deadline_utc: str | None = None


class SolveIn(BaseModel):
    orders: list[OrderIn] | None = None          # omitted = the built-in cargo board
    fuel_price: float = Field(default=0.5, ge=0, le=10)
    layers: int = Field(default=2, ge=1, le=4)
    shots: int = Field(default=500, ge=100, le=20000)
    seed: int = Field(default=7, ge=0, le=2**31 - 1)


class RepetitionIn(BaseModel):
    theta: float = Field(default=float(np.pi / 3), ge=0, le=float(np.pi))
    bit_flips: list[int] = Field(default_factory=list, max_length=3)
    phase_flips: list[int] = Field(default_factory=list, max_length=3)


def current_fleet():
    """The live fleet from the backend, or the starting fleet when the backend is not running."""
    try:
        response = httpx.get(f"{CORE_URL}/api/v1/fleet", timeout=1.0, trust_env=False)
        response.raise_for_status()
        return fleet_from_api(response.json()), "backend (live fleet)"
    except (httpx.HTTPError, KeyError, ValueError):
        return starting_fleet(), "starting fleet (backend not running)"


def create_app() -> FastAPI:
    app = FastAPI(title="Interstellar quantum service")
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    routes = load_routes()
    busy = threading.Lock()                       # one circuit optimisation at a time

    @app.get("/quantum/health")
    def health():
        return {"ok": True, "toolkit": f"PennyLane {qml.__version__}", "routes": len(routes),
                "devices": ["default.qubit", "default.mixed"]}

    @app.get("/quantum/dispatch/scenario")
    def scenario():
        fleet, source = current_fleet()
        return {"orders": [asdict(o) for o in DEFAULT_ORDERS],
                "fleet": [asdict(s) for s in fleet], "fleet_source": source,
                "planets": BODY_NAMES, "routes_in_catalogue": len(routes)}

    @app.post("/quantum/dispatch/solve")
    def solve(body: SolveIn):
        orders = ([Order(**o.model_dump()) for o in body.orders] if body.orders is not None
                  else list(DEFAULT_ORDERS))
        for o in orders:
            if o.origin_body_id not in BODY_NAMES or o.destination_body_id not in BODY_NAMES:
                raise HTTPException(422, f"order {o.id}: unknown planet id")
        fleet, source = current_fleet()
        try:
            problem = build_problem(orders, fleet, routes, body.fuel_price)
        except ValueError as err:
            raise HTTPException(422, str(err)) from None
        if not problem.candidates:
            raise HTTPException(422, "no order can be flown with the shuttles docked now")
        if not busy.acquire(blocking=False):
            raise HTTPException(429, "the quantum optimiser is already running; try again in a few seconds")
        try:
            started = time.perf_counter()
            classical = brute_force(problem.qubo)
            classical_s = time.perf_counter() - started
            quantum = run_qaoa(problem.qubo, QaoaConfig(layers=body.layers, shots=body.shots, seed=body.seed))
        finally:
            busy.release()
        comparison = summarise(problem.qubo, quantum, classical, problem.conflicts, problem.decode)
        return {
            "fleet_source": source,
            "problem": problem.to_json(),
            "classical": {"method": "checked every combination", "combinations": classical.states_checked,
                          "seconds": round(classical_s, 4), "ties": classical.ties,
                          "best": {"bits": "".join(map(str, classical.best_bits)), **problem.decode(classical.best_bits)}},
            "quantum": {k: v for k, v in quantum.items() if k not in ("counts", "exact_probabilities")},
            "comparison": comparison,
        }

    @app.post("/quantum/repetition/run")
    def repetition_run(body: RepetitionIn):
        try:
            return repetition.run(repetition.RunRequest(body.theta, tuple(body.bit_flips), tuple(body.phase_flips)))
        except ValueError as err:
            raise HTTPException(422, str(err)) from None

    @app.get("/quantum/repetition/sweep")
    def repetition_sweep(points: int = 21, theta: float = 0.0):
        try:
            return repetition.sweep(points, theta)
        except ValueError as err:
            raise HTTPException(422, str(err)) from None

    return app


app = create_app()


def main() -> None:
    import uvicorn
    print(f"Quantum service on http://{HOST}:{PORT} (PennyLane {qml.__version__}); core at {CORE_URL}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
