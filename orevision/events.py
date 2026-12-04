"""相机暗角真值参数变更事件：仅重算受影响相机帧，并与全量重算逐像素比对。"""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Dict, List

import numpy as np

from .config import Config
from .io_data import load_camera_table
from .optics import camera_fields, event_params_merge
from .pipeline import run_dataset


def load_event(path: str | Path) -> Dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def apply_event_to_table(camera_table: Dict[str, Dict[str, Any]],
                         event: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """把事件中的参数变更合并到相机参数表，并重算真值峰值（增益上限依据）。"""
    table = copy.deepcopy(camera_table)
    camera_id = event["camera_id"]
    if camera_id not in table:
        raise KeyError(f"事件目标相机 {camera_id} 不在 cameras.json 中")
    record = table[camera_id]
    width = int(record.get("width", 640))
    height = int(record.get("height", 480))
    new_params = event_params_merge(record.get("vignette_params", {}), event.get("changes", {}))
    fields = camera_fields(width, height, new_params)
    record["vignette_params"] = new_params
    record["gain_peak"] = round(fields["gain_peak"], 6)
    table[camera_id] = record
    return table


def _compare_arrays(local_fr, full_fr) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    for name in ("mid", "final", "gain", "illum_norm", "raw"):
        a = local_fr.arrays.get(name)
        b = full_fr.arrays.get(name)
        if a is None or b is None:
            continue
        a64 = a.astype(np.float64)
        b64 = b.astype(np.float64)
        diff = np.abs(a64 - b64)
        max_diff = float(diff.max()) if diff.size else 0.0
        n_diff = int(np.count_nonzero(diff > 0.0))
        exact = bool(np.array_equal(a, b))
        rows.append({
            "frame_id": local_fr.frame_id,
            "frame_no": local_fr.frame_input.frame_no,
            "camera_id": local_fr.frame_input.camera_id,
            "array": name,
            "shape": list(a.shape),
            "max_abs_diff": max_diff,
            "num_diff_pixels": n_diff,
            "pixel_exact_equal": exact,
        })
    return rows


def run_event_recompute(cfg: Config, event_path: str | Path,
                        out_root: str | Path | None = None) -> Dict[str, Any]:
    event = load_event(event_path)
    data_dir = cfg.resolve_path("sample_data")
    if out_root is None:
        out_root = cfg.resolve_path("event_out")
    out_root = Path(out_root)
    local_dir = out_root / "local"
    full_dir = out_root / "full"
    out_root.mkdir(parents=True, exist_ok=True)

    base_table = load_camera_table(data_dir)
    effective_table = apply_event_to_table(base_table, event)
    (out_root / "event.json").write_text(
        json.dumps(event, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_root / "effective_cameras.json").write_text(
        json.dumps({"cameras": effective_table}, ensure_ascii=False, indent=2), encoding="utf-8")

    target_camera = event["camera_id"]
    local_result = run_dataset(
        data_dir, local_dir, cfg, camera_table=effective_table,
        scope_cameras=[target_camera], keep_arrays=True)
    full_result = run_dataset(
        data_dir, full_dir, cfg, camera_table=effective_table,
        scope_cameras=None, keep_arrays=True)

    full_by_id = {fr.frame_id: fr for fr in full_result.frames}
    diff_rows: List[Dict[str, Any]] = []
    missing_in_full: List[str] = []
    for local_fr in local_result.frames:
        full_fr = full_by_id.get(local_fr.frame_id)
        if full_fr is None:
            missing_in_full.append(local_fr.frame_id)
            continue
        diff_rows.extend(_compare_arrays(local_fr, full_fr))

    frame_summaries = {}
    for row in diff_rows:
        key = row["frame_id"]
        agg = frame_summaries.setdefault(key, {
            "frame_id": key, "frame_no": row["frame_no"], "camera_id": row["camera_id"],
            "arrays_compared": 0, "max_abs_diff_overall": 0.0,
            "num_diff_pixels_total": 0, "all_pixel_exact_equal": True})
        agg["arrays_compared"] += 1
        agg["max_abs_diff_overall"] = max(agg["max_abs_diff_overall"], row["max_abs_diff"])
        agg["num_diff_pixels_total"] += row["num_diff_pixels"]
        agg["all_pixel_exact_equal"] = agg["all_pixel_exact_equal"] and row["pixel_exact_equal"]

    all_identical = (not missing_in_full
                     and all(item["all_pixel_exact_equal"] for item in frame_summaries.values())
                     and len(frame_summaries) == len(local_result.frames))
    report = {
        "event_id": event.get("event_id"),
        "event_type": event.get("type", "vignette_params_changed"),
        "target_camera": target_camera,
        "event_changes": event.get("changes", {}),
        "data_dir": str(data_dir),
        "local_frames": len(local_result.frames),
        "full_frames": len(full_result.frames),
        "compared_frames": len(frame_summaries),
        "missing_in_full": missing_in_full,
        "all_local_full_pixel_identical": bool(all_identical),
        "max_abs_diff_overall": max((r["max_abs_diff"] for r in diff_rows), default=0.0),
        "total_diff_pixels": int(sum(r["num_diff_pixels"] for r in diff_rows)),
        "frame_diffs": list(frame_summaries.values()),
        "array_diffs": diff_rows,
        "local_report": str(local_dir / "reports" / "run_summary.json"),
        "full_report": str(full_dir / "reports" / "run_summary.json"),
    }
    (out_root / "recompute_diff.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    import csv
    with open(out_root / "recompute_diff.csv", "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[
            "frame_id", "frame_no", "camera_id", "array", "shape", "max_abs_diff",
            "num_diff_pixels", "pixel_exact_equal"])
        writer.writeheader()
        writer.writerows(diff_rows)
    return report
