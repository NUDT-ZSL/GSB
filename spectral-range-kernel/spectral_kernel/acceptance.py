"""Acceptance checks for the fixed-seed generated sample."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .compare import compare_read_report
from .errors import AcceptanceError
from .kernel import build_run_report, deterministic_run_id
from .ledger import Ledger
from .repository import load_image_bundle, load_request_file, load_optional_json, EXPECTED_CANDIDATES, REFERENCE_CANDIDATES


def _interval_projection(interval: dict[str, Any], include_source: bool) -> dict[str, Any]:
    projection = {
        "start_key": interval["start_key"],
        "end_key": interval["end_key"],
        "reason_code": interval["reason_code"],
        "subreason": interval["subreason"],
    }
    if include_source:
        projection["source_block_ids"] = interval.get("source_block_ids", [])
    return projection


def run_acceptance(
    image_dir: str | Path,
    requests_path: str | Path,
    *,
    ledger_path: str | Path | None = None,
    comparison_output: str | Path | None = None,
) -> dict[str, Any]:
    bundle = load_image_bundle(image_dir)
    request_file = load_request_file(requests_path)
    run_id = deterministic_run_id(bundle.root, request_file.path)
    report = build_run_report(bundle, request_file, run_id)

    ledger: Ledger | None = None
    if ledger_path is not None:
        ledger = Ledger(ledger_path)
        ledger.write_read_report(report, bundle.root, request_file.path)

    expected_payload = load_optional_json(bundle.root, EXPECTED_CANDIDATES)
    if not isinstance(expected_payload, dict) or not isinstance(expected_payload.get("requests"), dict):
        raise AcceptanceError("映像目录缺少 expected_acceptance.json", code="E_ACCEPTANCE_EXPECTED_MISSING")
    reference_payload = load_optional_json(bundle.root, REFERENCE_CANDIDATES)
    comparison = compare_read_report(bundle, report, reference_payload)
    if ledger is not None:
        ledger.write_comparison(comparison)
        ledger.close()
    if comparison_output is not None:
        target = Path(comparison_output).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(comparison, ensure_ascii=False, sort_keys=False, indent=2) + "\n",
            encoding="utf-8",
        )

    checks: list[dict[str, Any]] = []
    failures: list[str] = []
    actual_by_id = {request["request_id"]: request for request in report["requests"]}

    def check(name: str, condition: bool, detail: Any = None) -> None:
        checks.append({"name": name, "ok": bool(condition), "detail": detail})
        if not condition:
            failures.append(f"{name}: {detail}")

    expected_requests = expected_payload["requests"]
    check(
        "request_count",
        report["summary"]["request_count"] == len(expected_requests),
        {
            "actual": report["summary"]["request_count"],
            "expected": len(expected_requests),
        },
    )

    total_expected_results = 0
    total_expected_block_missing_keys = 0
    for request_id, expected in expected_requests.items():
        actual = actual_by_id.get(request_id)
        if actual is None:
            check(f"{request_id}:exists", False, "报告中缺少该请求")
            continue
        check(f"{request_id}:status", actual["status"] == "SUCCESS", actual.get("error"))
        parsed = actual.get("parsed_range") or {}
        check(
            f"{request_id}:selected_version",
            parsed.get("selected_version") == expected["selected_version"],
            {"actual": parsed.get("selected_version"), "expected": expected["selected_version"]},
        )
        summary = actual.get("summary", {})
        check(
            f"{request_id}:result_count",
            summary.get("result_count") == expected["result_count"],
            {"actual": summary.get("result_count"), "expected": expected["result_count"]},
        )
        check(
            f"{request_id}:decoded_block_count",
            summary.get("decoded_block_count") == expected["decoded_block_count"],
            {
                "actual": summary.get("decoded_block_count"),
                "expected": expected["decoded_block_count"],
            },
        )
        check(
            f"{request_id}:hit_block_ids",
            actual.get("hit_block_ids") == expected["hit_block_ids"],
            {"actual": actual.get("hit_block_ids"), "expected": expected["hit_block_ids"]},
        )

        status_by_block = {
            block["block_id"]: block.get("status") for block in actual.get("block_accounts", [])
        }
        for block_id, expected_status in expected.get("block_status", {}).items():
            check(
                f"{request_id}:block_status:{block_id}",
                status_by_block.get(block_id) == expected_status,
                {"actual": status_by_block.get(block_id), "expected": expected_status},
            )

        replacement_by_primary = {
            block["block_id"]: block.get("replacement_block_id")
            for block in actual.get("block_accounts", [])
            if block.get("classification") == "corrupt"
        }
        for primary_id, expected_replica in expected.get("replacement", {}).items():
            check(
                f"{request_id}:replacement:{primary_id}",
                replacement_by_primary.get(primary_id) == expected_replica,
                {
                    "actual": replacement_by_primary.get(primary_id),
                    "expected": expected_replica,
                },
            )

        expected_intervals = expected.get("unreadable", [])
        actual_intervals = actual.get("unreadable_intervals", [])
        projected_actual = [
            _interval_projection(interval, bool(item.get("source_block_ids")))
            for interval, item in zip(actual_intervals, expected_intervals)
        ]
        projected_expected = [
            _interval_projection(item, bool(item.get("source_block_ids")))
            for item in expected_intervals
        ]
        check(
            f"{request_id}:unreadable_intervals",
            projected_actual == projected_expected and len(actual_intervals) == len(expected_intervals),
            {"actual": projected_actual, "expected": projected_expected},
        )

        accounted = summary.get("accounted_key_count")
        requested_count = summary.get("requested_key_count")
        check(
            f"{request_id}:key_accounting",
            accounted == requested_count,
            {"accounted": accounted, "requested": requested_count},
        )

        total_expected_results += int(expected["result_count"])
        for interval in expected_intervals:
            if interval["reason_code"] == "BLOCK_CORRUPT":
                total_expected_block_missing_keys += interval["end_key"] - interval["start_key"] + 1

        if isinstance(reference_payload, dict):
            reference_key = (
                f"{parsed.get('sample_id')}|v{parsed.get('selected_version')}"
            )
            version_reference = reference_payload.get("version_references", {}).get(reference_key)
            if isinstance(version_reference, dict) and not version_reference.get("tombstoned"):
                reference_values = version_reference.get("values", {})
                for result in actual.get("results", []):
                    key_text = str(result["wavelength_key"])
                    expected_value = reference_values.get(key_text)
                    check(
                        f"{request_id}:value:{result['wavelength_key']}",
                        expected_value == result["value"],
                        {"block": result.get("source_block_id"), "key": result["wavelength_key"]},
                    )

    difference_stats = comparison["difference_attribution_stats"]
    check(
        "comparison:matched_result_keys",
        comparison["totals"]["matched_keys"] == total_expected_results,
        {
            "actual": comparison["totals"]["matched_keys"],
            "expected": total_expected_results,
        },
    )
    check(
        "comparison:only_expected_block_corruption_differences",
        comparison["totals"]["difference_count"] == total_expected_block_missing_keys
        and difference_stats.get("BLOCK_CORRUPTION") == total_expected_block_missing_keys
        and set(difference_stats) <= {"BLOCK_CORRUPTION"},
        {
            "totals": comparison["totals"],
            "difference_stats": difference_stats,
            "expected_block_missing_keys": total_expected_block_missing_keys,
        },
    )
    physical_check = comparison.get("physical_full_reference_check", {})
    check(
        "comparison:interval_matches_physical_full_reference",
        physical_check.get("difference_count") == 0
        and physical_check.get("matched_keys") == report["summary"]["result_count"],
        physical_check,
    )
    ledger_request_count = None
    if ledger_path is not None:
        with Ledger(ledger_path) as check_ledger:
            ledger_request_count = check_ledger.query(
                "SELECT COUNT(*) AS count FROM request_accounts WHERE run_id = ?",
                (run_id,),
            )[0]["count"]
    check(
        "ledger:request_rows",
        ledger_path is None or ledger_request_count == len(expected_requests),
        {"run_id": run_id},
    )

    acceptance_report = {
        "schema": "spectral-acceptance-report/v1",
        "ok": not failures,
        "run_id": run_id,
        "check_count": len(checks),
        "failure_count": len(failures),
        "failures": failures,
        "checks": checks,
        "read_summary": report["summary"],
        "comparison_totals": comparison["totals"],
        "attribution_stats": comparison["attribution_stats"],
    }
    if failures:
        raise AcceptanceError(
            f"验收失败 {len(failures)} 项: " + "; ".join(failures[:10]),
            code="E_ACCEPTANCE_FAILED",
            details=acceptance_report,
        )
    return acceptance_report
