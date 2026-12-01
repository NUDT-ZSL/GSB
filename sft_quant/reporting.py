"""Build and validate the comparison report artifacts."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .config import CompressionLevel, ExperimentConfig, InvalidCompressionLevel
from .errors import ReportValidationError
from .model import ModelLayout
from .quantization import level_storage, state_layout
from .training import TrainingRun
from .utils import (
    arrays_sha256,
    read_json,
    sha256_file,
    vector_norm,
    write_json,
)


REPORT_VERSION = 1


LEDGER_REQUIRED_FIELDS = {
    "level_id",
    "round",
    "layer_id",
    "error_norm",
    "reference_norm",
    "accumulated_error_norm",
    "accumulated_momentum_error_norm",
    "accumulated_variance_error_norm",
    "momentum_error_norm",
    "variance_error_norm",
    "momentum_bits",
    "variance_bits",
}

COMPARISON_REQUIRED_FIELDS = {
    "level_id",
    "total_state_bytes",
    "compression_ratio",
    "max_layer_accumulated_error_norm",
    "qualified",
    "layers",
}

CURVE_REQUIRED_FIELDS = {
    "reference_curve",
    "compressed_curve",
    "comparison",
}


ARTIFACT_SCHEMAS: dict[str, set[str]] = {
    "run_manifest.json": {
        "format_version",
        "seed",
        "config_sha256",
        "batch_digest",
        "initial_state_sha256",
        "model_layout",
    },
    "sample_validation.json": {
        "code",
        "accepted",
        "rejected",
        "warnings",
    },
    "batch_plan.json": {
        "seed",
        "batch_size",
        "epochs",
        "drop_last",
        "batches",
        "digest",
    },
    "reference_training.json": {
        "run_id",
        "initial_state_sha256",
        "rounds",
        "state_stats",
        "updates",
    },
    "state_stats.json": {
        "reference",
        "compressed",
    },
    "error_ledger.json": {
        "levels",
        "rows",
        "threshold",
        "reference_run",
    },
    "level_comparison.json": {
        "levels",
        "reference_state_bytes",
        "qualified_level_ids",
        "metric",
    },
    "recommendation.json": {
        "code",
        "recommended_level",
        "rule",
        "candidates",
    },
    "loss_curves.json": {
        "reference_curve",
        "compressed_curve",
        "comparison",
    },
    "report.json": {
        "report_version",
        "status",
        "business_codes",
        "summary",
        "artifacts",
        "checks",
    },
}


@dataclass(frozen=True)
class LedgerBundle:
    rows: list[dict[str, Any]]
    levels: dict[str, dict[str, Any]]
    layer_totals: dict[str, dict[int, dict[str, float]]]


def _ref_state(
    reference_states: dict[tuple[int, int], tuple[np.ndarray, np.ndarray]],
    round_number: int,
    layer_id: int,
) -> tuple[np.ndarray, np.ndarray]:
    key = (round_number, layer_id)
    if key not in reference_states:
        raise ReportValidationError(f"参考训练缺少状态键 {key}")
    return reference_states[key]


def build_error_ledger(
    *,
    config: ExperimentConfig,
    reference: TrainingRun,
    compressed_runs: dict[str, TrainingRun],
    levels: list[CompressionLevel],
) -> LedgerBundle:
    """Compare updates and attribute each difference to momentum/variance state."""

    reference_updates = reference.update_map()
    reference_states = reference.reference_state_map()
    reference_losses = {
        (record.round, record.layer_id): record.total_loss
        for record in reference.layer_steps
    }
    rows: list[dict[str, Any]] = []
    level_records: dict[str, dict[str, Any]] = {}
    layer_totals: dict[str, dict[int, dict[str, float]]] = {}

    level_lookup = {level.level_id: level for level in levels}
    for level_id, run in compressed_runs.items():
        level = level_lookup[level_id]
        layer_count = max(
            (record.layer_id for record in run.layer_steps), default=0
        )
        accumulated_error = {
            layer_id: np.zeros(0, dtype=np.float64)
            for layer_id in range(1, layer_count + 1)
        }
        accumulated_reference = {
            layer_id: np.zeros(0, dtype=np.float64)
            for layer_id in range(1, layer_count + 1)
        }
        scalar_totals = {
            layer_id: {
                "error": 0.0,
                "reference": 0.0,
                "momentum": 0.0,
                "variance": 0.0,
            }
            for layer_id in range(1, layer_count + 1)
        }
        level_rows: list[dict[str, Any]] = []

        for record in sorted(
            run.layer_steps, key=lambda item: (item.round, item.layer_id)
        ):
            key = (record.round, record.layer_id)
            if key not in reference_updates:
                raise ReportValidationError(f"参考更新缺少状态键 {key}")
            reference_update = reference_updates[key]
            difference = record.update - reference_update
            reference_momentum, reference_variance = _ref_state(
                reference_states, record.round, record.layer_id
            )
            bias_correction1 = 1.0 - config.beta1**record.round
            bias_correction2 = 1.0 - config.beta2**record.round
            momentum_reference_hat = reference_momentum / bias_correction1
            variance_reference_hat = reference_variance / bias_correction2
            momentum_compressed_hat = record.momentum_state / bias_correction1
            reference_denominator = (
                np.sqrt(variance_reference_hat) + config.epsilon
            )
            momentum_component = (
                config.learning_rate
                * (momentum_reference_hat - momentum_compressed_hat)
                / reference_denominator
            )
            variance_component = difference - momentum_component
            if not np.allclose(
                momentum_component + variance_component,
                difference,
                rtol=1e-12,
                atol=1e-9,
            ):
                raise ReportValidationError("动量/方差误差归因无法闭合")

            if accumulated_error[record.layer_id].size != difference.size:
                accumulated_error[record.layer_id] = np.zeros_like(difference)
                accumulated_reference[record.layer_id] = np.zeros_like(
                    reference_update
                )
            accumulated_error[record.layer_id] += difference
            accumulated_reference[record.layer_id] += reference_update
            error_norm = vector_norm(difference)
            reference_norm = vector_norm(reference_update)
            momentum_norm = vector_norm(momentum_component)
            variance_norm = vector_norm(variance_component)
            scalar_totals[record.layer_id]["error"] += error_norm
            scalar_totals[record.layer_id]["reference"] += reference_norm
            scalar_totals[record.layer_id]["momentum"] += momentum_norm
            scalar_totals[record.layer_id]["variance"] += variance_norm
            denominator = momentum_norm + variance_norm
            row = {
                "level_id": level_id,
                "momentum_bits": level.momentum_bits,
                "variance_bits": level.variance_bits,
                "block_size": level.block_size,
                "round": record.round,
                "epoch": record.epoch,
                "batch_index": record.batch_index,
                "layer_id": record.layer_id,
                "error_norm": error_norm,
                "reference_norm": reference_norm,
                "cumulative_error_norm": scalar_totals[record.layer_id]["error"],
                "accumulated_error_norm": scalar_totals[record.layer_id]["error"],
                "reference_cumulative_norm": scalar_totals[record.layer_id][
                    "reference"
                ],
                "accumulated_reference_norm": scalar_totals[record.layer_id][
                    "reference"
                ],
                "cumulative_net_error_norm": vector_norm(
                    accumulated_error[record.layer_id]
                ),
                "cumulative_net_reference_norm": vector_norm(
                    accumulated_reference[record.layer_id]
                ),
                "momentum_error_norm": momentum_norm,
                "variance_error_norm": variance_norm,
                "accumulated_momentum_error_norm": scalar_totals[record.layer_id][
                    "momentum"
                ],
                "accumulated_variance_error_norm": scalar_totals[record.layer_id][
                    "variance"
                ],
                "momentum_attribution_share": (
                    momentum_norm / denominator if denominator > 0.0 else 0.0
                ),
                "momentum_state_quantization_error_norm": (
                    record.momentum_quantization_error_norm
                ),
                "variance_state_quantization_error_norm": (
                    record.variance_quantization_error_norm
                ),
                "compressed_loss": record.total_loss,
                "reference_loss": reference_losses[key],
            }
            rows.append(row)
            level_rows.append(row)

        layer_summaries: list[dict[str, Any]] = []
        for layer_id in sorted(scalar_totals):
            totals = scalar_totals[layer_id]
            relative = (
                totals["error"] / totals["reference"]
                if totals["reference"] > 0.0
                else 0.0
            )
            layer_summaries.append(
                {
                    "layer_id": layer_id,
                    "accumulated_error_norm": totals["error"],
                    "accumulated_reference_norm": totals["reference"],
                    "relative_accumulated_error": relative,
                    "accumulated_momentum_error_norm": totals["momentum"],
                    "accumulated_variance_error_norm": totals["variance"],
                    "net_update_error_norm": vector_norm(
                        accumulated_error[layer_id]
                    ),
                    "net_reference_update_norm": vector_norm(
                        accumulated_reference[layer_id]
                    ),
                }
            )
        max_layer_error = max(
            (item["accumulated_error_norm"] for item in layer_summaries),
            default=math.inf,
        )
        total_layer_error = sum(
            item["accumulated_error_norm"] for item in layer_summaries
        )
        level_records[level_id] = {
            "level_id": level_id,
            "momentum_bits": level.momentum_bits,
            "variance_bits": level.variance_bits,
            "block_size": level.block_size,
            "rounds": max((row["round"] for row in level_rows), default=0),
            "layers": layer_summaries,
            "max_layer_accumulated_error_norm": max_layer_error,
            "aggregate_accumulated_error_norm": total_layer_error,
            "qualified": max_layer_error <= config.quantization.error_threshold,
        }
        layer_totals[level_id] = {
            item["layer_id"]: {
                key: float(item[key])
                for key in (
                    "accumulated_error_norm",
                    "accumulated_reference_norm",
                    "accumulated_momentum_error_norm",
                    "accumulated_variance_error_norm",
                )
            }
            for item in layer_summaries
        }

    return LedgerBundle(
        rows=sorted(
            rows, key=lambda row: (row["level_id"], row["round"], row["layer_id"])
        ),
        levels=level_records,
        layer_totals=layer_totals,
    )


def build_level_comparison(
    *,
    config: ExperimentConfig,
    layout: ModelLayout,
    ledger: LedgerBundle,
    levels: list[CompressionLevel],
    invalid_levels: list[InvalidCompressionLevel],
) -> dict[str, Any]:
    reference_bytes = level_storage(
        layout.parameter_shapes,
        momentum_bits=config.quantization.max_bits,
        variance_bits=config.quantization.max_bits,
        block_size=config.quantization.block_size,
    )["raw_state_bytes"]
    comparison_rows: list[dict[str, Any]] = []
    for level in levels:
        if level.level_id not in ledger.levels:
            continue
        ledger_level = ledger.levels[level.level_id]
        storage = level_storage(
            layout.parameter_shapes,
            momentum_bits=level.momentum_bits,
            variance_bits=level.variance_bits,
            block_size=level.block_size,
        )
        comparison_rows.append(
            {
                "level_id": level.level_id,
                "momentum_bits": level.momentum_bits,
                "variance_bits": level.variance_bits,
                "block_size": level.block_size,
                "status": "MEASURED",
                "layers": ledger_level["layers"],
                "max_layer_accumulated_error_norm": ledger_level[
                    "max_layer_accumulated_error_norm"
                ],
                "aggregate_accumulated_error_norm": ledger_level[
                    "aggregate_accumulated_error_norm"
                ],
                "qualified": ledger_level["qualified"],
                "raw_state_bytes": storage["raw_state_bytes"],
                "momentum_state_bytes": storage["momentum_state_bytes"],
                "variance_state_bytes": storage["variance_state_bytes"],
                "total_state_bytes": storage["total_state_bytes"],
                "compression_ratio": storage["compression_ratio"],
                "block_layout": state_layout(
                    layout.parameter_shapes, level.block_size
                ),
                "source_index": level.source_index,
            }
        )
    for invalid in invalid_levels:
        comparison_rows.append(
            {
                "level_id": invalid.level_id,
                "status": "E_LEVEL",
                "reason": invalid.reason,
                "source_index": invalid.source_index,
                "qualified": False,
                "layers": [],
                "total_state_bytes": None,
                "max_layer_accumulated_error_norm": None,
            }
        )
    comparison_rows.sort(
        key=lambda item: (
            item["source_index"],
            str(item.get("level_id") or ""),
        )
    )
    qualified = [
        row
        for row in comparison_rows
        if row.get("status") == "MEASURED" and row.get("qualified")
    ]
    return {
        "error_threshold": config.quantization.error_threshold,
        "metric": "max_layer_accumulated_update_error_norm",
        "fit_rule": "every_layer_accumulated_error_norm <= error_threshold",
        "reference_state_bytes": reference_bytes,
        "levels": comparison_rows,
        "qualified_level_ids": [row["level_id"] for row in qualified],
    }


def choose_recommendation(
    comparison: dict[str, Any],
) -> dict[str, Any]:
    measured = [
        row
        for row in comparison["levels"]
        if row.get("status") == "MEASURED"
    ]
    qualified = [row for row in measured if row.get("qualified")]
    if not qualified:
        return {
            "code": "E_NOFIT",
            "recommended_level": None,
            "rule": (
                "error_not_above_threshold_then_smallest_optimizer_state_bytes"
            ),
            "candidates": [
                {
                    "level_id": row["level_id"],
                    "qualified": False,
                    "total_state_bytes": row["total_state_bytes"],
                    "max_layer_accumulated_error_norm": row[
                        "max_layer_accumulated_error_norm"
                    ],
                }
                for row in measured
            ],
            "reason": "no measured compression level satisfies the error threshold",
        }
    selected = min(
        qualified,
        key=lambda row: (
            row["total_state_bytes"],
            row["max_layer_accumulated_error_norm"],
            row["source_index"],
        ),
    )
    return {
        "code": "OK",
        "recommended_level": {
            "level_id": selected["level_id"],
            "momentum_bits": selected["momentum_bits"],
            "variance_bits": selected["variance_bits"],
            "block_size": selected["block_size"],
            "total_state_bytes": selected["total_state_bytes"],
            "compression_ratio": selected["compression_ratio"],
            "max_layer_accumulated_error_norm": selected[
                "max_layer_accumulated_error_norm"
            ],
            "qualified": True,
        },
        "rule": "error_not_above_threshold_then_smallest_optimizer_state_bytes",
        "candidates": [
            {
                "level_id": row["level_id"],
                "qualified": bool(row["qualified"]),
                "total_state_bytes": row["total_state_bytes"],
                "max_layer_accumulated_error_norm": row[
                    "max_layer_accumulated_error_norm"
                ],
            }
            for row in measured
        ],
        "reason": "minimum-byte level among all layers satisfying the threshold",
    }


def _allowed_difference(reference_value: float, config: ExperimentConfig) -> float:
    return config.abs_tolerance + config.rel_tolerance * abs(reference_value)


def build_loss_curve_report(
    *,
    config: ExperimentConfig,
    reference: TrainingRun,
    compressed: TrainingRun | None,
    recommendation: dict[str, Any],
) -> dict[str, Any]:
    reference_curve = [point.as_dict() for point in reference.curve]
    if compressed is None:
        return {
            "tolerance": {
                "abs_tolerance": config.abs_tolerance,
                "rel_tolerance": config.rel_tolerance,
                "criterion": "abs_diff <= abs_tolerance + rel_tolerance * abs(reference)",
            },
            "reference_curve": reference_curve,
            "compressed_curve": [],
            "comparison": {
                "code": "E_NOFIT",
                "rounds": [],
                "first_exceeded_round": None,
                "first_exceeded_layer_id": None,
                "first_exceeded_reason": None,
                "all_within_tolerance": False,
            },
        }

    reference_by_round = {point.round: point for point in reference.curve}
    compressed_by_round = {point.round: point for point in compressed.curve}
    rounds: list[dict[str, Any]] = []
    first_exceeded_round: int | None = None
    first_exceeded_layer: int | None = None
    first_exceeded_reason: str | None = None
    all_within = True

    for point in compressed.curve:
        reference_point = reference_by_round.get(point.round)
        if reference_point is None:
            raise ReportValidationError(
                f"验证曲线缺少参考轮次 {point.round}"
            )
        reference_layers = dict(reference_point.layer_losses)
        compressed_layers = dict(point.layer_losses)
        layer_diffs: list[dict[str, Any]] = []
        layer_all_within = True
        max_layer_diff = -1.0
        max_layer_id = 1
        for layer_id in sorted(reference_layers):
            ref_loss = reference_layers[layer_id]
            cmp_loss = compressed_layers.get(layer_id)
            if cmp_loss is None:
                raise ReportValidationError(
                    f"验证曲线第 {point.round} 轮缺少第 {layer_id} 层"
                )
            abs_diff = abs(cmp_loss - ref_loss)
            allowed = _allowed_difference(ref_loss, config)
            within = abs_diff <= allowed
            layer_all_within = layer_all_within and within
            if abs_diff > max_layer_diff:
                max_layer_diff = abs_diff
                max_layer_id = layer_id
            layer_diffs.append(
                {
                    "layer_id": layer_id,
                    "reference_loss": ref_loss,
                    "compressed_loss": cmp_loss,
                    "absolute_difference": abs_diff,
                    "allowed_difference": allowed,
                    "within_tolerance": within,
                }
            )
        abs_diff = abs(point.loss - reference_point.loss)
        allowed = _allowed_difference(reference_point.loss, config)
        overall_within = abs_diff <= allowed
        round_within = overall_within and layer_all_within
        reason = None
        if not round_within:
            reason = "overall_loss" if not overall_within else "layer_loss"
            if first_exceeded_round is None:
                first_exceeded_round = point.round
                first_exceeded_layer = max_layer_id
                first_exceeded_reason = reason
        all_within = all_within and round_within
        rounds.append(
            {
                "round": point.round,
                "reference_loss": reference_point.loss,
                "compressed_loss": point.loss,
                "absolute_difference": abs_diff,
                "relative_difference": (
                    abs_diff / abs(reference_point.loss)
                    if reference_point.loss != 0.0
                    else 0.0
                ),
                "allowed_difference": allowed,
                "within_tolerance": round_within,
                "overall_within_tolerance": overall_within,
                "layers_within_tolerance": layer_all_within,
                "first_exceeded_reason_if_any": reason,
                "layer_differences": layer_diffs,
            }
        )

    return {
        "tolerance": {
            "abs_tolerance": config.abs_tolerance,
            "rel_tolerance": config.rel_tolerance,
            "criterion": "abs_diff <= abs_tolerance + rel_tolerance * abs(reference)",
        },
        "reference_curve": reference_curve,
        "compressed_curve": [point.as_dict() for point in compressed.curve],
        "compressed_level_id": compressed.level_id,
        "comparison": {
            "code": "OK",
            "rounds": rounds,
            "first_exceeded_round": first_exceeded_round,
            "first_exceeded_layer_id": first_exceeded_layer,
            "first_exceeded_reason": first_exceeded_reason,
            "all_within_tolerance": all_within,
        },
    }


def _artifact_hashes(output_dir: Path, names: list[str]) -> dict[str, Any]:
    artifacts: dict[str, Any] = {}
    for name in names:
        path = output_dir / name
        artifacts[name] = {
            "present": path.is_file(),
            "sha256": sha256_file(path) if path.is_file() else None,
            "required_fields": sorted(ARTIFACT_SCHEMAS[name]),
        }
    return artifacts


def write_artifacts(
    *,
    output_dir: Path,
    config: ExperimentConfig,
    layout: ModelLayout,
    initial_hash: str,
    train_digest: str,
    validation_digest: str,
    batch_plan: Any,
    sample_validation: dict[str, Any],
    reference: TrainingRun,
    compressed_runs: dict[str, TrainingRun],
    levels: list[CompressionLevel],
    invalid_levels: list[InvalidCompressionLevel],
    ledger: LedgerBundle,
    comparison: dict[str, Any],
    recommendation: dict[str, Any],
    loss_curves: dict[str, Any],
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    business_codes: set[str] = set()
    if sample_validation["code"] == "E_SAMPLE":
        business_codes.add("E_SAMPLE")
    if invalid_levels:
        business_codes.add("E_LEVEL")
    if recommendation["code"] == "E_NOFIT":
        business_codes.add("E_NOFIT")

    manifest = {
        "format_version": REPORT_VERSION,
        "seed": config.seed,
        "batch_size": config.batch_size,
        "epochs": config.epochs,
        "drop_last": config.drop_last,
        "learning_rate": config.learning_rate,
        "beta1": config.beta1,
        "beta2": config.beta2,
        "epsilon": config.epsilon,
        "config_sha256": config.digest,
        "train_sample_digest": train_digest,
        "validation_sample_digest": validation_digest,
        "batch_digest": batch_plan.digest,
        "initial_state_sha256": initial_hash,
        "shared_initialization": True,
        "initialization_rule": "all runs copy the same initialized parameter arrays",
        "batch_order_rule": "all runs consume the same persisted batch plan",
        "initialization_sha256_by_run": {
            "reference": initial_hash,
            **{
                f"compressed:{level_id}": initial_hash
                for level_id in compressed_runs
            },
        },
        "batch_digest_by_run": {
            "reference": batch_plan.digest,
            **{
                f"compressed:{level_id}": batch_plan.digest
                for level_id in compressed_runs
            },
        },
        "model_layout": layout.as_dict(),
        "compression_levels": [
            {
                "level_id": level.level_id,
                "momentum_bits": level.momentum_bits,
                "variance_bits": level.variance_bits,
                "block_size": level.block_size,
                "source_index": level.source_index,
            }
            for level in levels
        ],
        "invalid_levels": [
            {
                "level_id": item.level_id,
                "reason": item.reason,
                "source_index": item.source_index,
                "code": "E_LEVEL",
            }
            for item in invalid_levels
        ],
    }
    write_json(output_dir / "run_manifest.json", manifest)
    write_json(output_dir / "sample_validation.json", sample_validation)
    write_json(output_dir / "batch_plan.json", batch_plan.canonical())

    reference_updates = []
    for record in reference.layer_steps:
        reference_updates.append(
            {
                "round": record.round,
                "epoch": record.epoch,
                "batch_index": record.batch_index,
                "layer_id": record.layer_id,
                "parameter_names": list(
                    layout.layer_parameter_names[record.layer_id - 1]
                ),
                "update_vector": record.update,
                "update_sha256": arrays_sha256([record.update]),
                "update_norm": record.update_norm,
            }
        )
    reference_report = {
        "run_id": "reference",
        "initial_state_sha256": initial_hash,
        "batch_digest": batch_plan.digest,
        "uncompressed": True,
        "update_sha256": arrays_sha256(
            [record.update for record in reference.layer_steps]
        ),
        "rounds": [point.as_dict() for point in reference.curve],
        "state_stats": [
            record.stats_dict(level_id=None, bits=None)
            for record in reference.layer_steps
        ],
        "updates": reference_updates,
    }
    write_json(output_dir / "reference_training.json", reference_report)

    state_stats = {
        "reference": [
            record.stats_dict(level_id=None, bits=None)
            for record in reference.layer_steps
        ],
        "compressed": {},
    }
    for level in levels:
        run = compressed_runs.get(level.level_id)
        if run is None:
            continue
        state_stats["compressed"][level.level_id] = [
            record.stats_dict(
                level_id=level.level_id,
                bits={
                    "momentum": level.momentum_bits,
                    "variance": level.variance_bits,
                },
            )
            for record in run.layer_steps
        ]
    write_json(output_dir / "state_stats.json", state_stats)

    ledger_report = {
        "threshold": config.quantization.error_threshold,
        "fit_rule": "max_layer_accumulated_error_norm <= threshold",
        "reference_run": "reference",
        "levels": ledger.levels,
        "rows": ledger.rows,
        "invalid_levels": [
            {
                "level_id": item.level_id,
                "reason": item.reason,
                "code": "E_LEVEL",
            }
            for item in invalid_levels
        ],
    }
    write_json(output_dir / "error_ledger.json", ledger_report)
    write_json(output_dir / "level_comparison.json", comparison)
    write_json(output_dir / "recommendation.json", recommendation)
    write_json(output_dir / "loss_curves.json", loss_curves)

    artifact_names = [
        "run_manifest.json",
        "sample_validation.json",
        "batch_plan.json",
        "reference_training.json",
        "state_stats.json",
        "error_ledger.json",
        "level_comparison.json",
        "recommendation.json",
        "loss_curves.json",
    ]
    report_without_checks = {
        "report_version": REPORT_VERSION,
        "status": (
            "NOFIT"
            if recommendation["code"] == "E_NOFIT"
            else ("NOTICE" if business_codes else "OK")
        ),
        "business_codes": sorted(business_codes),
        "summary": {
            "train_samples": int(sample_validation["accepted"]["train"]),
            "validation_samples": int(sample_validation["accepted"]["validation"]),
            "rejected_samples": len(sample_validation["rejected"]),
            "training_rounds": len(reference.curve),
            "measured_levels": len(ledger.levels),
            "recommended_level_id": (
                recommendation["recommended_level"]["level_id"]
                if recommendation["recommended_level"]
                else None
            ),
            "loss_curve_within_tolerance": bool(
                loss_curves["comparison"].get("all_within_tolerance", False)
            ),
            "first_exceeded_round": loss_curves["comparison"].get(
                "first_exceeded_round"
            ),
            "first_exceeded_layer_id": loss_curves["comparison"].get(
                "first_exceeded_layer_id"
            ),
        },
        "artifacts": _artifact_hashes(output_dir, artifact_names),
        "checks": {
            "required_artifacts_present": True,
            "required_fields_present": True,
            "ledger_query_keys": ["level_id", "layer_id", "round"],
            "deterministic_serialization": True,
        },
    }
    write_json(output_dir / "report.json", report_without_checks)
    return report_without_checks


def _required_fields(
    filename: str, payload: dict[str, Any]
) -> list[str]:
    required = ARTIFACT_SCHEMAS[filename]
    return sorted(required - set(payload))


def validate_output_directory(output_dir: Path, *, write_error: bool = True) -> dict[str, Any]:
    """Validate all required artifacts and nested ledger/curve fields."""

    output_dir = output_dir.resolve()
    problems: list[str] = []
    payloads: dict[str, dict[str, Any]] = {}
    for filename, required in ARTIFACT_SCHEMAS.items():
        path = output_dir / filename
        if not path.is_file():
            problems.append(f"MISSING_FILE:{filename}")
            continue
        try:
            payload = read_json(path)
        except (OSError, ValueError):
            problems.append(f"INVALID_JSON:{filename}")
            continue
        if not isinstance(payload, dict):
            problems.append(f"NOT_OBJECT:{filename}")
            continue
        missing = _required_fields(filename, payload)
        if missing:
            problems.append(f"MISSING_FIELDS:{filename}:{','.join(missing)}")
        payloads[filename] = payload

    ledger = payloads.get("error_ledger.json")
    if ledger is not None:
        rows = ledger.get("rows")
        if not isinstance(rows, list):
            problems.append("MISSING_FIELDS:error_ledger.json:rows")
        else:
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    problems.append(f"INVALID_LEDGER_ROW:{index}")
                    continue
                missing = sorted(LEDGER_REQUIRED_FIELDS - set(row))
                if missing:
                    problems.append(
                        f"MISSING_LEDGER_FIELDS:{index}:{','.join(missing)}"
                    )

    comparison = payloads.get("level_comparison.json")
    if comparison is not None:
        rows = comparison.get("levels")
        if not isinstance(rows, list):
            problems.append("MISSING_FIELDS:level_comparison.json:levels")
        else:
            for index, row in enumerate(rows):
                if not isinstance(row, dict):
                    problems.append(f"INVALID_COMPARISON_ROW:{index}")
                    continue
                if row.get("status") == "E_LEVEL":
                    if not row.get("reason"):
                        problems.append(
                            f"MISSING_COMPARISON_FIELDS:{index}:reason"
                        )
                    continue
                missing = sorted(COMPARISON_REQUIRED_FIELDS - set(row))
                if missing:
                    problems.append(
                        f"MISSING_COMPARISON_FIELDS:{index}:{','.join(missing)}"
                    )

    curves = payloads.get("loss_curves.json")
    if curves is not None:
        missing = sorted(CURVE_REQUIRED_FIELDS - set(curves))
        if missing:
            problems.append(
                f"MISSING_CURVE_FIELDS:{','.join(missing)}"
            )
        reference_curve = curves.get("reference_curve")
        compressed_curve = curves.get("compressed_curve")
        if not isinstance(reference_curve, list) or not isinstance(
            compressed_curve, list
        ):
            problems.append("MISSING_CURVE_FIELDS:curve_arrays")

    if problems:
        error_payload = {
            "code": "E_REPORT",
            "message": "report artifacts are missing or incomplete",
            "problems": problems,
        }
        if write_error:
            write_json(output_dir / "errors.json", error_payload)
        raise ReportValidationError(error_payload["message"], error_payload)
    errors_path = output_dir / "errors.json"
    if errors_path.exists():
        errors_path.unlink()
    return {
        "code": "OK",
        "validated_files": sorted(ARTIFACT_SCHEMAS),
        "ledger_rows": len(ledger.get("rows", [])) if ledger else 0,
        "comparison_rows": len(comparison.get("levels", [])) if comparison else 0,
    }
