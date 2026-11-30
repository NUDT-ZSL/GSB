from __future__ import annotations

import copy
import json
import unittest
from decimal import Decimal
from pathlib import Path

import numpy as np

from workbench.core import WorkbenchError, execute, quantize


ROOT = Path(__file__).resolve().parent.parent


def load_sample(name: str) -> dict:
    return json.loads((ROOT / "config" / name).read_text(encoding="utf-8"))


def deterministic_payload(result: dict) -> str:
    return json.dumps(
        {
            "aggregate": result["aggregate"],
            "adjudication": result["adjudication"],
            "error_ledger": result["error_ledger"],
            "reference": result["reference"],
            "comparison": result["comparison"],
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


class StandardVectorTests(unittest.TestCase):
    def test_standard_vectors_match_decimal_reference(self) -> None:
        config = load_sample("standard_event_batch.json")
        config = copy.deepcopy(config)
        config["options"]["precision"] = "fp64"
        result = execute(config)

        self.assertEqual(result["meta"]["event_count"], 64)
        self.assertEqual(result["meta"]["window_count"], 4)
        self.assertEqual(result["meta"]["embedding_rows"], 10)
        self.assertEqual(result["meta"]["embedding_dimension"], 6)
        self.assertEqual(result["adjudication"]["record_count"], 18)
        self.assertEqual(result["meta"]["duplicate_event_count"], 46)
        self.assertTrue(result["comparison"]["all_matched"])
        self.assertLess(result["error_ledger"]["max_abs_error"], 1e-12)

        table = config["embedding_table"]["values"]
        for aggregate_window in result["aggregate"]["windows"]:
            window = aggregate_window["window"]
            positions = [
                position
                for position, label in enumerate(config["windows"])
                if label == window
            ]
            expected = []
            for dimension in range(len(table[0])):
                value = sum(
                    Decimal(str(table[config["events"][position]][dimension]))
                    for position in positions
                )
                expected.append(float(value))
            for actual, wanted in zip(aggregate_window["embedding_sum"], expected):
                self.assertAlmostEqual(actual, wanted, places=12)

    def test_standard_duplicate_adjudication_vectors(self) -> None:
        config = load_sample("standard_event_batch.json")
        result = execute(config)
        records = {
            (record["window"], record["index"]): record
            for record in result["adjudication"]["records"]
        }
        record = records[(0, 3)]
        self.assertEqual(record["participant_positions"], [0, 2, 5, 9, 14])
        self.assertEqual(record["participant_event_nos"], [1, 3, 6, 10, 15])
        self.assertEqual(
            record["ordering_rule"],
            "index_ascending_then_original_event_position",
        )
        self.assertEqual(record["merge_count"], 4)
        self.assertEqual(len(record["steps"]), 5)

        record = records[(0, 7)]
        self.assertEqual(record["participant_event_nos"], [2, 5, 11, 16])


class DeterminismTests(unittest.TestCase):
    def test_chunk_sizes_and_repeated_runs_are_elementwise_identical(self) -> None:
        base = load_sample("ornament_stress.json")
        payloads = []
        for chunk_size in (1, 2, 3, 7, 13, 64):
            config = copy.deepcopy(base)
            config["options"]["chunk_size"] = chunk_size
            config["options"]["chunk_sizes"] = [chunk_size]
            payloads.append(deterministic_payload(execute(config)))
        self.assertEqual(len(set(payloads)), 1)

        config = copy.deepcopy(base)
        first = deterministic_payload(execute(config))
        second = deterministic_payload(execute(copy.deepcopy(config)))
        self.assertEqual(first, second)

    def test_all_samples_execute_and_reference_matches(self) -> None:
        for name in (
            "standard_event_batch.json",
            "ornament_stress.json",
            "long_tone_sparse.json",
        ):
            with self.subTest(name=name):
                result = execute(load_sample(name))
                self.assertTrue(result["comparison"]["all_matched"])
                for configuration in result["performance"]["configurations"]:
                    self.assertTrue(configuration["all_blocks_aligned"])
                    self.assertEqual(
                        configuration["total_read_rows"],
                        result["meta"]["event_count"],
                    )


class AggregationSemanticsTests(unittest.TestCase):
    def test_records_are_sorted_by_index_and_positions(self) -> None:
        config = {
            "events": [2, 0, 2, 1, 2, 0],
            "windows": [4, 4, 4, 4, 4, 4],
            "embedding_table": [
                [1.0, 0.0],
                [0.0, 1.0],
                [0.5, 0.5],
            ],
            "options": {
                "chunk_size": 2,
                "chunk_sizes": [1, 2, 4],
                "precision": "fp64",
                "rounding": "nearest_even",
            },
        }
        result = execute(config)
        records = result["adjudication"]["records"]
        self.assertEqual([record["index"] for record in records], [0, 2])
        self.assertEqual(records[0]["participant_positions"], [1, 5])
        self.assertEqual(records[1]["participant_positions"], [0, 2, 4])
        self.assertEqual(result["aggregate"]["windows"][0]["embedding_sum"], [3.5, 2.5])

    def test_chunk_read_accounting(self) -> None:
        config = {
            "events": [0, 0, 1, 0, 2, 1],
            "windows": [0, 0, 0, 0, 0, 0],
            "embedding_table": [[1.0], [2.0], [3.0]],
            "options": {
                "chunk_size": 2,
                "chunk_sizes": [2, 4, 6],
                "precision": "fp64",
                "rounding": "nearest_even",
            },
        }
        result = execute(config)
        by_size = {
            report["chunk_size"]: report
            for report in result["performance"]["configurations"]
        }
        self.assertEqual(by_size[2]["block_count"], 3)
        self.assertEqual(by_size[2]["cross_block_repeat_rows"], 2)
        self.assertEqual(by_size[2]["intra_block_duplicate_rows"], 1)
        self.assertEqual(by_size[6]["cross_block_repeat_rows"], 0)
        self.assertEqual(by_size[6]["intra_block_duplicate_rows"], 3)
        self.assertEqual(by_size[4]["blocks"][-1]["event_count"], 2)
        self.assertTrue(by_size[4]["blocks"][-1]["alignment_ok"])

    def test_low_precision_rounding_modes_are_directional(self) -> None:
        source = np.asarray([1.0001, -1.0001], dtype=np.float64)
        nearest = quantize(source, "fp16", "nearest_even")
        down = quantize(source, "fp16", "toward_negative")
        up = quantize(source, "fp16", "toward_positive")
        zero = quantize(source, "fp16", "toward_zero")
        self.assertTrue(np.all(down <= source))
        self.assertTrue(np.all(up >= source))
        self.assertTrue(np.all(np.abs(zero) <= np.abs(source)))
        self.assertTrue(np.all(np.abs(nearest - source) <= np.abs(up - source)))

        config = {
            "events": [0, 1, 0, 1],
            "windows": [0, 0, 0, 0],
            "embedding_table": [[0.1, 0.3], [0.2, 0.4]],
            "options": {
                "chunk_size": 2,
                "chunk_sizes": [1, 2, 4],
                "precision": "fp16",
                "rounding": "toward_zero",
            },
        }
        first = execute(config)
        second = execute(copy.deepcopy(config))
        self.assertEqual(
            json.dumps(first["error_ledger"], sort_keys=True),
            json.dumps(second["error_ledger"], sort_keys=True),
        )
        self.assertGreater(first["error_ledger"]["total_rounded_additions"], 0)
        self.assertFalse(first["comparison"]["configured_output_all_matched"])
        self.assertTrue(first["comparison"]["all_matched"])

    def test_reference_mismatch_has_index_and_event_locations(self) -> None:
        config = {
            "events": [1, 2, 0],
            "windows": [0, 0, 0],
            "embedding_table": [[0.1, 0.2], [0.3, 0.4], [0.5, 0.6]],
            "options": {
                "chunk_size": 1,
                "chunk_sizes": [1],
                "precision": "fp64",
                "rounding": "nearest_even",
                "reference_tolerance": 0,
            },
        }
        result = execute(config)
        comparison = result["comparison"]
        self.assertFalse(comparison["all_matched"])
        self.assertGreaterEqual(comparison["mismatched_windows"], 1)
        window = comparison["windows"][0]
        self.assertFalse(window["matched"])
        self.assertTrue(window["differences"])
        difference = window["differences"][0]
        self.assertTrue(difference["window_events"])
        self.assertEqual(
            [event["index"] for event in difference["window_events"]],
            [1, 2, 0],
        )
        self.assertEqual(
            [event["event_position"] for event in difference["window_events"]],
            [0, 1, 2],
        )


class BusinessErrorTests(unittest.TestCase):
    def assert_error(
        self,
        config: dict,
        code: str,
        config_item: str,
    ) -> None:
        with self.assertRaises(WorkbenchError) as context:
            execute(config)
        self.assertEqual(context.exception.code, code)
        self.assertEqual(context.exception.config_item, config_item)

    def test_index_out_of_range_rejects_whole_batch(self) -> None:
        config = {
            "events": [0, 3],
            "windows": [0, 0],
            "embedding_table": [[1.0], [2.0]],
            "options": {"chunk_size": 1},
        }
        self.assert_error(config, "E_INDEX_OUT_OF_RANGE", "events[1]")

    def test_length_mismatch_rejects_whole_batch(self) -> None:
        config = {
            "events": [0, 1],
            "windows": [0],
            "embedding_table": [[1.0], [2.0]],
            "options": {"chunk_size": 1},
        }
        self.assert_error(config, "E_LENGTH_MISMATCH", "windows")

    def test_non_positive_chunk_rejects_whole_batch(self) -> None:
        config = {
            "events": [0, 1],
            "windows": [0, 0],
            "embedding_table": [[1.0], [2.0]],
            "options": {"chunk_size": 0},
        }
        self.assert_error(config, "E_CHUNK_SIZE_INVALID", "options.chunk_size")

        config["options"] = {"chunk_size": 1, "chunk_sizes": [1, -2]}
        self.assert_error(config, "E_CHUNK_SIZE_INVALID", "options.chunk_sizes[1]")

    def test_invalid_precision_and_rounding_are_named(self) -> None:
        config = {
            "events": [0],
            "windows": [0],
            "embedding_table": [[1.0]],
            "options": {"chunk_size": 1, "precision": "bf16"},
        }
        self.assert_error(config, "E_PRECISION_INVALID", "options.precision")

        config["options"] = {"chunk_size": 1, "rounding": "stochastic"}
        self.assert_error(config, "E_ROUNDING_INVALID", "options.rounding")

    def test_invalid_embedding_is_rejected(self) -> None:
        config = {
            "events": [0],
            "windows": [0],
            "embedding_table": [[1.0], [2.0, 3.0]],
            "options": {"chunk_size": 1},
        }
        self.assert_error(config, "E_EMBEDDING_INVALID", "embedding_table.values[1]")


if __name__ == "__main__":
    unittest.main()
