"""Standard-library unittest coverage for the deterministic kernel."""

from __future__ import annotations

import filecmp
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from aquafarm.acceptance import run_acceptance
from aquafarm.generate import DEFAULT_SEED, generate_sample
from aquafarm.pipeline import run_pipeline
from aquafarm.storage import Storage


class KernelTests(unittest.TestCase):
    def test_generated_sample_passes_acceptance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_dir = root / "input"
            output_dir = root / "output"
            db_path = root / "kernel.sqlite3"
            generate_sample(input_dir, DEFAULT_SEED)
            summary = run_pipeline(
                input_dir=input_dir,
                batch_id="TEST-BATCH",
                output_dir=output_dir,
                db_path=db_path,
            )
            self.assertTrue(summary["persistence"]["accepted"])
            self.assertEqual(summary["totals"]["report_count"], 203)
            self.assertEqual(summary["totals"]["matched_report_count"], 202)
            self.assertEqual(summary["totals"]["unmatched_report_count"], 1)
            self.assertEqual(summary["totals"]["late_backfill_count"], 4)
            self.assertEqual(summary["totals"]["late_discarded_count"], 2)
            self.assertEqual(summary["totals"]["gap_count"], 6)
            self.assertEqual(summary["totals"]["reconciliation_exception_count"], 0)
            errors = run_acceptance(input_dir, output_dir, db_path)
            self.assertEqual(errors, [])

    def test_duplicate_batch_is_rejected_without_accumulation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_dir = root / "input"
            output_dir = root / "output"
            db_path = root / "kernel.sqlite3"
            generate_sample(input_dir, DEFAULT_SEED)
            first = run_pipeline(input_dir, "DUP", output_dir, db_path)
            second = run_pipeline(input_dir, "DUP", output_dir, db_path)
            self.assertTrue(first["persistence"]["accepted"])
            self.assertFalse(second["persistence"]["accepted"])
            self.assertEqual(second["rejected_batch_ids"], ["DUP"])
            storage = Storage(db_path)
            try:
                self.assertEqual(storage.list_batches()[0]["batch_id"], "DUP")
                self.assertEqual(
                    storage.conn.execute("SELECT COUNT(*) FROM segment_accounts WHERE batch_id='DUP'").fetchone()[0],
                    7,
                )
                rejected = storage.rejected_batches()
                self.assertEqual(len(rejected), 1)
                self.assertEqual(rejected[0]["reason"], "duplicate_batch")
                history = storage.segment_history(site_id="S01", segment_id="SEG-S01-A")
                self.assertEqual(history[0]["late_backfill_count"], 2)
                self.assertEqual(history[0]["gap_count"], 1)
            finally:
                storage.close()

    def test_same_seed_generates_byte_identical_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            first = root / "one"
            second = root / "two"
            generate_sample(first, seed=42)
            generate_sample(second, seed=42)
            for path in sorted(first.rglob("*")):
                if path.is_file():
                    relative = path.relative_to(first)
                    self.assertTrue(filecmp.cmp(path, second / relative, shallow=False), f"differs: {relative}")

    def test_output_json_is_deterministic_and_parseable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_dir = root / "input"
            generate_sample(input_dir, DEFAULT_SEED)
            first_output = root / "out1"
            second_output = root / "out2"
            run_pipeline(input_dir, "DET", first_output, root / "a.sqlite3")
            run_pipeline(input_dir, "DET", second_output, root / "b.sqlite3")
            for name in ["batch_summary.json", "capacity_index.json"]:
                first_payload = json.loads((first_output / name).read_text(encoding="utf-8"))
                second_payload = json.loads((second_output / name).read_text(encoding="utf-8"))
                self.assertEqual(first_payload, second_payload)


if __name__ == "__main__":
    unittest.main()
