"""带序列版本与帧覆盖范围的快照读写。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

SNAPSHOT_FORMAT_VERSION = 1


class SnapshotError(RuntimeError):
    """快照无法沿用时抛出（序列版本变化、覆盖范围不符、格式损坏等）。"""


def _records_to_jsonable(records: list[dict]) -> list[dict]:
    return [dict(record) for record in records]


def build_snapshot_payload(
    cfg,
    detection_result,
    frame_ids: list[int],
    timestamps_ms: list[int],
    extra: dict | None = None,
) -> dict:
    """构造可 JSON 序列化的快照字典。"""
    payload = {
        "snapshot_format_version": SNAPSHOT_FORMAT_VERSION,
        "sequence_name": cfg.sequence_name,
        "sequence_version": cfg.sequence_version,
        "frame_coverage": {
            "start_frame": int(frame_ids[0]),
            "end_frame": int(frame_ids[-1]),
            "frame_count": len(frame_ids),
        },
        "frame_ids": [int(frame_id) for frame_id in frame_ids],
        "timestamps_ms": [int(stamp) for stamp in timestamps_ms],
        "signature_shape": list(detection_result.signatures.shape),
        "signatures": detection_result.signatures.astype(np.int64).tolist(),
        "frame_records": _records_to_jsonable(detection_result.frame_records),
        "intervals": detection_result.intervals,
        "grid_rows": cfg.grid_rows,
        "grid_cols": cfg.grid_cols,
        "quant_step": cfg.quant_step,
        "diff_threshold": cfg.diff_threshold,
    }
    if extra:
        payload["extra"] = extra
    return payload


def write_snapshot(path: str | Path, payload: dict) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return path


def load_snapshot(
    path: str | Path,
    expected_sequence_version: str,
    expected_coverage_start: int,
    expected_coverage_end: int,
    expected_frame_count: int,
) -> dict:
    """加载快照；序列版本或帧覆盖范围不匹配时拒绝沿用并抛 SnapshotError。"""
    path = Path(path)
    if not path.exists():
        raise SnapshotError(f"快照文件不存在: {path}")
    try:
        with path.open("r", encoding="utf-8") as handle:
            payload = json.load(handle)
    except json.JSONDecodeError as exc:
        raise SnapshotError(f"快照格式损坏，无法解析: {exc}") from exc

    if payload.get("snapshot_format_version") != SNAPSHOT_FORMAT_VERSION:
        raise SnapshotError(
            "快照格式版本不匹配："
            f"文件={payload.get('snapshot_format_version')} "
            f"程序={SNAPSHOT_FORMAT_VERSION}"
        )
    if payload.get("sequence_version") != expected_sequence_version:
        raise SnapshotError(
            "序列版本变化，拒绝沿用过期快照："
            f"文件={payload.get('sequence_version')} "
            f"当前={expected_sequence_version}"
        )
    coverage = payload.get("frame_coverage", {})
    expected = {
        "start_frame": expected_coverage_start,
        "end_frame": expected_coverage_end,
        "frame_count": expected_frame_count,
    }
    if any(coverage.get(key) != value for key, value in expected.items()):
        raise SnapshotError(
            f"帧覆盖范围不一致，拒绝沿用过期快照：文件={coverage} 当前={expected}"
        )
    return payload
