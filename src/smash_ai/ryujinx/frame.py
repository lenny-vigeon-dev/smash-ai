"""Extracts the actual in-game render from a captured Ryujinx window and
produces model-ready observation frames.

Ryujinx draws its own menu bar and status bar *inside* its client area (they
aren't OS window chrome, so GetClientRect/PrintWindow capture them too), and
letterboxes/pillarboxes the 16:9 game into whatever space is left between
them -- see game_viewport().
"""

from __future__ import annotations


import cv2
import numpy as np

from smash_ai.ryujinx.capture import capture_window
from smash_ai.ryujinx.vision import pil_to_bgr

# Heights of Ryujinx's own menu bar (top) and status bar (bottom), in client
# pixels. Measured on a 1280x720 capture (flat colors 32,32,32 and 45,45,45);
# they don't scale with the window size.
MENU_BAR_HEIGHT = 35
STATUS_BAR_HEIGHT = 22

GAME_ASPECT = 16 / 9

# Old fixed crop for a 1280x720 window (bars removed, but still including the
# ~50px pillarbox bars on each side). Only kept because the character-select
# panel templates were captured in this space -- remove once they're retaken
# through crop_game().

DEFAULT_SIZE = (512, 288)  # (width, height)

# Matches Smash's docked render resolution. Templates, regions and grid
# coordinates are all expressed in this space (see to_canonical).
CANONICAL_SIZE = (1920, 1080)


def game_viewport(width: int, height: int) -> tuple[int, int, int, int]:
    """(x0, y0, x1, y1) of the game render within a `width`x`height` window
    capture: the space between Ryujinx's bars, then trimmed to 16:9 (sides
    if it's too wide, top/bottom if it's too tall), centered -- matching how
    Ryujinx fits the game in."""
    top, bottom = MENU_BAR_HEIGHT, height - STATUS_BAR_HEIGHT
    avail_w, avail_h = width, bottom - top
    if avail_w > avail_h * GAME_ASPECT:
        game_w = round(avail_h * GAME_ASPECT)
        x0 = (avail_w - game_w) // 2
        return x0, top, x0 + game_w, bottom
    game_h = round(avail_w / GAME_ASPECT)
    y0 = top + (avail_h - game_h) // 2
    return 0, y0, avail_w, y0 + game_h


def crop_game(frame: np.ndarray) -> np.ndarray:
    """Crops a raw window capture down to just the 16:9 game render."""
    x0, y0, x1, y1 = game_viewport(frame.shape[1], frame.shape[0])
    return frame[y0:y1, x0:x1]


def to_canonical(raw_bgr: np.ndarray) -> np.ndarray:
    """Raw window capture -> the game render alone at CANONICAL_SIZE, so every
    template and coordinate in the project lives in one resolution-independent
    space regardless of the window's size or aspect ratio."""
    game = crop_game(raw_bgr)
    interpolation = cv2.INTER_AREA if game.shape[1] > CANONICAL_SIZE[0] else cv2.INTER_CUBIC
    return cv2.resize(game, CANONICAL_SIZE, interpolation=interpolation)


def capture_game(hwnd: int) -> np.ndarray:
    """Captures `hwnd` as a canonical game frame (BGR)."""
    return to_canonical(pil_to_bgr(capture_window(hwnd)))


def extract_frame(
    frame_bgr: np.ndarray,
    mode: str = "rgb",
    size: tuple[int, int] = DEFAULT_SIZE,
) -> np.ndarray:
    """Crops a BGR frame (this project's convention throughout -- see
    vision.py/pil_to_bgr) to the in-game viewport and downscales it to `size`
    using area interpolation. `mode` is "rgb" or "gray" (the *output* color
    space -- "rgb" converts BGR -> RGB since that's the conventional channel
    order for ML frameworks/datasets)."""
    if mode not in ("rgb", "gray"):
        raise ValueError(f"mode must be 'rgb' or 'gray', got {mode!r}")

    cropped = crop_game(frame_bgr)

    if mode == "gray":
        cropped = cv2.cvtColor(cropped, cv2.COLOR_BGR2GRAY)
    else:
        cropped = cv2.cvtColor(cropped, cv2.COLOR_BGR2RGB)

    return cv2.resize(cropped, size, interpolation=cv2.INTER_AREA)



