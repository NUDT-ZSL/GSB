"""Deterministic local data generator.

The generator emits only JSON files consumed by the standard-library pipeline.
It also embeds frame-level failure truth for acceptance recomputation.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

from .model import FRAME_TYPE_LABELS, WindowConfig
from .validation import load_events
from .windows import build_windows, overlap_frame_count, split_batch_across_windows

DEFAULT_SEED = 20261206


def make_batch(
    batch_id: str,
    frame_type: str,
    phase_id: str,
    start_time: int,
    total_frames: int,
    failed_frames: int,
    asset_id: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    return {
        "batch_id": batch_id,
        "asset_id": asset_id or f"ASSET-{batch_id.split('-')[-1]}",
        "frame_type": frame_type,
        "frame_type_label": FRAME_TYPE_LABELS.get(frame_type, frame_type),
        "phase_id": phase_id,
        "logical_start": start_time,
        "logical_end": start_time + total_frames,
        "total_frames": total_frames,
        "success_frames": total_frames - failed_frames,
        "failed_frames": failed_frames,
        "generator_note": note,
    }


MAIN_CONFIG: dict[str, Any] = {
    "seed": DEFAULT_SEED,
    "time_unit": "frame_tick",
    "window_size_frames": 96,
    "slide_frames": 96,
    "start_time": 0,
    "horizon_time": 1152,
    "quota_failed_frames": 220,
    "rollback_fail_rate": 0.15,
    "pause_fail_rate": 0.08,
    "budget_pause_remaining_ratio": 0.20,
    "sli_target": 0.92,
}

MAIN_PHASE_EVENTS: list[dict[str, Any]] = [
    {
        "event_id": "PH-001",
        "logical_time": 0,
        "action": "advance",
        "phase_id": "P0_SMOKE",
        "reason": "低难度干净拷贝首轮冒烟",
    },
    {
        "event_id": "PH-002",
        "logical_time": 192,
        "action": "advance",
        "phase_id": "P1_LIMITED",
        "reason": "老化素材有限批次扩量",
    },
    {
        "event_id": "PH-003",
        "logical_time": 384,
        "action": "advance",
        "phase_id": "P2_GRAY",
        "reason": "灰度投放重颗粒与闪烁素材",
    },
    {
        "event_id": "PH-004",
        "logical_time": 672,
        "action": "rollback",
        "phase_id": "P2_GRAY",
        "target_phase_id": "P1_LIMITED",
        "reason": "W6 强闪烁批次失败帧比突破回滚阈值",
    },
    {
        "event_id": "PH-005",
        "logical_time": 768,
        "action": "advance",
        "phase_id": "P2_REMEDIATED",
        "reason": "调整逐帧修复参数后重新灰度",
    },
    {
        "event_id": "PH-006",
        "logical_time": 864,
        "action": "advance",
        "phase_id": "P3_FULL",
        "reason": "修复后进入全量投放",
    },
    {
        "event_id": "PH-BAD-001",
        "logical_time": 900,
        "action": "hold",
        "phase_id": "P3_FULL",
        "reason": "人工构造的非法阶段动作",
    },
]

MAIN_BATCH_SPECS: list[tuple[str, str, str, int, int, int]] = [
    ("B-CLEAN-001", "clean_archive", "P0_SMOKE", 0, 96, 4),
    ("B-AGED-002", "aged_35mm", "P0_SMOKE", 96, 96, 10),
    ("B-CROSS-P0", "grain_heavy", "P0_SMOKE", 160, 64, 6),
    ("B-CLEAN-003", "clean_archive", "P1_LIMITED", 192, 96, 4),
    ("B-GRAIN-005", "grain_heavy", "P1_LIMITED", 288, 96, 12),
    ("B-AGED-006", "aged_35mm", "P1_LIMITED", 352, 64, 8),
    ("B-AGED-007", "aged_35mm", "P2_GRAY", 384, 96, 10),
    ("B-GRAIN-008", "grain_heavy", "P2_GRAY", 480, 96, 18),
    ("B-FLICKER-009", "flicker_severe", "P2_GRAY", 520, 120, 48),
    ("B-GRAIN-010", "grain_heavy", "P2_GRAY", 576, 96, 24),
    ("B-GRAIN-011", "grain_heavy", "P1_LIMITED", 672, 96, 6),
    ("B-AGED-012", "aged_35mm", "P2_REMEDIATED", 768, 96, 4),
    ("B-CLEAN-013", "clean_archive", "P2_REMEDIATED", 816, 48, 1),
    ("B-CLEAN-014", "clean_archive", "P3_FULL", 864, 96, 1),
    ("B-AGED-015", "aged_35mm", "P3_FULL", 900, 156, 8),
    ("B-GRAIN-016", "grain_heavy", "P3_FULL", 960, 96, 6),
    ("B-FLICKER-017", "flicker_severe", "P3_FULL", 1000, 56, 8),
]

MAIN_FUTURE_BATCHES: list[dict[str, Any]] = [
    {
        "batch_id": "F-CLEAN-001",
        "frame_type": "clean_archive",
        "frame_type_label": FRAME_TYPE_LABELS["clean_archive"],
        "remaining_unlaunched_frames": 480,
        "planned_start_time": 1152,
        "priority_note": "低失败率素材，按历史分布获得较少预算倾斜",
    },
    {
        "batch_id": "F-AGED-002",
        "frame_type": "aged_35mm",
        "frame_type_label": FRAME_TYPE_LABELS["aged_35mm"],
        "remaining_unlaunched_frames": 360,
        "planned_start_time": 1248,
        "priority_note": "老化素材，保留中等预算",
    },
    {
        "batch_id": "F-GRAIN-003",
        "frame_type": "grain_heavy",
        "frame_type_label": FRAME_TYPE_LABELS["grain_heavy"],
        "remaining_unlaunched_frames": 240,
        "planned_start_time": 1344,
        "priority_note": "重颗粒素材，提高预算权重",
    },
    {
        "batch_id": "F-FLICKER-004",
        "frame_type": "flicker_severe",
        "frame_type_label": FRAME_TYPE_LABELS["flicker_severe"],
        "remaining_unlaunched_frames": 180,
        "planned_start_time": 1440,
        "priority_note": "强闪烁素材，最高历史失败比与最高预算权重",
    },
    {
        "batch_id": "F-GRAIN-005",
        "frame_type": "grain_heavy",
        "frame_type_label": FRAME_TYPE_LABELS["grain_heavy"],
        "remaining_unlaunched_frames": 120,
        "planned_start_time": 1536,
        "priority_note": "重颗粒补投批次",
    },
    {
        "batch_id": "F-FLICKER-006",
        "frame_type": "flicker_severe",
        "frame_type_label": FRAME_TYPE_LABELS["flicker_severe"],
        "remaining_unlaunched_frames": 90,
        "planned_start_time": 1632,
        "priority_note": "强闪烁小批量验证",
    },
]

# Hand-computed acceptance truth for the fixed main scenario.
MAIN_TRUTH_WINDOWS: list[dict[str, Any]] = [
    {"window_id": "W00", "observed_frames": 96, "failed_frames": 4},
    {"window_id": "W01", "observed_frames": 128, "failed_frames": 13},
    {"window_id": "W02", "observed_frames": 128, "failed_frames": 7},
    {"window_id": "W03", "observed_frames": 128, "failed_frames": 16},
    {"window_id": "W04", "observed_frames": 128, "failed_frames": 14},
    {"window_id": "W05", "observed_frames": 152, "failed_frames": 40},
    {"window_id": "W06", "observed_frames": 160, "failed_frames": 50},
    {"window_id": "W07", "observed_frames": 96, "failed_frames": 6},
    {"window_id": "W08", "observed_frames": 144, "failed_frames": 5},
    {"window_id": "W09", "observed_frames": 252, "failed_frames": 9},
    {"window_id": "W10", "observed_frames": 248, "failed_frames": 19},
    {"window_id": "W11", "observed_frames": 0, "failed_frames": 0},
]


def _build_frame_truth(
    canonical_batches: list[dict[str, Any]], config: dict[str, Any], seed: int
) -> dict[str, Any]:
    window_config = WindowConfig.from_dict(config)
    windows = build_windows(window_config)
    rng = random.Random(seed)
    frame_truth: list[dict[str, Any]] = []
    window_truth = {
        window["window_id"]: {"window_id": window["window_id"], "observed_frames": 0, "failed_frames": 0}
        for window in windows
    }

    for batch in canonical_batches:
        offsets: list[int] = []
        for window in windows:
            window_truth[window["window_id"]]["observed_frames"] += overlap_frame_count(
                batch, window
            )
        for contribution in split_batch_across_windows(batch, windows):
            relative_start = int(contribution["segment_start"]) - int(batch["logical_start"])
            relative_end = int(contribution["segment_end"]) - int(batch["logical_start"])
            failed_count = int(contribution["attributed_failed_frames"])
            if failed_count:
                chosen = rng.sample(range(relative_start, relative_end), failed_count)
                offsets.extend(chosen)
        offsets = sorted(offsets)
        if len(offsets) != int(batch["failed_frames"]):
            raise RuntimeError("generator frame truth count mismatch")
        frame_truth.append({"batch_id": batch["batch_id"], "failure_offsets": offsets})
        for offset in offsets:
            absolute_time = int(batch["logical_start"]) + offset
            for window in windows:
                if int(window["start_time"]) <= absolute_time < int(window["end_time"]):
                    window_truth[window["window_id"]]["failed_frames"] += 1
                    break

    return {
        "seed": seed,
        "frame_failure_offsets": frame_truth,
        "window_truth": [window_truth[window["window_id"]] for window in windows],
    }


def build_main_dataset(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    batch_events: list[dict[str, Any]] = [
        make_batch(batch_id, frame_type, phase_id, start, total, failed)
        for batch_id, frame_type, phase_id, start, total, failed in MAIN_BATCH_SPECS
    ]

    batch_events.extend(
        [
            {
                "batch_id": "B-BAD-NEG",
                "asset_id": "ASSET-BAD-NEG",
                "frame_type": "grain_heavy",
                "phase_id": "P2_GRAY",
                "logical_start": 480,
                "logical_end": 576,
                "total_frames": -1,
                "success_frames": 0,
                "failed_frames": 0,
                "generator_note": "负总帧数非法样本",
            },
            {
                "batch_id": "B-BAD-SUM",
                "asset_id": "ASSET-BAD-SUM",
                "frame_type": "aged_35mm",
                "phase_id": "P1_LIMITED",
                "logical_start": 192,
                "logical_end": 292,
                "total_frames": 100,
                "success_frames": 60,
                "failed_frames": 30,
                "generator_note": "成功加失败不等于总帧数",
            },
            {
                "batch_id": "B-BAD-TYPE",
                "asset_id": "ASSET-BAD-TYPE",
                "frame_type": "clean_archive",
                "phase_id": "P3_FULL",
                "logical_start": 864,
                "logical_end": 960,
                "total_frames": "120",
                "success_frames": "110",
                "failed_frames": "10",
                "generator_note": "字符串帧数非法样本",
            },
            {
                "asset_id": "ASSET-MISSING-ID",
                "frame_type": "unknown",
                "phase_id": "P0_SMOKE",
                "logical_start": 0,
                "logical_end": 10,
                "total_frames": 10,
                "success_frames": 9,
                "failed_frames": 1,
                "generator_note": "缺少批次号样本",
            },
            make_batch(
                "B-DUP-018",
                "clean_archive",
                "P3_FULL",
                864,
                96,
                2,
                note="重复装载第一版：旧计数",
            ),
            make_batch(
                "B-DUP-018",
                "clean_archive",
                "P3_FULL",
                864,
                96,
                5,
                note="同一逻辑时刻重复装载修正版：幂等替换",
            ),
        ]
    )

    dataset: dict[str, Any] = {
        "dataset_id": "film-repair-main-fixed-seed",
        "seed": seed,
        "description": "固定种子主场景：多帧型、滚动窗口、阶段推进/回滚、重复装载与未来批次",
        "config": dict(MAIN_CONFIG, seed=seed),
        "batch_events": batch_events,
        "phase_events": [dict(event) for event in MAIN_PHASE_EVENTS],
        "future_batches": [dict(batch) for batch in MAIN_FUTURE_BATCHES],
    }
    loaded = load_events(dataset)
    dataset["ground_truth"] = {
        "main_window_expected": MAIN_TRUTH_WINDOWS,
        "frame_truth": _build_frame_truth(loaded.batches, dataset["config"], seed),
    }
    return dataset


def build_boundary_samples() -> list[dict[str, Any]]:
    exact_config = {
        "seed": 101,
        "time_unit": "frame_tick",
        "window_size_frames": 50,
        "slide_frames": 50,
        "start_time": 0,
        "horizon_time": 100,
        "quota_failed_frames": 5,
        "rollback_fail_rate": 0.10,
        "pause_fail_rate": 0.08,
        "budget_pause_remaining_ratio": 0.20,
        "sli_target": 0.95,
    }
    exact_dataset = {
        "dataset_id": "boundary-exact-budget",
        "seed": 101,
        "config": exact_config,
        "batch_events": [
            make_batch("B-EXACT-001", "clean_archive", "P_EXACT", 0, 100, 5)
        ],
        "phase_events": [
            {"event_id": "PH-EXACT-001", "logical_time": 0, "action": "advance",
             "phase_id": "P_EXACT", "reason": "预算恰好耗尽边界样本"}
        ],
        "future_batches": [],
    }

    spike_config = {
        "seed": 102,
        "time_unit": "frame_tick",
        "window_size_frames": 60,
        "slide_frames": 60,
        "start_time": 0,
        "horizon_time": 120,
        "quota_failed_frames": 100,
        "rollback_fail_rate": 0.15,
        "pause_fail_rate": 0.08,
        "budget_pause_remaining_ratio": 0.20,
        "sli_target": 0.95,
    }
    spike_dataset = {
        "dataset_id": "boundary-phase-spike",
        "seed": 102,
        "config": spike_config,
        "batch_events": [
            make_batch("B-SPIKE-LOW", "clean_archive", "P_BASE", 0, 60, 2),
            make_batch("B-SPIKE-HIGH", "flicker_severe", "P_SPIKE", 60, 30, 8),
        ],
        "phase_events": [
            {"event_id": "PH-SPIKE-ADV", "logical_time": 0, "action": "advance",
             "phase_id": "P_BASE", "reason": "低失败率基线阶段"},
            {"event_id": "PH-SPIKE-BOUNDARY", "logical_time": 60, "action": "advance",
             "phase_id": "P_SPIKE", "reason": "阶段边界与失败率骤升同时发生"},
            {"event_id": "PH-SPIKE-ROLLBACK", "logical_time": 120, "action": "rollback",
             "phase_id": "P_SPIKE", "target_phase_id": "P_BASE",
             "reason": "高闪烁批次触发回滚并停留在触发阶段"},
        ],
        "future_batches": [],
    }

    cross_config = {
        "seed": 103,
        "time_unit": "frame_tick",
        "window_size_frames": 60,
        "slide_frames": 60,
        "start_time": 0,
        "horizon_time": 180,
        "quota_failed_frames": 100,
        "rollback_fail_rate": 0.30,
        "pause_fail_rate": 0.25,
        "budget_pause_remaining_ratio": 0.20,
        "sli_target": 0.90,
    }
    cross_dataset = {
        "dataset_id": "boundary-cross-two-windows",
        "seed": 103,
        "config": cross_config,
        "batch_events": [
            make_batch("B-CROSS-001", "grain_heavy", "P_CROSS", 40, 120, 24)
        ],
        "phase_events": [
            {"event_id": "PH-CROSS-001", "logical_time": 0, "action": "advance",
             "phase_id": "P_CROSS", "reason": "单批次跨越两个窗口边界"}
        ],
        "future_batches": [],
    }

    return [
        {
            "sample_id": "S1_EXACT_BUDGET",
            "title": "预算恰好耗尽",
            "dataset": exact_dataset,
            "expected": {
                "final_remaining": 0,
                "final_verdict": "PAUSE_OBSERVE",
                "exhaustion_time": 100.0,
                "window_failed": [3, 2],
            },
        },
        {
            "sample_id": "S2_PHASE_SPIKE_ROLLBACK",
            "title": "阶段边界失败率骤升",
            "dataset": spike_dataset,
            "expected": {
                "trigger_phase_id": "P_SPIKE",
                "verdict": "ROLLBACK",
                "rollback_event_id": "PH-SPIKE-ROLLBACK",
                "trigger_window_id": "W01",
                "trigger_rate": 8 / 30,
                "remaining_at_rollback": 90,
            },
        },
        {
            "sample_id": "S3_CROSS_TWO_BOUNDARIES",
            "title": "批次跨越两个窗口边界",
            "dataset": cross_dataset,
            "expected": {
                "segment_frames": [20, 60, 40],
                "segment_failed": [4, 12, 8],
                "window_ids": ["W00", "W01", "W02"],
                "verdict": "ADVANCE",
                "adjacent_ok": True,
            },
        },
    ]


def write_generated_files(output_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    main_dataset = build_main_dataset(seed)
    boundary_samples = build_boundary_samples()

    files = {
        "main_dataset": output / "main_dataset.json",
        "boundary_samples": output / "boundary_samples.json",
        "config": output / "config.json",
        "batch_events": output / "batch_events.json",
        "phase_events": output / "phase_events.json",
        "future_batches": output / "future_batches.json",
        "ground_truth": output / "ground_truth.json",
    }
    files["main_dataset"].write_text(
        json.dumps(main_dataset, ensure_ascii=False, indent=2, sort_keys=False), encoding="utf-8"
    )
    files["boundary_samples"].write_text(
        json.dumps(boundary_samples, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    files["config"].write_text(
        json.dumps(main_dataset["config"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    files["batch_events"].write_text(
        json.dumps(main_dataset["batch_events"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    files["phase_events"].write_text(
        json.dumps(main_dataset["phase_events"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    files["future_batches"].write_text(
        json.dumps(main_dataset["future_batches"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    files["ground_truth"].write_text(
        json.dumps(main_dataset["ground_truth"], ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return files
