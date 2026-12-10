"""Live EEG drives the app: close your eyes to switch planets.

Works with three kinds of device:
  * octopus  PiEEG Octopus 16 over Bluetooth LE (uses app/brain/octopus.py, the official packet format)
  * unicorn  g.tec Unicorn Hybrid Black through g.tec's UnicornPy module (comes with Unicorn Suite)
  * lsl      any EEG stream on Lab Streaming Layer (Unicorn Suite's LSL app, PiEEG's quickstart --lsl, ...)

Flow: contact check, calibration (10 s eyes open, 10 s eyes closed, with beeps), then every
eyes-closed hold sends one selection through the app's input API as source "live_eeg":
on the planet choice it switches to the other planet; with a planet card open it means "back".
It can only open planet cards. It never touches missions, the FPGA or the serial port.

    python -m app.brain.live --device octopus --address <BLE address> --dry-run   # no app, just clicks
    python -m app.brain.live --device unicorn                                      # app with BRAIN_ENABLED=true
    python -m app.brain.live --device lsl --stream-type EEG

Hardware status: the team ran live Octopus 16 and Unicorn control at the event on another laptop.
This module is a rewrite; it is tested here with generated signals and the real input API,
not yet on the devices.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
import time
import uuid

import numpy as np

from .acquisition import DeviceInfo, SampleBatch
from .alpha import AlphaConfig, AlphaSwitch, Calibration, calibrate

CALIBRATION_S = 10.0
SETTLE_S = 2.0                  # ignore the first 2 s of each calibration phase (eyes moving, window filling)
HEARTBEAT_S = 0.5


# ---------------------------------------------------------------- devices

class UnicornAdapter:
    """g.tec Unicorn Hybrid Black via UnicornPy (the module shipped with g.tec's Unicorn Suite).

    Follows g.tec's UnicornPy acquisition example: 8 EEG channels first (Fz C3 Cz C4 Pz PO7 Oz PO8),
    then accelerometer, gyroscope, battery, counter and validation. Default channels for the
    alpha switch: PO7, Oz, PO8 at the back of the head.
    """

    EEG = ("Fz", "C3", "Cz", "C4", "Pz", "PO7", "Oz", "PO8")
    RATE = 250.0
    SCANS = 25                      # 0.1 s per read

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.device = None

    def start(self, config: dict) -> DeviceInfo:
        try:
            import UnicornPy  # type: ignore[import-not-found]
        except ImportError as err:
            raise RuntimeError("UnicornPy not found: it comes with g.tec's Unicorn Suite (Windows). "
                               "Add the folder that holds UnicornPy to PYTHONPATH, or use --device lsl "
                               "with Unicorn Suite's LSL app.") from err
        serial = config.get("serial")
        if not serial:
            found = UnicornPy.GetAvailableDevices(True)
            if not found:
                raise RuntimeError("no paired Unicorn found; pair it in Windows Bluetooth settings first")
            serial = found[0]
        self.channels = tuple(config.get("channels") or (5, 6, 7))
        self.device = UnicornPy.Unicorn(serial)
        self.total = self.device.GetNumberOfAcquiredChannels()
        self.buffer = bytearray(self.SCANS * self.total * 4)
        self.device.StartAcquisition(False)              # False = real EEG, not the test signal
        self.index = self.batch_id = 0
        return DeviceInfo(name="gtec-unicorn", version="1", device="g.tec Unicorn Hybrid Black", source="live_eeg",
                          nominal_rate_hz=self.RATE, effective_rate_hz=self.RATE,
                          channels=tuple(self.EEG[c] for c in self.channels), units="uV", clock="host monotonic")

    def read_batch(self) -> SampleBatch:
        self.device.GetData(self.SCANS, self.buffer, len(self.buffer))
        data = np.frombuffer(self.buffer, dtype=np.float32, count=self.SCANS * self.total).reshape(self.SCANS, self.total)
        samples = data[:, list(self.channels)].T.astype(float)
        indices = np.arange(self.index, self.index + self.SCANS)
        self.index += self.SCANS
        self.batch_id += 1
        return SampleBatch(self.batch_id, samples, indices, self.RATE, self.clock(), "live_eeg")

    def stop(self) -> None:
        if self.device is not None:
            try:
                self.device.StopAcquisition()
            finally:
                self.device = None


class LslAdapter:
    """Any EEG stream on Lab Streaming Layer (pip install pylsl)."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.inlet = None

    def start(self, config: dict) -> DeviceInfo:
        try:
            from pylsl import StreamInlet, resolve_byprop  # type: ignore[import-not-found]
        except ImportError as err:
            raise RuntimeError("pylsl is not installed: pip install pylsl") from err
        prop, value = ("name", config["stream_name"]) if config.get("stream_name") else ("type", config.get("stream_type", "EEG"))
        streams = resolve_byprop(prop, value, timeout=5.0)
        if not streams:
            raise RuntimeError(f"no LSL stream with {prop} = {value!r}; start the device's LSL streamer first")
        self.inlet = StreamInlet(streams[0], max_buflen=5)
        info = self.inlet.info()
        self.rate = float(info.nominal_srate())
        if not self.rate > 0:
            raise RuntimeError("the LSL stream has no nominal sampling rate")
        count = info.channel_count()
        self.channels = tuple(config.get("channels") or range(count))
        self.size = max(1, int(round(self.rate / 10)))
        self.pending: list[list[float]] = []
        self.index = self.batch_id = 0
        return DeviceInfo(name="lsl", version="1", device=f"LSL stream {info.name()} ({info.type()})", source="live_eeg",
                          nominal_rate_hz=self.rate, effective_rate_hz=self.rate,
                          channels=tuple(f"CH{c + 1}" for c in self.channels), units="uV", clock="LSL")

    def read_batch(self) -> SampleBatch:
        deadline = self.clock() + 1.0
        while len(self.pending) < self.size:
            chunk, _ = self.inlet.pull_chunk(timeout=0.2, max_samples=self.size * 4)
            self.pending.extend(chunk)
            if self.clock() > deadline:
                raise RuntimeError("LSL stream stopped sending samples")
        rows, self.pending = self.pending[: self.size], self.pending[self.size:]
        samples = np.asarray(rows, dtype=float)[:, list(self.channels)].T
        indices = np.arange(self.index, self.index + len(rows))
        self.index += len(rows)
        self.batch_id += 1
        return SampleBatch(self.batch_id, samples, indices, self.rate, self.clock(), "live_eeg")

    def stop(self) -> None:
        if self.inlet is not None:
            self.inlet.close_stream()
            self.inlet = None


def make_adapter(args):
    if args.device == "octopus":
        from .octopus import OctopusAdapter
        channels = tuple(args.channels) if args.channels else tuple(range(16))
        # Tolerant mode: a few dropped BLE packets or a railed pin must not end the session.
        return OctopusAdapter(), {"address": args.address, "channels": channels, "sample_rate_hz": 250.0,
                                  "tolerate_loss": True}
    if args.device == "unicorn":
        return UnicornAdapter(), {"serial": args.serial, "channels": tuple(args.channels) if args.channels else None}
    return LslAdapter(), {"stream_name": args.stream_name, "stream_type": args.stream_type,
                          "channels": tuple(args.channels) if args.channels else None}


# ---------------------------------------------------------------- the switch session

class LiveSwitchSession:
    """Calibrated eyes-closed switch wired to the app's input API. Testable without a device."""

    def __init__(self, core, info: DeviceInfo, clock=time.monotonic):
        self.core, self.info, self.clock = core, info, clock
        self.switch = AlphaSwitch(AlphaConfig(info.effective_rate_hz), len(info.channels))
        self.context = None
        self.next_beat = 0.0
        self.last_received = None
        self.last_body: str | None = None      # last planet this switch opened, so "back" then a click goes elsewhere

    def calibrate(self, open_samples: np.ndarray, closed_samples: np.ndarray) -> Calibration:
        """Each argument: (channels, samples) recorded during that calibration phase."""
        skip = int(SETTLE_S / self.switch.config.hop_s)
        values = []
        for samples in (open_samples, closed_samples):
            self.switch.buffer.clear()
            self.switch.pending = 0
            values.append(self.switch.measure(samples)[skip:])
        self.switch.calibration = calibrate(values[0], values[1], self.switch.config)
        self.switch.buffer.clear()
        return self.switch.calibration

    async def connect(self) -> None:
        self.context = await self.core.register(self.info)

    async def heartbeat(self) -> None:
        age = None if self.last_received is None else max(0.0, (self.clock() - self.last_received) * 1000.0)
        ready = self.switch.last_value is not None
        self.context = await self.core.heartbeat({
            "context_id": self.context["context_id"], "context_revision": self.context["revision"],
            "source_state": "ready" if ready else "acquiring", "acquisition_age_ms": age,
            # No flashing stimulus is needed for the alpha switch: "ready" means it can decide now.
            "stimulus_ready": ready})

    def choose_target(self) -> str | None:
        screen, allowed = self.context["screen"], self.context["allowed_targets"]
        if screen == "planet_choice":
            current = self.context.get("selected_body_id") or self.last_body
            target = "planet.499" if current == "399" else "planet.399"
            return target if target in allowed else None
        if screen == "planet_info" and "navigation.back" in allowed:
            return "navigation.back"
        return None

    async def step(self, batch: SampleBatch) -> dict | None:
        """Feed one batch. Returns the app's answer when an eyes-closed hold sent a selection."""
        self.last_received = batch.received_at
        events = self.switch.push(batch.samples_uv)
        if self.clock() >= self.next_beat:
            await self.heartbeat()
            self.next_beat = self.clock() + HEARTBEAT_S
        if "closed" not in events:
            return None
        self.context = await self.core.context()
        target = self.choose_target()
        if target is None:
            return {"skipped": "nothing to select on this screen"}
        await self.heartbeat()
        fs = batch.sample_rate_hz
        end_ms = (int(batch.sample_indices[-1]) + 1) / fs * 1000.0
        window = self.switch.size
        intent = {"schema_version": 1, "event_id": str(uuid.uuid4()),
                  "input_session_id": self.context["input_session_id"],
                  "context_id": self.context["context_id"], "context_revision": self.context["revision"],
                  "target_id": target, "source": "live_eeg",
                  "evidence": {"window_start_source_ms": max(0.0, end_ms - window / fs * 1000.0),
                               "window_end_source_ms": end_ms, "sample_count": window, "sample_rate_hz": fs,
                               "winner_score": float(self.switch.last_value),
                               "runner_up_score": float(self.switch.calibration.on), "quality": "valid"}}
        result = await self.core.submit(intent)
        if result["accepted"] and target.startswith("planet."):
            self.last_body = target.split(".")[1]
        self.context = await self.core.context()
        return {"target": target, "result": result}


# ---------------------------------------------------------------- command line

def cue() -> None:
    try:
        import winsound
        winsound.Beep(880, 250)
    except (ImportError, RuntimeError):
        print("\a", end="", flush=True)


async def record(adapter, seconds: float) -> np.ndarray:
    chunks, got, rate = [], 0, None
    while rate is None or got < seconds * rate:
        batch = await asyncio.to_thread(adapter.read_batch)
        rate = batch.sample_rate_hz
        chunks.append(batch.samples_uv)
        got += batch.samples_uv.shape[1]
    return np.concatenate(chunks, axis=1)


async def run(args) -> None:
    adapter, config = make_adapter(args)
    info = await asyncio.to_thread(adapter.start, config)
    print(f"Connected: {info.device}, {len(info.channels)} channels at {info.effective_rate_hz:g} Hz (live EEG).")
    core = None
    try:
        if args.dry_run:
            session = LiveSwitchSession(None, info)
        else:
            from .client import CoreClient
            core = CoreClient(args.core)
            session = LiveSwitchSession(core, info)

        print("Contact check: sit still for 3 s...")
        sample = await record(adapter, 3.0)
        from .alpha import relative_alpha
        _, good = relative_alpha(sample[:, -int(2 * info.effective_rate_hz):], info.effective_rate_hz)
        print(f"Good contact on {int(good.sum())} of {len(good)} channels.")

        print(f"Calibration 1/2: keep your eyes OPEN and look at one point for {CALIBRATION_S:g} s.")
        cue()
        open_samples = await record(adapter, CALIBRATION_S)
        print(f"Calibration 2/2: CLOSE your eyes now. Open them at the double beep ({CALIBRATION_S:g} s).")
        cue()
        closed_samples = await record(adapter, CALIBRATION_S)
        cue(); cue()
        cal = session.calibrate(open_samples, closed_samples)
        print(f"Calibrated: eyes-closed alpha is {cal.ratio:.1f}x eyes-open. "
              "Hold your eyes closed for about a second to click.")

        if core is not None:
            await session.connect()
            print("Connected to the app as live EEG. Close your eyes to switch planet; Ctrl+C to stop.")
        while True:
            batch = await asyncio.to_thread(adapter.read_batch)
            if core is None:
                if session.switch.push(batch.samples_uv):
                    print("Eyes-closed click.")
                continue
            outcome = await session.step(batch)
            if outcome:
                if "skipped" in outcome:
                    print(f"Click ignored: {outcome['skipped']}.")
                else:
                    verdict = "accepted" if outcome["result"]["accepted"] else f"rejected ({outcome['result'].get('reason')})"
                    print(f"Click -> {outcome['target']}: app {verdict}.")
    finally:
        adapter.stop()
        if core is not None:
            await core.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Close your eyes to switch planets (live EEG alpha switch).")
    parser.add_argument("--device", choices=("octopus", "unicorn", "lsl"), required=True)
    parser.add_argument("--address", help="Octopus 16 BLE address (see python -m app.brain.octopus --scan)")
    parser.add_argument("--serial", help="Unicorn serial (default: first paired device)")
    parser.add_argument("--stream-name", help="LSL stream name")
    parser.add_argument("--stream-type", default="EEG", help="LSL stream type (default EEG)")
    parser.add_argument("--channels", type=int, nargs="*", help="zero-based channel numbers to use")
    parser.add_argument("--core", default="http://127.0.0.1:8000")
    parser.add_argument("--dry-run", action="store_true", help="print clicks only; do not connect to the app")
    args = parser.parse_args()
    if args.device == "octopus" and not args.address:
        parser.error("--address is required for the Octopus 16")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print("\nStopped.")
    except RuntimeError as err:
        print(f"Stopped: {err}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
