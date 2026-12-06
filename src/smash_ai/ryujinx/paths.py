"""Path configuration generic to any Ryujinx-automated game."""

from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[3]

RYUJINX_EXE = Path(r"C:\Ryujinx\Ryujinx.exe")

# The user's normal, already-working Ryujinx install. Used as a reference to
# copy keys/firmware/update-registration from when building isolated
# per-instance data directories.
REFERENCE_RYUJINX_DATA_DIR = Path.home() / "AppData" / "Roaming" / "Ryujinx"

INSTANCES_ROOT = PROJECT_ROOT / "instances"
