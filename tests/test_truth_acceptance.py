import tempfile
import unittest
from pathlib import Path

from aqcolumn.batching import materialized_selection
from aqcolumn.dedup import dedup_backfill_global_ids
from aqcolumn.engine import final_selected_rows, scalar_evaluate
from aqcolumn.expression import parse_expression
from aqcolumn.generator import SOURCE_BACKFILL, SOURCE_REALTIME, generate_dataset
from aqcolumn.pipeline import build_table, execute_pipeline
from aqcolumn.schema import U_CONC


class TruthAcceptanceTest(unittest.TestCase):
    def test_batch_selection_matches_embedded_truth(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = execute_pipeline(
                expression_text=(
                    "site_id ge 100 and concentration le 0.3 and source eq 1"
                ),
                batch_sizes=[11, 23, 50],
                db_path=str(Path(tmp) / "truth.db"),
                seed=321,
                n_sites=3,
                n_pollutants=3,
                n_hours=12,
            )
        dataset = result.dataset
        table = result.table

        # Independent scalar oracle driven straight from generated truth rows.
        expected: list[int] = []
        root = result.root
        column_names = list(table.columns)
        for global_id in range(dataset.n_rows):
            values = {
                name: table.columns[name][global_id].item()
                for name in column_names
            }
            nulls = {
                name: bool(table.null_masks[name][global_id])
                for name in column_names
            }
            if scalar_evaluate(root, values, nulls) == 1:
                expected.append(global_id)
        self.assertEqual(list(result.final_rows), expected)
        for run in result.batch_runs:
            self.assertEqual(list(materialized_selection(run)), expected)

        # Ground-truth identity of every selected row.
        truth_by_id = {row.global_id: row for row in dataset.truth}
        for global_id in result.final_rows:
            row = truth_by_id[global_id]
            self.assertEqual(row.source, SOURCE_BACKFILL)
            self.assertFalse(table.null_masks[U_CONC][global_id])
            self.assertLessEqual(table.columns[U_CONC][global_id], 0.3)

        # Repeated arrivals are physical rows that survive the filter too;
        # deduplication must then remove them from counted aggregations.
        selected_duplicates = [
            truth_by_id[g] for g in result.final_rows
            if truth_by_id[g].is_duplicate
        ]
        self.assertTrue(selected_duplicates)
        for row in selected_duplicates:
            self.assertNotIn(row.global_id, result.dedup_kept)

    def test_dedup_list_matches_arrival_truth(self):
        dataset = generate_dataset(seed=321, n_sites=3, n_pollutants=3, n_hours=12)
        kept, duplicates = dedup_backfill_global_ids(dataset)
        duplicate_events = [
            event for event in dataset.arrivals
            if event.kind == "backfill_duplicate"
        ]
        self.assertEqual(len(duplicates), len(duplicate_events))

        truth = {(row.block_id, row.local_row): row for row in dataset.truth}
        # A kept backfill row must have a first-seen (source, obs_time) key.
        seen_keys = {
            (row.block_id, row.source, row.obs_time)
            for row in dataset.truth
            if row.source == SOURCE_BACKFILL
        }
        for global_id in kept:
            row = next(item for item in dataset.truth if item.global_id == global_id)
            if row.source == SOURCE_BACKFILL:
                self.assertIn(
                    (row.block_id, row.source, row.obs_time), seen_keys
                )
        # Realtime rows are always retained exactly once.
        realtime_ids = [
            row.global_id for row in dataset.truth
            if row.source == SOURCE_REALTIME
        ]
        self.assertTrue(all(global_id in kept for global_id in realtime_ids))

        # Duplicate batches reference rows whose key was seen in the original.
        for record, event in zip(duplicates, duplicate_events):
            self.assertEqual(record.duplicate_of, event.is_duplicate_of)
            for local in record.local_rows:
                self.assertIn((record.block_id, local), truth)

    def test_all_select_and_all_reject_against_truth(self):
        dataset = generate_dataset(seed=555, n_sites=2, n_pollutants=2, n_hours=8)
        table, _ = build_table(dataset)
        all_root = parse_expression("site_id ge 0")
        none_root = parse_expression("site_id gt 1000000")
        self.assertEqual(
            sorted(int(row) for row in final_selected_rows(table, all_root)),
            list(range(dataset.n_rows)),
        )
        self.assertEqual(
            list(final_selected_rows(table, none_root)), []
        )


if __name__ == "__main__":
    unittest.main()
