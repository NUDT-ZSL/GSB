"""独立于 Scatter 写入路径的逐行参考核算器。

本模块只依赖 Python 标准库与 NumPy：它直接读取生成器落盘的
``survey_data.npz``，用独立的 Python 排序/前缀和实现重新计算每行
TopK 与偏移账本，再与算子写出的 ``compressed_assoc.npz`` /
``offset_ledger.npz`` 逐行逐字段比对。

参考规则与算子完全一致但代码路径独立：

- 行内按 ``置信度降序``，置信度相同按 ``观测编号升序``（Python 稳定排序）；
- 每行取前 ``row_topk[r]`` 个；
- 偏移为逐行保留数量的前缀和，``offsets[r]`` 为第 r 行起始槽位。
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Any

import numpy as np

RULE_VERSION = "reference-topk-v1"
CONF_TOL = 1e-12


@dataclass
class ReferenceResult:
    rule_version: str = RULE_VERSION
    n_rows: int = 0
    n_candidates: int = 0
    n_kept: int = 0
    offsets: np.ndarray | None = None
    kept_row: np.ndarray | None = None
    kept_fid: np.ndarray | None = None
    kept_oid: np.ndarray | None = None
    kept_frame: np.ndarray | None = None
    kept_conf: np.ndarray | None = None
    kept_time: np.ndarray | None = None
    kept_src_pos: np.ndarray | None = None
    per_row: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ReferenceCheck:
    ok: bool
    rule_version: str = RULE_VERSION
    rows_checked: int = 0
    records_checked: int = 0
    first_mismatch: dict[str, Any] | None = None
    descending_scan: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "rule_version": self.rule_version,
            "rows_checked": self.rows_checked,
            "records_checked": self.records_checked,
            "conf_tol": CONF_TOL,
            "first_mismatch": self.first_mismatch,
            "descending_scan": self.descending_scan,
        }


def compute_reference(
    *,
    feature_id: np.ndarray,
    cand_fid: np.ndarray,
    cand_oid: np.ndarray,
    cand_conf: np.ndarray,
    obs_id: np.ndarray,
    obs_frame: np.ndarray,
    frame_id: np.ndarray,
    frame_time: np.ndarray,
    row_topk: np.ndarray,
) -> ReferenceResult:
    """用独立实现重算每行 TopK 与前缀偏移（真值）。"""

    feature_id = np.asarray(feature_id)
    cand_fid = np.asarray(cand_fid)
    cand_oid = np.asarray(cand_oid)
    cand_conf = np.asarray(cand_conf, dtype=np.float64)
    obs_id = np.asarray(obs_id)
    obs_frame = np.asarray(obs_frame)
    frame_id = np.asarray(frame_id)
    frame_time = np.asarray(frame_time, dtype=np.float64)
    row_topk = np.asarray(row_topk, dtype=np.int64)

    n_rows = int(len(feature_id))
    fid_to_row = {int(fid): row for row, fid in enumerate(feature_id)}
    obs_to_frame = {int(oid): int(frame) for oid, frame in zip(obs_id, obs_frame)}
    frame_to_time = {int(frame): float(time) for frame, time in zip(frame_id, frame_time)}

    buckets: list[list[dict[str, Any]]] = [[] for _ in range(n_rows)]
    for src_pos, (fid_value, oid_value, confidence) in enumerate(
        zip(cand_fid, cand_oid, cand_conf)
    ):
        row = fid_to_row[int(fid_value)]
        frame = obs_to_frame[int(oid_value)]
        buckets[row].append(
            {
                "src_pos": int(src_pos),
                "fid": int(fid_value),
                "oid": int(oid_value),
                "frame": frame,
                "conf": float(confidence),
                "time": frame_to_time[frame],
            }
        )

    offsets = np.zeros(n_rows + 1, dtype=np.int64)
    flat: dict[str, list[Any]] = {
        "row": [], "fid": [], "oid": [], "frame": [],
        "conf": [], "time": [], "src": [],
    }
    per_row: list[dict[str, Any]] = []

    for row in range(n_rows):
        items = buckets[row]
        cap = max(0, int(row_topk[row]))
        # 独立的 Python 稳定排序：主键置信度取负（降序），次键观测编号升序。
        ordered = sorted(items, key=lambda item: (-item["conf"], item["oid"]))
        kept = ordered[:cap]
        offsets[row + 1] = offsets[row] + len(kept)

        per_row.append(
            {
                "row": row,
                "feature_id": int(feature_id[row]),
                "cand_count": len(items),
                "keep_k": cap,
                "kept_count": len(kept),
                "dropped_count": len(items) - len(kept),
                "ordered_observation_ids": [item["oid"] for item in ordered],
                "kept_observation_ids": [item["oid"] for item in kept],
                "kept_confidences": [item["conf"] for item in kept],
                "tie_groups": _tie_groups(ordered),
            }
        )
        for item in kept:
            flat["row"].append(row)
            flat["fid"].append(item["fid"])
            flat["oid"].append(item["oid"])
            flat["frame"].append(item["frame"])
            flat["conf"].append(item["conf"])
            flat["time"].append(item["time"])
            flat["src"].append(item["src_pos"])

    return ReferenceResult(
        n_rows=n_rows,
        n_candidates=int(len(cand_fid)),
        n_kept=int(offsets[-1]),
        offsets=offsets,
        kept_row=np.asarray(flat["row"], dtype=np.int64),
        kept_fid=np.asarray(flat["fid"], dtype=np.int64),
        kept_oid=np.asarray(flat["oid"], dtype=np.int64),
        kept_frame=np.asarray(flat["frame"], dtype=np.int64),
        kept_conf=np.asarray(flat["conf"], dtype=np.float64),
        kept_time=np.asarray(flat["time"], dtype=np.float64),
        kept_src_pos=np.asarray(flat["src"], dtype=np.int64),
        per_row=per_row,
    )


def _tie_groups(ordered: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: list[dict[str, Any]] = []
    index = 0
    while index < len(ordered):
        confidence = ordered[index]["conf"]
        end = index + 1
        while end < len(ordered) and ordered[end]["conf"] == confidence:
            end += 1
        if end - index > 1:
            groups.append(
                {
                    "confidence": confidence,
                    "observation_ids": [item["oid"] for item in ordered[index:end]],
                }
            )
        index = end
    return groups


def descending_scan(
    conf: np.ndarray, offsets: np.ndarray
) -> dict[str, Any]:
    """对压缩表逐行扫描置信度非升序，返回首个冲突位置。"""

    conf = np.asarray(conf, dtype=np.float64)
    offsets = np.asarray(offsets, dtype=np.int64)
    violations: list[dict[str, Any]] = []
    for row in range(len(offsets) - 1):
        start, end = int(offsets[row]), int(offsets[row + 1])
        for local in range(end - start - 1):
            left = float(conf[start + local])
            right = float(conf[start + local + 1])
            if left < right:
                violations.append(
                    {
                        "row": row,
                        "position": start + local,
                        "local_rank": local,
                        "left_conf": left,
                        "right_conf": right,
                    }
                )
                break
    return {
        "ok": not violations,
        "violation_count": len(violations),
        "first_conflict": violations[0] if violations else None,
        "violations": violations,
    }


def compare_results(
    reference: ReferenceResult,
    comp_offsets: np.ndarray,
    comp_oid: np.ndarray,
    comp_frame: np.ndarray | None = None,
    comp_conf: np.ndarray | None = None,
    comp_time: np.ndarray | None = None,
    comp_row: np.ndarray | None = None,
) -> ReferenceCheck:
    """把算子压缩产物与参考真值逐行逐字段比对，返回首个差异。"""

    comp_offsets = np.asarray(comp_offsets, dtype=np.int64)
    comp_oid = np.asarray(comp_oid, dtype=np.int64)
    n_rows = reference.n_rows
    rows_checked = 0
    records_checked = 0

    def mismatch(row: int, field_name: str, expected: Any, actual: Any) -> ReferenceCheck:
        fid = None
        if 0 <= row < len(reference.per_row):
            fid = reference.per_row[row]["feature_id"]
        return ReferenceCheck(
            ok=False,
            rows_checked=rows_checked,
            records_checked=records_checked,
            first_mismatch={
                "row": row,
                "feature_id": fid,
                "field": field_name,
                "expected": _native(expected),
                "actual": _native(actual),
            },
            descending_scan=(
                descending_scan(comp_conf, comp_offsets)
                if comp_conf is not None else {"ok": True}
            ),
        )

    if comp_offsets.size != n_rows + 1:
        return mismatch(-1, "offsets_length", n_rows + 1, int(comp_offsets.size))

    for offset_index in range(n_rows + 1):
        if int(comp_offsets[offset_index]) != int(reference.offsets[offset_index]):
            row = min(offset_index, n_rows - 1)
            return mismatch(
                row,
                f"offsets[{offset_index}]",
                int(reference.offsets[offset_index]),
                int(comp_offsets[offset_index]),
            )

    for row in range(n_rows):
        ref_start = int(reference.offsets[row])
        ref_end = int(reference.offsets[row + 1])
        comp_start = int(comp_offsets[row])
        comp_end = int(comp_offsets[row + 1])
        rows_checked += 1
        row_len = ref_end - ref_start
        records_checked += row_len

        if comp_end - comp_start != row_len:
            return mismatch(
                row, "row_length", row_len, comp_end - comp_start
            )

        for local in range(row_len):
            slot = comp_start + local
            ref_slot = ref_start + local

            if int(comp_oid[slot]) != int(reference.kept_oid[ref_slot]):
                return mismatch(
                    row,
                    f"observation_id[{local}]",
                    int(reference.kept_oid[ref_slot]),
                    int(comp_oid[slot]),
                )

            if comp_frame is not None and int(comp_frame[slot]) != int(
                reference.kept_frame[ref_slot]
            ):
                return mismatch(
                    row,
                    f"frame_id[{local}]",
                    int(reference.kept_frame[ref_slot]),
                    int(comp_frame[slot]),
                )

            if comp_row is not None and int(comp_row[slot]) != row:
                return mismatch(
                    row,
                    f"row_label[{local}]",
                    row,
                    int(comp_row[slot]),
                )

            if comp_conf is not None:
                expected_conf = float(reference.kept_conf[ref_slot])
                actual_conf = float(comp_conf[slot])
                if not math.isclose(
                    expected_conf, actual_conf, rel_tol=CONF_TOL, abs_tol=CONF_TOL
                ):
                    return mismatch(
                        row,
                        f"confidence[{local}]",
                        expected_conf,
                        actual_conf,
                    )

            if comp_time is not None:
                expected_time = float(reference.kept_time[ref_slot])
                actual_time = float(comp_time[slot])
                if not math.isclose(
                    expected_time, actual_time, rel_tol=CONF_TOL, abs_tol=CONF_TOL
                ):
                    return mismatch(
                        row,
                        f"obs_time[{local}]",
                        expected_time,
                        actual_time,
                    )

    desc = (
        descending_scan(comp_conf, comp_offsets)
        if comp_conf is not None else {"ok": True, "violation_count": 0}
    )
    if not desc["ok"]:
        conflict = desc["first_conflict"]
        return ReferenceCheck(
            ok=False,
            rows_checked=rows_checked,
            records_checked=records_checked,
            first_mismatch={
                "row": conflict["row"],
                "feature_id": reference.per_row[conflict["row"]]["feature_id"],
                "field": "confidence_descending",
                "expected": "non-increasing confidence",
                "actual": [conflict["left_conf"], conflict["right_conf"]],
                "position": conflict["position"],
            },
            descending_scan=desc,
        )

    return ReferenceCheck(
        ok=True,
        rows_checked=rows_checked,
        records_checked=records_checked,
        first_mismatch=None,
        descending_scan=desc,
    )


def verify_dirs(data_dir: str | os.PathLike[str], out_dir: str | os.PathLike[str]) -> dict[str, Any]:
    """从落盘数据与落盘压缩产物重新核算并比对（端到端交叉验证）。"""

    data_directory = os.fspath(data_dir)
    out_directory = os.fspath(out_dir)
    with np.load(os.path.join(data_directory, "survey_data.npz"), allow_pickle=False) as archive:
        reference = compute_reference(
            feature_id=archive["feature_id"],
            cand_fid=archive["cand_fid"],
            cand_oid=archive["cand_oid"],
            cand_conf=archive["cand_conf"],
            obs_id=archive["obs_id"],
            obs_frame=archive["obs_frame"],
            frame_id=archive["frame_id"],
            frame_time=archive["frame_time"],
            row_topk=archive["row_topk"],
        )

    with np.load(os.path.join(out_directory, "compressed_assoc.npz"), allow_pickle=False) as compressed:
        comp_oid = compressed["oid"]
        comp_frame = compressed["frame"]
        comp_conf = compressed["conf"]
        comp_time = compressed["time"]
        comp_row = compressed["row"]
    with np.load(os.path.join(out_directory, "offset_ledger.npz"), allow_pickle=False) as ledger:
        comp_offsets = ledger["offsets"]

    check = compare_results(
        reference,
        comp_offsets,
        comp_oid,
        comp_frame=comp_frame,
        comp_conf=comp_conf,
        comp_time=comp_time,
        comp_row=comp_row,
    )
    result = check.to_dict()
    result["reference_totals"] = {
        "n_rows": reference.n_rows,
        "n_candidates": reference.n_candidates,
        "n_kept": reference.n_kept,
        "offsets": reference.offsets.tolist(),
    }
    return result


def _native(value: Any) -> Any:
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    return value


def write_reference_report(path: str | os.PathLike[str], report: dict[str, Any]) -> None:
    with open(os.fspath(path), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
