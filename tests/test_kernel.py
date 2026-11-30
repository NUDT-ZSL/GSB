import tempfile
import unittest
from pathlib import Path

from quic_kernel import (
    OUTPUT_CONNECTIONS,
    OUTPUT_DECISIONS,
    OUTPUT_ERRORS,
    OUTPUT_HOTSPOTS,
    OUTPUT_LATENCY,
    run_kernel,
)


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "events.json"


class KernelSampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.outputs = run_kernel(SAMPLE, cls.temp_dir.name)

    @classmethod
    def tearDownClass(cls):
        cls.temp_dir.cleanup()

    def test_connection_migration_state(self):
        payload = self.outputs[OUTPUT_CONNECTIONS]
        connections = {
            item["connection_id"]: item
            for item in payload["connections"]
        }
        self.assertEqual(payload["summary"]["connection_count"], 2)
        self.assertEqual(payload["summary"]["migration_count"], 3)
        self.assertEqual(
            payload["summary"]["successful_validation_count"], 2
        )
        self.assertEqual(payload["summary"]["failed_validation_count"], 1)
        self.assertEqual(payload["summary"]["total_fallback_count"], 4)

        wifi = connections["cid-wifi-001"]
        self.assertEqual(wifi["status"], "validated")
        self.assertTrue(wifi["session_parameters_preserved"])
        self.assertEqual(wifi["fallback_count"], 1)
        self.assertEqual(
            wifi["migrations"][0]["validation_result"], "success"
        )
        self.assertEqual(wifi["migrations"][0]["switch_latency_ms"], 100)

        van = connections["cid-van-002"]
        self.assertEqual(van["status"], "validated")
        self.assertTrue(van["session_parameters_preserved"])
        self.assertEqual(van["fallback_count"], 3)
        self.assertEqual(
            [item["validation_result"] for item in van["migrations"]],
            ["failure", "success"],
        )
        self.assertIsNone(van["migrations"][0]["switch_latency_ms"])
        self.assertEqual(van["migrations"][1]["switch_latency_ms"], 40)

    def test_zero_rtt_decisions(self):
        payload = self.outputs[OUTPUT_DECISIONS]
        decisions = {
            item["event_index"]: item for item in payload["decisions"]
        }
        self.assertEqual(payload["summary"]["request_count"], 13)
        self.assertEqual(payload["summary"]["accepted_0rtt_count"], 2)
        self.assertEqual(payload["summary"]["rejected_count"], 7)
        self.assertEqual(payload["summary"]["fallback_1rtt_count"], 4)

        self.assertEqual(
            decisions[3]["reason"],
            "path_validation_pending_1rtt_fallback",
        )
        self.assertTrue(decisions[3]["forwarded_to_1rtt"])
        self.assertFalse(decisions[3]["accepted_0rtt"])

        accepted = decisions[5]
        self.assertTrue(accepted["accepted_0rtt"])
        self.assertEqual(accepted["reason"], "accepted_first_ticket_use")
        self.assertEqual(
            accepted["ticket_check"]["first_accepted_use"]["event_index"], 5
        )

        self.assertEqual(
            decisions[6]["reason"], "replay_duplicate_ticket"
        )
        self.assertTrue(
            decisions[6]["ticket_check"]["within_replay_window"]
        )
        self.assertEqual(
            decisions[7]["reason"],
            "replay_ticket_fingerprint_conflict",
        )
        self.assertEqual(
            decisions[8]["reason"], "ticket_out_of_retention"
        )
        self.assertEqual(decisions[9]["reason"], "ticket_expired")

        self.assertEqual(
            decisions[13]["reason"],
            "path_validation_failed_1rtt_fallback",
        )
        self.assertEqual(
            decisions[17]["reason"], "accepted_first_ticket_use"
        )
        self.assertEqual(
            decisions[18]["reason"],
            "replay_ticket_fingerprint_conflict",
        )
        self.assertEqual(
            decisions[20]["reason"], "replay_duplicate_ticket"
        )

    def test_latency_ledger(self):
        payload = self.outputs[OUTPUT_LATENCY]
        summary = payload["summary"]
        self.assertEqual(summary["switch_count"], 3)
        self.assertEqual(summary["measured_switch_count"], 2)
        self.assertEqual(summary["unmeasured_switch_count"], 1)
        self.assertEqual(summary["total_latency_ms"], 140)
        self.assertEqual(summary["average_latency_ms"], 70)
        self.assertEqual(summary["min_latency_ms"], 40)
        self.assertEqual(summary["max_latency_ms"], 100)

    def test_replay_hotspots(self):
        payload = self.outputs[OUTPUT_HOTSPOTS]
        summary = payload["summary"]
        self.assertEqual(summary["replay_rejection_count"], 7)
        self.assertEqual(summary["hottest_endpoint"], "/workorders")
        self.assertEqual(summary["hottest_endpoint_rejection_count"], 4)
        self.assertEqual(
            summary["hottest_endpoint_ticket_id"], "ticket-van-001"
        )
        hotspot = payload["hotspots"][0]
        self.assertEqual(hotspot["endpoint"], "/workorders")
        self.assertEqual(hotspot["top_ticket_id"], "ticket-van-001")
        self.assertEqual(hotspot["top_ticket_rejection_count"], 3)

    def test_invalid_events(self):
        payload = self.outputs[OUTPUT_ERRORS]
        self.assertEqual(payload["summary"]["error_count"], 5)
        self.assertEqual(
            [item["code"] for item in payload["errors"]],
            [
                "timestamp_regression",
                "unknown_connection",
                "missing_request_fingerprint",
                "unexpected_path_validation",
                "path_switch_to_active_path",
            ],
        )

    def test_repeated_runs_are_byte_identical(self):
        with tempfile.TemporaryDirectory() as first_dir:
            with tempfile.TemporaryDirectory() as second_dir:
                run_kernel(SAMPLE, first_dir)
                run_kernel(SAMPLE, second_dir)
                for filename in (
                    OUTPUT_CONNECTIONS,
                    OUTPUT_DECISIONS,
                    OUTPUT_LATENCY,
                    OUTPUT_HOTSPOTS,
                    OUTPUT_ERRORS,
                ):
                    self.assertEqual(
                        (Path(first_dir) / filename).read_bytes(),
                        (Path(second_dir) / filename).read_bytes(),
                        filename,
                    )


if __name__ == "__main__":
    unittest.main()
