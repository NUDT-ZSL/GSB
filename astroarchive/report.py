"""把链路各阶段产物汇总成可人工复核的 Markdown 报告。"""

import json
import os

from .io_utils import write_csv


def _read_json(path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def build_report(out_dir):
    build_summary = _read_json(os.path.join(out_dir, "build_summary.json"))
    merge_plan = _read_json(os.path.join(out_dir, "merge_plan.json"))
    merge_exec = _read_json(os.path.join(out_dir, "merge_execution.json"))
    before_queries = _read_json(os.path.join(out_dir, "query_results_before_merge.json"))
    after_queries = _read_json(os.path.join(out_dir, "query_results_after_merge.json"))
    verification = _read_json(os.path.join(out_dir, "verification_summary.json"))
    stats_check = _read_json(os.path.join(out_dir, "stats_verification.json"))

    equivalence_rows = verification["prune_vs_full_scan"]
    write_csv(
        os.path.join(out_dir, "query_equivalence.csv"),
        [
            "query_id",
            "baseline_count",
            "pruned_count",
            "scanned_partition_count",
            "pruned_partition_count",
            "equivalent",
            "missing_in_pruned",
            "extra_in_pruned",
        ],
        equivalence_rows,
    )
    write_csv(
        os.path.join(out_dir, "merge_consistency.csv"),
        [
            "query_id",
            "before_hits",
            "after_hits",
            "identical",
            "missing_after_merge",
            "extra_after_merge",
            "field_mismatched_records",
        ],
        verification["pre_vs_post_merge"],
    )

    sample_manifest = _read_json(os.path.join(out_dir, "sample", "sample_manifest.json"))
    lines = [
        "# 天文台观测元数据归档链路复核报告",
        "",
        "## 1. 归档构建",
        "",
        f"- 固定种子：{sample_manifest['seed']}",
        f"- 原始记录数：{build_summary['raw_record_count']}",
        f"- 去重后保留记录数：{build_summary['retained_record_count']}",
        f"- 跨季重复淘汰记录数：{build_summary['superseded_record_count']}",
        f"- 初始活跃分区数：{build_summary['partition_count']}",
        f"- 落入多个候选分区的记录数：{build_summary['multi_candidate_record_count']}",
        f"- 空间网格：赤经 {build_summary['grid']['ra_bin_width']} 度 / 赤纬 {build_summary['grid']['dec_bin_width']} 度，重叠裕量 {build_summary['grid']['overlap_margin_deg']} 度",
        "",
        "## 2. 分区裁剪检索（合并前）",
        "",
        "| 查询 | 全表扫描命中 | 裁剪命中 | 扫描分区 | 裁剪分区 | 顺序无关等价 |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for row in equivalence_rows:
        lines.append(
            f"| {row['query_id']} | {row['baseline_count']} | {row['pruned_count']} | "
            f"{row['scanned_partition_count']} | {row['pruned_partition_count']} | "
            f"{'是' if row['equivalent'] else '否'} |"
        )

    lines.extend(
        [
            "",
            "### 空结果裁剪依据",
            "",
        ]
    )
    for result in before_queries["results"]:
        if result["hit_records"]:
            continue
        lines.append(f"- {result['query_id']} 未命中，裁剪分区 {result['pruned_partition_count']} 个：")
        reason_groups = {}
        for item in result["pruned_partitions"]:
            reason_groups.setdefault(item["prune_reason"], []).append(item["partition_id"])
        for reason, part_ids in reason_groups.items():
            sample = ", ".join(f"`{part_id}`" for part_id in part_ids[:3])
            lines.append(f"  - {reason}：{len(part_ids)} 个，例如 {sample}")

    lines.extend(
        [
            "",
            "## 3. 冷分区合并压缩计划",
            "",
            f"- 热度窗口：最近 {merge_plan['hot_seasons']} 个观测季保持热存；保存期限观察期 {merge_plan['save_term_seasons']} 季",
            f"- 相邻冷季区间：{', '.join(f'{run[0]}-{run[-1]}' for run in merge_plan['cold_runs'])}",
            f"- 合并前分区数：{merge_plan['before_partition_count']}",
            f"- 计划合并后分区数：{merge_plan['estimated_after_partition_count']}",
            f"- 分区数变化：{merge_plan['partition_count_delta']}",
            f"- 删除非主归属行：{merge_plan['superseded_membership_rows_removed']} 行",
            f"- 估算空间回收：{merge_plan['estimated_reclaimed_bytes']} 字节",
            f"- 实际 VACUUM 文件差值：{merge_exec['actual_file_reclaimed_bytes']} 字节",
            "",
            "### 合并理由与分组",
            "",
        ]
    )
    for block in merge_plan["blocks"]:
        lines.append(f"- 季 {block['cold_seasons'][0]}-{block['cold_seasons'][-1]}：{block['reason']}")
        lines.append(f"  - 合并分组数：{len(block['merge_groups'])}")
        for group in block["merge_groups"][:5]:
            lines.append(
                f"  - `{group['merged_partition_id']}` <- {', '.join(group['source_partition_ids'])}"
            )

    lines.extend(
        [
            "",
            "## 4. 合并前后一致性",
            "",
            "| 查询 | 合并前命中 | 合并后命中 | 逐条一致 |",
            "| --- | ---: | ---: | --- |",
        ]
    )
    for row in verification["pre_vs_post_merge"]:
        lines.append(
            f"| {row['query_id']} | {row['before_hits']} | {row['after_hits']} | "
            f"{'是' if row['identical'] else '否'} |"
        )

    lines.extend(
        [
            "",
            "## 5. 分区统计摘要复核",
            "",
            f"- 复核分区数：{stats_check['partition_count']}",
            f"- 摘要与逐记录重算全部吻合：{'是' if stats_check['all_stats_match'] else '否'}",
            f"- 偏差条目数：{len(stats_check['deviations'])}",
            "",
            "## 6. 验收结论",
            "",
            f"- 分区裁剪与全表扫描顺序无关等价：{'通过' if all(row['equivalent'] for row in equivalence_rows) else '不通过'}",
            f"- 合并前后同请求逐条一致：{'通过' if all(row['identical'] for row in verification['pre_vs_post_merge']) else '不通过'}",
            f"- 分区摘要与逐记录重算吻合：{'通过' if stats_check['all_stats_match'] else '不通过'}",
            f"- 总体验收：{'通过' if verification['overall_acceptance'] else '不通过'}",
            "",
        ]
    )
    report_path = os.path.join(out_dir, "run_report.md")
    with open(report_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines))
    return report_path

