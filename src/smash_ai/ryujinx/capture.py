"""Screenshotting a specific window by HWND, without needing it focused.

Uses PrintWindow with PW_RENDERFULLCONTENT so this also works for
GPU-accelerated (Vulkan/OpenGL) windows like Ryujinx's game view, which plain
BitBlt screen-scraping often fails to capture correctly (DWM-composited swap
chains render black/garbage with BitBlt).
"""

from __future__ import annotations

import ctypes
import time

import win32gui
import win32process
from PIL import Image

PW_RENDERFULLCONTENT = 0x00000002

user32 = ctypes.windll.user32


def find_main_window_by_pid(pid: int, timeout: float = 30.0, poll: float = 0.5) -> int:
    """Polls until a visible top-level window owned by `pid` shows up, returns its HWND."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        found = []

        def _enum(hwnd, _):
            _, found_pid = win32process.GetWindowThreadProcessId(hwnd)
            if found_pid == pid and win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd):
                found.append(hwnd)
            return True

        win32gui.EnumWindows(_enum, None)
        if found:
            # Prefer the window with the largest client area (the game/main window,
            # not a small splash or console).
            def _area(hwnd):
                l, t, r, b = win32gui.GetClientRect(hwnd)
                return (r - l) * (b - t)

            return max(found, key=_area)
        time.sleep(poll)
    raise TimeoutError(f"No visible window found for pid={pid} within {timeout}s")


def capture_window(hwnd: int) -> Image.Image:
    import win32ui

    left, top, right, bottom = win32gui.GetClientRect(hwnd)
    width, height = right - left, bottom - top
    if width <= 0 or height <= 0:
        raise ValueError(f"Window {hwnd} has empty client area {width}x{height}")

    # Every GDI object acquired below must be released even if a later step
    # raises (a transient PrintWindow hiccup while the window is busy -- e.g.
    # a shader-compilation stall -- used to leak the DC/bitmap here, and
    # polling this at 4 Hz for a long session could exhaust the process's GDI
    # handle quota, which then makes CreateCompatibleDC/CreateCompatibleBitmap
    # fail outright for the rest of the run).
    hwnd_dc = win32gui.GetWindowDC(hwnd)
    try:
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        try:
            save_dc = mfc_dc.CreateCompatibleDC()
            try:
                bitmap = win32ui.CreateBitmap()
                bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
                try:
                    save_dc.SelectObject(bitmap)
                    result = user32.PrintWindow(hwnd, save_dc.GetSafeHdc(), PW_RENDERFULLCONTENT)
                    bmp_info = bitmap.GetInfo()
                    bmp_bits = bitmap.GetBitmapBits(True)
                finally:
                    win32gui.DeleteObject(bitmap.GetHandle())
            finally:
                save_dc.DeleteDC()
        finally:
            mfc_dc.DeleteDC()
    finally:
        win32gui.ReleaseDC(hwnd, hwnd_dc)

    if not result:
        raise RuntimeError("PrintWindow failed (result=0)")

    return Image.frombuffer(
        "RGB",
        (bmp_info["bmWidth"], bmp_info["bmHeight"]),
        bmp_bits,
        "raw",
        "BGRX",
        0,
        1,
    )

