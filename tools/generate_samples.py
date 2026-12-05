"""固定种子的确定性样例输入生成器。

该模块只依赖 NumPy 与标准库，刻意不导入 attribution 包，
保证生成过程与归因内核的任何中间结果完全解耦。
同一种子与参数在相同环境下产出逐字节一致的 JSONL 文件。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

SCENARIOS = (
    "baseline",
    "compute_tail",
    "comm_spike",
    "quota_boundary",
    "contradiction",
)

GROUPS = ("pg-a", "pg-b", "pg-c")
DEVICE_TYPES = ("A100-40GB", "A100-80GB", "H100-80GB", "L40S-48GB")
STEP_SECONDS = 2.0
STEP_COUNT = 8
DEVICE_COUNT_PER_GROUP = 4


def _canonical_lines(rows: list[dict]) -> str:
    return "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        + "\n"
        for row in rows
    )


def _scenario_seed(seed: int, scenario: str) -> int:
    return seed + SCENARIOS.index(scenario) * 1009


def _device_id(group_id: str, ordinal: int) -> str:
    return f"{group_id}-d{ordinal:02d}"


def build_device_specs() -> list[dict]:
    rows: list[dict] = []
    for group_index, group_id in enumerate(GROUPS):
        for ordinal in range(DEVICE_COUNT_PER_GROUP):
            device_type = DEVICE_TYPES[
                (group_index + ordinal) % len(DEVICE_TYPES)
            ]
            memory_gb = int(device_type.split("-")[1].replace("GB", ""))
            rows.append(
                {
                    "device_id": _device_id(group_id, ordinal),
                    "device_type": device_type,
                    "group_id": group_id,
                    "memory_gb": memory_gb,
                    "peak_tflops": round(
                        150.0 + group_index * 25.0 + ordinal * 7.5, 6
                    ),
                }
            )
    return rows


def build_quotas(scenario: str) -> list[dict]:
    batch_id = f"batch-{scenario}"
    if scenario == "quota_boundary":
        declared = {
            "pg-a": 4,
            "pg-b": 5,
            "pg-c": 3,
        }
        thresholds = {
            "pg-a": 4,
            "pg-b": 4,
            "pg-c": 4,
        }
    else:
        declared = {group_id: 4 for group_id in GROUPS}
        thresholds = {group_id: 5 for group_id in GROUPS}
    return [
        {
            "batch_id": batch_id,
            "device_quota": declared[group_id],
            "group_id": group_id,
            "quota_threshold": thresholds[group_id],
        }
        for group_id in GROUPS
    ]


def _emit_device_step(
    rows: list[dict],
    counters: dict[str, int],
    batch_id: str,
    group_id: str,
    device_id: str,
    step_id: str,
    step_origin: float,
    rng: np.random.Generator,
    compute_sec: float,
    comm_sec: float,
    launch_delay: float,
) -> None:
    compute_start = round(step_origin + launch_delay, 6)
    compute_end = round(compute_start + compute_sec, 6)
    comm_start = round(compute_end + 0.02, 6)
    comm_end = round(comm_start + comm_sec, 6)
    counters["event"] += 1
    rows.append(
        {
            "batch_id": batch_id,
            "device_id": device_id,
            "duration": round(compute_end - compute_start, 6),
            "end": compute_end,
            "event_id": f"EVT-{counters['event']:06d}",
            "event_type": "compute",
            "group_id": group_id,
            "start": compute_start,
            "step_id": step_id,
        }
    )
    counters["event"] += 1
    rows.append(
        {
            "batch_id": batch_id,
            "device_id": device_id,
            "duration": round(comm_end - comm_start, 6),
            "end": comm_end,
            "event_id": f"EVT-{counters['event']:06d}",
            "event_type": "communication",
            "group_id": group_id,
            "start": comm_start,
            "step_id": step_id,
        }
    )


def build_events(scenario: str, seed: int) -> list[dict]:
    rng = np.random.default_rng(_scenario_seed(seed, scenario))
    batch_id = f"batch-{scenario}"
    rows: list[dict] = []
    counters = {"event": 0}

    for step_index in range(STEP_COUNT):
        step_id = f"step-{step_index:02d}"
        step_origin = round(step_index * STEP_SECONDS, 6)
        for group_id in GROUPS:
            for ordinal in range(DEVICE_COUNT_PER_GROUP):
                device_id = _device_id(group_id, ordinal)
                if scenario == "contradiction" and (
                    (group_id == "pg-b" and ordinal == 0 and step_index in (2, 3))
                ):
                    continue
                compute_sec = round(
                    0.8 + float(rng.uniform(-0.03, 0.03)), 6
                )
                comm_sec = round(
                    0.4 + float(rng.uniform(-0.04, 0.04)), 6
                )
                launch_delay = round(float(rng.uniform(0.0, 0.05)), 6)

                if (
                    scenario == "compute_tail"
                    and group_id == "pg-a"
                    and ordinal == 1
                    and step_index in (2, 3, 4)
                ):
                    compute_sec = round(
                        1.45 + float(rng.uniform(0.0, 0.04)), 6
                    )
                elif (
                    scenario == "compute_tail"
                    and group_id == "pg-a"
                    and ordinal != 1
                    and step_index in (2, 3, 4)
                ):
                    compute_sec = round(
                        0.9 + float(rng.uniform(-0.02, 0.02)), 6
                    )

                if (
                    scenario == "comm_spike"
                    and group_id == "pg-a"
                    and ordinal == 2
                    and step_index in (3, 4)
                ):
                    comm_sec = round(
                        1.1 + float(rng.uniform(0.0, 0.05)), 6
                    )
                elif (
                    scenario == "comm_spike"
                    and group_id == "pg-a"
                    and ordinal != 2
                    and step_index in (3, 4)
                ):
                    comm_sec = round(
                        0.55 + float(rng.uniform(-0.02, 0.02)), 6
                    )

                _emit_device_step(
                    rows,
                    counters,
                    batch_id,
                    group_id,
                    device_id,
                    step_id,
                    step_origin,
                    rng,
                    compute_sec,
                    comm_sec,
                    launch_delay,
                )

    if scenario == "contradiction":
        _inject_contradictions(rows, counters, batch_id)

    rows.sort(
        key=lambda row: (
            row["group_id"],
            row["step_id"],
            row["device_id"],
            row["start"],
            row["event_id"],
        )
    )
    return rows


def _inject_contradictions(
    rows: list[dict],
    counters: dict,
    batch_id: str,
) -> None:
    """注入两类时序矛盾，事件编号继续递增以保持确定性。"""
    group_id = "pg-b"
    device_id = _device_id(group_id, 0)

    origin = round(2 * STEP_SECONDS, 6)
    compute_start = round(origin + 0.05, 6)
    compute_end = round(compute_start + 0.82, 6)
    overlap_start = round(compute_end - 0.2, 6)
    overlap_end = round(overlap_start + 0.5, 6)
    comm_start = round(overlap_end + 0.02, 6)
    comm_end = round(comm_start + 0.3, 6)
    counters["event"] += 1
    rows.append(
        {
            "batch_id": batch_id,
            "device_id": device_id,
            "duration": round(compute_end - compute_start, 6),
            "end": compute_end,
            "event_id": f"EVT-{counters['event']:06d}",
            "event_type": "compute",
            "group_id": group_id,
            "start": compute_start,
            "step_id": "step-02",
        }
    )
    counters["event"] += 1
    rows.append(
        {
            "batch_id": batch_id,
            "device_id": device_id,
            "duration": round(overlap_end - overlap_start, 6),
            "end": overlap_end,
            "event_id": f"EVT-{counters['event']:06d}",
            "event_type": "communication",
            "group_id": group_id,
            "start": overlap_start,
            "step_id": "step-02",
        }
    )
    counters["event"] += 1
    rows.append(
        {
            "batch_id": batch_id,
            "device_id": device_id,
            "duration": round(comm_end - comm_start, 6),
            "end": comm_end,
            "event_id": f"EVT-{counters['event']:06d}",
            "event_type": "communication",
            "group_id": group_id,
            "start": comm_start,
            "step_id": "step-02",
        }
    )

    origin = round(3 * STEP_SECONDS, 6)
    compute_start = round(origin + 0.6, 6)
    compute_end = round(compute_start + 0.8, 6)
    early_comm_start = round(origin + 0.1, 6)
    early_comm_end = round(early_comm_start + 0.35, 6)
    counters["event"] += 1
    rows.append(
        {
            "batch_id": batch_id,
            "device_id": device_id,
            "duration": round(early_comm_end - early_comm_start, 6),
            "end": early_comm_end,
            "event_id": f"EVT-{counters['event']:06d}",
            "event_type": "communication",
            "group_id": group_id,
            "start": early_comm_start,
            "step_id": "step-03",
        }
    )
    counters["event"] += 1
    rows.append(
        {
            "batch_id": batch_id,
            "device_id": device_id,
            "duration": round(compute_end - compute_start, 6),
            "end": compute_end,
            "event_id": f"EVT-{counters['event']:06d}",
            "event_type": "compute",
            "group_id": group_id,
            "start": compute_start,
            "step_id": "step-03",
        }
    )


def generate_scenario(
    scenario: str, output_dir: Path, seed: int
) -> dict[str, Path]:
    scenario_dir = output_dir / scenario
    scenario_dir.mkdir(parents=True, exist_ok=True)

    events_path = scenario_dir / "events.jsonl"
    quotas_path = scenario_dir / "quotas.jsonl"
    specs_path = scenario_dir / "device_specs.jsonl"

    events_path.write_text(
        _canonical_lines(build_events(scenario, seed)), encoding="utf-8"
    )
    quotas_path.write_text(
        _canonical_lines(build_quotas(scenario)), encoding="utf-8"
    )
    specs_path.write_text(
        _canonical_lines(build_device_specs()), encoding="utf-8"
    )
    return {
        "events": events_path,
        "quotas": quotas_path,
        "device_specs": specs_path,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="生成固定种子的本地训练事件与配额样例"
    )
    parser.add_argument(
        "--output-dir",
        default="samples",
        help="样例输出目录（默认 samples）",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=20261206,
        help="确定性随机种子（默认 20261206）",
    )
    parser.add_argument(
        "--scenario",
        choices=(*SCENARIOS, "all"),
        default="all",
        help="生成单个场景或全部场景",
    )
    args = parser.parse_args()

    output_dir = Path(args.output_dir)
    targets = SCENARIOS if args.scenario == "all" else (args.scenario,)
    for scenario in targets:
        paths = generate_scenario(scenario, output_dir, args.seed)
        print(
            f"[generated] {scenario}: "
            + ", ".join(f"{name}={path}" for name, path in paths.items())
        )


if __name__ == "__main__":
    main()
