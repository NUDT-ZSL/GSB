"""Per-section and per-tolerance accuracy summaries from request results."""

from __future__ import annotations

from typing import Any


def _aggregate_group(
    key: dict[str, Any],
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    evaluated = [item for item in results if item["status"] == "ok"]
    skipped = [item for item in results if item["status"] != "ok"]
    passed = [item for item in evaluated if item["tolerance_met"]]
    failed = [item for item in evaluated if not item["tolerance_met"]]
    saturated = [item for item in evaluated if item["saturated"]]
    if evaluated:
        max_deviation_result = max(
            evaluated, key=lambda item: (item["output_deviation"], item["request_id"])
        )
        max_output_deviation = max_deviation_result["output_deviation"]
        max_deviation_request_id = max_deviation_result["request_id"]
        mean_output_deviation = sum(
            item["output_deviation"] for item in evaluated
        ) / len(evaluated)
        max_activation_result = max(
            evaluated, key=lambda item: (item["max_deviation"], item["request_id"])
        )
        max_activation_deviation = max_activation_result["max_deviation"]
        max_activation_layer = max_activation_result["max_deviation_layer"]
        pass_rate = len(passed) / len(evaluated)
        saturation_rate = len(saturated) / len(evaluated)
    else:
        max_output_deviation = None
        max_deviation_request_id = None
        mean_output_deviation = None
        max_activation_deviation = None
        max_activation_layer = None
        pass_rate = None
        saturation_rate = None
    layer_counts: dict[str, int] = {}
    for item in saturated:
        for layer in item["saturated_layers"]:
            layer_counts[layer] = layer_counts.get(layer, 0) + 1
    diagnostic_codes = sorted(
        {
            code
            for item in skipped
            for code in item.get("diagnostic_codes", [])
        }
    )
    if not evaluated:
        recommendation = "add_or_repair_calibration_set"
    elif failed or saturated:
        recommendation = "supplement_calibration_or_adjust_quantization_caliber"
    else:
        recommendation = "keep_calibration_and_quantization_caliber"
    return {
        **key,
        "request_count": len(results),
        "evaluated_count": len(evaluated),
        "skipped_count": len(skipped),
        "passed_count": len(passed),
        "failed_count": len(failed),
        "pass_rate": pass_rate,
        "mean_output_deviation": mean_output_deviation,
        "max_output_deviation": max_output_deviation,
        "max_output_deviation_request_id": max_deviation_request_id,
        "max_activation_deviation": max_activation_deviation,
        "max_activation_deviation_layer": max_activation_layer,
        "saturated_request_count": len(saturated),
        "saturation_rate": saturation_rate,
        "saturated_layer_counts": dict(sorted(layer_counts.items())),
        "total_saturation_count": sum(
            item["saturation_count_total"] for item in evaluated
        ),
        "total_truncation_physical": sum(
            item["truncation_total_physical"] for item in evaluated
        ),
        "skipped_diagnostic_codes": diagnostic_codes,
        "recommended_action": recommendation,
    }


def build_accuracy_summary(
    request_results: list[dict[str, Any]],
    tolerance_levels: dict[str, Any],
) -> dict[str, Any]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for result in request_results:
        grouped.setdefault(
            (result["section_id"], result["tolerance_level"]), []
        ).append(result)
    groups = []
    for (section_id, tolerance_level), results in sorted(grouped.items()):
        tolerance = tolerance_levels.get(tolerance_level, {})
        groups.append(
            _aggregate_group(
                {
                    "section_id": section_id,
                    "tolerance_level": tolerance_level,
                    "tolerance_max_abs_error": tolerance.get("max_abs_error"),
                    "unit": tolerance.get("unit"),
                },
                results,
            )
        )
    overall = _aggregate_group(
        {
            "section_id": "__all__",
            "tolerance_level": "__all__",
            "tolerance_max_abs_error": None,
            "unit": "MPa",
        },
        request_results,
    )
    return {
        "summary_version": "accuracy-summary/v1",
        "group_dimensions": ["section_id", "tolerance_level"],
        "recalculation_recipe": {
            "evaluated_count": "count(status == 'ok')",
            "passed_count": "count(status == 'ok' and tolerance_met == true)",
            "failed_count": "count(status == 'ok' and tolerance_met == false)",
            "pass_rate": "passed_count / evaluated_count",
            "max_output_deviation": "max(output_deviation) over evaluated requests",
            "saturation_rate": "count(saturated == true) / evaluated_count",
            "saturated_layer_counts": "count requests by each name in saturated_layers",
        },
        "groups": groups,
        "overall": overall,
        "recalculable": True,
    }

