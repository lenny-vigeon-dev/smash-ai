"""Picks which physical controller to read."""

from __future__ import annotations

from smash_ai.ryujinx import sdl_controller, xinput
from smash_ai.ryujinx.gamepad import VirtualPad
from smash_ai.ryujinx.recorder import InputSource


def open_controller(pad: VirtualPad, spec: str = "auto") -> tuple[InputSource, str]:
    """Returns (reader, human description).

    spec:
      "auto"     the first SDL controller that isn't an Xbox 360 pad (that name is
                 also what the emulator's own virtual pad reports), else the
                 first XInput pad that isn't the virtual one
      "xinput"   the first XInput pad that isn't the virtual one
      "xinput:N" XInput slot N
      "sdl:X"    the SDL controller at index X or whose name contains X
    """
    if spec == "auto":
        for index, name in sdl_controller.list_controllers():
            if "xbox 360" not in name.lower():
                return sdl_controller.SDLPad(index), f"{name} (SDL #{index})"
        spec = "xinput"
    if spec.startswith("xinput"):
        slot = int(spec.split(":", 1)[1]) if ":" in spec else None
        reader = xinput.wait_for_physical_pad(pad, slot=slot)
        return reader, f"XInput slot {reader.slot}"
    if spec.startswith("sdl:"):
        wanted = spec[4:]
        for index, name in sdl_controller.list_controllers():
            if wanted == str(index) or wanted.lower() in name.lower():
                return sdl_controller.SDLPad(index), f"{name} (SDL #{index})"
        raise RuntimeError(f"no SDL controller matching {wanted!r}: {sdl_controller.list_controllers()}")
    raise ValueError(f"unknown controller spec {spec!r}")
