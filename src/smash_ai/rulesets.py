"""Ruleset selection on the Smash > Rulesets screen.

Ruleset names render in Smash's stylized stat-display pixel font, which
generic OCR reads as garbage (verified empirically). Instead, the
highlighted entry's icon+text region is cropped and matched against a
labeled reference library (see `smash_ai.ryujinx.classifier.ImageLibrary`)
built once via `calibrate()` -- comparing the deterministic pixel-exact UI
render directly sidesteps the font-OCR problem entirely.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import cv2
import numpy as np

from smash_ai.ryujinx.classifier import ImageLibrary, prep, score
from smash_ai.ryujinx.gamepad import NINTENDO_A, VirtualPad
from smash_ai.ryujinx.vision import load_bgr, match_template

TEMPLATES_DIR = Path(__file__).resolve().parents[2] / "templates"
RULESETS_LIBRARY_DIR = TEMPLATES_DIR / "rulesets"

# Text region offset/size relative to the matched selection-icon's top-left.
CROP_OFFSET = (0, 0)
CROP_SIZE = (879, 163)  # canonical 1920x1080 frame

# Sub-region of the above crop containing the white text box, trimmed inward
# enough to exclude the box's own border outline and the icon/glow area --
# names like "lvl 1".."lvl 5" are otherwise ~95% identical pixels (shared
# icon, border, background), which swamps the one differing character under
# plain whole-crop comparison.
TEXT_BOX_REGION = (24, 138, 230, 855)  # (y0, y1, x0, x1)
TEXT_DARK_THRESHOLD = 140

MAX_SCROLL_ATTEMPTS = 25
MATCH_THRESHOLD = 0.85


class RulesetNotFound(RuntimeError):
    pass


def _locate_entry_crop(screenshot_bgr: np.ndarray) -> np.ndarray:
    icon_tpl = load_bgr(TEMPLATES_DIR / "ruleset_selected_icon.png")
    match = match_template(screenshot_bgr, icon_tpl, threshold=0.5)
    if match is None:
        raise RulesetNotFound("Could not locate the highlighted ruleset entry")
    cx, cy, _score = match
    th, tw = icon_tpl.shape[:2]
    left = int(cx - tw / 2) + CROP_OFFSET[0]
    top = int(cy - th / 2) + CROP_OFFSET[1]
    banner = screenshot_bgr[top : top + CROP_SIZE[1], left : left + CROP_SIZE[0]]
    return _tight_text_crop(banner)


def _tight_text_crop(banner_bgr: np.ndarray) -> np.ndarray:
    """Crops a selection banner down to just the bounding box of its text
    pixels, adapting to whatever name is rendered (not a hardcoded offset),
    so it stays discriminative regardless of name length."""
    y0, y1, x0, x1 = TEXT_BOX_REGION
    region = banner_bgr[y0:y1, x0:x1]
    gray = cv2.cvtColor(region, cv2.COLOR_BGR2GRAY)
    dark = gray < TEXT_DARK_THRESHOLD
    cols = np.where(dark.any(axis=0))[0]
    rows = np.where(dark.any(axis=1))[0]
    if len(cols) == 0 or len(rows) == 0:
        return region
    return region[rows.min() : rows.max() + 1, cols.min() : cols.max() + 1]


def calibrate(pad: VirtualPad, capture_fn, input_fn=input) -> ImageLibrary:
    """Interactive one-time setup: walks every saved ruleset, asking the
    user (via terminal input) to name each one, so future runs can match on
    image content instead of OCR. Re-run this (see scripts/calibrate_rulesets.py)
    if rulesets are added/removed/reordered. Replaces the saved library.

    The scrollable list also contains non-ruleset entries (a "By Last Used"
    sort header, a "Create Ruleset" button) whose highlight doesn't match the
    ruleset-icon template -- those are skipped rather than treated as the
    end of the list.
    """
    library = ImageLibrary()
    first_crop = None
    seen_crops: list[np.ndarray] = []

    print("Ruleset calibration: press Enter after each prompt once you've read it.")
    for i in range(MAX_SCROLL_ATTEMPTS):
        shot = capture_fn()
        try:
            crop = _locate_entry_crop(shot)
        except RulesetNotFound:
            pad.tap("down", hold=0.2, post_delay=0.8)
            continue

        if first_crop is not None and score(prep(crop), prep(first_crop)) > 0.97:
            print("Back at the first ruleset -- calibration complete.")
            break
        if any(score(prep(crop), prep(seen)) > 0.97 for seen in seen_crops):
            # Re-visited one we've already named without looping to the
            # first one (e.g. the list clamps instead of wrapping).
            print("No new rulesets found -- calibration complete.")
            break

        if first_crop is None:
            first_crop = crop
        seen_crops.append(crop)

        name = input_fn(f"[{i}] What is this ruleset called? ").strip()
        if not name:
            raise RuntimeError("Calibration cancelled (empty name).")
        library.add_example(name, crop)

        pad.tap("down", hold=0.2, post_delay=0.8)
    else:
        raise RuntimeError(
            f"Gave up after {MAX_SCROLL_ATTEMPTS} entries without looping back -- "
            "too many rulesets, or the list doesn't loop as expected."
        )

    # Start from a clean slate so rulesets that no longer exist don't linger.
    shutil.rmtree(RULESETS_LIBRARY_DIR, ignore_errors=True)
    library.save(RULESETS_LIBRARY_DIR)
    return library


def select_ruleset(
    pad: VirtualPad,
    capture_fn,
    ruleset_name: str,
    library: ImageLibrary | None = None,
) -> None:
    library = library or ImageLibrary.load(RULESETS_LIBRARY_DIR)
    if not library.labels():
        raise RulesetNotFound(
            "No ruleset library found. Run calibration first (smash_ai.rulesets.calibrate)."
        )

    target = ruleset_name.strip().casefold()
    first_crop = None

    for _attempt in range(MAX_SCROLL_ATTEMPTS):
        shot = capture_fn()
        try:
            crop = _locate_entry_crop(shot)
        except RulesetNotFound:
            pad.tap("down", hold=0.2, post_delay=0.8)
            continue
        result = library.classify(crop, threshold=MATCH_THRESHOLD)

        if result is not None and result[0].strip().casefold() == target:
            pad.tap(NINTENDO_A, hold=0.2, post_delay=1.5)
            return

        if first_crop is not None and score(prep(crop), prep(first_crop)) > 0.97:
            raise RulesetNotFound(
                f"Ruleset {ruleset_name!r} not found -- cycled through the whole list"
            )
        if first_crop is None:
            first_crop = crop

        pad.tap("down", hold=0.2, post_delay=0.8)

    raise RulesetNotFound(
        f"Ruleset {ruleset_name!r} not found after scrolling {MAX_SCROLL_ATTEMPTS} entries"
    )
