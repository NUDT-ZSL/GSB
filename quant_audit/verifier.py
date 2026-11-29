"""Independent recomputation checks for the audit artifacts."""

from __future__ import annotations

import math
from typing import Any

from .io_utils import first_difference


EPS = 1e-12


def _close(left: float | None, right: float | None) -> bool:
    if left is None or right is None:
        return left is right
    return math.isclose(float(left), float(right), rel_tol=1e-12, abs_tol=1e-12)


def _round_half_away(value: float) -> int:
    if value >= 0:
        return int(math.floor(value + 0.5))
    return int(math.ceil(value - 0.5))


def _derive_params(values: list[float]) -> dict[str, Any]:
    raw_min = min(values)
    raw_max = max(values)
    zero_min = min(raw_min, 0.0)
    zero_max = max(raw_max, 0.0)
    span = zero_max - zero_min
    if span <= EPS:
        raise ValueError("zero activation span")
    scale = span / 253.0
    zero_point = max(0, min(255, int(math.ceil(-zero_min / scale))))
    return {
        "scale": scale,
        "zero_point": zero_point,
        "qmin": 0,
        "qmax": 255,
        "clip_lower": (0 - zero_point) * scale,
        "clip_upper": (255 - zero_point) * scale,
    }


def _float_reference(
    model: dict[str, Any],
    features: list[float],
) -> tuple[float, list[list[float]]]:
    current = list(features)
    layers = []
    for layer in model["layers"]:
        output = []
        for output_index, row in enumerate(layer["reference_weight"]):
            value = layer["bias"][output_index]
            for weight, feature in zip(row, current):
                value += weight * feature
            if layer["activation"]["function"] == "relu":
                value = max(0.0, value)
            output.append(value)
        layers.append(output)
        current = output
    return current[0], layers


def _calibration_activation_values(
    model: dict[str, Any],
    samples: list[dict[str, Any]],
) -> tuple[list[float], list[list[float]]]:
    feature_names = [feature["name"] for feature in model["input_features"]]
    input_values = []
    layers = [[] for _ in model["layers"]]
    for sample in samples:
        features = [float(sample["features"][name]) for name in feature_names]
        input_values.extend(features)
        _, layer_outputs = _float_reference(model, features)
        for index, values in enumerate(layer_outputs):
            layers[index].extend(values)
    return input_values, layers


def _quantize(
    values: list[float],
    params: dict[str, Any],
) -> tuple[list[int], list[float], dict[str, Any]]:
    scale = float(params["scale"])
    if scale <= 0 or not math.isfinite(scale):
        raise ValueError("non-positive scale")
    zero_point = int(params["zero_point"])
    qmin = int(params["qmin"])
    qmax = int(params["qmax"])
    quantized = []
    dequantized = []
    positions = []
    truncated_total = 0.0
    max_truncated = 0.0
    for index, value in enumerate(values):
        raw = _round_half_away(value / scale) + zero_point
        clipped = min(qmax, max(qmin, raw))
        if clipped != raw:
            amount = abs(raw - clipped) * scale
            truncated_total += amount
            max_truncated = max(max_truncated, amount)
            positions.append(
                {
                    "tensor_index": index,
                    "side": "upper" if raw > qmax else "lower",
                    "unclamped_q": raw,
                    "clamped_q": clipped,
                    "truncated_physical": amount,
                }
            )
        quantized.append(clipped)
        dequantized.append((clipped - zero_point) * scale)
    return quantized, dequantized, {
        "count": len(positions),
        "positions": positions,
        "truncated_total_physical": truncated_total,
        "truncated_max_physical": max_truncated,
    }


def _quantized_reference(
    model: dict[str, Any],
    plan: dict[str, Any],
    features: list[float],
) -> dict[str, Any]:
    input_params = plan["input"]
    current_q, input_deq, input_saturation = _quantize(features, input_params)
    current_scale = float(input_params["scale"])
    current_zero_point = int(input_params["zero_point"])
    layer_outputs = []
    saturation_layers = ["input"] if input_saturation["count"] else []
    for index, layer in enumerate(model["layers"]):
        output_params = plan["layers"][index]
        weight_scale = float(layer["weight_quant"]["scale"])
        accumulator_scale = current_scale * weight_scale
        bias_q = [
            _round_half_away(bias / accumulator_scale) for bias in layer["bias"]
        ]
        accumulator = []
        physical = []
        for output_index, row in enumerate(layer["weight_q"]):
            value = bias_q[output_index]
            for weight, activation in zip(row, current_q):
                value += int(weight) * (int(activation) - int(current_zero_point))
            accumulator.append(value)
            physical_value = value * accumulator_scale
            if layer["activation"]["function"] == "relu":
                physical_value = max(0.0, physical_value)
            physical.append(physical_value)
        output_q, output_deq, saturation = _quantize(physical, output_params)
        if saturation["count"]:
            saturation_layers.append(layer["name"])
        layer_outputs.append(
            {
                "quantized_outputs": output_q,
                "dequantized_outputs": output_deq,
                "accumulator": accumulator,
                "saturation": saturation,
            }
        )
        current_q = output_q
        current_scale = float(output_params["scale"])
        current_zero_point = int(output_params["zero_point"])
    return {
        "input_dequantized": input_deq,
        "input_saturation": input_saturation,
        "layers": layer_outputs,
        "quantized_output": layer_outputs[-1]["dequantized_outputs"][0],
        "saturated_layers": sorted(set(saturation_layers)),
    }


def _summary_recompute(
    results: list[dict[str, Any]],
    summary: dict[str, Any],
) -> list[dict[str, Any]]:
    failures = []
    groups = {}
    for result in results:
        groups.setdefault(
            (result["section_id"], result["tolerance_level"]), []
        ).append(result)
    summary_groups = {
        (item["section_id"], item["tolerance_level"]): item
        for item in summary["groups"]
    }
    expected_keys = set(groups) | set(summary_groups)
    for key in sorted(expected_keys):
        actual_results = groups.get(key, [])
        row = summary_groups.get(key)
        if row is None:
            failures.append(
                {
                    "check": "summary_group",
                    "message": f"summary lacks group {key}",
                }
            )
            continue
        evaluated = [item for item in actual_results if item["status"] == "ok"]
        passed = [item for item in evaluated if item["tolerance_met"]]
        failed = [item for item in evaluated if not item["tolerance_met"]]
        saturated = [item for item in evaluated if item["saturated"]]
        max_output_result = (
            max(
                evaluated,
                key=lambda item: (item["output_deviation"], item["request_id"]),
            )
            if evaluated
            else None
        )
        max_activation_result = (
            max(
                evaluated,
                key=lambda item: (item["max_deviation"], item["request_id"]),
            )
            if evaluated
            else None
        )
        layer_counts: dict[str, int] = {}
        for item in saturated:
            for layer in item["saturated_layers"]:
                layer_counts[layer] = layer_counts.get(layer, 0) + 1
        if not evaluated:
            recommendation = "add_or_repair_calibration_set"
        elif failed or saturated:
            recommendation = "supplement_calibration_or_adjust_quantization_caliber"
        else:
            recommendation = "keep_calibration_and_quantization_caliber"
        expected = {
            "request_count": len(actual_results),
            "evaluated_count": len(evaluated),
            "skipped_count": len(actual_results) - len(evaluated),
            "passed_count": len(passed),
            "failed_count": len(failed),
            "saturated_request_count": len(saturated),
            "pass_rate": len(passed) / len(evaluated) if evaluated else None,
            "saturation_rate": len(saturated) / len(evaluated) if evaluated else None,
            "max_output_deviation": (
                max_output_result["output_deviation"]
                if max_output_result
                else None
            ),
            "max_output_deviation_request_id": (
                max_output_result["request_id"] if max_output_result else None
            ),
            "mean_output_deviation": (
                sum(item["output_deviation"] for item in evaluated) / len(evaluated)
                if evaluated
                else None
            ),
            "max_activation_deviation": (
                max_activation_result["max_deviation"]
                if max_activation_result
                else None
            ),
            "max_activation_deviation_layer": (
                max_activation_result["max_deviation_layer"]
                if max_activation_result
                else None
            ),
            "saturated_layer_counts": dict(sorted(layer_counts.items())),
            "total_saturation_count": sum(
                item["saturation_count_total"] for item in evaluated
            ),
            "total_truncation_physical": sum(
                item["truncation_total_physical"] for item in evaluated
            ),
            "skipped_diagnostic_codes": sorted(
                {
                    code
                    for item in actual_results
                    if item["status"] != "ok"
                    for code in item.get("diagnostic_codes", [])
                }
            ),
            "recommended_action": recommendation,
        }
        for field, value in expected.items():
            actual = row.get(field)
            if isinstance(value, float) or isinstance(actual, float):
                if not _close(actual, value):
                    failures.append(
                        {
                            "check": "summary_recompute",
                            "message": f"{key}.{field}: summary={actual!r}, recomputed={value!r}",
                        }
                    )
            elif actual != value:
                failures.append(
                    {
                        "check": "summary_recompute",
                        "message": f"{key}.{field}: summary={actual!r}, recomputed={value!r}",
                    }
                )
    overall = summary["overall"]
    expected_counts = {
        "request_count": len(results),
        "evaluated_count": sum(1 for item in results if item["status"] == "ok"),
        "passed_count": sum(
            1
            for item in results
            if item["status"] == "ok" and item["tolerance_met"]
        ),
        "failed_count": sum(
            1
            for item in results
            if item["status"] == "ok" and not item["tolerance_met"]
        ),
    }
    for field, value in expected_counts.items():
        if overall.get(field) != value:
            failures.append(
                {
                    "check": "summary_overall",
                    "message": f"overall.{field}: summary={overall.get(field)!r}, recomputed={value!r}",
                }
            )
    return failures


def _canonical_leaf_paths(value: Any, prefix: str = "") -> list[str]:
    if isinstance(value, dict):
        paths = []
        for key, child in value.items():
            child_path = f"{prefix}.{key}" if prefix else str(key)
            paths.extend(_canonical_leaf_paths(child, child_path))
        return paths
    if isinstance(value, list):
        return [prefix]
    return [prefix]


def verify_audit(
    dataset: dict[str, Any],
    normalized_output: dict[str, Any],
    audit_result: dict[str, Any],
) -> dict[str, Any]:
    model = normalized_output["model"]
    request_results = audit_result["request_results"]
    results_by_id = {
        item["request_id"]: item for item in request_results
    }
    requests_by_id = {
        item["request_id"]: item for item in dataset["requests"]
    }
    plans = audit_result["plans_by_id"]
    invalid_plans = audit_result["invalid_plans_by_id"]
    calibration_sets = {
        item["calibration_set_id"]: item
        for item in dataset["calibration_sets"]
    }
    failures: list[dict[str, Any]] = []
    counts = {
        "calibration_scale_checks": 0,
        "request_scale_checks": 0,
        "float_reference_checks": 0,
        "quantized_path_checks": 0,
        "tolerance_checks": 0,
        "attribution_checks": 0,
        "summary_checks": 0,
        "incremental_checks": 0,
    }

    def fail(check: str, message: str, **context: Any) -> None:
        failures.append({"check": check, "message": message, **context})

    normalization_report = normalized_output["normalization_report"]
    if normalization_report["valid_source_versions"] != ["v1", "v2", "v3"]:
        fail(
            "normalization",
            "not all three schema versions normalized successfully",
            valid_versions=normalization_report["valid_source_versions"],
        )
    if not normalization_report["equivalent"]:
        fail(
            "normalization_equivalence",
            "normalized schema versions are not equivalent",
            mismatch_count=normalization_report["mismatch_count"],
        )
    if normalization_report["checked_field_count"] <= 0:
        fail("normalization_provenance", "field provenance is empty")
    missing_provenance = [
        path
        for path in _canonical_leaf_paths(model)
        if path not in normalized_output["field_provenance"]
    ]
    if missing_provenance:
        fail(
            "normalization_provenance",
            "canonical model fields lack provenance records",
            missing_fields=missing_provenance,
        )

    recomputed_plan_params: dict[str, dict[str, Any]] = {}
    for set_id, calibration_set in sorted(calibration_sets.items()):
        plan = plans.get(set_id)
        invalid = invalid_plans.get(set_id)
        samples = calibration_set.get("samples", [])
        if not samples:
            if invalid is None or invalid.get("code") != "MISSING_CALIBRATION_SAMPLES":
                fail(
                    "calibration_invalid_plan",
                    f"{set_id} has no samples but no MISSING_CALIBRATION_SAMPLES diagnostic",
                )
            continue
        try:
            input_values, layer_values = _calibration_activation_values(
                model, samples
            )
            recomputed = {
                "input": _derive_params(input_values),
                "layers": [_derive_params(values) for values in layer_values],
            }
        except ValueError:
            if invalid is None or invalid.get("code") != "ZERO_SCALE":
                fail(
                    "calibration_invalid_plan",
                    f"{set_id} has degenerate calibration statistics but no ZERO_SCALE diagnostic",
                )
            continue
        recomputed_plan_params[set_id] = recomputed
        if plan is None:
            fail(
                "calibration_plan_missing",
                f"{set_id} should have a valid calibration plan",
            )
            continue
        comparisons = [
            ("input", recomputed["input"], plan["input"]),
            *[
                (
                    f"layers.{index}",
                    recomputed["layers"][index],
                    plan["layers"][index],
                )
                for index in range(len(model["layers"]))
            ],
        ]
        for label, expected, actual in comparisons:
            counts["calibration_scale_checks"] += 1
            for field in ("scale", "zero_point", "qmin", "qmax", "clip_lower", "clip_upper"):
                if isinstance(expected[field], float):
                    if not _close(expected[field], actual.get(field)):
                        fail(
                            "calibration_scale_recompute",
                            f"{set_id}.{label}.{field}: plan={actual.get(field)!r}, "
                            f"recomputed={expected[field]!r}",
                        )
                elif expected[field] != actual.get(field):
                    fail(
                        "calibration_scale_recompute",
                        f"{set_id}.{label}.{field}: plan={actual.get(field)!r}, "
                        f"recomputed={expected[field]!r}",
                    )

    for result in request_results:
        request_id = result["request_id"]
        request = requests_by_id.get(request_id)
        if request is None:
            fail("request_coverage", f"{request_id} has a result but no request")
            continue
        if result["status"] != "ok":
            codes = result.get("diagnostic_codes", [])
            if not codes:
                fail(
                    "diagnostic_coverage",
                    f"skipped request {request_id} has no diagnostic code",
                )
            continue
        set_id = result.get("calibration_set_id")
        plan = plans.get(set_id)
        if plan is None:
            fail(
                "request_plan_missing",
                f"processed request {request_id} lacks calibration plan {set_id}",
            )
            continue
        features = [
            float(request["features"][feature["name"]])
            for feature in model["input_features"]
        ]
        expected_float, expected_float_layers = _float_reference(model, features)
        counts["float_reference_checks"] += 1
        if not _close(expected_float, result["float_output"]):
            fail(
                "float_reference_recompute",
                f"{request_id} float output={result['float_output']!r}, "
                f"recomputed={expected_float!r}",
            )
        for index, values in enumerate(expected_float_layers):
            recorded = result["layers"][index]["float_reference_outputs"]
            if len(values) != len(recorded):
                fail(
                    "float_reference_recompute",
                    f"{request_id} layer {index + 1} output length mismatch",
                )
                continue
            for element, (left, right) in enumerate(zip(values, recorded)):
                if not _close(left, right):
                    fail(
                        "float_reference_recompute",
                        f"{request_id} layer {index + 1} element {element}: "
                        f"recorded={right!r}, recomputed={left!r}",
                    )

        expected_scales = recomputed_plan_params.get(set_id)
        if expected_scales is not None:
            scale_records = {
                item["layer"]: item for item in result["activation_scalings"]
            }
            expected_scale_records = {
                "input": expected_scales["input"],
                **{
                    model["layers"][index]["name"]: expected_scales["layers"][index]
                    for index in range(len(model["layers"]))
                },
            }
            for layer_name, expected in expected_scale_records.items():
                counts["request_scale_checks"] += 1
                actual = scale_records.get(layer_name)
                if actual is None:
                    fail(
                        "request_scale_record",
                        f"{request_id} lacks scaling record for {layer_name}",
                    )
                elif not _close(expected["scale"], actual.get("scale")):
                    fail(
                        "request_scale_recompute",
                        f"{request_id}.{layer_name}.scale: "
                        f"recorded={actual.get('scale')!r}, "
                        f"recomputed={expected['scale']!r}",
                    )
                elif expected["zero_point"] != actual.get("zero_point"):
                    fail(
                        "request_scale_recompute",
                        f"{request_id}.{layer_name}.zero_point mismatch",
                    )

        try:
            expected_quant = _quantized_reference(model, plan, features)
        except ValueError as exc:
            fail(
                "quantized_path_recompute",
                f"{request_id} failed independent quantized path: {exc}",
            )
            continue
        counts["quantized_path_checks"] += 1
        if not _close(expected_quant["quantized_output"], result["quantized_output"]):
            fail(
                "quantized_path_recompute",
                f"{request_id} quantized output={result['quantized_output']!r}, "
                f"recomputed={expected_quant['quantized_output']!r}",
            )
        if expected_quant["saturated_layers"] != result["saturated_layers"]:
            fail(
                "saturation_layer_recompute",
                f"{request_id} saturated layers={result['saturated_layers']}, "
                f"recomputed={expected_quant['saturated_layers']}",
            )
        input_record = next(
            item
            for item in result["activation_scalings"]
            if item["layer"] == "input"
        )
        if expected_quant["input_saturation"]["count"] != input_record["saturation"]["count"]:
            fail(
                "saturation_count_recompute",
                f"{request_id}.input saturation count mismatch",
            )
        if expected_quant["input_saturation"]["positions"] != input_record[
            "saturation"
        ]["positions"]:
            fail(
                "saturation_position_recompute",
                f"{request_id}.input saturation positions mismatch",
            )
        for index, expected_layer in enumerate(expected_quant["layers"]):
            actual_layer = result["layers"][index]
            if expected_layer["quantized_outputs"] != actual_layer["quantized_outputs"]:
                fail(
                    "quantized_path_recompute",
                    f"{request_id}.{actual_layer['layer']} quantized codes mismatch",
                )
            for left, right in zip(
                expected_layer["dequantized_outputs"],
                actual_layer["dequantized_outputs"],
            ):
                if not _close(left, right):
                    fail(
                        "quantized_path_recompute",
                        f"{request_id}.{actual_layer['layer']} dequantized output mismatch",
                    )
                    break
            expected_saturation = expected_layer["saturation"]
            actual_saturation = actual_layer["activation_quantization"]["saturation"]
            if expected_saturation["count"] != actual_saturation["count"]:
                fail(
                    "saturation_count_recompute",
                    f"{request_id}.{actual_layer['layer']} saturation count mismatch",
                )
            if expected_saturation["positions"] != actual_saturation["positions"]:
                fail(
                    "saturation_position_recompute",
                    f"{request_id}.{actual_layer['layer']} saturation positions mismatch",
                )
        counts["tolerance_checks"] += 1
        tolerance = result["tolerance"]["max_abs_error"]
        expected_met = abs(expected_quant["quantized_output"] - expected_float) <= tolerance
        if expected_met != result["tolerance_met"]:
            fail(
                "tolerance_recompute",
                f"{request_id} tolerance_met={result['tolerance_met']}, "
                f"recomputed={expected_met}",
            )
        if not _close(
            abs(expected_quant["quantized_output"] - expected_float),
            result["output_deviation"],
        ):
            fail(
                "deviation_recompute",
                f"{request_id} output deviation mismatch",
            )

    summary_failures = _summary_recompute(
        request_results, audit_result["accuracy_summary"]
    )
    failures.extend(summary_failures)
    counts["summary_checks"] = len(audit_result["accuracy_summary"]["groups"]) + 1

    failed_ids = {
        item["request_id"]
        for item in request_results
        if item["status"] == "ok" and not item["tolerance_met"]
    }
    attribution_by_request = {
        item["request_id"]: item for item in audit_result["attributions"]
    }
    if set(attribution_by_request) != failed_ids:
        fail(
            "attribution_coverage",
            f"attribution ids differ from failed ids: "
            f"attributions={sorted(attribution_by_request)}, failed={sorted(failed_ids)}",
        )
    for request_id in sorted(failed_ids & set(attribution_by_request)):
        counts["attribution_checks"] += 1
        attribution = attribution_by_request[request_id]
        result = results_by_id[request_id]
        if attribution["calibration_set_id"] != result["calibration_set_id"]:
            fail(
                "attribution_calibration",
                f"{request_id} attribution calibration set mismatch",
            )
        layer_name = attribution["selected_layer"]
        if attribution["root_cause"] == "activation_saturation":
            if layer_name not in result["saturated_layers"]:
                fail(
                    "attribution_saturation",
                    f"{request_id} selected layer {layer_name} is not saturated",
                )
        scale_records = {
            item["layer"]: item for item in result["activation_scalings"]
        }
        if layer_name not in scale_records:
            fail(
                "attribution_layer",
                f"{request_id} selected layer {layer_name} has no scaling record",
            )
            continue
        if not _close(attribution["scale_source"]["scale"], scale_records[layer_name]["scale"]):
            fail(
                "attribution_scale",
                f"{request_id} attribution scale differs from request layer record",
            )
        if layer_name == "input":
            recorded_saturation_count = scale_records[layer_name]["saturation"][
                "count"
            ]
            recorded_truncation_total = scale_records[layer_name]["saturation"][
                "truncated_total_physical"
            ]
        else:
            recorded_saturation_count = scale_records[layer_name][
                "saturation_count"
            ]
            recorded_truncation_total = scale_records[layer_name][
                "truncation_total_physical"
            ]
        if attribution["saturation"]["count"] != recorded_saturation_count:
            fail(
                "attribution_saturation",
                f"{request_id} attribution saturation count mismatch",
            )
        if not _close(
            attribution["saturation"]["truncated_total_physical"],
            recorded_truncation_total,
        ):
            fail(
                "attribution_saturation",
                f"{request_id} attribution truncation total mismatch",
            )
        plan = plans[result["calibration_set_id"]]
        if layer_name == "input":
            stats = plan["input"]["statistics"]
        else:
            index = next(
                index
                for index, layer in enumerate(model["layers"])
                if layer["name"] == layer_name
            )
            stats = plan["layers"][index]["statistics"]
        allowed_samples = set(stats["min_sample_ids"]) | set(
            stats["max_sample_ids"]
        )
        if not set(attribution["scale_source"]["sample_ids_at_bounds"]).issubset(
            allowed_samples
        ):
            fail(
                "attribution_samples",
                f"{request_id} attribution sample ids are not layer bound samples",
            )

    incremental = audit_result["incremental_report"]
    counts["incremental_checks"] += 1
    if not incremental["final_comparison"]["consistent"]:
        fail(
            "incremental_full_equality",
            f"incremental/full mismatch: {incremental['first_mismatch']}",
        )
    if not incremental["assignment_comparison"]["consistent"]:
        fail(
            "incremental_assignment",
            f"calibration assignment mismatch: "
            f"{incremental['assignment_comparison']['first_difference']}",
        )
    if not dataset["events"] and incremental["event_count"] != 0:
        fail(
            "incremental_no_event",
            "event count should be zero for an event-free dataset",
        )
    for event_run in incremental["event_runs"]:
        if not event_run["comparison_to_full"]["consistent"]:
            fail(
                "incremental_event_comparison",
                f"{event_run['event_id']} closure differs from full result",
            )
    full_ids = set(audit_result["full_results_by_id"])
    incremental_ids = set(audit_result["incremental_results_by_id"])
    if full_ids != incremental_ids:
        fail(
            "incremental_coverage",
            "incremental and full result id sets differ",
        )
    else:
        diff_count = 0
        for request_id in sorted(full_ids):
            diff = first_difference(
                audit_result["incremental_results_by_id"][request_id],
                audit_result["full_results_by_id"][request_id],
            )
            if diff is not None:
                diff_count += 1
                if diff_count == 1:
                    fail(
                        "incremental_independent_compare",
                        f"first independent mismatch {request_id}: {diff}",
                    )
    if len(request_results) != len(dataset["requests"]):
        fail(
            "request_coverage",
            "result count differs from request count",
        )

    check_summary = {
        "normalization_equivalence": {
            "passed": normalization_report["equivalent"],
            "valid_source_versions": normalization_report["valid_source_versions"],
        },
        "calibration_scale_recompute": {
            "checked": counts["calibration_scale_checks"],
            "passed": not any(
                item["check"].startswith("calibration_")
                for item in failures
            ),
        },
        "request_scale_recompute": {
            "checked": counts["request_scale_checks"],
            "passed": not any(
                item["check"].startswith("request_scale")
                for item in failures
            ),
        },
        "float_reference_recompute": {
            "checked": counts["float_reference_checks"],
            "passed": not any(
                item["check"] == "float_reference_recompute"
                for item in failures
            ),
        },
        "quantized_saturation_recompute": {
            "checked": counts["quantized_path_checks"],
            "passed": not any(
                "recompute" in item["check"]
                and (
                    "quantized" in item["check"]
                    or "saturation" in item["check"]
                    or "deviation" in item["check"]
                )
                for item in failures
            ),
        },
        "tolerance_decisions": {
            "checked": counts["tolerance_checks"],
            "passed": not any(
                item["check"] == "tolerance_recompute" for item in failures
            ),
        },
        "summary_recompute": {
            "checked": counts["summary_checks"],
            "passed": not summary_failures,
        },
        "attribution_consistency": {
            "checked": counts["attribution_checks"],
            "passed": not any(
                item["check"].startswith("attribution_")
                for item in failures
            ),
        },
        "incremental_full_equality": {
            "checked": len(dataset["requests"]),
            "passed": not any(
                item["check"].startswith("incremental")
                for item in failures
            ),
        },
        "anomaly_continuation": {
            "skipped_requests": len(audit_result["skipped_requests"]),
            "processed_requests": sum(
                1 for item in request_results if item["status"] == "ok"
            ),
            "passed": all(
                item.get("diagnostic_codes")
                for item in audit_result["skipped_requests"]
            ),
        },
    }
    return {
        "verification_version": "quant-audit-verifier/v1",
        "passed": not failures,
        "failure_count": len(failures),
        "failures": failures,
        "checks": check_summary,
        "counts": {
            "requests": len(request_results),
            "processed_requests": sum(
                1 for item in request_results if item["status"] == "ok"
            ),
            "skipped_requests": len(audit_result["skipped_requests"]),
            "failed_tolerance_requests": len(failed_ids),
            "attributions": len(audit_result["attributions"]),
            "incremental_recomputed_requests": audit_result[
                "incremental_report"
            ]["incremental_recomputed_request_count"],
        },
    }

