"""合法性核验：厚度越界、面片/截面自交、轮廓断链、包络比例与容积。"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .geometry import (
    REGION_ORDER, GeometrySpec, build_contour, build_stations, segment_intersection,
    thickness_at,
)
from .mesh import scan_mesh_self_intersections


THICK_TOL_MM = 0.05


FINDING_TYPES = ["thickness_oob", "self_intersection", "contour_broken",
                 "body_length_oob", "ratio_infeasible", "volume_oob"]


class FindingCollector:
    def __init__(self) -> None:
        self.findings: list[dict[str, Any]] = []

    def add(self, ftype: str, region: str | None, location: dict[str, float],
            measured: Any, sources: dict[str, list[str]], message: str,
            severity: str = "error") -> dict[str, Any]:
        finding = {
            "id": f"V{len(self.findings) + 1:03d}",
            "type": ftype,
            "severity": severity,
            "region": region,
            "location": {k: round(float(v), 3) for k, v in location.items()},
            "measured": measured,
            "sources": sources,
            "message": message,
        }
        self.findings.append(finding)
        return finding


def thickness_region_table(spec: GeometrySpec, params: dict[str, Any],
                           stations: list[dict[str, Any]] | None = None
                           ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Return (region_rows, station_rows, findings) comparing against process limits."""
    stations = stations or build_stations(spec)
    collector = FindingCollector()
    region_rows = []
    limits = params["thickness_mm"]
    for region in REGION_ORDER:
        rows = [s for s in stations if s["region"] == region]
        for part, key in (("top", "top_thick_mm"), ("back", "back_thick_mm")):
            values = [s[key] for s in rows]
            lo, hi = limits[part][region]
            vmin, vmax, vmean = min(values), max(values), sum(values) / len(values)
            ok = vmin >= lo - THICK_TOL_MM and vmax <= hi + THICK_TOL_MM
            region_rows.append({
                "region": region,
                "part": part,
                "station_count": len(rows),
                "thick_min_mm": round(vmin, 3),
                "thick_mean_mm": round(vmean, 3),
                "thick_max_mm": round(vmax, 3),
                "process_min_mm": lo,
                "process_max_mm": hi,
                "compliant": bool(ok),
            })
            # 测量点 = 250 测站 + 该桶内的缺陷薄点中心；每桶只出一条发现，定位到最差点。
            points = [{"x": s["x_mm"], "y": s["y_mm"], "value": s[key],
                        "ref": s["station_id"]} for s in rows]
            if part == "top":
                for defect in spec.defects:
                    if defect.kind == "thickness_thin_spot" and defect.region == region:
                        measured = thickness_at(spec, region, "top",
                                                defect.center[0], defect.center[1])
                        points.append({"x": defect.center[0], "y": defect.center[1],
                                        "value": measured, "ref": defect.cid or "thin_spot"})
            pmin = min(points, key=lambda p: p["value"])
            pmax = max(points, key=lambda p: p["value"])
            out_low = pmin["value"] < lo - THICK_TOL_MM
            out_high = pmax["value"] > hi + THICK_TOL_MM
            if out_low or out_high:
                worst = pmin if out_low else pmax
                actual = worst["value"]
                is_spot = worst["ref"] not in {s["station_id"] for s in rows}
                collector.add(
                    "thickness_oob", region,
                    {"x": worst["x"], "y": worst["y"],
                     "z": spec.z_top_outer() if part == "top" else spec.z_back_outer()},
                    {"part": part, "measured_mm": round(actual, 3),
                     "limit_mm": [lo, hi], "source_point": worst["ref"],
                     "local_thin_spot": bool(is_spot)},
                    {"constraint_ids": ([worst["ref"]] if is_spot and str(worst["ref"]).startswith("C")
                                         else spec.source_map.get("thickness_oob", [])),
                     "rule_ids": ["NUM-TOP-THICK" if part == "top" else "KW-PART-BACK",
                                  f"PROC-{part.upper()}-{region}-LIMIT"],
                     "process_ids": [f"PROC-{part.upper()}-{region}-LIMIT"]},
                    f"{region} {part} 厚度 {actual:.2f}mm 超出工艺范围 [{lo},{hi}]mm "
                    f"（测点 {worst['ref']} @ ({worst['x']}, {worst['y']})）",
                )
    return region_rows, stations, collector.findings


def check_contour(contour: dict[str, Any], spec: GeometrySpec,
                  params: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Detect contour self-intersections and broken chains."""
    collector = FindingCollector()
    segments = contour["segments"]
    crossings = []
    # 自交：非相邻（不共享端点）线段两两求交。
    for i in range(len(segments)):
        for j in range(i + 1, len(segments)):
            si, sj = segments[i], segments[j]
            shared = any(_close(p, q) for p in (si["a"], si["b"]) for q in (sj["a"], sj["b"]))
            if shared:
                continue
            pt = segment_intersection(si["a"], si["b"], sj["a"], sj["b"])
            if pt is not None:
                crossings.append({"point": pt, "segments": [i, j],
                                  "tags": [si.get("tag"), sj.get("tag")],
                                  "region": si.get("region") or sj.get("region")})
    # 聚类相近交点。
    clusters: list[dict[str, Any]] = []
    for cr in crossings:
        placed = False
        for cl in clusters:
            if math.hypot(cr["point"][0] - cl["point"][0], cr["point"][1] - cl["point"][1]) < 8.0:
                cl["items"].append(cr)
                placed = True
                break
        if not placed:
            clusters.append({"point": cr["point"], "items": [cr]})
    for idx, cl in enumerate(clusters):
        region = next((c["region"] for c in cl["items"] if c.get("region") in REGION_ORDER), "waist")
        fold_src = spec.source_map.get("self_intersection", [])
        collector.add(
            "self_intersection", region if region in REGION_ORDER else "waist",
            {"x": cl["point"][0], "y": cl["point"][1], "z": 0.0},
            {"cluster_id": f"X{idx + 1:02d}", "pair_count": len(cl["items"]),
             "segment_pairs": [it["segments"] for it in cl["items"]][:5],
             "segments": cl["items"][0]["segments"]},
            {"constraint_ids": [x for x in fold_src if x.startswith("C")],
             "rule_ids": ["KW-DEFECT-FOLD"], "process_ids": []},
            f"共鸣箱截面在侧板处自交，交点 ({cl['point'][0]}, {cl['point'][1]})，"
            f"涉及线段对 {cl['items'][0]['segments']}",
        )
    # 断链：仅沿主链有序线段检查相邻端点间隙（辅助交叉线段不参与链连续性）。
    gap_threshold = params["geometry"]["gap_threshold_mm"]
    breaks = []
    chain_segments = contour.get("chain_segments", segments)
    for i in range(len(chain_segments) - 1):
        a_end = chain_segments[i]["b"]
        b_start = chain_segments[i + 1]["a"]
        gap = math.hypot(a_end[0] - b_start[0], a_end[1] - b_start[1])
        if gap > gap_threshold:
            mid = ((a_end[0] + b_start[0]) / 2, (a_end[1] + b_start[1]) / 2)
            breaks.append({"endpoint_a": a_end, "endpoint_b": b_start,
                           "gap_mid": [round(mid[0], 3), round(mid[1], 3)],
                           "gap_width_mm": round(gap, 3), "after_segment": i})
    for idx, br in enumerate(breaks):
        gap_src = spec.source_map.get("contour_broken", [])
        collector.add(
            "contour_broken", "waist",
            {"x": br["gap_mid"][0], "y": br["gap_mid"][1], "z": 0.0},
            {"endpoint_a": br["endpoint_a"], "endpoint_b": br["endpoint_b"],
             "gap_mid": br["gap_mid"], "gap_width_mm": br["gap_width_mm"]},
            {"constraint_ids": [x for x in gap_src if x.startswith("C")],
             "rule_ids": ["KW-DEFECT-GAP"], "process_ids": []},
            f"轮廓链在腰线处断开，缺口宽 {br['gap_width_mm']:.2f}mm，中点 {br['gap_mid']}",
        )
    detail = {"crossings": crossings, "clusters": clusters, "breaks": breaks}
    return collector.findings, detail


def check_envelope(spec: GeometrySpec, analysis: dict[str, Any],
                   params: dict[str, Any], cavity_volume_L: float) -> list[dict[str, Any]]:
    """长度/宽度/弦长比例与容积核验。"""
    collector = FindingCollector()
    body = params["body"]
    nums = {c["numeric_kind"]: c for c in analysis["constraints"] if c.get("numeric_kind")}
    L = spec.L
    if L < body["length_range_mm"][0] or L > body["length_range_mm"][1]:
        collector.add(
            "body_length_oob", None,
            {"x": round(L / 2, 3), "y": 0.0, "z": 0.0},
            {"measured_mm": L, "process_range_mm": body["length_range_mm"]},
            {"constraint_ids": [nums["body_length_mm"]["cid"]] if "body_length_mm" in nums else [],
             "rule_ids": ["NUM-BODY-LENGTH"], "process_ids": ["PROC-BODY-LENGTH"]},
            f"琴身长 {L:.0f}mm 超出工艺范围 {body['length_range_mm']}mm",
        )
    scale = None
    if "scale_length_mm" in nums and nums["scale_length_mm"].get("value"):
        scale = float(nums["scale_length_mm"]["value"])
    elif analysis["resolution"][spec.policy].get("scale_mm"):
        scale = float(analysis["resolution"][spec.policy]["scale_mm"])
    if scale:
        ratio = L / scale
        rlo, rhi = body["ratio_length_to_scale"]
        if ratio < rlo or ratio > rhi:
            involved = [nums[k]["cid"] for k in ("body_length_mm", "body_width_mm",
                                                 "scale_length_mm") if k in nums]
            collector.add(
                "ratio_infeasible", "waist",
                {"x": round(L / 2, 3), "y": 0.0, "z": 46.0},
                {"ratio": round(ratio, 4), "band": [rlo, rhi],
                 "length_mm": L, "scale_mm": scale},
                {"constraint_ids": involved,
                 "rule_ids": ["NUM-BODY-LENGTH", "NUM-BODY-WIDTH", "NUM-SCALE-LENGTH"],
                 "process_ids": ["PROC-RATIO"]},
                f"琴身长宽/有效弦长比例 {ratio:.4f} 不在可行带 {[rlo, rhi]}，几何无法同时成立",
            )
    vlo, vhi = body["volume_range_L"]
    if cavity_volume_L < vlo or cavity_volume_L > vhi:
        collector.add(
            "volume_oob", None, {"x": round(L / 2, 3), "y": 0.0, "z": 0.0},
            {"volume_L": round(cavity_volume_L, 4), "range_L": [vlo, vhi]},
            {"constraint_ids": [], "rule_ids": ["KW-TIMBRE-RICH", "KW-TIMBRE-WARM"],
             "process_ids": ["PROC-VOLUME"]},
            f"共鸣箱容积 {cavity_volume_L:.3f}L 超出工艺范围 [{vlo},{vhi}]L",
        )
    return collector.findings


def attach_mesh_intersections(findings: list[dict[str, Any]], verts: np.ndarray,
                              faces: np.ndarray, spec: GeometrySpec) -> None:
    """对 FOLD 样本在腰部分区做面片自交扫描，把簇并入核验清单。"""
    if not any(d.kind == "self_intersection" for d in spec.defects):
        return
    bbox = (220.0, 286.0, 104.0, 146.0)
    hits = scan_mesh_self_intersections(verts, faces, bbox=bbox, cell_mm=5.0)
    existing = [f for f in findings if f["type"] == "self_intersection"]
    for idx, hit in enumerate(hits[:12]):
        pt = hit["point"]
        findings.append({
            "id": f"V{len(findings) + 1:03d}",
            "type": "self_intersection",
            "severity": "error",
            "region": "waist",
            "location": {"x": pt[0], "y": pt[1], "z": pt[2]},
            "measured": {"cluster_id": f"M{idx + 1:02d}", "point": pt,
                         "pair_count": 1, "triangle_pair": hit["triangle_pair"]},
            "sources": {"constraint_ids": [c for c in spec.source_map.get("self_intersection", [])
                                           if str(c).startswith("C")],
                        "rule_ids": ["KW-DEFECT-FOLD"], "process_ids": []},
            "message": f"等值面网格在腰线处检测到相交面片对 {hit['triangle_pair']} @ {pt}",
        })


def cavity_volume_from_spec(spec: GeometrySpec) -> float:
    """解析积分估算共鸣箱内腔容积(L)。"""
    n = 240
    dx = spec.L / n
    total_mm3 = 0.0
    for i in range(n):
        x = (i + 0.5) * dx
        region = _region_at(spec, x)
        inner_depth = max(spec.z_top_inner(region) - spec.z_back_inner(region), 1.0)
        total_mm3 += 2 * spec.half_width(x) * inner_depth * dx
    return round(total_mm3 / 1_000_000.0, 4)


def _region_at(spec: GeometrySpec, x: float) -> str:
    for region, (x0, x1) in spec.region_bounds.items():
        if x0 <= x <= x1:
            return region
    return "waist"


def _close(a: tuple[float, float], b: tuple[float, float], tol: float = 0.5) -> bool:
    return abs(a[0] - b[0]) <= tol and abs(a[1] - b[1]) <= tol


def validate_all(spec: GeometrySpec, analysis: dict[str, Any], params: dict[str, Any],
                 verts: np.ndarray | None = None, faces: np.ndarray | None = None
                 ) -> dict[str, Any]:
    """Run every check and return the full legality checklist plus tables."""
    region_rows, stations, thick_findings = thickness_region_table(spec, params)
    contour = build_contour(spec)
    contour_findings, contour_detail = check_contour(contour, spec, params)
    volume_L = cavity_volume_from_spec(spec)
    envelope_findings = check_envelope(spec, analysis, params, volume_L)
    findings = thick_findings + contour_findings + envelope_findings
    if verts is not None and faces is not None:
        attach_mesh_intersections(findings, verts, faces, spec)
    findings.sort(key=lambda f: f["id"])
    violation_types = sorted({f["type"] for f in findings})
    thickness_buckets_ok = sum(1 for r in region_rows if r["compliant"])
    contour_dimensions = []
    for region in REGION_ORDER:
        x0, x1 = spec.region_bounds[region]
        max_hw = max(spec.half_width(float(x)) for x in np.linspace(x0, x1, 41))
        contour_dimensions.append({
            "region": region,
            "x_start_mm": round(x0, 3),
            "x_end_mm": round(x1, 3),
            "length_mm": round(x1 - x0, 3),
            "max_half_width_mm": round(max_hw, 3),
            "max_width_mm": round(2 * max_hw, 3),
        })
    return {
        "legal": len(findings) == 0,
        "finding_count": len(findings),
        "violation_types": violation_types,
        "findings": findings,
        "region_thickness": region_rows,
        "contour_dimensions": contour_dimensions,
        "stations": stations,
        "contour_detail": contour_detail,
        "cavity_volume_L": volume_L,
        "thickness_compliance": f"{thickness_buckets_ok}/{len(region_rows)}",
    }
