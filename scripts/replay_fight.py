"""Replay a recorded fight with the controller inputs and score shown underneath.

    uv run python scripts/replay_fight.py recordings/20261207_010728/01
    uv run python scripts/replay_fight.py recordings/20261207_010728/01 --speed 0.5
    uv run python scripts/replay_fight.py recordings/.../01 --export replay.mp4
    uv run python scripts/replay_fight.py recordings/.../01 --snapshot 42.5 frame.png

The window can be resized freely (the picture scales to fit, keeping its
proportions). The video is shown at 720p (--height) to start with, with a footer holding a drawing of the
controller -- the back (shoulders / triggers) and the top (sticks, d-pad, face
buttons, -/+) -- where whatever is pressed lights up red, plus the percents,
reward and clock recorded with the fight (score.csv; scoring starts a few
seconds in, after the intro).

Keys: space pause/resume, left/right (or a/d) step one frame, j/l jump 5 s
back/forward, +/- playback speed, q or Esc quit. Buttons are labelled the
Nintendo way (the right face button is A, the bottom one B).
"""

import argparse
import time
from pathlib import Path

import cv2
import numpy as np

from smash_ai.ryujinx import xinput

parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
parser.add_argument("folder", help="a recording folder (holds video.mp4, inputs.npz, score.csv)")
parser.add_argument("--height", type=int, default=720, help="video height at start / in exports; width follows at 16:9 (default 720)")
parser.add_argument("--speed", type=float, default=1.0, help="initial playback speed")
parser.add_argument("--export", metavar="FILE", help="write the composed replay to this mp4 instead of opening a window")
parser.add_argument("--snapshot", nargs=2, metavar=("SECONDS", "FILE"), help="save the composed frame at this time and exit")
args = parser.parse_args()

folder = Path(args.folder)
if not (folder / "video.mp4").exists():
    parser.error(f"{folder} has no video.mp4 (pass a recording folder such as recordings/<timestamp>/01)")

START_W = round(args.height * 16 / 9 / 2) * 2
FOOTER_W, FOOTER_H = 1280, 240  # the footer is drawn at this size, then scaled with the picture
ASPECT = 9 / 16 + FOOTER_H / FOOTER_W  # total height / width
BG, IDLE, ON, OUTLINE, TEXT = (28, 28, 28), (78, 78, 78), (40, 40, 235), (150, 150, 150), (230, 230, 230)

# ---- data -------------------------------------------------------------------------------------

cap = cv2.VideoCapture(str(folder / "video.mp4"))
fps = cap.get(cv2.CAP_PROP_FPS) or 60.0
n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
inputs = np.load(folder / "inputs.npz")
buttons, lt, rt = inputs["buttons"], inputs["lt"], inputs["rt"]
lx, ly, rx, ry = (inputs[k] for k in ("lx", "ly", "rx", "ry"))
dup = inputs["frame_dup"]

score = np.zeros((0, 4))
if (folder / "score.csv").exists():
    score = np.loadtxt(folder / "score.csv", delimiter=",", skiprows=1, ndmin=2)
score_cum = np.cumsum(score[:, 3]) if len(score) else score


# ---- drawing ----------------------------------------------------------------------------------

def put(img, text, org, scale=0.6, color=TEXT, thick=1, center=False):
    if center:
        (w, h), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, thick)
        org = (org[0] - w // 2, org[1] + h // 2)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


def button(img, rect, label, pressed, fill=None):
    x, y, w, h = rect
    cv2.rectangle(img, (x, y), (x + w, y + h), ON if pressed else IDLE, -1)
    if fill is not None and not pressed and fill > 0:  # analog fill, bottom up
        cv2.rectangle(img, (x, y + h - round(h * fill)), (x + w, y + h), ON, -1)
    cv2.rectangle(img, (x, y), (x + w, y + h), OUTLINE, 1)
    put(img, label, (x + w // 2, y + h // 2), 0.5, center=True)


def disc(img, center, radius, label, pressed):
    cv2.circle(img, center, radius, ON if pressed else IDLE, -1, cv2.LINE_AA)
    cv2.circle(img, center, radius, OUTLINE, 1, cv2.LINE_AA)
    if label:
        put(img, label, center, 0.5, center=True)


def stick(img, center, radius, x, y, clicked):
    cv2.circle(img, center, radius, ON if clicked else IDLE, -1, cv2.LINE_AA)
    cv2.circle(img, center, radius, OUTLINE, 1, cv2.LINE_AA)
    dx, dy = x / 32768.0, -y / 32768.0  # screen y points down
    tip = (round(center[0] + dx * radius * 0.8), round(center[1] + dy * radius * 0.8))
    deflected = (dx * dx + dy * dy) ** 0.5 > 0.25
    if deflected:
        cv2.line(img, center, tip, ON, 3, cv2.LINE_AA)
    cv2.circle(img, tip, 9, ON if deflected else (210, 210, 210), -1, cv2.LINE_AA)
    cv2.circle(img, tip, 9, (0, 0, 0), 1, cv2.LINE_AA)


def draw_controller(footer, i):
    b = int(buttons[i])
    held = lambda mask: bool(b & mask)  # noqa: E731

    # Back view: triggers (ZL/ZR) above the shoulders (L/R), as seen from behind.
    put(footer, "BACK", (210, 22), 0.55, OUTLINE, center=True)
    button(footer, (50, 40, 150, 70), "ZL", lt[i] > 30, lt[i] / 255)
    button(footer, (230, 40, 150, 70), "ZR", rt[i] > 30, rt[i] / 255)
    button(footer, (50, 125, 150, 45), "L", held(xinput.LEFT_SHOULDER))
    button(footer, (230, 125, 150, 45), "R", held(xinput.RIGHT_SHOULDER))

    # Top view of a Pro-controller-like layout.
    ox, oy = 440, 20
    put(footer, "TOP", (ox + 220, 22), 0.55, OUTLINE, center=True)
    cv2.rectangle(footer, (ox, oy + 12), (ox + 440, oy + 200), (45, 45, 45), -1)
    cv2.rectangle(footer, (ox, oy + 12), (ox + 440, oy + 200), OUTLINE, 1)
    stick(footer, (ox + 70, oy + 75), 36, lx[i], ly[i], held(xinput.LEFT_THUMB))
    stick(footer, (ox + 290, oy + 145), 36, rx[i], ry[i], held(xinput.RIGHT_THUMB))
    # d-pad
    cx, cy = ox + 140, oy + 145
    for dx, dy, mask in ((0, -26, xinput.DPAD_UP), (0, 26, xinput.DPAD_DOWN), (-26, 0, xinput.DPAD_LEFT), (26, 0, xinput.DPAD_RIGHT)):
        button(footer, (cx + dx - 12, cy + dy - 12, 24, 24), "", held(mask))
    # face buttons, Nintendo labels (the pad reports Xbox positions: A is the bottom one)
    fx, fy = ox + 370, oy + 75
    disc(footer, (fx + 30, fy), 17, "A", held(xinput.B))
    disc(footer, (fx, fy + 30), 17, "B", held(xinput.A))
    disc(footer, (fx, fy - 30), 17, "X", held(xinput.Y))
    disc(footer, (fx - 30, fy), 17, "Y", held(xinput.X))
    button(footer, (ox + 175, oy + 40, 36, 16), "-", held(xinput.BACK))
    button(footer, (ox + 230, oy + 40, 36, 16), "+", held(xinput.START))


def draw_stats(footer, i, paused, speed):
    t = i / fps
    x = 920
    put(footer, f"{int(t // 60)}:{t % 60:04.1f}   frame {i}/{n_frames}", (x, 28), 0.55, OUTLINE)
    row = np.searchsorted(score[:, 0], t, side="right") - 1 if len(score) else -1
    if row >= 0:
        p1, p2, last, total = int(score[row, 1]), int(score[row, 2]), score[row, 3], score_cum[row]
        put(footer, f"YOU   {p1:3d}%", (x, 90), 1.0, (120, 200, 255), 2)
        put(footer, f"CPU   {p2:3d}%", (x, 135), 1.0, (200, 200, 200), 2)
        put(footer, f"reward {total:+.2f}", (x, 185), 0.8, TEXT, 2)
        if abs(last) > 0.3:
            put(footer, f"{last:+.2f}", (x + 190, 185), 0.8, ON if last < 0 else (90, 220, 90), 2)
    else:
        put(footer, "no score yet" if len(score) else "no score.csv", (x, 110), 0.7, OUTLINE)
    state = ("PAUSED  " if paused else "") + (f"x{speed:g}" if speed != 1 else "")
    if dup[i]:
        state += "  (repeated frame)"
    put(footer, state.strip(), (x, 225), 0.5, OUTLINE)


def compose(frame, i, paused=False, speed=1.0, width=START_W):
    """The video frame plus footer as one image `width` pixels wide."""
    video_h = round(width * 9 / 16)
    shrinking = width < frame.shape[1]
    video = cv2.resize(frame, (width, video_h), interpolation=cv2.INTER_AREA if shrinking else cv2.INTER_LINEAR)
    footer = np.full((FOOTER_H, FOOTER_W, 3), BG, np.uint8)
    i = min(i, len(buttons) - 1)
    draw_controller(footer, i)
    draw_stats(footer, i, paused, speed)
    if width != FOOTER_W:
        footer = cv2.resize(footer, (width, round(FOOTER_H * width / FOOTER_W)), interpolation=cv2.INTER_AREA if width < FOOTER_W else cv2.INTER_LINEAR)
    return np.vstack([video, footer])


def fit_to_window(frame, i, paused, speed):
    """Composes at the largest size that fits the window, centred on black."""
    _, _, win_w, win_h = cv2.getWindowImageRect(WINDOW)
    if win_w < 64 or win_h < 64:
        return compose(frame, i, paused, speed)
    width = max(320, min(win_w, int(win_h / ASPECT))) // 2 * 2
    image = compose(frame, i, paused, speed, width)
    canvas = np.zeros((win_h, win_w, 3), np.uint8)
    y, x = (win_h - image.shape[0]) // 2, (win_w - image.shape[1]) // 2
    canvas[max(0, y) : max(0, y) + image.shape[0], max(0, x) : max(0, x) + image.shape[1]] = image[: win_h, : win_w]
    return canvas


def read_frame(i):
    cap.set(cv2.CAP_PROP_POS_FRAMES, i)
    ok, frame = cap.read()
    return frame if ok else None


# ---- modes ------------------------------------------------------------------------------------

WINDOW = "replay"

if args.snapshot:
    index = min(n_frames - 1, round(float(args.snapshot[0]) * fps))
    frame = read_frame(index)
    cv2.imwrite(args.snapshot[1], compose(frame, index))
    print(f"saved {args.snapshot[1]} (frame {index})")
    raise SystemExit

if args.export:
    first = compose(read_frame(0), 0)
    writer = cv2.VideoWriter(args.export, cv2.VideoWriter_fourcc(*"mp4v"), fps, (first.shape[1], first.shape[0]))
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    for index in range(n_frames):
        ok, frame = cap.read()
        if not ok:
            break
        writer.write(compose(frame, index))
    writer.release()
    print(f"wrote {args.export}")
    raise SystemExit

cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL | cv2.WINDOW_KEEPRATIO)
cv2.resizeWindow(WINDOW, START_W, round(START_W * ASPECT))
index, paused, speed = 0, False, args.speed
shown = read_frame(0)
clock_start, index_start = time.perf_counter(), 0


def seek(target):
    global index, shown, clock_start, index_start
    index = max(0, min(n_frames - 1, target))
    frame = read_frame(index)
    if frame is not None:
        shown = frame
    clock_start, index_start = time.perf_counter(), index


while True:
    cv2.imshow(WINDOW, fit_to_window(shown, index, paused, speed))
    key = cv2.waitKeyEx(1 if not paused else 30)
    if key in (ord("q"), 27) or cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
        break
    if key == ord(" "):
        paused = not paused
        clock_start, index_start = time.perf_counter(), index
    elif key in (ord("+"), ord("=")):
        speed = min(8.0, speed * 2)
        clock_start, index_start = time.perf_counter(), index
    elif key in (ord("-"), ord("_")):
        speed = max(0.125, speed / 2)
        clock_start, index_start = time.perf_counter(), index
    elif key in (0x270000, ord("d")):  # right arrow
        seek(index + 1)
    elif key in (0x250000, ord("a")):  # left arrow
        seek(index - 1)
    elif key == ord("l"):
        seek(index + round(5 * fps))
    elif key == ord("j"):
        seek(index - round(5 * fps))
    if paused:
        continue
    target = index_start + int((time.perf_counter() - clock_start) * fps * speed)
    if target >= n_frames:
        paused = True
        continue
    while index < target:  # read forward (skipping frames if we're behind)
        ok, frame = cap.read()
        if not ok:
            paused = True
            break
        index += 1
        shown = frame

cv2.destroyAllWindows()
