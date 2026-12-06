"""Keyboard input helper for manual/dev exploration of a single focused
Ryujinx window (the WindowKeyboard backend requires real OS focus, unlike
a bound virtual gamepad which Ryujinx reads even unfocused)."""

from __future__ import annotations

import time

import win32api
import win32con
import win32gui

# Matches the Player1 WindowKeyboard binding written in instance_setup.py.
KEYMAP = {
    "up": win32con.VK_UP,
    "down": win32con.VK_DOWN,
    "left": win32con.VK_LEFT,
    "right": win32con.VK_RIGHT,
    "a": ord("Z"),
    "b": ord("X"),
    "x": ord("C"),
    "y": ord("V"),
    "l": ord("E"),
    "r": ord("U"),
    "zl": ord("Q"),
    "zr": ord("O"),
    "plus": 0xBB,  # VK_OEM_PLUS
    "minus": 0xBD,  # VK_OEM_MINUS
    "stick_up": ord("W"),
    "stick_down": ord("S"),
    "stick_left": ord("A"),
    "stick_right": ord("D"),
}


def focus(hwnd: int) -> None:
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        # Windows blocks SetForegroundWindow from background processes unless
        # a key is "in flight" -- tapping Alt tricks the foreground lock.
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        win32gui.SetForegroundWindow(hwnd)
    time.sleep(0.15)


def press(hwnd: int, key: str, hold: float = 0.08, post_delay: float = 0.15) -> None:
    vk = KEYMAP[key]
    focus(hwnd)
    win32api.keybd_event(vk, 0, 0, 0)
    time.sleep(hold)
    win32api.keybd_event(vk, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(post_delay)

