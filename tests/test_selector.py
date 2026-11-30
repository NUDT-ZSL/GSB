from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import jsonschema

from rental_selector import (
    SnapshotStore,
    analyze,
    analyze_with_state,
    compare_with_full,
)
from rental_selector.validation import SCHEMA_DIR


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
NOW = "2026-12-01T09:00:00Z"


def sample_report(graph: Path | None = None) -> dict:
    return analyze(
        DATA / "diff.json",
        graph or DATA / "graph.json",
        DATA / "pipeline.json",
        DATA / "history.json",
        now=NOW,
    )


class SampleSelectionTests(unittest.TestCase):
    def test_full_selection_batches_coverage_and_sources(self) -> None:
        report = sample_report()

        self.assertEqual(report["conclusion"], "conditional")
        self.assertEqual(
            report["affected"]["module_closure"],
            ["contract-api", "contract-domain", "notification"],
        )
        self.assertEqual(
            report["selection"]["affected_test_ids"],
            [
                "tests.contract.test_create_contract",
                "tests.contract.test_domain_unit",
                "tests.e2e.test_contract_lifecycle",
                "tests.notification.test_contract_signed",
            ],
        )
        self.assertEqual(
            report["selection"]["regression_test_ids"],
            ["tests.regression.test_schema_reader"],
        )
        self.assertFalse(
            set(report["selection"]["affected_test_ids"])
            & set(report["selection"]["regression_test_ids"])
        )

        scheduled = []
        for batch in report["scheduling"]["batches"]:
            self.assertLessEqual(batch["total_duration_seconds"], 25)
            self.assertEqual(
                round(sum(test["duration_seconds"] for test in batch["tests"]), 6),
                batch["total_duration_seconds"],
            )
            scheduled.extend(batch["test_ids"])
        self.assertEqual(sorted(scheduled), sorted(report["selection"]["all_test_ids"]))
        self.assertEqual(len(scheduled), len(set(scheduled)))
        self.assertTrue(report["scheduling"]["feasible"])

        for module in report["coverage"]["modules"]:
            self.assertEqual(module["coverage_ratio"], 1.0)
            self.assertTrue(module["evidence"])
            for evidence in module["evidence"]:
                self.assertEqual(evidence["module_id"], module["module_id"])
                self.assertIn(evidence["test_id"], module["selected_test_ids"])
                self.assertIsInstance(evidence["dependency_path"], list)

        self.assertEqual(
            [item["path"] for item in report["coverage"]["unmapped_changes"]],
            ["docs/contract-release-playbook.md"],
        )

    def test_report_matches_json_schema(self) -> None:
        report = sample_report()
        with (SCHEMA_DIR / "report.schema.json").open("r", encoding="utf-8") as handle:
            schema = json.load(handle)
        jsonschema.Draft202012Validator(schema).validate(report)

    def test_fully_mapped_and_covered_change_passes(self) -> None:
        with (DATA / "diff.json").open("r", encoding="utf-8") as handle:
            diff = json.load(handle)
        diff["changes"] = [
            change
            for change in diff["changes"]
            if change.get("path") != "docs/contract-release-playbook.md"
        ]
        report = analyze(
            diff,
            DATA / "graph.json",
            DATA / "pipeline.json",
            DATA / "history.json",
            now=NOW,
        )
        self.assertEqual(report["conclusion"], "passed")
        self.assertEqual(report["decision"]["blocking_reasons"], [])
        self.assertEqual(report["decision"]["conditional_reasons"], [])

    def test_diff_status_aliases_and_rename_paths_are_normalized(self) -> None:
        diff = {
            "changes": [
                {"status": "A", "path": "pkg/a.py"},
                {"status": "修改", "path": "pkg/b.py"},
                {"status": "D", "path": "pkg/c.py"},
                {
                    "status": "R100",
                    "old_path": "pkg/d.py",
                    "new_path": "pkg/e.py",
                },
                {"status": "added", "path": "outside/readme.md"},
            ]
        }
        graph = {
            "modules": [
                {"id": "pkg", "paths": ["pkg/"], "dependencies": []},
            ],
            "tests": [
                {
                    "id": "test.pkg",
                    "modules": ["pkg"],
                    "duration_seconds": 1,
                    "risk_weight": 1,
                }
            ],
        }
        pipeline = {
            "parallel_channels": 1,
            "batch_time_limit_seconds": 5,
        }
        report = analyze(diff, graph, pipeline, now=NOW)

        self.assertEqual(
            [item["status"] for item in report["changes"]["normalized"]],
            ["added", "modified", "deleted", "renamed", "added"],
        )
        self.assertEqual(report["changes"]["changed_modules"][0]["module_id"], "pkg")
        self.assertEqual(len(report["changes"]["unmapped_changes"]), 1)
        self.assertEqual(report["changes"]["unmapped_changes"][0]["path"], "outside/readme.md")


class ValidationFailureTests(unittest.TestCase):
    def _simple_graph(self, dependencies: list[str] | None = None) -> dict:
        return {
            "modules": [
                {
                    "id": "a",
                    "paths": ["a/"],
                    "dependencies": dependencies or [],
                }
            ],
            "tests": [
                {
                    "id": "test.a",
                    "modules": ["a"],
                    "duration_seconds": 1,
                    "risk_weight": 1,
                }
            ],
        }

    def test_cycle_is_blocking_and_reports_chain(self) -> None:
        graph = {
            "modules": [
                {"id": "a", "paths": ["a/"], "dependencies": ["b"]},
                {"id": "b", "paths": ["b/"], "dependencies": ["c"]},
                {"id": "c", "paths": ["c/"], "dependencies": ["a"]},
            ],
            "tests": [],
        }
        report = analyze(
            {"changes": [{"status": "modified", "path": "a/x.py"}]},
            graph,
            {"parallel_channels": 1, "batch_time_limit_seconds": 5},
            now=NOW,
        )
        cycles = [
            error
            for error in report["validation"]["errors"]
            if error["code"] == "module_dependency_cycle"
        ]
        self.assertEqual(report["conclusion"], "blocked")
        self.assertEqual(len(cycles), 1)
        self.assertEqual(cycles[0]["item"], ["a", "b", "c", "a"])
        self.assertEqual(report["scheduling"]["conflicts"], [])

    def test_duplicate_module_and_dangling_dependency_are_localized(self) -> None:
        graph = {
            "modules": [
                {"id": "a", "paths": ["a/"], "dependencies": ["missing"]},
                {"id": "a", "paths": ["other/"], "dependencies": []},
            ],
            "tests": [
                {
                    "id": "test.a",
                    "modules": ["a"],
                    "duration_seconds": 1,
                    "risk_weight": 1,
                }
            ],
        }
        report = analyze(
            {"changes": [{"status": "modified", "path": "a/x.py"}]},
            graph,
            {"parallel_channels": 1, "batch_time_limit_seconds": 5},
            now=NOW,
        )
        by_code = {error["code"]: error for error in report["validation"]["errors"]}
        self.assertEqual(report["conclusion"], "blocked")
        self.assertEqual(by_code["duplicate_module_id"]["path"], "$.modules[1].id")
        self.assertEqual(
            by_code["dangling_module_dependency"]["path"],
            "$.modules[0].dependencies[0]",
        )

    def test_missing_fields_and_illegal_values_do_not_abort(self) -> None:
        report = analyze(
            {"changes": [{"status": "modified"}]},
            {"modules": [], "tests": [{"id": "bad"}]},
            {"parallel_channels": 0, "batch_time_limit_seconds": -1},
            now=NOW,
        )
        self.assertEqual(report["conclusion"], "blocked")
        self.assertGreater(len(report["validation"]["errors"]), 0)
        self.assertFalse(report["scheduling"]["feasible"])

    def test_oversized_test_produces_diagnostic_conflict(self) -> None:
        report = analyze(
            {"changes": [{"status": "modified", "path": "a/x.py"}]},
            self._simple_graph(),
            {"parallel_channels": 2, "batch_time_limit_seconds": 0.5},
            now=NOW,
        )
        conflict_codes = {
            conflict["code"] for conflict in report["scheduling"]["conflicts"]
        }
        self.assertEqual(report["conclusion"], "blocked")
        self.assertIn("TEST_EXCEEDS_BATCH_LIMIT", conflict_codes)
        self.assertEqual(
            report["scheduling"]["unscheduled_test_ids"],
            ["test.a"],
        )

    def test_coverage_gap_policy_controls_conditional_or_blocked(self) -> None:
        graph = {
            "modules": [
                {"id": "a", "paths": ["a/"], "dependencies": []},
            ],
            "tests": [],
        }
        diff = {"changes": [{"status": "modified", "path": "a/x.py"}]}
        conditional = analyze(
            diff,
            graph,
            {
                "parallel_channels": 1,
                "batch_time_limit_seconds": 5,
                "coverage_policy": {
                    "minimum_module_coverage_ratio": 1,
                    "block_on_coverage_gap": False,
                },
            },
            now=NOW,
        )
        blocked = analyze(
            diff,
            graph,
            {
                "parallel_channels": 1,
                "batch_time_limit_seconds": 5,
                "coverage_policy": {
                    "minimum_module_coverage_ratio": 1,
                    "block_on_coverage_gap": True,
                },
            },
            now=NOW,
        )
        self.assertEqual(conditional["conclusion"], "conditional")
        self.assertEqual(
            conditional["coverage"]["uncovered_risk_points"][0]["module_id"],
            "a",
        )
        self.assertEqual(blocked["conclusion"], "blocked")


class IncrementalSnapshotTests(unittest.TestCase):
    def test_sqlite_snapshot_and_local_recompute_match_full(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            database = Path(directory) / "selector.sqlite"
            store = SnapshotStore(database)

            first_report, first_state = analyze_with_state(
                DATA / "diff.json",
                DATA / "graph.json",
                DATA / "pipeline.json",
                DATA / "history.json",
                now=NOW,
            )
            first_id = store.save(
                first_report,
                first_state,
                pipeline=first_state["pipeline"],
                history=first_state["history"],
                incremental=False,
            )
            self.assertEqual(store.module_count(first_id), 5)
            self.assertEqual(store.test_count(first_id), 8)

            previous = store.latest()
            assert previous is not None
            incremental_report, incremental_state = analyze_with_state(
                DATA / "diff.json",
                DATA / "graph.updated.json",
                DATA / "pipeline.json",
                DATA / "history.json",
                now=NOW,
                previous_state=previous,
            )
            full_report = sample_report(DATA / "graph.updated.json")
            comparison = compare_with_full(incremental_report, full_report)

            self.assertTrue(comparison["matches_full"])
            self.assertEqual(comparison["differences"], [])
            self.assertEqual(
                incremental_report["incremental"]["mode"],
                "incremental",
            )
            self.assertEqual(
                incremental_report["incremental"]["recomputed_module_closure_ids"],
                ["fraud-check"],
            )
            self.assertEqual(
                incremental_report["incremental"]["recomputed_test_ids"],
                ["tests.fraud.test_contract_risk_rules"],
            )
            self.assertNotIn(
                "contract-domain",
                incremental_report["incremental"]["recomputed_module_closure_ids"],
            )

            second_id = store.save(
                incremental_report,
                incremental_state,
                pipeline=incremental_state["pipeline"],
                history=incremental_state["history"],
                incremental=True,
            )
            self.assertEqual(store.module_count(second_id), 6)
            self.assertEqual(store.test_count(second_id), 9)
            latest_report = store.latest_report()
            assert latest_report is not None
            self.assertEqual(latest_report["conclusion"], "conditional")
            self.assertEqual(
                latest_report["incremental"]["mode"],
                "incremental",
            )


if __name__ == "__main__":
    unittest.main()
