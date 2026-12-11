"""自包含确定性数据生成器。

工作区初始没有随附序列文件与参照结果，因此本模块按题面定义生成三档数据：
``edge``（边界对抗小集）、``base``（当日批次规模）、``triple``（约三倍规模）。
所有随机源使用固定种子；生成后立即用 NumPy 逐条独立前向写出参照目录。

数据刻意包含题面点名的全部形态：零观测空序列、全部观测无效的零有效序列、
单观测序列、超过预算的超长序列、重复上报的 sequence_id、跨多个观测框
（rhizobox）与带无效标记位置的序列。
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any

import numpy as np

from .bundle import CLASS_CODES, CLASS_ZH, ModelBundle, bundle_sha256, save_bundle
from .reference import build_reference
from .schema import FEATURE_NAMES

GENERATOR_SEED = 20261211
MODEL_HIDDEN = 32
CLS_SCALE = 0.55

BOXES: tuple[str, ...] = tuple(f"RHIZO-B{index:02d}" for index in range(1, 7))

# 六个原始物理量的固定标准化常数（与生成分布一致，模型束内保存）。
RAW_MEAN = np.array([110.0, 2.6, 45.0, 0.12, 70.0, 3.0], dtype=np.float64)
RAW_STD = np.array([70.0, 2.0, 25.0, 0.08, 55.0, 1.6], dtype=np.float64)

# 四类株型在标准化特征空间中的类心（顺序对应 CLASS_CODES）。
CLASS_CENTROIDS = np.array(
    [
        [1.15, 1.05, 1.35, -0.95, 1.55, 1.10],   # 深直根型：长、快、陡、深、低曲率
        [0.10, 0.35, 0.10, 1.35, -0.15, 0.45],   # 分枝细根型：高曲率
        [-0.85, -0.45, -1.30, 0.15, -1.25, -0.55],  # 浅铺根型：短、慢、近水平、浅
        [0.55, 0.15, -0.05, 1.55, -0.55, 0.10],  # 密网根型：高曲率密网
    ],
    dtype=np.float64,
)

INVALID_REASONS = (
    "imaging_blur",
    "root_segmentation_failed",
    "motion_blur",
    "calibration_missing",
    "low_confidence_segmentation",
)


def build_model_bundle(seed: int = GENERATOR_SEED) -> ModelBundle:
    """构造与类心对齐的确定性判别权重（最近类心分类器 + 随机位置打分）。"""
    rng = np.random.default_rng(seed + 101)
    feature_count = len(FEATURE_NAMES)
    enc_weight = rng.normal(0.0, np.sqrt(2.0 / feature_count), size=(MODEL_HIDDEN, feature_count))
    enc_bias = np.zeros(MODEL_HIDDEN, dtype=np.float64)

    def encode_centroid(centroid: np.ndarray) -> np.ndarray:
        return np.maximum(centroid @ enc_weight.T + enc_bias, 0.0)

    hidden_centroids = np.stack([encode_centroid(mu) for mu in CLASS_CENTROIDS])
    cls_weight = 2.0 * CLS_SCALE * hidden_centroids
    cls_bias = -CLS_SCALE * np.sum(hidden_centroids * hidden_centroids, axis=1)
    score_weight = rng.normal(0.0, 0.6, size=MODEL_HIDDEN)
    empty_logits = np.array([0.90, 0.35, 0.15, 0.05], dtype=np.float64)

    return ModelBundle(
        mean=RAW_MEAN.copy(),
        std=RAW_STD.copy(),
        enc_weight=enc_weight,
        enc_bias=enc_bias,
        score_weight=score_weight,
        score_bias=0.0,
        cls_weight=cls_weight,
        cls_bias=cls_bias,
        empty_logits=empty_logits,
        hidden=MODEL_HIDDEN,
    )


def make_valid_feature_rows(
    rng: np.random.Generator, cls: int, length: int
) -> list[list[float]]:
    """生成一条序列 ``length`` 个有效位置的六个原始特征。"""
    if length <= 0:
        return []
    time_index = np.arange(length, dtype=np.float64)
    progress = time_index / max(length - 1, 1) - 0.5
    phase = float(rng.uniform(0.0, 2.0 * np.pi))
    normalized = np.tile(CLASS_CENTROIDS[cls], (length, 1))
    normalized[:, 0] += 0.9 * progress + 0.15 * np.sin(time_index / 2.0 + phase)
    normalized[:, 1] += 0.35 * np.sin(time_index / 2.5 + phase) + 0.10 * progress
    normalized[:, 2] += 0.18 * np.sin(time_index / 3.0 + phase)
    normalized[:, 3] += 0.12 * np.sin(time_index / 2.0 + phase) + 0.05 * progress
    normalized[:, 4] += 0.8 * progress + 0.10 * np.sin(time_index / 4.0 + phase)
    normalized[:, 5] += 0.25 * np.sin(time_index / 3.0 + phase)
    normalized += rng.normal(0.0, 0.20, size=(length, len(FEATURE_NAMES)))
    raw = normalized * RAW_STD + RAW_MEAN
    raw[:, 0] = np.maximum(raw[:, 0], 1.0)
    raw[:, 1] = np.maximum(raw[:, 1], 0.05)
    raw[:, 2] = np.clip(raw[:, 2], 0.0, 180.0)
    raw[:, 3] = np.clip(raw[:, 3], 0.0, 3.0)
    raw[:, 4] = np.maximum(raw[:, 4], 0.5)
    raw[:, 5] = np.maximum(raw[:, 5], 0.0)
    # 累计根长与增量保持物理自洽：length_mm 由 delta_mm 累加得到。
    initial_length = float(rng.uniform(3.0, 18.0))
    raw[:, 0] = initial_length + np.cumsum(raw[:, 1])
    return [[round(float(value), 3) for value in row] for row in raw]


def _timestamp(py_rng: random.Random, *, late_minutes: int = 0) -> tuple[str, str]:
    hour = py_rng.randint(7, 20)
    minute = py_rng.randint(0, 59)
    second = py_rng.randint(0, 59)
    collected = f"2026-12-10T{hour:02d}:{minute:02d}:{second:02d}+08:00"
    total_minutes = hour * 60 + minute + late_minutes
    receive_hour = (total_minutes // 60) % 24
    receive_minute = total_minutes % 60
    received = (
        f"2026-12-10T{receive_hour:02d}:{receive_minute:02d}:{second:02d}+08:00"
    )
    return collected, received


def build_record(
    rng: np.random.Generator,
    py_rng: random.Random,
    *,
    sequence_id: str,
    box_id: str,
    plant_id: str,
    cls: int,
    valid_length: int,
    invalid_count: int = 0,
    empty: bool = False,
    all_invalid: int = 0,
    occurrence: int = 0,
) -> dict[str, Any]:
    collected_at, received_at = _timestamp(py_rng, late_minutes=occurrence * 9)
    observations: list[dict[str, Any]] = []
    if empty:
        observations = []
    elif all_invalid > 0:
        observations = [
            {
                "valid": False,
                "reason": f"quality_flag:{py_rng.choice(INVALID_REASONS)}",
            }
            for _ in range(all_invalid)
        ]
    else:
        feature_rows = make_valid_feature_rows(rng, cls, valid_length)
        total_slots = valid_length + invalid_count
        invalid_slots: set[int] = set()
        if invalid_count > 0 and total_slots > 0:
            invalid_slots = set(
                rng.choice(total_slots, size=min(invalid_count, total_slots), replace=False).tolist()
            )
        valid_index = 0
        for slot in range(total_slots):
            if slot in invalid_slots:
                observations.append(
                    {
                        "valid": False,
                        "reason": f"quality_flag:{py_rng.choice(INVALID_REASONS)}",
                    }
                )
            else:
                row = feature_rows[valid_index]
                observations.append(
                    {name: row[index] for index, name in enumerate(FEATURE_NAMES)}
                )
                valid_index += 1
    report_id = f"RPT-{sequence_id}-OCC{occurrence:02d}"
    if occurrence > 0:
        source = "retransmission_gateway"
    else:
        source = "rhizobox_station_upload"
    return {
        "sequence_id": sequence_id,
        "box_id": box_id,
        "plant_id": plant_id,
        "generative_class": CLASS_CODES[cls],
        "generative_class_zh": CLASS_ZH[cls],
        "collected_at": collected_at,
        "received_at": received_at,
        "source": source,
        "report_id": report_id,
        "observations": observations,
    }


def _append_duplicate(records: list[dict[str, Any]], index: int, py_rng: random.Random) -> None:
    import copy

    original = records[index]
    duplicate = copy.deepcopy(original)
    occurrence = sum(
        1 for row in records if row["sequence_id"] == original["sequence_id"]
    )
    duplicate["report_id"] = f"RPT-{original['sequence_id']}-DUP{occurrence:02d}"
    duplicate["source"] = "retransmission_gateway"
    collected, received = _timestamp(py_rng, late_minutes=12 + occurrence * 7)
    duplicate["received_at"] = received
    records.append(duplicate)


def build_dataset_records(scale: str, seed: int = GENERATOR_SEED) -> list[dict[str, Any]]:
    """返回某规模的全部原始上报记录（含重复上报行）。"""
    scale_index = {"edge": 0, "base": 1, "triple": 2}[scale]
    rng = np.random.default_rng(seed + 1000 + scale_index * 1009)
    py_rng = random.Random(seed + 2000 + scale_index * 104729)
    records: list[dict[str, Any]] = []

    if scale == "edge":
        fixtures: list[dict[str, Any]] = [
            dict(sid="EDGE-Z01", box=BOXES[1], cls=0, kind="empty"),
            dict(sid="EDGE-Z02", box=BOXES[4], cls=3, kind="empty"),
            dict(sid="EDGE-I01", box=BOXES[0], cls=0, kind="all_invalid", count=5),
            dict(sid="EDGE-I02", box=BOXES[2], cls=1, kind="all_invalid", count=8),
            dict(sid="EDGE-S01", box=BOXES[3], cls=2, kind="single"),
            dict(sid="EDGE-S02", box=BOXES[5], cls=3, kind="single"),
            dict(sid="EDGE-L01", box=BOXES[0], cls=0, kind="long", length=300),
            dict(sid="EDGE-L02", box=BOXES[1], cls=1, kind="long", length=420),
        ]
        for fixture in fixtures:
            kind = fixture["kind"]
            records.append(
                build_record(
                    rng, py_rng,
                    sequence_id=fixture["sid"],
                    box_id=fixture["box"],
                    plant_id=f"P-EDGE-{fixture['sid'].split('-')[1]}",
                    cls=fixture["cls"],
                    valid_length=fixture.get("length", 1),
                    empty=kind == "empty",
                    all_invalid=fixture.get("count", 0) if kind == "all_invalid" else 0,
                )
            )
        for index in range(12):
            length = int(rng.integers(6, 71))
            records.append(
                build_record(
                    rng, py_rng,
                    sequence_id=f"EDGE-N{index + 1:03d}",
                    box_id=BOXES[int(rng.integers(0, len(BOXES)))],
                    plant_id=f"P-E{index + 1:04d}",
                    cls=int(rng.integers(0, 4)),
                    valid_length=length,
                    invalid_count=int(rng.integers(0, 3)) if rng.random() < 0.4 else 0,
                )
            )
        duplicate_targets = ["EDGE-Z01", "EDGE-S01", "EDGE-L01", "EDGE-N003"]
        for sid in duplicate_targets:
            index = next(i for i, row in enumerate(records) if row["sequence_id"] == sid)
            _append_duplicate(records, index, py_rng)
        return records

    n_unique = 240 if scale == "base" else 720
    duplicate_count = 18 if scale == "base" else 54
    first_empty_index: int | None = None
    first_long_index: int | None = None
    for index in range(n_unique):
        draw = float(rng.random())
        cls = int(rng.choice(4, p=[0.28, 0.27, 0.22, 0.23]))
        box = BOXES[int(rng.integers(0, len(BOXES)))]
        sid = f"ROOT-{scale.upper()}-{index + 1:04d}"
        if draw < 0.030:
            record = build_record(
                rng, py_rng, sequence_id=sid, box_id=box, plant_id=f"P-{1000 + index}",
                cls=cls, valid_length=0, empty=True,
            )
            if first_empty_index is None:
                first_empty_index = len(records)
        elif draw < 0.075:
            record = build_record(
                rng, py_rng, sequence_id=sid, box_id=box, plant_id=f"P-{1000 + index}",
                cls=cls, valid_length=0, all_invalid=int(rng.integers(3, 12)),
            )
        elif draw < 0.135:
            record = build_record(
                rng, py_rng, sequence_id=sid, box_id=box, plant_id=f"P-{1000 + index}",
                cls=cls, valid_length=1,
            )
        elif draw < 0.245:
            length = int(rng.integers(200, 381))
            record = build_record(
                rng, py_rng, sequence_id=sid, box_id=box, plant_id=f"P-{1000 + index}",
                cls=cls, valid_length=length,
            )
            if first_long_index is None:
                first_long_index = len(records)
        else:
            length = int(rng.integers(8, 161))
            invalid_count = int(rng.integers(0, 3)) if rng.random() < 0.30 else 0
            record = build_record(
                rng, py_rng, sequence_id=sid, box_id=box, plant_id=f"P-{1000 + index}",
                cls=cls, valid_length=length, invalid_count=invalid_count,
            )
        records.append(record)

    duplicate_indices = [
        int(value) for value in rng.choice(n_unique, size=duplicate_count - 2, replace=False)
    ]
    for raw_index in duplicate_indices:
        _append_duplicate(records, raw_index, py_rng)
    if first_empty_index is not None:
        _append_duplicate(records, first_empty_index, py_rng)
    if first_long_index is not None:
        _append_duplicate(records, first_long_index, py_rng)
    return records


def write_sequences_jsonl(records: list[dict[str, Any]], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def generate_scale(data_root: str | Path, scale: str, seed: int = GENERATOR_SEED) -> dict[str, Any]:
    data_root = Path(data_root)
    scale_dir = data_root / scale
    scale_dir.mkdir(parents=True, exist_ok=True)
    records = build_dataset_records(scale, seed=seed)
    sequences_path = write_sequences_jsonl(records, scale_dir / "sequences.jsonl")
    unique_ids = {row["sequence_id"] for row in records}
    meta = {
        "format": "rootbatch-sequences/1",
        "scale": scale,
        "generator_seed": seed,
        "raw_report_rows": len(records),
        "unique_sequence_ids": len(unique_ids),
        "duplicate_report_rows": len(records) - len(unique_ids),
        "observation_boxes": list(BOXES),
        "feature_names": list(FEATURE_NAMES),
        "class_codes": list(CLASS_CODES),
        "class_names_zh": list(CLASS_ZH),
    }
    (scale_dir / "dataset_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    bundle_path = data_root / "model_bundle.pt"
    reference_meta = build_reference(
        sequences_path, bundle_path, scale_dir / "reference"
    )
    return {"scale": scale, "meta": meta, "reference": reference_meta}


def generate_all(data_root: str | Path = "data", seed: int = GENERATOR_SEED) -> dict[str, Any]:
    data_root = Path(data_root)
    data_root.mkdir(parents=True, exist_ok=True)
    from .train_model import train_bundle

    bundle, train_info = train_bundle(seed=seed + 77)
    bundle_path = save_bundle(bundle, data_root / "model_bundle.pt")
    model_card = {
        "format": "rootbatch-model-card/1",
        "seed": seed,
        "hidden": MODEL_HIDDEN,
        "feature_names": list(FEATURE_NAMES),
        "normalization_mean": [float(value) for value in bundle.mean],
        "normalization_std": [float(value) for value in bundle.std],
        "class_codes": list(CLASS_CODES),
        "class_names_zh": list(CLASS_ZH),
        "class_centroids_normalized": CLASS_CENTROIDS.tolist(),
        "training": train_info,
        "bundle_sha256": bundle_sha256(bundle_path),
    }
    (data_root / "model_card.json").write_text(
        json.dumps(model_card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    scales = {scale: generate_scale(data_root, scale, seed=seed) for scale in ("edge", "base", "triple")}
    return {"data_root": str(data_root), "bundle": str(bundle_path), "scales": scales}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="生成 RootBatch 确定性数据集与参照")
    parser.add_argument("--out", default="data", help="数据根目录（默认 data）")
    parser.add_argument("--seed", type=int, default=GENERATOR_SEED)
    args = parser.parse_args(argv)
    summary = generate_all(args.out, seed=args.seed)
    for scale, info in summary["scales"].items():
        meta = info["meta"]
        print(
            f"[{scale}] raw={meta['raw_report_rows']} unique={meta['unique_sequence_ids']} "
            f"dups={meta['duplicate_report_rows']} reference_positions="
            f"{info['reference']['position_weight_row_count']}"
        )
    print(f"bundle: {summary['bundle']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
