#!/usr/bin/env python3
"""逐区段/逐记录正确性比对：C 内核结果 vs 独立 Python 参考 vs edge 生成期预期。

可作为库被 tools/acceptance.py 与 tests/test_contract.py 复用，也可直接 CLI：
  python3 tools/validate.py --root build/corpus/base --binary build/glacier \
      --report build/acceptance/validate-base.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Any

TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if TOOLS_DIR not in sys.path:
    sys.path.insert(0, TOOLS_DIR)

import reference as reference_mod  # noqa: E402

RATE_TOL = 1e-9


def load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def read_jsonl(path: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def compare_results(reference: dict[str, Any], candidate: dict[str, Any],
                    tol: float = RATE_TOL) -> dict[str, Any]:
    ref_sections = reference.get("sections", [])
    cand_sections = candidate.get("sections", [])
    mismatches: list[dict[str, Any]] = []
    max_rel_err = 0.0

    ref_ids = [section["id"] for section in ref_sections]
    cand_ids = [section["id"] for section in cand_sections]
    order_match = ref_ids == cand_ids
    if not order_match:
        mismatches.append({"kind": "section_order_or_set", "reference_ids": ref_ids,
                           "candidate_ids": cand_ids})

    cand_by_id = {section["id"]: section for section in cand_sections}
    for ref in ref_sections:
        section_id = ref["id"]
        cand = cand_by_id.get(section_id)
        if cand is None:
            mismatches.append({"kind": "missing_section", "section_id": section_id})
            continue
        section_errors: list[str] = []
        for field in ("assigned_count", "effective_count", "flags", "status"):
            if ref.get(field) != cand.get(field):
                section_errors.append(f"{field}: ref={ref.get(field)!r} cand={cand.get(field)!r}")
        ref_rate = ref.get("rate_m_per_day")
        cand_rate = cand.get("rate_m_per_day")
        if ref_rate is None:
            if cand_rate is not None:
                section_errors.append(f"rate: ref=null cand={cand_rate!r}")
        else:
            if cand_rate is None:
                section_errors.append(f"rate: ref={ref_rate!r} cand=null")
            else:
                denom = max(abs(float(ref_rate)), 1e-300)
                rel_err = abs(float(cand_rate) - float(ref_rate)) / denom
                max_rel_err = max(max_rel_err, rel_err)
                if rel_err > tol:
                    section_errors.append(
                        f"rate rel_err={rel_err:.3e} > {tol:.0e} "
                        f"ref={ref_rate!r} cand={cand_rate!r}")
        if section_errors:
            mismatches.append({"kind": "section", "section_id": section_id,
                               "errors": section_errors})

    for field in ("record_count", "assigned_count_total", "unassigned_count",
                  "min_effective_samples"):
        if reference.get(field) != candidate.get(field):
            mismatches.append({"kind": "total", "field": field,
                               "reference": reference.get(field),
                               "candidate": candidate.get(field)})

    diff_sections = sum(1 for item in mismatches if item.get("kind") == "section")
    return {
        "passed": not mismatches,
        "tol": tol,
        "max_rate_rel_err": max_rel_err,
        "diff_section_count": diff_sections,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
        "section_order_match": order_match,
    }


def compare_assignments(reference_rows: list[dict[str, Any]],
                        candidate_rows: list[dict[str, Any]]) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    if len(reference_rows) != len(candidate_rows):
        errors.append({"kind": "row_count", "reference": len(reference_rows),
                       "candidate": len(candidate_rows)})
    count = min(len(reference_rows), len(candidate_rows))
    by_id_candidate = {row["id"]: row.get("section_id") for row in candidate_rows}
    for index in range(count):
        ref_row = reference_rows[index]
        cand_row = candidate_rows[index]
        if ref_row["id"] != cand_row["id"]:
            errors.append({"kind": "id_order", "index": index,
                           "reference_id": ref_row["id"], "candidate_id": cand_row["id"]})
        if ref_row.get("section_id") != cand_row.get("section_id"):
            errors.append({"kind": "attribution", "id": ref_row["id"],
                           "reference_section": ref_row.get("section_id"),
                           "candidate_section": cand_row.get("section_id")})
        if len(errors) >= 20:
            break
    attribution_errors = sum(1 for item in errors if item.get("kind") == "attribution")
    return {
        "passed": not errors,
        "records_checked": len(reference_rows),
        "attribution_error_count": attribution_errors,
        "errors": errors,
    }


def check_edge_expectations(root: str, candidate_result: dict[str, Any],
                            candidate_assignments: list[dict[str, Any]]) -> dict[str, Any]:
    path = os.path.join(root, "edge_expectations.json")
    if not os.path.exists(path):
        return {"applicable": False, "passed": True}
    expectations = load_json(path)
    assignment_by_id = {row["id"]: row.get("section_id") for row in candidate_assignments}
    result_by_id = {section["id"]: section for section in candidate_result.get("sections", [])}
    errors: list[dict[str, Any]] = []

    for item in expectations.get("records", []):
        record_id = item["id"]
        actual = assignment_by_id.get(record_id, "<missing>")
        expected = item["expected_section_id"]
        if actual != expected:
            errors.append({"kind": "boundary_attribution", "id": record_id,
                           "expected": expected, "actual": actual})

    for section_exp in expectations.get("section_expectations", []):
        section_id = section_exp["section_id"]
        section = result_by_id.get(section_id)
        if section is None:
            errors.append({"kind": "missing_expected_section", "section_id": section_id})
            continue
        field_map = {
            "expected_assigned": "assigned_count",
            "expected_effective": "effective_count",
            "expected_flags": "flags",
            "expected_status": "status",
        }
        for expected_key, actual_key in field_map.items():
            if section.get(actual_key) != section_exp[expected_key]:
                errors.append({"kind": "edge_section_field", "section_id": section_id,
                               "field": actual_key, "expected": section_exp[expected_key],
                               "actual": section.get(actual_key)})
        expected_rate = section_exp.get("expected_rate")
        actual_rate = section.get("rate_m_per_day")
        if expected_rate is None:
            if actual_rate is not None:
                errors.append({"kind": "edge_rate", "section_id": section_id,
                               "expected": None, "actual": actual_rate})
        elif actual_rate is None:
            errors.append({"kind": "edge_rate", "section_id": section_id,
                           "expected": expected_rate, "actual": None})
        else:
            rel = abs(float(actual_rate) - float(expected_rate)) / max(abs(float(expected_rate)), 1e-300)
            if rel > RATE_TOL:
                errors.append({"kind": "edge_rate_rel", "section_id": section_id,
                               "rel_err": rel, "expected": expected_rate,
                               "actual": actual_rate})

    return {
        "applicable": True,
        "passed": not errors,
        "curated_records": len(expectations.get("records", [])),
        "curated_sections": len(expectations.get("section_expectations", [])),
        "errors": errors[:50],
    }


def run_kernel_process(binary: str, root: str, kernel: str, out_dir: str,
                       batch_id: str = "", extra_args: list[str] | None = None
                       ) -> tuple[dict[str, Any], str, str]:
    os.makedirs(out_dir, exist_ok=True)
    result_path = os.path.join(out_dir, f"c-{kernel}-result.json")
    assignments_path = os.path.join(out_dir, f"c-{kernel}-assignments.jsonl")
    command = [
        binary, "process",
        "--records", os.path.join(root, "records.jsonl"),
        "--windows", os.path.join(root, "windows.json"),
        "--rules", os.path.join(root, "weight_rules.json"),
        "--result", result_path,
        "--assignments", assignments_path,
        "--kernel", kernel,
    ]
    if batch_id:
        command += ["--batch-id", batch_id]
    if extra_args:
        command += extra_args
    completed = subprocess.run(command, capture_output=True, text=True, timeout=300)
    if completed.returncode != 0:
        raise RuntimeError(f"kernel {kernel} failed ({completed.returncode}): "
                           f"{completed.stderr.strip() or completed.stdout.strip()}")
    summary_line = completed.stdout.strip().splitlines()[-1]
    summary = json.loads(summary_line)
    return summary, result_path, assignments_path


def validate_package(root: str, binary: str, kernels: tuple[str, ...] = ("fast", "naive"),
                     out_dir: str | None = None, tol: float = RATE_TOL) -> dict[str, Any]:
    out_dir = out_dir or os.path.join(root, "validation")
    os.makedirs(out_dir, exist_ok=True)
    config_path = os.path.join(root, "config.json")
    config = load_json(config_path) if os.path.exists(config_path) else {}
    batch_id = config.get("batch_id", "")

    reference_result, reference_assignments = reference_mod.build_reference(root)
    ref_result_path = os.path.join(out_dir, "reference-result.json")
    ref_assign_path = os.path.join(out_dir, "reference-assignments.jsonl")
    with open(ref_result_path, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(reference_result, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    with open(ref_assign_path, "w", encoding="utf-8", newline="\n") as handle:
        for row in reference_assignments:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")

    report: dict[str, Any] = {
        "root": os.path.abspath(root),
        "batch_id": batch_id,
        "record_count": reference_result["record_count"],
        "section_count": len(reference_result["sections"]),
        "tol": tol,
        "kernels": {},
        "passed": True,
    }
    for kernel in kernels:
        summary, result_path, assignments_path = run_kernel_process(
            binary, root, kernel, out_dir, batch_id)
        candidate_result = load_json(result_path)
        candidate_assignments = read_jsonl(assignments_path)
        result_check = compare_results(reference_result, candidate_result, tol=tol)
        assignment_check = compare_assignments(reference_assignments, candidate_assignments)
        edge_check = check_edge_expectations(root, candidate_result, candidate_assignments)
        kernel_report = {
            "summary": summary,
            "result_comparison": result_check,
            "assignment_comparison": assignment_check,
            "edge_expectations": edge_check,
            "passed": result_check["passed"] and assignment_check["passed"] and edge_check["passed"],
        }
        report["kernels"][kernel] = kernel_report
        report["passed"] = report["passed"] and kernel_report["passed"]
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="C 内核 vs 独立参考正确性比对")
    parser.add_argument("--root", required=True)
    parser.add_argument("--binary", default="build/glacier")
    parser.add_argument("--report", default=None)
    parser.add_argument("--kernels", default="fast,naive", help="逗号分隔")
    args = parser.parse_args()

    root = os.path.abspath(args.root)
    binary = os.path.abspath(args.binary)
    kernels = tuple(item.strip() for item in args.kernels.split(",") if item.strip())
    report = validate_package(root, binary, kernels=kernels)
    report_text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        os.makedirs(os.path.dirname(os.path.abspath(args.report)), exist_ok=True)
        with open(args.report, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(report_text + "\n")
    fast = report["kernels"].get("fast", {})
    comparison = fast.get("result_comparison", {})
    assignment = fast.get("assignment_comparison", {})
    edge = fast.get("edge_expectations", {})
    print(json.dumps({
        "ok": report["passed"],
        "root": root,
        "record_count": report["record_count"],
        "section_count": report["section_count"],
        "max_rate_rel_err": comparison.get("max_rate_rel_err"),
        "diff_section_count": comparison.get("diff_section_count"),
        "attribution_error_count": assignment.get("attribution_error_count"),
        "edge_passed": edge.get("passed"),
        "edge_curated_records": edge.get("curated_records"),
    }, ensure_ascii=False))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
