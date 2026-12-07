from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from molecular_scheduler.acceptance import compact_acceptance_result, run_acceptance_check
from molecular_scheduler.api import create_server
from molecular_scheduler.capacity import check_window
from molecular_scheduler.engine import SchedulerConfig, run_schedule
from molecular_scheduler.generator import DEFAULT_SEED, generate_dataset
from molecular_scheduler.models import Assignment
from molecular_scheduler.normalize import normalize_dataset
from molecular_scheduler.storage import get_job_account, save_run
from molecular_scheduler.units import parse_cpu_cores, parse_duration_seconds, parse_priority, parse_size_mb


class UnitNormalizationTests(unittest.TestCase):
    def test_units_normalize_to_common_dimensions(self) -> None:
        self.assertAlmostEqual(parse_size_mb("64GB", field_name="memory"), 65536.0)
        self.assertAlmostEqual(parse_size_mb("65536MB", field_name="memory"), 65536.0)
        self.assertAlmostEqual(parse_size_mb("0.5TB", field_name="storage"), 524288.0)
        self.assertAlmostEqual(parse_duration_seconds("90m", field_name="duration"), 5400.0)
        self.assertAlmostEqual(parse_duration_seconds(2, field_name="duration"), 2.0)
        self.assertAlmostEqual(parse_cpu_cores("500m"), 0.5)
        self.assertEqual(parse_cpu_cores("16核"), 16.0)
        self.assertEqual(parse_priority("high"), 80)
        self.assertEqual(parse_priority("P0"), 100)

    def test_invalid_declarations_are_located(self) -> None:
        payload = {
            "batch_id": "B-ERR",
            "jobs": [
                {"job_id": "J-BAD-UNIT", "cpu": 1, "memory": "无法解析", "duration": 10},
                {"job_id": "J-OVER", "priority": 100, "cpu_cores": 999, "memory": "1GB", "duration": 10},
            ],
            "nodes": [{"node_id": "N1", "cpu_cores": 4, "memory": "8GB"}],
        }
        dataset = normalize_dataset(payload)
        codes = {(issue.code, issue.job_id, issue.field_name) for issue in dataset.issues}
        self.assertIn(("SIZE_VALUE_UNPARSEABLE", "J-BAD-UNIT", "memory"), codes)
        self.assertIn(("JOB_CPU_EXCEEDS_NODE_TOTAL", "J-OVER", "cpu_cores"), codes)
        self.assertTrue(any(issue.severity == "error" for issue in dataset.issues))


class EngineBranchTests(unittest.TestCase):
    def test_clean_preemption_branch(self) -> None:
        payload = {
            "batch_id": "B-PREEMPT",
            "jobs": [
                {"job_id": "J-HIGH", "priority": 90, "arrival_time": 0, "cpu_cores": 2, "memory": "4GB", "duration": 100},
                {"job_id": "J-VICTIM", "priority": 20, "arrival_time": 0, "cpu_cores": 2, "memory": "4GB", "duration": 100},
                {"job_id": "J-JUMP", "priority": 10, "arrival_time": 0, "cpu_cores": 2, "memory": "4GB", "duration": 10},
            ],
            "nodes": [
                {"node_id": "N1", "cpu_cores": 2, "memory": "4GB"},
                {"node_id": "N2", "cpu_cores": 2, "memory": "4GB"},
            ],
            "events": [
                {"type": "priority_preempt", "time": 10, "job_id": "J-JUMP", "priority": 100}
            ],
        }
        result = run_schedule(normalize_dataset(payload))
        jump = next(a for a in result["assignments"] if a["job_id"] == "J-JUMP")
        self.assertEqual(jump["node_id"], "N2")
        self.assertEqual(jump["start_time"], 10)
        self.assertEqual(jump["reason_code"], "PREEMPTION_FILLS_FEASIBLE_GAP")
        self.assertEqual(jump["status"], "completed")
        victim_records = [event for event in result["events"] if event["event_type"] == "job_preempted" and event["job_id"] == "J-VICTIM"]
        self.assertEqual(len(victim_records), 1)
        victim_final = next(a for a in result["assignments"] if a["job_id"] == "J-VICTIM")
        self.assertEqual(victim_final["status"], "completed")
        self.assertEqual(result["capacity_violations"], [])

    def test_capacity_guard_rejects_overcommit(self) -> None:
        dataset = normalize_dataset(
            {
                "batch_id": "B-CAP",
                "jobs": [{"job_id": "J1", "cpu_cores": 1, "memory": "1GB", "duration": 10}],
                "nodes": [{"node_id": "N1", "cpu_cores": 2, "memory": "4GB"}],
            }
        )
        node = dataset.nodes[0]
        job = dataset.jobs[0]
        existing = [
            Assignment(
                assignment_id="OLD",
                job_id="OLD-JOB",
                batch_id="B-CAP",
                attempt_no=1,
                node_id="N1",
                start_time=0,
                end_time=100,
                duration_seconds=100,
                priority=1,
                cpu_cores=2,
                memory_mb=4096,
                storage_mb=0,
                gpu_count=0,
                gpu_memory_mb=0,
                status="running",
            )
        ]
        ok, bottleneck, requested, capacity, window = check_window(node, job, existing, 0, 10)
        self.assertFalse(ok)
        self.assertEqual(bottleneck, "cpu_cores")
        self.assertEqual(requested, 3.0)
        self.assertEqual(capacity, 2.0)
        self.assertIsNone(window)

    def test_seed_generator_is_deterministic_and_covers_scenarios(self) -> None:
        first = generate_dataset(DEFAULT_SEED)
        second = generate_dataset(DEFAULT_SEED)
        self.assertEqual(first, second)
        ids = {job["job_id"] for job in first["jobs"]}
        for required in [
            "J-BIGMEM-CANDIDATE-001",
            "J-DENSE-001",
            "J-GPU-RTX-A-FAIL-001",
            "J-CAND-JUMP-001",
            "J-FAIL-EXHAUSTED-001",
            "J-STARVE-BACKFILL-001",
            "J-ERR-OVERSIZE-001",
        ]:
            self.assertIn(required, ids)
        self.assertTrue(any(event["type"] == "node_failure" for event in first["events"]))
        self.assertTrue(any(event["type"] == "priority_preempt" for event in first["events"]))

    def test_invalid_jobs_are_listed_as_initial_unassigned(self) -> None:
        payload = {
            "batch_id": "B-UNASSIGNED",
            "jobs": [
                {"job_id": "J-BAD-UNIT", "cpu": 1, "memory": "无法解析", "duration": 10},
                {"job_id": "J-OVER", "priority": 100, "cpu_cores": 999, "memory": "1GB", "duration": 10},
                {"job_id": "J-OK", "cpu_cores": 1, "memory": "1GB", "duration": 10},
            ],
            "nodes": [{"node_id": "N1", "cpu_cores": 4, "memory": "8GB"}],
        }
        result = run_schedule(normalize_dataset(payload))
        unassigned = {item["job_id"]: item for item in result["initial_plan"]["unassigned"]}
        self.assertIn("J-BAD-UNIT", unassigned)
        self.assertIn("J-OVER", unassigned)
        self.assertEqual(unassigned["J-BAD-UNIT"]["reason_code"], "SIZE_VALUE_UNPARSEABLE")
        self.assertIn("JOB_CPU_EXCEEDS_NODE_TOTAL", unassigned["J-OVER"]["error_codes"])
        assigned_ids = {item["job_id"] for item in result["initial_plan"]["assignments"]}
        self.assertEqual(assigned_ids, {"J-OK"})

    def test_acceptance_golden_checks_pass(self) -> None:
        self.assertEqual(run_acceptance_check(seed=DEFAULT_SEED), 0)


class StorageAndApiTests(unittest.TestCase):
    def test_sqlite_job_account_roundtrip(self) -> None:
        result = run_schedule(
            normalize_dataset(
                {
                    "batch_id": "B-DB",
                    "jobs": [{"job_id": "J1", "priority": "high", "cpu": "2 cores", "memory": "4GB", "duration": 5}],
                    "nodes": [{"node_id": "N1", "cpu_cores": 4, "memory": "8GB"}],
                }
            )
        )
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "ledger.sqlite3"
            save_run(db, result)
            account = get_job_account(db, "B-DB", "J1")
            self.assertIsNotNone(account)
            self.assertEqual(account["final_status"], "completed")
            self.assertEqual(account["assignments"][0]["node_id"], "N1")
            self.assertTrue(account["events"])

    def test_http_schedule_is_idempotent_and_queryable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "api.sqlite3"
            server = create_server("127.0.0.1", 0, input_dir=Path(tmp), db_path=db)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            port = server.server_address[1]
            try:
                health = urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5)
                self.assertEqual(json.loads(health.read())["ok"], True)
                payload = {
                    "batch_id": "B-API",
                    "jobs": [
                        {"job_id": "J-API-1", "priority": 80, "cpu_cores": 1, "memory": "2GB", "duration": 8},
                        {"job_id": "J-API-2", "priority": 20, "cpu": "2核", "memory": "4096MB", "duration": 12},
                    ],
                    "nodes": [
                        {"node_id": "N-API-A", "cpu_cores": 2, "memory": "4GB"},
                        {"node_id": "N-API-B", "cpu_cores": 4, "memory": "8GB"},
                    ],
                }
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/v1/schedule?persist=true",
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                first = json.loads(urllib.request.urlopen(request, timeout=10).read())
                second = json.loads(urllib.request.urlopen(request, timeout=10).read())
                self.assertEqual(first, second)
                self.assertEqual(first["result"]["capacity_violations"], [])
                self.assertEqual(first["result"]["summary"]["job_status_counts"]["completed"], 2)
                account_url = f"http://127.0.0.1:{port}/api/v1/batches/B-API/jobs/J-API-1/account"
                account_response = json.loads(urllib.request.urlopen(account_url, timeout=5).read())
                self.assertEqual(account_response["account"]["job_id"], "J-API-1")
                ledger_url = f"http://127.0.0.1:{port}/api/v1/batches/B-API/nodes/N-API-A/ledger"
                ledger_response = json.loads(urllib.request.urlopen(ledger_url, timeout=5).read())
                self.assertIn("segments", ledger_response["ledger"])

                bad_request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/v1/schedule",
                    data=b"{not-json",
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    urllib.request.urlopen(bad_request, timeout=5)
                    self.fail("非法 JSON 应返回 400")
                except urllib.error.HTTPError as exc:
                    self.assertEqual(exc.code, 400)
                    exc.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
