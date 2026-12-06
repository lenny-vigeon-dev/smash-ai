"""Reading a physical controller through SDL (pygame-ce's SDL2 GameController
API): Nintendo Switch Pro Controller, PlayStation pads, 8BitDo, ... anything
SDL knows, XInput or not. Yields the same `xinput.PadState` as the XInput
reader so the rest of the code doesn't care which one it is.

Buttons are read *by position*, like an Xbox pad (SDL "a" = bottom button, which
is Nintendo's B), because that is how Ryujinx maps the virtual Xbox pad onto
Nintendo buttons -- so a Switch pad's own A button ends up as the game's A.
"""

from __future__ import annotations

import os

# Must be set before SDL initialises.
os.environ.setdefault("SDL_GAMECONTROLLER_USE_BUTTON_LABELS", "0")  # positional A/B/X/Y
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")  # keep reading while unfocused
os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")  # event pumping needs video; this opens no window

import pygame  # noqa: E402
from pygame._sdl2 import controller as _controller  # noqa: E402

from smash_ai.ryujinx import xinput  # noqa: E402

_BUTTON_BITS = {
    pygame.CONTROLLER_BUTTON_A: xinput.A,
    pygame.CONTROLLER_BUTTON_B: xinput.B,
    pygame.CONTROLLER_BUTTON_X: xinput.X,
    pygame.CONTROLLER_BUTTON_Y: xinput.Y,
    pygame.CONTROLLER_BUTTON_LEFTSHOULDER: xinput.LEFT_SHOULDER,
    pygame.CONTROLLER_BUTTON_RIGHTSHOULDER: xinput.RIGHT_SHOULDER,
    pygame.CONTROLLER_BUTTON_BACK: xinput.BACK,
    pygame.CONTROLLER_BUTTON_START: xinput.START,
    pygame.CONTROLLER_BUTTON_LEFTSTICK: xinput.LEFT_THUMB,
    pygame.CONTROLLER_BUTTON_RIGHTSTICK: xinput.RIGHT_THUMB,
    pygame.CONTROLLER_BUTTON_DPAD_UP: xinput.DPAD_UP,
    pygame.CONTROLLER_BUTTON_DPAD_DOWN: xinput.DPAD_DOWN,
    pygame.CONTROLLER_BUTTON_DPAD_LEFT: xinput.DPAD_LEFT,
    pygame.CONTROLLER_BUTTON_DPAD_RIGHT: xinput.DPAD_RIGHT,
}

_initialised = False


def _init() -> None:
    global _initialised
    if not _initialised:
        pygame.display.init()
        pygame.joystick.init()
        _controller.init()
        _initialised = True


def list_controllers() -> list[tuple[int, str]]:
    """(device index, name) of every connected SDL game controller. Note the
    emulator's own virtual pad shows up here too, as an "Xbox 360 Controller"."""
    _init()
    pygame.event.pump()
    return [
        (i, pygame.joystick.Joystick(i).get_name())
        for i in range(pygame.joystick.get_count())
        if _controller.is_controller(i)
    ]


def _i16(value: int) -> int:
    return max(-32768, min(32767, value))


class SDLPad:
    """Reads one SDL game controller. Call `read()` from a single thread."""

    def __init__(self, index: int) -> None:
        _init()
        self.index = index
        self.name = pygame.joystick.Joystick(index).get_name()
        self._controller = _controller.Controller(index)

    def read(self) -> xinput.PadState:
        pygame.event.pump()
        if not self._controller.attached():
            return xinput.IDLE
        c = self._controller
        buttons = 0
        for sdl_button, bit in _BUTTON_BITS.items():
            if c.get_button(sdl_button):
                buttons |= bit
        return xinput.PadState(
            buttons=buttons,
            lt=min(255, max(0, c.get_axis(pygame.CONTROLLER_AXIS_TRIGGERLEFT) * 255 // 32767)),
            rt=min(255, max(0, c.get_axis(pygame.CONTROLLER_AXIS_TRIGGERRIGHT) * 255 // 32767)),
            lx=_i16(c.get_axis(pygame.CONTROLLER_AXIS_LEFTX)),
            ly=_i16(-c.get_axis(pygame.CONTROLLER_AXIS_LEFTY)),  # SDL y is down, XInput y is up
            rx=_i16(c.get_axis(pygame.CONTROLLER_AXIS_RIGHTX)),
            ry=_i16(-c.get_axis(pygame.CONTROLLER_AXIS_RIGHTY)),
        )

    def connected(self) -> bool:
        return bool(self._controller.attached())
