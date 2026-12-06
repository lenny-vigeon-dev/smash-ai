"""Example / smoke test for the new class-based API: boots one instance to
an active fight via SmashInstance, then pulls a few frames to prove
get_frame() works and frame_id advances."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np

from smash_ai.smash_instance import SmashInstance

instance = SmashInstance(instance_id=0, output_resolution=(512, 288), output_is_rgb=False)
fight = instance.start_fight("lvl 3", "lucina")
print("SUCCESS: start_fight completed, hwnd:", instance.hwnd)

last_id = -1
for i in range(5):
    frame, frame_id = fight.get_frame()
    print(f"[{i}] frame shape={frame.shape} dtype={frame.dtype} id={frame_id} (delta={frame_id - last_id})")
    last_id = frame_id
    time.sleep(0.5)

print("pausing...")
instance.pause_emulation()
time.sleep(2.0)
f_before, id_before = fight.get_frame()
time.sleep(1.5)
f_after, id_after = fight.get_frame()
# NOTE: frame_id keeps advancing even while paused -- this backend polls
# continuously rather than being event-driven, so frame_id counts capture
# attempts, not unique renders (see background_capture.py). The real check
# for "did pause actually freeze the game" is pixel content, not frame_id.
print(f"while paused: id_before={id_before} id_after={id_after} (ids keep advancing -- that's expected, see note above)")
print(f"while paused: pixel content identical: {np.array_equal(f_before, f_after)} (this is the real pause check)")

print("resuming...")
instance.resume_emulation()
time.sleep(1.0)
f2, id2 = fight.get_frame()
print(f"after resume: id={id2}, pixel content now differs from pre-pause: {not np.array_equal(f2, f_after)}")

print("hwnd for inspection:", instance.hwnd)
