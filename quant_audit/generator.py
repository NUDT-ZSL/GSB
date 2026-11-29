"""Deterministic generation of pipeline, request, schema and event fixtures."""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

from .io_utils import sha256_json, write_json
from .randomness import StableRNG


MODEL_ID = "PIPELINE-PRESSURE-FP32-2026"
SCHEMA_VERSIONS = ("v1", "v2", "v3")

FEATURES = [
    {"name": "inlet_pressure_norm", "unit": "1"},
    {"name": "throughput_norm", "unit": "1"},
    {"name": "temperature_norm", "unit": "1"},
    {"name": "density_norm", "unit": "1"},
]

TOLERANCES = {
    "T1": {"name": "strict", "max_abs_error": 0.015, "unit": "MPa"},
    "T2": {"name": "normal", "max_abs_error": 0.060, "unit": "MPa"},
    "T3": {"name": "loose", "max_abs_error": 0.200, "unit": "MPa"},
}

SECTION_BLUEPRINTS = [
    {
        "section_id": "PL-01",
        "name": "北线首站-1号阀室",
        "medium_batch": "GAS-A",
        "profile": "broad",
        "base_tolerance": "T2",
        "request_scale": 0.85,
        "request_mean": 0.00,
    },
    {
        "section_id": "PL-02",
        "name": "北线1号阀室-2号站",
        "medium_batch": "GAS-A",
        "profile": "broad",
        "base_tolerance": "T1",
        "request_scale": 0.75,
        "request_mean": -0.05,
    },
    {
        "section_id": "PL-03",
        "name": "东线柴油切换段",
        "medium_batch": "DIESEL-B1",
        "profile": "broad",
        "base_tolerance": "T2",
        "request_scale": 0.95,
        "request_mean": 0.00,
    },
    {
        "section_id": "PL-04",
        "name": "东线柴油计量段",
        "medium_batch": "DIESEL-B1",
        "profile": "broad",
        "base_tolerance": "T1",
        "request_scale": 0.90,
        "request_mean": 0.10,
    },
    {
        "section_id": "PL-05",
        "name": "南线原油高波动段",
        "medium_batch": "CRUDE-C1",
        "profile": "narrow",
        "base_tolerance": "T1",
        "request_scale": 1.35,
        "request_mean": -0.20,
    },
    {
        "section_id": "PL-06",
        "name": "南线原油备用段",
        "medium_batch": "CRUDE-C1",
        "profile": "empty",
        "base_tolerance": "T2",
        "request_scale": 0.80,
        "request_mean": 0.00,
    },
    {
        "section_id": "PL-07",
        "name": "联络线未标定段",
        "medium_batch": "CRUDE-C1",
        "profile": "absent",
        "base_tolerance": "T2",
        "request_scale": 0.80,
        "request_mean": 0.00,
    },
    {
        "section_id": "PL-08",
        "name": "西线恒值校准异常段",
        "medium_batch": "GAS-C1",
        "profile": "constant",
        "base_tolerance": "T2",
        "request_scale": 0.80,
        "request_mean": 0.00,
    },
]


def _build_reference_network(seed: int) -> dict[str, Any]:
    rng = StableRNG(seed, 101)
    dims = [4, 6, 5, 1]
    layers: list[dict[str, Any]] = []
    for index, (input_dim, output_dim) in enumerate(zip(dims, dims[1:])):
        reference_weight = [
            [rng.uniform(-0.85, 0.85) for _ in range(input_dim)]
            for _ in range(output_dim)
        ]
        # Positive hidden biases keep ReLU calibration ranges non-degenerate.
        bias_low, bias_high = (0.02, 0.16) if index < len(dims) - 2 else (-0.10, 0.10)
        bias = [rng.uniform(bias_low, bias_high) for _ in range(output_dim)]
        max_abs = max(abs(value) for row in reference_weight for value in row)
        exponent = math.ceil(math.log2(max_abs / 127.0))
        weight_scale = 2.0**exponent
        weight_q = [
            [
                max(-127, min(127, round(value / weight_scale)))
                for value in row
            ]
            for row in reference_weight
        ]
        function = "relu" if index < len(dims) - 2 else "identity"
        layers.append(
            {
                "index": index,
                "name": f"L{index + 1}",
                "operation": "linear_relu" if function == "relu" else "linear",
                "input_dim": input_dim,
                "output_dim": output_dim,
                "reference_weight": reference_weight,
                "bias": bias,
                "weight_scale": weight_scale,
                "weight_exponent": exponent,
                "weight_q": weight_q,
                "activation_function": function,
            }
        )
    return {
        "model_id": MODEL_ID,
        "feature_names": [item["name"] for item in FEATURES],
        "layers": layers,
        "output": {"name": "pressure_deviation", "unit": "MPa"},
        "tolerance_levels": TOLERANCES,
    }


def _exponent_scale(exponent: int) -> str:
    return format(2.0**exponent, ".17g")


def _build_sources(network: dict[str, Any]) -> dict[str, dict[str, Any]]:
    layers = network["layers"]
    common_reference = {
        "weights": [layer["reference_weight"] for layer in layers],
        "biases": [layer["bias"] for layer in layers],
    }

    v1_layers = []
    for layer in layers:
        v1_layers.append(
            {
                "name": layer["name"],
                "operation": layer["operation"],
                "input_dim": layer["input_dim"],
                "output_dim": layer["output_dim"],
                "weight": {
                    "bits": 8,
                    "scheme": "symmetric",
                    "scale": _exponent_scale(layer["weight_exponent"]),
                    "scale_form": "decimal_string",
                    "scale_unit": "dimensionless",
                    "zero_point": 0,
                    "qmin": -127,
                    "qmax": 127,
                    "data": layer["weight_q"],
                },
                "bias": layer["bias"],
                "activation": {
                    "function": layer["activation_function"],
                    "bits": 8,
                    "scheme": "symmetric",
                    "scale_form": "decimal",
                    "scale_unit": "normalized",
                },
            }
        )
    v1 = {
        "schema_version": "v1",
        "model_id": network["model_id"],
        "input_features": copy.deepcopy(FEATURES),
        "quantization": {
            "weight": {
                "bits": 8,
                "scheme": "symmetric",
                "scale_form": "decimal",
                "unit": "dimensionless",
            },
            "activation": {
                "bits": 8,
                "scheme": "symmetric",
                "scale_form": "decimal",
                "unit": "normalized",
            },
        },
        "layers": v1_layers,
        "output": copy.deepcopy(network["output"]),
        "tolerance_levels": copy.deepcopy(network["tolerance_levels"]),
        "float_reference": copy.deepcopy(common_reference),
    }

    v2_tensors = []
    for layer in layers:
        denominator = 1 << (-layer["weight_exponent"])
        v2_tensors.append(
            {
                "id": f"W{layer['index']}",
                "role": "weight",
                "order": layer["index"],
                "layer": layer["name"],
                "shape": [layer["output_dim"], layer["input_dim"]],
                "dtype": "int8",
                "scale": {
                    "kind": "rational",
                    "numerator": 1,
                    "denominator": denominator,
                },
                "zero_point": 0,
                "unit": "1",
                "data": layer["weight_q"],
            }
        )
        v2_tensors.append(
            {
                "id": f"B{layer['index']}",
                "role": "bias",
                "order": layer["index"],
                "layer": layer["name"],
                "shape": [layer["output_dim"]],
                "dtype": "float32",
                "unit": "layer_activation_native",
                "data": layer["bias"],
            }
        )
    v2 = {
        "schema_version": "2.0",
        "document_kind": "inference_engineering",
        "model": {
            "id": network["model_id"],
            "input_features": copy.deepcopy(FEATURES),
            "output": copy.deepcopy(network["output"]),
            "tolerances": copy.deepcopy(network["tolerance_levels"]),
        },
        "quantization_policy": {
            "weights": {
                "bit_width": 8,
                "mode": "symmetric",
                "scale_kind": "rational",
                "unit": "1",
            },
            "activations": {
                "bit_width": 8,
                "mode": "asymmetric_uint8",
                "zero_point": 128,
                "scale_kind": "decimal",
                "unit": "normalized",
            },
        },
        "tensors": v2_tensors,
        "graph": {
            "nodes": [
                {
                    "id": layer["name"],
                    "op": layer["operation"],
                    "input_dim": layer["input_dim"],
                    "output_dim": layer["output_dim"],
                    "activation": layer["activation_function"],
                }
                for layer in layers
            ]
        },
        "io": {
            "inputs": copy.deepcopy(FEATURES),
            "output": copy.deepcopy(network["output"]),
        },
        "float_reference": copy.deepcopy(common_reference),
    }

    v3_tensors = {}
    for layer in layers:
        v3_tensors[f"W{layer['index']}"] = {
            "role": "weight",
            "order": layer["index"],
            "layer": layer["name"],
            "shape": [layer["output_dim"], layer["input_dim"]],
            "dtype": "uint8",
            "scheme": "asymmetric_uint8",
            "scale": {"kind": "power_of_two", "base": 2, "exponent": layer["weight_exponent"]},
            "zero_point": 128,
            "unit": "dimensionless",
            "data": [
                [value + 128 for value in row] for row in layer["weight_q"]
            ],
        }
        v3_tensors[f"B{layer['index']}"] = {
            "role": "bias",
            "order": layer["index"],
            "layer": layer["name"],
            "shape": [layer["output_dim"]],
            "dtype": "float32",
            "unit": "layer_activation_native",
            "data": layer["bias"],
        }
    v3 = {
        "schema_version": "3.0",
        "model": {
            "id": network["model_id"],
            "input_spec": copy.deepcopy(FEATURES),
            "output_spec": copy.deepcopy(network["output"]),
        },
        "caliber": {
            "weight_bits": 8,
            "activation_bits": 8,
            "weight_symmetry": "asymmetric_uint8",
            "activation_symmetry": "asymmetric_uint8",
            "scale_encoding": {"kind": "power_of_two"},
        },
        "tensors": v3_tensors,
        "execution_plan": [
            {
                "node": layer["name"],
                "op": layer["operation"],
                "input_dim": layer["input_dim"],
                "output_dim": layer["output_dim"],
                "activation": layer["activation_function"],
            }
            for layer in layers
        ],
        "tolerance_profiles": [
            {"level": level, **profile}
            for level, profile in network["tolerance_levels"].items()
        ],
        "float_reference": copy.deepcopy(common_reference),
    }
    return {"v1": v1, "v2": v2, "v3": v3}


def _build_sections_and_stations(seed: int) -> tuple[list[dict], list[dict]]:
    rng = StableRNG(seed, 201)
    sections = []
    stations = []
    for index, blueprint in enumerate(SECTION_BLUEPRINTS, start=1):
        station_in = f"ST-{index:02d}A"
        station_out = f"ST-{index:02d}B"
        sections.append(
            {
                "section_id": blueprint["section_id"],
                "name": blueprint["name"],
                "medium_batch": blueprint["medium_batch"],
                "start_station_id": station_in,
                "end_station_id": station_out,
                "length_km": round(rng.uniform(18.0, 96.0), 2),
                "design_pressure_mpa": round(rng.uniform(6.0, 12.0), 2),
                "calibration_profile": blueprint["profile"],
            }
        )
        stations.extend(
            [
                {
                    "station_id": station_in,
                    "section_id": blueprint["section_id"],
                    "station_type": "inlet",
                    "name": f"{blueprint['section_id']} 入口站",
                },
                {
                    "station_id": station_out,
                    "section_id": blueprint["section_id"],
                    "station_type": "outlet",
                    "name": f"{blueprint['section_id']} 出口站",
                },
            ]
        )
    return sections, stations


def _feature_summary(records: list[dict], feature_names: list[str]) -> dict[str, Any]:
    summaries = []
    for name in feature_names:
        values = [record["features"][name] for record in records]
        if values:
            mean = sum(values) / len(values)
            variance = sum((value - mean) ** 2 for value in values) / len(values)
            stats = {
                "min": min(values),
                "max": max(values),
                "mean": mean,
                "std": math.sqrt(variance),
            }
        else:
            stats = {"min": None, "max": None, "mean": None, "std": None}
        summaries.append({"name": name, "unit": "1", **stats})
    return {"sample_count": len(records), "features": summaries}


def _sample_records(
    rng: StableRNG,
    section: dict,
    calibration_batch: str,
    count: int,
    mean: float,
    sigma: float,
    clip: float,
) -> list[dict]:
    records = []
    for index in range(count):
        features = {}
        for feature in FEATURES:
            value = rng.gauss(mean, sigma)
            features[feature["name"]] = round(max(-clip, min(clip, value)), 9)
        records.append(
            {
                "sample_id": f"{calibration_batch}-S{index + 1:03d}",
                "section_id": section["section_id"],
                "calibration_batch": calibration_batch,
                "features": features,
            }
        )
    return records


def _build_calibration_sets(
    seed: int, sections: list[dict]
) -> list[dict[str, Any]]:
    rng = StableRNG(seed, 301)
    by_section = {section["section_id"]: section for section in sections}
    specs = [
        ("PL-01", "GAS-A", "CAL-PL01-GASA-V1", 0, "broad", 24, 0.0, 0.52, 1.2),
        ("PL-02", "GAS-A", "CAL-PL02-GASA-V1", 0, "broad", 24, 0.0, 0.42, 1.0),
        ("PL-03", "DIESEL-B1", "CAL-PL03-B1-V1", 0, "broad", 24, 0.0, 0.46, 1.0),
        ("PL-03", "DIESEL-B2", "CAL-PL03-B2-V1", 62, "broad", 20, 0.55, 0.34, 1.15),
        ("PL-04", "DIESEL-B1", "CAL-PL04-B1-V1", 0, "broad", 20, 0.0, 0.50, 1.2),
        ("PL-04", "DIESEL-B1", "CAL-PL04-B1-V2", 108, "narrow", 18, 0.45, 0.22, 0.72),
        ("PL-05", "CRUDE-C1", "CAL-PL05-C1-V1", 0, "narrow", 18, -0.15, 0.20, 0.52),
        ("PL-06", "CRUDE-C1", "CAL-PL06-C1-V1", 0, "empty", 0, 0.0, 0.0, 0.0),
        ("PL-08", "GAS-C1", "CAL-PL08-C1-V1", 0, "constant", 10, 0.0, 0.0, 0.0),
    ]
    calibration_sets = []
    for section_id, batch, set_id, tick, profile, count, mean, sigma, clip in specs:
        section = by_section[section_id]
        if profile == "empty":
            records = []
        elif profile == "constant":
            records = []
            for index in range(count):
                records.append(
                    {
                        "sample_id": f"{set_id}-S{index + 1:03d}",
                        "section_id": section_id,
                        "calibration_batch": set_id,
                        "features": {feature["name"]: 0.0 for feature in FEATURES},
                    }
                )
        else:
            records = _sample_records(
                rng, section, set_id, count, mean, sigma, clip
            )
        calibration_sets.append(
            {
                "calibration_set_id": set_id,
                "section_id": section_id,
                "medium_batch": batch,
                "calibration_batch": set_id,
                "version": 1 if not set_id.endswith("V2") else 2,
                "valid_from_tick": tick,
                "profile": profile,
                "feature_unit": "1",
                "sample_count": len(records),
                "feature_summary": _feature_summary(records, [f["name"] for f in FEATURES]),
                "samples": records,
            }
        )
    return calibration_sets


def _build_events() -> list[dict[str, Any]]:
    return [
        {
            "event_id": "EV-001",
            "tick": 62,
            "kind": "medium_batch_switch",
            "section_id": "PL-03",
            "old_medium_batch": "DIESEL-B1",
            "new_medium_batch": "DIESEL-B2",
            "calibration_set_id": "CAL-PL03-B2-V1",
            "reason": "介质批次由 B1 切换为 B2",
        },
        {
            "event_id": "EV-002",
            "tick": 108,
            "kind": "calibration_update",
            "section_id": "PL-04",
            "medium_batch": "DIESEL-B1",
            "calibration_set_id": "CAL-PL04-B1-V2",
            "reason": "校准样本批次更新为 V2",
        },
    ]


def _request_medium_batch(
    section_id: str,
    tick: int,
    base_batch: str,
    include_events: bool,
) -> str:
    if include_events and section_id == "PL-03" and tick >= 62:
        return "DIESEL-B2"
    return base_batch


def _build_requests(
    seed: int, sections: list[dict], stations: list[dict], include_events: bool
) -> list[dict[str, Any]]:
    rng = StableRNG(seed, 401)
    stations_by_section: dict[str, list[dict]] = {}
    for station in stations:
        stations_by_section.setdefault(station["section_id"], []).append(station)
    by_section = {section["section_id"]: section for section in sections}
    tolerance_choices = {
        "T1": ["T1", "T1", "T1", "T2", "T3"],
        "T2": ["T1", "T2", "T2", "T2", "T3"],
        "T3": ["T2", "T3", "T3", "T3"],
    }
    drafts = []
    sequence = 0
    for blueprint in SECTION_BLUEPRINTS:
        section_id = blueprint["section_id"]
        section = by_section[section_id]
        count = 18
        if section_id in {"PL-06", "PL-07", "PL-08"}:
            count = 5
        for index in range(count):
            base_tick = round(index * 180 / max(1, count - 1))
            tick = max(0, min(180, base_tick + rng.randint(-3, 3)))
            batch = _request_medium_batch(
                section_id,
                tick,
                blueprint["medium_batch"],
                include_events,
            )
            mean = blueprint["request_mean"]
            if include_events and section_id == "PL-03" and tick >= 62:
                mean = 0.55
            if include_events and section_id == "PL-04" and tick >= 108:
                mean = 0.50
            scale = blueprint["request_scale"]
            features = {
                feature["name"]: round(rng.gauss(mean, scale), 9)
                for feature in FEATURES
            }
            station = rng.choice(stations_by_section[section_id])
            tolerance_level = rng.choice(
                tolerance_choices[blueprint["base_tolerance"]]
            )
            sequence += 1
            drafts.append(
                {
                    "request_id": None,
                    "arrival_tick": tick,
                    "section_id": section_id,
                    "station_id": station["station_id"],
                    "medium_batch": batch,
                    "tolerance_level": tolerance_level,
                    "feature_unit": "1",
                    "features": features,
                    "_sequence": sequence,
                }
            )
    drafts.sort(
        key=lambda item: (
            item["arrival_tick"],
            item["section_id"],
            item["_sequence"],
        )
    )
    requests = []
    for request_index, draft in enumerate(drafts, start=1):
        draft.pop("_sequence", None)
        draft["request_id"] = f"REQ-{request_index:04d}"
        requests.append(draft)
    return requests


def generate_dataset(seed: int, include_events: bool = True) -> dict[str, Any]:
    network = _build_reference_network(seed)
    sources = _build_sources(network)
    sections, stations = _build_sections_and_stations(seed)
    calibration_sets = _build_calibration_sets(seed, sections)
    requests = _build_requests(seed, sections, stations, include_events)
    events = _build_events() if include_events else []
    dataset = {
        "format_version": "pipeline-audit-dataset/v1",
        "seed": seed,
        "model_id": MODEL_ID,
        "feature_unit": "1",
        "sections": sections,
        "stations": stations,
        "requests": requests,
        "inference_schemas": sources,
        "calibration_sets": calibration_sets,
        "events": events,
        "reference_network": network,
    }
    dataset["dataset_sha256"] = sha256_json(
        {
            "seed": seed,
            "sections": sections,
            "stations": stations,
            "requests": requests,
            "inference_schemas": sources,
            "calibration_sets": calibration_sets,
            "events": events,
        }
    )
    return dataset


def write_dataset(dataset: dict[str, Any], directory: Path) -> dict[str, str]:
    directory.mkdir(parents=True, exist_ok=True)
    files = {
        "sections": directory / "sections.json",
        "stations": directory / "stations.json",
        "requests": directory / "requests.json",
        "inference_v1": directory / "inference_v1.json",
        "inference_v2": directory / "inference_v2.json",
        "inference_v3": directory / "inference_v3.json",
        "calibration_sets": directory / "calibration_sets.json",
        "events": directory / "events.json",
        "reference_network": directory / "reference_network.json",
    }
    write_json(files["sections"], dataset["sections"])
    write_json(files["stations"], dataset["stations"])
    write_json(files["requests"], dataset["requests"])
    for version in SCHEMA_VERSIONS:
        write_json(files[f"inference_{version}"], dataset["inference_schemas"][version])
    write_json(files["calibration_sets"], dataset["calibration_sets"])
    write_json(files["events"], dataset["events"])
    write_json(files["reference_network"], dataset["reference_network"])
    manifest = {
        "format_version": dataset["format_version"],
        "seed": dataset["seed"],
        "model_id": dataset["model_id"],
        "dataset_sha256": dataset["dataset_sha256"],
        "request_count": len(dataset["requests"]),
        "section_count": len(dataset["sections"]),
        "station_count": len(dataset["stations"]),
        "calibration_set_count": len(dataset["calibration_sets"]),
        "event_count": len(dataset["events"]),
        "files": {name: path.name for name, path in files.items()},
    }
    write_json(directory / "dataset_manifest.json", manifest)
    return {name: str(path) for name, path in files.items()}


def load_dataset(directory: Path) -> dict[str, Any]:
    from .io_utils import read_json

    dataset = {
        "sections": read_json(directory / "sections.json"),
        "stations": read_json(directory / "stations.json"),
        "requests": read_json(directory / "requests.json"),
        "inference_schemas": {
            version: read_json(directory / f"inference_{version}.json")
            for version in SCHEMA_VERSIONS
        },
        "calibration_sets": read_json(directory / "calibration_sets.json"),
        "events": read_json(directory / "events.json"),
        "reference_network": read_json(directory / "reference_network.json"),
        "dataset_manifest": read_json(directory / "dataset_manifest.json"),
    }
    dataset.update(
        {
            "format_version": dataset["dataset_manifest"]["format_version"],
            "seed": dataset["dataset_manifest"]["seed"],
            "model_id": dataset["dataset_manifest"]["model_id"],
            "dataset_sha256": dataset["dataset_manifest"]["dataset_sha256"],
        }
    )
    return dataset

