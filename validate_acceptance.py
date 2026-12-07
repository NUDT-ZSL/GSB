"""Run the acceptance checks without merely trusting the generated report."""

from __future__ import annotations

import sys

import numpy as np

from fp32_reference import full_error_report, reference_rope_reorder
from fused_rope_reorder import build_block_plan, fused_rope_reorder
from reporting import FP32_TOLERANCE, build_main_report
from rope_spec import canonical_json_dumps, write_json
from generate_report import ARTIFACT_DIR, MAIN_CONFIG
from sample_generator import generate_defect_tensors


def main() -> int:
    first, q, k = build_main_report(MAIN_CONFIG)
    second, _, _ = build_main_report(MAIN_CONFIG)
    deterministic = canonical_json_dumps(first) == canonical_json_dumps(second)

    plan = build_block_plan(MAIN_CONFIG)
    plan_report = plan.to_dict()
    fused = fused_rope_reorder(
        q,
        k,
        MAIN_CONFIG,
        plan=plan,
    )
    reference = reference_rope_reorder(q, k, MAIN_CONFIG)
    errors = full_error_report(
        fused.query,
        fused.key,
        reference.query,
        reference.key,
        FP32_TOLERANCE,
    )
    q2, k2 = generate_defect_tensors(MAIN_CONFIG)
    generation_equal = bool(
        np.array_equal(q, q2)
        and np.array_equal(k, k2)
        and q.strides == q2.strides
        and k.strides == k2.strides
    )

    checks = {
        "block_plan_complete": plan_report["coverage"]["complete"],
        "block_plan_non_overlapping": plan_report["coverage"]["non_overlapping"],
        "row_mapping_unique": plan_report["row_mapping_unique"],
        "element_mapping_unique": plan_report["element_mapping"][
            "all_destination_elements_assigned_once"
        ],
        "fused_output_is_c_contiguous": bool(
            fused.query.flags.c_contiguous and fused.key.flags.c_contiguous
        ),
        "fixed_seed_generation_reproducible": generation_equal,
        "fp32_errors_within_tolerance": errors["all_elements_within_tolerance"],
        "stability_cases_passed": all(
            case["passed"] for case in first["stability_cases"]
        ),
        "deterministic_report_repeatable": deterministic,
    }
    result = {
        "schema_version": "1.0.0",
        "acceptance": checks,
        "passed": all(checks.values()),
        "block_plan": {
            "total_blocks": plan_report["total_blocks"],
            "boundary_block_count": len(plan_report["boundary_blocks"]),
            "coverage": plan_report["coverage"],
            "row_mapping_sha256": plan_report["row_mapping_sha256"],
        },
        "fp32_error_report": errors,
        "stability_conclusions": {
            case["name"]: {
                "passed": case["passed"],
                "conclusion": case["conclusion"],
            }
            for case in first["stability_cases"]
        },
    }
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    write_json(ARTIFACT_DIR / "acceptance_report.json", result)
    for name, passed in checks.items():
        print(f"{name}: {passed}")
    print(f"acceptance: {'PASS' if result['passed'] else 'FAIL'}")
    print(f"report: {ARTIFACT_DIR / 'acceptance_report.json'}")
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
