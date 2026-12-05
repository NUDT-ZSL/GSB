import math
import unittest

import numpy as np

from aqcolumn.dedup import (
    aggregate,
    backfill_inclusion_list,
    dedup_backfill_global_ids,
    independent_rowwise_aggregation,
)
from aqcolumn.expression import parse_expression
from aqcolumn.generator import SOURCE_BACKFILL, generate_dataset
from aqcolumn.pipeline import build_table
from aqcolumn.engine import final_selected_rows, plan_cascade, run_cascade


class DedupAggregationTest(unittest.TestCase):
    def setUp(self):
        self.dataset = generate_dataset(
            seed=11, n_sites=3, n_pollutants=4, n_hours=12
        )
        self.table, _ = build_table(self.dataset)
        root = parse_expression("site_id ge 100 and source eq 1")
        planned = plan_cascade(root, self.table)
        run_cascade(self.table, planned)
        self.selected = final_selected_rows(self.table, root)
        self.kept, self.duplicates = dedup_backfill_global_ids(self.dataset)

    def test_duplicate_arrivals_detected_and_removed(self):
        duplicate_events = [
            event for event in self.dataset.arrivals
            if event.kind == "backfill_duplicate"
        ]
        self.assertTrue(duplicate_events)
        self.assertEqual(
            sorted(record.arrival_id for record in self.duplicates),
            sorted(event.arrival_id for event in duplicate_events),
        )
        # Every duplicate arrival re-uses an already-seen (source, obs_time) key.
        truth = {(row.block_id, row.local_row): row for row in self.dataset.truth}
        for record in self.duplicates:
            for local in record.local_rows:
                row = truth[(record.block_id, local)]
                self.assertEqual(row.source, SOURCE_BACKFILL)

    def test_backfill_rows_counted_once_in_mean(self):
        stats = aggregate(self.dataset, self.selected, self.kept)
        rowwise = independent_rowwise_aggregation(
            self.dataset, self.selected, self.kept
        )
        self.assertEqual(len(stats), len(rowwise))
        for left, right in zip(stats, rowwise):
            self.assertEqual(left.site_id, right.site_id)
            self.assertEqual(left.pollutant, right.pollutant)
            self.assertEqual(left.realtime_count, right.realtime_count)
            self.assertEqual(left.backfill_count, right.backfill_count)
            self.assertEqual(
                left.duplicate_rows_removed, right.duplicate_rows_removed
            )
            if math.isnan(left.mean_concentration):
                self.assertTrue(math.isnan(right.mean_concentration))
            else:
                self.assertAlmostEqual(
                    left.mean_concentration, right.mean_concentration, places=12
                )
            self.assertEqual(left.exceedance_count, right.exceedance_count)

    def test_duplicate_rows_excluded_but_listed(self):
        inclusion = backfill_inclusion_list(
            self.dataset, self.selected, self.kept
        )
        counted = [item for item in inclusion if item["counted"]]
        dropped = [item for item in inclusion if not item["counted"]]
        self.assertTrue(dropped, "physical duplicate copies must be selected and dropped")
        # Counted backfill rows are unique by the joint business identity.
        keys = [
            (item["block_id"], SOURCE_BACKFILL, item["obs_time"])
            for item in counted
        ]
        self.assertEqual(len(keys), len(set(keys)))
        # Every dropped entry is a physical copy whose (block, source, time)
        # key already exists among the counted first-seen rows.
        counted_keys = set(keys)
        for item in dropped:
            self.assertFalse(item["counted"])
            self.assertIn(
                (item["block_id"], SOURCE_BACKFILL, item["obs_time"]),
                counted_keys,
            )

    def test_physical_duplicate_rows_have_distinct_global_ids(self):
        originals = [row for row in self.dataset.truth if not row.is_duplicate]
        copies = [row for row in self.dataset.truth if row.is_duplicate]
        self.assertTrue(copies)
        all_ids = [row.global_id for row in self.dataset.truth]
        self.assertEqual(len(all_ids), len(set(all_ids)))
        for copy in copies:
            self.assertGreaterEqual(copy.origin_local_row, 0)
            self.assertNotIn(copy.global_id, self.kept)
            origin = next(
                row for row in originals
                if row.block_id == copy.block_id
                and row.local_row == copy.origin_local_row
            )
            self.assertEqual(origin.obs_time, copy.obs_time)
            self.assertEqual(origin.source, copy.source)
            self.assertIn(origin.global_id, self.kept)

    def test_backfill_affected_site_flag(self):
        stats = aggregate(self.dataset, self.selected, self.kept)
        affected = [group for group in stats if group.affected_by_backfill]
        self.assertTrue(affected)
        for group in affected:
            self.assertGreater(group.backfill_count, 0)

    def test_manual_mean_and_exceedance_oracle(self):
        stats = aggregate(self.dataset, self.selected, self.kept)
        truth_by_id = {row.global_id: row for row in self.dataset.truth}
        for group in stats:
            rows = [
                truth_by_id[global_id]
                for global_id in self.selected
                if global_id in self.kept
                and truth_by_id[global_id].site_id == group.site_id
                and truth_by_id[global_id].pollutant == group.pollutant
            ]
            values = [
                row.concentration for row in rows
                if not np.isnan(row.concentration)
            ]
            expected_mean = sum(values) / len(values) if values else float("nan")
            if values:
                self.assertAlmostEqual(group.mean_concentration, expected_mean)
            expected_exceed = sum(1 for value in values if value > group.limit)
            self.assertEqual(group.exceedance_count, expected_exceed)


if __name__ == "__main__":
    unittest.main()
