"""Trace failed requests back to calibration sets, samples and layer scales."""

from __future__ import annotations

from typing import Any


def _selected_layer_record(
    result: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    layer_records = {
        record["layer"]: record for record in result.get("layers", [])
    }

    def view(layer_name: str) -> dict[str, Any]:
        if layer_name == "input":
            input_record = next(
                item
                for item in result["activation_scalings"]
                if item["layer"] == "input"
            )
            return {
                "layer": "input",
                "tensor": "A0",
                "scale": input_record["scale"],
                "zero_point": input_record["zero_point"],
                "qmin": input_record["qmin"],
                "qmax": input_record["qmax"],
                "clip_lower": input_record["clip_lower"],
                "clip_upper": input_record["clip_upper"],
                "calibration_statistics": input_record[
                    "calibration_statistics"
                ],
                "saturation": input_record["saturation"],
                "layer_record": None,
            }
        record = layer_records[layer_name]
        activation = record["activation_quantization"]
        return {
            "layer": layer_name,
            "tensor": activation["tensor"],
            "scale": activation["scale"],
            "zero_point": activation["zero_point"],
            "qmin": activation["qmin"],
            "qmax": activation["qmax"],
            "clip_lower": activation["clip_lower"],
            "clip_upper": activation["clip_upper"],
            "calibration_statistics": activation["calibration_statistics"],
            "saturation": activation["saturation"],
            "layer_record": record,
        }

    saturated_views = [
        view(layer_name) for layer_name in result.get("saturated_layers", [])
    ]
    if saturated_views:
        selected = max(
            saturated_views,
            key=lambda item: (
                item["saturation"]["truncated_total_physical"],
                item["saturation"]["count"],
                item["layer"],
            ),
        )
        return selected["layer"], selected
    selected = result["max_deviation_layer"]
    return selected, view(selected)


def build_attributions(
    request_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    attributions = []
    failed = [
        result
        for result in request_results
        if result["status"] == "ok" and not result["tolerance_met"]
    ]
    failed.sort(key=lambda item: item["request_id"])
    for index, result in enumerate(failed, start=1):
        layer_name, selected = _selected_layer_record(result)
        stats = selected["calibration_statistics"]
        sample_ids = sorted(
            set(stats.get("min_sample_ids", []))
            | set(stats.get("max_sample_ids", []))
        )
        saturation = selected["saturation"]
        root_cause = (
            "activation_saturation"
            if saturation["count"] > 0
            else "accumulated_quantization_error"
        )
        dependency_chain = [
            {
                "kind": "request",
                "id": result["request_id"],
                "section_id": result["section_id"],
                "medium_batch": result["medium_batch"],
            },
            {
                "kind": "calibration_set",
                "id": result["calibration_set_id"],
                "calibration_batch": result["calibration_batch"],
                "section_id": result["section_id"],
            },
            {
                "kind": "calibration_sample",
                "ids": sample_ids,
                "role": "activation_min_max_bounds",
            },
            {
                "kind": "scaling_parameter",
                "layer": layer_name,
                "tensor": selected["tensor"],
                "scale": selected["scale"],
                "zero_point": selected["zero_point"],
                "derivation": (
                    "scale=(max(max,0)-min(min,0))/253; "
                    "zero_point=ceil(-min(min,0)/scale)"
                ),
            },
            {
                "kind": "quantized_layer",
                "id": layer_name,
                "saturation_count": saturation["count"],
                "truncation_total_physical": saturation[
                    "truncated_total_physical"
                ],
            },
            {
                "kind": "output_tolerance",
                "level": result["tolerance_level"],
                "max_abs_error": result["tolerance"]["max_abs_error"],
                "unit": result["tolerance"]["unit"],
            },
        ]
        attributions.append(
            {
                "attribution_id": f"ATTR-{index:04d}",
                "request_id": result["request_id"],
                "section_id": result["section_id"],
                "medium_batch": result["medium_batch"],
                "tolerance_level": result["tolerance_level"],
                "calibration_set_id": result["calibration_set_id"],
                "calibration_batch": result["calibration_batch"],
                "root_cause": root_cause,
                "selected_layer": layer_name,
                "selected_tensor": selected["tensor"],
                "scale_source": {
                    "section_id": result["section_id"],
                    "calibration_set_id": result["calibration_set_id"],
                    "calibration_batch": result["calibration_batch"],
                    "sample_ids_at_bounds": sample_ids,
                    "statistic": "zero_anchored_min_max",
                    "raw_min": stats["min"],
                    "raw_max": stats["max"],
                    "zero_anchored_min": stats["zero_anchored_min"],
                    "zero_anchored_max": stats["zero_anchored_max"],
                    "scale": selected["scale"],
                    "zero_point": selected["zero_point"],
                    "clip_lower": selected["clip_lower"],
                    "clip_upper": selected["clip_upper"],
                },
                "saturation": {
                    "count": saturation["count"],
                    "positions": saturation["positions"],
                    "truncated_total_physical": saturation[
                        "truncated_total_physical"
                    ],
                    "truncated_max_physical": saturation[
                        "truncated_max_physical"
                    ],
                },
                "output_deviation": result["output_deviation"],
                "max_abs_error_allowed": result["tolerance"]["max_abs_error"],
                "exceeded_by": result["exceeded_by"],
                "max_activation_deviation": result["max_deviation"],
                "max_activation_deviation_layer": result["max_deviation_layer"],
                "dependency_chain": dependency_chain,
            }
        )
    return attributions

