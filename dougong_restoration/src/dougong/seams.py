"""接缝翻转检测（要求 3）与法线突变统计分组（要求 4）。"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

import numpy as np

from . import config
from .normalmap import angle_between_deg


def _angle(a: np.ndarray, b: np.ndarray) -> float:
    return float(angle_between_deg(a.reshape(1, 3), b.reshape(1, 3))[0])


def _marker_tri_set(bases_by_comp: dict) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    for cid, tb in bases_by_comp.items():
        out[cid] = {int(m["triangle_local"]) for m in tb.markers}
    return out


def analyze_seams(scene, smooth_by_comp: dict, bases_by_comp: dict,
                 jump_threshold: float = config.JUMP_ANGLE_THRESHOLD_DEG,
                 opposite_angle: float = config.FLIP_OPPOSITE_ANGLE_DEG,
                 det_flip: float = config.BASIS_DET_FLIP) -> dict[str, Any]:
    """对全部接缝标记逐条计算翻转证据与法线夹角。

    返回 ``flip_rows``（要求 3 清单）、``jump_rows``（要求 4 清单）、
    以及按接缝/区域/构件对的分组汇总。
    """
    marker_tris = _marker_tri_set(bases_by_comp)
    flip_rows: list[dict[str, Any]] = []
    jump_rows: list[dict[str, Any]] = []

    for s in scene.seams:
        ca = scene.component(s["component_a"])
        cb = scene.component(s["component_b"])
        ta = bases_by_comp[ca.cid]
        tb = bases_by_comp[cb.cid]
        ia, ib = int(s["triangle_a"]), int(s["triangle_b"])

        na_tri = ta.Ntri[ia]
        nb_tri = tb.Ntri[ib]
        angle_tri = _angle(na_tri, nb_tri)

        # 边端点平滑法线均值（独立于三角形 Ntri 的旁证）
        na_edge = 0.5 * (smooth_by_comp[ca.cid][0][s["edge_a"][0]]
                         + smooth_by_comp[ca.cid][0][s["edge_a"][1]])
        nb_edge = 0.5 * (smooth_by_comp[cb.cid][0][s["edge_b"][0]]
                         + smooth_by_comp[cb.cid][0][s["edge_b"][1]])
        angle_edge = _angle(na_edge, nb_edge)

        det_a = float(ta.det[ia])
        det_b = float(tb.det[ib])
        ba_nb = _angle(ta.B[ia], nb_tri)
        bb_na = _angle(tb.B[ib], na_tri)

        det_neg_sides = []
        if det_a < -det_flip:
            det_neg_sides.append(ca.cid)
        if det_b < -det_flip:
            det_neg_sides.append(cb.cid)
        opp_pairs = []
        if ba_nb > opposite_angle:
            opp_pairs.append(f"B({ca.cid})~N({cb.cid})")
        if bb_na > opposite_angle:
            opp_pairs.append(f"B({cb.cid})~N({ca.cid})")

        marker_a = ia in marker_tris.get(ca.cid, set()) or not bool(ta.valid[ia])
        marker_b = ib in marker_tris.get(cb.cid, set()) or not bool(tb.valid[ib])

        reasons: list[str] = []
        if det_neg_sides:
            reasons.append("basis_det_negative:" + "+".join(det_neg_sides))
        if opp_pairs:
            reasons.append("binormal_opposite_normal:" + "|".join(opp_pairs))
        is_flip = bool(reasons)

        common = {
            "seam_id": s["seam_id"], "title": s["title"], "region": s["region"],
            "component_a": ca.cid, "component_b": cb.cid,
            "edge_a": f"{s['edge_a'][0]}-{s['edge_a'][1]}",
            "edge_b": f"{s['edge_b'][0]}-{s['edge_b'][1]}",
            "triangle_a": ia, "triangle_b": ib,
            "pair_param": round(s["pair_param"], 4),
            "midpoint": ";".join(f"{v:.4f}" for v in s["midpoint"]),
        }
        flip_rows.append({
            **common,
            "det_a": round(det_a, 4), "det_b": round(det_b, 4),
            "angle_Ba_Nb_deg": round(ba_nb, 2),
            "angle_Bb_Na_deg": round(bb_na, 2),
            "tangent_marker_a": int(marker_a),
            "tangent_marker_b": int(marker_b),
            "flip_discriminator": ";".join(reasons) if reasons else "",
            "is_flip": int(is_flip),
        })
        jump_rows.append({
            **common,
            "normal_angle_deg": round(angle_tri, 3),
            "edge_vertex_normal_angle_deg": round(angle_edge, 3),
            "above_threshold": int(angle_tri > jump_threshold),
            "threshold_deg": jump_threshold,
        })

    jump_above = [r for r in jump_rows if r["above_threshold"]]

    by_seam: dict[str, dict[str, Any]] = {}
    for r in jump_rows:
        g = by_seam.setdefault(r["seam_id"], {
            "seam_id": r["seam_id"], "title": r["title"], "region": r["region"],
            "component_a": r["component_a"], "component_b": r["component_b"],
            "records": 0, "jump_records": 0, "max_angle_deg": 0.0,
            "mean_angle_deg": 0.0, "angles": []})
        g["records"] += 1
        g["jump_records"] += r["above_threshold"]
        g["max_angle_deg"] = max(g["max_angle_deg"], r["normal_angle_deg"])
        g["angles"].append(r["normal_angle_deg"])
    for g in by_seam.values():
        g["mean_angle_deg"] = round(float(np.mean(g["angles"])), 3)
        g["max_angle_deg"] = round(g["max_angle_deg"], 3)
        del g["angles"]

    by_region: dict[tuple, dict[str, Any]] = defaultdict(lambda: {
        "region": "", "component_pair": "", "records": 0, "jump_records": 0,
        "max_angle_deg": 0.0, "angle_sum": 0.0})
    for r in jump_rows:
        key = (r["region"], f"{r['component_a']}~{r['component_b']}")
        g = by_region[key]
        g["region"] = r["region"]
        g["component_pair"] = key[1]
        g["records"] += 1
        g["jump_records"] += r["above_threshold"]
        g["max_angle_deg"] = max(g["max_angle_deg"], r["normal_angle_deg"])
        g["angle_sum"] += r["normal_angle_deg"]
    region_summary = []
    for g in by_region.values():
        region_summary.append({
            "region": g["region"], "component_pair": g["component_pair"],
            "records": g["records"], "jump_records": g["jump_records"],
            "max_angle_deg": round(g["max_angle_deg"], 3),
            "mean_angle_deg": round(g["angle_sum"] / g["records"], 3),
        })
    region_summary.sort(key=lambda r: (-r["jump_records"], -r["max_angle_deg"]))

    flip_by_seam = defaultdict(int)
    for r in flip_rows:
        if r["is_flip"]:
            flip_by_seam[r["seam_id"]] += 1

    return {
        "flip_rows": flip_rows,
        "flip_list": [r for r in flip_rows if r["is_flip"]],
        "jump_rows": jump_rows,
        "jump_list": jump_above,
        "by_seam": list(by_seam.values()),
        "by_region": region_summary,
        "flip_count_by_seam": dict(flip_by_seam),
        "thresholds": {"jump_angle_deg": jump_threshold,
                       "opposite_angle_deg": opposite_angle,
                       "det_flip": det_flip},
    }
