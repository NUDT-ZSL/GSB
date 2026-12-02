"""帧间差分能量、冻结区间聚合与成因判定。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import SequenceConfig
from .signature import signatures_for_frames

CAUSE_LABELS = {
    "transmission_freeze": "传输/编码链路冻结",
    "true_static": "真实静止镜头",
    "mixed_partial_freeze": "静止与链路冻结混合",
}


@dataclass(frozen=True)
class DetectionResult:
    frame_records: list[dict]
    intervals: list[dict]
    signatures: np.ndarray


def diff_energy(
    signatures: np.ndarray,
    frame_ids: list[int],
    timestamps_ms: list[int],
    frame_interval_ms: int,
) -> list[dict]:
    """逐帧计算与前一帧签名的逐元素绝对差之和（帧间差分能量）。

    首帧以及时间戳不连续处显式标记 comparable=False、energy=None，
    绝不用前一帧差分值顶替，避免制造虚假冻结证据。
    """
    records: list[dict] = []
    for index, frame_id in enumerate(frame_ids):
        record = {
            "frame_id": int(frame_id),
            "timestamp_ms": int(timestamps_ms[index]),
            "comparable": False,
            "energy": None,
            "previous_frame_id": None,
            "reason": "首帧无前序帧，不可比",
        }
        if index > 0:
            gap_ms = timestamps_ms[index] - timestamps_ms[index - 1]
            record["previous_frame_id"] = int(frame_ids[index - 1])
            if gap_ms != frame_interval_ms:
                record["reason"] = (
                    f"时间戳间断 {gap_ms}ms != 标称 {frame_interval_ms}ms，不可比"
                )
            else:
                energy = int(
                    np.abs(
                        signatures[index] - signatures[index - 1]
                    ).sum()
                )
                record.update(
                    comparable=True,
                    energy=energy,
                    reason="相邻帧签名逐元素绝对差之和",
                )
        records.append(record)
    return records


def aggregate_intervals(
    frame_records: list[dict], threshold: int
) -> list[dict]:
    """把连续低于阈值的可比边聚合为冻结区间。

    以“低能量边”为基本单位：连续边 [a..b] 对应帧区间 [a..b+1]。
    不可比边天然截断聚合，不设最小窗口，短至两帧的冻结也保留。
    """
    low_edges: list[int] = []
    for index in range(1, len(frame_records)):
        record = frame_records[index]
        if record["comparable"] and record["energy"] is not None:
            if record["energy"] < threshold:
                low_edges.append(index)

    intervals: list[dict] = []

    def flush(run_edges: list[int]) -> None:
        start = run_edges[0] - 1  # 第一条低能量边连接的左帧
        end = run_edges[-1]      # 最后一条低能量边连接的右帧
        intervals.append(
            {
                "start_frame": frame_records[start]["frame_id"],
                "end_frame": frame_records[end]["frame_id"],
                "duration_frames": end - start + 1,
                "start_timestamp_ms": frame_records[start]["timestamp_ms"],
                "end_timestamp_ms": frame_records[end]["timestamp_ms"],
                "edge_frame_ids": [
                    frame_records[edge]["frame_id"] for edge in run_edges
                ],
            }
        )

    run: list[int] = []
    for edge_index in low_edges:
        if run and edge_index != run[-1] + 1:
            flush(run)
            run = []
        run.append(edge_index)
    if run:
        flush(run)
    return intervals


def classify_interval(
    interval: dict, signatures: np.ndarray, frame_records: list[dict]
) -> dict:
    """依据签名完全相等比例与差分能量分布判定区间成因。"""
    start = interval["start_frame"]
    end = interval["end_frame"]
    exact_edges = 0
    total_edges = 0
    energies: list[int] = []
    for frame_id in range(start + 1, end + 1):
        record = frame_records[frame_id]
        if not record["comparable"]:
            continue
        total_edges += 1
        energy = int(record["energy"])
        energies.append(energy)
        if energy == 0:
            exact_edges += 1
        if not np.array_equal(signatures[frame_id], signatures[frame_id - 1]):
            # 能量为 0 与签名完全相等必须一致，这里仅做防御性校验。
            assert energy > 0
    if total_edges == 0:
        raise ValueError("区间内没有可比较的边，无法判定成因")

    exact_ratio = exact_edges / total_edges
    evidence = {
        "internal_edges": total_edges,
        "exact_equal_edges": exact_edges,
        "exact_equal_ratio": round(exact_ratio, 4),
        "energy_min": min(energies),
        "energy_max": max(energies),
        "energy_mean": round(float(np.mean(energies)), 2),
    }
    if exact_ratio == 1.0:
        cause = "transmission_freeze"
        basis = (
            f"全部 {total_edges} 条相邻边签名完全相等且差分能量均为 0，"
            "判定为链路重复同一帧"
        )
    elif exact_ratio == 0.0:
        cause = "true_static"
        basis = (
            f"{total_edges} 条相邻边均无完全相等签名，但能量分布为 "
            f"min={evidence['energy_min']}/max={evidence['energy_max']}/"
            f"mean={evidence['energy_mean']}，仅有量化级轻噪声波动，"
            "判定为真实静止镜头"
        )
    else:
        cause = "mixed_partial_freeze"
        basis = (
            f"{exact_edges}/{total_edges} 条边签名完全相等，其余边存在"
            "量化级波动，判定为静止与链路冻结混合段"
        )
    classified = dict(interval)
    classified.update(
        cause=cause,
        cause_label=CAUSE_LABELS[cause],
        classification_basis=basis,
        evidence=evidence,
    )
    return classified


def detect(
    cfg: SequenceConfig,
    frames: np.ndarray,
    signatures: np.ndarray | None = None,
    frame_ids: list[int] | None = None,
    timestamps_ms: list[int] | None = None,
) -> DetectionResult:
    """完整检测流水线：签名 -> 差分能量 -> 区间聚合 -> 成因判定。"""
    if signatures is None:
        signatures = signatures_for_frames(frames, cfg)
    if frame_ids is None:
        frame_ids = cfg.frame_ids()
    if timestamps_ms is None:
        timestamps_ms = cfg.timestamps_ms()
    records = diff_energy(
        signatures, frame_ids, timestamps_ms, cfg.frame_interval_ms
    )
    raw_intervals = aggregate_intervals(records, cfg.diff_threshold)
    intervals = [
        classify_interval(interval, signatures, records)
        for interval in raw_intervals
    ]
    return DetectionResult(
        frame_records=records, intervals=intervals, signatures=signatures
    )
