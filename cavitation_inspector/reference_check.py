"""Compare segmented morphology against the independent truth-mask reference."""

import math

from .reference_features import reference_mask_features, reference_type


def compare_reference(
    image,
    segmented_instances,
    truth_instances,
    truth_masks,
    classification_config,
    tolerance,
):
    """Build per-instance reference comparisons and suspicious entries."""

    comparisons = []
    suspicious = []
    cavitation_truth = [
        truth for truth in truth_instances if truth["kind"] == "cavitation"
    ]
    for instance in segmented_instances:
        match = instance.get("truth_match")
        if not match:
            comparisons.append(
                {
                    "instance_id": instance["instance_id"],
                    "status": "unmatched_truth",
                    "suspicious": True,
                    "explanation": "分割实例未与真值空蚀实例建立有效匹配，无法复算。",
                }
            )
            suspicious.append(
                {
                    "instance_id": instance["instance_id"],
                    "reason": "unmatched_truth",
                    "explanation": "无真值掩码可复算，类型标签不能由本基准确认。",
                }
            )
            continue
        truth_id = match["truth_id"]
        truth = next((item for item in cavitation_truth if item["truth_id"] == truth_id), None)
        if truth is None:
            comparisons.append(
                {
                    "instance_id": instance["instance_id"],
                    "truth_id": truth_id,
                    "status": "matched_non_cavitation_truth",
                    "suspicious": True,
                    "explanation": "分割实例主要落在油污或涂层真值上。",
                }
            )
            suspicious.append(
                {
                    "instance_id": instance["instance_id"],
                    "truth_id": truth_id,
                    "reason": "matched_non_cavitation_truth",
                    "explanation": "分割候选与油污/剥落真值重叠，优先按误检复核。",
                }
            )
            continue

        truth_mask = truth_masks[truth_id]
        low_iou_match = float(match["iou"]) < float(tolerance["min_match_iou"])
        reference_values = reference_mask_features(image, truth_mask)
        reference_decision = reference_type(reference_values, classification_config)
        segmentation_features = instance["features"]
        area_deviation = abs(
            float(segmentation_features["area_px"]) - float(reference_values["area_px"])
        )
        area_relative = area_deviation / max(float(reference_values["area_px"]), 1.0)
        fd_deviation = abs(
            float(segmentation_features["edge_fractal_dimension"])
            - float(reference_values["edge_fractal_dimension"])
        )
        shadow_deviation = abs(
            float(segmentation_features["shadow_direction_gradient"])
            - float(reference_values["shadow_direction_gradient"])
        )
        exceeded = []
        if (
            area_relative > float(tolerance["area_relative"])
            and area_deviation > float(tolerance["area_absolute_px"])
        ):
            exceeded.append("area_px")
        if fd_deviation > float(tolerance["edge_fd_absolute"]):
            exceeded.append("edge_fractal_dimension")
        if shadow_deviation > float(tolerance["shadow_gradient_absolute"]):
            exceeded.append("shadow_direction_gradient")

        type_matches = instance["type"] == reference_decision["type"]
        possible_segmentation_error = bool(
            (exceeded or low_iou_match) and not type_matches
        )
        entry = {
            "instance_id": instance["instance_id"],
            "truth_id": truth_id,
            "segmentation_type": instance["type"],
            "reference_type": reference_decision["type"],
            "type_labels_agree": bool(type_matches),
            "segmentation_features": {
                key: segmentation_features[key]
                for key in (
                    "area_px",
                    "edge_fractal_dimension",
                    "shadow_direction_gradient",
                    "shadow_gradient_energy",
                )
            },
            "reference_features": {
                key: reference_values[key]
                for key in (
                    "area_px",
                    "edge_fractal_dimension",
                    "shadow_direction_gradient",
                    "shadow_gradient_energy",
                )
            },
            "deviations": {
                "area_px": round(float(area_deviation), 6),
                "area_relative": round(float(area_relative), 6),
                "edge_fractal_dimension": round(float(fd_deviation), 6),
                "shadow_direction_gradient": round(float(shadow_deviation), 6),
            },
            "tolerance": tolerance,
            "exceeded_fields": exceeded,
            "within_tolerance": not exceeded,
            "possible_segmentation_induced_type_error": possible_segmentation_error,
            "segmentation_iou": match["iou"],
            "truth_match_iou_below_tolerance": bool(low_iou_match),
            "status": "compared",
            "suspicious": bool(exceeded or not type_matches or low_iou_match),
        }
        comparisons.append(entry)
        if entry["suspicious"]:
            if low_iou_match and not type_matches:
                explanation = (
                    "真值匹配 IoU 低于声明阈值且类型标签不一致，类型可能由分割误差造成。"
                )
            elif low_iou_match:
                explanation = (
                    "真值匹配 IoU 低于声明阈值，特征偏差需结合低质量掩码复核。"
                )
            elif not type_matches and exceeded:
                explanation = (
                    "类型标签不一致且形态特征超出声明容差，类型可能由分割误差造成。"
                )
            elif not type_matches:
                explanation = (
                    "类型标签不一致，但形态偏差未超容差，更可能是判定边界附近的二义性。"
                )
            else:
                explanation = (
                    "类型结论一致，但分割掩码形态偏差超过容差；本次类型标签仍可复核采用。"
                )
            suspicious.append(
                {
                    "instance_id": instance["instance_id"],
                    "truth_id": truth_id,
                    "reason": "reference_feature_deviation_or_type_mismatch",
                    "exceeded_fields": exceeded,
                    "type_labels_agree": bool(type_matches),
                    "truth_match_iou_below_tolerance": bool(low_iou_match),
                    "possible_segmentation_induced_type_error": possible_segmentation_error,
                    "explanation": explanation,
                }
            )
    return {
        "reference_implementation": "truth_mask_first_principles.v1",
        "does_not_use_segmentation_process": True,
        "comparison_count": len(comparisons),
        "suspicious_count": len(suspicious),
        "comparisons": comparisons,
        "suspicious_list": suspicious,
    }
