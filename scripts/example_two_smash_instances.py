"""Two concurrent SmashInstance fights, proving the class-based API works
multi-instance (not just single-instance)."""

import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from smash_ai.smash_instance import SmashInstance

NUM = 2
RULESET_NAME = "lvl 3"
CHARACTER = "lucina"

instances = [SmashInstance(instance_id=i) for i in range(NUM)]
results = {}
fights = {}


def run(i: int) -> None:
    try:
        fights[i] = instances[i].start_fight(RULESET_NAME, CHARACTER)
        frame, frame_id = fights[i].get_frame()
        results[i] = f"fight started, frame shape={frame.shape} id={frame_id}"
    except Exception as e:  # noqa: BLE001
        results[i] = f"FAILED: {e!r}"
    print(f"[inst{i}] done: {results[i]}")


threads = [threading.Thread(target=run, args=(i,)) for i in range(NUM)]
for t in threads:
    t.start()
for t in threads:
    t.join()

print("results:", results)
print("hwnds for inspection:", [inst.hwnd for inst in instances])
