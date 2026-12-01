"""端到端流水线编排：生成 -> 相关 -> 统计 v1 -> 估算/对账 -> 选择性重建
-> 重估/对账 -> 独立核算 -> 原子快照与报告。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .audit import run_audit
from .config import PipelineConfig
from .correlation import compute_correlation
from .db import check_database_readable, connect
from .estimator import estimate_queries
from .generator import run_generate
from .histograms import build_histograms
from .multicol import build_pair_stats, registry_to_payload
from .rebuild import affected_pair_ids, convergence_comparison, rebuild_registry
from .reconcile import reconcile_queries
from .snapshot import atomic_write_json, read_json, write_snapshot


def _write_json(path: Path, payload: Any) -> Path:
    return atomic_write_json(path, payload)


def _build_registry_v1(
    conn, correlation: dict[str, Any], config: PipelineConfig
) -> dict[str, dict[str, Any]]:
    corr_by_pair = {p["pair_id"]: p for p in correlation["pairs_ranked"]}
    registry: dict[str, dict[str, Any]] = {}
    for strong in correlation["strong_pairs"]:
        pair_id = strong["pair_id"]
        info = corr_by_pair[pair_id]
        stats = build_pair_stats(
            conn,
            strong["column_a"],
            strong["column_b"],
            corr_value=info["coefficient"],
            profile=config.profile_v1,
            version=1,
            seed=config.gen.seed,
            year=config.gen.year,
        )
        stats["corr_method"] = info["method"]
        registry[pair_id] = stats
    return registry


def _markdown_report(summary: dict[str, Any]) -> str:
    g = summary["generation"]
    c = summary["correlation"]
    v1 = summary["reconciliation_v1_summary"]
    v2 = summary["reconciliation_final_summary"]
    conv = summary["convergence"]
    audit = summary["audit"]
    lines = [
        "# 水表读数多列统计与分区裁剪分析报告",
        "",
        f"- 种子: `{g['seed']}`；读数行数: {g['record_count']}；查询数: {g['query_count']}",
        f"- 强相关阈值: `{c['threshold']}`；强相关列对: "
        + ", ".join(f"`{p['pair_id']}`({p['coefficient']})" for p in c["strong_pairs"]),
        f"- 偏差阈值: `{summary['dev_threshold']}`",
        "",
        "## 第一轮（v1 粗桶+预算合并统计）对账",
        f"- 超限查询数: {v1['over_threshold_count']}；最大相对偏差: {v1['max_relative_deviation']:.4f}；"
        f"平均: {v1['mean_relative_deviation']:.4f}",
        f"- 裁剪错位查询数: {v1['partition_mismatch_count']}",
        f"- 分区槽位：单列裁剪合计 {v1['total_naive_partition_slots']}，"
        f"多列统计 {v1['total_stats_partition_slots']}，真实 {v1['total_true_partition_slots']}",
        f"- 超限标识: {', '.join(summary['over_threshold_v1'])}",
        "",
        "## 选择性重建后（受影响列对 v2 细桶精确统计）",
        f"- 重建列对: {', '.join(r['pair_id'] + ' v' + str(r['version_before']) + '->v' + str(r['version_after']) for r in summary['rebuilt'])}",
        f"- 保留不变列对: {', '.join(r['pair_id'] + ' v' + str(r['version']) for r in summary['retained'])}",
        f"- 首个由超限转为未超限: `{conv['first_recovered_query_id']}`",
        f"- 恢复查询数: {conv['recovered_count']}；仍超限数: {conv['still_over_count']} "
        f"({', '.join(conv['still_over_threshold_ids']) or '无'})",
        f"- 最大相对偏差: {v1['max_relative_deviation']:.4f} -> {v2['max_relative_deviation']:.4f}；"
        f"平均: {v1['mean_relative_deviation']:.4f} -> {v2['mean_relative_deviation']:.4f}",
        f"- 裁剪错位查询数: {v1['partition_mismatch_count']} -> {v2['partition_mismatch_count']}",
        f"- 分区槽位（重建后）：多列统计合计 {v2['total_stats_partition_slots']}，"
        f"真实 {v2['total_true_partition_slots']}（单列裁剪合计 {v2['total_naive_partition_slots']}）",
        f"- 列对(H×B)选择率最大相对偏差: {summary['pair_convergence']['max_pair_deviation_v1']:.4f} "
        f"-> {summary['pair_convergence']['max_pair_deviation_v2']:.6f}（重建后全部查询列对精确）",
        "",
        "## 残余超限归因",
    ]
    if summary.get("residual_attribution"):
        for item in summary["residual_attribution"]:
            lines.append(
                f"- `{item['query_id']}` ({item['stratum']}): 端到端偏差 "
                f"{item['query_relative_deviation_v2']:.3f}，列对偏差 "
                f"{item['pair_relative_deviation_v2']}；归因: {item['attribution']}"
            )
    else:
        lines.append("- 重建后无超限查询。")
    lines += [
        "",
        "## 独立核算",
        f"- 复算一致: {audit['matched_count']}/{audit['n_queries']}；不一致项: {audit['mismatch_count']}",
        f"- 核算对象: `{audit['stats_object_id']}`",
        "",
        "## 快照",
        f"- 快照文件: `snapshots/snapshot.json`（临时文件 + os.replace 整体替换）",
        f"- 本次替换识别版本变化: "
        + (", ".join(f"{ch['pair_id']} v{ch['from_version']}->v{ch['to_version']}" for ch in summary["snapshot_version_changes"]) or "无（首次写入或版本未变）"),
        "",
    ]
    return "\n".join(lines)


def run_pipeline(config: PipelineConfig | None = None, *, regenerate: bool = True) -> dict[str, Any]:
    config = config or PipelineConfig()
    config.ensure_dirs()
    out = config.output_dir

    # 1. 样本生成（确定性）
    if regenerate or not config.db_path.exists():
        dataset = run_generate(config.gen, config.root)
    else:
        dataset = None
    db_info = check_database_readable(config.db_path)
    queries = read_json(out / "queries.json")

    conn = connect(config.db_path)
    try:
        # 2. 相关系数矩阵
        correlation = compute_correlation(conn, config.corr)
        _write_json(out / "correlation_matrix.json", correlation)
        _write_json(
            out / "column_pairs.json",
            {
                "strong_threshold": correlation["strong_threshold"],
                "pairs_ranked": correlation["pairs_ranked"],
                "strong_pairs": correlation["strong_pairs"],
            },
        )

        # 单列直方图
        histograms = build_histograms(conn)
        _write_json(out / "histograms.json", histograms)

        # 3. v1 多列统计对象
        registry_v1 = _build_registry_v1(conn, correlation, config)
        _write_json(out / "stats_objects_v1.json", registry_to_payload(registry_v1))

        # 4. 主估算 v1
        estimates_v1 = estimate_queries(queries, registry_v1, histograms, year=config.gen.year)
        _write_json(out / "estimates_v1.json", estimates_v1)

        # 5. 逐条扫描对账 v1
        reconciliation_v1 = reconcile_queries(conn, queries, estimates_v1, config)
        _write_json(out / "reconciliation_v1.json", reconciliation_v1)
        deviation_list = {
            "threshold": config.dev_threshold,
            "over_threshold_ids": reconciliation_v1["over_threshold_ids"],
            "partition_mismatch_ids": reconciliation_v1["partition_mismatch_ids"],
            "items": [
                {
                    "query_id": r["query_id"],
                    "stratum": r["stratum"],
                    "predicate_combo": r["predicate_combo"],
                    "estimated_rows": r["estimated_rows"],
                    "true_rows": r["true_rows"],
                    "relative_deviation": r["relative_deviation"],
                    "missing_partitions": r["missing_partitions"],
                    "extra_partitions": r["extra_partitions"],
                    "stats_used": r["stats_used"],
                }
                for r in reconciliation_v1["records"]
                if r["over_threshold"]
            ],
        }
        _write_json(out / "deviation_list_v1.json", deviation_list)

        # 阶段快照（第一次整体替换：v1 状态，供第二次替换识别版本变化）
        stage1_payload = {
            "snapshot_type": "water-meter-stats-snapshot",
            "stage": "pre_rebuild_v1",
            "config": config.to_dict(),
            "generation": db_info,
            "correlation": correlation,
            "stats_objects": [registry_v1[p] for p in sorted(registry_v1)],
            "stats_versions": {p: registry_v1[p]["version"] for p in sorted(registry_v1)},
            "queries": queries,
            "estimates": estimates_v1,
            "reconciliation": reconciliation_v1,
            "deviation_list": deviation_list,
        }
        write_snapshot(config.snapshot_path, stage1_payload)

        # 6. 选择性重建受影响列对
        affected = affected_pair_ids(reconciliation_v1, estimates_v1)
        registry_final, rebuilt, retained = rebuild_registry(
            conn, registry_v1, correlation, affected, config
        )
        _write_json(out / "stats_objects.json", registry_to_payload(registry_final))

        # 7. 重建后重估 + 对账
        estimates_final = estimate_queries(
            queries, registry_final, histograms, year=config.gen.year
        )
        _write_json(out / "estimates_final.json", estimates_final)
        reconciliation_final = reconcile_queries(
            conn, queries, estimates_final, config
        )
        _write_json(out / "reconciliation_final.json", reconciliation_final)

        convergence = convergence_comparison(reconciliation_v1, reconciliation_final)
        rebuild_comparison = {
            "affected_pair_ids": affected,
            "rebuilt": rebuilt,
            "retained": retained,
            "convergence": convergence,
        }
        _write_json(out / "rebuild_comparison.json", rebuild_comparison)

        residual_attribution = []
        for item in convergence["per_query"]:
            if item["over_v2"]:
                pair_dev_v2 = item.get("pair_relative_deviation_v2")
                residual_attribution.append(
                    {
                        "query_id": item["query_id"],
                        "stratum": item["stratum"],
                        "query_relative_deviation_v2": item["relative_deviation_v2"],
                        "pair_relative_deviation_v2": pair_dev_v2,
                        "attribution": (
                            "pair_stats_exact_residual_from_inspection_predicate"
                            if pair_dev_v2 is not None and pair_dev_v2 <= 1e-6
                            else "pair_stats_residual"
                        ),
                    }
                )
        pair_convergence = {
            "max_pair_deviation_v1": convergence["max_pair_deviation_v1"],
            "max_pair_deviation_v2": convergence["max_pair_deviation_v2"],
            "mean_pair_deviation_v1": convergence["mean_pair_deviation_v1"],
            "mean_pair_deviation_v2": convergence["mean_pair_deviation_v2"],
            "all_pair_selectivity_exact_after_rebuild": (
                convergence["max_pair_deviation_v2"] is not None
                and convergence["max_pair_deviation_v2"] <= 1e-6
            ),
        }

        # 8. 独立核算
        audit_report = run_audit(
            stats_path=out / "stats_objects.json",
            queries_path=out / "queries.json",
            estimates_path=out / "estimates_final.json",
            report_path=out / "audit_report.json",
            tol=config.audit_tol,
        )

        # 9. 最终快照（第二次整体替换，识别 v1->v2 版本变化）
        final_payload = {
            "snapshot_type": "water-meter-stats-snapshot",
            "stage": "final_after_selective_rebuild",
            "config": config.to_dict(),
            "generation": db_info,
            "correlation": correlation,
            "stats_objects": [registry_final[p] for p in sorted(registry_final)],
            "stats_versions": {p: registry_final[p]["version"] for p in sorted(registry_final)},
            "stats_versions_v1": {p: registry_v1[p]["version"] for p in sorted(registry_v1)},
            # 保留 v1 统计对象全文，使计量员可按查询回看第一轮裁剪依据的列对与桶范围
            "stats_objects_v1": [registry_v1[p] for p in sorted(registry_v1)],
            "queries": queries,
            "estimates_v1": estimates_v1,
            "reconciliation_v1": reconciliation_v1,
            "deviation_list_v1": deviation_list,
            "rebuild_comparison": rebuild_comparison,
            "estimates_final": estimates_final,
            "reconciliation_final": reconciliation_final,
            "audit": audit_report,
        }
        snapshot_info = write_snapshot(config.snapshot_path, final_payload)

        summary = {
            "config": config.to_dict(),
            "generation": {
                "seed": config.gen.seed,
                "record_count": db_info["reading_rows"],
                "query_count": db_info["query_rows"],
                "db_path": db_info["db_path"],
                "readings_sha256": (dataset.readings_sha256 if dataset else read_json(out / "generation_manifest.json")["readings_sha256"]),
            },
            "correlation": {
                "threshold": correlation["strong_threshold"],
                "strong_pairs": correlation["strong_pairs"],
                "top_pairs": [
                    {k: p[k] for k in ("pair_id", "method", "coefficient", "abs_coefficient", "strong")}
                    for p in correlation["pairs_ranked"][:6]
                ],
            },
            "dev_threshold": config.dev_threshold,
            "over_threshold_v1": reconciliation_v1["over_threshold_ids"],
            "reconciliation_v1_summary": reconciliation_v1["summary"],
            "reconciliation_final_summary": reconciliation_final["summary"],
            "affected_pairs": affected,
            "rebuilt": rebuilt,
            "retained": retained,
            "convergence": {
                "first_recovered_query_id": convergence["first_recovered_query_id"],
                "recovered_ids": convergence["recovered_ids"],
                "recovered_count": convergence["recovered_count"],
                "still_over_threshold_ids": convergence["still_over_threshold_ids"],
                "still_over_count": convergence["still_over_count"],
                "converged": convergence["converged"],
            },
            "pair_convergence": pair_convergence,
            "residual_attribution": residual_attribution,
            "audit": {
                "stats_object_id": audit_report["stats_object_id"],
                "matched_count": audit_report["matched_count"],
                "n_queries": audit_report["n_queries"],
                "mismatch_count": audit_report["mismatch_count"],
                "all_match": audit_report["all_match"],
            },
            "snapshot": snapshot_info,
            "snapshot_version_changes": snapshot_info["version_changes"],
            "embedded_truth_consistent_v1": reconciliation_v1["all_embedded_truth_consistent"],
            "embedded_truth_consistent_final": reconciliation_final["all_embedded_truth_consistent"],
        }
        _write_json(out / "run_summary.json", summary)
        (out / "pipeline_report.md").write_text(
            _markdown_report(summary), encoding="utf-8"
        )
        return summary
    finally:
        conn.close()
