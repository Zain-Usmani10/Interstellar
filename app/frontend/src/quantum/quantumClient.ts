/** Client for the optional quantum side service (app/quantum/service.py), proxied by Vite at /quantum. */

export type Order = {
  id: string;
  cargo: string;
  origin_body_id: string;
  destination_body_id: string;
  value: number;
  deadline_utc: string | null;
};

export type Scenario = {
  orders: Order[];
  fleet: { id: string; name: string; shuttle_class: string; docked_at: string | null }[];
  fleet_source: string;
  planets: Record<string, string>;
  routes_in_catalogue: number;
};

export type Candidate = {
  qubit: number;
  order_id: string;
  cargo: string;
  shuttle_id: string;
  shuttle_name: string;
  shuttle_label: string;
  origin: string;
  destination: string;
  value: number;
  fuel_tonnes: number;
  net: number;
  route: {
    plan_id: string;
    objectives: string[];
    departure_utc: string;
    arrival_utc: string;
    trip_days: number;
    fuel_kg: number;
  };
};

export type Plan = {
  bits: string;
  flights: number[];
  valid: boolean;
  conflicts: number[][];
  value: number;
  fuel_tonnes: number;
  score: number;
};

export type SampledPlan = Plan & {
  shots: number;
  frequency: number;
  exact_probability: number;
  energy: number;
  is_optimal: boolean;
};

export type SolveResult = {
  fleet_source: string;
  problem: {
    fuel_price: number;
    qubits: number;
    candidates: Candidate[];
    conflicts: number[][];
    rejected: { order_id: string; reason: string }[];
  };
  classical: { method: string; combinations: number; seconds: number; ties: number; best: Plan };
  quantum: {
    toolkit: string;
    device: string;
    qubits: number;
    layers: number;
    shots: number;
    expected_cost_history: number[];
    circuit_runs_while_tuning: number;
    circuit: { gates: number; depth: number; gate_counts: Record<string, number> };
    timing_s: { optimise: number; sample: number };
  };
  comparison: {
    top: SampledPlan[];
    distinct_answers_seen: number;
    recommended: SampledPlan | null;
    matches_classical_optimum: boolean;
    optimal_frequency: number;
    optimal_exact_probability: number;
    valid_frequency: number;
    valid_exact_probability: number;
    random_guess: { optimal: number; valid: number };
    chance_best_plan_seen: { qaoa: number; random_guessing: number };
  };
};

export type RepetitionResult = {
  theta: number;
  stored_state: { amplitude_0: number; amplitude_1: number };
  bit_flips: number[];
  phase_flips: number[];
  syndrome: number[];
  syndrome_certain: boolean;
  points_at_qubit: number | null;
  protected_fidelity: number;
  recovered: boolean;
  unprotected_fidelity: number;
  fpga_vote: { copies: number[]; voted: number; correct: boolean };
  circuit: string;
  toolkit: string;
};

export type Sweep = {
  p: number[];
  unprotected: number[];
  fpga_triple_vote: number[];
  quantum_code: number[];
  note: string;
};

export class QuantumServiceDown extends Error {}

async function call<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, {
      ...init,
      headers: init?.body ? { "Content-Type": "application/json" } : undefined,
    });
  } catch {
    throw new QuantumServiceDown("quantum service unreachable");
  }
  // Vite answers 502/504 when nothing listens behind the proxy.
  if (response.status === 502 || response.status === 503 || response.status === 504) {
    throw new QuantumServiceDown("quantum service not running");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = body && typeof body.detail === "string" ? body.detail : `HTTP ${response.status}`;
    throw new Error(detail);
  }
  return body as T;
}

export const getScenario = () => call<Scenario>("/quantum/dispatch/scenario");

export const solveDispatch = (body: {
  orders: Order[];
  fuel_price: number;
  layers: number;
  shots: number;
}) => call<SolveResult>("/quantum/dispatch/solve", { method: "POST", body: JSON.stringify(body) });

export const runRepetition = (body: { theta: number; bit_flips: number[]; phase_flips: number[] }) =>
  call<RepetitionResult>("/quantum/repetition/run", { method: "POST", body: JSON.stringify(body) });

export const getSweep = () => call<Sweep>("/quantum/repetition/sweep?points=26");
