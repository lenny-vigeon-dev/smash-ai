"""Terminal debug view of the character-select cursor chase: '.' background,
'X' the P1 hand (lowercase 'x' = last known position while it's lost),
'O' the navigation target."""

from __future__ import annotations

import os
import sys

VIEW_COLS = 160
VIEW_ROWS = 90

_screen_cleared = False


def render_cursor_map(
    frame_size: tuple[int, int],
    cursor: tuple[float, float] | None,
    target: tuple[float, float] | None,
    *,
    lost: bool = False,
    cols: int = VIEW_COLS,
    rows: int = VIEW_ROWS,
) -> str:
    width, height = frame_size
    grid = [["."] * cols for _ in range(rows)]

    def plot(pos: tuple[float, float] | None, char: str) -> None:
        if pos is None:
            return
        col = min(cols - 1, max(0, int(pos[0] / width * cols)))
        row = min(rows - 1, max(0, int(pos[1] / height * rows)))
        grid[row][col] = char

    plot(target, "O")
    plot(cursor, "x" if lost else "X")
    return "\n".join("".join(line) for line in grid)


def show_cursor_map(
    frame_size: tuple[int, int],
    cursor: tuple[float, float] | None,
    target: tuple[float, float] | None,
    *,
    lost: bool = False,
    status: str = "",
) -> None:
    global _screen_cleared
    if not _screen_cleared:
        if sys.platform == "win32":
            os.system("")  # enables ANSI escape processing in a classic Windows console
        sys.stdout.write("\x1b[2J")
        _screen_cleared = True
    fmt = lambda p: "-" if p is None else f"({p[0]:.0f},{p[1]:.0f})"
    line = f"hand={fmt(cursor)}{' LOST' if lost else ''}  target={fmt(target)}  {status}"
    sys.stdout.write("\x1b[H" + render_cursor_map(frame_size, cursor, target, lost=lost) + "\n" + line + "\x1b[K\n")
    sys.stdout.flush()
