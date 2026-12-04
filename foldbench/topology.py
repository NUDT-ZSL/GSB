"""Panel segmentation, crease adjacency topology and cross-crease registration.

This module is the *single source of truth* for how the flat sheet is split
into panels and how artwork regions are registered against panel-crease
datums.  Folding, metrics, diagnosis and incremental propagation all consume
the registration table produced here.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Set, Tuple

from .geometry import point_in_shape
from .model import find_crease, find_panel, find_region


def _segment_hits_shape(p0: List[float], p1: List[float], shape: Dict[str, Any],
                        max_samples: int = 400) -> bool:
    """Sample a crease segment and test whether it passes through a shape."""
    x0, y0 = float(p0[0]), float(p0[1])
    x1, y1 = float(p1[0]), float(p1[1])
    length = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
    steps = max(8, min(max_samples, int(length / 2.0) + 1))
    for i in range(steps + 1):
        t = i / steps
        x = x0 + (x1 - x0) * t
        y = y0 + (y1 - y0) * t
        if point_in_shape(x, y, shape):
            return True
    return False


def crease_adjacent_panels(spec: Dict[str, Any], crease: Dict[str, Any]) -> List[str]:
    """Panels that own this crease as one of their edges (as declared)."""
    owners: List[str] = []
    cid = crease["id"]
    for panel in spec.get("panels", []):
        edges = panel.get("edges", {})
        if any(v == cid for v in edges.values()):
            owners.append(panel["id"])
    if owners:
        return owners
    # Fallback: geometric bbox touch.
    cx = [float(v) for v in crease["p0"]] + [float(v) for v in crease["p1"]]
    for panel in spec.get("panels", []):
        x0, y0, x1, y1 = panel["bbox"]
        if abs(cx[0] - x0) < 1.5 or abs(cx[0] - x1) < 1.5:
            if min(cx[1], cx[3]) <= y1 + 1 and max(cx[1], cx[3]) >= y0 - 1:
                owners.append(panel["id"])
    return owners


def build_registrations(spec: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Build the registration table.

    Each row is one ``(art_region, panel, crease)`` measurement record.
    A region crossing a crease produces one row per crease-side panel edge;
    a region inside a panel but not crossing any crease is registered against
    that panel's base crease with ``crossed=False``.
    """
    registrations: List[Dict[str, Any]] = []
    for region in spec.get("art_regions", []):
        shape = region["shape"]
        for panel in spec.get("panels", []):
            if not _region_touches_panel(region, panel):
                continue
            edge_crese_ids = [cid for cid in panel.get("edges", {}).values() if cid]
            hit_creases: List[str] = []
            for cid in edge_crese_ids:
                crease = find_crease(spec, cid)
                if crease is None:
                    continue
                if _segment_hits_shape(crease["p0"], crease["p1"], shape):
                    hit_creases.append(cid)
            if hit_creases:
                for cid in hit_creases:
                    registrations.append(_make_row(spec, region, panel, cid, crossed=True))
            else:
                base_cid = panel.get("base_crease_id") or (edge_crese_ids[0] if edge_crese_ids else None)
                if base_cid:
                    registrations.append(_make_row(spec, region, panel, base_cid, crossed=False))
    return registrations


def _region_touches_panel(region: Dict[str, Any], panel: Dict[str, Any]) -> bool:
    from .geometry import shape_intersects_bbox
    return shape_intersects_bbox(region["shape"], panel["bbox"])


def _make_row(spec, region, panel, crease_id, crossed) -> Dict[str, Any]:
    crease = find_crease(spec, crease_id)
    crosses = list(region.get("crosses", []))
    if crossed and crease_id not in crosses:
        crosses.append(crease_id)
    return {
        "reg_id": f"{region['id']}@{panel['id']}/{crease_id}",
        "region_id": region["id"],
        "region_label": region.get("label", region["id"]),
        "region_kind": region.get("kind", "plain"),
        "panel_id": panel["id"],
        "panel_name": panel.get("name", panel["id"]),
        "crease_id": crease_id,
        "crease_kind": crease.get("kind", "unknown") if crease else "unknown",
        "crossed": bool(crossed),
        "crosses": crosses,
        "attribution": attribution_text(spec, region["id"], panel["id"], crease_id, crossed),
    }


def attribution_text(spec: Dict[str, Any], region_id: str, panel_id: str,
                     crease_id: str, crossed: bool) -> str:
    region = find_region(spec, region_id) or {"id": region_id, "label": region_id}
    panel = find_panel(spec, panel_id) or {"id": panel_id, "name": panel_id}
    crease = find_crease(spec, crease_id) or {"id": crease_id}
    label = region.get("label", region_id)
    cname = crease.get("label", crease_id)
    pname = panel.get("name", panel_id)
    all_crosses = [c for c in region.get("crosses", []) if c]
    if crossed and len(all_crosses) >= 2:
        others = [c for c in all_crosses if c != crease_id]
        return (f"归属：{label} 同时压住折角并跨过折痕 {', '.join(all_crosses)}；"
                f"本记录为面板 {panel_id}（{pname}）沿 {cname} 的一侧登记，"
                f"沿 {', '.join(others)} 的形变在对应相邻面板另有登记，位移跨面板传播。")
    if crossed:
        adjacent = crease_adjacent_panels(spec, crease)
        other = [p for p in adjacent if p != panel_id]
        other_txt = f"另一侧面板 {', '.join(other)} 同步登记" if other else "折痕另一侧"
        return (f"归属：{label} 跨折痕 {cname}，折痕把图案切分到相邻面板；"
                f"本行为 {panel_id}（{pname}）侧计量，{other_txt}，两侧数值共同反映跨折痕位移。")
    return (f"归属：{label} 位于面板 {panel_id}（{pname}）内、贴近折痕 {cname} 但未跨过，"
            f"按该折痕定位基准计量偏移与拉伸。")


def build_panel_neighbor_graph(spec: Dict[str, Any],
                               registrations: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Set[str]]:
    """Panel dependency graph: panels sharing a crease or a cross region."""
    graph: Dict[str, Set[str]] = {p["id"]: set() for p in spec.get("panels", [])}

    def link(a: str, b: str) -> None:
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)

    for crease in spec.get("creases", []):
        owners = crease.get("adjacent_panels") or crease_adjacent_panels(spec, crease)
        for i, a in enumerate(owners):
            for b in owners[i + 1:]:
                link(a, b)

    regs = registrations if registrations is not None else build_registrations(spec)
    by_region: Dict[str, Set[str]] = {}
    for row in regs:
        by_region.setdefault(row["region_id"], set()).add(row["panel_id"])
    for panels in by_region.values():
        panels = list(panels)
        for i, a in enumerate(panels):
            for b in panels[i + 1:]:
                link(a, b)
    return graph


def topology_report(spec: Dict[str, Any]) -> Dict[str, Any]:
    """Requirement-1 output: panels, crease geometry, adjacency, cross regions."""
    registrations = build_registrations(spec)
    graph = build_panel_neighbor_graph(spec, registrations)

    crease_reports = []
    for crease in spec.get("creases", []):
        adjacent = crease.get("adjacent_panels") or crease_adjacent_panels(spec, crease)
        p0, p1 = crease["p0"], crease["p1"]
        length = ((p1[0] - p0[0]) ** 2 + (p1[1] - p0[1]) ** 2) ** 0.5
        crease_reports.append({
            "id": crease["id"],
            "label": crease.get("label", crease["id"]),
            "kind": crease.get("kind"),
            "p0": list(p0),
            "p1": list(p1),
            "length_px": round(length, 3),
            "fold_angle_deg": float(crease.get("fold_angle_deg", 90.0)),
            "adjacent_panels": list(adjacent),
        })

    panel_reports = []
    for panel in spec.get("panels", []):
        pid = panel["id"]
        crease_edges = [cid for cid in panel.get("edges", {}).values() if cid]
        adjacent = sorted(graph.get(pid, set()))
        panel_reports.append({
            "id": pid,
            "name": panel.get("name", pid),
            "role": panel.get("role"),
            "bbox": list(panel["bbox"]),
            "width_px": float(panel.get("width", panel["bbox"][2] - panel["bbox"][0])),
            "height_px": float(panel.get("height", panel["bbox"][3] - panel["bbox"][1])),
            "base_crease_id": panel.get("base_crease_id"),
            "crease_edges": crease_edges,
            "adjacent_panels": adjacent,
        })

    region_reports = []
    for region in spec.get("art_regions", []):
        rows = [r for r in registrations if r["region_id"] == region["id"]]
        region_reports.append({
            "id": region["id"],
            "label": region.get("label", region["id"]),
            "kind": region.get("kind", "plain"),
            "bbox": list(region.get("bbox", [])),
            "crosses": list(region.get("crosses", [])),
            "registrations": [
                {"reg_id": r["reg_id"], "panel_id": r["panel_id"],
                 "crease_id": r["crease_id"], "crossed": r["crossed"],
                 "attribution": r["attribution"]}
                for r in rows
            ],
        })

    return {
        "canvas": dict(spec.get("canvas", {})),
        "panel_count": len(panel_reports),
        "crease_count": len(crease_reports),
        "region_count": len(region_reports),
        "panels": panel_reports,
        "creases": crease_reports,
        "regions": region_reports,
        "registrations": registrations,
    }


def panels_for_crease(spec: Dict[str, Any], crease_id: str) -> List[str]:
    crease = find_crease(spec, crease_id)
    if crease is None:
        return []
    return list(crease.get("adjacent_panels") or crease_adjacent_panels(spec, crease))


def panels_for_region(spec: Dict[str, Any], region_id: str,
                      registrations: Optional[List[Dict[str, Any]]] = None) -> List[str]:
    regs = registrations if registrations is not None else build_registrations(spec)
    seen: List[str] = []
    for row in regs:
        if row["region_id"] == region_id and row["panel_id"] not in seen:
            seen.append(row["panel_id"])
    return seen
