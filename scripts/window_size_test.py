"""Run the whole boot -> ruleset -> pick -> start-fight flow at a given window
size and render resolution.

Usage: uv run python scripts/window_size_test.py [width height [fighter [scaling [handheld]]]]
  scaling:  x1 | x2 | x3 | x4 | custom:<factor>   (default x1)
  handheld: the literal word "handheld" renders at 720p instead of docked 1080p
"""
import sys

from smash_ai.navigator import boot_to_fight
from smash_ai.paths import GAME_FILE, GAME_TITLE_ID
from smash_ai.ryujinx.instance import RyujinxInstance

args = sys.argv[1:]
w, h = (int(args[0]), int(args[1])) if len(args) >= 2 else (1500, 800)
fighter = args[2] if len(args) >= 3 else "mario"
scaling = args[3] if len(args) >= 4 else "x1"
docked = not (len(args) >= 5 and args[4] == "handheld")

factor = 1.0
if scaling.startswith("custom:"):
    scaling, factor = "custom", float(scaling.split(":", 1)[1])

with RyujinxInstance(
    instance_id=0, title_id=GAME_TITLE_ID, game_path=str(GAME_FILE), window_size=(w, h),
    docked=docked, resolution_scaling=scaling, factor=factor,
) as inst:
    inst.start_instance()
    boot_to_fight(inst.hwnd, inst.pad, "lvl 3", fighter)
    print(f"OK {w}x{h} {fighter} {scaling} factor={factor} docked={docked}: match started", flush=True)
