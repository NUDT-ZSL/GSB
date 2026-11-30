from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=120,
    )
    if check and result.returncode != 0:
        raise AssertionError(
            f"命令失败: {' '.join(args)}\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    return result


@unittest.skipUnless(
    os.environ.get("RUN_RAILWAY_E2E") == "1",
    "设置 RUN_RAILWAY_E2E=1 后运行会重置本地数据库的端到端验收",
)
class FullAcceptanceTest(unittest.TestCase):
    def test_clean_fault_recovery_and_zero_pollution(self) -> None:
        run("scripts/start_services.py", "stop")
        try:
            run("scripts/init_environment.py", "--reset")
            run("scripts/start_services.py", "start")

            clean = run(
                "scripts/run_batch.py",
                "--batch-id",
                "E2E-CLEAN",
                "--count",
                "24",
            )
            clean_output = json.loads(clean.stdout)
            final = clean_output["final"]
            self.assertTrue(final["production_clean"])
            self.assertEqual(final["production_suspected_count"], 0)
            self.assertGreater(final["stress_metrics"]["request_count"], 0)
            self.assertGreater(
                final["excluded"]["reason_distribution"].get("production_traffic", 0), 0
            )
            self.assertEqual(final["dye_chain_complete_ratio"], 1.0)

            connection = sqlite3.connect(ROOT / "data" / "production.sqlite3")
            try:
                for table in ("timetable_entries", "maintenance_plans", "dispatch_records"):
                    count = connection.execute(
                        f'SELECT COUNT(*) FROM "{table}" '
                        "WHERE stress_id IS NOT NULL OR stress_batch IS NOT NULL OR is_stress = 1"
                    ).fetchone()[0]
                    self.assertEqual(count, 0, table)
            finally:
                connection.close()

            shadow = sqlite3.connect(ROOT / "data" / "shadow.sqlite3")
            try:
                for table in ("timetable_entries", "maintenance_plans", "dispatch_records"):
                    count = shadow.execute(
                        f'SELECT COUNT(*) FROM "{table}" WHERE stress_id IS NOT NULL'
                    ).fetchone()[0]
                    self.assertGreater(count, 0, table)
            finally:
                shadow.close()

            partial = run(
                "scripts/run_batch.py",
                "--batch-id",
                "E2E-RECOVERY",
                "--count",
                "30",
                "--concurrency",
                "3",
                "--stop-after",
                "5",
                check=False,
            )
            self.assertEqual(partial.returncode, 130)
            paused = json.loads(partial.stdout)
            self.assertTrue(paused["paused"])

            pidfile = json.loads((ROOT / "data" / "services.json").read_text(encoding="utf-8"))
            for pid in pidfile["processes"].values():
                os.kill(int(pid), signal.SIGKILL)
            for _ in range(50):
                if not any(
                    Path(f"/proc/{pid}").exists()
                    for pid in pidfile["processes"].values()
                ):
                    break
                __import__("time").sleep(0.05)
            run("scripts/start_services.py", "start")
            status = json.loads(run("scripts/start_services.py", "status").stdout)
            for service in status["services"].values():
                restored = service["health"]["restored_states"]["E2E-RECOVERY"]
                self.assertGreater(restored["stress_counter"], 0)
                self.assertGreater(restored["processed_request_count"], 0)
                self.assertTrue(restored["shadow_write_offsets"])

            resumed = run(
                "scripts/run_batch.py",
                "--batch-id",
                "E2E-RECOVERY",
                "--count",
                "30",
                "--concurrency",
                "3",
                "--resume",
            )
            resumed_output = json.loads(resumed.stdout)
            self.assertTrue(resumed_output["ok"])
            self.assertGreater(resumed_output["previously_completed"], 0)
            self.assertTrue(resumed_output["final"]["production_clean"])
            self.assertEqual(resumed_output["final"]["dye_chain_complete_ratio"], 1.0)

            faulty = run(
                "scripts/run_batch.py",
                "--batch-id",
                "E2E-FAULT",
                "--count",
                "12",
                "--inject-fault",
            )
            faulty_output = json.loads(faulty.stdout)
            faulty_final = faulty_output["final"]
            self.assertGreater(faulty_final["alert_count"], 0)
            self.assertEqual(
                faulty_final["excluded"]["reason_distribution"].get("missing_stress_id"),
                1,
            )
            self.assertFalse(faulty_final["production_clean"])
            audit = json.loads(
                (ROOT / "reports" / "audit_E2E-FAULT.json").read_text(encoding="utf-8")
            )
            writers = {item["writer_service"] for item in audit["suspected_records"]}
            self.assertIn("dispatch_writer", writers)
            metrics = json.loads(
                (ROOT / "reports" / "metrics_E2E-FAULT.json").read_text(encoding="utf-8")
            )
            broken = [item for item in metrics["dye_chain"] if not item["complete"]]
            self.assertTrue(broken)
            self.assertEqual(broken[0]["break_origin"], "maintenance")
            alerts = metrics["alerts"]
            self.assertTrue(
                any(
                    alert["service"] == "dispatch_writer"
                    and alert["upstream_service"] == "maintenance"
                    and "X-Stress-Id" in alert["missing_fields"]
                    for alert in alerts
                )
            )

            malformed = run(
                "scripts/run_batch.py",
                "--batch-id",
                "E2E-MALFORMED",
                "--count",
                "12",
                "--inject-malformed",
            )
            malformed_output = json.loads(malformed.stdout)
            self.assertTrue(malformed_output["ok"])
            malformed_metrics = json.loads(
                (ROOT / "reports" / "metrics_E2E-MALFORMED.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertGreater(malformed_metrics["pending_review_count"], 0)
            self.assertGreaterEqual(
                malformed_metrics["excluded"]["reason_distribution"].get(
                    "invalid_stress_id", 0
                ),
                1,
            )
            self.assertGreater(malformed_metrics["alert_count"], 0)
        finally:
            run("scripts/start_services.py", "stop", check=False)


if __name__ == "__main__":
    unittest.main()
