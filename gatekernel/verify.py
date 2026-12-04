"""Determinism double-run and independent reference cross-checks."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .canonical import canonical_json, load_json, write_json
from .case import Case
from .engine import GateKernel, canonical_fingerprint

REPO_ROOT = Path(__file__).resolve().parent.parent
REFERENCE_TOOL = REPO_ROOT / "tools" / "reference_exec.py"


def _check(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {"name": name, "status": "PASS" if passed else "FAIL", **details}


def run_determinism(case: Case, outdir: Path) -> dict[str, Any]:
    """Run the same case twice on fresh databases and compare canonical results."""
    det_dir = outdir / "determinism"
    det_dir.mkdir(parents=True, exist_ok=True)

    def one_run(run_id: str, db_name: str) -> dict[str, Any]:
        kernel = GateKernel(case, det_dir / db_name, run_id=run_id)
        try:
            record = kernel.run()
        finally:
            kernel.close()
        lock_release_lists = [
            {
                "rollback_seq": rb["rollback_seq"],
                "target_savepoint": rb["target_savepoint"],
                "released_lock_ids": sorted(item["lock_id"] for item in rb["locks"]["released"]),
                "retained_lock_ids": sorted(item["lock_id"] for item in rb["locks"]["retained"]),
            }
            for rb in record["rollbacks"]
        ]
        verdict_list = [
            {"rollback_seq": item["rollback_seq"], "decision": item["decision"],
             "reason_code": item["reason_code"]}
            for item in record["adjudications"]
        ]
        return {
            "run_id": run_id,
            "fingerprint": record["fingerprint"],
            "outcome": record["outcome"]["decision"],
            "outcome_reason": record["outcome"]["reason_code"],
            "row_version_set": record["row_versions"]["final_tables"],
            "lock_release_lists": lock_release_lists,
            "verdicts": verdict_list,
        }

    run_a = one_run("repeat-a", "repeat_a.db")
    run_b = one_run("repeat-b", "repeat_b.db")
    identical = (
        run_a["fingerprint"] == run_b["fingerprint"]
        and canonical_json(run_a["row_version_set"]) == canonical_json(run_b["row_version_set"])
        and canonical_json(run_a["lock_release_lists"]) == canonical_json(run_b["lock_release_lists"])
        and canonical_json(run_a["verdicts"]) == canonical_json(run_b["verdicts"])
        and run_a["outcome"] == run_b["outcome"]
    )
    report = {
        "format": "gate-kernel/determinism-v1",
        "identical": identical,
        "run_count": 2,
        "comparison_keys": [
            "fingerprint", "row_version_set", "lock_release_lists", "verdicts", "outcome"
        ],
        "runs": [
            {key: value for key, value in run_a.items() if key != "row_version_set"},
            {key: value for key, value in run_b.items() if key != "row_version_set"},
        ],
        "row_version_set_a": run_a["row_version_set"],
        "row_version_set_b": run_b["row_version_set"],
        "lock_release_lists_a": run_a["lock_release_lists"],
        "lock_release_lists_b": run_b["lock_release_lists"],
        "verdicts_a": run_a["verdicts"],
        "verdicts_b": run_b["verdicts"],
    }
    write_json(outdir / "determinism.json", report)
    return report


def run_reference_subprocess(case_path: Path, outdir: Path) -> dict[str, Any]:
    ref_out = outdir / "reference_result.json"
    ref_db = outdir / "reference.db"
    cmd = [
        sys.executable,
        str(REFERENCE_TOOL),
        "--case",
        str(case_path.resolve()),
        "--out",
        str(ref_out),
        "--db",
        str(ref_db),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return {
            "ok": False,
            "error": "reference executor failed",
            "returncode": proc.returncode,
            "stdout": proc.stdout[-2000:],
            "stderr": proc.stderr[-4000:],
        }
    return {"ok": True, "result": load_json(str(ref_out)), "path": str(ref_out)}


def _normalize_compact_diff(diff: dict[str, Any]) -> dict[str, Any]:
    normalized: dict[str, Any] = {}
    for view, payload in diff.items():
        restored = sorted(
            (canonical_json(item) for item in payload.get("restored", [])),
        )
        normalized[view] = {
            "disappeared": sorted(payload.get("disappeared", [])),
            "restored": restored,
        }
    return normalized


def compare_kernel_reference(record: dict[str, Any], ref: dict[str, Any]) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    kernel_outcome = record["outcome"]
    ref_outcome = ref["outcome"]
    checks.append(
        _check(
            "final_outcome_match",
            kernel_outcome["decision"] == ref_outcome["decision"]
            and kernel_outcome["reason_code"] == ref_outcome["reason_code"],
            kernel={
                "decision": kernel_outcome["decision"],
                "reason_code": kernel_outcome["reason_code"],
            },
            reference={
                "decision": ref_outcome["decision"],
                "reason_code": ref_outcome["reason_code"],
            },
        )
    )

    kernel_tables = record["row_versions"]["final_tables"]
    ref_tables = ref["final_tables"]
    tables_match = canonical_json(kernel_tables) == canonical_json(ref_tables)
    table_diffs = []
    for table in sorted(set(kernel_tables) | set(ref_tables)):
        if canonical_json(kernel_tables.get(table)) != canonical_json(ref_tables.get(table)):
            table_diffs.append(table)
    checks.append(
        _check(
            "final_row_version_set_match",
            tables_match,
            mismatched_tables=table_diffs,
            kernel_digest=_tables_digest(kernel_tables),
            reference_digest=_tables_digest(ref_tables),
        )
    )

    kernel_rbs = record.get("rollbacks", [])
    ref_rbs = ref.get("rollbacks", [])
    checks.append(
        _check(
            "rollback_count_match",
            len(kernel_rbs) == len(ref_rbs),
            kernel_count=len(kernel_rbs),
            reference_count=len(ref_rbs),
        )
    )

    prior_scope_step_ids: set[str] = set()
    for index, (krb, rrb) in enumerate(zip(kernel_rbs, ref_rbs), start=1):
        tag = f"rollback_{index}"
        checks.append(
            _check(
                f"{tag}_target_match",
                krb["target_savepoint"] == rrb["target_savepoint"],
                kernel=krb["target_savepoint"],
                reference=rrb["target_savepoint"],
            )
        )

        before_match = canonical_json(krb.get("data_snapshot_before")) == canonical_json(
            rrb.get("data_before")
        )
        after_match = canonical_json(krb.get("data_snapshot_after")) == canonical_json(
            rrb.get("data_after")
        )
        checks.append(
            _check(
                f"{tag}_data_snapshot_before_match",
                before_match,
                kernel_digest=_tables_digest(krb.get("data_snapshot_before")),
                reference_digest=_tables_digest(rrb.get("data_before")),
            )
        )
        checks.append(
            _check(
                f"{tag}_data_snapshot_after_match",
                after_match,
                kernel_digest=_tables_digest(krb.get("data_snapshot_after")),
                reference_digest=_tables_digest(rrb.get("data_after")),
            )
        )

        k_released = _lock_tuple_set(krb["locks"]["released"])
        r_released = _lock_tuple_set(rrb["locks_released"])
        k_retained = _lock_tuple_set(krb["locks"]["retained"])
        r_retained = _lock_tuple_set(rrb["locks_retained"])
        checks.append(
            _check(
                f"{tag}_lock_release_list_match",
                k_released == r_released,
                kernel=sorted(k_released),
                reference=sorted(r_released),
            )
        )
        checks.append(
            _check(
                f"{tag}_lock_retain_list_match",
                k_retained == r_retained,
                kernel=sorted(k_retained),
                reference=sorted(r_retained),
            )
        )

        k_diff = _normalize_compact_diff(krb["views"]["compact_diff"])
        r_diff = _normalize_compact_diff(rrb["views_compact_diff"])
        checks.append(
            _check(
                f"{tag}_session_view_diff_match",
                canonical_json(k_diff) == canonical_json(r_diff),
                kernel=k_diff,
                reference=r_diff,
            )
        )

        k_verdict = krb.get("adjudication") or {}
        r_verdict = rrb.get("adjudication") or {}
        checks.append(
            _check(
                f"{tag}_adjudication_match",
                k_verdict.get("decision") == r_verdict.get("decision")
                and k_verdict.get("reason_code") == r_verdict.get("reason_code"),
                kernel={"decision": k_verdict.get("decision"), "reason": k_verdict.get("reason_code")},
                reference={"decision": r_verdict.get("decision"), "reason": r_verdict.get("reason_code")},
            )
        )

        scope_ids = set(krb["scope"]["step_ids"])
        overlap = scope_ids & prior_scope_step_ids
        checks.append(
            _check(
                f"{tag}_scope_no_repeat_undo",
                not overlap,
                scope_step_ids=sorted(scope_ids),
                overlap_with_previous_rollbacks=sorted(overlap),
            )
        )
        prior_scope_step_ids |= scope_ids

    # Determinism is attached by the CLI; when comparing a standalone record
    # without it, this check is reported as skipped via caller.
    return checks


def _tables_digest(tables: dict[str, list[dict[str, Any]]] | None) -> str:
    return canonical_json(tables or {})[:16]


def _lock_tuple_set(records: list[dict[str, Any]]) -> set[tuple[Any, ...]]:
    result = set()
    for item in records or []:
        result.add(
            (
                str(item.get("lock_id")),
                str(item.get("resource_key")),
                str(item.get("mode")),
                str(item.get("owner_savepoint") or ""),
            )
        )
    return result


def verify_case(
    case: Case,
    case_path: Path,
    kernel_record: dict[str, Any],
    outdir: Path,
    *,
    determinism: dict[str, Any] | None = None,
) -> dict[str, Any]:
    outdir.mkdir(parents=True, exist_ok=True)
    reference_run = run_reference_subprocess(case_path, outdir)
    checks: list[dict[str, Any]] = []
    if not reference_run.get("ok"):
        checks.append(_check("independent_reference_execution", False, **{
            key: value for key, value in reference_run.items() if key != "ok"
        }))
        verification = {
            "format": "gate-kernel/verification-v1",
            "status": "FAIL",
            "case_id": case.case_id,
            "checks": checks,
        }
        write_json(outdir / "verification.json", verification)
        return verification

    ref_record = reference_run["result"]
    checks.append(_check("independent_reference_execution", True,
                         tool=str(REFERENCE_TOOL), result=reference_run["path"]))
    checks.extend(compare_kernel_reference(kernel_record, ref_record))

    if determinism is not None:
        checks.append(
            _check(
                "repeat_run_determinism",
                bool(determinism.get("identical")),
                fingerprint_a=determinism["runs"][0]["fingerprint"],
                fingerprint_b=determinism["runs"][1]["fingerprint"],
            )
        )
        main_fp = kernel_record.get("fingerprint")
        checks.append(
            _check(
                "main_run_matches_repeat_fingerprints",
                main_fp in {determinism["runs"][0]["fingerprint"], determinism["runs"][1]["fingerprint"]},
                main_fingerprint=main_fp,
                repeat_fingerprints=[run["fingerprint"] for run in determinism["runs"]],
            )
        )

    status = "PASS" if all(check["status"] == "PASS" for check in checks) else "FAIL"
    verification = {
        "format": "gate-kernel/verification-v1",
        "status": status,
        "case_id": case.case_id,
        "check_count": len(checks),
        "passed": sum(1 for check in checks if check["status"] == "PASS"),
        "failed": sum(1 for check in checks if check["status"] == "FAIL"),
        "checks": checks,
    }
    write_json(outdir / "verification.json", verification)
    return verification
