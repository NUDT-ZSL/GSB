from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from .io_utils import read_json, read_jsonl, sha256_file, write_json
from .pipeline import (
    ACCOUNTS_FILE,
    DECISIONS_FILE,
    EVICTIONS_FILE,
    SNAPSHOT_FILE,
    run_pipeline,
)


VERIFICATION_FILE = "verification_report.json"
REPLAY_CORE_FILES = [
    "validation_report.json",
    "capacity_budget.json",
    "shard_budget_table.json",
    "shard_budget.csv",
    "heat_ranking.json",
    "priority_plan.json",
    "request_decisions.jsonl",
    "request_accounts.jsonl",
    "prefetch_events.jsonl",
    "window_boundary_events.jsonl",
    "evictions.jsonl",
    "eviction_summary.json",
    "accounts.json",
    "cache_ownership.json",
    "cache_snapshot.json",
    "snapshot_diff.json",
    "snapshot_history.json",
]


def _add_check(checks: list[dict[str, Any]], mismatches: list[dict[str, Any]], name: str, ok: bool, detail: Any = None) -> bool:
    checks.append({"name": name, "passed": bool(ok), "detail": detail})
    if not ok:
        mismatches.append({"check": name, "detail": detail})
    return bool(ok)


def verify_dataset_output(
    input_dir: str | Path,
    output_dir: str | Path,
    replay_check: bool = True,
) -> dict[str, Any]:
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    truth = read_json(input_path / "truth.json")
    decisions = read_jsonl(output_path / DECISIONS_FILE)
    evictions = read_jsonl(output_path / EVICTIONS_FILE)
    accounts = read_json(output_path / ACCOUNTS_FILE)
    snapshot = read_json(output_path / SNAPSHOT_FILE)

    checks: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []
    decisions_by_seq = {int(row["seq"]): row for row in decisions}
    expected_requests = truth.get("expected_requests", [])

    _add_check(
        checks,
        mismatches,
        "request_count_matches_truth",
        len(decisions) == len(expected_requests),
        {"actual": len(decisions), "expected": len(expected_requests)},
    )

    for expected in expected_requests:
        seq = int(expected["seq"])
        actual = decisions_by_seq.get(seq)
        prefix = f"request_seq_{seq}"
        if actual is None:
            _add_check(checks, mismatches, prefix + "_exists", False, {"seq": seq})
            continue
        comparisons = [
            ("decision", expected["expected_decision"], actual.get("decision")),
            ("hit", expected["expected_hit"], actual.get("hit")),
            ("version", expected["expected_version"], actual.get("version")),
            ("cache_key", expected["expected_cache_key"], actual.get("cache_key")),
            (
                "hit_cache_key",
                expected.get("expected_hit_cache_key"),
                actual.get("hit_cache_key"),
            ),
            (
                "prefetch_shards",
                expected.get("expected_prefetch_shards", []),
                actual.get("prefetch_shards", []),
            ),
        ]
        for field, expected_value, actual_value in comparisons:
            _add_check(
                checks,
                mismatches,
                f"{prefix}_{field}",
                expected_value == actual_value,
                {
                    "shard_id": expected.get("shard_id"),
                    "expected": expected_value,
                    "actual": actual_value,
                },
            )

    actual_eviction_order = [str(row["evicted_shard_id"]) for row in evictions]
    expected_eviction_order = [str(shard_id) for shard_id in truth.get("expected_eviction_order", [])]
    _add_check(
        checks,
        mismatches,
        "eviction_order_matches_truth",
        actual_eviction_order == expected_eviction_order,
        {"actual": actual_eviction_order, "expected": expected_eviction_order},
    )

    actual_resident = list(snapshot.get("capacity_budget", {}).get("resident_shard_ids", []))
    expected_resident = list(truth.get("expected_final_resident", []))
    _add_check(
        checks,
        mismatches,
        "final_resident_matches_truth",
        actual_resident == expected_resident,
        {"actual": actual_resident, "expected": expected_resident},
    )

    actual_rate = float(accounts["summary"]["hit_rate"])
    expected_rate = float(truth.get("expected_hit_rate", actual_rate))
    _add_check(
        checks,
        mismatches,
        "account_hit_rate_matches_truth",
        abs(actual_rate - expected_rate) <= 1e-12,
        {"actual": actual_rate, "expected": expected_rate},
    )

    budget = snapshot.get("capacity_budget", {})
    budget_ok = (
        int(budget.get("cache_capacity_bytes", -1))
        == int(budget.get("resident_bytes", -2)) + int(budget.get("free_bytes", -3))
        and int(budget.get("budget_identity_ok", 0)) == 1
    )
    _add_check(checks, mismatches, "capacity_budget_identity", budget_ok, budget)

    replay_details: dict[str, Any] = {"performed": bool(replay_check)}
    if replay_check:
        with tempfile.TemporaryDirectory(prefix="stele-cache-verify-") as temporary:
            first_output = Path(temporary) / "replay-a"
            second_output = Path(temporary) / "replay-b"
            first_result, _ = run_pipeline(input_path, first_output)
            second_result, _ = run_pipeline(input_path, second_output)
            hash_mismatches: list[dict[str, str]] = []
            for filename in REPLAY_CORE_FILES:
                first_file = first_output / filename
                second_file = second_output / filename
                if not first_file.is_file() or not second_file.is_file():
                    hash_mismatches.append(
                        {"file": filename, "reason": "missing replay artifact"}
                    )
                    continue
                first_hash = sha256_file(first_file)
                second_hash = sha256_file(second_file)
                if first_hash != second_hash:
                    hash_mismatches.append(
                        {"file": filename, "first_sha256": first_hash, "second_sha256": second_hash}
                    )
            current_revision = snapshot.get("snapshot_revision")
            replay_revision = first_result.snapshot["snapshot_revision"]
            revision_ok = current_revision == replay_revision == second_result.snapshot["snapshot_revision"]
            _add_check(
                checks,
                mismatches,
                "replay_artifacts_byte_identical",
                not hash_mismatches,
                {"mismatches": hash_mismatches},
            )
            _add_check(
                checks,
                mismatches,
                "replay_snapshot_revision_stable",
                revision_ok,
                {
                    "current": current_revision,
                    "replay_a": replay_revision,
                    "replay_b": second_result.snapshot["snapshot_revision"],
                },
            )
            replay_details.update(
                {
                    "replay_revision": replay_revision,
                    "compared_file_count": len(REPLAY_CORE_FILES),
                    "hash_mismatch_count": len(hash_mismatches),
                }
            )
            current_replay_files = [
                "validation_report.json",
                "capacity_budget.json",
                "shard_budget_table.json",
                "heat_ranking.json",
                "priority_plan.json",
                "request_decisions.jsonl",
                "request_accounts.jsonl",
                "prefetch_events.jsonl",
                "window_boundary_events.jsonl",
                "evictions.jsonl",
                "eviction_summary.json",
                "accounts.json",
                "cache_ownership.json",
                "cache_snapshot.json",
            ]
            current_mismatches: list[dict[str, str]] = []
            for filename in current_replay_files:
                current_file = output_path / filename
                replay_file = first_output / filename
                if not current_file.is_file() or not replay_file.is_file():
                    current_mismatches.append({"file": filename, "reason": "missing artifact"})
                    continue
                if sha256_file(current_file) != sha256_file(replay_file):
                    current_mismatches.append({"file": filename, "reason": "hash differs"})
            _add_check(
                checks,
                mismatches,
                "current_accounts_match_fresh_replay",
                not current_mismatches,
                {"mismatches": current_mismatches},
            )
            replay_details["current_match_mismatch_count"] = len(current_mismatches)

    passed = not mismatches
    report = {
        "schema_version": 1,
        "status": "passed" if passed else "failed",
        "input_dir": str(input_path),
        "output_dir": str(output_path),
        "check_count": len(checks),
        "passed_check_count": sum(1 for check in checks if check["passed"]),
        "mismatch_count": len(mismatches),
        "actual_hit_rate": actual_rate,
        "expected_hit_rate": expected_rate,
        "eviction_count": len(evictions),
        "replay": replay_details,
        "checks": checks,
        "mismatches": mismatches,
    }
    write_json(output_path / VERIFICATION_FILE, report)
    return report
