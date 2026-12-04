from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from survey_kernel.engine import (
    Kernel,
    PREDICATE_NOT_COVERED,
    VERSION_MISMATCH,
)
from survey_kernel.errors import PlanStructureError
from survey_kernel.generator import generate_batch_records, load_batch_events
from survey_kernel.planner import load_plan, parse_plan
from survey_kernel.storage import Storage
from survey_kernel.util import RunAccumulator


ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "plans" / "survey_plan.json"
BATCH_PATH = ROOT / "samples" / "batches"


def plan_document() -> dict[str, Any]:
    return json.loads(PLAN_PATH.read_text(encoding="utf-8"))


def first_scan(document: dict[str, Any], aggregate_index: int = 0) -> dict[str, Any]:
    return document["root"]["children"][aggregate_index]["children"][0]


class PlanValidationTests(unittest.TestCase):
    def test_undeclared_table_is_located(self) -> None:
        document = copy.deepcopy(plan_document())
        first_scan(document)["table"] = "not_declared"
        with self.assertRaises(PlanStructureError) as caught:
            parse_plan(document)
        error = caught.exception
        self.assertEqual(error.code, "E_PLAN_STRUCT")
        self.assertEqual(error.node_path, "$.children[0].children[0]")

    def test_inverted_partition_interval_is_located(self) -> None:
        document = copy.deepcopy(plan_document())
        predicate = first_scan(document)["partition_predicate"]["time_range"]
        predicate["start"] = "2026-03-02T00:00"
        predicate["end"] = "2026-03-01T00:00"
        with self.assertRaises(PlanStructureError) as caught:
            parse_plan(document)
        error = caught.exception
        self.assertEqual(
            error.node_path,
            "$.children[0].children[0].partition_predicate.time_range",
        )

    def test_aggregate_key_output_mismatch_is_located(self) -> None:
        document = copy.deepcopy(plan_document())
        document["root"]["children"][0]["output_columns"] = [
            "community",
            "submit_batch",
            "sample_count",
            "mean_score",
        ]
        with self.assertRaises(PlanStructureError) as caught:
            parse_plan(document)
        error = caught.exception
        self.assertEqual(error.code, "E_PLAN_STRUCT")
        self.assertEqual(error.node_path, "$.children[0]")
        self.assertIn("age_group", error.message)

    def test_unsupported_group_key_is_located(self) -> None:
        document = copy.deepcopy(plan_document())
        node = document["root"]["children"][0]
        node["aggregate_keys"].append("gender")
        node["output_columns"].insert(3, "gender")
        with self.assertRaises(PlanStructureError) as caught:
            parse_plan(document)
        error = caught.exception
        self.assertEqual(error.code, "E_PLAN_STRUCT")
        self.assertEqual(error.node_path, "$.children[0]")


class GeneratorTests(unittest.TestCase):
    def test_generator_is_seed_deterministic(self) -> None:
        events = load_batch_events(BATCH_PATH)
        first = [generate_batch_records(event, seed=73) for event in events]
        second = [generate_batch_records(event, seed=73) for event in events]
        third = [generate_batch_records(event, seed=74) for event in events]
        self.assertEqual(first, second)
        self.assertNotEqual(first[0][0]["score"], third[0][0]["score"])

    def test_event_signatures_are_stable(self) -> None:
        events_a = load_batch_events(BATCH_PATH)
        events_b = load_batch_events(BATCH_PATH)
        self.assertEqual(
            [event.signature for event in events_a],
            [event.signature for event in events_b],
        )


class KernelBehaviorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "cache.sqlite3"
        self.events = load_batch_events(BATCH_PATH)
        self.plan = load_plan(PLAN_PATH)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _execute(
        self,
        storage: Storage,
        kernel: Kernel,
        round_index: int,
        batch_id: str | None,
    ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        accumulator = RunAccumulator()
        mismatches: list[dict[str, Any]] = []
        result = kernel.execute_round(round_index, batch_id, accumulator, mismatches)
        return result, mismatches

    def test_cache_keys_distinguish_partition_predicates(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            key_early = kernel.cache_key_material(self.plan.aggregates[0]).cache_key
            key_all = kernel.cache_key_material(self.plan.aggregates[1]).cache_key
            self.assertNotEqual(key_early, key_all)
            self.assertEqual(len(key_early), 64)

    def test_batch_invalidates_only_matching_communities_and_time(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            kernel.apply_batch(self.events[0], -1, RunAccumulator())
            initial, _ = self._execute(storage, kernel, 0, "W01")
            self.assertEqual(initial["summary"]["miss"], 5)

            accumulator = RunAccumulator()
            batch = kernel.apply_batch(self.events[1], 1, accumulator)
            assert batch is not None
            invalidated_paths = {
                item["node_path"] for item in batch["invalidated_entries"]
            }
            self.assertEqual(
                invalidated_paths,
                {"$.children[0]", "$.children[1]", "$.children[2]"},
            )
            self.assertEqual(len(batch["unaffected_cache_keys"]), 2)
            self.assertTrue(batch["invalidation_matches_expected"])

            after, mismatches = self._execute(storage, kernel, 1, "W02")
            by_path = {item["node_path"]: item for item in after["queries"]}
            self.assertEqual(by_path["$.children[3]"]["status"], "hit")
            self.assertEqual(by_path["$.children[4]"]["status"], "hit")
            self.assertEqual(by_path["$.children[0]"]["status"], "fallback")
            self.assertEqual(
                by_path["$.children[0]"]["fallback_reason"],
                "VERSION_MISMATCH",
            )
            self.assertEqual(mismatches, [])

    def test_version_advanced_by_repeated_partition_write(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            for event in self.events[:5]:
                kernel.apply_batch(event, event.sequence - 1, RunAccumulator())
                self._execute(storage, kernel, event.sequence - 1, event.batch_id)
            accumulator = RunAccumulator()
            repeated = kernel.apply_batch(self.events[5], 5, accumulator)
            assert repeated is not None
            self.assertEqual(
                [item["node_path"] for item in repeated["invalidated_entries"]],
                ["$.children[3]"],
            )
            dependency = repeated["invalidated_entries"][0]["dependencies"][0]
            self.assertEqual(dependency["version_before"], 1)
            self.assertEqual(dependency["version_after"], 2)
            self.assertEqual(dependency["reason"], "PARTITION_VERSION_CHANGED")

    def test_restart_reloads_entries_and_all_hit(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            for event in self.events:
                kernel.apply_batch(event, event.sequence - 1, RunAccumulator())
                self._execute(storage, kernel, event.sequence - 1, event.batch_id)

        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            result, mismatches = self._execute(storage, kernel, 0, None)
            self.assertEqual(result["summary"]["hit"], 5)
            self.assertEqual(result["summary"]["fallback"], 0)
            self.assertEqual(result["summary"]["miss"], 0)
            self.assertEqual(mismatches, [])
            self.assertEqual(len(storage.active_cache_entries()), 5)
            self.assertEqual(len(kernel.cache_index()), len(storage.all_cache_entries()))

    def test_capacity_eviction_is_bounded_and_observable(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=2)
            kernel.apply_batch(self.events[0], -1, RunAccumulator())
            initial, _ = self._execute(storage, kernel, 0, "W01")
            self.assertEqual(initial["summary"]["miss"], 5)
            self.assertEqual(len(storage.active_cache_entries()), 2)
            self.assertGreaterEqual(len(kernel.evictions), 3)
            self.assertTrue(all(item["reason"] == "CAPACITY_EVICTION" for item in kernel.evictions))

    def test_corrupted_cached_value_reports_first_difference(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            kernel.apply_batch(self.events[0], -1, RunAccumulator())
            self._execute(storage, kernel, 0, "W01")
            material = kernel.cache_key_material(self.plan.aggregates[0])
            entry = storage.cache_entry(material.cache_key)
            assert entry is not None
            rows = json.loads(entry["result_json"])
            rows[0]["values"]["mean_score"] = float(rows[0]["values"]["mean_score"]) + 1.0
            storage.connection.execute(
                "UPDATE cache_entries SET result_json=? WHERE cache_key=?",
                (json.dumps(rows, sort_keys=True), material.cache_key),
            )
            storage.connection.commit()
            result, mismatches = self._execute(storage, kernel, 1, "W01")
            by_path = {item["node_path"]: item for item in result["queries"]}
            self.assertEqual(by_path["$.children[0]"]["status"], "hit")
            self.assertGreaterEqual(len(mismatches), 1)
            first = mismatches[0]
            self.assertEqual(first["cache_key"], material.cache_key)
            self.assertEqual(first["field"], "mean_score")
            self.assertIn("group_key", first)

    def test_changed_plan_predicate_falls_back_with_predicate_reason(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            kernel.apply_batch(self.events[0], -1, RunAccumulator())
            self._execute(storage, kernel, 0, "W01")

            changed_document = plan_document()
            predicate = changed_document["root"]["children"][2]["children"][0][
                "partition_predicate"
            ]["time_range"]
            predicate["start"] = "2026-03-02T00:00"
            changed_plan = parse_plan(changed_document)
            changed_kernel = Kernel(storage, changed_plan, seed=42, cache_capacity=8)
            result, mismatches = self._execute(storage, changed_kernel, 1, "W01")
            by_path = {item["node_path"]: item for item in result["queries"]}
            self.assertEqual(by_path["$.children[2]"]["status"], "fallback")
            self.assertEqual(
                by_path["$.children[2]"]["fallback_reason"],
                PREDICATE_NOT_COVERED,
            )
            self.assertEqual(mismatches, [])


class PersistenceAndAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tempdir.name) / "cache.sqlite3"
        self.events = load_batch_events(BATCH_PATH)
        self.plan = load_plan(PLAN_PATH)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _run_sequence(
        self,
        events: list[Any],
        starting_round: int = 0,
    ) -> tuple[list[dict[str, Any],], list[dict[str, Any]]]:
        batch_results: list[dict[str, Any]] = []
        mismatches: list[dict[str, Any]] = []
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            accumulator = RunAccumulator()
            round_index = starting_round
            for event in events:
                batch = kernel.apply_batch(event, round_index, accumulator)
                if batch is not None:
                    batch_results.append(batch)
                kernel.execute_round(
                    round_index,
                    event.batch_id,
                    accumulator,
                    mismatches,
                )
                round_index += 1
        return batch_results, mismatches

    def test_invalidation_sets_match_expected_and_hits_stay_consistent(self) -> None:
        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            kernel.apply_batch(self.events[0], -1, RunAccumulator())
            kernel.execute_round(0, "W01", RunAccumulator(), [])
        batch_results, mismatches = self._run_sequence(self.events[1:], 1)

        expected_paths = {
            "W02": {"$.children[0]", "$.children[1]", "$.children[2]"},
            "W03": {"$.children[3]"},
            "W04": {"$.children[1]", "$.children[3]"},
            "W05": {"$.children[2]"},
            "W06": {"$.children[3]"},
        }
        for batch in batch_results:
            actual = {item["node_path"] for item in batch["invalidated_entries"]}
            self.assertEqual(actual, expected_paths[str(batch["batch_id"])])
            self.assertTrue(batch["invalidation_matches_expected"])
        self.assertEqual(mismatches, [])

        with Storage(self.db_path) as storage:
            kernel = Kernel(storage, self.plan, seed=42, cache_capacity=8)
            accumulator = RunAccumulator()
            final_mismatches: list[dict[str, Any]] = []
            final = kernel.execute_round(10, None, accumulator, final_mismatches)
        self.assertEqual(final["summary"]["hit"], 5)
        self.assertEqual(final_mismatches, [])

    def test_restart_continues_same_version_vectors(self) -> None:
        first_batch, first_mismatches = self._run_sequence(self.events[:2], 0)
        with Storage(self.db_path) as storage:
            before_rows = storage.partition_versions()
            dependencies_before = {
                key: tuple(
                    sorted(
                        (
                            str(row["table_name"]),
                            int(row["community"]),
                            str(row["time_start"]),
                            str(row["time_end"]),
                            int(row["version_at_materialization"]),
                        )
                        for row in storage.cache_dependencies(key)
                    )
                )
                for key in {str(row["cache_key"]) for row in storage.all_cache_entries()}
            }
        second_batch, second_mismatches = self._run_sequence(self.events[2:], 2)
        self.assertEqual(first_mismatches, [])
        self.assertEqual(second_mismatches, [])
        self.assertEqual(len(first_batch), 2)
        self.assertEqual(len(second_batch), 4)
        with Storage(self.db_path) as storage:
            after_rows = storage.partition_versions()
            active_entries = storage.active_cache_entries()
            self.assertEqual(len(active_entries), 5)
        for partition, version in before_rows.items():
            self.assertGreaterEqual(after_rows[partition], version)
        self.assertTrue(dependencies_before)


if __name__ == "__main__":
    unittest.main()
