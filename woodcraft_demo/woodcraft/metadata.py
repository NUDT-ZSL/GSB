"""逐帧元数据索引导出与 E_META_GAP 校验。"""
from __future__ import annotations

import csv
import json
import os
from typing import Any, Sequence

from .config import BusinessCode
from .errors import MetaGap

INDEX_FIELDS = [
    "frame_index", "frame_no", "step_no", "step_id", "step_name",
    "endpoint_x", "endpoint_y", "deviation_px", "frame_path",
]


def build_index_rows(evaluation: dict[str, Any], steps: Sequence[Any], frames_dir: str) -> list[dict[str, Any]]:
    step_map = {s.step_no: s for s in steps}
    rows: list[dict[str, Any]] = []
    for curve in evaluation["curve"]:
        step_no = int(curve["step_no"])
        step = step_map[step_no]
        frame_index = int(curve["frame_index"])
        rows.append({
            "frame_index": frame_index,
            "frame_no": int(curve["frame_no"]),
            "step_no": step_no,
            "step_id": step.tool_id,
            "step_name": step.tool_name,
            "endpoint_x": curve["obs_x"],
            "endpoint_y": curve["obs_y"],
            "deviation_px": curve["deviation_px"],
            "frame_path": os.path.join(frames_dir, f"frame_{frame_index:05d}.png"),
        })
    return rows


def write_index_csv(rows: Sequence[dict[str, Any]], csv_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(csv_path)), exist_ok=True)
    with open(csv_path, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=INDEX_FIELDS)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in INDEX_FIELDS})
    return csv_path


def write_index_json(rows: Sequence[dict[str, Any]], json_path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(json_path)), exist_ok=True)
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(list(rows), handle, ensure_ascii=False, indent=2)
    return json_path


def load_index_csv(csv_path: str) -> list[dict[str, Any]]:
    with open(csv_path, "r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        rows: list[dict[str, Any]] = []
        for raw in reader:
            row: dict[str, Any] = dict(raw)
            row["frame_index"] = int(raw["frame_index"])
            row["frame_no"] = int(raw["frame_no"])
            row["step_no"] = int(raw["step_no"]) if raw.get("step_no") not in (None, "", "None") else None
            for key in ("endpoint_x", "endpoint_y", "deviation_px"):
                if raw.get(key) not in (None, ""):
                    row[key] = float(raw[key])
            rows.append(row)
        return rows


def validate_index(rows: Sequence[dict[str, Any]], n_frames: int,
                  valid_step_nos: Sequence[int]) -> list[MetaGap]:
    """校验索引覆盖全部生成帧且步骤编号只取自步骤表。"""
    valid = set(int(no) for no in valid_step_nos)
    gaps: list[MetaGap] = []
    seen: set[int] = set()
    for row in rows:
        idx = int(row["frame_index"])
        if idx in seen:
            gaps.append(MetaGap(idx, idx + 1, "帧索引重复", row.get("step_no")))
        seen.add(idx)
        if idx < 0 or idx >= n_frames:
            gaps.append(MetaGap(idx, idx + 1, f"帧号超出已生成帧范围 0..{n_frames - 1}", row.get("step_no")))
        step_no = row.get("step_no")
        if step_no is None or (isinstance(step_no, str) and step_no == "") or int(step_no) not in valid:
            gaps.append(MetaGap(idx, idx + 1, f"未归属帧或步骤编号 {step_no!r} 不在步骤表 {sorted(valid)}",
                                None if step_no is None else str(step_no)))
    missing_indices = set(range(n_frames)) - seen
    for idx in sorted(missing_indices):
        gaps.append(MetaGap(idx, idx + 1, "索引缺少该生成帧的元数据行"))
    return gaps


def gap_report(gaps: Sequence[MetaGap]) -> dict[str, Any]:
    return {
        "code": BusinessCode.E_META_GAP,
        "count": len(gaps),
        "frame_numbers": [g.frame_no for g in gaps],
        "frames": [g.to_dict() for g in gaps],
    }
