"""threading 并发批处理、sqlite 持久化与 CLI 端到端测试。"""

from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from handover_sim.cli import main as cli_main
from handover_sim.model import load_config
from handover_sim.storage import open_db, run_files_threaded, save_run

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "samples" / "isolation_config.json")
BATCH = ROOT / "samples" / "handover_batch_20261202.json"
GOLDEN = ROOT / "samples" / "manifests" / "ho_reversal_deadlock.json"


class ThreadedBatchAndStorageTests(unittest.TestCase):
    def test_threaded_batch_writes_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "runs.db"
            result = run_files_threaded(
                [BATCH], db_path=db_path, config=CONFIG, max_workers=3
            )
            self.assertEqual(result["errors"], [])
            self.assertEqual(result["file_count"], 1)
            self.assertEqual(result["manifest_count"], 3)
            self.assertEqual(result["thread_count"], 3)
            self.assertEqual(len(result["reports"]), 3)

            self.assertTrue(db_path.exists())
            conn = sqlite3.connect(str(db_path))
            try:
                self.assertEqual(conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 3)
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM wait_edges").fetchone()[0], 4
                )
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM deadlock_cycles").fetchone()[0], 1
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT rollback_set FROM runs WHERE run_id='HO-REV-01'"
                    ).fetchone()[0],
                    '["T1"]',
                )
                self.assertEqual(
                    conn.execute(
                        "SELECT COUNT(*) FROM declaration_rejections"
                    ).fetchone()[0],
                    4,
                )
                cycle = conn.execute(
                    "SELECT txns_json, resources_json, detected_at_ms "
                    "FROM deadlock_cycles WHERE run_id='HO-REV-01'"
                ).fetchone()
                self.assertEqual(json.loads(cycle[0]), ["T1", "T2"])
                self.assertEqual(
                    set(json.loads(cycle[1])),
                    {"container:CT-B2002", "barcode:BC-A1001"},
                )
                self.assertEqual(cycle[2], 20)
            finally:
                conn.close()

    def test_save_run_is_idempotent_per_manifest(self) -> None:
        from handover_sim.planner import run_manifest
        from handover_sim.model import load_json

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "runs.db"
            conn = open_db(db_path)
            manifest = load_json(GOLDEN)
            report = run_manifest(manifest, CONFIG, source=str(GOLDEN))
            save_run(conn, report, source=str(GOLDEN))
            save_run(conn, report, source=str(GOLDEN))  # 重复写入不翻倍
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM wait_edges").fetchone()[0], 2
            )
            conn.close()


class CliEndToEndTests(unittest.TestCase):
    def test_cli_check_matches_reference(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-m", "handover_sim.cli", "check",
             str(GOLDEN), "--config", str(ROOT / "samples" / "isolation_config.json")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=120,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        self.assertIn("[MATCH]", proc.stdout)
        self.assertIn("逐项一致", proc.stdout)

    def test_cli_simulate_writes_json_and_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "report.json"
            db_path = Path(tmp) / "cli.db"
            exit_code = cli_main([
                "simulate", str(GOLDEN),
                "--config", str(ROOT / "samples" / "isolation_config.json"),
                "--output", str(output),
                "--db", str(db_path),
                "--check-independent",
            ])
            self.assertEqual(exit_code, 0)
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(payload["manifest_id"], "HO-REV-01")
            self.assertTrue(payload["deadlock"]["detected"])
            conn = sqlite3.connect(str(db_path))
            try:
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 1
                )
            finally:
                conn.close()


if __name__ == "__main__":
    unittest.main()
