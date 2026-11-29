"""Integer fixed-point inference and independent floating reference path."""

from __future__ import annotations

import math
from typing import Any

from .diagnostics import diagnostic


class RequestAuditError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        layer: str | None = None,
        field: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.layer = layer
        self.field = field
        self.details = details or {}


def round_half_away(value: float) -> int:
    if value >= 0:
        return int(math.floor(value + 0.5))
    return int(math.ceil(value - 0.5))


def _validate_scale(scale: float, *, tensor: str, layer: str) -> None:
    if not isinstance(scale, (int, float)) or not math.isfinite(scale) or scale <= 0:
        raise RequestAuditError(
            "ZERO_SCALE",
            f"scale for tensor {tensor} at {layer} is not positive: {scale!r}",
            layer=layer,
            field=f"{tensor}.scale",
            details={"scale": scale},
        )


def _quantize_values(
    values: list[float],
    params: dict[str, Any],
    *,
    tensor: str,
    layer: str,
) -> tuple[list[int], list[float], dict[str, Any]]:
    scale = float(params["scale"])
    zero_point = int(params["zero_point"])
    qmin = int(params["qmin"])
    qmax = int(params["qmax"])
    _validate_scale(scale, tensor=tensor, layer=layer)
    quantized = []
    dequantized = []
    positions = []
    truncated_total = 0.0
    max_truncated = 0.0
    for index, value in enumerate(values):
        unclamped = round_half_away(value / scale) + zero_point
        clamped = min(qmax, max(qmin, unclamped))
        if clamped != unclamped:
            truncated = abs(unclamped - clamped) * scale
            truncated_total += truncated
            max_truncated = max(max_truncated, truncated)
            positions.append(
                {
                    "tensor_index": index,
                    "side": "upper" if unclamped > qmax else "lower",
                    "unclamped_q": unclamped,
                    "clamped_q": clamped,
                    "truncated_physical": truncated,
                }
            )
        quantized.append(clamped)
        dequantized.append((clamped - zero_point) * scale)
    saturation = {
        "count": len(positions),
        "rate": len(positions) / len(values) if values else 0.0,
        "positions": positions,
        "truncated_total_physical": truncated_total,
        "truncated_max_physical": max_truncated,
    }
    return quantized, dequantized, saturation


def _float_forward(
    model: dict[str, Any],
    features: list[float],
) -> tuple[float, list[list[float]]]:
    current = features
    outputs = []
    for layer in model["layers"]:
        weights = layer["reference_weight"]
        bias = layer["bias"]
        if len(current) != int(layer["input_dim"]):
            raise RequestAuditError(
                "MODEL_SHAPE_ERROR",
                f"layer {layer['name']} expected {layer['input_dim']} values, "
                f"got {len(current)}",
                layer=layer["name"],
            )
        next_values = []
        for output_index, row in enumerate(weights):
            value = sum(weight * item for weight, item in zip(row, current))
            value += bias[output_index]
            if layer["activation"]["function"] == "relu":
                value = max(0.0, value)
            next_values.append(value)
        outputs.append(next_values)
        current = next_values
    if len(current) != 1:
        raise RequestAuditError(
            "MODEL_SHAPE_ERROR",
            f"canonical output dimension must be one, got {len(current)}",
        )
    return current[0], outputs


def _request_feature_vector(
    request: dict[str, Any],
    model: dict[str, Any],
) -> list[float]:
    expected_unit = str(model["input_features"][0].get("unit", "1")).lower()
    actual_unit = str(request.get("feature_unit", "1")).lower()
    compatible = {"1", "normalized"}
    if actual_unit not in compatible or expected_unit not in compatible:
        raise RequestAuditError(
            "UNIT_CONFLICT",
            f"request feature unit {request.get('feature_unit')!r} conflicts with "
            f"model input unit {model['input_features'][0].get('unit')!r}",
            field="features",
            details={
                "request_unit": request.get("feature_unit"),
                "model_unit": model["input_features"][0].get("unit"),
            },
        )
    values = []
    for feature in model["input_features"]:
        name = feature["name"]
        if name not in request.get("features", {}):
            raise RequestAuditError(
                "MISSING_FEATURE",
                f"request lacks feature {name}",
                field=f"features.{name}",
            )
        try:
            value = float(request["features"][name])
        except (TypeError, ValueError) as exc:
            raise RequestAuditError(
                "INVALID_FEATURE",
                f"feature {name} is not numeric",
                field=f"features.{name}",
            ) from exc
        if not math.isfinite(value):
            raise RequestAuditError(
                "INVALID_FEATURE",
                f"feature {name} is not finite",
                field=f"features.{name}",
            )
        values.append(value)
    return values


def _activation_scaling_record(
    layer: str,
    tensor: str,
    params: dict[str, Any],
    saturation: dict[str, Any],
) -> dict[str, Any]:
    return {
        "layer": layer,
        "tensor": tensor,
        "scale": params["scale"],
        "zero_point": params["zero_point"],
        "qmin": params["qmin"],
        "qmax": params["qmax"],
        "clip_lower": params["clip_lower"],
        "clip_upper": params["clip_upper"],
        "calibration_statistics": params["statistics"],
        "saturation": saturation,
    }


def infer_request(
    request: dict[str, Any],
    model: dict[str, Any],
    plan: dict[str, Any] | None,
    tolerance_levels: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    request_id = request.get("request_id")
    section_id = request.get("section_id")
    if plan is None:
        item = diagnostic(
            "NO_CALIBRATION_SET",
            "inference",
            f"no calibration set resolves for section {section_id} and batch "
            f"{request.get('medium_batch')}",
            request_id=request_id,
            section_id=section_id,
            action="skipped_request",
            details={"medium_batch": request.get("medium_batch")},
        )
        return None, [item]
    diagnostics = []
    try:
        tolerance_level = request.get("tolerance_level")
        if tolerance_level not in tolerance_levels:
            raise RequestAuditError(
                "UNKNOWN_TOLERANCE_LEVEL",
                f"request tolerance level {tolerance_level!r} is not declared",
                field="tolerance_level",
            )
        tolerance = tolerance_levels[tolerance_level]
        features = _request_feature_vector(request, model)
        float_output, float_layers = _float_forward(model, features)
        input_quant = plan["input"]
        _validate_scale(input_quant["scale"], tensor="A0", layer="input")
        input_q, input_deq, input_saturation = _quantize_values(
            features, input_quant, tensor="A0", layer="input"
        )
        input_deviation = max(
            abs(left - right) for left, right in zip(input_deq, features)
        )
        activation_records = [
            {
                **_activation_scaling_record(
                    "input", "A0", input_quant, input_saturation
                ),
                "dequantized_outputs": input_deq,
                "float_reference_outputs": features,
                "max_abs_deviation": input_deviation,
            }
        ]
        layer_records = []
        current_q = input_q
        current_scale = float(input_quant["scale"])
        current_zero_point = int(input_quant["zero_point"])
        max_deviation = input_deviation
        max_deviation_layer = "input"
        saturation_count = input_saturation["count"]
        truncation_total = input_saturation["truncated_total_physical"]
        saturated_layers = ["input"] if input_saturation["count"] else []
        for layer_index, layer in enumerate(model["layers"]):
            output_plan = plan["layers"][layer_index]
            weight_scale = float(layer["weight_quant"]["scale"])
            _validate_scale(
                weight_scale,
                tensor=f"W{layer_index}",
                layer=layer["name"],
            )
            _validate_scale(
                output_plan["scale"],
                tensor=f"A{layer_index + 1}",
                layer=layer["name"],
            )
            accumulator_scale = current_scale * weight_scale
            bias_q = [
                round_half_away(bias / accumulator_scale) for bias in layer["bias"]
            ]
            weights = layer["weight_q"]
            if len(weights) != int(layer["output_dim"]):
                raise RequestAuditError(
                    "MODEL_SHAPE_ERROR",
                    f"weight rows {len(weights)} != output_dim {layer['output_dim']}",
                    layer=layer["name"],
                )
            accumulator = []
            for output_index, row in enumerate(weights):
                if len(row) != len(current_q):
                    raise RequestAuditError(
                        "MODEL_SHAPE_ERROR",
                        f"weight columns {len(row)} != input values {len(current_q)}",
                        layer=layer["name"],
                    )
                acc = int(bias_q[output_index])
                acc += sum(
                    int(weight) * (int(value) - current_zero_point)
                    for weight, value in zip(row, current_q)
                )
                accumulator.append(acc)
            physical_before_quant = [
                value * accumulator_scale for value in accumulator
            ]
            if layer["activation"]["function"] == "relu":
                physical_after_activation = [
                    max(0.0, value) for value in physical_before_quant
                ]
            else:
                physical_after_activation = physical_before_quant
            output_q, output_deq, saturation = _quantize_values(
                physical_after_activation,
                output_plan,
                tensor=f"A{layer_index + 1}",
                layer=layer["name"],
            )
            float_layer = float_layers[layer_index]
            layer_deviation = max(
                abs(left - right) for left, right in zip(output_deq, float_layer)
            )
            if layer_deviation > max_deviation:
                max_deviation = layer_deviation
                max_deviation_layer = layer["name"]
            if saturation["count"]:
                saturated_layers.append(layer["name"])
            saturation_count += saturation["count"]
            truncation_total += saturation["truncated_total_physical"]
            layer_records.append(
                {
                    "index": layer_index,
                    "layer": layer["name"],
                    "operation": layer["operation"],
                    "input_quantization": {
                        "scale": current_scale,
                        "zero_point": current_zero_point,
                        "source_tensor": "A0" if layer_index == 0 else f"A{layer_index}",
                    },
                    "weight_quantization": {
                        "bits": layer["weight_quant"]["bits"],
                        "scheme": layer["weight_quant"]["scheme"],
                        "scale": weight_scale,
                        "zero_point": 0,
                    },
                    "accumulator_scale": accumulator_scale,
                    "bias_q": bias_q,
                    "accumulator": accumulator,
                    "physical_before_quantization": physical_before_quant,
                    "physical_after_activation": physical_after_activation,
                    "activation_quantization": _activation_scaling_record(
                        layer["name"],
                        f"A{layer_index + 1}",
                        output_plan,
                        saturation,
                    ),
                    "quantized_outputs": output_q,
                    "dequantized_outputs": output_deq,
                    "float_reference_outputs": float_layer,
                    "max_abs_deviation": layer_deviation,
                    "scale_derivation": output_plan["derivation"],
                    "calibration_statistics": output_plan["statistics"],
                }
            )
            current_q = output_q
            current_scale = float(output_plan["scale"])
            current_zero_point = int(output_plan["zero_point"])
        quant_output = layer_records[-1]["dequantized_outputs"][0]
        output_deviation = abs(quant_output - float_output)
        tolerance_value = float(tolerance["max_abs_error"])
        tolerance_met = output_deviation <= tolerance_value
        result = {
            "request_id": request_id,
            "arrival_tick": request.get("arrival_tick"),
            "section_id": section_id,
            "station_id": request.get("station_id"),
            "medium_batch": request.get("medium_batch"),
            "tolerance_level": request.get("tolerance_level"),
            "tolerance": {
                "level": request.get("tolerance_level"),
                "max_abs_error": tolerance_value,
                "unit": tolerance["unit"],
            },
            "calibration_set_id": plan["calibration_set_id"],
            "calibration_batch": plan["calibration_batch"],
            "calibration_sample_count": plan["sample_count"],
            "status": "ok",
            "diagnostic_codes": [],
            "float_output": float_output,
            "quantized_output": quant_output,
            "output_deviation": output_deviation,
            "max_output_deviation": output_deviation,
            "output_deviation_layer": model["layers"][-1]["name"],
            "tolerance_met": tolerance_met,
            "exceeded_by": max(0.0, output_deviation - tolerance_value),
            "max_deviation": max_deviation,
            "max_deviation_layer": max_deviation_layer,
            "saturated": saturation_count > 0,
            "saturated_layers": sorted(set(saturated_layers)),
            "saturation_count_total": saturation_count,
            "truncation_total_physical": truncation_total,
            "activation_scalings": activation_records
            + [
                {
                    "layer": layer["layer"],
                    "tensor": f"A{layer['index'] + 1}",
                    "scale": layer["activation_quantization"]["scale"],
                    "zero_point": layer["activation_quantization"]["zero_point"],
                    "qmin": layer["activation_quantization"]["qmin"],
                    "qmax": layer["activation_quantization"]["qmax"],
                    "clip_lower": layer["activation_quantization"]["clip_lower"],
                    "clip_upper": layer["activation_quantization"]["clip_upper"],
                    "saturation_count": layer["activation_quantization"]["saturation"][
                        "count"
                    ],
                    "truncation_total_physical": layer["activation_quantization"][
                        "saturation"
                    ]["truncated_total_physical"],
                }
                for layer in layer_records
            ],
            "layers": layer_records,
        }
        return result, diagnostics
    except RequestAuditError as exc:
        diagnostics.append(
            diagnostic(
                exc.code,
                "inference",
                exc.message,
                request_id=request_id,
                section_id=section_id,
                layer=exc.layer,
                field=exc.field,
                action="skipped_request",
                details={
                    "calibration_set_id": plan.get("calibration_set_id")
                    if isinstance(plan, dict)
                    else None,
                    **exc.details,
                },
            )
        )
        return None, diagnostics
    except Exception as exc:
        diagnostics.append(
            diagnostic(
                "INFERENCE_EXCEPTION",
                "inference",
                f"{type(exc).__name__}: {exc}",
                request_id=request_id,
                section_id=section_id,
                action="skipped_request",
                details={
                    "calibration_set_id": plan.get("calibration_set_id")
                    if isinstance(plan, dict)
                    else None
                },
            )
        )
        return None, diagnostics


def skipped_result(
    request: dict[str, Any],
    diagnostics: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "request_id": request.get("request_id"),
        "arrival_tick": request.get("arrival_tick"),
        "section_id": request.get("section_id"),
        "station_id": request.get("station_id"),
        "medium_batch": request.get("medium_batch"),
        "tolerance_level": request.get("tolerance_level"),
        "status": "skipped",
        "diagnostic_codes": sorted({item["code"] for item in diagnostics}),
        "diagnostics": [
            {key: value for key, value in item.items() if key != "action"}
            for item in diagnostics
        ],
    }


def infer_with_plan(
    request: dict[str, Any],
    model: dict[str, Any],
    plan: dict[str, Any] | None,
    invalid_plan: dict[str, Any] | None,
    tolerance_levels: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if invalid_plan is not None:
        item = diagnostic(
            invalid_plan["code"],
            "inference",
            invalid_plan["message"],
            request_id=request.get("request_id"),
            section_id=request.get("section_id"),
            layer=invalid_plan.get("layer"),
            action="skipped_request",
            details=invalid_plan.get("details", {}),
        )
        return skipped_result(request, [item]), [item]
    result, diagnostics = infer_request(request, model, plan, tolerance_levels)
    if result is None:
        return skipped_result(request, diagnostics), diagnostics
    return result, diagnostics

