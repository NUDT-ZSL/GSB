import unittest

from prefetch_orchestrator.assembler import assemble_queue
from prefetch_orchestrator.evaluator import evaluate_depths
from prefetch_orchestrator.generator import generate_scenario
from prefetch_orchestrator.scheduler import simulate_depth


class SchedulerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate_scenario()
        cls.queue = assemble_queue(
            cls.scenario["manifest"],
            cls.scenario["config"]["batch_size"],
            cls.scenario["config"]["load_time_per_sample"],
        )
        cls.compute = cls.scenario["step_params"]["compute_durations"]
        cls.comm = cls.scenario["step_params"]["comm_durations"]
        cls.simulations = [
            simulate_depth(
                cls.queue,
                cls.scenario["config"],
                cls.compute,
                cls.comm,
                depth,
            )
            for depth in cls.scenario["config"]["depth_candidates"]
        ]

    def test_capacity_and_readiness_guards_for_all_depths(self):
        for simulation in self.simulations:
            self.assertTrue(simulation["metrics"]["capacity_ok"])
            self.assertLessEqual(
                simulation["metrics"]["buffer_peak_samples"],
                self.scenario["config"]["buffer_capacity_samples"],
            )
            self.assertLessEqual(
                simulation["metrics"]["gpu_peak_per_card_samples"],
                self.scenario["config"]["gpu_capacity_per_card_samples"],
            )
            for job in simulation["load_jobs"]:
                self.assertGreaterEqual(job["finish"], job["readiness"])
                self.assertTrue(job["finish_not_before_readiness"])

    def test_gap_and_idle_accounting_are_conserved(self):
        for simulation in self.simulations:
            for step in simulation["steps"]:
                comm_duration = step["comm"]["duration"]
                overlap = step["overlap"]["duration"]
                uncovered = step["overlap"]["idle_duration"]
                self.assertEqual(overlap + uncovered, comm_duration)
                self.assertEqual(
                    sum(
                        segment["duration"]
                        for segment in step["overlap"]["idle_segments"]
                    ),
                    uncovered,
                )
                self.assertEqual(
                    step["overlap"]["actionable_idle_duration"]
                    + step["overlap"]["drain_idle_duration"],
                    uncovered,
                )
                self.assertEqual(
                    step["overlap"]["capacity_idle_duration"]
                    + step["overlap"]["arrival_idle_duration"],
                    step["overlap"]["actionable_idle_duration"],
                )

    def test_recommendation_uses_feasible_best_depth(self):
        recommendation = evaluate_depths(
            self.queue, self.scenario["config"], self.simulations
        )
        self.assertEqual(recommendation["recommended_depth"], 3)
        self.assertEqual(
            recommendation["preference_ranking"][0]["depth"], 3
        )
        candidate = next(
            item
            for item in recommendation["all_candidates"]
            if item["depth"] == 3
        )
        self.assertTrue(candidate["declared_capacity_feasible"])
        self.assertEqual(
            candidate["capacity_envelope"]["declared_buffer_need_samples"], 12
        )
        self.assertEqual(
            candidate["capacity_envelope"]["declared_gpu_need_per_card_samples"], 6
        )
        depth_four = next(
            item
            for item in recommendation["audit_ranking"]
            if item["depth"] == 4
        )
        self.assertFalse(depth_four["declared_capacity_feasible"])

    def test_audit_order_is_idle_desc_then_buffer_asc(self):
        recommendation = evaluate_depths(
            self.queue, self.scenario["config"], self.simulations
        )
        ranking = recommendation["audit_ranking"]
        keys = [
            (
                -item["comm_idle_duration"],
                item["buffer_peak_samples"],
                item["gpu_peak_per_card_samples"],
                item["depth"],
            )
            for item in ranking
        ]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(
            [item["depth"] for item in ranking], [1, 2, 3, 4]
        )
        self.assertEqual(ranking[-1]["comm_idle_duration"], 22)

    def test_exact_full_and_short_comm_boundaries_are_observed(self):
        recommended = next(
            simulation
            for simulation in self.simulations
            if simulation["depth"] == 3
        )
        self.assertEqual(recommended["metrics"]["buffer_peak_samples"], 12)
        self.assertEqual(recommended["metrics"]["gpu_peak_per_card_samples"], 6)
        self.assertTrue(
            any(event["reached_buffer_cap"] for event in recommended["cap_hit_events"])
        )
        short_step = recommended["steps"][
            self.scenario["boundary_coverage"]["short_comm_window"]["step"]
        ]
        self.assertEqual(short_step["comm"]["duration"], 1)


if __name__ == "__main__":
    unittest.main()
