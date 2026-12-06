from __future__ import annotations

import copy
import unittest
from dataclasses import replace
from decimal import Decimal

from speech_batch.generator import generate_events
from speech_batch.scheduler import (
    Scheduler,
    affected_from_window,
    compare_runs,
    run_with_comparison,
)

from tests.helpers import config


class IncrementalCompareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events = generate_events(seed=2026, count=48, window_length=10)
        self.old_config = config(cost_limit=40, drain_windows=3, max_split_children=2)
        self.old_result = Scheduler(self.old_config).run(self.events, seed=2026)

    def test_cost_limit_lowering_reuses_prefix_and_matches_full(self) -> None:
        new_config = self.old_config.with_overrides(cost_limit=35)
        self.assertIsNotNone(affected_from_window(self.old_result, new_config))
        local = run_with_comparison(
            Scheduler(new_config), self.events, 2026, self.old_result
        )
        self.assertEqual(local.comparison["status"], "CONSISTENT", local.comparison)
        self.assertIsNone(local.comparison["first_mismatch_window_no"])
        self.assertTrue(local.comparison["reused_window_numbers"])
        recomputed = local.comparison["recomputed_window_numbers"]
        self.assertTrue(recomputed)
        self.assertEqual(
            local.comparison["reused_window_numbers"][-1] + 1, recomputed[0]
        )

    def test_cost_limit_raising_reuses_prefix_and_matches_full(self) -> None:
        old = Scheduler(
            self.old_config.with_overrides(cost_limit=25)
        ).run(self.events, seed=2026)
        new_config = self.old_config.with_overrides(cost_limit=40)
        local = run_with_comparison(Scheduler(new_config), self.events, 2026, old)
        self.assertEqual(local.comparison["status"], "CONSISTENT", local.comparison)

    def test_window_length_change_recomputes_all_and_matches(self) -> None:
        new_config = self.old_config.with_overrides(window_length=13)
        local = run_with_comparison(
            Scheduler(new_config), self.events, 2026, self.old_result
        )
        self.assertEqual(local.comparison["status"], "CONSISTENT", local.comparison)
        self.assertEqual(local.comparison["reused_window_numbers"], [])
        self.assertTrue(local.comparison["recomputed_window_numbers"])

    def test_compare_reports_first_mismatch_window(self) -> None:
        local = Scheduler(self.old_config).run(self.events, seed=2026)
        full = Scheduler(self.old_config).run(self.events, seed=2026)
        full = copy.deepcopy(full)
        target_batch = next(
            batch for batch in full.batches if batch.window_no == 3
        )
        target_batch.metrics = replace(
            target_batch.metrics,
            hole_rate=target_batch.metrics.hole_rate + Decimal("0.0001"),
        )
        comparison = compare_runs(local, full)
        self.assertEqual(comparison["status"], "MISMATCH")
        self.assertEqual(comparison["first_mismatch_window_no"], 3)
        self.assertEqual(comparison["mismatch"]["window_no"], 3)

    def test_exact_same_configuration_is_a_consistent_noop(self) -> None:
        local = run_with_comparison(
            Scheduler(self.old_config), self.events, 2026, self.old_result
        )
        self.assertEqual(local.comparison["status"], "CONSISTENT")
        self.assertEqual(local.comparison["recomputed_window_numbers"], [])


if __name__ == "__main__":
    unittest.main()

