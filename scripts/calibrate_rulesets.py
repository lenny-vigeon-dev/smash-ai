"""Rebuild templates/rulesets/ from the rulesets saved in your game.

Boots an instance, opens Smash > Rulesets, then walks the list pressing Down.
For each saved ruleset the terminal asks what it is called -- type the exact
name you will pass to start_fight() (e.g. "lvl 3"). Stops once the list wraps
around, and replaces the saved library.

Run it again whenever rulesets are added, removed or reordered:

    uv run python scripts/calibrate_rulesets.py
"""

from smash_ai.navigator import _capture, boot_to_main_hub, enter_rulesets_list
from smash_ai.paths import GAME_FILE, GAME_TITLE_ID
from smash_ai.rulesets import RULESETS_LIBRARY_DIR, calibrate
from smash_ai.ryujinx.instance import RyujinxInstance

with RyujinxInstance(instance_id=0, title_id=GAME_TITLE_ID, game_path=str(GAME_FILE)) as inst:
    inst.start_instance()
    boot_to_main_hub(inst.hwnd, inst.pad)
    enter_rulesets_list(inst.hwnd, inst.pad)
    library = calibrate(inst.pad, lambda: _capture(inst.hwnd))
    print(f"Saved {len(library.labels())} rulesets to {RULESETS_LIBRARY_DIR}: {library.labels()}")
