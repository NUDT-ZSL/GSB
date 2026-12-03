"""分歧批次归因与人工复核清单。"""

import numpy as np

from . import config as cfg
from .grading import masked_distance


def _block_stage_templates(standardized, block_slice, reference_rows,
                           reference_stages):
    """在原始标准化空间按块构建阶段模板（不受融合权重缩放影响）。"""
    templates = np.full(
        (len(cfg.STAGES), standardized.shape[1]), np.nan, dtype=np.float64
    )
    for stage_index in range(len(cfg.STAGES)):
        members = [
            row
            for row, stage in zip(reference_rows, reference_stages)
            if stage == stage_index
        ]
        block = standardized[members][:, block_slice]
        with np.errstate(invalid="ignore"):
            templates[stage_index, block_slice] = np.nanmean(
                block, axis=0
            )
    return templates


def attribute_disagreements_with_reference(fusion_result, grading_results,
                                           templates, consistency,
                                           ledger, channel_records,
                                           reference_rows,
                                           reference_stages):
    """带阶段模板参考信息的归因，按两路独立阶段判断定位矛盾来源。"""
    return _attribute(
        fusion_result["fused"], grading_results, templates, consistency,
        ledger, channel_records,
        reference_bundle=(
            fusion_result, reference_rows, reference_stages
        ),
    )


def _attribute(fused, grading_results, templates, consistency,
               ledger, channel_records, reference_bundle):
    review_entries = []
    for index, result in enumerate(grading_results):
        if not consistency["disagreement"][index]:
            continue

        predicted_stage = result["predicted_stage_index"]
        if reference_bundle is not None and ledger[index]["texture_present"] \
                and ledger[index]["thermal_present"]:
            fusion_result, reference_rows, reference_stages = reference_bundle
            standardized = fusion_result["standardized"]
            texture_templates = _block_stage_templates(
                standardized, cfg.TEXTURE_SLICE,
                reference_rows, reference_stages,
            )
            thermal_templates = _block_stage_templates(
                standardized, cfg.THERMAL_SLICE,
                reference_rows, reference_stages,
            )
            texture_distance_row = [
                masked_distance(
                    standardized[index, cfg.TEXTURE_SLICE],
                    texture_templates[stage, cfg.TEXTURE_SLICE],
                )
                for stage in range(len(cfg.STAGES))
            ]
            thermal_distance_row = [
                masked_distance(
                    standardized[index, cfg.THERMAL_SLICE],
                    thermal_templates[stage, cfg.THERMAL_SLICE],
                )
                for stage in range(len(cfg.STAGES))
            ]
            texture_preferred = int(np.argmin(texture_distance_row))
            thermal_preferred = int(np.argmin(thermal_distance_row))
            texture_value = float(texture_distance_row[predicted_stage])
            thermal_value = float(thermal_distance_row[predicted_stage])
            texture_deviation = abs(texture_preferred - predicted_stage)
            thermal_deviation = abs(thermal_preferred - predicted_stage)
            # 矛盾来源判定：主导了融合阶段结论（自身偏差小）却与另一路
            # 视图阶段判断撕裂的那一路。温度先升而纹理未起时，温度视图
            # 把融合结论拉向过度醒发（偏差 0），纹理的早期判断被压制
            # （偏差大），因此矛盾归因指向温度通道。
            difference = thermal_deviation - texture_deviation
            if thermal_deviation < texture_deviation:
                conflict_view = "thermal"
            elif texture_deviation < thermal_deviation:
                conflict_view = "texture"
            else:
                conflict_view = (
                    "thermal" if thermal_value < texture_value else "texture"
                )
        else:
            # 缺一路视图时退回到块距离贡献比较
            template = templates[predicted_stage]
            texture_distance = masked_distance(
                fused[index, cfg.TEXTURE_SLICE],
                template[cfg.TEXTURE_SLICE],
            )
            thermal_distance = masked_distance(
                fused[index, cfg.THERMAL_SLICE],
                template[cfg.THERMAL_SLICE],
            )
            texture_value = (
                None if np.isnan(texture_distance)
                else float(texture_distance)
            )
            thermal_value = (
                None if np.isnan(thermal_distance)
                else float(thermal_distance)
            )
            texture_preferred = thermal_preferred = None
            texture_deviation = thermal_deviation = None
            if thermal_value is not None and texture_value is not None:
                difference = thermal_value - texture_value
                conflict_view = (
                    "thermal" if difference > 0 else "texture"
                )
            elif thermal_value is not None:
                difference = thermal_value
                conflict_view = "thermal"
            else:
                difference = -texture_value
                conflict_view = "texture"

        texture_summary = channel_records[index]["texture"]["summary"]
        thermal_summary = channel_records[index]["thermal"]["summary"]
        entry_ledger = ledger[index]
        review_entries.append({
            "batch_id": result["batch_id"],
            "consistency_score": float(consistency["scores"][index]),
            "predicted_stage": result["predicted_stage"],
            "surface_state": result["surface_state"],
            "confidence": result["confidence"],
            "conflict_view": conflict_view,
            "texture_template_distance": texture_value,
            "thermal_template_distance": thermal_value,
            "distance_difference_thermal_minus_texture": float(difference),
            "texture_preferred_stage": (
                cfg.STAGES[texture_preferred]
                if texture_preferred is not None else None
            ),
            "thermal_preferred_stage": (
                cfg.STAGES[thermal_preferred]
                if thermal_preferred is not None else None
            ),
            "texture_stage_deviation": texture_deviation,
            "thermal_stage_deviation": thermal_deviation,
            "assignment_records": consistency["assignment_table"][index].tolist(),
            "evidence_summary": {
                "texture_present": entry_ledger["texture_present"],
                "thermal_present": entry_ledger["thermal_present"],
                "alignable": entry_ledger["alignable"],
                "texture_weight": entry_ledger["texture_weight"],
                "thermal_weight": entry_ledger["thermal_weight"],
                "texture_reliability": entry_ledger["texture_reliability"],
                "thermal_reliability": entry_ledger["thermal_reliability"],
                "lbp_entropy": (
                    texture_summary["lbp_entropy"]
                    if texture_summary is not None else None
                ),
                "warming_slope": (
                    thermal_summary["warming_slope"]
                    if thermal_summary is not None else None
                ),
                "thermal_gradient": (
                    thermal_summary["thermal_gradient"]
                    if thermal_summary is not None else None
                ),
                "template_distances": result["evidence"]["template_distances"],
                "local_density_outlier":
                    result["evidence"]["local_density_outlier"],
            },
        })

    review_entries.sort(key=lambda entry: entry["consistency_score"])
    return review_entries
