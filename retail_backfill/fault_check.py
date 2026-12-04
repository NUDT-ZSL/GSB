"""Deterministic fault-injection checks that never touch generated samples."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .checkpoint import CheckpointStore
from .errors import (
    E_BUDGET_OVER_LIMIT,
    E_CHECKPOINT_TRUNCATED,
    E_CHECKPOINT_VERSION_MISMATCH,
    E_DEPENDENCY_CYCLE,
    E_DIGEST_LENGTH_INVALID,
    E_MANIFEST_DUPLICATE_SHARD,
    BusinessError,
)
from .generator import write_cycle_fixture
from .ledger import BudgetLedger
from .loader import detect_dependency_cycle, load_input
from .model import write_json


def _record_case(cases: list[dict[str, Any]], case: str, expected: str, func: Any) -> dict[str, Any]:
    record: dict[str, Any] = {"case": case, "expected_code": expected, "passed": False}
    try:
        details = func()
    except BusinessError as exc:
        record["observed_code"] = exc.code
        record["message"] = exc.message
        record["details"] = exc.details
        record["passed"] = exc.code == expected
    except Exception as exc:  # noqa: BLE001 - fault checker must report unexpected failures
        record["observed_code"] = "E_UNEXPECTED_EXCEPTION"
        record["message"] = f"{type(exc).__name__}: {exc}"
    else:
        record["observed_code"] = "NO_ERROR"
        record["details"] = details or {}
    cases.append(record)
    return record


def run_fault_checks(base_dir: str | Path) -> dict[str, Any]:
    base = Path(base_dir)
    base.mkdir(parents=True, exist_ok=True)
    cases: list[dict[str, Any]] = []

    def truncated_checkpoint() -> dict[str, Any]:
        path = base / "checkpoints" / "truncated.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            '{"checkpoint_version": "rb-checkpoint/1", "schema_version": 1, '
            '"last_committed_batch_seq": 3, "logical_clock":',
            encoding="utf-8",
        )
        CheckpointStore(path).read()
        return {}

    def version_mismatch() -> dict[str, Any]:
        path = base / "checkpoints" / "version-mismatch.json"
        write_json(
            path,
            {
                "checkpoint_version": "rb-checkpoint/old",
                "schema_version": 0,
                "run_id": "old-run",
                "input_fingerprint": "old",
                "last_committed_batch_seq": 9,
                "logical_clock": 9.0,
            },
        )
        CheckpointStore(path).read()
        return {}

    def over_budget() -> dict[str, Any]:
        ledger = BudgetLedger(cap=100)
        ledger.freeze("B-FAULT-0001", 101, 0.0, "injected_over_limit")
        return {}

    def cycle_dependency() -> dict[str, Any]:
        cycle_input = base / "cycle_input"
        write_cycle_fixture(cycle_input)
        bundle = load_input(cycle_input)
        detect_dependency_cycle(bundle)
        return {}

    def duplicate_manifest() -> dict[str, Any]:
        case_dir = base / "manifest_duplicate"
        case_dir.mkdir(parents=True, exist_ok=True)
        digest = "a" * 64
        write_json(
            case_dir / "manifest.json",
            {
                "schema": "retail-backfill-manifest/v1",
                "seed": 1,
                "digest_hex_length": 64,
                "shards": [
                    {"shard_id": "SH-DUP", "terminal_id": "T1", "category": "image", "bytes": 10, "digest": digest, "commit_seq": 1},
                    {"shard_id": "SH-DUP", "terminal_id": "T2", "category": "image", "bytes": 11, "digest": digest, "commit_seq": 2},
                ],
            },
        )
        write_json(
            case_dir / "terminals.json",
            {
                "terminals": [
                    {"terminal_id": "T1", "urgency_weight": 1, "last_commit_seq": 0, "held_shards": []},
                    {"terminal_id": "T2", "urgency_weight": 1, "last_commit_seq": 0, "held_shards": []},
                ]
            },
        )
        write_json(
            case_dir / "policy.json",
            {"read_budget_bytes": 1000, "batch_bandwidth_bytes": 1000, "backfill_rate_bytes_per_sec": 100},
        )
        (case_dir / "events.jsonl").write_text("", encoding="utf-8")
        write_json(case_dir / "transfer_faults.json", {"rules": []})
        load_input(case_dir)
        return {}

    def bad_digest() -> dict[str, Any]:
        case_dir = base / "manifest_bad_digest"
        case_dir.mkdir(parents=True, exist_ok=True)
        write_json(
            case_dir / "manifest.json",
            {
                "schema": "retail-backfill-manifest/v1",
                "seed": 1,
                "digest_hex_length": 64,
                "shards": [
                    {"shard_id": "SH-BAD", "terminal_id": "T1", "category": "image", "bytes": 10, "digest": "short", "commit_seq": 1},
                ],
            },
        )
        write_json(
            case_dir / "terminals.json",
            {"terminals": [{"terminal_id": "T1", "urgency_weight": 1, "last_commit_seq": 0, "held_shards": []}]},
        )
        write_json(
            case_dir / "policy.json",
            {"read_budget_bytes": 1000, "batch_bandwidth_bytes": 1000, "backfill_rate_bytes_per_sec": 100},
        )
        (case_dir / "events.jsonl").write_text("", encoding="utf-8")
        write_json(case_dir / "transfer_faults.json", {"rules": []})
        load_input(case_dir)
        return {}

    _record_case(cases, "truncate_checkpoint", E_CHECKPOINT_TRUNCATED, truncated_checkpoint)
    _record_case(cases, "version_mismatch_snapshot", E_CHECKPOINT_VERSION_MISMATCH, version_mismatch)
    _record_case(cases, "over_limit_budget", E_BUDGET_OVER_LIMIT, over_budget)
    _record_case(cases, "dependency_cycle", E_DEPENDENCY_CYCLE, cycle_dependency)
    _record_case(cases, "duplicate_shard_manifest", E_MANIFEST_DUPLICATE_SHARD, duplicate_manifest)
    _record_case(cases, "invalid_digest_length", E_DIGEST_LENGTH_INVALID, bad_digest)

    passed = sum(1 for case in cases if case["passed"])
    report = {
        "report": "fault_injection_check",
        "base_dir": str(base),
        "passed_count": passed,
        "total_count": len(cases),
        "all_passed": passed == len(cases),
        "cases": cases,
        "sample_data_modified": False,
    }
    write_json(base / "fault_check_report.json", report)
    return report
