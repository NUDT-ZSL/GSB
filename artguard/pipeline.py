"""巡检处理编排：加载输入 → 特征/匹配 → 位姿 → 分割 → 关键点偏差 → 区域 → 持久化；
以及关键点子集/部件范围的局部重算与全量逐点比对。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import json

from . import DELTA_ABS_TOL_M, SCHEMA_VERSION
from .codes import BusinessError, E_BAD_CONFIG, E_MISSING_FILE, E_DELTA
from .features import extract_features, match_descriptors, essential_ransac_inliers
from .imgutil import load_rgb
from .keypoints import (
    TRI_QUALITY_RMS_PX,
    CameraPose,
    compute_deviation,
    measure_keypoint,
    validate_kp_selection,
)
from .markers import detect_markers
from .model import ArtworkModel
from .pose import estimate_pose
from .regions import build_regions
from .segment import segment_view
from .store import RecordStore, atomic_write_json


@dataclass
class InspectionContext:
    inspection_dir: Path
    model: ArtworkModel
    K: np.ndarray
    width: int
    height: int
    photo_paths: list[Path]


def load_inspection(inspection_dir: str | Path) -> InspectionContext:
    root = Path(inspection_dir)
    if not root.exists() or not root.is_dir():
        raise BusinessError(
            E_MISSING_FILE,
            f"巡检目录不存在或不是目录：{root}",
            {"inspection_dir": str(root)},
            http_status=404,
        )
    camera_path = root / "camera.json"
    model_path = root / "model" / "artwork_model.json"
    photos_dir = root / "photos"
    missing = [str(p.relative_to(root)) for p in (camera_path, model_path, photos_dir) if not p.exists()]
    if missing:
        raise BusinessError(
            E_MISSING_FILE,
            f"巡检目录缺少必需文件/目录：{', '.join(missing)}",
            {"inspection_dir": str(root), "missing": missing},
            http_status=404,
        )
    camera = json.loads(camera_path.read_text(encoding="utf-8"))
    K = np.array(camera["K"], dtype=np.float64)
    width = int(camera.get("width", int(round(K[0, 2] * 2))))
    height = int(camera.get("height", int(round(K[1, 2] * 2))))
    model = ArtworkModel.load(model_path)
    photo_paths = sorted(photos_dir.glob("view_*.png")) + sorted(photos_dir.glob("*.png"))
    # 去重并保持顺序
    seen = set()
    uniq = []
    for p in photo_paths:
        if p not in seen:
            seen.add(p)
            uniq.append(p)
    photo_paths = uniq
    if not photo_paths:
        raise BusinessError(
            E_MISSING_FILE,
            f"照片目录 {photos_dir} 中没有可用 PNG 照片",
            {"photos_dir": str(photos_dir)},
            http_status=404,
        )
    return InspectionContext(root, model, K, width, height, photo_paths)


def _build_poses_from_record(view_records: list[dict], K: np.ndarray) -> dict[int, CameraPose]:
    poses = {}
    for v in view_records:
        if v.get("status") != "ok" or not v.get("pose"):
            continue
        p = v["pose"]
        poses[v["view_index"]] = CameraPose(
            view_index=v["view_index"],
            R=np.array(p["R_wc"], dtype=np.float64),
            t=np.array(p["t"], dtype=np.float64),
            C=np.array(p["C"], dtype=np.float64),
            K=K,
        )
    return poses


def _measure_kp_set(
    model: ArtworkModel,
    view_data: list[dict],
    poses_by_view: dict[int, CameraPose],
    kp_ids: list[str],
    baseline_coords: dict[str, dict] | None,
) -> dict[str, dict]:
    """对指定关键点集合执行测量与偏差计算（每个关键点相互独立）。"""
    out: dict[str, dict] = {}
    for kp_id in kp_ids:
        kp = model.point(kp_id)
        det_map: dict[int, tuple[float, float]] = {}
        for vi, vd in enumerate(view_data):
            if vi not in poses_by_view:
                continue
            det = next((d for d in vd["detections"] if d.kp_id == kp_id), None)
            if det is not None:
                det_map[vi] = (det.x, det.y)
        measured = measure_keypoint(kp_id, det_map, poses_by_view, model)
        n_views = len(measured["views_used"])
        tri_rms = measured["rms_px"]
        is_tri = (
            measured["xyz"] is not None
            and measured["method"] == "triangulation"
            and n_views >= 2
            and tri_rms is not None
            and tri_rms <= TRI_QUALITY_RMS_PX
        )
        record = {
            "kp_id": kp_id,
            "part_id": kp.part_id,
            "zone_id": kp.zone_id,
            "status": "measured" if measured["xyz"] is not None else "unmeasured",
            "method": measured["method"],
            "views_used": measured["views_used"],
            "rejected_views": measured["rejected_views"],
            "triangulation_rms_px": round(measured["rms_px"], 4) if measured["rms_px"] is not None else None,
            "measured_xyz": [round(float(v), 6) for v in measured["xyz"]] if measured["xyz"] is not None else None,
            "quality": "triangulated" if is_tri else ("single_view" if measured["xyz"] is not None else "none"),
            "judged": bool(is_tri),
        }
        if measured["xyz"] is None or baseline_coords is None:
            record.update({"baseline_xyz": None, "delta_xyz": None, "delta_m": None,
                           "tolerance_m": model.tolerance(kp.zone_id), "exceed": False,
                           "exceed_ratio": None})
        elif not is_tri:
            # 单视射线反投影在掠射角下不稳定，仅留档，不参与超差判定与基准比对
            record.update({"baseline_xyz": None, "delta_xyz": None, "delta_m": None,
                           "tolerance_m": model.tolerance(kp.zone_id), "exceed": False,
                           "exceed_ratio": None, "note": "single_view_excluded_from_judgement"})
        else:
            base = baseline_coords.get(kp_id)
            if base is None:
                record.update({"baseline_xyz": None, "delta_xyz": None, "delta_m": None,
                               "tolerance_m": model.tolerance(kp.zone_id), "exceed": False,
                               "exceed_ratio": None, "note": "baseline_missing_keypoint"})
            else:
                dev = compute_deviation(measured["xyz"], np.array(base["xyz"], dtype=np.float64),
                                       model.tolerance(kp.zone_id))
                record["baseline_xyz"] = [round(float(v), 6) for v in base["xyz"]]
                record.update(dev)
        out[kp_id] = record
    return out


def compare_recompute_results(
    local: dict[str, dict], full: dict[str, dict], selected: list[str],
    tol: float = DELTA_ABS_TOL_M,
) -> list[dict]:
    """逐点比对局部与全量重算的偏差数值、坐标与超差标签，返回不一致清单。"""
    mismatches = []
    for kid in selected:
        l, f = local[kid], full[kid]
        l_delta = l.get("delta_m")
        f_delta = f.get("delta_m")
        if l_delta is None or f_delta is None:
            if l["status"] != f["status"]:
                mismatches.append({"kp_id": kid, "kind": "status", "local": l["status"], "full": f["status"]})
            continue
        delta_diff = abs(float(l_delta) - float(f_delta))
        xyz_diff = 0.0
        if l.get("measured_xyz") and f.get("measured_xyz"):
            xyz_diff = float(np.max(np.abs(np.array(l["measured_xyz"]) - np.array(f["measured_xyz"]))))
        label_same = bool(l["exceed"]) == bool(f["exceed"])
        if delta_diff > tol or xyz_diff > tol or not label_same:
            mismatches.append({
                "kp_id": kid,
                "local_delta_m": l_delta,
                "full_delta_m": f_delta,
                "delta_abs_diff_m": delta_diff,
                "xyz_abs_diff_m": xyz_diff,
                "local_exceed": l["exceed"],
                "full_exceed": f["exceed"],
            })
    return mismatches


def run_inspection(
    inspection_dir: str | Path,
    store: RecordStore,
    batch_id: str | None = None,
    role: str = "auto",
    progress: Callable[[str], None] | None = None,
) -> dict:
    def log(msg: str) -> None:
        if progress:
            progress(msg)

    ctx = load_inspection(inspection_dir)
    model, K = ctx.model, ctx.K
    batch_id = batch_id or ctx.inspection_dir.name
    work_dir = store.root / "work" / batch_id
    work_dir.mkdir(parents=True, exist_ok=True)

    from datetime import datetime, timezone
    submitted_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    log(f"加载巡检目录：{ctx.inspection_dir}（{len(ctx.photo_paths)} 张照片）")
    view_data: list[dict] = []
    feature_sets = []
    for vi, path in enumerate(ctx.photo_paths):
        rgb = load_rgb(path)
        dets = detect_markers(rgb, model)
        feats = extract_features(rgb)
        feature_sets.append(feats)
        view_data.append({"view_index": vi, "path": str(path), "rgb": rgb, "rgb_shape": rgb.shape,
                          "detections": dets, "features": feats})
        log(f"视图 {vi:02d}：Harris 特征 {len(feats.points)}，标靶检测 {len(dets)}")

    # 跨视角匹配（相邻视角）与本质矩阵几何核验
    pair_records = []
    cross_counts = {vi: {"matches": 0, "inliers": 0} for vi in range(len(view_data))}
    for i in range(len(view_data) - 1):
        fa, fb = feature_sets[i], feature_sets[i + 1]
        matches = match_descriptors(fa.descriptors, fb.descriptors)
        uv_a = fa.points[matches[:, 0]] if len(matches) else np.zeros((0, 2))
        uv_b = fb.points[matches[:, 1]] if len(matches) else np.zeros((0, 2))
        inlier_mask, inlier_count = essential_ransac_inliers(
            uv_a, uv_b, K, K, seed=1000 + i * 131
        ) if len(matches) >= 8 else (np.zeros(len(matches), bool), 0)
        pair_records.append({
            "pair": [i, i + 1],
            "match_count": int(len(matches)),
            "essential_inlier_count": int(inlier_count),
            "inlier_ratio": round(inlier_count / max(len(matches), 1), 3),
        })
        cross_counts[i]["matches"] += int(len(matches))
        cross_counts[i + 1]["matches"] += int(len(matches))
        cross_counts[i]["inliers"] += int(inlier_count)
        cross_counts[i + 1]["inliers"] += int(inlier_count)

    # 逐视角位姿估计
    view_records = []
    poses_by_view: dict[int, CameraPose] = {}
    for vd in view_data:
        vi = vd["view_index"]
        dets = vd["detections"]
        rec = {
            "view_index": vi,
            "image": str(Path(vd["path"]).relative_to(ctx.inspection_dir))
            if str(vd["path"]).startswith(str(ctx.inspection_dir)) else str(vd["path"]),
            "status": "ok",
            "feature_count": int(len(vd["features"].points)),
            "marker_detection_count": len(dets),
            "cross_view_match_count": cross_counts[vi]["matches"],
            "cross_view_inlier_count": cross_counts[vi]["inliers"],
            "correspondence_count": len(dets),
            "match_count": 0,
            "reprojection_error_px": None,
            "business_code": None,
            "reason": None,
            "pose": None,
        }
        p2d = np.array([[d.x, d.y] for d in dets], dtype=np.float64) if dets else np.zeros((0, 2))
        p3d = np.array([model.point(d.kp_id).xyz for d in dets], dtype=np.float64) if dets else np.zeros((0, 3))
        try:
            seed = (sum(ord(ch) * (i + 1) for i, ch in enumerate(batch_id)) * 100003 + vi * 97) & 0x7FFFFFFF
            pose = estimate_pose(p2d, p3d, K, seed=seed)
            cam_pose = CameraPose(vi, pose.R, pose.t, pose.C, K)
            poses_by_view[vi] = cam_pose
            pose_dict = pose.to_dict()
            inlier_kp_ids = [dets[i].kp_id for i in np.where(pose.inlier_mask)[0]]
            pose_dict["inlier_kp_ids"] = inlier_kp_ids
            rec.update({
                "match_count": pose.n_inliers,
                "reprojection_error_px": pose.rms_px,
                "pose": pose_dict,
                "business_code": None,
            })
            log(f"视图 {vi:02d}：配准成功，内点 {pose.n_inliers}/{len(dets)}，重投影 RMS {pose.rms_px:.3f}px")
        except BusinessError as exc:
            rec.update({
                "status": "failed",
                "business_code": exc.code,
                "reason": exc.message,
                "error_details": exc.details,
                "match_count": int(exc.details.get("inlier_count", exc.details.get("match_count", len(dets)))),
            })
            log(f"视图 {vi:02d}：配准失败 {exc.code}：{exc.message}")
        view_records.append(rec)

    # 部件分割（仅配准成功视角）
    segment_records = []
    for vd in view_data:
        vi = vd["view_index"]
        if vi not in poses_by_view:
            segment_records.append({"view_index": vi, "status": "skipped_pose_failed",
                                    "reason": "配准失败，不进行几何投影分割"})
            continue
        pose = poses_by_view[vi]
        seg = segment_view(vd["rgb"], model, pose.R, pose.C, K, vi, work_dir, vd["detections"])
        segment_records.append({
            "view_index": vi,
            "status": "ok",
            "files": seg.files,
            "parts": seg.stats,
            "occluder_components": seg.occluder_components,
        })
        incomplete = [pid for pid, s in seg.stats.items() if s["incomplete"]]
        log(f"视图 {vi:02d}：部件掩码完成，不完整部件 {incomplete or '无'}")

    # 基准与关键点偏差
    baseline = store.get_baseline()
    is_baseline_batch = role == "baseline" or (role == "auto" and baseline is None)
    baseline_coords = None
    baseline_batch_id = None
    if not is_baseline_batch:
        baseline_coords = baseline["keypoints"]
        baseline_batch_id = baseline.get("baseline_batch_id")

    kp_ids_all = [k.kp_id for k in model.points]
    kp_records = _measure_kp_set(model, view_data, poses_by_view, kp_ids_all, baseline_coords)

    if is_baseline_batch:
        baseline_payload = {}
        for kp_id, rec in kp_records.items():
            if rec.get("judged") and rec["measured_xyz"] is not None:
                rec["baseline_xyz"] = rec["measured_xyz"]
                rec["delta_xyz"] = [0.0, 0.0, 0.0]
                rec["delta_m"] = 0.0
                rec["exceed"] = False
                rec["exceed_ratio"] = 0.0
                rec["tolerance_m"] = model.tolerance(rec["zone_id"])
                rec["judged"] = True
                baseline_payload[kp_id] = {
                    "xyz": rec["measured_xyz"],
                    "part_id": rec["part_id"],
                    "zone_id": rec["zone_id"],
                    "updated_at": submitted_at,
                }
        store.set_baseline(batch_id, baseline_payload)
        log(f"已建立/更新基准批次 {batch_id}：{len(baseline_payload)}/{len(kp_records)} 个多视三角化关键点坐标")

    kp_list = [kp_records[k] for k in kp_ids_all]
    regions = build_regions(kp_list, model)

    n_ok = sum(1 for v in view_records if v["status"] == "ok")
    n_failed = len(view_records) - n_ok
    n_exceed = sum(1 for k in kp_list if k.get("exceed"))
    n_incomplete_parts = sum(
        1 for s in segment_records if s.get("status") == "ok"
        for p in s["parts"].values() if p["incomplete"]
    )

    record = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "artwork_id": model.artwork_id,
        "artwork_name": model.name,
        "inspection_dir": str(ctx.inspection_dir.resolve()),
        "submitted_at": submitted_at,
        "role": role,
        "is_baseline": bool(is_baseline_batch),
        "baseline_batch_id": baseline_batch_id or (batch_id if is_baseline_batch else None),
        "work_dir": str(work_dir.resolve()),
        "camera": {"width": ctx.width, "height": ctx.height, "K": K.tolist()},
        "views": view_records,
        "cross_view_pairs": pair_records,
        "segments": segment_records,
        "keypoints": kp_list,
        "regions": regions,
        "summary": {
            "views_total": len(view_records),
            "views_registered": n_ok,
            "views_failed": n_failed,
            "keypoints_total": len(kp_list),
            "keypoints_measured": sum(1 for k in kp_list if k["status"] == "measured"),
            "keypoints_exceed": n_exceed,
            "regions": len(regions),
            "incomplete_part_views": n_incomplete_parts,
        },
    }
    store.save_batch(record)
    log(f"批次 {batch_id} 完成：配准 {n_ok}/{len(view_records)}，超差关键点 {n_exceed}，候选区域 {len(regions)}")
    return record


def recompute_batch(
    store: RecordStore,
    batch_id: str,
    keypoint_ids: list[str] | None = None,
    part_ids: list[str] | None = None,
) -> dict:
    """局部重算指定关键点/部件，并与全量重算逐点比对。"""
    record = store.load_batch(batch_id)
    ctx = load_inspection(record["inspection_dir"])
    model, K = ctx.model, ctx.K
    selected = validate_kp_selection(model, keypoint_ids, part_ids)

    baseline = store.get_baseline()
    if baseline is None:
        raise BusinessError(E_BAD_CONFIG, "尚未建立关键点基准坐标，无法进行偏差重算", http_status=409)
    baseline_coords = baseline["keypoints"]

    # 重新检测照片并从持久化位姿恢复相机参数（位姿来自全量配准结果）
    view_data = []
    for vi, path in enumerate(ctx.photo_paths):
        rgb = load_rgb(path)
        dets = detect_markers(rgb, model)
        view_data.append({"view_index": vi, "path": str(path), "detections": dets})
    poses_by_view = _build_poses_from_record(record["views"], K)

    all_ids = [k.kp_id for k in model.points]
    full = _measure_kp_set(model, view_data, poses_by_view, all_ids, baseline_coords)
    local = _measure_kp_set(model, view_data, poses_by_view, selected, baseline_coords)

    mismatches = compare_recompute_results(local, full, selected)

    affected_parts = sorted({model.point(kid).part_id for kid in selected})
    local_records = [local[kid] for kid in selected]
    affected_regions = build_regions(local_records, model)
    full_affected_regions = [
        r for r in build_regions([full[k] for k in all_ids], model)
        if r["part_id"] in affected_parts
    ]

    result = {
        "batch_id": batch_id,
        "requested_keypoints": keypoint_ids or [],
        "requested_parts": part_ids or [],
        "expanded_keypoints": selected,
        "affected_parts": affected_parts,
        "recompute_tolerance_m": DELTA_ABS_TOL_M,
        "comparison": {
            "checked_keypoints": len(selected),
            "consistent": len(mismatches) == 0,
            "mismatch_count": len(mismatches),
            "mismatches": mismatches,
        },
        "affected_keypoint_records": local_records,
        "affected_regions": affected_regions,
        "full_regions_for_affected_parts": full_affected_regions,
    }

    if mismatches:
        ids = ", ".join(m["kp_id"] for m in mismatches)
        raise BusinessError(
            E_DELTA,
            f"局部重算与全量重算在关键点 {ids} 上的偏差/超差标签不一致（超出浮点容差 {DELTA_ABS_TOL_M:g} m）",
            result,
            http_status=409,
        )

    # 用重算结果更新批次记录中的受影响关键点，并重整区域（数值与全量一致）
    updated = False
    for entry in record["keypoints"]:
        if entry["kp_id"] in local:
            entry.update(local[entry["kp_id"]])
            updated = True
    if updated:
        record["regions"] = build_regions(record["keypoints"], model)
        record["summary"]["keypoints_exceed"] = sum(1 for k in record["keypoints"] if k.get("exceed"))
        record["summary"]["regions"] = len(record["regions"])
        store.save_batch(record)
    store.save_recompute(batch_id, result)
    return result
