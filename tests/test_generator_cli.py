from __future__ import annotations

import argparse
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import main as cli
from adjudicator.engine import adjudicate
from adjudicator.generator import DEFAULT_SEED, generate_dataset
from adjudicator.parser import load_json, parse_documents
from adjudicator.verification import verify_reference


ROOT = Path(__file__).resolve().parents[1]


class GeneratorAndCliTests(unittest.TestCase):
    def test_fixed_seed_is_reproducible_and_scenarios_are_present(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            first_summary = generate_dataset(first, seed=DEFAULT_SEED)
            generate_dataset(second, seed=DEFAULT_SEED)
            self.assertTrue(all(first_summary["scenario_checks"].values()))
            for name in ("registrations.json", "renewals.json", "truth.json", "queries.json"):
                self.assertEqual(
                    (Path(first) / name).read_bytes(),
                    (Path(second) / name).read_bytes(),
                )

    def test_generated_lease_truth_and_reference_are_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / "data"
            generate_dataset(data)
            registrations = load_json(data / "registrations.json")
            renewals = load_json(data / "renewals.json")
            truth = load_json(data / "truth.json")
            parsed = parse_documents(
                registrations,
                renewals,
                default_grace_seconds=registrations["default_grace_seconds"],
            )
            result = adjudicate(parsed)
            for instance_id, expected in truth["lease_truth"].items():
                actual = result["leases"][instance_id]
                self.assertEqual(actual["final_expires_at"], expected["final_expires_at"])
                self.assertEqual(actual["final_lease_state"], expected["final_lease_state"])
                actual_checks = [
                    {
                        "event_seq": item["event_seq"],
                        "at": item["at"],
                        "result": item["result"],
                        "lease_expired_before": item["lease_expired_before"],
                        "accepted": item["accepted"],
                        "expires_before": item["expires_before"],
                        "expires_after": item["expires_after"],
                        "lease_state_after": item["lease_state_after"],
                    }
                    for item in actual["renewals"]
                ]
                self.assertEqual(actual_checks, expected["renewals"])
                for expected_trace in truth["expected_state_trajectories"][instance_id]:
                    checkpoint = next(
                        item
                        for item in result["checkpoints"]
                        if item["logical_time"] == expected_trace["at"]
                    )
                    actual_state = checkpoint["instances"][instance_id]
                    for field_name in (
                        "lease_state",
                        "lease_expires_at",
                        "remaining_seconds",
                        "version_lagging",
                        "exclusion_reason",
                        "winner_instance_id",
                    ):
                        self.assertEqual(
                            actual_state[field_name],
                            expected_trace[field_name],
                            f"{instance_id} {field_name} @ {expected_trace['at']}",
                        )
            verification = verify_reference(parsed, main_result=result)
            self.assertTrue(verification["ok"], verification["differences"])
            self.assertGreater(verification["checked_checkpoints"], 0)
            self.assertGreater(verification["checked_snapshots"], 0)

    def test_verify_cli_exit_code_is_zero_for_generated_sample(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / "data"
            generate_dataset(data)
            db = Path(temp) / "directory.db"
            report = Path(temp) / "verification.json"
            process = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "main.py"),
                    "verify",
                    "--registrations",
                    str(data / "registrations.json"),
                    "--renewals",
                    str(data / "renewals.json"),
                    "--db",
                    str(db),
                    "--report",
                    str(report),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            payload = json.loads(process.stdout)
            self.assertTrue(payload["ok"])
            self.assertTrue(report.exists())

    def test_divergent_verification_returns_nonzero_from_command(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / "data"
            generate_dataset(data)
            args = argparse.Namespace(
                registrations=str(data / "registrations.json"),
                renewals=str(data / "renewals.json"),
                grace_seconds=None,
                db=None,
                report=str(Path(temp) / "verification.json"),
                detail=False,
            )
            difference = {
                "logical_time": "2026-01-01T00:10:00Z",
                "org_id": "museum-archive",
                "instance_id": "museum-index-v1",
                "field": "instance.lease_state",
                "expected": "valid",
                "actual": "expired",
            }
            with mock.patch(
                "main.verify_reference",
                return_value={
                    "ok": False,
                    "difference_count": 1,
                    "differences": [difference],
                    "checked_checkpoints": 1,
                    "checked_snapshots": 1,
                    "reference": {},
                },
            ):
                with contextlib.redirect_stdout(io.StringIO()) as output:
                    code = cli.command_verify(args)
            self.assertEqual(code, 1)
            self.assertFalse(json.loads(output.getvalue())["ok"])

    def test_query_cli_miss_uses_nonzero_exit(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp) / "data"
            generate_dataset(data)
            db = Path(temp) / "directory.db"
            run = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "main.py"),
                    "run",
                    "--registrations",
                    str(data / "registrations.json"),
                    "--renewals",
                    str(data / "renewals.json"),
                    "--db",
                    str(db),
                    "--report",
                    str(Path(temp) / "adjudication.json"),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            query_document = load_json(data / "queries.json")
            miss = next(item for item in query_document["queries"] if not item["expected_hit"])
            process = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "main.py"),
                    "query",
                    "--db",
                    str(db),
                    "--start",
                    miss["query_start"],
                    "--end",
                    miss["query_end"],
                    "--directory-version",
                    str(miss["directory_version"]),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(process.returncode, 3)
            payload = json.loads(process.stdout)
            self.assertFalse(payload["hit"])
            self.assertTrue(payload["missing_coverage"])


if __name__ == "__main__":
    unittest.main()
