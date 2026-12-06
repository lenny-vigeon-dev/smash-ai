"""Lightweight template-matching helpers for locating fixed UI elements
(character portraits, cursor icons) inside a screenshot."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np


def load_bgr(path: Path) -> np.ndarray:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(path)
    return img


def pil_to_bgr(pil_img) -> np.ndarray:
    arr = np.array(pil_img.convert("RGB"))
    return cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)


def match_template(screenshot_bgr: np.ndarray, template_bgr: np.ndarray, threshold: float = 0.55):
    """Returns (center_x, center_y, score) of the best match, or None."""
    result = cv2.matchTemplate(screenshot_bgr, template_bgr, cv2.TM_CCOEFF_NORMED)
    _, max_val, _, max_loc = cv2.minMaxLoc(result)
    if max_val < threshold:
        return None
    h, w = template_bgr.shape[:2]
    cx = max_loc[0] + w / 2
    cy = max_loc[1] + h / 2
    return (cx, cy, max_val)
