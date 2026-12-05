"""Acceptance comparison: generator truth, independent oracle and SQLite replay."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .generator import generate_all, write_json
from .trajectory import TrajectoryStore


def _load_json(path: Path) -> Any:
    import json

    return json.loads(path.read_text(encoding="utf-8"))


class VerificationCollector:
    def __init__(self) -> None:
        self.mismatches: list[dict[str, Any]] = []
        self.checks: list[dict[str, Any]] = []

    def mismatch(self, check: str, location: str, expected: Any, actual: Any,
                 detail: str = "") -> None:
        self.mismatches.append(
            {
                "check": check,
                "location": location,
                "expected": expected,
                "actual": actual,
                "detail": detail,
            }
        )

    def check(self, name: str, ok: bool, detail: Any = None) -> None:
        self.checks.append({"name": name, "ok": bool(ok), "detail": detail})
        if not ok:
            self.mismatch(name, name, "check passed", detail)


def check_generator_determinism(root: Path, collector: VerificationCollector) -> None:
    manifest_path = root / "generation_manifest.json"
    old_manifest = _load_json(manifest_path)
    old_files = old_manifest["files"]
    new_manifest = generate_all(root, seed=old_manifest.get("seed", 20261206))
    new_files = new_manifest["files"]

    mismatches: list[dict[str, Any]] = []
    if set(old_files) != set(new_files):
        mismatches.append(
            {
                "only_before": sorted(set(old_files) - set(new_files)),
                "only_after": sorted(set(new_files) - set(old_files)),
            }
        )
    for relative_path in sorted(set(old_files) & set(new_files)):
        if old_files[relative_path]["sha256"] != new_files[relative_path]["sha256"]:
            mismatches.append(
                {
                    "file": relative_path,
                    "old_sha256": old_files[relative_path]["sha256"],
                    "new_sha256": new_files[relative_path]["sha256"],
                }
            )
    collector.check(
        "generator_repeat_execution_byte_identical",
        not mismatches,
        {"files_checked": len(new_files), "mismatches": mismatches},
    )


def _main_partition_totals(case: dict[str, Any]) -> dict[str, dict[str, int]]:
    totals: dict[str, dict[str, int]] = {}
    for aggregate in case.get("partition_aggregates", []):
        partition_id = aggregate["partition_id"]
        bucket = totals.setdefault(partition_id, {"migration_count": 0, "fact_row_count": 0})
        for metric_name, value in aggregate["metrics"].items():
            bucket[metric_name] = bucket.get(metric_name, 0) + int(value)
    return totals


def verify_all(root: str | Path = "storage",
               main_report: dict[str, Any] | None = None,
               reference_report: dict[str, Any] | None = None,
               check_determinism: bool = True) -> dict[str, Any]:
    root = Path(root)
    collector = VerificationCollector()
    truth = _load_json(root / "ground_truth.json")

    if main_report is None:
        main_report = _load_json(root / "adjudication" / "adjudication_report.json")
    if reference_report is None:
        reference_report = _load_json(root / "adjudication" / "reference_report.json")

    if check_determinism:
        check_generator_determinism(root, collector)

    main_cases = {case["case_id"]: case for case in main_report["cases"]}
    ref_cases = reference_report["cases"]

    visibility_by_session: dict[str, dict[str, Any]] = {}
    for case in main_report["cases"]:
        if case.get("visibility"):
            visibility_by_session.setdefault(case["session_id"], case["visibility"])

    for session_id, expected in truth["expected_visibility"].items():
        visibility = visibility_by_session.get(session_id)
        location = f"visibility:{session_id}"
        if visibility is None:
            collector.mismatch("generator_truth_visibility", location, expected, None,
                               "主报告缺少该会话的可见性判定")
            continue
        actual_visible = visibility["visible_partition_ids"]
        if actual_visible != expected["visible"]:
            collector.mismatch(
                "generator_truth_visibility",
                f"{location}:visible",
                expected["visible"],
                actual_visible,
            )
        actual_reasons = {
            decision["partition_id"]: decision["clip_reason_code"]
            for decision in visibility["clipped"]
        }
        if actual_reasons != expected["clipped_reasons"]:
            collector.mismatch(
                "generator_truth_visibility",
                f"{location}:clipped_reasons",
                expected["clipped_reasons"],
                actual_reasons,
            )
    collector.check(
        "generator_truth_visibility_and_clip_basis",
        not any(item["check"] == "generator_truth_visibility" for item in collector.mismatches),
        {"sessions_checked": len(truth["expected_visibility"])},
    )

    for query_id, expected_columns in truth["column_truth"].items():
        related_cases = [case for case in main_report["cases"] if case["query_id"] == query_id]
        for case in related_cases:
            if case.get("parsed_sql_columns") != expected_columns["referenced_columns"]:
                collector.mismatch(
                    "generator_truth_columns",
                    f"{query_id}:{case['case_id']}:parsed_columns",
                    expected_columns["referenced_columns"],
                    case.get("parsed_sql_columns"),
                )
    collector.check(
        "generator_truth_referenced_columns",
        not any(item["check"] == "generator_truth_columns" for item in collector.mismatches),
        {"queries_checked": len(truth["column_truth"])},
    )

    for case_id, expected_error in truth["error_truth"].items():
        case = main_cases.get(case_id)
        location = f"error_truth:{case_id}"
        if case is None:
            collector.mismatch("expected_error_codes", location, expected_error, None)
            continue
        if case.get("status") != expected_error["status"]:
            collector.mismatch("expected_error_codes", f"{location}:status",
                               expected_error["status"], case.get("status"))
        error = case.get("error") or {}
        if error.get("code") != expected_error["error_code"]:
            collector.mismatch("expected_error_codes", f"{location}:code",
                               expected_error["error_code"], error.get("code"))
        if "column" in expected_error and error.get("column") != expected_error["column"]:
            collector.mismatch("expected_error_codes", f"{location}:column",
                               expected_error["column"], error.get("column"))
        if "field" in expected_error and error.get("field") != expected_error["field"]:
            collector.mismatch("expected_error_codes", f"{location}:field",
                               expected_error["field"], error.get("field"))
        if "version" in expected_error and error.get("version") != expected_error["version"]:
            collector.mismatch("expected_error_codes", f"{location}:version",
                               expected_error["version"], error.get("version"))
    collector.check(
        "expected_deterministic_error_codes",
        not any(item["check"] == "expected_error_codes" for item in collector.mismatches),
        {"error_cases_checked": len(truth["error_truth"])},
    )

    binding_checks = [
        case["binding"].get("binding_consistent", True)
        for case in main_report["cases"]
    ]
    collector.check(
        "session_binding_matches_event_timeline",
        all(binding_checks),
        {"cases_checked": len(binding_checks)},
    )

    for case in main_report["cases"]:
        case_id = case["case_id"]
        ref = ref_cases.get(case_id)
        location = f"reference_case:{case_id}"
        if ref is None:
            collector.mismatch("main_reference_cases", location, "reference case", None)
            continue
        if case["binding"]["bound_version"] != ref["binding_version"]:
            collector.mismatch("main_reference_cases", f"{location}:version",
                               ref["binding_version"], case["binding"]["bound_version"])
        if case["status"] != ref["status"]:
            collector.mismatch("main_reference_cases", f"{location}:status",
                               ref["status"], case["status"])
        if (case.get("error") or {}).get("code") != ref.get("error_code"):
            collector.mismatch("main_reference_cases", f"{location}:error_code",
                               ref.get("error_code"), (case.get("error") or {}).get("code"))
        if case.get("parsed_sql_columns") != ref["parsed_columns"]:
            collector.mismatch("main_reference_columns", f"{location}:parsed",
                               ref["parsed_columns"], case.get("parsed_sql_columns"))
        if case["status"] == "OK":
            main_resolved = [column["name"] for column in case.get("resolved_columns", [])]
            if main_resolved != ref["resolved_columns"]:
                collector.mismatch("main_reference_columns", f"{location}:resolved",
                                   ref["resolved_columns"], main_resolved)

            main_norm = [
                {
                    "field": record["field"],
                    "mapped_column": record.get("mapped_column"),
                    "domain": record.get("domain"),
                    "codes": record["codes"],
                    "canonical_keys": record["canonical_keys"],
                    "normalization_kind": record["normalization_kind"],
                }
                for record in case.get("normalizations", [])
            ]
            if main_norm != ref["normalizations"]:
                collector.mismatch("main_reference_normalization", f"{location}:normalization",
                                   ref["normalizations"], main_norm)

            visibility = case.get("visibility") or {}
            ref_visible = sorted(
                partition_id for partition_id, decision in ref["visibility"].items()
                if decision["visible"]
            )
            if visibility.get("visible_partition_ids") != ref_visible:
                collector.mismatch("main_reference_visibility", f"{location}:visible",
                                   ref_visible, visibility.get("visible_partition_ids"))
            main_reasons = {
                decision["partition_id"]: decision["clip_reason_code"]
                for decision in visibility.get("clipped", [])
            }
            ref_reasons = {
                partition_id: decision["clip_reason_code"]
                for partition_id, decision in ref["visibility"].items()
                if not decision["visible"]
            }
            if main_reasons != ref_reasons:
                collector.mismatch("main_reference_visibility", f"{location}:reasons",
                                   ref_reasons, main_reasons)

            main_totals = _main_partition_totals(case)
            for partition_id, ref_totals in ref["partition_totals"].items():
                actual = main_totals.get(partition_id, {})
                for metric_name, expected_value in ref_totals.items():
                    if int(actual.get(metric_name, 0)) != int(expected_value):
                        collector.mismatch(
                            "main_reference_partition_totals",
                            f"{location}:{partition_id}:{metric_name}",
                            expected_value,
                            actual.get(metric_name, 0),
                        )

    collector.check(
        "independent_reference_case_parity",
        not any(
            item["check"].startswith("main_reference")
            for item in collector.mismatches
        ),
        {"cases_checked": len(main_report["cases"])},
    )

    main_comparisons = {item["comparison_id"]: item for item in main_report["comparisons"]}
    ref_comparisons = reference_report["comparisons"]
    all_categories: set[str] = set()
    for comparison_id, main_comparison in main_comparisons.items():
        ref_comparison = ref_comparisons.get(comparison_id)
        location = f"comparison:{comparison_id}"
        if ref_comparison is None:
            collector.mismatch("reference_comparisons", location, "reference comparison", None)
            continue
        if main_comparison["before_total"] != ref_comparison["before_total"]:
            collector.mismatch("reference_comparisons", f"{location}:before_total",
                               ref_comparison["before_total"], main_comparison["before_total"])
        if main_comparison["after_total"] != ref_comparison["after_total"]:
            collector.mismatch("reference_comparisons", f"{location}:after_total",
                               ref_comparison["after_total"], main_comparison["after_total"])
        if main_comparison["total_delta"] != ref_comparison["delta"]:
            collector.mismatch("reference_comparisons", f"{location}:delta",
                               ref_comparison["delta"], main_comparison["total_delta"])

        main_items = {item["attribution_id"]: item for item in main_comparison["attribution_items"]}
        ref_items = {item["attribution_id"]: item for item in ref_comparison["attribution_items"]}
        if set(main_items) != set(ref_items):
            collector.mismatch(
                "reference_attribution_items",
                f"{location}:attribution_ids",
                sorted(ref_items),
                sorted(main_items),
            )
        for attribution_id in sorted(set(main_items) & set(ref_items)):
            main_item = main_items[attribution_id]
            ref_item = ref_items[attribution_id]
            all_categories.add(main_item["reason_category"])
            for field_name in [
                "reason_category", "before_partition_id", "after_partition_id",
                "value_before", "value_after", "delta",
            ]:
                if main_item.get(field_name) != ref_item.get(field_name):
                    collector.mismatch(
                        "reference_attribution_items",
                        f"{location}:{attribution_id}:{field_name}",
                        ref_item.get(field_name),
                        main_item.get(field_name),
                    )
            main_edges = {
                edge["partition_id"]: edge for edge in main_item.get("partition_edges", [])
            }
            ref_edges = {
                edge["partition_id"]: edge for edge in ref_item.get("partition_edges", [])
            }
            if set(main_edges) != set(ref_edges):
                collector.mismatch(
                    "reference_attribution_edges",
                    f"{location}:{attribution_id}:edges",
                    sorted(ref_edges), sorted(main_edges),
                )
            for partition_id, ref_edge in ref_edges.items():
                main_edge = main_edges.get(partition_id, {})
                for edge_field in ["aggregate_total", "matching_cells"]:
                    if main_edge.get(edge_field) != ref_edge.get(edge_field):
                        collector.mismatch(
                            "reference_attribution_edges",
                            f"{location}:{attribution_id}:{partition_id}:{edge_field}",
                            ref_edge.get(edge_field), main_edge.get(edge_field),
                        )

    for expected_comparison in truth["comparison_truth"]:
        comparison_id = expected_comparison["comparison_id"]
        comparison = main_comparisons.get(comparison_id)
        location = f"truth_comparison:{comparison_id}"
        if comparison is None:
            collector.mismatch("generator_truth_comparisons", location, expected_comparison, None)
            continue
        for field_name in ["expected_before_total", "expected_after_total", "expected_delta"]:
            actual_field = {
                "expected_before_total": "before_total",
                "expected_after_total": "after_total",
                "expected_delta": "total_delta",
            }[field_name]
            if comparison[actual_field] != expected_comparison[field_name]:
                collector.mismatch(
                    "generator_truth_comparisons",
                    f"{location}:{actual_field}",
                    expected_comparison[field_name],
                    comparison[actual_field],
                )
        actual_categories = {item["reason_category"] for item in comparison["attribution_items"]}
        for category in expected_comparison["expected_reason_categories"]:
            if category not in actual_categories:
                collector.mismatch(
                    "generator_truth_comparisons",
                    f"{location}:category:{category}",
                    category, sorted(actual_categories),
                )
        if comparison["reconciliation"].get("unexplained_delta") != 0:
            collector.mismatch(
                "attribution_reconciliation",
                f"{location}:unexplained_delta",
                0,
                comparison["reconciliation"].get("unexplained_delta"),
            )

    required_categories = {
        "NEW_CODE_CALIBER",
        "PARTITION_MERGE_ROW_MIGRATION",
        "PARAM_NORMALIZATION_DIFF",
    }
    collector.check(
        "three_required_attribution_categories_present",
        required_categories.issubset(all_categories),
        {"categories": sorted(all_categories)},
    )
    collector.check(
        "independent_reference_comparison_parity",
        not any(
            item["check"].startswith("reference") or item["check"] == "attribution_reconciliation"
            for item in collector.mismatches
        ),
        {"comparisons_checked": len(main_comparisons)},
    )

    store = TrajectoryStore(root, reset=False)
    replay = store.replay_all()
    replay_match = replay["cases"] == main_report["cases"] and replay["comparisons"] == main_report["comparisons"]
    collector.check("sqlite_trajectory_replay_all_field_equal", replay_match, {
        "replayed_cases": len(replay["cases"]),
        "replayed_comparisons": len(replay["comparisons"]),
        "db_tables": store.table_counts(),
    })
    store.record_replay("ALL", replay, replay_match)

    session_replay = store.replay_session("S_Q1_V1", 1)
    expected_session_case_ids = {
        case["case_id"] for case in main_report["cases"]
        if case["binding"]["session_id"] == "S_Q1_V1" and case["binding"]["bound_version"] == 1
    }
    actual_session_case_ids = {case["case_id"] for case in session_replay["cases"]}
    session_cases_match = expected_session_case_ids == actual_session_case_ids
    original_by_id = {case["case_id"]: case for case in main_report["cases"]}
    if session_cases_match:
        for replayed_case in session_replay["cases"]:
            if replayed_case != original_by_id[replayed_case["case_id"]]:
                session_cases_match = False
                collector.mismatch(
                    "sqlite_session_replay",
                    f"session:S_Q1_V1:{replayed_case['case_id']}",
                    "exact case object",
                    "different replayed object",
                )
    collector.check(
        "sqlite_session_version_replay",
        session_cases_match,
        {
            "session_id": "S_Q1_V1",
            "bound_version": 1,
            "case_ids": sorted(actual_session_case_ids),
            "comparison_ids": [item["comparison_id"] for item in session_replay["comparisons"]],
        },
    )

    savepoint_counts = {
        row["status"]: int(row["count"])
        for row in store.conn.execute(
            "SELECT status, COUNT(*) AS count FROM savepoint_journal GROUP BY status"
        ).fetchall()
    }
    savepoint_cases = int(
        store.conn.execute("SELECT COUNT(DISTINCT case_id) FROM savepoint_journal").fetchone()[0]
    )
    collector.check(
        "savepoint_stack_journal_balanced",
        savepoint_counts.get("PUSHED", 0) == savepoint_counts.get("RELEASED", 0)
        and savepoint_cases == len(main_report["cases"]) + len(main_report["comparisons"]),
        {"status_counts": savepoint_counts, "scope_count": savepoint_cases},
    )
    store.close()

    ok = not collector.mismatches and all(check["ok"] for check in collector.checks)
    verification_report = {
        "ok": ok,
        "mismatch_count": len(collector.mismatches),
        "checks": collector.checks,
        "mismatches": collector.mismatches,
    }
    write_json(root / "adjudication" / "verification_report.json", verification_report)
    return verification_report
