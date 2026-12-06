"""Shows what a controller sends, to check button mapping before recording.

    uv run python scripts/controller_test.py            # first non-Xbox SDL pad (e.g. Switch Pro)
    uv run python scripts/controller_test.py --xinput   # first XInput pad

Press buttons and move sticks; each change prints the pressed buttons using
*Nintendo* names (what the game will see). Ctrl+C to quit.
"""

import argparse
import time

from smash_ai.ryujinx import sdl_controller, xinput

# XInput bit -> the Nintendo button at that position (Ryujinx's mapping).
NAMES = {
    xinput.B: "A", xinput.A: "B", xinput.Y: "X", xinput.X: "Y",
    xinput.LEFT_SHOULDER: "L", xinput.RIGHT_SHOULDER: "R",
    xinput.START: "+", xinput.BACK: "-",
    xinput.LEFT_THUMB: "LStick", xinput.RIGHT_THUMB: "RStick",
    xinput.DPAD_UP: "Up", xinput.DPAD_DOWN: "Down", xinput.DPAD_LEFT: "Left", xinput.DPAD_RIGHT: "Right",
}

parser = argparse.ArgumentParser()
parser.add_argument("--xinput", action="store_true", help="read an XInput pad instead of SDL")
args = parser.parse_args()

if args.xinput:
    slots = xinput.connected_slots()
    print("XInput slots:", slots)
    source = xinput.XInputPad(slots[0])
else:
    pads = sdl_controller.list_controllers()
    print("SDL controllers:", pads)
    real = [p for p in pads if "xbox 360" not in p[1].lower()] or pads
    if not real:
        raise SystemExit("no controller found")
    source = sdl_controller.SDLPad(real[0][0])
    print("reading:", source.name)

last = None
try:
    while True:
        s = source.read()
        shown = (s.buttons, s.lt >> 5, s.rt >> 5, s.lx >> 11, s.ly >> 11, s.rx >> 11, s.ry >> 11)  # coarse: ignore jitter
        if shown != last:
            last = shown
            held = [name for bit, name in NAMES.items() if s.buttons & bit]
            ZL = "ZL " if s.lt > 64 else ""
            ZR = "ZR " if s.rt > 64 else ""
            print(f"{' '.join(held) or '-':24s} {ZL}{ZR}  L=({s.lx / 32767:+.2f},{s.ly / 32767:+.2f}) R=({s.rx / 32767:+.2f},{s.ry / 32767:+.2f})  lt={s.lt} rt={s.rt}")
        time.sleep(0.005)
except KeyboardInterrupt:
    pass
