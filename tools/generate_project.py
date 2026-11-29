#!/usr/bin/env python3
from __future__ import annotations

import json
import math
import random
from pathlib import Path


SEED = 20261130


def main() -> None:
    rng = random.Random(SEED)
    wind_amount = rng.choice([6.0, 7.0, 8.0])
    top_up = rng.choice([2.5, 3.0, 3.5])
    hand_angle = float(rng.choice([90, 120, 150, 210]))
    durations = [
        round(rng.uniform(3.0, 4.0) * 2.0, 1) / 2.0,
        round(rng.uniform(3.0, 4.0) * 2.0, 1) / 2.0,
        round(rng.uniform(5.0, 6.0) * 2.0, 1) / 2.0,
        round(rng.uniform(4.0, 5.0) * 2.0, 1) / 2.0,
        round(rng.uniform(5.0, 6.0) * 2.0, 1) / 2.0,
        round(rng.uniform(3.0, 4.0) * 2.0, 1) / 2.0,
        round(rng.uniform(5.0, 6.0) * 2.0, 1) / 2.0,
    ]

    project = {
        "schema_version": "1.0",
        "id": f"clock-demo-{SEED}",
        "name": "修复师工作台机械钟轮系演示",
        "generator": {
            "seed": SEED,
            "script": "tools/generate_project.py",
            "deterministic": True,
        },
        "units": {
            "length": "mm",
            "angle": "deg",
            "inertia": "g_cm2",
            "stiffness": "N_mm_per_rad",
            "time": "s",
        },
        "drive_root_axis_id": "axis_barrel",
        "axes": [
            {
                "id": "axis_barrel",
                "label": "发条盒轴",
                "position": {"x": 0.0, "y": 0.0, "z": 0.0},
                "initial_angle": 0.0,
            },
            {
                "id": "axis_center",
                "label": "中心轮轴",
                "position": {"x": 11.25, "y": 0.0, "z": 0.0},
                "initial_angle": 0.0,
            },
            {
                "id": "axis_third",
                "label": "三番轮轴",
                "position": {"x": 11.25, "y": 9.0, "z": 0.0},
                "initial_angle": 0.0,
            },
            {
                "id": "axis_fourth",
                "label": "四番轮轴",
                "position": {"x": 11.25, "y": 17.5, "z": 0.0},
                "initial_angle": 0.0,
            },
            {
                "id": "axis_escape",
                "label": "擒纵轮轴",
                "position": {"x": 11.25, "y": 25.0, "z": 0.0},
                "initial_angle": 0.0,
            },
            {
                "id": "axis_hour",
                "label": "时轮轴",
                "position": {"x": 11.25, "y": -16.5, "z": 0.0},
                "initial_angle": 0.0,
            },
        ],
        "gears": [
            {
                "id": "gear_barrel_wheel",
                "axis_id": "axis_barrel",
                "teeth": 80,
                "module": 0.25,
                "role": "wheel",
            },
            {
                "id": "gear_center_pinion",
                "axis_id": "axis_center",
                "teeth": 10,
                "module": 0.25,
                "role": "pinion",
            },
            {
                "id": "gear_center_wheel",
                "axis_id": "axis_center",
                "teeth": 64,
                "module": 0.25,
                "role": "wheel",
            },
            {
                "id": "gear_center_cannon",
                "axis_id": "axis_center",
                "teeth": 12,
                "module": 0.25,
                "role": "cannon_pinion",
            },
            {
                "id": "gear_third_pinion",
                "axis_id": "axis_third",
                "teeth": 8,
                "module": 0.25,
                "role": "pinion",
            },
            {
                "id": "gear_third_wheel",
                "axis_id": "axis_third",
                "teeth": 60,
                "module": 0.25,
                "role": "wheel",
            },
            {
                "id": "gear_fourth_pinion",
                "axis_id": "axis_fourth",
                "teeth": 8,
                "module": 0.25,
                "role": "pinion",
            },
            {
                "id": "gear_fourth_wheel",
                "axis_id": "axis_fourth",
                "teeth": 40,
                "module": 0.25,
                "role": "wheel",
            },
            {
                "id": "gear_escape_pinion",
                "axis_id": "axis_escape",
                "teeth": 20,
                "module": 0.25,
                "role": "pinion",
            },
            {
                "id": "gear_escape_wheel",
                "axis_id": "axis_escape",
                "teeth": 30,
                "module": 0.25,
                "role": "escape_wheel",
            },
            {
                "id": "gear_hour_wheel",
                "axis_id": "axis_hour",
                "teeth": 120,
                "module": 0.25,
                "role": "hour_wheel",
            },
        ],
        "meshes": [
            {
                "id": "mesh_barrel_center",
                "branch_id": "branch_time_train",
                "driver_gear_id": "gear_barrel_wheel",
                "driven_gear_id": "gear_center_pinion",
                "engagement": "external",
            },
            {
                "id": "mesh_center_third",
                "branch_id": "branch_time_train",
                "driver_gear_id": "gear_center_wheel",
                "driven_gear_id": "gear_third_pinion",
                "engagement": "external",
            },
            {
                "id": "mesh_third_fourth",
                "branch_id": "branch_time_train",
                "driver_gear_id": "gear_third_wheel",
                "driven_gear_id": "gear_fourth_pinion",
                "engagement": "external",
            },
            {
                "id": "mesh_fourth_escape",
                "branch_id": "branch_time_train",
                "driver_gear_id": "gear_fourth_wheel",
                "driven_gear_id": "gear_escape_pinion",
                "engagement": "external",
            },
            {
                "id": "mesh_center_hour",
                "branch_id": "branch_motion_works",
                "driver_gear_id": "gear_center_cannon",
                "driven_gear_id": "gear_hour_wheel",
                "engagement": "external",
            },
        ],
        "escapement": {
            "id": "esc_main",
            "axis_id": "axis_escape",
            "wheel_gear_id": "gear_escape_wheel",
            "inertia": 26.0,
            "stiffness": 0.098,
            "wheel_step_angle": 6.0,
            "releases_per_period": 2,
            "release_phases": [90.0, 270.0],
        },
        "hands": [
            {
                "id": "hand_hour",
                "name": "时针",
                "axis_id": "axis_hour",
                "offset_angle": 0.0,
            },
            {
                "id": "hand_minute",
                "name": "分针",
                "axis_id": "axis_center",
                "offset_angle": 0.0,
            },
            {
                "id": "hand_second",
                "name": "秒针",
                "axis_id": "axis_fourth",
                "offset_angle": 0.0,
            },
        ],
        "timeline": {
            "initial_state": {
                "mainspring_turns": 0.0,
                "oscillating": False,
                "oscillator_phase": 0.0,
            },
            "segments": [
                {
                    "id": "S01",
                    "sequence": 1,
                    "label": "待机检查",
                    "duration": durations[0],
                },
                {
                    "id": "S02",
                    "sequence": 2,
                    "label": "首次上弦",
                    "duration": durations[1],
                },
                {
                    "id": "S03",
                    "sequence": 3,
                    "label": "开启摆轮",
                    "duration": durations[2],
                },
                {
                    "id": "S04",
                    "sequence": 4,
                    "label": "运行中补弦",
                    "duration": durations[3],
                },
                {
                    "id": "S05",
                    "sequence": 5,
                    "label": "拨针校准",
                    "duration": durations[4],
                },
                {
                    "id": "S06",
                    "sequence": 6,
                    "label": "停摆检查",
                    "duration": durations[5],
                },
                {
                    "id": "S07",
                    "sequence": 7,
                    "label": "恢复走时",
                    "duration": durations[6],
                },
            ],
        },
        "operations": [
            {
                "id": "OP001",
                "sequence": 1,
                "segment_id": "S02",
                "type": "wind",
                "amount_turns": wind_amount,
            },
            {
                "id": "OP002",
                "sequence": 1,
                "segment_id": "S03",
                "type": "start_oscillation",
            },
            {
                "id": "OP003",
                "sequence": 1,
                "segment_id": "S04",
                "type": "wind",
                "amount_turns": top_up,
            },
            {
                "id": "OP004",
                "sequence": 1,
                "segment_id": "S05",
                "type": "set_hands",
                "target_axis_id": "axis_center",
                "target_angle": hand_angle,
            },
            {
                "id": "OP005",
                "sequence": 1,
                "segment_id": "S06",
                "type": "stop_oscillation",
            },
            {
                "id": "OP006",
                "sequence": 1,
                "segment_id": "S07",
                "type": "start_oscillation",
            },
        ],
        "design_reference": {
            "mesh_ratios": {
                "mesh_barrel_center": 8.0,
                "mesh_center_third": 8.0,
                "mesh_third_fourth": 7.5,
                "mesh_fourth_escape": 2.0,
                "mesh_center_hour": 1.0 / 12.0,
            },
            "escapement": {
                "inertia": 25.0,
                "stiffness": 0.01 * math.pi * math.pi,
                "wheel_step_angle": 6.0,
                "releases_per_period": 2,
                "release_phases": [90.0, 270.0],
            },
            "timekeeping_axis_id": "axis_hour",
        },
    }

    revisions = {
        "schema_version": "1.0",
        "project_id": project["id"],
        "revisions": [
            {
                "id": "REV-001",
                "order": 1,
                "target_type": "gear",
                "target_id": "gear_hour_wheel",
                "field": "teeth",
                "old_value": 120,
                "new_value": 144,
                "unit": "teeth",
                "reason": "按原设计恢复时轮 144 齿，仅影响分轮分支与时针",
            },
            {
                "id": "REV-002",
                "order": 2,
                "target_type": "axis",
                "target_id": "axis_hour",
                "field": "position_y",
                "old_value": -16.5,
                "new_value": -19.5,
                "unit": "mm",
                "reason": "时轮恢复 144 齿后同步调整中心距，保持啮合几何一致",
            },
        ],
    }

    escapement_revisions = {
        "schema_version": "1.0",
        "project_id": project["id"],
        "revisions": [
            {
                "id": "REV-ESC-001",
                "order": 1,
                "target_type": "escapement",
                "target_id": "esc_main",
                "field": "stiffness",
                "old_value": 0.098,
                "new_value": 0.01 * math.pi * math.pi,
                "unit": "N_mm_per_rad",
                "reason": "按原设计校准游丝刚度",
            },
            {
                "id": "REV-ESC-002",
                "order": 2,
                "target_type": "escapement",
                "target_id": "esc_main",
                "field": "inertia",
                "old_value": 26.0,
                "new_value": 25.0,
                "unit": "g_cm2",
                "reason": "按原设计校准摆轮惯量",
            },
        ],
    }

    root = Path(__file__).resolve().parents[1]
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    _write(data_dir / "clock_project.json", project)
    _write(data_dir / "revisions.json", revisions)
    _write(data_dir / "revisions_escapement.json", escapement_revisions)


def _write(path: Path, value: object) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


if __name__ == "__main__":
    main()
