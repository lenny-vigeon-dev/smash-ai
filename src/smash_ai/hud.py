"""Reading the in-match HUD: each fighter's damage percent.

The percent is drawn in a fixed italic font, right-aligned, with its colour
shifting white -> yellow -> orange -> red with the damage. Digits are found by
correlating grayscale reference crops over a strip around the number (the
correlation ignores the fill colour; the strong black outline does the work).
Only the integer part is read -- tenths of a percent aren't worth the effort.

The hundreds digit is checked separately: the layout is right-aligned with a
~52 px pitch, and a "1" there is a large blob that's easy to tell from the
empty slot (which shows the portrait / stage).

Templates in templates/hud/ were cut from recorded fights (see
scripts/record_fight.py): `d<digit>_NN.png` are single digits (inner crop of
a 56 px cell), `h1_NN.png` the hundreds slot. Everything is in canonical-frame
coordinates, 1v1 layout: P1's HUD is on the left, P2's on the right.
"""

from __future__ import annotations

import functools
from pathlib import Path

import cv2
import numpy as np

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates" / "hud"

# Canonical-frame strip around each player's percent, 300 px wide, from this x.
STRIP_Y0 = 900
STRIP_HEIGHT = 110
STRIP_X0 = {1: 452, 2: 1184}
_ROW0, _ROW1 = 8, 104          # rows of the strip the digits live in
_COL0, _COL1 = 40, 222         # columns searched for digits

THRESHOLD = 0.7                # minimum correlation for a digit
ONES_RANGE = (105, 155)        # where the ones digit's centre can be (search-window coords)
TENS_OFFSET = 54               # tens centre = ones centre - 54, give or take
TENS_TOLERANCE = 20
HUNDREDS_OFFSET = 102
HUNDREDS_THRESHOLD = 0.8
_HUNDREDS_HALF = 28            # hundreds template half-width
_HUNDREDS_SLACK = 8            # extra search room either side


@functools.cache
def _digit_templates() -> tuple[tuple[str, np.ndarray], ...]:
    return tuple(
        (path.name[1], cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)) for path in sorted(TEMPLATES_DIR.glob("d?_*.png"))
    )


@functools.cache
def _hundreds_templates() -> tuple[tuple[str, np.ndarray], ...]:
    return tuple(
        (path.name[1], cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)) for path in sorted(TEMPLATES_DIR.glob("h?_*.png"))
    )


def _best_digit(window: np.ndarray, x_lo: float, x_hi: float) -> tuple[str, float, float] | None:
    """The best (digit, score, centre x) in `window` with centre inside [x_lo, x_hi]."""
    best: tuple[str, float, float] | None = None
    for digit, template in _digit_templates():
        result = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
        half = template.shape[1] / 2
        lo, hi = max(0, int(x_lo - half)), min(result.shape[1], int(x_hi - half) + 1)
        if lo >= hi:
            continue
        column = result[:, lo:hi]
        _, score, _, (x, _) = cv2.minMaxLoc(column)
        if score >= THRESHOLD and (best is None or score > best[1]):
            best = (digit, float(score), lo + x + half)
    return best


def _hundreds(gray: np.ndarray, ones_x: float) -> tuple[str, float] | None:
    centre = int(ones_x + _COL0 - HUNDREDS_OFFSET)
    x0 = centre - _HUNDREDS_HALF - _HUNDREDS_SLACK
    x1 = centre + _HUNDREDS_HALF + _HUNDREDS_SLACK
    if x0 < 0:
        return None
    window = gray[_ROW0:_ROW1, x0:max(x1, x0 + 1)]
    best: tuple[str, float] | None = None
    for digit, template in _hundreds_templates():
        if window.shape[1] < template.shape[1]:
            continue
        score = float(cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED).max())
        if score >= HUNDREDS_THRESHOLD and (best is None or score > best[1]):
            best = (digit, score)
    return best


def read_percent(canonical_bgr: np.ndarray, player: int) -> tuple[int | None, float]:
    """The damage percent (integer part) shown for `player` (1 or 2) in a canonical
    game frame, with the weakest digit's match score. (None, 0) if it can't be
    read (HUD hidden, mid-animation, between rounds...)."""
    x0 = STRIP_X0[player]
    gray = cv2.cvtColor(canonical_bgr[STRIP_Y0 : STRIP_Y0 + STRIP_HEIGHT, x0 : x0 + 300], cv2.COLOR_BGR2GRAY)
    window = gray[_ROW0:_ROW1, _COL0:_COL1]
    ones = _best_digit(window, *ONES_RANGE)
    if ones is None:
        return None, 0.0
    digits, scores = [ones[0]], [ones[1]]
    tens_x = ones[2] - TENS_OFFSET
    tens = _best_digit(window, tens_x - TENS_TOLERANCE, tens_x + TENS_TOLERANCE)
    if tens is not None:
        digits.insert(0, tens[0])
        scores.append(tens[1])
        hundreds = _hundreds(gray, ones[2])
        if hundreds is not None:
            digits.insert(0, hundreds[0])
            scores.append(hundreds[1])
    return int("".join(digits)), min(scores)
