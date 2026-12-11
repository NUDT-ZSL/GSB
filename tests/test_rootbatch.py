"""RootBatch 内核单元测试：不依赖网络与已生成 data/，全部使用固定种子小数据。"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from rootbatch.bundle import load_bundle, save_bundle
from rootbatch.compare import compare_alignment, compare_run_artifacts
from rootbatch.errors import InputContractError
from rootbatch.generate import build_dataset_records, build_model_bundle, write_sequences_jsonl
from rootbatch.model import forward_sequence_np
from rootbatch.packing import pack_batch, requery_tickets
from rootbatch.pipeline import run_batch
from rootbatch.reference import build_reference, load_reference, reference_results_for_records
from rootbatch.schema import load_sequences


@pytest.fixture(scope="module")
def edge_files(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    tmp = tmp_path_factory.mktemp("rootbatch-test")
    records = build_dataset_records("edge", seed=20261211)
    sequences = write_sequences_jsonl(records, tmp / "sequences.jsonl")
    bundle = build_model_bundle(seed=20261211)
    bundle_path = save_bundle(bundle, tmp / "model_bundle.pt")
    build_reference(sequences, bundle_path, tmp / "reference")
    return sequences, bundle_path


def test_strict_parser_rejects_bad_json_with_location(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"sequence_id": "X-1", "box_id": "B1", "observations": [}\n', encoding="utf-8")
    with pytest.raises(InputContractError) as excinfo:
        load_sequences(bad)
    assert "bad.jsonl:1" in str(excinfo.value)


def test_strict_parser_rejects_missing_box(tmp_path: Path) -> None:
    bad = tmp_path / "missing_box.jsonl"
    bad.write_text(
        json.dumps({"sequence_id": "X-1", "observations": []}) + "\n", encoding="utf-8"
    )
    with pytest.raises(InputContractError) as excinfo:
        load_sequences(bad)
    assert "box_id" in str(excinfo.value) and "missing_box.jsonl:1" in str(excinfo.value)


def test_dedup_and_unique_assignment_invariants(edge_files: tuple[Path, Path]) -> None:
    sequences, _bundle = edge_files
    raw = load_sequences(sequences)
    plan = pack_batch(raw, budget=64)

    unique_ids = [record.sequence_id for record in plan.unique_records]
    assert len(unique_ids) == len(set(unique_ids))
    assert len(plan.assignments) == len(unique_ids)
    assert {row.sequence_id for row in plan.ledger} == set(unique_ids)
    assert len(plan.ledger) == len(raw)
    assert sum(1 for row in plan.ledger if row.role == "DUPLICATE_REPORT") == len(raw) - len(unique_ids)

    # 每条唯一序列恰好出现一次在某个窗口中（不限窗口数时无延后）。
    member_ids = [record.sequence_id for window in plan.windows for record in window.records]
    assert sorted(member_ids) == sorted(unique_ids)
    assert len(member_ids) == len(set(member_ids))
    assert plan.deferred == []

    # 归属框永远等于规范记录框，不随窗口位置变化。
    canonical_box = {record.sequence_id: record.box_id for record in plan.unique_records}
    for assignment in plan.assignments.values():
        assert assignment.box_id == canonical_box[assignment.sequence_id]

    # 题面点名的边界形态都在集合内。
    ids = set(unique_ids)
    assert {"EDGE-Z01", "EDGE-Z02", "EDGE-I01", "EDGE-I02",
            "EDGE-S01", "EDGE-S02", "EDGE-L01", "EDGE-L02"} <= ids
    zero_ids = {r.sequence_id for r in plan.unique_records if r.valid_count == 0}
    assert {"EDGE-Z01", "EDGE-Z02", "EDGE-I01", "EDGE-I02"} <= zero_ids
    single_ids = {r.sequence_id for r in plan.unique_records if r.valid_count == 1}
    assert {"EDGE-S01", "EDGE-S02"} <= single_ids


def test_oversize_sequence_is_atomic_dedicated_window(edge_files: tuple[Path, Path]) -> None:
    sequences, _bundle = edge_files
    plan = pack_batch(load_sequences(sequences), budget=64)
    long_assignment = plan.assignments["EDGE-L01"]
    assert long_assignment.status == "IN_WINDOW"
    window = plan.window_by_id(long_assignment.window_id)
    assert window is not None and window.oversize is True
    assert [record.sequence_id for record in window.records] == ["EDGE-L01"]
    assert window.load == 300
    # 超长序列只有一条归属记录。
    assert sum(1 for window in plan.windows for record in window.records
               if record.sequence_id == "EDGE-L01") == 1


def test_kernel_matches_numpy_reference_tightly(edge_files: tuple[Path, Path]) -> None:
    sequences, bundle_path = edge_files
    result = run_batch(
        sequences_path=sequences,
        bundle_path=bundle_path,
        reference_path=bundle_path.parent / "reference",
        write=False,
        budget=64,
        pad_value=0.0,
        threads=2,
    )
    report = result.report
    assert report.passed is True
    assert len(report.class_mismatches) == 0
    assert report.agreement == 1.0
    assert report.max_prob_rel_err < 1e-10
    assert report.max_position_rel_err < 1e-10
    assert max(row["rel_error"] for row in report.window_rows) < 1e-10
    assert report.padding_audit["pad_weighted_positions"] == 0
    assert report.padding_audit["pad_weight_used"] == 0.0


def test_zero_and_single_position_weight_accounting(edge_files: tuple[Path, Path]) -> None:
    sequences, bundle_path = edge_files
    result = run_batch(
        sequences_path=sequences, bundle_path=bundle_path,
        reference_path=bundle_path.parent / "reference", write=False, budget=64, threads=2,
    )
    outputs = result.outputs
    bundle = load_bundle(bundle_path)
    assert outputs["EDGE-Z01"].valid_count == 0
    assert outputs["EDGE-Z01"].weight_sum == 0.0
    assert outputs["EDGE-Z01"].class_code == int(np.argmax(bundle.empty_logits))
    assert outputs["EDGE-S01"].valid_count == 1
    assert len(outputs["EDGE-S01"].weight) == 1
    assert outputs["EDGE-S01"].weight_sum == float(outputs["EDGE-S01"].weight[0])
    # 零有效序列不出现在逐位置重量表里。
    position_sids = {row["sequence_id"] for row in result.report.position_diff_rows}
    assert "EDGE-Z01" not in position_sids
    assert "EDGE-I01" not in position_sids


def test_padding_value_invariance_byte_identical(edge_files: tuple[Path, Path]) -> None:
    sequences, bundle_path = edge_files
    common = dict(sequences_path=sequences, bundle_path=bundle_path,
                  reference_path=bundle_path.parent / "reference", write=False,
                  budget=64, threads=2)
    zero = run_batch(pad_value=0.0, **common)
    nonzero = run_batch(pad_value=1234.5678, **common)
    drift = compare_run_artifacts(zero, nonzero)
    assert drift["class_mismatch_count"] == 0
    assert drift["max_prob_abs_diff"] == 0.0
    assert drift["max_position_rel_drift"] == 0.0
    assert drift["window_intermediate_rel_drift"] == 0.0
    assert drift["identical"] is True


def test_entry_order_stability(edge_files: tuple[Path, Path]) -> None:
    sequences, bundle_path = edge_files
    common = dict(sequences_path=sequences, bundle_path=bundle_path,
                  reference_path=bundle_path.parent / "reference", write=False,
                  budget=64, threads=2)
    source = run_batch(input_order="source", **common)
    shuffled = run_batch(input_order="shuffle", order_seed=7, **common)
    reversed_order = run_batch(input_order="reverse", **common)
    for candidate in (shuffled, reversed_order):
        drift = compare_run_artifacts(source, candidate)
        assert drift["class_mismatch_count"] == 0
        assert drift["window_intermediate_rel_drift"] <= 1e-5
        assert drift["window_drift_within_tol"] is True


def test_comparator_locates_planted_position_violation(edge_files: tuple[Path, Path]) -> None:
    sequences, bundle_path = edge_files
    raw = load_sequences(sequences)
    plan = pack_batch(raw, budget=64)
    bundle = load_bundle(bundle_path)
    reference = reference_results_for_records(plan.unique_records, bundle)
    kernel_outputs = {}
    from rootbatch.model import TorchDiscriminator

    discriminator = TorchDiscriminator(bundle, threads=2)
    for window in plan.windows:
        outputs, _audit = discriminator.discriminate(window.records, pad_value=0.0)
        kernel_outputs.update(outputs)

    target_sid = "EDGE-N001"
    ref_target = reference[target_sid]
    original_weight = ref_target.positions[0][2]
    ref_target.positions[0] = (
        ref_target.positions[0][0], ref_target.positions[0][1],
        original_weight * 5.0, ref_target.positions[0][3], ref_target.positions[0][4],
    )
    ref_target.weight_sum = sum(item[2] for item in ref_target.positions)

    report = compare_alignment(plan, kernel_outputs, reference)
    assert report.gates["position_weight_alignment"] is False
    assert report.position_violations
    violation = report.position_violations[0]
    assert violation["sequence_id"] == target_sid
    assert violation["valid_position"] == 0
    assert violation["box_id"]
    assert violation["rel_error"] > 1e-3


def test_class_mismatch_is_reported_with_identity(edge_files: tuple[Path, Path]) -> None:
    sequences, bundle_path = edge_files
    result = run_batch(
        sequences_path=sequences, bundle_path=bundle_path,
        reference_path=bundle_path.parent / "reference", write=False, budget=64, threads=2,
    )
    # 篡改参照类别制造不一致，验证定位与闸门。
    reference = load_reference(bundle_path.parent / "reference")
    target = reference["EDGE-S01"]
    target.class_code = (target.class_code + 1) % 4
    report = compare_alignment(result.plan, result.outputs, reference)
    assert report.gates["class_alignment"] is False
    assert report.class_mismatches[0]["sequence_id"] == "EDGE-S01"
    assert report.class_mismatches[0]["box_id"]


def test_window_cap_produces_locatable_rewindow(edge_files: tuple[Path, Path], tmp_path: Path) -> None:
    sequences, bundle_path = edge_files
    result = run_batch(
        sequences_path=sequences, bundle_path=bundle_path,
        reference_path=bundle_path.parent / "reference",
        out_dir=tmp_path / "cap", write=True, budget=64, max_windows=1, threads=2,
    )
    assert result.verdict["decision"] == "REWINDOW"
    assert len(result.plan.deferred) > 0
    for item in result.verdict["rewindow_manifest"]:
        assert item["sequence_id"] and item["box_id"] and item["reason"]
    tickets = requery_tickets(result.plan)
    assert all(ticket["sequence_id"] and ticket["box_id"] and ticket["reason"] for ticket in tickets)
    # 受限档下所有序列仍被判别且对齐闸门通过（不允许整批判无法入档）。
    assert result.report.passed is True
    assert (tmp_path / "cap" / "rewindow_manifest.csv").is_file()
    assert (tmp_path / "cap" / "assignments.csv").is_file()
    manifest_lines = (tmp_path / "cap" / "rewindow_manifest.csv").read_text(encoding="utf-8").strip().splitlines()
    assert len(manifest_lines) == len(result.plan.deferred) + 1


def test_reference_roundtrip_and_loader_alias(edge_files: tuple[Path, Path]) -> None:
    sequences, bundle_path = edge_files
    reference = load_reference(bundle_path.parent / "reference")
    assert len(reference) == 20
    sample = reference["EDGE-L02"]
    assert sample.valid_positions == 420
    assert len(sample.positions) == 420
    assert all(len(prob) == 4 for prob in [sample.probs])
    # 直接读 predictions.jsonl 单文件也可以。
    single = load_reference(bundle_path.parent / "reference" / "predictions.jsonl")
    assert set(single) == set(reference)


def test_cli_run_end_to_end(edge_files: tuple[Path, Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rootbatch.cli import main

    sequences, bundle_path = edge_files
    out = tmp_path / "cli-out"
    rc = main([
        "run", "--sequences", str(sequences), "--bundle", str(bundle_path),
        "--reference", str(bundle_path.parent / "reference"),
        "--out", str(out), "--budget", "64", "--threads", "2", "--strict-gates",
    ])
    assert rc == 0
    for name in ("sequence_predictions.csv", "position_weights.csv", "assignments.csv",
                 "dedup_ledger.csv", "window_accounting.csv", "dispositions.csv",
                 "rewindow_manifest.csv", "requery_by_box.csv", "alignment_diffs.csv",
                 "position_alignment.csv", "verdict.json", "alignment_report.json"):
        assert (out / name).is_file(), name
    alignment_rows = (out / "position_alignment.csv").read_text(encoding="utf-8").strip().splitlines()
    assert len(alignment_rows) >= 2  # 表头 + 至少一行逐位置对照
    verdict = json.loads((out / "verdict.json").read_text(encoding="utf-8"))
    assert verdict["decision"] == "ARCHIVE"
    assert verdict["two_tier_answer"]["unlocatable_item_count"] == 0


def test_resource_evaluator_lanes() -> None:
    from rootbatch.acceptance import evaluate_base_resource, evaluate_triple_resource

    primary = evaluate_base_resource(0.35, 300.0)
    assert primary["allowed"] is True and primary["primary_pass"] is True
    memory_lane = evaluate_base_resource(0.35, 430.0)
    assert memory_lane["primary_pass"] is False and memory_lane["memory_concession_pass"] is True
    time_lane = evaluate_base_resource(2.45, 300.0)
    assert time_lane["time_concession_pass"] is True
    both_break = evaluate_base_resource(2.4, 400.0)
    assert both_break["allowed"] is False
    triple = evaluate_triple_resource(0.4, 360.0, base_rss_mib=300.0)
    assert triple["allowed"] is True and triple["rss_scale_ratio"] < 1.6
