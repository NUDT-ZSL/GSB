"""一键验收：固定种子场景的安全间距、障碍不侵入、事件一致性与两次重放一致性。"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from crowd_sim.scene import generate_scene, load_scene_file
from crowd_sim.simulator import CrowdSimulator, state_hash
from crowd_sim.verification import verify_frames


def main(scene_path: str | None = None) -> int:
    scene = load_scene_file(scene_path) if scene_path else generate_scene()
    simulator = CrowdSimulator(scene)
    frames = simulator.run()
    report = verify_frames(scene, frames)

    digest = state_hash(frames)
    summary = {
        "seed": scene.seed,
        "frames": len(frames),
        "state_hash": digest,
        "collision_events": report["collision_events"],
        "break_formation_events": report["break_formation_events"],
        "spatial_violations": len(report["spatial_violations"]),
        "event_consistency_errors": len(report["event_consistency_errors"]),
        "replay_identical": report["replay"]["identical"],
        "replay_hash_a": report["replay"]["hash_a"],
        "replay_hash_b": report["replay"]["hash_b"],
        "passed": report["passed"],
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if not report["passed"]:
        print("验收未通过：", json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    print("\n全部验收项通过：两两距离不小于避让半径之和、单位不进入障碍、"
          "事件与距离判定一致、两次重放逐帧输出相同。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1] if len(sys.argv) > 1 else None))
