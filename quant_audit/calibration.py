"""Calibration-statistics driven activation quantization plans."""

from __future__ import annotations

import math
from typing import Any

from .diagnostics import diagnostic


ACTIVATION_QMIN = 0
ACTIVATION_QMAX = 255
# Two unused edge codes absorb ceil() rounding and keep calibration values
# inside the clipping boundary without special cases.
PADDING_CODES = 2
DERIVATION_DENOMINATOR = ACTIVATION_QMAX - ACTIVATION_QMIN - PADDING_CODES


class CalibrationError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        layer: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.layer = layer
        self.details = details or {}


def _mean_std(values: list[float]) -> tuple[float, float]:
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    return mean, math.sqrt(variance)


def derive_quant_params(
    values: list[float],
    value_sample_ids: list[str],
) -> dict[str, Any]:
    if not values:
        raise CalibrationError(
            "MISSING_CALIBRATION_SAMPLES",
            "calibration produced no activation values",
            layer="unknown",
            details={"value_count": 0},
        )
    if not all(math.isfinite(value) for value in values):
        raise CalibrationError(
            "INVALID_CALIBRATION_VALUE",
            "calibration produced a non-finite activation value",
            layer="unknown",
            details={"value_count": len(values)},
        )
    raw_min = min(values)
    raw_max = max(values)
    zero_min = min(raw_min, 0.0)
    zero_max = max(raw_max, 0.0)
    span = zero_max - zero_min
    if span <= 1e-15:
        raise CalibrationError(
            "ZERO_SCALE",
            "activation span is zero after zero-anchoring; cannot derive a positive scale",
            layer="unknown",
            details={
                "raw_min": raw_min,
                "raw_max": raw_max,
                "zero_anchored_min": zero_min,
                "zero_anchored_max": zero_max,
            },
        )
    scale = span / DERIVATION_DENOMINATOR
    zero_point_raw = math.ceil(-zero_min / scale)
    zero_point = max(ACTIVATION_QMIN, min(ACTIVATION_QMAX, int(zero_point_raw)))
    clip_lower = (ACTIVATION_QMIN - zero_point) * scale
    clip_upper = (ACTIVATION_QMAX - zero_point) * scale
    mean, std = _mean_std(values)
    min_ids = sorted(
        {
            sample_id
            for value, sample_id in zip(values, value_sample_ids)
            if value == raw_min
        }
    )
    max_ids = sorted(
        {
            sample_id
            for value, sample_id in zip(values, value_sample_ids)
            if value == raw_max
        }
    )
    return {
        "scale": scale,
        "zero_point": zero_point,
        "qmin": ACTIVATION_QMIN,
        "qmax": ACTIVATION_QMAX,
        "clip_lower": clip_lower,
        "clip_upper": clip_upper,
        "statistics": {
            "min": raw_min,
            "max": raw_max,
            "zero_anchored_min": zero_min,
            "zero_anchored_max": zero_max,
            "mean": mean,
            "std": std,
            "value_count": len(values),
            "min_sample_ids": min_ids,
            "max_sample_ids": max_ids,
        },
        "derivation": {
            "kind": "zero_anchored_min_max",
            "formula": (
                "scale=(max(max,0)-min(min,0))/(255-0-2); "
                "zero_point=ceil(-min(min,0)/scale)"
            ),
            "padding_codes": PADDING_CODES,
            "denominator": DERIVATION_DENOMINATOR,
        },
    }


def _forward_float_vector(
    model: dict[str, Any],
    features: list[float],
) -> tuple[list[float], list[list[float]]]:
    current = features
    layer_outputs = []
    for layer in model["layers"]:
        weights = layer["reference_weight"]
        bias = layer["bias"]
        expected_input = int(layer["input_dim"])
        if len(current) != expected_input:
            raise CalibrationError(
                "MODEL_SHAPE_ERROR",
                f"layer {layer['name']} expected {expected_input} inputs, got {len(current)}",
                layer=layer["name"],
            )
        output = []
        for output_index, row in enumerate(weights):
            value = sum(weight * item for weight, item in zip(row, current))
            value += bias[output_index]
            if layer["activation"]["function"] == "relu":
                value = max(0.0, value)
            output.append(value)
        layer_outputs.append(output)
        current = output
    return current, layer_outputs


def derive_calibration_plan(
    calibration_set: dict[str, Any],
    model: dict[str, Any],
) -> dict[str, Any]:
    model_unit = str(model["input_features"][0].get("unit", "1")).lower()
    calibration_unit = str(calibration_set.get("feature_unit", "1")).lower()
    compatible_units = {"1", "normalized"}
    if (
        model_unit not in compatible_units
        or calibration_unit not in compatible_units
    ):
        raise CalibrationError(
            "UNIT_CONFLICT",
            f"calibration feature unit {calibration_set.get('feature_unit')!r} "
            f"conflicts with model input unit {model['input_features'][0].get('unit')!r}",
            layer="input",
            details={
                "calibration_unit": calibration_set.get("feature_unit"),
                "model_unit": model["input_features"][0].get("unit"),
            },
        )
    records = calibration_set.get("samples", [])
    if not records:
        raise CalibrationError(
            "MISSING_CALIBRATION_SAMPLES",
            f"calibration set {calibration_set['calibration_set_id']} has no samples",
            layer="input",
            details={"calibration_set_id": calibration_set["calibration_set_id"]},
        )
    feature_names = [feature["name"] for feature in model["input_features"]]
    input_values: list[float] = []
    input_samples: list[str] = []
    layer_values: list[list[float]] = [[] for _ in model["layers"]]
    layer_samples: list[list[str]] = [[] for _ in model["layers"]]
    for record in records:
        try:
            features = [float(record["features"][name]) for name in feature_names]
        except (KeyError, TypeError, ValueError) as exc:
            raise CalibrationError(
                "MALFORMED_CALIBRATION_SAMPLE",
                f"Cannot read features for {record.get('sample_id')}: {exc}",
                layer="input",
                details={"sample_id": record.get("sample_id")},
            ) from exc
        sample_id = str(record["sample_id"])
        input_values.extend(features)
        input_samples.extend([sample_id] * len(features))
        _, layer_outputs = _forward_float_vector(model, features)
        for layer_index, output in enumerate(layer_outputs):
            layer_values[layer_index].extend(output)
            layer_samples[layer_index].extend([sample_id] * len(output))
    try:
        input_quant = derive_quant_params(input_values, input_samples)
    except CalibrationError as exc:
        raise CalibrationError(
            exc.code,
            exc.message,
            layer="input",
            details=exc.details,
        ) from exc
    layers = []
    for layer_index, layer in enumerate(model["layers"]):
        try:
            params = derive_quant_params(
                layer_values[layer_index], layer_samples[layer_index]
            )
        except CalibrationError as exc:
            raise CalibrationError(
                exc.code,
                exc.message,
                layer=layer["name"],
                details=exc.details,
            ) from exc
        layers.append(
            {
                "index": layer_index,
                "layer": layer["name"],
                "tensor": f"A{layer_index + 1}",
                **params,
            }
        )
    return {
        "calibration_set_id": calibration_set["calibration_set_id"],
        "section_id": calibration_set["section_id"],
        "medium_batch": calibration_set["medium_batch"],
        "calibration_batch": calibration_set["calibration_batch"],
        "valid_from_tick": calibration_set["valid_from_tick"],
        "version": calibration_set["version"],
        "sample_ids": [str(record["sample_id"]) for record in records],
        "sample_count": len(records),
        "input": {
            "layer": "input",
            "tensor": "A0",
            **input_quant,
        },
        "layers": layers,
    }


def build_calibration_plans(
    calibration_sets: list[dict[str, Any]],
    model: dict[str, Any],
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, dict[str, Any]],
    list[dict[str, Any]],
]:
    plans: dict[str, dict[str, Any]] = {}
    invalid: dict[str, dict[str, Any]] = {}
    diagnostics = []
    for calibration_set in calibration_sets:
        set_id = calibration_set["calibration_set_id"]
        try:
            plans[set_id] = derive_calibration_plan(calibration_set, model)
        except CalibrationError as exc:
            invalid[set_id] = {
                "code": exc.code,
                "message": exc.message,
                "layer": exc.layer,
                "details": exc.details,
            }
            diagnostics.append(
                diagnostic(
                    exc.code,
                    "calibration",
                    f"{set_id}: {exc.message}",
                    section_id=calibration_set.get("section_id"),
                    layer=exc.layer,
                    action="marked_calibration_set_invalid",
                    details={
                        "calibration_set_id": set_id,
                        **exc.details,
                    },
                )
            )
        except Exception as exc:
            invalid[set_id] = {
                "code": "CALIBRATION_EXCEPTION",
                "message": f"{type(exc).__name__}: {exc}",
                "layer": "unknown",
                "details": {},
            }
            diagnostics.append(
                diagnostic(
                    "CALIBRATION_EXCEPTION",
                    "calibration",
                    f"{set_id}: {type(exc).__name__}: {exc}",
                    section_id=calibration_set.get("section_id"),
                    action="marked_calibration_set_invalid",
                    details={"calibration_set_id": set_id},
                )
            )
    return plans, invalid, diagnostics

