"""Human-readable summaries and JSON export helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .analysis import BatchAnalysis
from .evaluation import EvaluationResult


def _number(value: Any, digits: int = 3) -> str:
    if value is None:
        return "NA"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _boundary(
    minimum: Any,
    maximum: Any,
    include_min: Any,
    include_max: Any,
) -> str:
    if include_min is None:
        include_min = True
    if include_max is None:
        include_max = False
    left = "[" if include_min else "("
    right = "]" if include_max else ")"
    low = "-∞" if minimum is None else _number(minimum, 3)
    high = "+∞" if maximum is None else _number(maximum, 3)
    return f"{left}{low}, {high}{right}"


def _gap_line(index: int, gap: dict[str, Any]) -> list[str]:
    if gap.get("gap_type") == "unlayerable_record":
        lines = [
            (
                f"{index}. [unlayerable_record] {gap.get('scaffold_raw', gap.get('backbone', ''))}"
                f" psa={gap.get('raw_psa_json', gap.get('raw_psa'))}"
                f" mw={gap.get('raw_mw_json', gap.get('raw_mw'))}"
                f" | 排除样本亏空={_number(gap['sample_deficit'])}"
                f" | attribution={gap['attribution']}"
            )
        ]
        missing = gap.get("missing_evidence_json", gap.get("missing_evidence", []))
        if missing:
            lines.append(f"   缺失证据: {', '.join(str(item) for item in missing)}")
        return lines
    psa_boundary = _boundary(
        gap.get("psa_min"),
        gap.get("psa_max"),
        gap.get("psa_include_min"),
        gap.get("psa_include_max"),
    )
    mw_boundary = _boundary(
        gap.get("mw_min"),
        gap.get("mw_max"),
        gap.get("mw_include_min"),
        gap.get("mw_include_max"),
    )
    lines = [
        (
            f"{index}. [{gap['gap_type']}] {gap.get('backbone_label', gap['backbone'])}"
            f" | PSA {gap.get('psa_label', gap.get('psa_interval', ''))} {psa_boundary}"
            f" | MW {gap.get('mw_label', gap.get('mw_interval', ''))} {mw_boundary}"
            f" | actual={_number(gap['actual_count'])}"
            f" expected={_number(gap['expected_count'])}"
            f" score={_number(gap['coverage_score'])}"
            f" deficit={_number(gap['sample_deficit'])}"
        ),
        (
            f"   attribution={gap['attribution']}"
            f" | missing_text={'/'.join(gap.get('missing_text_elements_json', gap.get('missing_text_elements', []))) or 'none'}"
            f" | missing_evidence={','.join(gap.get('missing_evidence_json', gap.get('missing_evidence', []))) or 'none'}"
        ),
    ]
    return lines


def _recommendation_line(index: int, recommendation: dict[str, Any]) -> str:
    target = " / ".join(
        value
        for value in (
            recommendation.get("target_backbone_label")
            or recommendation.get("target_backbone"),
            recommendation.get("target_psa_label")
            or recommendation.get("target_psa_interval"),
            recommendation.get("target_mw_label")
            or recommendation.get("target_mw_interval"),
        )
        if value
    )
    target = target or "元数据修复"
    return (
        f"{index}. {recommendation['action']} -> {target}"
        f" | add={recommendation['additional_samples']}"
        f" | {recommendation['recommendation_text']}"
    )


def _summary_body(
    run: dict[str, Any],
    layers: list[dict[str, Any]],
    gaps: list[dict[str, Any]],
    recommendations: list[dict[str, Any]],
    triggers: list[dict[str, Any]],
    definitions: dict[str, Any] | None,
    max_gaps: int,
    max_recommendations: int,
    max_triggers: int,
) -> list[str]:
    metrics = run["metrics_json"] if isinstance(run.get("metrics_json"), dict) else {}
    total = run["total_samples"]
    layerable = run["layerable_samples"]
    unlayerable = run["unlayerable_samples"]
    lines = [
        f"批次: {run['batch_id']}",
        (
            f"样本分母: 总数 {total} = 可分层 {layerable} + 不可分层 {unlayerable}"
            f"（不可分层率 {float(run['unlayerable_rate']):.3%}）"
        ),
        (
            f"参考层: {run['reference_layer_count']}；稀疏参考层: "
            f"{run['sparse_layer_count']}（{float(run['sparse_rate']):.1%}）；"
            f"关键稀疏层: {run['critical_sparse_layer_count']}"
        ),
        (
            f"总体覆盖: aggregate_coverage={_number(run['aggregate_coverage'])}；"
            f"expected_weighted_coverage_score="
            f"{_number(metrics.get('expected_weighted_coverage_score', run.get('aggregate_coverage')))}"
        ),
    ]
    uncovered_backbones = metrics.get("uncovered_backbones", [])
    if uncovered_backbones:
        lines.append(
            "未被覆盖骨架: "
            + "；".join(
                f"{item['label']}({item['backbone']})，期望 "
                f"{_number(item['expected_count'])}，亏空 {_number(item['deficit'])}"
                for item in uncovered_backbones
            )
        )
    else:
        lines.append("未被覆盖骨架: 无")
    uncovered_psa = metrics.get("uncovered_psa_intervals", [])
    if uncovered_psa:
        lines.append(
            "未充分覆盖 PSA 区间: "
            + "；".join(
                f"{item['label']} "
                f"{_boundary(item['min'], item['max'], item.get('include_min'), item.get('include_max'))}"
                f"(actual {item['actual_count']} / expected {_number(item['expected_count'])})"
                for item in uncovered_psa
            )
        )
    else:
        lines.append("未充分覆盖 PSA 区间: 无")
    uncovered_mw = metrics.get("uncovered_mw_intervals", [])
    if uncovered_mw:
        lines.append(
            "未充分覆盖 MW 区间: "
            + "；".join(
                f"{item['label']} "
                f"{_boundary(item['min'], item['max'], item.get('include_min'), item.get('include_max'))}"
                f"(actual {item['actual_count']} / expected {_number(item['expected_count'])})"
                for item in uncovered_mw
            )
        )
    else:
        lines.append("未充分覆盖 MW 区间: 无")
    sparse_layers = [item for item in layers if bool(item.get("is_sparse"))]
    lines.append(
        f"稀疏层明细（完整列表写入 SQLite）：共 {len(sparse_layers)}，"
        f"终端显示前 {min(len(sparse_layers), max_gaps)}"
    )
    for index, layer in enumerate(sparse_layers[:max_gaps], start=1):
        lines.append(
            f"  {index}. {layer.get('backbone_label', layer.get('backbone'))}"
            f" / {layer.get('psa_label', layer.get('psa_interval'))}"
            f" / {layer.get('mw_label', layer.get('mw_interval'))}"
            f" | actual={_number(layer['actual_count'])}"
            f" expected={_number(layer['expected_count'])}"
            f" score={_number(layer['coverage_score'])}"
            f" threshold={_number(layer['threshold'])}"
            f" deficit={_number(layer['deficit'])}"
        )
    lines.append(
        f"覆盖缺口与归因（共 {len(gaps)}，终端显示前 {min(len(gaps), max_gaps)}）："
    )
    for index, gap in enumerate(gaps[:max_gaps], start=1):
        lines.extend(_gap_line(index, gap))
    lines.append(
        f"重采样建议（共 {len(recommendations)}，终端显示前 "
        f"{min(len(recommendations), max_recommendations)}）："
    )
    for index, recommendation in enumerate(
        recommendations[:max_recommendations], start=1
    ):
        lines.append(_recommendation_line(index, recommendation))
    lines.append(f"总体结论: {run['verdict']}")
    lines.append(run["conclusion"])
    lines.append(
        f"结论触发条目（共 {len(triggers)}，终端显示前 {min(len(triggers), max_triggers)}）："
    )
    for index, trigger in enumerate(triggers[:max_triggers], start=1):
        lines.append(
            f"  {index}. [{trigger['severity']}/{trigger['category']}] "
            f"{trigger['message']}"
        )
    if definitions is not None:
        coverage = definitions.get("coverage", {})
        lines.append(
            "评分口径: coverage_score = min(1, (actual + alpha*expected_share) / "
            "(expected_count + alpha*expected_share))；"
            f"alpha={coverage.get('smoothing_alpha', 'NA')}，"
            f"默认阈值={coverage.get('min_coverage_score', 'NA')}。"
        )
    return lines


def format_evaluation_summary(
    result: EvaluationResult,
    analysis: BatchAnalysis,
    *,
    db_path: str | Path | None = None,
    max_gaps: int = 20,
    max_recommendations: int = 10,
    max_triggers: int = 12,
) -> str:
    run = {
        "batch_id": result.batch_id,
        "total_samples": result.metrics["total_samples"],
        "layerable_samples": result.metrics["layerable_samples"],
        "unlayerable_samples": result.metrics["unlayerable_samples"],
        "unlayerable_rate": result.metrics["unlayerable_rate"],
        "reference_layer_count": result.metrics["reference_layer_count"],
        "sparse_layer_count": result.metrics["sparse_layer_count"],
        "sparse_rate": result.metrics["sparse_rate"],
        "critical_sparse_layer_count": result.metrics["critical_sparse_layer_count"],
        "uncovered_backbone_count": result.metrics["uncovered_backbone_count"],
        "uncovered_psa_interval_count": result.metrics[
            "uncovered_psa_interval_count"
        ],
        "uncovered_mw_interval_count": result.metrics[
            "uncovered_mw_interval_count"
        ],
        "aggregate_coverage": result.metrics["aggregate_coverage"],
        "aggregate_actual_expected_ratio": result.metrics[
            "aggregate_actual_expected_ratio"
        ],
        "verdict": analysis.verdict,
        "conclusion": analysis.conclusion,
        "metrics_json": result.metrics,
    }
    lines = _summary_body(
        run,
        result.layers,
        analysis.gaps,
        analysis.recommendations,
        analysis.conclusion_triggers,
        result.definitions.raw_document,
        max_gaps,
        max_recommendations,
        max_triggers,
    )
    if db_path is not None:
        lines.append(f"SQLite: {Path(db_path).resolve()}")
    return "\n".join(lines)


def format_stored_summary(
    report: dict[str, Any],
    *,
    db_path: str | Path | None = None,
    max_gaps: int = 20,
    max_recommendations: int = 10,
    max_triggers: int = 12,
) -> str:
    gaps = report["gaps"]
    gaps = sorted(
        gaps,
        key=lambda item: (
            0 if item.get("gap_source") == "sparse_layer" else 1,
            0 if item.get("is_critical") else 1,
            -float(item.get("sample_deficit") or 0.0),
            item["gap_id"],
        ),
    )
    lines = _summary_body(
        report,
        report["layers"],
        gaps,
        report["recommendations"],
        report["conclusion_triggers"],
        report.get("definitions_json"),
        max_gaps,
        max_recommendations,
        max_triggers,
    )
    if db_path is not None:
        lines.append(f"SQLite: {Path(db_path).resolve()}")
    return "\n".join(lines)


def build_evaluation_json(
    result: EvaluationResult,
    analysis: BatchAnalysis,
    *,
    definitions_path: str | Path,
    samples_path: str | Path,
) -> dict[str, Any]:
    return {
        "batch_id": result.batch_id,
        "definitions_path": str(Path(definitions_path).resolve()),
        "samples_path": str(Path(samples_path).resolve()),
        "metrics": result.metrics,
        "layers": result.layers,
        "dimensions": {
            "backbone": result.backbone_coverage,
            "psa": result.psa_coverage,
            "mw": result.mw_coverage,
        },
        "unlayerable_records": result.unlayerable_records,
        "assignments": [
            assignment.to_dict(result.definitions) for assignment in result.assignments
        ],
        "gaps": analysis.gaps,
        "recommendations": analysis.recommendations,
        "verdict": analysis.verdict,
        "conclusion": analysis.conclusion,
        "conclusion_triggers": analysis.conclusion_triggers,
        "attribution_counts": analysis.attribution_counts,
        "critical_gap_attribution_counts": analysis.critical_gap_attribution_counts,
    }


def build_comparison(
    base: dict[str, Any],
    target: dict[str, Any],
) -> dict[str, Any]:
    base_layers = {
        (item["backbone"], item["psa_interval"], item["mw_interval"]): item
        for item in base["layers"]
    }
    target_layers = {
        (item["backbone"], item["psa_interval"], item["mw_interval"]): item
        for item in target["layers"]
    }
    layer_changes: list[dict[str, Any]] = []
    for key in sorted(set(base_layers) | set(target_layers)):
        left = base_layers.get(key)
        right = target_layers.get(key)
        left_actual = int(left["actual_count"]) if left else 0
        right_actual = int(right["actual_count"]) if right else 0
        left_sparse = bool(left and left["is_sparse"])
        right_sparse = bool(right and right["is_sparse"])
        left_score = float(left["coverage_score"]) if left and left["coverage_score"] is not None else None
        right_score = (
            float(right["coverage_score"])
            if right and right["coverage_score"] is not None
            else None
        )
        if (
            left_actual != right_actual
            or left_sparse != right_sparse
            or left_score != right_score
        ):
            layer_changes.append(
                {
                    "backbone": key[0],
                    "psa_interval": key[1],
                    "mw_interval": key[2],
                    "actual_before": left_actual,
                    "actual_after": right_actual,
                    "actual_delta": right_actual - left_actual,
                    "sparse_before": left_sparse,
                    "sparse_after": right_sparse,
                    "score_before": left_score,
                    "score_after": right_score,
                }
            )
    base_gaps = {item["gap_id"] for item in base["gaps"]}
    target_gaps = {item["gap_id"] for item in target["gaps"]}
    return {
        "base_batch_id": base["batch_id"],
        "target_batch_id": target["batch_id"],
        "base_verdict": base["verdict"],
        "target_verdict": target["verdict"],
        "base": {
            "aggregate_coverage": base["aggregate_coverage"],
            "sparse_layer_count": base["sparse_layer_count"],
            "uncovered_backbone_count": base["uncovered_backbone_count"],
            "gap_count": base["gap_count"],
            "condition_not_driven_gap_count": base[
                "condition_not_driven_gap_count"
            ],
            "sampling_bias_gap_count": base["sampling_bias_gap_count"],
            "pending_gap_count": base["pending_gap_count"],
        },
        "target": {
            "aggregate_coverage": target["aggregate_coverage"],
            "sparse_layer_count": target["sparse_layer_count"],
            "uncovered_backbone_count": target["uncovered_backbone_count"],
            "gap_count": target["gap_count"],
            "condition_not_driven_gap_count": target[
                "condition_not_driven_gap_count"
            ],
            "sampling_bias_gap_count": target["sampling_bias_gap_count"],
            "pending_gap_count": target["pending_gap_count"],
        },
        "layer_changes": layer_changes,
        "resolved_gap_ids": sorted(base_gaps - target_gaps),
        "new_gap_ids": sorted(target_gaps - base_gaps),
    }


def format_comparison(
    comparison: dict[str, Any],
    *,
    max_layers: int = 30,
    max_gaps: int = 20,
) -> str:
    base = comparison["base"]
    target = comparison["target"]
    lines = [
        f"基线批次: {comparison['base_batch_id']}",
        f"目标批次: {comparison['target_batch_id']}",
        (
            f"覆盖率: {_number(base['aggregate_coverage'])} -> "
            f"{_number(target['aggregate_coverage'])}"
        ),
        (
            f"稀疏层: {base['sparse_layer_count']} -> "
            f"{target['sparse_layer_count']}"
        ),
        (
            f"未覆盖骨架: {base['uncovered_backbone_count']} -> "
            f"{target['uncovered_backbone_count']}"
        ),
        (
            f"缺口: {base['gap_count']} -> {target['gap_count']}；归因 "
            f"condition_not_driven {base['condition_not_driven_gap_count']} -> "
            f"{target['condition_not_driven_gap_count']}，sampling_bias "
            f"{base['sampling_bias_gap_count']} -> {target['sampling_bias_gap_count']}，"
            f"pending {base['pending_gap_count']} -> {target['pending_gap_count']}"
        ),
        (
            f"结论: {comparison['base_verdict']} -> "
            f"{comparison['target_verdict']}"
        ),
        f"逐层变化（前 {max_layers} 条）：",
    ]
    for index, change in enumerate(comparison["layer_changes"][:max_layers], start=1):
        lines.append(
            f"  {index}. {change['backbone']} / {change['psa_interval']} / "
            f"{change['mw_interval']}: actual {change['actual_before']} -> "
            f"{change['actual_after']} (delta {change['actual_delta']:+d}), "
            f"score {_number(change['score_before'])} -> "
            f"{_number(change['score_after'])}, "
            f"sparse {change['sparse_before']} -> {change['sparse_after']}"
        )
    if not comparison["layer_changes"]:
        lines.append("  无逐层变化")
    lines.append(
        f"已消除缺口: {len(comparison['resolved_gap_ids'])}"
    )
    for gap_id in comparison["resolved_gap_ids"][:max_gaps]:
        lines.append(f"  - {gap_id}")
    lines.append(f"新增缺口: {len(comparison['new_gap_ids'])}")
    for gap_id in comparison["new_gap_ids"][:max_gaps]:
        lines.append(f"  - {gap_id}")
    return "\n".join(lines)


def write_json(path: str | Path, payload: Any) -> None:
    Path(path).write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
