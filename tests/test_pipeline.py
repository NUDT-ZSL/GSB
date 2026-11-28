from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from pipeline_sim.analysis import analyze_combination, compare_combinations
from pipeline_sim.errors import PipelineError
from pipeline_sim.generator import (
    canonical_json_bytes,
    generate_project,
    generate_project_bytes,
    write_project,
)
from pipeline_sim.memory import account_memory
from pipeline_sim.metrics import compute_metrics
from pipeline_sim.model import (
    get_plan,
    load_project,
    make_custom_plan,
    validate_plan,
    validate_project_core,
)
from pipeline_sim.scheduler import build_schedule, verify_schedule
from pipeline_sim.training import account_training


ROOT = Path(__file__).resolve().parents[1]
ENTRY = ROOT / "train_pipeline.py"


class GeneratorTests(unittest.TestCase):
    def test_project_is_byte_deterministic(self) -> None:
        first = canonical_json_bytes(
            generate_project(seed=1234, layer_count=11, node_count=4, train_rounds=3)
        )
        second = canonical_json_bytes(
            generate_project(seed=1234, layer_count=11, node_count=4, train_rounds=3)
        )
        self.assertEqual(first, second)
        self.assertEqual(
            generate_project_bytes(seed=1234, layer_count=11, node_count=4),
            generate_project_bytes(seed=1234, layer_count=11, node_count=4),
        )
        self.assertNotEqual(first, generate_project_bytes(seed=1235, layer_count=11))

    def test_written_project_is_byte_identical(self) -> None:
        project = generate_project(seed=7)
        with tempfile.TemporaryDirectory() as directory:
            first = write_project(project, Path(directory) / "first.json")
            second = write_project(project, Path(directory) / "second.json")
            self.assertEqual(first.read_bytes(), second.read_bytes())
            loaded = load_project(first)
            self.assertEqual(loaded["generator"]["seed"], 7)

    def test_all_generated_plans_are_valid(self) -> None:
        for layer_count in (2, 3, 5, 12):
            for node_count in (1, 2, min(4, layer_count)):
                project = generate_project(
                    seed=layer_count * 10 + node_count,
                    layer_count=layer_count,
                    node_count=node_count,
                )
                validate_project_core(project)
                for plan in project["stage_plans"]:
                    self.assertEqual(validate_plan(project, plan), [], (layer_count, node_count, plan["id"]))


class MemoryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = generate_project(seed=42)
        self.plan = get_plan(self.project, "balanced-3")
        self.microbatches = 2
        self.memory = account_memory(self.project, self.plan, self.microbatches)

    def test_stage_memory_matches_hand_calculation(self) -> None:
        for stage_index, stage in enumerate(self.memory["stages"]):
            start, end = self.plan["layer_ranges"][stage_index]
            layers = self.project["layers"][start : end + 1]
            expected_param = sum(layer["param_bytes"] for layer in layers)
            expected_activation = (
                sum(layer["activation_bytes"] for layer in layers) * self.microbatches
            )
            if stage_index < self.plan["stage_count"] - 1:
                expected_boundary = layers[-1]["activation_bytes"] * self.microbatches
            else:
                expected_boundary = 0
            self.assertEqual(stage["parameter_bytes"], expected_param)
            self.assertEqual(stage["param_bytes"], expected_param)
            self.assertEqual(stage["activation_bytes"], expected_activation)
            self.assertEqual(stage["boundary_cache_bytes"], expected_boundary)
            self.assertEqual(
                stage["total_bytes"],
                expected_param + expected_activation + expected_boundary,
            )
            self.assertEqual(
                stage["over_limit"],
                stage["total_bytes"] > stage["memory_limit_bytes"],
            )

    def test_overflow_fields_and_reduction_suggestion(self) -> None:
        project = copy.deepcopy(self.project)
        stage_bytes = self.memory["stages"][0]["total_bytes"]
        node_id = self.plan["node_ids"][0]
        node = next(item for item in project["nodes"] if item["id"] == node_id)
        node["memory_bytes"] = stage_bytes - 1
        memory = account_memory(project, self.plan, self.microbatches)
        self.assertFalse(memory["feasible"])
        self.assertTrue(
            any(item["code"] == "MEMORY_OVERFLOW" for item in memory["issues"])
        )
        issue = next(
            item for item in memory["issues"] if item["stage_id"] == "stage-0"
        )
        self.assertEqual(issue["overflow_bytes"], 1)
        self.assertAlmostEqual(issue["overflow_ratio"], 1 / (stage_bytes - 1))
        self.assertTrue(any(item["action"] == "reduce_micro_batches" for item in memory["suggestions"]))

    def test_invalid_ranges_are_rejected(self) -> None:
        with self.assertRaises(PipelineError) as caught:
            make_custom_plan(
                self.project,
                "gap",
                [[0, 2], [4, 6], [7, 11]],
                ["gpu-0", "gpu-1", "gpu-2"],
            )
        self.assertEqual(caught.exception.code, "INVALID_PLAN")
        codes = {
            item["code"]
            for item in caught.exception.details["issues"]
        }
        self.assertIn("PLAN_RANGE_COVERAGE", codes)


class ScheduleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = generate_project(seed=42)
        self.plan = get_plan(self.project, "balanced-3")
        self.microbatches = 3
        self.schedule = build_schedule(self.project, self.plan, self.microbatches)
        self.tasks = {
            task["task_id"]: task for task in self.schedule["tasks"]
        }

    def test_dependency_and_exclusivity_constraints(self) -> None:
        self.assertTrue(verify_schedule(self.schedule)["ok"])
        for micro_batch in range(self.microbatches):
            for stage_index in range(self.plan["stage_count"]):
                forward = self.tasks[f"F-S{stage_index:02d}-M{micro_batch:03d}"]
                backward = self.tasks[f"B-S{stage_index:02d}-M{micro_batch:03d}"]
                self.assertGreaterEqual(backward["start_unit"], forward["end_unit"])
                if stage_index > 0:
                    upstream = self.tasks[
                        f"F-S{stage_index - 1:02d}-M{micro_batch:03d}"
                    ]
                    self.assertGreaterEqual(forward["start_unit"], upstream["end_unit"])
                if stage_index < self.plan["stage_count"] - 1:
                    downstream = self.tasks[
                        f"B-S{stage_index + 1:02d}-M{micro_batch:03d}"
                    ]
                    self.assertGreaterEqual(
                        backward["start_unit"], downstream["end_unit"]
                    )

    def test_stage_has_no_overlapping_tasks(self) -> None:
        for stage_index in range(self.plan["stage_count"]):
            intervals = sorted(
                (task["start_unit"], task["end_unit"])
                for task in self.schedule["tasks"]
                if task["stage_index"] == stage_index
            )
            for previous, current in zip(intervals, intervals[1:]):
                self.assertLessEqual(previous[1], current[0])


class MetricsTests(unittest.TestCase):
    def test_metrics_recomputed_unit_by_unit(self) -> None:
        project = generate_project(seed=42)
        plan = get_plan(project, "balanced-3")
        schedule = build_schedule(project, plan, 2)
        metrics = compute_metrics(schedule)
        duration = schedule["total_duration_units"]
        busy_units = [
            set(
                unit
                for task in schedule["tasks"]
                if task["stage_index"] == stage_index
                for unit in range(task["start_unit"], task["end_unit"])
            )
            for stage_index in range(plan["stage_count"])
        ]
        self.assertEqual(metrics["total_duration_units"], duration)
        self.assertEqual(metrics["capacity_units"], len(busy_units) * duration)
        self.assertEqual(
            metrics["total_busy_units"], sum(len(units) for units in busy_units)
        )
        self.assertEqual(
            metrics["bubble_units"],
            metrics["capacity_units"] - metrics["total_busy_units"],
        )
        for index, stage in enumerate(metrics["stage_metrics"]):
            self.assertEqual(stage["busy_units"], len(busy_units[index]))
            self.assertEqual(stage["idle_units"], duration - len(busy_units[index]))
            self.assertAlmostEqual(
                stage["utilization"], len(busy_units[index]) / duration
            )
            idle_from_intervals = sum(
                interval["units"] for interval in stage["bubble_intervals"]
            )
            self.assertEqual(idle_from_intervals, stage["idle_units"])
        simultaneous_idle = sum(
            1
            for unit in range(duration)
            if all(unit not in units for units in busy_units)
        )
        self.assertEqual(metrics["all_stage_idle_units"], simultaneous_idle)
        self.assertTrue(metrics["ok"])


class TrainingTests(unittest.TestCase):
    def test_round_accumulation_and_throughput(self) -> None:
        project = generate_project(seed=42)
        plan = get_plan(project, "balanced-3")
        schedule = build_schedule(project, plan, 2)
        training = account_training(project, schedule)
        self.assertTrue(training["ok"])
        self.assertEqual(training["train_rounds"], project["train_rounds"])
        cursor = 0
        total_samples = 0
        for item in training["rounds"]:
            self.assertEqual(item["pipeline_start_unit"], cursor)
            self.assertEqual(
                item["pipeline_end_unit"],
                item["pipeline_start_unit"] + schedule["total_duration_units"],
            )
            self.assertEqual(
                item["sync_end_unit"],
                item["pipeline_end_unit"] + project["sync_overhead_units"],
            )
            expected_samples = sum(
                batch["samples"]
                for batch in project["sample_batches"]
                if batch["round_index"] == item["round_index"]
            )
            self.assertEqual(item["samples"], expected_samples)
            total_samples += expected_samples
            expected_seconds = item["round_total_units"] * project["seconds_per_time_unit"]
            self.assertAlmostEqual(
                item["throughput_samples_per_second"],
                expected_samples / expected_seconds,
            )
            cursor = item["sync_end_unit"]
        self.assertEqual(training["total_samples"], total_samples)
        self.assertEqual(training["total_time_units"], cursor)
        self.assertEqual(
            training["total_time_units"],
            project["train_rounds"]
            * (schedule["total_duration_units"] + project["sync_overhead_units"]),
        )


class ComparisonTests(unittest.TestCase):
    def test_ranking_and_recommendation(self) -> None:
        project = generate_project(seed=42)
        comparison = compare_combinations(
            project,
            project["stage_plans"],
            project["micro_batch_counts"],
        )
        self.assertEqual(
            comparison["combination_count"],
            len(project["stage_plans"]) * len(project["micro_batch_counts"]),
        )
        self.assertGreater(comparison["infeasible_count"], 0)
        keys = [
            (
                item["bubble_rate"],
                -item["throughput_samples_per_second"],
                item["total_duration_units"],
                item["plan_id"],
                item["micro_batch_count"],
            )
            for item in comparison["ranked_feasible"]
        ]
        self.assertEqual(keys, sorted(keys))
        recommended = comparison["recommended"]
        self.assertIsNotNone(recommended)
        minimum_bubble = min(
            item["bubble_rate"] for item in comparison["ranked_feasible"]
        )
        self.assertEqual(recommended["bubble_rate"], minimum_bubble)
        tied = [
            item
            for item in comparison["ranked_feasible"]
            if item["bubble_rate"] == minimum_bubble
        ]
        self.assertEqual(
            recommended["throughput_samples_per_second"],
            max(item["throughput_samples_per_second"] for item in tied),
        )

    def test_analysis_feasibility_follows_memory(self) -> None:
        project = generate_project(seed=42)
        plan = get_plan(project, "balanced-3")
        feasible = analyze_combination(project, plan, 2)
        infeasible = analyze_combination(project, plan, 8)
        self.assertTrue(feasible["feasible"])
        self.assertFalse(infeasible["feasible"])
        self.assertTrue(infeasible["memory"]["issues"])
        self.assertTrue(
            all(item["code"] == "MEMORY_OVERFLOW" for item in infeasible["reasons"])
        )


class CliTests(unittest.TestCase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ENTRY), *args],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )

    def test_generate_show_and_validate(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            first = Path(directory) / "project-a.json"
            second = Path(directory) / "project-b.json"
            generated_a = self.run_cli(
                "generate", "--seed", "99", "--output", str(first), "--json"
            )
            generated_b = self.run_cli(
                "generate", "--seed", "99", "--output", str(second), "--json"
            )
            self.assertEqual(generated_a.returncode, 0, generated_a.stderr)
            self.assertEqual(generated_b.returncode, 0, generated_b.stderr)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            shown = self.run_cli("show", "--project", str(first), "--json")
            self.assertEqual(shown.returncode, 0, shown.stderr)
            payload = json.loads(shown.stdout)
            self.assertTrue(payload["ok"])
            self.assertEqual(payload["seed"], 99)
            validated = self.run_cli("validate", "--project", str(first), "--json")
            self.assertEqual(validated.returncode, 0, validated.stderr)
            self.assertTrue(json.loads(validated.stdout)["internal_checks_ok"])

    def test_invalid_plan_uses_stable_exit_code(self) -> None:
        result = self.run_cli(
            "memory",
            "--project",
            str(ROOT / "artifacts" / "training_project.json"),
            "--ranges",
            "0-2,4-6,7-11",
            "--json",
        )
        self.assertEqual(result.returncode, 4)
        payload = json.loads(result.stdout)
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["error"]["code"], "INVALID_PLAN")
        self.assertEqual(payload["error"]["exit_code"], 4)

    def test_memory_overflow_and_recommendation(self) -> None:
        project_path = ROOT / "artifacts" / "training_project.json"
        memory = self.run_cli(
            "memory",
            "--project",
            str(project_path),
            "--plan",
            "balanced-3",
            "--micro-batches",
            "8",
            "--json",
        )
        self.assertEqual(memory.returncode, 5)
        memory_payload = json.loads(memory.stdout)
        self.assertFalse(memory_payload["feasible"])
        recommendation = self.run_cli(
            "recommend", "--project", str(project_path), "--json"
        )
        self.assertEqual(recommendation.returncode, 0, recommendation.stderr)
        recommended = json.loads(recommendation.stdout)["recommended"]
        self.assertIsNotNone(recommended)
        self.assertTrue(recommended["feasible"])

    def test_interactive_switch(self) -> None:
        result = subprocess.run(
            [sys.executable, str(ENTRY), "interactive", "--project", "artifacts/training_project.json"],
            cwd=ROOT,
            input="use balanced-3 2\nmetrics\nquit\n",
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Metrics plan=balanced-3 micro_batches=2", result.stdout)


if __name__ == "__main__":
    unittest.main()
