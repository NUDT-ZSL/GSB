"""结构边缘偏移对照与伪彩/可见光边缘一致性偏差清单。

两套相互独立的核对：
1. 已知边缘段剖面法（基准来自生成器 ``edge_segments``）：沿每段密集采样
   点的法向取融合底图边缘响应剖面，亚像素找峰，得到相对标注理想边的
   有符号/绝对偏移、偏移方向；对朴素平均、未平滑权重、平滑后权重三种
   结果在同一位置测量，形成平滑前后对照，并按边缘段汇总。
2. 标注掩码核对法：从最终融合底图独立提取强边缘像素，只在标注边缘邻域
   带内找距标注掩码超过容差的融合边缘像素，用最近标注边缘点给出偏差
   坐标/方向/幅度并继承部件归属，避免把声学异常边界误计为结构偏差。
"""
from __future__ import annotations

from typing import Any, Dict, List, Sequence, Tuple

import numpy as np

from .config import FusionConfig
from .filters import gradient_magnitude, luminance, sample_bilinear
from .generator import EdgeSegment


def edge_response_from_rgb(fused_rgb01: np.ndarray, sigma: float) -> np.ndarray:
    return gradient_magnitude(luminance(fused_rgb01), blur_sigma=sigma)


def _segment_normals(segment: EdgeSegment) -> Tuple[np.ndarray, np.ndarray]:
    points = np.asarray(segment.points, dtype=np.float64)
    count = points.shape[0]
    tangent = np.empty_like(points)
    if count >= 2:
        tangent[0] = points[1] - points[0]
        tangent[-1] = points[-1] - points[-2]
    if count >= 3:
        tangent[1:-1] = points[2:] - points[:-2]
    lengths = np.hypot(tangent[:, 0], tangent[:, 1])
    lengths[lengths < 1e-12] = 1.0
    tangent /= lengths[:, None]
    normal = np.stack([-tangent[:, 1], tangent[:, 0]], axis=1)  # (nx, ny)
    return tangent, normal


def measure_segment_offsets(
    segments: Sequence[EdgeSegment],
    response: np.ndarray,
    config: FusionConfig,
    variant: str,
) -> List[Dict[str, Any]]:
    """在所有已知段的同一批采样位置上测量边缘峰偏移。"""
    half = int(config.edge_search_half)
    t_values = np.arange(-half, half + 1, dtype=np.float64)
    end_margin = int(config.edge_end_margin)
    records: List[Dict[str, Any]] = []

    for segment in segments:
        points = np.asarray(segment.points, dtype=np.float64)
        _, normal = _segment_normals(segment)
        count = points.shape[0]

        sample_x = points[:, 0:1] + t_values[None, :] * normal[:, 0:1]
        sample_y = points[:, 1:2] + t_values[None, :] * normal[:, 1:2]
        profiles = sample_bilinear(response, sample_x.ravel(), sample_y.ravel()).reshape(
            count, t_values.size
        )
        # 剖面轻度三点平滑，抑制响应图噪声造成的假峰
        padded = np.pad(profiles, ((0, 0), (1, 1)), mode="edge")
        profiles = 0.25 * padded[:, :-2] + 0.5 * padded[:, 1:-1] + 0.25 * padded[:, 2:]
        peak_index = np.argmax(profiles, axis=1)
        row_index = np.arange(count)
        peak_value = profiles[row_index, peak_index]

        lo_index = np.clip(peak_index - 1, 0, t_values.size - 1)
        hi_index = np.clip(peak_index + 1, 0, t_values.size - 1)
        r_lo = profiles[row_index, lo_index]
        r_mid = profiles[row_index, peak_index]
        r_hi = profiles[row_index, hi_index]
        denom = r_lo - 2.0 * r_mid + r_hi
        delta = 0.5 * (r_lo - r_hi) / np.where(np.abs(denom) > 1e-9, denom, -1e-9)
        delta = np.clip(delta, -1.0, 1.0)
        t_peak = t_values[peak_index] + delta

        shift_x = t_peak * normal[:, 0]
        shift_y = t_peak * normal[:, 1]
        magnitude = np.abs(t_peak)
        direction_x = np.where(magnitude > 1e-6, shift_x / np.maximum(magnitude, 1e-12), 0.0)
        direction_y = np.where(magnitude > 1e-6, shift_y / np.maximum(magnitude, 1e-12), 0.0)
        at_boundary = (peak_index == 0) | (peak_index == t_values.size - 1)

        for i in range(count):
            at_endpoint = bool(i < end_margin or i >= count - end_margin)
            records.append({
                "variant": variant,
                "component_id": segment.component_id,
                "component_name": segment.component_name,
                "segment_id": segment.segment_id,
                "segment_name": segment.segment_name,
                "sample_index": int(i),
                "annot_x": float(points[i, 0]),
                "annot_y": float(points[i, 1]),
                "fused_x": float(points[i, 0] + shift_x[i]),
                "fused_y": float(points[i, 1] + shift_y[i]),
                "dx": float(shift_x[i]),
                "dy": float(shift_y[i]),
                "signed_offset_px": float(t_peak[i]),
                "magnitude_px": float(magnitude[i]),
                "direction_x": float(direction_x[i]),
                "direction_y": float(direction_y[i]),
                "peak_response": float(peak_value[i]),
                "peak_at_search_boundary": bool(at_boundary[i]),
                "resolved": bool(not at_boundary[i]),
                "at_segment_endpoint": at_endpoint,
                "within_tolerance": bool(magnitude[i] <= config.edge_tol_px),
            })
    return records


def summarize_records(records: Sequence[Dict[str, Any]]) -> Dict[str, float]:
    """偏移统计。

    主统计只使用“可定位的段内采样点”：排除搜索边界锁峰（剖面最大值落在
    窗口边缘，多为拐角/邻近垂直边干扰）与段端点（拐角处法向剖面与相邻
    边脊平行，几何上歧义）。同时返回全量计数与不可定位比例，保证透明度。
    """
    total = len(records)
    if total == 0:
        return {"count": 0, "eligible_count": 0, "unresolved_ratio": 0.0}
    eligible = [
        r for r in records
        if r.get("resolved", True) and not r.get("at_segment_endpoint", False)
    ]
    boundary_count = sum(1 for r in records if r.get("peak_at_search_boundary", False))
    endpoint_count = sum(1 for r in records if r.get("at_segment_endpoint", False))
    unresolved = [r for r in records if not r.get("resolved", True)]
    magnitudes = np.array([r["magnitude_px"] for r in eligible], dtype=np.float64)
    all_magnitudes = np.array([r["magnitude_px"] for r in records], dtype=np.float64)
    if magnitudes.size == 0:
        return {
            "count": int(total), "eligible_count": 0,
            "boundary_peak_count": int(boundary_count),
            "endpoint_count": int(endpoint_count),
            "unresolved_count": int(len(unresolved)),
            "unresolved_ratio": float(len(unresolved) / total),
            "all_mean_abs_offset_px": float(all_magnitudes.mean()),
        }
    return {
        "count": int(magnitudes.size),
        "total_count": int(total),
        "eligible_count": int(magnitudes.size),
        "boundary_peak_count": int(boundary_count),
        "endpoint_count": int(endpoint_count),
        "unresolved_count": int(len(unresolved)),
        "unresolved_ratio": round(float(len(unresolved) / total), 4),
        "mean_abs_offset_px": float(magnitudes.mean()),
        "median_abs_offset_px": float(np.median(magnitudes)),
        "p95_abs_offset_px": float(np.percentile(magnitudes, 95)),
        "max_abs_offset_px": float(magnitudes.max()),
        "within_tolerance_ratio": float(np.mean(magnitudes <= 2.0)),
        "all_mean_abs_offset_px": float(all_magnitudes.mean()),
        "all_p95_abs_offset_px": float(np.percentile(all_magnitudes, 95)),
        "all_max_abs_offset_px": float(all_magnitudes.max()),
    }


def segment_comparison_table(
    segments: Sequence[EdgeSegment],
    records_by_variant: Dict[str, List[Dict[str, Any]]],
    config: FusionConfig,
) -> List[Dict[str, Any]]:
    """按边缘段汇总各变体偏移，并给出平滑前后对照与改善量。"""
    index: Dict[Tuple[str, int], Dict[str, Dict[str, float]]] = {}
    for variant, records in records_by_variant.items():
        for record in records:
            key = (record["segment_id"], record["sample_index"])
            index.setdefault(key, {})[variant] = record

    table: List[Dict[str, Any]] = []
    for segment in segments:
        row: Dict[str, Any] = {
            "component_id": segment.component_id,
            "component_name": segment.component_name,
            "segment_id": segment.segment_id,
            "segment_name": segment.segment_name,
            "sample_points": int(segment.points.shape[0]),
        }
        for variant, records in records_by_variant.items():
            seg_records = [r for r in records if r["segment_id"] == segment.segment_id]
            stats = summarize_records(seg_records)
            prefix = {
                "naive_avg": "naive",
                "raw_weights": "raw",
                "smooth_weights": "smooth",
            }.get(variant, variant)
            row[f"{prefix}_mean_abs_px"] = round(stats.get("mean_abs_offset_px", 0.0), 4)
            row[f"{prefix}_p95_abs_px"] = round(stats.get("p95_abs_offset_px", 0.0), 4)
            row[f"{prefix}_max_abs_px"] = round(stats.get("max_abs_offset_px", 0.0), 4)
            row[f"{prefix}_within_ratio"] = round(stats.get("within_tolerance_ratio", 0.0), 4)
        if "raw_mean_abs_px" in row and "smooth_mean_abs_px" in row:
            row["smoothing_improvement_px"] = round(
                row["raw_mean_abs_px"] - row["smooth_mean_abs_px"], 4
            )
        # 段级判定以“像素容差”为准：稳健 P95 不超过 P95 容差，且容差内
        # 采样比例 ≥ 95%（均值作为整体验收指标单独考核）。
        row["passes_segment_tol"] = bool(
            row.get("smooth_p95_abs_px", 9e9) <= config.edge_p95_tol_px
            and row.get("smooth_within_ratio", 0.0) >= 0.95
        )
        table.append(row)
    return table


def build_deviation_groups(
    smooth_records: Sequence[Dict[str, Any]],
    config: FusionConfig,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """筛选超过报告阈值的偏差记录，并按设施结构部件归组。"""
    reported = [
        dict(r, is_reported_deviation=bool(r["magnitude_px"] >= config.deviation_report_min_px),
             is_out_of_tolerance=bool(r["magnitude_px"] > config.edge_tol_px))
        for r in smooth_records
        if r["magnitude_px"] >= config.deviation_report_min_px
    ]
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for record in reported:
        groups.setdefault(record["component_id"], []).append(record)

    grouped: Dict[str, Any] = {}
    group_rows: List[Dict[str, Any]] = []
    component_names = {r["component_id"]: r["component_name"] for r in smooth_records}
    for component_id, items in sorted(groups.items()):
        magnitudes = np.array([r["magnitude_px"] for r in items])
        out_of_tol = [r for r in items if r["is_out_of_tolerance"]]
        grouped[component_id] = {
            "component_id": component_id,
            "component_name": component_names.get(component_id, component_id),
            "deviation_points": len(items),
            "mean_magnitude_px": float(magnitudes.mean()),
            "max_magnitude_px": float(magnitudes.max()),
            "out_of_tolerance_points": len(out_of_tol),
            "records": items,
        }
        group_rows.append({
            "component_id": component_id,
            "component_name": component_names.get(component_id, component_id),
            "deviation_points": len(items),
            "mean_magnitude_px": round(float(magnitudes.mean()), 4),
            "max_magnitude_px": round(float(magnitudes.max()), 4),
            "out_of_tolerance_points": len(out_of_tol),
        })
    return reported, {"groups": grouped, "group_rows": group_rows}


def _nearest_query(
    query_xy: np.ndarray, target_xy: np.ndarray, chunk: int = 4096
) -> Tuple[np.ndarray, np.ndarray]:
    """查询点到目标点集的最近距离与索引（分块广播，避免大矩阵）。"""
    distances = np.empty(query_xy.shape[0], dtype=np.float64)
    indices = np.empty(query_xy.shape[0], dtype=np.int64)
    for start in range(0, query_xy.shape[0], chunk):
        q = query_xy[start:start + chunk]
        diff = q[:, None, :] - target_xy[None, :, :]
        dist = np.hypot(diff[:, :, 0], diff[:, :, 1])
        idx = np.argmin(dist, axis=1)
        distances[start:start + q.shape[0]] = dist[np.arange(q.shape[0]), idx]
        indices[start:start + q.shape[0]] = idx
    return distances, indices


def mask_cross_check(
    fused_rgb01: np.ndarray,
    edge_mask: np.ndarray,
    segments: Sequence[EdgeSegment],
    config: FusionConfig,
) -> Dict[str, Any]:
    """独立掩码核对：提取融合边缘并与人工标注掩码比对。"""
    response = edge_response_from_rgb(fused_rgb01, config.edge_response_sigma)
    band = _dilate_bool(edge_mask, config.mask_band_radius)
    positive = response[response > 1e-6]
    threshold = max(0.035, float(np.percentile(positive, 90)) if positive.size else 0.035)
    dense_edge = band & (response >= threshold)
    # 3×3 非极大抑制得到单像素脊线，用于偏差像素计数
    padded_response = np.pad(response, 1, mode="constant", constant_values=-np.inf)
    ridge = np.ones_like(response, dtype=bool)
    for dy in range(3):
        for dx in range(3):
            if dy == 1 and dx == 1:
                continue
            neighbor = padded_response[dy:dy + response.shape[0], dx:dx + response.shape[1]]
            ridge &= response >= neighbor - 1e-12
    candidate = dense_edge & ridge

    annot_yx = np.argwhere(edge_mask)  # (N,2) = (y,x)
    annot_xy = annot_yx[:, ::-1].astype(np.float64)  # (x,y)
    cand_yx = np.argwhere(candidate)
    cand_xy = cand_yx[:, ::-1].astype(np.float64)

    if cand_xy.shape[0] == 0 or annot_xy.shape[0] == 0:
        return {"candidate_edge_pixels": int(cand_xy.shape[0]), "mask_deviations": [],
                "annotation_coverage": 0.0, "threshold": threshold}

    dist_to_annot, nearest_idx = _nearest_query(cand_xy, annot_xy)
    far_mask = dist_to_annot > config.mask_match_tol_px

    # 标注边缘像素 -> 最近已知段采样点 -> 部件归属
    segment_pool_xy = np.concatenate([np.asarray(seg.points) for seg in segments], axis=0)
    segment_pool_component = np.concatenate([
        np.full(seg.points.shape[0], seg.component_id, dtype=object) for seg in segments
    ])
    _, seg_idx = _nearest_query(annot_xy, segment_pool_xy)
    annot_component = segment_pool_component[seg_idx]

    deviations: List[Dict[str, Any]] = []
    for i in np.nonzero(far_mask)[0]:
        target = annot_xy[nearest_idx[i]]
        query = cand_xy[i]
        shift = query - target  # (dx, dy)，由标注指向融合边缘
        magnitude = float(np.hypot(shift[0], shift[1]))
        deviations.append({
            "x": float(query[0]), "y": float(query[1]),
            "annot_x": float(target[0]), "annot_y": float(target[1]),
            "dx": float(shift[0]), "dy": float(shift[1]),
            "magnitude_px": magnitude,
            "direction_x": float(shift[0] / max(magnitude, 1e-12)),
            "direction_y": float(shift[1] / max(magnitude, 1e-12)),
            "component_id": str(annot_component[nearest_idx[i]]),
        })

    # 标注边缘覆盖率：标注像素在容差内存在融合候选
    dense_yx = np.argwhere(dense_edge)
    dense_xy = dense_yx[:, ::-1].astype(np.float64)
    dist_annot_to_cand, _ = _nearest_query(annot_xy, dense_xy)
    coverage = float(np.mean(dist_annot_to_cand <= config.mask_match_tol_px))

    return {
        "response_threshold": float(threshold),
        "candidate_edge_pixels": int(cand_xy.shape[0]),
        "dense_edge_pixels": int(dense_xy.shape[0]),
        "band_pixels": int(band.sum()),
        "mask_deviation_count": int(len(deviations)),
        "mask_deviations": deviations,
        "annotation_coverage_within_tol": coverage,
        "match_tol_px": config.mask_match_tol_px,
    }


def _dilate_bool(mask: np.ndarray, radius: int) -> np.ndarray:
    from .filters import dilate_mask
    return dilate_mask(mask, radius)


def deviation_positions_match_mask(
    deviation_records: Sequence[Dict[str, Any]],
    edge_mask: np.ndarray,
    match_tol_px: float = 1.5,
) -> Dict[str, Any]:
    """核验偏差清单中每条记录的标注锚点确实落在人工标注边缘掩码上。

    记录坐标取剖面锚点（生成器已知边缘位置）；这里用独立栅格掩码复核，
    保证“偏差清单像素位置与标注边缘不一致处吻合”不是自说自话。
    """
    if not deviation_records:
        return {"checked": 0, "max_distance_px": 0.0, "mismatch_count": 0, "all_match": True}
    annot_yx = np.argwhere(edge_mask)
    annot_xy = annot_yx[:, ::-1].astype(np.float64)
    anchors = np.array([[r["annot_x"], r["annot_y"]] for r in deviation_records], dtype=np.float64)
    distances, _ = _nearest_query(anchors, annot_xy)
    mismatches = [
        {
            "segment_id": r["segment_id"],
            "annot_x": r["annot_x"],
            "annot_y": r["annot_y"],
            "distance_to_mask_px": round(float(d), 4),
        }
        for r, d in zip(deviation_records, distances)
        if d > match_tol_px
    ]
    return {
        "checked": int(len(deviation_records)),
        "max_distance_px": round(float(distances.max()), 4),
        "mean_distance_px": round(float(distances.mean()), 4),
        "match_tol_px": match_tol_px,
        "mismatch_count": int(len(mismatches)),
        "mismatches": mismatches,
        "all_match": bool(len(mismatches) == 0),
    }
