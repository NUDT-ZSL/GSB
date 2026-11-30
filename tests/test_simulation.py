from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path

from hotel_capacity.config import load_config
from hotel_capacity.models import Request, Shift
from hotel_capacity.reference import compare_simulations, run_reference_simulation
from hotel_capacity.simulation import run_simulation


ROOT = Path(__file__).resolve().parents[1]


class SimulationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config(ROOT / "config" / "capacity.json")
        self.shift = Shift(
            shift_id="ONE",
            start_minutes=0.0,
            end_minutes=840.0,
            headcount=1,
            skills=("cleaning", "delivery", "maintenance"),
            source_index=1,
        )

    def test_same_timestamp_priority_is_deterministic(self) -> None:
        requests = [
            Request("LOW", "delivery", 120.0, 5.0, "delivery", 10, 1),
            Request("HIGH", "cleaning", 120.0, 10.0, "cleaning", 20, 2),
        ]
        first = run_simulation(requests, [self.shift], self.config)
        second = run_simulation(requests, [self.shift], self.config)
        self.assertEqual(
            first.assignments["HIGH"]["assigned_time_minutes"],
            second.assignments["HIGH"]["assigned_time_minutes"],
        )
        self.assertEqual(first.assignments["HIGH"]["wait_minutes"], 0.0)
        self.assertGreaterEqual(first.assignments["LOW"]["wait_minutes"], 10.0)
        reference = run_reference_simulation(requests, [self.shift], self.config)
        self.assertTrue(compare_simulations(first, reference, self.config)["passed"])

    def test_optional_preemption_matches_reference(self) -> None:
        preemptive = replace(self.config, preemption_enabled=True)
        requests = [
            Request("LOW", "delivery", 120.0, 10.0, "delivery", 10, 1),
            Request("HIGH", "cleaning", 125.0, 10.0, "cleaning", 20, 2),
        ]
        main = run_simulation(requests, [self.shift], preemptive)
        reference = run_reference_simulation(requests, [self.shift], preemptive)
        self.assertGreater(main.stats["preemptions"], 0)
        self.assertEqual(main.assignments["HIGH"]["wait_minutes"], 0.0)
        self.assertGreaterEqual(main.assignments["LOW"]["wait_minutes"], 15.0)
        self.assertTrue(compare_simulations(main, reference, preemptive)["passed"])


if __name__ == "__main__":
    unittest.main()
