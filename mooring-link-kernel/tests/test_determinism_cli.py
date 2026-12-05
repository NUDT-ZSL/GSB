from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _support import CONFIG_PATH, ROOT


class DeterminismAndCliTests(unittest.TestCase):
    def test_same_seed_in_different_cwd_produces_byte_identical_files(self):
        with tempfile.TemporaryDirectory(prefix="mooring-determinism-") as temporary:
            base = Path(temporary)
            work_a = base / "work-a"
            work_b = base / "work-b"
            work_a.mkdir()
            work_b.mkdir()

            command = [
                sys.executable,
                str(ROOT / "main.py"),
                "generate",
                "--config",
                str(CONFIG_PATH),
                "--output",
                "dataset",
            ]
            for work_dir in (work_a, work_b):
                completed = subprocess.run(
                    command,
                    cwd=work_dir,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                self.assertIn("已生成确定性数据集", completed.stdout)

            files_a = sorted(path.relative_to(work_a / "dataset") for path in (work_a / "dataset").rglob("*") if path.is_file())
            files_b = sorted(path.relative_to(work_b / "dataset") for path in (work_b / "dataset").rglob("*") if path.is_file())
            self.assertEqual([str(path) for path in files_a], [str(path) for path in files_b])
            self.assertGreaterEqual(len(files_a), 4)
            for relative in files_a:
                self.assertEqual(
                    (work_a / "dataset" / relative).read_bytes(),
                    (work_b / "dataset" / relative).read_bytes(),
                    msg=f"字节不一致: {relative}",
                )

            truth_a = json.loads((work_a / "dataset" / "truth.json").read_text(encoding="utf-8"))
            self.assertEqual(truth_a["seed"], 20261206)
            self.assertEqual(truth_a["input_files"]["probes.jsonl"]["record_count"], 723)

            run_command = [
                sys.executable,
                str(ROOT / "main.py"),
                "run",
                "--config",
                str(CONFIG_PATH),
                "--input",
                "dataset",
                "--output",
                "analysis",
            ]
            run_completed = subprocess.run(
                run_command,
                cwd=work_a,
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertIn("处理完成", run_completed.stdout)
            db_path = work_a / "analysis" / "mooring_link_kernel.sqlite3"
            self.assertTrue(db_path.is_file())

            query_command = [
                sys.executable,
                str(ROOT / "main.py"),
                "query-cycle",
                "--db",
                str(db_path),
                "--link",
                "MOOR-C03",
                "--cycle",
                "C0078",
            ]
            query_completed = subprocess.run(
                query_command,
                text=True,
                capture_output=True,
                check=True,
            )
            payload = json.loads(query_completed.stdout)
            self.assertTrue(payload["found"])
            self.assertEqual(
                [interval["attribution_type"] for interval in payload["degradation_intervals"]],
                ["bidirectional_common_cause"],
            )
            self.assertEqual(
                [action["action_id"] for action in payload["maintenance_actions"]],
                ["MA-MOOR-C03"],
            )

    def test_config_and_seed_are_retained_in_repository(self):
        config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        self.assertEqual(config["seed"], 20261206)
        self.assertEqual(config["window"]["window_cycles"], 10)
        self.assertEqual(config["window"]["step_cycles"], 5)
        self.assertTrue((ROOT / "mooring_kernel" / "generator.py").is_file())
        self.assertTrue((ROOT / "scripts" / "run_tests.sh").is_file())


if __name__ == "__main__":
    unittest.main()
