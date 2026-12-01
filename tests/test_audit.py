"""Regression tests for extraction, aggregation and reproducibility."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from buoy_audit.extract import extract_statements
from buoy_audit.generator import prepare_samples
from buoy_audit.pipeline import load_samples, verify_twice
from buoy_audit.readings import aggregate_channel


class ExtractionTests(unittest.TestCase):
    def test_negated_steady_phrase_keeps_negation_scope(self) -> None:
        statements = extract_statements("风浪无明显变化。")
        self.assertEqual(
            {item.channel for item in statements},
            {"wind_speed", "wave_height"},
        )
        for statement in statements:
            self.assertEqual(statement.direction, "steady")
            self.assertTrue(statement.negated)
            self.assertEqual(statement.negation_scope, "无明显变化")
            self.assertEqual(statement.snippet, "风浪无明显变化")
            self.assertGreaterEqual(statement.span_start, 0)
            self.assertLessEqual(statement.span_end, len("风浪无明显变化。"))

    def test_two_clauses_receive_distinct_directions(self) -> None:
        statements = extract_statements("能见度略有上升，浪高小幅下降。")
        by_channel = {item.channel: item for item in statements}
        self.assertEqual(by_channel["visibility"].direction, "up")
        self.assertEqual(by_channel["visibility"].magnitude, "mild")
        self.assertEqual(by_channel["wave_height"].direction, "down")
        self.assertEqual(by_channel["wave_height"].magnitude, "mild")

    def test_sustained_modifier_is_recorded(self) -> None:
        statement = extract_statements("浪高持续走低。")[0]
        self.assertTrue(statement.sustained)
        self.assertTrue(statement.has_magnitude_modifier)
        self.assertEqual(statement.modifier_scope, "持续走低")

    def test_sensor_negation_is_not_a_positive_change(self) -> None:
        statement = extract_statements("传感器读数无异常波动。")[0]
        self.assertTrue(statement.negated)
        self.assertEqual(statement.polarity, "negative")
        self.assertEqual(statement.direction, "down")


class AggregationTests(unittest.TestCase):
    def test_incomplete_channel_is_explicitly_incomparable(self) -> None:
        rows = []
        for index in range(9):
            rows.append(
                {
                    "timestamp": f"2026-01-01T{index:02d}:00:00+08:00",
                    "wave_height": None if index in {2, 4, 5} else 1.0 + index * 0.1,
                }
            )
        evidence = aggregate_channel(rows, "wave_height")
        self.assertFalse(evidence.comparable)
        self.assertEqual(evidence.reason_code, "E_INCOMPLETE_CHANNEL")
        self.assertEqual(evidence.coverage, 0.667)

    def test_direction_and_magnitude_are_numeric(self) -> None:
        rows = [
            {
                "timestamp": f"2026-01-01T{index:02d}:00:00+08:00",
                "wind_speed": value,
            }
            for index, value in enumerate((6.0, 6.1, 7.0, 8.0, 9.0, 9.2, 9.5, 9.5, 9.6))
        ]
        evidence = aggregate_channel(rows, "wind_speed")
        self.assertTrue(evidence.comparable)
        self.assertEqual(evidence.direction, "up")
        self.assertEqual(evidence.magnitude, "strong")
        self.assertTrue(evidence.sustained)


class EndToEndTests(unittest.TestCase):
    def test_curated_labels_errors_and_reproducibility(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sample_dir = root / "samples"
            output_dir = root / "artifacts"
            manifest = prepare_samples(sample_dir, seed=42)
            self.assertEqual(manifest["valid_sentences"], 29)
            self.assertEqual(manifest["invalid_sentences"], 3)

            logs, readings, annotations = load_samples(sample_dir)
            verification = verify_twice(
                logs, readings, annotations, 42, output_dir
            )
            self.assertTrue(verification["identical"])
            self.assertTrue(all(verification["sections"].values()))

            result = json.loads(
                (output_dir / "run_1.json").read_text(encoding="utf-8")
            )
            self.assertEqual(result["evaluation"]["mismatch_count"], 0)
            self.assertEqual(result["evaluation"]["accuracy"], 1.0)
            self.assertEqual(result["extraction_audit"]["mismatch_count"], 0)
            self.assertEqual(result["summary"]["processed_sentences"], 29)
            self.assertEqual(
                {error["code"] for error in result["errors"]},
                {"E_EMPTY_SENTENCE", "E_INVALID_WINDOW"},
            )
            self.assertEqual(len(result["errors"]), 3)

            negative_id = "E04"
            sentence = next(
                item
                for item in result["sentences"]
                if item["sentence_id"] == negative_id
            )
            self.assertEqual(sentence["verdict"], "entailment")
            self.assertTrue(all(item["negated"] for item in sentence["statements"]))

            contradiction = next(
                item
                for item in result["contradictions"]
                if item["sentence_id"] == "C01"
            )
            self.assertEqual(len(contradiction["evidence"]), 2)
            for evidence in contradiction["evidence"]:
                self.assertIn("baseline_mean", evidence)
                self.assertIn("endpoint_mean", evidence)
                self.assertIn("explanation", evidence)
                self.assertIn("span_start", evidence["sentence_fragment"])


if __name__ == "__main__":
    unittest.main()
