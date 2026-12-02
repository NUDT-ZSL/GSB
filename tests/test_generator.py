from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from endpoint_kernel.canonical import canonicalize_events
from endpoint_kernel.engine import EndpointKernel
from endpoint_kernel.generator import GeneratorConfig, generate_dataset, write_dataset
from endpoint_kernel.input import bundle_from_dict


class GeneratorTests(unittest.TestCase):
    def test_same_config_is_byte_for_byte_reproducible(self) -> None:
        config = GeneratorConfig(
            seed=99,
            events=90,
            endpoints=7,
            agents=3,
            duplicate_rate=0.2,
            subscription_changes=3,
            offline_agents=2,
        )
        first = generate_dataset(config)
        second = generate_dataset(config)
        self.assertEqual(first, second)
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            files_one = write_dataset(first, one)
            files_two = write_dataset(second, two)
            for name in files_one:
                self.assertEqual(
                    files_one[name].read_bytes(),
                    files_two[name].read_bytes(),
                    name,
                )

    def test_full_scenario_covers_replays_subscriptions_and_offline(self) -> None:
        bundle = generate_dataset(
            GeneratorConfig(
                seed=3,
                events=120,
                endpoints=8,
                agents=4,
                duplicate_rate=0.2,
                subscription_changes=5,
                offline_agents=2,
            )
        )
        diagnostics = bundle["diagnostics"]
        self.assertGreater(diagnostics["duplicate_instance_count"], 0)
        self.assertGreater(diagnostics["arrival_order_inversions"], 0)
        self.assertGreater(diagnostics["midstream_subscription_count"], 0)
        self.assertGreater(diagnostics["offline_agent_count"], 0)
        self.assertGreater(bundle["diagnostics"]["invalid_gap_batch"]["events"][0]["version"], 120)

    def test_gap_scenario_is_explicit(self) -> None:
        bundle = generate_dataset(
            GeneratorConfig(seed=5, events=30, endpoints=5, agents=2, scenario="gap")
        )
        parsed = bundle_from_dict(bundle)
        result = canonicalize_events(parsed.events)
        self.assertTrue(result.has_gap)
        self.assertGreater(len(result.holes), 0)

    def test_engine_matches_reference_truth_for_valid_scenario(self) -> None:
        bundle_dict = generate_dataset(
            GeneratorConfig(
                seed=17,
                events=80,
                endpoints=6,
                agents=3,
                lag_threshold=2,
                delay_limit=20,
            )
        )
        bundle = bundle_from_dict(bundle_dict)
        kernel = EndpointKernel(bundle, lag_threshold=2)
        result = kernel.ingest_bundle()
        self.assertTrue(result["ok"], result)
        comparison = kernel.truth_comparison()
        self.assertTrue(comparison["global_matches"], comparison["global_mismatches"])
        self.assertTrue(comparison["all_agents_match"], comparison["agents"])
        self.assertTrue(kernel.snapshot_report()["all_consistent"])


if __name__ == "__main__":
    unittest.main()
