"""Configuration loading and validation."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import MilkQcError, fail


@dataclass(frozen=True)
class Markers:
    all_masked: str
    empty_segment: str

    def to_dict(self) -> dict[str, str]:
        return {
            "all_masked": self.all_masked,
            "empty_segment": self.empty_segment,
        }


@dataclass(frozen=True)
class PipelineConfig:
    source_path: Path
    input_path: Path
    output_dir: Path
    seed: int
    anomaly_threshold: float
    relative_error_threshold: float
    consistency_tolerance: float
    markers: Markers
    recheck_on_empty_segment: bool
    recheck_on_all_masked: bool
    long_segment_length: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_path": str(self.source_path),
            "input_path": str(self.input_path),
            "output_dir": str(self.output_dir),
            "seed": self.seed,
            "anomaly_threshold": self.anomaly_threshold,
            "relative_error_threshold": self.relative_error_threshold,
            "consistency_tolerance": self.consistency_tolerance,
            "markers": self.markers.to_dict(),
            "recheck_on_empty_segment": self.recheck_on_empty_segment,
            "recheck_on_all_masked": self.recheck_on_all_masked,
            "long_segment_length": self.long_segment_length,
        }


def _config_error(message: str, *, field_name: str | None = None) -> None:
    fail("MILK-QA-3001", message, field_name=field_name)


def _require_mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        _config_error(f"configuration field '{name}' must be an object", field_name=name)
    return value


def _require_string(value: Any, name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _config_error(f"configuration field '{name}' must be a non-empty string", field_name=name)
    return value


def _require_bool(value: Any, name: str) -> bool:
    if not isinstance(value, bool):
        _config_error(f"configuration field '{name}' must be a boolean", field_name=name)
    return value


def _require_finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        _config_error(f"configuration field '{name}' must be a number", field_name=name)
    number = float(value)
    if not math.isfinite(number):
        _config_error(f"configuration field '{name}' must be finite", field_name=name)
    return number


def _require_positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        _config_error(f"configuration field '{name}' must be a positive integer", field_name=name)
    return value


def _resolve_config_path(base_dir: Path, value: str) -> Path:
    path = Path(value)
    resolved = path if path.is_absolute() else base_dir / path
    return resolved.resolve()


def load_config(path: str | Path) -> PipelineConfig:
    config_path = Path(path).expanduser().resolve()
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        _config_error(f"configuration file not found: {config_path}", field_name="config")
    except OSError as exc:
        _config_error(f"cannot read configuration file: {exc}", field_name="config")
    except json.JSONDecodeError as exc:
        _config_error(f"configuration file is not valid JSON: {exc}", field_name="config")

    root = _require_mapping(raw, "root")
    schema_version = root.get("schema_version", "1.0")
    if schema_version != "1.0":
        _config_error(
            f"unsupported configuration schema_version: {schema_version!r}",
            field_name="schema_version",
        )

    base_dir = config_path.parent
    input_path = _resolve_config_path(
        base_dir, _require_string(root.get("input_path"), "input_path")
    )
    output_dir = _resolve_config_path(
        base_dir, _require_string(root.get("output_dir"), "output_dir")
    )

    seed = root.get("seed")
    if isinstance(seed, bool) or not isinstance(seed, int):
        _config_error("configuration field 'seed' must be an integer", field_name="seed")

    marker_config = _require_mapping(root.get("markers"), "markers")
    all_masked_marker = _require_string(marker_config.get("all_masked"), "markers.all_masked")
    empty_segment_marker = _require_string(
        marker_config.get("empty_segment"), "markers.empty_segment"
    )
    markers = Markers(all_masked=all_masked_marker, empty_segment=empty_segment_marker)
    if markers.all_masked == markers.empty_segment:
        _config_error(
            "markers.all_masked and markers.empty_segment must be distinct",
            field_name="markers",
        )

    anomaly_threshold = _require_finite_number(
        root.get("anomaly_threshold"), "anomaly_threshold"
    )
    relative_error_threshold = _require_finite_number(
        root.get("relative_error_threshold"), "relative_error_threshold"
    )
    if relative_error_threshold <= 0:
        _config_error(
            "configuration field 'relative_error_threshold' must be greater than zero",
            field_name="relative_error_threshold",
        )

    consistency_tolerance = _require_finite_number(
        root.get("consistency_tolerance"), "consistency_tolerance"
    )
    if consistency_tolerance <= 0:
        _config_error(
            "configuration field 'consistency_tolerance' must be greater than zero",
            field_name="consistency_tolerance",
        )

    recheck_on_empty_segment = _require_bool(
        root.get("recheck_on_empty_segment", True), "recheck_on_empty_segment"
    )
    recheck_on_all_masked = _require_bool(
        root.get("recheck_on_all_masked", True), "recheck_on_all_masked"
    )

    generation = root.get("generation", {})
    if not isinstance(generation, dict):
        _config_error(
            "configuration field 'generation' must be an object", field_name="generation"
        )
    long_segment_length = _require_positive_int(
        generation.get("long_segment_length", 16384), "generation.long_segment_length"
    )

    return PipelineConfig(
        source_path=config_path,
        input_path=input_path,
        output_dir=output_dir,
        seed=seed,
        anomaly_threshold=anomaly_threshold,
        relative_error_threshold=relative_error_threshold,
        consistency_tolerance=consistency_tolerance,
        markers=markers,
        recheck_on_empty_segment=recheck_on_empty_segment,
        recheck_on_all_masked=recheck_on_all_masked,
        long_segment_length=long_segment_length,
    )


__all__ = ["Markers", "PipelineConfig", "load_config", "MilkQcError"]
