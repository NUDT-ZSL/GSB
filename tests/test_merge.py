from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np

from flightmerge import (
    GeneratorConfig,
    MergeConfig,
    SegmentTransaction,
    SparseStep,
    build_admission,
    compare_results,
    generate_transactions,
    remix_arrivals,
    run_batch_reference,
    run_partition_merge,
)
from flightmerge.observability import read_observations, record_observation
from flightmerge.report import build_ledger_records, ledger_digest, result_digest


def _transaction(
    transaction_id: str,
    segment_id: str,
    *,
    report_seq: int,
    arrival_seq: int,
    label: int,
    steps: tuple[SparseStep, ...],
) -> SegmentTransaction:
    return SegmentTransaction(
        transaction_id=transaction_id,
        segment_id=segment_id,
        task_card_id=f"card-{segment_id}",
        report_seq=report_seq,
        arrival_seq=arrival_seq,
        label=label,
        steps=steps,
    )


class MergeEquivalenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        config = GeneratorConfig(
            segments=18,
            seed=991,
            min_steps=8,
            max_steps=12,
            min_entries=32,
            max_entries=44,
            duplicate_ratio=0.25,
            arrival_mode="shuffled",
            include_boundaries=True,
        )
        cls.transactions, cls.metadata = generate_transactions(config)
        cls.unique_transactions = remix_arrivals(
            cls.transactions,
            duplicate_ratio=0.0,
            arrival_mode="report",
            seed=1001,
        )
        cls.reference = run_batch_reference(
            cls.unique_transactions,
            MergeConfig(window_length=4, partitions=1, seed=77),
        )

    def test_window_partition_and_arrival_grid(self) -> None:
        for ratio in (0.0, 0.10, 0.25):
            variant = remix_arrivals(
                self.unique_transactions,
                duplicate_ratio=ratio,
                arrival_mode="shuffled",
                seed=int(2000 + ratio * 1000),
            )
            for window_length in (2, 4, 8):
                for partitions in (1, 2, 4, 8):
                    with self.subTest(ratio=ratio, window=window_length, partitions=partitions):
                        merged = run_partition_merge(
                            variant,
                            MergeConfig(
                                window_length=window_length,
                                partitions=partitions,
                                seed=77,
                            ),
                        )
                        comparison = compare_results(self.reference, merged)
                        self.assertLessEqual(
                            comparison["segment_outputs"]["max_logit_relative_error"],
                            1e-5,
                        )
                        self.assertLessEqual(
                            comparison["segment_outputs"]["max_probability_relative_error"],
                            1e-5,
                        )
                        self.assertLessEqual(
                            comparison["parameter_update"]["max_component_relative_error"],
                            1e-4,
                        )
                        self.assertEqual(
                            comparison["gradient_accounting"]["mismatch_segment_count"],
                            0,
                        )
                        independent = comparison["gradient_accounting"]["independent_recompute"]
                        self.assertEqual(independent["mismatch_segment_count"], 0)
                        self.assertEqual(comparison["train_count"]["relative_error"], 0.0)

    def test_duplicate_segments_train_once(self) -> None:
        merged = run_partition_merge(
            self.transactions,
            MergeConfig(window_length=4, partitions=8, seed=77),
        )
        self.assertEqual(merged.train_segment_count, len(self.unique_transactions))
        fragment_segments = {fragment.segment_id for fragment in merged.fragments}
        self.assertEqual(len(fragment_segments), merged.train_segment_count)
        self.assertEqual(len(merged.fragments), merged.train_segment_count)
        self.assertGreater(merged.batch.duplicate_transaction_count, 0)

    def test_repeat_submission_is_field_stable(self) -> None:
        config = MergeConfig(window_length=8, partitions=4, seed=77)
        first = run_partition_merge(self.transactions, config)
        second = run_partition_merge(self.transactions, config)
        self.assertEqual(result_digest(first), result_digest(second))
        ledger_first = build_ledger_records(first, reference=self.reference)
        ledger_second = build_ledger_records(second, reference=self.reference)
        self.assertEqual(ledger_digest(ledger_first), ledger_digest(ledger_second))


class MaskAndBoundaryTests(unittest.TestCase):
    def _boundary_transactions(self) -> list[SegmentTransaction]:
        valid_step = SparseStep(
            indices=np.arange(12, dtype=np.int64),
            values=np.linspace(1.0, 2.0, 12),
            valid=np.array([True, False, True] + [False] * 9),
        )
        invalid_tail = SparseStep(
            indices=np.arange(8, dtype=np.int64),
            values=np.linspace(4.0, 5.0, 8),
            valid=np.zeros(8, dtype=bool),
        )
        masked = SparseStep(
            indices=np.array([0, 7], dtype=np.int64),
            values=np.array([1.0, 1.0]),
            valid=np.array([False, False]),
        )
        high_missing_steps = []
        for step_index in range(8):
            high_missing_steps.append(
                SparseStep(
                    indices=np.array([step_index, step_index + 10], dtype=np.int64),
                    values=np.array([1.0, 2.0]),
                    valid=np.array([step_index == 0, False]),
                )
            )
        transactions = [
            _transaction(
                "a-valid",
                "seg-single",
                report_seq=0,
                arrival_seq=7,
                label=0,
                steps=(valid_step, invalid_tail),
            ),
            _transaction(
                "a-dup",
                "seg-single",
                report_seq=0,
                arrival_seq=0,
                label=0,
                steps=(valid_step, invalid_tail),
            ),
            _transaction(
                "b-mask",
                "seg-masked",
                report_seq=1,
                arrival_seq=3,
                label=1,
                steps=(masked,),
            ),
            _transaction(
                "c-high",
                "seg-high",
                report_seq=2,
                arrival_seq=1,
                label=0,
                steps=tuple(high_missing_steps),
            ),
        ]
        return transactions

    def test_masks_duplicates_and_short_batch(self) -> None:
        transactions = self._boundary_transactions()
        config = MergeConfig(window_length=8, partitions=1, seed=9)
        reference = run_batch_reference(transactions, config)
        merged = run_partition_merge(transactions, config)
        comparison = compare_results(reference, merged)
        self.assertEqual(merged.train_segment_count, 3)
        self.assertEqual(merged.batch.unique_segment_count, 3)
        self.assertEqual(merged.batch.duplicate_transaction_count, 1)
        self.assertEqual(comparison["gradient_accounting"]["independent_recompute"]["mismatch_segment_count"], 0)

        record = next(item for item in merged.batch.all_records if item.segment_id == "seg-single")
        self.assertIn("single_valid_step", record.disposition_tags)
        self.assertIn("high_missing_masked", record.disposition_tags)
        row_index = merged.features.segment_ids.index("seg-single")
        self.assertEqual(merged.features.matrix[row_index, 1], 0.0)
        fragment = next(item for item in merged.fragments if item.segment_id == "seg-single")
        self.assertNotIn(1, fragment.feature_positions.tolist())

        masked_record = next(item for item in merged.batch.all_records if item.segment_id == "seg-masked")
        self.assertIn("all_masked", masked_record.disposition_tags)
        self.assertTrue(masked_record.trainable)

        admission = build_admission(
            reference=reference,
            merged=merged,
            comparison=comparison,
            reference_wall_ms=10.0,
            merge_wall_ms=10.0,
            peak_rss_mib=100.0,
            deterministic_repeat_equal=True,
        )
        self.assertEqual(admission["status"], "accepted")
        self.assertTrue(admission["boundary_dispositions"]["batch_shorter_than_window"]["applies"])
        self.assertEqual(admission["boundary_dispositions"]["partial_tail_windows"]["skipped_count"], 0)
        self.assertEqual(len(admission["boundary_dispositions"]["duplicate_arrivals"]["segments"]), 1)

    def test_conflicting_duplicate_is_explicitly_rejected(self) -> None:
        first = SparseStep(
            indices=np.array([0], dtype=np.int64),
            values=np.array([1.0]),
            valid=np.array([True]),
        )
        second = SparseStep(
            indices=np.array([0], dtype=np.int64),
            values=np.array([2.0]),
            valid=np.array([True]),
        )
        transactions = [
            _transaction("x0", "seg-conflict", report_seq=0, arrival_seq=0, label=1, steps=(first,)),
            _transaction("x1", "seg-conflict", report_seq=0, arrival_seq=1, label=1, steps=(second,)),
            _transaction(
                "y0",
                "seg-ok",
                report_seq=1,
                arrival_seq=2,
                label=0,
                steps=(first,),
            ),
        ]
        config = MergeConfig(window_length=2, partitions=1, seed=5)
        reference = run_batch_reference(transactions, config)
        merged = run_partition_merge(transactions, config)
        rejections = [
            record for record in merged.batch.all_records if not record.trainable
        ]
        self.assertEqual(len(rejections), 1)
        self.assertEqual(rejections[0].segment_id, "seg-conflict")
        self.assertEqual(rejections[0].rejection_reason, "CONFLICTING_DUPLICATE_PAYLOAD")
        self.assertEqual(merged.train_segment_count, 1)
        self.assertEqual(reference.train_segment_count, 1)


class ObservationTests(unittest.TestCase):
    def test_observation_ring_is_bounded(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "observations.json"
            for index in range(7):
                record_observation(
                    path,
                    {
                        "window_length": 4,
                        "partitions": 2,
                        "duplicate_ratio_tag": "25%",
                        "admission_status": "accepted",
                        "result_digest": f"digest-{index}",
                        "batch_fingerprint": "batch",
                        "actual_train_segments": 3,
                        "rejected_segments": 0,
                        "timing_ms": {"partition_total_ms": float(index)},
                        "reference_ms": 1.0,
                        "partition_merge_ms": 2.0,
                        "wall_time_ratio": 2.0,
                        "peak_rss_mib": 100.0,
                    },
                    capacity=3,
                )
            payload = read_observations(path, capacity=3)
            self.assertEqual(payload["total_runs"], 7)
            self.assertEqual(len(payload["records"]), 3)
            self.assertEqual(payload["records"][-1]["result_digest"], "digest-6")


if __name__ == "__main__":
    unittest.main()

