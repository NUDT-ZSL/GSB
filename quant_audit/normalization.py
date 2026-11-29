"""Normalize three inference-description schemas into one quantized model."""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass
from typing import Any, Callable

from .io_utils import dotted_get, first_difference


CANONICAL_FORMAT = "pipeline-quantized-gateway/v1"
CANONICAL_WEIGHT_QMIN = -127
CANONICAL_WEIGHT_QMAX = 127
CANONICAL_ACTIVATION_QMIN = 0
CANONICAL_ACTIVATION_QMAX = 255


class NormalizeError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        source_version: str,
        field: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.source_version = source_version
        self.field = field
        self.details = details or {}


@dataclass
class ParsedModel:
    source_version: str
    source_document: dict[str, Any]
    model: dict[str, Any]
    field_sources: dict[str, dict[str, str]]


def _set_path(target: Any, path: str, value: Any) -> None:
    parts = path.split(".")
    current = target
    for part in parts[:-1]:
        if isinstance(current, list):
            current = current[int(part)]
        else:
            if part not in current:
                current[part] = {}
            current = current[part]
    last = parts[-1]
    if isinstance(current, list):
        current[int(last)] = value
    else:
        current[last] = value


def _append_path(target: Any, path: str, value: Any) -> None:
    parts = path.split(".")
    current = target
    for part in parts[:-1]:
        if isinstance(current, list):
            current = current[int(part)]
        else:
            if part not in current:
                current[part] = {}
            current = current[part]
    last = parts[-1]
    if isinstance(current, list):
        current[int(last)].append(value)
    else:
        current[last].append(value)


class _Builder:
    def __init__(self, source_version: str, document: dict[str, Any]) -> None:
        self.source_version = source_version
        self.document = document
        self.model: dict[str, Any] = {}
        self.field_sources: dict[str, dict[str, str]] = {}

    def put(
        self,
        path: str,
        value: Any,
        source_path: str,
        transform: str = "identity",
    ) -> None:
        _set_path(self.model, path, value)
        self.field_sources[path] = {
            "source_path": source_path,
            "transform": transform,
        }

    def append(self, path: str, value: Any) -> None:
        _append_path(self.model, path, value)


def _require(document: dict[str, Any], path: str, version: str) -> Any:
    try:
        return dotted_get(document, path)
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise NormalizeError(
            "MISSING_FIELD",
            f"schema {version} lacks required field {path}",
            source_version=version,
            field=path,
        ) from exc


def _normalize_unit(
    raw_unit: Any,
    allowed: dict[str, str],
    *,
    version: str,
    field: str,
    fallback: str,
) -> str:
    if raw_unit is None:
        raise NormalizeError(
            "MISSING_UNIT",
            f"unit is missing at {field}",
            source_version=version,
            field=field,
        )
    key = str(raw_unit).strip().lower()
    if key not in allowed:
        raise NormalizeError(
            "UNIT_CONFLICT",
            f"unit {raw_unit!r} at {field} conflicts with expected {sorted(allowed)}",
            source_version=version,
            field=field,
            details={"raw_unit": raw_unit, "allowed": sorted(allowed)},
        )
    return allowed.get(key, fallback)


WEIGHT_UNITS = {
    "1": "dimensionless",
    "dimensionless": "dimensionless",
    "unitless": "dimensionless",
    "none": "dimensionless",
}
ACTIVATION_UNITS = {
    "1": "layer_activation_native",
    "normalized": "layer_activation_native",
    "layer_activation_native": "layer_activation_native",
}
OUTPUT_UNITS = {"mpa": "MPa"}


def _asymmetric_to_symmetric(
    data: list[list[int]], zero_point: int, version: str, field: str
) -> list[list[int]]:
    result: list[list[int]] = []
    for row in data:
        converted = []
        for raw in row:
            value = int(raw) - int(zero_point)
            if value < CANONICAL_WEIGHT_QMIN or value > CANONICAL_WEIGHT_QMAX:
                raise NormalizeError(
                    "QUANT_RANGE_ERROR",
                    f"weight code {raw} with zero_point {zero_point} maps outside "
                    f"[{CANONICAL_WEIGHT_QMIN}, {CANONICAL_WEIGHT_QMAX}]",
                    source_version=version,
                    field=field,
                    details={"raw": raw, "zero_point": zero_point},
                )
            converted.append(value)
        result.append(converted)
    return result


def _decimal_scale(value: Any, version: str, field: str) -> float:
    try:
        scale = float(value)
    except (TypeError, ValueError) as exc:
        raise NormalizeError(
            "INVALID_SCALE",
            f"cannot parse decimal scale {value!r}",
            source_version=version,
            field=field,
        ) from exc
    if not math.isfinite(scale) or scale <= 0:
        raise NormalizeError(
            "ZERO_SCALE",
            f"non-finite or non-positive scale {scale!r} at {field}",
            source_version=version,
            field=field,
        )
    return scale


def _rational_scale(value: dict[str, Any], version: str, field: str) -> float:
    try:
        numerator = float(value["numerator"])
        denominator = float(value["denominator"])
        scale = numerator / denominator
    except (KeyError, TypeError, ValueError, ZeroDivisionError) as exc:
        raise NormalizeError(
            "INVALID_SCALE",
            f"cannot parse rational scale {value!r}",
            source_version=version,
            field=field,
        ) from exc
    if not math.isfinite(scale) or scale <= 0:
        raise NormalizeError(
            "ZERO_SCALE",
            f"non-finite or non-positive rational scale at {field}",
            source_version=version,
            field=field,
        )
    return scale


def _power_scale(value: dict[str, Any], version: str, field: str) -> float:
    try:
        base = float(value["base"])
        exponent = int(value["exponent"])
        scale = base**exponent
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise NormalizeError(
            "INVALID_SCALE",
            f"cannot parse power-of-two scale {value!r}",
            source_version=version,
            field=field,
        ) from exc
    if not math.isfinite(scale) or scale <= 0:
        raise NormalizeError(
            "ZERO_SCALE",
            f"non-finite or non-positive power scale at {field}",
            source_version=version,
            field=field,
        )
    return scale


def _model_tolerances(raw: Any, version: str, field: str) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw:
        raise NormalizeError(
            "MISSING_TOLERANCES",
            "tolerance levels must be a non-empty object",
            source_version=version,
            field=field,
        )
    result = {}
    for level, profile in raw.items():
        if not isinstance(profile, dict) or "max_abs_error" not in profile:
            raise NormalizeError(
                "INVALID_TOLERANCE",
                f"tolerance {level} lacks max_abs_error",
                source_version=version,
                field=field,
            )
        unit = _normalize_unit(
            profile.get("unit"),
            OUTPUT_UNITS,
            version=version,
            field=f"{field}.{level}.unit",
            fallback="MPa",
        )
        try:
            tolerance_value = float(profile["max_abs_error"])
        except (TypeError, ValueError) as exc:
            raise NormalizeError(
                "INVALID_TOLERANCE",
                f"tolerance {level} has non-numeric max_abs_error "
                f"{profile['max_abs_error']!r}",
                source_version=version,
                field=field,
            ) from exc
        if not math.isfinite(tolerance_value) or tolerance_value < 0:
            raise NormalizeError(
                "INVALID_TOLERANCE",
                f"tolerance {level} has invalid max_abs_error {profile['max_abs_error']!r}",
                source_version=version,
                field=field,
            )
        result[str(level)] = {
            "name": str(profile.get("name", level)),
            "max_abs_error": tolerance_value,
            "unit": unit,
        }
    return result


def parse_v1(document: dict[str, Any]) -> ParsedModel:
    version = "v1"
    builder = _Builder(version, document)
    builder.put(
        "format_version",
        CANONICAL_FORMAT,
        "schema_version",
        "normalized_canonical_version",
    )
    builder.put("model_id", _require(document, "model_id", version), "model_id")

    input_features = copy.deepcopy(_require(document, "input_features", version))
    for index, feature in enumerate(input_features):
        unit = _normalize_unit(
            feature.get("unit"),
            {"1": "1", "normalized": "1"},
            version=version,
            field=f"input_features.{index}.unit",
            fallback="1",
        )
        feature["unit"] = unit
    builder.put("input_features", input_features, "input_features")

    top_weight = _require(document, "quantization.weight", version)
    top_activation = _require(document, "quantization.activation", version)
    weight_bits = int(top_weight["bits"])
    activation_bits = int(top_activation["bits"])
    _normalize_unit(
        top_weight.get("unit"),
        WEIGHT_UNITS,
        version=version,
        field="quantization.weight.unit",
        fallback="dimensionless",
    )
    _normalize_unit(
        top_activation.get("unit"),
        ACTIVATION_UNITS,
        version=version,
        field="quantization.activation.unit",
        fallback="layer_activation_native",
    )

    builder.put(
        "weight_caliber.bits",
        weight_bits,
        "quantization.weight.bits",
    )
    builder.put(
        "weight_caliber.scheme",
        "symmetric",
        "quantization.weight.scheme",
        "asymmetric_signed_to_symmetric",
    )
    builder.put("weight_caliber.storage", "int8", "quantization.weight.scheme")
    builder.put(
        "weight_caliber.qmin",
        CANONICAL_WEIGHT_QMIN,
        "layers.0.weight.qmin",
    )
    builder.put(
        "weight_caliber.qmax",
        CANONICAL_WEIGHT_QMAX,
        "layers.0.weight.qmax",
    )
    builder.put(
        "weight_caliber.zero_point",
        0,
        "layers.0.weight.zero_point",
    )
    builder.put(
        "weight_caliber.scale_representation",
        "physical_units_per_integer",
        "quantization.weight.scale_form",
        "normalized_scale_representation",
    )
    builder.put(
        "weight_caliber.unit",
        "dimensionless",
        "quantization.weight.unit",
    )

    builder.put(
        "activation_caliber.bits",
        activation_bits,
        "quantization.activation.bits",
    )
    builder.put(
        "activation_caliber.scheme",
        "asymmetric",
        "quantization.activation.scheme",
        "symmetric_to_asymmetric_policy",
    )
    builder.put("activation_caliber.storage", "uint8", "quantization.activation.scheme")
    builder.put(
        "activation_caliber.qmin",
        CANONICAL_ACTIVATION_QMIN,
        "quantization.activation.scheme",
    )
    builder.put(
        "activation_caliber.qmax",
        CANONICAL_ACTIVATION_QMAX,
        "quantization.activation.scheme",
    )
    builder.put(
        "activation_caliber.zero_point",
        "calibration_derived_per_section",
        "quantization.activation.scale_form",
    )
    builder.put(
        "activation_caliber.scale_representation",
        "physical_units_per_integer",
        "quantization.activation.scale_form",
        "normalized_scale_representation",
    )
    builder.put(
        "activation_caliber.unit",
        "layer_activation_native",
        "quantization.activation.unit",
    )
    builder.put(
        "activation_caliber.derivation",
        "per_section_calibration_min_max_with_zero_anchor",
        "quantization.activation.scale_form",
        "policy_default",
    )

    layers = _require(document, "layers", version)
    reference = _require(document, "float_reference", version)
    builder.put("layers", [], "layers")
    for index, layer in enumerate(layers):
        weight = layer["weight"]
        if int(weight["bits"]) != weight_bits:
            raise NormalizeError(
                "BIT_WIDTH_CONFLICT",
                f"layer {layer.get('name')} weight bits differ from top-level policy",
                source_version=version,
                field=f"layers.{index}.weight.bits",
            )
        if int(layer["activation"]["bits"]) != activation_bits:
            raise NormalizeError(
                "BIT_WIDTH_CONFLICT",
                f"layer {layer.get('name')} activation bits differ from top-level policy",
                source_version=version,
                field=f"layers.{index}.activation.bits",
            )
        _normalize_unit(
            weight.get("scale_unit"),
            WEIGHT_UNITS,
            version=version,
            field=f"layers.{index}.weight.scale_unit",
            fallback="dimensionless",
        )
        _normalize_unit(
            layer["activation"].get("scale_unit"),
            ACTIVATION_UNITS,
            version=version,
            field=f"layers.{index}.activation.scale_unit",
            fallback="layer_activation_native",
        )
        scale = _decimal_scale(
            weight["scale"], version, f"layers.{index}.weight.scale"
        )
        raw_data = weight["data"]
        source_scheme = str(weight.get("scheme", "symmetric")).lower()
        if source_scheme == "symmetric":
            weight_q = [[int(value) for value in row] for row in raw_data]
        elif source_scheme in {"asymmetric", "asymmetric_uint8"}:
            weight_q = _asymmetric_to_symmetric(
                raw_data,
                int(weight.get("zero_point", 128)),
                version,
                f"layers.{index}.weight.data",
            )
        else:
            raise NormalizeError(
                "UNSUPPORTED_SCHEME",
                f"unsupported weight scheme {source_scheme!r}",
                source_version=version,
                field=f"layers.{index}.weight.scheme",
            )
        layer_model = {
            "index": index,
            "name": str(layer["name"]),
            "operation": str(layer["operation"]),
            "input_dim": int(layer["input_dim"]),
            "output_dim": int(layer["output_dim"]),
            "weight_quant": {
                "bits": weight_bits,
                "scheme": "symmetric",
                "storage": "int8",
                "qmin": CANONICAL_WEIGHT_QMIN,
                "qmax": CANONICAL_WEIGHT_QMAX,
                "zero_point": 0,
                "scale": scale,
                "scale_representation": "physical_units_per_integer",
                "unit": "dimensionless",
            },
            "weight_q": weight_q,
            "bias": [float(value) for value in layer["bias"]],
            "reference_weight": copy.deepcopy(reference["weights"][index]),
            "activation": {
                "function": str(layer["activation"]["function"]),
            },
        }
        builder.append("layers", layer_model)
        prefix = f"layers.{index}"
        for field in ("name", "operation", "input_dim", "output_dim"):
            builder.field_sources[f"{prefix}.{field}"] = {
                "source_path": f"layers.{index}.{field}",
                "transform": "identity",
            }
        scalar_sources = {
            "weight_quant.bits": ("layers.{i}.weight.bits", "identity"),
            "weight_quant.scheme": (
                "layers.{i}.weight.scheme",
                "asymmetric_signed_to_symmetric",
            ),
            "weight_quant.storage": ("layers.{i}.weight.scheme", "canonical_storage"),
            "weight_quant.qmin": ("layers.{i}.weight.qmin", "canonical_symmetric_range"),
            "weight_quant.qmax": ("layers.{i}.weight.qmax", "canonical_symmetric_range"),
            "weight_quant.zero_point": (
                "layers.{i}.weight.zero_point",
                "canonical_symmetric_zero_point",
            ),
            "weight_quant.scale": (
                "layers.{i}.weight.scale",
                "decimal_string_to_float",
            ),
            "weight_quant.scale_representation": (
                "layers.{i}.weight.scale_form",
                "normalized_scale_representation",
            ),
            "weight_quant.unit": ("layers.{i}.weight.scale_unit", "unit_normalize"),
            "weight_q": ("layers.{i}.weight.data", "source_codes_to_symmetric_codes"),
            "bias": ("layers.{i}.bias", "identity"),
            "reference_weight": (
                f"float_reference.weights.{index}",
                "identity",
            ),
            "activation.function": ("layers.{i}.activation.function", "identity"),
        }
        for field, (source, transform) in scalar_sources.items():
            builder.field_sources[f"{prefix}.{field}"] = {
                "source_path": source.format(i=index),
                "transform": transform,
            }

    output = copy.deepcopy(_require(document, "output", version))
    output["unit"] = _normalize_unit(
        output.get("unit"),
        OUTPUT_UNITS,
        version=version,
        field="output.unit",
        fallback="MPa",
    )
    builder.put("output.name", str(output["name"]), "output.name")
    builder.put("output.unit", output["unit"], "output.unit", "unit_normalize")
    tolerances = _model_tolerances(
        _require(document, "tolerance_levels", version),
        version,
        "tolerance_levels",
    )
    builder.put(
        "tolerance_levels",
        tolerances,
        "tolerance_levels",
        "tolerance_unit_normalize",
    )
    for level in tolerances:
        for field in ("name", "max_abs_error", "unit"):
            builder.field_sources[f"tolerance_levels.{level}.{field}"] = {
                "source_path": f"tolerance_levels.{level}.{field}",
                "transform": (
                    "identity" if field != "unit" else "unit_normalize"
                ),
            }
    return ParsedModel(version, document, builder.model, builder.field_sources)


def parse_v2(document: dict[str, Any]) -> ParsedModel:
    version = "v2"
    builder = _Builder(version, document)
    builder.put(
        "format_version",
        CANONICAL_FORMAT,
        "schema_version",
        "normalized_canonical_version",
    )
    builder.put("model_id", _require(document, "model.id", version), "model.id")
    weights_policy = _require(document, "quantization_policy.weights", version)
    activations_policy = _require(document, "quantization_policy.activations", version)
    _normalize_unit(
        weights_policy.get("unit"),
        WEIGHT_UNITS,
        version=version,
        field="quantization_policy.weights.unit",
        fallback="dimensionless",
    )
    _normalize_unit(
        activations_policy.get("unit"),
        ACTIVATION_UNITS,
        version=version,
        field="quantization_policy.activations.unit",
        fallback="layer_activation_native",
    )
    input_features = copy.deepcopy(_require(document, "model.input_features", version))
    for index, feature in enumerate(input_features):
        feature["unit"] = _normalize_unit(
            feature.get("unit"),
            {"1": "1", "normalized": "1"},
            version=version,
            field=f"model.input_features.{index}.unit",
            fallback="1",
        )
    builder.put("input_features", input_features, "model.input_features")

    weight_bits = int(weights_policy["bit_width"])
    activation_bits = int(activations_policy["bit_width"])
    builder.put("weight_caliber.bits", weight_bits, "quantization_policy.weights.bit_width")
    builder.put(
        "weight_caliber.scheme",
        "symmetric",
        "quantization_policy.weights.mode",
        "asymmetric_signed_to_symmetric",
    )
    builder.put(
        "weight_caliber.storage", "int8", "quantization_policy.weights.mode"
    )
    builder.put(
        "weight_caliber.qmin",
        CANONICAL_WEIGHT_QMIN,
        "quantization_policy.weights.mode",
    )
    builder.put(
        "weight_caliber.qmax",
        CANONICAL_WEIGHT_QMAX,
        "quantization_policy.weights.mode",
    )
    builder.put(
        "weight_caliber.zero_point",
        0,
        "quantization_policy.weights.mode",
    )
    builder.put(
        "weight_caliber.scale_representation",
        "physical_units_per_integer",
        "quantization_policy.weights.scale_kind",
        "rational_to_physical_scale",
    )
    builder.put(
        "weight_caliber.unit", "dimensionless", "quantization_policy.weights.unit"
    )
    builder.put("activation_caliber.bits", activation_bits, "quantization_policy.activations.bit_width")
    builder.put(
        "activation_caliber.scheme",
        "asymmetric",
        "quantization_policy.activations.mode",
        "asymmetric_policy_identity",
    )
    builder.put(
        "activation_caliber.storage", "uint8", "quantization_policy.activations.mode"
    )
    builder.put(
        "activation_caliber.qmin",
        CANONICAL_ACTIVATION_QMIN,
        "quantization_policy.activations.mode",
    )
    builder.put(
        "activation_caliber.qmax",
        CANONICAL_ACTIVATION_QMAX,
        "quantization_policy.activations.mode",
    )
    builder.put(
        "activation_caliber.zero_point",
        "calibration_derived_per_section",
        "quantization_policy.activations.zero_point",
        "policy_zero_point_to_calibration_derived",
    )
    builder.put(
        "activation_caliber.scale_representation",
        "physical_units_per_integer",
        "quantization_policy.activations.scale_kind",
        "decimal_to_physical_scale",
    )
    builder.put(
        "activation_caliber.unit",
        "layer_activation_native",
        "quantization_policy.activations.unit",
    )
    builder.put(
        "activation_caliber.derivation",
        "per_section_calibration_min_max_with_zero_anchor",
        "quantization_policy.activations.scale_kind",
        "policy_default",
    )

    tensors = _require(document, "tensors", version)
    nodes = _require(document, "graph.nodes", version)
    reference = _require(document, "float_reference", version)
    weight_tensors = {
        int(tensor["order"]): (index, tensor)
        for index, tensor in enumerate(tensors)
        if tensor.get("role") == "weight"
    }
    bias_tensors = {
        int(tensor["order"]): (index, tensor)
        for index, tensor in enumerate(tensors)
        if tensor.get("role") == "bias"
    }
    builder.put("layers", [], "graph.nodes")
    for index, node in enumerate(nodes):
        tensor_index, weight = weight_tensors[index]
        bias_index, bias = bias_tensors[index]
        _normalize_unit(
            weight.get("unit"),
            WEIGHT_UNITS,
            version=version,
            field=f"tensors.{tensor_index}.unit",
            fallback="dimensionless",
        )
        _normalize_unit(
            bias.get("unit"),
            ACTIVATION_UNITS,
            version=version,
            field=f"tensors.{bias_index}.unit",
            fallback="layer_activation_native",
        )
        scale = _rational_scale(
            weight["scale"], version, f"tensors.{tensor_index}.scale"
        )
        scheme = str(weight.get("dtype", "int8")).lower()
        if scheme in {"int8", "qint8"}:
            weight_q = [[int(value) for value in row] for row in weight["data"]]
        elif scheme in {"uint8", "quint8"}:
            weight_q = _asymmetric_to_symmetric(
                weight["data"],
                int(weight.get("zero_point", 128)),
                version,
                f"tensors.{tensor_index}.data",
            )
        else:
            raise NormalizeError(
                "UNSUPPORTED_SCHEME",
                f"unsupported weight tensor dtype {scheme!r}",
                source_version=version,
                field=f"tensors.{tensor_index}.dtype",
            )
        layer_model = {
            "index": index,
            "name": str(node["id"]),
            "operation": str(node["op"]),
            "input_dim": int(node["input_dim"]),
            "output_dim": int(node["output_dim"]),
            "weight_quant": {
                "bits": weight_bits,
                "scheme": "symmetric",
                "storage": "int8",
                "qmin": CANONICAL_WEIGHT_QMIN,
                "qmax": CANONICAL_WEIGHT_QMAX,
                "zero_point": 0,
                "scale": scale,
                "scale_representation": "physical_units_per_integer",
                "unit": "dimensionless",
            },
            "weight_q": weight_q,
            "bias": [float(value) for value in bias["data"]],
            "reference_weight": copy.deepcopy(reference["weights"][index]),
            "activation": {"function": str(node["activation"])},
        }
        builder.append("layers", layer_model)
        prefix = f"layers.{index}"
        sources = {
            "name": (f"graph.nodes.{index}.id", "identity"),
            "operation": (f"graph.nodes.{index}.op", "identity"),
            "input_dim": (f"graph.nodes.{index}.input_dim", "identity"),
            "output_dim": (f"graph.nodes.{index}.output_dim", "identity"),
            "weight_quant.bits": (
                "quantization_policy.weights.bit_width",
                "identity",
            ),
            "weight_quant.scheme": (
                f"tensors.{tensor_index}.dtype",
                "asymmetric_signed_to_symmetric",
            ),
            "weight_quant.storage": (
                f"tensors.{tensor_index}.dtype",
                "canonical_storage",
            ),
            "weight_quant.qmin": (
                f"tensors.{tensor_index}.scale",
                "rational_to_symmetric_range",
            ),
            "weight_quant.qmax": (
                f"tensors.{tensor_index}.scale",
                "rational_to_symmetric_range",
            ),
            "weight_quant.zero_point": (
                f"tensors.{tensor_index}.zero_point",
                "zero_point_normalize",
            ),
            "weight_quant.scale": (
                f"tensors.{tensor_index}.scale",
                "rational_to_float",
            ),
            "weight_quant.scale_representation": (
                "quantization_policy.weights.scale_kind",
                "rational_to_physical_scale",
            ),
            "weight_quant.unit": (
                f"tensors.{tensor_index}.unit",
                "unit_normalize",
            ),
            "weight_q": (
                f"tensors.{tensor_index}.data",
                "source_codes_to_symmetric_codes",
            ),
            "bias": (f"tensors.{bias_index}.data", "identity"),
            "reference_weight": (f"float_reference.weights.{index}", "identity"),
            "activation.function": (
                f"graph.nodes.{index}.activation",
                "identity",
            ),
        }
        for field, (source, transform) in sources.items():
            builder.field_sources[f"{prefix}.{field}"] = {
                "source_path": source,
                "transform": transform,
            }

    output = copy.deepcopy(_require(document, "model.output", version))
    output["unit"] = _normalize_unit(
        output.get("unit"),
        OUTPUT_UNITS,
        version=version,
        field="model.output.unit",
        fallback="MPa",
    )
    builder.put("output.name", str(output["name"]), "model.output.name")
    builder.put(
        "output.unit", output["unit"], "model.output.unit", "unit_normalize"
    )
    tolerances = _model_tolerances(
        _require(document, "model.tolerances", version),
        version,
        "model.tolerances",
    )
    builder.put(
        "tolerance_levels",
        tolerances,
        "model.tolerances",
        "tolerance_unit_normalize",
    )
    for level in tolerances:
        for field in ("name", "max_abs_error", "unit"):
            builder.field_sources[f"tolerance_levels.{level}.{field}"] = {
                "source_path": f"model.tolerances.{level}.{field}",
                "transform": (
                    "identity" if field != "unit" else "unit_normalize"
                ),
            }
    return ParsedModel(version, document, builder.model, builder.field_sources)


def parse_v3(document: dict[str, Any]) -> ParsedModel:
    version = "v3"
    builder = _Builder(version, document)
    builder.put(
        "format_version",
        CANONICAL_FORMAT,
        "schema_version",
        "normalized_canonical_version",
    )
    builder.put("model_id", _require(document, "model.id", version), "model.id")
    input_features = copy.deepcopy(_require(document, "model.input_spec", version))
    for index, feature in enumerate(input_features):
        feature["unit"] = _normalize_unit(
            feature.get("unit"),
            {"1": "1", "normalized": "1"},
            version=version,
            field=f"model.input_spec.{index}.unit",
            fallback="1",
        )
    builder.put("input_features", input_features, "model.input_spec")

    caliber = _require(document, "caliber", version)
    weight_bits = int(caliber["weight_bits"])
    activation_bits = int(caliber["activation_bits"])
    builder.put("weight_caliber.bits", weight_bits, "caliber.weight_bits")
    builder.put(
        "weight_caliber.scheme",
        "symmetric",
        "caliber.weight_symmetry",
        "asymmetric_uint8_to_symmetric",
    )
    builder.put(
        "weight_caliber.storage", "int8", "caliber.weight_symmetry"
    )
    builder.put(
        "weight_caliber.qmin",
        CANONICAL_WEIGHT_QMIN,
        "caliber.weight_symmetry",
    )
    builder.put(
        "weight_caliber.qmax",
        CANONICAL_WEIGHT_QMAX,
        "caliber.weight_symmetry",
    )
    builder.put(
        "weight_caliber.zero_point",
        0,
        "tensors.W0.zero_point",
        "asymmetric_zero_point_to_zero",
    )
    builder.put(
        "weight_caliber.scale_representation",
        "physical_units_per_integer",
        "caliber.scale_encoding.kind",
        "power_of_two_to_physical_scale",
    )
    builder.put(
        "weight_caliber.unit",
        "dimensionless",
        "tensors.W0.unit",
    )
    builder.put("activation_caliber.bits", activation_bits, "caliber.activation_bits")
    builder.put(
        "activation_caliber.scheme",
        "asymmetric",
        "caliber.activation_symmetry",
        "asymmetric_policy_identity",
    )
    builder.put(
        "activation_caliber.storage", "uint8", "caliber.activation_symmetry"
    )
    builder.put(
        "activation_caliber.qmin",
        CANONICAL_ACTIVATION_QMIN,
        "caliber.activation_symmetry",
    )
    builder.put(
        "activation_caliber.qmax",
        CANONICAL_ACTIVATION_QMAX,
        "caliber.activation_symmetry",
    )
    builder.put(
        "activation_caliber.zero_point",
        "calibration_derived_per_section",
        "caliber.activation_symmetry",
    )
    builder.put(
        "activation_caliber.scale_representation",
        "physical_units_per_integer",
        "caliber.scale_encoding.kind",
        "power_of_two_to_physical_scale",
    )
    builder.put(
        "activation_caliber.unit",
        "layer_activation_native",
        "model.output_spec.unit",
        "activation_native_from_output_unit",
    )
    builder.put(
        "activation_caliber.derivation",
        "per_section_calibration_min_max_with_zero_anchor",
        "caliber.scale_encoding.kind",
        "policy_default",
    )

    tensors = _require(document, "tensors", version)
    plan = _require(document, "execution_plan", version)
    reference = _require(document, "float_reference", version)
    builder.put("layers", [], "execution_plan")
    for index, node in enumerate(plan):
        weight = _require(tensors, f"W{index}", version)
        bias = _require(tensors, f"B{index}", version)
        _normalize_unit(
            weight.get("unit"),
            WEIGHT_UNITS,
            version=version,
            field=f"tensors.W{index}.unit",
            fallback="dimensionless",
        )
        _normalize_unit(
            bias.get("unit"),
            ACTIVATION_UNITS,
            version=version,
            field=f"tensors.B{index}.unit",
            fallback="layer_activation_native",
        )
        scale = _power_scale(
            weight["scale"], version, f"tensors.W{index}.scale"
        )
        source_scheme = str(weight.get("scheme", "asymmetric_uint8")).lower()
        if source_scheme in {"asymmetric", "asymmetric_uint8"}:
            weight_q = _asymmetric_to_symmetric(
                weight["data"],
                int(weight.get("zero_point", 128)),
                version,
                f"tensors.W{index}.data",
            )
        elif source_scheme in {"symmetric", "int8"}:
            weight_q = [[int(value) for value in row] for row in weight["data"]]
        else:
            raise NormalizeError(
                "UNSUPPORTED_SCHEME",
                f"unsupported weight scheme {source_scheme!r}",
                source_version=version,
                field=f"tensors.W{index}.scheme",
            )
        layer_model = {
            "index": index,
            "name": str(node["node"]),
            "operation": str(node["op"]),
            "input_dim": int(node["input_dim"]),
            "output_dim": int(node["output_dim"]),
            "weight_quant": {
                "bits": weight_bits,
                "scheme": "symmetric",
                "storage": "int8",
                "qmin": CANONICAL_WEIGHT_QMIN,
                "qmax": CANONICAL_WEIGHT_QMAX,
                "zero_point": 0,
                "scale": scale,
                "scale_representation": "physical_units_per_integer",
                "unit": "dimensionless",
            },
            "weight_q": weight_q,
            "bias": [float(value) for value in bias["data"]],
            "reference_weight": copy.deepcopy(reference["weights"][index]),
            "activation": {"function": str(node["activation"])},
        }
        builder.append("layers", layer_model)
        prefix = f"layers.{index}"
        sources = {
            "name": (f"execution_plan.{index}.node", "identity"),
            "operation": (f"execution_plan.{index}.op", "identity"),
            "input_dim": (f"execution_plan.{index}.input_dim", "identity"),
            "output_dim": (f"execution_plan.{index}.output_dim", "identity"),
            "weight_quant.bits": ("caliber.weight_bits", "identity"),
            "weight_quant.scheme": (
                f"tensors.W{index}.scheme",
                "asymmetric_uint8_to_symmetric",
            ),
            "weight_quant.storage": (
                f"tensors.W{index}.dtype",
                "canonical_storage",
            ),
            "weight_quant.qmin": (
                f"tensors.W{index}.scheme",
                "canonical_symmetric_range",
            ),
            "weight_quant.qmax": (
                f"tensors.W{index}.scheme",
                "canonical_symmetric_range",
            ),
            "weight_quant.zero_point": (
                f"tensors.W{index}.zero_point",
                "asymmetric_zero_point_to_zero",
            ),
            "weight_quant.scale": (
                f"tensors.W{index}.scale",
                "power_of_two_to_float",
            ),
            "weight_quant.scale_representation": (
                "caliber.scale_encoding.kind",
                "power_of_two_to_physical_scale",
            ),
            "weight_quant.unit": (
                f"tensors.W{index}.unit",
                "unit_normalize",
            ),
            "weight_q": (
                f"tensors.W{index}.data",
                "asymmetric_codes_to_symmetric_codes",
            ),
            "bias": (f"tensors.B{index}.data", "identity"),
            "reference_weight": (f"float_reference.weights.{index}", "identity"),
            "activation.function": (
                f"execution_plan.{index}.activation",
                "identity",
            ),
        }
        for field, (source, transform) in sources.items():
            builder.field_sources[f"{prefix}.{field}"] = {
                "source_path": source,
                "transform": transform,
            }

    output = copy.deepcopy(_require(document, "model.output_spec", version))
    output["unit"] = _normalize_unit(
        output.get("unit"),
        OUTPUT_UNITS,
        version=version,
        field="model.output_spec.unit",
        fallback="MPa",
    )
    builder.put("output.name", str(output["name"]), "model.output_spec.name")
    builder.put(
        "output.unit", output["unit"], "model.output_spec.unit", "unit_normalize"
    )
    tolerance_profiles = _require(document, "tolerance_profiles", version)
    tolerance_dict = {
        str(profile["level"]): {
            "name": profile.get("name", profile["level"]),
            "max_abs_error": profile["max_abs_error"],
            "unit": profile["unit"],
        }
        for profile in tolerance_profiles
    }
    tolerances = _model_tolerances(
        tolerance_dict, version, "tolerance_profiles"
    )
    builder.put(
        "tolerance_levels",
        tolerances,
        "tolerance_profiles",
        "tolerance_list_to_object",
    )
    tolerance_index = {
        str(profile["level"]): index
        for index, profile in enumerate(tolerance_profiles)
    }
    for level in tolerances:
        for field in ("name", "max_abs_error", "unit"):
            builder.field_sources[f"tolerance_levels.{level}.{field}"] = {
                "source_path": (
                    f"tolerance_profiles.{tolerance_index[level]}.{field}"
                ),
                "transform": "tolerance_list_to_object",
            }
    return ParsedModel(version, document, builder.model, builder.field_sources)


PARSERS: dict[str, Callable[[dict[str, Any]], ParsedModel]] = {
    "v1": parse_v1,
    "v2": parse_v2,
    "v3": parse_v3,
}


def _diagnostic(
    code: str,
    phase: str,
    message: str,
    *,
    source_version: str | None = None,
    field: str | None = None,
    action: str = "recorded",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "phase": phase,
        "code": code,
        "severity": "error",
        "message": message,
        "source_version": source_version,
        "field": field,
        "action": action,
        "details": details or {},
    }


def normalize_documents(
    documents: dict[str, dict[str, Any]]
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    parsed: dict[str, ParsedModel] = {}
    diagnostics: list[dict[str, Any]] = []
    for version in ("v1", "v2", "v3"):
        document = documents.get(version)
        if not isinstance(document, dict):
            diagnostics.append(
                _diagnostic(
                    "MISSING_SCHEMA_DOCUMENT",
                    "normalization",
                    f"schema document {version} is missing",
                    source_version=version,
                    action="skipped_source_version",
                )
            )
            continue
        try:
            parsed[version] = PARSERS[version](document)
        except NormalizeError as exc:
            diagnostics.append(
                _diagnostic(
                    exc.code,
                    "normalization",
                    exc.message,
                    source_version=exc.source_version,
                    field=exc.field,
                    action="skipped_source_version",
                    details=exc.details,
                )
            )
        except Exception as exc:  # Keep auditing the other schema versions.
            diagnostics.append(
                _diagnostic(
                    "NORMALIZATION_EXCEPTION",
                    "normalization",
                    f"{type(exc).__name__}: {exc}",
                    source_version=version,
                    action="skipped_source_version",
                )
            )
    if not parsed:
        raise ValueError("all schema versions failed normalization")

    canonical_versions = [version for version in ("v1", "v2", "v3") if version in parsed]
    selected_version = canonical_versions[0]
    selected = parsed[selected_version]
    canonical = copy.deepcopy(selected.model)

    provenance: dict[str, list[dict[str, Any]]] = {}
    for field_path in selected.field_sources:
        sources = []
        for version in canonical_versions:
            item = parsed[version]
            source_meta = item.field_sources.get(field_path)
            if source_meta is None:
                sources.append(
                    {
                        "source_version": version,
                        "source_path": None,
                        "raw_value": None,
                        "transform": "missing",
                    }
                )
                continue
            try:
                raw_value = dotted_get(item.source_document, source_meta["source_path"])
            except (KeyError, IndexError, TypeError, ValueError):
                raw_value = None
            sources.append(
                {
                    "source_version": version,
                    "source_path": source_meta["source_path"],
                    "raw_value": raw_value,
                    "transform": source_meta["transform"],
                }
            )
        provenance[field_path] = sources

    mismatches = []
    mismatch_fields = []
    baseline = parsed[canonical_versions[0]].model
    for version in canonical_versions[1:]:
        diff = first_difference(baseline, parsed[version].model)
        if diff is not None:
            mismatches.append({"source_version": version, **diff})
            mismatch_fields.append(diff["path"])
            diagnostics.append(
                _diagnostic(
                    "SCHEMA_EQUIVALENCE_MISMATCH",
                    "normalization",
                    f"schema {version} differs from {selected_version} at {diff['path']}",
                    source_version=version,
                    field=diff["path"],
                    action="kept_primary_schema_value",
                    details=diff,
                )
            )
    if len(canonical_versions) == 1:
        diagnostics.append(
            _diagnostic(
                "SINGLE_VALID_SCHEMA",
                "normalization",
                f"only schema {selected_version} normalized successfully",
                source_version=selected_version,
                action="continued_with_single_schema",
            )
        )

    normalization_report = {
        "canonical_format": CANONICAL_FORMAT,
        "source_versions": ["v1", "v2", "v3"],
        "valid_source_versions": canonical_versions,
        "selected_primary_version": selected_version,
        "equivalent": len(canonical_versions) >= 2 and not mismatches,
        "compared_schema_count": len(canonical_versions),
        "checked_field_count": len(provenance),
        "mismatch_count": len(mismatches),
        "mismatch_fields": mismatch_fields,
        "mismatches": mismatches,
        "normalization_diagnostic_count": len(
            [item for item in diagnostics if item["phase"] == "normalization"]
        ),
        "caliber": {
            "weight": "int8 symmetric, physical_units_per_integer",
            "activation": "uint8 asymmetric, per-section calibration-derived",
            "activation_derivation": "zero-anchored min/max over calibration records",
        },
    }
    normalized_output = {
        "model": canonical,
        "field_provenance": provenance,
        "normalization_report": normalization_report,
    }
    return normalized_output, normalization_report, diagnostics


def flatten_provenance(normalized_output: dict[str, Any]) -> list[dict[str, Any]]:
    records = []
    for path, sources in sorted(normalized_output["field_provenance"].items()):
        records.append(
            {
                "field_path": path,
                "unified_value": dotted_get(normalized_output["model"], path),
                "sources": sources,
            }
        )
    return records

