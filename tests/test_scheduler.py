import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import scheduler  # noqa: E402


def load_sample(name):
    with open(os.path.join(ROOT, "samples", name), "r", encoding="utf-8") as handle:
        return json.load(handle)


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.plan = load_sample("physical_plan.json")
        self.stats = load_sample("partition_stats.json")
        self.slots = load_sample("slots.json")
        self.events = load_sample("events.json")

    def execute(self):
        return scheduler.execute(
            copy.deepcopy(self.plan),
            copy.deepcopy(self.stats),
            copy.deepcopy(self.slots),
            copy.deepcopy(self.events),
        )

    def test_stage_graph_groups_continuous_operators(self):
        graph = scheduler.build_stage_graph(scheduler.validate_plan(self.plan))
        self.assertEqual(len(graph.stages), 7)
        self.assertEqual(
            [stage.id for stage in graph.stages],
            [f"stage_{index}" for index in range(1, 8)],
        )
        self.assertEqual(
            [op.id for op in graph.stages[0].operators],
            ["scan_plant_north", "filter_plant_north"],
        )
        self.assertEqual(
            [op.id for op in graph.stages[1].operators],
            ["repartition_plant_north", "aggregate_plant_monthly"],
        )
        self.assertEqual(graph.stages[4].parent_ids, ["stage_2", "stage_4"])
        self.assertEqual(graph.stages[5].parent_ids, ["stage_5"])
        self.assertEqual(graph.stages[6].parent_ids, ["stage_6"])
        boundary_stages = [
            stage.id
            for stage in graph.stages
            if stage.boundary_reason == "partition_count_change"
        ]
        self.assertEqual(boundary_stages, ["stage_2", "stage_4", "stage_6", "stage_7"])

    def test_layout_splits_giant_partitions_and_balances_slots(self):
        plan = scheduler.validate_plan(self.plan)
        graph = scheduler.build_stage_graph(plan)
        slots = scheduler.validate_slots(self.slots)
        layouts = scheduler.validate_and_layout(graph, self.stats, slots)
        stage_one = layouts["stage_1"]
        self.assertEqual(stage_one.parallelism, 4)
        self.assertEqual(len(stage_one.tasks), 14)
        self.assertEqual(
            next(split for split in stage_one.splits if split["partition"] == 0)[
                "split_count"
            ],
            4,
        )
        for assignment in stage_one.task_assignment:
            self.assertLessEqual(
                assignment["peak_concurrent"], assignment["task_capacity"]
            )
        self.assertEqual(
            sum(item["assigned_bytes"] for item in stage_one.task_assignment),
            sum(stat.bytes for stat in stage_one.stats),
        )

    def test_fault_run_retries_only_target_task_and_keeps_partition_digests(self):
        result = self.execute()
        self.assertEqual(result["status"], "succeeded")
        self.assertTrue(result["slot_capacity_audit"]["ok"])
        self.assertEqual(result["consistency"]["status"], "consistent")
        self.assertEqual(result["consistency"]["summary"]["missing_partition_count"], 0)
        self.assertEqual(result["consistency"]["summary"]["digest_mismatch_count"], 0)
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["action"], "requeued_task")
        self.assertEqual(
            result["ledger"]["by_stage"]["stage_1"]["affected_partitions_by_failures"],
            [3],
        )
        self.assertEqual(result["ledger"]["by_stage"]["stage_1"]["retry_count"], 1)
        self.assertEqual(
            result["ledger"]["by_stage"]["stage_1"]["speculative_copy_count"], 1
        )
        self.assertEqual(result["ledger"]["by_stage"]["stage_1"]["void_count"], 1)

        task = next(
            item
            for item in result["schedule"]
            if item["task_id"] == "stage_1-p3-t0" and item["kind"] == "retry"
        )
        self.assertEqual(task["kind"], "retry")
        self.assertEqual(task["attempt_id"], "stage_1-p3-t0#2")
        attempts = [
            item
            for item in result["schedule"]
            if item["task_id"] == "stage_1-p3-t0"
        ]
        self.assertEqual([item["attempt_id"] for item in attempts], [
            "stage_1-p3-t0#1",
            "stage_1-p3-t0#2",
        ])
        self.assertEqual(attempts[0]["status"], "failed_retryable")
        self.assertEqual(attempts[1]["status"], "succeeded")
        for stage in ("stage_2", "stage_3", "stage_4", "stage_5", "stage_6", "stage_7"):
            self.assertEqual(
                result["ledger"]["by_stage"][stage]["retry_count"], 0
            )

        speculation = result["speculations"][0]
        self.assertTrue(speculation["trigger"]["threshold_ticks"] > 0)
        self.assertEqual(speculation["copy_slot"], "slot-b")
        self.assertEqual(
            speculation["winner_attempt"], speculation["copy_attempt"]
        )
        self.assertEqual(
            speculation["void_attempt"], speculation["original_attempt"]
        )
        self.assertEqual(speculation["void_reason"], "another attempt completed first")

        partition = next(
            item
            for item in result["consistency"]["partitions"]
            if item["stage"] == "stage_1" and item["partition"] == 4
        )
        self.assertEqual(partition["content_consistent"], True)
        self.assertEqual(partition["adoption_changed"], True)
        self.assertEqual(len(partition["attempts"]), 3)

    def test_replay_is_deterministic(self):
        first = self.execute()
        second = self.execute()
        self.assertEqual(
            json.dumps(first, ensure_ascii=False, sort_keys=True),
            json.dumps(second, ensure_ascii=False, sort_keys=True),
        )

    def test_terminal_failure_blocks_downstream_and_reports_missing_partitions(self):
        self.events = {
            "speculation_threshold": 1.5,
            "events": [
                {
                    "at": 3,
                    "type": "task_failure",
                    "stage": "stage_1",
                    "task": "stage_1-p3-t0",
                    "partition": 3,
                    "retryable": False,
                }
            ],
        }
        result = self.execute()
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["consistency"]["status"], "inconsistent")
        self.assertEqual(result["failures"][0]["action"], "stage_failed_terminal")
        self.assertEqual(
            result["stage_execution"][0]["status"], "failed"
        )
        for stage in ("stage_2", "stage_5", "stage_6", "stage_7"):
            runtime = next(
                item
                for item in result["stage_execution"]
                if item["stage"] == stage
            )
            self.assertEqual(runtime["status"], "blocked")
        self.assertGreater(
            len(result["consistency"]["missing_partitions"]), 0
        )

    def test_parent_child_partition_mismatch_is_locatable(self):
        broken = copy.deepcopy(self.plan)
        broken["operators"][0]["output_partitions"] = 7
        with self.assertRaises(scheduler.InputValidationError) as context:
            scheduler.validate_plan(broken)
        paths = [item["path"] for item in context.exception.issues]
        codes = [item["code"] for item in context.exception.issues]
        self.assertIn("parent_child_partition_mismatch", codes)
        self.assertTrue(
            any("filter_plant_north" in path or "scan_plant_north" in path for path in paths)
        )

    def test_nonpositive_slot_capacity_is_rejected(self):
        broken = copy.deepcopy(self.slots)
        broken["slots"][0]["task_capacity"] = 0
        with self.assertRaises(scheduler.InputValidationError) as context:
            scheduler.validate_slots(broken)
        self.assertEqual(
            context.exception.issues[0]["code"], "invalid_slot_capacity"
        )
        self.assertIn("slot-a", context.exception.issues[0]["path"])

    def test_unknown_event_stage_and_task_are_rejected(self):
        plan = scheduler.validate_plan(self.plan)
        graph = scheduler.build_stage_graph(plan)
        slots = scheduler.validate_slots(self.slots)
        layouts = scheduler.validate_and_layout(graph, self.stats, slots)
        broken = {
            "events": [
                {
                    "at": 3,
                    "type": "task_failure",
                    "stage": "stage_999",
                    "task": "missing-task",
                    "partition": 0,
                    "retryable": True,
                }
            ]
        }
        with self.assertRaises(scheduler.InputValidationError) as context:
            scheduler.validate_events(broken, graph, layouts)
        codes = {item["code"] for item in context.exception.issues}
        self.assertIn("unknown_stage_reference", codes)
        self.assertIn("unknown_task_reference", codes)

    def test_event_time_regression_is_rejected(self):
        plan = scheduler.validate_plan(self.plan)
        graph = scheduler.build_stage_graph(plan)
        slots = scheduler.validate_slots(self.slots)
        layouts = scheduler.validate_and_layout(graph, self.stats, slots)
        broken = {
            "events": [
                {
                    "at": 4,
                    "type": "task_failure",
                    "stage": "stage_1",
                    "task": "stage_1-p3-t0",
                    "partition": 3,
                    "retryable": True,
                },
                {
                    "at": 3,
                    "type": "slow_task",
                    "stage": "stage_1",
                    "task": "stage_1-p4-t1",
                    "partition": 4,
                    "extra_ticks": 1,
                },
            ]
        }
        with self.assertRaises(scheduler.InputValidationError) as context:
            scheduler.validate_events(broken, graph, layouts)
        self.assertTrue(
            any(
                item["code"] == "event_time_regression"
                and item["path"] == "events.events[1].at"
                for item in context.exception.issues
            )
        )

    def test_cli_sample_command_runs(self):
        completed = subprocess.run(
            [sys.executable, os.path.join(ROOT, "scheduler.py"), "--compact"],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], "succeeded")
        self.assertEqual(payload["consistency"]["status"], "consistent")

    def test_cli_terminal_sample_reports_blocked_stages(self):
        completed = subprocess.run(
            [
                sys.executable,
                os.path.join(ROOT, "scheduler.py"),
                "--events",
                os.path.join(ROOT, "samples", "terminal_events.json"),
                "--compact",
            ],
            cwd=ROOT,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 3)
        self.assertEqual(completed.stderr, "")
        payload = json.loads(completed.stdout)
        self.assertEqual(payload["status"], "failed")
        statuses = {
            item["stage"]: item["status"] for item in payload["stage_execution"]
        }
        self.assertEqual(statuses["stage_1"], "failed")
        self.assertEqual(statuses["stage_2"], "blocked")
        self.assertGreater(
            len(payload["consistency"]["missing_partitions"]), 0
        )

    def test_cli_validation_error_has_nonzero_exit_and_no_partial_json(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            bad_plan_path = os.path.join(temp_dir, "bad-plan.json")
            broken = copy.deepcopy(self.plan)
            broken["operators"][0]["output_partitions"] = 7
            with open(bad_plan_path, "w", encoding="utf-8") as handle:
                json.dump(broken, handle)
            completed = subprocess.run(
                [
                    sys.executable,
                    os.path.join(ROOT, "scheduler.py"),
                    "--plan",
                    bad_plan_path,
                ],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
            )
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(completed.stdout, "")
        payload = json.loads(completed.stderr)
        self.assertEqual(payload["status"], "error")
        self.assertEqual(
            payload["errors"][0]["code"], "parent_child_partition_mismatch"
        )


if __name__ == "__main__":
    unittest.main()
