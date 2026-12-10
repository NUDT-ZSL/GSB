from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from component_quality.audit import compare_inference
from component_quality.engine import InferenceConfig, infer_components, validate_inference_invariants
from component_quality.ledger import prepare_ledger, sanitize_record
from component_quality.model import load_monolithic_checkpoint
from component_quality.reference import reference_inference, stepwise_spot_check
from component_quality.shards import compare_checkpoint_views, load_archive
from component_quality.synthetic import ScenarioSpec, generate_scenario, write_sharded_archive


@pytest.fixture(scope="module")
def demo(tmp_path_factory: pytest.TempPathFactory) -> dict:
    directory = tmp_path_factory.mktemp("component-quality-demo")
    spec = ScenarioSpec(
        name="demo",
        component_count=40,
        length_min=32,
        length_max=384,
        valid_ratio_low=0.04,
        valid_ratio_high=0.32,
        duplicate_rate=0.20,
        wrong_position_rate=0.12,
        seed=20261231,
        high_padding=True,
        boundary_cases=True,
        batch_sizes=(1, 3, 5, 7, 24),
    )
    generated = generate_scenario(directory / "case", spec)
    ledger = prepare_ledger(generated["ledger"], generated["records"])
    archive = load_archive(generated["archive"])
    checkpoint = load_monolithic_checkpoint(generated["monolithic_checkpoint"])
    reference = reference_inference(ledger, checkpoint)
    return {
        "directory": directory,
        "generated": generated,
        "ledger": ledger,
        "archive": archive,
        "checkpoint": checkpoint,
        "reference": reference,
    }


def test_ledger_deduplicates_and_uses_authoritative_position(demo: dict) -> None:
    generated = demo["generated"]
    ledger = demo["ledger"]
    assert ledger.unique_count == generated["component_count"]
    assert len(ledger.duplicate_reports) > 0
    assert not ledger.missing_components
    for duplicate in ledger.duplicate_reports:
        entry = ledger.entries[duplicate["component_id"]]
        assert duplicate["position"] == entry.position
        assert duplicate["position_key"] == entry.key
        assert duplicate["report_count"] >= 2
    corrections = [
        issue
        for issue in ledger.issues
        if issue["code"] == "record_position_corrected"
    ]
    assert corrections
    for component_id in ledger.order:
        record = ledger.canonical[component_id]
        assert record is not None
        _, _, valid_count, flags = sanitize_record(record)
        if valid_count == 0:
            assert "all_invalid" in flags


@pytest.mark.parametrize("processes", [2, 4])
@pytest.mark.parametrize("micro_batch", [8, 32])
@pytest.mark.parametrize("accum_window", [256, 2048])
def test_batch_tiers_match_serial_reference(
    demo: dict,
    processes: int,
    micro_batch: int,
    accum_window: int,
) -> None:
    candidate = infer_components(
        demo["ledger"],
        demo["archive"],
        {
            "processes": processes,
            "micro_batch": micro_batch,
            "accum_window": accum_window,
            "parallel_backend": "thread",
        },
    )
    audit = compare_inference(candidate, demo["reference"])
    invariants = validate_inference_invariants(candidate)
    assert audit["ok"], audit
    assert audit["max_abs_difference"] <= 1e-5
    assert audit["grade_agreement"] >= 0.995
    assert invariants["ok"]
    assert candidate["verdict_total_matches_unique"]


def test_process_backend_keeps_accounting(demo: dict) -> None:
    candidate = infer_components(
        demo["ledger"],
        demo["archive"],
        InferenceConfig(
            processes=4,
            micro_batch=8,
            accum_window=256,
            parallel_backend="process",
        ),
    )
    audit = compare_inference(candidate, demo["reference"])
    assert candidate["execution"]["backend_used"] == "process"
    assert audit["ok"]


def test_arbitrary_shard_boundaries_reconstruct_exactly(demo: dict) -> None:
    generated = demo["generated"]
    checkpoint = demo["checkpoint"]
    manifest = json.loads(
        (Path(generated["archive"]) / "manifest.json").read_text(encoding="utf-8")
    )
    comparisons = []
    for shard_count in (1, 2, 3, 7, 13):
        directory = demo["directory"] / "variants" / f"shards_{shard_count}"
        write_sharded_archive(
            directory,
            checkpoint,
            manifest["component_batches"],
            shard_count=shard_count,
            group_count=1,
            seed=7000 + shard_count,
        )
        archive = load_archive(directory)
        comparison = compare_checkpoint_views(checkpoint, archive, tolerance=1e-6)
        assert comparison["within_tolerance"], comparison
        assert comparison["max_abs_difference"] == 0.0
        comparisons.append(comparison)
    assert len(comparisons) == 5


@pytest.mark.parametrize(
    "corrupt_mode",
    ["missing_entry", "missing_file", "duplicate_shard_id"],
)
def test_corrupt_shards_isolate_batches(demo: dict, corrupt_mode: str) -> None:
    generated = demo["generated"]
    manifest = json.loads(
        (Path(generated["archive"]) / "manifest.json").read_text(encoding="utf-8")
    )
    directory = demo["directory"] / "faults" / corrupt_mode
    write_sharded_archive(
        directory,
        demo["checkpoint"],
        manifest["component_batches"],
        shard_count=3,
        group_count=5,
        seed=9000,
        corrupt_mode=corrupt_mode,
        corrupt_group=2,
    )
    archive = load_archive(directory)
    result = infer_components(
        demo["ledger"],
        archive,
        {
            "processes": 2,
            "micro_batch": 8,
            "accum_window": 512,
            "parallel_backend": "serial",
        },
    )
    audit = compare_inference(result, demo["reference"])
    assert result["untrusted_component_count"] > 0
    assert result["untrusted_batches"]
    assert all(
        batch["component_end"] > batch["component_start"]
        for batch in result["untrusted_batches"]
    )
    assert result["trusted_component_count"] + result["untrusted_component_count"] == result[
        "ledger"
    ]["unique_component_count"]
    assert audit["within_tolerance"]
    assert audit["grade_agreement_ok"]
    assert result["verdict_total_matches_unique"]
    assert all(
        item["status"] == "untrusted" and item["grade"] is None
        for item in result["component_results"]
        if item.get("archive_group") == "model-group-002"
    )


def test_boundary_batch_flags_and_no_nan(demo: dict) -> None:
    candidate = infer_components(
        demo["ledger"],
        demo["archive"],
        {
            "processes": 4,
            "micro_batch": 32,
            "accum_window": 2048,
            "parallel_backend": "serial",
        },
    )
    assert candidate["boundary_configuration"]
    flags = {
        flag
        for batch in candidate["edge_batches"]
        for flag in batch["edge_flags"]
    }
    assert {
        "all_invalid",
        "single_valid",
        "component_count_below_micro_batch",
        "high_padding",
    }.issubset(flags)
    assert validate_inference_invariants(candidate)["checks"][
        "no_nonfinite_trusted_metrics"
    ]
    for component in candidate["component_results"]:
        if component["status"] == "trusted":
            assert math.isfinite(float(component["weighted_measurement"]))
            assert all(
                math.isfinite(float(value))
                for value in component["weighted_score"]
            )
    assert candidate["verdict_total_matches_unique"]


def test_stepwise_spot_check_matches_vectorized(demo: dict) -> None:
    comparison = stepwise_spot_check(
        demo["ledger"], demo["checkpoint"], sample_size=10
    )
    assert comparison["within_1e_5"]
    assert comparison["max_abs_difference"] <= 1e-12


def test_position_dispositions_sum_to_unique(demo: dict) -> None:
    candidate = infer_components(
        demo["ledger"],
        demo["archive"],
        {
            "processes": 2,
            "micro_batch": 8,
            "accum_window": 256,
            "parallel_backend": "serial",
        },
    )
    unique = candidate["ledger"]["unique_component_count"]
    assert sum(candidate["verdict_counts"].values()) == unique
    assert sum(row["component_count"] for row in candidate["by_position"]) == unique
    assert sum(row["verdict_total"] for row in candidate["by_position"]) == unique
    for row in candidate["by_position"]:
        assert (
            row["accepted_count"]
            + row["manual_review_count"]
            + row["rejected_count"]
            == row["component_count"]
        )
