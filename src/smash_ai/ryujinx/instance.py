"""Generic Ryujinx instance lifecycle: launch, capture, input, pause/resume.

Not specific to any one game -- see smash_ai/smash_instance.py for the
Smash Ultimate-specific layer built on top of this.
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import numpy as np
import pywintypes
import win32api
import win32con
import win32gui
import win32process

from smash_ai.ryujinx.background_capture import BackgroundCapture
from smash_ai.ryujinx.capture import find_main_window_by_pid
from smash_ai.ryujinx.frame import crop_game
from smash_ai.ryujinx.gamepad import VirtualPad
from smash_ai.ryujinx.instance_setup import (
    ResolutionScaling,
    check_render_options,
    instance_dir,
    prepare_instance,
    sync_cache_in,
    sync_cache_out,
)
from smash_ai.ryujinx.keyboard_input import focus
from smash_ai.ryujinx.launcher import launch_instance

_LOCK_FILENAME = "smash_ai_instance.lock"
_STILL_ACTIVE = 259  # Win32 GetExitCodeProcess sentinel for "still running"
_SHUTDOWN_TIMEOUT = 15.0  # seconds to wait for a clean exit before killing it


def _lock_path(instance_id: int) -> Path:
    return instance_dir(instance_id) / _LOCK_FILENAME


def _pid_is_alive(pid: int) -> bool:
    try:
        handle = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except Exception:  # noqa: BLE001
        return False
    try:
        return win32process.GetExitCodeProcess(handle) == _STILL_ACTIVE
    finally:
        win32api.CloseHandle(handle)


class RyujinxInstance:
    def __init__(
        self,
        *,
        instance_id: int,
        title_id: str,
        game_path: str | Path,
        update_path: str | None = None,
        dlc_path: list[str] | None = None,
        nb_controller: int = 1,
        window_size: tuple[int, int] = (1920, 1137),
        docked: bool = True,
        resolution_scaling: ResolutionScaling = "x1",
        factor: float = 1.0,
        hide_logs: bool = False,
    ) -> None:
        # hide_logs discards Ryujinx's console output (its log file is kept).
        #
        # window_size is the window's *client* size, Ryujinx's own menu/status
        # bars included. The default, 1920x1137, leaves a game area of exactly
        # 1920x1080 (35px menu bar + 22px status bar): a 1:1 view of the docked
        # 1080p render, which is what recordings want. It needs a screen taller
        # than that; on a 1080p monitor Windows clamps the window height and
        # the game area shrinks (everything still works, just not 1:1).
        #
        # docked / resolution_scaling / factor set the *render* resolution:
        # (1080p docked, 720p handheld) times x1..x4, or times `factor` when
        # resolution_scaling="custom" (factor is rejected for the x-presets).
        # Lower is faster to emulate; everything downstream works from a
        # canonical 1920x1080 frame, so navigation tolerates it (verified down
        # to a 0.3 custom factor).
        # NOTE: update_path/dlc_path aren't wired up yet -- prepare_instance
        # still only registers updates/DLC by copying updates.json/dlc.json
        # from a pre-existing, already-working reference Ryujinx install
        # (see ryujinx/paths.py: REFERENCE_RYUJINX_DATA_DIR). Left as an open
        # question in the draft this was built from: making this instance
        # fully self-contained (registering explicit update/dlc paths
        # directly, no reference install required) is more work and hasn't
        # been done.
        if nb_controller != 1:
            raise NotImplementedError("Only nb_controller=1 is currently supported")
        self.instance_id = instance_id
        self.title_id = title_id
        self.game_path = Path(game_path)
        self.update_path = update_path
        self.dlc_path = dlc_path
        self.window_size = window_size
        self.docked = docked
        self.resolution_scaling = resolution_scaling
        self.factor = factor
        self.hide_logs = hide_logs
        # Validate eagerly rather than at start_instance().
        check_render_options(resolution_scaling, factor)

        self.proc: subprocess.Popen | None = None
        self.hwnd: int | None = None
        self._capture: BackgroundCapture | None = None

        # Created here (synchronously, at construction time) rather than in
        # start_instance(), which matters for concurrent multi-instance use:
        # all ViGEm Xbox360 pads share one SDL joystick GUID, distinguished
        # only by creation order (see instance_setup.py), so instance i's pad
        # must be the i-th VX360Gamepad() created. If this were created
        # inside start_instance() instead, running N instances' start_fight()
        # concurrently on N threads (the normal way to use this class) would
        # race pad creation order against instance_id, silently misassigning
        # pads. Constructing SmashInstance(instance_id=0),
        # SmashInstance(instance_id=1), ... in a plain sequential loop (as
        # every example here does) keeps this correct automatically.
        self.pad = VirtualPad()

    def start_instance(self, *, timeout: float = 40.0) -> None:
        if self.proc is not None:
            raise RuntimeError(
                f"instance {self.instance_id} is already running on this object "
                f"-- call stop_instance() first"
            )

        # Guards against launching a second Ryujinx process against the same
        # instance_id's data directory while one is already alive -- two
        # processes sharing one Config.json/save dir corrupt each other and
        # one of them crashes (found the hard way: a second start_instance()
        # call landed mid-navigation with a GetClientRect "invalid window
        # handle" error once the conflicting process died). A stale lock
        # (process no longer alive, e.g. it crashed or was killed externally)
        # is just cleaned up and ignored.
        lock_path = _lock_path(self.instance_id)
        if lock_path.exists():
            try:
                stale_pid = int(lock_path.read_text().strip())
            except ValueError:
                stale_pid = None
            if stale_pid is not None and _pid_is_alive(stale_pid):
                raise RuntimeError(
                    f"instance {self.instance_id}'s data directory is already in use by a "
                    f"running Ryujinx process (pid {stale_pid}) -- stop it first "
                    f"(call stop_instance() on whichever object started it, or close it "
                    f"manually) before starting a new one on the same instance_id"
                )
            lock_path.unlink()

        prepare_instance(
            self.instance_id,
            title_id=self.title_id,
            window_w=self.window_size[0],
            window_h=self.window_size[1],
            docked=self.docked,
            resolution_scaling=self.resolution_scaling,
            factor=self.factor,
        )
        sync_cache_in(self.instance_id, self.title_id)
        self.proc = launch_instance(self.instance_id, game_file=self.game_path, hide_logs=self.hide_logs)
        lock_path.write_text(str(self.proc.pid), encoding="utf-8")
        self.hwnd = find_main_window_by_pid(self.proc.pid, timeout=timeout)
        self._capture = BackgroundCapture(self.hwnd)

    def stop_instance(self) -> None:
        # Deliberately doesn't close self.pad -- it's tied to this object's
        # whole lifetime (see __init__), not just one run, so start_instance()
        # can be called again on the same object afterwards.
        lock_path = _lock_path(self.instance_id)
        if lock_path.exists():
            lock_path.unlink()
        if self._capture is not None:
            self._capture.stop()
            self._capture = None
        proc = self.proc
        # The window may already be gone -- closed by hand, or by the
        # process having already exited on its own -- in which case
        # PostMessage would raise instead of just doing nothing.
        if self.hwnd is not None and win32gui.IsWindow(self.hwnd):
            try:
                win32gui.PostMessage(self.hwnd, win32con.WM_CLOSE, 0, 0)
            except pywintypes.error:
                pass
            self.hwnd = None
        elif proc is not None:
            # No window to close (hwnd never found, or already gone) --
            # terminate() on an already-exited process is a harmless no-op,
            # so this is also the fallback when the user closed it by hand.
            self.hwnd = None
            try:
                proc.terminate()
            except OSError:
                pass
        if proc is not None:
            # WM_CLOSE above is async -- wait for the process to actually
            # exit (so it's done flushing its cache files to disk) before
            # syncing them out; force-kill it if it won't close in time.
            try:
                proc.wait(timeout=_SHUTDOWN_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.kill()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
        self.proc = None
        if proc is not None:
            try:
                sync_cache_out(self.instance_id, self.title_id)
            except OSError as exc:
                print(f"[instance {self.instance_id}] couldn't sync shader cache back out: {exc}")

    def __enter__(self) -> "RyujinxInstance":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        # Guarantees stop_instance() runs even if the body raises (e.g.
        # start_fight() crashes mid-navigation), so a crashed script doesn't
        # leave an orphaned Ryujinx process running.
        self.stop_instance()

    def _toggle_pause(self) -> None:
        # Ryujinx's default pause/resume hotkey (Config.json: "pause": "F5",
        # confirmed in the reference install), a single toggle. Like
        # keyboard_input.py's other keys, this needs real OS focus to
        # register (Ryujinx's own hotkeys are handled by its UI framework's
        # ordinary keyboard event routing, same as the game-input keyboard
        # backend) -- so this briefly steals foreground focus to this
        # instance's window.
        focus(self.hwnd)
        win32api.keybd_event(win32con.VK_F5, 0, 0, 0)
        time.sleep(0.05)
        win32api.keybd_event(win32con.VK_F5, 0, win32con.KEYEVENTF_KEYUP, 0)
        time.sleep(0.1)

    def pause_emulation(self) -> None:
        self._toggle_pause()

    def resume_emulation(self) -> None:
        self._toggle_pause()

    def get_frame(self, crop_chrome: bool = False) -> tuple[np.ndarray, int]:
        frame, frame_id = self._capture.get_frame()
        if crop_chrome:
            frame = crop_game(frame)
        return frame, frame_id

    def send_input(
        self,
        buttons: frozenset[str] = frozenset(),
        left_stick: tuple[float, float] = (0.0, 0.0),
        right_stick: tuple[float, float] = (0.0, 0.0),
    ) -> None:
        """Sets the full controller input state, held until the next call."""
        self.pad.set_state(buttons=buttons, left_stick=left_stick, right_stick=right_stick)

    def send_input_impulse(
        self,
        buttons: frozenset[str] = frozenset(),
        left_stick: tuple[float, float] = (0.0, 0.0),
        right_stick: tuple[float, float] = (0.0, 0.0),
        duration_ms: int = 100
    ) -> None:
        """Holds the given input state for `duration_ms`, then returns to neutral."""
        self.pad.set_state(buttons=buttons, left_stick=left_stick, right_stick=right_stick)
        time.sleep(duration_ms / 1000)
        self.pad.set_state()


