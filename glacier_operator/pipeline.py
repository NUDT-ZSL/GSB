"""处理编排：全量+分块双路径、产物写出、批量聚合统计与运行摘要。"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any

from . import report, stats as stats_mod
from .engine import compare_paths, run_chunked, run_full


def process_case(case: dict, out_dir: str, traj_dir: str, write_artifacts: bool = True) -> dict[str, Any]:
    full = run_full(case)
    chunked = run_chunked(case)
    parity = compare_paths(full, chunked)
    run = {"case": case, "full": full, "chunked": chunked, "parity": parity}
    if write_artifacts:
        run["artifact_paths"] = report.write_case_artifacts(run, out_dir, traj_dir)
    return run


def write_case_group_statistics(run: dict[str, Any], out_dir: str, stem: str = "group_statistics") -> dict[str, str]:
    """为单个用例导出其自身的“度量组合×冲突程度”分组统计（单组）。"""
    statistics = stats_mod.build_group_statistics(
        [
            {
                "case": run["case"],
                "records": run["full"]["records"],
                "decision": run["full"]["decision"],
            }
        ]
    )
    json_path = report.write_json(os.path.join(out_dir, f"{stem}.json"), statistics)
    rows = stats_mod.statistics_csv_rows(statistics)
    fields = list(stats_mod.STATISTICS_CSV_FIELDS)
    if rows:
        fields += [key for key in rows[0].keys() if key not in fields]
    csv_path = report.write_csv(os.path.join(out_dir, f"{stem}.csv"), rows, fields)
    return {"json": json_path, "csv": csv_path}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def process_batch(
    bundle: dict[str, Any],
    out_root: str = "output",
    res_root: str = "results",
    extra_cases: list[dict] | None = None,
) -> dict[str, Any]:
    """处理批量输入；每个用例产物在 output/cases/<case_id> 与 results/trajectory/<case_id>。"""
    report.ensure_dir(out_root)
    report.ensure_dir(res_root)
    runs: list[dict[str, Any]] = []
    case_entries = list(bundle["cases"]) + list(extra_cases or [])

    for case in case_entries:
        safe_case = case["case_id"].replace("/", "_")
        out_dir = os.path.join(out_root, "cases", safe_case)
        traj_dir = os.path.join(res_root, "trajectory", safe_case)
        runs.append(process_case(case, out_dir, traj_dir))

    statistics = stats_mod.build_group_statistics(
        [
            {"case": run["case"], "records": run["full"]["records"], "decision": run["full"]["decision"]}
            for run in runs
        ]
    )
    stats_json_path = report.write_json(os.path.join(out_root, "statistics_grouped.json"), statistics)
    csv_rows = stats_mod.statistics_csv_rows(statistics)
    stats_csv_path = report.write_csv(
        os.path.join(out_root, "statistics_grouped.csv"),
        csv_rows,
        stats_mod.STATISTICS_CSV_FIELDS
        + [key for key in csv_rows[0].keys() if key not in stats_mod.STATISTICS_CSV_FIELDS]
        if csv_rows
        else stats_mod.STATISTICS_CSV_FIELDS,
    )

    manifest = {
        "generated_at_utc": _now_iso(),
        "input_source": bundle.get("source"),
        "seed": bundle.get("seed")
        if bundle.get("seed") is not None
        else next((case.get("seed") for case in bundle["cases"] if case.get("seed") is not None), None),
        "case_count": len(runs),
        "cases": [
            {
                "case_id": run["case"]["case_id"],
                "title": run["case"].get("title"),
                "metric_combo": run["case"]["metrics"],
                "metric_combo_label": "+".join(
                    run["case"].get("metric_labels", {}).get(metric, metric)
                    for metric in run["case"]["metrics"]
                ),
                "k": run["case"]["k"],
                "candidate_count": len(run["case"]["candidate_ids"]),
                "chunk_size": run["case"]["chunk_size"],
                "conflict_level": run["full"]["decision"]["conflict_level"],
                "tie_group_size": run["full"]["decision"]["tie_group_size"],
                "selected_count": len(run["full"]["decision"]["selected_ids"]),
                "boundary_count": len(run["full"]["decision"]["boundary_candidate_ids"]),
                "parity_passed": run["parity"]["passed"],
                "out_dir": os.path.join(out_root, "cases", run["case"]["case_id"].replace("/", "_")),
                "traj_dir": os.path.join(
                    res_root, "trajectory", run["case"]["case_id"].replace("/", "_")
                ),
            }
            for run in runs
        ],
        "statistics_json": stats_json_path,
        "statistics_csv": stats_csv_path,
    }
    manifest_path = report.write_json(os.path.join(out_root, "batch_manifest.json"), manifest)

    summary_path = write_run_summary(
        os.path.join(out_root, "run_summary.md"), manifest, statistics, runs
    )

    return {
        "runs": runs,
        "statistics": statistics,
        "stats_json_path": stats_json_path,
        "stats_csv_path": stats_csv_path,
        "manifest_path": manifest_path,
        "summary_path": summary_path,
        "manifest": manifest,
    }


def write_run_summary(
    path: str, manifest: dict[str, Any], statistics: dict[str, Any], runs: list[dict[str, Any]]
) -> str:
    lines: list[str] = []
    lines.append("# 冰川边界候选融合裁决 — 运行摘要")
    lines.append("")
    lines.append(f"- 生成时间(UTC): {manifest['generated_at_utc']}")
    lines.append(f"- 输入来源: `{manifest['input_source']}`")
    lines.append(f"- 固定种子: `{manifest['seed']}`")
    lines.append(f"- 用例数: {manifest['case_count']}")
    lines.append("")
    lines.append("## 用例裁决一览")
    lines.append("")
    lines.append("| 用例 | 度量组合 | N | K | 分块 | 冲突程度 | 并列数 | 入选 | 边界落选 | 全量/分块一致 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for item in manifest["cases"]:
        combo = item.get("metric_combo_label") or "+".join(item["metric_combo"])
        lines.append(
            f"| {item['case_id']} | {combo} | {item['candidate_count']} | {item['k']} | "
            f"{item['chunk_size']} | {item['conflict_level']} | {item['tie_group_size']} | "
            f"{item['selected_count']} | {item['boundary_count']} | "
            f"{'是' if item['parity_passed'] else '否'} |"
        )
    lines.append("")
    lines.append("## 分组统计（度量组合 × 并列冲突程度）")
    lines.append("")
    lines.append("| 度量组合 | 冲突程度 | 用例数 | 并列截断次数 | 边界候选数 | 入选候选数 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for group in statistics["groups_by_combo_conflict"]:
        lines.append(
            f"| {group['metric_combo_label']} | {group['conflict_label']} | {group['case_count']} | "
            f"{group['tie_truncation_events']} | {group['boundary_candidate_total']} | "
            f"{group['selected_candidate_total']} |"
        )
    lines.append("")
    lines.append("## 入选候选度量贡献分布（按组合-冲突组聚合）")
    lines.append("")
    for group in statistics["groups_by_combo_conflict"]:
        lines.append(f"### {group['metric_combo_label']} / {group['conflict_label']}")
        lines.append("")
        lines.append("| 度量 | 入选候选贡献合计 | 平均贡献 | 占入选融合分比例 | 单候选平均占比 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for metric, dist in group["contribution_distribution"].items():
            mean_share = (
                f"{dist['mean_candidate_share']:.4f}"
                if dist["mean_candidate_share"] is not None
                else "-"
            )
            lines.append(
                f"| {metric} | {dist['sum_contribution']:.6f} | {dist['mean_contribution']:.6f} | "
                f"{dist['aggregate_share_of_selected_fusion']:.4f} | {mean_share} |"
            )
        lines.append("")
    lines.append("## 复跑命令")
    lines.append("")
    lines.append("```bash")
    lines.append("python3 run.py            # 重新生成固定种子样本并跑完整流水线+核对")
    lines.append("python3 run.py run -i input/glacier_batch_seed20261204.json")
    lines.append("python3 run.py test       # 单元/一致性/业务码测试")
    lines.append("```")
    lines.append("")
    return write_summary_file(path, "\n".join(lines))


def write_summary_file(path: str, content: str) -> str:
    report.ensure_dir(os.path.dirname(os.path.abspath(path)))
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)
    return path
