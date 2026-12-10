"""Eyes-closed switch from live EEG (alpha band, 8-13 Hz).

Closing your eyes makes the 8-13 Hz "alpha" rhythm over the back of the head grow several
times stronger within about a second. It is the most reliable signal a dry-pin headset picks
up, so it makes a dependable one-bit switch: hold your eyes closed for a moment and the switch
fires once; open them to re-arm it.

Per update (every 0.25 s) over the last 2 s:
  relative alpha = power(8-13 Hz) / power(4-30 Hz), per channel (Welch spectrum),
  then the median over channels with good contact, so one loose pin cannot fake a click.

Calibration first: 10 s eyes open, 10 s eyes closed. The threshold sits between the two medians,
with hysteresis so the switch does not chatter, and calibration fails loudly if the two states
do not separate (usually poor contact).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np
from scipy import signal

ALPHA = (8.0, 13.0)
BROAD = (4.0, 30.0)
GOOD_RMS_UV = (1.0, 150.0)       # outside this a pin is loose (flat) or picking up movement/mains


@dataclass(frozen=True)
class AlphaConfig:
    fs: float
    window_s: float = 2.0
    hop_s: float = 0.25
    dwell_s: float = 1.0           # eyes must stay closed this long for one click
    release_s: float = 0.5         # and open this long before the next one
    min_good_fraction: float = 0.5
    min_ratio: float = 1.25        # closed median must be at least this many times the open median


@dataclass(frozen=True)
class Calibration:
    open_median: float
    closed_median: float
    on: float                      # fire above this ...
    off: float                     # ... re-arm below this

    @property
    def ratio(self) -> float:
        return self.closed_median / self.open_median if self.open_median > 0 else float("inf")


class CalibrationFailed(RuntimeError):
    pass


def calibrate(open_values, closed_values, config: AlphaConfig) -> Calibration:
    open_values, closed_values = np.asarray(open_values, float), np.asarray(closed_values, float)
    if len(open_values) < 8 or len(closed_values) < 8:
        raise CalibrationFailed("not enough clean data in one of the calibration phases")
    lo, hi = float(np.median(open_values)), float(np.median(closed_values))
    if not hi > config.min_ratio * lo:
        raise CalibrationFailed(f"eyes-closed alpha is only {hi / lo:.2f}x eyes-open (need {config.min_ratio}x): "
                                "check pin contact on the back of the head and try again")
    mid, gap = (lo + hi) / 2.0, hi - lo
    return Calibration(lo, hi, on=mid + 0.15 * gap, off=mid - 0.15 * gap)


def relative_alpha(window: np.ndarray, fs: float, min_good_fraction: float = 0.5):
    """(median relative alpha over good channels or None, good-channel mask) for one window."""
    finite = np.isfinite(window).all(axis=1)          # a railed pin shows up as NaN: never trust it
    x = signal.detrend(np.where(finite[:, None], window, 0.0), axis=1)
    rms = x.std(axis=1)
    good = finite & (rms >= GOOD_RMS_UV[0]) & (rms <= GOOD_RMS_UV[1])
    if good.sum() < max(1, int(np.ceil(min_good_fraction * len(good)))):
        return None, good
    freqs, psd = signal.welch(x[good], fs=fs, nperseg=min(x.shape[1], int(fs)), axis=1)
    band = lambda lo, hi: psd[:, (freqs >= lo) & (freqs < hi)].sum(axis=1)   # noqa: E731
    ratio = band(*ALPHA) / np.maximum(band(*BROAD), 1e-12)
    return float(np.median(ratio)), good


class AlphaSwitch:
    """Feed raw microvolt batches; returns 'closed' once per eyes-closed hold."""

    def __init__(self, config: AlphaConfig, n_channels: int):
        self.config = config
        self.size = int(round(config.window_s * config.fs))
        self.hop = int(round(config.hop_s * config.fs))
        self.buffer = deque(maxlen=self.size)
        self.n_channels = n_channels
        self.pending = 0
        self.calibration: Calibration | None = None
        self.latched = False
        self.above_s = self.below_s = 0.0
        self.last_value: float | None = None
        self.last_good = np.zeros(n_channels, dtype=bool)

    def _updates(self, samples: np.ndarray):
        """Yield relative alpha each time a hop of new samples has arrived and the window is full."""
        if samples.ndim != 2 or samples.shape[0] != self.n_channels:
            raise ValueError("samples must be (channels, n)")
        for column in samples.T:
            self.buffer.append(column)
            self.pending += 1
            if len(self.buffer) == self.size and self.pending >= self.hop:
                self.pending = 0
                value, good = relative_alpha(np.array(self.buffer).T, self.config.fs, self.config.min_good_fraction)
                self.last_value, self.last_good = value, good
                yield value

    def measure(self, samples: np.ndarray) -> list[float]:
        """Calibration helper: relative alpha values from good windows, no switching."""
        return [v for v in self._updates(samples) if v is not None]

    def push(self, samples: np.ndarray) -> list[str]:
        if self.calibration is None:
            raise RuntimeError("calibrate first")
        events = []
        for value in self._updates(samples):
            if value is None:                     # bad contact: forget partial holds, never fire
                self.above_s = self.below_s = 0.0
                continue
            if not self.latched:
                self.above_s = self.above_s + self.config.hop_s if value >= self.calibration.on else 0.0
                if self.above_s >= self.config.dwell_s:
                    self.latched, self.above_s = True, 0.0
                    events.append("closed")
            else:
                self.below_s = self.below_s + self.config.hop_s if value <= self.calibration.off else 0.0
                if self.below_s >= self.config.release_s:
                    self.latched, self.below_s = False, 0.0
        return events
