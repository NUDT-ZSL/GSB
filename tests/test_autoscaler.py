from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional

from hotel_autoscaler import (
    Engine,
    apply_event_update,
    build_incremental_consistency,
    generate_project,
)
from hotel_autoscaler.report import render_json


def make_project(
    requests: List[Dict[str, Any]],
    replicas: Optional[List[Dict[str, Any]]] = None,
    *,
    window_seconds: int = 10,
    horizon_seconds: int = 20,
    warmup_seconds: int = 0,
    cooldown_seconds: int = 0,
    protection_seconds: int = 0,
    target_utilization: float = 0.5,
    min_replicas: int = 1,
    max_replicas: int = 2,
    concurrency_limit: int = 2,
    recent_completion_ms: int = 1000,
    anomalies: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    if replicas is None:
        replicas = [
            {
                "replica_id": "forecast-r001",
                "service_id": "forecast",
                "spec": "cpu.small",
                "status": "ready",
                "created_at_ms": 0,
                "ready_at_ms": 0,
                "recent_completion_ms": recent_completion_ms,
            }
        ]
    return {
        "schema_version": 1,
        "config": {
            "seed": 7,
            "window_seconds": window_seconds,
            "horizon_seconds": horizon_seconds,
            "warmup_seconds": warmup_seconds,
            "scale_out_cooldown_seconds": cooldown_seconds,
            "scale_in_protection_seconds": protection_seconds,
            "target_utilization": target_utilization,
            "min_replicas": min_replicas,
            "max_replicas": max_replicas,
            "lookahead_windows": 1,
        },
        "stores": [{"store_id": "hotel-a", "name": "A"}],
        "services": [
            {
                "service_id": "forecast",
                "name": "Forecast",
                "spec": "cpu.small",
                "concurrency_limit": concurrency_limit,
                "recent_completion_ms": recent_completion_ms,
                "min_replicas": min_replicas,
                "max_replicas": max_replicas,
            }
        ],
        "replicas": replicas,
        "requests": requests,
        "promotions": [],
        "anomalies": anomalies or {},
    }


def request(
    request_id: str,
    arrival_ms: int,
    *,
    deadline_ms: int = 5000,
    samples: int = 1,
    service_id: str = "forecast",
) -> Dict[str, Any]:
    return {
        "request_id": request_id,
        "store_id": "hotel-a",
        "service_id": service_id,
        "arrival_ms": arrival_ms,
        "sample_count": samples,
        "deadline_latency_ms": deadline_ms,
    }


class AnalyticQueueTests(unittest.TestCase):
    def test_window_utilization_queue_and_timeout_are_exact(self) -> None:
        project = make_project(
            [
                request("req-1", 1000, deadline_ms=3000, samples=2),
                request("req-2", 9500, deadline_ms=500, samples=3),
            ],
            max_replicas=1,
        )
        report = Engine(project).run()
        window = report["utilization_curve"][0]

        self.assertEqual(window["arrival_count"], 2)
        self.assertEqual(window["sample_count"], 5)
        self.assertEqual(window["tightest_deadline_ms"], 500)
        self.assertEqual(window["busy_ms"], 1500)
        self.assertEqual(window["capacity_ms"], 20000)
        self.assertEqual(window["utilization"], 0.075)
        self.assertEqual(window["queue_length"], 1)
        self.assertEqual(window["in_flight_at_end"], 1)
        self.assertEqual(window["replicas"][0]["utilization"], 0.075)

        self.assertEqual(len(report["timeout_risks"]), 1)
        risk = report["timeout_risks"][0]
        self.assertEqual(risk["request_id"], "req-2")
        self.assertEqual(risk["replica_id"], "forecast-r001")
        self.assertEqual(risk["queue_position"], 1)
        self.assertEqual(risk["expected_wait_ms"], 0)
        self.assertEqual(risk["expected_finish_ms"], 10500)
        self.assertEqual(risk["overdue_ms"], 500)

    def test_cancellation_before_dispatch_is_removed_from_load(self) -> None:
        project = make_project(
            [request("req-1", 1000), request("req-2", 2000)],
            anomalies={
                "cancelled_requests": [
                    {"request_id": "req-1", "cancel_at_ms": 500, "reason": "test"}
                ]
            },
        )
        report = Engine(project).run()
        self.assertEqual(report["utilization_curve"][0]["arrival_count"], 1)
        self.assertEqual(report["conservation_audit"]["cancelled_before_dispatch"], 1)
        self.assertTrue(report["conservation_audit"]["conservation_ok"])


class ScalingWindowTests(unittest.TestCase):
    def _window_requests(self, start: int, count: int) -> List[Dict[str, Any]]:
        return [
            request(f"req-{start}-{index}", start, deadline_ms=10000)
            for index in range(count)
        ]

    def test_scale_out_cooldown_blocks_second_expansion(self) -> None:
        project = make_project(
            self._window_requests(0, 20) + self._window_requests(10000, 30),
            warmup_seconds=10,
            cooldown_seconds=20,
            protection_seconds=100,
            target_utilization=0.5,
            max_replicas=3,
        )
        report = Engine(project).run()
        decisions = report["scaling_decisions"]
        self.assertEqual(decisions[0]["action"], "scale_out")
        self.assertEqual(decisions[0]["delta"], 1)
        self.assertEqual(decisions[0]["effective_at_ms"], 10000)
        self.assertEqual(decisions[1]["decision_at_ms"], 10000)
        self.assertEqual(decisions[1]["action"], "blocked_scale_out")
        self.assertEqual(decisions[1]["basis"]["cooldown_remaining_ms"], 10000)
        self.assertEqual(report["blocked_decisions"][0]["blocked_by"], "scale_out_cooldown")

    def test_scale_in_protection_blocks_downscale(self) -> None:
        project = make_project(
            self._window_requests(0, 20),
            warmup_seconds=10,
            cooldown_seconds=0,
            protection_seconds=100,
            target_utilization=0.5,
        )
        report = Engine(project).run()
        self.assertEqual(report["scaling_decisions"][0]["action"], "scale_out")
        self.assertEqual(report["scaling_decisions"][1]["action"], "blocked_scale_in")
        self.assertEqual(
            report["blocked_decisions"][0]["blocked_by"],
            "scale_in_protection",
        )

    def test_warmup_can_take_effect_inside_a_window(self) -> None:
        project = make_project(
            self._window_requests(0, 20) + [request("req-tail", 6000, deadline_ms=10000)],
            warmup_seconds=5,
            cooldown_seconds=0,
            protection_seconds=100,
            target_utilization=0.5,
            max_replicas=2,
        )
        report = Engine(project).run()
        decision = report["scaling_decisions"][0]
        window = report["utilization_curve"][0]
        self.assertEqual(decision["action"], "scale_out")
        self.assertEqual(decision["effective_at_ms"], 5000)
        self.assertEqual(window["replica_count"], 2)
        self.assertEqual(window["replica_ms"], 15000)
        self.assertEqual(window["capacity_ms"], 30000)
        replica = [
            item for item in window["replicas"] if item["replica_id"] == "forecast-r002"
        ][0]
        self.assertEqual(replica["available_ms"], 5000)
        self.assertEqual(replica["capacity_ms"], 10000)

    def test_start_failure_resets_cooldown_basis(self) -> None:
        replicas = [
            {
                "replica_id": "forecast-r001",
                "service_id": "forecast",
                "spec": "cpu.small",
                "status": "ready",
                "created_at_ms": 0,
                "ready_at_ms": 0,
                "recent_completion_ms": 1000,
            },
            {
                "replica_id": "forecast-r002",
                "service_id": "forecast",
                "spec": "cpu.small",
                "status": "starting",
                "created_at_ms": 0,
                "ready_at_ms": 20000,
                "recent_completion_ms": 1000,
            },
        ]
        project = make_project(
            self._window_requests(0, 20) + self._window_requests(10000, 20),
            replicas,
            warmup_seconds=10,
            cooldown_seconds=20,
            target_utilization=0.5,
            max_replicas=2,
            anomalies={
                "replica_start_failures": [
                    {
                        "replica_id": "forecast-r002",
                        "service_id": "forecast",
                        "at_ms": 5000,
                        "reason": "test_start_failure",
                    }
                ]
            },
        )
        report = Engine(project).run()
        self.assertEqual(report["anomaly_log"][0]["status"], "applied")
        blocked = report["blocked_decisions"][0]
        self.assertEqual(blocked["blocked_by"], "scale_out_cooldown")
        self.assertEqual(blocked["remaining_ms"], 15000)


class MigrationTests(unittest.TestCase):
    def _project(self, *, target_full: bool = False, protection: int = 0) -> Dict[str, Any]:
        replicas = [
            {
                "replica_id": "forecast-r001",
                "service_id": "forecast",
                "spec": "cpu.small",
                "status": "ready",
                "created_at_ms": 0,
                "ready_at_ms": 0,
                "recent_completion_ms": 1000,
            },
            {
                "replica_id": "forecast-r002",
                "service_id": "forecast",
                "spec": "cpu.small",
                "status": "ready",
                "created_at_ms": 0,
                "ready_at_ms": 0,
                "recent_completion_ms": 1000,
            },
        ]
        anomalies = {}
        if target_full:
            anomalies["migration_target_full"] = [
                {
                    "service_id": "forecast",
                    "at_ms": 10000,
                    "reason": "test_target_full",
                }
            ]
        return make_project(
            [
                request("req-a", 0, deadline_ms=20000),
                request("req-b", 0, deadline_ms=20000),
                request("req-tail", 9500, deadline_ms=20000),
            ],
            replicas,
            window_seconds=10,
            horizon_seconds=20,
            protection_seconds=protection,
            target_utilization=0.05,
            max_replicas=2,
        ) | {"anomalies": anomalies}

    def test_scale_in_migrates_in_flight_and_conserves_requests(self) -> None:
        report = Engine(self._project()).run()
        decision = report["scaling_decisions"][1]
        self.assertEqual(decision["action"], "scale_in")
        self.assertEqual(decision["delta"], -1)
        self.assertEqual(len(report["migration_records"]), 1)
        record = report["migration_records"][0]
        self.assertEqual(record["request_id"], "req-tail")
        self.assertIn(record["source_replica_id"], {"forecast-r001", "forecast-r002"})
        self.assertNotEqual(record["source_replica_id"], record["target_replica_id"])
        batch = report["conservation_audit"]["migration_batches"][0]
        self.assertTrue(batch["conserved"])
        self.assertEqual(batch["in_flight_before"], 1)
        self.assertEqual(batch["in_flight_after"], 0)
        self.assertEqual(batch["migrated"], 1)

    def test_full_migration_target_keeps_source_running(self) -> None:
        report = Engine(self._project(target_full=True)).run()
        decision = report["scaling_decisions"][1]
        self.assertEqual(decision["action"], "blocked_scale_in")
        self.assertEqual(report["migration_records"], [])
        self.assertEqual(
            report["anomaly_log"][0]["type"],
            "migration_target_full",
        )
        self.assertTrue(report["conservation_audit"]["migration_batches_conserved"])

    def test_protected_replica_is_not_retired(self) -> None:
        report = Engine(self._project(protection=100)).run()
        self.assertEqual(report["scaling_decisions"][1]["action"], "blocked_scale_in")
        self.assertEqual(report["migration_records"], [])
        self.assertEqual(
            report["blocked_decisions"][0]["blocked_by"],
            "replica_protection",
        )


class ReproducibilityAndIncrementalTests(unittest.TestCase):
    def test_generator_and_engine_are_byte_reproducible(self) -> None:
        project_a = generate_project(20261130)
        project_b = generate_project(20261130)
        self.assertEqual(
            render_json(project_a),
            render_json(project_b),
        )
        report_a = Engine(project_a).run()
        report_b = Engine(project_b).run()
        self.assertEqual(render_json(report_a), render_json(report_b))

    def test_incremental_closure_matches_full_recompute(self) -> None:
        project = generate_project(20261130)
        baseline = Engine(project).run()
        modified_project = apply_event_update(project, project["incremental_update"])
        modified = Engine(modified_project).run()
        incremental = build_incremental_consistency(
            project,
            project["incremental_update"],
            baseline,
            modified,
        )
        self.assertTrue(incremental["consistent"])
        self.assertIsNone(incremental["first_divergence"])
        self.assertGreater(incremental["recomputed_decision_count"], 0)
        self.assertLess(
            incremental["recomputed_decision_count"],
            incremental["total_decision_count"],
        )
        self.assertEqual(incremental["affected_services"], ["demand-forecast"])
        self.assertEqual(incremental["changed_events"][0]["operation"], "add")

    def test_sample_covers_migration_anomalies_and_blocks(self) -> None:
        report = Engine(generate_project()).run()
        self.assertTrue(report["migration_records"])
        self.assertTrue(report["blocked_decisions"])
        types = {item["type"] for item in report["anomaly_log"]}
        self.assertIn("replica_start_failure", types)
        self.assertIn("migration_target_full", types)
        self.assertTrue(
            all(
                item["status"] == "applied"
                for item in report["anomaly_log"]
                if item["type"] in {"replica_start_failure", "migration_target_full"}
            )
        )
        self.assertTrue(report["conservation_audit"]["conservation_ok"])
        self.assertTrue(report["conservation_audit"]["migration_batches_conserved"])

    def test_cli_output_is_byte_identical_across_runs(self) -> None:
        root = Path(__file__).resolve().parents[1]
        command = [
            sys.executable,
            str(root / "run.py"),
            "--seed",
            "20261130",
            "--compact",
        ]
        first = subprocess.run(command, cwd=root, capture_output=True, check=True)
        second = subprocess.run(command, cwd=root, capture_output=True, check=True)
        self.assertEqual(first.stdout, second.stdout)
        self.assertEqual(first.stdout, first.stdout.rstrip() + b"\n")
        parsed = json.loads(first.stdout)
        self.assertEqual(
            list(parsed),
            [
                "meta",
                "utilization_curve",
                "timeout_risks",
                "scaling_decisions",
                "migration_records",
                "effect_summary",
                "blocked_decisions",
                "anomaly_log",
                "conservation_audit",
                "incremental_consistency",
            ],
        )

    def test_cli_writes_numbered_report_bundle(self) -> None:
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "bundle"
            subprocess.run(
                [
                    sys.executable,
                    str(root / "run.py"),
                    "--seed",
                    "20261130",
                    "--output",
                    str(output),
                    "--quiet",
                ],
                cwd=root,
                check=True,
            )
            self.assertTrue((output / "report.json").is_file())
            self.assertTrue((output / "01_utilization_curve.json").is_file())
            self.assertTrue((output / "09_incremental_consistency.json").is_file())


if __name__ == "__main__":
    unittest.main()
