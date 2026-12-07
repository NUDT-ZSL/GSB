import unittest

from germplasm_pool.admission import simulate
from germplasm_pool.analysis import analyze_scenario
from germplasm_pool.generator import MIB, generate_scenario
from germplasm_pool.models import (
    PoolConfig,
    RetentionEvent,
    Scenario,
    VolumeConfig,
    WriteRequest,
)


class AdmissionBranchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate_scenario(20261208)
        cls.report = analyze_scenario(cls.scenario, include_incremental=False)
        cls.admission = cls.report["admission"]
        cls.decisions = cls.admission["decisions"]

    def test_priority_contention_in_concentrated_batch(self):
        batch_one = [
            decision
            for decision in self.decisions
            if decision["batch_seq"] == 1
        ]
        self.assertEqual(
            [decision["priority"] for decision in batch_one],
            [3, 2, 1, 0],
        )
        self.assertEqual(
            [decision["volume_id"] for decision in batch_one],
            ["VOL-A", "VOL-B", "VOL-C", "VOL-D"],
        )
        self.assertEqual(
            [decision["status"] for decision in batch_one[:3]],
            ["ADMIT", "ADMIT", "ADMIT"],
        )
        self.assertEqual(batch_one[3]["status"], "REJECT")
        self.assertEqual(batch_one[3]["volume_id"], "VOL-D")
        self.assertGreater(batch_one[3]["shortfall"], 0)

    def test_exact_exhaustion_boundary(self):
        boundary = next(
            decision
            for decision in self.decisions
            if decision["margin_after"] == 0
            and decision["status"] == "ADMIT"
        )
        self.assertEqual(boundary["batch_seq"], 2)
        self.assertEqual(boundary["request_seq"], 5)
        self.assertEqual(boundary["volume_id"], "VOL-D")
        exhaustion = self.admission["exhaustion"]
        self.assertIsNotNone(exhaustion)
        self.assertEqual(exhaustion["trigger_kind"], "write_request")
        self.assertEqual(exhaustion["trigger_ref"], 5)
        self.assertEqual(exhaustion["margin_bytes"], 0)
        self.assertEqual(
            exhaustion["trigger_description"],
            "write request 5 on VOL-D left margin 0 bytes",
        )

    def test_needs_expansion_at_exhausted_boundary(self):
        at_boundary = [
            decision
            for decision in self.decisions
            if decision["batch_seq"] in (3, 5)
            and decision["status"] == "NEEDS_EXPANSION"
        ]
        self.assertEqual(len(at_boundary), 3)
        for decision in at_boundary:
            self.assertLessEqual(
                decision["margin_before"],
                decision["exhaustion_threshold_bytes"],
            )

    def test_retention_spike_and_final_negative_margin(self):
        spike = next(
            event
            for event in self.report["retention_timeline"]
            if event["batch_seq"] == 4
        )
        self.assertEqual(spike["retained_bytes"], 40 * MIB)
        self.assertEqual(spike["waterline_delta"], -40 * MIB)
        self.assertLess(spike["margin_after"], 0)
        self.assertLess(self.admission["final_margin_bytes"], 0)

    def test_rejections_and_affected_volumes_are_recorded(self):
        self.assertEqual(len(self.admission["rejections"]), 4)
        self.assertEqual(
            {item["status"] for item in self.admission["rejections"]},
            {"REJECT", "NEEDS_EXPANSION"},
        )
        exhaustion = self.admission["exhaustion"]
        self.assertEqual(
            exhaustion["affected_volumes"],
            ["VOL-A", "VOL-B", "VOL-C", "VOL-D"],
        )
        self.assertEqual(len(exhaustion["fallback_records"]), 4)
        self.assertEqual(
            exhaustion["rejected_request_seqs_after"], [6, 8, 7]
        )

    def test_expansion_admits_all_rejected_requests(self):
        expansion = self.admission["expansion"]
        self.assertTrue(expansion["required"])
        self.assertEqual(expansion["extra_bytes"], 136 * MIB)
        self.assertEqual(
            expansion["suggested_pool_capacity_bytes"], 392 * MIB
        )
        self.assertTrue(
            expansion["verification"]["all_rejected_admitted"]
        )
        self.assertEqual(
            expansion["suggested_extra_bytes_by_volume"],
            expansion["extra_bytes"],
        )
        self.assertEqual(
            sum(
                item["suggested_extra_bytes"]
                for item in expansion["volumes"]
            ),
            expansion["extra_bytes"],
        )
        first_rejection = min(
            self.admission["rejections"], key=lambda item: item["ordinal"]
        )
        self.assertEqual(
            expansion["trigger"]["first_unadmitted_request_seq"],
            first_rejection["request_seq"],
        )
        self.assertEqual(
            expansion["trigger"]["exhaustion_trigger_ref"], 5
        )
        for check in expansion["verification"]["checks"]:
            self.assertEqual(check["status_after_expansion"], "ADMIT")
            self.assertTrue(check["admitted"])

    def test_retention_only_exhaustion_still_needs_expansion(self):
        scenario = Scenario(
            seed=None,
            description="late retention spike after the only write",
            pool=PoolConfig(8 * MIB),
            volumes=(VolumeConfig("VOL-1", 16 * MIB, 1),),
            retention_events=(
                RetentionEvent(1, 0, "VOL-1", "snapshot", 6 * MIB),
                RetentionEvent(2, 1, "VOL-1", "clone", 3 * MIB),
            ),
            write_requests=(
                WriteRequest(1, 0, "B0", "VOL-1", 1 * MIB, "copy"),
            ),
        )
        result = simulate(scenario)
        self.assertEqual(len(result["rejections"]), 0)
        self.assertIsNotNone(result["exhaustion"])
        self.assertEqual(
            result["exhaustion"]["trigger_kind"], "retention_event"
        )
        self.assertEqual(result["final_margin_bytes"], -2 * MIB)
        expansion = result["expansion"]
        self.assertTrue(expansion["required"])
        self.assertEqual(expansion["extra_bytes"], 2 * MIB)
        self.assertTrue(expansion["trigger"]["retention_only"])
        self.assertEqual(
            sum(
                item["suggested_extra_bytes"]
                for item in expansion["volumes"]
            ),
            expansion["extra_bytes"],
        )


if __name__ == "__main__":
    unittest.main()
