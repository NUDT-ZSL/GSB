import copy
import unittest

from prefetch_orchestrator.assembler import assemble_queue
from prefetch_orchestrator.generator import generate_scenario
from prefetch_orchestrator.order_check import (
    compare_consumption_order,
    serial_reference,
)
from prefetch_orchestrator.scheduler import simulate_depth


class OrderCheckTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scenario = generate_scenario()
        cls.queue = assemble_queue(
            scenario["manifest"],
            scenario["config"]["batch_size"],
            scenario["config"]["load_time_per_sample"],
        )
        compute = scenario["step_params"]["compute_durations"]
        comm = scenario["step_params"]["comm_durations"]
        cls.simulation = simulate_depth(
            cls.queue, scenario["config"], compute, comm, 3
        )
        cls.serial = serial_reference(cls.queue, compute, comm)

    def test_real_schedule_preserves_serial_order(self):
        report = compare_consumption_order(self.simulation, self.serial)
        self.assertTrue(report["consistent"])
        self.assertEqual(report["mismatched_steps"], [])
        self.assertEqual(report["duplicate_consumption_steps"], [])
        self.assertIsNone(report["first_global_mismatch"])
        self.assertEqual(
            report["parallel_order_digest"], report["serial_order_digest"]
        )

    def test_reorder_reports_first_mismatch_position(self):
        simulation = copy.deepcopy(self.simulation)
        first_step = simulation["steps"][0]["consume"]["samples"]
        first_step[0], first_step[1] = first_step[1], first_step[0]
        report = compare_consumption_order(simulation, self.serial)
        self.assertFalse(report["consistent"])
        self.assertEqual(report["mismatched_steps"], [0])
        mismatch = report["mismatches"][0]
        self.assertEqual(mismatch["first_mismatch_position"], 0)
        self.assertNotEqual(
            mismatch["parallel_identity"], mismatch["serial_identity"]
        )

    def test_duplicate_consumption_is_reported(self):
        simulation = copy.deepcopy(self.simulation)
        simulation["steps"][1]["consume"]["samples"][0] = copy.deepcopy(
            simulation["steps"][0]["consume"]["samples"][0]
        )
        report = compare_consumption_order(simulation, self.serial)
        self.assertFalse(report["consistent"])
        self.assertTrue(report["duplicate_consumptions"])
        self.assertIn(
            report["duplicate_consumptions"][0]["step"], [0, 1]
        )


if __name__ == "__main__":
    unittest.main()
