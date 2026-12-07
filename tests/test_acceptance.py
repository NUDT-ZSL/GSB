from __future__ import annotations

import unittest

from gsb_correction.decoding import (
    compare_position,
    first_rejection,
    total_variation,
    verify_batch,
    verify_manual_acceptance,
)


class AcceptanceTests(unittest.TestCase):
    def test_manual_exact_positions_are_accept_and_no_offset(self) -> None:
        result = verify_manual_acceptance(0.08)
        self.assertTrue(result["passed"])
        self.assertEqual(result["actual_accepted"], [True, True, False, True, False])
        self.assertEqual(result["actual_exact_positions"], [1, 3])
        self.assertEqual(result["first_rejection_position"], 2)

    def test_exact_equality_is_always_accepted_even_at_zero_threshold(self) -> None:
        distribution = [0.4, 0.4, 0.2]
        decision = compare_position(distribution, distribution, 0.0, position=7)
        self.assertEqual(decision.position, 7)
        self.assertTrue(decision.accepted)
        self.assertTrue(decision.distributions_equal)
        self.assertEqual(decision.basis, "distributions_equal")
        self.assertEqual(decision.divergence, 0.0)

    def test_first_rejection_uses_local_position(self) -> None:
        draft = [[0.5, 0.5, 0.0], [0.5, 0.5, 0.0], [0.8, 0.1, 0.1], [0.3, 0.3, 0.4]]
        target = [[0.5, 0.5, 0.0], [0.5, 0.5, 0.0], [0.1, 0.1, 0.8], [0.3, 0.3, 0.4]]
        decisions = verify_batch(draft, target, 0.05)
        self.assertEqual([item.accepted for item in decisions], [True, True, False, True])
        self.assertEqual(first_rejection(decisions), 2)

    def test_total_variation(self) -> None:
        self.assertAlmostEqual(
            total_variation([0.7, 0.2, 0.1], [0.1, 0.2, 0.7]), 0.6
        )

