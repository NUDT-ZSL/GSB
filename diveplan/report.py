"""Teaching-oriented report, annotated route-map data, and a compact SVG."""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from .util import deep_copy


GRADE_COLORS = {
    "clear": "#2a9d8f",
    "slight": "#8ab17d",
    "moderate": "#e9c46a",
    "high": "#f4a261",
    "severe": "#e76f51",
}


def _failure_record(action: dict[str, Any]) -> dict[str, Any]:
    cause = action.get("cause") or {}
    return {
        "action_id": action["id"],
        "name": action["name"],
        "segment_id": action["segment_id"],
        "t_s": action["t_s"],
        "position": action["position"],
        "turbidity_grade": action["turbidity_grade"],
        "concentration_ntu": action["concentration_ntu"],
        "visual_distance_m": action["visual_distance_m"],
        "min_visibility_m": action["min_visibility_m"],
        "reference_distance_m": action["reference_distance_m"],
        "heading_angle_deg": action["heading_angle_deg"],
        "zones_active": action["zones_active"],
        "events_active": action["events_active"],
        "cause_main": cause.get("main"),
        "cause_main_label": cause.get("main_label"),
        "cause_secondary": cause.get("secondary", []),
        "cause_secondary_labels": cause.get("secondary_labels", []),
        "cause_basis": cause.get("basis"),
        "judgment_basis": action["judgment_basis"],
    }


def _hint_for_failure(action: dict[str, Any]) -> str:
    cause = action.get("cause") or {}
    main = cause.get("main")
    main_label = cause.get("main_label", "未达标")
    base = (
        f"{action['id']}（{action['name']}，t={float(action['t_s']):.0f}s，"
        f"{action['segment_id']}）：可视距离 {float(action['visual_distance_m']):.2f}m "
        f"< 要求 {float(action['min_visibility_m']):.2f}m。"
    )
    if main == "turbidity":
        return base + (
            f"主因浑浊不足（{float(action['concentration_ntu']):.1f} NTU，"
            f"{action['turbidity_grade']} 级）；建议改到较清区段或调整浑浊事件窗口。"
        )
    if main == "depth":
        return base + (
            f"主因深度超限（计划深度 {float(action['position']['depth_m']):.2f}m）；"
            "建议把动作上移到训练深度边界内或安排浅水替代动作。"
        )
    if main == "heading":
        return base + (
            f"主因朝向背向（夹角 {float(action['heading_angle_deg']):.1f}°）；"
            "建议学员先转向参照目标再执行动作。"
        )
    return base + f"主因{main_label}；建议缩短参照距离并复核朝向。"


def _unmet_by_grade(simulation: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for grade, bucket in simulation["summary"]["by_turbidity_grade"].items():
        if bucket["fail"] <= 0:
            continue
        actions = [
            action
            for action in simulation["actions"]
            if action["turbidity_grade"] == grade and not action["pass"]
        ]
        result[grade] = {
            "fail_count": bucket["fail"],
            "fail_ids": bucket["fail_ids"],
            "causes": {
                action["id"]: (action["cause"] or {}).get("main")
                for action in actions
            },
        }
    return result


def build_training_report(
    project: dict[str, Any],
    simulation: dict[str, Any],
) -> dict[str, Any]:
    failures = [action for action in simulation["actions"] if not action["pass"]]
    failure_records = [_failure_record(action) for action in failures]
    cause_distribution = simulation["summary"]["cause_distribution"]

    unmet_by_action = {
        action["id"]: _failure_record(action)
        for action in failures
    }
    unmet_by_zone = {
        zone: {
            "fail_count": bucket["fail"],
            "fail_ids": bucket["fail_ids"],
            "causes": bucket["causes"],
        }
        for zone, bucket in simulation["summary"]["by_turbidity_zone"].items()
        if bucket["fail"] > 0
    }
    unmet_by_segment = {
        segment_id: {
            "fail_count": bucket["fail"],
            "fail_ids": bucket["fail_ids"],
            "causes": bucket["causes"],
        }
        for segment_id, bucket in simulation["summary"]["by_segment"].items()
        if bucket["fail"] > 0
    }

    hints = [_hint_for_failure(action) for action in failures]
    segment_hints = []
    for segment_id, bucket in unmet_by_segment.items():
        dominant = max(bucket["causes"], key=lambda key: bucket["causes"][key]) if bucket["causes"] else None
        segment_hints.append(
            {
                "segment_id": segment_id,
                "fail_count": bucket["fail_count"],
                "fail_ids": bucket["fail_ids"],
                "dominant_cause": dominant,
                "suggestion": (
                    f"{segment_id} 有 {bucket['fail_count']} 个动作未达标，"
                    f"主因分布 {bucket['causes']}；建议错开浑浊事件窗口或降低该段动作深度。"
                ),
            }
        )

    return {
        "schema_version": "1.0",
        "document": "dive.training_report",
        "project_id": project["project_id"],
        "seed": project["seed"],
        "summary": simulation["summary"],
        "unmet_by_action_node": unmet_by_action,
        "unmet_by_turbidity_zone": unmet_by_zone,
        "unmet_by_turbidity_segment": _unmet_by_grade(simulation),
        "unmet_by_route_segment": unmet_by_segment,
        "cause_distribution": cause_distribution,
        "failures": failure_records,
        "training_hints": hints,
        "segment_hints": segment_hints,
        "teaching_brief": {
            "pass_count": simulation["summary"]["pass_count"],
            "fail_count": simulation["summary"]["fail_count"],
            "headline": (
                "训练方案可执行"
                if simulation["summary"]["fail_count"] == 0
                else f"{simulation['summary']['fail_count']} 个动作需调整后放行"
            ),
            "priority": sorted(
                cause_distribution.items(), key=lambda item: (-item[1], item[0])
            ),
        },
    }


def build_route_map(
    project: dict[str, Any],
    simulation: dict[str, Any],
    report: dict[str, Any],
) -> dict[str, Any]:
    terrain = project["terrain"]
    segments = []
    for segment in simulation["segments"]:
        points = []
        for sample in segment["samples"]:
            points.append(
                {
                    "t_s": sample["t_s"],
                    "x_m": sample["x_m"],
                    "y_m": sample["y_m"],
                    "depth_m": sample["planned_depth_m"],
                    "terrain_depth_m": sample["terrain_depth_m"],
                    "concentration_ntu": sample["concentration_ntu"],
                    "visual_distance_m": sample["visual_distance_m"],
                    "turbidity_grade": sample["turbidity_grade"],
                    "visibility_band": sample["visibility_band"],
                    "zones_active": sample["zones_active"],
                    "events_active": sample["events_active"],
                }
            )
        segments.append(
            {
                "id": segment["id"],
                "name": segment["name"],
                "start_s": segment["start_s"],
                "end_s": segment["end_s"],
                "polyline": points,
                "curve": segment["curve"],
            }
        )

    actions = []
    for action in simulation["actions"]:
        cause = action.get("cause") or {}
        actions.append(
            {
                "id": action["id"],
                "name": action["name"],
                "segment_id": action["segment_id"],
                "t_s": action["t_s"],
                "marker": action["position"],
                "heading_deg": action["heading_deg"],
                "reference": action["reference"],
                "reference_distance_m": action["reference_distance_m"],
                "visual_distance_m": action["visual_distance_m"],
                "min_visibility_m": action["min_visibility_m"],
                "turbidity_grade": action["turbidity_grade"],
                "pass": action["pass"],
                "judgment": action["judgment"],
                "cause_main": cause.get("main"),
                "cause_main_label": cause.get("main_label"),
                "label": (
                    f"{action['id']} {action['name']} "
                    f"{'达标' if action['pass'] else '未达标·' + str(cause.get('main_label', ''))}"
                ),
            }
        )

    zones = []
    for zone in project["turbidity"]["zones"]:
        zones.append(
            {
                "id": zone["id"],
                "name": zone["name"],
                "x_min_m": zone["x_min_m"],
                "x_max_m": zone["x_max_m"],
                "y_min_m": zone["y_min_m"],
                "y_max_m": zone["y_max_m"],
                "depth_min_m": zone["depth_min_m"],
                "depth_max_m": zone["depth_max_m"],
            }
        )

    return {
        "schema_version": "1.0",
        "document": "dive.route_map",
        "project_id": project["project_id"],
        "seed": project["seed"],
        "view": {
            "plane": "x_y_plan",
            "x_range_m": [terrain["grid"]["x_m"][0], terrain["grid"]["x_m"][-1]],
            "y_range_m": [terrain["grid"]["y_m"][0], terrain["grid"]["y_m"][-1]],
            "depth_range_m": [0.0, terrain["max_depth_m"]],
        },
        "terrain": deep_copy(terrain["grid"]),
        "turbidity_zones": zones,
        "events": deep_copy(project["events"]),
        "segments": segments,
        "actions": actions,
        "legend": {
            "grade_colors": GRADE_COLORS,
            "action_status": {"pass": "#2a9d8f", "fail": "#e63946"},
            "note": "路线点颜色按浑浊等级；动作标记绿色达标、红色未达标。",
        },
        "lecture_summary": report["teaching_brief"],
        "training_hints": report["training_hints"],
        "unmet_by_action_node": report["unmet_by_action_node"],
    }


def _escape(text: Any) -> str:
    return (
        str(text)
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def build_route_svg(route_map: dict[str, Any]) -> str:
    """Render a deterministic teaching overview without third-party libraries."""
    x_min, x_max = route_map["view"]["x_range_m"]
    y_min, y_max = route_map["view"]["y_range_m"]
    width, height = 1200, 820
    margin_left, margin_top = 70, 70
    plot_width, plot_height = 1030, 600

    def px(x: float) -> float:
        return margin_left + (float(x) - float(x_min)) / (float(x_max) - float(x_min)) * plot_width

    def py(y: float) -> float:
        # North-up: larger y is higher on the page.
        return margin_top + (1.0 - (float(y) - float(y_min)) / (float(y_max) - float(y_min))) * plot_height

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="#f7f4ec"/>',
        f'<text x="{margin_left}" y="38" font-size="24" font-family="sans-serif" fill="#1f2933">'
        f'{_escape(route_map["project_id"])} · 标注路线图</text>',
        f'<rect x="{margin_left}" y="{margin_top}" width="{plot_width}" height="{plot_height}" '
        'fill="#dbeff2" stroke="#9fb8bd"/>',
    ]

    for zone in route_map["turbidity_zones"]:
        x1, x2 = px(zone["x_min_m"]), px(zone["x_max_m"])
        y1, y2 = py(zone["y_max_m"]), py(zone["y_min_m"])
        lines.append(
            f'<rect x="{x1:.1f}" y="{y1:.1f}" width="{max(1.0, x2 - x1):.1f}" '
            f'height="{max(1.0, y2 - y1):.1f}" fill="#7f8c8d" fill-opacity="0.10" '
            f'stroke="#7f8c8d" stroke-dasharray="5 4"><title>{_escape(zone["name"])}</title></rect>'
        )

    for segment in route_map["segments"]:
        points = segment["polyline"]
        if not points:
            continue
        path_parts = []
        for point in points:
            path_parts.append(f'{px(point["x_m"]):.1f},{py(point["y_m"]):.1f}')
        lines.append(
            f'<polyline points="{" ".join(path_parts)}" fill="none" stroke="#334e68" '
            'stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/>'
        )
        for point in points[:: max(1, len(points) // 14)]:
            color = GRADE_COLORS.get(str(point["turbidity_grade"]), "#666")
            lines.append(
                f'<circle cx="{px(point["x_m"]):.1f}" cy="{py(point["y_m"]):.1f}" r="4.2" '
                f'fill="{color}" stroke="#ffffff" stroke-width="1"/>'
            )
        midpoint = points[len(points) // 2]
        lines.append(
            f'<text x="{px(midpoint["x_m"]) + 8:.1f}" y="{py(midpoint["y_m"]) - 8:.1f}" '
            f'font-size="14" font-family="sans-serif" fill="#334e68">{_escape(segment["id"])} {_escape(segment["name"])}</text>'
        )

    for action in route_map["actions"]:
        marker = action["marker"]
        color = "#2a9d8f" if action["pass"] else "#e63946"
        x1, y1 = px(marker["x_m"]), py(marker["y_m"])
        ref = action["reference"]
        x2, y2 = px(ref["x_m"]), py(ref["y_m"])
        lines.append(
            f'<line x1="{x1:.1f}" y1="{y1:.1f}" x2="{x2:.1f}" y2="{y2:.1f}" '
            f'stroke="{color}" stroke-width="1.4" stroke-dasharray="4 3" opacity="0.75"/>'
        )
        lines.append(
            f'<circle cx="{x2:.1f}" cy="{y2:.1f}" r="3.5" fill="#ffffff" stroke="{color}" stroke-width="1.5"/>'
        )
        lines.append(
            f'<circle cx="{x1:.1f}" cy="{y1:.1f}" r="7.5" fill="{color}" stroke="#ffffff" stroke-width="2">'
            f'<title>{_escape(action["label"])} · {float(action["visual_distance_m"]):.2f}m</title></circle>'
        )
        lines.append(
            f'<text x="{x1 + 10:.1f}" y="{y1 - 10:.1f}" font-size="13" font-family="sans-serif" '
            f'fill="#1f2933">{_escape(action["id"])} {"✓" if action["pass"] else "!"}</text>'
        )

    legend_y = 720
    lines.append(
        f'<text x="{margin_left}" y="{legend_y}" font-size="16" font-family="sans-serif" fill="#1f2933">'
        '浑浊等级：</text>'
    )
    offset = margin_left + 100
    for grade, color in GRADE_COLORS.items():
        lines.append(f'<circle cx="{offset}" cy="{legend_y - 5}" r="7" fill="{color}"/>')
        lines.append(
            f'<text x="{offset + 13}" y="{legend_y}" font-size="14" font-family="sans-serif" '
            f'fill="#1f2933">{_escape(grade)}</text>'
        )
        offset += 105
    lines.append(
        f'<text x="{margin_left}" y="{legend_y + 34}" font-size="15" font-family="sans-serif" '
        f'fill="#1f2933">{_escape(route_map["lecture_summary"]["headline"])}</text>'
    )
    lines.append(
        f'<text x="{margin_left}" y="{legend_y + 60}" font-size="13" font-family="sans-serif" '
        f'fill="#52606d">绿色动作=达标，红色动作=未达标；虚线指向参照目标，颜色表示浑浊等级。</text>'
    )
    lines.append("</svg>")
    return "\n".join(lines)
