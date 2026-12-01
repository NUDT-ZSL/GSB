"""产物落盘、JSON/CSV 报告与控制台摘要。"""

from __future__ import annotations

import csv
import json
import os
from typing import Any, Iterable

import numpy as np


def to_native(value: Any) -> Any:
    """把 NumPy 标量/数组递归转换为 JSON 可序列化的原生类型。"""

    if isinstance(value, dict):
        return {str(key): to_native(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_native(item) for item in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        return float(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value


def write_json(path: str | os.PathLike[str], payload: dict[str, Any]) -> str:
    directory = os.path.dirname(os.fspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(to_native(payload), handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    return os.fspath(path)


def write_csv(
    path: str | os.PathLike[str],
    rows: Iterable[dict[str, Any]],
    fieldnames: list[str],
) -> str:
    directory = os.path.dirname(os.fspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in fieldnames})
    return os.fspath(path)


def write_compressed_npz(out_dir: str, compression: Any) -> str:
    path = os.path.join(out_dir, "compressed_assoc.npz")
    np.savez(
        path,
        row=compression.comp_row,
        fid=compression.comp_fid,
        oid=compression.comp_oid,
        frame=compression.comp_frame,
        conf=compression.comp_conf,
        time=compression.comp_time,
        source_pos=compression.comp_src_pos,
    )
    return path


def write_ledger_npz(out_dir: str, row_table: list[dict[str, Any]], offsets: np.ndarray) -> str:
    path = os.path.join(out_dir, "offset_ledger.npz")
    np.savez(
        path,
        offsets=np.asarray(offsets, dtype=np.int64),
        row=np.asarray([item["row"] for item in row_table], dtype=np.int64),
        feature_id=np.asarray([item["feature_id"] for item in row_table], dtype=np.int64),
        feature_code=np.asarray([item["feature_code"] for item in row_table]),
        keep_k=np.asarray([item["keep_k"] for item in row_table], dtype=np.int64),
        cand_count=np.asarray([item["cand_count"] for item in row_table], dtype=np.int64),
        kept_count=np.asarray([item["kept_count"] for item in row_table], dtype=np.int64),
        dropped_count=np.asarray([item["dropped_count"] for item in row_table], dtype=np.int64),
    )
    return path


def write_row_ledger_csv(out_dir: str, row_table: list[dict[str, Any]]) -> str:
    return write_csv(
        os.path.join(out_dir, "row_ledger.csv"),
        row_table,
        [
            "row", "feature_id", "feature_code", "keep_k",
            "cand_count", "kept_count", "dropped_count",
            "offset_start", "offset_end", "truncated", "tie_group_count",
        ],
    )


def write_selection_csv(out_dir: str, selection: list[dict[str, Any]]) -> str:
    return write_csv(
        os.path.join(out_dir, "selection_records.csv"),
        selection,
        [
            "src_pos", "row", "feature_id", "observation_id", "frame_id",
            "confidence", "obs_time", "rank_in_row", "keep_cap",
            "selected", "selection", "tie_basis",
        ],
    )


def write_kept_csv(out_dir: str, compression: Any) -> str:
    rows = []
    for slot in range(int(compression.offsets[-1])):
        rows.append(
            {
                "compressed_slot": slot,
                "row": int(compression.comp_row[slot]),
                "feature_id": int(compression.comp_fid[slot]),
                "observation_id": int(compression.comp_oid[slot]),
                "frame_id": int(compression.comp_frame[slot]),
                "confidence": float(compression.comp_conf[slot]),
                "obs_time": float(compression.comp_time[slot]),
                "source_pos": int(compression.comp_src_pos[slot]),
            }
        )
    return write_csv(
        os.path.join(out_dir, "kept_associations.csv"),
        rows,
        [
            "compressed_slot", "row", "feature_id", "observation_id", "frame_id",
            "confidence", "obs_time", "source_pos",
        ],
    )


def write_dropped_csv(out_dir: str, selection: list[dict[str, Any]]) -> str:
    dropped = [record for record in selection if not record["selected"]]
    return write_csv(
        os.path.join(out_dir, "dropped_candidates.csv"),
        dropped,
        [
            "src_pos", "row", "feature_id", "observation_id", "frame_id",
            "confidence", "obs_time", "rank_in_row", "keep_cap",
            "selection", "tie_basis",
        ],
    )


def write_tie_decisions_json(out_dir: str, tie_decisions: list[dict[str, Any]]) -> str:
    return write_json(os.path.join(out_dir, "tie_decisions.json"), {"tie_decisions": tie_decisions})


def write_all_artifacts(
    out_dir: str,
    *,
    compression: Any,
    row_table: list[dict[str, Any]],
    selection: list[dict[str, Any]],
    tie_decisions: list[dict[str, Any]],
) -> dict[str, str]:
    os.makedirs(out_dir, exist_ok=True)
    return {
        "compressed_npz": write_compressed_npz(out_dir, compression),
        "ledger_npz": write_ledger_npz(out_dir, row_table, compression.offsets),
        "row_ledger_csv": write_row_ledger_csv(out_dir, row_table),
        "selection_csv": write_selection_csv(out_dir, selection),
        "kept_csv": write_kept_csv(out_dir, compression),
        "dropped_csv": write_dropped_csv(out_dir, selection),
        "tie_decisions_json": write_tie_decisions_json(out_dir, tie_decisions),
    }


def format_summary(report: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append("确定性候选关联构建与压缩算子 — 运行摘要")
    lines.append("=" * 78)
    generator = report.get("generator", {})
    fingerprint = report.get("generator_fingerprint", {}).get("fingerprint", "")
    verify = report.get("fingerprint_verify", {})
    lines.append(
        f"种子={generator.get('seed')}  指纹={fingerprint[:20]}…  "
        f"指纹复算={'通过' if verify.get('ok') else '失败'}"
    )
    input_stats = report.get("input", {})
    lines.append(
        f"地物行={input_stats.get('n_features')}  帧={input_stats.get('n_frames')}  "
        f"观测={input_stats.get('n_observations')}  原始候选={input_stats.get('n_candidates')}"
    )
    totals = report.get("totals", {})
    lines.append(
        f"保留={totals.get('total_kept')}  丢弃={totals.get('total_dropped')}  "
        f"截断行={totals.get('truncated_rows')}  空行={totals.get('empty_rows')}  "
        f"全丢弃行={totals.get('fully_dropped_rows')}"
    )
    dist = report.get("row_length_distribution", {})
    quantiles = dist.get("quantiles", {})
    lines.append(
        f"行长度 min={dist.get('min')}  p50={quantiles.get('p50_median')}  "
        f"p90={quantiles.get('p90')}  max={dist.get('max')}"
    )
    continuity = report.get("continuity", {})
    original = continuity.get("original_scattered", {})
    compressed = continuity.get("compressed_contiguous", {})
    lines.append(
        f"连续性: 散落顺序对比例={original.get('sequential_pair_ratio'):.3f} -> "
        f"压缩={compressed.get('sequential_pair_ratio'):.3f}；"
        f"平均连续段长 {original.get('avg_run_length'):.2f} -> {compressed.get('avg_run_length'):.2f}"
    )
    layout = report.get("layout_validation", {})
    lines.append(
        f"布局校验: {'通过' if layout.get('ok') else '异常'}  "
        f"异常数={layout.get('anomaly_count')}  异常行={layout.get('anomaly_rows')}"
    )
    reference_check = report.get("reference_check", {})
    if reference_check:
        lines.append(
            f"独立参考核对: {'通过' if reference_check.get('ok') else '不一致'}  "
            f"核对行={reference_check.get('rows_checked')}  记录={reference_check.get('records_checked')}"
        )
        if reference_check.get("first_mismatch"):
            lines.append(f"  首个差异: {reference_check['first_mismatch']}")
    if report.get("error_code"):
        lines.append(f"错误码: {report['error_code']}")
    lines.append("-" * 78)
    lines.append(f"总体结论: {'OK — 可送入位姿求解批量读取' if report.get('overall_ok') else 'FAIL — 见 build_report.json 诊断'}")
    lines.append(f"数据目录: {report.get('data_dir')}")
    lines.append(f"输出目录: {report.get('out_dir')}")
    lines.append("=" * 78)
    return "\n".join(lines)
