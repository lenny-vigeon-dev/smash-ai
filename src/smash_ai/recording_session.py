"""When to start and stop recording a fight a human plays.

Start: the player presses + (Start) on the "Ready to Fight" screen.
End:   the post-match results screen appears.
"""

from __future__ import annotations

import time

import cv2
import win32gui

from smash_ai.navigator import SCREENS_LIBRARY_DIR
from smash_ai.results import is_results_screen
from smash_ai.ryujinx import xinput
from smash_ai.ryujinx.classifier import ImageLibrary
from smash_ai.ryujinx.frame import CANONICAL_SIZE, capture_game
from smash_ai.ryujinx.recorder import FightRecorder, InputForwarder

_POLL = 0.02
_SCREEN_EVERY = 0.25  # screen checks per second would be wasteful; 4 Hz is plenty
_READY_STALE = 1.0  # how recently "Ready to Fight" must have been seen when + is pressed


def wait_for_match_start(hwnd: int, forwarder: InputForwarder, *, timeout: float | None = None) -> bool:
    """Blocks until + is pressed while "Ready to Fight" is on screen. Returns
    False if the window closed or `timeout` seconds passed first."""
    library = ImageLibrary.load(SCREENS_LIBRARY_DIR)
    deadline = None if timeout is None else time.monotonic() + timeout
    seen = len(forwarder.events)
    held = bool(forwarder.latest.buttons & xinput.START)
    ready_at = -1e9
    next_check = 0.0
    while win32gui.IsWindow(hwnd):
        now = time.monotonic()
        if deadline is not None and now > deadline:
            return False
        if now >= next_check:
            next_check = now + _SCREEN_EVERY
            result = library.classify(capture_game(hwnd), threshold=0.55)
            if result and result[0] == "ready_to_fight":
                ready_at = now
        events = forwarder.events[seen:]
        seen += len(events)
        for event in events:
            pressed = bool(int(event[1]) & xinput.START)
            if pressed and not held and time.monotonic() - ready_at <= _READY_STALE:
                return True
            held = pressed
        time.sleep(_POLL)
    return False


def wait_for_match_end(hwnd: int, recorder: FightRecorder, *, max_seconds: float = 600.0, tail: float = 3.0) -> str:
    """Blocks while a fight is being recorded and returns why it stopped:
    "results" (the results screen showed up; `tail` seconds are kept after it),
    "timeout", "window closed" or "error"."""
    start = time.monotonic()
    hits = 0
    while True:
        if recorder.error is not None:
            return "error"
        if not win32gui.IsWindow(hwnd):
            return "window closed"
        if time.monotonic() - start > max_seconds:
            return "timeout"
        frame = recorder.latest_frame  # reuse the recorder's capture: PrintWindow polling stutters the video
        if frame is not None:
            hits = hits + 1 if is_results_screen(cv2.resize(frame, CANONICAL_SIZE, interpolation=cv2.INTER_AREA)) else 0
        if hits >= 2:  # two checks in a row, so a lone glitchy frame can't end it
            time.sleep(tail)
            return "results"
        time.sleep(_SCREEN_EVERY)
