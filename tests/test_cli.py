import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from overlap_diag.generator import _make_bucket_scheme, generate_samples, scheme_specs
from overlap_diag.util import read_json, write_json


ROOT = Path(__file__).resolve().parents[1]


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "overlap_diag", *args],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_unknown_layer_exits_with_business_code_and_no_timeline(self):
        with tempfile.TemporaryDirectory() as directory:
            generated = generate_samples(directory, seed=8, steps=2)
            scheme = _make_bucket_scheme(
                next(spec for spec in scheme_specs() if spec.scheme_id == "balanced_4")
            )
            scheme["buckets"][0]["layers"].append("L404.unknown")
            bad_scheme = Path(directory) / "bad_unknown.json"
            write_json(bad_scheme, scheme)
            completed = self.run_cli(
                "simulate",
                "--events",
                generated["events_path"],
                "--scheme",
                str(bad_scheme),
                "--no-store",
                "--json",
            )
            self.assertEqual(completed.returncode, 22, completed.stdout + completed.stderr)
            payload = json.loads(completed.stdout)
            self.assertFalse(payload["ok"])
            self.assertEqual(payload["business_code"], 22)
            self.assertNotIn("steps", payload)
            self.assertIn("bucket_partition", payload)

    def test_missing_gradient_exits_with_business_code_26(self):
        with tempfile.TemporaryDirectory() as directory:
            generated = generate_samples(directory, seed=9, steps=2)
            events = read_json(generated["events_path"])
            del events["steps"][0]["layers"][2]["grad_elements"]
            bad_events = Path(directory) / "bad_events.json"
            write_json(bad_events, events)
            completed = self.run_cli(
                "simulate",
                "--events",
                str(bad_events),
                "--scheme",
                generated["schemes"]["balanced_4"]["path"],
                "--no-store",
                "--json",
            )
            self.assertEqual(completed.returncode, 26, completed.stdout + completed.stderr)
            payload = json.loads(completed.stdout)
            self.assertEqual(payload["business_code"], 26)
            error = payload["errors"][0]
            self.assertEqual(error["affected"]["steps"], [1])
            self.assertTrue(error["affected"]["buckets"])
            self.assertNotIn("steps", payload)

    def test_diagnose_and_history_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            generated = generate_samples(directory, seed=10, steps=4)
            db_path = Path(directory) / "history.sqlite3"
            compare = self.run_cli(
                "compare",
                "--events",
                generated["events_path"],
                "--schemes-dir",
                str(Path(directory) / "buckets"),
                "--db",
                str(db_path),
            )
            self.assertEqual(compare.returncode, 0, compare.stdout + compare.stderr)
            self.assertIn("RECOMMENDED", compare.stdout)
            diagnose = self.run_cli(
                "diagnose",
                "--events",
                generated["events_path"],
                "--scheme",
                generated["schemes"]["balanced_8"]["path"],
                "--step",
                "2",
                "--bucket",
                "1",
            )
            self.assertEqual(diagnose.returncode, 0, diagnose.stdout + diagnose.stderr)
            self.assertIn("compute|", diagnose.stdout)
            self.assertIn("ANSWER", diagnose.stdout)
            history = self.run_cli(
                "history",
                "--scheme-id",
                "balanced_8",
                "--db",
                str(db_path),
            )
            self.assertEqual(history.returncode, 0, history.stdout + history.stderr)
            self.assertIn("HISTORY", history.stdout)


if __name__ == "__main__":
    unittest.main()

