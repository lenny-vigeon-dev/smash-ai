"""Record fights you play yourself, for imitation-learning data.

Boots the emulator to the main menu and hands it over: you play with your own
controller (forwarded to the emulator), navigating the menus yourself. Recording
starts when you press + on the "Ready to Fight" screen and stops when the
results screen appears; then it waits for the next fight. Ctrl+C ends the
session (and stops a recording in progress).

    uv run python scripts/record_fight.py
    uv run python scripts/record_fight.py --matches 5
    uv run python scripts/record_fight.py --auto --character lucina --ruleset "lvl 3"

--auto drives the menus itself (ruleset + character) and starts recording at
once, instead of waiting for you; useful for testing.

Controllers: a Nintendo Switch Pro Controller (or anything SDL knows) is picked
automatically; use --controller xinput / xinput:N / sdl:<name or index> to
choose. Needs ffmpeg on PATH and the emulator window fully visible on the
primary monitor. Fights are scored live in the console (see smash_ai.evaluator; --no-score
turns it off). Each fight is saved to recordings/<timestamp>_<n>/ as
video.mp4 (1080p60 by default, --resolution to shrink), inputs.npz, score.csv and meta.json (see smash_ai.ryujinx.recorder).
"""

import argparse
import datetime
import sys
import time
from pathlib import Path

import win32gui

from smash_ai.evaluator import MatchEvaluator
from smash_ai.navigator import boot_to_main_hub
from smash_ai.recording_session import wait_for_match_end, wait_for_match_start
from smash_ai.ryujinx.input_source import open_controller
from smash_ai.ryujinx.recorder import FightRecorder, InputForwarder
from smash_ai.smash_instance import SmashInstance

parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
parser.add_argument("--matches", type=int, default=None, help="stop after this many recorded fights (default: until Ctrl+C)")
parser.add_argument("--out", default="recordings", help="parent folder for recordings")
parser.add_argument("--controller", default="auto", help="auto | xinput | xinput:N | sdl:<name or index>")
parser.add_argument("--auto", action="store_true", help="navigate to the fight automatically instead of letting you")
parser.add_argument("--character", default="lucina", help="with --auto: fighter slug")
parser.add_argument("--ruleset", default="lvl 3", help='with --auto: ruleset name')
parser.add_argument("--max-minutes", type=float, default=10.0, help="safety cap per fight")
parser.add_argument("--show-logs", action="store_true", help="show Ryujinx's console log (hidden by default)")
parser.add_argument("--score-delay", type=float, default=7.0, help="seconds after the fight is triggered before scoring starts (the intro shows fake percents)")
parser.add_argument("--no-score", action="store_true", help="don't score the fight live")
parser.add_argument("--resolution", default="1080", help="saved video size: 1080 | 720 | 540 | 360 (16:9 heights) or WxH (default 1080 = 1920x1080)")
parser.add_argument("--fps", type=int, default=60)
parser.add_argument("--codec", default="auto", choices=["auto", "h264_nvenc", "libx264"])
args = parser.parse_args()


def parse_resolution(text: str) -> tuple[int, int]:
    text = text.lower().rstrip("p")
    if "x" in text:
        width, height = (int(part) for part in text.split("x"))
    else:
        height = int(text)
        width = round(height * 16 / 9 / 2) * 2
    return width, height


try:
    output_size = parse_resolution(args.resolution)
except ValueError:
    parser.error(f"bad --resolution {args.resolution!r} (e.g. 720, 720p or 1280x720)")

session_dir = Path(args.out) / f"{datetime.datetime.now():%Y%m%d_%H%M%S}"
saved = 0

with SmashInstance(instance_id=0, hide_logs=not args.show_logs) as instance:  # default window: native 1920x1080 game area
    source, description = open_controller(instance.pad, args.controller)
    print(f"[record] controller: {description}")
    forwarder = InputForwarder(instance.pad, source)

    costume = None
    try:
        if args.auto:
            costume = instance.start_fight(args.ruleset, args.character).costume
            forwarder.start()
        else:
            instance.start_instance()
            boot_to_main_hub(instance.hwnd, instance.pad)
            forwarder.start()
            print("[record] over to you: pick a ruleset and fighter, then press + on 'Ready to Fight' to start recording")

        while win32gui.IsWindow(instance.hwnd) and (args.matches is None or saved < args.matches):
            if not args.auto:
                print("[record] waiting for a fight (press + on 'Ready to Fight')...")
                if not wait_for_match_start(instance.hwnd, forwarder):
                    break

            out_dir = session_dir / f"{saved + 1:02d}"
            recorder = FightRecorder(
                instance.hwnd, forwarder, out_dir, fps=args.fps, codec=args.codec, output_size=output_size,
                extra={"controller": description, "auto": args.auto, "costume": costume},
            )
            recorder.start()
            print(f"[record] RECORDING -> {out_dir}")
            on_frame, score_log, finish_score = None, [], lambda: None
            if not args.no_score:
                evaluator, t_start, total, last = MatchEvaluator(), time.monotonic(), [0.0], [None]

                def on_frame(frame):
                    if time.monotonic() - t_start < args.score_delay:
                        return  # intro cinematic: HUD shows placeholder percents
                    step = evaluator.update(frame)
                    if step.done and step.p1_won is None:
                        return  # result already announced
                    t = time.monotonic() - t_start
                    total[0] += step.reward
                    score_log.append((t, step.p1, step.p2, step.reward))
                    if (step.p1, step.p2) != last[0] or step.done:
                        last[0] = (step.p1, step.p2)
                        end = (f"  -- {'YOU WIN' if step.p1_won else 'YOU LOSE'} with {step.seconds_left or 0}s left") if step.done else ""
                        print(f"[score] {t:6.1f}s  you {step.p1:3d}%  opponent {step.p2:3d}%  "
                              f"reward {step.reward:+.2f}  total {total[0]:+.2f}{end}")

                def finish_score():
                    out_dir.mkdir(parents=True, exist_ok=True)
                    with open(out_dir / "score.csv", "w") as f:
                        f.write("t,p1_percent,p2_percent,reward\n")
                        f.writelines(f"{t:.2f},{a},{b},{r:.4f}\n" for t, a, b, r in score_log)
                    print(f"[score] fight total {total[0]:+.2f}")
            try:
                reason = wait_for_match_end(instance.hwnd, recorder, max_seconds=args.max_minutes * 60,
                                            on_frame=on_frame, frame_every=0.2)
            except KeyboardInterrupt:
                reason = "interrupted"
            meta = recorder.stop()
            finish_score()
            saved += 1
            print(f"[record] stopped ({reason}): {meta['duration_s']:.1f}s, {meta['frames']} frames "
                  f"({meta['dup_frames']} duplicated), {meta['input_events']} input events")
            if meta["error"]:
                print(f"[record] problem: {meta['error']}", file=sys.stderr)
            if reason in ("interrupted", "window closed", "error") or args.auto:
                break
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n[record] interrupted")
    finally:
        forwarder.stop()

print(f"[record] done, {saved} fight(s) saved under {session_dir}")
