"""Reading a physical XInput controller (Xbox 360 / One / Series pads, or any
pad exposed as XInput by Steam Input / DS4Windows / etc.) through xinput1_4.dll,
no extra dependency.

The virtual pad driving an emulator instance (see gamepad.py) is itself an
XInput device, so a real pad has to be told apart from it: `find_virtual_slot`
does that by writing a distinctive stick value to the virtual pad and seeing
which slot reflects it.
"""

from __future__ import annotations

import ctypes
import time
from dataclasses import dataclass

# XInput wButtons bit layout (identical to vgamepad's XUSB_BUTTON values).
DPAD_UP, DPAD_DOWN, DPAD_LEFT, DPAD_RIGHT = 0x0001, 0x0002, 0x0004, 0x0008
START, BACK = 0x0010, 0x0020
LEFT_THUMB, RIGHT_THUMB = 0x0040, 0x0080
LEFT_SHOULDER, RIGHT_SHOULDER = 0x0100, 0x0200
A, B, X, Y = 0x1000, 0x2000, 0x4000, 0x8000

MAX_SLOTS = 4


@dataclass(frozen=True)
class PadState:
    """One controller snapshot, in raw XInput units."""

    buttons: int = 0  # bitmask, see the constants above
    lt: int = 0  # 0..255
    rt: int = 0  # 0..255
    lx: int = 0  # -32768..32767 (y positive = up)
    ly: int = 0
    rx: int = 0
    ry: int = 0

    def as_tuple(self) -> tuple[int, int, int, int, int, int, int]:
        return (self.buttons, self.lt, self.rt, self.lx, self.ly, self.rx, self.ry)


IDLE = PadState()


class _XInputState(ctypes.Structure):
    _fields_ = [
        ("packet", ctypes.c_uint32),
        ("buttons", ctypes.c_uint16),
        ("lt", ctypes.c_ubyte),
        ("rt", ctypes.c_ubyte),
        ("lx", ctypes.c_short),
        ("ly", ctypes.c_short),
        ("rx", ctypes.c_short),
        ("ry", ctypes.c_short),
    ]


_xinput = ctypes.WinDLL("xinput1_4.dll")
_xinput.XInputGetState.argtypes = [ctypes.c_uint32, ctypes.POINTER(_XInputState)]
_xinput.XInputGetState.restype = ctypes.c_uint32


def read_slot(slot: int) -> PadState | None:
    """The state of XInput slot 0..3, or None if nothing is connected there."""
    raw = _XInputState()
    if _xinput.XInputGetState(slot, ctypes.byref(raw)) != 0:
        return None
    return PadState(raw.buttons, raw.lt, raw.rt, raw.lx, raw.ly, raw.rx, raw.ry)


def connected_slots() -> list[int]:
    return [s for s in range(MAX_SLOTS) if read_slot(s) is not None]


_PROBE = 12345  # a stick value no real controller sits on while idle


def find_virtual_slot(pad, timeout: float = 2.0) -> int:
    """The XInput slot a `VirtualPad` shows up as. Briefly drives its left
    stick to a marker value and waits for a slot to report it."""
    try:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            # Re-sent every round: a pad created moments ago needs a few
            # hundred ms before the bus delivers its reports.
            pad.set_raw(PadState(lx=_PROBE))
            time.sleep(0.05)
            for slot in range(MAX_SLOTS):
                state = read_slot(slot)
                if state is not None and state.lx == _PROBE:
                    return slot
    finally:
        pad.set_raw(IDLE)
    raise RuntimeError("could not find the virtual pad among the XInput slots")


class XInputPad:
    """Reads one XInput slot. `read()` returns IDLE if the pad disconnects."""

    def __init__(self, slot: int) -> None:
        self.slot = slot

    def read(self) -> PadState:
        return read_slot(self.slot) or IDLE

    def connected(self) -> bool:
        return read_slot(self.slot) is not None


def wait_for_physical_pad(pad, *, slot: int | None = None, timeout: float = 60.0) -> XInputPad:
    """Waits for a real controller and returns a reader for it.

    `pad` is the instance's VirtualPad, excluded from the search. With `slot`
    given, that slot is used as-is; otherwise the lowest other connected slot.
    """
    if slot is not None:
        deadline = time.monotonic() + timeout
        while not read_slot(slot):
            if time.monotonic() > deadline:
                raise RuntimeError(f"no controller on XInput slot {slot}")
            time.sleep(0.25)
        return XInputPad(slot)

    virtual = find_virtual_slot(pad)
    deadline = time.monotonic() + timeout
    announced = False
    while True:
        others = [s for s in connected_slots() if s != virtual]
        if others:
            if len(others) > 1:
                print(f"[xinput] several controllers found on slots {others}; using {others[0]} (pass --slot to choose)")
            return XInputPad(others[0])
        if not announced:
            print("[xinput] waiting for a physical controller (XInput)...")
            announced = True
        if time.monotonic() > deadline:
            raise RuntimeError("no physical XInput controller found")
        time.sleep(0.25)
