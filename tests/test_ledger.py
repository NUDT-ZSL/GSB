from __future__ import annotations

import copy
import tempfile
from pathlib import Path

from alias_kernel.generator import generate_dataset
from alias_kernel.ledger import Ledger, SchemeVersionConflict
from alias_kernel.models import ScheduleConfig
from alias_kernel.report import build_run_report
from alias_kernel.validation import validate_dataset


def _schedule(version: str = "ledger-test-v1") -> ScheduleConfig:
    return ScheduleConfig(
        scheme_version=version,
        benchmark_warmups=0,
        benchmark_repeats=1,
    )


def test_ledger_version_guard_query_and_append_only_history():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    report = build_run_report(dataset, validation, _schedule())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "ledger.sqlite3"
        with Ledger(path) as ledger:
            first = ledger.write_run(report)
            assert first["reused"] is False
            second = ledger.write_run(report)
            assert second["reused"] is True
            assert second["run_id"] == first["run_id"]

            group_view = ledger.query_group("g05_extreme_sparse")
            assert group_view["plan"]["strategy"] == "intra_group_block"
            assert "填充率" in group_view["rationale"]
            assert group_view["actual_block_shape"] == [32, 64]

            strategy_view = ledger.query_strategy("inter_group_merge")
            assert strategy_view["comparison"]["all_groups_consistent"] == 1
            assert {
                item["group_id"]
                for item in strategy_view["adaptive_group_plans"]
            } == {"g02_tiny_merge_a", "g03_tiny_merge_b"}

            new_version_report = build_run_report(
                dataset, validation, _schedule("ledger-test-v2")
            )
            second_run = ledger.write_run(new_version_report)
            assert second_run["reused"] is False
            assert second_run["run_id"] > first["run_id"]
            assert len(ledger.list_runs()) == 2
            old_view = ledger.query_group(
                "g05_extreme_sparse", scheme_version="ledger-test-v1"
            )
            assert old_view["plan"]["strategy"] == "intra_group_block"


def test_same_version_with_changed_plan_is_rejected():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    report = build_run_report(dataset, validation, _schedule())
    changed = build_run_report(
        dataset,
        validation,
        ScheduleConfig(
            scheme_version="ledger-test-v1",
            block_rows=48,
            benchmark_warmups=0,
            benchmark_repeats=1,
        ),
    )
    with tempfile.TemporaryDirectory() as tmp:
        with Ledger(Path(tmp) / "ledger.sqlite3") as ledger:
            ledger.write_run(report)
            try:
                ledger.write_run(changed)
            except SchemeVersionConflict as exc:
                assert exc.scheme_version == "ledger-test-v1"
                assert "config changed" in exc.reason
            else:
                raise AssertionError("expected SchemeVersionConflict")


def test_mismatch_list_is_persisted():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    report = build_run_report(dataset, validation, _schedule())
    broken = copy.deepcopy(report)
    group = next(
        item
        for item in broken["verification"]["per_group"]
        if item["group_id"] == "g01_sparse_block"
    )
    group["within_tolerance"] = False
    group["mismatch_count"] = 1
    group["first_mismatch"] = {
        "group_id": "g01_sparse_block",
        "row": 3,
        "col": 2,
        "abs_error": 1.0,
        "relative_error": 0.5,
    }
    broken["verification"]["groups_out_of_tolerance"] = ["g01_sparse_block"]
    broken["verification"]["first_mismatch"] = group["first_mismatch"]
    with tempfile.TemporaryDirectory() as tmp:
        with Ledger(Path(tmp) / "ledger.sqlite3") as ledger:
            ledger.write_run(broken)
            issues = ledger.verification_issues()
            assert any(
                item["group_id"] == "g01_sparse_block" for item in issues
            )
