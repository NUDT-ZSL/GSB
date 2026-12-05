#!/usr/bin/env python3
"""Acceptance checks for the fixed-seed sample and edge rejection paths."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from layer_guard.rollback import evaluate_rollback
from layer_guard.schema import load_cache_state, load_history, load_manifest
from layer_guard.topology import build_topology
from layer_guard.verifier import inspect_layer, verify_manifest
from layer_guard.adjudicate import adjudicate
from layer_guard.utils import sha256_file


ROOT = Path(__file__).resolve().parent
DATA = ROOT / "generated_data" / "seed-20261206"
OUTPUTS = ROOT / "outputs"
RUN_REPORT = OUTPUTS / "run_1.json"
CONSISTENCY = OUTPUTS / "consistency_report.json"
TRUTH_PATH = DATA / "sample_truth.json"


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def run_cli(*args: str, output: Path) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(ROOT / "run_check.py"), *args, "--output", str(output)]
    return subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=False)


def main() -> int:
    if not RUN_REPORT.exists() or not CONSISTENCY.exists():
        subprocess.run([sys.executable, str(ROOT / "run_demo.py")], cwd=ROOT, check=True)

    checks: list[dict[str, Any]] = []

    def check(condition: bool, name: str, detail: Any = None) -> None:
        checks.append({"name": name, "passed": bool(condition), "detail": detail})
        if not condition:
            print(f"FAIL: {name}: {detail}", file=sys.stderr)

    truth = load_json(TRUTH_PATH)
    report = load_json(RUN_REPORT)
    consistency = load_json(CONSISTENCY)
    terminals = {item["terminal_id"]: item for item in report["terminal_reports"]}
    manifest_truth = {
        item["layer_id"]: item for item in truth["embedded_fingerprint_truth"]["layers"]
    }
    manifest_file = load_json(DATA / "manifest.json")
    manifest_file_map = {layer["id"]: layer for layer in manifest_file["layers"]}

    check(consistency["consistent"] is True, "两次独立运行业务结果一致", consistency.get("differences"))
    check(
        consistency["required_difference_count"] == 0,
        "四项指定核对差异清单为空",
        consistency.get("required_difference_count"),
    )
    check(
        consistency["full_business_difference_count"] == 0,
        "忽略计时字段后完整报告无差异",
        consistency.get("full_canonical_differences"),
    )
    check(report["terminal_count"] == len(truth["terminals"]) == 5, "终端清单数量正确")

    for terminal_id, expected in truth["terminals"].items():
        terminal = terminals[terminal_id]
        verification = terminal["verification"]
        rollback = terminal["rollback"]
        admission = terminal["admission"]
        terminal_dir = DATA / "terminals" / terminal_id

        actual_diagnostic_ids = [item["layer_id"] for item in verification["diagnostics"]]
        check(
            actual_diagnostic_ids == expected["expected_diagnostic_layer_ids_in_topo_order"],
            f"{terminal_id}: 诊断层序列与样本真值一致",
            {"expected": expected["expected_diagnostic_layer_ids_in_topo_order"], "actual": actual_diagnostic_ids},
        )

        first = verification["first_failure"]
        if expected["expected_first_failure_layer_id"] is None:
            check(first is None, f"{terminal_id}: 无首个失败层", first)
        else:
            check(
                first is not None
                and first["layer_id"] == expected["expected_first_failure_layer_id"]
                and first["position"] == expected["expected_first_failure_position"],
                f"{terminal_id}: 首个失败层标识与拓扑位置正确",
                {"expected": expected["expected_first_failure_layer_id"], "position": expected["expected_first_failure_position"], "actual": first},
            )
            expected_fault = next(
                fault
                for fault in expected["faults"]
                if fault["layer_id"] == expected["expected_first_failure_layer_id"]
            )
            check(
                first["failure_type"] == expected_fault["failure_type"],
                f"{terminal_id}: 首个失败类型正确",
                {"expected": expected_fault["failure_type"], "actual": first["failure_type"]},
            )

        for diagnosis in verification["diagnostics"]:
            closure = set(diagnosis["affected_closure"])
            check(
                len(diagnosis["affected_dependent_layers"]) + 1 == diagnosis["affected_closure_size"],
                f"{terminal_id}/{diagnosis['layer_id']}: 闭包规模自洽",
                diagnosis["affected_closure_size"],
            )
            status_by_layer = {item["layer_id"]: item["status"] for item in verification["sequence"]}
            check(
                all(
                    status_by_layer[layer_id] == "UNCHECKED"
                    for layer_id in diagnosis["affected_dependent_layers"]
                ),
                f"{terminal_id}/{diagnosis['layer_id']}: 闭包下游均标记未校验",
                diagnosis["affected_dependent_layers"],
            )
            path = diagnosis.get("cache_entry_path")
            if path:
                blob_path = terminal_dir / path
                if blob_path.is_file():
                    actual_hash = sha256_file(blob_path)
                    actual_length = blob_path.stat().st_size
                    check(
                        actual_hash == diagnosis["actual_fingerprint"]
                        and actual_length == diagnosis["actual_length"],
                        f"{terminal_id}/{diagnosis['layer_id']}: 故障文件真值复算一致",
                        {"actual_hash": actual_hash, "reported": diagnosis["actual_fingerprint"]},
                    )
                    if diagnosis["failure_type"] == "SILENT_CORRUPTION":
                        check(
                            actual_length == diagnosis["expected_length"]
                            and actual_hash != diagnosis["expected_fingerprint"],
                            f"{terminal_id}/{diagnosis['layer_id']}: 静默损坏满足等长异指纹",
                        )
            if diagnosis["failure_type"] == "CACHE_GAP":
                check(diagnosis["cache_entry_path"] is None, f"{terminal_id}/{diagnosis['layer_id']}: 缺口无缓存路径")

        check(
            verification["closure_reconciliation"]["closure_accounting_consistent"] is True,
            f"{terminal_id}: 闭包累加核算一致",
            verification["closure_reconciliation"],
        )

        for item in verification["sequence"]:
            if item["status"] == "PASSED" and item.get("cache_entry_path"):
                blob_path = terminal_dir / item["cache_entry_path"]
                if blob_path.is_file():
                    actual_hash = sha256_file(blob_path)
                    actual_length = blob_path.stat().st_size
                    truth_layer = manifest_truth[item["layer_id"]]
                    file_layer = manifest_file_map[item["layer_id"]]
                    check(
                        actual_hash == item["declared_fingerprint"] == truth_layer["fingerprint"] == file_layer["fingerprint"]
                        and actual_length == item["length"] == truth_layer["length"] == file_layer["length"],
                        f"{terminal_id}/{item['layer_id']}: 通过层指纹与长度经文件复算一致",
                    )

        check(
            admission["verdict"] == expected["expected_verdict"],
            f"{terminal_id}: 装载裁决符合分支预期",
            {"expected": expected["expected_verdict"], "actual": admission["verdict"]},
        )
        summary = next(item for item in report["terminal_summary"] if item["terminal_id"] == terminal_id)
        check(
            summary["admission_verdict"] == expected["expected_verdict"],
            f"{terminal_id}: 终端清单裁决同步",
            summary,
        )
        check(
            summary.get("current_manifest_network_fetch_bytes")
            == verification["metrics"]["network_fetch_bytes_current_manifest"]
            and summary.get("missing_layer_bytes") == verification["metrics"]["missing_layer_bytes"],
            f"{terminal_id}: 终端清单网络字节口径与逐层汇总一致",
            {
                "summary": {
                    "current": summary.get("current_manifest_network_fetch_bytes"),
                    "missing": summary.get("missing_layer_bytes"),
                },
                "metrics": {
                    "current": verification["metrics"]["network_fetch_bytes_current_manifest"],
                    "missing": verification["metrics"]["missing_layer_bytes"],
                },
            },
        )

        expected_version = expected["expected_rollback_version"]
        if expected_version:
            check(
                rollback["status"] == "FOUND"
                and rollback["candidate"]["version"] == expected_version
                and admission["rollback_candidate_version"] == expected_version,
                f"{terminal_id}: 回退候选版本正确",
                {"expected": expected_version, "rollback": rollback.get("candidate")},
            )
            history = load_history(DATA / "history.json")
            candidate_version = next(v for v in history.versions if v.version == expected_version)
            manifest = load_manifest(DATA / "manifest.json")
            cache = load_cache_state(DATA / "terminals" / terminal_id / "cache_state.json")
            topology = build_topology(manifest.layers)
            verification_direct = verify_manifest(manifest, cache, topology)
            rollback_direct = evaluate_rollback(manifest, cache, verification_direct, history)
            candidate_checks = [
                inspect_layer(spec, cache, active_version=expected_version)
                for spec in candidate_version.layers
            ]
            check(
                all(check["status"] == "PASSED" for check in candidate_checks),
                f"{terminal_id}: 候选版本全部层指纹独立复核通过",
                [
                    {"layer_id": spec.layer_id, "status": check["status"], "type": check["failure_type"]}
                    for spec, check in zip(candidate_version.layers, candidate_checks)
                    if check["status"] != "PASSED"
                ],
            )
            reuse = rollback["reuse"]
            check(
                reuse["candidate_reused_count"] >= 20 and reuse["cross_version_reusable_count"] >= 20,
                f"{terminal_id}: 共享层跨版本复用清单非空且按引用计数输出",
                {"candidate_reused": reuse["candidate_reused_count"], "cross_reusable": reuse["cross_version_reusable_count"]},
            )
            shared_root_refs = next(
                item for item in reuse["reference_counts"] if item["layer_id"] == "L001"
            )
            check(
                shared_root_refs["reference_count"] >= 4,
                f"{terminal_id}: L001 多版本引用计数正确",
                shared_root_refs,
            )
        elif expected["expected_rollback_reason_code"]:
            check(
                rollback["status"] == "NO_CANDIDATE"
                and rollback["reason_code"] == expected["expected_rollback_reason_code"]
                and admission["rollback_reason_code"] == expected["expected_rollback_reason_code"],
                f"{terminal_id}: 无回退原因码分类正确",
                {"expected": expected["expected_rollback_reason_code"], "actual": rollback.get("reason_code")},
            )

    t03 = terminals["T03_ONE_GAP"]
    one_gap_length = manifest_truth["L023"]["length"]
    check(
        t03["admission"]["verdict"] == "需补取"
        and len(t03["verification"]["diagnostics"]) == 1
        and t03["admission"]["estimated_network_fetch_bytes"] == one_gap_length
        and t03["admission"]["current_manifest_network_fetch_bytes"] == one_gap_length,
        "单层补取分支字节量等于缺失层长度",
        {"length": one_gap_length, "bytes": t03["admission"]["estimated_network_fetch_bytes"]},
    )
    t01_direct = terminals["T01_SILENT_CORRUPT"]
    t01_corrupt_bytes = t01_direct["verification"]["diagnostics"][0]["expected_length"]
    check(
        t01_direct["admission"]["current_manifest_network_fetch_bytes"] == t01_corrupt_bytes
        and t01_direct["admission"]["estimated_network_fetch_bytes"] == 0,
        "静默损坏保留当前清单补取字节，本地回退候选动作字节为零",
        {
            "current_bytes": t01_direct["admission"]["current_manifest_network_fetch_bytes"],
            "action_bytes": t01_direct["admission"]["estimated_network_fetch_bytes"],
            "corrupt_length": t01_corrupt_bytes,
        },
    )
    t02 = terminals["T02_MULTI_GAP"]
    check(
        t02["admission"]["verdict"] == "需补取"
        and len(t02["verification"]["diagnostics"]) == 2
        and t02["admission"]["basis_failure_types"] == ["CACHE_GAP"],
        "多依赖缺失分支仅判定缓存缺口并进入补取",
    )
    t01 = terminals["T01_SILENT_CORRUPT"]
    check(
        t01["admission"]["verdict"] == "需回退"
        and t01["admission"]["basis_failure_types"] == ["SILENT_CORRUPTION"]
        and t01["admission"]["rollback_candidate_version"] == "v2026.11.10",
        "静默损坏分支进入回退并给出候选",
    )
    t00 = terminals["T00_READY"]
    check(t00["admission"]["verdict"] == "可装载" and t00["admission"]["admission_allowed"] is True, "全通过分支允许装载")
    t04 = terminals["T04_MIXED_NO_ROLLBACK"]
    check(
        set(t04["admission"]["basis_failure_types"]) == {"CACHE_GAP", "SILENT_CORRUPTION"},
        "混合失败终端附全失败类型",
    )

    invalid_output = OUTPUTS / "edge_invalid_result.json"
    invalid_run = run_cli(
        "verify",
        "--manifest", str(DATA / "edge_cases" / "invalid_manifest.json"),
        "--cache", str(DATA / "terminals" / "T00_READY" / "cache_state.json"),
        "--history", str(DATA / "history.json"),
        "--event", str(DATA / "classroom_event.json"),
        output=invalid_output,
    )
    invalid_result = load_json(invalid_output)
    check(invalid_run.returncode == 2, "非法字段 CLI 以拒绝码退出", invalid_run.returncode)
    check(invalid_result.get("business_code") == "E_INVALID_INPUT", "非法字段业务码", invalid_result.get("business_code"))
    error_fields = {(error["layer_id"], error["field"], error["code"]) for error in invalid_result.get("errors", [])}
    check(
        ("E002_MISSING_FP", "fingerprint", "E_MISSING_FINGERPRINT") in error_fields
        and ("E003_BAD_LENGTH", "length", "E_INVALID_LENGTH") in error_fields
        and ("E004_BAD_FP", "fingerprint", "E_INVALID_FINGERPRINT_FORMAT") in error_fields,
        "错误明细带层标识与字段名",
        sorted(error_fields),
    )
    check("admission" not in invalid_result, "非法输入不写准入结论", invalid_result)

    broken_output = OUTPUTS / "edge_dep_broken_result.json"
    broken_run = run_cli(
        "verify",
        "--manifest", str(DATA / "edge_cases" / "dep_broken_manifest.json"),
        "--cache", str(DATA / "terminals" / "T00_READY" / "cache_state.json"),
        "--history", str(DATA / "history.json"),
        "--event", str(DATA / "classroom_event.json"),
        output=broken_output,
    )
    broken_result = load_json(broken_output)
    check(broken_run.returncode == 3, "依赖损坏 CLI 以 E_DEP_BROKEN 退出", broken_run.returncode)
    check(broken_result.get("business_code") == "E_DEP_BROKEN", "依赖环/悬空业务码", broken_result.get("business_code"))
    broken_text = json.dumps(broken_result, ensure_ascii=False)
    check(
        all(layer in broken_text for layer in ("D1", "D2", "D3", "DANGLING_X")),
        "E_DEP_BROKEN 指出环与悬空涉及层",
    )

    incomplete_output = OUTPUTS / "edge_history_incomplete_result.json"
    incomplete_run = run_cli(
        "verify",
        "--manifest", str(DATA / "manifest.json"),
        "--cache", str(DATA / "terminals" / "T03_ONE_GAP" / "cache_state.json"),
        "--history", str(DATA / "edge_cases" / "history_only_incomplete.json"),
        "--event", str(DATA / "classroom_event.json"),
        output=incomplete_output,
    )
    incomplete_result = load_json(incomplete_output)
    check(incomplete_run.returncode == 0, "历史不完整夹具可正常裁决", incomplete_run.returncode)
    check(
        incomplete_result["rollback"]["status"] == "NO_CANDIDATE"
        and incomplete_result["rollback"]["reason_code"] == "RB_HISTORY_INCOMPLETE",
        "无候选原因区分历史版本自身不完整",
        incomplete_result["rollback"].get("reason_code"),
    )

    passed_count = sum(1 for item in checks if item["passed"])
    acceptance_report = {
        "passed": passed_count == len(checks),
        "total_checks": len(checks),
        "passed_checks": passed_count,
        "failed_checks": len(checks) - passed_count,
        "checks": checks,
    }
    (OUTPUTS / "acceptance_report.json").write_text(
        json.dumps(acceptance_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"验收核对完成: {passed_count}/{len(checks)} 项通过")
    print(f"详细报告: {OUTPUTS / 'acceptance_report.json'}")
    return 0 if acceptance_report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
