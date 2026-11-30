from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from realestate_kg.config import load_bundle, load_text_records
from realestate_kg.pipeline import run_pipeline


BASE_DIR = Path(__file__).resolve().parents[1]


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.output_dir = Path(cls.temp_dir.name) / "output"
        cls.result = run_pipeline(BASE_DIR, cls.output_dir)
        cls.bundle = load_bundle(BASE_DIR)
        cls.entities_by_text: dict[str, list[dict]] = {}
        for entity in cls.result["entities"]:
            cls.entities_by_text.setdefault(entity.text_id, []).append(
                entity.to_dict()
            )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_required_entity_types_and_boundaries(self) -> None:
        types = {entity.type for entity in self.result["entities"]}
        self.assertTrue({"小区", "地铁站点", "学区学校", "价格", "户型"} <= types)

        t001 = self.entities_by_text["T001"]
        layout = next(
            item for item in t001 if item["type"] == "户型" and item["text"] == "两居"
        )
        self.assertEqual(layout["end"] - layout["start"], 2)
        self.assertFalse(any("89" in item["text"] for item in t001))
        self.assertFalse(any(item["type"] == "户型" and "平" in item["text"] for item in t001))

    def test_alias_normalization_and_unknown_review(self) -> None:
        communities = {
            entity.text_id: entity
            for entity in self.result["entities"]
            if entity.type == "小区"
        }
        for text_id in ("T001", "T002", "T003", "T007"):
            self.assertEqual(communities[text_id].entity_id, "CMT001")
            self.assertEqual(communities[text_id].status, "resolved")
            self.assertTrue(communities[text_id].normalization["basis"])
        self.assertEqual(
            communities["T001"].normalization["modifier_suffix"], "北区"
        )
        self.assertEqual(
            communities["T002"].normalization["method"], "dictionary_alias"
        )
        self.assertEqual(communities["T005"].status, "pending_review")
        self.assertTrue(communities["T005"].entity_id.startswith("UNK_CMT_"))

    def test_relation_endpoints_and_confidence_breakdown(self) -> None:
        for occurrence in self.result["occurrences"]:
            ids = {
                entity.entity_id
                for entity in self.result["entities"]
                if entity.text_id == occurrence.text_id
            }
            self.assertIn(occurrence.subject.entity_id, ids)
            self.assertIn(occurrence.object.entity_id, ids)

        for triple in self.result["triples"]:
            breakdown = triple["confidence_breakdown"]
            self.assertEqual(
                set(breakdown) & {
                    "dictionary_hit",
                    "template_completeness",
                    "source_support",
                },
                {"dictionary_hit", "template_completeness", "source_support"},
            )
            self.assertGreaterEqual(triple["confidence"], 0.0)
            self.assertLessEqual(triple["confidence"], 1.0)

    def test_duplicate_content_does_not_inflate_source_count(self) -> None:
        location = next(
            item
            for item in self.result["triples"]
            if item["predicate"] == "位置"
            and item["subject_id"] == "MET001"
            and item["object_id"] == "CMT001"
        )
        self.assertEqual(location["source_count"], 4)
        self.assertIn("T008", location["observed_text_ids"])
        self.assertNotIn("T008", location["source_text_ids"])
        self.assertIn("T008", location["duplicate_content_text_ids"])

    def test_conflicts_detect_school_and_total_price(self) -> None:
        conflicts = self.result["conflicts"]
        school_conflicts = [
            item for item in conflicts if item["type"] == "school_district_conflict"
        ]
        self.assertEqual(len(school_conflicts), 1)
        school_values = {
            value["object_id"] for value in school_conflicts[0]["conflicting_values"]
        }
        self.assertEqual(school_values, {"SCH001", "SCH002"})

        price_conflicts = [
            item for item in conflicts if item["type"] == "total_price_conflict"
        ]
        self.assertGreaterEqual(len(price_conflicts), 1)
        self.assertTrue(
            all(
                item["relative_difference"] > item["threshold"]
                for item in price_conflicts
            )
        )
        self.assertTrue(all(item["requires_review"] for item in conflicts))

    def test_missing_fields_use_explicit_markers(self) -> None:
        warnings = self.result["warnings"]
        by_text = {}
        for warning in warnings:
            by_text.setdefault(warning["text_id"], set()).add(warning["code"])
        self.assertEqual(
            by_text["T005"], {"MISSING_SCHOOL", "MISSING_PRICE", "UNKNOWN_COMMUNITY"}
        )
        self.assertIn("MISSING_SCHOOL", by_text["T006"])
        self.assertIn("MISSING_PRICE", by_text["T011"])
        self.assertIn("UNKNOWN_COMMUNITY", by_text["T010"])

        partial = next(
            item for item in self.result["partials"] if item["text_id"] == "T006"
        )
        self.assertEqual(partial["fields"]["学区"]["status"], "missing")
        self.assertEqual(partial["fields"]["学区"]["values"], [])
        self.assertFalse(partial["default_fill_applied"])
        self.assertIn("学区", partial["missing_fields"])

    def test_evaluation_metrics_and_annotations(self) -> None:
        evaluation = self.result["evaluation"]
        self.assertAlmostEqual(
            evaluation["overall"]["entity_recognition"]["f1"], 1.0
        )
        self.assertAlmostEqual(
            evaluation["overall"]["relation_extraction"]["f1"], 1.0
        )
        self.assertAlmostEqual(
            evaluation["alias_normalization"]["accuracy"], 1.0
        )
        self.assertTrue(
            {"位置", "隶属", "价格", "学区"} <= set(evaluation["relation_by_type"])
        )

    def test_outputs_are_byte_stable_under_input_reordering(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            reverse_dir = Path(temp_dir) / "reverse"
            shuffle_dir = Path(temp_dir) / "shuffle"
            run_pipeline(BASE_DIR, reverse_dir, order="reverse")
            run_pipeline(BASE_DIR, shuffle_dir, order="shuffle", seed=2026)
            for name in (
                "entities.json",
                "triples.json",
                "knowledge_graph.json",
                "conflicts.json",
                "warnings.json",
                "partial_extractions.json",
                "evaluation.json",
            ):
                baseline = (self.output_dir / name).read_bytes()
                self.assertEqual(baseline, (reverse_dir / name).read_bytes(), name)
                self.assertEqual(baseline, (shuffle_dir / name).read_bytes(), name)

    def test_exact_duplicate_input_line_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "texts.jsonl"
            row = {
                "text_id": "T001",
                "kind": "listing",
                "text": "阳光花园两居 89 平，总价 320 万。",
            }
            path.write_text(
                json.dumps(row, ensure_ascii=False)
                + "\n"
                + json.dumps(row, ensure_ascii=False)
                + "\n",
                encoding="utf-8",
            )
            records = load_text_records(path)
            self.assertEqual(len(records), 1)


if __name__ == "__main__":
    unittest.main()
