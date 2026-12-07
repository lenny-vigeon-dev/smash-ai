"""Reading the match clock (top right of the HUD, counting down as m:ss.cc).

Used to know how much time was left when a fight ended (see evaluator.py).
Only minutes and whole seconds are read, by correlating digit crops from
templates/timer/ (`t<digit>_NN.png`, cut from recordings) over three fixed
slots. Canonical-frame coordinates.
"""

from __future__ import annotations

import functools
from pathlib import Path

import cv2
import numpy as np

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates" / "timer"

STRIP = (1520, 20, 1920, 130)  # x0, y0, x1, y1
_ROW0, _ROW1 = 15, 95
# (x0, x1) of the minute, tens-of-seconds and seconds digits within the strip.
_SLOTS = ((135, 178), (200, 242), (238, 282))
_MARGIN = 14
THRESHOLD = 0.8
_MAX_MINUTE_DIGIT = 3


@functools.cache
def _templates() -> tuple[tuple[int, np.ndarray], ...]:
    return tuple((int(p.name[1]), cv2.imread(str(p), cv2.IMREAD_GRAYSCALE)) for p in sorted(TEMPLATES_DIR.glob("t?_*.png")))


def read_seconds_left(canonical_bgr: np.ndarray) -> tuple[int | None, float]:
    """Seconds left on the match clock, and the weakest digit's match score;
    (None, score) when the clock can't be read confidently (hidden, covered by
    an effect, no clock in this rule set...)."""
    x0, y0, x1, y1 = STRIP
    gray = cv2.cvtColor(canonical_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    digits, weakest = [], 1.0
    for slot, (a, b) in enumerate(_SLOTS):
        window = gray[_ROW0:_ROW1, a - _MARGIN : b + _MARGIN]
        best_score, best_digit = -1.0, 0
        for digit, template in _templates():
            if slot == 0 and digit > _MAX_MINUTE_DIGIT:
                continue
            score = float(cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED).max())
            if score > best_score:
                best_score, best_digit = score, digit
        weakest = min(weakest, best_score)
        digits.append(best_digit)
    if weakest < THRESHOLD or digits[1] > 5:
        return None, weakest
    return digits[0] * 60 + digits[1] * 10 + digits[2], weakest
