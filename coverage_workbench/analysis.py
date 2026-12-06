"""Gap construction, attribution, resampling recommendations, and verdict."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .attribution import CorpusEvidence, attribute_gap, build_corpus_evidence
from .definitions import IntervalDefinition, LayerDefinitions
from .evaluation import EvaluationResult


@dataclass
class BatchAnalysis:
    gaps: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    verdict: str
    conclusion: str
    conclusion_triggers: list[dict[str, Any]]
    attribution_counts: dict[str, int]
    critical_gap_attribution_counts: dict[str, int]


def _cell_gap(layer: dict[str, Any]) -> dict[str, Any]:
    return {
        "gap_id": (
            f"sparse:{layer['backbone']}|{layer['psa_interval']}|{layer['mw_interval']}"
        ),
        "gap_source": "sparse_layer",
        "gap_type": "missing_cell" if layer["actual_count"] == 0 else "sparse_cell",
        "gap_scope": "backbone_psa_mw_cell",
        "backbone": layer["backbone"],
        "backbone_label": layer["backbone_label"],
        "psa_interval": layer["psa_interval"],
        "psa_label": layer["psa_label"],
        "psa_min": layer["psa_min"],
        "psa_max": layer["psa_max"],
        "psa_include_min": layer["psa_include_min"],
        "psa_include_max": layer["psa_include_max"],
        "mw_interval": layer["mw_interval"],
        "mw_label": layer["mw_label"],
        "mw_min": layer["mw_min"],
        "mw_max": layer["mw_max"],
        "mw_include_min": layer["mw_include_min"],
        "mw_include_max": layer["mw_include_max"],
        "expected_share": layer["expected_share"],
        "expected_count": layer["expected_count"],
        "actual_count": layer["actual_count"],
        "coverage_score": layer["coverage_score"],
        "threshold": layer["threshold"],
        "sample_deficit": layer["deficit"],
        "deficit_basis": "expected_count_minus_actual_count",
        "affected_sample_count": layer["actual_count"],
        "is_critical": layer["is_critical"],
        "reason_codes": [],
        "raw_psa": None,
        "raw_mw": None,
    }


def _unlayerable_gap(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "gap_id": f"unlayerable:{record['sample_id']}",
        "gap_source": "unlayerable_record",
        "gap_type": "unlayerable_record",
        "gap_scope": "record",
        "backbone": record["scaffold_raw"],
        "backbone_label": record["scaffold_raw"],
        "psa_interval": "",
        "psa_label": "",
        "psa_min": None,
        "psa_max": None,
        "psa_include_min": None,
        "psa_include_max": None,
        "mw_interval": "",
        "mw_label": "",
        "mw_min": None,
        "mw_max": None,
        "mw_include_min": None,
        "mw_include_max": None,
        "expected_share": None,
        "expected_count": None,
        "actual_count": 0,
        "coverage_score": None,
        "threshold": None,
        "sample_deficit": 1.0,
        "deficit_basis": "excluded_unlayerable_sample",
        "affected_sample_count": 1,
        "is_critical": False,
        "reason_codes": list(record["reason_codes"]),
        "raw_psa": record["psa_raw"],
        "raw_mw": record["mw_raw"],
        "source_sample_id": record["sample_id"],
    }


def _reference_group_share(
    definitions: LayerDefinitions,
    dimension: str,
    target: str,
) -> float:
    total = sum(cell.share for cell in definitions.reference_cells.values())
    if dimension == "backbone":
        value = sum(
            cell.share for cell in definitions.reference_cells.values() if cell.backbone == target
        )
    elif dimension == "psa":
        value = sum(
            cell.share
            for cell in definitions.reference_cells.values()
            if cell.psa_interval == target
        )
    elif dimension == "mw":
        value = sum(
            cell.share
            for cell in definitions.reference_cells.values()
            if cell.mw_interval == target
        )
    else:  # pragma: no cover - internal guard
        raise ValueError(f"unknown reference dimension: {dimension}")
    return value / total if total else 0.0


def _condition_text(
    backbone_label: str,
    backbone_canonical: str,
    psa: IntervalDefinition,
    mw: IntervalDefinition,
) -> str:
    return (
        f"生成{backbone_label}（{backbone_canonical}）骨架的候选构象；"
        f"极性表面积目标区间为{psa.label} {psa.boundary_text}，"
        f"分子量目标区间为{mw.label} {mw.boundary_text}。"
    )


def _text_elements(definitions: LayerDefinitions, gap: dict[str, Any]) -> dict[str, Any]:
    backbone = definitions.resolve_backbone(gap["backbone"])
    psa = definitions.psa_interval(gap["psa_interval"])
    mw = definitions.mw_interval(gap["mw_interval"])
    assert backbone is not None
    return {
        "backbone_terms": list(backbone.all_text_terms),
        "psa_terms": list(psa.all_text_terms),
        "mw_terms": list(mw.all_text_terms),
        "psa_boundary": psa.boundary_text,
        "mw_boundary": mw.boundary_text,
    }


def _mapped_recommendation(
    definitions: LayerDefinitions,
    gap: dict[str, Any],
    layerable_samples: int,
) -> dict[str, Any]:
    backbone = definitions.resolve_backbone(gap["backbone"])
    psa = definitions.psa_interval(gap["psa_interval"])
    mw = definitions.mw_interval(gap["mw_interval"])
    assert backbone is not None
    attribution = gap["attribution"]
    deficit = float(gap["sample_deficit"])
    additional_count = max(0, math.ceil(deficit))
    current_total = layerable_samples
    post_resample_share = (
        additional_count / (current_total + additional_count)
        if current_total + additional_count > 0
        else 0.0
    )
    target_mix = {
        "backbone_share": _reference_group_share(
            definitions, "backbone", gap["backbone"]
        ),
        "psa_interval_share": _reference_group_share(
            definitions, "psa", gap["psa_interval"]
        ),
        "mw_interval_share": _reference_group_share(
            definitions, "mw", gap["mw_interval"]
        ),
        "cell_share": float(gap["expected_share"] or 0.0),
        "additional_samples": additional_count,
        "additional_share_after_resampling": post_resample_share,
    }
    text_elements = _text_elements(definitions, gap)
    suggested_text = _condition_text(
        backbone.label,
        backbone.canonical,
        psa,
        mw,
    )
    if attribution == "condition_not_driven":
        action = "supplement_condition_text"
        required = list(gap.get("missing_text_elements", []))
        recommendation = (
            f"在条件文本中补充 {backbone.label} / {psa.label} / {mw.label} "
            f"对应要素，目标补足至少 {additional_count} 条。"
        )
    elif attribution == "sampling_bias":
        action = "rebalance_sampling"
        required = []
        recommendation = (
            f"保留现有条件语义，将重采样样本导向 {psa.label} {psa.boundary_text} "
            f"且分子量在 {mw.boundary_text} 的 {backbone.label} 单元；"
            f"本单元至少增加 {additional_count} 条；参考配比为 PSA "
            f"{target_mix['psa_interval_share']:.4f} / MW "
            f"{target_mix['mw_interval_share']:.4f} / 骨架 "
            f"{target_mix['backbone_share']:.4f} / 交叉单元 "
            f"{target_mix['cell_share']:.4f}。"
        )
    else:
        action = "collect_evidence"
        required = list(gap.get("missing_evidence", []))
        recommendation = (
            "暂不强制选择归因分支；先补齐证据 "
            f"{', '.join(required) if required else 'condition_text/sample_source_model'}，"
            "再决定补充条件文本或调整采样配比。"
        )
    return {
        "recommendation_id": f"rec:{gap['gap_id']}",
        "gap_id": gap["gap_id"],
        "action": action,
        "target_backbone": backbone.canonical,
        "target_backbone_label": backbone.label,
        "target_psa_interval": psa.interval_id,
        "target_psa_label": psa.label,
        "target_psa_min": psa.minimum,
        "target_psa_max": psa.maximum,
        "target_mw_interval": mw.interval_id,
        "target_mw_label": mw.label,
        "target_mw_min": mw.minimum,
        "target_mw_max": mw.maximum,
        "additional_samples": additional_count,
        "target_cell_share": float(gap["expected_share"] or 0.0),
        "target_mix_json": target_mix,
        "text_elements_json": text_elements,
        "required_evidence_json": required,
        "suggested_condition_text": suggested_text,
        "recommendation_text": recommendation,
    }


def _unlayerable_recommendation(
    definitions: LayerDefinitions,
    gap: dict[str, Any],
) -> dict[str, Any]:
    reason_codes = list(gap.get("reason_codes", []))
    allowed_backbones = [
        {"canonical": item.canonical, "label": item.label, "synonyms": list(item.synonyms)}
        for item in definitions.backbones
    ]
    allowed_psa = [
        {
            "interval_id": item.interval_id,
            "label": item.label,
            "min": item.minimum,
            "max": item.maximum,
            "include_min": item.include_minimum,
            "include_max": item.include_maximum,
        }
        for item in definitions.psa_intervals
    ]
    allowed_mw = [
        {
            "interval_id": item.interval_id,
            "label": item.label,
            "min": item.minimum,
            "max": item.maximum,
            "include_min": item.include_minimum,
            "include_max": item.include_maximum,
        }
        for item in definitions.mw_intervals
    ]
    return {
        "recommendation_id": f"rec:{gap['gap_id']}",
        "gap_id": gap["gap_id"],
        "action": "repair_metadata",
        "target_backbone": "",
        "target_backbone_label": "",
        "target_psa_interval": "",
        "target_psa_label": "",
        "target_psa_min": None,
        "target_psa_max": None,
        "target_mw_interval": "",
        "target_mw_label": "",
        "target_mw_min": None,
        "target_mw_max": None,
        "additional_samples": 0,
        "target_cell_share": None,
        "target_mix_json": {
            "allowed_backbones": allowed_backbones,
            "allowed_psa_intervals": allowed_psa,
            "allowed_mw_intervals": allowed_mw,
        },
        "text_elements_json": {},
        "required_evidence_json": list(gap.get("missing_evidence", [])),
        "suggested_condition_text": "",
        "recommendation_text": (
            "该条样本不能在约定层内定位，请先核对骨架名或属性数值；"
            f"原因码：{', '.join(reason_codes) or 'unknown'}。"
            "补充或修正元数据后重新运行，不得自动吸附到最近层。"
        ),
    }


def _trigger(
    trigger_id: str,
    severity: str,
    category: str,
    message: str,
    **extra: Any,
) -> dict[str, Any]:
    payload = {
        "trigger_id": trigger_id,
        "severity": severity,
        "category": category,
        "message": message,
    }
    payload.update(extra)
    return payload


def _build_verdict(
    result: EvaluationResult,
    gaps: list[dict[str, Any]],
    attribution_counts: dict[str, int],
    critical_attribution_counts: dict[str, int],
) -> tuple[str, str, list[dict[str, Any]]]:
    metrics = result.metrics
    policy = result.definitions.config.verdict
    triggers: list[dict[str, Any]] = []
    not_usable = False
    caution = False

    aggregate = float(metrics["aggregate_coverage"])
    if aggregate < policy.not_usable_aggregate_coverage:
        not_usable = True
        triggers.append(
            _trigger(
                "aggregate-coverage-not-usable",
                "not_usable",
                "aggregate_coverage",
                f"参考期望覆盖率 {aggregate:.3f} 低于不可用边界 "
                f"{policy.not_usable_aggregate_coverage:.3f}",
                value=aggregate,
            )
        )
    elif aggregate < policy.caution_aggregate_coverage:
        caution = True
        triggers.append(
            _trigger(
                "aggregate-coverage-caution",
                "caution",
                "aggregate_coverage",
                f"参考期望覆盖率 {aggregate:.3f} 低于谨慎边界 "
                f"{policy.caution_aggregate_coverage:.3f}",
                value=aggregate,
            )
        )

    sparse_rate = float(metrics["sparse_rate"])
    if sparse_rate >= policy.not_usable_sparse_rate:
        not_usable = True
        triggers.append(
            _trigger(
                "sparse-rate-not-usable",
                "not_usable",
                "sparse_rate",
                f"稀疏参考层占比 {sparse_rate:.3f} 达到不可用边界 "
                f"{policy.not_usable_sparse_rate:.3f}",
                value=sparse_rate,
            )
        )
    elif sparse_rate >= policy.caution_sparse_rate:
        caution = True
        triggers.append(
            _trigger(
                "sparse-rate-caution",
                "caution",
                "sparse_rate",
                f"稀疏参考层占比 {sparse_rate:.3f} 达到谨慎边界 "
                f"{policy.caution_sparse_rate:.3f}",
                value=sparse_rate,
            )
        )

    if int(metrics["uncovered_backbone_count"]) > 0:
        labels = ", ".join(
            item["label"] for item in metrics["uncovered_backbones"]
        )
        caution = True
        triggers.append(
            _trigger(
                "uncovered-backbones",
                "caution",
                "uncovered_backbone",
                f"存在未被覆盖的骨架类型：{labels}",
                value=metrics["uncovered_backbone_count"],
            )
        )
    if int(metrics["uncovered_psa_interval_count"]) > 0:
        labels = ", ".join(
            f"{item['label']} {item['min']}-{item['max']}"
            for item in metrics["uncovered_psa_intervals"]
        )
        caution = True
        triggers.append(
            _trigger(
                "uncovered-psa-intervals",
                "caution",
                "uncovered_property_interval",
                f"存在未充分覆盖的 PSA 区间：{labels}",
                value=metrics["uncovered_psa_interval_count"],
            )
        )
    if int(metrics["uncovered_mw_interval_count"]) > 0:
        labels = ", ".join(
            f"{item['label']} {item['min']}-{item['max']}"
            for item in metrics["uncovered_mw_intervals"]
        )
        caution = True
        triggers.append(
            _trigger(
                "uncovered-mw-intervals",
                "caution",
                "uncovered_property_interval",
                f"存在未充分覆盖的 MW 区间：{labels}",
                value=metrics["uncovered_mw_interval_count"],
            )
        )

    unlayerable_rate = float(metrics["unlayerable_rate"])
    if (
        unlayerable_rate > 0
        and unlayerable_rate >= policy.not_usable_unlayerable_rate
    ):
        not_usable = True
        triggers.append(
            _trigger(
                "unlayerable-rate-not-usable",
                "not_usable",
                "unlayerable",
                f"不可分层比例 {unlayerable_rate:.3f} 达到不可用边界 "
                f"{policy.not_usable_unlayerable_rate:.3f}",
                value=unlayerable_rate,
            )
        )
    elif unlayerable_rate > 0:
        caution = True
        triggers.append(
            _trigger(
                "unlayerable-records",
                "caution",
                "unlayerable",
                f"存在 {metrics['unlayerable_samples']} 条不可分层记录，"
                "统计分母仅使用可分层样本",
                value=metrics["unlayerable_samples"],
            )
        )

    critical_gaps = [
        gap
        for gap in gaps
        if gap.get("gap_source") == "sparse_layer" and gap.get("is_critical")
    ]
    resolved_critical = [
        gap
        for gap in critical_gaps
        if gap.get("attribution") in {"condition_not_driven", "sampling_bias"}
    ]
    pending_critical = [
        gap for gap in critical_gaps if gap.get("attribution") == "pending"
    ]
    if critical_gaps and policy.not_usable_critical_gap and resolved_critical:
        not_usable = True
        for gap in resolved_critical:
            triggers.append(
                _trigger(
                    f"critical-gap:{gap['gap_id']}",
                    "not_usable",
                    "critical_gap_attribution",
                    (
                        f"关键缺口 {gap['backbone_label']} / {gap['psa_label']} / "
                        f"{gap['mw_label']} 归因为 {gap['attribution']}，"
                        f"亏空 {gap['sample_deficit']:.3f}"
                    ),
                    gap_id=gap["gap_id"],
                    attribution=gap["attribution"],
                    deficit=gap["sample_deficit"],
                )
            )
    if critical_gaps and not resolved_critical:
        caution = True
        for gap in pending_critical:
            triggers.append(
                _trigger(
                    f"critical-gap-pending:{gap['gap_id']}",
                    "caution",
                    "critical_gap_pending",
                    (
                        f"关键缺口 {gap['backbone_label']} "
                        f"/ {gap['psa_label']} / {gap['mw_label']} 证据不足"
                    ),
                    gap_id=gap["gap_id"],
                    attribution=gap["attribution"],
                    missing_evidence=gap.get("missing_evidence", []),
                )
            )

    if metrics["sparse_layer_count"] > 0 and not (
        aggregate < policy.caution_aggregate_coverage
        or sparse_rate >= policy.caution_sparse_rate
    ):
        caution = True
        triggers.append(
            _trigger(
                "sparse-layers-present",
                "caution",
                "sparse_layer",
                f"仍有 {metrics['sparse_layer_count']} 个稀疏参考层",
                value=metrics["sparse_layer_count"],
            )
        )

    if not_usable:
        verdict = "not_usable"
        prefix = "不可直接用于后续虚拟筛选"
    elif caution:
        verdict = "usable_with_caution"
        prefix = "可在补充验证后谨慎用于后续虚拟筛选"
    else:
        verdict = "usable"
        prefix = "可用于后续虚拟筛选"

    uncovered_bone_text = (
        "、".join(item["label"] for item in metrics["uncovered_backbones"])
        or "无"
    )
    uncovered_psa_text = (
        "、".join(item["label"] for item in metrics["uncovered_psa_intervals"])
        or "无"
    )
    conclusion = (
        f"{prefix}：稀疏参考层 {metrics['sparse_layer_count']} 个，"
        f"未被覆盖骨架 {metrics['uncovered_backbone_count']} 个"
        f"（{uncovered_bone_text}），未充分覆盖 PSA 区间 "
        f"{metrics['uncovered_psa_interval_count']} 个（{uncovered_psa_text}），"
        f"关键稀疏层 {metrics['critical_sparse_layer_count']} 个；"
        f"全部缺口归因计数为 condition_not_driven="
        f"{attribution_counts.get('condition_not_driven', 0)}, sampling_bias="
        f"{attribution_counts.get('sampling_bias', 0)}, pending="
        f"{attribution_counts.get('pending', 0)}；关键缺口归因计数为 "
        f"condition_not_driven={critical_attribution_counts.get('condition_not_driven', 0)}, "
        f"sampling_bias={critical_attribution_counts.get('sampling_bias', 0)}, "
        f"pending={critical_attribution_counts.get('pending', 0)}。"
        f"总体参考期望覆盖率 {aggregate:.3f}，不可分层 {metrics['unlayerable_samples']} 条。"
    )
    return verdict, conclusion, triggers


def analyze_batch(result: EvaluationResult) -> BatchAnalysis:
    definitions = result.definitions
    corpus: CorpusEvidence = build_corpus_evidence(result.samples, definitions)
    gaps = [_cell_gap(layer) for layer in result.sparse_layers]
    gaps.extend(_unlayerable_gap(record) for record in result.unlayerable_records)

    for gap in gaps:
        evidence = attribute_gap(definitions, gap, result.samples, corpus)
        gap.update(
            {
                "attribution": evidence["attribution"],
                "attribution_rationale": evidence["rationale"],
                "missing_evidence": evidence["missing_evidence"],
                "missing_text_elements": evidence["missing_text_elements"],
                "text_evidence_json": evidence["text_evidence"],
                "model_evidence_json": evidence["model_evidence"],
            }
        )
    gaps.sort(
        key=lambda item: (
            0 if item.get("gap_source") == "sparse_layer" else 1,
            0 if item.get("is_critical") else 1,
            -float(item.get("sample_deficit") or 0.0),
            item["gap_id"],
        )
    )

    recommendations: list[dict[str, Any]] = []
    for gap in gaps:
        if gap["gap_source"] == "unlayerable_record":
            recommendations.append(_unlayerable_recommendation(definitions, gap))
        else:
            recommendations.append(
                _mapped_recommendation(definitions, gap, result.layerable_samples)
            )

    attribution_counts = {"condition_not_driven": 0, "sampling_bias": 0, "pending": 0}
    critical_attribution_counts = {
        "condition_not_driven": 0,
        "sampling_bias": 0,
        "pending": 0,
    }
    for gap in gaps:
        attribution = gap["attribution"]
        attribution_counts[attribution] = attribution_counts.get(attribution, 0) + 1
        if gap.get("gap_source") == "sparse_layer" and gap.get("is_critical"):
            critical_attribution_counts[attribution] = (
                critical_attribution_counts.get(attribution, 0) + 1
            )

    verdict, conclusion, triggers = _build_verdict(
        result,
        gaps,
        attribution_counts,
        critical_attribution_counts,
    )
    result.metrics.update(
        {
            "gap_count": len(gaps),
            "attribution_counts": attribution_counts,
            "critical_gap_attribution_counts": critical_attribution_counts,
            "model_corpus_evidence": corpus.to_dict(),
        }
    )
    return BatchAnalysis(
        gaps=gaps,
        recommendations=recommendations,
        verdict=verdict,
        conclusion=conclusion,
        conclusion_triggers=triggers,
        attribution_counts=attribution_counts,
        critical_gap_attribution_counts=critical_attribution_counts,
    )
