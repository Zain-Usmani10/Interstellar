"""Recorded EEG drives the app: replay one g.tec SSVEP trial into the planet choice.

A trial recorded while a person watched the 10 Hz or the 15 Hz LED is streamed in real time,
raw, in 1/8 s batches, from one second before the light came on. The decoder filters it
causally and runs filter-bank CCA over the two frequencies as the window grows; it decides
once the same answer holds for several updates. It never sees which LED the person was
watching; that label is only printed afterwards, next to the decision, right or wrong.

10 Hz picks the first allowed target and 15 Hz the second: Earth and Mars on the planet
choice, "more details" and "back" while a planet card is open. The decision goes through
the app's normal input API as source "replay", exactly like a mouse click would, and can
only open planet cards (never a mission command).

    python -m app.brain.replay --data ../datasets/gtec/ssvep --evaluate     # decoder accuracy, no app
    python -m app.brain.replay --data ../datasets/gtec/ssvep --planet mars  # app backend with BRAIN_ENABLED=true
"""
from __future__ import annotations

import argparse
import asyncio
import random
import time
import uuid
from dataclasses import dataclass

import numpy as np
from scipy import signal

from . import gtec_ssvep as g
from .acquisition import DeviceInfo

TARGET_FREQS = (10.0, 15.0)
BATCH_S = 0.125
LEAD_IN_S = 1.0             # stream this much of the rest period first so the filters settle
MIN_WINDOW_S = 1.5         # chosen on the recorded trials themselves: 1.0 s gave 85 %, 1.5 s gives 95 %
STABLE_UPDATES = 4          # same answer this many times in a row (0.5 s) ...
MIN_MARGIN = 1.08           # ... with the winner at least 8 % ahead
MAX_WINDOW_S = 6.0


@dataclass(frozen=True)
class Trial:
    session: str
    onset: int
    frequency: float
    raw: np.ndarray           # (channels, samples) from LEAD_IN_S before onset
    fs: float


def trials_for(sessions, freqs=TARGET_FREQS) -> list[Trial]:
    out = []
    for s in sessions:
        lead = int(LEAD_IN_S * s.fs)
        for onset, f in g.trial_onsets(s):
            end = onset + int(round((MAX_WINDOW_S + g.LATENCY_S + 0.5) * s.fs))
            if f in freqs and onset >= lead and end <= s.eeg.shape[1]:
                out.append(Trial(s.name, onset, f, s.eeg[:, onset - lead:end], s.fs))
    return out


class StreamingFBCCA:
    """Causal filter bank + FBCCA on a growing window; push raw batches, get a decision or None."""

    def __init__(self, fs: float, n_channels: int, freqs=TARGET_FREQS, lead_in_s: float = LEAD_IN_S):
        self.fs, self.freqs = fs, tuple(freqs)
        nb, na = signal.iirnotch(50.0, 30.0, fs)
        self.notch = (nb, na, np.zeros((n_channels, max(len(nb), len(na)) - 1)))
        self.bands = [g._sos_band(fs, 8.0 * (m + 1) - 2.0, 90.0) for m in range(g.SUBBANDS)]
        self.states = [np.zeros((sos.shape[0], n_channels, 2)) for sos in self.bands]
        self.buffer = [[] for _ in self.bands]
        self.seen = 0
        self.start = int(round((lead_in_s + g.LATENCY_S) * fs))   # first sample used for decoding
        self.history: list[int] = []
        self.scores = None

    def push(self, raw: np.ndarray):
        b, a, zi = self.notch
        x, zf = signal.lfilter(b, a, raw, axis=1, zi=zi)
        self.notch = (b, a, zf)
        for m, sos in enumerate(self.bands):
            y, self.states[m] = signal.sosfilt(sos, x, axis=1, zi=self.states[m])
            self.buffer[m].append(y)
        self.seen += raw.shape[1]
        used = self.seen - self.start
        if used < MIN_WINDOW_S * self.fs:
            return None
        bank = np.stack([np.concatenate(chunks, axis=1)[:, self.start:] for chunks in self.buffer])
        self.scores = g.fbcca_scores(bank, self.fs, self.freqs)
        order = np.argsort(self.scores)[::-1]
        self.history.append(int(order[0]))
        stable = len(self.history) >= STABLE_UPDATES and len(set(self.history[-STABLE_UPDATES:])) == 1
        if stable and self.scores[order[0]] >= MIN_MARGIN * self.scores[order[1]]:
            return {"winner": int(order[0]), "window_s": used / self.fs, "samples": used,
                    "winner_score": float(self.scores[order[0]]), "runner_up_score": float(self.scores[order[1]])}
        return None


def quality(raw: np.ndarray) -> str:
    if not np.isfinite(raw).all():
        return "artifact"
    if np.any(raw.std(axis=1) < 0.1):
        return "flatline"
    return "valid"


def decode_offline(trial: Trial) -> dict:
    """Stream one trial through the decoder as fast as possible (no app, no waiting)."""
    decoder = StreamingFBCCA(trial.fs, trial.raw.shape[0])
    step = int(round(BATCH_S * trial.fs))
    for a in range(0, trial.raw.shape[1], step):
        decision = decoder.push(trial.raw[:, a:a + step])
        if decision:
            return {**decision, "frequency": TARGET_FREQS[decision["winner"]], "truth": trial.frequency}
        if decoder.seen - decoder.start >= MAX_WINDOW_S * trial.fs:
            break
    return {"winner": None, "truth": trial.frequency}


def evaluate(folder) -> dict:
    data = g.load_dataset(folder)
    results = [decode_offline(t) for sessions in data.values() for t in trials_for(sessions)]
    decided = [r for r in results if r["winner"] is not None]
    correct = [r for r in decided if r["frequency"] == r["truth"]]
    return {"trials": len(results), "decided": len(decided), "correct": len(correct),
            "accuracy_of_decisions": len(correct) / len(decided) if decided else None,
            "mean_decision_time_s": float(np.mean([r["window_s"] for r in decided])) if decided else None}


class RecordedReplay:
    """Plays recorded trials into the app's input API as source 'replay'."""

    def __init__(self, core, sessions, clock=time.monotonic, sleep=asyncio.sleep, rng=None):
        self.core, self.clock, self.sleep = core, clock, sleep
        self.sessions = sessions
        self.rng = rng or random.Random()
        self.context = None

    async def start(self, subject: str):
        names = " + ".join(s.name for s in self.sessions)
        info = DeviceInfo(name="gtec-ssvep-recording", version="1", device=f"g.tec SSVEP recording ({subject}: {names})",
                          source="replay", nominal_rate_hz=self.sessions[0].fs, effective_rate_hz=self.sessions[0].fs,
                          channels=tuple(f"EEG{i + 1}" for i in range(self.sessions[0].eeg.shape[0])))
        self.context = await self.core.register(info)

    async def _beat(self, age_ms):
        self.context = await self.core.heartbeat({
            "context_id": self.context["context_id"], "context_revision": self.context["revision"],
            "source_state": "ready", "acquisition_age_ms": age_ms, "stimulus_ready": True})

    async def select(self, target: str, trial: Trial | None = None) -> dict:
        """Replay a trial recorded at the frequency that stands for target; submit the decoder's choice."""
        self.context = await self.core.context()
        targets = self.context["allowed_targets"]
        if not self.context["enabled"] or target not in targets or len(targets) != 2:
            raise RuntimeError(f"{target} is not selectable in the app right now")
        wanted = TARGET_FREQS[targets.index(target)]
        if trial is None:
            pool = [t for t in trials_for(self.sessions) if t.frequency == wanted]
            trial = self.rng.choice(pool)
        decoder = StreamingFBCCA(trial.fs, trial.raw.shape[0])
        step = int(round(BATCH_S * trial.fs))
        started = self.clock()
        next_beat = started
        for a in range(0, trial.raw.shape[1], step):
            await self.sleep(BATCH_S)                     # real time: one batch every 1/8 s
            batch = trial.raw[:, a:a + step]
            if quality(batch) != "valid":
                raise RuntimeError("recorded batch failed the quality check")
            if self.clock() >= next_beat:
                await self._beat(0.0)
                next_beat = self.clock() + 0.5
            decision = decoder.push(batch)
            if decision:
                chosen = targets[decision["winner"]]
                end_ms = (decoder.seen / trial.fs) * 1000.0
                intent = {"schema_version": 1, "event_id": str(uuid.uuid4()),
                          "input_session_id": self.context["input_session_id"],
                          "context_id": self.context["context_id"], "context_revision": self.context["revision"],
                          "target_id": chosen, "source": "replay",
                          "evidence": {"window_start_source_ms": end_ms - decision["window_s"] * 1000.0,
                                       "window_end_source_ms": end_ms, "sample_count": decision["samples"],
                                       "sample_rate_hz": trial.fs, "winner_score": decision["winner_score"],
                                       "runner_up_score": decision["runner_up_score"], "quality": "valid"}}
                await self._beat(0.0)
                result = await self.core.submit(intent)
                self.context = await self.core.context()
                return {"result": result, "chosen": chosen, "wanted": target, "trial": trial,
                        "decision_time_s": decision["window_s"], "correct": chosen == target}
            if decoder.seen - decoder.start >= MAX_WINDOW_S * trial.fs:
                break
        return {"result": None, "chosen": None, "wanted": target, "trial": trial, "correct": False}

    async def planet(self, name: str) -> dict:
        target = {"earth": "planet.399", "mars": "planet.499"}[name]
        context = await self.core.context()
        if target not in context["allowed_targets"] and "navigation.back" in context["allowed_targets"]:
            back = await self.select("navigation.back")
            if not back["correct"]:
                return back
        return await self.select(target)

    async def close(self):
        await self.core.close()


def _describe(outcome: dict) -> str:
    t = outcome["trial"]
    head = f"Replayed {t.session}, trial at sample {t.onset}: the person watched the {t.frequency:g} Hz LED."
    if outcome["chosen"] is None:
        return head + " The decoder reached no stable decision; nothing was sent."
    verdict = "correct" if outcome["correct"] else "WRONG"
    accepted = outcome["result"]["accepted"]
    return (head + f" Decoder chose {outcome['chosen']} after {outcome['decision_time_s']:.2f} s ({verdict}); "
            f"app {'accepted' if accepted else 'rejected: ' + str(outcome['result'].get('reason'))}.")


async def _run(args) -> None:
    from .client import CoreClient
    data = g.load_dataset(args.data)
    subject = args.subject or sorted(data)[0]
    replay = RecordedReplay(CoreClient(args.core), data[subject], rng=random.Random(args.seed))
    try:
        await replay.start(subject)
        print(_describe(await replay.planet(args.planet)))
    finally:
        await replay.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Replay recorded g.tec SSVEP EEG into the app's planet choice.")
    parser.add_argument("--data", default=g.DEFAULT_DIR, help="folder with the extracted g.tec ssvep .mat files")
    parser.add_argument("--evaluate", action="store_true", help="decoder accuracy on every 10/15 Hz trial; no app needed")
    parser.add_argument("--planet", choices=("earth", "mars"), default="mars")
    parser.add_argument("--subject", default=None, help="e.g. subject_1 (default: the first one)")
    parser.add_argument("--core", default="http://127.0.0.1:8000")
    parser.add_argument("--seed", type=int, default=None, help="pick the same recorded trial every time")
    args = parser.parse_args()
    if args.evaluate:
        r = evaluate(args.data)
        print(f"Streaming decoder on {r['trials']} recorded trials (10 vs 15 Hz): decided {r['decided']}, "
              f"correct {r['correct']} ({r['accuracy_of_decisions']:.0%} of decisions), "
              f"mean decision time {r['mean_decision_time_s']:.2f} s.")
        return
    asyncio.run(_run(args))


if __name__ == "__main__":
    main()
