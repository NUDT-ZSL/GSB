"""验收核对：内嵌真值逐候选比对、全量/分块一致性、确定性、轨迹回读与业务码回归。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Any

from .engine import run_chunked, run_full
from .oracle import reference_case
from . import report

NUM_TOL = 1e-12
EXTRA_CHUNK_SIZES = [1, 2, 3, 5, 7]


def _check(checks: list[dict[str, Any]], case_id: str, name: str, passed: bool, detail: Any = None) -> bool:
    checks.append(
        {
            "case_id": case_id,
            "name": name,
            "passed": bool(passed),
            "detail": detail,
        }
    )
    return bool(passed)


def verify_case_against_truth(case: dict, truth: dict[str, Any] | None = None) -> dict[str, Any]:
    """引擎全量结果 vs 独立 oracle（或生成时内嵌真值）逐项核对。"""
    checks: list[dict[str, Any]] = []
    case_id = case["case_id"]
    expected = truth or reference_case(case)
    full = run_full(case)
    decision = full["decision"]
    records_by_id = {record["candidate_id"]: record for record in full["records"]}

    max_norm_diff = 0.0
    max_contrib_diff = 0.0
    max_fused_diff = 0.0
    max_std_diff = 0.0
    reconstruction_max_err = 0.0
    per_candidate: list[dict[str, Any]] = []

    for expected_row in expected["ranked"]:
        cid = expected_row["candidate_id"]
        actual = records_by_id[cid]
        norm_diff = max(
            abs(actual["normalized"][metric] - expected_row["normalized"][metric])
            for metric in case["metrics"]
        )
        contrib_diff = max(
            abs(actual["contributions"][metric] - expected_row["contributions"][metric])
            for metric in case["metrics"]
        )
        fused_diff = abs(actual["fused_score"] - expected_row["fused_score"])
        reconstructed = sum(actual["contributions"][metric] for metric in case["metrics"])
        recon_err = abs(reconstructed - actual["fused_score"])
        max_norm_diff = max(max_norm_diff, norm_diff)
        max_contrib_diff = max(max_contrib_diff, contrib_diff)
        max_fused_diff = max(max_fused_diff, fused_diff)
        reconstruction_max_err = max(reconstruction_max_err, recon_err)
        per_candidate.append(
            {
                "candidate_id": cid,
                "rank_expected": expected_row["rank"],
                "rank_actual": actual["rank"],
                "max_norm_abs_diff": norm_diff,
                "max_contribution_abs_diff": contrib_diff,
                "fused_abs_diff": fused_diff,
                "contribution_reconstruction_abs_err": recon_err,
            }
        )

    for metric in case["metrics"]:
        actual_stats = full["stats"][metric]
        expected_stats = expected["stats"][metric]
        max_std_diff = max(max_std_diff, abs(actual_stats["std"] - expected_stats["std"]))
        _check(
            checks,
            case_id,
            f"stats_min_max_{metric}",
            abs(actual_stats["min"] - expected_stats["min"]) <= NUM_TOL
            and abs(actual_stats["max"] - expected_stats["max"]) <= NUM_TOL
            and actual_stats["degenerate"] == expected_stats["degenerate"],
            {
                "actual": {"min": actual_stats["min"], "max": actual_stats["max"],
                           "std": actual_stats["std"], "degenerate": actual_stats["degenerate"]},
                "expected": expected_stats,
            },
        )

    _check(checks, case_id, "normalization_per_candidate", max_norm_diff <= NUM_TOL,
           {"max_abs_diff": max_norm_diff})
    _check(checks, case_id, "contributions_per_candidate", max_contrib_diff <= NUM_TOL,
           {"max_abs_diff": max_contrib_diff})
    _check(checks, case_id, "fusion_per_candidate", max_fused_diff <= NUM_TOL,
           {"max_abs_diff": max_fused_diff})
    _check(checks, case_id, "std_statistics", max_std_diff <= NUM_TOL,
           {"max_abs_diff": max_std_diff})
    _check(checks, case_id, "contribution_reconstructs_fused",
           reconstruction_max_err <= 1e-12, {"max_abs_err": reconstruction_max_err})
    _check(checks, case_id, "ranking_order",
           [r["candidate_id"] for r in full["records"]] == expected["order_ids"],
           {"expected_order": expected["order_ids"],
            "actual_order": [r["candidate_id"] for r in full["records"]]})
    _check(checks, case_id, "rank_numbers_and_deltas",
           all(
               records_by_id[row["candidate_id"]]["rank"] == row["rank"]
               and (
                   row["delta_from_previous"] is None
                   or abs(
                       records_by_id[row["candidate_id"]]["delta_from_previous"]
                       - row["delta_from_previous"]
                   )
                   <= 1e-12
               )
               for row in expected["ranked"]
           ))
    _check(checks, case_id, "selected_list", decision["selected_ids"] == expected["selected_ids"],
           {"expected": expected["selected_ids"], "actual": decision["selected_ids"]})
    _check(checks, case_id, "tie_group", decision["tie_group_ids"] == expected["tie_group_ids"],
           {"expected": expected["tie_group_ids"], "actual": decision["tie_group_ids"]})
    _check(checks, case_id, "boundary_list",
           decision["boundary_candidate_ids"] == expected["boundary_ids"],
           {"expected": expected["boundary_ids"], "actual": decision["boundary_candidate_ids"]})
    reason = decision["reason"]
    reason_ok = (
        str(decision["tie_group_size"]) in reason
        and ("字典序" in reason)
        and ("K=" in reason)
        and (
            (decision["conflict_level"] == "no_tie" and "不存在并列截断" in reason)
            or (decision["conflict_level"] != "no_tie" and "并列候选共" in reason)
        )
    )
    _check(checks, case_id, "truncation_reason", reason_ok, {"reason": reason})

    # 不同分块切分与全量路径逐项一致
    chunk_sizes = sorted(set(EXTRA_CHUNK_SIZES + [case["chunk_size"], len(case["candidate_ids"])]))
    chunk_parity = []
    for chunk_size in chunk_sizes:
        chunked = run_chunked(case, chunk_size=chunk_size)
        order_match = [r["candidate_id"] for r in chunked["records"]] == expected["order_ids"]
        selected_match = chunked["decision"]["selected_ids"] == expected["selected_ids"]
        boundary_match = chunked["decision"]["boundary_candidate_ids"] == expected["boundary_ids"]
        tie_match = chunked["decision"]["tie_group_ids"] == expected["tie_group_ids"]
        ok = order_match and selected_match and boundary_match and tie_match
        chunk_parity.append(
            {"chunk_size": chunk_size, "passed": ok,
             "order_match": order_match, "selected_match": selected_match,
             "boundary_match": boundary_match, "tie_match": tie_match}
        )
        _check(checks, case_id, f"chunk_parity_size_{chunk_size}", ok, chunk_parity[-1])

    # 重复执行确定性
    again = run_full(case)
    deterministic = (
        [r["candidate_id"] for r in again["records"]]
        == [r["candidate_id"] for r in full["records"]]
        and [r["fused_score"] for r in again["records"]]
        == [r["fused_score"] for r in full["records"]]
    )
    _check(checks, case_id, "repeat_run_deterministic", deterministic)

    return {
        "case_id": case_id,
        "passed": all(item["passed"] for item in checks if item["case_id"] == case_id),
        "max_abs_diff": {
            "normalized": max_norm_diff,
            "contributions": max_contrib_diff,
            "fused": max_fused_diff,
            "std": max_std_diff,
            "reconstruction": reconstruction_max_err,
        },
        "per_candidate": per_candidate,
        "chunk_parity": chunk_parity,
        "checks": [item for item in checks if item["case_id"] == case_id],
    }


def verify_trajectory_roundtrip(run: dict[str, Any], traj_dir: str) -> dict[str, Any]:
    """回读 results/trajectory 下的 by_id 轨迹，确认与引擎记录同源一致。"""
    case_id = run["case"]["case_id"]
    path = os.path.join(traj_dir, "trajectory_by_id.json")
    checks: list[dict[str, Any]] = []
    if not os.path.exists(path):
        return {"case_id": case_id, "passed": False, "checks": [
            {"case_id": case_id, "name": "trajectory_file_exists", "passed": False, "detail": path}
        ]}
    with open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    records_by_id = {r["candidate_id"]: r for r in run["full"]["records"]}
    mismatches = []
    for cid, trace_payload in payload["records_by_id"].items():
        trace = trace_payload["trace"]
        engine_record = records_by_id[cid]
        if (
            trace["fused_score"] != engine_record["fused_score"]
            or trace["rank"] != engine_record["rank"]
            or trace["normalized"] != engine_record["normalized"]
            or trace["contributions"] != engine_record["contributions"]
        ):
            mismatches.append(cid)
    ok = not mismatches and payload["count"] == len(records_by_id)
    checks.append(
        {"case_id": case_id, "name": "trajectory_by_id_roundtrip", "passed": ok,
         "detail": {"mismatch_ids": mismatches, "file": path}}
    )
    return {"case_id": case_id, "passed": ok, "checks": checks}


def check_error_code_fixtures(fixture_dir: str, run_py: str, output_root: str) -> list[dict[str, Any]]:
    manifest_path = os.path.join(fixture_dir, "expected_codes.json")
    results: list[dict[str, Any]] = []
    if not os.path.exists(manifest_path):
        return results
    with open(manifest_path, "r", encoding="utf-8") as handle:
        manifest = json.load(handle)
    check_out = os.path.join(output_root, "error_checks")
    report.ensure_dir(check_out)
    for fixture in manifest["fixtures"]:
        fixture_path = os.path.join(fixture_dir, fixture["file"])
        proc = subprocess.run(
            [sys.executable, run_py, "run", "-i", fixture_path, "-o", check_out, "-r", check_out],
            capture_output=True,
            text=True,
            cwd=os.path.dirname(run_py),
            timeout=120,
        )
        combined = proc.stderr + proc.stdout
        code_marker = f"BUSINESS_CODE={fixture['expected_code']}"
        passed = proc.returncode == fixture["expected_code"] and code_marker in combined
        results.append(
            {
                "fixture": fixture["file"],
                "description": fixture["description"],
                "expected_code": fixture["expected_code"],
                "actual_exit_code": proc.returncode,
                "code_marker_present": code_marker in combined,
                "passed": passed,
                "stderr_tail": proc.stderr.strip().splitlines()[-3:],
            }
        )

    missing_path = os.path.join(fixture_dir, "does_not_exist.json")
    proc = subprocess.run(
        [sys.executable, run_py, "run", "-i", missing_path, "-o", check_out, "-r", check_out],
        capture_output=True,
        text=True,
        cwd=os.path.dirname(run_py),
        timeout=120,
    )
    combined = proc.stderr + proc.stdout
    results.append(
        {
            "fixture": "err_02_missing_file.json",
            "description": "输入文件不存在",
            "expected_code": 2,
            "actual_exit_code": proc.returncode,
            "code_marker_present": "BUSINESS_CODE=2" in combined,
            "passed": proc.returncode == 2 and "BUSINESS_CODE=2" in combined,
            "stderr_tail": proc.stderr.strip().splitlines()[-3:],
        }
    )
    return results


def build_verification_report(
    batch_result: dict[str, Any],
    truth_path: str,
    single_run: dict[str, Any] | None,
    single_traj_dir: str,
    fixture_checks: list[dict[str, Any]],
    report_path: str,
    res_root: str = "results",
) -> dict[str, Any]:
    with open(truth_path, "r", encoding="utf-8") as handle:
        embedded_truth = json.load(handle)
    truth_by_case = {item["case_id"]: item["truth"] for item in embedded_truth["cases"]}

    case_reports: list[dict[str, Any]] = []
    all_checks: list[dict[str, Any]] = []
    for run in batch_result["runs"]:
        case = run["case"]
        truth = truth_by_case.get(case["case_id"])
        case_report = verify_case_against_truth(case, truth)
        traj_dir = os.path.join(res_root, "trajectory", case["case_id"])
        roundtrip = verify_trajectory_roundtrip(run, traj_dir)
        case_report["trajectory_roundtrip"] = roundtrip
        case_report["passed"] = case_report["passed"] and roundtrip["passed"] and run["parity"]["passed"]
        case_reports.append(case_report)
        all_checks.extend(case_report["checks"])
        all_checks.extend(roundtrip["checks"])
        all_checks.append(
            {"case_id": case["case_id"], "name": "pipeline_full_vs_chunked_parity",
             "passed": run["parity"]["passed"], "detail": run["parity"]}
        )

    single_report = None
    if single_run is not None:
        single_truth = embedded_truth.get("single_demo", {}).get("truth")
        single_report = verify_case_against_truth(single_run["case"], single_truth)
        roundtrip = verify_trajectory_roundtrip(single_run, single_traj_dir)
        single_report["trajectory_roundtrip"] = roundtrip
        single_report["passed"] = (
            single_report["passed"] and roundtrip["passed"] and single_run["parity"]["passed"]
        )
        all_checks.extend(single_report["checks"])
        all_checks.extend(roundtrip["checks"])
        all_checks.append(
            {"case_id": single_run["case"]["case_id"],
             "name": "pipeline_full_vs_chunked_parity",
             "passed": single_run["parity"]["passed"], "detail": single_run["parity"]}
        )

    error_checks_passed = all(item["passed"] for item in fixture_checks)
    numeric_passed = all(item["passed"] for item in case_reports) and (
        single_report is None or single_report["passed"]
    )
    report_payload = {
        "passed": bool(numeric_passed and error_checks_passed),
        "seed": embedded_truth.get("seed"),
        "summary": {
            "batch_cases": len(case_reports),
            "single_demo_verified": single_report is not None,
            "checks_total": len(all_checks) + len(fixture_checks),
            "checks_failed": sum(1 for item in all_checks if not item["passed"])
            + sum(1 for item in fixture_checks if not item["passed"]),
            "error_code_fixtures": len(fixture_checks),
            "error_code_checks_passed": error_checks_passed,
            "numeric_and_parity_passed": numeric_passed,
        },
        "case_reports": case_reports,
        "single_demo_report": single_report,
        "error_code_checks": fixture_checks,
        "all_checks": all_checks,
    }
    report.write_json(report_path, report_payload)
    return report_payload
