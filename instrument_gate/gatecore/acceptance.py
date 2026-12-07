"""End-to-end acceptance checks using only temporary files and project samples."""

from __future__ import annotations

import copy
import tempfile
from pathlib import Path
from typing import Any

from .common import GateError, read_json, sha256_file, write_json
from .diagnostics import explain_decision
from .engine import evaluate_task_dependencies, run_gate
from .generator import SAMPLE_FILES, generate
from .snapshot import (
    append_decision,
    finalize_snapshot,
    find_decision,
    load_snapshot,
    new_snapshot,
    save_snapshot,
)
from .timeline import (
    NOT_READY,
    READY,
    UNKNOWN,
    load_bundle,
)


def _check(
    checks: list[dict[str, Any]],
    name: str,
    passed: bool,
    detail: str,
) -> None:
    checks.append({"name": name, "passed": bool(passed), "detail": detail})


def verify_dataset(data_dir: str | Path, truth_dir: str | Path) -> dict[str, Any]:
    bundle = load_bundle(data_dir)
    provided_truth = Path(truth_dir)
    truth_path = (
        provided_truth
        if provided_truth.is_file()
        else provided_truth / "truth.json"
    )
    truth = read_json(truth_path)
    mismatches: list[dict[str, Any]] = []
    for task_id, expected_deps in truth["expected_dependency_observation"].items():
        task = bundle["reservations_by_task"][task_id]
        evaluated = evaluate_task_dependencies(bundle, task_id, task["deadline_ms"])
        actual = {dep["dep_id"]: dep for dep in evaluated["dependencies"]}
        for dep_id, expected in expected_deps.items():
            actual_dep = actual.get(dep_id)
            expected_status = expected[
                "expected_observed_status_without_inference_at_deadline"
            ]
            if actual_dep is None:
                mismatches.append(
                    {
                        "task_id": task_id,
                        "dep_id": dep_id,
                        "field": "missing_dependency",
                        "expected": expected,
                        "actual": None,
                    }
                )
            elif actual_dep["observed_status"] != expected_status:
                mismatches.append(
                    {
                        "task_id": task_id,
                        "dep_id": dep_id,
                        "field": "observed_status",
                        "expected": expected_status,
                        "actual": actual_dep["observed_status"],
                    }
                )
    expected_gate = truth.get("expected_gate", {})
    for task_id, expected in expected_gate.items():
        actual_decision = run_gate(bundle, task_id)
        for field in ("result", "reason_code", "decided_at_ms"):
            if field in expected and actual_decision[field] != expected[field]:
                mismatches.append(
                    {
                        "task_id": task_id,
                        "field": f"gate.{field}",
                        "expected": expected[field],
                        "actual": actual_decision[field],
                    }
                )
        if expected.get("may_use_inference"):
            applied = any(
                (dep.get("inference") or {}).get("inference_applied")
                for dep in actual_decision["dependencies"]
            )
            if not applied:
                mismatches.append(
                    {
                        "task_id": task_id,
                        "field": "gate.inference_applied",
                        "expected": True,
                        "actual": False,
                    }
                )
        if expected.get("inference_mode"):
            modes = {
                (dep.get("inference") or {}).get("mode")
                for dep in actual_decision["dependencies"]
            }
            if expected["inference_mode"] not in modes:
                mismatches.append(
                    {
                        "task_id": task_id,
                        "field": "gate.inference_mode",
                        "expected": expected["inference_mode"],
                        "actual": sorted(str(mode) for mode in modes),
                    }
                )
        if expected.get("confidence"):
            confidences = {
                (dep.get("inference") or {}).get("confidence")
                for dep in actual_decision["dependencies"]
                if (dep.get("inference") or {}).get("mode") == "NEIGHBOR_MEASURED"
            }
            if expected["confidence"] not in confidences:
                mismatches.append(
                    {
                        "task_id": task_id,
                        "field": "gate.inference_confidence",
                        "expected": expected["confidence"],
                        "actual": sorted(str(value) for value in confidences),
                    }
                )
    return {
        "data_dir": str(data_dir),
        "truth_dir": str(truth_dir),
        "passed": not mismatches,
        "mismatches": mismatches,
        "task_count": len(bundle["task_order"]),
    }


def _run_and_save(
    data_dir: Path,
    truth_dir: Path,
    snapshot_path: Path,
    tasks: list[str] | None = None,
    admission_override: dict[str, int] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    bundle = load_bundle(data_dir)
    snapshot = new_snapshot()
    selected = tasks or bundle["task_order"]
    for task_id in selected:
        gate = run_gate(
            bundle,
            task_id,
            admission_ms=(admission_override or {}).get(task_id),
        )
        append_decision(snapshot, gate)
    fingerprint = _dataset_key(data_dir)
    finalize_snapshot(snapshot, bundle, fingerprint, str(data_dir))
    save_snapshot(snapshot_path, snapshot)
    return bundle, snapshot


def _dataset_key(data_dir: Path) -> str:
    return (
        sha256_file(data_dir / "instruments.json")
        + ":"
        + sha256_file(data_dir / "dependencies.json")
    )


def _generate_case(
    out_dir: Path,
    preset: str,
    seed: int,
) -> tuple[Path, Path, Path, dict[str, Any], dict[str, Any]]:
    case_dir = out_dir / preset
    data_dir = case_dir / "data"
    truth_dir = case_dir / "truth"
    snapshot_path = case_dir / "snapshot.json"
    generate(seed, preset, data_dir, truth_dir)
    verification = verify_dataset(data_dir, truth_dir)
    bundle, snapshot = _run_and_save(data_dir, truth_dir, snapshot_path)
    return data_dir, truth_dir, snapshot_path, verification, {
        "bundle": bundle,
        "snapshot": snapshot,
    }


def _determinism_check(seed: int, preset: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="instrument-gate-") as temp:
        root = Path(temp)
        first_data, first_truth = root / "a" / "data", root / "a" / "truth"
        second_data, second_truth = root / "b" / "data", root / "b" / "truth"
        generate(seed, preset, first_data, first_truth)
        generate(seed, preset, second_data, second_truth)
        compared = []
        different = []
        for filename in SAMPLE_FILES:
            relative = f"data/{filename}"
            first = first_data / filename
            second = second_data / filename
            identical = first.read_bytes() == second.read_bytes()
            compared.append(relative)
            if not identical:
                different.append(relative)
        first_truth_bytes = (first_truth / "truth.json").read_bytes()
        second_truth_bytes = (second_truth / "truth.json").read_bytes()
        compared.append("truth/truth.json")
        if first_truth_bytes != second_truth_bytes:
            different.append("truth/truth.json")
        first_manifest = (first_truth / "manifest.json").read_bytes()
        second_manifest = (second_truth / "manifest.json").read_bytes()
        compared.append("truth/manifest.json")
        if first_manifest != second_manifest:
            different.append("truth/manifest.json")
        return {
            "passed": not different,
            "compared_files": compared,
            "different_files": different,
        }


def _decision_for(snapshot: dict[str, Any], task_id: str, at_ms: int | None = None) -> dict[str, Any]:
    decision = find_decision(snapshot, task_id=task_id, at_ms=at_ms)
    if decision is None:
        raise GateError(f"No decision found for {task_id} at/before {at_ms}")
    return decision


def run_acceptance(out_dir: str | Path = "acceptance", seed: int = 7) -> dict[str, Any]:
    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []
    cases: dict[str, dict[str, Any]] = {}

    determinism = _determinism_check(seed, "mixed")
    _check(
        checks,
        "fixed_seed_byte_stability",
        determinism["passed"],
        f"compared={len(determinism['compared_files'])}, different={determinism['different_files']}",
    )

    required_cases = [
        "mixed",
        "full_missing",
        "full_missing_markers",
        "deadline_boundary",
        "cross_admission",
        "neighbor_inference",
        "duplicates",
    ]
    for preset in required_cases:
        data_dir, truth_dir, snapshot_path, verification, context = _generate_case(
            output, preset, seed
        )
        cases[preset] = {
            "data_dir": str(data_dir),
            "truth_dir": str(truth_dir),
            "snapshot_path": str(snapshot_path),
            "verification": verification,
            "snapshot": context["snapshot"],
            "bundle": context["bundle"],
        }
        _check(
            checks,
            f"{preset}_truth_alignment",
            verification["passed"],
            f"mismatches={verification['mismatches']}",
        )

    # Full absence must not be treated as zero/ready.
    fm_snapshot = cases["full_missing"]["snapshot"]
    fm = _decision_for(fm_snapshot, "TASK-FM")
    fm_dep = next(dep for dep in fm["dependencies"] if dep["dep_id"] == "DEP-FM-PRIMARY")
    _check(
        checks,
        "full_missing_is_insufficient_evidence",
        fm["result"] == "BLOCKED"
        and fm["reason_code"] == "INSUFFICIENT_EVIDENCE"
        and fm_dep["observed_status"] == UNKNOWN
        and fm_dep["inference"]["mode"] == "NO_SUPPORT_DEFAULT"
        and fm_dep["inference"]["confidence"] == "LOW",
        f"result={fm['result']}, reason={fm['reason_code']}, "
        f"observed={fm_dep['observed_status']}, inference={fm_dep['inference']['mode']}",
    )

    fmm_snapshot = cases["full_missing_markers"]["snapshot"]
    fmm = _decision_for(fmm_snapshot, "TASK-FMM")
    _check(
        checks,
        "explicit_missing_marker_blocks",
        fmm["result"] == "BLOCKED"
        and fmm["reason_code"] == "DEPENDENCY_NOT_READY",
        f"result={fmm['result']}, reason={fmm['reason_code']}",
    )

    boundary_snapshot = cases["deadline_boundary"]["snapshot"]
    ready = _decision_for(boundary_snapshot, "TASK-DL-READY")
    blocked = _decision_for(boundary_snapshot, "TASK-DL-BLOCK")
    zero = _decision_for(boundary_snapshot, "TASK-DL-ZERO")
    _check(
        checks,
        "deadline_is_inclusive",
        ready["result"] == "ALLOWED" and ready["decided_at_ms"] == 13000,
        f"result={ready['result']}, decided_at={ready['decided_at_ms']} (expected 13000)",
    )
    _check(
        checks,
        "deadline_block_branch",
        blocked["result"] == "BLOCKED"
        and blocked["reason_code"] == "DEPENDENCY_NOT_READY"
        and blocked["decided_at_ms"] == 21000,
        f"result={blocked['result']}, reason={blocked['reason_code']}, "
        f"decided_at={blocked['decided_at_ms']}",
    )
    _check(
        checks,
        "zero_wait_ready_branch",
        zero["result"] == "ALLOWED" and zero["decided_at_ms"] == 30000,
        f"result={zero['result']}, decided_at={zero['decided_at_ms']}",
    )

    cross_snapshot = cases["cross_admission"]["snapshot"]
    cross = _decision_for(cross_snapshot, "TASK-X-CROSS")
    _check(
        checks,
        "cross_admission_blocks_on_insufficient_evidence",
        cross["result"] == "BLOCKED"
        and cross["reason_code"] == "INSUFFICIENT_EVIDENCE"
        and cross["decided_at_ms"] == 13000,
        f"result={cross['result']}, reason={cross['reason_code']}, decided_at={cross['decided_at_ms']}",
    )
    blindspot = cross_snapshot["blindspots"]
    primary = next(
        item for item in blindspot["endpoints"] if item["endpoint_id"] == "INS-X:PRIMARY"
    )
    priority_gaps = [
        gap for gap in primary["gaps"] if gap.get("requires_priority_inspection")
    ]
    _check(
        checks,
        "cross_admission_blindspot_priority",
        primary["rank"] == 1
        and bool(priority_gaps)
        and primary["blocked_task_count"] >= 1
        and bool(primary["crossing_admission_task_ids"]),
        f"rank={primary['rank']}, blocked={primary['blocked_task_count']}, "
        f"priority_gaps={len(priority_gaps)}",
    )

    inference_snapshot = cases["neighbor_inference"]["snapshot"]
    inference = _decision_for(inference_snapshot, "TASK-Y-INFER")
    inference_dep = next(
        dep for dep in inference["dependencies"] if dep["dep_id"] == "DEP-Y-PRIMARY"
    )
    _check(
        checks,
        "measured_neighbor_inference_allows",
        inference["result"] == "ALLOWED"
        and inference_dep["observed_status"] == UNKNOWN
        and inference_dep["effective_status"] == READY
        and inference_dep["inference"]["mode"] == "NEIGHBOR_MEASURED"
        and inference_dep["inference"]["support_type"] == "MEASURED_NEIGHBOR"
        and inference_dep["inference"]["confidence"] == "HIGH"
        and inference_dep["inference"]["inference_applied"],
        f"result={inference['result']}, observed={inference_dep['observed_status']}, "
        f"effective={inference_dep['effective_status']}, "
        f"inference={inference_dep['inference']['mode']}/{inference_dep['inference']['confidence']}",
    )

    duplicate_snapshot = cases["duplicates"]["snapshot"]
    dup_win = _decision_for(duplicate_snapshot, "TASK-DUP-WIN")
    dup_covered = _decision_for(duplicate_snapshot, "TASK-DUP-COVERED")
    covered_dep = next(
        dep for dep in dup_covered["dependencies"] if dep["dep_id"] == "DEP-DUP-COVERED"
    )
    _check(
        checks,
        "duplicate_latest_arrival_wins",
        dup_win["result"] == "ALLOWED"
        and dup_covered["result"] == "BLOCKED"
        and dup_covered["reason_code"] == "DEPENDENCY_NOT_READY"
        and covered_dep["observed_status"] == NOT_READY
        and covered_dep["observation_source"]["covered_record_count"] >= 1,
        f"win={dup_win['result']}, covered={dup_covered['result']}, "
        f"covered_records={covered_dep['observation_source']['covered_record_count']}",
    )

    # Snapshot restart: reload from disk, locate a historical block, diagnose,
    # then prove a deliberately corrupted copy is only warned, not accepted.
    reloaded = load_snapshot(cases["cross_admission"]["snapshot_path"])
    recovered = _decision_for(reloaded, "TASK-X-CROSS", at_ms=13000)
    view = explain_decision(recovered)
    _check(
        checks,
        "snapshot_restart_and_time_lookup",
        recovered["decision_id"] == cross["decision_id"]
        and view["configuration_check"]["status"] == "CONSISTENT",
        f"decision={recovered['decision_id']}, consistency={view['configuration_check']['status']}",
    )
    corrupted = copy.deepcopy(recovered)
    corrupted["reason_code"] = "DEPENDENCY_NOT_READY"
    corrupted_view = explain_decision(corrupted)
    _check(
        checks,
        "diagnostics_flags_rule_mismatch_without_overwrite",
        corrupted_view["configuration_check"]["status"] == "POSSIBLE_GATE_RULE_MISMATCH"
        and corrupted_view["configuration_check"]["recorded_decision_unchanged"]
        and _decision_for(load_snapshot(cases["cross_admission"]["snapshot_path"]), "TASK-X-CROSS")[
            "reason_code"
        ]
        == "INSUFFICIENT_EVIDENCE",
        f"warning={corrupted_view['configuration_check']['status']}, "
        "stored_reason_unchanged=INSUFFICIENT_EVIDENCE",
    )

    # Re-admit the same task at an earlier logical time. This changes the horizon
    # from a blocked window containing the gap to a ready pre-gap window.
    mixed_bundle = cases["mixed"]["bundle"]
    readmit_path = output / "readmission_snapshot.json"
    readmit_snapshot = new_snapshot()
    first = run_gate(mixed_bundle, "TASK-C1", admission_ms=18000)
    stored_first = append_decision(readmit_snapshot, first)
    second = run_gate(mixed_bundle, "TASK-C1", admission_ms=16000)
    stored_second = append_decision(readmit_snapshot, second)
    finalize_snapshot(
        readmit_snapshot,
        mixed_bundle,
        _dataset_key(Path(cases["mixed"]["data_dir"])),
        cases["mixed"]["data_dir"],
    )
    save_snapshot(readmit_path, readmit_snapshot)
    _check(
        checks,
        "re_admission_comparison",
        stored_second["comparison"]["status"] == "RE_ADMISSION"
        and stored_second["comparison"]["previous_decision_id"] == stored_first["decision_id"]
        and stored_second["comparison"]["conclusion_changed"],
        f"previous={stored_second['comparison']['previous_decision_id']}, "
        f"changed={stored_second['comparison']['changed']}, "
        f"conclusion_changed={stored_second['comparison']['conclusion_changed']}",
    )

    result = {
        "status": "PASS" if all(item["passed"] for item in checks) else "FAIL",
        "seed": seed,
        "cases": {
            name: {
                "data_dir": value["data_dir"],
                "truth_dir": value["truth_dir"],
                "snapshot_path": value["snapshot_path"],
                "task_count": value["verification"]["task_count"],
                "truth_alignment": value["verification"]["passed"],
            }
            for name, value in cases.items()
        },
        "checks": checks,
        "readmission_snapshot": str(readmit_path),
    }
    write_json(output / "acceptance_results.json", result)
    return result
