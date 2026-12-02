"""视频段替换后的局部重算，并与全量重算逐帧逐区间对照。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import SequenceConfig
from .detector import detect
from .generator import generate_replacement_segment
from .signature import frame_signature

# 全量重算作为对照基准，不允许任何容差。
FULL_TOLERANCE = 0


@dataclass(frozen=True)
class RecomputeComparison:
    consistent: bool
    first_mismatch: dict | None
    signature_mismatch_frames: list[int]
    interval_mismatch_count: int
    recomputed_signature_frames: list[int]
    reused_signature_frames: list[int]
    partial_result: object


def _recompute_signatures(
    cfg: SequenceConfig,
    frames: np.ndarray,
    base_signatures: np.ndarray,
    start_frame: int,
    end_frame: int,
) -> tuple[np.ndarray, list[int], list[int]]:
    """只重算受影响帧的签名，其余帧沿用旧签名。"""
    merged = base_signatures.copy()
    recomputed: list[int] = []
    for frame_id in range(start_frame, end_frame + 1):
        merged[frame_id] = frame_signature(
            frames[frame_id],
            cfg.grid_rows,
            cfg.grid_cols,
            cfg.quant_step,
        )
        recomputed.append(frame_id)
    reused = [
        frame_id
        for frame_id in range(cfg.frame_count)
        if frame_id not in set(recomputed)
    ]
    return merged, recomputed, reused


def partial_recompute(
    cfg: SequenceConfig,
    original_frames: np.ndarray,
    base_signatures: np.ndarray,
    start_frame: int,
    end_frame: int,
    replacement_seed: int,
):
    """模拟重新解码：替换指定帧区间，仅局部重算签名与冻结判定。"""
    frames = original_frames.copy()
    segment = generate_replacement_segment(
        cfg, start_frame, end_frame, replacement_seed
    )
    frames[start_frame : end_frame + 1] = segment
    merged_signatures, recomputed, reused = _recompute_signatures(
        cfg, frames, base_signatures, start_frame, end_frame
    )
    result = detect(cfg, frames, signatures=merged_signatures)
    return {
        "frames": frames,
        "signatures": merged_signatures,
        "result": result,
        "recomputed_signature_frames": recomputed,
        "reused_signature_frames": reused,
        "replaced_range": [start_frame, end_frame],
    }


def full_recompute(cfg: SequenceConfig, frames: np.ndarray):
    """对替换后的整段视频无条件全量重算，作为对照基准。"""
    result = detect(cfg, frames)
    return {"signatures": result.signatures, "result": result}


def compare_recompute(partial: dict, full: dict) -> RecomputeComparison:
    """逐帧签名、逐帧差分字段、逐区间对照局部重算与全量重算。"""
    partial_sig = partial["signatures"]
    full_sig = full["signatures"]
    signature_mismatches: list[int] = []
    first_mismatch: dict | None = None

    for frame_id in range(partial_sig.shape[0]):
        if not np.array_equal(partial_sig[frame_id], full_sig[frame_id]):
            signature_mismatches.append(frame_id)
            if first_mismatch is None:
                first_mismatch = {
                    "frame_id": frame_id,
                    "field": "signature",
                    "detail": "局部重算与全量重算的整数签名逐元素不一致",
                }

    partial_records = partial["result"].frame_records
    full_records = full["result"].frame_records
    for record_partial, record_full in zip(partial_records, full_records):
        for field in (
            "frame_id",
            "timestamp_ms",
            "comparable",
            "energy",
            "previous_frame_id",
            "reason",
        ):
            if record_partial[field] != record_full[field]:
                if first_mismatch is None:
                    first_mismatch = {
                        "frame_id": record_full["frame_id"],
                        "field": f"frame_record.{field}",
                        "detail": (
                            f"局部={record_partial[field]!r} "
                            f"全量={record_full[field]!r}"
                        ),
                    }

    partial_intervals = partial["result"].intervals
    full_intervals = full["result"].intervals
    interval_mismatch_count = 0
    if len(partial_intervals) != len(full_intervals):
        interval_mismatch_count += abs(
            len(partial_intervals) - len(full_intervals)
        )
        if first_mismatch is None:
            first_mismatch = {
                "frame_id": None,
                "field": "intervals.length",
                "detail": (
                    f"局部区间数={len(partial_intervals)} "
                    f"全量区间数={len(full_intervals)}"
                ),
            }
    interval_fields = (
        "start_frame",
        "end_frame",
        "duration_frames",
        "start_timestamp_ms",
        "end_timestamp_ms",
        "cause",
    )
    for index, (item_partial, item_full) in enumerate(
        zip(partial_intervals, full_intervals)
    ):
        for field in interval_fields:
            if item_partial[field] != item_full[field]:
                interval_mismatch_count += 1
                if first_mismatch is None:
                    first_mismatch = {
                        "frame_id": item_full["start_frame"],
                        "field": f"intervals[{index}].{field}",
                        "detail": (
                            f"局部={item_partial[field]!r} "
                            f"全量={item_full[field]!r}"
                        ),
                    }

    return RecomputeComparison(
        consistent=first_mismatch is None,
        first_mismatch=first_mismatch,
        signature_mismatch_frames=signature_mismatches,
        interval_mismatch_count=interval_mismatch_count,
        recomputed_signature_frames=partial["recomputed_signature_frames"],
        reused_signature_frames=partial["reused_signature_frames"],
        partial_result=partial["result"],
    )
