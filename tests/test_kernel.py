from __future__ import annotations

import json
from pathlib import Path

import pytest
import torch

from parcel_shard_kernel.accounting import summarize_account
from parcel_shard_kernel.data_generation import generate_batch
from parcel_shard_kernel.gates import evaluate_performance, memory_allowance_for_speedup
from parcel_shard_kernel.inference import run_reference, run_shard_config
from parcel_shard_kernel.model import ParcelRouteCNN, save_model_checkpoint
from parcel_shard_kernel.sharding import (
    assert_snapshot_compatible,
    build_parameter_shards,
    load_shard_declaration,
    plan_shards,
    reassemble_state_dict,
    verify_coverage,
)
from parcel_shard_kernel.utils import read_json, write_json
from parcel_shard_kernel.verification import verify_run_directory


def _build_tiny_workspace(tmp_path: Path) -> tuple[Path, dict]:
    root = tmp_path / "kernel"
    manifest = generate_batch(root, "tiny", sample_count=24, seed=20261209, route_count=3)
    model = ParcelRouteCNN(n_classes=3, channels=(8, 16))
    model_path = root / "models" / "parcel_route_cnn_v2.pt"
    model_info = save_model_checkpoint(
        model_path,
        model,
        seed=1,
        train_accuracy=1.0,
        target_size=32,
    )
    write_json(
        root / "models" / "model_meta.json",
        {**model_info, "n_classes": 3, "channels": [8, 16], "target_size": 32},
    )
    declarations = build_parameter_shards(root, model_path, shard_counts=(1, 2, 4))
    return root, manifest


def test_parameter_shards_are_complete_and_reassemble_exactly(tmp_path: Path) -> None:
    root, _ = _build_tiny_workspace(tmp_path)
    declaration = load_shard_declaration(root, 4)
    verify_coverage(declaration)
    reassembled = reassemble_state_dict(root, declaration)
    checkpoint = torch.load(root / "models" / "parcel_route_cnn_v2.pt", map_location="cpu", weights_only=True)
    original = checkpoint["state_dict"]
    assert set(reassembled) == set(original)
    for key in original:
        assert torch.equal(reassembled[key], original[key])


def test_order_plans_cover_every_sample_once_and_change_with_strategy(tmp_path: Path) -> None:
    root, manifest = _build_tiny_workspace(tmp_path)
    delivery_ids, plans = plan_shards(
        manifest,
        shard_count=4,
        delivery_strategy="shuffle",
        delivery_seed=123,
        intra_strategy="reverse",
        intra_seed=456,
    )
    planned = [sample_id for plan in plans for sample_id in plan["sample_ids"]]
    assert sorted(planned) == sorted(sample["sample_id"] for sample in manifest["samples"])
    assert len(delivery_ids) == len(set(delivery_ids)) == 24
    assert all(len(plan["sample_ids"]) >= 1 for plan in plans)

    _, forward_plans = plan_shards(
        manifest, 4, "shuffle", 123, "delivery_forward", 456
    )
    _, reverse_plans = plan_shards(
        manifest, 4, "shuffle", 123, "reverse", 456
    )
    assert forward_plans[0]["sample_ids"] != reverse_plans[0]["sample_ids"]


def test_reference_and_spawn_shard_run_have_zero_deviation_and_ownership_errors(tmp_path: Path) -> None:
    root, _ = _build_tiny_workspace(tmp_path)
    reference_metrics = run_reference(root, "tiny", threads=1)
    assert reference_metrics["sample_count"] == 24

    run_dir = root / "runs" / "tiny" / "case"
    report = run_shard_config(
        root,
        "tiny",
        {
            "shard_count": 2,
            "delivery_strategy": "shuffle",
            "delivery_seed": 999,
            "intra_strategy": "hash",
            "intra_seed": 888,
            "worker_threads": 1,
        },
        run_dir=run_dir,
        start_method="spawn",
    )
    summary = report["account_summary"]
    assert report["pass"] is True
    assert summary["label_mismatches"] == 0
    assert summary["ownership_mismatches"] == 0
    assert summary["confidence_outliers"] == 0
    assert summary["max_relative_confidence_error"] == 0.0
    assert summary["p99_relative_confidence_error"] == 0.0

    verification = verify_run_directory(root, run_dir)
    assert verification["account_recomputation_pass"] is True
    snapshot = read_json(run_dir / "snapshot.json")
    manifest = read_json(root / "data" / "tiny" / "manifest.json")
    declaration = load_shard_declaration(root, 2)
    assert_snapshot_compatible(snapshot, manifest, declaration)

    account_rows = [json.loads(line) for line in (run_dir / "sample_results.jsonl").read_text().splitlines() if line]
    assert len(account_rows) == 24
    assert {row["barcode"] for row in account_rows} == {sample["barcode"] for sample in manifest["samples"]}


def test_snapshot_version_change_is_rejected(tmp_path: Path) -> None:
    root, manifest = _build_tiny_workspace(tmp_path)
    declaration = load_shard_declaration(root, 1)
    snapshot = {
        "snapshot_format_version": "0.9",
        "semantics_version": "sample-keyed-shard-reassembly-v1",
        "batch": {"manifest_fingerprint": "unused"},
        "shard_declaration": declaration,
    }
    with pytest.raises(ValueError, match="unsupported snapshot version"):
        assert_snapshot_compatible(snapshot, manifest, declaration)


def test_account_locates_first_violation_and_gate_formula_is_bounded() -> None:
    rows = [
        {
            "account_rank": 1,
            "sample_id": "A",
            "barcode": "BC-A",
            "aspect_bucket": "1.00",
            "label_match": True,
            "ownership_match": True,
            "within_confidence_tolerance": True,
            "relative_confidence_error": 0.0,
            "violation_reasons": "",
            "shard_id": 0,
            "intra_shard_index": 0,
        },
        {
            "account_rank": 2,
            "sample_id": "B",
            "barcode": "BC-B",
            "aspect_bucket": "2.00",
            "label_match": False,
            "ownership_match": False,
            "within_confidence_tolerance": False,
            "relative_confidence_error": 0.002,
            "violation_reasons": "label_mismatch;confidence_relative_error_exceeds_1e-4;ownership_mismatch",
            "shard_id": 1,
            "intra_shard_index": 3,
        },
    ]
    summary = summarize_account(rows, shard_count=4)
    assert summary["pass"] is False
    assert summary["first_violation"]["sample_id"] == "B"
    assert summary["first_violation"]["shard_id"] == 1

    assert memory_allowance_for_speedup(2.5) == pytest.approx(2.0)
    assert memory_allowance_for_speedup(3.75) == pytest.approx(2.5)
    assert memory_allowance_for_speedup(10.0) == pytest.approx(2.6)
    performance = evaluate_performance(
        {"wall_seconds": 1.0, "peak_rss_bytes": 100, "peak_pss_bytes": 100},
        {"wall_seconds": 0.25, "memory": {"tree_pss_peak_bytes": 200, "max_process_peak_rss_bytes": 120}},
    )
    assert performance["speedup"] == pytest.approx(4.0)
    assert performance["pass"] is True
