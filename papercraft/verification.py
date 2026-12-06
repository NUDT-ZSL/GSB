from __future__ import annotations

from typing import Any

from . import __version__
from .geometry import GeometryResult
from .models import Plan
from .textures import TextureResult


def _element_refs(plan: Plan, connection_id: str, crease_id: str | None, face_ids: list[str]) -> list[dict[str, str]]:
    refs: list[dict[str, str]] = [{"type": "connection", "id": connection_id}]
    if crease_id:
        refs.append({"type": "crease", "id": crease_id})
    for face_id in face_ids:
        refs.append({"type": "face", "id": face_id})
    return refs


def build_verification_report(
    plan: Plan,
    geometry: GeometryResult,
    texture: TextureResult,
    *,
    texture_threshold: float = 0.42,
) -> dict[str, Any]:
    closure_failures: list[dict[str, Any]] = []
    angle_violations: list[dict[str, Any]] = []
    angle_measurements: list[dict[str, Any]] = []

    for record in geometry.connection_results:
        connection_id = record["connection_id"]
        low = float(record["angle_min_deg"])
        high = float(record["angle_max_deg"])
        actual = float(record["actual_angle_deg"])
        deviation = max(low - actual, actual - high, 0.0)
        direction = "below_min" if actual < low else ("above_max" if actual > high else "within_range")
        angle_measurements.append(
            {
                "connection_id": connection_id,
                "crease_id": record["crease_id"],
                "face_a_id": record["face_a_id"],
                "face_b_id": record["face_b_id"],
                "actual_angle_deg": actual,
                "angle_range_deg": [low, high],
                "deviation_deg": deviation,
                "status": direction,
            }
        )
        if deviation > 1e-9:
            angle_violations.append(
                {
                    "issue_category": "angle_over_limit",
                    "severity": "error",
                    "connection_id": connection_id,
                    "crease_id": record["crease_id"],
                    "face_ids": [record["face_a_id"], record["face_b_id"]],
                    "actual_angle_deg": actual,
                    "allowed_range_deg": [low, high],
                    "deviation_deg": deviation,
                    "direction": direction,
                    "message": (
                        f"连接边 {connection_id} 实际折叠角 {actual:.3f}° "
                        f"{'>' if direction == 'above_max' else '<'} 允许区间 [{low:g}°, {high:g}°]，"
                        f"偏差 {deviation:.3f}°。"
                    ),
                    "actionable_elements": _element_refs(
                        plan, connection_id, record["crease_id"], [record["face_a_id"], record["face_b_id"]]
                    ),
                }
            )

        tolerance = float(geometry.closure_tolerance_mm)
        if float(record["raw_max_error_mm"]) > tolerance:
            adjusted_ok = bool(record["ls_adjusted_closed"])
            closure_failures.append(
                {
                    "issue_category": "closure_failure",
                    "severity": "error",
                    "connection_id": connection_id,
                    "crease_id": record["crease_id"],
                    "face_ids": [record["face_a_id"], record["face_b_id"]],
                    "raw_max_error_mm": float(record["raw_max_error_mm"]),
                    "raw_rms_error_mm": float(record["raw_rms_error_mm"]),
                    "closure_tolerance_mm": tolerance,
                    "ls_adjusted_max_error_mm": float(record["ls_adjusted_max_error_mm"]),
                    "ls_adjusted_rms_error_mm": float(record["ls_adjusted_rms_error_mm"]),
                    "ls_adjusted_within_tolerance": adjusted_ok,
                    "rigid_translation_max_error_mm": float(
                        record.get(
                            "rigid_translation_max_error_mm",
                            record["ls_adjusted_max_error_mm"],
                        )
                    ),
                    "rigid_translation_closed": bool(
                        record.get("rigid_translation_closed", adjusted_ok)
                    ),
                    "pair_errors": record["raw_pair_errors"],
                    "message": (
                        f"连接边 {connection_id} 三维端点最大闭合误差 {record['raw_max_error_mm']:.6f} mm "
                        f"超过容差 {tolerance:g} mm；最小二乘调整后残余 "
                        f"{record['ls_adjusted_max_error_mm']:.6f} mm"
                        f"（{'进入容差' if adjusted_ok else '仍超差'}）；"
                        f"保持刚性折面的平移 LS 残余 "
                        f"{record.get('rigid_translation_max_error_mm', record['ls_adjusted_max_error_mm']):.6f} mm。"
                    ),
                    "actionable_elements": _element_refs(
                        plan, connection_id, record["crease_id"], [record["face_a_id"], record["face_b_id"]]
                    ),
                }
            )

    texture_breaks: list[dict[str, Any]] = []
    for seam in texture.seam_results:
        if seam.get("raw_texture_break"):
            raw_scores = seam.get("raw_scores", {})
            post_scores = seam.get("post_correction_scores", {})
            texture_breaks.append(
                {
                    "issue_category": "texture_break",
                    "severity": "error",
                    "connection_id": seam["connection_id"],
                    "crease_id": seam.get("crease_id"),
                    "face_ids": seam.get("face_ids", []),
                    "edge_a_vertices": seam.get("edge_a_vertices", []),
                    "edge_b_vertices": seam.get("edge_b_vertices", []),
                    "endpoint_pairs": seam.get("endpoint_pairs", []),
                    "raw_combined_score": raw_scores.get("combined_score"),
                    "raw_pattern_profile_score": raw_scores.get("pattern_profile_score"),
                    "post_correction_combined_score": post_scores.get("combined_score"),
                    "continuity_blend_applied": True,
                    "corrected_within_threshold": bool(seam.get("continuity_corrected")),
                    "threshold": texture_threshold,
                    "message": (
                        f"连接边 {seam['connection_id']} 两侧纹理边界剖面不连续，"
                        f"综合断裂分数 {raw_scores.get('combined_score', float('nan')):.3f} "
                        f"> 阈值 {texture_threshold:g}；涉及折面 {', '.join(seam.get('face_ids', []))}。"
                    ),
                    "actionable_elements": _element_refs(
                        plan,
                        seam["connection_id"],
                        seam.get("crease_id"),
                        seam.get("face_ids", []),
                    ),
                }
            )

    all_issues = closure_failures + angle_violations + texture_breaks
    for index, issue in enumerate(all_issues, start=1):
        issue["report_issue_no"] = f"RPT-{index:03d}"

    raw_closed_count = sum(1 for record in geometry.connection_results if record["raw_closed"])
    adjusted_closed_count = sum(1 for record in geometry.connection_results if record["ls_adjusted_closed"])
    angle_ok_count = sum(1 for measurement in angle_measurements if measurement["status"] == "within_range")
    texture_continuous_raw_count = sum(1 for seam in texture.seam_results if not seam.get("raw_texture_break"))

    return {
        "schema": "papercraft-verification-report/1.0",
        "tool": f"papercraft-offline {__version__}",
        "plan_id": plan.plan_id,
        "title": plan.raw.get("title", "") if plan.raw else "",
        "seed": plan.seed,
        "angle_convention": "unsigned angle between transformed face normals, degrees",
        "closure_tolerance_mm": geometry.closure_tolerance_mm,
        "texture_break_threshold": texture_threshold,
        "summary": {
            "connection_count": len(plan.connections),
            "face_count": len(plan.faces),
            "crease_count": len(plan.creases),
            "closure_raw_closed_count": raw_closed_count,
            "closure_ls_adjusted_closed_count": adjusted_closed_count,
            "angle_within_range_count": angle_ok_count,
            "texture_raw_continuous_seam_count": texture_continuous_raw_count,
            "closure_failure_count": len(closure_failures),
            "angle_violation_count": len(angle_violations),
            "texture_break_count": len(texture_breaks),
            "verification_passed": not all_issues,
        },
        "angle_measurements": angle_measurements,
        "closure_failures": closure_failures,
        "angle_violations": angle_violations,
        "texture_breaks": texture_breaks,
        "traceability": {
            "connection_ids": [connection.id for connection in plan.connections],
            "crease_ids": [crease.id for crease in plan.creases],
            "face_ids": [face.id for face in plan.faces],
        },
    }


def render_report_markdown(
    report: dict[str, Any],
    geometry: GeometryResult | None = None,
    texture: TextureResult | None = None,
) -> str:
    summary = report["summary"]
    lines: list[str] = []

    def refs_text(issue: dict[str, Any]) -> str:
        return ", ".join(f"`{item['id']}`" for item in issue["actionable_elements"])

    lines.append(f"# 展开图拓扑一致性核验报告：{report['plan_id']}")
    lines.append("")
    if report.get("title"):
        lines.append(f"题目：{report['title']}")
        lines.append("")
    lines.append(f"工具：`{report['tool']}`  ")
    lines.append(f"固定种子：`{report.get('seed')}`  ")
    lines.append(f"角度约定：{report['angle_convention']}  ")
    lines.append(f"闭合容差：`{report['closure_tolerance_mm']:g} mm`；纹理断裂阈值：`{report['texture_break_threshold']:g}`")
    lines.append("")
    lines.append("## 结论摘要")
    lines.append("")
    lines.append(
        f"- 连接边总数：{summary['connection_count']}；折面：{summary['face_count']}；折线：{summary['crease_count']}"
    )
    lines.append(
        f"- 原始运动学闭合：{summary['closure_raw_closed_count']}/{summary['connection_count']}；"
        f"最小二乘调整后闭合：{summary['closure_ls_adjusted_closed_count']}/{summary['connection_count']}"
    )
    lines.append(f"- 角度在允许区间：{summary['angle_within_range_count']}/{summary['connection_count']}")
    lines.append(f"- 原始纹理连续接缝：{summary['texture_raw_continuous_seam_count']}/{summary['connection_count']}")
    lines.append(
        f"- 问题计数：闭合失败 {summary['closure_failure_count']}，角度超限 {summary['angle_violation_count']}，"
        f"纹理断裂 {summary['texture_break_count']}"
    )
    lines.append(
        f"- 核验结论：{'✅ 通过，未发现拓扑/角度/纹理断裂问题' if summary['verification_passed'] else '❌ 未通过，需按下列编号修改展开图元素'}"
    )
    lines.append("")

    if report["closure_failures"]:
        lines.append("## 连接边闭合失败")
        lines.append("")
        lines.append("| 报告编号 | 连接边 | 折线 | 所属折面 | 原始最大误差 mm | 顶点LS调整 mm | 刚性平移LS mm | 处理结论 | 可修改元素 |")
        lines.append("| --- | --- | --- | --- | ---: | ---: | ---: | --- | --- |")
        for issue in report["closure_failures"]:
            resolution = "LS调整后进入容差" if issue["ls_adjusted_within_tolerance"] else "LS调整后仍超差"
            refs = ", ".join(item["id"] for item in issue["actionable_elements"])
            lines.append(
                f"| {issue['report_issue_no']} | `{issue['connection_id']}` | "
                f"`{issue.get('crease_id') or '—'}` | {', '.join(f'`{face}`' for face in issue['face_ids'])} | "
                f"{issue['raw_max_error_mm']:.6f} | {issue['ls_adjusted_max_error_mm']:.6f} | "
                f"{issue['rigid_translation_max_error_mm']:.6f} | {resolution} | {refs} |"
            )
        lines.append("")
        for issue in report["closure_failures"]:
            lines.append(f"- {issue['report_issue_no']}：{issue['message']}")
            lines.append(f"  - 定位：连接边 `{issue['connection_id']}`；端点配对：")
            for pair in issue["pair_errors"]:
                lines.append(
                    f"    - `{pair['a_vertex_id']}` ↔ `{pair['b_vertex_id']}`，误差 {pair['endpoint_error_mm']:.6f} mm"
                )
        lines.append("")

    if report["angle_violations"]:
        lines.append("## 折叠角度超限")
        lines.append("")
        lines.append("| 报告编号 | 连接边 | 折线 | 所属折面 | 实际角度° | 允许区间° | 偏差° | 方向 |")
        lines.append("| --- | --- | --- | --- | ---: | --- | ---: | --- |")
        for issue in report["angle_violations"]:
            low, high = issue["allowed_range_deg"]
            direction = "低于下限" if issue["direction"] == "below_min" else "高于上限"
            lines.append(
                f"| {issue['report_issue_no']} | `{issue['connection_id']}` | "
                f"`{issue.get('crease_id') or '—'}` | {', '.join(f'`{face}`' for face in issue['face_ids'])} | "
                f"{issue['actual_angle_deg']:.3f} | `[{low:g}, {high:g}]` | {issue['deviation_deg']:.3f} | {direction} |"
            )
        lines.append("")
        for issue in report["angle_violations"]:
            lines.append(f"- {issue['report_issue_no']}：{issue['message']}")
            lines.append(
                f"  - 可修改元素：{refs_text(issue)}"
            )
        lines.append("")

    if report["texture_breaks"]:
        lines.append("## 纹理在折线处断裂")
        lines.append("")
        lines.append("| 报告编号 | 连接边 | 折线/接缝 | 涉及折面 | 断裂分数 | 校正后分数 | 端点 |")
        lines.append("| --- | --- | --- | --- | ---: | ---: | --- |")
        for issue in report["texture_breaks"]:
            endpoints = "; ".join(f"{left}↔{right}" for left, right in issue["endpoint_pairs"])
            lines.append(
                f"| {issue['report_issue_no']} | `{issue['connection_id']}` | "
                f"`{issue.get('crease_id') or '边界配对'}` | {', '.join(f'`{face}`' for face in issue['face_ids'])} | "
                f"{issue['raw_combined_score']:.3f} | {issue['post_correction_combined_score']:.3f} | {endpoints} |"
            )
        lines.append("")
        for issue in report["texture_breaks"]:
            lines.append(f"- {issue['report_issue_no']}：{issue['message']}")
            lines.append(
                f"  - 断裂边顶点：A 侧 `{', '.join(issue['edge_a_vertices'])}`；B 侧 `{', '.join(issue['edge_b_vertices'])}`"
            )
            lines.append(
                f"  - 可修改元素：{refs_text(issue)}"
            )
        lines.append("")

    if not all(
        [report["closure_failures"], report["angle_violations"], report["texture_breaks"]]
    ):
        lines.append("## 核验明细")
        lines.append("")
        lines.append("| 连接边 | 实际角度° | 区间° | 闭合原始误差 mm | LS调整误差 mm | 纹理分数 |")
        lines.append("| --- | ---: | --- | ---: | ---: | ---: |")
        texture_by_connection = (
            {item["connection_id"]: item for item in texture.seam_results} if texture else {}
        )
        geometry_by_connection = (
            {item["connection_id"]: item for item in geometry.connection_results} if geometry else {}
        )
        for measurement in report["angle_measurements"]:
            cid = measurement["connection_id"]
            geometry_record = geometry_by_connection[cid]
            texture_record = texture_by_connection.get(cid, {})
            raw_score = texture_record.get("raw_scores", {}).get("combined_score", float("nan"))
            lines.append(
                f"| `{cid}` | {measurement['actual_angle_deg']:.3f} | "
                f"`[{measurement['angle_range_deg'][0]:g}, {measurement['angle_range_deg'][1]:g}]` | "
                f"{geometry_record['raw_max_error_mm']:.6f} | "
                f"{geometry_record['ls_adjusted_max_error_mm']:.6f} | {raw_score:.3f} |"
            )
        lines.append("")

    lines.append("## 可追溯编号")
    lines.append("")
    lines.append(f"- 展开图编号：`{report['plan_id']}`")
    lines.append(f"- 折面：{', '.join(f'`{face_id}`' for face_id in report['traceability']['face_ids'])}")
    lines.append(f"- 折线：{', '.join(f'`{crease_id}`' for crease_id in report['traceability']['crease_ids']) or '无'}")
    lines.append(f"- 连接边：{', '.join(f'`{connection_id}`' for connection_id in report['traceability']['connection_ids'])}")
    lines.append("")
    lines.append("报告由本地离线工具生成；几何、纹理数组与 SQLite 记录使用同一固定输入和固定算法。")
    lines.append("")
    return "\n".join(lines)


def render_validation_markdown(issues: list[Any], plan_id: str) -> str:
    errors = [issue for issue in issues if issue.severity == "error"]
    warnings = [issue for issue in issues if issue.severity != "error"]
    lines = [
        f"# 展开图校验错误清单：{plan_id}",
        "",
        f"错误 {len(errors)} 项，警告 {len(warnings)} 项；已拒绝进入三维生成流程。",
        "",
        "| 错误编号 | 代码 | 元素类型 | 元素编号 | 原因 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for index, issue in enumerate(issues, start=1):
        lines.append(
            f"| E-{index:03d} | `{issue.code}` | {issue.element_type} | "
            f"`{issue.element_id or '—'}` | {issue.message} |"
        )
    lines.append("")
    for index, issue in enumerate(errors, start=1):
        lines.append(f"- `E-{index:03d}` [{issue.code}] {issue.element_type} `{issue.element_id or '—'}`：{issue.message}")
    if warnings:
        lines.append("")
        lines.append("## 警告")
        for issue in warnings:
            lines.append(f"- [{issue.code}] `{issue.element_id or '—'}`：{issue.message}")
    lines.append("")
    return "\n".join(lines)
