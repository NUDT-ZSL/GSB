from __future__ import annotations

import hashlib
import json

import pytest

from irrigation.config import build_default_config
from irrigation.generator import generate_dataset
from irrigation.pipeline import run_pipeline, verify_results


@pytest.fixture(scope="module")
def pipeline_result():
    config = build_default_config(seed=20240601, days=120)
    return run_pipeline(config)


def test_pipeline_accuracy_coverage_and_reference(pipeline_result):
    summary = pipeline_result["summary"]
    assert summary["overall_pass"] is True
    assert summary["mean_state_map_accuracy"] >= 0.90
    assert summary["mean_demand_accuracy_definite_days"] >= 0.90
    assert summary["mean_posterior_coverage_at_0_5"] >= 0.90
    assert summary["reference_posterior_pass"] is True
    assert summary["anomaly_checks_pass"] is True
    for zone in pipeline_result["zones"].values():
        assert zone["reference_check"]["posterior_max_abs_difference"] <= 1e-8
        assert zone["reference_check"]["decision_mismatch_count"] == 0


def test_anomalies_produce_transition_evidence(pipeline_result):
    checks = pipeline_result["verification"]["anomaly_checks"]
    by_type = {item["type"]: item for item in checks}
    assert by_type["drought"]["checks"]["truth_deficit_fraction"] >= 0.75
    assert by_type["drought"]["checks"]["drought_transition_evidence"] is True
    assert (
        by_type["heavy_rain"]["checks"][
            "precipitation_transition_evidence"
        ]
        is True
    )
    missing = by_type["missing"]["checks"]
    assert missing["all_soil_values_imputed"] is True
    assert missing["imputed_soil_within_bounds"] is True
    assert missing["transitions_with_missing_credibility_warning"] >= 1

    warnings = [
        item
        for zone in pipeline_result["zones"].values()
        for item in zone["transitions"]
        if item["credibility_warning"]["near_missing"]
    ]
    assert warnings
    assert all(item["credibility_warning"]["reason"] for item in warnings)


def test_schedule_is_priority_sorted_and_has_water_totals(pipeline_result):
    schedule = pipeline_result["schedule"]
    config = build_default_config(seed=20240601, days=120)
    areas = {zone["zone_id"]: zone["area_ha"] for zone in config["zones"]}
    assert len(schedule["items"]) == 4
    scores = [item["priority_score"] for item in schedule["items"]]
    assert scores == sorted(scores, reverse=True)
    assert schedule["totals"]["recommended_volume_m3"] >= 0.0
    for item in schedule["items"]:
        assert item["priority"] >= 1
        assert item["priority_reason"]
        assert item["recommended_volume_m3"] == pytest.approx(
            item["recommended_net_mm"] * areas[item["zone_id"]] * 10.0
        )


def test_decision_audit_traces_truth_and_parameter_drift(pipeline_result):
    for zone in pipeline_result["zones"].values():
        audit = zone["decisions"]["audit"]
        assert audit["parameter_audit"]["interpretation"]
        assert len(audit["daily"]) == 120
        assert all(item["decision_origin"] for item in audit["daily"])
        assert all(item["truth_state_label"] for item in audit["daily"])


def test_persisted_results_are_reproducible_and_verifiable(tmp_path):
    config = build_default_config(seed=99, days=90)
    first = tmp_path / "first"
    second = tmp_path / "second"
    dataset = generate_dataset(config)
    run_pipeline(config, results_dir=first, dataset=dataset)
    run_pipeline(config, results_dir=second)

    names = sorted(path.name for path in first.glob("*") if path.is_file())
    assert names == sorted(
        path.name for path in second.glob("*") if path.is_file()
    )
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name

    manifest = json.loads((first / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest["files"].items():
        payload = (first / name).read_bytes()
        assert hashlib.sha256(payload).hexdigest() == digest

    verification = verify_results(first)
    assert verification["all_reference_checks_pass"] is True
