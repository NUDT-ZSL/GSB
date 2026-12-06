from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from spectral_kernel.acceptance import run_acceptance
from spectral_kernel.cli import main as cli_main
from spectral_kernel.codec import build_block_bytes, read_fragments
from spectral_kernel.compare import compare_read_report
from spectral_kernel.generator import DEFAULT_SEED, generate_sample_bundle
from spectral_kernel.kernel import build_run_report, deterministic_run_id
from spectral_kernel.ledger import Ledger
from spectral_kernel.repository import load_image_bundle, load_request_file


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class CodecTests(unittest.TestCase):
    def test_range_decode_only_selected_frames(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            block_path = Path(tmp) / "test.blk"
            items = [
                (100, {"value": "a", "n": 1}),
                (101, {"value": "b", "n": 2}),
                (102, {"value": "c", "n": 3}),
            ]
            block_path.write_bytes(
                build_block_bytes(
                    block_id="BLK-TEST",
                    sample_id="SMP-TEST",
                    revision="REV-1",
                    version=1,
                    items=items,
                )
            )
            fragments = read_fragments(block_path, start_key=101, end_key=101)
            self.assertEqual([fragment.wavelength_key for fragment in fragments], [101])
            self.assertEqual(fragments[0].value, {"value": "b", "n": 2})
            self.assertGreater(fragments[0].frame_bytes, 0)


class GeneratedSampleTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sample_dir = self.root / "sample"
        generate_sample_bundle(self.sample_dir, seed=DEFAULT_SEED)
        self.image_dir = self.sample_dir / "image"
        self.requests_path = self.sample_dir / "requests.jsonl"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_image_tree_is_byte_deterministic(self) -> None:
        second_dir = self.root / "sample-second"
        generate_sample_bundle(second_dir, seed=DEFAULT_SEED)
        first_files = {
            path.relative_to(self.image_dir).as_posix(): path.read_bytes()
            for path in self.image_dir.rglob("*")
            if path.is_file()
        }
        second_image = second_dir / "image"
        second_files = {
            path.relative_to(second_image).as_posix(): path.read_bytes()
            for path in second_image.rglob("*")
            if path.is_file()
        }
        self.assertEqual(set(first_files), set(second_files))
        for relative, content in first_files.items():
            self.assertEqual(content, second_files[relative], f"字节不一致: {relative}")

    def test_fixed_scenarios_and_acceptance(self) -> None:
        ledger_path = self.root / "ledger.sqlite"
        acceptance = run_acceptance(
            self.image_dir,
            self.requests_path,
            ledger_path=ledger_path,
            comparison_output=self.root / "comparison.json",
        )
        self.assertTrue(acceptance["ok"], acceptance["failures"])
        self.assertEqual(acceptance["failure_count"], 0)
        self.assertEqual(acceptance["comparison_totals"]["difference_count"], 80)

        bundle = load_image_bundle(self.image_dir)
        request_file = load_request_file(self.requests_path)
        run_id = deterministic_run_id(bundle.root, request_file.path)
        report = build_run_report(bundle, request_file, run_id)
        by_id = {request["request_id"]: request for request in report["requests"]}

        replica_request = by_id["REQ-001-A-REPLICA-CROSS"]
        self.assertEqual(replica_request["conclusion_code"], "OK")
        self.assertEqual(replica_request["summary"]["result_count"], 61)
        self.assertEqual(replica_request["replacement_block_ids"], ["BLK-SMPA-V3-C440-R1"])
        replica_result = next(
            item for item in replica_request["results"] if item["source_block_id"] == "BLK-SMPA-V3-C440-R1"
        )
        self.assertTrue(replica_result["replica_used"])

        corrupt_request = by_id["REQ-005-B-CORRUPT-NO-REPLICA"]
        self.assertEqual(corrupt_request["conclusion_code"], "DEGRADED_BLOCK_CORRUPTION")
        self.assertEqual(
            corrupt_request["unreadable_intervals"],
            [
                {
                    "interval_id": "REQ-005-B-CORRUPT-NO-REPLICA:UNREAD-001",
                    "interval_index": 1,
                    "start_key": 520,
                    "end_key": 559,
                    "start_wavelength_nm": 520,
                    "end_wavelength_nm": 559,
                    "key_count": 40,
                    "reason_code": "BLOCK_CORRUPT",
                    "subreason": "UNRECOVERABLE_BLOCK",
                    "selected_version": 2,
                    "source_block_ids": ["BLK-SMPB-V2-C520"],
                    "source_segment_id": "SEG-SMPB-V2-520",
                    "reason": corrupt_request["unreadable_intervals"][0]["reason"],
                }
            ],
        )

        tombstone_request = by_id["REQ-003-A-PIN-TOMBSTONE"]
        self.assertEqual(tombstone_request["summary"]["result_count"], 0)
        self.assertEqual(
            tombstone_request["unreadable_intervals"][0]["subreason"],
            "TOMBSTONE_COVERED",
        )

        comparison = compare_read_report(bundle, report)
        stats = comparison["attribution_stats"]
        self.assertEqual(stats["BLOCK_CORRUPTION"], 80)
        self.assertEqual(stats["TOMBSTONE_COVERAGE"], 21)
        self.assertEqual(stats["VERSION_GAP"], 126)
        self.assertEqual(
            comparison["physical_full_reference_check"]["difference_count"], 0
        )
        self.assertEqual(
            comparison["physical_full_reference_check"]["matched_keys"], 903
        )

    def test_ledger_rerun_is_item_consistent(self) -> None:
        bundle = load_image_bundle(self.image_dir)
        request_file = load_request_file(self.requests_path)
        run_id = deterministic_run_id(bundle.root, request_file.path)
        first = build_run_report(bundle, request_file, run_id)
        second = build_run_report(bundle, request_file, run_id)
        self.assertEqual(
            json.dumps(first, sort_keys=True, ensure_ascii=False),
            json.dumps(second, sort_keys=True, ensure_ascii=False),
        )

        ledger_path = self.root / "account.sqlite"
        with Ledger(ledger_path) as ledger:
            ledger.write_read_report(first, self.image_dir, self.requests_path)
            ledger.write_read_report(second, self.image_dir, self.requests_path)
            request_rows = ledger.query(
                "SELECT COUNT(*) AS count FROM request_accounts WHERE run_id = ?", (run_id,)
            )
            candidate_rows = ledger.query(
                "SELECT COUNT(*) AS count FROM candidate_accounts WHERE run_id = ?", (run_id,)
            )
            block_rows = ledger.query(
                "SELECT COUNT(*) AS count FROM block_accounts WHERE run_id = ?", (run_id,)
            )
        self.assertEqual(request_rows[0]["count"], 10)
        self.assertGreater(candidate_rows[0]["count"], 1000)
        self.assertEqual(block_rows[0]["count"], 35)

    def test_faulty_request_cli_returns_partial_failure(self) -> None:
        faulty_requests = self.sample_dir / "requests_faulty.jsonl"
        ledger_path = self.root / "faulty.sqlite"
        stderr = io.StringIO()
        stdout = io.StringIO()
        with contextlib.redirect_stderr(stderr), contextlib.redirect_stdout(stdout):
            exit_code = cli_main(
                [
                    "read",
                    "--image-dir",
                    str(self.image_dir),
                    "--requests",
                    str(faulty_requests),
                    "--ledger",
                    str(ledger_path),
                ]
            )
        self.assertEqual(exit_code, 2)
        output = stderr.getvalue()
        self.assertIn("E_INVALID_RANGE_ORDER", output)
        self.assertIn("E_INVALID_SAMPLE_ID", output)
        self.assertIn("E_REQUEST_PARSE", output)

        with Ledger(ledger_path) as ledger:
            error_rows = ledger.query(
                "SELECT request_id, error_code FROM request_accounts WHERE status = 'ERROR' ORDER BY request_id"
            )
        codes = {row["error_code"] for row in error_rows}
        self.assertIn("E_INVALID_RANGE_ORDER", codes)
        self.assertIn("E_INVALID_SAMPLE_ID", codes)
        self.assertIn("E_REQUEST_PARSE", codes)


if __name__ == "__main__":
    unittest.main()
