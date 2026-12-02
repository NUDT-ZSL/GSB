from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from streamguard.cli import main


class CliTests(unittest.TestCase):
    def test_cli_writes_complete_artifact_set(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            exit_code = main(
                [
                    "--out",
                    temp_dir,
                    "--no-snapshot",
                    "--quiet",
                ]
            )
            self.assertEqual(exit_code, 0)
            latest = Path(temp_dir) / "latest"
            expected = {
                "scenario.json",
                "decision_table.csv",
                "rate_curve.csv",
                "latency_ledger.csv",
                "underruns.csv",
                "sync_warnings.csv",
                "validation.json",
                "comparison.json",
                "timeline.png",
                "run_summary.json",
            }
            present = {path.name for path in latest.iterdir()}
            self.assertTrue(expected.issubset(present))
            self.assertGreater((latest / "timeline.png").stat().st_size, 1000)


if __name__ == "__main__":
    unittest.main()
