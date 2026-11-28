from __future__ import annotations

import copy
import unittest

from edge_scheduler.engine import Engine
from edge_scheduler.report import build_report
from edge_scheduler.scenario import generate_scenario
from edge_scheduler.scoring import score_ranking
from edge_scheduler.validation import validate_jobs


def _run_pair(seed: int = 20261129) -> tuple[dict, Engine, Engine]:
    scenario = generate_scenario(seed=seed)
    validation = validate_jobs(scenario["jobs"], scenario["nodes"])
    adaptive = Engine(scenario, "adaptive", validation)
    baseline = Engine(scenario, "round_robin", validation)
    adaptive.run_until(scenario["meta"]["horizon_ticks"])
    baseline.run_until(scenario["meta"]["horizon_ticks"])
    return scenario, adaptive, baseline


def _minimal_scenario(
    *,
    memory_mb: int = 1024,
    cpu_slots: int = 4,
    jobs: list[dict] | None = None,
    events: list[dict] | None = None,
    horizon: int = 12,
) -> dict:
    return {
        "meta": {
            "seed": 7,
            "horizon_ticks": horizon,
            "reference_rows": 10_000,
            "target_rows_per_shard": 12_000,
            "window_ticks": 5,
        },
        "nodes": [
            {
                "id": "node-a",
                "region": "north",
                "memory_mb": memory_mb,
                "cpu_slots": cpu_slots,
                "center_latency_ms": 20.0,
                "joined_at": 0,
                "online_initial": True,
                "sensor_missing": False,
                "load_sequence": [0.20] * (horizon + 2),
                "history": {
                    "route_lookup": {
                        "avg_ticks": 2.0,
                        "p95_ticks": 2.4,
                        "samples": 10,
                    },
                    "tile_scan": {
                        "avg_ticks": 2.0,
                        "p95_ticks": 2.4,
                        "samples": 10,
                    },
                },
            }
        ],
        "jobs": jobs or [],
        "events": events or [],
    }


def _job(
    job_id: str,
    *,
    arrival: int = 0,
    deadline: int = 10,
    rows: int = 10_000,
    memory_mb: float = 80.0,
) -> dict:
    return {
        "id": job_id,
        "kind": "tile_scan",
        "region": "north",
        "arrival": arrival,
        "road_range": [1, 20],
        "tile_range": [1, 1, 3, 3],
        "scan_rows": rows,
        "deadline": deadline,
        "deadline_ticks": deadline - arrival,
        "memory_mb": memory_mb,
        "priority": 2,
    }


class ScenarioValidationTests(unittest.TestCase):
    def test_fixed_seed_is_reproducible(self) -> None:
        self.assertEqual(generate_scenario(123), generate_scenario(123))
        self.assertNotEqual(generate_scenario(123), generate_scenario(124))

    def test_invalid_jobs_have_specific_error_codes(self) -> None:
        scenario = generate_scenario()
        validation = validate_jobs(scenario["jobs"], scenario["nodes"])
        self.assertEqual(validation["valid_job_count"], 39)
        self.assertEqual(validation["invalid_job_count"], 6)
        codes = {
            error["code"]
            for item in validation["unschedulable_jobs"]
            for error in item["errors"]
        }
        self.assertIn("INVALID_ROAD_RANGE", codes)
        self.assertIn("INVALID_TILE_RANGE", codes)
        self.assertIn("INVALID_SCAN_ROWS", codes)
        self.assertIn("INVALID_DEADLINE", codes)
        self.assertIn("NO_AVAILABLE_NODE", codes)


class ScoringTests(unittest.TestCase):
    def test_missing_load_and_zero_history_are_ranked_with_penalties(self) -> None:
        scenario = generate_scenario()
        validation = validate_jobs(scenario["jobs"], scenario["nodes"])
        engine = Engine(scenario, "adaptive", validation)
        engine.run_until(1)

        east_job = next(
            job for job in validation["valid_jobs"] if job["region"] == "east"
        )
        east_ranking = score_ranking(engine.nodes, east_job, engine.time)
        missing = next(
            item for item in east_ranking if item["node_id"] == "edge-east-01"
        )
        self.assertTrue(missing["breakdown"]["load"]["load_missing"])
        self.assertGreater(missing["breakdown"]["penalties"]["missing_load"], 0.0)
        self.assertGreaterEqual(missing["score"], 0.0)

        south_job = next(
            job for job in validation["valid_jobs"] if job["region"] == "south"
        )
        south_ranking = score_ranking(engine.nodes, south_job, engine.time)
        zero_history = next(
            item for item in south_ranking if item["node_id"] == "edge-south-02"
        )
        self.assertTrue(zero_history["breakdown"]["history"]["history_degraded"])
        self.assertGreater(
            zero_history["breakdown"]["penalties"]["missing_or_zero_history"],
            0.0,
        )
        self.assertTrue(all(item["score"] >= 0.0 for item in east_ranking))


class EngineTests(unittest.TestCase):
    def test_initial_plan_is_complete_and_explainable(self) -> None:
        _, adaptive, _ = _run_pair()
        for job_id, job in adaptive.jobs.items():
            plan = job["initial_plan"]
            self.assertIsNotNone(plan, job_id)
            self.assertEqual(
                sum(shard["rows_total"] for shard in plan["shards"]),
                job["spec"]["scan_rows"],
            )
            self.assertEqual(
                len({s["shard_id"] for s in plan["shards"]}), len(plan["shards"])
            )
            for shard in plan["shards"]:
                self.assertGreaterEqual(shard["memory_mb"], 16.0)
                self.assertIn("contributions", shard["score_breakdown"])

    def test_load_spike_triggers_migration_and_preserves_progress(self) -> None:
        _scenario, adaptive, _ = _run_pair()
        job_id = "job-039-load-spike-probe"
        events = [
            event
            for event in adaptive.reschedule_events
            if event["job_id"] == job_id and event["migrations"]
        ]
        self.assertTrue(events)
        event = events[0]
        self.assertEqual(
            event["trigger"]["condition"],
            "projected_finish_exceeds_deadline",
        )
        self.assertGreater(
            event["trigger"]["projected_finish_before"],
            event["trigger"]["deadline"],
        )
        self.assertTrue(event["late_shards"])
        initial = {
            shard["shard_id"]: shard["node_id"]
            for shard in adaptive.jobs[job_id]["initial_plan"]["shards"]
        }
        migrated_ids = {item["shard_id"] for item in event["migrations"]}
        for migration in event["migrations"]:
            self.assertNotEqual(migration["from_node"], migration["to_node"])
            self.assertGreater(migration["rows_done_preserved"], 0.0)
        late = set(event["late_shards"])
        for shard in adaptive.jobs[job_id]["shards"]:
            if shard["id"] in migrated_ids:
                continue
            if shard["id"] not in late:
                self.assertEqual(shard["node_id"], initial[shard["id"]])
        self.assertEqual(
            adaptive.jobs[job_id]["final_finish"],
            max(shard["done_tick"] for shard in adaptive.jobs[job_id]["shards"]),
        )
        self.assertLessEqual(
            adaptive.jobs[job_id]["final_finish"],
            adaptive.jobs[job_id]["spec"]["deadline"],
        )

    def test_round_robin_baseline_is_worse_on_tail_and_deadlines(self) -> None:
        _, adaptive, baseline = _run_pair()
        report = build_report(adaptive, baseline)
        summary = report["comparison"]["summary"]
        self.assertEqual(summary["adaptive_completed_jobs"], 39)
        self.assertEqual(summary["adaptive_deadline_met_jobs"], 39)
        self.assertLess(
            summary["baseline_deadline_met_jobs"],
            summary["adaptive_deadline_met_jobs"],
        )
        self.assertLess(
            summary["adaptive_tail_length_ticks"],
            summary["baseline_tail_length_ticks"],
        )
        self.assertTrue(report["comparison"]["manual_review_jobs"])

    def test_resume_matches_uninterrupted_run(self) -> None:
        scenario, canonical, _ = _run_pair()
        validation = validate_jobs(scenario["jobs"], scenario["nodes"])
        intermittent = Engine(scenario, "adaptive", validation)
        checkpoint_tick = scenario["meta"]["horizon_ticks"] // 3
        intermittent.run_until(checkpoint_tick)
        serialized = copy.deepcopy(intermittent.to_state())
        resumed = Engine.from_state(serialized)
        resumed.run_until(scenario["meta"]["horizon_ticks"])
        self.assertEqual(canonical.job_finishes(), resumed.job_finishes())
        self.assertEqual(canonical.allocation_trace, resumed.allocation_trace)
        self.assertEqual(canonical.reschedule_events, resumed.reschedule_events)
        self.assertEqual(canonical.diagnostics, resumed.diagnostics)

    def test_unsatisfiable_jobs_produce_structured_diagnostics(self) -> None:
        with self.subTest("memory"):
            scenario = _minimal_scenario(
                memory_mb=128,
                jobs=[_job("too-large", rows=5_000, memory_mb=5_000.0)],
            )
            validation = validate_jobs(scenario["jobs"], scenario["nodes"])
            engine = Engine(scenario, "adaptive", validation)
            engine.run_until(scenario["meta"]["horizon_ticks"])
            memory = [
                item
                for item in engine.diagnostics
                if item["code"] == "MEMORY_LIMIT_EXCEEDED"
            ]
            self.assertTrue(memory)
            self.assertTrue(memory[0]["suggested_actions"])
            self.assertNotEqual(engine.jobs["too-large"]["status"], "completed")

        with self.subTest("all nodes failed"):
            scenario = _minimal_scenario(
                jobs=[_job("orphan", arrival=2, deadline=8)],
                events=[
                    {
                        "id": "fail",
                        "at": 1,
                        "type": "node_failure",
                        "node_id": "node-a",
                    }
                ],
                horizon=10,
            )
            validation = validate_jobs(scenario["jobs"], scenario["nodes"])
            engine = Engine(scenario, "adaptive", validation)
            engine.run_until(scenario["meta"]["horizon_ticks"])
            no_node = [
                item
                for item in engine.diagnostics
                if item["code"] == "NO_AVAILABLE_NODE"
            ]
            self.assertTrue(no_node)
            self.assertIn("offline", no_node[0]["reason"])

        with self.subTest("deadline too tight"):
            scenario = _minimal_scenario(
                jobs=[_job("urgent", rows=100_000, deadline=1)],
                horizon=8,
            )
            validation = validate_jobs(scenario["jobs"], scenario["nodes"])
            engine = Engine(scenario, "adaptive", validation)
            engine.run_until(scenario["meta"]["horizon_ticks"])
            tight = [
                item
                for item in engine.diagnostics
                if item["code"] == "DEADLINE_TOO_TIGHT"
            ]
            self.assertTrue(tight)
            self.assertTrue(tight[0]["suggested_actions"])


if __name__ == "__main__":
    unittest.main()
