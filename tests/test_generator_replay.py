import json
import tempfile
import unittest
from pathlib import Path

from overlap_diag.generator import generate_events, generate_samples, scheme_specs
from overlap_diag.replay import verify_replay
from overlap_diag.util import read_json


class GeneratorReplayTests(unittest.TestCase):
    def test_same_seed_writes_byte_identical_bundle(self):
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            one = generate_samples(first, seed=1234, steps=6)
            two = generate_samples(second, seed=1234, steps=6)
            self.assertEqual(one["events_sha256"], two["events_sha256"])
            self.assertEqual(one["replay_sha256"], two["replay_sha256"])
            for scheme_id in one["schemes"]:
                self.assertEqual(
                    one["schemes"][scheme_id]["sha256"],
                    two["schemes"][scheme_id]["sha256"],
                )
            event_one = Path(first) / "events_seed_1234.json"
            event_two = Path(second) / "events_seed_1234.json"
            self.assertEqual(event_one.read_bytes(), event_two.read_bytes())

    def test_seed_changes_values(self):
        one = generate_events(seed=17, steps=3)
        two = generate_events(seed=18, steps=3)
        self.assertNotEqual(
            one["steps"][0]["layers"][0]["backward_us"],
            two["steps"][0]["layers"][0]["backward_us"],
        )

    def test_replay_matches_compute_intervals_and_readiness(self):
        with tempfile.TemporaryDirectory() as directory:
            generated = generate_samples(directory, seed=55, steps=5)
            events = read_json(generated["events_path"])
            replay = read_json(generated["replay_path"])
            scheme_dir = Path(directory) / "buckets"
            schemes = [
                read_json(path) for path in sorted(scheme_dir.glob("*.json"))
            ]
            result = verify_replay(events, replay, schemes)
            self.assertTrue(result["ok"], result["mismatches"])
            self.assertGreaterEqual(result["checks"], len(schemes) * 5 * 2)

    def test_replay_detects_tampering(self):
        events = generate_events(seed=77, steps=2)
        with tempfile.TemporaryDirectory() as directory:
            generated = generate_samples(directory, seed=77, steps=2)
            replay = read_json(generated["replay_path"])
            scheme = read_json(
                Path(directory) / "buckets" / "balanced_4.json"
            )
            replay["compute_steps"]["1"]["compute_end_us"] += 1
            result = verify_replay(events, replay, [scheme])
            self.assertFalse(result["ok"])
            self.assertIn(
                "compute_end_us",
                {mismatch["kind"] for mismatch in result["mismatches"]},
            )


if __name__ == "__main__":
    unittest.main()

