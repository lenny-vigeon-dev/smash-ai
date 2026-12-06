"""Runs window capture on a background thread and publishes (frame,
frame_id) pairs, so get_frame() is a cheap non-blocking read -- the actual
capture latency is paid in the background, decoupled from whenever a caller
asks for a frame.

Backend note: a windows-capture (Windows.Graphics.Capture) backend was tried
and dropped. Empirically confirmed
(2026-12-05, two separate fresh instances) that it drops a consistent
~51px-wide strip of the right edge of Ryujinx's actual in-game Vulkan render
to pure black -- reproducible every time real 3D gameplay is on screen,
while simple 2D UI (the shader-compile loading screen) captures correctly.
Tried the dirty_region / draw_border / secondary_window constructor flags in
isolation and in combination without a reliable fix. Likely an interaction
between Ryujinx's Vulkan presentation mode and WGC's handling of certain
swap chains, not something to paper over for a training data pipeline where
silently losing 4% of every frame would corrupt results. Falls back here to
the slower (~35ms/call) but verified-correct PrintWindow-based
capture.capture_window() until that's root-caused or replaced.

Caveat verified empirically (2026-12-05): since this backend polls
continuously rather than being event-driven (unlike a WGC-style backend,
which only fires on an actual new render), frame_id counts capture *attempts*, not
unique rendered frames -- while the emulator is paused (see
instance.py:pause_emulation), frame_id keeps advancing every ~35ms even
though the pixel content is provably frozen (confirmed identical arrays
across many consecutive reads). Don't use frame_id alone to detect "is the
game actually still running"; compare pixel content if that matters.
"""

from __future__ import annotations

import threading

import numpy as np

from smash_ai.ryujinx.capture import capture_window
from smash_ai.ryujinx.vision import pil_to_bgr


class BackgroundCapture:
    def __init__(self, hwnd: int) -> None:
        self._hwnd = hwnd
        self._latest: tuple[np.ndarray, int] | None = None
        self._frame_id = 0
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._error: Exception | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                frame = pil_to_bgr(capture_window(self._hwnd))
            except Exception as e:  # noqa: BLE001
                self._error = e
                self._ready.set()
                return
            self._frame_id += 1
            self._latest = (frame, self._frame_id)
            self._ready.set()

    def get_frame(self, timeout: float = 15.0) -> tuple[np.ndarray, int]:
        """Returns (latest captured frame as BGR uint8, monotonically
        increasing frame id)."""
        if self._latest is None:
            if not self._ready.wait(timeout):
                raise TimeoutError(f"No frame captured for hwnd={self._hwnd} within {timeout}s")
        if self._error is not None:
            raise self._error
        return self._latest

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5.0)
