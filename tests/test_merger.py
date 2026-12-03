from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from lecture_merge.alignment import compare_paragraphs
from lecture_merge.data import load_dataset
from lecture_merge.evaluate import evaluate_dataset
from lecture_merge.formula import analyze_formula
from lecture_merge.lineage import build_lineage
from lecture_merge.merge import merge_lecture
from lecture_merge.storage import (
    open_database,
    persist_run,
    query_assignment_history,
    query_paragraph,
    query_stats,
)
from lecture_merge.text import split_steps, tokenize_text


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


class FormulaNormalizationTests(unittest.TestCase):
    def test_fraction_and_negative_exponent_share_signature(self):
        forms = [
            r"\frac{x}{y}",
            r"x y^{-1}",
            r"y^{-1}x",
            r"\dfrac{x}{y}",
        ]
        results = [analyze_formula(form) for form in forms]
        self.assertEqual({item.signature for item in results}, {results[0].signature})
        self.assertEqual(
            {item.independent_signature for item in results},
            {results[0].independent_signature},
        )
        self.assertEqual(results[0].normalized, "x/y")

    def test_root_and_fractional_exponent_share_signature(self):
        forms = [r"\sqrt{x+1}", r"(x+1)^{1/2}", r"(x+1)^{\frac{1}{2}}"]
        results = [analyze_formula(form) for form in forms]
        self.assertEqual({item.signature for item in results}, {results[0].signature})
        self.assertEqual(
            {item.independent_signature for item in results},
            {results[0].independent_signature},
        )

    def test_function_case_and_spacing_are_normalized(self):
        forms = [r"\sin x", r"Sin (x)", r"\operatorname{SIN}(x)"]
        results = [analyze_formula(form) for form in forms]
        self.assertEqual({item.signature for item in results}, {results[0].signature})
        self.assertEqual(results[0].normalized, "sin(x)")

    def test_display_math_wrapper_and_implicit_product(self):
        display = analyze_formula(r"$$\frac{x}{y}$$")
        inline = analyze_formula(r"\frac{x}{y}")
        self.assertEqual(display.signature, inline.signature)
        product = analyze_formula("xy")
        explicit = analyze_formula("x*y")
        self.assertEqual(product.signature, explicit.signature)

    def test_different_structure_and_numbers_are_distinguishable(self):
        square_sum = analyze_formula(r"(x+y)^2")
        sum_squares = analyze_formula(r"x^2+y^2")
        self.assertNotEqual(square_sum.signature, sum_squares.signature)
        left = analyze_formula("x=1")
        right = analyze_formula("x=2")
        self.assertNotEqual(left.signature, right.signature)
        self.assertEqual(left.shape_signature, right.shape_signature)

    def test_unknown_symbol_and_empty_formula_are_visible(self):
        unknown = analyze_formula(r"\unknown{x}")
        self.assertEqual(unknown.parse_status, "warning")
        self.assertIn("unknown_symbol", {item["type"] for item in unknown.anomalies})
        empty = analyze_formula("")
        self.assertEqual(empty.parse_status, "empty")
        self.assertIn("empty_formula", {item["type"] for item in empty.anomalies})


class TokenizationAndAlignmentTests(unittest.TestCase):
    def test_tokenization_keeps_order_words_and_numbers(self):
        tokens, anomalies = tokenize_text("先移项，再开方，得到 x+1=0。")
        self.assertFalse(anomalies)
        self.assertIn("先", tokens)
        self.assertIn("移项", tokens)
        self.assertIn("再", tokens)
        self.assertIn("开方", tokens)
        self.assertIn("x", tokens)

    def test_reordered_steps_expose_position_mapping(self):
        dataset = load_dataset(DATA)
        paragraphs = dataset.lectures[0].paragraph_by_id()
        comparison = compare_paragraphs(paragraphs["v1-p03"], paragraphs["v2-p04"])
        self.assertTrue(comparison.step_alignment.reordered)
        self.assertLess(comparison.order_score, 1.0)
        matches = {
            (match.left_index, match.right_index)
            for match in comparison.step_alignment.matches
        }
        self.assertTrue(any(left > right for left, right in matches))


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dataset = load_dataset(DATA)
        cls.results = [merge_lecture(lecture) for lecture in cls.dataset.lectures]
        cls.lineages = [
            build_lineage(result.lecture, result) for result in cls.results
        ]

    def test_annotations_pass(self):
        evaluation = evaluate_dataset(self.dataset, self.results)
        self.assertTrue(evaluation["passed"])
        check = evaluation["lecture_checks"][0]
        self.assertGreaterEqual(check["grouping"]["pair_f1"], 0.95)
        self.assertGreaterEqual(check["variation"]["accuracy"], 0.95)
        self.assertGreaterEqual(
            evaluation["signature_checks"][0]["agreement_rate"], 0.99
        )

    def test_conflict_is_not_merged_and_lineage_marks_it(self):
        group_of = {
            member.paragraph_id: group
            for group in self.results[0].groups
            for member in group.members
        }
        self.assertNotEqual(
            group_of["v2-p06"].group_id, group_of["v3-p06"].group_id
        )
        self.assertEqual(group_of["v3-p06"].difference_type, "conflict")
        edge = next(
            item for item in self.lineages[0].edges
            if item.group_id == group_of["v3-p06"].group_id
            and item.from_version == "v2"
            and item.to_version == "v3"
        )
        self.assertEqual(edge.transition_type, "conflict")

    def test_repeated_build_supersedes_old_assignment(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "merge.db"
            connection = open_database(db_path, replace=True)
            first = persist_run(
                connection,
                dataset=self.dataset,
                merge_results=self.results,
                lineages=self.lineages,
                merge_threshold=0.50,
                support_floor=0.28,
                input_path=str(DATA),
            )
            second = persist_run(
                connection,
                dataset=self.dataset,
                merge_results=self.results,
                lineages=self.lineages,
                merge_threshold=0.50,
                support_floor=0.28,
                input_path=str(DATA),
            )
            current = query_paragraph(connection, "v3-p06")
            self.assertEqual(current["run_id"], second["run_id"])
            self.assertEqual(
                current["assignment_history_current"]["assignment_version"], 2
            )
            history = query_assignment_history(connection, "v3-p06")
            self.assertEqual(len(history["assignments"]), 2)
            old = history["assignments"][0]
            new = history["assignments"][1]
            self.assertEqual(old["run_id"], first["run_id"])
            self.assertEqual(old["is_active"], 0)
            self.assertEqual(old["superseded_by_run_id"], second["run_id"])
            self.assertEqual(new["is_active"], 1)
            stats = query_stats(connection)
            self.assertEqual(stats["run_id"], second["run_id"])
            self.assertIn("conflict", stats["group_difference_counts"])
            self.assertIn("empty_formula", stats["anomaly_counts"])
            self.assertIn("unknown_symbol", stats["anomaly_counts"])
            self.assertIn("unaligned_step", stats["anomaly_counts"])
            connection.close()


if __name__ == "__main__":
    unittest.main()
