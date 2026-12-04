"""Prepress tolerance diagnosis: offset / stretch / mark-residual defects."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

CLASS_OFFSET = "offset"
CLASS_STRETCH = "stretch"
CLASS_RESIDUAL = "residual"

CLASS_LABELS = {
    CLASS_OFFSET: "偏移超差",
    CLASS_STRETCH: "拉伸超差",
    CLASS_RESIDUAL: "定位残差超差",
}

CLASS_COLOR_KEYS = {
    CLASS_OFFSET: "offset",
    CLASS_STRETCH: "stretch",
    CLASS_RESIDUAL: "residual",
}


def diagnose(fold_result: Dict[str, Any], tolerances: Dict[str, float],
             spec: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """Return the flat defect list.

    Each defect records panel, direction, measured value, limit, excess and the
    tolerance class that triggered it.  Cross-crease registrations already carry
    their attribution text; a region crossing two creases is therefore emitted
    once per ``(panel, crease)`` registration.
    """
    tol_offset = float(tolerances["offset_px"])
    tol_stretch = float(tolerances["stretch_ratio"])
    tol_mark = float(tolerances["mark_residual_px"])
    defects: List[Dict[str, Any]] = []

    for panel in fold_result.get("panels", {}).values():
        pid = panel["panel_id"]
        pname = panel.get("panel_name", pid)
        for metric in panel.get("registrations", []):
            base = {
                "panel_id": pid,
                "panel_name": pname,
                "region_id": metric["region_id"],
                "region_label": metric.get("region_label", metric["region_id"]),
                "region_kind": metric.get("region_kind"),
                "crease_id": metric["crease_id"],
                "reg_id": metric["reg_id"],
                "attribution": metric.get("attribution", ""),
            }
            ou = float(metric["offset_u_px"])
            ov = float(metric["offset_v_px"])
            if abs(ou) > tol_offset:
                defects.append(_defect(
                    base, CLASS_OFFSET,
                    direction="along_crease" if ou >= 0 else "along_crease_neg",
                    direction_label="沿折边(U)正向" if ou >= 0 else "沿折边(U)反向",
                    value=ou, unit="px", limit=tol_offset,
                    measured=round(abs(ou), 4),
                    excess=round(abs(ou) - tol_offset, 4),
                    metric_name="offset_u_px",
                ))
            if abs(ov) > tol_offset:
                defects.append(_defect(
                    base, CLASS_OFFSET,
                    direction="perp_crease" if ov >= 0 else "perp_crease_neg",
                    direction_label="垂直折边(V)入板" if ov >= 0 else "垂直折边(V)反向",
                    value=ov, unit="px", limit=tol_offset,
                    measured=round(abs(ov), 4),
                    excess=round(abs(ov) - tol_offset, 4),
                    metric_name="offset_v_px",
                ))
            su = float(metric["stretch_u"])
            sv = float(metric["stretch_v"])
            if abs(su - 1.0) > tol_stretch:
                defects.append(_defect(
                    base, CLASS_STRETCH,
                    direction="along_crease",
                    direction_label="沿折边拉伸" if su >= 1 else "沿折边压缩",
                    value=su, unit="ratio", limit=tol_stretch,
                    measured=round(abs(su - 1.0), 5),
                    excess=round(abs(su - 1.0) - tol_stretch, 5),
                    metric_name="stretch_u",
                    pct=metric.get("stretch_u_pct"),
                ))
            if abs(sv - 1.0) > tol_stretch:
                defects.append(_defect(
                    base, CLASS_STRETCH,
                    direction="perp_crease",
                    direction_label="垂直折边拉伸" if sv >= 1 else "垂直折边压缩",
                    value=sv, unit="ratio", limit=tol_stretch,
                    measured=round(abs(sv - 1.0), 5),
                    excess=round(abs(sv - 1.0) - tol_stretch, 5),
                    metric_name="stretch_v",
                    pct=metric.get("stretch_v_pct"),
                ))

        for mark in panel.get("marks", []):
            residual = float(mark["residual_px"])
            if residual > tol_mark:
                defects.append({
                    "defect_id": f"D-{mark['mark_id']}-residual",
                    "class": CLASS_RESIDUAL,
                    "class_label": CLASS_LABELS[CLASS_RESIDUAL],
                    "panel_id": pid,
                    "panel_name": pname,
                    "region_id": mark["mark_id"],
                    "region_label": f"定位标记 {mark['mark_id']}",
                    "region_kind": "mark",
                    "crease_id": mark["crease_id"],
                    "reg_id": mark["mark_id"],
                    "attribution": (f"定位标记 {mark['mark_id']} 归属面板 {pid}（{pname}），"
                                    f"按基准折痕 {mark['crease_id']} 映射；"
                                    f"折叠坐标与生成器真值残差 {residual:.2f}px。"),
                    "direction": "mark_xy",
                    "direction_label": "标记平面残差",
                    "value": residual,
                    "unit": "px",
                    "limit": tol_mark,
                    "measured": round(residual, 4),
                    "excess": round(residual - tol_mark, 4),
                    "metric_name": "residual_px",
                    "delta_uv": mark["delta_uv"],
                    "computed_uv": mark["computed_uv"],
                    "truth_uv": mark["truth_uv"],
                })

    defects.sort(key=lambda d: (d["panel_id"], d["class"], d["defect_id"]))
    for index, defect in enumerate(defects, start=1):
        defect["seq"] = index
        defect["defect_id"] = defect.get("defect_id") or f"D{index:03d}-{defect['reg_id']}-{defect['metric_name']}"
    return defects


def _defect(base: Dict[str, Any], cls: str, direction: str, direction_label: str,
            value: float, unit: str, limit: float, measured: float, excess: float,
            metric_name: str, pct: Optional[float] = None) -> Dict[str, Any]:
    defect = dict(base)
    defect.update({
        "defect_id": f"D-{base['reg_id']}-{metric_name}",
        "class": cls,
        "class_label": CLASS_LABELS[cls],
        "direction": direction,
        "direction_label": direction_label,
        "value": round(float(value), 5),
        "unit": unit,
        "limit": float(limit),
        "measured": measured,
        "excess": excess,
        "metric_name": metric_name,
    })
    if pct is not None:
        defect["stretch_pct"] = pct
    return defect


def summarize_defects(defects: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_class = {CLASS_OFFSET: 0, CLASS_STRETCH: 0, CLASS_RESIDUAL: 0}
    panels = set()
    region_panels: Dict[str, List[str]] = {}
    for defect in defects:
        by_class[defect["class"]] = by_class.get(defect["class"], 0) + 1
        panels.add(defect["panel_id"])
        region_panels.setdefault(defect["region_id"], [])
        if defect["panel_id"] not in region_panels[defect["region_id"]]:
            region_panels[defect["region_id"]].append(defect["panel_id"])
    return {
        "total": len(defects),
        "by_class": by_class,
        "panels": sorted(panels),
        "defect_panel_set": sorted(panels),
        "region_panels": region_panels,
    }


def defect_panel_set(defects: List[Dict[str, Any]]) -> List[str]:
    return sorted({d["panel_id"] for d in defects})
