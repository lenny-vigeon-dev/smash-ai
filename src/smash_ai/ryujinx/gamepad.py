"""Virtual XInput gamepad wrapper.

Button names follow vgamepad/XInput physical layout. Ryujinx auto-maps
Nintendo-style buttons onto Xbox-style physical positions (A<->B, X<->Y
swapped), which is handled by `NINTENDO_A`/`NINTENDO_B` aliases below rather
than by the caller remembering the swap.
"""

from __future__ import annotations

import time

import vgamepad as vg

_BUTTONS = {
    "a": vg.XUSB_BUTTON.XUSB_GAMEPAD_A,
    "b": vg.XUSB_BUTTON.XUSB_GAMEPAD_B,
    "x": vg.XUSB_BUTTON.XUSB_GAMEPAD_X,
    "y": vg.XUSB_BUTTON.XUSB_GAMEPAD_Y,
    "start": vg.XUSB_BUTTON.XUSB_GAMEPAD_START,
    "back": vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK,
    "up": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP,
    "down": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN,
    "left": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT,
    "right": vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT,
    # "l"/"r" are the Switch Pro Controller's shoulder buttons -- confirmed
    # against this project's own input_config (instance_setup.py):
    # button_l -> LeftShoulder, button_r -> RightShoulder. "lb"/"rb" kept as
    # Xbox-layout aliases.
    "l": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
    "r": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
    "lb": vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER,
    "rb": vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER,
}

# Analog triggers (not digital XUSB_BUTTON flags) -- also confirmed against
# instance_setup.py's input_config: button_zl -> LeftTrigger, button_zr ->
# RightTrigger.
_TRIGGER_BUTTONS = {"zl", "zr"}

ALL_BUTTONS = frozenset(_BUTTONS) | _TRIGGER_BUTTONS

# Ryujinx's default XInput mapping swaps these relative to Nintendo layout.
NINTENDO_A = "b"
NINTENDO_B = "a"
NINTENDO_X = "y"


class VirtualPad:
    def __init__(self) -> None:
        self.gamepad = vg.VX360Gamepad()

    def press(self, button: str) -> None:
        if button in _TRIGGER_BUTTONS:
            self._set_trigger(button, 1.0)
        else:
            self.gamepad.press_button(_BUTTONS[button])
        self.gamepad.update()

    def release(self, button: str) -> None:
        if button in _TRIGGER_BUTTONS:
            self._set_trigger(button, 0.0)
        else:
            self.gamepad.release_button(_BUTTONS[button])
        self.gamepad.update()

    def tap(self, button: str, hold: float = 0.2, post_delay: float = 1.0) -> None:
        self.press(button)
        time.sleep(hold)
        self.release(button)
        time.sleep(post_delay)

    def left_stick(self, x: float, y: float) -> None:
        self.gamepad.left_joystick_float(x_value_float=x, y_value_float=y)
        self.gamepad.update()

    def right_stick(self, x: float, y: float) -> None:
        self.gamepad.right_joystick_float(x_value_float=x, y_value_float=y)
        self.gamepad.update()

    def _set_trigger(self, button: str, value: float) -> None:
        if button == "zl":
            self.gamepad.left_trigger_float(value_float=value)
        else:
            self.gamepad.right_trigger_float(value_float=value)

    def set_state(
        self,
        buttons: frozenset[str] = frozenset(),
        left_stick: tuple[float, float] = (0.0, 0.0),
        right_stick: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Sets the full controller state in one go -- buttons not in
        `buttons` are released, buttons in it are pressed, held until the
        next call (this is the "one call = current full input state"
        primitive the rest of the library builds semantic actions on)."""
        for name in ALL_BUTTONS:
            pressed = name in buttons
            if name in _TRIGGER_BUTTONS:
                self._set_trigger(name, 1.0 if pressed else 0.0)
            elif pressed:
                self.gamepad.press_button(_BUTTONS[name])
            else:
                self.gamepad.release_button(_BUTTONS[name])
        self.gamepad.left_joystick_float(x_value_float=left_stick[0], y_value_float=left_stick[1])
        self.gamepad.right_joystick_float(x_value_float=right_stick[0], y_value_float=right_stick[1])
        self.gamepad.update()

    def set_raw(self, state) -> None:
        """Sets the pad from a raw XInput snapshot (xinput.PadState): the button
        bitmask, 0..255 triggers and signed 16-bit sticks are copied as-is.
        Used to forward a physical controller unchanged."""
        report = self.gamepad.report
        report.wButtons = state.buttons
        report.bLeftTrigger = state.lt
        report.bRightTrigger = state.rt
        report.sThumbLX = state.lx
        report.sThumbLY = state.ly
        report.sThumbRX = state.rx
        report.sThumbRY = state.ry
        self.gamepad.update()
