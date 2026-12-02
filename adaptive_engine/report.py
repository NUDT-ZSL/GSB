"""一致性、复用、代价对比与阈值增量复用的核验与报告。"""

from __future__ import annotations

from .executor import OUTPUT_COLUMNS


def compare_rows(baseline_rows, adaptive_rows):
    """逐行核对切片标识、版本号、空间字段与记录顺序。"""
    mismatches = []
    if len(baseline_rows) != len(adaptive_rows):
        mismatches.append({
            "row_no": None,
            "issue": "row_count",
            "baseline": len(baseline_rows),
            "adaptive": len(adaptive_rows),
        })
    limit = min(len(baseline_rows), len(adaptive_rows))
    for idx in range(limit):
        base, got = baseline_rows[idx], adaptive_rows[idx]
        if tuple(base) != tuple(got):
            field_diffs = {}
            for col, bv, gv in zip(OUTPUT_COLUMNS, base, got):
                if bv != gv:
                    field_diffs[col] = {"baseline": bv, "adaptive": gv}
            mismatches.append({
                "row_no": idx + 1,
                "issue": "field_mismatch",
                "fields": field_diffs,
            })
    return mismatches


def cost_comparison(job, baseline, adaptive):
    delta_scan = adaptive.total_scan_rows - baseline.total_scan_rows
    delta_cost = round(adaptive.total_cost - baseline.total_cost, 4)
    lower = delta_cost < 0
    reason = ""
    if not lower:
        if not adaptive.switched:
            exceeded = any(
                abs(p["relative_deviation"]) > p["threshold"]
                for p in adaptive.trace
            )
            if exceeded:
                reason = ("偏离超过阈值，但候选计划在批次边界的动态代价"
                          "不占优，保持当前计划")
            elif job["bias"] == "under":
                reason = "低估但未触发：各批次边界偏离均未超过阈值"
            elif job["bias"] == "over":
                reason = "高估方向：偏离未超过阈值，保持当前计划"
            else:
                reason = "静态假定接近实际，无需切换"
        else:
            reason = "已切换但切换过晚，节省不足以抵消切换前开销"
    return {
        "job_id": job["job_id"],
        "bias": job["bias"],
        "baseline_plan": baseline.chosen_first_plan,
        "adaptive_path": adaptive.plan_path,
        "switched": adaptive.switched,
        "baseline_scan_rows": baseline.total_scan_rows,
        "adaptive_scan_rows": adaptive.total_scan_rows,
        "scan_row_delta": delta_scan,
        "baseline_cost": baseline.total_cost,
        "adaptive_cost": adaptive.total_cost,
        "cost_delta": delta_cost,
        "adaptive_lower_cost": lower,
        "reason_if_not_lower": reason,
    }


def trace_to_dicts(result):
    return list(result.trace)


def run_summary(job, plans, baseline, adaptive, consistency_mismatches,
                persistence_checks):
    return {
        "job_id": job["job_id"],
        "bias": job["bias"],
        "static_assumptions": job["static_assumptions"],
        "actual_hint": job["actual_hint"],
        "candidate_plans": [p.to_dict() for p in plans],
        "baseline": {
            "plan": baseline.chosen_first_plan,
            "scan_rows": baseline.total_scan_rows,
            "cost": baseline.total_cost,
            "row_count": len(baseline.output_rows),
        },
        "adaptive": {
            "first_plan": adaptive.chosen_first_plan,
            "plan_path": adaptive.plan_path,
            "switched": adaptive.switched,
            "switch_batch": adaptive.switch_batch,
            "scan_rows": adaptive.total_scan_rows,
            "cost": adaptive.total_cost,
            "row_count": len(adaptive.output_rows),
        },
        "switch_trace": trace_to_dicts(adaptive),
        "reuse_records": adaptive.reuse,
        "consistency": {
            "identical": not consistency_mismatches,
            "mismatches": consistency_mismatches,
        },
        "persistence_checks": persistence_checks,
    }


def render_text_report(summary: dict) -> str:
    lines = []
    lines.append(f"作业 {summary['job_id']}（偏向={summary['bias']}）")
    lines.append("  候选计划（按静态代价升序）:")
    for idx, plan in enumerate(summary["candidate_plans"], 1):
        lines.append(
            f"    {idx}. {plan['name']} 预计扫描={plan['est_scan_rows']} "
            f"预计中间结果={plan['est_intermediate_rows']} "
            f"代价={plan['est_cost']} 上下界={plan['scan_bounds']}"
        )
    lines.append("  切换轨迹:")
    for point in summary["switch_trace"]:
        lines.append(
            f"    批次{point['batch_no']} plan={point['plan_at_point']} "
            f"累计扫描={point['cum_scan_rows']} "
            f"实际选择率={point['actual_spatial_selectivity']} "
            f"静态假定={point['static_spatial_selectivity']} "
            f"相对偏离={point['relative_deviation']} "
            f"阈值={point['threshold']} 判定={point['decision']} "
            f"({point['reason']})"
        )
    if summary["reuse_records"]:
        lines.append("  复用记录:")
        for rec in summary["reuse_records"]:
            lines.append(
                f"    批次{rec['batch_no']} 区间={rec['block_range']} "
                f"来源={rec['producing_plan']} 承载行={rec['carried_rows']} "
                f"去重键={rec['dedup_keys']} -> {rec['target_plan']}"
            )
    else:
        lines.append("  复用记录: 无（未发生切换）")
    lines.append(
        "  一致性: " + ("完全一致" if summary["consistency"]["identical"]
                       else f"不一致 {summary['consistency']['mismatches']}")
    )
    lines.append(
        "  持久化恢复: "
        + ", ".join(f"批次{c['batch_no']}恢复{c['restored_rows']}/"
                    f"直接{c['direct_rows']}行"
                    f"({'一致' if c['row_identical'] else '不一致'})"
                    for c in summary["persistence_checks"])
    )
    base, adap = summary["baseline"], summary["adaptive"]
    lines.append(
        f"  代价对比: 基准扫描={base['scan_rows']}行/代价={base['cost']} "
        f"自适应扫描={adap['scan_rows']}行/代价={adap['cost']}"
    )
    return "\n".join(lines)
