"""Cluster text components into curved rows and fit quadratic baselines.

Stage 2 (business requirement 2).  A left-to-right sweep assigns components to
tracked curved clusters using point-to-curve distance and arc continuity.
A resolution pass then:
  * merges adjacent fragments of one over-split row when a joint quadratic fit
    has low residual;
  * splits an over-merged cluster when two low-residual sub-curves exist;
  * keeps a single line across a curvature-mutation zone when the two pieces
    stay contiguous and tangent-continuous (records the trigger component
    ids);
  * records very close but correctly separated line pairs.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .geometry import Curve, fit_quadratic, fit_quadratic_robust


@dataclass
class LineRuntime:
    line_index: int = 0
    line_id: str = ""
    member_ids: list = field(default_factory=list)
    fit: dict = field(default_factory=dict)
    bbox: list = field(default_factory=lambda: [0, 0, 0, 0])
    chars: list = field(default_factory=list)
    design_line_id: str | None = None
    alignment: list = field(default_factory=list)
    seg_segments: list = field(default_factory=list)

    def centroid_points(self, comp_by_id):
        return np.array([comp_by_id[cid].centroid for cid in self.member_ids],
                        dtype=float)


def fit_curve(points):
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    if len(pts) >= 3:
        if len(pts) >= 4:
            return fit_quadratic_robust(pts)
        return fit_quadratic(pts)
    if len(pts) == 2:
        p0, p2 = pts[0], pts[1]
        p1 = 0.5 * (p0 + p2)
        curve = Curve([[p0, p1, p2]])
        if abs(p2[0] - p0[0]) > 1e-6:
            slope = (p2[1] - p0[1]) / (p2[0] - p0[0])
            intercept = p0[1] - slope * p0[0]
            coeffs = [0.0, float(slope), float(intercept)]
        else:
            coeffs = [0.0, 0.0, float(p0[1])]
        return {
            "coeffs": coeffs,
            "x_range": [float(min(p0[0], p2[0])), float(max(p0[0], p2[0]))],
            "control_points": [[float(p0[0]), float(p0[1])],
                               [float(p1[0]), float(p1[1])],
                               [float(p2[0]), float(p2[1])]],
            "curve": curve,
            "residual_rms": 0.0,
            "residual_max": 0.0,
        }
    point = pts[0] if len(pts) == 1 else np.array([0.0, 0.0])
    curve = Curve([[point, point + np.array([1.0, 0.0]),
                    point + np.array([2.0, 0.0])]])
    return {
        "coeffs": [0.0, 0.0, float(point[1])],
        "x_range": [float(point[0]), float(point[0] + 2.0)],
        "control_points": [[float(point[0]), float(point[1])],
                           [float(point[0] + 1.0), float(point[1])],
                           [float(point[0] + 2.0), float(point[1])]],
        "curve": curve,
        "residual_rms": 0.0,
        "residual_max": 0.0,
    }


def curve_point_distance(curve, point):
    point = np.asarray(point, dtype=float)
    _, _, idx = curve.nearest(point[None, :])
    return float(np.linalg.norm(point - curve.pts[idx[0]]))


def estimate_font_size(text_components):
    char_like = [c for c in text_components if c.area >= 60 and c.width >= 12]
    pool = char_like or text_components
    heights = sorted(float(c.height) for c in pool)
    if not heights:
        return 44.0
    upper = heights[max(0, len(heights) // 3):]
    median_height = float(np.median(upper))
    return max(20.0, median_height / 0.82)


def _component_centroid(comp):
    return np.asarray(comp.centroid, dtype=float)


def cluster_lines(components, cfg):
    """Greedy x-sweep curve tracking with predictive normal assignment.

    Components are swept left-to-right.  For each active track the fitted
    parabola is extrapolated to the candidate x; assignment uses the local
    normal residual plus an along-continuity x-gap check.  This keeps
    consecutive chars of a curved row in one track while parallel rows that
    are only a few tens of pixels apart stay distinct.
    """
    text_comps = [c for c in components if c.classification == "text"]
    text_comps.sort(key=lambda c: (c.centroid[0], c.centroid[1]))
    font_est = estimate_font_size(text_comps)
    normal_tol = max(float(cfg.get("normal_tol_min", 13.0)),
                     float(cfg.get("normal_tol_ratio", 0.40)) * font_est)
    char_like = [c for c in text_comps if c.area >= 60 and c.width >= 12]
    width_pool = [c.width for c in char_like] or [c.width for c in text_comps]
    pitch_est = float(np.median(width_pool)) * 1.25 if width_pool else 40.0
    x_gap_tol = max(34.0, 1.7 * pitch_est)

    clusters = []
    for comp in text_comps:
        center = _component_centroid(comp)
        best = None
        best_residual = float("inf")
        for cluster in clusters:
            max_x = max(_component_centroid(c)[0] for c in cluster["comps"])
            dx = center[0] - max_x
            if dx > x_gap_tol:
                continue
            fit = cluster["fit"]
            a, b, c = fit["coeffs"]
            x_c = center[0]
            y_pred = a * x_c * x_c + b * x_c + c
            slope = 2.0 * a * x_c + b
            normal_residual = abs(center[1] - y_pred) / np.sqrt(1.0 + slope * slope)
            if normal_residual < best_residual:
                best_residual = normal_residual
                best = cluster
        if best is not None and best_residual <= normal_tol:
            best["comps"].append(comp)
            best["ids"].append(comp.cid)
            best["fit"] = fit_curve([_component_centroid(c) for c in best["comps"]])
        else:
            clusters.append({
                "ids": [comp.cid],
                "comps": [comp],
                "fit": fit_curve([center]),
            })
    return clusters, font_est, normal_tol


def _closest_cross_pair(ids_a, ids_b, comp_by_id):
    best = None
    best_dist = float("inf")
    for id_a in ids_a:
        pa = np.asarray(comp_by_id[id_a].centroid, dtype=float)
        for id_b in ids_b:
            pb = np.asarray(comp_by_id[id_b].centroid, dtype=float)
            dist = float(np.linalg.norm(pa - pb))
            if dist < best_dist:
                best_dist = dist
                best = (id_a, id_b, dist, pa, pb)
    return best


def _residual_stats(line, comp_by_id):
    pts = line.centroid_points(comp_by_id)
    if len(pts) == 0:
        return 0.0, 0.0, np.array([]), np.array([])
    s, d, _ = line.fit["curve"].nearest(pts)
    return line.fit["residual_rms"], line.fit["residual_max"], s, d


def _tangent_angle(curve, arc):
    _, tangent, _ = curve.frame_at_arc(float(np.clip(arc, 0, curve.length)))
    return float(np.degrees(np.arctan2(tangent[1], tangent[0])))


def _angle_diff(a, b):
    diff = abs(a - b) % 360.0
    return min(diff, 360.0 - diff)


def resolve_lines(raw_clusters, comp_by_id, cfg, font_est):
    """Merge/split/curvature decisions. Returns (LineRuntime list, log)."""
    decisions = []
    lines = [
        LineRuntime(member_ids=list(cluster["ids"]),
                    fit=cluster["fit"],
                    bbox=_union_bbox(cluster["comps"]))
        for cluster in raw_clusters
    ]
    pitch = float(np.median([
        comp_by_id[cid].width for line in lines for cid in line.member_ids
    ])) if any(line.member_ids for line in lines) else 40.0

    # ---- Merge pass: adjacent fragments of one row -----------------------
    merge_rms_tol = float(cfg.get("merge_rms_tol", 6.0))
    merge_arc_gap = max(28.0, 1.4 * pitch)
    merge_close_max = max(55.0, 1.8 * pitch)
    merged = True
    while merged and len(lines) > 1:
        merged = False
        best_pair = None
        best_score = None
        for i in range(len(lines)):
            for j in range(i + 1, len(lines)):
                a, b = lines[i], lines[j]
                ax = [comp_by_id[c].centroid[0] for c in a.member_ids]
                bx = [comp_by_id[c].centroid[0] for c in b.member_ids]
                x_gap = max(0.0, max(min(ax), min(bx)) - min(max(ax), max(bx)))
                if x_gap > merge_arc_gap:
                    continue
                all_pts = a.centroid_points(comp_by_id).tolist() + \
                    b.centroid_points(comp_by_id).tolist()
                union_fit = fit_curve(all_pts)
                close = _closest_cross_pair(a.member_ids, b.member_ids, comp_by_id)
                close_dist = close[2] if close else float("inf")
                if (union_fit["residual_rms"] <= merge_rms_tol
                        and close_dist <= merge_close_max):
                    score = union_fit["residual_rms"]
                    if best_score is None or score < best_score:
                        best_score = score
                        best_pair = (i, j, union_fit, close, x_gap)
        if best_pair is not None:
            i, j, union_fit, close, x_gap = best_pair
            a, b = lines[i], lines[j]
            decisions.append({
                "decision": "merge_clusters",
                "trigger_component_ids": [close[0], close[1]],
                "merged_cluster_sizes": [len(a.member_ids), len(b.member_ids)],
                "x_gap_px": round(x_gap, 3),
                "closest_spacing_px": round(close[2], 3),
                "union_residual_rms": round(union_fit["residual_rms"], 3),
                "reason": "相邻弧段、接点邻近且合并后二次拟合残差低于阈值",
            })
            a.member_ids = a.member_ids + b.member_ids
            a.fit = union_fit
            a.bbox = _union_bbox([comp_by_id[c] for c in a.member_ids])
            del lines[j]
            merged = True

    # ---- Split / curvature-mutation pass --------------------------------
    split_rms = float(cfg.get("fit_split_rms", 6.5))
    split_max = float(cfg.get("fit_split_max_residual", 14.0))
    piece_rms = float(cfg.get("split_piece_rms", 4.5))
    junction_tol = float(cfg.get("junction_dist_tol", 11.0))
    angle_tol = float(cfg.get("junction_angle_tol_deg", 38.0))
    min_line_gap = float(cfg.get("min_line_gap_px", 16.0))

    curvature_log_floor = float(cfg.get("curvature_scan_rms", 1.8))
    junction_max_spacing = float(cfg.get("junction_max_spacing_px", 70.0))
    core_min_area = int(cfg.get("core_component_min_area", 60))
    final_lines = []
    for line in lines:
        rms, max_res, s_arr, d_arr = _residual_stats(line, comp_by_id)
        order = np.argsort(s_arr)
        ordered_ids = [line.member_ids[int(k)] for k in order]
        ordered_d = [float(d_arr[int(k)]) for k in order]
        # Baseline decisions use character-core components only; small detached
        # fragments (e.g. broken-stroke tips) still feed pixel segmentation
        # via line.member_ids but must not distort the row fit/split decision.
        core_ids = [cid for cid in ordered_ids
                    if comp_by_id[cid].area >= core_min_area]
        analysis_ids = core_ids if len(core_ids) >= 4 else ordered_ids
        core_fit = fit_curve([comp_by_id[c].centroid for c in analysis_ids])
        gate_rms = float(core_fit["residual_rms"])
        gate_max = float(core_fit["residual_max"])
        high_residual = gate_rms > split_rms or gate_max > split_max

        best_cut = _best_arc_cut(analysis_ids, comp_by_id, gate_rms,
                                 piece_rms, pitch)
        continuous = (
            best_cut is not None
            and best_cut["combined_rms"] <= piece_rms
            and best_cut["improvement"] >= 0.35
            and best_cut["boundary_dist"] <= junction_max_spacing
            and best_cut["angle_diff"] <= angle_tol
        )

        # Curvature mutation inside one continuous row: keep the line and
        # attach the two piece fits so character cutting follows the bend.
        if continuous and (high_residual or gate_rms >= curvature_log_floor):
            cut = best_cut["cut"]
            trigger = [analysis_ids[cut - 1], analysis_ids[cut]]
            top_residual_ids = [
                analysis_ids[int(k)]
                for k in np.argsort(np.abs(d_arr))[::-1][:3]
            ]
            line.seg_segments = [best_cut["left_fit"], best_cut["right_fit"]]
            decisions.append({
                "decision": "curvature_mutation_kept_single_line",
                "trigger_component_ids": trigger,
                "top_residual_component_ids": top_residual_ids,
                "residual_rms_before": round(gate_rms, 3),
                "residual_max_before": round(gate_max, 3),
                "piecewise_combined_rms": round(best_cut["combined_rms"], 3),
                "junction_spacing_px": round(best_cut["boundary_dist"], 3),
                "junction_tangent_angle_deg": round(best_cut["angle_diff"], 3),
                "reason": ("曲率突变但两段沿弧连续、接点间距与切向一致，"
                           "判定为同一弯曲行，不拆分，并启用分段曲线切字"),
            })
            final_lines.append(line)
            continue

        if not high_residual:
            final_lines.append(line)
            continue

        # Normal-bimodal split: one cluster actually containing two close rows.
        bimodal = _try_normal_split(line, ordered_ids, ordered_d, comp_by_id,
                                     piece_rms, min_line_gap)
        if bimodal is not None:
            ids_a, ids_b, fit_a, fit_b, trigger, spacing = bimodal
            decisions.append({
                "decision": "split_overmerged_lines",
                "trigger_component_ids": trigger,
                "min_interline_spacing_px": round(spacing, 3),
                "subfit_residual_rms": [round(fit_a["residual_rms"], 3),
                                        round(fit_b["residual_rms"], 3)],
                "reason": "法向残差呈双峰且两条子曲线各自低残差，拆为两行",
            })
            final_lines.append(LineRuntime(
                member_ids=ids_a, fit=fit_a,
                bbox=_union_bbox([comp_by_id[c] for c in ids_a])))
            final_lines.append(LineRuntime(
                member_ids=ids_b, fit=fit_b,
                bbox=_union_bbox([comp_by_id[c] for c in ids_b])))
            continue

        junction_discontinuous = (
            best_cut is not None
            and (best_cut["boundary_dist"] > junction_max_spacing
                 or best_cut["angle_diff"] > angle_tol)
        )
        if (best_cut is not None and best_cut["combined_rms"] <= piece_rms
                and junction_discontinuous):
            cut = best_cut["cut"]
            ids_a = analysis_ids[:cut]
            ids_b = analysis_ids[cut:]
            decisions.append({
                "decision": "split_along_arc",
                "trigger_component_ids": [analysis_ids[cut - 1], analysis_ids[cut]],
                "residual_rms_before": round(gate_rms, 3),
                "piecewise_combined_rms": round(best_cut["combined_rms"], 3),
                "junction_spacing_px": round(best_cut["boundary_dist"], 3),
                "junction_tangent_angle_deg": round(best_cut["angle_diff"], 3),
                "reason": "高残差可沿阅读方向拆为两条独立低残差曲线",
            })
            final_lines.append(LineRuntime(
                member_ids=ids_a, fit=best_cut["left_fit"],
                bbox=_union_bbox([comp_by_id[c] for c in ids_a])))
            final_lines.append(LineRuntime(
                member_ids=ids_b, fit=best_cut["right_fit"],
                bbox=_union_bbox([comp_by_id[c] for c in ids_b])))
        else:
            decisions.append({
                "decision": "high_residual_line_retained",
                "trigger_component_ids": [
                    analysis_ids[int(k)]
                    for k in np.argsort(np.abs(d_arr))[::-1][:2]
                ],
                "residual_rms": round(gate_rms, 3),
                "residual_max": round(gate_max, 3),
                "reason": "残差偏高但未满足任何可靠拆分条件，保留单行",
            })
            final_lines.append(line)

    # ---- Tight-pair documentation ----------------------------------------
    tight_warn = max(38.0, 1.0 * font_est)
    for i in range(len(final_lines)):
        for j in range(i + 1, len(final_lines)):
            arcs_a, pts_a = final_lines[i].fit["curve"].sample_arcs(
                max(8, int(final_lines[i].fit["curve"].length / 3.0)))
            _, pts_b = final_lines[j].fit["curve"].sample_arcs(
                max(8, int(final_lines[j].fit["curve"].length / 3.0)))
            dists = np.linalg.norm(pts_a[:, None, :] - pts_b[None, :, :], axis=2)
            min_dist = float(dists.min())
            if min_dist <= tight_warn:
                ia, ib = np.unravel_index(int(np.argmin(dists)), dists.shape)
                close = _closest_cross_pair(
                    final_lines[i].member_ids, final_lines[j].member_ids, comp_by_id)
                decisions.append({
                    "decision": "tight_lines_kept_separate",
                    "trigger_component_ids": [close[0], close[1]] if close else [],
                    "line_member_indices": [i + 1, j + 1],
                    "min_curve_spacing_px": round(min_dist, 3),
                    "reason": "行距极小但两次聚类各自成线、拟合残差独立，未合并",
                })

    # Reading order: top-to-bottom by centroid y, then left-to-right.
    final_lines.sort(key=lambda ln: (
        float(np.mean([comp_by_id[c].centroid[1] for c in ln.member_ids])),
        float(np.min([comp_by_id[c].centroid[0] for c in ln.member_ids])),
    ))
    for index, line in enumerate(final_lines, start=1):
        line.line_index = index
        line.line_id = f"line_{index:02d}"
    return final_lines, decisions


def _best_arc_cut(ordered_ids, comp_by_id, rms_before, piece_rms, pitch):
    """Search along-arc cut positions; return the best piecewise fit candidate."""
    best_cut = None
    for cut in range(1, len(ordered_ids)):
        left_ids = ordered_ids[:cut]
        right_ids = ordered_ids[cut:]
        if len(left_ids) < 2 or len(right_ids) < 2:
            continue
        left_fit = fit_curve([comp_by_id[c].centroid for c in left_ids])
        right_fit = fit_curve([comp_by_id[c].centroid for c in right_ids])
        combined = (
            left_fit["residual_rms"] ** 2 * len(left_ids)
            + right_fit["residual_rms"] ** 2 * len(right_ids)
        ) / len(ordered_ids)
        combined_rms = float(np.sqrt(max(combined, 0.0)))
        improvement = 1.0 - combined_rms / max(rms_before, 1e-6)
        boundary_dist = float(np.linalg.norm(
            np.asarray(comp_by_id[ordered_ids[cut - 1]].centroid)
            - np.asarray(comp_by_id[ordered_ids[cut]].centroid)))
        angle_left = _tangent_angle(left_fit["curve"], left_fit["curve"].length)
        angle_right = _tangent_angle(right_fit["curve"], 0.0)
        angle_diff = _angle_diff(angle_left, angle_right)
        candidate = {
            "cut": cut, "combined_rms": combined_rms,
            "improvement": improvement, "boundary_dist": boundary_dist,
            "angle_diff": angle_diff, "left_fit": left_fit,
            "right_fit": right_fit,
        }
        if best_cut is None or combined_rms < best_cut["combined_rms"]:
            best_cut = candidate
    return best_cut


def _try_normal_split(line, ordered_ids, ordered_d, comp_by_id, piece_rms,
                     min_line_gap):
    values = np.asarray(ordered_d, dtype=float)
    if len(values) < 4:
        return None
    order = np.argsort(values)
    sorted_ids = [ordered_ids[int(k)] for k in order]
    sorted_d = values[order]
    best = None
    for cut in range(2, len(sorted_ids) - 1):
        ids_a = sorted_ids[:cut]
        ids_b = sorted_ids[cut:]
        mean_sep = float(np.mean(sorted_d[cut:]) - np.mean(sorted_d[:cut]))
        if mean_sep < min_line_gap:
            continue
        fit_a = fit_curve([comp_by_id[c].centroid for c in ids_a])
        fit_b = fit_curve([comp_by_id[c].centroid for c in ids_b])
        if fit_a["residual_rms"] > piece_rms or fit_b["residual_rms"] > piece_rms:
            continue
        s_a, _, _ = fit_a["curve"].nearest(
            np.array([comp_by_id[c].centroid for c in ids_a]))
        s_b, _, _ = fit_b["curve"].nearest(
            np.array([comp_by_id[c].centroid for c in ids_b]))
        overlap = min(s_a.max(), s_b.max()) - max(s_a.min(), s_b.min())
        if overlap < 0.4 * min(s_a.ptp(), s_b.ptp()):
            continue
        close = _closest_cross_pair(ids_a, ids_b, comp_by_id)
        score = fit_a["residual_rms"] + fit_b["residual_rms"]
        if best is None or score < best[0]:
            best = (score, ids_a, ids_b, fit_a, fit_b, close[2],
                    [close[0], close[1]])
    if best is None:
        return None
    _, ids_a, ids_b, fit_a, fit_b, spacing, trigger = best
    return ids_a, ids_b, fit_a, fit_b, trigger, spacing


def _union_bbox(comps):
    if not comps:
        return [0, 0, 0, 0]
    x0 = min(c.bbox[0] for c in comps)
    y0 = min(c.bbox[1] for c in comps)
    x1 = max(c.bbox[2] for c in comps)
    y1 = max(c.bbox[3] for c in comps)
    return [int(x0), int(y0), int(x1), int(y1)]


def cluster_and_resolve(extraction, cfg):
    comp_by_id = extraction.by_id()
    raw_clusters, font_est, normal_tol = cluster_lines(extraction.components, cfg)
    lines, decisions = resolve_lines(raw_clusters, comp_by_id, cfg, font_est)
    meta = {"font_size_estimate": round(font_est, 3),
            "normal_tolerance_px": round(normal_tol, 3),
            "raw_cluster_count": len(raw_clusters)}
    return lines, decisions, meta
