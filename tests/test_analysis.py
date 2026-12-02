from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from mb_analysis.data import (
    dataset_from_payload,
    dataset_to_payload,
    generate_dataset,
    load_dataset,
    write_dataset,
)
from mb_analysis.engine import PlanManager, run_analysis
from mb_analysis.errors import ExprError, FoldError, RuntimeEvalError
from mb_analysis.expr import (
    ExpressionSpec,
    compile_expression,
    fold_expression,
    parse_and_check,
    walk_preorder,
)
from mb_analysis.store import ResultStore


class ExpressionTests(unittest.TestCase):
    def test_parse_annotates_types_and_null_semantics(self) -> None:
        root, referenced = parse_and_check(
            "marker.x + 2.0 >= 4.0 and video.ok",
            "E1",
            {
                "marker.x": "float64",
                "video.ok": "bool",
            },
        )
        self.assertEqual(referenced, {"marker.x": "float64", "video.ok": "bool"})
        self.assertEqual(root.dtype, "bool")
        compare = root.children[0]
        self.assertEqual(compare.null_semantics, "reject_null")
        self.assertEqual(compare.children[0].null_semantics, "propagate")
        self.assertTrue(compare.children[0].children[1].const)

    def test_unknown_column_has_node_and_position(self) -> None:
        with self.assertRaises(ExprError) as caught:
            parse_and_check("marker.missing + 1.0", "E1", {"marker.x": "float64"})
        error = caught.exception
        self.assertEqual(error.code, "E_EXPR")
        self.assertIsNotNone(error.node_id)
        self.assertEqual(error.position, 0)

    def test_type_mismatch_has_node_and_position(self) -> None:
        with self.assertRaises(ExprError) as caught:
            parse_and_check(
                "marker.x and video.ok",
                "E1",
                {"marker.x": "float64", "video.ok": "bool"},
            )
        self.assertEqual(caught.exception.code, "E_EXPR")
        self.assertIsNotNone(caught.exception.node_id)

    def test_unclosed_parenthesis_has_opening_position(self) -> None:
        with self.assertRaises(ExprError) as caught:
            parse_and_check("(marker.x + 1.0", "E1", {"marker.x": "float64"})
        self.assertEqual(caught.exception.code, "E_EXPR")
        self.assertEqual(caught.exception.position, 0)
        self.assertEqual(caught.exception.extra["opening_position"], 0)

    def test_maximal_constant_folding_and_records(self) -> None:
        spec = ExpressionSpec(
            "E1",
            "marker.x * (1.0 + 2.0) + (4.0 * 5.0)",
        )
        compiled = compile_expression(spec, {"marker.x": "float64"})
        fold = compiled.fold_result
        self.assertEqual(fold.original_node_count, 9)
        self.assertEqual(fold.folded_node_count, 5)
        self.assertEqual(fold.saved_evals_per_batch, 4)
        self.assertEqual(len(fold.fold_records), 2)
        values = sorted(record["folded_value"] for record in fold.fold_records)
        self.assertEqual(values, [3.0, 20.0])
        variables = [
            node for node in walk_preorder(fold.folded_root) if node.kind == "variable"
        ]
        self.assertEqual([node.variable for node in variables], ["marker.x"])

    def test_no_constant_expression_is_marked_no_benefit(self) -> None:
        root, _ = parse_and_check(
            "abs(marker.x) + abs(marker.y)",
            "E1",
            {"marker.x": "float64", "marker.y": "float64"},
        )
        fold = fold_expression(root, "E1")
        self.assertEqual(fold.fold_records, [])
        self.assertEqual(fold.benefit_status, "no_benefit")
        self.assertEqual(fold.benefit_reason, "no_constant_subtree")
        self.assertEqual(fold.saved_evals_per_batch, 0)

    def test_constant_division_by_zero_is_fold_error(self) -> None:
        with self.assertRaises(FoldError) as caught:
            compile_expression(
                ExpressionSpec("E1", "marker.x + (1.0 / 0.0)"),
                {"marker.x": "float64"},
            )
        self.assertEqual(caught.exception.code, "E_FOLD")
        self.assertIsNotNone(caught.exception.node_id)

    def test_constant_illegal_function_argument_is_fold_error(self) -> None:
        with self.assertRaises(FoldError):
            compile_expression(
                ExpressionSpec("E1", "marker.x + sqrt(-1.0)"),
                {"marker.x": "float64"},
            )


class PlanReuseTests(unittest.TestCase):
    def test_same_types_reuse_and_type_change_refolds(self) -> None:
        manager = PlanManager()
        spec = ExpressionSpec("E1", "marker.conf >= 0.8")
        manager.plan_for(spec, {"marker.conf": "float64"}, "b1")
        manager.plan_for(spec, {"marker.conf": "float64"}, "b2")
        manager.plan_for(spec, {"marker.conf": "int64"}, "b3")
        manager.plan_for(spec, {"marker.conf": "int64"}, "b4")
        state = manager.states["E1"]
        self.assertEqual(state.fold_count, 2)
        self.assertEqual(state.reuse_count, 2)
        self.assertEqual(state.events[2].event_type, "fold")
        self.assertIn(
            "variable_type_changed:marker.conf(float64->int64)",
            state.events[2].reason,
        )


class PipelineTests(unittest.TestCase):
    def test_dataset_digest_is_stable_across_write_and_load(self) -> None:
        dataset = generate_dataset(seed=42, batches=2, frames=8)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "data.json"
            write_dataset(dataset, path)
            loaded = load_dataset(path)
            self.assertEqual(loaded.snapshot_id, dataset.snapshot_id)
            self.assertTrue(loaded.digest_matches_embedded)

    def test_folded_and_unfolded_results_are_identical(self) -> None:
        dataset = generate_dataset(seed=7, batches=3, frames=12)
        report, _, _ = run_analysis(dataset)
        self.assertTrue(report["comparison"]["consistent"])
        self.assertEqual(report["comparison"]["checked_pairs"], 18)
        self.assertLess(
            report["totals"]["folded_eval_count"],
            report["totals"]["unfolded_eval_count"],
        )
        for expression in report["expressions"]:
            self.assertEqual(expression["fold_count"], 1)
            self.assertEqual(expression["reuse_count"], 2)

    def test_null_comparison_reports_batch_and_node(self) -> None:
        payload = dataset_to_payload(generate_dataset(seed=7, batches=2, frames=8))
        payload["expressions"] = [
            {"id": "E_NULL", "text": "marker.head_z >= 1.0"}
        ]
        dataset = dataset_from_payload(payload)
        with self.assertRaises(RuntimeEvalError) as caught:
            run_analysis(dataset)
        self.assertEqual(caught.exception.code, "E_RUNTIME")
        self.assertEqual(caught.exception.batch_id, "batch_0001")
        self.assertIsNotNone(caught.exception.node_id)

    def test_persistence_is_idempotent_and_queryable(self) -> None:
        dataset = generate_dataset(seed=11, batches=2, frames=10)
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "analysis.db"
            report1, _, _ = run_analysis(dataset, db_path=str(db_path))
            report2, _, _ = run_analysis(dataset, db_path=str(db_path))
            self.assertTrue(report1["database"]["inserted"])
            self.assertFalse(report2["database"]["inserted"])
            with sqlite3.connect(db_path) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0],
                    1,
                )
                expression_count = len(dataset.expressions)
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM expression_ledger"
                    ).fetchone()[0],
                    expression_count,
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT COUNT(*) FROM comparisons"
                    ).fetchone()[0],
                    expression_count * len(dataset.batches),
                )
            store = ResultStore(db_path)
            try:
                query = store.query(
                    expression_id="E_KNEE_VELOCITY",
                    batch_id="batch_0002",
                )
            finally:
                store.close()
            expression = query["expressions"][0]
            self.assertEqual(expression["expression_id"], "E_KNEE_VELOCITY")
            self.assertEqual(expression["ledger"]["fold_count"], 1)
            self.assertEqual(expression["ledger"]["reuse_count"], 1)
            self.assertEqual(len(expression["fold_records"]), 2)
            self.assertEqual(len(expression["results"]), 2)
            self.assertEqual(len(query["comparisons"]), 1)


if __name__ == "__main__":
    unittest.main()
