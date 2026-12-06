from __future__ import annotations

import copy
import json
from pathlib import Path

from battery_lab.db import PROJECT_ROOT, load_config
from battery_lab.features import (
    FEATURE_NAMES,
    build_normalizers,
    extract_features,
    normalize_features,
)
from battery_lab.sample_generator import generate_samples


def _load_batches() -> list[dict]:
    with (PROJECT_ROOT / "data" / "samples" / "batches.json").open("r", encoding="utf-8") as handle:
        return json.load(handle)["batches"]


def test_sample_generator_is_byte_deterministic(tmp_path: Path) -> None:
    first = generate_samples(tmp_path / "first", seed=12345)
    second = generate_samples(tmp_path / "second", seed=12345)
    for name in first:
        assert first[name].read_bytes() == second[name].read_bytes()


def test_curve_feature_extraction_matches_seeded_pattern() -> None:
    config = load_config()
    batch = next(item for item in _load_batches() if item["batch_id"] == "B-2026-003")
    result = extract_features(batch["chemistry"], batch["curve_summary"], config["chemistry_profiles"])

    assert result["cycle_range"] == [1, 610]
    assert abs(result["features"]["platform_voltage_offset_mv"] + 81.75) < 5.0
    assert 1.2 < result["features"]["resistance_rise_rate_mohm_per_100_cycles"] < 1.6
    assert result["features"]["abnormal_spike_frequency_per_100_cycles"] >= 5.0
    assert 6.8 < result["features"]["temperature_rise_rate_c_per_cycle"] < 8.2
    assert all(result["availability"][name]["available"] for name in FEATURE_NAMES)


def test_time_axis_scaling_does_not_change_feature_vector() -> None:
    config = load_config()
    original = next(item for item in _load_batches() if item["batch_id"] == "B-2026-004")
    scaled = copy.deepcopy(original)
    for curve in scaled["curve_summary"]["discharge_curves"]:
        curve["elapsed_s"] = [float(value) * 7.5 for value in curve["elapsed_s"]]

    original_result = extract_features(
        original["chemistry"], original["curve_summary"], config["chemistry_profiles"]
    )
    scaled_result = extract_features(
        scaled["chemistry"], scaled["curve_summary"], config["chemistry_profiles"]
    )

    for name in FEATURE_NAMES:
        original_value = original_result["features"][name]
        scaled_value = scaled_result["features"][name]
        assert original_value is not None and scaled_value is not None
        assert abs(original_value - scaled_value) < 1e-7


def test_chemistry_robust_normalization_uses_median_and_iqr() -> None:
    with (PROJECT_ROOT / "data" / "samples" / "history.json").open("r", encoding="utf-8") as handle:
        history = json.load(handle)["history"]
    config = load_config()
    normalizers = build_normalizers(history)
    batch = next(item for item in _load_batches() if item["batch_id"] == "B-2026-003")
    extracted = extract_features(
        batch["chemistry"], batch["curve_summary"], config["chemistry_profiles"]
    )
    normalized = normalize_features(batch["chemistry"], extracted["features"], normalizers)

    nmc = normalizers["NMC"]
    assert nmc["platform_voltage_offset_mv"]["fallback"] in (
        "median_iqr",
        "median_absolute_deviation",
    )
    assert nmc["platform_voltage_offset_mv"]["sample_count"] > 0
    assert nmc["platform_voltage_offset_mv"]["scale"] > 0
    assert all(
        normalized["normalized"][name] is not None
        and normalized["values"][name]["raw"] is not None
        for name in FEATURE_NAMES
    )

    expected = (
        extracted["features"]["platform_voltage_offset_mv"]
        - nmc["platform_voltage_offset_mv"]["median"]
    ) / nmc["platform_voltage_offset_mv"]["scale"]
    assert abs(normalized["normalized"]["platform_voltage_offset_mv"] - expected) < 1e-9


def test_feature_extraction_handles_missing_temperature_and_one_cycle() -> None:
    config = load_config()
    batches = _load_batches()
    no_temperature = next(item for item in batches if item["batch_id"] == "B-2026-020")
    one_cycle = next(item for item in batches if item["batch_id"] == "B-2026-022")

    no_temp_result = extract_features(
        no_temperature["chemistry"],
        no_temperature["curve_summary"],
        config["chemistry_profiles"],
    )
    assert no_temp_result["features"]["temperature_rise_rate_c_per_cycle"] is None
    assert (
        no_temp_result["availability"]["temperature_rise_rate_c_per_cycle"]["reason"]
        == "missing_temperature_observations"
    )

    short_result = extract_features(
        one_cycle["chemistry"], one_cycle["curve_summary"], config["chemistry_profiles"]
    )
    assert short_result["features"]["platform_voltage_offset_mv"] is None
    assert (
        short_result["availability"]["platform_voltage_offset_mv"]["reason"]
        == "insufficient_cycles_for_platform_stability"
    )
