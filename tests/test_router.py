from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from claim_router.rules import (
    evaluate_expression,
    parse_condition,
    validate_rules,
)


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MESSAGES = DATA / "messages_seed20261129.json"
QUEUES = DATA / "queues.json"


def run_cli(
    rules: Path,
    database: Path,
    output: Path,
    messages: Path = MESSAGES,
    expected: int = 0,
) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "claim_router",
            "--messages",
            str(messages),
            "--rules",
            str(rules),
            "--queues",
            str(QUEUES),
            "--db",
            str(database),
            "--output-dir",
            str(output),
        ],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != expected:
        raise AssertionError(
            f"CLI exit {completed.returncode}, expected {expected}\n"
            f"stdout={completed.stdout}\nstderr={completed.stderr}"
        )
    return completed


def output_hashes(path: Path) -> dict[str, str]:
    return {
        item.name: hashlib.sha256(item.read_bytes()).hexdigest()
        for item in sorted(path.iterdir())
        if item.is_file()
    }


class ExpressionTests(unittest.TestCase):
    def test_supported_expression_forms(self) -> None:
        message = {
            "document_id": "D1",
            "insurance_type": "MEDICAL",
            "claim_amount": 150_000,
            "accident_type": "ILLNESS",
            "channel": "ONLINE",
            "report_time": "2026-11-01T10:00:00+08:00",
        }
        expression = parse_condition(
            'insurance_type IN ["MEDICAL", "CRITICAL"] '
            "AND claim_amount BETWEEN 100000 AND 200000 "
            'AND NOT (channel == "AGENT" OR channel NOT IN ["ONLINE", "MOBILE"])'
        )
        evaluation = evaluate_expression(expression, message)
        self.assertTrue(evaluation.value)
        self.assertEqual(len(evaluation.checks), 4)

        self.assertFalse(
            evaluate_expression(
                parse_condition("claim_amount > 200000"), message
            ).value
        )
        self.assertTrue(
            evaluate_expression(
                parse_condition("claim_amount != 0 AND claim_amount <= 150000"),
                message,
            ).value
        )

    def test_priority_and_rule_errors_are_aggregated(self) -> None:
        document = {
            "version": "bad-v",
            "effective_order": 1,
            "rules": [
                {
                    "rule_id": "BAD_SYNTAX",
                    "priority": 10,
                    "target_queue": "approval",
                    "condition": "claim_amount >>> 10",
                },
                {
                    "rule_id": "BAD_FIELD",
                    "priority": 10,
                    "target_queue": "missing_queue",
                    "condition": "unknown_field == 1",
                },
            ],
        }
        validation = validate_rules(
            document, {"approval", "manual_exception"}
        )
        self.assertFalse(validation.valid)
        categories = {issue["category"] for issue in validation.issues}
        self.assertTrue(
            {
                "syntax_error",
                "unknown_field",
                "unknown_queue",
                "duplicate_priority",
            }.issubset(categories)
        )


class RoutingTests(unittest.TestCase):
    def test_invalid_rules_do_not_route(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rules = root / "bad_rules.json"
            rules.write_text(
                json.dumps(
                    {
                        "version": "bad-v",
                        "effective_order": 1,
                        "rules": [
                            {
                                "rule_id": "BAD_SYNTAX",
                                "priority": 10,
                                "target_queue": "approval",
                                "condition": "claim_amount >>> 10",
                            },
                            {
                                "rule_id": "BAD_FIELD",
                                "priority": 10,
                                "target_queue": "missing_queue",
                                "condition": "unknown_field == 1",
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )
            output = root / "out"
            run_cli(rules, root / "state.db", output, expected=2)
            validation = json.loads(
                (output / "rule_validation.json").read_text(encoding="utf-8")
            )
            self.assertFalse(validation["valid"])
            self.assertEqual(validation["version"], "bad-v")
            categories = {
                item["category"] for item in validation["errors"]
            }
            self.assertIn("syntax_error", categories)
            self.assertIn("unknown_field", categories)
            self.assertIn("unknown_queue", categories)
            self.assertIn("duplicate_priority", categories)
            self.assertFalse((output / "route_results.json").exists())
            manifest = json.loads(
                (output / "run_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest["status"], "rule_validation_failed")

    def test_message_errors_are_isolated_and_counted(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            messages = [
                {
                    "document_id": "OK-1",
                    "insurance_type": "MEDICAL",
                    "claim_amount": 1_500_000,
                    "accident_type": "INJURY",
                    "channel": "ONLINE",
                    "report_time": "2026-11-01T10:00:00+08:00",
                },
                {
                    "document_id": "MISSING-AMOUNT",
                    "insurance_type": "MEDICAL",
                    "accident_type": "INJURY",
                    "channel": "ONLINE",
                    "report_time": "2026-11-01T10:00:00+08:00",
                },
                {
                    "document_id": "STRING-AMOUNT",
                    "insurance_type": "MEDICAL",
                    "claim_amount": "100",
                    "accident_type": "INJURY",
                    "channel": "ONLINE",
                    "report_time": "2026-11-01T10:00:00+08:00",
                },
                {
                    "document_id": "NEGATIVE",
                    "insurance_type": "MEDICAL",
                    "claim_amount": -1,
                    "accident_type": "INJURY",
                    "channel": "ONLINE",
                    "report_time": "2026-11-01T10:00:00+08:00",
                },
                {
                    "document_id": "BAD-DATE",
                    "insurance_type": "MEDICAL",
                    "claim_amount": 100_000,
                    "accident_type": "INJURY",
                    "channel": "ONLINE",
                    "report_time": "2026-02-30",
                },
                "not-an-object",
            ]
            messages_path = root / "messages.json"
            messages_path.write_text(
                json.dumps(messages), encoding="utf-8"
            )
            output = root / "out"
            run_cli(
                DATA / "rules_v1.json",
                root / "state.db",
                output,
                messages=messages_path,
            )
            results = json.loads(
                (output / "route_results.json").read_text(encoding="utf-8")
            )["records"]
            self.assertEqual([item["status"] for item in results].count("error"), 5)
            for item in results:
                if item["status"] == "error":
                    self.assertIsNone(item["target_queue"])
                    self.assertIsNone(item["rule_id"])
            error_summary = json.loads(
                (output / "error_summary.json").read_text(encoding="utf-8")
            )
            codes = {
                item["code"] for item in error_summary["by_code"]
            }
            self.assertTrue(
                {
                    "MISSING_FIELD",
                    "INVALID_FIELD_TYPE",
                    "NEGATIVE_AMOUNT",
                    "INVALID_REPORT_TIME",
                    "MESSAGE_NOT_OBJECT",
                }.issubset(codes)
            )
            summary = json.loads(
                (output / "route_summary.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["totals"]["error_message_count"], 5)
            self.assertTrue(summary["reconciliation"]["valid"])
            traces = json.loads(
                (output / "match_traces.json").read_text(encoding="utf-8")
            )["records"]
            self.assertEqual(len(results), len(traces))
            for trace in traces:
                if trace["outcome"] == "error":
                    self.assertEqual(trace["steps"], [])

    def test_sample_versions_index_trace_and_diff(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "state.db"
            output = root / "out"
            run_cli(DATA / "rules_v1.json", database, output)
            v1_results = json.loads(
                (output / "route_results.json").read_text(encoding="utf-8")
            )["records"]
            self.assertTrue(all(item["index_consistent"] for item in v1_results))
            consistency = json.loads(
                (output / "index_consistency.json").read_text(encoding="utf-8")
            )
            self.assertTrue(consistency["consistent"])
            summary = json.loads(
                (output / "route_summary.json").read_text(encoding="utf-8")
            )
            self.assertTrue(summary["reconciliation"]["valid"])

            run_cli(DATA / "rules_v2.json", database, output)
            diff = json.loads(
                (output / "version_diff.json").read_text(encoding="utf-8")
            )
            reasons = {
                item["change_reason"] for item in diff["changes"]
            }
            self.assertTrue(
                {
                    "RULE_INVALIDATED",
                    "CONDITION_NOT_MET",
                    "PRIORITY_CHANGED",
                    "NEW_RULE_MATCHED",
                }.issubset(reasons)
            )
            self.assertEqual(diff["old_version"], "2026.11-v1")
            self.assertEqual(diff["new_version"], "2026.11-v2")

            acceptance = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "tools" / "verify_acceptance.py"),
                    "--messages",
                    str(MESSAGES),
                    "--rules",
                    str(DATA / "rules_v2.json"),
                    "--queues",
                    str(QUEUES),
                    "--output-dir",
                    str(output),
                    "--old-rules",
                    str(DATA / "rules_v1.json"),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(
                acceptance.returncode,
                0,
                msg=acceptance.stdout + acceptance.stderr,
            )

            with sqlite3.connect(database) as connection:
                row = connection.execute(
                    """
                    SELECT version, effective_order, length(digest),
                           previous_content_json IS NOT NULL
                    FROM rule_snapshot
                    """
                ).fetchone()
            self.assertEqual(row[0], "2026.11-v2")
            self.assertEqual(row[1], 2)
            self.assertEqual(row[2], 64)
            self.assertEqual(row[3], 1)

    def test_repeat_run_is_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            database = root / "state.db"
            output = root / "out"
            run_cli(DATA / "rules_v1.json", database, output)
            run_cli(DATA / "rules_v2.json", database, output)
            first = output_hashes(output)
            run_cli(DATA / "rules_v2.json", database, output)
            second = output_hashes(output)
            self.assertEqual(first, second)


if __name__ == "__main__":
    unittest.main()
