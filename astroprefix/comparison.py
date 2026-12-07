"""Prefix-length / training-step comparison tables and recommendation logic."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .config import (
    CATEGORY_LABELS,
    PAIR_KEYS,
    dataset_manifest_path,
    read_json,
    results_dir,
    split_path,
    write_json,
)
from .persistence import ConfigStore
from .training import train_configuration

PAIR_IMPROVEMENT_THRESHOLD = 0.02
CANDIDATE_DISAGREEMENT_GAIN = 0.01
CANDIDATE_CONSISTENT_TOLERANCE = -0.02


def _pair_display(pair: str) -> str:
    left, right = pair.split("__")
    return f"{CATEGORY_LABELS[left]} / {CATEGORY_LABELS[right]}"


def _build_table(
    seed: int,
    rows: list[dict[str, Any]],
    split_id: str,
    dataset_sha256: str,
) -> dict[str, Any]:
    ordered = sorted(
        rows,
        key=lambda row: (row["prefix_length"], row["training_steps"]),
    )
    return {
        "seed": seed,
        "split_id": split_id,
        "dataset_sha256": dataset_sha256,
        "pair_columns": list(PAIR_KEYS),
        "rows": ordered,
    }


def _write_csv(path: Path, table: dict[str, Any]) -> None:
    column_names = [
        "config_id",
        "prefix_length",
        "training_steps",
        "disagreement_accuracy",
        "consistent_accuracy",
        "overall_accuracy",
        "disagreement_minus_consistent_accuracy",
        "base_parameters_unchanged",
        "prefix_update_steps",
        "anomaly_count",
    ]
    column_names.extend(f"pair_{pair}_accuracy" for pair in PAIR_KEYS)
    column_names.extend(f"pair_{pair}_count" for pair in PAIR_KEYS)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=column_names)
        writer.writeheader()
        for row in table["rows"]:
            writer.writerow({name: row[name] for name in column_names})


def _write_markdown(path: Path, table: dict[str, Any], recommendation: dict[str, Any]) -> None:
    pair_headers = [
        f"{_pair_display(pair)}<br>准确率/样本数" for pair in PAIR_KEYS
    ]
    headers = [
        "前缀长度",
        "训练步数",
        *pair_headers,
        "分歧样本准确率",
        "一致样本准确率",
        "总体准确率",
        "基座未变",
        "异常数",
    ]
    lines = [
        "# 前缀长度与训练步数对比",
        "",
        f"- seed: `{table['seed']}`",
        f"- split_id: `{table['split_id']}`",
        f"- dataset_sha256: `{table['dataset_sha256']}`",
        "",
        "| " + " | ".join(headers) + " |",
        "|" + "|".join(["---:"] * len(headers)) + "|",
    ]
    for row in table["rows"]:
        pair_cells = [
            f"{row[f'pair_{pair}_accuracy']:.6f} / {row[f'pair_{pair}_count']}"
            for pair in PAIR_KEYS
        ]
        lines.append(
            "| "
            + " | ".join(
                [
                    str(row["prefix_length"]),
                    str(row["training_steps"]),
                    *pair_cells,
                    f"{row['disagreement_accuracy']:.6f}",
                    f"{row['consistent_accuracy']:.6f}",
                    f"{row['overall_accuracy']:.6f}",
                    "是" if row["base_parameters_unchanged"] else "否",
                    str(row["anomaly_count"]),
                ]
            )
            + " |"
        )
    lines.extend(
        [
            "",
            "## 推荐结论",
            "",
            f"- 状态: `{recommendation['status']}`",
            f"- 基线配置: `{recommendation['baseline_config_id']}`",
            f"- 推荐配置: `{recommendation['recommended_config_id']}`",
            "- 推荐判定同时查看分歧样本、一致样本和三个易混类别对的准确率，"
            "不采用总体准确率作为唯一依据。",
            "",
            "| 易混类别对 | 基线准确率 | 推荐准确率 | 最大增益 | 方向 | 不确定 |",
            "|---|---:|---:|---:|---|---|",
        ]
    )
    for assessment in recommendation["pair_assessments"]:
        lines.append(
            f"| {assessment['display']} | {assessment['baseline_accuracy']:.6f} "
            f"| {assessment['recommended_accuracy']:.6f} "
            f"| {assessment['max_delta']:+.6f} | {assessment['direction']} "
            f"| {'是' if assessment['uncertain'] else '否'} |"
        )
    lines.extend(
        [
            "",
            f"- 推荐配置相对基线的分歧样本准确率变化: "
            f"`{recommendation['recommended_vs_baseline']['disagreement_accuracy_delta']:+.6f}`",
            f"- 推荐配置相对基线的一致样本准确率变化: "
            f"`{recommendation['recommended_vs_baseline']['consistent_accuracy_delta']:+.6f}`",
            f"- 推荐配置的分歧/一致准确率差: "
            f"`{recommendation['recommended_vs_baseline']['disagreement_minus_consistent_accuracy']:+.6f}`",
            "",
        ]
    )
    if recommendation["uncertain_pairs"]:
        lines.append(
            "- 显式标注为不确定的易混类别对: "
            + "、".join(
                item["display"] for item in recommendation["uncertain_pairs"]
            )
        )
    else:
        lines.append("- 所有易混类别对的增益方向均有足够对比证据。")
    lines.extend(["", "## 判定理由", ""])
    lines.extend(f"- {reason}" for reason in recommendation["rationale"])
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _assess_pairs(
    baseline: dict[str, Any],
    rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    candidates = [
        row
        for row in rows
        if row["config_id"] != baseline["config_id"]
    ]
    assessments: list[dict[str, Any]] = []
    for pair in PAIR_KEYS:
        key = f"pair_{pair}_accuracy"
        baseline_accuracy = float(baseline[key])
        deltas = [float(row[key]) - baseline_accuracy for row in candidates]
        maximum_delta = max(deltas, default=0.0)
        minimum_delta = min(deltas, default=0.0)
        mean_delta = sum(deltas) / len(deltas) if deltas else 0.0
        positive = maximum_delta >= PAIR_IMPROVEMENT_THRESHOLD and mean_delta > 0
        negative = minimum_delta <= -PAIR_IMPROVEMENT_THRESHOLD and mean_delta < 0
        uncertainty_reason: str | None = None
        if baseline_accuracy >= 1.0 - 1e-9 and maximum_delta <= 0.0:
            direction = "ceiling"
            uncertain = True
            uncertainty_reason = "基线已达到 1.000000，对比表无法证明增益方向"
        elif positive and not negative:
            direction = "positive"
            uncertain = False
        elif maximum_delta <= -PAIR_IMPROVEMENT_THRESHOLD:
            direction = "negative"
            uncertain = False
        elif positive and negative:
            direction = "mixed"
            uncertain = True
            uncertainty_reason = "不同组合的正负增益同时达到判定门槛"
        else:
            direction = "unclear"
            uncertain = True
            uncertainty_reason = "增益区间未达到稳定判定门槛"
        best_row = max(candidates, key=lambda row: float(row[key]), default=baseline)
        assessments.append(
            {
                "pair": pair,
                "display": _pair_display(pair),
                "baseline_accuracy": baseline_accuracy,
                "recommended_accuracy": baseline_accuracy,
                "best_candidate_accuracy": float(best_row[key]),
                "best_candidate_config_id": best_row["config_id"],
                "max_delta": round(maximum_delta, 6),
                "min_delta": round(minimum_delta, 6),
                "mean_delta": round(mean_delta, 6),
                "direction": direction,
                "uncertain": uncertain,
                "uncertainty_reason": uncertainty_reason,
            }
        )
    return assessments


def build_recommendation(table: dict[str, Any]) -> dict[str, Any]:
    rows = table["rows"]
    baseline = min(
        rows,
        key=lambda row: (row["prefix_length"], row["training_steps"]),
    )
    candidates = [
        row
        for row in rows
        if row["config_id"] != baseline["config_id"]
    ]
    baseline_pair_assessments = _assess_pairs(baseline, rows)
    pair_status = {
        item["pair"]: item for item in baseline_pair_assessments
    }

    viable: list[dict[str, Any]] = []
    for row in candidates:
        disagreement_gain = (
            float(row["disagreement_accuracy"])
            - float(baseline["disagreement_accuracy"])
        )
        consistent_gain = (
            float(row["consistent_accuracy"])
            - float(baseline["consistent_accuracy"])
        )
        candidate_pair_deltas = {
            pair
            : float(row[f"pair_{pair}_accuracy"])
            - pair_status[pair]["baseline_accuracy"]
            for pair in PAIR_KEYS
        }
        negative_pairs = [
            pair
            for pair, delta in candidate_pair_deltas.items()
            if delta <= -PAIR_IMPROVEMENT_THRESHOLD
        ]
        positive_pairs = [
            pair
            for pair, delta in candidate_pair_deltas.items()
            if delta >= PAIR_IMPROVEMENT_THRESHOLD
        ]
        if (
            disagreement_gain >= CANDIDATE_DISAGREEMENT_GAIN
            and consistent_gain >= CANDIDATE_CONSISTENT_TOLERANCE
            and not negative_pairs
            and positive_pairs
        ):
            viable.append(row)

    if viable:
        positive_pair_count = {
            row["config_id"]: sum(
                1
                for pair in PAIR_KEYS
                if float(row[f"pair_{pair}_accuracy"])
                >= pair_status[pair]["baseline_accuracy"]
                + PAIR_IMPROVEMENT_THRESHOLD
            )
            for row in viable
        }
        minimum_pair_accuracy = {
            row["config_id"]: min(
                float(row[f"pair_{pair}_accuracy"]) for pair in PAIR_KEYS
            )
            for row in viable
        }
        recommended = max(
            viable,
            key=lambda row: (
                positive_pair_count[row["config_id"]],
                minimum_pair_accuracy[row["config_id"]],
                float(row["disagreement_accuracy"]),
                float(row["consistent_accuracy"]),
                -int(row["prefix_length"]),
                -int(row["training_steps"]),
            ),
        )
        status = "promote_candidate"
    else:
        recommended = baseline
        status = "retain_baseline"

    assessments = _assess_pairs(baseline, rows)
    for assessment in assessments:
        assessment["recommended_accuracy"] = float(
            recommended[f"pair_{assessment['pair']}_accuracy"]
        )
        recommended_delta = (
            assessment["recommended_accuracy"] - assessment["baseline_accuracy"]
        )
        assessment["recommended_delta"] = round(recommended_delta, 6)

    baseline_disagreement = float(baseline["disagreement_accuracy"])
    baseline_consistent = float(baseline["consistent_accuracy"])
    recommended_disagreement = float(recommended["disagreement_accuracy"])
    recommended_consistent = float(recommended["consistent_accuracy"])
    uncertainty = [item for item in assessments if item["uncertain"]]
    rationale: list[str] = []
    if status == "promote_candidate":
        rationale.append(
            "候选配置在留出分歧样本上达到门槛，同时未让一致样本准确率明显退化，"
            "且不存在负向可判定的易混类别对。"
        )
    else:
        rationale.append(
            "没有候选组合同时满足分歧样本增益、一致样本容忍度与易混类别对方向约束；"
            "因此保留最小前缀长度与最少训练步数的基线。"
        )
    rationale.append(
        f"推荐配置相对基线的分歧样本准确率变化为 "
        f"{recommended_disagreement - baseline_disagreement:+.6f}，"
        f"一致样本准确率变化为 {recommended_consistent - baseline_consistent:+.6f}。"
    )
    if uncertainty:
        rationale.append(
            "以下易混类别对的对比增益方向仍不确定，未据此强行给出方向性结论："
            + "、".join(item["display"] for item in uncertainty)
            + "。"
        )
    else:
        rationale.append("三个易混类别对均有明确的正向或负向对比证据。")
    rationale.append(
        "总体准确率只作为辅助展示；推荐主要由分歧样本、一致样本及类别对指标共同决定。"
    )

    return {
        "status": status,
        "baseline_config_id": baseline["config_id"],
        "recommended_config_id": recommended["config_id"],
        "baseline": {
            "prefix_length": baseline["prefix_length"],
            "training_steps": baseline["training_steps"],
            "disagreement_accuracy": baseline_disagreement,
            "consistent_accuracy": baseline_consistent,
            "overall_accuracy": float(baseline["overall_accuracy"]),
        },
        "recommended": {
            "prefix_length": recommended["prefix_length"],
            "training_steps": recommended["training_steps"],
            "disagreement_accuracy": recommended_disagreement,
            "consistent_accuracy": recommended_consistent,
            "overall_accuracy": float(recommended["overall_accuracy"]),
        },
        "recommended_vs_baseline": {
            "disagreement_accuracy_delta": round(
                recommended_disagreement - baseline_disagreement, 6
            ),
            "consistent_accuracy_delta": round(
                recommended_consistent - baseline_consistent, 6
            ),
            "overall_accuracy_delta": round(
                float(recommended["overall_accuracy"])
                - float(baseline["overall_accuracy"]),
                6,
            ),
            "disagreement_minus_consistent_accuracy": round(
                recommended_disagreement - recommended_consistent, 6
            ),
        },
        "pair_assessments": assessments,
        "uncertain_pairs": [
            {
                "pair": item["pair"],
                "display": item["display"],
                "status": "uncertain",
                "reason": item["uncertainty_reason"],
            }
            for item in uncertainty
        ],
        "rationale": rationale,
    }


def run_comparison_matrix(
    seed: int,
    prefix_lengths: list[int],
    training_steps: list[int],
    workspace: Path | None = None,
    batch_size: int = 32,
    learning_rate: float = 0.008,
    force: bool = False,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    dataset_manifest = read_json(dataset_manifest_path(seed, workspace))
    split_manifest = read_json(split_path(seed, workspace))
    if not prefix_lengths or not training_steps:
        raise ValueError("At least one prefix length and one training-step value are required")
    if max(prefix_lengths) > 24:
        raise ValueError("Prefix lengths above 24 are not supported")
    if min(prefix_lengths) < 1 or min(training_steps) < 1:
        raise ValueError("Prefix lengths and training steps must be positive")

    rows: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    reused_flags: list[dict[str, Any]] = []
    for prefix_length in sorted(set(prefix_lengths)):
        for training_steps_value in sorted(set(training_steps)):
            record, reused = train_configuration(
                seed=seed,
                prefix_length=prefix_length,
                training_steps=training_steps_value,
                workspace=workspace,
                batch_size=batch_size,
                learning_rate=learning_rate,
                force=force,
            )
            records.append(record)
            rows.append(record["comparison_row"])
            reused_flags.append(
                {
                    "config_id": record["config_id"],
                    "reused_existing_record": reused,
                }
            )

    table = _build_table(
        seed,
        rows,
        split_manifest["split_id"],
        dataset_manifest["dataset_sha256"],
    )
    recommendation = build_recommendation(table)
    root = results_dir(workspace)
    write_json(root / "comparison.json", table)
    _write_csv(root / "comparison.csv", table)
    write_json(root / "recommendation.json", recommendation)
    _write_markdown(root / "comparison.md", table, recommendation)
    for record in records:
        store = ConfigStore(record["config_id"], workspace)
        write_json(store.artifact_path("comparison_table.json"), table)
        write_json(store.artifact_path("recommendation.json"), recommendation)
    return table, recommendation, reused_flags

