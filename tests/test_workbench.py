import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from press_timeline import GRAPH_FORMAT
from press_timeline.errors import SchemaCompatibilityError
from press_timeline.input_loader import load_ocr_blocks, load_issues
from press_timeline.persistence import load_relation_graph, replay_graph_file
from press_timeline.pipeline import run_workbench
from press_timeline.time_parser import (
    ReadingText,
    detect_time_mentions,
    normalize_mention,
    split_sentences,
)

ROOT = Path(__file__).resolve().parents[1]
OCR = ROOT / "data" / "input" / "ocr_newspaper.txt"
ISSUES = ROOT / "data" / "input" / "issues.csv"
GOLD = ROOT / "data" / "input" / "event_time_gold.json"

ANCHOR_1937_03_13 = {
    "status": "ok",
    "issue_id": "MGSB-1937-0313",
    "publish_date": "1937-03-13",
}


class DateNormalizationTests(unittest.TestCase):
    def test_republic_full_date_and_closed_interval(self):
        mention = {
            "pattern_id": "absolute_full_date",
            "surface": "民国二十六年三月十二日午后",
            "groups": {
                "era": "民国",
                "year": "二十六",
                "month": "三",
                "day": "十二",
                "period": "午后",
            },
        }
        result = normalize_mention(mention, ANCHOR_1937_03_13)
        self.assertEqual(result["conversion_status"], "converted")
        self.assertEqual(result["date_start"], "1937-03-12")
        self.assertEqual(result["date_end"], "1937-03-12")
        self.assertIn("闭区间", result["interval_boundary_rule"])
        self.assertEqual(result["anchor_publish_date"], "1937-03-13")
        self.assertEqual(result["time_qualifier"], "午后")

    def test_this_month_third_is_closed_day_interval(self):
        mention = {
            "pattern_id": "relative_month",
            "surface": "本月初三",
            "groups": {"month_rel": "本月", "day": "初三"},
        }
        result = normalize_mention(mention, ANCHOR_1937_03_13)
        self.assertEqual(result["date_start"], "1937-03-03")
        self.assertEqual(result["date_end"], "1937-03-03")
        self.assertEqual(result["granularity"], "day")
        self.assertIn("目标月", result["interval_boundary_rule"])

    def test_last_year_and_last_month_visible_terms(self):
        old_year = normalize_mention(
            {"pattern_id": "relative_year", "surface": "客岁", "groups": {"year_rel": "客岁"}},
            ANCHOR_1937_03_13,
        )
        self.assertEqual((old_year["date_start"], old_year["date_end"]), ("1936-01-01", "1936-12-31"))

        previous_full_moon = normalize_mention(
            {
                "pattern_id": "relative_month",
                "surface": "上月既望",
                "groups": {"month_rel": "上月", "day": "既望"},
            },
            {"status": "ok", "issue_id": "X", "publish_date": "1937-03-20"},
        )
        self.assertEqual((previous_full_moon["date_start"], previous_full_moon["date_end"]), ("1937-02-16", "1937-02-16"))

    def test_missing_anchor_is_unconverted_with_reason(self):
        result = normalize_mention(
            {"pattern_id": "relative_day", "surface": "昨日午后", "groups": {"base": "昨日", "period": "午后"}},
            {"status": "missing_issue", "issue_id": "MGSB-1937-0219", "reason": "期号未登记"},
        )
        self.assertEqual(result["conversion_status"], "unconverted")
        self.assertIsNone(result["date_start"])
        self.assertIn("期号未登记", result["conversion_reason"])


class OcrCoordinateTests(unittest.TestCase):
    def test_annotated_blocks_and_raw_offset_mapping(self):
        blocks = load_ocr_blocks(OCR)
        self.assertEqual(len(blocks), 11)
        block = next(item for item in blocks if item["block_id"] == "N127-A1")
        reading = ReadingText.from_raw(block["text"])
        sentences = split_sentences(reading.text)
        mentions = detect_time_mentions(block, reading, sentences)
        surfaces = [mention["surface"] for mention in mentions]
        self.assertIn("本月初三", surfaces)
        self.assertIn("民国二十六年三月十二日午后", surfaces)
        for mention in mentions:
            raw_span = block["text"][mention["raw_start"]:mention["raw_end"]]
            self.assertEqual(raw_span, mention["surface"])
        self.assertEqual(block["header_line"], 4)

    def test_issue_table_loads_layout_anchor(self):
        issues = load_issues(ISSUES)
        self.assertIn("LAYOUT-127-A2", issues["by_layout"])
        self.assertEqual(issues["by_issue"]["MGSB-1937-0313"][0]["publish_date"], "1937-03-13")


class EndToEndWorkbenchTests(unittest.TestCase):
    def test_sample_gold_replay_and_determinism(self):
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            first = run_workbench(OCR, ISSUES, GOLD, first_dir, tolerance_days=0)
            second = run_workbench(OCR, ISSUES, GOLD, second_dir, tolerance_days=0)

            evaluation = first["evaluation"]
            self.assertEqual(evaluation["time_recognition"]["precision"], 1.0)
            self.assertEqual(evaluation["time_recognition"]["recall"], 1.0)
            self.assertEqual(evaluation["normalization"]["date_accuracy"], 1.0)
            self.assertEqual(evaluation["merge_judgement"]["accuracy"], 1.0)
            self.assertEqual(evaluation["detection_failures"], [])
            self.assertEqual(evaluation["normalization_failures"], [])
            self.assertEqual(evaluation["merge_errors"], [])

            graph_path = Path(first_dir) / "relation_graph.json"
            graph = load_relation_graph(graph_path)
            self.assertEqual(graph["schema_version"], "1.0")
            self.assertTrue(first["replay_check"]["roundtrip_exact"])
            replay = replay_graph_file(graph_path, write_check=False)
            self.assertTrue(replay["validated"])

            time_by_id = {record["time_id"]: record for record in first["time_records"]}
            shared_anchor_events = time_by_id["TIME-0003"]["bound_event_ids"]
            self.assertGreaterEqual(len(shared_anchor_events), 3)

            clusters = json.loads((Path(first_dir) / "report_merge_clusters.json").read_text(encoding="utf-8"))["clusters"]
            cluster_blocks = [cluster["report_block_ids"] for cluster in clusters]
            self.assertIn(["N127-A2", "N128-B1", "N134-C1"], cluster_blocks)
            self.assertIn(["N127-A1", "N128-B2"], cluster_blocks)
            self.assertIn(["N128-B3", "N134-C3"], cluster_blocks)

            ambiguous = json.loads((Path(first_dir) / "ambiguous_reports.json").read_text(encoding="utf-8"))["pairs"]
            self.assertEqual(len(ambiguous), 1)
            self.assertEqual(ambiguous[0]["decision"], "ambiguous")
            self.assertIn("1936-01-01", " ".join(ambiguous[0]["conflict_points"]))

            required = [
                "time_normalization.json", "time_normalization.csv", "events.json", "events.csv",
                "relation_graph.json", "relation_graph.dot", "relation_graph.md",
                "merge_decisions.json", "self_check_report.json", "self_check_report.md",
                "unresolved_time_expressions.json", "ambiguous_reports.json",
                "excluded_blocks.csv", "news_blocks.csv", "run_manifest.json", "replay_check.json",
            ]
            for filename in required:
                self.assertTrue((Path(first_dir) / filename).exists(), filename)

            first_graph_bytes = (Path(first_dir) / "relation_graph.json").read_bytes()
            second_graph_bytes = (Path(second_dir) / "relation_graph.json").read_bytes()
            self.assertEqual(first_graph_bytes, second_graph_bytes)

            cli_result = subprocess.run(
                [sys.executable, "-m", "press_timeline", "replay", str(graph_path), "--no-write-check"],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(cli_result.returncode, 0, cli_result.stderr)
            self.assertIn('"validated": true', cli_result.stdout)

    def test_old_graph_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            old_graph = Path(temp_dir) / "old_graph.json"
            old_graph.write_text(
                json.dumps({"format": GRAPH_FORMAT, "schema_version": "0.9", "nodes": []}),
                encoding="utf-8",
            )
            with self.assertRaises(SchemaCompatibilityError):
                load_relation_graph(old_graph)

            future_graph = Path(temp_dir) / "future_graph.json"
            future_graph.write_text(
                json.dumps({"format": GRAPH_FORMAT, "schema_version": "9.9", "nodes": []}),
                encoding="utf-8",
            )
            with self.assertRaises(SchemaCompatibilityError):
                load_relation_graph(future_graph)


if __name__ == "__main__":
    unittest.main()
