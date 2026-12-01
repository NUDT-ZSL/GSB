"""Requirement 8: CLI one-shot JSON records and interactive REPL session."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dentalpool.cli import main as cli_main
from dentalpool.demo import DemoSession
from dentalpool.report import list_run_records

MANIFEST = os.path.join(ROOT, "data", "inputs_manifest.json")


class TestCliRun(unittest.TestCase):
    def test_run_writes_json_record_with_required_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "record.json")
            rc = cli_main(["run", "--manifest", MANIFEST, "--out", out])
            self.assertEqual(rc, 0)
            self.assertTrue(os.path.isfile(out))
            with open(out, encoding="utf-8") as handle:
                record = json.load(handle)
            self.assertEqual(record["status"], "E_OK")
            self.assertIn("config_summary", record)
            self.assertIn("attribution", record)
            self.assertIn("diff_list", record["attribution"])
            self.assertIn("conservation", record)
            for pt, rep in record["conservation"].items():
                self.assertEqual(rep["status"], "E_OK")
            # Config summary carries the parameters used for rerun comparison.
            self.assertEqual(record["config_summary"]["window_size"], 8)
            self.assertEqual(record["config_summary"]["stride"], 4)

    def test_run_with_set_overrides(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "record.json")
            rc = cli_main([
                "run", "--manifest", MANIFEST, "--out", out,
                "--set", "window_size=6", "--set", "stride=3",
                "--set", "pool_types=max,avg",
            ])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as handle:
                record = json.load(handle)
            self.assertEqual(record["config_summary"]["window_size"], 6)
            self.assertEqual(record["config_summary"]["stride"], 3)
            self.assertEqual(record["window_count"], 9)

    def test_verify_command_passes(self):
        rc = cli_main(["verify"])
        self.assertEqual(rc, 0)


class TestInteractiveSession(unittest.TestCase):
    def test_session_set_rerun_history_compare(self):
        with tempfile.TemporaryDirectory() as runs_dir:
            session = DemoSession(MANIFEST, runs_dir=runs_dir, auto_run=True)
            self.assertIn("E_OK", session.bootstrap_output)

            output = session.handle_command("set window_size 6")
            self.assertIn("参数已更新", output)
            self.assertIn("status=E_OK", output)
            self.assertTrue(list_run_records(runs_dir))

            output = session.handle_command("show attribution")
            self.assertIn("边界重叠归属报告", output)
            self.assertIn("差异清单", output)

            output = session.handle_command("show grad")
            self.assertIn("梯度分配与守恒校验", output)

            history = session.handle_command("history")
            self.assertIn("run_", history)

            records = list_run_records(runs_dir)
            self.assertGreaterEqual(len(records), 2)
            path_a = records[0]["path"]
            path_b = records[-1]["path"]
            comparison = session.handle_command(f"compare {path_a} {path_b}")
            self.assertIn("配置差异", comparison)

            selftest = session.handle_command("selftest")
            self.assertIn("总体结果: 全部通过", selftest)

            self.assertEqual(session.handle_command("quit"), "再见。")
            self.assertTrue(session.should_quit)

    def test_session_fault_command_reports_E_GRAD_and_continues(self):
        with tempfile.TemporaryDirectory() as runs_dir:
            session = DemoSession(MANIFEST, runs_dir=runs_dir, auto_run=False)
            output = session.handle_command("set fault_mode avg_zero_pad")
            self.assertIn("E_GRAD", output)
            self.assertIn("W6", output)
            self.assertIn("avg", output)
            self.assertIn("实测残差", output)
            # Session stays alive; clearing the fault reruns successfully.
            recovery = session.handle_command("set fault_mode none")
            self.assertIn("status=E_OK", recovery)

    def test_piped_repl_process(self):
        with tempfile.TemporaryDirectory() as runs_dir:
            proc = subprocess.run(
                [sys.executable, "-m", "dentalpool.demo",
                 "--manifest", MANIFEST, "--runs-dir", runs_dir],
                input="history\nquit\n",
                capture_output=True, text=True, cwd=ROOT, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr[-2000:])
            self.assertIn("运行记录(JSON)已保存", proc.stdout)
            self.assertIn("运行记录目录", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
