from __future__ import annotations

import unittest

from donation_preflight.generator import (
    adjusted_strategy,
    baseline_strategy,
    dump_json_bytes,
    generate_sample,
)


class GeneratorTests(unittest.TestCase):
    def test_fixed_seed_is_byte_stable(self) -> None:
        first = dump_json_bytes(generate_sample())
        second = dump_json_bytes(generate_sample())
        self.assertEqual(first, second)

    def test_sample_shape(self) -> None:
        sample = generate_sample()
        self.assertEqual(len(sample["channels"]), 3)
        self.assertEqual(len(sample["upstream_instances"]), 3)
        self.assertEqual(len(sample["requests"]), 36)
        self.assertEqual(len(sample["events"]), 4)
        self.assertEqual(sample["metadata"]["seed"], 20261130)

    def test_default_strategies_are_valid_patch_shapes(self) -> None:
        baseline = baseline_strategy()
        adjusted = adjusted_strategy()
        self.assertIsInstance(baseline["channel_weights"], dict)
        self.assertIsInstance(adjusted["interface_encodings"], dict)
        self.assertIn("web", adjusted["channel_weights"])


if __name__ == "__main__":
    unittest.main()
