from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class CliTests(unittest.TestCase):
    def test_generate_run_restart_and_gap_rejection(self) -> None:
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            generate = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "endpoint_kernel",
                    "generate",
                    "--out",
                    str(work / "data"),
                    "--seed",
                    "11",
                    "--events",
                    "40",
                    "--endpoints",
                    "6",
                    "--agents",
                    "3",
                    "--lag-threshold",
                    "1",
                ],
                cwd=str(root),
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(generate.returncode, 0, generate.stderr)
            run = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "endpoint_kernel",
                    "run",
                    "--input",
                    str(work / "data" / "bundle.json"),
                    "--state-dir",
                    str(work / "state"),
                    "--report",
                    str(work / "report.json"),
                ],
                cwd=str(root),
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            report = json.loads((work / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(report["global_version"], 40)
            self.assertTrue(report["snapshots"]["all_consistent"])
            self.assertEqual(report["difference_report"]["difference_count"], 0)

            gap = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "endpoint_kernel",
                    "run",
                    "--input",
                    str(work / "data" / "bundle.json"),
                    "--state-dir",
                    str(work / "state"),
                    "--batch",
                    str(work / "data" / "invalid_gap_batch.json"),
                ],
                cwd=str(root),
                check=False,
                capture_output=True,
                text=True,
            )
            self.assertEqual(gap.returncode, 2)
            self.assertIn("E_GAP", gap.stdout)
            persisted = json.loads(
                (work / "state" / "committed_state.json").read_text(encoding="utf-8")
            )
            self.assertEqual(persisted["global_version"], 40)
            self.assertEqual(persisted["commit_seq"], 1)


if __name__ == "__main__":
    unittest.main()
