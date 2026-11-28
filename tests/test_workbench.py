from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from forest_diag.diagnose import diagnose
from forest_diag.page_defs import load_definitions
from forest_diag.pages import parse_page
from forest_diag.sample import generate_sample


class WorkbenchTests(unittest.TestCase):
    def test_sample_is_deterministic_and_diagnoses_cleanly(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forest-diag-test-") as temp:
            root = Path(temp)
            first = root / "first"
            second = root / "second"
            generate_sample(first)
            generate_sample(second)
            manifest_first = json.loads(
                (first / "sample_manifest.json").read_text(encoding="utf-8")
            )
            manifest_second = json.loads(
                (second / "sample_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(manifest_first["files"], manifest_second["files"])
            report, code = diagnose(first, first / "diagnosis")
            self.assertEqual(code, 0)
            self.assertEqual(
                report["summary"]["status_counts"],
                {
                    "完好": 9,
                    "校验和不符": 3,
                    "记录截断": 2,
                    "页头损坏": 1,
                },
            )
            self.assertTrue(report["rebuild"]["compare"]["consistent"])
            self.assertTrue(report["consistency"]["all_rebuilt_match_expected"])
            self.assertEqual(report["summary"]["unrecoverable_keys"], [])
            fallback = next(
                page for page in report["page_validation"] if page["page_no"] == 5
            )
            self.assertEqual(fallback["status"], "页头损坏")
            self.assertTrue(fallback["fallback_used"])
            self.assertIn("版本 2", fallback["fallback_basis"])
            repaired = {
                page["page_no"]: page
                for page in report["rebuild"]["full"]["pages"]
                if page["rebuilt"]
            }
            self.assertEqual(sorted(repaired), [2, 3, 5, 8, 11, 14])
            for page in repaired.values():
                self.assertTrue(page["field_sources"])
                self.assertIsNotNone(page["rebuilt_checksum"])

    def test_page_definition_errors_are_business_errors(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forest-diag-def-") as temp:
            root = Path(temp)
            generate_sample(root)
            combined = json.loads(
                (root / "page_defs" / "index.json").read_text(encoding="utf-8")
            )
            combined["versions"][0]["checksum"]["algorithm"] = "not-a-checksum"
            bad = root / "bad_defs.json"
            bad.write_text(json.dumps(combined), encoding="utf-8")
            result = load_definitions(bad)
            self.assertFalse(result.ok)
            error = result.errors[0]
            self.assertEqual(error.code, "E_PAGEDEF")
            self.assertEqual(error.page_no, 1)
            self.assertEqual(error.offset, 16)
            report, code = diagnose(
                root,
                root / "bad_diag",
                definitions_path=bad,
            )
            self.assertEqual(code, 3)
            self.assertEqual(
                report["summary"]["business_codes"],
                ["E_PAGEDEF"],
            )
            self.assertEqual(report["page_validation"], [])

    def test_missing_replay_key_is_unrecoverable_and_nonzero(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forest-diag-unrecoverable-") as temp:
            root = Path(temp)
            generate_sample(root)
            truth = json.loads((root / "truth.json").read_text(encoding="utf-8"))
            damaged_key = next(
                item["keys"][0]
                for item in truth["pages"]
                if item["page_no"] == 2
            )
            connection = sqlite3.connect(root / "forest_state.sqlite3")
            try:
                connection.execute(
                    "DELETE FROM config_snapshot WHERE key = ?", (damaged_key,)
                )
                connection.execute(
                    "DELETE FROM log_segment WHERE key = ?", (damaged_key,)
                )
                connection.commit()
            finally:
                connection.close()
            report, code = diagnose(root, root / "diagnosis")
            self.assertEqual(code, 4)
            grades = {
                item["key"]: item["recoverability"]
                for item in report["affected_records"]
                if item["key"]
            }
            self.assertEqual(grades[damaged_key], "不可恢复")
            self.assertIn("E_UNRECOVERABLE", report["summary"]["business_codes"])
            self.assertIn(damaged_key, report["summary"]["unrecoverable_keys"])

    def test_incremental_matches_full_after_new_injection(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forest-diag-inject-") as temp:
            root = Path(temp)
            generate_sample(root)
            page_path = root / "data_pages" / "page_0004.bin"
            page = bytearray(page_path.read_bytes())
            definitions = load_definitions(root / "page_defs")
            layout = definitions.versions[2]
            page[layout.checksum.offset] ^= 0x01
            page_path.write_bytes(bytes(page))
            report, code = diagnose(root, root / "diagnosis")
            self.assertEqual(code, 0)
            self.assertIn(4, report["summary"]["damaged_pages"])
            self.assertTrue(report["rebuild"]["compare"]["consistent"])
            self.assertEqual(
                report["rebuild"]["full"]["rebuilt_pages"],
                report["rebuild"]["incremental"]["rebuilt_pages"],
            )

    def test_partial_recovery_and_placeholder_key(self) -> None:
        with tempfile.TemporaryDirectory(prefix="forest-diag-grades-") as temp:
            root = Path(temp)
            generate_sample(root)
            truth = json.loads((root / "truth.json").read_text(encoding="utf-8"))
            damaged_key = next(
                item["keys"][0] for item in truth["pages"] if item["page_no"] == 2
            )
            connection = sqlite3.connect(root / "forest_state.sqlite3")
            try:
                connection.execute(
                    "DELETE FROM config_snapshot WHERE key = ? AND field = 'event'",
                    (damaged_key,),
                )
                connection.execute(
                    "DELETE FROM log_segment WHERE key = ? AND field = 'event'",
                    (damaged_key,),
                )
                connection.commit()
            finally:
                connection.close()
            report, code = diagnose(root, root / "diagnosis")
            self.assertEqual(code, 4)
            grades = {
                item["key"]: item["recoverability"]
                for item in report["affected_records"]
                if item["key"]
            }
            self.assertEqual(grades[damaged_key], "部分字段恢复")

        with tempfile.TemporaryDirectory(prefix="forest-diag-placeholder-") as temp:
            root = Path(temp)
            generate_sample(root)
            definitions = load_definitions(root / "page_defs")
            page_path = root / "data_pages" / "page_0002.bin"
            parsed = parse_page(page_path, definitions, file_page_no=2)
            key_offset = parsed.slots[0].record_offset
            page = bytearray(page_path.read_bytes())
            page[key_offset] = ord("X")
            page_path.write_bytes(bytes(page))
            report, code = diagnose(root, root / "diagnosis")
            self.assertEqual(code, 4)
            placeholders = [
                item["placeholder_key"]
                for item in report["affected_records"]
                if item["placeholder_key"]
            ]
            self.assertEqual(placeholders, ["SLOT:2:0"])


if __name__ == "__main__":
    unittest.main()

