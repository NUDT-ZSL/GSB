"""End-to-end acceptance tests using the CLI and an independent simulator."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

from tests.reference_impl import simulate_reference


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def run_cli(*arguments: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "prelab_staging", *arguments],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class AcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="prelab-staging-tests-")
        cls.temp_root = Path(cls.temp.name)
        cls.run_dir = cls.temp_root / "continuous"
        result = run_cli(
            "run",
            "--messages",
            str(DATA / "messages.jsonl"),
            "--policies",
            str(DATA / "policies.json"),
            "--run-dir",
            str(cls.run_dir),
            "--fresh",
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr)
        cls.report_dir = cls.run_dir / "report"

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_reference_implementation_parity(self) -> None:
        reference = simulate_reference(DATA)
        audit = read_json(self.report_dir / "message_audit.json")
        publications = read_json(self.report_dir / "publications.json")
        switch_diffs = read_json(self.report_dir / "switch_diffs.json")
        ledgers = read_json(self.report_dir / "batch_ledgers.json")
        decisions = read_json(self.report_dir / "decisions.json")["decisions"]
        state = read_json(self.state_file())
        buckets = read_json(self.report_dir / "buckets.json")["buckets"]

        actual_outcomes = {
            item["message_key"]: item["status"]
            for item in audit["applications"]
        }
        self.assertEqual(actual_outcomes, reference["outcomes"])
        self.assertEqual(
            [entry["message_key"] for entry in publications["entries"]],
            reference["publication_keys"],
        )
        self.assertEqual(
            publications["publish_positions"],
            reference["publication_positions"],
        )
        self.assertEqual(
            [
                (check["at"], check["message_key"], check["verdict"])
                for check in state["boundary_checks"]
            ],
            [
                (check["at"], check["key"], check["verdict"])
                for check in reference["boundaries"]
            ],
        )
        actual_switch_changes = [
            (diff["switch_id"], item["message_key"], item["change"])
            for diff in switch_diffs["diffs"]
            for item in diff["items"]
        ]
        self.assertEqual(
            actual_switch_changes,
            [
                (item["switch_id"], item["key"], item["change"])
                for item in reference["switch_changes"]
            ],
        )

        actual_decisions = Counter(
            (item["kind"], item.get("message_key"), item["at"])
            for item in decisions
        )
        reference_decisions = Counter(
            (item["kind"], item["message_key"], item["at"])
            for item in reference["decisions"]
        )
        self.assertEqual(actual_decisions, reference_decisions)

        for batch in ledgers["batches"]:
            expected = reference["batches"][batch["batch_id"]]
            actual = {
                "assigned": batch["assigned_count"],
                "carried": batch["carried_in_count"],
                "active": batch["active_count"],
                "watermark": batch["watermark"],
                "promoted": batch["promoted_count"],
                "timeout": batch["timeout_evicted_count"],
                "capacity": batch["capacity_evicted_count"],
            }
            self.assertEqual(
                actual, {key: expected[key] for key in actual},
                batch["batch_id"],
            )

        for item in audit["applications"]:
            key = item["message_key"]
            if key in reference["slots"]:
                self.assertEqual(item["bucket_slot"], reference["slots"][key])
        self.assertEqual(
            [
                (fill["at"], fill["message_key"], fill["matched"])
                for fill in audit["completions"]
            ],
            [
                (fill["at"], fill["key"], fill["matched"])
                for fill in reference["fills"]
            ],
        )
        for bucket in buckets:
            if bucket["capacity_count_mode"] == "ACTIVE_ONLY":
                self.assertLessEqual(
                    bucket["active_count"], bucket["capacity_limit"]
                )

    def test_resume_is_byte_identical_to_continuous_run(self) -> None:
        resumed_dir = self.temp_root / "resumed"
        first = run_cli(
            "run",
            "--messages",
            str(DATA / "messages.jsonl"),
            "--policies",
            str(DATA / "policies.json"),
            "--run-dir",
            str(resumed_dir),
            "--fresh",
            "--stop-after",
            "7",
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("status=INTERRUPTED", first.stdout)
        second = run_cli(
            "resume", "--run-dir", str(resumed_dir), "--stop-after", "11"
        )
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertIn("status=INTERRUPTED", second.stdout)
        final = run_cli("resume", "--run-dir", str(resumed_dir))
        self.assertEqual(final.returncode, 0, final.stderr)
        self.assertIn("status=COMPLETED", final.stdout)

        continuous_files = sorted(
            path.name for path in self.report_dir.iterdir() if path.is_file()
        )
        resumed_files = sorted(
            path.name
            for path in (resumed_dir / "report").iterdir()
            if path.is_file()
        )
        self.assertEqual(continuous_files, resumed_files)
        for name in continuous_files:
            self.assertEqual(
                (self.report_dir / name).read_bytes(),
                (resumed_dir / "report" / name).read_bytes(),
                name,
            )

    def test_required_decision_coverage(self) -> None:
        summary = read_json(self.report_dir / "summary.json")
        switch_diffs = read_json(self.report_dir / "switch_diffs.json")
        buckets = read_json(self.report_dir / "buckets.json")["buckets"]
        audit = read_json(self.report_dir / "message_audit.json")
        fills = audit["completions"]
        evictions = read_json(self.report_dir / "evictions.json")
        boundaries = read_json(self.report_dir / "boundary_checks.json")

        self.assertTrue(summary["completed"])
        self.assertTrue(summary["publication_positions_contiguous"])
        self.assertEqual(summary["outcomes"]["promoted"], 3)
        self.assertEqual(summary["outcomes"]["timeout_evicted"], 4)
        self.assertEqual(summary["outcomes"]["capacity_evicted"], 4)
        self.assertEqual(summary["outcomes"]["still_staged"], 1)
        self.assertEqual(
            evictions["counts"], {"timeout": 4, "capacity": 4}
        )
        self.assertTrue(
            all(
                item["application_no"] and item["overdue_seconds"] > 0
                for item in evictions["timeout"]
            )
        )
        self.assertTrue(
            all(
                item["occupancy_before"] is not None
                and item["capacity_limit"] is not None
                for item in evictions["capacity"]
            )
        )
        self.assertEqual(len(boundaries["checks"]), 5)
        self.assertTrue(
            all(
                check["verdict"] == "KEPT_AT_EXACT_BOUNDARY"
                for check in boundaries["checks"]
            )
        )
        self.assertEqual(
            summary["switch_changes"],
            {"kept_to_expired": 1, "expired_to_kept": 1},
        )
        changes = {
            item["change"]
            for diff in switch_diffs["diffs"]
            for item in diff["items"]
        }
        self.assertIn("KEPT_TO_EXPIRED", changes)
        self.assertIn("EXPIRED_TO_KEPT", changes)
        self.assertTrue(
            any(
                fill["reason"] == "UNKNOWN_MESSAGE_KEY"
                and fill["publications_unchanged"]
                for fill in fills
            )
        )
        self.assertTrue(
            any(
                bucket["capacity_count_mode"] == "INCLUDE_EVICTED"
                for bucket in buckets
            )
        )

    def test_generation_is_repeatable(self) -> None:
        first_dir = self.temp_root / "generated-1"
        second_dir = self.temp_root / "generated-2"
        for destination in (first_dir, second_dir):
            result = run_cli(
                "generate", "--out", str(destination), "--seed", "20261130"
            )
            self.assertEqual(result.returncode, 0, result.stderr)
        for name in ("messages.jsonl", "policies.json", "scenario.json"):
            self.assertEqual(
                (first_dir / name).read_bytes(),
                (second_dir / name).read_bytes(),
                name,
            )

    def state_file(self) -> Path:
        return self.run_dir / "state.json"


if __name__ == "__main__":
    unittest.main()
