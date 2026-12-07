import unittest

from germplasm_pool.analysis import analyze_scenario
from germplasm_pool.generator import MIB, generate_scenario


class AccountingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scenario = generate_scenario(20261208)
        cls.report = analyze_scenario(cls.scenario, include_incremental=False)

    def test_overcommit_and_declared_occupancy(self):
        overcommit = self.report["overcommit"]
        self.assertEqual(overcommit["overcommit_ratio"], "1.875000")
        self.assertEqual(
            overcommit["pool_declared_usage_bytes"], 480 * MIB
        )
        self.assertEqual(
            overcommit["pool_physical_capacity_bytes"], 256 * MIB
        )
        self.assertEqual(
            sum(
                volume["declared_occupancy_bytes"]
                for volume in overcommit["volumes"]
            ),
            480 * MIB,
        )
        shares = {
            volume["volume_id"]: volume["declared_share_of_pool"]
            for volume in overcommit["volumes"]
        }
        self.assertEqual(shares["VOL-A"], "0.750000")
        self.assertEqual(shares["VOL-D"], "0.250000")

    def test_retention_timeline_identity_and_deltas(self):
        capacity = self.scenario.pool.physical_capacity_bytes
        for event in self.report["retention_timeline"]:
            self.assertEqual(
                event["retention_total_after"] + event["waterline_after"],
                capacity,
            )
            self.assertEqual(
                event["retention_total_after"]
                + event["admitted_bytes"]
                + event["margin_after"],
                capacity,
            )
            self.assertTrue(event["identity_ok"])
            self.assertEqual(
                event["waterline_delta"], -event["retained_bytes"]
            )
            self.assertEqual(
                event["retention_delta"], event["retained_bytes"]
            )
            expected_volume_retention = event["retention_by_volume_after"][
                event["volume_id"]
            ]
            self.assertEqual(
                expected_volume_retention, event["volume_retained_after"]
            )

    def test_final_retention_is_sum_of_events(self):
        expected = sum(
            event.retained_bytes for event in self.scenario.retention_events
        )
        admission = self.report["admission"]
        self.assertEqual(admission["final_retention_bytes"], expected)
        self.assertEqual(
            admission["final_retention_bytes"]
            + admission["final_waterline_bytes"],
            self.scenario.pool.physical_capacity_bytes,
        )
        self.assertEqual(
            admission["final_retention_bytes"]
            + admission["final_admitted_bytes"]
            + admission["final_margin_bytes"],
            self.scenario.pool.physical_capacity_bytes,
        )

    def test_waterline_after_each_event_is_recorded(self):
        timeline = self.report["retention_timeline"]
        self.assertEqual(len(timeline), len(self.scenario.retention_events))
        waterlines = [
            event["waterline_after"] for event in timeline
        ]
        self.assertEqual(
            waterlines,
            sorted(waterlines, reverse=True),
        )


if __name__ == "__main__":
    unittest.main()
