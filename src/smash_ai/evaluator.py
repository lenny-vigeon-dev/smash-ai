"""Turns what's on screen into a reward, for training.

`MatchEvaluator.update(canonical_frame)` is called once per observed frame and
returns the reward earned since the previous call:

    reward = DAMAGE_WEIGHT * (damage dealt to P2 - damage taken by P1)
             + STOCK_REWARD * (stocks P2 lost - stocks P1 lost)
             + HEAL_WEIGHT * (percent P1 healed - percent P2 healed)

plus a terminal +/-(WIN_REWARD + early) when the results screen shows up, where
early = EARLY_REWARD + TIME_WEIGHT * seconds left if the fight ended with time
on the clock, else 0 (the "TIME!" banner means it ran out). Winning early earns much more, and losing early costs
much more. A stock lost is recognised as
the victim's percent dropping back to 0, so no icon reading is needed. Percents come from
hud.read_percent; single-frame misreads and the frames where the HUD is
mid-animation are smoothed by `PercentTracker`.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from smash_ai import hud, results, timer

DAMAGE_WEIGHT = 0.01     # reward per percent of damage
STOCK_REWARD = 0.5       # per stock taken / lost (a KO is worth ~50% of damage)
WIN_REWARD = 1.0
CLOCK_EVERY = 3         # read the clock on every Nth update
EARLY_REWARD = 0.5       # flat extra for a fight that ends before the clock runs out
TIME_WEIGHT = 0.01       # per second left on the clock, on top of that
HEAL_WEIGHT = 0.005      # per percent P1 heals; opponent healing costs the same
MAX_JUMP = 60            # a single hit can't plausibly add more than this
CONFIRM = 2              # frames a reading must repeat to be accepted when it isn't a plausible rise


class PercentTracker:
    """Keeps a fighter's percent monotonic: it only rises (by plausible jumps)
    until a KO resets it to 0, so dropped digits, flipped digits and unreadable
    frames don't show up as damage.

    Anything that isn't a plausible rise (a drop, or a jump bigger than
    MAX_JUMP -- including a one-off misread that an *earlier* plausible-looking
    jump let through) is believed only once it repeats CONFIRM times in a row,
    same safeguard as ClockTracker: a single bad frame can't get "stuck" and
    silently kill the reward signal for the rest of the stock."""

    def __init__(self) -> None:
        self.value = 0
        self.kos = 0  # times the percent has been reset by a KO
        self.healed = 0  # percent recovered by the latest update (some moves/items heal)
        self._candidate: int | None = None
        self._seen = 0

    def update(self, reading: int | None) -> int:
        self.healed = 0
        if reading is None or reading == self.value:
            self._candidate, self._seen = None, 0
            return self.value
        if self.value < reading <= self.value + MAX_JUMP:
            self.value, self._candidate, self._seen = reading, None, 0
            return self.value
        near = self._candidate is not None and abs(reading - self._candidate) <= 1
        self._seen = self._seen + 1 if near else 1
        self._candidate = reading
        if self._seen >= CONFIRM:
            if reading == 0:  # a KO resets the percent
                self.kos += 1
            elif reading < self.value:
                self.healed = self.value - reading
            self.value, self._candidate, self._seen = reading, None, 0
        return self.value


class ClockTracker:
    """The clock only counts down, about a second per second, so a reading that
    is far from the last accepted one is probably a misread. Anything else is
    accepted once it repeats CONFIRM times in a row -- in either direction, so
    a wrong early value (or the clock vanishing during effects and returning
    much lower) can't leave it stuck."""

    MAX_DROP = 3   # plausible drop between two readings, in seconds
    CONFIRM = 3    # repeats needed to accept anything else

    def __init__(self) -> None:
        self.value: int | None = None
        self._candidate: int | None = None
        self._seen = 0

    def update(self, reading: int | None) -> int | None:
        if reading is None:
            return self.value
        if self.value is not None and 0 <= self.value - reading <= self.MAX_DROP:
            self.value, self._candidate, self._seen = reading, None, 0
            return self.value
        near = self._candidate is not None and abs(reading - self._candidate) <= 1
        self._seen = self._seen + 1 if near else 1
        self._candidate = reading
        if self._seen >= self.CONFIRM:
            self.value, self._candidate, self._seen = reading, None, 0
        return self.value


@dataclass
class Step:
    reward: float
    p1: int
    p2: int
    done: bool = False
    p1_won: bool | None = None
    seconds_left: int | None = None  # clock reading at the end (terminal step only)


class MatchEvaluator:
    def __init__(self) -> None:
        self.p1 = PercentTracker()
        self.p2 = PercentTracker()
        self.finished = False
        self.clock = ClockTracker()
        self._updates = 0
        self.timed_out = False

    def update(self, canonical_bgr: np.ndarray) -> Step:
        if self.finished:
            return Step(0.0, self.p1.value, self.p2.value, done=True)
        if not self.timed_out and results.is_time_up(canonical_bgr):
            self.timed_out = True
        if results.is_results_screen(canonical_bgr):
            self.finished = True
            won = results.p1_won(canonical_bgr)
            left = 0 if self.timed_out else (self.clock.value or 0)
            magnitude = WIN_REWARD + (EARLY_REWARD + TIME_WEIGHT * left if left > 0 else 0.0)
            return Step(magnitude if won else -magnitude, self.p1.value, self.p2.value, done=True, p1_won=won,
                        seconds_left=left)
        self._updates += 1
        if self._updates % CLOCK_EVERY == 1:  # the clock changes slowly; no need to read it every frame
            self.clock.update(timer.read_seconds_left(canonical_bgr)[0])
        before = (self.p1.value, self.p2.value, self.p1.kos, self.p2.kos)
        after1 = self.p1.update(hud.read_percent(canonical_bgr, 1)[0])
        after2 = self.p2.update(hud.read_percent(canonical_bgr, 2)[0])
        # A KO resets the victim's percent to 0; that drop isn't "damage".
        dealt = after2 - before[1] if self.p2.kos == before[3] else after2
        taken = after1 - before[0] if self.p1.kos == before[2] else after1
        reward = DAMAGE_WEIGHT * (dealt - taken) + HEAL_WEIGHT * (self.p1.healed - self.p2.healed) + STOCK_REWARD * ((self.p2.kos - before[3]) - (self.p1.kos - before[2]))
        return Step(reward, after1, after2)
