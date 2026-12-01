from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


class CliTests(unittest.TestCase):
    def test_generate_run_incremental_and_history(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            data = root / "data.json"
            generated = _run(
                "-m",
                "seedbed_kernel",
                "generate",
                "--seed",
                "123",
                "--pools",
                "4",
                "--records-per-pool",
                "8",
                "--append-batches",
                "1",
                "--output",
                str(data),
            )
            self.assertEqual(generated.returncode, 0, generated.stderr)
            self.assertTrue(data.exists())

            run_dir = root / "run"
            full = _run(
                "-m",
                "seedbed_kernel",
                "run",
                "--input",
                str(data),
                "--output-dir",
                str(run_dir),
                "--cpu-budget-ms",
                "100000",
                "--sample-rows",
                "32",
                "--block-sizes",
                "512,1024",
                "--algorithms",
                "store,zlib-6",
                "--fail-on-check",
            )
            self.assertEqual(full.returncode, 0, full.stderr)
            summary = json.loads(full.stdout)
            self.assertTrue(summary["consistency"]["passed"])

            incremental_dir = root / "incremental"
            incremental = _run(
                "-m",
                "seedbed_kernel",
                "incremental",
                "--input",
                str(data),
                "--output-dir",
                str(incremental_dir),
                "--all-batches",
                "--cpu-budget-ms",
                "100000",
                "--sample-rows",
                "32",
                "--block-sizes",
                "512,1024",
                "--algorithms",
                "store,zlib-6",
                "--fail-on-check",
            )
            self.assertEqual(incremental.returncode, 0, incremental.stderr)
            inc_summary = json.loads(incremental.stdout)
            self.assertTrue(inc_summary["passed"])

            history = _run(
                "-m",
                "seedbed_kernel",
                "history",
                "--output-dir",
                str(run_dir),
            )
            self.assertEqual(history.returncode, 0, history.stderr)
            self.assertEqual(json.loads(history.stdout)["history_runs"], 1)


if __name__ == "__main__":
    unittest.main()
