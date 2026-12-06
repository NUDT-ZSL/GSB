from __future__ import annotations

import unittest
from decimal import Decimal

from speech_batch.scheduler import Scheduler

from tests.helpers import config, event


class BatchingCostTests(unittest.TestCase):
    def test_short_long_mix_accounts_for_padding_and_holes(self) -> None:
        result = Scheduler(config(cost_limit=20, capacity=2, drain_windows=0)).run(
            [event("LONG", 1, 8, priority=3), event("SHORT", 2, 2, priority=3)],
            seed=1,
        )
        self.assertEqual(len(result.batches), 1)
        batch = result.batches[0]
        self.assertEqual(batch.job_ids, ["LONG", "SHORT"])
        self.assertEqual(batch.metrics.occupied_duration, Decimal("8"))
        self.assertEqual(batch.metrics.effective_duration, Decimal("10"))
        self.assertEqual(batch.metrics.fill_duration, Decimal("16"))
        self.assertEqual(batch.metrics.hole_duration, Decimal("6"))
        self.assertAlmostEqual(float(batch.metrics.hole_rate), 0.375)
        self.assertEqual(batch.metrics.fill_cost, Decimal("16"))
        allocations = sum((member.cost_allocation for member in batch.members), Decimal(0))
        holes = sum((member.hole_allocation for member in batch.members), Decimal(0))
        self.assertEqual(allocations, Decimal("16"))
        self.assertEqual(holes, Decimal("6"))

    def test_capacity_shortage_splits_by_arrival_order(self) -> None:
        events = [
            event("J1", 5, 1, priority=1),
            event("J2", 2, 1, priority=2),
            event("J3", 8, 1, priority=3),
        ]
        result = Scheduler(config(capacity=2, cost_limit=20, drain_windows=0)).run(
            events, seed=1
        )
        self.assertEqual(len(result.batches), 2)
        self.assertEqual(result.batches[0].job_ids, ["J2", "J1"])
        self.assertEqual(result.batches[1].job_ids, ["J3"])
        decision = next(item for item in result.decisions if item.job_id == "J3")
        self.assertEqual(decision.reason_code, "CAPACITY_SHORTAGE")
        self.assertEqual(decision.target_window_no, 1)
        self.assertEqual(decision.target_batch_id, result.batches[1].batch_id)

    def test_cost_equal_to_limit_is_accepted_without_split(self) -> None:
        events = [event("A", 1, 8), event("B", 2, 2)]
        result = Scheduler(config(capacity=2, cost_limit=16, drain_windows=0)).run(
            events, seed=1
        )
        self.assertEqual(len(result.batches), 1)
        self.assertEqual(result.batches[0].batch_id, "W0001-C01")
        self.assertEqual(result.batches[0].parent_batch_id, None)
        self.assertEqual(result.batches[0].metrics.fill_cost, Decimal("16"))
        self.assertTrue(result.batches[0].within_cost_limit)

    def test_cost_just_over_limit_splits_and_each_child_obeys_limit(self) -> None:
        events = [event("A", 1, 8, priority=9), event("B", 2, 2, priority=9)]
        result = Scheduler(
            config(capacity=2, cost_limit=15, drain_windows=0, max_split_children=2)
        ).run(events, seed=1)
        self.assertGreaterEqual(len(result.batches), 2)
        self.assertTrue(all(batch.metrics.fill_cost <= Decimal("15") for batch in result.batches))
        self.assertTrue(all(batch.parent_batch_id == "W0001-C01" for batch in result.batches))
        for batch in result.batches:
            self.assertLessEqual(batch.metrics.member_count, 2)

    def test_priority_inversion_defers_low_priority_long_job(self) -> None:
        events = [
            event("HIGH-SHORT", 1, 1, priority=10),
            event("LOW-LONG", 2, 8, priority=1),
        ]
        result = Scheduler(
            config(capacity=2, cost_limit=8, drain_windows=1, max_split_children=1)
        ).run(events, seed=1)
        low = next(item for item in result.decisions if item.job_id == "LOW-LONG")
        self.assertEqual(low.outcome, "DEFERRED_THEN_SCHEDULED")
        self.assertEqual(low.reason_code, "PRIORITY_EVICTION")
        self.assertEqual(low.origin_window_no, 1)
        self.assertEqual(low.target_window_no, 2)
        self.assertTrue(low.deferred)
        self.assertEqual(low.defer_history[0].from_window_no, 1)
        self.assertEqual(low.defer_history[0].to_window_no, 2)

    def test_cost_overflow_deferral_is_distinguished(self) -> None:
        events = [
            event("SAME-1", 1, 8, priority=9),
            event("SAME-2", 2, 8, priority=9),
        ]
        result = Scheduler(
            config(capacity=2, cost_limit=8, drain_windows=1, max_split_children=1)
        ).run(events, seed=1)
        deferred = next(item for item in result.decisions if item.job_id == "SAME-2")
        self.assertEqual(deferred.outcome, "DEFERRED_THEN_SCHEDULED")
        self.assertEqual(deferred.reason_code, "COST_OVERFLOW_DEFERRED")
        self.assertEqual(deferred.target_window_no, 2)

    def test_window_closed_rejection_has_target_and_history(self) -> None:
        events = [
            event("HIGH", 1, 1, priority=10),
            event("LOW-1", 2, 8, priority=1),
            event("LOW-2", 3, 8, priority=1),
        ]
        result = Scheduler(
            config(capacity=2, cost_limit=10, drain_windows=0, max_split_children=1)
        ).run(events, seed=1)
        rejected = next(item for item in result.decisions if item.job_id == "LOW-1")
        self.assertEqual(rejected.outcome, "REJECTED")
        self.assertEqual(rejected.reason_code, "WINDOW_CLOSED")
        self.assertEqual(rejected.origin_window_no, 1)
        self.assertEqual(rejected.target_window_no, 2)
        self.assertTrue(rejected.defer_history)

    def test_split_conservation_mismatch_is_localized(self) -> None:
        events = [event("A", 1, 8, priority=9), event("B", 2, 2, priority=9)]
        result = Scheduler(
            config(capacity=2, cost_limit=15, drain_windows=0)
        ).run(events, seed=1)
        mismatches = [
            check for check in result.conservation_checks if check.status == "MISMATCH"
        ]
        self.assertTrue(mismatches)
        check = next(item for item in mismatches if item.scope == "candidate")
        self.assertTrue(check.child_batch_ids)
        self.assertIn("child_batches", check.details)
        self.assertIn("job_cost_allocations", check.details["child_batches"][0])

    def test_all_decision_reason_classes_are_reachable(self) -> None:
        events = [
            event("C1", 0, 1, priority=1),
            event("C2", 1, 1, priority=2),
            event("C3", 2, 1, priority=3),
            event("P1", 1, 10, priority=10),
            event("P2", 2, 10, priority=1),
            event("Z1", 21, 8, priority=9),
            event("Z2", 22, 8, priority=9),
        ]
        result = Scheduler(
            config(
                capacity=2,
                cost_limit=10,
                drain_windows=0,
                window_length=10,
                max_split_children=1,
            )
        ).run(events, seed=1)
        codes = {decision.reason_code for decision in result.decisions}
        self.assertIn("CAPACITY_SHORTAGE", codes)
        self.assertIn("PRIORITY_EVICTION", codes)
        self.assertIn("WINDOW_CLOSED", codes)

        cost_events = [
            event("SAME-1", 1, 8, priority=9),
            event("SAME-2", 2, 8, priority=9),
        ]
        cost_result = Scheduler(
            config(capacity=2, cost_limit=8, drain_windows=1, max_split_children=1)
        ).run(cost_events, seed=1)
        cost_codes = {decision.reason_code for decision in cost_result.decisions}
        self.assertIn("COST_OVERFLOW_DEFERRED", cost_codes)


if __name__ == "__main__":
    unittest.main()

