"""Text diagnostics for one checkpoint."""

from __future__ import annotations

from typing import Any

from .analysis import AnalysisSnapshot
from .model import points_to_lists


def render_checkpoint_grid(snapshot: AnalysisSnapshot, cid: int) -> list[str]:
    dataset = snapshot.dataset
    cp = dataset.checkpoint(cid)
    ray = snapshot.ray_results[cid]
    scan = snapshot.scan_results[cid]
    comparison = snapshot.comparisons[cid]
    successor_index = dataset.course_order.index(cid) + 1
    successor = (
        dataset.course_order[successor_index]
        if successor_index < len(dataset.course_order)
        else None
    )
    break_edge = None
    if successor is not None:
        for edge in snapshot.graph.broken_edges:
            if edge.source_id == cid and edge.target_id == successor:
                break_edge = edge
                break

    ridge_sources = {
        blocker.source
        for blocker in list(ray.blocked.values()) + list(scan.blocked.values())
        if blocker.source is not None and blocker.kind == "ridge"
    }
    boundary_sources = {
        blocker.source
        for blocker in list(ray.blocked.values()) + list(scan.blocked.values())
        if blocker.source is not None and blocker.kind == "bounds"
    }
    boundary_sources.update(
        step.boundary_exit
        for step in scan.steps
        if step.boundary_exit is not None
    )
    for evidence in snapshot.diagnoses[cid]["branches"]["out_of_bounds"][
        "evidence"
    ]:
        boundary = evidence.get("boundary")
        if boundary:
            boundary_sources.add(tuple(boundary))
    scan_only = {
        tuple(item["cell"])
        for item in comparison["differences"]
        if item["cause"] == "scan_false_positive_narrow_occluder"
    }
    successor_position = (
        dataset.checkpoint(successor).position if successor is not None else None
    )

    lines: list[str] = []
    lines.append(f"检查点 {cp.name} 诊断网格（@=检查点 o=射线可见 !=遮挡来源")
    lines.append("#=不可通行 +=等高线 s=扫描误判可见 X=后继断点 . =其他格）")
    header = "    " + "".join(str(x % 10) for x in range(dataset.terrain.width))
    lines.append(header)
    for y in range(dataset.terrain.height):
        chars: list[str] = []
        for x in range(dataset.terrain.width):
            point = (x, y)
            cell = dataset.terrain.cell(x, y)
            if point == cp.position:
                chars.append("@")
            elif successor_position == point:
                chars.append("X" if break_edge is not None else "T")
            elif point in boundary_sources:
                chars.append("B")
            elif point in ridge_sources:
                chars.append("!")
            elif point in scan_only:
                chars.append("s")
            elif point in ray.visible:
                chars.append("o")
            elif not cell.passable:
                chars.append("#")
            elif cell.contour:
                chars.append("+")
            else:
                chars.append(".")
        lines.append(f"{y:3d} " + "".join(chars))
    lines.append("图例：T=后继可见，X=后继被遮挡；B=越界边界参考格。")
    if break_edge is not None and break_edge.blocker is not None:
        blocker = break_edge.blocker
        lines.append(
            f"证据链断点：CP{cid} -> CP{successor}，来源 "
            f"{blocker.source or '边界'}（{blocker.kind}）：{blocker.reason}"
        )
    else:
        lines.append(f"证据链：CP{cid} 的计划后继 {'可见' if successor else '无'}。")
    return lines


def query_checkpoint(
    snapshot: AnalysisSnapshot, cid: int, include_grid: bool = True
) -> dict[str, Any]:
    summary = snapshot.checkpoint_summary(cid)
    ray = snapshot.ray_results[cid]
    scan = snapshot.scan_results[cid]
    comparison = snapshot.comparisons[cid]
    successor_index = snapshot.dataset.course_order.index(cid) + 1
    successor = (
        snapshot.dataset.course_order[successor_index]
        if successor_index < len(snapshot.dataset.course_order)
        else None
    )
    edges_out = [
        edge.to_dict()
        for edge in snapshot.graph.edges
        if edge.source_id == cid
    ]
    broken_out = [
        edge.to_dict()
        for edge in snapshot.graph.broken_edges
        if edge.source_id == cid
    ]
    data: dict[str, Any] = {
        "checkpoint": summary,
        "ray_visibility": {
            "visible_count": len(ray.visible),
            "fingerprint": summary["visible_fingerprint"],
            "visible": points_to_lists(ray.visible),
            "blocked": {
                f"{target[0]},{target[1]}": blocker.to_dict()
                for target, blocker in sorted(ray.blocked.items())
            },
            "blocker_sources": ray.blocker_sources,
            "blocked_count": len(ray.blocked),
        },
        "scan_visibility": {
            "visible_count": len(scan.visible),
            "visible": points_to_lists(scan.visible),
            "blocked": {
                f"{target[0]},{target[1]}": blocker.to_dict()
                for target, blocker in sorted(scan.blocked.items())
            },
            "blocked_count": len(scan.blocked),
            "angle_step_deg": scan.angle_step_deg,
            "radial_step": scan.radial_step,
            "step_count": len(scan.steps),
            "steps": [step.to_dict() for step in scan.steps],
        },
        "consistency": {
            "difference_count": comparison["difference_count"],
            "difference_causes": comparison["difference_causes"],
            "differences": comparison["differences"],
        },
        "evidence": {
            "successor": successor,
            "outgoing_edges": edges_out,
            "broken_outgoing_edges": broken_out,
            "incoming_planned_break": summary["diagnosis"][
                "incoming_planned_break"
            ],
        },
        "attribution": summary["diagnosis"],
    }
    if include_grid:
        data["grid"] = render_checkpoint_grid(snapshot, cid)
    return data


def format_query_text(data: dict[str, Any]) -> str:
    cp = data["checkpoint"]
    diagnosis = data["attribution"]
    lines: list[str] = []
    if data.get("grid"):
        lines.extend(data["grid"])
        lines.append("")
    lines.append(
        f"{cp['name']} 位置={cp['position']} 半径={cp['radius']} "
        f"射线可见={cp['ray_visible_count']} 扫描可见={cp['scan_visible_count']}"
    )
    consistency = data["consistency"]
    lines.append(
        f"通道一致性：差异 {consistency['difference_count']} 格；"
        f"{consistency['difference_causes']}"
    )
    scan_info = data["scan_visibility"]
    lines.append(
        f"扫描角步：{scan_info['angle_step_deg']}°，"
        f"径向步={scan_info['radial_step']}，"
        f"已记录 {scan_info['step_count']} 个角步的首个阻挡格"
    )
    incoming = data["evidence"]["incoming_planned_break"]
    if incoming and incoming.get("blocker"):
        blocker = incoming["blocker"]
        lines.append(
            f"入链断点：CP{incoming['from']} -> CP{incoming['to']}，"
            f"遮挡来源={blocker['source']}（{blocker['kind']}）"
        )
    else:
        lines.append("入链断点：无")
    if diagnosis["selected_branch"] is None:
        lines.append("归因分支：无需归因（打卡有效）")
    else:
        lines.append(f"归因分支：{diagnosis['selected_branch']}")
    lines.append(f"复核结论：{diagnosis['conclusion']}")
    lines.append(f"建议：{diagnosis['recommendation']}")
    for name in ("ridge", "out_of_bounds", "order_exclusive"):
        branch = diagnosis["branches"][name]
        if branch["present"]:
            lines.append(f"  [{name}] {branch['evidence']}")
    return "\n".join(lines)
