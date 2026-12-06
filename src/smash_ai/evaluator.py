"""Turns what's on screen into a reward, for training.

`MatchEvaluator.update(canonical_frame)` is called once per observed frame and
returns the reward earned since the previous call:

    reward = DAMAGE_WEIGHT * (damage dealt to P2 - damage taken by P1)
             + STOCK_REWARD * (stocks P2 lost - stocks P1 lost)

plus a terminal WIN_REWARD / -WIN_REWARD when the results screen shows up
when the last stock goes. A stock lost is recognised as the victim's percent
dropping back to 0, so no icon reading is needed. Percents come from
hud.read_percent; single-frame misreads and the frames where the HUD is
mid-animation are smoothed by `PercentTracker`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from smash_ai import hud, results

DAMAGE_WEIGHT = 0.01     # reward per percent of damage
STOCK_REWARD = 0.5       # per stock taken / lost (a KO is worth ~50% of damage)
WIN_REWARD = 1.0
MAX_JUMP = 60            # a single hit can't plausibly add more than this
CONFIRM = 2              # frames a reading must repeat to be accepted when it drops


class PercentTracker:
    """Keeps a fighter's percent monotonic: it only rises (by plausible jumps)
    until a KO resets it to 0, so dropped digits, flipped digits and unreadable
    frames don't show up as damage."""

    def __init__(self) -> None:
        self.value = 0
        self.kos = 0  # times the percent has been reset by a KO
        self._candidate: int | None = None
        self._seen = 0

    def update(self, reading: int | None) -> int:
        if reading is None or reading == self.value:
            self._candidate, self._seen = None, 0
        elif self.value < reading <= self.value + MAX_JUMP:
            self.value = reading
            self._candidate, self._seen = None, 0
        else:  # lower than before, or an implausible jump: only believe it if it repeats
            self._seen = self._seen + 1 if reading == self._candidate else 1
            self._candidate = reading
            if self._seen >= CONFIRM and reading == 0:  # a KO resets the percent
                self.value, self._candidate, self._seen = 0, None, 0
                self.kos += 1
        return self.value


@dataclass
class Step:
    reward: float
    p1: int
    p2: int
    done: bool = False
    p1_won: bool | None = None


class MatchEvaluator:
    def __init__(self) -> None:
        self.p1 = PercentTracker()
        self.p2 = PercentTracker()
        self.finished = False

    def update(self, canonical_bgr: np.ndarray) -> Step:
        if self.finished:
            return Step(0.0, self.p1.value, self.p2.value, done=True)
        if results.is_results_screen(canonical_bgr):
            self.finished = True
            won = results.p1_won(canonical_bgr)
            return Step(WIN_REWARD if won else -WIN_REWARD, self.p1.value, self.p2.value, done=True, p1_won=won)
        before = (self.p1.value, self.p2.value, self.p1.kos, self.p2.kos)
        after1 = self.p1.update(hud.read_percent(canonical_bgr, 1)[0])
        after2 = self.p2.update(hud.read_percent(canonical_bgr, 2)[0])
        # A KO resets the victim's percent to 0; that drop isn't "damage".
        dealt = after2 - before[1] if self.p2.kos == before[3] else after2
        taken = after1 - before[0] if self.p1.kos == before[2] else after1
        reward = DAMAGE_WEIGHT * (dealt - taken) + STOCK_REWARD * ((self.p2.kos - before[3]) - (self.p1.kos - before[2]))
        return Step(reward, after1, after2)
