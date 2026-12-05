import unittest

from aqcolumn.batching import (
    STATE_ALL,
    STATE_EMPTY,
    STATE_NONE,
    materialized_selection,
    run_batches,
)
from aqcolumn.engine import final_selected_rows, plan_cascade
from aqcolumn.expression import parse_expression
from aqcolumn.generator import generate_dataset
from aqcolumn.pipeline import build_table


class BatchingTest(unittest.TestCase):
    def setUp(self):
        dataset = generate_dataset(
            seed=7, n_sites=3, n_pollutants=3, n_hours=12
        )
        self.dataset = dataset
        self.table, _ = build_table(dataset)

    def test_batch_size_is_only_explanatory_variable(self):
        root = parse_expression(
            "site_id ge 100 and concentration le 0.3 and source eq 1"
        )
        planned = plan_cascade(root, self.table)
        runs = run_batches(self.table, planned, [7, 13, 29, 64])
        expected = tuple(int(row) for row in final_selected_rows(self.table, root))
        for run in runs:
            self.assertEqual(materialized_selection(run), expected)

    def test_empty_partial_and_none_states_observed(self):
        root = parse_expression(
            "source eq 1 and concentration lt 0.001"
        )
        planned = plan_cascade(root, self.table)
        size = self._divisor()
        runs = run_batches(self.table, planned, [size])
        states = {record.state for record in runs[0].records}
        self.assertIn(STATE_EMPTY, states)
        self.assertIn(STATE_NONE, states)

    def _divisor(self) -> int:
        for candidate in (9, 12, 18, 24):
            if self.table.n_rows % candidate == 0:
                return candidate
        return self.table.n_rows

    def test_terminal_empty_batch_when_evenly_divided(self):
        root = parse_expression("site_id ge 100")
        planned = plan_cascade(root, self.table)
        size = self._divisor()
        runs = run_batches(self.table, planned, [size])
        last = runs[0].records[-1]
        self.assertEqual(last.state, STATE_EMPTY)
        self.assertEqual(last.input_rows, 0)
        self.assertEqual(last.selected_global_rows, ())

    def test_all_selected_batch(self):
        root = parse_expression("site_id ge 0")
        planned = plan_cascade(root, self.table)
        runs = run_batches(self.table, planned, [25])
        non_empty = [r for r in runs[0].records if r.state != STATE_EMPTY]
        self.assertTrue(non_empty)
        self.assertTrue(all(r.state == STATE_ALL for r in non_empty))

    def test_all_rejected_batches(self):
        root = parse_expression("site_id gt 9999")
        planned = plan_cascade(root, self.table)
        runs = run_batches(self.table, planned, [25])
        non_empty = [r for r in runs[0].records if r.state != STATE_EMPTY]
        self.assertTrue(non_empty)
        self.assertTrue(all(r.state == STATE_NONE for r in non_empty))

    def test_byte_accounting_shrinks_with_selection(self):
        root = parse_expression(
            "site_id ge 100 and concentration le 0.2 and source eq 1"
        )
        planned = plan_cascade(root, self.table)
        runs = run_batches(self.table, planned, [30])
        for record in runs[0].records:
            if record.state == STATE_EMPTY:
                self.assertEqual(record.selection_vector_bytes, 0)
                continue
            for previous, current in zip(record.levels, record.levels[1:]):
                self.assertLessEqual(
                    current.vector_bytes, previous.vector_bytes
                )


if __name__ == "__main__":
    unittest.main()
