"""Human-readable terminal rendering for the local workbench."""

from typing import Any, Dict, List

import numpy as np

from .errors import WorkbenchError
from .engine import RunResult


def _fmt_row(values, digits: int = 4) -> str:
    return "[" + ", ".join(f"{float(v):.{digits}f}" for v in values) + "]"


def render_mesh_info(mesh) -> str:
    names = ", ".join(mesh.feature_names) or "(未命名)"
    return (
        f"网格 {mesh.name}: 顶点 N={mesh.n_vertices}, 三角面 F={mesh.n_faces}, "
        f"特征维度 D={mesh.feature_dim}\n"
        f"  特征列: {names}\n"
        f"  来源: {mesh.source}"
    )


def render_windows(record: Dict[str, Any]) -> str:
    lines = ["** 分块窗口（沿顶点顺序） **"]
    for win in record["windows"]:
        tail = " [尾块]" if win["is_tail"] else ""
        lines.append(
            f"  W{win['window_id']:>2}: {win['coverage_range']:<10} "
            f"count={win['count']:<2}/{win['window_size']}{tail} "
            f"vertices={win['vertex_indices']}"
        )
    return "\n".join(lines)


def render_pooling(record: Dict[str, Any], max_rows: int = 12) -> str:
    lines = ["** 池化特征与响应顶点 **"]
    pooling = record.get("pooling", {})
    max_p = pooling.get("max")
    if max_p:
        lines.append("  [最大池化] 平局取最小编号顶点:")
        values = max_p["values"]
        response = max_p["response_index"]
        for k, row in enumerate(values[:max_rows]):
            lines.append(
                f"    W{k:<2} max={_fmt_row(row)}  response={response[k]}"
            )
        if len(values) > max_rows:
            lines.append(f"    ... 其余 {len(values) - max_rows} 个窗口见 JSON 记录")
    avg_p = pooling.get("avg")
    if avg_p:
        lines.append("  [平均池化] 均值与贡献权重（权重和=1）:")
        for k, row in enumerate(avg_p["values"][:max_rows]):
            win = avg_p["windows"][k]
            weights = win["contribution_weights"]
            wdesc = ", ".join(
                f"v{v}:{w:.4f}" for v, w in zip(win["vertices"], weights)
            )
            tail = " 尾块" if win["is_tail"] else ""
            lines.append(f"    W{k:<2} avg={_fmt_row(row)}{tail}")
            lines.append(f"         权重 {wdesc}")
    return "\n".join(lines)


def render_attribution(record: Dict[str, Any], max_vertices: int = 40) -> str:
    attr = record["attribution"]
    summary = attr["diff_summary"]
    lines = [
        "** 边界重叠归属报告 **",
        f"  规则: {attr['rule']}",
        f"  覆盖计数分布(覆盖顶点数: 顶点数): {attr['coverage_histogram']}",
        f"  重叠顶点 {summary['overlap_vertices']} 个: "
        f"{attr['overlap_vertex_indices']}",
        f"  未覆盖顶点: {attr['uncovered_vertex_indices'] or '无'}",
        f"  差异清单 {summary['diff_entries']} 条；其中最大响应与统一归属冲突 "
        f"{summary['max_response_conflicts']} 条；同起点池化裁决 "
        f"{summary['same_start_tiebreaks']} 处",
    ]
    lines.append("  逐顶点归属:")
    for vr in attr["vertex_reports"][:max_vertices]:
        flags = ",".join(vr["difference_types"]) or "-"
        lines.append(
            f"    v{vr['vertex']:<3} covers={vr['covered_windows']} "
            f"cnt={vr['coverage_count']} -> 归属 W{vr['attributed_window']} "
            f"[{vr['rule_decision']}] pool={vr['attributed_pool_type']} "
            f"flags={flags}"
        )
    if len(attr["vertex_reports"]) > max_vertices:
        lines.append(
            f"    ... 其余 {len(attr['vertex_reports']) - max_vertices} 个顶点见 JSON"
        )
    lines.append("  差异清单（边界重叠逐条）:")
    for diff in attr["diff_list"][:max_vertices]:
        max_info = diff["max_pool"]
        lines.append(
            f"    - v{diff['vertex']} 覆盖 W{diff['covered_windows']} -> "
            f"W{diff['unified_attributed_window']} ({diff['rule_decision']}); "
            f"max响应窗={max_info['response_windows']} "
            f"冲突={max_info['conflicts_with_unified_rule']}; "
            f"avg成员窗={diff['avg_pool']['member_windows']}"
        )
    return "\n".join(lines)


def render_upsample(record: Dict[str, Any], head_rows: int = 6) -> str:
    up = record.get("upsample", {})
    plan = up.get("weight_plan", {})
    lines = [
        "** 双线性上采样回顶点 **",
        f"  坐标模式: {plan.get('coordinate_mode')}; "
        f"夹取顶点: {plan.get('clamped_vertex_indices')}",
        f"  输出形状: {up.get('output_shape')}（与池化特征维度一一对应）",
    ]
    for pt, rows in up.get("features_by_pool", {}).items():
        lines.append(f"  [{pt}] 上采样特征前 {min(head_rows, len(rows))} 行:")
        for i, row in enumerate(rows[:head_rows]):
            lines.append(f"    v{i}: {_fmt_row(row)}")
    return "\n".join(lines)


def render_conservation(record: Dict[str, Any]) -> str:
    lines = ["** 梯度分配与守恒校验 **"]
    for pt, rep in record.get("conservation", {}).items():
        status = rep["status"]
        lines.append(
            f"  [{pt}] 状态={status} 容差={rep['tolerance']:g} "
            f"gP总和={rep['total_pool_grad_sum']:.10g} "
            f"gF总和={rep['total_vertex_grad_sum']:.10g} "
            f"总残差={rep['total_residual']:+.3e} "
            f"最大窗口残差={rep['max_abs_window_residual']:+.3e}"
        )
        up_layer = rep.get("upsample_layer")
        if up_layer:
            lines.append(
                f"    上采样层: gU和={up_layer['upstream_grad_sum']:.10g} "
                f"gP和={up_layer['pool_grad_sum']:.10g} "
                f"残差={up_layer['residual']:+.3e} ok={up_layer['ok']}"
            )
        for wc in rep["window_checks"]:
            mark = "OK " if wc["ok"] else "BAD"
            lines.append(
                f"    [{mark}] W{wc['window_id']:<2} "
                f"pool_grad={wc['pool_grad_sum']:.10g} "
                f"allocated={wc['allocated_grad_sum']:.10g} "
                f"residual={wc['residual']:+.3e}"
            )
        for viol in rep["violations"]:
            lines.append(f"    !! 违规: {viol['detail']}")
        ok_vertices = sum(1 for vc in rep["vertex_checks"] if vc["ok"])
        lines.append(
            f"    逐顶点校验: {ok_vertices}/{rep['n_vertex_checks']} 个顶点残差在容差内"
        )
    return "\n".join(lines)


def render_run(result: RunResult, full: bool = True) -> str:
    record = result.record
    sections = [
        render_mesh_info(result.mesh),
        render_windows(record),
        render_pooling(record),
        render_attribution(record),
        render_upsample(record),
        render_conservation(record),
    ]
    if not full:
        sections = [sections[0], sections[1], sections[5]]
    header = (
        f"===== 运行 {record['run_id']} @ {record['timestamp']} "
        f"status={record['status']} ====="
    )
    return header + "\n\n" + "\n\n".join(sections) + "\n"


def render_workbench_error(error: WorkbenchError) -> str:
    lines = [f"[{error.code}] {error.message}"]
    details = error.details or {}
    conservation = details.get("conservation")
    if conservation:
        for viol in conservation.get("violations", []):
            lines.append(
                f"  - 偏差窗口 W{viol.get('window_id')} 池化类型 "
                f"{viol.get('pool_type')}: 实测残差 "
                f"{viol.get('residual'):+.6e}（容差 "
                f"{viol.get('tolerance'):g}）{viol.get('detail', '')}"
            )
    else:
        for key, value in details.items():
            if key == "conservation":
                continue
            lines.append(f"  · {key}: {value}")
    return "\n".join(lines)
