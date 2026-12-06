"""Launches a single isolated Ryujinx instance."""

from __future__ import annotations

import subprocess
from pathlib import Path

from smash_ai.ryujinx.instance_setup import instance_dir
from smash_ai.ryujinx.paths import RYUJINX_EXE


def launch_instance(instance_id: int, game_file: Path | None, *, hide_logs: bool = False) -> subprocess.Popen:
    root = instance_dir(instance_id)
    args = [str(RYUJINX_EXE), "-r", str(root)]
    if game_file is not None:
        args.append(str(game_file))
    # Ryujinx prints its log to the console it inherits; hide_logs discards it
    # (the log file in the instance's directory is unaffected).
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL} if hide_logs else {}
    return subprocess.Popen(args, cwd=str(RYUJINX_EXE.parent), **quiet)
