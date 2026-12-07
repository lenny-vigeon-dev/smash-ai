"""Drives one Ryujinx instance from game boot to an active Smash Ultimate
match: Title -> Smash -> Rulesets -> Character Select -> fight start.

Uses a classify-then-act loop for the early, less deterministic screens
(title/attract-mode footage varies and needs a variable number of presses to
skip), and closed-loop navigation for the structured screens (rulesets list,
character grid). Every capture is a canonical game frame (see
ryujinx/frame.py), so all of it is independent of the window size.
"""

from __future__ import annotations

import math
import random
import time
from pathlib import Path

from smash_ai.charselect import (
    CHARACTER_POSITIONS,
    TILE_H,
    TILE_W,
    cell_center,
    identify_hovered_character,
)
from smash_ai.debug_view import show_cursor_map
from smash_ai.rulesets import select_ruleset
from smash_ai.ryujinx.classifier import ImageLibrary
from smash_ai.ryujinx.frame import capture_game
from smash_ai.ryujinx.gamepad import NINTENDO_A, VirtualPad

SCREENS_LIBRARY_DIR = Path(__file__).resolve().parents[2] / "templates" / "screens"

TAP_HOLD = 0.2

# Character-select cursor movement tuning (see charselect.py docstring --
# this is a continuous analog-stick cursor, not a discrete grid). Verified
# empirically: short (~0.15s) pushes from a standstill barely move it, so a
# longer push is needed just to get it moving off the pre-join position.
# Also verified: with a short (~0.6-0.8s) gap between corrective pushes, the
# cursor's momentum carries over and compounds across pushes, causing severe
# overshoot (observed: ran away past the target to the far edge of the grid)
# -- a longer gap (~1.6s) lets that momentum fully decay so each push's
# distance stays small and predictable.
CHARSELECT_ENTRY_HOLD = 0.6
CHARSELECT_SCALE_MIN = 100.0
CHARSELECT_SCALE_MAX = 2000.0
CHARSELECT_HOME_DOWN_HOLD = 0.45
CHARSELECT_HOME_HOLD = 1.6  # long enough to cross the whole screen
CHARSELECT_ENTRY_ATTEMPTS = 4  # entry pushes before assuming P1 has joined
CHARSELECT_STEP_GAP = 1.6
# Push hold time scales with the distance still to cover (clamped) rather than
# being fixed -- covers large distances in fewer steps while still allowing
# small, precise corrections close to the target.
CHARSELECT_STEP_HOLD_MAX = 0.45
CHARSELECT_FINE_HOLD = 0.2  # below this the hold stays put and the stick deflection shrinks instead
CHARSELECT_FINE_MAGNITUDE_MIN = 0.25
CHARSELECT_FINE_MAGNITUDE_FLOOR = 0.12
CHARSELECT_DAMP_FLOOR = 0.2
CHARSELECT_STEP_HOLD_SCALE = 490.0  # canonical px of cursor travel per second of hold
# Before confirming, look again after a short settle pause and require the
# same fighter to still be hovered. Verified empirically: a run once confirmed
# one row off (adjacent character) -- the only plausible cause is an
# in-motion read getting confirmed before the cursor settled.
CHARSELECT_CONFIRM_SETTLE = 0.5
# Consecutive 1s reads clear of every menu screen before a match counts as started.
IN_MATCH_QUIET_READS = 6
# Consecutive no-fighter-hovered reads before treating the hand as off the
# grid rather than a transient mid-animation read.
CHARSELECT_BLANK_READS = 2


def _stick_push(pad: VirtualPad, x: float, y: float, hold: float, gap: float) -> None:
    pad.left_stick(x, y)
    time.sleep(hold)
    pad.left_stick(0.0, 0.0)
    time.sleep(gap)


class NavigationError(RuntimeError):
    pass


def _capture(hwnd):
    return capture_game(hwnd)


def boot_to_main_hub(hwnd, pad: VirtualPad, *, max_steps: int = 25) -> None:
    """From just-booted (still loading/splash/attract) to the main hub with
    Smash already highlighted."""
    library = ImageLibrary.load(SCREENS_LIBRARY_DIR)

    for _ in range(max_steps):
        shot = _capture(hwnd)
        result = library.classify(shot, threshold=0.55)
        label = result[0] if result else None

        if label == "main_hub":
            return
        if label == "loading_black":
            time.sleep(2.0)
            continue
        # title_press_any_button, attract_demo, or unrecognized: advance.
        pad.tap(NINTENDO_A, hold=TAP_HOLD, post_delay=1.5)

    raise NavigationError(f"Never reached main_hub after {max_steps} steps")


def enter_rulesets_list(hwnd, pad: VirtualPad) -> None:
    """From the main hub (Smash tile highlighted) through the Smash submenu to
    the Rulesets list."""
    library = ImageLibrary.load(SCREENS_LIBRARY_DIR)

    # Confirm "Smash" tile.
    pad.tap(NINTENDO_A, hold=TAP_HOLD, post_delay=1.5)

    for _ in range(10):
        shot = _capture(hwnd)
        result = library.classify(shot, threshold=0.55)
        label = result[0] if result else None
        if label == "smash_submenu":
            break
        if label == "main_hub":
            # Didn't register; try again.
            pad.tap(NINTENDO_A, hold=TAP_HOLD, post_delay=1.5)
            continue
        time.sleep(0.8)
    else:
        raise NavigationError("Never reached the Smash submenu")

    # Confirm "Smash" (top option, default-highlighted).
    pad.tap(NINTENDO_A, hold=TAP_HOLD, post_delay=1.5)

    for _ in range(10):
        shot = _capture(hwnd)
        result = library.classify(shot, threshold=0.55)
        label = result[0] if result else None
        if label == "rulesets_list":
            break
        time.sleep(0.8)
    else:
        raise NavigationError("Never reached the Rulesets screen")


def enter_smash_rules(hwnd, pad: VirtualPad, ruleset_name: str) -> None:
    """From the main hub (Smash tile highlighted) through the Smash submenu
    and into the named ruleset, landing on the character-select screen."""
    enter_rulesets_list(hwnd, pad)
    select_ruleset(pad, lambda: _capture(hwnd), ruleset_name)


def _ensure_char_select(hwnd) -> None:
    library = ImageLibrary.load(SCREENS_LIBRARY_DIR)
    for _ in range(10):
        shot = _capture(hwnd)
        result = library.classify(shot, threshold=0.55)
        if result and result[0] == "char_select":
            return
        time.sleep(0.8)
    raise NavigationError("Never reached Character Select")


def _home_hand_onto_grid(pad: VirtualPad) -> None:
    """Gets a hand that is somewhere unknown (header, footer panels, outside
    the grid) onto the top-left of the character grid without seeing it.

    The hand is clamped to the screen, so pushing it well past the top-left
    corner puts it at a known spot; fixed pushes down and right from there
    land it on the grid's upper-left tiles regardless of where it started."""
    _stick_push(pad, -1.0, 1.0, CHARSELECT_HOME_HOLD, 0.8)
    _stick_push(pad, 0.0, -1.0, CHARSELECT_HOME_DOWN_HOLD, 1.0)
    _stick_push(pad, 1.0, 0.0, 0.25, CHARSELECT_STEP_GAP)


def pick_character(
    hwnd,
    pad: VirtualPad,
    character: str,
    *,
    max_steps: int = 80,
    debug_view: bool = False,
    confirm: bool = True,
) -> None:
    """From the character-select screen, moves the cursor to `character` and
    confirms it (`confirm=False` stops on the fighter without pressing A, for
    tooling that only needs the hover state). `debug_view` draws the chase in
    the terminal.

    Steers by what the game says is hovered (the P1 panel, see
    charselect.identify_hovered_character) rather than by the hand token's
    pixel position -- that has an offset hotspot, and an unreliable
    detector. While a known fighter is hovered, moves along one axis at a
    time: first onto the target's row, then along that row. A is only
    pressed once the panel shows the target, twice in a row.
    """
    _ensure_char_select(hwnd)

    character = character.lower()
    if character not in CHARACTER_POSITIONS:
        raise NavigationError(f"Unknown character position for {character!r}")
    target_row, target_col = CHARACTER_POSITIONS[character]
    target_px = cell_center(target_row, target_col)

    # The hand starts in the bottom panel area, below the grid, so entry pushes
    # lean upward (stick +y is up here; a balanced up/right/down/left cycle nets out to no movement).
    entry_directions = [(0.0, 1.0), (0.0, 1.0), (1.0, 0.0), (0.0, 1.0), (-1.0, 0.0), (0.0, 1.0)]
    entry_attempt = 0
    joined = False
    blank_reads = 0
    last_hovered: str | None = None
    last_pos: tuple[float, float] | None = None
    boost = 1.0
    # Cursor speed is not constant across setups (window size / emulation speed
    # change it), so it is re-estimated from every push whose start and end
    # fighters are both known, and cut sharply whenever a push flies off the grid.
    scale = CHARSELECT_STEP_HOLD_SCALE
    homed = False
    last_dir: tuple[int, int] | None = None
    damp = 1.0
    pending: tuple[tuple[float, float], float, float, float] | None = None  # (start px, sx, sy, hold)

    def _show(shot, hovered, status: str) -> None:
        if debug_view:
            show_cursor_map(
                (shot.shape[1], shot.shape[0]), last_pos, target_px, lost=hovered is None,
                status=f"hovered={hovered or '-'}  {status}",
            )

    for _ in range(max_steps):
        shot = _capture(hwnd)
        hovered, _score = identify_hovered_character(shot)
        if hovered is not None:
            joined = True
            new_pos = cell_center(*CHARACTER_POSITIONS[hovered])
            if homed:
                # Homing starts from the screen corner and pushes down for a known
                # time, so the first tile seen afterwards measures the cursor speed.
                scale = min(CHARSELECT_SCALE_MAX, max(CHARSELECT_SCALE_MIN, new_pos[1] / CHARSELECT_HOME_DOWN_HOLD))
                homed = False
                pending = None
            if pending is not None:
                (px0, py0), psx, psy, phold = pending
                moved = (new_pos[0] - px0) * psx - (new_pos[1] - py0) * psy  # screen y = -stick y
                if moved > 1.0:
                    scale = min(CHARSELECT_SCALE_MAX, max(CHARSELECT_SCALE_MIN, 0.5 * scale + 0.5 * moved / phold))
                pending = None
            last_pos = new_pos

        if hovered == character:
            _show(shot, hovered, "on target, settling")
            time.sleep(CHARSELECT_CONFIRM_SETTLE)
            if identify_hovered_character(_capture(hwnd))[0] == character:
                if confirm:
                    pad.tap(NINTENDO_A, hold=TAP_HOLD, post_delay=1.5)
                return
            continue

        if hovered is not None:
            blank_reads = 0
            # Same fighter as after the previous push: that push was too short
            # to leave the cell (short pushes from a standstill barely move it).
            boost = min(boost * 1.5, 4.0) if hovered == last_hovered else 1.0
            last_hovered = hovered
            row, col = CHARACTER_POSITIONS[hovered]
            if row != target_row:
                cells = target_row - row
                distance = abs(cells) * TILE_H
                # Stick y is inverted relative to screen y.
                sx, sy = 0.0, -math.copysign(1.0, cells)
                axis = "row"
            else:
                cells = target_col - col
                distance = abs(cells) * TILE_W
                sx, sy = math.copysign(1.0, cells), 0.0
                axis = "col"
            # Direction flips (we overshot) shrink the next push; any other
            # push resets the damping.
            direction = (int(sx), int(sy))
            if last_dir is not None and direction == (-last_dir[0], -last_dir[1]):
                damp = max(CHARSELECT_DAMP_FLOOR, damp * 0.6)
            else:
                damp = 1.0
            last_dir = direction

            hold_raw = distance / scale * boost
            if hold_raw >= CHARSELECT_FINE_HOLD:
                hold, magnitude = min(CHARSELECT_STEP_HOLD_MAX, hold_raw), 1.0
            else:
                # Short full-deflection taps coast several tiles on momentum, so
                # small moves use a gentler stick instead of an ever shorter hold.
                hold = CHARSELECT_FINE_HOLD
                magnitude = max(CHARSELECT_FINE_MAGNITUDE_MIN, hold_raw / CHARSELECT_FINE_HOLD)
            magnitude = max(CHARSELECT_FINE_MAGNITUDE_FLOOR, magnitude * damp)
            _show(shot, hovered, f"at ({row},{col}) -> {axis} {cells:+d}, hold {hold:.2f}s x{magnitude:.2f}")
            # Only full-deflection, longer pushes are a clean speed measurement.
            pending = (last_pos, sx, sy, hold) if magnitude == 1.0 and hold >= CHARSELECT_FINE_HOLD else None
            _stick_push(pad, sx * magnitude, sy * magnitude, hold, CHARSELECT_STEP_GAP)
            continue

        last_hovered = None
        boost = 1.0
        if not joined:
            # Player 1 hasn't joined yet (no roaming hand at all) -- varying
            # the push direction is what reliably makes it join (verified
            # empirically; one repeated direction could fail 60 times running).
            _show(shot, hovered, f"waiting for P1 to join (push {entry_attempt + 1})")
            ex, ey = entry_directions[entry_attempt % len(entry_directions)]
            _stick_push(pad, ex, ey, CHARSELECT_ENTRY_HOLD, 1.2)
            entry_attempt += 1
            if entry_attempt >= CHARSELECT_ENTRY_ATTEMPTS:
                # Probably joined already but with the hand off the grid.
                joined = True
            continue

        # Joined, but no fighter hovered: the hand left the grid (header,
        # edges, bottom panels) -- usually by overshooting the last push.
        blank_reads += 1
        if blank_reads < CHARSELECT_BLANK_READS:
            _show(shot, hovered, f"no fighter hovered ({blank_reads}/{CHARSELECT_BLANK_READS})")
            time.sleep(0.4)
            continue
        blank_reads = 0
        if pending is not None:
            scale = min(CHARSELECT_SCALE_MAX, scale * 1.5)  # the last push flew off the grid: faster than thought
            pending = None
        _show(shot, hovered, "off grid -> homing via the top-left corner")
        _home_hand_onto_grid(pad)
        homed = True

    raise NavigationError(f"Could not reach character {character!r} in {max_steps} steps")


MAX_COSTUMES = 7  # R cycles through a fighter's alternate costumes, wrapping after this many presses


def start_fight(hwnd, pad: VirtualPad, *, randomize_costume: bool = True) -> int:
    """From character-select with the fighter confirmed, starts the match.

    `randomize_costume` cycles R a random 0..MAX_COSTUMES times first, landing
    on a random costume/colour for the confirmed fighter -- so recordings and
    self-play vary the fighter's look instead of always using the default,
    which matters once the model has to recognise its own fighter from any
    position (e.g. playing as P2). Returns how many times R was pressed (0 if
    `randomize_costume` is False)."""
    library = ImageLibrary.load(SCREENS_LIBRARY_DIR)

    for _ in range(10):
        shot = _capture(hwnd)
        result = library.classify(shot, threshold=0.55)
        if result and result[0] == "ready_to_fight":
            break
        time.sleep(0.6)
    else:
        raise NavigationError("Fighter confirmation ('Ready to Fight') never appeared")

    costume = random.randint(0, MAX_COSTUMES) if randomize_costume else 0
    for _ in range(costume):
        pad.tap("r", hold=TAP_HOLD, post_delay=0.3)

    pad.tap("start", hold=TAP_HOLD, post_delay=2.0)
    return costume

    # Whole-frame matching can't recognise a match on its own (the stage
    # backdrop changes every game), so besides a direct "in_match" hit, a match
    # counts as started once the screen has stayed clear of every known menu /
    # loading screen for several consecutive seconds (past the VS splash).
    quiet = 0
    for _ in range(40):
        shot = _capture(hwnd)
        result = library.classify(shot, threshold=0.5)
        if result and result[0] == "in_match":
            return
        known = library.classify(shot, threshold=0.7)
        quiet = 0 if known and known[0] != "in_match" and known[0] != "attract_demo" else quiet + 1
        if quiet >= IN_MATCH_QUIET_READS:
            return
        time.sleep(1.0)

    raise NavigationError("Match never started after pressing Start")


def boot_to_fight(hwnd, pad: VirtualPad, ruleset_name: str, character: str = "lucina") -> None:
    boot_to_main_hub(hwnd, pad)
    enter_smash_rules(hwnd, pad, ruleset_name)
    pick_character(hwnd, pad, character)
    start_fight(hwnd, pad)
