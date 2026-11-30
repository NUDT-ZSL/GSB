"""Construction and immutable storage of the three acceptance reports."""

from __future__ import annotations

import platform
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ERR_REPORT_CONFLICT, BusinessError
from .performance import aggregate_memory
from .pipeline import LayerAnalysis, aggregate_classification
from .serialization import (
    canonical_json_bytes,
    sha256_json,
    write_bytes_atomic,
)


IMPLEMENTATION_VERSION = "1.2.1"
SCHEMA_VERSION = "1.0"


def input_summary(
    manifest: dict[str, Any],
    precision_modes: list[str],
) -> dict[str, Any]:
    layers = manifest["layers"]
    root = sha256_json(
        {
            "seed": manifest["seed"],
            "layers": [
                {
                    "input_sha256": layer["input_sha256"],
                    "name": layer["name"],
                }
                for layer in layers
            ],
        }
    )
    total_elements = 0
    sample_count = 0
    for layer in layers:
        shape = tuple(int(value) for value in layer["shape"])
        sample_count += shape[0]
        total_elements += int(np.prod(shape, dtype=np.int64))
    return {
        "distribution_mix": [
            "gaussian",
            "laplace",
            "large_outliers",
            "near_zero_variance_segments",
            "all_zero_row_in_layer_00",
        ],
        "input_sha256_root": root,
        "layer_count": len(layers),
        "precision_modes": precision_modes,
        "sample_count": int(sample_count),
        "seed": manifest["seed"],
        "total_tensor_elements": int(total_elements),
    }


def configuration_identity(
    manifest: dict[str, Any],
    precision_modes: list[str],
    *,
    warmup_runs: int,
    repeat_runs: int,
) -> dict[str, Any]:
    return {
        "implementation_version": IMPLEMENTATION_VERSION,
        "layer_configuration": [
            {
                "activation": layer["activation"],
                "chunk_size": layer["chunk_size"],
                "eps": layer["eps"],
                "name": layer["name"],
                "near_zero_variance": layer["near_zero_variance"],
                "norm_type": layer["norm_type"],
                "rms_divisor_floor": layer["rms_divisor_floor"],
                "shape": layer["shape"],
            }
            for layer in manifest["layers"]
        ],
        "manifest_artifact_sha256": {
            layer["name"]: layer["artifact_sha256"] for layer in manifest["layers"]
        },
        "numpy_version": np.__version__,
        "precision_modes": precision_modes,
        "python_version": platform.python_version(),
        "repeat_runs": int(repeat_runs),
        "schema_version": SCHEMA_VERSION,
        "seed": manifest["seed"],
        "warmup_runs": int(warmup_runs),
    }


def config_id(configuration: dict[str, Any]) -> str:
    return "cfg-" + sha256_json(configuration)[:24]


def _error_groups(analyses: list[LayerAnalysis]) -> dict[str, Any]:
    groups: dict[str, Any] = {}
    for analysis in analyses:
        shape = "x".join(str(v) for v in analysis.arrays["x"].shape)
        key = (
            f"shape={shape}|precision={analysis.precision}|"
            f"norm={analysis.norm_type}|activation={analysis.activation}"
        )
        group = groups.setdefault(
            key,
            {
                "activation": analysis.activation,
                "layers": [],
                "normalization": analysis.norm_type,
                "precision": analysis.precision,
                "tensor_shape": list(analysis.arrays["x"].shape),
            },
        )
        group["layers"].append(
            {
                "classification_acceptance": analysis.classification["acceptance"],
                "layer": analysis.entry["name"],
                "max_abs_error": analysis.errors["max_abs_error"],
                "max_relative_error": analysis.errors["max_relative_error"],
                "p99_abs_error": analysis.errors["abs_error_quantiles"]["p99"],
                "p999_abs_error": analysis.errors["abs_error_quantiles"]["p999"],
                "stats": analysis.fused.stats.summary(),
            }
        )
    return groups


def build_reports(
    analyses: list[LayerAnalysis],
    manifest: dict[str, Any],
    configuration: dict[str, Any],
    configuration_id: str,
    precision_modes: list[str],
) -> dict[str, dict[str, Any]]:
    layers = [analysis.report_dict() for analysis in analyses]
    error_groups = _error_groups(analyses)
    classification_by_precision = aggregate_classification(analyses)
    memory_by_precision = {
        precision: aggregate_memory(
            [analysis.memory for analysis in analyses if analysis.precision == precision]
        )
        for precision in precision_modes
    }
    overall_memory = aggregate_memory([analysis.memory for analysis in analyses])
    for precision, classification in classification_by_precision.items():
        memory_ok = bool(memory_by_precision[precision]["fused_lt_unfused"])
        classification["memory_ok"] = memory_ok
        classification["releasable"] = bool(
            classification["releasable"] and memory_ok
        )
    all_errors_passed = all(
        analysis.classification["acceptance"]["passed"] for analysis in analyses
    )
    all_precisions_releasable = all(
        item["releasable"] for item in classification_by_precision.values()
    )

    def timing_aggregate(selected: list[LayerAnalysis]) -> dict[str, Any]:
        fused_median = sum(
            analysis.timings["fused"]["median_ns"] for analysis in selected
        )
        unfused_median = sum(
            analysis.timings["unfused"]["median_ns"] for analysis in selected
        )
        return {
            "fused_median_total_ns": int(fused_median),
            "unfused_median_total_ns": int(unfused_median),
            "median_speedup_unfused_over_fused": (
                float(unfused_median) / float(fused_median)
                if fused_median
                else 0.0
            ),
        }

    timing_by_precision = {
        precision: timing_aggregate(
            [analysis for analysis in analyses if analysis.precision == precision]
        )
        for precision in precision_modes
    }
    overall_timing = timing_aggregate(analyses)

    common = {
        "config_id": configuration_id,
        "configuration": configuration,
        "input_summary": input_summary(manifest, precision_modes),
        "schema_version": SCHEMA_VERSION,
    }

    error_report = {
        **common,
        "classification_summary": classification_by_precision,
        "groups": error_groups,
        "layers": layers,
        "memory_summary": memory_by_precision,
        "report_type": "error",
        "summary": {
            "all_layer_numerics_passed": bool(all_errors_passed),
            "all_precisions_releasable": bool(all_precisions_releasable),
            "max_abs_error_overall": max(
                analysis.errors["max_abs_error"] for analysis in analyses
            ),
            "max_relative_error_overall": max(
                analysis.errors["max_relative_error"] for analysis in analyses
            ),
            "memory_saved_overall_bytes": overall_memory["saved_bytes"],
            "memory_saved_overall_percent": overall_memory["saved_percent"],
        },
    }

    performance_report = {
        **common,
        "layers": [
            {
                "activation": analysis.activation,
                "layer": analysis.entry["name"],
                "memory": analysis.memory,
                "norm_type": analysis.norm_type,
                "precision": analysis.precision,
                "schedule": analysis.schedule.to_dict(),
                "tensor_shape": list(analysis.arrays["x"].shape),
                "timing": analysis.timings,
            }
            for analysis in analyses
        ],
        "report_type": "performance",
        "summary": {
            "by_precision": memory_by_precision,
            "overall": overall_memory,
            "timing_by_precision": timing_by_precision,
            "timing_overall": overall_timing,
            "timing_note": (
                "Timings are measured after warm-up with the same schedule; "
                "logical byte counts cover intermediate tensors only."
            ),
        },
    }

    classification_report = {
        **common,
        "by_precision": classification_by_precision,
        "layers": [
            {
                "acceptance": analysis.classification["acceptance"],
                "layer": analysis.entry["name"],
                "precision": analysis.precision,
                "reference_vs_fused": analysis.classification["reference_vs_fused"],
                "unfused_vs_fused": analysis.classification["unfused_vs_fused"],
            }
            for analysis in analyses
        ],
        "report_type": "classification",
        "summary": {
            "all_precisions_releasable": bool(all_precisions_releasable),
            "by_precision": classification_by_precision,
        },
    }
    return {
        "error_report.json": error_report,
        "performance.json": performance_report,
        "classification.json": classification_report,
    }


def store_reports(
    output_root: str | Path,
    configuration_id: str,
    reports: dict[str, dict[str, Any]],
) -> dict[str, str]:
    destination = Path(output_root) / configuration_id
    destination.mkdir(parents=True, exist_ok=True)
    paths: dict[str, str] = {}
    for filename, report in reports.items():
        path = destination / filename
        payload = canonical_json_bytes(report)
        if path.exists():
            existing = path.read_bytes()
            if filename != "performance.json" and existing != payload:
                raise BusinessError(
                    ERR_REPORT_CONFLICT,
                    "an existing report with the same configuration differs",
                    {"path": str(path), "config_id": configuration_id},
                )
            if filename == "performance.json":
                payload = existing
        if not path.exists():
            write_bytes_atomic(path, payload)
        paths[filename] = str(path)
    return paths


def existing_reports(
    output_root: str | Path,
    configuration_id: str,
) -> dict[str, str] | None:
    destination = Path(output_root) / configuration_id
    expected = ("error_report.json", "performance.json", "classification.json")
    if not all((destination / filename).exists() for filename in expected):
        return None
    return {filename: str(destination / filename) for filename in expected}
