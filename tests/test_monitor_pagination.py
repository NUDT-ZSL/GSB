"""End-to-end and invariant tests for the pagination kernel."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from monitor_pagination.engine import PaginationEngine, verify_expected_pages
from monitor_pagination.generator import DEFAULT_SEED, generate_sample


def _load_jsonl(path: Path) -> list[dict]:
    result: list[dict] = []
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        record = json.loads(line)
        record["__line_no"] = line_no
        result.append(record)
    return result


class PaginationIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.workdir = Path(self.tempdir.name)
        generate_sample(self.workdir, seed=DEFAULT_SEED)
        self.db_path = self.workdir / "data/monitor.sqlite3"
        self.requests = _load_jsonl(self.workdir / "sample/page_requests.jsonl")
        self.expected = json.loads(
            (self.workdir / "sample/manual_expected_pages.json").read_text(
                encoding="utf-8"
            )
        )
        with PaginationEngine(self.db_path) as engine:
            self.run = engine.run_requests(
                self.requests,
                output_dir=self.workdir / "out",
                seed=DEFAULT_SEED,
            )
        self.comparison = verify_expected_pages(self.run, self.expected)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_manual_expected_pages_match_without_duplicates_or_missing(self) -> None:
        self.assertEqual(self.comparison["overall"], "PASS")
        for session in self.comparison["sessions"].values():
            self.assertEqual(session["duplicate_occurrences"], [])
            self.assertEqual(session["missing_expected_versions"], [])
            self.assertEqual(session["extra_actual_versions"], [])
            self.assertEqual(session["conclusion"], "PASS")

    def test_supplemental_pages_cover_read_rows_and_insert_backfill(self) -> None:
        pages = {page["request_id"]: page for page in self.run["pages"]}
        self.assertEqual(
            [[row["event_id"], row["version_no"]] for row in pages["A-P3"]["rows"]],
            [["E-A05", 2], ["E-A06", 2], ["E-A08", 1]],
        )
        self.assertEqual(
            [
                [row["event_id"], row["version_no"], row["page_segment"]]
                for row in pages["A-P4"]["rows"]
            ],
            [
                ["E-A02", 1, "supplemental"],
                ["E-A07", 2, "supplemental"],
            ],
        )
        self.assertEqual(
            [[row["event_id"], row["version_no"]] for row in pages["A-P7"]["rows"]],
            [["E-A09", 1]],
        )
        self.assertTrue(pages["A-P7"]["rows"][0]["sort_key"]["sampled_at"].endswith("07:50:00+08:00"))

    def test_revocation_falls_back_and_does_not_duplicate_old_read_version(self) -> None:
        structures = {
            row["event_id"]: row for row in self.run["version_structures"]
        }
        self.assertEqual(structures["E-A02"]["visible_version"], 1)
        self.assertEqual(
            structures["E-A02"]["rejected_versions"][0]["reason_code"],
            "REVOKED_BY_VERSION",
        )
        self.assertEqual(structures["E-A05"]["visible_version"], 1)
        self.assertEqual(
            structures["E-A05"]["rejected_versions"][0]["reason_code"],
            "REVOKED_BY_VERSION",
        )
        a_p4 = next(page for page in self.run["pages"] if page["request_id"] == "A-P4")
        self.assertNotIn(["E-A05", 1], [[row["event_id"], row["version_no"]] for row in a_p4["rows"]])

    def test_snapshot_and_version_boundaries(self) -> None:
        structures = {
            row["event_id"]: row for row in self.run["version_structures"]
        }
        self.assertEqual(structures["E-A04"]["visible_version"], 4)
        v3 = next(
            version
            for version in structures["E-A04"]["versions"]
            if version["version_no"] == 3
        )
        self.assertEqual(v3["reason_code"], "SUPERSEDED_BY_VERSION")
        self.assertEqual(v3["commit_tick"], 100)
        v4 = next(
            version
            for version in structures["E-A04"]["versions"]
            if version["version_no"] == 4
        )
        self.assertEqual(v4["commit_tick"], 110)
        uncommitted = next(
            version
            for version in structures["E-A03"]["versions"]
            if version["version_no"] == 2
        )
        self.assertEqual(uncommitted["reason_code"], "UNCOMMITTED")

    def test_bad_requests_are_rejected_with_conflict_and_later_legal_pages_continue(self) -> None:
        errors = self.run["errors"]
        self.assertEqual(len(errors), 3)
        for error in errors:
            self.assertEqual(error["error_code"], "E_CURSOR_BAD_REQUEST")
            self.assertIn("position", error["conflict"])
            self.assertIsInstance(error["conflict"]["position"]["request_index"], int)
            self.assertIsInstance(error["conflict"]["position"]["line_no"], int)
        fields = {
            error["request_id"]: error["conflict"]["position"]["field"]
            for error in errors
        }
        self.assertEqual(fields["A-BAD-SNAPSHOT"], "snapshot_tick")
        self.assertEqual(fields["A-BAD-TARGET"], "target_row_no")
        self.assertEqual(fields["A-BAD-CURSOR"], "cursor.scan_key")
        accepted_ids = [page["request_id"] for page in self.run["pages"]]
        self.assertIn("A-P2", accepted_ids)
        self.assertIn("A-P3", accepted_ids)
        self.assertIn("A-P8", accepted_ids)

    def test_page_audit_is_queryable_from_sqlite(self) -> None:
        with PaginationEngine(self.db_path) as engine:
            audit = engine.read_page_audit("ST-A-REPLAY", 4)
        self.assertIsNotNone(audit)
        assert audit is not None
        self.assertEqual(audit["snapshot_tick"], 90)
        self.assertEqual(
            audit["emitted_versions"],
            [["E-A02", 1], ["E-A07", 2]],
        )
        self.assertTrue(any(
            detail["decision"] == "ALREADY_EMITTED_SKIPPED"
            for detail in audit["visibility_details"]
        ))

    def test_visibility_details_record_skip_reasons(self) -> None:
        a_p5 = next(page for page in self.run["pages"] if page["request_id"] == "A-P5")
        skipped = a_p5["skipped_versions"]
        reasons = {detail["assessment_reason_code"] for detail in skipped}
        self.assertIn("REVOKED_BY_VERSION", reasons)
        self.assertIn("UNCOMMITTED", reasons)
        self.assertIn("CONTROL_COMMITTED", reasons)
        e_a04_v2 = next(
            detail
            for detail in a_p5["visibility_details"]
            if detail["event_id"] == "E-A04" and detail["version_no"] == 2
        )
        self.assertEqual(e_a04_v2["decision"], "SKIPPED")
        self.assertEqual(e_a04_v2["previously_emitted"], True)


class DeterminismTest(unittest.TestCase):
    def test_fixed_seed_reproduces_sample_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            first = Path(first_dir)
            second = Path(second_dir)
            first_manifest = generate_sample(first, seed=DEFAULT_SEED)
            second_manifest = generate_sample(second, seed=DEFAULT_SEED)
            self.assertEqual(first_manifest["files"], second_manifest["files"])
            self.assertEqual(
                first_manifest["db"]["sha256"],
                second_manifest["db"]["sha256"],
            )
            for relative_path in first_manifest["files"]:
                self.assertEqual(
                    (first / relative_path).read_bytes(),
                    (second / relative_path).read_bytes(),
                )

    def test_different_seed_changes_payload_but_keeps_manual_page_keys(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir, tempfile.TemporaryDirectory() as second_dir:
            first = Path(first_dir)
            second = Path(second_dir)
            generate_sample(first, seed=DEFAULT_SEED)
            generate_sample(second, seed=DEFAULT_SEED + 1)
            self.assertNotEqual(
                (first / "sample/monitor_events.jsonl").read_text(encoding="utf-8"),
                (second / "sample/monitor_events.jsonl").read_text(encoding="utf-8"),
            )
            with PaginationEngine(second / "data/monitor.sqlite3") as engine:
                run = engine.run_requests(_load_jsonl(second / "sample/page_requests.jsonl"))
            expected = json.loads(
                (second / "sample/manual_expected_pages.json").read_text(encoding="utf-8")
            )
            self.assertEqual(verify_expected_pages(run, expected)["overall"], "PASS")


if __name__ == "__main__":
    unittest.main()
