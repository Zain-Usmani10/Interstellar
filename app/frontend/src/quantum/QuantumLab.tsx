import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import "./quantum.css";
import {
  QuantumServiceDown,
  getScenario,
  getSweep,
  runRepetition,
  solveDispatch,
  type Candidate,
  type Order,
  type Plan,
  type RepetitionResult,
  type Scenario,
  type SolveResult,
  type Sweep,
} from "./quantumClient";

const START_HINT = ".venv-quantum/Scripts/python.exe -m app.quantum.service";

type Tab = "dispatch" | "code";

/** Self-contained Quantum Lab: a corner button and an overlay with two tools. */
export function QuantumLab() {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<Tab>("dispatch");

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open]);

  return (
    <>
      <button
        type="button"
        className={open ? "qlab-toggle glass open" : "qlab-toggle glass"}
        aria-expanded={open}
        aria-controls="quantum-lab"
        onClick={() => setOpen((v) => !v)}
      >
        <span className="qlab-glyph" aria-hidden>
          ⟨ψ⟩
        </span>
        Quantum lab
      </button>
      {open ? (
        <section id="quantum-lab" className="qlab glass" aria-label="Quantum lab">
          <header className="qlab-head">
            <div>
              <p className="qlab-title">Quantum lab</p>
              <p className="qlab-sub">Circuits run on PennyLane on this laptop</p>
            </div>
            <div className="qlab-tabs" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={tab === "dispatch"}
                className={tab === "dispatch" ? "on" : ""}
                onClick={() => setTab("dispatch")}
              >
                Cargo dispatch
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={tab === "code"}
                className={tab === "code" ? "on" : ""}
                onClick={() => setTab("code")}
              >
                Error correction
              </button>
            </div>
            <button type="button" className="qlab-close" aria-label="Close" onClick={() => setOpen(false)}>
              ×
            </button>
          </header>
          <div className="qlab-body">{tab === "dispatch" ? <DispatchTool /> : <CodeTool />}</div>
        </section>
      ) : null}
    </>
  );
}

function ServiceDown() {
  return (
    <div className="qlab-down" role="alert">
      <p>The quantum service is not running.</p>
      <p>
        Start it from the repository folder: <code>{START_HINT}</code>
      </p>
    </div>
  );
}

const pct = (v: number, digits = 1) => `${(v * 100).toFixed(digits)}%`;
const day = (utc: string) => utc.slice(0, 10);

/* ------------------------------------------------------------------ cargo dispatch */

function DispatchTool() {
  const [scenario, setScenario] = useState<Scenario | null>(null);
  const [included, setIncluded] = useState<Record<string, boolean>>({});
  const [fuelPrice, setFuelPrice] = useState(0.5);
  const [layers, setLayers] = useState(2);
  const [result, setResult] = useState<SolveResult | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [down, setDown] = useState(false);

  useEffect(() => {
    let alive = true;
    getScenario()
      .then((s) => {
        if (!alive) return;
        setScenario(s);
        setIncluded(Object.fromEntries(s.orders.map((o) => [o.id, true])));
      })
      .catch((e: unknown) => {
        if (!alive) return;
        if (e instanceof QuantumServiceDown) setDown(true);
        else setError(String((e as Error).message));
      });
    return () => {
      alive = false;
    };
  }, []);

  const run = useCallback(async () => {
    if (!scenario) return;
    const orders: Order[] = scenario.orders.filter((o) => included[o.id]);
    setRunning(true);
    setError(null);
    try {
      setResult(await solveDispatch({ orders, fuel_price: fuelPrice, layers, shots: 500 }));
    } catch (e) {
      if (e instanceof QuantumServiceDown) setDown(true);
      else setError((e as Error).message);
    } finally {
      setRunning(false);
    }
  }, [scenario, included, fuelPrice, layers]);

  if (down) return <ServiceDown />;
  if (!scenario) return <p className="qlab-muted">{error ?? "Loading the cargo board…"}</p>;
  const name = (id: string) => scenario.planets[id] ?? id;

  return (
    <div className="qd">
      <p className="qlab-lede">
        Orders are waiting at several planets. Each shuttle can fly one order this window. Every possible
        flight becomes one <strong>qubit</strong>; the circuit (QAOA) favours combinations that deliver the
        most for the least fuel, and we check its answer against every combination.
      </p>

      <div className="qd-grid">
        <div className="qd-orders">
          <p className="qlab-label">Cargo board</p>
          <ul>
            {scenario.orders.map((o) => (
              <li key={o.id}>
                <label>
                  <input
                    type="checkbox"
                    checked={!!included[o.id]}
                    onChange={(e) => setIncluded((m) => ({ ...m, [o.id]: e.target.checked }))}
                  />
                  <span className="qd-cargo">{o.cargo}</span>
                  <span className="qd-route">
                    {name(o.origin_body_id)} → {name(o.destination_body_id)}
                  </span>
                  <span className="qd-value">{o.value} pts</span>
                  {o.deadline_utc ? <span className="qd-deadline">by {day(o.deadline_utc)}</span> : null}
                </label>
              </li>
            ))}
          </ul>
          <p className="qlab-muted small">
            Shuttles: {scenario.fleet_source}. Routes, dates and fuel: NASA-based route catalogue (
            {scenario.routes_in_catalogue} routes).
          </p>
        </div>

        <div className="qd-controls">
          <label className="qlab-label" htmlFor="qd-fuel">
            Fuel price: {fuelPrice.toFixed(1)} pts per tonne
          </label>
          <input
            id="qd-fuel"
            type="range"
            min={0}
            max={2}
            step={0.1}
            value={fuelPrice}
            onChange={(e) => setFuelPrice(Number(e.target.value))}
          />
          <label className="qlab-label" htmlFor="qd-layers">
            Circuit layers (p): {layers}
          </label>
          <input
            id="qd-layers"
            type="range"
            min={1}
            max={3}
            step={1}
            value={layers}
            onChange={(e) => setLayers(Number(e.target.value))}
          />
          <p className="qlab-muted small">More layers: better answers, slower (roughly 2, 10 and 20 s).</p>
          <button type="button" className="qlab-run" disabled={running} onClick={() => void run()}>
            {running ? "Running the circuit…" : "Run on quantum circuit"}
          </button>
          {error ? <p className="qlab-error">{error}</p> : null}
        </div>
      </div>

      {result ? <DispatchResult result={result} /> : null}
    </div>
  );
}

function FlightList({ plan, candidates }: { plan: Plan; candidates: Candidate[] }) {
  const flights = plan.flights.map((q) => candidates[q]);
  return (
    <ul className="qd-flights">
      {flights.map((c) => (
        <li key={c.qubit}>
          <span className="qd-cargo">{c.cargo}</span>
          <span className="qd-route">
            {c.origin} → {c.destination} · {c.shuttle_label}
          </span>
          <span className="qd-dates">
            launch {day(c.route.departure_utc)} · arrive {day(c.route.arrival_utc)} · {c.route.trip_days} d ·{" "}
            {c.fuel_tonnes.toFixed(2)} t
          </span>
        </li>
      ))}
    </ul>
  );
}

function DispatchResult({ result }: { result: SolveResult }) {
  const { problem, classical, quantum, comparison } = result;
  const rec = comparison.recommended;
  return (
    <div className="qd-result">
      <p className={comparison.matches_classical_optimum ? "qd-verdict ok" : "qd-verdict warn"}>
        {comparison.matches_classical_optimum
          ? `The circuit's best answer is the true best plan (checked against all ${classical.combinations.toLocaleString()} combinations).`
          : "The circuit's best answer is not the true best plan this time. Try more layers."}
      </p>

      <div className="qd-compare">
        <div>
          <p className="qlab-label">Quantum answer (QAOA, {quantum.qubits} qubits)</p>
          {rec ? (
            <>
              <FlightList plan={rec} candidates={problem.candidates} />
              <p className="qd-score">
                Score {rec.score.toFixed(2)} · value {rec.value} · fuel {rec.fuel_tonnes.toFixed(1)} t
              </p>
            </>
          ) : (
            <p className="qlab-muted">No valid plan among the measurements.</p>
          )}
        </div>
        <div>
          <p className="qlab-label">Classical check (every combination)</p>
          <FlightList plan={classical.best} candidates={problem.candidates} />
          <p className="qd-score">
            Score {classical.best.score.toFixed(2)} · {classical.combinations.toLocaleString()} combinations in{" "}
            {(classical.seconds * 1000).toFixed(0)} ms
          </p>
        </div>
      </div>

      <div className="qd-stats">
        <Stat
          label={`Best plan seen within ${quantum.shots} measurements`}
          value={pct(comparison.chance_best_plan_seen.qaoa)}
          compare={`blind guessing ${pct(comparison.chance_best_plan_seen.random_guessing)}`}
        />
        <Stat
          label="Measurements that are valid plans"
          value={pct(comparison.valid_frequency, 0)}
          compare={`blind guessing ${pct(comparison.random_guess.valid, 0)}`}
        />
        <Stat
          label="Circuit"
          value={`${quantum.circuit.gates} gates · depth ${quantum.circuit.depth}`}
          compare={`${quantum.layers} layer${quantum.layers > 1 ? "s" : ""} · tuned in ${quantum.circuit_runs_while_tuning} runs, ${quantum.timing_s.optimise.toFixed(1)} s`}
        />
      </div>

      <div className="qd-charts">
        <ShotChart result={result} />
        <CostCurve history={quantum.expected_cost_history} best={-classical.best.score} />
      </div>

      {problem.rejected.length ? (
        <details className="qd-rejected">
          <summary>{problem.rejected.length} order(s) could not become a flight</summary>
          <ul>
            {problem.rejected.map((r, i) => (
              <li key={`${r.order_id}-${i}`}>
                {r.order_id}: {r.reason}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      <p className="qlab-muted small">
        Honest note: with {quantum.qubits} qubits a laptop can still check every combination, which is how we
        verify the circuit. Each extra order doubles the combinations; the circuit grows by a few gates.{" "}
        {quantum.toolkit}, {quantum.device}.
      </p>
    </div>
  );
}

function Stat({ label, value, compare }: { label: string; value: string; compare: string }) {
  return (
    <div className="qd-stat">
      <p className="qlab-label">{label}</p>
      <p className="qd-stat-value">{value}</p>
      <p className="qlab-muted small">{compare}</p>
    </div>
  );
}

function ShotChart({ result }: { result: SolveResult }) {
  const rows = result.comparison.top.slice(0, 8);
  const max = Math.max(...rows.map((r) => r.frequency), 1e-9);
  return (
    <figure className="qd-chart">
      <figcaption className="qlab-label">Most measured plans</figcaption>
      <ul className="qd-bars">
        {rows.map((r) => (
          <li key={r.bits} className={r.is_optimal ? "best" : r.valid ? "" : "invalid"}>
            <span className="qd-bits" title="One bit per possible flight (qubit 0 first)">
              {r.bits}
            </span>
            <span className="qd-bar" style={{ width: `${(r.frequency / max) * 100}%` }} />
            <span className="qd-bar-label">
              {pct(r.frequency)} {r.is_optimal ? "· best plan" : r.valid ? `· score ${r.score.toFixed(1)}` : "· breaks a rule"}
            </span>
          </li>
        ))}
      </ul>
    </figure>
  );
}

function CostCurve({ history, best }: { history: number[]; best: number }) {
  const w = 280;
  const h = 110;
  const path = useMemo(() => {
    const lo = Math.min(best, ...history);
    const hi = Math.max(...history);
    const span = hi - lo || 1;
    return history
      .map((v, i) => {
        const x = (i / Math.max(1, history.length - 1)) * w;
        const y = h - ((v - lo) / span) * h;
        return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
      })
      .join(" ");
  }, [history, best]);
  const lo = Math.min(best, ...history);
  const hi = Math.max(...history);
  const yBest = h - ((best - lo) / (hi - lo || 1)) * h;
  return (
    <figure className="qd-chart">
      <figcaption className="qlab-label">Average cost while tuning the angles</figcaption>
      <svg viewBox={`0 0 ${w} ${h}`} className="qd-curve" role="img" aria-label="Expected cost falls as the angles are tuned">
        <line x1={0} x2={w} y1={yBest} y2={yBest} className="qd-best-line" />
        <path d={path} className="qd-cost-path" />
      </svg>
      <p className="qlab-muted small">Dashed: score of the best plan. The circuit's average moves toward it.</p>
    </figure>
  );
}

/* ------------------------------------------------------------------ error correction */

type ErrorKind = "none" | "bit" | "phase";
const NEXT: Record<ErrorKind, ErrorKind> = { none: "bit", bit: "phase", phase: "none" };
const KIND_LABEL: Record<ErrorKind, string> = { none: "no error", bit: "bit flip (X)", phase: "phase flip (Z)" };

function CodeTool() {
  const [theta, setTheta] = useState(Math.PI / 3);
  const [errors, setErrors] = useState<ErrorKind[]>(["none", "bit", "none"]);
  const [result, setResult] = useState<RepetitionResult | null>(null);
  const [sweep, setSweep] = useState<Sweep | null>(null);
  const [down, setDown] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const request = useRef(0);

  useEffect(() => {
    getSweep()
      .then(setSweep)
      .catch((e: unknown) => {
        if (e instanceof QuantumServiceDown) setDown(true);
      });
  }, []);

  useEffect(() => {
    const id = ++request.current;
    const timer = window.setTimeout(() => {
      runRepetition({
        theta,
        bit_flips: errors.flatMap((k, i) => (k === "bit" ? [i] : [])),
        phase_flips: errors.flatMap((k, i) => (k === "phase" ? [i] : [])),
      })
        .then((r) => {
          if (id === request.current) {
            setResult(r);
            setError(null);
          }
        })
        .catch((e: unknown) => {
          if (e instanceof QuantumServiceDown) setDown(true);
          else if (id === request.current) setError((e as Error).message);
        });
    }, 150);
    return () => window.clearTimeout(timer);
  }, [theta, errors]);

  if (down) return <ServiceDown />;

  return (
    <div className="qc">
      <p className="qlab-lede">
        The FPGA stores its critical values three times and takes a vote. The <strong>bit-flip code</strong> is
        the quantum version: three qubits share one value, and two helper qubits read only whether neighbours
        agree (the <em>syndrome</em>), never the value itself, because looking would destroy a superposition.
      </p>

      <div className="qc-grid">
        <div className="qc-controls">
          <label className="qlab-label" htmlFor="qc-theta">
            Stored value: {Math.cos(theta / 2).toFixed(2)}|0⟩ + {Math.sin(theta / 2).toFixed(2)}|1⟩
          </label>
          <input
            id="qc-theta"
            type="range"
            min={0}
            max={Math.PI}
            step={0.01}
            value={theta}
            onChange={(e) => setTheta(Number(e.target.value))}
          />
          <p className="qlab-label">Hit a qubit (click to cycle)</p>
          <div className="qc-qubits">
            {errors.map((k, i) => (
              <button
                key={i}
                type="button"
                className={`qc-qubit ${k}`}
                onClick={() => setErrors((list) => list.map((v, j) => (j === i ? NEXT[v] : v)))}
              >
                <span>q{i}</span>
                <small>{KIND_LABEL[k]}</small>
              </button>
            ))}
          </div>
          {error ? <p className="qlab-error">{error}</p> : null}
        </div>

        {result ? (
          <div className="qc-outcome">
            <div className="qc-row">
              <div className={result.recovered ? "qc-card ok" : "qc-card bad"}>
                <p className="qlab-label">Quantum code</p>
                <p className="qc-big">{result.recovered ? "Recovered" : "Corrupted"}</p>
                <p className="qlab-muted small">
                  Syndrome {result.syndrome.join("")}
                  {result.points_at_qubit === null ? " · no flip detected" : ` · points at q${result.points_at_qubit}`}
                </p>
                <p className="qlab-muted small">Fidelity {result.protected_fidelity.toFixed(3)}</p>
              </div>
              <div className={result.fpga_vote.correct ? "qc-card ok" : "qc-card bad"}>
                <p className="qlab-label">FPGA triple-copy vote</p>
                <p className="qc-big">{result.fpga_vote.correct ? "Outvoted" : "Wrong answer"}</p>
                <p className="qlab-muted small">
                  Copies {result.fpga_vote.copies.join(" ")} → vote {result.fpga_vote.voted}
                </p>
                <p className="qlab-muted small">Bit flips only; a phase flip has no classical twin.</p>
              </div>
              <div className="qc-card">
                <p className="qlab-label">One qubit, no protection</p>
                <p className="qc-big">{result.unprotected_fidelity > 0.999 ? "Intact" : "Damaged"}</p>
                <p className="qlab-muted small">Fidelity {result.unprotected_fidelity.toFixed(3)}</p>
              </div>
            </div>
            <pre className="qc-circuit" aria-label="Circuit diagram">
              {result.circuit}
            </pre>
          </div>
        ) : (
          <p className="qlab-muted">Running…</p>
        )}
      </div>

      {sweep ? <SweepChart sweep={sweep} /> : null}
      <p className="qlab-muted small">
        Limits: one bit flip is corrected; two defeat it, exactly like two corrupted copies defeat the vote
        (switches SW0 and SW1 on the board). Phase flips pass straight through: full error correction needs
        bit- and phase-flip protection together.
      </p>
    </div>
  );
}

function SweepChart({ sweep }: { sweep: Sweep }) {
  const w = 420;
  const h = 170;
  const line = (ys: number[]) =>
    ys
      .map((y, i) => `${i ? "L" : "M"}${((sweep.p[i] / 0.5) * w).toFixed(1)},${(h - (y / 0.5) * h).toFixed(1)}`)
      .join(" ");
  return (
    <figure className="qc-sweep">
      <figcaption className="qlab-label">Failure rate when every qubit flips with probability p</figcaption>
      <svg viewBox={`-30 -8 ${w + 40} ${h + 30}`} role="img" aria-label="Failure rate against flip probability">
        <line x1={0} y1={h} x2={w} y2={h} className="qc-axis" />
        <line x1={0} y1={0} x2={0} y2={h} className="qc-axis" />
        <text x={w} y={h + 18} className="qc-tick" textAnchor="end">
          p = 0.5
        </text>
        <text x={-6} y={4} className="qc-tick" textAnchor="end">
          0.5
        </text>
        <path d={line(sweep.unprotected)} className="qc-line one" />
        <path d={line(sweep.fpga_triple_vote)} className="qc-line vote" />
        <path d={line(sweep.quantum_code)} className="qc-line quantum" />
      </svg>
      <p className="qc-legend">
        <span className="one">one copy</span>
        <span className="vote">FPGA vote (formula)</span>
        <span className="quantum">quantum code (circuit)</span>
      </p>
      <p className="qlab-muted small">{sweep.note}</p>
    </figure>
  );
}
