"""Truth comparison, human-readable reporting and map export."""

from __future__ import annotations

import math
from typing import Any

from .util import (
    angle_difference_deg,
    axial_angle_difference_deg,
    clean_value,
    sha256_json,
)


def _status(passed: bool) -> str:
    return "pass" if passed else "fail"


def build_report(
    project: dict[str, Any],
    truth: dict[str, Any] | None,
    axis: dict[str, Any],
    mesh: dict[str, Any],
    strokes: dict[str, Any],
    checks: dict[str, Any],
    incremental: dict[str, Any] | None = None,
) -> dict[str, Any]:
    config = project["config"]
    tolerances = config["tolerances"]
    axis_rows: list[dict[str, Any]] = []
    if truth is not None:
        truth_sections = truth.get("sections", {})
        for section in axis["sections"]:
            section_id = section["section_id"]
            true_section = truth_sections.get(section_id)
            if true_section is None:
                axis_rows.append(
                    {
                        "section_id": section_id,
                        "branch_id": section["branch_id"],
                        "status": "unverified",
                        "message": "no truth entry",
                    }
                )
                continue
            dx = float(section["center"][0]) - float(true_section["center"][0])
            dy = float(section["center"][1]) - float(true_section["center"][1])
            deviation = math.hypot(dx, dy)
            orientation_error = axial_angle_difference_deg(
                float(section["pca_angle_deg"]),
                float(true_section["cross_angle_deg"]),
            )
            heading_error = angle_difference_deg(
                float(section["heading_angle_deg"]),
                float(true_section["heading_deg"]),
            )
            passed = (
                deviation <= float(tolerances["axis"])
                and orientation_error <= float(tolerances["orientation_deg"])
            )
            axis_rows.append(
                {
                    "section_id": section_id,
                    "branch_id": section["branch_id"],
                    "chainage": section["chainage"],
                    "axis_deviation": deviation,
                    "orientation_error_deg": orientation_error,
                    "heading_error_deg": heading_error,
                    "axis_tolerance": float(tolerances["axis"]),
                    "orientation_tolerance_deg": float(
                        tolerances["orientation_deg"]
                    ),
                    "confidence": section["confidence"],
                    "weight_class": section["weight_class"],
                    "status": _status(passed),
                }
            )

    stroke_rows: list[dict[str, Any]] = []
    truth_layers = {
        layer["id"]: layer
        for layer in (truth or {}).get("strokes", {}).get("layers", [])
    }
    for segment in checks["width_segments"]:
        true_layer = truth_layers.get(segment["layer_id"])
        true_width = float(true_layer["width"]) if true_layer else float(
            segment["nominal_width"]
        )
        actual_error = max(
            float(segment["max_abs_width_error"]),
            abs(float(segment["nominal_width"]) - true_width),
        )
        passed = actual_error <= float(tolerances["stroke_width"])
        stroke_rows.append(
            {
                "branch_id": segment["branch_id"],
                "layer_id": segment["layer_id"],
                "nominal_width": segment["nominal_width"],
                "truth_width": true_width,
                "max_width_error": actual_error,
                "max_adjacent_width_jump": segment["max_adjacent_width_jump"],
                "tolerance": float(tolerances["stroke_width"]),
                "sample_count": segment["sample_count"],
                "status": _status(passed),
            }
        )

    corner_rows: list[dict[str, Any]] = []
    truth_junctions = {
        item["id"]: item for item in (truth or {}).get("junctions", [])
    }
    for junction in strokes["junctions"]:
        true_junction = truth_junctions.get(junction["id"])
        if true_junction is None:
            corner_rows.append(
                {
                    "junction_id": junction["id"],
                    "status": "unverified",
                    "fork_angle_deg": junction["fork_angle_deg"],
                    "fillet_radius": junction["fillet_radius"],
                }
            )
            continue
        angle_error = angle_difference_deg(
            float(junction["fork_angle_deg"]),
            float(true_junction["fork_angle_deg"]),
        )
        radius_error = abs(
            float(junction["fillet_radius"])
            - float(true_junction["fillet_outer_radius"])
        )
        passed = (
            angle_error <= float(tolerances["corner_angle_deg"])
            and radius_error <= float(tolerances["corner_radius"])
        )
        corner_rows.append(
            {
                "junction_id": junction["id"],
                "fork_angle_deg": junction["fork_angle_deg"],
                "truth_fork_angle_deg": true_junction["fork_angle_deg"],
                "fork_angle_error_deg": angle_error,
                "fillet_radius": junction["fillet_radius"],
                "truth_fillet_radius": true_junction["fillet_outer_radius"],
                "radius_error": radius_error,
                "join_method": junction["join_method"],
                "status": _status(passed),
            }
        )

    mesh_summary = mesh["summary"]
    mesh_checks = [
        {
            "branch_id": branch["id"],
            **branch.get("surface_checks", {}),
        }
        for branch in mesh["branches"]
    ]

    axis_failures = [row for row in axis_rows if row["status"] == "fail"]
    stroke_failures = [row for row in stroke_rows if row["status"] == "fail"]
    corner_failures = [row for row in corner_rows if row["status"] == "fail"]
    mesh_failures = [
        row
        for row in mesh_checks
        if row.get("parameter_space_flips", 0) > 0
        or row.get("degenerate_triangles", 0) > 0
    ]
    qc_error_count = int(checks["summary"]["error_count"])
    all_verified = (
        truth is not None
        and bool(axis_rows and stroke_rows)
        and all(row.get("status") != "unverified" for row in axis_rows)
        and all(row.get("status") != "unverified" for row in stroke_rows)
        and (
            not strokes["junctions"]
            or (
                bool(corner_rows)
                and all(row.get("status") != "unverified" for row in corner_rows)
            )
        )
    )
    overall_pass = (
        qc_error_count == 0
        and not axis_failures
        and not stroke_failures
        and not corner_failures
        and not mesh_failures
        and all_verified
    )
    if incremental is not None and not incremental.get("geometry_consistent", True):
        overall_pass = False

    report = {
        "schema": "mine-survey-report/v1",
        "project_id": project["project_id"],
        "project_profile": project.get("profile", "standard"),
        "truth_available": truth is not None,
        "tolerances": tolerances,
        "axis": {
            "section_count": len(axis_rows),
            "max_axis_deviation": max(
                (row["axis_deviation"] for row in axis_rows if "axis_deviation" in row),
                default=None,
            ),
            "max_orientation_error_deg": max(
                (
                    row["orientation_error_deg"]
                    for row in axis_rows
                    if "orientation_error_deg" in row
                ),
                default=None,
            ),
            "failure_count": len(axis_failures),
            "sections": axis_rows,
        },
        "stroke": {
            "segment_count": len(stroke_rows),
            "max_width_error": max(
                (row["max_width_error"] for row in stroke_rows), default=None
            ),
            "max_adjacent_width_jump": max(
                (row["max_adjacent_width_jump"] for row in stroke_rows),
                default=None,
            ),
            "failure_count": len(stroke_failures),
            "segments": stroke_rows,
        },
        "corners": {
            "junction_count": len(corner_rows),
            "failure_count": len(corner_failures),
            "junctions": corner_rows,
        },
        "mesh": {
            "summary": mesh_summary,
            "failure_count": len(mesh_failures),
            "branches": mesh_checks,
        },
        "qc": {**checks["summary"], "issues": checks["issues"]},
        "incremental": incremental,
        "geometry_fingerprint": sha256_json(
            {"axis": axis, "mesh": mesh, "strokes": strokes}
        ),
        "overall_pass": overall_pass,
        "status": "pass" if overall_pass else "fail",
    }
    return clean_value(report)


def report_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# 巷道勘察核验报告 `{report['project_id']}`",
        "",
        f"- 总状态：**{report['status']}**",
        f"- 真值可用：{'是' if report['truth_available'] else '否'}",
        f"- 几何指纹：`{report['geometry_fingerprint']}`",
        f"- QC 错误：{report['qc']['error_count']}，警告：{report['qc']['warning_count']}",
        "",
        "## 轴线与断面朝向",
        "",
        "| 断面 | 区段 | 轴线偏差 (m) | 朝向误差 (°) | 状态 |",
        "|---|---|---:|---:|---|",
    ]
    for row in report["axis"]["sections"]:
        if "axis_deviation" not in row:
            lines.append(
                f"| {row['section_id']} | {row['branch_id']} | - | - | {row['status']} |"
            )
            continue
        lines.append(
            "| {section_id} | {branch_id} | {dev:.6f} | {ori:.4f} | {status} |".format(
                section_id=row["section_id"],
                branch_id=row["branch_id"],
                dev=row["axis_deviation"],
                ori=row["orientation_error_deg"],
                status=row["status"],
            )
        )
    lines.extend(
        [
            "",
            "## 分层描边宽度",
            "",
            "| 区段 | 层 | 名义宽度 (m) | 最大误差 (m) | 相邻跳变 (m) | 状态 |",
            "|---|---|---:|---:|---:|---|",
        ]
    )
    for row in report["stroke"]["segments"]:
        lines.append(
            "| {branch} | {layer} | {nominal:.4f} | {error:.6f} | {jump:.6f} | {status} |".format(
                branch=row["branch_id"],
                layer=row["layer_id"],
                nominal=row["nominal_width"],
                error=row["max_width_error"],
                jump=row["max_adjacent_width_jump"],
                status=row["status"],
            )
        )
    lines.extend(
        [
            "",
            "## 分叉拐角",
            "",
            "| 接合 | 分叉角 (°) | 角度误差 (°) | 圆角半径 (m) | 半径误差 (m) | 状态 |",
            "|---|---:|---:|---:|---:|---|",
        ]
    )
    for row in report["corners"]["junctions"]:
        if "fork_angle_error_deg" not in row:
            lines.append(
                f"| {row['junction_id']} | {row['fork_angle_deg']:.4f} | - | "
                f"{row['fillet_radius']:.4f} | - | {row['status']} |"
            )
            continue
        lines.append(
            "| {jid} | {angle:.4f} | {ae:.4f} | {radius:.4f} | {re:.6f} | {status} |".format(
                jid=row["junction_id"],
                angle=row["fork_angle_deg"],
                ae=row["fork_angle_error_deg"],
                radius=row["fillet_radius"],
                re=row["radius_error"],
                status=row["status"],
            )
        )
    lines.extend(
        [
            "",
            "## 几何检测",
            "",
            f"- 自交：{report['qc'].get('self_intersection_count', 0)}",
            f"- 覆盖缺口：{report['qc'].get('coverage_gap_count', 0)}",
            f"- 宽度跳变：{report['qc'].get('width_jump_count', 0)}",
            f"- 镶嵌顶点/三角面：{report['mesh']['summary']['vertex_count']} / "
            f"{report['mesh']['summary']['triangle_count']}",
        ]
    )
    if report.get("incremental"):
        inc = report["incremental"]
        lines.extend(
            [
                "",
                "## 增量重算",
                "",
                f"- 模式：{inc.get('mode')}",
                f"- 复用镶嵌段：{len(inc.get('reused_mesh_spans', []))}",
                f"- 重算镶嵌段：{len(inc.get('recomputed_mesh_spans', []))}",
                f"- 复用描边段：{len(inc.get('reused_stroke_segments', []))}",
                f"- 重算描边段：{len(inc.get('recomputed_stroke_segments', []))}",
                f"- 与全量重算一致：{'是' if inc.get('geometry_consistent') else '否'}",
            ]
        )
    if report["qc"]["issue_count"]:
        lines.extend(["", "## 临界问题", ""])
        for issue in report["qc"].get("issues", []):
            lines.append(
                f"- `{issue['id']}` {issue['issue_code']} ({issue['severity']}): "
                f"{issue['message']}"
            )
    return "\n".join(lines).rstrip() + "\n"
