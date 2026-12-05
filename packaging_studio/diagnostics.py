from __future__ import annotations

from typing import Any

import numpy as np

from .config import KernelConfig
from .geometry import GeometryResult, distance_point_to_polygon
from .mapping import (
    fold_frame_for_panel,
    mask_center_geometric,
    resample_to_target,
    sample_bilinear,
    source_point_to_target,
)
from .saliency import to_grayscale


ISSUE_COLORS = {
    "protection_crossing": "#e53935",
    "phase_excess": "#fb8c00",
    "displacement_excess": "#8e24aa",
    "seam_failure": "#455a64",
    "ok": "#2e7d32",
}

ISSUE_LABELS_ZH = {
    "protection_crossing": "保护区穿越",
    "phase_excess": "相位超差",
    "displacement_excess": "位移超差",
    "seam_failure": "接缝失败",
}


def point_in_polygon(point: tuple[float, float], polygon: list[list[float]]) -> bool:
    x, y = point
    inside = False
    j = len(polygon) - 1
    for i in range(len(polygon)):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        intersects = ((yi > y) != (yj > y))
        if intersects:
            x_cross = (xj - xi) * (y - yi) / (yj - yi + 1e-18) + xi
            if x < x_cross:
                inside = not inside
        j = i
    return inside


def segment_polygon_overlap(start: list[float], end: list[float],
                           polygon: list[list[float]], step: float = 0.5,
                           tolerance_px: float = 1.2) -> list[dict[str, Any]]:
    ax, ay = float(start[0]), float(start[1])
    bx, by = float(end[0]), float(end[1])
    length = float(np.hypot(bx - ax, by - ay))
    if length < 1e-9:
        return []
    count = max(2, int(np.ceil(length / step)) + 1)
    parameters = np.linspace(0.0, 1.0, count)
    points = [(ax + (bx - ax) * float(t), ay + (by - ay) * float(t)) for t in parameters]
    hit = np.array([
        point_in_polygon(p, polygon) or distance_point_to_polygon(p, polygon) <= tolerance_px
        for p in points
    ], dtype=bool)
    clusters: list[dict[str, Any]] = []
    index = 0
    while index < len(hit):
        if not hit[index]:
            index += 1
            continue
        begin = index
        while index < len(hit) and hit[index]:
            index += 1
        end_index = index - 1
        mid = (begin + end_index) // 2
        clusters.append({
            "start_coordinate": [round(points[begin][0], 3), round(points[begin][1], 3)],
            "end_coordinate": [round(points[end_index][0], 3), round(points[end_index][1], 3)],
            "representative_coordinate": [round(points[mid][0], 3), round(points[mid][1], 3)],
            "overlap_length_px": round(float((end_index - begin) * step), 3),
            "sample_count": int(end_index - begin + 1),
        })
    return clusters


def compute_protection_crossing_issues(spec: dict[str, Any],
                                       geometry: GeometryResult) -> list[dict[str, Any]]:
    issues: list[dict[str, Any]] = []
    zone_by_id = {str(z["id"]): z for z in spec.get("protection_zones", [])}
    issue_number = 0
    for fold in spec.get("fold_lines", []):
        fid = str(fold["id"])
        for zone_id, zone in zone_by_id.items():
            clusters = []
            points = fold["points"]
            for segment_index in range(len(points) - 1):
                clusters.extend(segment_polygon_overlap(
                    points[segment_index], points[segment_index + 1], zone["polygon"]
                ))
            for cluster in clusters:
                issue_number += 1
                boundary_touch = cluster["overlap_length_px"] <= 2.0
                severity = "warning" if boundary_touch else "error"
                kind = zone.get("kind", "protection")
                if kind == "cross_fold":
                    action = "translate_pattern"
                    action_text = "跨折面保护区被折线贯穿：沿垂直折线方向平移图案，使关键标识整体落入单一折面。"
                elif kind == "corner_press":
                    action = "shrink_protection"
                    action_text = "压折角保护区同时覆盖两条折线：缩小并重新贴合格局保护区，或按建议向量把图案移入主折面。"
                else:
                    action = "move_seam"
                    action_text = "保护区贴住折边：优先把接缝/切线移到 DP 安全路径，或沿法线微调折边位置。"
                issues.append({
                    "id": f"ISS-CROSS-{issue_number:03d}",
                    "category": "protection_crossing",
                    "severity": severity,
                    "case_id": spec["case_id"],
                    "fold_id": fid,
                    "zone_id": zone_id,
                    "zone_kind": kind,
                    "source_xy": cluster["representative_coordinate"],
                    "coordinate_space": "unfolded_pixel_geometry",
                    "metric": cluster,
                    "threshold": "fold/protection overlap must be absent for a protected key area",
                    "message": f"{fid} 与保护区 {zone.get('label', zone_id)} 在 "
                              f"{cluster['overlap_length_px']} px 线段上相交/贴边。",
                    "recommended_action": action,
                    "recommendation": action_text,
                })
    return issues


def _profile_along_fold(spec: dict[str, Any], fold: dict[str, Any], panel_id: str,
                        feature: np.ndarray, offsets: list[float]) -> tuple[np.ndarray, np.ndarray]:
    panel = next(p for p in spec["panels"] if str(p["id"]) == panel_id)
    frame = fold_frame_for_panel(panel, fold)
    length = frame.length_px
    u = np.arange(0.0, length + 1.0, 1.0)
    profiles = []
    for offset in offsets:
        source_x = frame.origin[0] + frame.axis[0] * u + frame.inward_normal[0] * offset
        source_y = frame.origin[1] + frame.axis[1] * u + frame.inward_normal[1] * offset
        profiles.append(sample_bilinear(feature, source_x, source_y))
    profile = np.mean(np.stack(profiles, axis=0), axis=0)
    kernel = np.ones(3, dtype=np.float64) / 3.0
    profile = np.convolve(profile, kernel, mode="same")
    return u, profile


def _shift_profile(profile: np.ndarray, u: np.ndarray, shift: float) -> np.ndarray:
    return np.interp(u + shift, u, profile, left=profile[0], right=profile[-1])


def _best_shift(profile_a: np.ndarray, profile_b: np.ndarray, u: np.ndarray,
                max_shift: int, start: int | None = None,
                end: int | None = None) -> tuple[float, float]:
    if start is None:
        start = 0
    if end is None:
        end = len(u)
    u_block = u[start:end]
    a = profile_a[start:end]
    b = profile_b[start:end]
    a_std = float(np.std(a)) + 1e-6
    b_std = float(np.std(b)) + 1e-6
    a_z = (a - np.mean(a)) / a_std
    best_shift = 0.0
    best_score = np.inf
    for shift in range(-max_shift, max_shift + 1):
        shifted_b_full = _shift_profile(profile_b, u, float(shift))
        b_shifted = shifted_b_full[start:end]
        b_z = (b_shifted - np.mean(b_shifted)) / (float(np.std(b_shifted)) + 1e-6)
        score = float(np.mean(np.abs(a_z - b_z)))
        if score < best_score:
            best_score = score
            best_shift = float(shift)
    return best_shift, best_score


def compute_phase_diagnostics(spec: dict[str, Any], geometry: GeometryResult,
                              saliency_result: Any,
                              config: KernelConfig) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    pattern_gray = to_grayscale(spec["_pattern"]) if "_pattern" in spec else None
    if pattern_gray is None:
        raise ValueError("Phase diagnostics require the generated pattern in spec['_pattern'].")
    darkness = np.clip((140.0 - pattern_gray) / 140.0, 0.0, 1.0)
    issues: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    issue_number = 0

    for fold in spec.get("fold_lines", []):
        fid = str(fold["id"])
        panel_ids = [str(pid) for pid in fold.get("panel_ids", [])]
        if len(panel_ids) < 2:
            continue
        pid_a, pid_b = panel_ids[0], panel_ids[1]
        u, profile_a = _profile_along_fold(spec, fold, pid_a, darkness, [3, 5, 7, 9, 11])
        _, profile_b = _profile_along_fold(spec, fold, pid_b, darkness, [3, 5, 7, 9, 11])
        global_shift, global_score = _best_shift(profile_a, profile_b, u, 24)
        aligned_b = _shift_profile(profile_b, u, global_shift)
        residual = np.abs(profile_a - aligned_b)

        block_length = 40
        step = 20
        blocks = []
        excess_intervals: list[tuple[float, float, float]] = []
        for start in range(0, len(u) - block_length + 1, step):
            end = min(start + block_length, len(u))
            signal = float(np.mean(np.abs(profile_a[start:end])) + np.mean(np.abs(profile_b[start:end])))
            local_shift, local_score = _best_shift(profile_a, profile_b, u, 20, start, end)
            aligned_local = _shift_profile(profile_b, u, local_shift)[start:end]
            residual_ratio = float(np.mean(np.abs(profile_a[start:end] - aligned_local))
                                   / (np.mean(np.abs(profile_a[start:end])) + 1e-6))
            coherent_shift = residual_ratio <= config.phase_residual_max
            excess = bool(signal > 0.045 and coherent_shift
                          and abs(local_shift) > config.phase_alignment_px)
            block_record = {
                "u_range_px": [round(float(u[start]), 2), round(float(u[end - 1]), 2)],
                "local_shift_px": round(local_shift, 3),
                "alignment_score": round(local_score, 6),
                "residual_ratio": round(residual_ratio, 6),
                "signal": round(signal, 6),
                "coherent_shift": coherent_shift,
                "excess": excess,
            }
            blocks.append(block_record)
            if excess:
                excess_intervals.append((float(u[start]), float(u[end - 1]), local_shift))

        merged: list[dict[str, Any]] = []
        for low, high, shift in excess_intervals:
            if merged and low <= merged[-1]["u_range_px"][1] + step:
                previous = merged[-1]
                previous["u_range_px"][1] = round(max(previous["u_range_px"][1], high), 2)
                previous["measured_shift_px"] = round(
                    (previous["measured_shift_px"] * previous["length_px"] + shift * (high - low))
                    / (previous["length_px"] + max(1e-6, high - low)), 3
                )
                previous["length_px"] = round(previous["u_range_px"][1] - previous["u_range_px"][0], 2)
            else:
                merged.append({
                    "u_range_px": [round(low, 2), round(high, 2)],
                    "length_px": round(high - low, 2),
                    "measured_shift_px": round(float(shift), 3),
                })

        for region in merged:
            issue_number += 1
            u_center = float(np.mean(region["u_range_px"]))
            axis = np.asarray(fold["points"][-1], float) - np.asarray(fold["points"][0], float)
            axis /= max(np.hypot(axis[0], axis[1]), 1e-9)
            origin = np.asarray(fold["points"][0], float)
            representative = origin + axis * u_center
            truth = next((item for item in spec.get("phase_fixtures", [])
                          if str(item.get("fold_id")) == fid), None)
            expected_shift = float(truth.get("shift_px")) if truth else None
            shift_error = None if expected_shift is None else round(
                abs(region["measured_shift_px"] - expected_shift), 3
            )
            issues.append({
                "id": f"ISS-PHASE-{issue_number:03d}",
                "category": "phase_excess",
                "severity": "error" if abs(region["measured_shift_px"]) > config.phase_alignment_px else "warning",
                "case_id": spec["case_id"],
                "fold_id": fid,
                "panel_ids": panel_ids,
                "source_xy": [round(float(representative[0]), 3), round(float(representative[1]), 3)],
                "coordinate_space": "unfolded_pixel_geometry",
                "along_fold_u_px": round(u_center, 3),
                "region": region,
                "expected_fixture_shift_px": expected_shift,
                "shift_verification_error_px": shift_error,
                "threshold_px": config.phase_alignment_px,
                "message": f"{fid} 跨缝沿缝相位偏移约 {region['measured_shift_px']} px，"
                           f"超差阈值 {config.phase_alignment_px} px。",
                "recommended_action": "translate_pattern",
                "recommendation": "沿缝方向平移一侧图案，补偿向量约为 "
                                  f"{-region['measured_shift_px']:.1f} px（沿折线单位方向）。",
            })

        results.append({
            "fold_id": fid,
            "panel_ids": panel_ids,
            "sample_step_px": 1.0,
            "global_shift_px": round(global_shift, 3),
            "global_alignment_score": round(global_score, 6),
            "phase_error_count_px": int(sum(r["length_px"] for r in merged)),
            "excess_regions": merged,
            "blocks": blocks,
            "profiles": {
                "u": [round(float(v), 3) for v in u],
                "profile_a": [round(float(v), 6) for v in profile_a],
                "profile_b": [round(float(v), 6) for v in profile_b],
                "aligned_profile_b": [round(float(v), 6) for v in aligned_b],
                "residual": [round(float(v), 6) for v in residual],
            },
        })
    return issues, results


def detect_color_mask(pattern: np.ndarray, color_rgb: list[int], tolerance: int = 55) -> np.ndarray:
    target = np.asarray(color_rgb[:3], dtype=np.float64)
    distance = np.linalg.norm(pattern[:, :, :3].astype(np.float64) - target[None, None, :], axis=2)
    return distance <= float(tolerance)


def compute_key_position_checks(spec: dict[str, Any], geometry: GeometryResult,
                               pattern: np.ndarray,
                               panel_maps: dict[str, dict[str, Any]],
                               config: KernelConfig) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    issues: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    issue_number = 0
    key_tolerance = float(getattr(config, "key_offset_tolerance_px", 12.0))

    for anchor in spec.get("key_anchors", []):
        anchor_id = str(anchor["id"])
        zone_id = str(anchor["zone_id"])
        panel_id = str(anchor["panel_id"])
        panel = next((p for p in spec["panels"] if str(p["id"]) == panel_id), None)
        if panel is None:
            continue
        color_mask = detect_color_mask(pattern, anchor.get("color_rgb", [224, 49, 64]),
                                       int(anchor.get("color_tolerance", 55)))
        search_mask = color_mask & geometry.protection_masks[zone_id] & geometry.panel_masks[panel_id]
        detected_center = mask_center_geometric(search_mask)
        truth_center = tuple(float(v) for v in anchor["source_center"])
        if detected_center is None:
            detected_center = truth_center
            detection_confidence = 0.0
        else:
            detection_confidence = float(np.count_nonzero(search_mask))

        fold = next(f for f in spec["fold_lines"] if str(f["id"]) == str(panel["reference_fold_id"]))
        frame = fold_frame_for_panel(panel, fold)
        tw, th = int(panel["target_width"]), int(panel["target_height"])
        analytic_key_target, _ = source_point_to_target(frame, truth_center, tw, th)
        detected_key_target, _ = source_point_to_target(frame, detected_center, tw, th)

        face_protection_mask = geometry.protection_masks[zone_id] & geometry.panel_masks[panel_id]
        protection_center = mask_center_geometric(face_protection_mask)
        if protection_center is None:
            continue
        protection_target, _ = source_point_to_target(frame, protection_center, tw, th)
        offset_source = np.asarray(detected_center) - np.asarray(protection_center)
        offset_target = np.asarray(detected_key_target) - protection_target
        offset_norm = float(np.linalg.norm(offset_target))

        warped_key = resample_to_target(search_mask.astype(np.float64), frame, tw, th) >= 0.5
        mapped_pattern = panel_maps[panel_id]["pattern"]
        source_tolerance = int(anchor.get("color_tolerance", 55))
        mapped_color = detect_color_mask(
            mapped_pattern, anchor.get("color_rgb", [224, 49, 64]),
            source_tolerance + 35,
        )
        intersection = int(np.count_nonzero(warped_key & mapped_color))
        warped_count = int(np.count_nonzero(warped_key))
        retention = intersection / max(1, warped_count)

        check = {
            "anchor_id": anchor_id,
            "label": anchor.get("label", anchor_id),
            "zone_id": zone_id,
            "panel_id": panel_id,
            "truth_source_center": [round(truth_center[0], 3), round(truth_center[1], 3)],
            "detected_source_center": [round(detected_center[0], 3), round(detected_center[1], 3)],
            "detection_pixel_count": int(detection_confidence),
            "analytic_key_target_center": [round(float(analytic_key_target[0]), 3),
                                           round(float(analytic_key_target[1]), 3)],
            "detected_key_target_center": [round(float(detected_key_target[0]), 3),
                                            round(float(detected_key_target[1]), 3)],
            "protection_face_center_source": [round(protection_center[0], 3),
                                              round(protection_center[1], 3)],
            "protection_face_center_target": [round(float(protection_target[0]), 3),
                                              round(float(protection_target[1]), 3)],
            "key_to_protection_offset_target_px": [round(float(offset_target[0]), 3),
                                                   round(float(offset_target[1]), 3)],
            "key_to_protection_offset_norm_px": round(offset_norm, 3),
            "placement_tolerance_px": key_tolerance,
            "key_pattern_retention": round(float(retention), 4),
        }
        checks.append(check)
        offset_excess = offset_norm > key_tolerance
        retention_bad = retention < 0.85
        if offset_excess or retention_bad:
            issue_number += 1
            category = "displacement_excess" if offset_excess else "phase_excess"
            if offset_excess:
                message = (f"关键文字/标识 {anchor.get('label', anchor_id)} 相对保护区中心偏移 "
                           f"{offset_norm:.1f} px，折叠稿中已超过 {key_tolerance:.1f} px 容差。")
                recommendation = ("按目标稿偏移向量平移图案，使关键标识回到保护区中心；"
                                  "若标注必须保留原位，则缩小保护区并重新圈定实际关键图形。")
            else:
                message = (f"关键文字/标识 {anchor.get('label', anchor_id)} 映射后颜色/笔画保留度 "
                           f"{retention:.3f}，低于 0.85 保留阈值。")
                recommendation = "检查重采样过滤与目标尺寸缩放；必要时提高源图案分辨率或缩小保护区。"
            issues.append({
                "id": f"ISS-DISP-{issue_number:03d}",
                "category": category,
                "severity": "error",
                "case_id": spec["case_id"],
                "panel_id": panel_id,
                "zone_id": zone_id,
                "anchor_id": anchor_id,
                "source_xy": [round(detected_center[0], 3), round(detected_center[1], 3)],
                "target_xy": {panel_id: [round(float(detected_key_target[0]), 2),
                                           round(float(detected_key_target[1]), 2)]},
                "coordinate_space": "unfolded_pixel_geometry",
                "metric": check,
                "threshold": f"key-to-protection offset <= {key_tolerance} px; retention >= 0.85",
                "message": message,
                "recommended_action": "translate_pattern",
                "recommendation": recommendation,
            })
    return issues, checks


def build_adjustment_menu(spec: dict[str, Any], crossing_issues: list[dict[str, Any]],
                         phase_results: list[dict[str, Any]],
                         key_checks: list[dict[str, Any]],
                         seams_result: dict[str, Any]) -> list[dict[str, Any]]:
    menu: list[dict[str, Any]] = []
    cross = [item for item in crossing_issues if item["category"] == "protection_crossing"]
    if cross:
        first = cross[0]
        menu.append({
            "type": "move_seam",
            "title_zh": "移动接缝",
            "applies_to_issues": [item["id"] for item in cross
                                 if item["recommended_action"] == "move_seam"][:10],
            "action": "采用 DP 已验证不穿越保护区的接缝路径，或将折边/切线沿法线移出相交线段；输出中提供逐路径坐标与代价。",
            "evidence": {
                "fold_ids": sorted({item.get("fold_id") for item in cross if item.get("fold_id")}),
                "safe_seam_candidates": [
                    {"panel_id": pid,
                    "primary_orientation": data["primary_orientation"],
                    "path_start": data["selected"]["start"],
                    "path_end": data["selected"]["end"],
                    "total_cost": data["selected"]["total_cost"]}
                    for pid, data in seams_result["seams_by_panel"].items()
                ],
            },
        })
    phase_regions = [region for result in phase_results for region in result.get("excess_regions", [])]
    if phase_regions:
        shift = float(np.mean([region["measured_shift_px"] for region in phase_regions]))
        menu.append({
            "type": "translate_pattern",
            "title_zh": "平移图案",
            "applies_to_issues": [],
            "action": f"沿对应折线方向补偿约 {-shift:.1f} px 的相位偏移；保护区标注随关键图案一起平移，折线与刀模保持不变。",
            "evidence": {"mean_phase_shift_px": round(shift, 3),
                         "regions": phase_regions},
        })
    displaced = [check for check in key_checks
                 if check["key_to_protection_offset_norm_px"] > 12.0]
    if displaced or cross:
        menu.append({
            "type": "shrink_protection",
            "title_zh": "缩小保护区",
            "applies_to_issues": [item["id"] for item in cross
                                  if item["recommended_action"] == "shrink_protection"][:10],
            "action": "对压折角/贴折边保护区按实际关键图形内缩 8–16 px，或拆成两个随折面归属的子保护区；避免把整条折线包入保护区。",
            "evidence": {
                "displaced_keys": [{"anchor_id": item["anchor_id"],
                                    "offset_norm_px": item["key_to_protection_offset_norm_px"]}
                                   for item in displaced],
                "suggested_inset_px": 12,
            },
        })
    return menu


def build_diagnostics(spec: dict[str, Any], geometry: GeometryResult,
                      saliency_result: Any, seams_result: dict[str, Any],
                      panel_maps: dict[str, dict[str, Any]],
                      config: KernelConfig) -> dict[str, Any]:
    crossing_issues = compute_protection_crossing_issues(spec, geometry)
    phase_issues, phase_results = compute_phase_diagnostics(spec, geometry, saliency_result, config)
    key_issues, key_checks = compute_key_position_checks(
        spec, geometry, spec["_pattern"], panel_maps, config
    )
    seam_issues: list[dict[str, Any]] = []
    for pid, data in seams_result["seams_by_panel"].items():
        for orientation in ("vertical", "horizontal"):
            seam = data[orientation]
            if seam["status"] != "ok":
                seam_issues.append({
                    "id": f"ISS-SEAM-{pid}-{orientation}",
                    "category": "seam_failure",
                    "severity": "error",
                    "case_id": spec["case_id"],
                    "panel_id": pid,
                    "orientation": orientation,
                    "source_xy": None,
                    "message": seam["failure"]["reason"] if seam.get("failure") else "Seam search failed.",
                    "failure": seam.get("failure"),
                    "recommended_action": "move_seam",
                    "recommendation": "检查保护区是否形成全宽屏障，放宽搜索方向或调整保护区边界后重算。",
                })

    all_issues = crossing_issues + phase_issues + key_issues + seam_issues
    category_counts = {
        category: sum(1 for issue in all_issues if issue["category"] == category)
        for category in ISSUE_COLORS
    }
    menu = build_adjustment_menu(spec, crossing_issues, phase_results, key_checks, seams_result)
    return {
        "case_id": spec["case_id"],
        "issues": all_issues,
        "category_counts": category_counts,
        "phase_results": phase_results,
        "key_checks": key_checks,
        "adjustment_menu": menu,
        "seam_safety": {
            "all_dp_paths_avoid_protection": all(
                seam["validation"].get("protection_crossings", 0) == 0
                and seam["validation"].get("mask_violations", 0) == 0
                for data in seams_result["seams_by_panel"].values()
                for seam in (data["vertical"], data["horizontal"])
            ),
            "all_searches_successful": seams_result["all_successful"],
        },
    }
