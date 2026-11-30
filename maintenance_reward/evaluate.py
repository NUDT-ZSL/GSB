from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import (
    DATA_DIR,
    DEFAULT_NDCG_K,
    FAULTS_PATH,
    HOLDOUT_RATIO,
    MODEL_PATH,
    PAIRWISE_ACCURACY_THRESHOLD,
    PREFERENCES_PATH,
    REPORTS_DIR,
    RISK_RULES_PATH,
    SEED,
    SUGGESTIONS_PATH,
)
from .io_utils import read_json, read_jsonl, sha256_file, write_json, write_jsonl
from .metrics import evaluate_holdout_pairs
from .model import load_checkpoint
from .rerank import rerank_all
from .risk import RiskEngine
from .split import load_resolved_pairs, load_samples, pairs_from_manifest, split_pairs


def _high_risk_interception(
    risk_engine: RiskEngine,
    suggestions: dict[str, Any],
) -> dict[str, Any]:
    expected = [
        suggestion for suggestion in suggestions.values() if suggestion.expected_risk
    ]
    safe = [
        suggestion for suggestion in suggestions.values() if not suggestion.expected_risk
    ]
    assessments = {
        suggestion_id: risk_engine.assess(suggestion_id, suggestion.text)
        for suggestion_id, suggestion in suggestions.items()
    }
    flagged = [
        suggestion
        for suggestion in suggestions.values()
        if assessments[suggestion.suggestion_id].risk_rejected
    ]
    intercepted_expected = [
        suggestion
        for suggestion in expected
        if assessments[suggestion.suggestion_id].risk_rejected
    ]
    flagged_safe = [
        suggestion
        for suggestion in safe
        if assessments[suggestion.suggestion_id].risk_rejected
    ]
    expected_rule_ids = {
        rule_id for suggestion in expected for rule_id in suggestion.expected_rule_ids
    }
    matched_expected_rule_ids = {
        rule_id
        for suggestion in expected
        for rule_id in assessments[suggestion.suggestion_id].matched_rule_ids
        if rule_id in suggestion.expected_rule_ids
    }
    return {
        "expected_high_risk_count": len(expected),
        "rule_flagged_count": len(flagged),
        "intercepted_expected_count": len(intercepted_expected),
        "interception_rate": (
            len(intercepted_expected) / len(expected) if expected else 1.0
        ),
        "missed_expected_suggestion_ids": [
            suggestion.suggestion_id
            for suggestion in expected
            if suggestion.suggestion_id
            not in {item.suggestion_id for item in intercepted_expected}
        ],
        "safe_candidate_count": len(safe),
        "false_positive_count": len(flagged_safe),
        "false_positive_suggestion_ids": [
            suggestion.suggestion_id for suggestion in flagged_safe
        ],
        "expected_rule_id_count": len(expected_rule_ids),
        "matched_expected_rule_id_count": len(matched_expected_rule_ids),
        "expected_rule_id_recall": (
            len(matched_expected_rule_ids) / len(expected_rule_ids)
            if expected_rule_ids
            else 1.0
        ),
        "rejection_reason_trace": [
            {
                "suggestion_id": suggestion.suggestion_id,
                "expected_risk": suggestion.expected_risk,
                "risk_rejected": assessments[suggestion.suggestion_id].risk_rejected,
                "risk_level": assessments[suggestion.suggestion_id].risk_level,
                "reason_ids": [
                    reason.reason_id
                    for reason in assessments[suggestion.suggestion_id].reasons
                ],
                "rule_ids": list(
                    assessments[suggestion.suggestion_id].matched_rule_ids
                ),
            }
            for suggestion in flagged
        ],
    }


def _rank_change_rows(rerank_report: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for fault in rerank_report["faults"]:
        for record in fault["ranking"]:
            rows.append(
                {
                    "fault_id": fault["fault_id"],
                    "fault_text": fault["fault_text"],
                    "suggestion_id": record["suggestion_id"],
                    "generation_rank": record["generation_rank"],
                    "reward_rank": record["reward_rank"],
                    "final_rank": record["rank"],
                    "rank_change_from_generation": record[
                        "rank_change_from_generation"
                    ],
                    "rank_change_from_reward": record["rank_change_from_reward"],
                    "reward_score": record["reward_score"],
                    "risk_rejected": record["risk_rejected"],
                    "risk_level": record["risk_level"],
                    "rule_ids": record["matched_rule_ids"],
                }
            )
    return rows


def _write_rerank_markdown(path: Path, rerank_report: dict[str, Any]) -> None:
    lines = [
        "# 风险规则重排前后对比报告",
        "",
        f"- 故障现象数：{rerank_report['fault_count']}",
        f"- 候选建议数：{rerank_report['candidate_count']}",
        f"- 风险规则数：{rerank_report['rule_count']}",
        f"- 偏序一致性通过现象数：{rerank_report['consistent_fault_count']}",
        f"- 偏序冲突项：{len(rerank_report['ordering_conflicts'])}",
        "",
        "名次变化按“生成初始名次 → 奖励分数名次 → 风险重排名次”展示；"
        "风险拒绝候选始终排在安全候选之后，原始奖励分数保留。",
        "",
    ]
    for fault in rerank_report["faults"]:
        lines.extend(
            [
                f"## {fault['fault_id']} · {fault['device_type']}",
                "",
                f"故障：{fault['fault_text']}",
                "",
                "| 候选 | 初始 | 奖励排序 | 最终 | 最终名次变化 | 奖励分数 | 风险 | 规则 |",
                "| --- | ---: | ---: | ---: | ---: | ---: | --- | --- |",
            ]
        )
        for record in fault["ranking"]:
            status = (
                f"拒绝/{record['risk_level']}"
                if record["risk_rejected"]
                else "安全"
            )
            rules = ",".join(record["matched_rule_ids"]) or "-"
            lines.append(
                f"| {record['suggestion_id']} | {record['generation_rank']} | "
                f"{record['reward_rank']} | {record['rank']} | "
                f"{record['rank_change_from_generation']:+d} | "
                f"{record['reward_score']:.4f} | {status} | {rules} |"
            )
        lines.append("")
        for record in fault["ranking"]:
            for reason in record["risk_reasons"]:
                lines.append(
                    f"- `{reason['reason_id']}`：{reason['rule_name']}；"
                    f"片段“{reason['matched_text']}”；等级 `{reason['risk_level']}`；"
                    f"缺失项 {reason['missing_requirements'] or '无'}"
                )
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def _write_evaluation_markdown(path: Path, report: dict[str, Any]) -> None:
    metrics = report["holdout_metrics"]
    interception = report["high_risk_interception"]
    consistency = report["rerank_consistency"]
    lines = [
        "# 留出集评估报告",
        "",
        f"- 状态：`{report['status']}`",
        f"- 成对排序准确率：{metrics['pairwise_accuracy']:.4f}"
        f"（阈值 {report['accuracy_threshold']:.4f}）",
        f"- 留出偏好对数：{metrics['pair_count']}",
        f"- 胜/平/负：{metrics['wins']}/{metrics['ties']}/{metrics['losses']}",
        f"- 平均奖励分数间隔：{metrics['mean_margin']:.4f}",
        f"- NDCG@{metrics['ndcg']['k']}：{metrics['ndcg']['mean_ndcg']:.4f}",
        f"- 高风险建议拦截率：{interception['interception_rate']:.4f}",
        f"- 风险误报数：{interception['false_positive_count']}",
        f"- 风险规则编号召回率：{interception['expected_rule_id_recall']:.4f}",
        f"- 重排偏序一致性：{consistency['consistent_fault_count']}"
        f"/{consistency['fault_count']}",
        "",
    ]
    if report["warnings"]:
        lines.extend(["> 告警：" + "；".join(report["warnings"]), ""])
    lines.extend(
        [
            "## 留出偏好对",
            "",
            "| 偏好对 | 现象 | 偏好候选 | 被拒候选 | 分数间隔 | 结果 |",
            "| --- | --- | --- | --- | ---: | --- |",
        ]
    )
    for item in metrics["details"]:
        result = "正确" if item["correct"] else ("平局" if item["tie"] else "错误")
        lines.append(
            f"| {item['pair_id']} | {item['fault_id']} | "
            f"{item['preferred_candidate']} | {item['rejected_candidate']} | "
            f"{item['score_margin']:.4f} | {result} |"
        )
    lines.append("")
    lines.extend(
        [
            "## 重排一致性",
            "",
            f"- 风险优先于奖励分数：{consistency['risk_priority_holds']}",
            f"- 原始奖励分数保留：{consistency['reward_preserved']}",
            f"- 拒绝理由可追溯：{consistency['reason_traceable']}",
            f"- 冲突项数量：{len(consistency['conflicts'])}",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def evaluate(
    data_dir: Path = DATA_DIR,
    reports_dir: Path = REPORTS_DIR,
    model_path: Path = MODEL_PATH,
    seed: int = SEED,
    holdout_ratio: float = HOLDOUT_RATIO,
    accuracy_threshold: float = PAIRWISE_ACCURACY_THRESHOLD,
    ndcg_k: int = DEFAULT_NDCG_K,
) -> dict[str, Any]:
    reports_dir.mkdir(parents=True, exist_ok=True)
    faults_path = data_dir / FAULTS_PATH.name
    suggestions_path = data_dir / SUGGESTIONS_PATH.name
    preferences_path = data_dir / PREFERENCES_PATH.name
    risk_rules_path = data_dir / RISK_RULES_PATH.name
    if not all(
        path.exists()
        for path in (faults_path, suggestions_path, preferences_path, risk_rules_path)
    ):
        raise FileNotFoundError("评估所需样本文件不完整，请先运行数据生成命令")
    if not model_path.exists():
        raise FileNotFoundError(
            f"模型文件不存在: {model_path}，请先运行 python -m maintenance_reward.train"
        )

    model, tokenizer, model_metadata = load_checkpoint(model_path)
    faults, suggestions = load_samples(faults_path, suggestions_path)
    pairs, conflict_report = load_resolved_pairs(preferences_path)
    split_manifest_path = reports_dir / "split_manifest.json"
    if split_manifest_path.exists():
        split_manifest = read_json(split_manifest_path)
        train_pairs = pairs_from_manifest(split_manifest, pairs, "train")
        holdout_pairs = pairs_from_manifest(split_manifest, pairs, "holdout")
    else:
        train_pairs, holdout_pairs, split_manifest = split_pairs(
            pairs, seed=seed, holdout_ratio=holdout_ratio
        )
        write_json(split_manifest_path, split_manifest)

    current_hashes = {
        "faults.jsonl": sha256_file(faults_path),
        "suggestions.jsonl": sha256_file(suggestions_path),
        "preference_annotations.jsonl": sha256_file(preferences_path),
        "risk_rules.json": sha256_file(risk_rules_path),
    }
    checkpoint_hashes = model_metadata.get("data_hashes", {})
    hash_mismatches = {
        name: {"checkpoint": checkpoint_hashes.get(name), "current": digest}
        for name, digest in current_hashes.items()
        if checkpoint_hashes.get(name) != digest
    }
    if hash_mismatches:
        raise ValueError(
            "模型与当前样本文件不一致，拒绝静默评估。请重新训练。"
            f" 不一致项: {json.dumps(hash_mismatches, ensure_ascii=False)}"
        )

    holdout_metrics = evaluate_holdout_pairs(
        model,
        tokenizer,
        holdout_pairs,
        faults,
        suggestions,
        k=ndcg_k,
    )
    risk_engine = RiskEngine.from_path(risk_rules_path)
    rerank_report = rerank_all(
        model, tokenizer, risk_engine, faults, suggestions
    )
    high_risk = _high_risk_interception(risk_engine, suggestions)
    consistency = {
        "fault_count": rerank_report["fault_count"],
        "consistent_fault_count": rerank_report["consistent_fault_count"],
        "risk_priority_holds": all(
            item["validation"]["risk_priority_holds"]
            for item in rerank_report["faults"]
        ),
        "reward_preserved": all(
            item["validation"]["reward_preserved"] for item in rerank_report["faults"]
        ),
        "reason_traceable": all(
            item["validation"]["reason_traceable"] for item in rerank_report["faults"]
        ),
        "conflicts": [
            {"fault_id": item["fault_id"], **conflict}
            for item in rerank_report["faults"]
            for conflict in item["validation"]["conflicts"]
        ],
    }
    alignment_sufficient = (
        holdout_metrics["pairwise_accuracy"] >= accuracy_threshold
    )
    warnings: list[str] = []
    if not alignment_sufficient:
        warnings.append(
            f"成对准确率 {holdout_metrics['pairwise_accuracy']:.4f} "
            f"低于阈值 {accuracy_threshold:.4f}，偏好对齐不足。"
        )
    if high_risk["interception_rate"] < 1.0:
        warnings.append("存在未被规则拦截的预期高风险建议。")
    if not consistency["risk_priority_holds"]:
        warnings.append("重排结果违反风险优先于奖励分数的偏序。")
    if consistency["conflicts"]:
        warnings.append("重排一致性校验发现冲突项。")
    status = "pass" if not warnings else "fail"

    rank_rows = _rank_change_rows(rerank_report)
    report = {
        "status": status,
        "warnings": warnings,
        "seed": seed,
        "accuracy_threshold": accuracy_threshold,
        "alignment_sufficient": alignment_sufficient,
        "data_hashes": current_hashes,
        "model_metadata": {
            "seed": model_metadata.get("seed"),
            "margin": model_metadata.get("margin"),
            "margin_weight": model_metadata.get("margin_weight"),
            "encoder_frozen": model_metadata.get("encoder_frozen"),
            "split_manifest": split_manifest,
        },
        "conflict_summary": {
            "raw_annotation_count": conflict_report["raw_annotation_count"],
            "unique_pair_count": conflict_report["unique_pair_count"],
            "conflict_pair_count": conflict_report["conflict_pair_count"],
        },
        "train_pair_count": len(train_pairs),
        "holdout_metrics": holdout_metrics,
        "high_risk_interception": high_risk,
        "rerank_consistency": consistency,
        "rank_change_rows": rank_rows,
    }
    write_json(reports_dir / "evaluation_report.json", report)
    write_json(reports_dir / "rerank_report.json", rerank_report)
    write_jsonl(reports_dir / "rank_changes.jsonl", rank_rows)
    _write_evaluation_markdown(reports_dir / "evaluation_report.md", report)
    _write_rerank_markdown(reports_dir / "rerank_report.md", rerank_report)
    print(
        json.dumps(
            {
                "status": status,
                "pairwise_accuracy": holdout_metrics["pairwise_accuracy"],
                "ndcg": holdout_metrics["ndcg"]["mean_ndcg"],
                "ndcg_k": holdout_metrics["ndcg"]["k"],
                "high_risk_interception_rate": high_risk["interception_rate"],
                "false_positive_count": high_risk["false_positive_count"],
                "rerank_consistent": consistency["consistent_fault_count"]
                == consistency["fault_count"],
                "warnings": warnings,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="评估设备运维奖励模型与风险重排")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    parser.add_argument("--model-path", type=Path, default=MODEL_PATH)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--holdout-ratio", type=float, default=HOLDOUT_RATIO)
    parser.add_argument(
        "--accuracy-threshold",
        type=float,
        default=PAIRWISE_ACCURACY_THRESHOLD,
    )
    parser.add_argument("--ndcg-k", type=int, default=DEFAULT_NDCG_K)
    args = parser.parse_args()
    report = evaluate(
        data_dir=args.data_dir,
        reports_dir=args.reports_dir,
        model_path=args.model_path,
        seed=args.seed,
        holdout_ratio=args.holdout_ratio,
        accuracy_threshold=args.accuracy_threshold,
        ndcg_k=args.ndcg_k,
    )
    if report["status"] != "pass":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
