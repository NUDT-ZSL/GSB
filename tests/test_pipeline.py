import json
import os
import unittest

from heritage_inspect.attributes import NOT_STATED
from heritage_inspect.lexicons import flatten_trigger_entries
from heritage_inspect.pipeline import run_pipeline
from heritage_inspect.segmenter import resegment
from heritage_inspect.textmap import TextMap


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_DIR = os.path.join(REPO_ROOT, "samples", "batch_demo")


def run_default():
    return run_pipeline(
        sample_dir=SAMPLE_DIR,
        trigger_version="2026.1",
        component_version="2025.1",
        compare_trigger_version="2025.1",
        compare_component_version="2026.1",
    )


class SentenceSegmentationTests(unittest.TestCase):
    def test_whitespace_is_removed_but_raw_spans_kept(self):
        raw = "  檐柱ZC-08西侧下段 存在裂缝。\n该处起皮。"
        text_map, sentences = resegment(raw, "。；！？")
        self.assertNotIn(" ", text_map.norm_text)
        self.assertNotIn("\n", text_map.norm_text)
        self.assertEqual(len(sentences), 2)
        self.assertEqual(sentences[0]["raw_span"]["start"], 3)
        self.assertEqual(sentences[1]["raw_span"]["end"], len(raw))
        self.assertEqual(sentences[0]["paragraph_id"], 0)

    def test_blank_line_creates_paragraph_boundary(self):
        text_map = TextMap("甲。\n\n乙。")
        self.assertEqual([p["paragraph_id"] for p in text_map.paragraphs], [0, 1])

    def test_annotation_diff_lists_every_mismatched_sentence(self):
        result = run_default()
        report = next(
            item
            for item in result["segmentation_reports"]
            if item["record_id"] == "record_002"
        )["annotation_comparison"]
        self.assertEqual(report["recomputed_sentence_count"], 4)
        self.assertEqual(report["annotated_sentence_count"], 3)
        self.assertEqual(report["difference_count"], 4)
        self.assertTrue(
            all(item["status"] == "boundary_mismatch" for item in report["differences"])
        )


class TriggerTests(unittest.TestCase):
    def setUp(self):
        self.result = run_default()

    def test_synonym_rules_cover_nonstandard_surface_forms(self):
        surfaces = {
            event["matched_text"]
            for event in self.result["ledger"]["events"]
        }
        self.assertIn("细裂", surfaces)
        self.assertIn("起壳", surfaces)
        self.assertIn("起皮", surfaces)
        self.assertIn("返潮", surfaces)

    def test_change_spans_never_overlap_within_a_sentence(self):
        for record in self.result["record_results"]:
            grouped = {}
            for event in record["events"] + record["ambiguities"]:
                grouped.setdefault(event["sentence_order"], []).append(
                    event["change_norm_span"]
                )
            for spans in grouped.values():
                ordered = sorted(spans)
                for left, right in zip(ordered, ordered[1:]):
                    self.assertLessEqual(left[1], right[0])

    def test_trigger_entries_carry_match_source(self):
        bundle = self.result["bundle"]
        entries = flatten_trigger_entries(bundle["trigger_lexicon"])
        fine_crack = next(item for item in entries if item["surface"] == "细裂")
        self.assertEqual(fine_crack["source"], "synonym_rule")
        self.assertTrue(fine_crack["rule_id"])


class AttributeTests(unittest.TestCase):
    def setUp(self):
        self.result = run_default()
        self.events = self.result["ledger"]["events"]

    def _event(self, record_id, sentence_order):
        return next(
            event
            for event in self.events
            if event["record_id"] == record_id
            and event["sentence_order"] == sentence_order
        )

    def test_location_extent_and_degree_are_extracted_in_sentence(self):
        crack = self._event("record_001", 1)
        self.assertEqual(crack["attributes"]["位置"]["value"], "上端")
        self.assertEqual(crack["attributes"]["范围"]["value"], "长约12厘米")
        self.assertEqual(crack["attributes"]["程度"]["state"], NOT_STATED)

        damp = self._event("record_001", 3)
        self.assertEqual(damp["attributes"]["位置"]["value"], "柱脚")
        self.assertEqual(damp["attributes"]["程度"]["value"], "明显")
        self.assertEqual(damp["attributes"]["范围"]["state"], NOT_STATED)

    def test_missing_categories_are_explicitly_marked(self):
        peel = self._event("record_001", 2)
        self.assertEqual(peel["attributes"]["范围"]["state"], NOT_STATED)
        self.assertEqual(peel["attributes"]["程度"]["state"], NOT_STATED)


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.result = run_default()
        self.events = self.result["ledger"]["events"]

    def _event(self, record_id, sentence_order):
        return next(
            event
            for event in self.events
            if event["record_id"] == record_id
            and event["sentence_order"] == sentence_order
        )

    def test_subjectless_sentence_keeps_recent_component_topic(self):
        event = self._event("record_001", 1)
        self.assertEqual(event["instance_id"], "ZC-07")
        self.assertIn(0, event["attribution_basis"]["evidence_sentence_orders"])
        self.assertGreaterEqual(
            event["attribution_basis"]["topic_continuity_score"], 0.0
        )

    def test_neutral_anaphor_resolves_to_unique_topic(self):
        event = self._event("record_001", 2)
        self.assertEqual(event["instance_id"], "ZC-07")
        self.assertEqual(event["attribution_basis"]["anaphor_surface"], "此处")

    def test_typed_anaphor_filters_by_component_type(self):
        event = self._event("record_001", 3)
        self.assertEqual(event["instance_id"], "ZC-07")
        self.assertEqual(event["attribution_basis"]["anaphor_surface"], "该柱柱脚")

    def test_alternating_components_remain_distinguishable(self):
        beam_event = self._event("record_001", 5)
        wall_event = self._event("record_001", 7)
        self.assertEqual(beam_event["instance_id"], "ZF-03")
        self.assertEqual(wall_event["instance_id"], "QQ-02")

    def test_cross_paragraph_typed_anaphor_still_resolves(self):
        event = self._event("record_001", 10)
        self.assertEqual(event["instance_id"], "ZC-07")
        self.assertEqual(event["paragraph_id"], 1)

    def test_same_sentence_competition_is_never_forced(self):
        pending = self.result["ambiguity_doc"]["pending_items"]
        item = next(
            entry
            for entry in pending
            if entry["record_id"] == "record_003"
        )
        self.assertEqual(item["status"], "待定")
        self.assertEqual(
            [candidate["instance_id"] for candidate in item["candidate_components"]],
            ["ZC-07", "ZC-08"],
        )
        self.assertTrue(item["reject_reason"])
        self.assertTrue(item["adjacent_decided_events"])
        self.assertEqual(
            item["adjacent_decided_events"][0]["instance_id"], "ZF-03"
        )


class VersionAndCountTests(unittest.TestCase):
    def setUp(self):
        self.result = run_default()

    def test_ledger_header_carries_lexicon_versions(self):
        header = self.result["ledger"]["ledger_header"]
        self.assertEqual(header["trigger_lexicon_version"], "2026.1")
        self.assertEqual(header["component_lexicon_version"], "2025.1")

    def test_version_differences_are_attached_to_component_rows(self):
        rows = {
            row["instance_id"]: row
            for row in self.result["ledger"]["component_rows"]
        }
        self.assertTrue(rows["ZF-03"]["version_differences"])
        self.assertTrue(rows["ZC-07"]["version_differences"])
        difference_types = {
            item["difference_type"]
            for item in self.result["compare_result"]["differences"]
        }
        self.assertIn("classification_changed", difference_types)
        self.assertIn("ownership_and_classification_changed", difference_types)

    def test_counts_reconcile_with_event_spans(self):
        ledger = self.result["ledger"]
        for row in ledger["component_rows"]:
            recomputed = 0
            for bucket in row["counts_by_change_type"].values():
                self.assertEqual(bucket["count"], len(bucket["source_event_spans"]))
                recomputed += bucket["count"]
            self.assertEqual(recomputed, row["total_decided_count"])
        reconciliation = ledger["reconciliation"]
        self.assertTrue(reconciliation["balanced"])
        self.assertEqual(
            reconciliation["total_change_events"],
            reconciliation["counted_decided_events"]
            + reconciliation["uncounted_pending_events"],
        )
        self.assertEqual(reconciliation["uncounted_pending_events"], 1)
        self.assertEqual(reconciliation["total_change_events"], 15)
        self.assertEqual(reconciliation["counted_decided_events"], 14)

    def test_pending_events_are_excluded_from_counts(self):
        ledger = self.result["ledger"]
        counted_spans = {
            span["event_id"]
            for row in ledger["component_rows"]
            for bucket in row["counts_by_change_type"].values()
            for span in bucket["source_event_spans"]
        }
        pending_ids = {
            item["event_id"]
            for item in self.result["ambiguity_doc"]["pending_items"]
        }
        self.assertTrue(pending_ids.isdisjoint(counted_spans))


if __name__ == "__main__":
    unittest.main()
