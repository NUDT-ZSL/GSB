"""Configuration loading and validation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .util import read_json


class ConfigError(ValueError):
    """Raised for malformed local configuration files."""


def _require(mapping: dict[str, Any], key: str, context: str) -> Any:
    if key not in mapping:
        raise ConfigError(f"missing '{key}' in {context}")
    return mapping[key]


def load_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    config = read_json(config_path)
    _validate_config(config)
    config["_config_path"] = str(config_path.resolve())
    return config


def _validate_config(config: dict[str, Any]) -> None:
    _require(config, "seed", "config")
    _require(config, "task_id", "config")
    _require(config, "image", "config")
    _require(config, "glossary", "config")
    _require(config, "organ_size_reference", "config")
    _require(config, "species", "config")
    _require(config, "storage", "config")

    image = config["image"]
    for key in ("width", "height", "line_width", "supersample"):
        _require(image, key, "image")
    if int(image["width"]) < 64 or int(image["height"]) < 64:
        raise ConfigError("image dimensions must be at least 64 pixels")
    if int(image["supersample"]) < 1:
        raise ConfigError("image supersample must be positive")

    extraction = config.get("extraction", {})
    for key in (
        "minimum_component_pixels",
        "minimum_secondary_length_px",
        "minimum_branch_confidence",
        "angle_window_px",
    ):
        _require(extraction, key, "extraction")

    generation = config.get("generation", {})
    for key in ("steps", "step_length", "canvas_width", "canvas_height", "padding", "line_width"):
        _require(generation, key, "generation")
    if int(generation["steps"]) < 1 or float(generation["step_length"]) <= 0.0:
        raise ConfigError("generation steps and step_length must be positive")

    verification = config.get("verification", {})
    for key in (
        "review_score_threshold",
        "truth_angle_tolerance_deg",
        "truth_main_distance_tolerance_px",
    ):
        _require(verification, key, "verification")

    species_list = config["species"]
    if not isinstance(species_list, list) or not species_list:
        raise ConfigError("species must be a non-empty list")
    sample_count = int(config.get("sample_count", len(species_list)))
    if sample_count != len(species_list):
        raise ConfigError(
            f"sample_count={sample_count} does not match species entries={len(species_list)}"
        )
    seen: set[str] = set()
    for index, species in enumerate(species_list):
        for key in ("species_id", "species_name", "description", "measurements", "organs", "venation"):
            _require(species, key, f"species[{index}]")
        species_id = str(species["species_id"])
        if species_id in seen:
            raise ConfigError(f"duplicate species_id: {species_id}")
        seen.add(species_id)
        if int(config.get("organs_per_species", len(species["organs"]))) != len(
            species["organs"]
        ):
            raise ConfigError(
                f"organs_per_species does not match organs for {species_id}"
            )
        venation = species["venation"]
        for key in (
            "main_control_points",
            "main_samples",
            "secondary_count",
            "secondary_t",
            "secondary_side",
            "secondary_branch_angles_deg",
            "secondary_length_px",
            "secondary_terminal_curve_deg",
        ):
            _require(venation, key, f"{species_id}.venation")
        if len(venation["main_control_points"]) != 4:
            raise ConfigError(f"{species_id} needs exactly four main control points")
        count = int(venation["secondary_count"])
        for key in (
            "secondary_t",
            "secondary_side",
            "secondary_branch_angles_deg",
            "secondary_length_px",
            "secondary_terminal_curve_deg",
        ):
            if len(venation[key]) != count:
                raise ConfigError(f"{species_id}.venation.{key} must have {count} entries")


def species_by_id(config: dict[str, Any], species_id: str) -> dict[str, Any]:
    for species in config["species"]:
        if species["species_id"] == species_id:
            return species
    raise ConfigError(f"unknown species_id: {species_id}")

