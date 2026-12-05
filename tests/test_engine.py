import unittest

import numpy as np

from aqcolumn.engine import (
    TRI_FALSE,
    TRI_NULL,
    TRI_TRUE,
    Table,
    evaluate_tri,
    final_selected_rows,
    plan_cascade,
    row_by_row_selected,
    run_cascade,
    scalar_evaluate,
)
from aqcolumn.expression import parse_expression
from aqcolumn.generator import generate_dataset
from aqcolumn.pipeline import build_table
from aqcolumn.schema import U_CONC


def _small_table(null_dense: bool = False) -> tuple[Table, object]:
    dataset = generate_dataset(
        seed=42, n_sites=2, n_pollutants=2, n_hours=10, null_dense=null_dense
    )
    table, _ = build_table(dataset)
    return table, dataset


class ThreeValuedLogicTest(unittest.TestCase):
    def test_null_concentration_goes_to_null_not_true_or_false(self):
        table, _ = _small_table(null_dense=True)
        node = parse_expression("concentration le 0.2")
        tri = evaluate_tri(node, table)
        null_rows = table.null_masks[U_CONC]
        self.assertTrue(np.all(tri[null_rows] == TRI_NULL))
        self.assertTrue(np.all(tri[~null_rows] != TRI_NULL))
        self.assertGreater(int(np.count_nonzero(null_rows)), 0)

    def test_scalar_and_or_not_truth_tables(self):
        and_node = parse_expression('{"op": "and", "nodes": ['
                                    '{"col": "site_id", "op": "gt", "value": 0},'
                                    '{"col": "concentration", "op": "gt",'
                                    ' "value": 0}]}')
        or_node = parse_expression('{"op": "or", "nodes": ['
                                   '{"col": "site_id", "op": "gt", "value": 0},'
                                   '{"col": "concentration", "op": "gt",'
                                   ' "value": 0}]}')
        not_node = parse_expression('{"op": "not", "node":'
                                   ' {"col": "site_id", "op": "gt",'
                                   ' "value": 0}}')
        values = {"site_id": 100, "concentration": 0.2}
        truth_table = [
            # both null -> AND NULL, OR NULL, NOT NULL
            ({"site_id": True, "concentration": True},
             TRI_NULL, TRI_NULL, TRI_NULL),
            # site true, conc null -> AND NULL, OR true, NOT false
            ({"site_id": False, "concentration": True},
             TRI_NULL, TRI_TRUE, TRI_FALSE),
            # site null, conc true -> AND NULL, OR true, NOT NULL
            ({"site_id": True, "concentration": False},
             TRI_NULL, TRI_TRUE, TRI_NULL),
            # both present and true -> AND true, OR true
            ({"site_id": False, "concentration": False},
             TRI_TRUE, TRI_TRUE, TRI_FALSE),
        ]
        for nulls, and_expected, or_expected, not_expected in truth_table:
            self.assertEqual(scalar_evaluate(and_node, values, nulls), and_expected)
            self.assertEqual(scalar_evaluate(or_node, values, nulls), or_expected)
            self.assertEqual(
                scalar_evaluate(not_node, values, nulls), not_expected
            )

    def test_null_elimination_count_reported_per_level(self):
        table, _ = _small_table(null_dense=True)
        root = parse_expression("concentration ge 0.01 and source eq 1")
        planned = plan_cascade(root, table)
        levels = run_cascade(table, planned)
        null_levels = [level for level in levels if level.null_eliminated]
        self.assertTrue(null_levels)
        total_nulls = sum(level.null_eliminated for level in levels)
        self.assertEqual(
            total_nulls,
            int(np.count_nonzero(table.null_masks[U_CONC])),
        )


class CascadeTest(unittest.TestCase):
    def test_selectivity_ordered_high_to_low(self):
        table, _ = _small_table()
        root = parse_expression(
            '{"op": "and", "nodes": ['
            '{"col": "source", "op": "eq", "value": 1},'
            '{"col": "site_id", "op": "eq", "value": 100},'
            '{"col": "concentration", "op": "gt", "value": 0.5}]}'
        )
        planned = plan_cascade(root, table)
        estimates = [level.estimated_selectivity for level in planned]
        self.assertEqual(estimates, sorted(estimates, reverse=True))

    def test_cascade_matches_vectorized_and_rowwise(self):
        table, _ = _small_table()
        root = parse_expression(
            "site_id ge 100 and concentration le 0.3 and source eq 1"
        )
        planned = plan_cascade(root, table)
        levels = run_cascade(table, planned)
        cascade_rows = np.asarray(levels[-1].selected_global_rows, dtype=np.int64)
        vector_rows = final_selected_rows(table, root)
        rowwise_rows = row_by_row_selected(table, root)
        np.testing.assert_array_equal(np.sort(cascade_rows), np.sort(vector_rows))
        np.testing.assert_array_equal(np.sort(vector_rows), np.sort(rowwise_rows))

    def test_each_level_only_evaluates_surviving_rows(self):
        table, _ = _small_table()
        root = parse_expression(
            "site_id ge 100 and concentration lt 0.4 and source eq 0"
        )
        planned = plan_cascade(root, table)
        levels = run_cascade(table, planned)
        for previous, current in zip(levels, levels[1:]):
            self.assertEqual(current.evaluated_rows, previous.selected_rows)
            self.assertLessEqual(current.selected_rows, current.evaluated_rows)

    def test_or_and_not_trees_evaluate_consistently(self):
        table, _ = _small_table(null_dense=True)
        root = parse_expression(
            '{"op": "or", "nodes": ['
            '{"col": "source", "op": "eq", "value": 0},'
            '{"op": "not", "node":'
            ' {"col": "concentration", "op": "gt", "value": 0.4}}]}'
        )
        vector_rows = final_selected_rows(table, root)
        rowwise_rows = row_by_row_selected(table, root)
        np.testing.assert_array_equal(np.sort(vector_rows), np.sort(rowwise_rows))


if __name__ == "__main__":
    unittest.main()
