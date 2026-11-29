from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ticket_proxy_sim.aggregate import aggregate_from_details
from ticket_proxy_sim.engine import SimulationEngine
from ticket_proxy_sim.generator import generate_project
from ticket_proxy_sim.loader import load_project
from ticket_proxy_sim.model import ConfigTimeline, seconds_to_ticks
from ticket_proxy_sim.report import build_valid_report


ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINT = ROOT / "ticket_proxy.py"


def make_project(
    *,
    requests: list[dict],
    instances: list[dict] | None = None,
    outages: list[dict] | None = None,
    policy: dict | None = None,
) -> dict:
    instance_rows = instances or [
        {"id": "verify-a", "name": "A", "weight": 1, "healthy": True},
    ]
    return {
        "schema_version": 1,
        "name": "unit-test",
        "seed": 7,
        "request_type_priorities": {"scan": 3, "reentry": 2, "refund": 1},
        "entrances": [
            {"id": "entrance-a", "name": "A", "gate_ids": ["gate-a"]},
        ],
        "gates": [
            {
                "id": "gate-a",
                "entrance_id": "entrance-a",
                "instance_id": instance_rows[0]["id"],
            }
        ],
        "instances": instance_rows,
        "reuse_policy": policy
        or {
            "max_idle_connections": 1,
            "max_concurrent_per_connection": 1,
            "idle_timeout_seconds": 10.0,
            "verify_deadline_seconds": 10.0,
            "reroute_penalty_seconds": 0.75,
        },
        "requests": requests,
        "outage_events": outages or [],
    }


def request_row(
    request_id: str,
    *,
    arrival: float,
    order: int,
    request_type: str = "scan",
    samples: dict[str, float] | None = None,
) -> dict:
    return {
        "id": request_id,
        "arrival_time": arrival,
        "arrival_order": order,
        "entrance_id": "entrance-a",
        "gate_id": "gate-a",
        "type": request_type,
        "instance_delay_samples": samples or {"verify-a": 1.0},
    }


def run_data(data: dict) -> dict:
    loaded = load_project(data)
    if not loaded.valid:
        raise AssertionError(loaded.errors)
    engine = SimulationEngine(loaded.project, ConfigTimeline(loaded.project.policy))
    return engine.run()


class GeneratorTests(unittest.TestCase):
    def test_same_seed_and_parameters_are_identical(self) -> None:
        first = generate_project(1234)
        second = generate_project(1234)
        self.assertEqual(first, second)
        self.assertEqual(
            json.dumps(first, sort_keys=True, ensure_ascii=False),
            json.dumps(second, sort_keys=True, ensure_ascii=False),
        )

    def test_different_seed_changes_event_combination(self) -> None:
        first = generate_project(1234)
        second = generate_project(5678)
        self.assertNotEqual(first["requests"], second["requests"])
        self.assertNotEqual(first["outage_events"], second["outage_events"])

    def test_cli_output_is_byte_deterministic(self) -> None:
        command = [sys.executable, str(ENTRYPOINT), "--seed", "99", "--compact"]
        first = subprocess.run(
            command,
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        second = subprocess.run(
            command,
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(first.stdout, second.stdout)
        report = json.loads(first.stdout)
        self.assertTrue(report["comparison"]["consistent"])


class LoaderTests(unittest.TestCase):
    def test_validation_reports_entry_and_field_path(self) -> None:
        data = make_project(
            requests=[request_row("req-1", arrival=0.0, order=0)],
            instances=[
                {"id": "verify-a", "name": "A", "healthy": True},
            ],
            policy={
                "max_idle_connections": 0,
                "max_concurrent_per_connection": 1,
                "idle_timeout_seconds": 1.0,
                "verify_deadline_seconds": 5.0,
                "reroute_penalty_seconds": 0.5,
            },
        )
        data["gates"][0]["instance_id"] = "missing-instance"
        data["entrances"][0]["gate_ids"] = ["missing-gate"]
        loaded = load_project(data)
        self.assertFalse(loaded.valid)
        self.assertGreaterEqual(len(loaded.errors), 4)
        for error in loaded.errors:
            self.assertIn("entry_id", error)
            self.assertIn("field_path", error)
            self.assertTrue(error["entry_id"])
            self.assertTrue(error["field_path"])
        paths = {error["field_path"] for error in loaded.errors}
        self.assertIn("gates[0].instance_id", paths)
        self.assertIn("instances[0].weight", paths)
        self.assertIn("reuse_policy.max_idle_connections", paths)
        self.assertTrue(
            any(path.startswith("entrances[0].gate_ids") for path in paths)
        )

    def test_invalid_project_accounts_for_every_request(self) -> None:
        data = make_project(
            requests=[
                request_row("req-1", arrival=0.0, order=0),
                request_row("req-2", arrival=0.0, order=1),
            ]
        )
        data["reuse_policy"]["max_idle_connections"] = 0
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bad.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            completed = subprocess.run(
                [sys.executable, str(ENTRYPOINT), "--project", str(path), "--compact"],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 2)
        report = json.loads(completed.stdout)
        self.assertFalse(report["load_validation"]["valid"])
        self.assertEqual(report["load_validation"]["requests_accounted_for"], 2)
        self.assertEqual(len(report["baseline"]["per_request"]), 2)
        self.assertTrue(
            all(
                row["status"] == "rejected"
                for row in report["baseline"]["per_request"]
            )
        )


class EngineTests(unittest.TestCase):
    def test_same_time_priority_and_two_wait_components(self) -> None:
        samples = {"verify-a": 1.0}
        data = make_project(
            requests=[
                request_row(
                    "refund-1", arrival=0.0, order=0, request_type="refund", samples=samples
                ),
                request_row(
                    "scan-1", arrival=0.0, order=1, request_type="scan", samples=samples
                ),
                request_row(
                    "reentry-1", arrival=0.0, order=2, request_type="reentry", samples=samples
                ),
            ]
        )
        result = run_data(data)
        by_id = {row["request_id"]: row for row in result["per_request"]}
        self.assertEqual(by_id["scan-1"]["arrival_batch_rank"], 1)
        self.assertEqual(by_id["reentry-1"]["arrival_batch_rank"], 2)
        self.assertEqual(by_id["refund-1"]["arrival_batch_rank"], 3)
        self.assertGreater(by_id["reentry-1"]["pool_wait_seconds"], 0)
        self.assertGreater(by_id["refund-1"]["pool_wait_seconds"], 0)
        self.assertGreater(by_id["refund-1"]["connection_wait_seconds"], 0)
        self.assertAlmostEqual(
            by_id["refund-1"]["total_wait_seconds"],
            by_id["refund-1"]["pool_wait_seconds"]
            + by_id["refund-1"]["connection_wait_seconds"],
            places=6,
        )

    def test_connection_reuse_count_and_prior_state_only(self) -> None:
        data = make_project(
            requests=[
                request_row(f"req-{index}", arrival=index * 0.1, order=index)
                for index in range(4)
            ],
            policy={
                "max_idle_connections": 1,
                "max_concurrent_per_connection": 2,
                "idle_timeout_seconds": 10.0,
                "verify_deadline_seconds": 10.0,
                "reroute_penalty_seconds": 0.5,
            },
        )
        for row in data["requests"]:
            row["instance_delay_samples"] = {"verify-a": 0.05}
        result = run_data(data)
        rows = result["per_request"]
        self.assertTrue(all(row["status"] == "completed" for row in rows))
        self.assertTrue(all(row["connection_id"] == "conn-0001" for row in rows))
        self.assertEqual(
            [row["connection_reuse_count"] for row in rows],
            [0, 1, 2, 3],
        )
        self.assertTrue(all(row["active_requests_on_connection"] <= 2 for row in rows))

    def test_idle_connection_expires_before_new_arrival_reuse(self) -> None:
        data = make_project(
            requests=[
                request_row("req-1", arrival=0.0, order=0),
                request_row("req-2", arrival=1.0, order=1),
            ],
            policy={
                "max_idle_connections": 1,
                "max_concurrent_per_connection": 1,
                "idle_timeout_seconds": 0.5,
                "verify_deadline_seconds": 10.0,
                "reroute_penalty_seconds": 0.5,
            },
        )
        for row in data["requests"]:
            row["instance_delay_samples"] = {"verify-a": 0.1}
        result = run_data(data)
        first, second = result["per_request"]
        self.assertNotEqual(first["connection_id"], second["connection_id"])
        self.assertTrue(second["new_connection"])
        self.assertEqual(second["connection_reuse_count"], 0)

    def test_outage_reroutes_waiting_request(self) -> None:
        instances = [
            {"id": "verify-a", "name": "A", "weight": 1, "healthy": True},
            {"id": "verify-b", "name": "B", "weight": 1000, "healthy": True},
        ]
        data = make_project(
            requests=[
                request_row(
                    "req-1",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 2.0, "verify-b": 2.0},
                ),
                request_row(
                    "req-2",
                    arrival=0.0,
                    order=1,
                    samples={"verify-a": 2.0, "verify-b": 2.0},
                ),
            ],
            instances=instances,
            outages=[
                {
                    "id": "b-down-at-start",
                    "instance_id": "verify-b",
                    "start_time": 0.0,
                    "end_time": 0.8,
                },
                {
                    "id": "a-transient",
                    "instance_id": "verify-a",
                    "start_time": 1.0,
                    "end_time": 2.5,
                },
            ],
        )
        result = run_data(data)
        waiting = next(row for row in result["per_request"] if row["request_id"] == "req-2")
        self.assertEqual(waiting["initial_instance_id"], "verify-a")
        self.assertEqual(waiting["instance_id"], "verify-b")
        self.assertEqual(waiting["reroute_count"], 1)
        self.assertEqual(waiting["reroutes"][0]["abandoned_instance_id"], "verify-a")
        self.assertEqual(waiting["reroutes"][0]["target_instance_id"], "verify-b")
        self.assertEqual(waiting["reroutes"][0]["reason"], "transient_outage")
        self.assertAlmostEqual(waiting["reroute_delay_seconds"], 0.75)
        self.assertGreater(waiting["pool_wait_seconds"], 0)

    def test_all_instances_down_marks_request_unreachable(self) -> None:
        instances = [
            {"id": "verify-a", "name": "A", "weight": 1, "healthy": True},
            {"id": "verify-b", "name": "B", "weight": 1, "healthy": True},
        ]
        data = make_project(
            requests=[
                request_row(
                    "req-1",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 2.0, "verify-b": 2.0},
                ),
                request_row(
                    "req-2",
                    arrival=0.0,
                    order=1,
                    samples={"verify-a": 2.0, "verify-b": 2.0},
                ),
            ],
            instances=instances,
            outages=[
                {
                    "id": "a-down",
                    "instance_id": "verify-a",
                    "start_time": 1.0,
                    "end_time": 5.0,
                },
                {
                    "id": "b-down",
                    "instance_id": "verify-b",
                    "start_time": 1.0,
                    "end_time": 5.0,
                },
            ],
        )
        result = run_data(data)
        unreachable = [
            row for row in result["per_request"] if row["status"] == "unreachable"
        ]
        self.assertEqual(len(unreachable), 1)
        row = unreachable[0]
        self.assertTrue(row["timed_out"])
        self.assertEqual(row["timeout_attribution"], "instance_unreachable")
        self.assertFalse(row["deadline_met"])
        self.assertEqual(result["totals"]["completed_count"], 1)

    def test_unreachable_breakdown_excludes_unrealized_reroute_delay(self) -> None:
        data = make_project(
            requests=[
                request_row(
                    "holder",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 1.0, "verify-b": 1.0, "verify-c": 1.0},
                ),
                request_row(
                    "rerouted-then-down",
                    arrival=0.0,
                    order=1,
                    samples={"verify-a": 1.0, "verify-b": 1.0, "verify-c": 1.0},
                ),
            ],
            instances=[
                {"id": "verify-a", "name": "A", "weight": 1, "healthy": True},
                {"id": "verify-b", "name": "B", "weight": 1, "healthy": True},
                {"id": "verify-c", "name": "C", "weight": 1, "healthy": True},
            ],
            outages=[
                {
                    "id": "b-briefly-down-at-arrival",
                    "instance_id": "verify-b",
                    "start_time": 0.0,
                    "end_time": 0.01,
                },
                {
                    "id": "c-down-at-arrival",
                    "instance_id": "verify-c",
                    "start_time": 0.0,
                    "end_time": 1.0,
                },
                {
                    "id": "a-down",
                    "instance_id": "verify-a",
                    "start_time": 0.05,
                    "end_time": 2.0,
                },
                {
                    "id": "b-down",
                    "instance_id": "verify-b",
                    "start_time": 0.1,
                    "end_time": 2.0,
                },
            ],
            policy={
                "max_idle_connections": 1,
                "max_concurrent_per_connection": 1,
                "idle_timeout_seconds": 10.0,
                "verify_deadline_seconds": 5.0,
                "reroute_penalty_seconds": 0.75,
            },
        )
        rows = {
            row["request_id"]: row
            for row in run_data(data)["per_request"]
        }
        row = rows["rerouted-then-down"]
        self.assertEqual(row["status"], "unreachable")
        self.assertEqual(len(row["reroutes"]), 2)
        self.assertEqual(row["reroutes"][0]["target_instance_id"], "verify-b")
        self.assertIsNone(row["reroutes"][1]["target_instance_id"])
        self.assertAlmostEqual(
            sum(row["delay_breakdown_seconds"].values()),
            row["total_latency_seconds"],
            places=6,
        )
        self.assertEqual(row["reroute_delay_seconds"], 0.0)

    def test_timeout_attribution_is_unique_dominant_component(self) -> None:
        data = make_project(
            requests=[
                request_row(
                    "req-slow",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 4.0},
                )
            ],
            policy={
                "max_idle_connections": 1,
                "max_concurrent_per_connection": 1,
                "idle_timeout_seconds": 5.0,
                "verify_deadline_seconds": 2.0,
                "reroute_penalty_seconds": 0.5,
            },
        )
        result = run_data(data)
        row = result["per_request"][0]
        self.assertTrue(row["timed_out"])
        self.assertEqual(row["timeout_attribution"], "instance_processing")
        self.assertEqual(
            max(row["delay_breakdown_seconds"].values()),
            row["delay_breakdown_seconds"]["instance_processing"],
        )

    def test_pool_and_connection_wait_can_each_dominate_timeout(self) -> None:
        pool_data = make_project(
            requests=[
                request_row(
                    "scan-first",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 0.3},
                ),
                request_row(
                    "scan-pool-waiter",
                    arrival=0.0,
                    order=1,
                    samples={"verify-a": 0.01},
                ),
            ],
            policy={
                "max_idle_connections": 1,
                "max_concurrent_per_connection": 1,
                "idle_timeout_seconds": 10.0,
                "verify_deadline_seconds": 0.1,
                "reroute_penalty_seconds": 0.0,
            },
        )
        pool_rows = {
            row["request_id"]: row
            for row in run_data(pool_data)["per_request"]
        }
        self.assertEqual(
            pool_rows["scan-pool-waiter"]["timeout_attribution"],
            "connection_pool_full",
        )

        connection_data = make_project(
            requests=[
                request_row(
                    "scan-0",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 0.01},
                ),
                request_row(
                    "scan-1",
                    arrival=0.0,
                    order=1,
                    samples={"verify-a": 0.3},
                ),
                request_row(
                    "scan-2",
                    arrival=0.0,
                    order=2,
                    samples={"verify-a": 0.01},
                ),
            ],
            policy={
                "max_idle_connections": 1,
                "max_concurrent_per_connection": 1,
                "idle_timeout_seconds": 10.0,
                "verify_deadline_seconds": 0.02,
                "reroute_penalty_seconds": 0.0,
            },
        )
        connection_rows = {
            row["request_id"]: row
            for row in run_data(connection_data)["per_request"]
        }
        self.assertEqual(
            connection_rows["scan-2"]["timeout_attribution"],
            "connection_concurrency",
        )

    def test_reroute_penalty_can_dominate_timeout(self) -> None:
        data = make_project(
            requests=[
                request_row(
                    "scan-0",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 0.1, "verify-b": 0.1},
                ),
                request_row(
                    "scan-rerouted",
                    arrival=0.0,
                    order=1,
                    samples={"verify-a": 0.1, "verify-b": 0.1},
                ),
            ],
            instances=[
                {"id": "verify-a", "name": "A", "weight": 1, "healthy": True},
                {"id": "verify-b", "name": "B", "weight": 1000, "healthy": True},
            ],
            outages=[
                {
                    "id": "b-down-at-arrival",
                    "instance_id": "verify-b",
                    "start_time": 0.0,
                    "end_time": 0.03,
                },
                {
                    "id": "a-down-while-waiting",
                    "instance_id": "verify-a",
                    "start_time": 0.05,
                    "end_time": 1.0,
                },
            ],
            policy={
                "max_idle_connections": 1,
                "max_concurrent_per_connection": 1,
                "idle_timeout_seconds": 10.0,
                "verify_deadline_seconds": 0.5,
                "reroute_penalty_seconds": 0.75,
            },
        )
        rows = {
            row["request_id"]: row
            for row in run_data(data)["per_request"]
        }
        rerouted = rows["scan-rerouted"]
        self.assertEqual(rerouted["reroute_count"], 1)
        self.assertEqual(rerouted["timeout_attribution"], "outage_reroute")


class AccountingAndIncrementalTests(unittest.TestCase):
    def test_accounting_can_be_recomputed_from_details(self) -> None:
        report = subprocess.run(
            [sys.executable, str(ENTRYPOINT), "--seed", "31", "--compact"],
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
        payload = json.loads(report.stdout)["baseline"]
        recomputed = aggregate_from_details(payload["per_request"])
        self.assertEqual(recomputed, payload["accounting"])
        row = payload["accounting"][0]
        group = [
            item
            for item in payload["per_request"]
            if item["entrance_id"] == row["entrance_id"]
            and item["request_type"] == row["request_type"]
        ]
        completed = [item for item in group if item["status"] == "completed"]
        self.assertEqual(row["request_count"], len(group))
        self.assertAlmostEqual(
            row["average_wait_seconds"],
            sum(item["total_wait_seconds"] for item in group) / len(group),
            places=6,
        )
        self.assertAlmostEqual(
            row["average_processing_seconds"],
            sum(item["processing_delay_seconds"] for item in completed)
            / len(completed),
            places=6,
        )
        self.assertAlmostEqual(
            row["reuse_hit_rate"],
            sum(1 for item in group if item["connection_reused"]) / len(group),
            places=6,
        )
        self.assertEqual(
            sum(row["request_count"] for row in recomputed),
            payload["totals"]["request_count"],
        )
        self.assertEqual(
            sum(row["new_connections"] for row in recomputed),
            sum(
                1
                for row in payload["per_request"]
                if row["new_connection"] is True
            ),
        )

    def test_incremental_and_full_match_every_request(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                str(ENTRYPOINT),
                "--seed",
                "20261130",
                "--change-at",
                "2.0",
                "--change-idle-timeout",
                "0.25",
                "--compact",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        comparison = report["comparison"]
        self.assertTrue(comparison["consistent"])
        self.assertEqual(comparison["mismatch_count"], 0)
        self.assertEqual(
            comparison["checked_request_count"],
            len(report["baseline"]["per_request"]),
        )
        self.assertEqual(
            len(comparison["per_request"]),
            len(report["baseline"]["per_request"]),
        )
        self.assertTrue(
            all(row["consistent"] for row in comparison["per_request"])
        )
        self.assertGreater(report["incremental"]["preserved_count"], 0)
        self.assertGreater(report["incremental"]["recomputed_count"], 0)
        self.assertEqual(
            report["incremental"]["preserved_count"]
            + report["incremental"]["recomputed_count"],
            len(report["baseline"]["per_request"]),
        )

    def test_incremental_health_change_matches_full_replay(self) -> None:
        completed = subprocess.run(
            [
                sys.executable,
                str(ENTRYPOINT),
                "--seed",
                "7",
                "--change-at",
                "1.0",
                "--change-instance-health",
                "verify-01=down",
                "--compact",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        report = json.loads(completed.stdout)
        self.assertEqual(
            report["config"]["health_overrides"],
            {"verify-01": "down"},
        )
        self.assertTrue(report["comparison"]["consistent"])
        self.assertTrue(
            all(row["consistent"] for row in report["comparison"]["per_request"])
        )

    def test_health_up_restores_initially_unhealthy_instance(self) -> None:
        data = make_project(
            requests=[
                request_row(
                    "req-1",
                    arrival=0.0,
                    order=0,
                    samples={"verify-a": 0.1, "verify-b": 0.1},
                ),
                request_row(
                    "req-2",
                    arrival=2.0,
                    order=1,
                    samples={"verify-a": 0.1, "verify-b": 0.1},
                ),
            ],
            instances=[
                {
                    "id": "verify-a",
                    "name": "A",
                    "weight": 1000,
                    "healthy": False,
                },
                {"id": "verify-b", "name": "B", "weight": 1, "healthy": True},
            ],
        )
        loaded = load_project(data)
        self.assertTrue(loaded.valid, loaded.errors)
        project = loaded.project
        report = build_valid_report(
            project=project,
            project_data=data,
            baseline_config=project.policy,
            changed_config=project.policy,
            change_tick=seconds_to_ticks(1.0),
            health_overrides={"verify-a": "up"},
            change_description={},
        )
        self.assertTrue(report["comparison"]["consistent"])
        rows = {
            item["request_id"]: item
            for item in report["full_recompute"]["per_request"]
        }
        self.assertEqual(rows["req-1"]["initial_instance_id"], "verify-b")
        self.assertEqual(rows["req-2"]["initial_instance_id"], "verify-a")


if __name__ == "__main__":
    unittest.main()

