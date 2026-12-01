#!/usr/bin/env python3
"""Generate deterministic local SFT fixtures for the comparison experiment."""

from __future__ import annotations

import json
import random
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
TRAIN_DIR = ROOT / "data" / "samples" / "train"
VALIDATION_DIR = ROOT / "data" / "samples" / "validation"
SEED = 20261202

OPERATIONS = [
    (1, "确认设备电源处于关闭状态"),
    (2, "核对工单与设备编号"),
    (3, "佩戴防静电手环"),
    (4, "打开控制柜并执行验电"),
    (5, "安装定位夹具并锁紧"),
    (6, "连接测试线束"),
    (7, "设置额定电压与电流参数"),
    (8, "执行空载自检"),
    (9, "记录初始读数"),
    (10, "启动连续运行测试"),
    (11, "检查温升与异常声响"),
    (12, "断开测试线束并复位设备"),
]

OMISSION_PRONE = {2, 4, 7, 9, 11}


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _sample(
    sample_id: str,
    selected_ids: list[int],
) -> dict[str, object]:
    lookup = dict(OPERATIONS)
    steps = [
        {
            "step_id": step_id,
            "text": lookup[step_id],
            "omission_label": 1 if step_id in OMISSION_PRONE else 0,
        }
        for step_id in selected_ids
    ]
    return {
        "sample_id": sample_id,
        "length": len(steps),
        "steps": steps,
    }


def generate() -> None:
    rng = random.Random(SEED)
    for index in range(1, 10):
        selected = sorted(rng.sample(range(1, 13), k=rng.randint(5, 8)))
        _write_json(
            TRAIN_DIR / f"train-{index:03d}.json",
            _sample(f"train-{index:03d}", selected),
        )
    for index in range(1, 5):
        selected = sorted(rng.sample(range(1, 13), k=rng.randint(5, 8)))
        _write_json(
            VALIDATION_DIR / f"validation-{index:03d}.json",
            _sample(f"validation-{index:03d}", selected),
        )

    _write_json(
        TRAIN_DIR / "rejected-missing-label.json",
        {
            "sample_id": "train-rejected-missing-label",
            "length": 3,
            "steps": [
                {"step_id": 1, "text": "确认设备电源处于关闭状态", "omission_label": 0},
                {"step_id": 2, "text": "核对工单与设备编号", "omission_label": None},
                {"step_id": 3, "text": "佩戴防静电手环", "omission_label": 0},
            ],
        },
    )
    _write_json(
        TRAIN_DIR / "rejected-nonpositive-step.json",
        {
            "sample_id": "train-rejected-nonpositive-step",
            "length": 3,
            "steps": [
                {"step_id": 0, "text": "确认设备电源处于关闭状态", "omission_label": 0},
                {"step_id": 1, "text": "核对工单与设备编号", "omission_label": 1},
                {"step_id": 2, "text": "佩戴防静电手环", "omission_label": 0},
            ],
        },
    )
    _write_json(
        VALIDATION_DIR / "rejected-missing-label.json",
        {
            "sample_id": "validation-rejected-missing-label",
            "length": 2,
            "steps": [
                {"step_id": 1, "text": "确认设备电源处于关闭状态"},
                {"step_id": 2, "text": "核对工单与设备编号", "omission_label": 1},
            ],
        },
    )


if __name__ == "__main__":
    generate()
