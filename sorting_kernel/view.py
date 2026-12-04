"""Terminal reports and a standard-library SVG network diagnostic view."""

from __future__ import annotations

import html
from fractions import Fraction
from typing import Any

from .model import format_time


def render_text_report(result: Any) -> str:
    diag = result.diagnostics
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append(f"输送分拣诊断报告：{result.scenario.name}")
    lines.append("=" * 78)
    lines.append(f"包裹 {len(result.packages)} 件；拥堵区间 {len(result.congestion_intervals)} 段；故障影响 {len(result.failure_impacts)} 条")

    lines.append("\n[拥堵区间]")
    if not result.congestion_intervals:
        lines.append("  无")
    for interval in result.congestion_intervals:
        lines.append(
            f"  {interval.id} {interval.resource_type:<6} {interval.resource_id:<10} "
            f"{format_time(interval.start_time):>5} -> {format_time(interval.end_time):>5} "
            f"时长 {format_time(interval.duration):>5} 峰值积压 {interval.peak_backlog} "
            f"(在途 {interval.peak_in_transit}/排队 {interval.peak_queue})"
        )

    lines.append("\n[连锁拥堵链]")
    if not result.congestion_chains:
        lines.append("  无")
    for chain in result.congestion_chains:
        refs = ", ".join(f"{ref['resource_type']}:{ref['resource_id']}" for ref in chain["resources"])
        lines.append(
            f"  {chain['chain_id']} {chain['propagation']:<18} "
            f"{format_time(chain['start_time'])}->{format_time(chain['end_time'])} | {refs}"
        )

    lines.append("\n[故障/维护影响清单]")
    if not result.failure_impacts:
        lines.append("  无")
    for impact in result.failure_impacts:
        lines.append(
            f"  {impact['event_id']} {impact['package_id']} P{impact['priority']} "
            f"{impact['original_destination']} -> {impact['decision']} "
            f"alt={impact.get('alternative_device_id') or '-'} "
            f"完成={format_time(impact.get('adjusted_completion_time'))}"
        )

    lines.append("\n[瓶颈线路段排序]")
    for edge in diag["bottleneck_diagnosis"]["ranked_edges"]:
        lines.append(
            f"  {edge['edge_id']:<8} {edge['from_node']}->{edge['to_node']:<8} "
            f"容量 {edge['capacity']:<2} 吞吐 {edge['entries']:<2} 峰值在途 {edge['max_in_transit']} "
            f"拥堵 {edge['congestion_count']} 段/{format_time(edge['congestion_duration'])} "
            f"等待合计 {format_time(edge['total_entry_wait'])} 评分 {edge['bottleneck_score']}"
        )

    lines.append("\n[分拣设备利用率与排队峰值]")
    for device_id, device in diag["device_utilization"].items():
        lines.append(
            f"  {device_id:<10}@{device['node_id']:<6} 速率 {format_time(device['rate']):>4}/时刻 "
            f"处理 {device['processed']:<2} 利用率 {device['utilization_percent']:>6}% "
            f"排队峰值 {device['queue_peak']:<2} 积压峰值 {device['backlog_peak']:<2} "
            f"平均排队 {format_time(device['average_queue_wait'])} 最大 {format_time(device['max_queue_wait'])}"
        )

    sla = diag["sla"]
    lines.append(f"\n[时效违约] 违约 {sla['violation_count']}/{sla['total_packages']}")
    for group in sla["groups"]:
        if group["violation_count"]:
            lines.append(
                f"  目的地 {group['destination']} 优先级 {group['priority']}: "
                f"{group['violation_count']}/{group['total']} 件违约, "
                f"平均延误 {format_time(group['average_delay'])}, 最大 {format_time(group['max_delay'])}"
            )
    for violation in sla["violations"]:
        lines.append(
            f"  - {violation['package_id']} -> {violation['destination']} P{violation['priority']} "
            f"承诺 {format_time(violation['deadline'])} 完成 {format_time(violation['completion_time'])} "
            f"延误 {format_time(violation['delay'])} 设备 {violation.get('final_device_id')}"
        )

    diagnosis = diag["bottleneck_diagnosis"]
    lines.append("\n[瓶颈诊断]")
    lines.append(f"  结论: {diagnosis['summary']}")
    for cause in diagnosis["root_causes"]:
        lines.append(
            f"  - {cause['resource_type']}:{cause['resource_id']} 主因={cause['primary_cause']}；"
            f"建议: {cause['recommendation']}"
        )
    lines.append("=" * 78)
    return "\n".join(lines)


def render_adjustment_diff(diff: dict[str, Any]) -> str:
    lines = ["\n[调整前后诊断差异]"]
    lines.append(f"  调整前主瓶颈边: {diff.get('primary_edge_before')}；调整后: {diff.get('primary_edge_after')}")
    lines.append(f"  调整前主瓶颈设备: {diff.get('primary_device_before')}；调整后: {diff.get('primary_device_after')}")
    lines.append(
        f"  违约数: {diff['sla_before']['violation_count']} -> {diff['sla_after']['violation_count']}"
    )
    lines.append(f"  调整前结论: {diff.get('summary_before')}")
    lines.append(f"  调整后结论: {diff.get('summary_after')}")
    if not diff.get("changed"):
        lines.append("  本次调整未改变排序结果或时效统计。")
    for change in diff.get("edge_changes", []):
        lines.append(f"  边 {change['edge_id']} 变化: {_format_changes(change['changes'])}")
    for change in diff.get("device_changes", []):
        lines.append(f"  设备 {change['device_id']} 变化: {_format_changes(change['changes'])}")
    return "\n".join(lines)


def _format_changes(changes: dict[str, Any]) -> str:
    parts = []
    for field, value in changes.items():
        before = format_time(value.get("before")) if isinstance(value.get("before"), Fraction) else value.get("before")
        after = format_time(value.get("after")) if isinstance(value.get("after"), Fraction) else value.get("after")
        parts.append(f"{field}: {before}->{after}")
    return "; ".join(parts)


def render_svg(result: Any) -> str:
    scenario = result.scenario
    positions = _layout_positions(scenario)
    edge_stats = result.diagnostics.get("throughput", {}).get("edges", {})
    intervals_by_edge: dict[str, list[Any]] = {}
    for interval in result.congestion_intervals:
        if interval.resource_type == "edge":
            intervals_by_edge.setdefault(interval.resource_id, []).append(interval)
    fault_devices = {event.device_id for event in scenario.events}
    congested_devices = {
        interval.device_id
        for interval in result.congestion_intervals
        if interval.resource_type == "device" and interval.device_id
    }

    width = 1320
    height = 760
    parts: list[str] = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" font-family="Noto Sans CJK SC, Microsoft YaHei, Arial, sans-serif">',
        '<defs>',
        '<marker id="arrow" markerWidth="10" markerHeight="10" refX="9" refY="3" orient="auto" markerUnits="strokeWidth">',
        '<path d="M0,0 L0,6 L9,3 z" fill="#5b6472"/>',
        '</marker>',
        '<marker id="arrow-red" markerWidth="10" markerHeight="10" refX="9" refY="3" orient="auto" markerUnits="strokeWidth">',
        '<path d="M0,0 L0,6 L9,3 z" fill="#d64545"/>',
        '</marker>',
        '</defs>',
        '<rect width="100%" height="100%" fill="#f7f9fc"/>',
        f'<text x="24" y="34" font-size="22" font-weight="700" fill="#1f2937">{html.escape(scenario.name)} · 网络诊断视图</text>',
        '<text x="24" y="58" font-size="13" fill="#6b7280">红线=拥堵区间；红色设备框=故障/维护设备；边标签显示吞吐/容量与峰值在途</text>',
    ]

    edge_label_parts: list[str] = []
    for edge_index, edge in enumerate(scenario.edge_list()):
        x1, y1 = positions[edge.source]
        x2, y2 = positions[edge.target]
        dx, dy = x2 - x1, y2 - y1
        length = max((dx * dx + dy * dy) ** 0.5, 1)
        ux, uy = dx / length, dy / length
        sx, sy = _clip_to_node_boundary(scenario.nodes[edge.source], x1, y1, ux, uy, leaving=True)
        tx, ty = _clip_to_node_boundary(scenario.nodes[edge.target], x2, y2, ux, uy, leaving=False)
        intervals = intervals_by_edge.get(edge.id, [])
        congested = bool(intervals)
        color = "#d64545" if congested else "#7b8794"
        width_line = 5 if congested else 3
        dash = ' stroke-dasharray="8 6"' if edge.id.startswith("E_BP") else ""
        marker = "arrow-red" if congested else "arrow"
        bend = 64.0 if edge_index % 2 == 0 else -64.0
        if _segment_crosses_other_node(scenario, positions, edge.source, edge.target, sx, sy, tx, ty):
            bend = 150.0 if edge_index % 2 == 0 else -150.0
        nx, ny = -uy, ux
        c1x = sx + (tx - sx) / 3 + nx * bend
        c1y = sy + (ty - sy) / 3 + ny * bend
        c2x = tx - (tx - sx) / 3 + nx * bend
        c2y = ty - (ty - sy) / 3 + ny * bend
        path_d = f"M {sx:.1f} {sy:.1f} C {c1x:.1f} {c1y:.1f}, {c2x:.1f} {c2y:.1f}, {tx:.1f} {ty:.1f}"
        parts.append(
            f'<path d="{path_d}" fill="none" '
            f'stroke="{color}" stroke-width="{width_line}"{dash} marker-end="url(#{marker})" opacity="0.9"/>'
        )
        stat = edge_stats.get(edge.id, {})
        label = f"{edge.id} · {stat.get('entries', 0)}/{edge.capacity} · 峰{stat.get('max_in_transit', 0)}"
        if intervals:
            starts = ",".join(format_time(item.start_time) or "" for item in intervals)
            label += f" · 堵[{starts}]"
        mx = (sx + 3 * c1x + 3 * c2x + tx) / 8
        my = (sy + 3 * c1y + 3 * c2y + ty) / 8
        _append_label(edge_label_parts, mx, my - 8, label, color="#b91c1c" if congested else "#374151", font_size=12)

    for node in scenario.nodes.values():
        x, y = positions[node.id]
        if node.device is not None:
            device = node.device
            stat = result.diagnostics.get("device_utilization", {}).get(device.id, {})
            is_fault = device.id in fault_devices
            is_congested = device.id in congested_devices
            fill = "#fff1f2" if is_fault else ("#fee2e2" if is_congested else "#ffffff")
            stroke = "#dc2626" if is_fault else ("#ea580c" if is_congested else "#2563eb")
            parts.append(
                f'<rect x="{x-78}" y="{y-42}" width="156" height="84" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="{3 if is_fault else 2}"/>'
            )
            title = f"{node.id} {node.name}"
            parts.append(f'<text x="{x}" y="{y-20}" text-anchor="middle" font-size="14" font-weight="700" fill="#111827">{html.escape(title)}</text>')
            parts.append(f'<text x="{x}" y="{y+2}" text-anchor="middle" font-size="12" fill="#374151">{html.escape(device.id)} 速率{format_time(device.rate)}/时</text>')
            parts.append(f'<text x="{x}" y="{y+22}" text-anchor="middle" font-size="12" fill="#374151">利用率 {stat.get("utilization_percent", 0)}% 排队峰 {stat.get("queue_peak", 0)}</text>')
            if is_fault:
                events = [event for event in scenario.events if event.device_id == device.id]
                window = ";".join(f"{format_time(event.start)}-{format_time(event.end)}" for event in events)
                parts.append(f'<text x="{x}" y="{y+40}" text-anchor="middle" font-size="11" font-weight="700" fill="#b91c1c">故障/维护 {html.escape(window)}</text>')
        else:
            fill = "#e0f2fe" if node.kind == "source" else "#e5e7eb"
            stroke = "#0284c7" if node.kind == "source" else "#6b7280"
            parts.append(f'<circle cx="{x}" cy="{y}" r="28" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
            parts.append(f'<text x="{x}" y="{y-2}" text-anchor="middle" font-size="13" font-weight="700" fill="#111827">{html.escape(node.id)}</text>')
            parts.append(f'<text x="{x}" y="{y+15}" text-anchor="middle" font-size="10" fill="#4b5563">{html.escape(node.name)}</text>')

    parts.extend(edge_label_parts)

    parts.append('<g transform="translate(24,690)">')
    parts.append('<rect x="0" y="-18" width="18" height="8" fill="#d64545"/>')
    parts.append('<text x="26" y="-10" font-size="12" fill="#374151">拥堵边</text>')
    parts.append('<rect x="110" y="-18" width="18" height="8" fill="#7b8794"/>')
    parts.append('<text x="136" y="-10" font-size="12" fill="#374151">正常边</text>')
    parts.append('<rect x="220" y="-26" width="18" height="16" rx="3" fill="#fff1f2" stroke="#dc2626" stroke-width="2"/>')
    parts.append('<text x="246" y="-10" font-size="12" fill="#374151">故障/维护设备</text>')
    parts.append('<line x1="390" y1="-14" x2="430" y2="-14" stroke="#7b8794" stroke-width="3" stroke-dasharray="8 6"/>')
    parts.append('<text x="438" y="-10" font-size="12" fill="#374151">绕行边</text>')
    parts.append('</g>')
    parts.append("</svg>")
    return "\n".join(parts)


def _append_label(parts: list[str], x: float, y: float, text: str, *, color: str, font_size: int) -> None:
    escaped = html.escape(text)
    width = max(_text_width(text, font_size) + 10, 70)
    parts.append(
        f'<rect x="{x-width/2:.1f}" y="{y-13:.1f}" width="{width:.1f}" height="18" rx="4" '
        f'fill="white" opacity="0.88" stroke="#e5e7eb"/>'
    )
    parts.append(
        f'<text x="{x:.1f}" y="{y:.1f}" text-anchor="middle" font-size="{font_size}" '
        f'fill="{color}">{escaped}</text>'
    )


def _text_width(text: str, font_size: int) -> float:
    return sum(font_size * (1.0 if ord(char) > 0x2E80 else 0.62) for char in text)


def _node_shape_bounds(node: Any, x: int, y: int) -> tuple[float, float, float, float]:
    if node.device is not None:
        return x - 78, y - 42, x + 78, y + 42
    return x - 28, y - 28, x + 28, y + 28


def _clip_to_node_boundary(
    node: Any, x: int, y: int, ux: float, uy: float, *, leaving: bool
) -> tuple[float, float]:
    if node.device is not None:
        half_width, half_height = 78.0, 42.0
    else:
        half_width = half_height = 28.0
    distances: list[float] = []
    if abs(ux) > 1e-9:
        distances.append(half_width / abs(ux))
    if abs(uy) > 1e-9:
        distances.append(half_height / abs(uy))
    distance = min(distances, default=half_width)
    if leaving:
        return x + ux * distance, y + uy * distance
    return x - ux * distance, y - uy * distance


def _segment_crosses_other_node(
    scenario: Any,
    positions: dict[str, tuple[int, int]],
    source_id: str,
    target_id: str,
    sx: float,
    sy: float,
    tx: float,
    ty: float,
) -> bool:
    for node_id, node in scenario.nodes.items():
        if node_id in {source_id, target_id}:
            continue
        x, y = positions[node_id]
        left, top, right, bottom = _node_shape_bounds(node, x, y)
        padding = 4.0
        for step in range(1, 24):
            ratio = step / 24
            px = sx + (tx - sx) * ratio
            py = sy + (ty - sy) * ratio
            if left - padding <= px <= right + padding and top - padding <= py <= bottom + padding:
                return True
    return False


def _layout_positions(scenario: Any) -> dict[str, tuple[int, int]]:
    layer: dict[str, int] = {node_id: 0 for node_id in scenario.nodes}
    indegree = {node_id: 0 for node_id in scenario.nodes}
    for edge in scenario.edges.values():
        if edge.target in indegree:
            indegree[edge.target] += 1
    queue = [node_id for node_id, degree in indegree.items() if degree == 0]
    seen = set()
    while queue:
        current = queue.pop(0)
        if current in seen:
            continue
        seen.add(current)
        for edge in scenario.edges.values():
            if edge.source != current:
                continue
            layer[edge.target] = max(layer[edge.target], layer[current] + 1)
            indegree[edge.target] -= 1
            if indegree[edge.target] == 0:
                queue.append(edge.target)

    groups: dict[int, list[str]] = {}
    for node_id, node_layer in layer.items():
        groups.setdefault(node_layer, []).append(node_id)
    for node_ids in groups.values():
        node_ids.sort()

    positions: dict[str, tuple[int, int]] = {}
    for node_layer, node_ids in sorted(groups.items()):
        count = len(node_ids)
        for index, node_id in enumerate(node_ids):
            x = 90 + node_layer * 270
            y = 110 + (index + 1) * (520 / max(count, 1))
            if count == 1:
                y = 360
            positions[node_id] = (int(x), int(y))

    # Stable hand-tuned coordinates for the curated acceptance backbone.
    # Unknown scenarios still use the deterministic layered fallback above.
    hints = {
        "SRC_A": (70, 170),
        "SRC_B": (70, 610),
        "J_A": (330, 250),
        "J_MERGE": (590, 390),
        "D1": (900, 170),
        "D2": (900, 390),
        "D3": (900, 610),
    }
    for node_id, coordinate in hints.items():
        if node_id in scenario.nodes:
            positions[node_id] = coordinate
    return positions
