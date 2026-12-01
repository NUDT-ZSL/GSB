from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from component_retrieval.dataset import generate_dataset
from component_retrieval.evaluation import dcg_at_k, evaluate_comparison, ndcg_at_k
from component_retrieval.service import RetrievalService


class ServiceIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_directory = tempfile.TemporaryDirectory()
        cls.data_root = Path(cls.temp_directory.name) / "data"
        generate_dataset(cls.data_root, per_type=20)
        cls.service = RetrievalService.from_files(
            cls.data_root / "components.jsonl", cls.data_root
        )
        cls.queries = json.loads(
            (cls.data_root / "queries.json").read_text(encoding="utf-8")
        )["queries"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_directory.cleanup()

    def query(self, query_id: str) -> dict:
        return copy.deepcopy(
            next(item for item in self.queries if item["query_id"] == query_id)
        )

    def test_ingestion_skips_invalid_components_with_codes(self) -> None:
        self.assertEqual(len(self.service.components), 240)
        codes = {error["code"] for error in self.service.ingestion_errors}
        self.assertEqual(codes, {"E_COMPONENT_INVALID", "E_EMPTY_LAYOUT"})
        self.assertNotIn("invalid_missing_name", self.service.by_id)
        self.assertNotIn("invalid_empty_layout", self.service.by_id)

    def test_result_contains_route_evidence_and_score_decomposition(self) -> None:
        response = self.service.search(self.query("q01_text_card"))
        self.assertTrue(response["ok"])
        self.assertGreater(len(response["results"]), 0)
        self.assertGreater(response["recall"]["duplicate_contributions_merged"], 0)
        top = response["results"][0]
        for feature in (
            "text_match",
            "visual_similarity",
            "layout_similarity",
            "constraint_satisfaction",
            "popularity",
        ):
            self.assertIn(feature, top["score_decomposition"])
            self.assertIn("raw", top["score_decomposition"][feature])
            self.assertIn("weighted", top["score_decomposition"][feature])
        self.assertIn("routes", top["evidence"])
        for route in ("text", "vision", "layout"):
            self.assertIn("participated", top["evidence"]["routes"][route])

    def test_cutoff_is_scale_related_and_visible(self) -> None:
        response = self.service.search(self.query("q01_text_card"))
        for route in ("text", "vision", "layout"):
            cutoff = response["recall"]["per_route"][route]["cutoff"]
            self.assertEqual(cutoff["library_size"], 240)
            self.assertIn("formula", cutoff)
            self.assertGreaterEqual(cutoff["result"], 8)

    def test_conflict_forces_explainable_degraded_path(self) -> None:
        response = self.service.search(self.query("q06_conflict"))
        self.assertTrue(response["ok"])
        self.assertEqual(
            response["ranking"]["fallback_path"],
            "degraded_conflict_text_authoritative",
        )
        self.assertEqual(response["ranking"]["weights"]["visual_similarity"], 0.0)
        conflicts = {item["field"]: item for item in response["warnings"]}
        self.assertEqual(conflicts["primary_color"]["text_value"], "red")
        self.assertEqual(
            conflicts["primary_color"][
                "preserved_overridden_screenshot_constraint"
            ],
            "blue",
        )
        self.assertEqual(response["results"][0]["component_id"], "cmp_card_10")

    def test_vision_disabled_does_not_break_reranking(self) -> None:
        response = self.service.search(self.query("q07_vision_disabled"))
        self.assertTrue(response["ok"])
        self.assertEqual(
            response["ranking"]["fallback_path"],
            "degraded_vision_explicitly_disabled",
        )
        self.assertFalse(response["recall"]["per_route"]["vision"]["enabled"])
        self.assertEqual(
            response["ranking"]["weights"]["visual_similarity"], 0.0
        )
        self.assertGreater(len(response["results"]), 0)

    def test_batch_continues_after_input_errors(self) -> None:
        batch = self.service.search_batch(self.queries)
        self.assertEqual(batch["result_count"], len(self.queries))
        self.assertEqual(batch["success_count"], 17)
        self.assertEqual(batch["error_count"], 5)
        codes = [error["code"] for error in batch["errors"]]
        self.assertEqual(
            codes,
            [
                "E_EMPTY_QUERY",
                "E_SCREENSHOT_NOT_FOUND",
                "E_SCREENSHOT_DECODE",
                "E_QUERY_INVALID",
                "E_QUERY_INVALID",
            ],
        )

    def test_ndcg_orders_grades_correctly(self) -> None:
        relevance = {"a": 3, "b": 2, "c": 0}
        self.assertAlmostEqual(ndcg_at_k(["a", "b", "c"], relevance, 3), 1.0)
        self.assertLess(ndcg_at_k(["c", "b", "a"], relevance, 3), 0.8)
        self.assertGreater(dcg_at_k(["a", "b"], relevance, 2), 0)

    def test_evaluation_compares_fusion_with_text_only(self) -> None:
        report = evaluate_comparison(self.service, self.queries, k=10)
        self.assertEqual(report["fusion"]["input_query_count"], 22)
        self.assertEqual(report["fusion"]["evaluated_query_count"], 17)
        self.assertGreater(report["fusion"]["top_k_hit_rate"], 0.9)
        self.assertGreater(report["fusion"]["mean_ndcg"], 0.85)
        self.assertGreater(
            report["fusion"]["top_k_hit_rate"],
            report["text_only"]["top_k_hit_rate"],
        )
        visual_row = next(
            row
            for row in report["per_query_comparison"]
            if row["query_id"] == "q04_visual_only"
        )
        self.assertTrue(visual_row["fusion_hit"])
        self.assertFalse(visual_row["text_only_hit"])


if __name__ == "__main__":
    unittest.main()
