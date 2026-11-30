from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from admission_gate.policy import CompatibilityPolicy


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "admission_gate", *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


class GateIntegrationTests(unittest.TestCase):
    def run_gate(
        self,
        fixture: str,
        ci: str,
        evidence_dir: Path,
    ) -> tuple[subprocess.CompletedProcess[str], dict]:
        result = run_cli(
            "run",
            f"fixtures/{fixture}/contracts",
            f"fixtures/{fixture}/policy.yaml",
            ci,
            "--evidence-dir",
            str(evidence_dir),
            "--json",
        )
        try:
            evidence = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            self.fail(f"CLI did not emit JSON: {exc}\nstdout={result.stdout!r}\nstderr={result.stderr!r}")
        return result, evidence

    def test_compatible_fixture_passes_and_contracts_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            evidence_dir = Path(temp) / "evidence"
            result, evidence = self.run_gate("compatible", "compat-001", evidence_dir)
            self.assertEqual(0, result.returncode, result.stderr)
            self.assertEqual("passed", evidence["gate"]["conclusion"])
            self.assertTrue(evidence["gate"]["release_allowed"])
            self.assertEqual([], evidence["affected_items"])
            tests = evidence["contract_tests"]
            self.assertGreater(tests["total"], 0)
            self.assertEqual(tests["total"], tests["passed"])
            sample_ids = {item["sample_id"] for item in tests["results"]}
            self.assertTrue(any("/enum/" in sample_id for sample_id in sample_ids))
            self.assertTrue(any("/boundary/" in sample_id for sample_id in sample_ids))
            self.assertTrue(any("/response-enum/" in sample_id for sample_id in sample_ids))
            self.assertIn("example/peak-hour-known-ticket", sample_ids)
            checker = subprocess.run(
                [
                    sys.executable,
                    "independent_check.py",
                    str(evidence_dir / "compat-001.gate.json"),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(0, checker.returncode, checker.stdout + checker.stderr)

    def test_breaking_fixture_blocks_and_distinguishes_consumers(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            evidence_dir = Path(temp) / "evidence"
            result, evidence = self.run_gate("breaking", "break-001", evidence_dir)
            self.assertEqual(1, result.returncode, result.stderr)
            self.assertEqual("blocked", evidence["gate"]["conclusion"])
            self.assertFalse(evidence["gate"]["release_allowed"])
            consumers = {
                item["consumer"]: item for item in evidence["affected_consumers"]
            }
            self.assertEqual("critical", consumers["gate_firmware"]["tier"])
            self.assertEqual("blocked", consumers["gate_firmware"]["status"])
            self.assertEqual("standard", consumers["ticket_desk"]["tier"])
            self.assertEqual("exempted", consumers["ticket_desk"]["status"])
            exempt_items = [
                item
                for item in evidence["affected_items"]
                if item["consumer"] == "ticket_desk"
            ]
            self.assertTrue(exempt_items)
            self.assertTrue(
                all(item["reason_code"] == "STANDARD_WARNING_WAIVED" for item in exempt_items)
            )
            field_rows = [
                row
                for row in evidence["compatibility_matrix"]
                if row["consumer"] == "gate_firmware"
                and row["field_path"] == "/ticketId"
            ]
            self.assertTrue(field_rows)
            row = field_rows[0]
            issue_types = {issue["type"] for issue in row["issues"]}
            self.assertIn("field_renamed", issue_types)
            self.assertIn("type_changed", issue_types)
            self.assertIn("enum_removed", issue_types)
            self.assertEqual("type_changed", row["selected_issue"])
            self.assertEqual(100, row["compatibility_priority"])
            self.assertTrue(
                any(item["contract_test_failed"] for item in evidence["affected_items"])
            )
            failed = [
                item
                for item in evidence["contract_tests"]["results"]
                if not item["passed"]
            ]
            self.assertTrue(failed)
            self.assertTrue(
                all(
                    all("field_path" in failure for failure in item["failures"])
                    for item in failed
                )
            )
            checker = subprocess.run(
                [
                    sys.executable,
                    "independent_check.py",
                    str(evidence_dir / "break-001.gate.json"),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(0, checker.returncode, checker.stdout + checker.stderr)

    def test_mapping_preserves_original_locations(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            _, evidence = self.run_gate(
                "breaking",
                "mapping-001",
                Path(temp) / "evidence",
            )
            rows = [
                row
                for row in evidence["compatibility_matrix"]
                if row["consumer"] == "gate_firmware"
                and row["field_path"] == "/ticketId"
                and row["location"] == "request.body"
            ]
            self.assertTrue(rows)
            row = rows[0]
            self.assertEqual("/ticketCode", row["raw_consumer_path"])
            self.assertEqual("/ticketId", row["raw_provider_path"])
            self.assertEqual(
                "consumers/gate_firmware.yaml",
                row["consumer_source"]["file"],
            )
            self.assertEqual("provider.yaml", row["provider_source"]["file"])
            self.assertEqual(
                "/ticketCode",
                row["consumer_source"]["raw_field_path"],
            )
            self.assertEqual(
                "/ticketId",
                row["provider_source"]["raw_field_path"],
            )

    def test_structural_errors_terminate_with_pointer_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            evidence_dir = Path(temp) / "evidence"
            result = run_cli(
                "run",
                "fixtures/invalid/contracts",
                "fixtures/compatible/policy.yaml",
                "invalid-001",
                "--evidence-dir",
                str(evidence_dir),
                "--json",
            )
            self.assertEqual(3, result.returncode, result.stderr)
            evidence = json.loads(result.stdout)
            self.assertEqual("error", evidence["gate"]["conclusion"])
            self.assertFalse(evidence["gate"]["release_allowed"])
            self.assertTrue(evidence["gate"]["adjudication_terminated"])
            self.assertEqual([], evidence["compatibility_matrix"])
            errors = evidence["parse"]["errors"]
            self.assertTrue(
                any(error["code"] == "UNRESOLVED_REFERENCE" for error in errors)
            )
            self.assertTrue(
                any(error["code"] == "INVALID_SCHEMA_TYPE" for error in errors)
            )
            self.assertTrue(all(error["pointer"] for error in errors))
            self.assertTrue(
                any(error["pointer"].endswith("/$ref") for error in errors)
            )
            self.assertTrue(
                any(error["pointer"].endswith("/type") for error in errors)
            )

    def test_evidence_is_byte_stable_for_same_ci(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            evidence_dir = Path(temp) / "evidence"
            self.run_gate("compatible", "stable-001", evidence_dir)
            path = evidence_dir / "stable-001.gate.json"
            first = hashlib.sha256(path.read_bytes()).hexdigest()
            self.run_gate("compatible", "stable-001", evidence_dir)
            second = hashlib.sha256(path.read_bytes()).hexdigest()
            self.assertEqual(first, second)
            archives = sorted((evidence_dir / ".runs" / "stable-001").glob("*.json"))
            self.assertEqual(2, len(archives))
            self.assertEqual(path.read_bytes(), archives[0].read_bytes())
            self.assertEqual(path.read_bytes(), archives[1].read_bytes())

    def test_history_uses_latest_source_and_compare_reports_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            evidence_dir = Path(temp) / "evidence"
            self.run_gate("compatible", "base-001", evidence_dir)
            self.run_gate("breaking", "target-001", evidence_dir)
            history = run_cli(
                "history",
                "--ci-commit",
                "target-001",
                "--evidence-dir",
                str(evidence_dir),
                "--json",
            )
            self.assertEqual(0, history.returncode, history.stderr)
            history_data = json.loads(history.stdout)
            self.assertEqual(2, history_data["_query_meta"]["source_count"])
            self.assertTrue(
                history_data["_query_meta"]["selected_source"]["path"].endswith(
                    "target-001.gate.json"
                )
            )
            comparison = run_cli(
                "compare",
                "base-001",
                "target-001",
                "--evidence-dir",
                str(evidence_dir),
                "--json",
            )
            self.assertEqual(0, comparison.returncode, comparison.stderr)
            compared = json.loads(comparison.stdout)
            self.assertTrue(compared["added_blocks"])
            self.assertEqual([], compared["removed_blocks"])
            self.assertIn("gate_firmware", compared["affected_consumers"]["added"])
            self.assertTrue(
                compared["base"]["source"]["path"].endswith("base-001.gate.json")
            )
            self.assertTrue(
                compared["target"]["source"]["path"].endswith("target-001.gate.json")
            )


class PolicyTests(unittest.TestCase):
    def test_unmatched_combination_uses_blocking_default(self) -> None:
        policy = CompatibilityPolicy(
            {
                "policy_version": "1",
                "levels": {"compatible": 0, "warning": 1, "breaking": 2},
                "rules": [
                    {
                        "consumer_tier": "standard",
                        "compatibility_level": "warning",
                        "decision": "warn",
                        "reason_code": "KNOWN",
                    }
                ],
                "default_decision": "block",
                "default_reason_code": "NO_MATCHING_POLICY_RULE",
            }
        )
        decision = policy.decide("critical", "breaking")
        self.assertEqual("block", decision.decision)
        self.assertTrue(decision.default_applied)
        self.assertEqual("NO_MATCHING_POLICY_RULE", decision.reason_code)

    def test_exempt_rule_requires_reason_code(self) -> None:
        with self.assertRaisesRegex(Exception, "reason_code"):
            CompatibilityPolicy(
                {
                    "levels": {"warning": 1, "breaking": 2},
                    "rules": [
                        {
                            "consumer_tier": "standard",
                            "compatibility_level": "warning",
                            "decision": "exempt",
                        }
                    ],
                }
            )


if __name__ == "__main__":
    unittest.main()
