"""Records an emulator window to video at a fixed frame rate together with the
controller input that was played, for imitation-learning data.

Video: the game viewport (no Ryujinx menu/status bars) is grabbed from the
screen with DXGI desktop duplication (`dxcam`, 60 fps -- the PrintWindow path
used elsewhere tops out near 28) and piped to ffmpeg (NVENC when available).

Input: an `InputForwarder` thread reads a physical controller, forwards every
change to the instance's virtual pad -- so the game is played with that
controller -- and logs it. It can run for the whole session (menus included);
the recorder only reads its log. Frames and input share one clock
(`time.perf_counter`).

Slots: the video is constant-frame-rate. Slot k is nominally at
`t_first + k / fps`; when the capture loop falls behind, the missing slots are
filled with a copy of the previous frame. `frame_dup` flags *every* slot whose
pixels are identical to the previous slot's -- that catch-up copy, but also
(usually more often) a slot where the capture arrived on schedule but the game
itself hadn't rendered a new frame yet (Ryujinx running below the capture's
target fps re-presents the same backbuffer; DXGI/dxcam still hands back a
"fresh" frame right on time, so this case is invisible to anything that only
watches capture timing -- it has to be caught by comparing pixels). Per-slot
controller state is the latest state at or before the slot's nominal time.

Output (in `out_dir`): video.mp4, inputs.npz, meta.json -- see `FightRecorder.stop`.
"""

from __future__ import annotations

import ctypes
import datetime
import json
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Protocol

import dxcam
import numpy as np
import win32api
import win32gui

from smash_ai.ryujinx.frame import game_viewport
from smash_ai.ryujinx.gamepad import VirtualPad
from smash_ai.ryujinx.xinput import IDLE, PadState

# Screen coordinates must be physical pixels to line up with dxcam's.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except (OSError, AttributeError):  # already set, or unsupported
    pass

OUTPUT_SIZE = (1920, 1080)
_POLL_INTERVAL = 0.001  # controller polling period (needs timeBeginPeriod(1) to hold)


class InputSource(Protocol):
    def read(self) -> PadState: ...


def _pick_codec(codec: str) -> list[str]:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg not found on PATH")
    encoders = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
    if codec == "auto":
        codec = "h264_nvenc" if "h264_nvenc" in encoders else "libx264"
    if codec == "h264_nvenc":
        return ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", "18", "-b:v", "0"]
    if codec == "libx264":
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "16"]
    raise ValueError(f"unknown codec {codec!r} (use auto, h264_nvenc or libx264)")


class InputForwarder:
    """Forwards a physical controller to a virtual pad from a background
    thread, keeping a timestamped log of every change (absolute
    `time.perf_counter` times)."""

    def __init__(self, pad: VirtualPad, source: InputSource) -> None:
        self.pad = pad
        self.source = source
        self.events: list[tuple] = []  # (t, buttons, lt, rt, lx, ly, rx, ry)
        self._latest = IDLE
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def latest(self) -> PadState:
        return self._latest

    def start(self) -> None:
        ctypes.windll.winmm.timeBeginPeriod(1)  # without this a 1 ms sleep is ~15 ms
        self._thread = threading.Thread(target=self._loop, name="pad-forward", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=5)
            self._thread = None
            ctypes.windll.winmm.timeEndPeriod(1)
        self.pad.set_raw(IDLE)

    def _loop(self) -> None:
        last: PadState | None = None
        while not self._stop.is_set():
            state = self.source.read()
            if state != last:
                self.pad.set_raw(state)
                self.events.append((time.perf_counter(), *state.as_tuple()))
                self._latest = state
                last = state
            time.sleep(_POLL_INTERVAL)


class FightRecorder:
    def __init__(
        self,
        hwnd: int,
        forwarder: InputForwarder,
        out_dir: str | Path,
        *,
        fps: int = 60,
        codec: str = "auto",
        output_size: tuple[int, int] = OUTPUT_SIZE,
        extra: dict | None = None,
    ) -> None:
        # output_size is the saved video's size; the capture itself is always the
        # native game area and is scaled down by ffmpeg. Must be even (yuv420p).
        if output_size[0] % 2 or output_size[1] % 2:
            raise ValueError(f"output_size {output_size} must have even sides")
        self.output_size = output_size
        self.hwnd = hwnd
        self.forwarder = forwarder
        self.out_dir = Path(out_dir)
        self.fps = fps
        self.codec = codec
        self.extra = extra or {}

        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._ffmpeg: subprocess.Popen | None = None
        self._cam = None
        self._origin = 0.0
        self._started_at = ""
        self._region = (0, 0, 0, 0)
        self._error: str | None = None

        self._frame_t: list[float] = []  # real arrival time per slot (dup slots: slot time)
        self._frame_dup: list[bool] = []
        self._t_first: float | None = None

    # -- public ----------------------------------------------------------------

    @property
    def frames(self) -> int:
        return len(self._frame_dup)

    @property
    def dup_frames(self) -> int:
        return sum(self._frame_dup)

    @property
    def latest_input(self) -> PadState:
        return self.forwarder.latest

    @property
    def running(self) -> bool:
        return bool(self._threads) and not self._stop.is_set()

    @property
    def error(self) -> str | None:
        return self._error

    def start(self) -> None:
        self.out_dir.mkdir(parents=True, exist_ok=True)
        self._region = self._screen_region()
        x0, y0, x1, y1 = self._region
        width, height = x1 - x0, y1 - y0
        if (width, height) != OUTPUT_SIZE:
            print(f"[recorder] warning: game area is {width}x{height}, not native {OUTPUT_SIZE[0]}x{OUTPUT_SIZE[1]} "
                  f"-- video will be scaled (use window_size=(1920, 1137) for a 1:1 recording)")

        cmd = [
            shutil.which("ffmpeg"), "-y", "-hide_banner", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{width}x{height}", "-framerate", str(self.fps), "-i", "-",
        ]
        if (width, height) != self.output_size:
            cmd += ["-vf", f"scale={self.output_size[0]}:{self.output_size[1]}:flags=lanczos"]
        cmd += [*_pick_codec(self.codec), "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(self.out_dir / "video.mp4")]
        self._ffmpeg = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)

        self._cam = dxcam.create(output_idx=0, output_color="BGR")
        self._started_at = datetime.datetime.now().isoformat(timespec="seconds")
        self._origin = time.perf_counter()
        self._threads = [threading.Thread(target=self._capture_loop, name="capture", daemon=True)]
        for thread in self._threads:
            thread.start()

    def stop(self) -> dict:
        """Stops recording, finalises the files and returns the metadata dict.

        inputs.npz holds, per video frame k (length = frame count): frame_time
        (s since recording start; the arrival time, or the slot time for
        duplicated frames), frame_dup, and the controller state in effect at the
        slot time: buttons (XInput bitmask), lt, rt (0..255), lx, ly, rx, ry
        (int16, y up). The raw change log is event_time/event_buttons/... .
        """
        self._stop.set()
        for thread in self._threads:
            thread.join(timeout=10)
        if self._cam is not None:
            try:
                self._cam.stop()
            finally:
                self._cam.release()
                self._cam = None
        ffmpeg_stderr = ""
        if self._ffmpeg is not None:
            try:
                self._ffmpeg.stdin.close()
            except OSError:
                pass
            try:
                self._ffmpeg.wait(timeout=120)
            except subprocess.TimeoutExpired:
                self._ffmpeg.kill()
            ffmpeg_stderr = self._ffmpeg.stderr.read().decode(errors="replace")

        frames = self.frames
        t_first = self._t_first or 0.0
        slot_t = t_first + np.arange(frames) / self.fps
        ev = self._relative_events()
        idx = np.clip(np.searchsorted(ev[:, 0], slot_t, side="right") - 1, 0, max(len(ev) - 1, 0)) if len(ev) else np.zeros(frames, int)
        state = ev[idx, 1:] if len(ev) else np.zeros((frames, 7))
        np.savez_compressed(
            self.out_dir / "inputs.npz",
            fps=self.fps,
            frame_time=np.array(self._frame_t, dtype=np.float64),
            frame_dup=np.array(self._frame_dup, dtype=bool),
            buttons=state[:, 0].astype(np.uint16), lt=state[:, 1].astype(np.uint8), rt=state[:, 2].astype(np.uint8),
            lx=state[:, 3].astype(np.int16), ly=state[:, 4].astype(np.int16),
            rx=state[:, 5].astype(np.int16), ry=state[:, 6].astype(np.int16),
            event_time=ev[:, 0],
            event_buttons=ev[:, 1].astype(np.uint16), event_lt=ev[:, 2].astype(np.uint8), event_rt=ev[:, 3].astype(np.uint8),
            event_lx=ev[:, 4].astype(np.int16), event_ly=ev[:, 5].astype(np.int16),
            event_rx=ev[:, 6].astype(np.int16), event_ry=ev[:, 7].astype(np.int16),
        )
        x0, y0, x1, y1 = self._region
        meta = {
            "started_at": self._started_at,
            "fps": self.fps,
            "frames": frames,
            "dup_frames": self.dup_frames,
            "duration_s": frames / self.fps,
            "first_frame_offset_s": t_first,
            "capture_size": [x1 - x0, y1 - y0],
            "video_size": list(self.output_size),
            "screen_region": list(self._region),
            "codec": self.codec,
            "input_events": len(ev),
            "ffmpeg_returncode": self._ffmpeg.returncode if self._ffmpeg else None,
            "error": self._error or (ffmpeg_stderr.strip() or None),
            **self.extra,
        }
        (self.out_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        return meta

    # -- internals ---------------------------------------------------------------

    def _screen_region(self) -> tuple[int, int, int, int]:
        """The game viewport in dxcam's coordinates (primary monitor, origin top-left)."""
        if win32gui.IsIconic(self.hwnd):
            raise RuntimeError("the emulator window is minimized")
        left, top, right, bottom = win32gui.GetClientRect(self.hwnd)
        ox, oy = win32gui.ClientToScreen(self.hwnd, (0, 0))
        vx0, vy0, vx1, vy1 = game_viewport(right - left, bottom - top)
        info = win32api.GetMonitorInfo(win32api.MonitorFromWindow(self.hwnd, 2))  # MONITOR_DEFAULTTONEAREST
        if not info["Flags"] & 1:
            raise RuntimeError("the emulator window must be on the primary monitor to be recorded")
        ml, mt, mr, mb = info["Monitor"]
        region = (ox + vx0 - ml, oy + vy0 - mt, ox + vx1 - ml, oy + vy1 - mt)
        if region[0] < 0 or region[1] < 0 or region[2] > mr - ml or region[3] > mb - mt:
            raise RuntimeError(f"the game area {region} is partly off-screen -- the whole window must be visible")
        return region

    def _relative_events(self) -> np.ndarray:
        """The forwarder's change log as an (N, 8) array with times relative to
        the recording start; the state in effect at the start becomes event 0."""
        events = list(self.forwarder.events)
        before = [e for e in events if e[0] < self._origin]
        initial = before[-1][1:] if before else IDLE.as_tuple()
        rows = [(0.0, *initial)] + [(e[0] - self._origin, *e[1:]) for e in events if e[0] >= self._origin]
        return np.array(rows, dtype=np.float64).reshape(-1, 8)

    @property
    def latest_frame(self):
        """Most recent captured screen region (BGR ndarray), or None. Lets
        callers inspect the game without a second, stutter-inducing capture."""
        return getattr(self, "_latest_frame", None)

    def _capture_loop(self) -> None:
        x0, y0, x1, y1 = self._region
        expected_shape = (y1 - y0, x1 - x0, 3)
        stdin = self._ffmpeg.stdin
        prev: bytes | None = None
        try:
            self._cam.start(region=self._region, target_fps=self.fps, video_mode=True)
            while not self._stop.is_set():
                frame = self._cam.get_latest_frame()
                t = time.perf_counter() - self._origin
                if frame is None:
                    continue
                if frame.shape != expected_shape:
                    raise RuntimeError(f"captured {frame.shape}, expected {expected_shape} (DPI scaling?)")
                if self._t_first is None:
                    self._t_first = t
                slot = int((t - self._t_first) * self.fps + 0.5)
                written = len(self._frame_dup)
                if slot < written:
                    continue  # faster than the slot clock: skip the surplus frame
                while written < slot and prev is not None:  # behind: repeat the last frame
                    stdin.write(prev)
                    self._frame_t.append(self._t_first + written / self.fps)
                    self._frame_dup.append(True)
                    written += 1
                self._latest_frame = frame
                data = frame.tobytes()
                stdin.write(data)
                self._frame_t.append(t)
                self._frame_dup.append(prev is not None and data == prev)
                prev = data
        except (OSError, RuntimeError) as exc:  # broken pipe, bad frame size...
            self._error = f"{type(exc).__name__}: {exc}"
            self._stop.set()
