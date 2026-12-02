import json
import sys
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from canopy_kernel.errors import (
    DuplicateContentConflictError,
    LogFormatError,
    MissingSiteIdError,
)
from canopy_kernel.parser import deduplicate_entries, parse_log_text


def parse_entries(payload):
    return parse_log_text(json.dumps(payload, ensure_ascii=False))


class ParserTests(unittest.TestCase):
    def test_chinese_field_aliases_are_normalized(self):
        entries = parse_entries(
            {
                "entries": [
                    {
                        "entry_id": "E1",
                        "站点编号": "S1",
                        "样地编号": "P1",
                        "物种编号": "SP1",
                        "逻辑时刻": 1,
                        "版本向量": {"S1": 1},
                        "changes": {"胸径": 18.8, "健康等级": "A"},
                    }
                ]
            }
        )
        self.assertEqual(entries[0].changes, {"dbh_cm": 18.8, "health_grade": "A"})
        self.assertEqual(entries[0].site_id, "S1")

    def test_duplicate_delivery_is_idempotent_within_object_scope(self):
        duplicate = {
            "entry_id": "E1",
            "site_id": "S1",
            "plot_id": "P1",
            "species_id": "SP1",
            "logical_time": 1,
            "version_vector": {"S1": 1},
            "changes": {"dbh_cm": 19.0},
        }
        other_object_same_site_time = {
            "entry_id": "E2",
            "site_id": "S1",
            "plot_id": "P2",
            "species_id": "SP2",
            "logical_time": 1,
            "version_vector": {"S1": 1},
            "changes": {"health_grade": "B"},
        }
        entries = parse_entries({"entries": [duplicate, dict(duplicate), other_object_same_site_time]})
        result = deduplicate_entries(entries)
        self.assertEqual(len(result.entries), 2)
        duplicate_report = next(
            report
            for report in result.duplicates
            if report.duplicate_key[:3] == ["P1", "SP1", "S1"]
        )
        self.assertEqual(duplicate_report.raw_delivery_count, 2)
        self.assertEqual(result.entries[0].delivery_count, 2)

    def test_conflicting_duplicate_payload_is_rejected(self):
        first = {
            "entry_id": "E1",
            "site_id": "S1",
            "plot_id": "P1",
            "species_id": "SP1",
            "logical_time": 1,
            "version_vector": {"S1": 1},
            "changes": {"dbh_cm": 19.0},
        }
        second = dict(first)
        second["changes"] = {"dbh_cm": 99.0}
        entries = parse_entries({"entries": [first, second]})
        with self.assertRaises(DuplicateContentConflictError):
            deduplicate_entries(entries)

    def test_missing_site_raises_business_error(self):
        payload = {
            "entries": [
                {
                    "entry_id": "E1",
                    "plot_id": "P1",
                    "species_id": "SP1",
                    "logical_time": 1,
                    "version_vector": {},
                    "changes": {"dbh_cm": 1},
                }
            ]
        }
        with self.assertRaises(MissingSiteIdError) as context:
            parse_entries(payload)
        self.assertEqual(context.exception.business_code, "E_SITE_ID_MISSING")

    def test_entry_without_field_update_is_format_error(self):
        payload = {
            "entries": [
                {
                    "entry_id": "E1",
                    "site_id": "S1",
                    "plot_id": "P1",
                    "species_id": "SP1",
                    "logical_time": 1,
                    "version_vector": {"S1": 1},
                }
            ]
        }
        with self.assertRaises(LogFormatError) as context:
            parse_entries(payload)
        self.assertEqual(context.exception.business_code, "E_LOG_FORMAT")

    def test_jsonl_log_is_supported(self):
        text = json.dumps(
            {
                "entry_id": "E1",
                "site_id": "S1",
                "plot_id": "P1",
                "species_id": "SP1",
                "logical_time": 1,
                "version_vector": {"S1": 1},
                "changes": {"dbh_cm": 12.0},
            },
            ensure_ascii=False,
        )
        entries = parse_log_text(text, source_name="test.jsonl")
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].changes["dbh_cm"], 12.0)


if __name__ == "__main__":
    unittest.main()
