import unittest

from overlap_diag.simulator import (
    BANDWIDTH_INSUFFICIENT,
    BUCKET_NOT_READY,
    STARTUP_OVERHEAD,
    simulate,
)
from overlap_diag.validation import validate_inputs


def tiny_events():
    return {
        "schema": "grad-overlap.events.v1",
        "model": {
            "layers": [
                {"layer_id": "A", "grad_elements": 1000},
                {"layer_id": "B", "grad_elements": 1000},
                {"layer_id": "C", "grad_elements": 1000},
            ],
            "total_parameters": 3000,
        },
        "hardware": {
            "bandwidth_gbps": 8.0,
            "allreduce_startup_us": 5.0,
            "bytes_per_element": 1,
        },
        "steps": [
            {
                "step": 1,
                "layers": [
                    {"layer_id": "A", "backward_us": 10, "grad_elements": 1000},
                    {"layer_id": "B", "backward_us": 10, "grad_elements": 1000},
                    {"layer_id": "C", "backward_us": 10, "grad_elements": 1000},
                ],
            }
        ],
        "incidents": [],
    }


def tiny_scheme():
    return {
        "schema": "grad-overlap.buckets.v1",
        "scheme_id": "three",
        "buckets": [
            {"bucket_id": 1, "layers": ["A"], "capacity_elements": 1000},
            {"bucket_id": 2, "layers": ["B", "C"], "capacity_elements": 2000},
        ],
    }


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        # 8 Gbps == 1000 bytes/us. A one-element-per-byte bucket costs
        # elements/1000 us plus 5 us startup.
        self.prepared = validate_inputs(tiny_events(), tiny_scheme()).prepared
        self.result = simulate(self.prepared)
        self.step = self.result["steps"][0]

    def test_schedule_is_readiness_gated(self):
        jobs = {job["bucket_id"]: job for job in self.step["jobs"]}
        self.assertEqual(jobs[1]["ready_at_us"], 10)
        self.assertEqual(jobs[1]["comm_start_us"], 10)
        self.assertEqual(jobs[1]["comm_end_us"], 16)
        self.assertEqual(jobs[2]["ready_at_us"], 30)
        self.assertEqual(jobs[2]["comm_start_us"], 30)
        self.assertEqual(jobs[2]["comm_end_us"], 37)
        for job in self.step["jobs"]:
            self.assertFalse(job["premature_start"])

    def test_overlap_intervals_and_batches(self):
        jobs = {job["bucket_id"]: job for job in self.step["jobs"]}
        self.assertEqual(jobs[1]["overlap_us"], 6)
        self.assertEqual(
            jobs[1]["overlap_intervals"][0]["layer_id"],
            "B",
        )
        self.assertEqual(
            [(batch["start_us"], batch["end_us"]) for batch in self.step["communication_batches"]],
            [(10, 16), (30, 37)],
        )
        self.assertEqual(self.step["overlap_us"], 6)
        self.assertAlmostEqual(self.step["overlap_ratio"], 6 / 13, places=6)

    def test_waits_are_fully_attributed(self):
        records = self.step["wait_records"]
        idle = [
            record for record in records if record["phase"] == "comm_stream_idle"
        ]
        tail = [record for record in records if record["phase"] == "gpu_tail_wait"]
        self.assertEqual(len(idle), 1)
        self.assertEqual(idle[0]["bucket_id"], 2)
        self.assertEqual(idle[0]["class"], BUCKET_NOT_READY)
        self.assertEqual(idle[0]["duration_us"], 14)
        self.assertEqual(len(tail), 1)
        self.assertEqual(tail[0]["bucket_id"], 2)
        self.assertEqual(tail[0]["class"], STARTUP_OVERHEAD)
        self.assertEqual(tail[0]["duration_us"], 7)
        self.assertEqual(self.step["communication_wait_us"], 21)
        self.assertEqual(self.step["wait_by_class_us"][BUCKET_NOT_READY], 14)
        self.assertEqual(self.step["wait_by_class_us"][STARTUP_OVERHEAD], 7)
        self.assertEqual(self.step["wait_by_class_us"][BANDWIDTH_INSUFFICIENT], 0)

    def test_bandwidth_class_when_startup_share_is_low(self):
        scheme = {
            "schema": "grad-overlap.buckets.v1",
            "scheme_id": "whole",
            "buckets": [
                {"bucket_id": 1, "layers": ["A", "B", "C"], "capacity_elements": 3000}
            ],
        }
        prepared = validate_inputs(tiny_events(), scheme).prepared
        result = simulate(prepared, startup_share_threshold=0.8)
        step = result["steps"][0]
        tail = [
            record
            for record in step["wait_records"]
            if record["phase"] == "gpu_tail_wait"
        ]
        self.assertEqual(tail[0]["class"], BANDWIDTH_INSUFFICIENT)
        self.assertEqual(tail[0]["duration_us"], 8)


if __name__ == "__main__":
    unittest.main()

