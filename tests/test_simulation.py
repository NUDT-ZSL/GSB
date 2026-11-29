from __future__ import annotations

import unittest

from residency_sim.fixtures import run_manual_fixture
from residency_sim.generator import make_peak_event, make_switch_event
from residency_sim.pipeline import execute_scenario


class SimulationTests(unittest.TestCase):
    def test_default_run_audit_and_baseline(self) -> None:
        bundle = execute_scenario(seed=20261130)
        report = bundle["report"]
        self.assertEqual(report["audit"]["status"], "PASS")
        self.assertTrue(report["consistency_report"]["all_match"])
        self.assertGreaterEqual(report["summary"]["reclaimed_group_count"], 1)
        self.assertTrue(
            all(not row["over_limit"] for row in report["memory_curve"])
        )
        self.assertLessEqual(
            report["summary"]["peak_bytes"],
            report["summary"]["device_memory_bytes"],
        )
        self.assertTrue(
            all(
                row["expected_ref_count"] == row["recorded_ref_count"]
                for row in report["audit"]["slot_refcount_audit"]["rows"]
            )
        )
        self.assertFalse(
            report["audit"]["slot_refcount_audit"]["zero_ref_residents"]
        )

    def test_injected_switch_and_peak_keep_consistency(self) -> None:
        events = [
            make_switch_event("SW-T3", 3, "enterprise", "v2"),
            make_peak_event("PEAK-T3", 3, "population", 6),
        ]
        bundle = execute_scenario(seed=44, events=events)
        report = bundle["report"]
        self.assertEqual(report["audit"]["status"], "PASS")
        self.assertTrue(report["consistency_report"]["all_match"])
        injected = [
            request
            for request in report["requests"]
            if request["origin"] == "peak:PEAK-T3"
        ]
        self.assertEqual(len(injected), 6)
        event = next(
            snapshot
            for snapshot in report["snapshots"]
            if snapshot["event_id"] == "PEAK-T3"
        )
        self.assertEqual(
            sorted(event["details"]["injected_request_ids"]),
            sorted(request["request_id"] for request in injected),
        )
        memory_rebuild = report["audit"]["allocation_curve"]
        self.assertEqual(memory_rebuild["status"], "PASS")
        self.assertLessEqual(
            memory_rebuild["peak_bytes"],
            memory_rebuild["device_memory_bytes"],
        )

    def test_manual_fixture_matches_hand_calculation(self) -> None:
        fixture = run_manual_fixture()
        self.assertEqual(fixture["status"], "PASS")
        self.assertTrue(all(fixture["checks"].values()))


if __name__ == "__main__":
    unittest.main()
