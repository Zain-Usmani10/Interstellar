"""Recorded-EEG decoding, replay into the app, the eyes-closed switch and the live runner.

Generated test signals stand in for EEG here so the tests run anywhere. One test uses the real
g.tec recording when it is present (GTEC_SSVEP_DIR or ../datasets/gtec/ssvep) and is skipped
otherwise. No device is used: hardware runs are reported separately.
"""
import asyncio
from pathlib import Path

import httpx
import numpy as np
import pytest

from app.backend.api.app import create_app
from app.backend.runtime.stores import Settings
from app.brain import gtec_ssvep as g
from app.brain import replay as rp
from app.brain.acquisition import DeviceInfo, SampleBatch
from app.brain.alpha import AlphaConfig, AlphaSwitch, CalibrationFailed, calibrate
from app.brain.client import CoreClient
from app.brain.live import LiveSwitchSession
from app.brain.octopus import OctopusStream
from test_octopus import packet
from test_selection import Clock

FS = 256.0
RNG = np.random.default_rng(3)


# ---------------------------------------------------------------- generated recordings

def ssvep_session(name="subject_9_fvep_led_training_1", locked=True, noise=4.0, seed=0, order=g.FREQUENCIES * 2):
    """A recording laid out like g.tec's: rest, then 7.36 s of flicker per trial, 8 channels."""
    rng = np.random.default_rng(seed)
    rest, on = int(3.14 * FS), int(7.36 * FS)
    mix = rng.normal(size=(8, 1))
    eeg, trig = [rng.normal(scale=noise, size=(8, int(10 * FS)))], [np.zeros(int(10 * FS))]
    for f in order:
        t = np.arange(on) / FS
        phase = 0.0 if locked else rng.uniform(0, 2 * np.pi)
        src = 6 * np.sin(2 * np.pi * f * t + phase) + 3 * np.sin(2 * np.pi * 2 * f * t + 2 * phase)
        eeg += [mix * src + rng.normal(scale=noise, size=(8, on)), rng.normal(scale=noise, size=(8, rest))]
        trig += [np.full(on, f), np.zeros(rest)]
    return g.Session(name, np.concatenate(eeg, axis=1), np.concatenate(trig), FS)


def test_trials_are_cut_at_the_trigger_and_labelled():
    s = ssvep_session()
    onsets = g.trial_onsets(s)
    assert [f for _, f in onsets] == list(g.FREQUENCIES * 2)
    xs, ys = g.epochs(g.causal_filter(s.eeg, FS), s, 2.0)
    assert xs.shape == (8, 8, int(2 * FS)) and list(ys) == [0, 1, 2, 3] * 2


def test_cca_and_fbcca_name_the_flicker():
    s = ssvep_session()
    xs, ys = g.epochs(g.causal_filter(s.eeg, FS), s, 2.0)
    bx, _ = g.epochs(g.filter_bank(s.eeg, FS), s, 2.0)
    assert all(np.argmax(g.cca_scores(x, FS)) == y for x, y in zip(xs, ys))
    assert all(np.argmax(g.fbcca_scores(b, FS)) == y for b, y in zip(bx, ys))


def test_trca_needs_phase_locked_trials():
    """Documents the finding in RESULTS.md: TRCA works when trials are phase-locked, not otherwise."""
    for locked, expect_high in ((True, True), (False, False)):
        train, test = ssvep_session(locked=locked, seed=1), ssvep_session(locked=locked, seed=2)
        tx, ty = g.epochs(g.filter_bank(train.eeg, FS), train, 2.0)
        vx, vy = g.epochs(g.filter_bank(test.eeg, FS), test, 2.0)
        accuracy = np.mean([np.argmax(g.EnsembleTRCA().fit(tx, ty).scores(x)) == y for x, y in zip(vx, vy)])
        assert (accuracy >= 0.85) if expect_high else (accuracy <= 0.75)


def test_phase_locking_measure():
    locked = g.phase_locking(g.causal_filter(ssvep_session(locked=True).eeg, FS), ssvep_session(locked=True))
    loose = g.phase_locking(g.causal_filter(ssvep_session(locked=False).eeg, FS), ssvep_session(locked=False))
    assert min(locked.values()) > 0.9 and max(loose.values()) < min(locked.values())


def test_itr_and_chance_threshold():
    assert g.itr_bits_per_minute(1.0, 4, 2.0) == pytest.approx(60.0)     # 2 bits every 2 s
    assert g.itr_bits_per_minute(0.25, 4, 2.0) == 0.0
    assert 0.25 < g.chance_threshold(40, 4) < 0.5


REAL = Path(g.DEFAULT_DIR)


@pytest.mark.skipif(not any(REAL.glob("*.mat")), reason="g.tec SSVEP recording not present")
def test_real_recording_fbcca_subject_1():
    data = g.load_dataset(REAL)
    s = data["subject_1"][0]
    bx, ys = g.epochs(g.filter_bank(s.eeg, s.fs), s, 2.0)
    accuracy = np.mean([np.argmax(g.fbcca_scores(b, s.fs)) == y for b, y in zip(bx, ys)])
    assert accuracy >= 0.9


# ---------------------------------------------------------------- replay into the app

def test_streaming_decoder_decides_from_the_signal():
    s = ssvep_session(order=(10.0, 15.0, 15.0, 10.0))
    results = [rp.decode_offline(t) for t in rp.trials_for([s])]
    assert len(results) == 4 and all(r["winner"] is not None and r["frequency"] == r["truth"] for r in results)
    assert all(r["window_s"] >= rp.MIN_WINDOW_S for r in results)


def brain_core():
    app = create_app(Settings(brain_enabled=True, db_path=":memory:", plans_dir=""))
    return app, CoreClient(transport=httpx.ASGITransport(app=app))


def test_recorded_trial_opens_the_planet_it_was_recorded_for():
    async def scenario():
        app, core = brain_core()
        clock = Clock()

        async def sleep(seconds):
            clock.advance(seconds)

        s = ssvep_session(order=(10.0, 15.0, 10.0, 15.0))
        replay = rp.RecordedReplay(core, [s], clock, sleep)
        try:
            await replay.start("subject_9")
            outcome = await replay.planet("mars")
            assert outcome["correct"] and outcome["result"]["accepted"] and outcome["trial"].frequency == 15.0
            context = await core.context()
            assert context["selected_body_id"] == "499" and context["screen"] == "planet_info"
            outcome = await replay.planet("earth")              # goes back first, then Earth
            assert outcome["correct"] and (await core.context())["selected_body_id"] == "399"
            assert app.state.runtime._mission is None            # recorded EEG never touches a mission
        finally:
            await replay.close()
    asyncio.run(scenario())


# ---------------------------------------------------------------- eyes-closed switch

def eeg(seconds, closed, channels=4, fs=250.0, alpha_uv=25.0, seed=None):
    rng = np.random.default_rng(seed)
    t = np.arange(int(seconds * fs)) / fs
    background = rng.normal(scale=6.0, size=(channels, len(t))) + 4 * np.sin(2 * np.pi * 20 * t)
    amplitude = alpha_uv if closed else alpha_uv / 5
    return background + amplitude * np.sin(2 * np.pi * 10 * t + rng.uniform(0, 6.28, size=(channels, 1)))


def calibrated_switch(fs=250.0, channels=4):
    switch = AlphaSwitch(AlphaConfig(fs), channels)
    skip = int(2.0 / switch.config.hop_s)
    open_v = switch.measure(eeg(10, False, channels, fs, seed=1))[skip:]
    switch.buffer.clear()
    closed_v = switch.measure(eeg(10, True, channels, fs, seed=2))[skip:]
    switch.calibration = calibrate(open_v, closed_v, switch.config)
    switch.buffer.clear()
    return switch


def feed(switch, samples, step=25):
    events = []
    for a in range(0, samples.shape[1], step):
        events += switch.push(samples[:, a:a + step])
    return events


def test_calibration_separates_open_and_closed_eyes():
    switch = calibrated_switch()
    cal = switch.calibration
    # Relative alpha is a share of 4-30 Hz power, so it cannot grow without bound; real eyes-closed
    # recordings typically give 1.5-3x.
    assert cal.ratio > 1.5 and cal.open_median < cal.off < cal.on < cal.closed_median


def test_calibration_refuses_when_nothing_changes():
    with pytest.raises(CalibrationFailed):
        calibrate([0.2] * 20, [0.21] * 20, AlphaConfig(250.0))


def test_one_click_per_eyes_closed_hold_and_re_arm_after_opening():
    switch = calibrated_switch()
    assert feed(switch, eeg(4, False, seed=3)) == []
    assert feed(switch, eeg(4, True, seed=4)) == ["closed"]          # long hold: still one click
    assert feed(switch, eeg(3, False, seed=5)) == []
    assert feed(switch, eeg(4, True, seed=6)) == ["closed"]


def test_a_blink_is_not_a_click():
    switch = calibrated_switch()
    feed(switch, eeg(3, False, seed=7))
    assert feed(switch, np.concatenate([eeg(0.4, True, seed=8), eeg(3, False, seed=9)], axis=1)) == []


def test_loose_or_railed_pins_never_click():
    switch = calibrated_switch()
    flat = np.zeros((4, 1000))
    assert feed(switch, flat) == [] and switch.last_value is None
    railed = eeg(4, True, seed=10)
    railed[:3] = np.nan                                               # three of four pins railed
    assert feed(switch, railed) == []


# ---------------------------------------------------------------- live runner with the real input API

def test_live_session_switches_planets_and_goes_back():
    async def scenario():
        app, core = brain_core()
        clock = Clock()
        info = DeviceInfo(name="test-headset", device="generated EEG", source="live_eeg",
                          nominal_rate_hz=250.0, effective_rate_hz=250.0, channels=("O1", "Oz", "O2", "Pz"))
        session = LiveSwitchSession(core, info, clock)
        session.calibrate(eeg(10, False, seed=11), eeg(10, True, seed=12))
        await session.connect()
        index = 0

        async def play(seconds, closed, seed):
            nonlocal index
            outcomes = []
            samples = eeg(seconds, closed, seed=seed)
            for a in range(0, samples.shape[1], 25):
                chunk = samples[:, a:a + 25]
                clock.advance(chunk.shape[1] / 250.0)
                batch = SampleBatch(index, chunk, np.arange(index * 25, index * 25 + chunk.shape[1]), 250.0,
                                    clock(), "live_eeg")
                index += 1
                outcome = await session.step(batch)
                if outcome:
                    outcomes.append(outcome)
            return outcomes

        try:
            assert await play(3, False, 13) == []
            first = await play(3, True, 14)
            assert len(first) == 1 and first[0]["target"] == "planet.399" and first[0]["result"]["accepted"]
            await play(2, False, 15)
            second = await play(3, True, 16)
            assert second[0]["target"] == "navigation.back" and second[0]["result"]["accepted"]
            await play(2, False, 17)
            third = await play(3, True, 18)
            assert third[0]["target"] == "planet.499" and third[0]["result"]["accepted"]
            assert (await core.context())["selected_body_id"] == "499"
            assert app.state.runtime._mission is None
        finally:
            await core.close()
    asyncio.run(scenario())


# ---------------------------------------------------------------- Octopus tolerant mode (alpha switch only)

def test_tolerant_stream_counts_small_ble_gaps_and_keeps_the_timeline():
    stream = OctopusStream(tuple(range(16)), tolerate_loss=True)
    stream.ingest(packet(10))
    batch = stream.ingest(packet(13) + packet(14))                    # packets 11 and 12 lost
    assert list(batch.sample_indices) == [3, 4] and stream.lost == 2


def test_tolerant_stream_still_fails_on_a_long_gap_and_strict_is_unchanged():
    tolerant = OctopusStream(tuple(range(16)), tolerate_loss=True)
    tolerant.ingest(packet(0))
    with pytest.raises(ValueError):
        tolerant.ingest(packet(OctopusStream.MAX_TOLERATED_GAP + 2))
    strict = OctopusStream(tuple(range(16)))
    strict.ingest(packet(0))
    with pytest.raises(ValueError):
        strict.ingest(packet(2))


def test_tolerant_stream_marks_a_railed_pin_instead_of_failing():
    stream = OctopusStream(tuple(range(16)), tolerate_loss=True)
    batch = stream.ingest(packet(0, [8388607] + [100] * 15))
    assert np.isnan(batch.samples_uv[0, 0]) and np.isfinite(batch.samples_uv[1:, 0]).all()
