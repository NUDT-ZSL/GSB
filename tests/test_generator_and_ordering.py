import json
import tempfile
import unittest
from pathlib import Path

from germplasm_pool.analysis import analyze_scenario
from germplasm_pool.admission import simulate
from germplasm_pool.config import (
    load_scenario,
    scenario_from_dict,
    scenario_to_dict,
    write_scenario,
)
from germplasm_pool.generator import MIB, generate_scenario
from germplasm_pool.models import (
    PoolConfig,
    Scenario,
    VolumeConfig,
    WriteRequest,
)


class GeneratorTests(unittest.TestCase):
    def test_same_seed_is_reproducible(self):
        first = scenario_to_dict(generate_scenario(20261208))
        second = scenario_to_dict(generate_scenario(20261208))
        self.assertEqual(first, second)
        self.assertEqual(
            json.dumps(first, ensure_ascii=False, sort_keys=True),
            json.dumps(second, ensure_ascii=False, sort_keys=True),
        )

    def test_json_round_trip_preserves_scenario(self):
        scenario = generate_scenario(20261208)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "scenario.json"
            write_scenario(path, scenario)
            loaded = load_scenario(path)
        self.assertEqual(scenario_to_dict(scenario), scenario_to_dict(loaded))

    def test_generated_scenario_has_exact_boundary_and_spike(self):
        scenario = generate_scenario(20261208)
        report = analyze_scenario(scenario, include_incremental=False)
        decisions = report["admission"]["decisions"]
        exact = [
            decision
            for decision in decisions
            if decision["status"] == "ADMIT" and decision["margin_after"] == 0
        ]
        self.assertEqual(len(exact), 1)
        self.assertEqual(exact[0]["batch_seq"], 2)
        spike = [
            event
            for event in report["retention_timeline"]
            if event["batch_seq"] == 4
        ]
        self.assertEqual(len(spike), 1)
        self.assertEqual(spike[0]["retained_bytes"], 40 * MIB)

    def test_label_only_batches_are_ordered(self):
        scenario = scenario_from_dict(
            {
                "pool": {"capacity": 8 * MIB},
                "volumes": [{"id": "VOL-1", "capacity": 16 * MIB}],
                "write_requests": [
                    {
                        "seq": 1,
                        "batch": "B1",
                        "volume": "VOL-1",
                        "size": 2 * MIB,
                    },
                    {
                        "seq": 2,
                        "batch": "B2",
                        "volume": "VOL-1",
                        "size": 3 * MIB,
                    },
                ],
            }
        )
        self.assertEqual(
            [request.batch_seq for request in scenario.write_requests],
            [1, 2],
        )
        self.assertEqual(
            [request.batch_label for request in scenario.write_requests],
            ["B1", "B2"],
        )


class StableOrderingTests(unittest.TestCase):
    def test_equal_priority_uses_request_sequence(self):
        scenario = Scenario(
            seed=None,
            description="equal-priority tie-break",
            pool=PoolConfig(physical_capacity_bytes=8 * MIB),
            volumes=(
                VolumeConfig("VOL-1", 16 * MIB, 1),
                VolumeConfig("VOL-2", 16 * MIB, 1),
            ),
            retention_events=(),
            write_requests=(
                WriteRequest(8, 1, "B1", "VOL-2", 5 * MIB, "copy"),
                WriteRequest(7, 1, "B1", "VOL-1", 5 * MIB, "copy"),
            ),
        )
        result = simulate(scenario)
        decisions = result["decisions"]
        self.assertEqual(
            [decision["request_seq"] for decision in decisions], [7, 8]
        )
        self.assertEqual(decisions[0]["status"], "ADMIT")
        self.assertEqual(decisions[1]["status"], "REJECT")
        self.assertEqual(decisions[1]["margin_before"], 3 * MIB)


if __name__ == "__main__":
    unittest.main()
