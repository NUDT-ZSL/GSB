"""Configuration loading and validation.

Relative file paths are resolved against the directory containing the
configuration file.  This keeps a run reproducible when it is launched from a
different current working directory.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .errors import config_not_found, invalid_config


@dataclass(frozen=True)
class TrainingConfig:
    config_path: Path
    preference_data_path: Path
    policy_model_path: Path
    reference_model_path: Path
    output_dir: Path
    seed: int
    learning_rate: float
    temperature: float
    batch_size: int
    epochs: int
    holdout_ratio: float
    accuracy_threshold: float
    numerical_tolerance: float
    checkpoint_path: Path
    report_path: Path
    training_records_path: Path

    def as_public_dict(self) -> dict[str, Any]:
        """Serializable values safe to put in reports (no model data)."""

        return {
            "config_path": str(self.config_path),
            "preference_data_path": str(self.preference_data_path),
            "policy_model_path": str(self.policy_model_path),
            "reference_model_path": str(self.reference_model_path),
            "output_dir": str(self.output_dir),
            "seed": self.seed,
            "learning_rate": self.learning_rate,
            "temperature": self.temperature,
            "batch_size": self.batch_size,
            "epochs": self.epochs,
            "holdout_ratio": self.holdout_ratio,
            "accuracy_threshold": self.accuracy_threshold,
            "numerical_tolerance": self.numerical_tolerance,
            "checkpoint_path": str(self.checkpoint_path),
            "report_path": str(self.report_path),
            "training_records_path": str(self.training_records_path),
        }


_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "preference_data_path": (
        "preference_data_path",
        "preference_pairs_path",
        "preferences_path",
        "data_path",
    ),
    "policy_model_path": ("policy_model_path", "policy_path"),
    "reference_model_path": ("reference_model_path", "reference_path"),
    "output_dir": ("output_dir", "output_path"),
    "seed": ("seed", "random_seed"),
    "learning_rate": ("learning_rate", "lr"),
    "temperature": ("temperature", "dpo_temperature", "beta", "dpo_beta"),
    "batch_size": ("batch_size", "batch"),
    "epochs": ("epochs", "num_epochs", "training_epochs"),
    "holdout_ratio": ("holdout_ratio", "validation_ratio"),
    "accuracy_threshold": ("accuracy_threshold", "holdout_accuracy_threshold"),
    "numerical_tolerance": ("numerical_tolerance", "reference_tolerance", "tolerance"),
    "checkpoint_path": ("checkpoint_path",),
    "report_path": ("report_path",),
    "training_records_path": ("training_records_path", "records_path"),
}


def _lookup(raw: Mapping[str, Any], field: str) -> tuple[bool, Any]:
    for key in _FIELD_ALIASES[field]:
        if key in raw:
            return True, raw[key]
    return False, None


def _require(raw: Mapping[str, Any], field: str, missing: list[str]) -> Any:
    present, value = _lookup(raw, field)
    if not present:
        missing.append(field)
        return None
    return value


def _as_int(field: str, value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise invalid_config(f"configuration field '{field}' must be an integer")
    return value


def _as_float(field: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise invalid_config(f"configuration field '{field}' must be a number")
    return float(value)


def _as_path_string(field: str, value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise invalid_config(f"configuration field '{field}' must be a non-empty path string")
    return value


def _resolve_path(raw_path: str, base_dir: Path) -> Path:
    expanded = os.path.expandvars(os.path.expanduser(raw_path.strip()))
    path = Path(expanded)
    if not path.is_absolute():
        path = base_dir / path
    return path.resolve()


def load_config(path: str | os.PathLike[str]) -> TrainingConfig:
    """Load and validate a flat JSON configuration file."""

    config_path = Path(path).expanduser()
    try:
        config_path = config_path.resolve()
    except OSError:
        raise config_not_found(path) from None

    if not config_path.is_file():
        raise config_not_found(config_path)

    try:
        raw_text = config_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise invalid_config(f"cannot read configuration file {config_path}: {exc}") from None

    try:
        raw = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise invalid_config(
            f"configuration JSON is malformed at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        ) from None

    if not isinstance(raw, dict):
        raise invalid_config("configuration root must be a JSON object")

    missing: list[str] = []
    data_raw = _require(raw, "preference_data_path", missing)
    policy_raw = _require(raw, "policy_model_path", missing)
    ref_raw = _require(raw, "reference_model_path", missing)
    seed_raw = _require(raw, "seed", missing)
    lr_raw = _require(raw, "learning_rate", missing)
    temp_raw = _require(raw, "temperature", missing)
    batch_raw = _require(raw, "batch_size", missing)
    epochs_raw = _require(raw, "epochs", missing)
    if missing:
        raise invalid_config(
            "missing required configuration field(s): " + ", ".join(sorted(missing))
        )

    base_dir = config_path.parent
    preference_data_path = _resolve_path(
        _as_path_string("preference_data_path", data_raw), base_dir
    )
    policy_model_path = _resolve_path(
        _as_path_string("policy_model_path", policy_raw), base_dir
    )
    reference_model_path = _resolve_path(
        _as_path_string("reference_model_path", ref_raw), base_dir
    )

    present, output_raw = _lookup(raw, "output_dir")
    if present:
        output_dir = _resolve_path(_as_path_string("output_dir", output_raw), base_dir)
    else:
        output_dir = (config_path.parent / "outputs").resolve()

    present, threshold_raw = _lookup(raw, "accuracy_threshold")
    accuracy_threshold = 0.70 if not present else _as_float("accuracy_threshold", threshold_raw)
    present, holdout_raw = _lookup(raw, "holdout_ratio")
    holdout_ratio = 0.20 if not present else _as_float("holdout_ratio", holdout_raw)
    present, tolerance_raw = _lookup(raw, "numerical_tolerance")
    numerical_tolerance = 1e-8 if not present else _as_float(
        "numerical_tolerance", tolerance_raw
    )

    policy_model_path = policy_model_path.resolve()
    reference_model_path = reference_model_path.resolve()
    seed = _as_int("seed", seed_raw)
    learning_rate = _as_float("learning_rate", lr_raw)
    temperature = _as_float("temperature", temp_raw)
    batch_size = _as_int("batch_size", batch_raw)
    epochs = _as_int("epochs", epochs_raw)

    if seed < 0:
        raise invalid_config("configuration field 'seed' must be a non-negative integer")
    if not (math.isfinite(learning_rate) and learning_rate > 0.0):
        raise invalid_config("configuration field 'learning_rate' must be greater than zero")
    if not (math.isfinite(temperature) and temperature > 0.0):
        raise invalid_config("configuration field 'temperature' must be greater than zero")
    if batch_size < 1:
        raise invalid_config("configuration field 'batch_size' must be at least 1")
    if epochs < 1:
        raise invalid_config("configuration field 'epochs' must be at least 1")
    if not (math.isfinite(holdout_ratio) and 0.0 < holdout_ratio < 1.0):
        raise invalid_config("configuration field 'holdout_ratio' must be between 0 and 1")
    if not (math.isfinite(accuracy_threshold) and 0.0 <= accuracy_threshold <= 1.0):
        raise invalid_config("configuration field 'accuracy_threshold' must be in [0, 1]")
    if not (math.isfinite(numerical_tolerance) and numerical_tolerance >= 0.0):
        raise invalid_config("configuration field 'numerical_tolerance' cannot be negative")

    def output_path(field: str, default_name: str) -> Path:
        present, value = _lookup(raw, field)
        if not present:
            return (output_dir / default_name).resolve()
        return _resolve_path(_as_path_string(field, value), base_dir)

    return TrainingConfig(
        config_path=config_path,
        preference_data_path=preference_data_path,
        policy_model_path=policy_model_path,
        reference_model_path=reference_model_path,
        output_dir=output_dir,
        seed=seed,
        learning_rate=learning_rate,
        temperature=temperature,
        batch_size=batch_size,
        epochs=epochs,
        holdout_ratio=holdout_ratio,
        accuracy_threshold=accuracy_threshold,
        numerical_tolerance=numerical_tolerance,
        checkpoint_path=output_path("checkpoint_path", "checkpoint.npz"),
        report_path=output_path("report_path", "report.json"),
        training_records_path=output_path("training_records_path", "training_records.jsonl"),
    )
