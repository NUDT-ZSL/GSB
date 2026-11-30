from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def test_cli_writes_ledger_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "run"
            result = subprocess.run(
                [
                    sys.executable,
                    "run.py",
                    "--output",
                    str(output),
                    "--fail-on-reference-mismatch",
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            ledger = json.loads(
                (output / "capacity_ledger.json").read_text(encoding="utf-8")
            )
            self.assertTrue(ledger["reference_validation"]["passed"])
            self.assertTrue((output / "summary.md").exists())
            self.assertTrue((output / "gap_register.csv").exists())


if __name__ == "__main__":
    unittest.main()
