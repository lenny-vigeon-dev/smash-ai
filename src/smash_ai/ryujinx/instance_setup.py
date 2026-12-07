"""Builds isolated per-instance Ryujinx data directories.

Each instance gets its own Config.json, save data, and user profile, but
shares the (large, read-only) firmware blob with the reference install via an
NTFS directory junction, and shares game keys / update+DLC registration by
copying the small JSON/key files that merely point at absolute file paths on
disk (the actual NSPs are never duplicated).
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from smash_ai.ryujinx.paths import INSTANCES_ROOT, REFERENCE_RYUJINX_DATA_DIR

KEY_FILES = ["prod.keys", "title.keys", "dev.keys", "keys.txt"]


def instance_dir(instance_id: int) -> Path:
    return INSTANCES_ROOT / f"instance_{instance_id}"


def _make_junction(link_path: Path, target_path: Path) -> None:
    if link_path.exists():
        return
    link_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link_path), str(target_path)],
        check=True,
        capture_output=True,
        text=True,
    )


ResolutionScaling = Literal["custom", "x1", "x2", "x3", "x4"]


def check_render_options(resolution_scaling: str, factor: float) -> None:
    """Raises ValueError for an unknown preset, a non-positive custom factor,
    or a `factor` given alongside a preset it would silently not apply to."""
    if resolution_scaling == "custom":
        if factor <= 0:
            raise ValueError(f"factor must be > 0, got {factor}")
    elif resolution_scaling in ("x1", "x2", "x3", "x4"):
        if factor != 1.0:
            raise ValueError(f"factor only applies to resolution_scaling='custom', not {resolution_scaling!r}")
    else:
        raise ValueError(f"unknown resolution_scaling {resolution_scaling!r}")


def prepare_instance(
    instance_id: int,
    *,
    title_id: str,
    window_w: int = 1920,
    window_h: int = 1137,
    docked: bool = True,
    resolution_scaling: ResolutionScaling = "x1",
    factor: float = 1.0,
) -> Path:
    """Creates (or reuses) an isolated Ryujinx data directory for one instance."""
    root = instance_dir(instance_id)
    (root / "system").mkdir(parents=True, exist_ok=True)
    (root / "bis" / "user").mkdir(parents=True, exist_ok=True)
    (root / "bis" / "user" / "temp").mkdir(parents=True, exist_ok=True)

    # Save data (profile unlocks, DLC "joins the battle" flags, settings,
    # etc.) is copied -- not symlinked -- from the reference install, so each
    # instance starts "already played" instead of replaying every unlock
    # screen from a blank save, but can still diverge independently once N
    # instances are running concurrently.
    for sub in ("save", "saveMeta", "Contents"):
        dst = root / "bis" / "user" / sub
        if dst.exists():
            continue
        src = REFERENCE_RYUJINX_DATA_DIR / "bis" / "user" / sub
        if src.exists():
            shutil.copytree(src, dst)
        else:
            dst.mkdir(parents=True, exist_ok=True)
    (root / "profiles" / "controller").mkdir(parents=True, exist_ok=True)
    (root / "profiles" / "keyboard").mkdir(parents=True, exist_ok=True)
    (root / "games" / title_id / "gui").mkdir(parents=True, exist_ok=True)
    (root / "mods").mkdir(parents=True, exist_ok=True)
    (root / "sdcard").mkdir(parents=True, exist_ok=True)

    # Shader/CPU cache: see sync_cache_in/sync_cache_out -- pulled in fresh on
    # every start_instance() (not just the first), not seeded here.

    # Keys (tiny files, just copy).
    for name in KEY_FILES:
        src = REFERENCE_RYUJINX_DATA_DIR / "system" / name
        if src.exists():
            shutil.copy2(src, root / "system" / name)

    # Firmware (hundreds of MB) is shared read-only via a junction.
    _make_junction(root / "bis" / "system", REFERENCE_RYUJINX_DATA_DIR / "bis" / "system")

    # Controller DB (device name lookup table for SDL).
    src_gcdb = REFERENCE_RYUJINX_DATA_DIR / "gamecontrollerdb.txt"
    if src_gcdb.exists():
        shutil.copy2(src_gcdb, root / "gamecontrollerdb.txt")

    # Update / DLC registration: these JSON files only contain absolute paths
    # to NSPs that live elsewhere on disk, so copying them is cheap and safe.
    for name in ("updates.json", "dlc.json"):
        src = REFERENCE_RYUJINX_DATA_DIR / "games" / title_id / name
        if src.exists():
            shutil.copy2(src, root / "games" / title_id / name)

    _write_config(
        root, instance_id, window_w=window_w, window_h=window_h,
        docked=docked, resolution_scaling=resolution_scaling, factor=factor,
    )
    return root


def _cache_dir(instance_id: int, title_id: str) -> Path:
    return instance_dir(instance_id) / "games" / title_id / "cache"


def _shared_cache_dir(title_id: str) -> Path:
    # The same "original spot" the reference Ryujinx install itself uses --
    # not a project-owned copy, so manual play and every automated instance
    # both draw from and contribute to one pool.
    return REFERENCE_RYUJINX_DATA_DIR / "games" / title_id / "cache"


def _dir_size(path: Path) -> int:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) if path.exists() else -1


def _replace_dir(dst: Path, src: Path) -> None:
    """Makes `dst` a copy of `src` (no-op if `src` doesn't exist or they
    already look identical by total size -- cheap short-circuit for the
    common case where nothing changed since the last sync). Copies to a
    sibling temp dir first and swaps it in, so a crash mid-copy can't leave
    `dst` half-overwritten."""
    if not src.exists() or _dir_size(dst) == _dir_size(src):
        return
    tmp = dst.with_name(dst.name + ".tmp_sync")
    if tmp.exists():
        shutil.rmtree(tmp)
    shutil.copytree(src, tmp)
    if dst.exists():
        shutil.rmtree(dst)
    tmp.rename(dst)


def sync_cache_in(instance_id: int, title_id: str) -> None:
    """Pulls the shared cache (CPU JIT translations + compiled GPU shaders)
    into this instance before it starts, so it benefits from everything
    compiled anywhere (manual play on the reference install, or any other
    instance) since it last ran -- without this, a fresh or rarely-used
    instance recompiles shaders from zero, which is the main source of
    in-match stutter."""
    _replace_dir(_cache_dir(instance_id, title_id), _shared_cache_dir(title_id))


def sync_cache_out(instance_id: int, title_id: str) -> None:
    """Pushes this instance's cache back to the shared location after it
    stops, so whatever it compiled this session helps every other instance
    (and manual play) from now on.

    CAVEAT: this is a last-writer-wins copy, not a merge -- Ryujinx's cache
    files aren't mergeable outside the emulator itself. Fine for the common
    case (one instance at a time, or instances mostly hitting the same
    content), but if two instances run concurrently and each compiles
    something the other doesn't, whichever calls this last overwrites the
    shared cache with its own version, silently dropping the other's unique
    additions from the shared pool (that instance still keeps its own copy
    locally, until its next sync_cache_in overwrites it in turn)."""
    _replace_dir(_shared_cache_dir(title_id), _cache_dir(instance_id, title_id))


def _write_config(
    root: Path,
    instance_id: int,
    *,
    window_w: int,
    window_h: int,
    docked: bool,
    resolution_scaling: ResolutionScaling,
    factor: float,
) -> None:
    config_path = root / "Config.json"
    reference_config_path = REFERENCE_RYUJINX_DATA_DIR / "Config.json"
    config = json.loads(reference_config_path.read_text(encoding="utf-8"))

    config["skip_user_profiles"] = True
    config["use_input_global_config"] = True
    config["enable_discord_integration"] = False
    config["check_updates_on_start"] = False
    config["show_confirm_exit"] = False
    config["show_console"] = True
    config["start_fullscreen"] = False
    config["start_no_ui"] = False
    config["disable_input_when_out_of_focus"] = False
    config["enable_keyboard"] = False
    config["enable_mouse"] = False
    config["game_dirs"] = []
    config["autoload_dirs"] = []

    # Render resolution = (docked ? 1080p : 720p) * scale. Pinned here rather
    # than inherited from the reference install so every instance renders the
    # same regardless of how the user's own Ryujinx is set up.
    check_render_options(resolution_scaling, factor)
    config["docked_mode"] = docked
    if resolution_scaling == "custom":
        config["res_scale"] = -1  # Ryujinx's marker for "use res_scale_custom"
        config["res_scale_custom"] = factor
    else:
        config["res_scale"] = int(resolution_scaling[1])

    config["window_startup"] = {
        "window_size_width": window_w,
        "window_size_height": window_h,
        # Top-left of the screen: the window is as big as the screen allows
        # (see RyujinxInstance's window_size), so any offset would push part
        # of it off-screen.
        "window_position_x": 0,
        "window_position_y": 0,
        "window_maximized": False,
    }

    # Player1 is bound to this instance's own virtual XInput pad (vgamepad /
    # ViGEmBus). All ViGEm Xbox360 pads share one SDL joystick GUID; only the
    # leading index differs, matching creation order -- so instance i's pad
    # must be the i-th VX360Gamepad() created (see gamepad.py), with no
    # other XInput pads created out of order before it.
    device_id = f"{instance_id}-00000003-045e-0000-8e02-000014017801"
    config["input_config"] = [
        {
            "left_joycon_stick": {
                "joystick": "Left", "invert_stick_x": False, "invert_stick_y": False,
                "rotate90_cw": False, "stick_button": "LeftStick",
            },
            "right_joycon_stick": {
                "joystick": "Right", "invert_stick_x": False, "invert_stick_y": False,
                "rotate90_cw": False, "stick_button": "RightStick",
            },
            "deadzone_left": 0.1,
            "deadzone_right": 0.1,
            "range_left": 1,
            "range_right": 1,
            "trigger_threshold": 0.5,
            "motion": {
                "motion_backend": "GamepadDriver", "sensitivity": 100,
                "gyro_deadzone": 1, "enable_motion": True,
            },
            "rumble": {
                "strong_rumble": 1, "weak_rumble": 1,
                "enable_rumble": False, "use_hdrumble": False,
            },
            "led": {"enable_led": False, "turn_off_led": False, "use_rainbow": False, "led_color": 0},
            "left_joycon": {
                "button_minus": "Back", "button_l": "LeftShoulder", "button_zl": "LeftTrigger",
                "button_sl": "SingleLeftTrigger0", "button_sr": "SingleRightTrigger0",
                "dpad_up": "DpadUp", "dpad_down": "DpadDown",
                "dpad_left": "DpadLeft", "dpad_right": "DpadRight",
            },
            "right_joycon": {
                "button_plus": "Start", "button_r": "RightShoulder", "button_zr": "RightTrigger",
                "button_sl": "SingleLeftTrigger1", "button_sr": "SingleRightTrigger1",
                "button_x": "Y", "button_b": "A", "button_y": "X", "button_a": "B",
            },
            "version": 1,
            "backend": "GamepadSDL3",
            "id": device_id,
            "name": f"XInput Controller ({instance_id})",
            "controller_type": "ProController",
            "player_index": "Player1",
            "enable_dynamic_gamepad_swap": False,
        }
    ]
    # Must mirror input_config's players/devices or the whole file fails to
    # parse and Ryujinx silently falls back to defaults (renaming this file
    # to Config.json.<timestamp>.invalid without a visible error dialog).
    config["player_input_assignments"] = [
        {
            "player_index": "Player1",
            "enable_dynamic_input_swap": False,
            "devices": [{"type": "Controller", "id": device_id, "profile_name": None}],
        }
    ]

    config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        raise SystemExit("usage: python -m smash_ai.ryujinx.instance_setup <title_id> [instance_id]")
    title_id = sys.argv[1]
    instance_id = int(sys.argv[2]) if len(sys.argv) > 2 else 0
    path = prepare_instance(instance_id, title_id=title_id)
    print(f"Prepared instance dir: {path}")
