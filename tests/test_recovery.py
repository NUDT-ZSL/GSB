from __future__ import annotations

import json
import sqlite3
import struct
import tempfile
import unittest
from pathlib import Path

from recovery_kernel.diagnostics import build_diagnostics
from recovery_kernel.generator import PAGE_SIZE, generate_scenario
from recovery_kernel.recovery import recover_scenario
from recovery_kernel.wal import (
    SEGMENT_HEADER_SIZE,
    page_record,
    parse_segment,
    write_segments,
)


class RecoveryKernelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _generate(self, name: str = "scenario") -> Path:
        scenario = self.root / name
        generate_scenario(scenario, seed=20261203, force=True)
        return scenario

    def test_generation_is_deterministic(self) -> None:
        first = self._generate("first")
        second = self._generate("second")
        first_manifest = json.loads((first / "manifest.json").read_text("utf-8"))
        second_manifest = json.loads((second / "manifest.json").read_text("utf-8"))
        self.assertEqual(first_manifest, second_manifest)
        self.assertEqual(
            (first / "base_backup.sqlite3").read_bytes(),
            (second / "base_backup.sqlite3").read_bytes(),
        )

    def test_recovery_matches_truth_and_isolates_bad_segments(self) -> None:
        scenario = self._generate()
        expected = json.loads(
            (scenario / "expected_recovery.json").read_text("utf-8")
        )
        report = recover_scenario(scenario, target="auto")

        self.assertTrue(report["validation"]["can_continue_analysis"])
        self.assertTrue(report["validation"]["all_tables_match"])
        self.assertTrue(report["validation"]["deleted_events_match_expected"])
        self.assertEqual(report["deleted_events"], expected["deleted_events"])
        self.assertEqual(len(report["deleted_events"]), 6)
        self.assertEqual(report["replay"]["last_applied_logical_time"], 18000)
        self.assertIsNotNone(report["replay"]["overflow_record"])
        self.assertGreater(
            report["replay"]["overflow_record"]["logical_time"], 18000
        )
        self.assertEqual(report["replay"]["wal_end_segment_id"], 15)
        self.assertEqual(len(report["invalid_segments"]), 2)
        errors = " ".join(
            error
            for segment in report["invalid_segments"]
            for error in segment["errors"]
        )
        self.assertIn("record_checksum_mismatch", errors)
        self.assertIn("truncated_payload", errors)

        with sqlite3.connect(report["snapshot"]["path"]) as conn:
            ids = {
                row[0]
                for row in conn.execute(
                    "SELECT event_id FROM play_events"
                ).fetchall()
            }
            self.assertIn(35, ids)
            self.assertNotIn(9001, ids)
            self.assertNotIn(9002, ids)
            after_target = conn.execute(
                "SELECT COUNT(*) FROM play_events WHERE logical_time > 18000"
            ).fetchone()[0]
            self.assertEqual(after_target, 0)
            self.assertEqual(conn.execute("PRAGMA quick_check").fetchone()[0], "ok")

        open_transactions = report["replay"]["discarded_open_transactions"]
        self.assertGreaterEqual(len(open_transactions), 2)
        self.assertTrue(
            any("bulk delete" in item["label"] for item in open_transactions)
        )
        self.assertEqual(len(report["replay"]["rolled_back_transactions"]), 1)

        diagnostics = build_diagnostics(scenario)
        self.assertTrue(diagnostics["validation"]["can_continue_analysis"])
        self.assertEqual(diagnostics["deleted_event_count"], 6)
        self.assertEqual(len(diagnostics["invalid_segments"]), 2)
        self.assertTrue((scenario / "diagnostics.txt").exists())

    def test_target_boundary_excludes_first_overflow_transaction(self) -> None:
        scenario = self._generate()
        report = recover_scenario(scenario, target=17999)
        self.assertEqual(report["replay"]["last_applied_logical_time"], 17850)
        self.assertEqual(report["replay"]["stop_reason"], "first_record_after_target")
        self.assertGreater(
            report["replay"]["overflow_record"]["logical_time"], 17999
        )
        with sqlite3.connect(report["snapshot"]["path"]) as conn:
            self.assertIsNone(
                conn.execute(
                    "SELECT event_id FROM play_events WHERE event_id = 35"
                ).fetchone()
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM play_events").fetchone()[0],
                34,
            )
        self.assertFalse(report["validation"]["all_tables_match"])

    def test_repeated_recovery_never_overwrites_existing_snapshot(self) -> None:
        scenario = self._generate()
        first = recover_scenario(scenario, target="auto")
        first_path = Path(first["snapshot"]["path"])
        first_bytes = first_path.read_bytes()
        second = recover_scenario(scenario, target="auto")
        second_path = Path(second["snapshot"]["path"])

        self.assertNotEqual(first_path, second_path)
        self.assertEqual(first_bytes, first_path.read_bytes())
        self.assertEqual(first["snapshot"]["sha256"], second["snapshot"]["sha256"])

        registry_lines = (
            scenario / "recoveries" / "registry.jsonl"
        ).read_text("utf-8").splitlines()
        self.assertEqual(len(registry_lines), 2)
        entries = [json.loads(line) for line in registry_lines]
        self.assertEqual(
            {entry["target_logical_time"] for entry in entries}, {18000}
        )
        self.assertEqual(
            {entry["wal_end_segment_id"] for entry in entries}, {15}
        )
        self.assertEqual(
            {entry["source_backup_sha256"] for entry in entries},
            {first["source_backup"]["sha256"]},
        )

    def test_wal_rejects_out_of_range_page_and_wrong_page_size(self) -> None:
        wal_dir = self.root / "bad-wal"
        records = [
            page_record(1, 100, 999, PAGE_SIZE, b"x" * PAGE_SIZE),
            page_record(2, 200, 2, 1024, b"y" * 1024),
        ]
        write_segments(records, wal_dir, 1, 0)

        out_of_range = parse_segment(
            wal_dir / "segment-0001.wal",
            expected_segment_id=1,
            base_page_size=PAGE_SIZE,
            page_limit=256,
        )
        wrong_size = parse_segment(
            wal_dir / "segment-0002.wal",
            expected_segment_id=2,
            base_page_size=PAGE_SIZE,
            page_limit=256,
        )
        self.assertFalse(out_of_range.usable)
        self.assertIn("page_out_of_range", " ".join(out_of_range.errors))
        self.assertFalse(wrong_size.usable)
        self.assertIn("page_size_mismatch", " ".join(wrong_size.errors))

    def test_wal_rejects_inconsistent_length_fields(self) -> None:
        wal_dir = self.root / "length-wal"
        write_segments(
            [page_record(1, 100, 2, PAGE_SIZE, b"z" * PAGE_SIZE)],
            wal_dir,
            1,
            0,
        )
        path = wal_dir / "segment-0001.wal"
        data = bytearray(path.read_bytes())
        struct.pack_into("<I", data, SEGMENT_HEADER_SIZE + 4, 123456)
        path.write_bytes(data)
        segment = parse_segment(
            path,
            expected_segment_id=1,
            base_page_size=PAGE_SIZE,
            page_limit=256,
        )
        self.assertFalse(segment.usable)
        self.assertIn("record_length", " ".join(segment.errors))


if __name__ == "__main__":
    unittest.main()
