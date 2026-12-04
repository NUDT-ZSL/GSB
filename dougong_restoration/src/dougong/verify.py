"""解析参考法线核对（要求 7）与接缝交叉标注。"""
from __future__ import annotations

from typing import Any

import numpy as np

from . import config
from .normals import angle_errors_deg


def reference_error_table(scene, smooth_by_comp: dict,
                          tol_deg: float = config.REF_ANGLE_TOL_DEG
                          ) -> list[dict[str, Any]]:
    """逐顶点核对平滑法线与生成器解析参考法线，返回全量行（含 over_tol 标记）。"""
    rows: list[dict[str, Any]] = []
    for comp in scene.components:
        n_smooth = smooth_by_comp[comp.cid][0]
        errs = angle_errors_deg(n_smooth, comp.Nref)
        for vid in range(len(comp.V)):
            rows.append({
                "component": comp.cid, "component_name": comp.name,
                "vertex_local": int(vid),
                "region": str(comp.region[vid]),
                "x": round(float(comp.V[vid, 0]), 5),
                "y": round(float(comp.V[vid, 1]), 5),
                "z": round(float(comp.V[vid, 2]), 5),
                "normal_error_deg": round(float(errs[vid]), 3),
                "over_tol": int(errs[vid] > tol_deg),
            })
    return rows


def _point_segment_dist(p: np.ndarray, a: np.ndarray, b: np.ndarray) -> float:
    ab = b - a
    denom = float(np.dot(ab, ab))
    if denom < 1e-18:
        return float(np.linalg.norm(p - a))
    t = float(np.dot(p - a, ab) / denom)
    t = max(0.0, min(1.0, t))
    return float(np.linalg.norm(p - (a + t * ab)))


def cross_annotate(scene, error_rows: list[dict[str, Any]],
                   seam_analysis: dict[str, Any],
                   proximity_m: float = config.SEAM_PROXIMITY_M
                   ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """把超限顶点与接缝突变/翻转清单位置交叉标注。

    诊断结论完全由计算量得出（法线误差、夹角、行列式/标记、空间邻近），
    不读取生成器 ground_truth。
    """
    jump_map = {(r["seam_id"], r["edge_a"], r["edge_b"]): r
                 for r in seam_analysis["jump_rows"]}
    flip_records = seam_analysis["flip_rows"]
    flip_map = {(r["seam_id"], r["edge_a"], r["edge_b"]): r for r in flip_records}

    # 预计算每条接缝记录的两条 3D 边段
    seam_segments = []
    for s in scene.seams:
        ca = scene.component(s["component_a"])
        cb = scene.component(s["component_b"])
        ea, eb = s["edge_a"], s["edge_b"]
        seg_a = (ca.V[ea[0]], ca.V[ea[1]])
        seg_b = (cb.V[eb[0]], cb.V[eb[1]])
        jr = jump_map[(s["seam_id"], f"{ea[0]}-{ea[1]}", f"{eb[0]}-{eb[1]}")]
        fr = flip_map[(s["seam_id"], f"{ea[0]}-{ea[1]}", f"{eb[0]}-{eb[1]}")]
        seam_segments.append({
            "seam_id": s["seam_id"], "record": s,
            "segments": [seg_a, seg_b],
            "jump_above": jr["above_threshold"],
            "angle": jr["normal_angle_deg"],
            "flip": fr["is_flip"], "flip_reason": fr["flip_discriminator"],
            "marker_a": fr["tangent_marker_a"], "marker_b": fr["tangent_marker_b"],
        })

    over = [r for r in error_rows if r["over_tol"] == 1]
    annotated: list[dict[str, Any]] = []
    for row in over:
        p = np.array([row["x"], row["y"], row["z"]])
        best = None
        on_edge = False
        for ss in seam_segments:
            d = min(_point_segment_dist(p, a, b) for a, b in ss["segments"])
            rec = ss["record"]
            comp_ids = {rec["component_a"], rec["component_b"]}
            # 仅当顶点属于该接缝相关构件时才认为可能同位置
            if row["component"] not in comp_ids:
                continue
            if d < 1e-6:
                on_edge = True
            if best is None or d < best["dist"]:
                best = {"dist": d, "ss": ss}
        note = {
            **row,
            "nearest_seam_id": "", "nearest_seam_dist_m": "",
            "on_seam_edge": 0, "seam_jump_above": 0, "seam_angle_deg": "",
            "seam_flip": 0, "tangent_marker_nearby": 0, "diagnosis": ""}
        if best is not None and best["dist"] <= proximity_m:
            ss = best["ss"]
            note.update({
                "nearest_seam_id": ss["seam_id"],
                "nearest_seam_dist_m": round(best["dist"], 4),
                "on_seam_edge": int(on_edge or best["dist"] < 0.01),
                "seam_jump_above": int(ss["jump_above"]),
                "seam_angle_deg": ss["angle"],
                "seam_flip": int(ss["flip"]),
                "tangent_marker_nearby": int(ss["marker_a"] or ss["marker_b"]),
            })
            if ss["jump_above"] and row["normal_error_deg"] > config.REF_ANGLE_TOL_DEG:
                note["diagnosis"] = "geometry_survey_error_suspect"
            elif ss["flip"] or (ss["marker_a"] or ss["marker_b"]):
                note["diagnosis"] = "tangent_uv_orientation_issue"
            else:
                note["diagnosis"] = "seam_angle_with_accurate_normals"
        else:
            note["diagnosis"] = "local_normal_discretization_or_geometry"
        annotated.append(note)

    # 接缝级诊断汇总（计算信号驱动）
    seam_summary: list[dict[str, Any]] = []
    over_by_seam: dict[str, int] = defaultdict_int()
    for n in annotated:
        if n["nearest_seam_id"]:
            over_by_seam[n["nearest_seam_id"]] += 1
    for g in seam_analysis["by_seam"]:
        sid = g["seam_id"]
        n_flip = seam_analysis["flip_count_by_seam"].get(sid, 0)
        n_jump = g["jump_records"]
        n_over = over_by_seam.get(sid, 0)
        if n_flip > 0:
            diagnosis = "tangent_uv_flip_fault"
            action = "核查 UV 展开与切线方向（镜像/绕序），修正后重建切线基"
        elif n_jump > 0 and n_over > 0:
            diagnosis = "geometry_survey_fault"
            action = "该接缝区域测绘几何可疑，建议回现场补测后重算"
        elif n_jump > 0:
            diagnosis = "real_assembly_joint_angle"
            action = "法线核对准确，属真实构件夹角，无需补测"
        else:
            diagnosis = "seam_clean"
            action = "接缝几何与切线一致；若预览仍异常，排查法线贴图内容"
        seam_summary.append({
            "seam_id": sid, "title": g["title"], "region": g["region"],
            "component_pair": f"{g['component_a']}~{g['component_b']}",
            "records": g["records"], "jump_records": n_jump,
            "flip_records": n_flip, "max_angle_deg": g["max_angle_deg"],
            "over_tol_vertices_nearby": n_over,
            "diagnosis": diagnosis, "recommended_action": action,
        })
    return annotated, seam_summary


def defaultdict_int():
    from collections import defaultdict
    return defaultdict(int)
