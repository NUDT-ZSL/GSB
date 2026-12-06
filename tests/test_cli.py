from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "speech_batch", *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
    )


class CLITests(unittest.TestCase):
    def test_run_query_verify_compare_workflow(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            db = str(Path(tempdir) / "batch.sqlite")
            result_path = str(Path(tempdir) / "result.json")
            run = run_cli(
                "run",
                "--db",
                db,
                "--output",
                result_path,
                "--seed",
                "2026",
                "--count",
                "24",
                "--cost-limit",
                "30",
                "--inject-bad-samples",
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            payload = json.loads(Path(result_path).read_text(encoding="utf-8"))
            self.assertEqual(payload["summary"]["valid_jobs"], 24)
            self.assertEqual(payload["summary"]["validated_out_jobs"], 3)
            self.assertTrue(payload["batches"])

            job_id = payload["decisions"][0]["job_id"]
            query = run_cli("query", "--db", db, "--job-id", job_id)
            self.assertEqual(query.returncode, 0, query.stderr)
            query_payload = json.loads(query.stdout)
            self.assertTrue(query_payload["found"])

            window_no = payload["batches"][0]["window_no"]
            window = run_cli("query", "--db", db, "--window", str(window_no))
            self.assertEqual(window.returncode, 0, window.stderr)
            window_payload = json.loads(window.stdout)
            self.assertEqual(
                len(window_payload["batches"]),
                len(
                    [
                        item
                        for item in payload["batches"]
                        if item["window_no"] == window_no
                    ]
                ),
            )

            verify = run_cli("verify", "--db", db)
            self.assertEqual(verify.returncode, 0, verify.stderr)
            self.assertEqual(json.loads(verify.stdout)["status"], "PASS")

            compare = run_cli("compare", "--db", db, "--cost-limit", "20")
            self.assertEqual(compare.returncode, 0, compare.stderr)
            compare_payload = json.loads(compare.stdout)
            self.assertEqual(compare_payload["status"], "CONSISTENT")
            self.assertEqual(compare_payload["comparison"]["message"], "逐批一致")

    def test_zero_window_length_returns_business_error_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            db = str(Path(tempdir) / "batch.sqlite")
            result = run_cli("run", "--db", db, "--window-length", "0")
            self.assertEqual(result.returncode, 2)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["error_code"], "E_WINDOW_LENGTH_ZERO")
            self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()

