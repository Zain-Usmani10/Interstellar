# Recorded EEG: g.tec SSVEP dataset

Four LEDs flickering at 9, 10, 12 and 15 Hz; the decoder names the one watched from 8 EEG channels.
Causal filtering, 0.14 s visual latency, ITR with a 0.5 s gaze shift. Chance is 25 %; with this many trials, accuracy above 40% beats guessing (p < 0.05).
TRCA is trained on one session and tested on the other. CCA and FBCCA use no training.

## Subject 1

| Window | Trials | CCA | FBCCA | TRCA (cross-session) | Best ITR (bits/min) |
|---|---|---|---|---|---|
| 0.5 s | 40 | 72% | 68% | 55% | 42.9 |
| 1.0 s | 40 | 88% | 95% | 65% | 65.4 |
| 1.5 s | 40 | 95% | 98% | 65% | 53.8 |
| 2.0 s | 40 | 98% | 98% | 65% | 43.0 |
| 3.0 s | 40 | 98% | 100% | 82% | 34.3 |
| 4.0 s | 40 | 98% | 100% | 72% | 26.7 |

## Subject 2

| Window | Trials | CCA | FBCCA | TRCA (cross-session) | Best ITR (bits/min) |
|---|---|---|---|---|---|
| 0.5 s | 40 | 35% | 42% | 38% | 6.3 |
| 1.0 s | 40 | 50% | 60% | 40% | 15.8 |
| 1.5 s | 40 | 60% | 75% | 35% | 23.8 |
| 2.0 s | 40 | 52% | 80% | 35% | 23.1 |
| 3.0 s | 40 | 62% | 82% | 32% | 18.1 |
| 4.0 s | 40 | 62% | 88% | 28% | 16.8 |

## Why the trained method (TRCA) does worse here

TRCA builds templates by averaging trials, so each trial must start at the same phase of the flicker. In this recording it does not: phase-locking across trials ranges from 0.13 to 0.77 (1 = identical every trial, 0 = random). On generated phase-locked test signals the same TRCA code scores 100 %, and on random-phase ones it falls to chance (see the tests), so the gap comes from the stimulation setup, not the code. Phase-free FBCCA is the right decoder for this kind of free-running LED.

## Two targets (the app's planet choice)

FBCCA, 10 Hz vs 15 Hz, 2.0 s windows: **92%** on 40 recorded trials (chance 50 %, significant above 65%).

Limits: two subjects, short sessions, one lab setup. These numbers describe this recording, not every user.
