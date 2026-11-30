from __future__ import annotations

import copy
import math
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Mapping, Sequence

import numpy as np

from .assets import TaskAssets
from .compression import CompressedRound, compress_round, validate_compression_configuration
from .errors import ConfigurationError
from .model import PARAMETER_ORDER, copy_parameters, sgd_step, validation_loss


DEFAULT_BLOCK_SIZE = 16
DEFAULT_BITWIDTHS = (2, 4, 8)
DEFAULT_SPARSITY_RATES = (0.0, 0.5, 0.9)
DEFAULT_MAX_LOSS_DEVIATION = 0.02
DEFAULT_FINAL_LOSS_DEVIATION = 0.02
MAX_CONFIGURATIONS = 64


@dataclass(frozen=True)
class CompressionChoice:
    bitwidth: int
    sparsity_rate: float

    @property
    def config_id(self) -> str:
        return f"b{self.bitwidth}_s{self.sparsity_rate:.2f}"

    def to_dict(self) -> dict[str, object]:
        return {
            "config_id": self.config_id,
            "bitwidth": self.bitwidth,
            "sparsity_rate": self.sparsity_rate,
        }


@dataclass(frozen=True)
class RunSettings:
    model_spec_path: Path
    manifest_path: Path
    dataset_path: Path
    block_size: int
    configurations: tuple[CompressionChoice, ...]
    rounds: int | None
    seed: int | None
    max_loss_deviation: float
    final_loss_deviation: float
    include_block_values: bool

    def to_dict(self) -> dict[str, object]:
        return {
            "model_spec_path": str(self.model_spec_path),
            "manifest_path": str(self.manifest_path),
            "dataset_path": str(self.dataset_path),
            "block_size": self.block_size,
            "configurations": [choice.to_dict() for choice in self.configurations],
            "rounds": self.rounds,
            "seed": self.seed,
            "convergence_tolerance": {
                "max_loss_deviation": self.max_loss_deviation,
                "final_loss_deviation": self.final_loss_deviation,
            },
            "include_block_values": self.include_block_values,
        }


ProgressCallback = Callable[[dict[str, object], dict[str, object]], None]
CancelCheck = Callable[[], bool]


def _positive_int(value: object, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigurationError(f"{field} must be a positive integer")
    return value


def _optional_positive_int(value: object, field: str) -> int | None:
    if value is None:
        return None
    return _positive_int(value, field)


def _number(value: object, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigurationError(f"{field} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ConfigurationError(f"{field} must be a finite number")
    return result


def _resolve_path(value: object, field: str, base_dir: Path) -> Path:
    if value is None:
        raise ConfigurationError(f"{field} is required")
    if not isinstance(value, str) or not value:
        raise ConfigurationError(f"{field} must be a non-empty path string")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def normalize_settings(
    request: Mapping[str, object],
    *,
    base_dir: Path,
    available_rounds: int | None = None,
) -> RunSettings:
    if not isinstance(request, Mapping):
        raise ConfigurationError("request body must be a JSON object")

    model_spec_path = _resolve_path(
        request.get("model_spec_path", "assets/model_spec.json"),
        "model_spec_path",
        base_dir,
    )
    manifest_path = _resolve_path(
        request.get("manifest_path", "assets/gradients_manifest.json"),
        "manifest_path",
        base_dir,
    )
    dataset_path = _resolve_path(
        request.get("dataset_path", "assets/dataset.npz"),
        "dataset_path",
        base_dir,
    )
    for field, path in (
        ("model_spec_path", model_spec_path),
        ("manifest_path", manifest_path),
        ("dataset_path", dataset_path),
    ):
        if not path.is_file():
            raise ConfigurationError(f"{field} does not exist: {path}")

    block_size = _positive_int(request.get("block_size", DEFAULT_BLOCK_SIZE), "block_size")
    if block_size > 1_000_000:
        raise ConfigurationError("block_size must not exceed 1000000")

    raw_configs = request.get("configurations")
    choices: list[CompressionChoice] = []
    if raw_configs is not None:
        if not isinstance(raw_configs, list) or not raw_configs:
            raise ConfigurationError("configurations must be a non-empty list")
        for index, raw_config in enumerate(raw_configs):
            if not isinstance(raw_config, Mapping):
                raise ConfigurationError(f"configurations[{index}] must be an object")
            bitwidth = raw_config.get(
                "bitwidth", raw_config.get("bit_width", raw_config.get("bits"))
            )
            sparsity = raw_config.get(
                "sparsity_rate", raw_config.get("sparsity")
            )
            if bitwidth is None or sparsity is None:
                raise ConfigurationError(
                    f"configurations[{index}] must include bitwidth and sparsity_rate"
                )
            bitwidth_int = _positive_int(bitwidth, f"configurations[{index}].bitwidth")
            sparsity_float = _number(
                sparsity, f"configurations[{index}].sparsity_rate"
            )
            validate_compression_configuration(bitwidth_int, sparsity_float)
            choices.append(
                CompressionChoice(
                    bitwidth=bitwidth_int,
                    sparsity_rate=sparsity_float,
                )
            )
    else:
        raw_bitwidths = request.get("bitwidths", list(DEFAULT_BITWIDTHS))
        raw_sparsities = request.get(
            "sparsity_rates", list(DEFAULT_SPARSITY_RATES)
        )
        if not isinstance(raw_bitwidths, list) or not raw_bitwidths:
            raise ConfigurationError("bitwidths must be a non-empty list")
        if not isinstance(raw_sparsities, list) or not raw_sparsities:
            raise ConfigurationError("sparsity_rates must be a non-empty list")
        bitwidths = [
            _positive_int(value, f"bitwidths[{index}]")
            for index, value in enumerate(raw_bitwidths)
        ]
        sparsities = [
            _number(value, f"sparsity_rates[{index}]")
            for index, value in enumerate(raw_sparsities)
        ]
        for bitwidth in bitwidths:
            for sparsity in sparsities:
                validate_compression_configuration(bitwidth, sparsity)
        choices = [
            CompressionChoice(bitwidth=bitwidth, sparsity_rate=sparsity)
            for bitwidth in bitwidths
            for sparsity in sparsities
        ]

    deduplicated: list[CompressionChoice] = []
    seen: set[tuple[int, float]] = set()
    for choice in choices:
        key = (choice.bitwidth, choice.sparsity_rate)
        if key not in seen:
            seen.add(key)
            deduplicated.append(choice)
    if not deduplicated:
        raise ConfigurationError("at least one configuration is required")
    if len(deduplicated) > MAX_CONFIGURATIONS:
        raise ConfigurationError(
            f"at most {MAX_CONFIGURATIONS} configurations can be measured per job"
        )

    rounds = _optional_positive_int(request.get("rounds"), "rounds")
    if available_rounds is not None and rounds is not None and rounds > available_rounds:
        raise ConfigurationError(
            f"requested {rounds} rounds but only {available_rounds} are available"
        )

    seed_value = request.get("seed")
    if seed_value is None:
        seed = None
    elif isinstance(seed_value, bool) or not isinstance(seed_value, int):
        raise ConfigurationError("seed must be an integer")
    else:
        seed = seed_value

    tolerance = request.get("convergence_tolerance", {})
    if isinstance(tolerance, Mapping):
        max_deviation = _number(
            tolerance.get("max_loss_deviation", DEFAULT_MAX_LOSS_DEVIATION),
            "convergence_tolerance.max_loss_deviation",
        )
        final_deviation = _number(
            tolerance.get("final_loss_deviation", DEFAULT_FINAL_LOSS_DEVIATION),
            "convergence_tolerance.final_loss_deviation",
        )
    else:
        max_deviation = _number(tolerance, "convergence_tolerance")
        final_deviation = max_deviation
    if max_deviation < 0.0 or final_deviation < 0.0:
        raise ConfigurationError("convergence tolerance values must be non-negative")

    include_block_values = request.get("include_block_values", True)
    if not isinstance(include_block_values, bool):
        raise ConfigurationError("include_block_values must be a boolean")

    return RunSettings(
        model_spec_path=model_spec_path,
        manifest_path=manifest_path,
        dataset_path=dataset_path,
        block_size=block_size,
        configurations=tuple(deduplicated),
        rounds=rounds,
        seed=seed,
        max_loss_deviation=max_deviation,
        final_loss_deviation=final_deviation,
        include_block_values=include_block_values,
    )


def _loss_summary(
    deviations: Sequence[float],
    max_tolerance: float,
    final_tolerance: float,
) -> dict[str, object]:
    if not deviations:
        return {
            "max_abs_deviation": None,
            "final_abs_deviation": None,
            "max_signed_deviation": None,
            "final_signed_deviation": None,
            "meets_tolerance": False,
            "tolerance": {
                "max_loss_deviation": max_tolerance,
                "final_loss_deviation": final_tolerance,
            },
        }
    max_abs = max(abs(value) for value in deviations)
    final_abs = abs(deviations[-1])
    return {
        "max_abs_deviation": float(max_abs),
        "final_abs_deviation": float(final_abs),
        "max_signed_deviation": float(
            max(deviations, key=lambda value: abs(value))
        ),
        "final_signed_deviation": float(deviations[-1]),
        "meets_tolerance": bool(
            max_abs <= max_tolerance and final_abs <= final_tolerance
        ),
        "tolerance": {
            "max_loss_deviation": max_tolerance,
            "final_loss_deviation": final_tolerance,
        },
    }


def _gradient_probe(
    original: Mapping[str, np.ndarray],
    reconstructed: Mapping[str, np.ndarray],
) -> dict[str, float | int]:
    squared_error = 0.0
    squared_original = 0.0
    maximum = 0.0
    count = 0
    for parameter in PARAMETER_ORDER:
        error = (
            np.asarray(reconstructed[parameter], dtype=np.float64)
            - np.asarray(original[parameter], dtype=np.float64)
        )
        squared_error += float(np.dot(error.reshape(-1), error.reshape(-1)))
        original_flat = np.asarray(original[parameter], dtype=np.float64).reshape(-1)
        squared_original += float(np.dot(original_flat, original_flat))
        maximum = max(maximum, float(np.max(np.abs(error))))
        count += int(error.size)
    relative = (
        math.sqrt(squared_error / squared_original)
        if squared_original > 0.0
        else (0.0 if squared_error == 0.0 else None)
    )
    return {
        "squared_error": squared_error,
        "squared_original": squared_original,
        "max_abs_error": maximum,
        "element_count": count,
        "relative_error": relative,
    }


def _aggregate_gradient_error(
    probes: Sequence[Mapping[str, float | int]],
) -> dict[str, object]:
    if not probes:
        return {
            "element_count": 0,
            "mse": None,
            "max_abs_error": None,
            "relative_error": None,
        }
    count = sum(int(probe["element_count"]) for probe in probes)
    squared_error = sum(float(probe["squared_error"]) for probe in probes)
    squared_original = sum(float(probe["squared_original"]) for probe in probes)
    maximum = max(float(probe["max_abs_error"]) for probe in probes)
    relative = (
        math.sqrt(squared_error / squared_original)
        if squared_original > 0.0
        else (0.0 if squared_error == 0.0 else None)
    )
    return {
        "element_count": count,
        "mse": float(squared_error / count) if count else None,
        "max_abs_error": maximum,
        "relative_error": relative,
    }


class AccountingEngine:
    def __init__(self, assets: TaskAssets, settings: RunSettings) -> None:
        self.assets = assets
        self.settings = settings
        self.rounds = (
            assets.rounds
            if settings.rounds is None
            else assets.rounds[: settings.rounds]
        )

    def _skeleton(self) -> dict[str, object]:
        return {
            "schema_version": "1.0",
            "completion_status": "running",
            "input": {
                "seed": self.assets.seed,
                "model_spec": str(self.assets.model_spec_path),
                "gradient_manifest": str(self.assets.manifest_path),
                "dataset": str(self.assets.dataset_path),
                "model_name": self.assets.model_spec.get("name"),
                "parameter_order": list(PARAMETER_ORDER),
                "node_ids": list(self.assets.node_ids),
                "available_rounds": len(self.assets.rounds),
                "measured_rounds": len(self.rounds),
            },
            "configuration": {
                "block_size": self.settings.block_size,
                "selected_configurations": [
                    choice.to_dict() for choice in self.settings.configurations
                ],
                "include_block_values": self.settings.include_block_values,
                "convergence_tolerance": {
                    "max_loss_deviation": self.settings.max_loss_deviation,
                    "final_loss_deviation": self.settings.final_loss_deviation,
                },
                "training": {
                    "optimizer": "deterministic_sgd",
                    "learning_rate": self.assets.learning_rate,
                    "validation_loss": "mean softmax cross entropy after each round's "
                    "parameter update",
                },
            },
            "baseline": {
                "description": "uncompressed float gradient replay",
                "rounds": [],
                "final_validation_loss": None,
            },
            "feasible_configurations": [],
            "configurations": [],
            "recommendation": {
                "status": "pending",
                "feasible": None,
                "config_id": None,
                "compressed_bytes": None,
                "reason": "measurements are still running",
            },
            "progress": {
                "phase": "starting",
                "configs_completed": 0,
                "configs_total": len(self.settings.configurations),
                "rounds_completed": 0,
                "rounds_total": len(self.rounds),
            },
        }

    def run(
        self,
        *,
        should_cancel: CancelCheck,
        progress_callback: ProgressCallback | None = None,
    ) -> dict[str, object]:
        report = self._skeleton()
        baseline = report["baseline"]
        assert isinstance(baseline, dict)

        baseline_model = copy_parameters(self.assets.parameters)
        baseline_rounds: list[dict[str, object]] = baseline["rounds"]
        report["progress"]["phase"] = "baseline"
        cancelled = False

        for gradient_round in self.rounds:
            if should_cancel():
                cancelled = True
                break
            baseline_model = sgd_step(
                baseline_model,
                gradient_round.gradients,
                self.assets.learning_rate,
            )
            loss = validation_loss(
                baseline_model,
                self.assets.validation_images,
                self.assets.validation_labels,
            )
            baseline_rounds.append(
                {
                    "round_index": gradient_round.round_index,
                    "validation_loss": float(loss),
                }
            )
            report["progress"]["rounds_completed"] = len(baseline_rounds)
            baseline["final_validation_loss"] = float(loss)
            self._publish(report, progress_callback)

        baseline_losses = [
            float(round_result["validation_loss"])
            for round_result in baseline_rounds
        ]

        for config_index, choice in enumerate(self.settings.configurations):
            if cancelled or should_cancel():
                cancelled = True
                break
            config_report: dict[str, object] = {
                **choice.to_dict(),
                "measurement_complete": False,
                "cancelled_after_round": None,
                "rounds": [],
                "communication_totals": None,
                "gradient_error": None,
                "loss": None,
                "meets_tolerance": False,
            }
            configurations = report["configurations"]
            assert isinstance(configurations, list)
            configurations.append(config_report)
            report["progress"]["phase"] = "training"
            report["progress"]["current_config_id"] = choice.config_id
            self._publish(report, progress_callback)

            compressed_model = copy_parameters(self.assets.parameters)
            config_rounds: list[dict[str, object]] = config_report["rounds"]
            loss_deviations: list[float] = []
            probes: list[Mapping[str, float | int]] = []
            transmitted_bytes_total = 0
            uncompressed_bytes_total = 0
            transmitted_bits_total = 0
            retained_elements_total = 0
            zeroed_elements_total = 0
            round_accounting: list[dict[str, object]] = []

            for round_position, gradient_round in enumerate(self.rounds):
                if should_cancel():
                    cancelled = True
                    config_report["cancelled_after_round"] = (
                        config_rounds[-1]["round_index"] if config_rounds else 0
                    )
                    break
                compressed = compress_round(
                    gradient_round.gradients,
                    gradient_round.segments,
                    bitwidth=choice.bitwidth,
                    sparsity_rate=choice.sparsity_rate,
                    block_size=self.settings.block_size,
                    float_bytes=self.assets.float_bytes,
                    include_block_values=self.settings.include_block_values,
                )
                compressed_model = sgd_step(
                    compressed_model,
                    compressed.dequantized_gradients,
                    self.assets.learning_rate,
                )
                compressed_loss = validation_loss(
                    compressed_model,
                    self.assets.validation_images,
                    self.assets.validation_labels,
                )
                baseline_loss = baseline_losses[round_position]
                deviation = float(compressed_loss - baseline_loss)
                loss_deviations.append(deviation)
                probe = _gradient_probe(
                    gradient_round.gradients,
                    compressed.dequantized_gradients,
                )
                probes.append(probe)
                totals = compressed.report["totals"]
                assert isinstance(totals, dict)
                error = totals["error"]
                assert isinstance(error, dict)
                round_result = {
                    "round_index": gradient_round.round_index,
                    "validation_loss": float(compressed_loss),
                    "baseline_validation_loss": float(baseline_loss),
                    "loss_deviation": deviation,
                    "abs_loss_deviation": abs(deviation),
                    "gradient_error": {
                        "mse": float(error["mse"]),
                        "max_abs_error": float(error["max_abs_error"]),
                        "relative_error": error["relative_error"],
                        "zeroed_sparse_elements": int(totals["zeroed_elements"]),
                    },
                    "communication": {
                        "transmitted_bits": int(totals["transmitted_bits"]),
                        "transmitted_bytes": int(totals["transmitted_bytes"]),
                        "uncompressed_bytes": int(totals["uncompressed_bytes"]),
                        "compression_ratio": totals["compression_ratio"],
                    },
                    "compression": compressed.report,
                }
                config_rounds.append(round_result)
                round_accounting.append(
                    {
                        "round_index": gradient_round.round_index,
                        "transmitted_bytes": int(totals["transmitted_bytes"]),
                    }
                )
                transmitted_bytes_total += int(totals["transmitted_bytes"])
                uncompressed_bytes_total += int(totals["uncompressed_bytes"])
                transmitted_bits_total += int(totals["transmitted_bits"])
                retained_elements_total += int(totals["retained_elements"])
                zeroed_elements_total += int(totals["zeroed_elements"])
                report["progress"]["rounds_completed"] = len(config_rounds)
                self._publish(report, progress_callback)

            if len(config_rounds) == len(self.rounds):
                config_report["measurement_complete"] = True
                loss_summary = _loss_summary(
                    loss_deviations,
                    self.settings.max_loss_deviation,
                    self.settings.final_loss_deviation,
                )
                config_report["loss"] = loss_summary
                if config_rounds:
                    loss_summary["candidate_final_validation_loss"] = float(
                        config_rounds[-1]["validation_loss"]
                    )
                    loss_summary["baseline_final_validation_loss"] = float(
                        config_rounds[-1]["baseline_validation_loss"]
                    )
                loss_summary["round_abs_deviations"] = [
                    float(round_result["abs_loss_deviation"])
                    for round_result in config_rounds
                ]
                config_report["meets_tolerance"] = bool(
                    loss_summary["meets_tolerance"]
                )
                config_report["gradient_error"] = _aggregate_gradient_error(probes)
                config_report["communication_totals"] = {
                    "transmitted_bits": transmitted_bits_total,
                    "transmitted_bytes": transmitted_bytes_total,
                    "uncompressed_bytes": uncompressed_bytes_total,
                    "compression_ratio": (
                        float(uncompressed_bytes_total) / float(transmitted_bytes_total)
                        if transmitted_bytes_total
                        else None
                    ),
                    "retained_elements": retained_elements_total,
                    "zeroed_elements": zeroed_elements_total,
                    "rounds": round_accounting,
                }
                report["progress"]["configs_completed"] = (
                    int(report["progress"]["configs_completed"]) + 1
                )
                self._publish(report, progress_callback)
            else:
                config_report["cancelled_after_round"] = (
                    config_rounds[-1]["round_index"] if config_rounds else 0
                )
                self._publish(report, progress_callback)
                break

        if cancelled:
            self._finish_cancelled(report)
        else:
            self._finish_completed(report)
        return report

    def _finish_cancelled(self, report: dict[str, object]) -> None:
        report["completion_status"] = "cancelled"
        report["feasible_configurations"] = [
            {
                "config_id": config["config_id"],
                "compressed_bytes": config["communication_totals"]["transmitted_bytes"],
            }
            for config in report["configurations"]
            if isinstance(config, dict)
            and config.get("measurement_complete")
            and config.get("meets_tolerance")
        ]
        report["recommendation"] = {
            "status": "cancelled",
            "feasible": None,
            "config_id": None,
            "compressed_bytes": None,
            "reason": "the job was cancelled before the configuration sweep completed",
        }
        progress = report["progress"]
        assert isinstance(progress, dict)
        progress["phase"] = "cancelled"

    def _finish_completed(self, report: dict[str, object]) -> None:
        report["completion_status"] = "completed"
        configurations = report["configurations"]
        assert isinstance(configurations, list)
        complete = [
            config
            for config in configurations
            if isinstance(config, dict) and config.get("measurement_complete")
        ]
        feasible = [config for config in complete if config.get("meets_tolerance")]
        report["feasible_configurations"] = [
            {
                "config_id": config["config_id"],
                "compressed_bytes": config["communication_totals"]["transmitted_bytes"],
            }
            for config in feasible
        ]
        if not feasible:
            report["recommendation"] = {
                "status": "no_feasible_configuration",
                "feasible": False,
                "config_id": None,
                "bitwidth": None,
                "sparsity_rate": None,
                "compressed_bytes": None,
                "reason": "no measured configuration satisfies the convergence tolerance",
            }
        else:
            recommended = min(
                feasible,
                key=lambda config: (
                    int(config["communication_totals"]["transmitted_bytes"]),
                    -int(config["bitwidth"]),
                    float(config["sparsity_rate"]),
                    str(config["config_id"]),
                ),
            )
            totals = recommended["communication_totals"]
            assert isinstance(totals, dict)
            report["recommendation"] = {
                "status": "recommended",
                "feasible": True,
                "config_id": recommended["config_id"],
                "bitwidth": recommended["bitwidth"],
                "sparsity_rate": recommended["sparsity_rate"],
                "compressed_bytes": int(totals["transmitted_bytes"]),
                "reason": "minimum compressed byte count among feasible configurations; "
                "ties prefer a larger bitwidth, then lower sparsity",
            }
        progress = report["progress"]
        assert isinstance(progress, dict)
        progress["phase"] = "completed"
        progress["rounds_completed"] = len(self.rounds)

    @staticmethod
    def _publish(
        report: dict[str, object],
        callback: ProgressCallback | None,
    ) -> None:
        if callback is None:
            return
        snapshot = copy.deepcopy(report)
        progress = copy.deepcopy(report["progress"])
        callback(snapshot, progress)
