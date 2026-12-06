"""Boot one instance, pick several fighters in a row and report hover accuracy.

Usage: uv run python scripts/pick_character_test.py [name ...]
"""
import sys
import time

from smash_ai.charselect import identify_hovered_character
from smash_ai.navigator import _capture, boot_to_main_hub, enter_smash_rules, pick_character
from smash_ai.paths import GAME_FILE, GAME_TITLE_ID
from smash_ai.ryujinx.instance import RyujinxInstance

NAMES = sys.argv[1:] or ["lucina", "mario", "dark_samus", "samus", "ridley", "pyra_mythra", "banjo_and_kazooie", "mr_game_and_watch", "meta_knight", "fox"]

with RyujinxInstance(instance_id=0, title_id=GAME_TITLE_ID, game_path=str(GAME_FILE)) as inst:
    inst.start_instance()
    boot_to_main_hub(inst.hwnd, inst.pad)
    enter_smash_rules(inst.hwnd, inst.pad, "lvl 5")
    ok = 0
    for name in NAMES:
        t0 = time.time()
        try:
            pick_character(inst.hwnd, inst.pad, name, confirm=False)
            time.sleep(0.6)
            got, sc = identify_hovered_character(_capture(inst.hwnd))
        except Exception as e:  # noqa: BLE001
            got, sc = f"ERROR {e}", 0.0
        ok += got == name
        print(f"{name:20s} -> {got} ({sc:.2f}) {time.time() - t0:.1f}s", flush=True)
    print(f"{ok}/{len(NAMES)} correct", flush=True)
