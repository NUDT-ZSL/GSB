from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from greenhouse_gray.cli import main as cli_main
from greenhouse_gray.generator import build_sample_dataset, write_sample_dataset
from greenhouse_gray.hashing import independent_routing_bucket, routing_bucket
from greenhouse_gray.ledger import Ledger
from greenhouse_gray.pipeline import run_pipeline
from greenhouse_gray.validation import validate_message, validate_routing_config


def write_minimal_config_input(
    root: Path,
    *,
    routing_percentage: int = 100,
    second_percentage: int | None = None,
) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "telemetry.jsonl").write_text(
        "\n".join(
            [
                json.dumps(
                    {
                        "message_id": "MSG-1",
                        "terminal_id": "GH-T-1",
                        "firmware_version": "v1.0.0",
                        "config_digest": "cfg-one",
                        "logical_time": "2026-12-06T08:00:00+08:00",
                        "measurement": {"temperature_c": 24.0},
                    },
                    ensure_ascii=False,
                ),
                "",
            ]
        ),
        encoding="utf-8",
    )
    routing_config = {
        "rules": [
            {
                "rule_id": "R1",
                "priority": 10,
                "match": {"firmware_version": "*", "config_digest": "*"},
                "targets": [
                    {"service_id": "old", "route_kind": "primary", "percentage": routing_percentage},
                    {
                        "service_id": "new",
                        "route_kind": "new_version",
                        "percentage": 100 - routing_percentage if second_percentage is None else second_percentage,
                    },
                ],
            }
        ]
    }
    (root / "routing_rules.json").write_text(json.dumps(routing_config), encoding="utf-8")
    mirror_config = {
        "mirror_rules": [
            {
                "rule_id": "M1",
                "match": {"firmware_version": "*", "config_digest": "*"},
                "mirror_percentage": 0,
                "sample_salt": "salt",
                "shadow_service_id": "shadow",
            }
        ]
    }
    (root / "mirror_rules.json").write_text(json.dumps(mirror_config), encoding="utf-8")
    (root / "targets.json").write_text(
        json.dumps({"targets": [{"service_id": "old", "kind": "primary"}, {"service_id": "new", "kind": "new_version"}, {"service_id": "shadow", "kind": "shadow"}]}),
        encoding="utf-8",
    )
    (root / "batch_config.json").write_text(json.dumps({"batch_capacity": 10}), encoding="utf-8")
    (root / "shadow_receipts.jsonl").write_text("", encoding="utf-8")


class HashAndConfigTests(unittest.TestCase):
    def test_routing_bucket_is_stable_and_independently_recomputable(self) -> None:
        for terminal_id, digest in [
            ("GH-T-001", "cfg-climate-control-9a17f0d3"),
            ("GH-T-018", "cfg-sensor-fusion-5b9d04c6"),
            ("terminal-without-delimiter", "digest-value"),
        ]:
            first = routing_bucket(terminal_id, digest)
            second = routing_bucket(terminal_id, digest)
            reference = independent_routing_bucket(terminal_id, digest)
            self.assertEqual(first, second)
            self.assertEqual(first, reference)
            self.assertIn(first, range(100))

    def test_routing_percentage_sum_must_be_100_and_range_valid(self) -> None:
        valid = validate_routing_config(
            {
                "rules": [
                    {
                        "rule_id": "R1",
                        "match": {"firmware_version": "*", "config_digest": "*"},
                        "targets": [
                            {"service_id": "old", "route_kind": "primary", "percentage": 90},
                            {"service_id": "new", "route_kind": "new_version", "percentage": 10},
                        ],
                    }
                ]
            }
        )
        self.assertTrue(valid["valid"], valid["errors"])

        invalid_sum = validate_routing_config(
            {
                "rules": [
                    {
                        "rule_id": "R1",
                        "match": {"firmware_version": "*", "config_digest": "*"},
                        "targets": [
                            {"service_id": "old", "route_kind": "primary", "percentage": 90},
                            {"service_id": "new", "route_kind": "new_version", "percentage": 5},
                        ],
                    }
                ]
            }
        )
        self.assertFalse(invalid_sum["valid"])
        self.assertTrue(any(error["code"] == "PERCENTAGE_SUM_INVALID" for error in invalid_sum["errors"]))

        out_of_range = validate_routing_config(
            {
                "rules": [
                    {
                        "rule_id": "R1",
                        "targets": [{"service_id": "old", "route_kind": "primary", "percentage": 120}],
                    }
                ]
            }
        )
        self.assertTrue(any(error["code"] == "PERCENTAGE_OUT_OF_RANGE" for error in out_of_range["errors"]))

    def test_message_validation_locates_missing_and_non_monotonic_fields(self) -> None:
        seen: set[str] = set()
        missing, previous = validate_message(
            {"message_id": "M1", "terminal_id": "", "firmware_version": "v1"},
            0,
            None,
            seen,
        )
        self.assertEqual(missing["status"], "rejected")
        self.assertTrue(any(error["code"] == "MISSING_FIELD" and "terminal_id" in error["location"] for error in missing["errors"]))

        first, previous = validate_message(
            {
                "message_id": "M2",
                "terminal_id": "T1",
                "firmware_version": "v1",
                "config_digest": "C1",
                "logical_time": "2026-12-06T08:00:10+08:00",
            },
            1,
            previous,
            seen,
        )
        self.assertEqual(first["status"], "accepted", first["errors"])
        self.assertIsNotNone(previous)

        late, _ = validate_message(
            {
                "message_id": "M3",
                "terminal_id": "T1",
                "firmware_version": "v1",
                "config_digest": "C1",
                "logical_time": "2026-12-06T08:00:00+08:00",
            },
            2,
            previous,
            seen,
        )
        self.assertEqual(late["status"], "rejected")
        self.assertTrue(any(error["code"] == "LOGICAL_TIME_NOT_MONOTONIC" for error in late["errors"]))

        duplicate, _ = validate_message(
            {
                "message_id": "M2",
                "terminal_id": "T1",
                "firmware_version": "v1",
                "config_digest": "C1",
                "logical_time": "2026-12-06T08:00:20+08:00",
            },
            3,
            previous,
            seen,
        )
        self.assertTrue(any(error["code"] == "DUPLICATE_MESSAGE_ID" for error in duplicate["errors"]))


class PipelineSampleTests(unittest.TestCase):
    def test_clean_generated_sample_matches_truth_and_ledger_queries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sample_dir = root / "sample"
            output_dir = root / "output"
            dataset = build_sample_dataset(seed=42, profile="clean")
            write_sample_dataset(dataset, sample_dir)
            result = run_pipeline(sample_dir, output_dir, run_id="TEST-CLEAN")

            self.assertEqual(result["status"], "completed")
            self.assertTrue(result["expected_verification"]["passed"], result["expected_verification"]["mismatches"])
            self.assertEqual(result["expected_verification"]["checked_message_count"], 180)
            self.assertEqual(result["expected_verification"]["checked_batch_count"], len(result["batches"]))
            self.assertTrue(result["consistency"]["all_consistent"])
            self.assertEqual(
                result["partition_integrity"]["unique_message_count"],
                result["summary"]["mirror_selected_count"],
            )
            self.assertEqual(result["partition_integrity"]["overlapping_message_ids"], [])
            routable_path = output_dir / "routable_messages.jsonl"
            self.assertTrue(routable_path.exists())
            self.assertEqual(len(routable_path.read_text(encoding="utf-8").strip().splitlines()), 180)

            for decision in result["routing_decisions"]:
                if decision["status"] != "routed":
                    continue
                self.assertEqual(
                    decision["routing_bucket"],
                    independent_routing_bucket(decision["terminal_id"], decision["config_digest"]),
                )
                self.assertGreaterEqual(decision["routing_bucket"], decision["interval_start"])
                self.assertLess(decision["routing_bucket"], decision["interval_end"])

            ledger = Ledger(output_dir / "ledger.sqlite3")
            terminal_payload = ledger.query_terminal("GH-T-013", "TEST-CLEAN")
            self.assertEqual(terminal_payload["message_count"], 10)
            batch_payload = ledger.query_batch(1, "TEST-CLEAN")
            self.assertEqual(batch_payload["batch"]["batch_no"], 1)
            self.assertEqual(batch_payload["consistency_report"]["status"], "CONSISTENT")
            message_payload = ledger.query_message(
                result["batches"][0]["message_ids"][0], "TEST-CLEAN"
            )
            self.assertIsNotNone(message_payload["message"]["batch_no"])

            cli_code = cli_main(
                [
                    "verify",
                    "--input",
                    str(sample_dir),
                    "--output",
                    str(output_dir),
                    "--ledger",
                    str(output_dir / "ledger.sqlite3"),
                ]
            )
            self.assertEqual(cli_code, 0)

    def test_fault_sample_reports_first_missing_and_duplicate_with_terminal(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sample_dir = root / "fault"
            output_dir = root / "fault-output"
            dataset = build_sample_dataset(seed=7, profile="fault")
            write_sample_dataset(dataset, sample_dir)
            result = run_pipeline(sample_dir, output_dir, run_id="TEST-FAULT")

            report = result["consistency"]
            self.assertFalse(report["all_consistent"])
            summary = report["summary"]
            self.assertGreaterEqual(summary["missing_message_count"], 1)
            self.assertGreaterEqual(summary["duplicate_message_count"], 1)
            first = summary["first_inconsistent"]
            self.assertIsNotNone(first["message_id"])
            self.assertIn(first["issue_type"], {"MISSING_RECEIPT", "DUPLICATE_RECEIPT"})
            self.assertTrue(first["terminal_id"].startswith("GH-T-"))

            injected = dataset["fault_injection"]["injected_faults"]
            missing = next(item for item in injected if item["type"] == "missing_receipt")
            duplicate = next(item for item in injected if item["type"] == "duplicate_receipt")
            missing_report = next(
                report for report in report["batch_reports"] if report["batch_no"] == missing["batch_no"]
            )
            self.assertEqual(missing_report["first_inconsistent_message_id"], missing["message_id"])
            self.assertEqual(missing_report["first_terminal_id"], missing["terminal_id"])
            duplicate_report = next(
                report for report in report["batch_reports"] if report["batch_no"] == duplicate["batch_no"]
            )
            duplicate_issue = next(
                issue for issue in duplicate_report["issues"] if issue["message_id"] == duplicate["message_id"]
            )
            self.assertEqual(duplicate_issue["category"], "duplicate")
            self.assertEqual(duplicate_issue["terminal_id"], duplicate["terminal_id"])

            view = result["terminal_view"]
            classifications = {item["terminal_id"]: item["classification"] for item in view["inconsistent_terminals"]}
            self.assertIn(missing["terminal_id"], classifications)
            self.assertIn(duplicate["terminal_id"], classifications)
            self.assertTrue(all(item["route_deviation_count"] == 0 for item in view["inconsistent_terminals"]))
            self.assertTrue(result["expected_verification"]["passed"])

            batch_payload = Ledger(output_dir / "ledger.sqlite3").query_batch(
                duplicate["batch_no"], "TEST-FAULT"
            )
            self.assertEqual(batch_payload["consistency_report"]["status"], "INCONSISTENT")

    def test_invalid_routing_config_blocks_routing_and_persists_diagnosis(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sample_dir = root / "bad-config"
            output_dir = root / "bad-output"
            write_minimal_config_input(sample_dir, routing_percentage=90, second_percentage=5)
            result = run_pipeline(sample_dir, output_dir, run_id="TEST-CONFIG-INVALID")

            self.assertEqual(result["status"], "config_invalid")
            self.assertEqual(result["adjudications"], [])
            self.assertTrue(
                any(error["code"] == "PERCENTAGE_SUM_INVALID" for error in result["validation_report"]["routing_config"]["errors"])
            )
            self.assertTrue((output_dir / "validation_report.json").exists())
            self.assertTrue((output_dir / "message_diagnostics.jsonl").exists())
            runs = Ledger(output_dir / "ledger.sqlite3").list_runs()
            self.assertTrue(any(run["run_id"] == "TEST-CONFIG-INVALID" for run in runs))


if __name__ == "__main__":
    unittest.main(verbosity=2)
