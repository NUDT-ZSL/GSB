"""把结构化审计结论渲染为分析员可读的 Markdown 报告。"""

from __future__ import annotations

import json


def _status(ok: bool) -> str:
    return "✅ 通过" if ok else "❌ 不通过"


def render_markdown(result: dict, resources: dict | None = None) -> str:
    lines = []
    cfg = result["config"]
    ref_meta = result["reference_metadata"]
    coverage = ref_meta["coverage"]
    base = result["base_scale"]
    append = lines.append

    append("# 电梯遥测窗口续接对齐审计报告")
    append("")
    append(f"- 总体结论：**{_status(result['overall_ok'])}**")
    append(f"- 模型权重指纹：`{result['model_fingerprint'][:16]}…`")
    append(f"- 数值界限：r1（输出绝对偏差/边界跳变/快照/隔离）= {cfg['r1_abs_tol']:.0e}；"
           f"r2（输出与梯度相对偏差）= {cfg['r2_rel_tol']:.0e}")
    append("")

    append("## 1. 独立全序列参考覆盖范围（可追溯输入）")
    append("")
    append(f"- 序列条数：{coverage['sequence_count']}；最大步数：{coverage['max_steps']}；"
           f"有效遥测步数：{coverage['valid_step_count']}；dtype：{coverage['dtype']}")
    forms = coverage["length_forms"]
    append(f"- 长度形态：空序列 {forms['empty']} 条、仅一步 {forms['single_step']} 条、"
           f"数十步 {forms['tens_of_steps']} 条、数百步 {forms['hundreds_of_steps']} 条")
    append("- 输入通道范围：")
    for name, stats in coverage["input_ranges"].items():
        if stats["min"] is None:
            append(f"  - {name}: 无有效观测")
        else:
            append(f"  - {name}: min={stats['min']:.4f}, "
                   f"max={stats['max']:.4f}, mean={stats['mean']:.4f}")
    append("- 逐序列清单（长度与缺测比例）：")
    for item in coverage["sequences"]:
        append(f"  - `{item['seq_id']}`：长度 {item['length']}，"
               f"缺测比例 {item['missing_ratio']:.2%}")
    append("")

    append("## 2. 批大小 × 窗口切分：逐位置输出对齐（r1/r2）")
    append("")
    append("| 批大小 | 切分方案 | 边界数 | 结论 | 最大绝对偏差 | 最大相对偏差 | 最大边界跳变误差 |")
    append("| --- | --- | --- | --- | --- | --- | --- |")
    for record in base["output_matrix"]:
        worst_abs = max(v["output_abs_max"] for v in record["verdicts"])
        worst_rel = max(v["output_rel_max"] for v in record["verdicts"])
        worst_jump = max(v["boundary_jump_max"] for v in record["verdicts"])
        append(f"| {record['batch_size']} | {record['schedule']} | "
               f"{len(record['boundaries'])} | {_status(record['trusted'])} | "
               f"{worst_abs:.3e} | {worst_rel:.3e} | {worst_jump:.3e} |")
    append("")

    append("## 3. 批大小 × 微批次：梯度对齐（r2）")
    append("")
    append("| 批大小 | 微批次行数 | 切分方案 | 结论 | 梯度最大相对偏差 |")
    append("| --- | --- | --- | --- | --- |")
    for record in base["gradient_matrix"]:
        append(f"| {record['batch_size']} | {record['microbatch_rows']} | "
               f"{record['schedule']} | {_status(record['trusted'])} | "
               f"{record['max_relative_error']:.3e} |")
    append("")

    append("## 4. 次序不变性与相邻序列隔离")
    append("")
    order = base["order_invariance"]
    append(f"- 批内次序置换后逐位置输出在 r1 内等价（最大差异 "
           f"{order['max_abs_diff_after_inverse_permute']:.3e}）："
           f"{_status(order['equivalent_within_r1'])}；"
           f"偏差结论不一致序列：{order['verdict_mismatches'] or '无'}")
    isolation = base["neighbor_isolation"]
    worst_iso = max(
        (item["max_abs_diff_vs_full_batch"] for item in isolation["details"]),
        default=0.0,
    )
    append(f"- 空/一步边界序列对相邻序列输出的最大影响：{worst_iso:.3e}；"
           f"隔离结论：{_status(isolation['trusted'])}")
    append("")

    append("## 5. 跨窗口快照凭据与稳定续推")
    append("")
    snap = base["snapshot"]
    append(f"- 快照切点：第 {snap['cut']} 步；凭据文件：`{snap['snapshot_file']}`")
    append(f"- 同输入重复取得快照逐元素稳定：{_status(snap['repeat_fingerprint_equal'])}")
    append(f"- 快照与全序列参考 carry 一致（最大差异 "
           f"{snap['carry_max_abs_diff_vs_reference']:.3e} ≤ r1）："
           f"{_status(snap['carry_matches_full_sequence_reference'])}")
    append(f"- 快照恢复后续推演最大绝对偏差：{snap['resume_max_abs_error']:.3e} "
           f"（界限 {snap['resume_tolerance']:.0e}），结论：{_status(snap['trusted'])}")
    append(f"- 落盘重载凭据稳定：{_status(snap['reload_stable'])}")
    append("")

    append("## 6. 故障注入反向验证（窗口 carry 丢失）")
    append("")
    fault = result["fault_injection"]
    append(f"- 审计是否捕获边界错位：{_status(fault['detected_boundary_misalignment'])}；"
           f"捕获违规条目数：{fault['violation_count']}")
    for violation in fault["sample_violations"][:5]:
        append(f"  - `{violation['seq_id']}` 边界 {violation['boundary']} "
               f"{violation['dimension']}/{violation['metric']} = "
               f"{violation['value']:.3e} > {violation['tolerance']:.0e}")
    append("")

    append("## 7. 三倍规模复核（条数与长度同步 ×3，界限不放宽）")
    append("")
    scaled = result["scaled_x3"]
    scaled_cov = scaled["coverage"]
    append(f"- 规模：{scaled_cov['sequence_count']} 条序列，最大步数 "
           f"{scaled_cov['max_steps']}，有效步数 {scaled_cov['valid_step_count']}")
    append(f"- 输出配置通过 {scaled['output_trusted_configs']}/{scaled['output_total_configs']}；"
           f"梯度配置通过 {scaled['gradient_trusted_configs']}/{scaled['gradient_total_configs']}；"
           f"界限放宽：{scaled['limits_relaxed']}；结论：{_status(scaled['alignment_ok'])}")
    append("")

    if resources:
        append("## 8. 峰值常驻内存与有效步数吞吐")
        append("")
        append(f"- 原始规模峰值 RSS：{resources['base_peak_rss_mib']:.1f} MiB；"
               f"3 倍规模峰值 RSS：{resources['scaled_peak_rss_mib']:.1f} MiB；"
               f"增幅 {resources['memory_growth_ratio']:.2f}×（上限 "
               f"{resources['memory_limit_mib']:.0f} MiB / {cfg['scale_growth_limit']}×）")
        append(f"- 原始规模最低吞吐：{resources['base_min_throughput_sps']:.0f} 步/秒；"
               f"3 倍规模最低吞吐：{resources['scaled_min_throughput_sps']:.0f} 步/秒；"
               f"降幅 {resources['throughput_drop_ratio']:.2%}（下限 "
               f"{resources['min_throughput_sps']:.0f} 步/秒，降幅上限 "
               f"{cfg['scale_throughput_drop_limit']:.0%}）")
        append(f"- 内存结论：{_status(resources['memory_ok'])}；"
               f"吞吐结论：{_status(resources['throughput_ok'])}；"
               f"规模结论：{_status(resources['scale_ok'])}")
        append("")

    append("## 9. 逐序列偏差清单（业务要求 7）")
    append("")
    if not result["violations"]:
        append("正常链路下无任何超界偏差：所有序列在所有窗口边界的输出与梯度均与独立参考对齐，"
               "观察到的缓慢上升趋势可归因于电梯真实劣化，而非窗口续接错位。")
    else:
        append("| 序列 | 边界 | 维度 | 指标 | 观测值 | 界限 |")
        append("| --- | --- | --- | --- | --- | --- |")
        for violation in result["violations"]:
            append(f"| `{violation['seq_id']}` | {violation['boundary']} | "
                   f"{violation['dimension']} | {violation['metric']} | "
                   f"{violation['value']:.3e} | {violation['tolerance']:.0e} |")
    append("")
    append("> 外推说明：参考覆盖的长度形态、缺测比例与输入范围见第 1 节；"
           "超出该范围（更长周期、不同工况输入分布）的批次应先扩充参考集再引用本结论。")
    return "\n".join(lines)


def write_reports(result: dict, resources: dict | None, out_dir: str) -> tuple[str, str]:
    import os

    os.makedirs(out_dir, exist_ok=True)
    json_path = os.path.join(out_dir, "audit_result.json")
    md_path = os.path.join(out_dir, "audit_report.md")
    payload = dict(result)
    if resources:
        payload["resources"] = resources
    with open(json_path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    with open(md_path, "w", encoding="utf-8") as fh:
        fh.write(render_markdown(result, resources))
    return json_path, md_path
