"""Detects the post-match results screen (the ranked list shown after "GAME!"
or "TIME!"), which is how recording knows a fight is over.

Whole-frame matching can't do this -- the stage behind a fight changes every
match -- but the results screen is a fixed layout: a gold laurel "1" at the
top left and a "2" below it, whoever won. Both are matched in the canonical
frame (see ryujinx/frame.py), and both must be present.

The "1" is matched as a mask of its gold pixels, not as grayscale: the
backdrop behind it takes the winner's colours, which wrecks grayscale matching.
"""

from __future__ import annotations

import functools
from pathlib import Path

import cv2
import numpy as np

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates" / "results"

# Where each template was cut from (x0, y0, x1, y1) in the canonical frame; it is
# searched for in that box grown by SEARCH_MARGIN, at half resolution.
_REGIONS = {
    "rank1": (325, 30, 665, 340),
    "rank2": (165, 675, 325, 850),
}
SEARCH_MARGIN = 40
# Measured: every fight, menu and attract frame scored <= 0.22, results screens >= 0.81.
THRESHOLD = 0.6


def _gold(bgr: np.ndarray) -> np.ndarray:
    return cv2.inRange(cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV), (18, 140, 150), (36, 255, 255))


def _half(gray: np.ndarray) -> np.ndarray:
    return cv2.resize(gray, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)


@functools.cache
def _templates() -> dict[str, np.ndarray]:
    files = {"rank1": "rank1_gold.png", "rank2": "rank2.png"}
    return {name: _half(cv2.imread(str(TEMPLATES_DIR / file), cv2.IMREAD_GRAYSCALE)) for name, file in files.items()}


def results_score(canonical_bgr: np.ndarray) -> float:
    """How well both results-screen landmarks match (the weaker of the two, 0..1)."""
    images = {"rank1": _gold(canonical_bgr), "rank2": cv2.cvtColor(canonical_bgr, cv2.COLOR_BGR2GRAY)}
    height, width = images["rank2"].shape
    worst = 1.0
    for name, template in _templates().items():
        x0, y0, x1, y1 = _REGIONS[name]
        area = _half(images[name][max(0, y0 - SEARCH_MARGIN) : min(height, y1 + SEARCH_MARGIN),
                          max(0, x0 - SEARCH_MARGIN) : min(width, x1 + SEARCH_MARGIN)])
        worst = min(worst, float(cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED).max()))
    return worst


def is_results_screen(canonical_bgr: np.ndarray) -> bool:
    return results_score(canonical_bgr) >= THRESHOLD


# The red "P1" tag sits at the top left of the results screen when player 1 won;
# when they lost it sits on the runner-up panel instead. Measured: 0.235 vs 0.0.
_P1_TAG = (70, 140, 290, 260)  # x0, y0, x1, y1
_P1_TAG_MIN_RED = 0.1


def p1_won(canonical_bgr: np.ndarray) -> bool:
    """On a results screen, whether player 1 came first."""
    x0, y0, x1, y1 = _P1_TAG
    b, g, r = (canonical_bgr[y0:y1, x0:x1, c].astype(np.int16) for c in range(3))
    return float(((r > 170) & (g < 80) & (b < 90)).mean()) >= _P1_TAG_MIN_RED


# The "TIME!" banner shown for ~1.5 s when the clock runs out (a KO shows "GAME!"
# instead, whose letters correlate at only ~0.59). Measured: 0.96-1.00 vs <= 0.59.
_TIME_BANNER = TEMPLATES_DIR / "time_banner.png"
_TIME_SEARCH = (300, 200, 1600, 700)  # x0, y0, x1, y1 searched, at half resolution
TIME_UP_THRESHOLD = 0.8


@functools.cache
def _time_template() -> np.ndarray:
    return cv2.imread(str(_TIME_BANNER), cv2.IMREAD_GRAYSCALE)


def is_time_up(canonical_bgr: np.ndarray) -> bool:
    """Whether the "TIME!" banner is on screen (the match ended on the clock)."""
    x0, y0, x1, y1 = _TIME_SEARCH
    area = _half(cv2.cvtColor(canonical_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY))
    return float(cv2.matchTemplate(area, _time_template(), cv2.TM_CCOEFF_NORMED).max()) >= TIME_UP_THRESHOLD
