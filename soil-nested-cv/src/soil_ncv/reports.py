"""Deterministic report writers.

All outputs use fixed key ordering, fixed float rounding and ``\\n`` line
endings with no timestamps, so re-running the same configuration produces
byte-identical files.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

from .splits import outer_point_assignments


def _dump_json(payload: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")


def write_results(
    output_dir: str | Path,
    config: dict,
    data_info: dict,
    nested_result: dict,
    direct_result: dict,
    adjudicated: dict,
    bias: dict,
) -> dict:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    point_assignments = outer_point_assignments(
        data_info["point_ids"], nested_result["outer_fold_ids"]
    )

    full_report = {
        "config": config,
        "data": data_info,
        "outer_point_assignments": point_assignments,
        "outer_folds": nested_result["outer_folds"],
        "inner_selection_records": nested_result["inner_records"],
        "nested_combo_table": nested_result["combo_table"],
        "leakage_audit": nested_result["leakage_audit"],
        "direct_selection": direct_result,
        "final_adjudication": adjudicated,
        "bias_comparison": bias,
    }
    json_path = output_path / "results.json"
    _dump_json(full_report, json_path)

    table_path = output_path / "outer_scores.csv"
    _write_score_table(table_path, nested_result, config)

    inner_path = output_path / "inner_selection.csv"
    _write_inner_table(inner_path, nested_result)

    ranking_path = output_path / "ranking.csv"
    _write_ranking(ranking_path, adjudicated)

    markdown_path = output_path / "report.md"
    _write_markdown(
        markdown_path,
        config,
        data_info,
        point_assignments,
        nested_result,
        direct_result,
        adjudicated,
        bias,
    )
    return {
        "results_json": str(json_path),
        "outer_scores_csv": str(table_path),
        "inner_selection_csv": str(inner_path),
        "ranking_csv": str(ranking_path),
        "report_md": str(markdown_path),
    }


def _write_score_table(path: Path, nested_result: dict, config: dict) -> None:
    outer_fold_count = int(config["outer_folds"])
    fieldnames = (
        ["combo_key", "feature_set", "k"]
        + [f"outer_fold_{fold}_score" for fold in range(outer_fold_count)]
        + [f"outer_fold_{fold}_penalized" for fold in range(outer_fold_count)]
        + [f"outer_fold_{fold}_reasons" for fold in range(outer_fold_count)]
        + [f"outer_fold_{fold}_fingerprint" for fold in range(outer_fold_count)]
        + ["outer_mean", "outer_std", "outer_min", "outer_max", "fold_wins"]
    )
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for entry in sorted(nested_result["combo_table"], key=lambda item: item["combo_key"]):
        row = {
            "combo_key": entry["combo_key"],
            "feature_set": ",".join(entry["feature_set"]),
            "k": entry["k"],
            "outer_mean": round(float(entry["outer_mean"]), 10),
            "outer_std": round(float(entry["outer_std"]), 10),
            "outer_min": round(float(entry["outer_min"]), 10),
            "outer_max": round(float(entry["outer_max"]), 10),
            "fold_wins": entry["fold_wins"],
        }
        for fold in range(outer_fold_count):
            row[f"outer_fold_{fold}_score"] = round(
                float(entry["outer_scores"][fold]), 10
            )
            row[f"outer_fold_{fold}_penalized"] = str(
                bool(entry["outer_penalized"][fold])
            ).lower()
            row[f"outer_fold_{fold}_reasons"] = ";".join(
                entry["outer_reasons"][fold]
            )
            row[f"outer_fold_{fold}_fingerprint"] = entry[
                "outer_fingerprints"
            ][fold]
        writer.writerow(row)
    path.write_text(buffer.getvalue(), encoding="utf-8", newline="\n")


def _write_inner_table(path: Path, nested_result: dict) -> None:
    fieldnames = [
        "outer_fold",
        "inner_fold",
        "combo_key",
        "feature_set",
        "k",
        "score",
        "penalized",
        "reasons",
        "selected_features",
        "variance_ranking",
        "split_fingerprint",
        "inner_train_indices",
        "inner_validation_indices",
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for record in nested_result["inner_records"]:
        writer.writerow(
            {
                "outer_fold": record["outer_fold"],
                "inner_fold": record["inner_fold"],
                "combo_key": record["combo_key"],
                "feature_set": ",".join(record["feature_set"]),
                "k": record["k"],
                "score": round(float(record["score"]), 10),
                "penalized": str(bool(record["penalized"])).lower(),
                "reasons": ";".join(record["reasons"]),
                "selected_features": ",".join(record["selected_features"]),
                "variance_ranking": ",".join(record["variance_ranking"]),
                "split_fingerprint": record["split_fingerprint"],
                "inner_train_indices": ";".join(
                    str(value) for value in record["inner_train_indices"]
                ),
                "inner_validation_indices": ";".join(
                    str(value) for value in record["inner_validation_indices"]
                ),
            }
        )
    path.write_text(buffer.getvalue(), encoding="utf-8", newline="\n")


def _write_ranking(path: Path, adjudicated: dict) -> None:
    fieldnames = [
        "rank",
        "combo_key",
        "feature_set",
        "k",
        "outer_mean",
        "outer_std",
        "outer_min",
        "outer_max",
        "fold_wins",
        "any_penalized_fold",
    ]
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=fieldnames, lineterminator="\n")
    writer.writeheader()
    for row in adjudicated["ranking"]:
        writer.writerow(
            {
                "rank": row["rank"],
                "combo_key": row["combo_key"],
                "feature_set": ",".join(row["feature_set"]),
                "k": row["k"],
                "outer_mean": round(float(row["outer_mean"]), 10),
                "outer_std": round(float(row["outer_std"]), 10),
                "outer_min": round(float(row["outer_min"]), 10),
                "outer_max": round(float(row["outer_max"]), 10),
                "fold_wins": row["fold_wins"],
                "any_penalized_fold": str(
                    bool(row["any_penalized_fold"])
                ).lower(),
            }
        )
    path.write_text(buffer.getvalue(), encoding="utf-8", newline="\n")


def _write_markdown(
    path: Path,
    config: dict,
    data_info: dict,
    point_assignments: list[dict],
    nested_result: dict,
    direct_result: dict,
    adjudicated: dict,
    bias: dict,
) -> None:
    lines: list[str] = []
    lines.append("# 土壤剖面聚类嵌套验证报告")
    lines.append("")
    lines.append("## 1. 运行配置")
    lines.append("")
    lines.append(f"- 种子: {config['seed']}")
    lines.append(
        f"- 采样点数: {config['n_points']}；已知分组数: {config['n_groups']}；"
        f"层位数: {config['n_horizons']}"
    )
    lines.append(f"- 数据刻度: {config['data_scale']}")
    lines.append(
        f"- 外层折数: {config['outer_folds']}；内层折数: {config['inner_folds']}"
    )
    lines.append(
        f"- 候选簇数: {config['candidate_ks']}；特征选择上限: "
        f"{config['max_selected_features']}"
    )
    lines.append(
        f"- 退化惩罚分: {config['penalty_score']}；离散度阈值: "
        f"{config['dispersion_threshold']}；并列容差: {config['tie_tolerance']}"
    )
    lines.append("")

    lines.append("## 2. 外层采样点折归属")
    lines.append("")
    lines.append("| 采样点 | 索引 | 留出折 | 训练折 |")
    lines.append("| --- | --- | --- | --- |")
    for assignment in point_assignments:
        lines.append(
            f"| {assignment['point_id']} | {assignment['point_index']} | "
            f"{assignment['held_out_fold']} | "
            f"{','.join(str(value) for value in assignment['training_folds'])} |"
        )
    lines.append("")

    lines.append("## 3. 各外层折内层选优")
    lines.append("")
    lines.append("| 外层折 | 训练样本数 | 留出样本数 | 内层选中组合 | 内层均值 | 内层标准差 | 划分指纹 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for fold in nested_result["outer_folds"]:
        winner = fold["inner_winner"]
        lines.append(
            f"| {fold['outer_fold']} | {fold['train_size']} | "
            f"{fold['test_size']} | {winner['combo_key']} | "
            f"{winner['inner_mean']:.6f} | {winner['inner_std']:.6f} | "
            f"{fold['split_fingerprint'][:16]} |"
        )
    lines.append("")

    lines.append("## 4. 组合外层成绩与排名")
    lines.append("")
    lines.append("| 排名 | 组合 | 外层均值 | 外层标准差 | 最小 | 最大 | 折内胜出次数 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for row in adjudicated["ranking"]:
        lines.append(
            f"| {row['rank']} | {row['combo_key']} | "
            f"{row['outer_mean']:.6f} | {row['outer_std']:.6f} | "
            f"{row['outer_min']:.6f} | {row['outer_max']:.6f} | "
            f"{row['fold_wins']} |"
        )
    lines.append("")

    lines.append("## 5. 最终裁决")
    lines.append("")
    lines.append(f"- 裁决规则: {adjudicated['decision_rule']}")
    if adjudicated["selected_combo_key"] is None:
        lines.append("- 结论: 无有效组合，必须人工复核。")
    else:
        lines.append(
            f"- 暂定选择: {adjudicated['selected_combo_key']} "
            f"(均值 {adjudicated['selected_outer_mean']:.6f}, "
            f"标准差 {adjudicated['selected_outer_std']:.6f})"
        )
    lines.append(f"- 需要人工复核: {adjudicated['requires_manual_review']}")
    if adjudicated["review_reasons"]:
        lines.append(
            "- 复核原因: " + "; ".join(adjudicated["review_reasons"])
        )
    if adjudicated["tied_combo_keys"]:
        lines.append(
            "- 并列组合: " + ", ".join(adjudicated["tied_combo_keys"])
        )
    lines.append("")

    lines.append("## 6. 直接全量选优与选择偏差")
    lines.append("")
    direct_winner = bias["direct_winner"]
    nested_winner = bias["nested_winner"]
    lines.append(
        f"- 直接选优组合: {direct_winner['combo_key']}；"
        f"全量内部成绩: {direct_winner['in_sample_score']:.6f}；"
        f"其嵌套外层均值: {direct_winner['nested_outer_mean']:.6f}"
    )
    lines.append(
        f"- 直接选优的乐观偏差: {direct_winner['optimism']:.6f} "
        f"(方向: {bias['bias_direction']})"
    )
    if nested_winner["combo_key"] is not None:
        lines.append(
            f"- 嵌套裁决组合: {nested_winner['combo_key']}；"
            f"全量内部成绩: {nested_winner['in_sample_score']:.6f}；"
            f"嵌套外层均值: {nested_winner['nested_outer_mean']:.6f}；"
            f"乐观偏差: {nested_winner['optimism']:.6f}"
        )
    lines.append(f"- 两种流程选中同一组合: {bias['same_combination']}")
    lines.append("")
    lines.append(f"> {bias['explanation']}")
    lines.append("")

    lines.append("## 7. 泄漏审计")
    lines.append("")
    audit = nested_result["leakage_audit"]
    lines.append(
        f"- 检查事件数: {audit['events_checked']}；"
        f"外层留出点进入内层训练: {audit['any_held_out_in_inner_train']}；"
        f"进入内层验证: {audit['any_held_out_in_inner_validation']}"
    )
    lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
