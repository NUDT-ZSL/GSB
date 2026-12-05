import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from h2_window.core import replay_events
from h2_window.events import MAX_WINDOW_SIZE, load_events_from_text
from h2_window.generator import encode_event_stream, generate_events
from h2_window.pipeline import run_demo
from h2_window.reference import verify_events


class GeneratorAndReferenceTests(unittest.TestCase):
    def test_seeded_generation_is_byte_identical(self):
        first = encode_event_stream(generate_events(seed=12345, event_count=72))
        second = encode_event_stream(generate_events(seed=12345, event_count=72))
        self.assertEqual(
            hashlib.sha256(first.encode("utf-8")).hexdigest(),
            hashlib.sha256(second.encode("utf-8")).hexdigest(),
        )
        other = encode_event_stream(generate_events(seed=54321, event_count=72))
        self.assertNotEqual(first, other)

    def test_reference_replay_matches_every_event(self):
        events = load_events_from_text(
            encode_event_stream(generate_events(seed=42, event_count=72))
        )
        report = verify_events(events)
        self.assertTrue(report["ok"])
        self.assertEqual(report["comparison"]["mismatch_count"], 0)
        self.assertTrue(report["authorization"]["ok"])
        self.assertEqual(report["authorization"]["event_violations"], [])

    def test_window_and_frame_invariants_hold_for_generated_stream(self):
        events = load_events_from_text(
            encode_event_stream(generate_events(seed=42, event_count=72))
        )
        result = replay_events(events)
        for record in result.event_records:
            self.assertGreaterEqual(record["connection"]["after"], 0)
            self.assertLessEqual(record["connection"]["after"], MAX_WINDOW_SIZE)
            for value in record["stream_windows"].values():
                self.assertGreaterEqual(value, 0)
                self.assertLessEqual(value, MAX_WINDOW_SIZE)
            for change in record["settings_changes"]:
                self.assertGreaterEqual(change["after"], 0)
                self.assertLessEqual(change["after"], MAX_WINDOW_SIZE)

        for frame in result.frame_records:
            self.assertGreater(frame["length"], 0)
            self.assertLessEqual(frame["length"], frame["max_frame_size"])
            self.assertEqual(
                frame["connection_before"] - frame["length"],
                frame["connection_after"],
            )
            self.assertEqual(
                frame["stream_before"] - frame["length"],
                frame["stream_after"],
            )

    def test_demo_writes_all_artifacts(self):
        with tempfile.TemporaryDirectory() as temporary:
            out_dir = Path(temporary)
            report = run_demo(seed=7, event_count=48, out_dir=out_dir)
            self.assertTrue(report["ok"])
            names = {
                "events.jsonl",
                "ledger.jsonl",
                "schedule.jsonl",
                "window_catalog.json",
                "blocking.json",
                "authorization.json",
                "verification.json",
                "diagnostics.json",
                "summary.json",
            }
            self.assertEqual(
                names,
                {path.name for path in out_dir.iterdir() if path.is_file()},
            )
            verification = json.loads(
                (out_dir / "verification.json").read_text(encoding="utf-8")
            )
            self.assertTrue(verification["ok"])


if __name__ == "__main__":
    unittest.main()
