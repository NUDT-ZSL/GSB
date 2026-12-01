"""Functional tests for parsing, recall, validation, ranking and replay."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from gearbox_retrieval import (
    diagnose_coverage,
    load_catalog,
    load_snapshot,
    load_work_orders,
    parse_query,
    process_batch,
    rank_candidates,
    validate_candidate,
)
from gearbox_retrieval.data import validate_catalog
from gearbox_retrieval.errors import QueryError, SchemaError
from gearbox_retrieval.recall import (
    appearance_recall,
    merge_recalls,
    text_recall,
)
from gearbox_retrieval.sample_generator import generate_samples
from gearbox_retrieval.service import save_batch_results, _safe_filename


ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"


class QueryParsingTests(unittest.TestCase):
    def test_alias_model_category_and_range(self) -> None:
        query = parse_query("RV-40-E 输出端盖 V2-V4 渗油，需要更换")
        self.assertEqual(query.model_code, "RV-40E")
        self.assertEqual(query.category_code, "END_COVER")
        self.assertEqual((query.version_min, query.version_max), (2.0, 4.0))
        self.assertTrue(query.version_specified)
        self.assertIn("渗油", query.keywords)

    def test_short_alias_and_open_version(self) -> None:
        query = parse_query("63E 减速机轴承端盖 V2以上，有异响")
        self.assertEqual(query.model_code, "RV-63E")
        self.assertEqual(query.category_code, "BEARING_COVER")
        self.assertEqual(query.version_min, 2.0)
        self.assertEqual(query.version_max, 999.0)

    def test_missing_model_and_category_errors(self) -> None:
        with self.assertRaises(QueryError) as missing_category:
            parse_query("RV40E减速机 V2 批，渗油严重")
        self.assertEqual(missing_category.exception.code, "E_QUERY")
        self.assertEqual(missing_category.exception.missing, ["category"])

        with self.assertRaises(QueryError) as missing_model:
            parse_query("输出端盖 V3 批，渗油")
        self.assertEqual(missing_model.exception.missing, ["model"])

    def test_no_version_is_a_shared_wildcard_condition(self) -> None:
        query = parse_query("RV40E输出端盖渗油")
        self.assertFalse(query.version_specified)
        self.assertEqual(query.version_min, 0.0)
        self.assertEqual(query.version_max, 999.0)


class SampleAndSchemaTests(unittest.TestCase):
    def test_generation_is_byte_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            generate_samples(first_dir)
            generate_samples(second_dir)
            names = (
                "catalog.json",
                "adaptation_snapshot_v1.json",
                "adaptation_snapshot_v2.json",
                "work_orders.json",
                "relevance_samples.json",
                "manifest.json",
            )
            for name in names:
                self.assertEqual(
                    (Path(first_dir) / name).read_bytes(),
                    (Path(second_dir) / name).read_bytes(),
                    name,
                )

    def test_signature_dimension_mismatch_is_e_schema(self) -> None:
        catalog = json.loads((DATA_DIR / "catalog.json").read_text(encoding="utf-8"))
        catalog["accessories"][0]["appearance"]["color_histogram"] = [0.25]
        with self.assertRaises(SchemaError) as context:
            validate_catalog(catalog)
        self.assertEqual(context.exception.code, "E_SCHEMA")
        self.assertIn("维度", context.exception.message)

    def test_dangling_relation_reference_is_e_schema(self) -> None:
        catalog = json.loads((DATA_DIR / "catalog.json").read_text(encoding="utf-8"))
        snapshot = json.loads(
            (DATA_DIR / "adaptation_snapshot_v1.json").read_text(encoding="utf-8")
        )
        snapshot["relations"][0]["accessory_id"] = "ACC-NOT-FOUND"
        with self.assertRaises(SchemaError) as context:
            from gearbox_retrieval.data import validate_snapshot

            validate_snapshot(snapshot, catalog)
        self.assertEqual(context.exception.code, "E_SCHEMA")


class RecallTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = load_catalog(DATA_DIR / "catalog.json")
        cls.snapshot = load_snapshot(
            DATA_DIR / "adaptation_snapshot_v1.json", cls.catalog
        )
        cls.orders = {
            order["order_id"]: order
            for order in load_work_orders(DATA_DIR / "work_orders.json")
        }

    def test_dual_route_merge_preserves_scores_and_ranks(self) -> None:
        order = self.orders["WO-001"]
        query = parse_query(order["description"])
        appearance = appearance_recall(order["query_appearance"], self.catalog)
        text = text_recall(query, self.catalog)
        merged = merge_recalls(appearance, text)
        entry = next(
            item for item in merged
            if item["accessory_id"] == "ACC-RV40E-EC-02"
        )
        appearance_entry = next(
            item for item in appearance
            if item["accessory_id"] == "ACC-RV40E-EC-02"
        )
        text_entry = next(
            item for item in text
            if item["accessory_id"] == "ACC-RV40E-EC-02"
        )
        self.assertTrue(entry["dual_route"])
        self.assertEqual(entry["appearance_score"], appearance_entry["score"])
        self.assertEqual(entry["text_score"], text_entry["score"])
        self.assertIn("rank_contributions", entry)
        unique_ids = {item["accessory_id"] for item in merged}
        self.assertEqual(len(unique_ids), len(merged))

    def test_adaptive_truncation_scales_with_catalog_size(self) -> None:
        from gearbox_retrieval.recall import adaptive_recall_limit

        self.assertGreaterEqual(adaptive_recall_limit(100), adaptive_recall_limit(25))
        self.assertLessEqual(adaptive_recall_limit(100), 20)


class ValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = load_catalog(DATA_DIR / "catalog.json")
        cls.snapshot = load_snapshot(
            DATA_DIR / "adaptation_snapshot_v1.json", cls.catalog
        )
        cls.accessories = {
            item["accessory_id"]: item for item in cls.catalog["accessories"]
        }

    def _validate(self, description: str, accessory_id: str) -> dict:
        query = parse_query(description)
        return validate_candidate(query, self.accessories[accessory_id], self.snapshot)

    def test_complete_chain(self) -> None:
        result = self._validate("RV40E 端盖 V2-V4", "ACC-RV40E-EC-01")
        self.assertEqual(result["chain_status"], "complete")
        self.assertTrue(result["is_complete"])
        self.assertGreater(result["coverage_margin"], 0)

    def test_model_and_category_mismatch(self) -> None:
        model_bad = self._validate("RV40E 端盖 V2", "ACC-RV63E-EC-01")
        self.assertEqual(model_bad["chain_status"], "model_mismatch")
        self.assertIn("断链[机型]", model_bad["reason"])
        self.assertTrue(model_bad["evidence"])

        category_bad = self._validate("RV40E 端盖 V2", "ACC-RV40E-BC-01")
        self.assertEqual(category_bad["chain_status"], "category_mismatch")
        self.assertIn("断链[类别]", category_bad["reason"])

    def test_version_not_covered_cites_interval(self) -> None:
        result = self._validate("RV110E 端盖 V6-V7", "ACC-RV110E-EC-01")
        self.assertEqual(result["chain_status"], "version_not_covered")
        self.assertIn("断链[版本区间]", result["reason"])
        evidence = result["evidence"][0]
        self.assertEqual(evidence["relation_id"], "REL-V1-017")
        self.assertIn("version_min", evidence)
        self.assertIn("query_version_min", evidence)

    def test_conflict_lists_every_contradictory_record(self) -> None:
        result = self._validate("RV40E 端盖 V3", "ACC-RV40E-EC-CONFLICT")
        self.assertEqual(result["chain_status"], "reference_conflict")
        ids = [item["relation_id"] for item in result["evidence"]]
        self.assertEqual(ids, ["REL-V1-033", "REL-V1-034"])
        self.assertIn("断链[版本区间冲突]", result["reason"])

    def test_missing_version_uses_wildcard_not_empty_chain(self) -> None:
        result = self._validate("RV40E输出端盖渗油", "ACC-RV40E-EC-01")
        self.assertEqual(result["chain_status"], "complete")
        self.assertFalse(result["version_restricted"])


class RankingTests(unittest.TestCase):
    def _candidate(
        self,
        accessory_id: str,
        appearance: float,
        adaptation: float,
        complete: bool,
    ) -> dict:
        return {
            "accessory_id": accessory_id,
            "recall": {"appearance_score": appearance},
            "validation": {
                "adaptation_confidence": adaptation,
                "is_complete": complete,
            },
        }

    def test_complete_layer_precedes_broken_and_ties_use_id(self) -> None:
        candidates = [
            self._candidate("B-BROKEN", 1.0, 0.2, False),
            self._candidate("B-COMPLETE", 0.4, 0.8, True),
            self._candidate("A-COMPLETE", 0.4, 0.8, True),
        ]
        ranked = rank_candidates(candidates)
        self.assertEqual(
            [item["accessory_id"] for item in ranked],
            ["A-COMPLETE", "B-COMPLETE", "B-BROKEN"],
        )
        self.assertEqual(ranked[0]["fusion"]["score"], 0.54)

    def test_demotion_attribution_to_adaptation_route(self) -> None:
        candidates = [
            self._candidate("HIGH-APPEARANCE", 1.0, 0.8, True),
            self._candidate("HIGH-ADAPTATION", 0.95, 1.0, True),
        ]
        ranked = rank_candidates(candidates)
        demoted = next(
            item for item in ranked
            if item["accessory_id"] == "HIGH-APPEARANCE"
        )
        self.assertIsNotNone(demoted["demotion"])
        self.assertEqual(demoted["demotion"]["dominant_route"], "adaptation")
        self.assertTrue(demoted["demotion"]["dropped_to_layer_end"])


class DiagnosticsAndReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog = load_catalog(DATA_DIR / "catalog.json")
        cls.snapshot_v1 = load_snapshot(
            DATA_DIR / "adaptation_snapshot_v1.json", cls.catalog
        )
        cls.snapshot_v2 = load_snapshot(
            DATA_DIR / "adaptation_snapshot_v2.json", cls.catalog
        )
        cls.orders = load_work_orders(DATA_DIR / "work_orders.json")
        cls.results_v1 = process_batch(cls.orders, cls.catalog, cls.snapshot_v1)

    def test_both_route_miss_and_all_chains_broken_diagnosis(self) -> None:
        miss = next(item for item in self.results_v1 if item["order_id"] == "WO-005")
        self.assertEqual(miss["coverage"]["status"], "both_miss")
        self.assertFalse(miss["coverage"]["appearance_hit"])
        self.assertFalse(miss["coverage"]["text_hit"])

        broken = next(item for item in self.results_v1 if item["order_id"] == "WO-003")
        self.assertEqual(broken["coverage"]["status"], "all_chains_broken")
        self.assertIn("version_not_covered", broken["coverage"]["broken_chain_categories"])
        route_ranks = broken["coverage"]["route_ranks"]
        self.assertIn("ACC-RV110E-EC-01", route_ranks)
        self.assertEqual(
            route_ranks["ACC-RV110E-EC-01"]["chain_status"],
            "version_not_covered",
        )

    def test_replay_is_field_by_field_identical(self) -> None:
        rerun = process_batch(self.orders, self.catalog, self.snapshot_v1)
        self.assertEqual(self.results_v1, rerun)

    def test_snapshot_change_does_not_mutate_old_result_binding(self) -> None:
        result_v1 = next(
            item for item in self.results_v1 if item["order_id"] == "WO-001"
        )
        result_v2 = next(
            item
            for item in process_batch([self.orders[0]], self.catalog, self.snapshot_v2)
            if item["order_id"] == "WO-001"
        )
        self.assertEqual(result_v1["snapshot_version"], "REL-2026.12.02-V1")
        self.assertEqual(result_v2["snapshot_version"], "REL-2026.12.02-V2")
        ec01_v2 = next(
            item for item in result_v2["candidates"]
            if item["accessory_id"] == "ACC-RV40E-EC-01"
        )
        self.assertEqual(ec01_v2["validation"]["chain_status"], "version_not_covered")
        evidence_v1 = next(
            item for item in result_v1["candidates"]
            if item["accessory_id"] == "ACC-RV40E-EC-01"
        )["validation"]["evidence"]
        self.assertEqual(evidence_v1[0]["snapshot_version"], "REL-2026.12.02-V1")
        self.assertEqual(evidence_v1[0]["version_min"], 0.5)
        self.assertEqual(evidence_v1[0]["version_max"], 4.5)

    def test_saved_snapshot_can_be_reviewed_after_version_change(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            save_batch_results(
                self.results_v1,
                Path(temp_dir) / "v1",
                self.snapshot_v1,
            )
            v1_file = Path(temp_dir) / "v1" / "WO-001.json"
            self.assertTrue(v1_file.exists())
            payload = json.loads(v1_file.read_text(encoding="utf-8"))
            self.assertEqual(payload["snapshot_version"], "REL-2026.12.02-V1")
            snapshot_copy = json.loads(
                (Path(temp_dir) / "v1" / "snapshot_used.json").read_text(
                    encoding="utf-8"
                )
            )
            self.assertEqual(snapshot_copy["snapshot_version"], "REL-2026.12.02-V1")
            self.assertEqual(_safe_filename("WO-001"), "WO-001")


if __name__ == "__main__":
    unittest.main()
