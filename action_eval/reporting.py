"""Deterministic JSON, CSV and Markdown report writers."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any


def write_evaluation_outputs(
    result: dict[str, Any],
    output_dir: str | Path,
) -> dict[str, str]:
    target = Path(output_dir)
    target.mkdir(parents=True, exist_ok=True)
    report = result["report"]
    paths: dict[str, str] = {}

    report_path = target / "report.json"
    report_path.write_text(
        json.dumps(report, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )
    paths["report_json"] = str(report_path)

    indices_path = target / "bootstrap_indices.json"
    indices_payload = {
        "seed": report["config"]["seed"],
        "purpose": "stratified-query-bootstrap",
        "scheme": report["bootstrap"]["index_scheme"],
        "layers": {
            layer_id: indices.astype(int).tolist()
            for layer_id, indices in sorted(result["bootstrap_indices"].items())
        },
    }
    indices_path.write_text(
        json.dumps(indices_payload, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    paths["bootstrap_indices"] = str(indices_path)

    stratified_rows = [
        {
            "layer_id": layer["layer_id"],
            "task_type": layer["task_type"],
            "difficulty": layer["difficulty"],
            "query_id": query["query_id"],
            "query_text": query["query_text"],
        }
        for layer in report["stratification"]["layers"]
        for query in layer["queries"]
    ]
    _write_csv(
        target / "stratified_queries.csv",
        ["layer_id", "task_type", "difficulty", "query_id", "query_text"],
        stratified_rows,
    )
    paths["stratified_queries"] = str(target / "stratified_queries.csv")

    problem_rows = []
    for problem in report["stratification"]["problem_queries"]:
        problem_rows.append(
            {
                **problem,
                "reasons": "|".join(problem["reasons"]),
            }
        )
    _write_csv(
        target / "problem_queries.csv",
        ["query_id", "task_type", "difficulty", "reasons", "has_annotations"],
        problem_rows,
    )
    paths["problem_queries"] = str(target / "problem_queries.csv")

    per_query_rows = report["point_estimates"]["per_query"]
    _write_csv(
        target / "per_query_metrics.csv",
        [
            "query_id",
            "layer_id",
            "task_type",
            "difficulty",
            "strategy",
            "cutoff",
            "ndcg",
            "map",
            "ranked_length",
            "unique_ranked_length",
            "effective_length",
            "duplicate_count",
            "relevant_total",
            "missing_relevance_count",
        ],
        per_query_rows,
    )
    paths["per_query_metrics"] = str(target / "per_query_metrics.csv")

    overall_point_rows = []
    for row in report["point_estimates"]["overall"]:
        for metric, value in row["metrics"].items():
            overall_point_rows.append(
                {
                    "strategy": row["strategy"],
                    "metric": metric,
                    "query_count": row["query_count"],
                    "point_estimate": value,
                }
            )
    _write_csv(
        target / "strategy_overall.csv",
        ["strategy", "metric", "query_count", "point_estimate"],
        overall_point_rows,
    )
    paths["strategy_overall"] = str(target / "strategy_overall.csv")

    layer_rows = []
    for row in report["point_estimates"]["by_layer"]:
        for metric, value in row["metrics"].items():
            layer_rows.append(
                {
                    "layer_id": row["layer_id"],
                    "task_type": row["task_type"],
                    "difficulty": row["difficulty"],
                    "query_count": row["query_count"],
                    "strategy": row["strategy"],
                    "metric": metric,
                    "point_estimate": value,
                }
            )
    _write_csv(
        target / "layer_point_estimates.csv",
        [
            "layer_id",
            "task_type",
            "difficulty",
            "query_count",
            "strategy",
            "metric",
            "point_estimate",
        ],
        layer_rows,
    )
    paths["layer_point_estimates"] = str(target / "layer_point_estimates.csv")

    bootstrap_rows = (
        report["bootstrap"]["layer_metrics"]
        + report["bootstrap"]["overall_metrics"]
    )
    _write_csv(
        target / "bootstrap_intervals.csv",
        [
            "scope",
            "layer_id",
            "task_type",
            "difficulty",
            "query_count",
            "strategy",
            "metric",
            "confidence_level",
            "point_estimate",
            "bootstrap_mean",
            "bootstrap_bias",
            "standard_error",
            "ci_lower",
            "ci_upper",
            "ci_width",
        ],
        bootstrap_rows,
    )
    paths["bootstrap_intervals"] = str(target / "bootstrap_intervals.csv")

    sensitivity_rows = []
    for layer in report["bootstrap"]["sample_size_sensitivity"]["layers"]:
        for row in layer["metrics"]:
            sensitivity_rows.append(
                {
                    "scope": "layer",
                    "layer_id": layer["layer_id"],
                    "query_count": layer["query_count"],
                    "stability": layer["stability"],
                    "note": layer["note"],
                    **row,
                }
            )
    overall_sensitivity = report["bootstrap"]["sample_size_sensitivity"]["overall"]
    for row in overall_sensitivity["metrics"]:
        sensitivity_rows.append(
            {
                "scope": "overall",
                "layer_id": "overall",
                "query_count": overall_sensitivity["query_count"],
                "stability": overall_sensitivity["stability"],
                "note": overall_sensitivity["note"],
                **row,
            }
        )
    _write_csv(
        target / "sample_size_sensitivity.csv",
        [
            "scope",
            "layer_id",
            "query_count",
            "stability",
            "strategy",
            "metric",
            "standard_error",
            "ci_width",
            "note",
        ],
        sensitivity_rows,
    )
    paths["sample_size_sensitivity"] = str(target / "sample_size_sensitivity.csv")

    pairwise_rows = report["pairwise"]["comparisons"]
    _write_csv(
        target / "pairwise_differences.csv",
        [
            "scope",
            "layer_id",
            "task_type",
            "difficulty",
            "query_count",
            "metric",
            "strategy_a",
            "strategy_b",
            "observed_difference",
            "bootstrap_mean_difference",
            "difference_standard_error",
            "ci_lower",
            "ci_upper",
            "p_value",
            "alpha",
            "significant",
            "decision",
            "direction",
        ],
        pairwise_rows,
    )
    paths["pairwise_differences"] = str(target / "pairwise_differences.csv")

    _write_csv(
        target / "metric_self_check.csv",
        [
            "query_id",
            "strategy",
            "metric",
            "primary",
            "reference",
            "abs_diff",
            "within_tolerance",
        ],
        result["self_check_rows"],
    )
    paths["metric_self_check"] = str(target / "metric_self_check.csv")

    recommendation_rows = []
    for metric, candidates in report["recommendation"]["by_metric"].items():
        for row in candidates:
            recommendation_rows.append({"scope": metric, **row})
    for row in report["recommendation"]["composite"]:
        recommendation_rows.append({"scope": "composite", **row})
    _write_csv(
        target / "recommendation_ranking.csv",
        [
            "scope",
            "rank",
            "strategy",
            "point_estimate",
            "ci_lower",
            "ci_upper",
            "conservative_score",
            "mean_point_estimate",
            "mean_ci_lower",
            "mean_ci_upper",
        ],
        recommendation_rows,
    )
    paths["recommendation_ranking"] = str(target / "recommendation_ranking.csv")

    overlap_rows = []
    for row in report["recommendation"]["indistinguishable_ci_pairs"]:
        overlap_rows.append(
            {
                "scope": row["scope"],
                "metric": row["metric"],
                "strategy_a": row["strategy_a"],
                "strategy_b": row["strategy_b"],
                "ci_a_lower": row["ci_a"]["lower"],
                "ci_a_upper": row["ci_a"]["upper"],
                "ci_b_lower": row["ci_b"]["lower"],
                "ci_b_upper": row["ci_b"]["upper"],
            }
        )
    _write_csv(
        target / "indistinguishable_ci_pairs.csv",
        [
            "scope",
            "metric",
            "strategy_a",
            "strategy_b",
            "ci_a_lower",
            "ci_a_upper",
            "ci_b_lower",
            "ci_b_upper",
        ],
        overlap_rows,
    )
    paths["indistinguishable_ci_pairs"] = str(
        target / "indistinguishable_ci_pairs.csv"
    )

    markdown_path = target / "report.md"
    markdown_path.write_text(_render_markdown(report), encoding="utf-8")
    paths["report_markdown"] = str(markdown_path)
    return paths


def _write_csv(path: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _fmt(value: float | int | None, digits: int = 6) -> str:
    if value is None:
        return "-"
    if isinstance(value, int):
        return str(value)
    return f"{float(value):.{digits}f}"


def _ci(row: dict[str, Any]) -> str:
    return f"[{_fmt(row['ci_lower'])}, {_fmt(row['ci_upper'])}]"


def _render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    summary = report["summary"]
    cfg = report["config"]
    lines.extend(
        [
            "# 动作任务检索策略评估报告",
            "",
            f"- 状态: `{report['status']}`",
            f"- 随机种子: `{cfg['seed']}`；分层 bootstrap 次数: `{cfg['bootstrap_samples']}`；置信水平: `{cfg['confidence_level']}`",
            f"- 查询: 总计 `{summary['num_queries']}`，可分层 `{summary['num_stratified_queries']}`，问题查询 `{summary['num_problem_queries']}`，分层 `{summary['num_layers']}`",
            f"- 策略: {', '.join(f'`{name}`' for name in summary['strategies'])}",
            "",
            "## 指标口径",
            "",
            "- NDCG@k: 重复物品保留首次出现，再截断到 k；指数增益 `2^rel-1`；IDCG 使用该查询全部已标注等级；缺省等级按 0；IDCG 为 0 时指标记为 0。",
            f"- MAP@k: 重复物品保留首次出现，再截断到 k；相关阈值 `{cfg['relevance_threshold']}`；AP 分母为 `min(k, 该查询不同相关物品数)`；缺省等级按 0。",
            "- 整体指标为所有可分层查询的加权平均；分层 bootstrap 每层按原层查询数有放回抽样，整体重采样样本按原层规模合并。",
            "",
        ]
    )

    if report["status"] != "ok":
        lines.extend(
            [
                f"> 业务错误码 `{report['error_code']}`：{report['message']}",
                "",
            ]
        )

    lines.extend(
        [
            "## 分层与问题查询",
            "",
            "| 分层 | 动作任务类型 | 难度 | 查询数 |",
            "|---|---:|---:|---:|",
        ]
    )
    for layer in report["stratification"]["layers"]:
        lines.append(
            f"| `{layer['layer_id']}` | {layer['task_type']} | {layer['difficulty']} | {layer['query_count']} |"
        )
    problem = report["stratification"]["problem_queries"]
    lines.extend(["", f"无法归层的问题查询共 `{len(problem)}` 个。"])
    if problem:
        lines.extend(
            [
                "",
                "| 查询 | 原因 |",
                "|---|---|",
            ]
        )
        for row in problem:
            lines.append(
                f"| `{row['query_id']}` | {', '.join(row['reasons'])} |"
            )

    lines.extend(
        [
            "",
            "## 策略整体指标与置信区间",
            "",
            "| 策略 | NDCG@k | MAP@k |",
            "|---|---:|---:|",
        ]
    )
    interval_map = {
        (row["strategy"], row["metric"]): row
        for row in report["bootstrap"]["overall_metrics"]
    }
    for row in report["point_estimates"]["overall"]:
        ndcg_key = f"ndcg@{cfg['cutoff']}"
        map_key = f"map@{cfg['cutoff']}"
        ndcg_ci = interval_map[(row["strategy"], ndcg_key)]
        map_ci = interval_map[(row["strategy"], map_key)]
        lines.append(
            f"| `{row['strategy']}` | {_fmt(row['metrics'][ndcg_key])} {_ci(ndcg_ci)} | "
            f"{_fmt(row['metrics'][map_key])} {_ci(map_ci)} |"
        )

    lines.extend(
        [
            "",
            "## 分层指标",
            "",
            "| 分层 | 策略 | NDCG@k | MAP@k |",
            "|---|---|---:|---:|",
        ]
    )
    layer_intervals = {
        (row["layer_id"], row["strategy"], row["metric"]): row
        for row in report["bootstrap"]["layer_metrics"]
    }
    for row in report["point_estimates"]["by_layer"]:
        layer_id = row["layer_id"]
        ndcg_key = f"ndcg@{cfg['cutoff']}"
        map_key = f"map@{cfg['cutoff']}"
        lines.append(
            f"| `{layer_id}` | `{row['strategy']}` | "
            f"{_fmt(row['metrics'][ndcg_key])} {_ci(layer_intervals[(layer_id, row['strategy'], ndcg_key)])} | "
            f"{_fmt(row['metrics'][map_key])} {_ci(layer_intervals[(layer_id, row['strategy'], map_key)])} |"
        )

    lines.extend(
        [
            "",
            "## 策略差异与显著性",
            "",
            "A-B 为配对 bootstrap 差；双侧 p 值由零中心化配对分布计算。显著要求 `p < alpha` 且差异 CI 不包含 0。完整分层对比见 `pairwise_differences.csv`。",
            "",
            "| 范围 | 指标 | A | B | 差值 | 差异CI | p | 判定 |",
            "|---|---|---|---|---:|---|---:|---|",
        ]
    )
    overall_pairs = [
        row
        for row in report["pairwise"]["comparisons"]
        if row["scope"] == "overall"
    ]
    for row in overall_pairs:
        lines.append(
            f"| 整体 | {row['metric']} | `{row['strategy_a']}` | `{row['strategy_b']}` | "
            f"{_fmt(row['observed_difference'])} | [{_fmt(row['ci_lower'])}, {_fmt(row['ci_upper'])}] | "
            f"{_fmt(row['p_value'])} | {row['decision']} |"
        )
    significant_layers = [
        row
        for row in report["pairwise"]["comparisons"]
        if row["scope"] == "layer"
        and (
            row["decision"] == "significant_superior"
            or row["decision"] == "significant_inferior"
        )
    ]
    lines.extend(["", f"分层中检出显著差异的比较共 `{len(significant_layers)}` 项。"])
    if significant_layers:
        lines.extend(
            [
                "",
                "| 分层 | 指标 | A | B | 差值 | 差异CI | p | 判定 |",
                "|---|---|---|---|---:|---|---:|---|",
            ]
        )
        for row in significant_layers:
            lines.append(
                f"| `{row['layer_id']}` | {row['metric']} | `{row['strategy_a']}` | `{row['strategy_b']}` | "
                f"{_fmt(row['observed_difference'])} | [{_fmt(row['ci_lower'])}, {_fmt(row['ci_upper'])}] | "
                f"{_fmt(row['p_value'])} | {row['decision']} |"
            )

    lines.extend(
        [
            "",
            "## 样本量敏感说明",
            "",
            "| 范围 | 查询数 | 稳定性 | 说明 |",
            "|---|---:|---|---|",
        ]
    )
    for layer in report["bootstrap"]["sample_size_sensitivity"]["layers"]:
        lines.append(
            f"| `{layer['layer_id']}` | {layer['query_count']} | {layer['stability']} | {layer['note']} |"
        )
    overall_sensitivity = report["bootstrap"]["sample_size_sensitivity"]["overall"]
    lines.append(
        f"| 整体 | {overall_sensitivity['query_count']} | {overall_sensitivity['stability']} | {overall_sensitivity['note']} |"
    )

    lines.extend(
        [
            "",
            "## 推荐排序",
            "",
            report["recommendation"]["policy"],
            "",
            "| 范围 | 排名 | 策略 | 点估计 | CI 下界 | 保守分数 |",
            "|---|---:|---|---:|---:|---:|",
        ]
    )
    for metric, candidates in report["recommendation"]["by_metric"].items():
        for row in candidates:
            lines.append(
                f"| {metric} | {row['rank']} | `{row['strategy']}` | {_fmt(row['point_estimate'])} | "
                f"{_fmt(row['ci_lower'])} | {_fmt(row['conservative_score'])} |"
            )
    for row in report["recommendation"]["composite"]:
        lines.append(
            f"| 综合 | {row['rank']} | `{row['strategy']}` | {_fmt(row['mean_point_estimate'])} | "
            f"{_fmt(row['mean_ci_lower'])} | {_fmt(row['conservative_score'])} |"
        )
    lines.extend(
        [
            "",
            f"推荐策略: `{report['recommendation']['recommended_strategy']}`",
            "",
            "### 区间重叠无法区分",
            "",
            "以下策略组合在整体指标的置信区间上重叠，不能仅凭区间区分。",
            "",
        ]
    )
    overlaps = report["recommendation"]["indistinguishable_ci_pairs"]
    if overlaps:
        lines.extend(["| 指标 | 策略 A | 策略 B |", "|---|---|---|"])
        for row in overlaps:
            lines.append(
                f"| {row['metric']} | `{row['strategy_a']}` | `{row['strategy_b']}` |"
            )
    else:
        lines.append("无。")

    check = report["metric_self_check"]
    lines.extend(
        [
            "",
            "## 独立指标实现校验",
            "",
            f"- 对比项数: `{check['comparisons']}`；不一致项: `{check['mismatch_count']}`；最大绝对差: `{check['max_abs_diff']:.12g}`；容差: `{check['tolerance']:.12g}`。",
            f"- 主实现与参考实现路径: {check['implementation']}。",
            f"- 明细文件: `{check['details_file']}`。",
        ]
    )
    if check["mismatch_count"] > 0:
        lines.extend(
            [
                "",
                "差异项示例（完整列表见 `report.json` 的 `metric_self_check.mismatches`）：",
                "",
                "| 查询 | 策略 | 主方案 NDCG/MAP | 参考方案 NDCG/MAP | 最大差 |",
                "|---|---|---|---|---:|",
            ]
        )
        for row in check["mismatches"][:20]:
            primary = row["primary"]
            reference = row["reference"]
            lines.append(
                f"| `{row['query_id']}` | `{row['strategy']}` | "
                f"{_fmt(primary['ndcg'])} / {_fmt(primary['map'])} | "
                f"{_fmt(reference['ndcg'])} / {_fmt(reference['map'])} | "
                f"{_fmt(row['max_abs_diff'], 12)} |"
            )

    lines.extend(
        [
            "",
            "## 可复现性",
            "",
            "- 所有重采样均由配置种子与分层 ID 派生独立 PCG64 流，无进程级全局随机状态。",
            "- 重采样索引与指纹见 `bootstrap_indices.json`；同配置重跑会生成相同的索引、区间和 p 值。",
            "",
        ]
    )
    for layer_id, fingerprint in sorted(
        report["bootstrap"]["index_fingerprints"].items()
    ):
        lines.append(f"- `{layer_id}`: `{fingerprint}`")

    if "acceptance" in report:
        acceptance = report["acceptance"]
        lines.extend(
            [
                "",
                "## 内嵌真值验收",
                "",
                f"- 状态: `{acceptance['status']}`；检查项: `{len(acceptance['checks'])}`；失败项: `{len(acceptance['failed_checks'])}`。",
            ]
        )
        for check in acceptance["checks"]:
            mark = "PASS" if check["passed"] else "FAIL"
            lines.append(f"- [{mark}] `{check['name']}`")
    lines.append("")
    return "\n".join(lines)
