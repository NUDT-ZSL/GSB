from __future__ import annotations

import json
import unittest

from solar_aggregator.config import load_scenario
from solar_aggregator.engine import load_and_run
from solar_aggregator.generation import generate_scenario
from solar_aggregator.validation import load_events

from tests.support import SCENARIO_ROOT, ensure_scenarios, fresh_test_dir


def setUpModule() -> None:
    ensure_scenarios()


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config, cls.events_path = load_scenario(SCENARIO_ROOT / "inspection_burst")
        cls.events, cls.rejected = load_events(cls.events_path, cls.config)
        cls.source_lines = cls.events_path.read_text(encoding="utf-8").splitlines()

    def test_missing_payload_and_undeclared_level_are_rejected_not_defaulted(self) -> None:
        self.assertEqual(len(self.rejected), 2)
        self.assertTrue(all(entry["code"] == "E_EVENT" for entry in self.rejected))
        reasons = {entry["reason"] for entry in self.rejected}
        self.assertEqual(reasons, {"missing_payload_bytes", "undeclared_level"})
        for entry in self.rejected:
            line_number = entry["source"]["line"]
            self.assertEqual(entry["source"]["raw"], self.source_lines[line_number - 1])
            self.assertIn("events.jsonl", entry["source"]["path"])
            self.assertIsInstance(line_number, int)

        accepted_ids = {event.event_id for event in self.events}
        self.assertNotIn("invalid-missing-payload", accepted_ids)
        self.assertNotIn("invalid-undeclared-level", accepted_ids)
        self.assertEqual(len(self.events), 4001)

    def test_topic_summary_has_counts_payload_and_rate_baseline(self) -> None:
        result = load_and_run(SCENARIO_ROOT / "inspection_burst")
        summary = result.topic_summary
        self.assertEqual(summary["accepted_event_count"], len(self.events))
        self.assertEqual(summary["rejected_event_count"], 2)
        self.assertEqual(
            summary["accepted_payload_bytes_total"],
            sum(event.payload_bytes for event in self.events),
        )
        topics = {entry["topic"]: entry for entry in summary["topics"]}
        inspection = topics["plant-a/inspection/image-events"]
        self.assertEqual(
            inspection["event_count"],
            sum(
                1
                for event in self.events
                if event.topic == "plant-a/inspection/image-events"
            ),
        )
        self.assertEqual(
            inspection["payload_bytes_total"],
            sum(
                event.payload_bytes
                for event in self.events
                if event.topic == "plant-a/inspection/image-events"
            ),
        )
        self.assertAlmostEqual(
            inspection["arrival_rate_baseline"]["measured_events_per_tick"],
            round(
                inspection["event_count"] / self.config.horizon_ticks,
                6,
            ),
        )
        self.assertEqual(
            inspection["consumer_parameters"]["initial_concurrency"],
            2,
        )
        self.assertIn("baseline_processing_events_per_tick", inspection["consumer_parameters"])

    def test_rejects_file_is_serializable_and_stable(self) -> None:
        from solar_aggregator.canonical import canonical_bytes

        first = canonical_bytes(self.rejected)
        second = canonical_bytes(json.loads(first.decode("utf-8")))
        self.assertEqual(first, second)
        self.assertTrue(first.endswith(b"\n"))

    def test_fixed_seed_generation_is_byte_stable(self) -> None:
        root = fresh_test_dir("deterministic-generation")
        first = generate_scenario("consumer_decline", root, force=True)
        first_bytes = {
            name: (root / "consumer_decline" / name).read_bytes()
            for name in ("config.json", "events.jsonl", "manifest.json")
        }
        second = generate_scenario("consumer_decline", root, force=True)
        second_bytes = {
            name: (root / "consumer_decline" / name).read_bytes()
            for name in ("config.json", "events.jsonl", "manifest.json")
        }
        self.assertEqual(first_bytes, second_bytes)
        self.assertFalse(first["reused"])
        self.assertFalse(second["reused"])


if __name__ == "__main__":
    unittest.main()

