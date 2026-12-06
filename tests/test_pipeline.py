import json
import os
import shutil
import tempfile
import unittest

from substation_loglab import parser, pipeline, sequences, stats, templates
from substation_loglab.config import LAYOUT_DEL, LAYOUT_TLE
from substation_loglab.storage import query_event, query_sequence


TLE_LINE = ("2023-11-14T22:13:20Z | WARN | 0000000000000001 | "
            "oil temperature high value 82 celsius on unit 2")
DEL_LINE = ("BAY-B-01 | oil temp overheated reached 85 celsius unit 2 sensor 0xAB12 | "
            "MAJOR | 1700000000000")


class ParserTests(unittest.TestCase):
    def test_two_layouts_and_normalization(self):
        tle_event, tle_error = parser.parse_line(TLE_LINE, 1)
        self.assertIsNone(tle_error)
        self.assertEqual(tle_event["layout"], LAYOUT_TLE)
        self.assertEqual(tle_event["device_id"], "D01")
        self.assertEqual(tle_event["severity"], 2)

        del_event, del_error = parser.parse_line(DEL_LINE, 2)
        self.assertIsNone(del_error)
        self.assertEqual(del_event["layout"], LAYOUT_DEL)
        self.assertEqual(del_event["device_id"], "D04")
        self.assertEqual(del_event["severity"], 4)
        self.assertEqual(del_event["ts_ms"], 1_700_000_000_000)

    def test_timezone_offset_numeric_level_and_empty_message(self):
        event, error = parser.parse_line(
            "2023-11-14T22:13:20+08:00 | 3 | BAY-A-03 | oil level low value 1 on unit 1",
            9,
        )
        self.assertIsNone(error)
        self.assertEqual(event["ts_ms"], 1_699_971_200_000)
        self.assertEqual(event["severity"], 3)

        empty_event, empty_error = parser.parse_line(
            "2023-11-14T22:13:20Z | INFO | 0000000000000001 | ", 10)
        self.assertIsNone(empty_event)
        self.assertEqual(empty_error["field"], "message")

    def test_field_level_errors(self):
        cases = [
            ("170000000000x | INFO | D01 | bad ts", "timestamp"),
            ("2023-11-14T22:13:20Z | WARN | DEV-99-99 | bad device", "device"),
            ("0000000000000003 | UNKNOWN | D03 | bad level", "level"),
            ("only one field", "_line"),
        ]
        for line, field in cases:
            event, error = parser.parse_line(line, 1)
            self.assertIsNone(event)
            self.assertEqual(error["field"], field)
            self.assertTrue(error["error"])


class TemplateTests(unittest.TestCase):
    def test_variable_placeholders(self):
        signature, replacements = templates.tokenize(
            'fan speed 78 rpm unit 2 ip 10.0.0.1 code 0xAB and "note"')
        self.assertIn("<NUM>", signature)
        self.assertIn("<IP>", signature)
        self.assertIn("<HEX>", signature)
        self.assertIn("<STR>", signature)
        self.assertEqual(len(replacements), 5)

    def test_same_concept_wordings_merge(self):
        events, errors = parser.parse_lines([
            "1700000000000 | WARN | 0000000000000001 | "
            "oil temperature high value 78 celsius on unit 2",
            "BAY-B-01 | oil temp overheated reached 81 celsius unit 2 sensor 0xA1B2 | "
            "MAJOR | 1700000060000",
        ])
        self.assertFalse(errors)
        template_list, evidence, splits = templates.build_templates(events)
        self.assertEqual(len(template_list), 1)
        self.assertEqual(evidence[1]["decision"], "merged")
        self.assertEqual(splits, [])

    def test_different_concept_similar_format_splits(self):
        events, _ = parser.parse_lines([
            "1700000000000 | WARN | 0000000000000001 | "
            "oil temperature high value 78 celsius on unit 2",
            "1700000060000 | WARN | 0000000000000003 | "
            "oil temperature sensor drift value 6 celsius on unit 3",
        ])
        for event in events:
            event["boundary"] = True
        template_list, _, splits = templates.build_templates(events)
        self.assertEqual(len(template_list), 2)
        self.assertEqual(len(splits), 1)
        self.assertNotEqual(splits[0]["event_concept"],
                            splits[0]["template_concept"])


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.out = os.path.join(cls.tmp, "e2e")
        cls.result = pipeline.run(seed=7, count=240, out_dir=cls.out)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_manifest_and_burst_coverage(self):
        with open(self.result["paths"]["manifest"], encoding="utf-8") as handle:
            manifest = json.load(handle)
        injected = {f"E{line_no:06d}"
                    for line_no in manifest["burst"]["event_lines"]}
        covered = set()
        for sequence in self.result["sequences"]:
            covered.update(sequence["event_ids"])
        self.assertTrue(injected.issubset(covered))

    def test_frequency_counts_match_manual_count(self):
        member_sum = sum(
            len(template["member_event_ids"])
            for template in self.result["templates"])
        self.assertEqual(member_sum, len(self.result["events"]))
        for stat in self.result["stats"]:
            self.assertEqual(
                stat["total_count"],
                sum(entry["count"] for entry in stat["bucket_series"]),
            )

    def test_sequences_carry_evidence_and_exclude_inspection(self):
        self.assertTrue(self.result["sequences"])
        for sequence in self.result["sequences"]:
            self.assertIn("burst_criterion", sequence)
            self.assertTrue(sequence["events"])
            for detail in sequence["events"]:
                self.assertTrue(detail["chain_reason"])
            excluded_concepts = set()
            merge = {item["event_id"]: item["template_id"]
                     for item in self.result["merge_evidence"]}
            concepts = {
                stat["template_id"]: stat["concept_id"]
                for stat in self.result["stats"]
            }
            for item in sequence["excluded_inspections"]:
                excluded_concepts.add(concepts[merge[item["event_id"]]])
            self.assertTrue(
                not excluded_concepts
                or excluded_concepts == {"routine_inspection"})

    def test_sqlite_lookup(self):
        db_path = self.result["paths"]["db"]
        sequence_id = self.result["sequences"][0]["sequence_id"]
        sequence_view = query_sequence(db_path, sequence_id)
        self.assertIsNotNone(sequence_view["template"])
        self.assertTrue(sequence_view["members"])
        event_id = sequence_view["members"][0]["event_id"]
        event_view = query_event(db_path, event_id)
        self.assertIsNotNone(event_view["merge_evidence"])


if __name__ == "__main__":
    unittest.main()
