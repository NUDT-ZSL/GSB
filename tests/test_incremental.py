import unittest

from germplasm_pool.generator import generate_scenario
from germplasm_pool.incremental import run_incremental
from germplasm_pool.generator import MIB


class IncrementalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate_scenario(20261208)
        cls.result = run_incremental(cls.scenario)

    def test_only_affected_requests_are_recomputed(self):
        affected_batch = self.result["affected_batch_seq"]
        expected_reused = [
            request.request_seq
            for request in sorted(
                self.scenario.write_requests,
                key=lambda request: (
                    request.batch_seq,
                    -next(
                        volume.priority
                        for volume in self.scenario.volumes
                        if volume.volume_id == request.volume_id
                    ),
                    request.request_seq,
                ),
            )
            if request.batch_seq < affected_batch
        ]
        self.assertEqual(
            self.result["reused_request_seqs"], expected_reused
        )
        self.assertEqual(self.result["reused_count"], 5)
        self.assertEqual(self.result["recomputed_count"], 3)
        self.assertEqual(
            self.result["recomputed_request_seqs"], [6, 8, 7]
        )
        self.assertEqual(
            len(self.result["recomputed_decisions"]), 3
        )

    def test_incremental_matches_full_recompute(self):
        self.assertTrue(self.result["consistent"])
        self.assertEqual(self.result["mismatch_count"], 0)
        self.assertEqual(self.result["mismatch_request_seqs"], [])
        self.assertIsNone(self.result["first_mismatch"])
        self.assertEqual(
            self.result["incremental_final_margin_bytes"],
            self.result["full_final_margin_bytes"],
        )

    def test_new_event_reduces_final_margin(self):
        self.assertEqual(
            self.result["incremental_final_margin_bytes"],
            self.result["baseline_final_margin_bytes"]
            - self.result["retention_delta_bytes"],
        )

    def test_new_event_is_reported(self):
        event = self.result["new_event"]
        self.assertEqual(event["batch_seq"], 3)
        self.assertEqual(event["volume"], "VOL-C")
        self.assertEqual(
            event["retained_bytes"],
            self.result["retention_delta_bytes"],
        )

    def test_affected_batch_state_includes_new_event(self):
        state = self.result["affected_batch_state_after_events"]
        self.assertEqual(state["batch_seq"], 3)
        self.assertEqual(state["retention_total"], 26 * MIB)
        self.assertEqual(
            state["waterline"],
            self.scenario.pool.physical_capacity_bytes - 26 * MIB,
        )
        self.assertEqual(state["margin"], -6 * MIB)


if __name__ == "__main__":
    unittest.main()
