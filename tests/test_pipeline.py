from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from paper_extract.config import Config
from paper_extract.evaluation import evaluate
from paper_extract.io_utils import discover_documents
from paper_extract.pipeline import run_batch


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_ROOT = PROJECT_ROOT / "samples" / "demo_paper"


class PipelineIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.output_dir = Path(cls.temp_dir.name) / "output"
        documents = discover_documents(SAMPLE_ROOT)
        cls.outputs = run_batch(documents, Config(), output_dir=cls.output_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_batch_has_no_business_errors(self) -> None:
        self.assertEqual(self.outputs.errors, [])
        self.assertEqual(self.outputs.summary["pages_processed"], 9)
        self.assertEqual(self.outputs.summary["table_instances"], 5)
        self.assertEqual(self.outputs.summary["logical_tables"], 3)

    def test_merged_cell_structure(self) -> None:
        page_one = next(
            document
            for document in self.outputs.cells["documents"]
            if document["logical_page_id"] == "page_001"
        )
        table = page_one["tables"][0]
        self.assertEqual((table["n_rows"], table["n_cols"]), (10, 4))
        self.assertEqual(table["header_rows"], 3)
        self.assertEqual(table["structure_method"], "inferred")
        self.assertGreaterEqual(table["inferred_line_count"], 1)
        spans = {
            (cell["row"], cell["col"]): (cell["rowspan"], cell["colspan"])
            for cell in table["cells"]
        }
        self.assertEqual(spans[(0, 0)], (1, 4))
        self.assertEqual(spans[(1, 0)], (1, 2))
        self.assertEqual(spans[(3, 0)], (2, 1))

    def test_continuation_merges_only_consistent_header(self) -> None:
        tables = self.outputs.merged_tables["logical_tables"]
        table_one = next(table for table in tables if table["label"] == "1")
        table_two = [table for table in tables if table["label"] == "2"]
        self.assertEqual(table_one["page_ids"], ["page_001", "page_002", "page_003"])
        self.assertEqual(len(table_one["segments"]), 3)
        self.assertEqual(table_one["header_rows"], 3)
        self.assertEqual(len(table_two), 2)
        accepted = [
            decision
            for decision in self.outputs.merged_tables["continuation_decisions"]
            if decision["accepted"]
        ]
        self.assertEqual(len(accepted), 2)
        self.assertTrue(
            all(decision["header_similarity"] >= 0.72 for decision in accepted)
        )

    def test_cross_column_and_rowspan_cells_are_not_repeated(self) -> None:
        table_one = next(
            table
            for table in self.outputs.merged_tables["logical_tables"]
            if table["label"] == "1"
        )
        self.assertEqual(table_one["data"][1][0], None)
        merged = {
            (cell["logical_row"], cell["col"]): cell
            for cell in table_one["merged_data_cells"]
        }
        self.assertEqual(merged[(0, 0)]["text"], "Group A")
        self.assertEqual(merged[(0, 0)]["rowspan"], 2)

    def test_citation_links_are_traceable(self) -> None:
        report = self.outputs.citation_report["papers"][0]
        labels = {link["display_label"] for link in report["links"]}
        self.assertTrue({"Figure 1", "Figure 2", "Figure 3", "Table 1", "Table 2"} <= labels)
        figure_one = next(link for link in report["links"] if link["display_label"] == "Figure 1")
        self.assertEqual(len(figure_one["references"]), 2)
        for reference in figure_one["references"]:
            self.assertTrue(reference["bbox"])
            self.assertTrue(reference["page_id"])

    def test_compression_outputs_are_stable(self) -> None:
        self.assertTrue(self.outputs.quality_consistency["all_consistent"])
        for paper in self.outputs.quality_consistency["papers"]:
            self.assertTrue(paper["stable"])
            self.assertEqual({variant["quality"] for variant in paper["variants"]}, {"q45", "q85"})

    def test_acceptance_metrics(self) -> None:
        report = evaluate(SAMPLE_ROOT / "ground_truth.json", self.output_dir)
        self.assertTrue(report["passed"])
        self.assertGreaterEqual(report["regions"]["mean_iou"], 0.95)
        self.assertEqual(report["table_structure"]["accuracy"], 1.0)
        self.assertEqual(report["continuation_merge"]["f1"], 1.0)
        self.assertTrue(report["quality_consistency"]["all_consistent"])

    def test_structured_files_are_written(self) -> None:
        for filename in (
            "regions.json",
            "cells.json",
            "merged_tables.json",
            "citation_report.json",
            "quality_consistency.json",
            "errors.json",
            "run_summary.json",
        ):
            path = self.output_dir / filename
            self.assertTrue(path.is_file(), filename)
            json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

