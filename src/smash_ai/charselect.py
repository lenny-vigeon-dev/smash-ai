"""Character-select grid: the roster's layout, and reading which fighter the
cursor is on.

The cursor is a continuous analog-stick-driven position (not discrete
per-cell d-pad steps -- short d-pad taps do nothing here; verified
empirically), so navigation is closed-loop: push, look at which fighter the P1
info panel shows as hovered, push again (see navigator.pick_character). The
panel is read by matching it against one reference crop per fighter; it's far
more reliable than locating the hand token, whose selection hotspot sits
offset from where it's drawn.

Everything here is in canonical-frame coordinates (see ryujinx/frame.py:
to_canonical), so it holds for any window size.
"""

from __future__ import annotations

import functools
from pathlib import Path

import cv2
import numpy as np

from smash_ai.ryujinx.vision import load_bgr


# The tile grid in the canonical 1920x1080 frame: top-left corner of tile
# (1, 1) and the pitch between tiles (measured from the dark gap lines
# between tiles).
GRID_X0 = 105.0
GRID_Y0 = 84.0
TILE_W = 144.0
TILE_H = 82.0

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"

# True (row, col) grid positions, both 1-indexed, of the roster on the
# reference save as of 2026-12-05 (cell (7, 12) is "Random"). Checked against
# a full-grid screenshot; navigation relies on these being the real layout,
# since it steers by which fighter the P1 panel says is hovered.
CHARACTER_POSITIONS = {
    "banjo_and_kazooie": (7, 3),
    "bayonetta": (6, 4),
    "bowser": (2, 4),
    "bowser_jr": (5, 10),
    "byleth": (7, 5),
    "captain_falcon": (1, 12),
    "chrom": (3, 5),
    "cloud": (6, 2),
    "corrin": (6, 3),
    "daisy": (2, 3),
    "dark_pit": (3, 9),
    "dark_samus": (1, 5),
    "diddy_kong": (4, 3),
    "donkey_kong": (1, 2),
    "dr_mario": (2, 8),
    "duck_hunt": (5, 11),
    "falco": (2, 10),
    "fox": (1, 8),
    "ganondorf": (3, 2),
    "greninja": (5, 5),
    "hero": (7, 2),
    "ice_climbers": (2, 5),
    "ike": (4, 1),
    "incineroar": (6, 11),
    "inkling": (6, 5),
    "isabelle": (6, 10),
    "jigglypuff": (2, 1),
    "joker": (7, 1),
    "kazuya": (7, 10),
    "ken": (6, 1),
    "king_dedede": (4, 6),
    "king_k_rool": (6, 9),
    "kirby": (1, 7),
    "link": (1, 3),
    "little_mac": (5, 4),
    "lucario": (4, 8),
    "lucas": (4, 4),
    "lucina": (2, 12),
    "luigi": (1, 10),
    "mario": (1, 1),
    "marth": (2, 11),
    "mega_man": (5, 1),
    "meta_knight": (3, 6),
    "mewtwo": (3, 3),
    "min_min": (7, 6),
    "mr_game_and_watch": (3, 7),
    "ness": (1, 11),
    "olimar": (4, 7),
    "pac_man": (5, 7),
    "palutena": (5, 6),
    "peach": (2, 2),
    "pichu": (2, 9),
    "pikachu": (1, 9),
    "piranha_plant": (6, 12),
    "pit": (3, 8),
    "pokemon_trainer": (4, 2),
    "pyra_mythra": (7, 9),
    "richter": (6, 8),
    "ridley": (6, 6),
    "rob": (4, 9),
    "robin": (5, 8),
    "rosalina_and_luma": (5, 3),
    "roy": (3, 4),
    "ryu": (5, 12),
    "samus": (1, 4),
    "sephiroth": (7, 8),
    "sheik": (2, 6),
    "shulk": (5, 9),
    "simon": (6, 7),
    "snake": (3, 12),
    "sonic": (4, 5),
    "sora": (7, 11),
    "steve": (7, 7),
    "terry": (7, 4),
    "toon_link": (4, 10),
    "villager": (4, 12),
    "wario": (3, 11),
    "wii_fit_trainer": (5, 2),
    "wolf": (4, 11),
    "yoshi": (1, 6),
    "young_link": (3, 1),
    "zelda": (2, 7),
    "zero_suit_samus": (3, 10),
}


def cell_center(row: float, col: float) -> tuple[float, float]:
    """Center of grid cell (row, col) in canonical-frame pixels."""
    return GRID_X0 + (col - 0.5) * TILE_W, GRID_Y0 + (row - 0.5) * TILE_H


# Bottom-left P1 info panel (portrait + name + "Player 1" + controller badge),
# in the canonical frame. It shows the *hovered* fighter, and looks the same
# once that fighter is confirmed. Templates are stored (and compared) at
# PANEL_SIZE rather than full size -- plenty to tell fighters apart.
PANEL_REGION = (667, 1080, 0, 960)  # y0, y1, x0, x1
PANEL_SIZE = (480, 207)  # (width, height)

# Minimum NCC score for the best-matching fighter, and how far it has to beat
# the runner-up (similar fighters like Samus / Dark Samus score close).
HOVER_THRESHOLD = 0.75
HOVER_MARGIN = 0.08


# The live crop is searched against each template over +/- this many template
# pixels: depending on the window size the crop/resize rounding shifts the
# panel by a pixel or two, which otherwise costs a lot of correlation.
PANEL_SHIFT = 3


def panel_crop(canonical_bgr: np.ndarray, shift: int = 0) -> np.ndarray:
    """The P1 panel at PANEL_SIZE, plus `shift` extra template-pixels of
    context on every side (edge-replicated where the panel touches the frame)."""
    y0, y1, x0, x1 = PANEL_REGION
    panel = canonical_bgr[y0:y1, x0:x1]
    if shift == 0:
        return cv2.resize(panel, PANEL_SIZE, interpolation=cv2.INTER_AREA)
    kx = shift * (x1 - x0) / PANEL_SIZE[0]
    ky = shift * (y1 - y0) / PANEL_SIZE[1]
    px, py = round(kx), round(ky)
    panel = cv2.copyMakeBorder(panel, py, py, px, px, cv2.BORDER_REPLICATE)
    return cv2.resize(panel, (PANEL_SIZE[0] + 2 * shift, PANEL_SIZE[1] + 2 * shift), interpolation=cv2.INTER_AREA)


def _shifted_score(panel: np.ndarray, template: np.ndarray) -> float:
    return float(cv2.matchTemplate(panel, template, cv2.TM_CCOEFF_NORMED).max())


@functools.cache
def _panel_templates() -> dict[str, np.ndarray]:
    return {name: load_bgr(TEMPLATES_DIR / f"char_{name}_confirmed.png") for name in CHARACTER_POSITIONS}


def identify_hovered_character(canonical_bgr: np.ndarray) -> tuple[str | None, float]:
    """Which fighter the P1 panel shows in a canonical game frame, plus the
    best match score. None if nothing is hovered (hand off the grid, not
    joined yet, the Random tile...)."""
    panel = panel_crop(canonical_bgr, PANEL_SHIFT)
    scores = sorted(((_shifted_score(panel, tpl), name) for name, tpl in _panel_templates().items()), reverse=True)
    (best, name), (runner_up, _) = scores[0], scores[1]
    if best >= HOVER_THRESHOLD and best - runner_up >= HOVER_MARGIN:
        return name, best
    return None, best
