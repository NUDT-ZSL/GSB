"""Comparator diff classification and CLI end-to-end tests."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from rescue.cli import main as cli_main
from rescue.compare import compare_reports

from .support import generate_in, load_json, temp_dir, write_config_file


def _sample_report(**overrides):
    report = {
        "report_version": "rescue-report/v1",
        "kernel": "main",
        "status": "complete",
        "session_id": "S",
        "seed": 1,
        "parameters": {"window_w": 4, "timeout_ms": 10, "max_timeouts": 2},
        "session_range": {"start_seq": 1, "end_seq": 5, "total_sent": 5},
        "clock_ms": 100,
        "final_expected_seq": 6,
        "trace_fingerprint": "x",
        "delivered_order": [1, 2, 3, 4, 5],
        "delivered_sorted": [1, 2, 3, 4, 5],
        "delivered_count": 5,
        "completeness": 1.0,
        "duplicate_count": 0,
        "duplicate_set": [],
        "duplicate_arrivals": [],
        "ooo_count": 0,
        "ooo_events": [],
        "unrecoverable_count": 0,
        "unrecoverable_set": [],
        "unrecoverable_records": [],
        "retrans_request_total": 0,
        "pending_requests": [],
        "counters": {"dup_count": 0, "ooo_count": 0, "retrans_request_total": 0,
                     "beyond_window": 0, "late_unrecoverable": 0, "out_of_range": 0},
        "timeout_events": [],
        "diagnostics": [],
        "input_diagnostics": [],
    }
    report.update(overrides)
    return report


class CompareTests(unittest.TestCase):
    def test_identical_reports_match(self) -> None:
        report = _sample_report()
        result = compare_reports(report, _sample_report(kernel="reference"))
        self.assertTrue(result["match"], msg=result["mismatches"])

    def test_detects_delivery_and_count_diffs(self) -> None:
        main_report = _sample_report(
            delivered_sorted=[1, 2, 3, 4], delivered_order=[1, 2, 3, 4],
            delivered_count=4, completeness=0.8,
            unrecoverable_set=[5], unrecoverable_count=1,
            unrecoverable_records=[{"seq": 5, "last_timeout_ms": 30,
                                    "timeout_count": 2, "reported_at_ms": 30}],
        )
        ref_report = _sample_report()
        result = compare_reports(main_report, ref_report)
        self.assertFalse(result["match"])
        types = {(m["type"], m.get("field"), m.get("seq")) for m in result["mismatches"]}
        self.assertIn(("set_only_in_main", "unrecoverable_set", 5), types)
        self.assertIn(("set_only_in_reference", "delivered_sorted", 5), types)
        self.assertTrue(any(m["type"] == "scalar_mismatch" and m["field"] == "delivered_count"
                            for m in result["mismatches"]))
        self.assertTrue(any(m["type"] == "per_seq_status_mismatch" and m["seq"] == 5
                            for m in result["mismatches"]))

    def test_cli_compare_exit_codes(self) -> None:
        work = temp_dir()
        main_path = work / "main.json"
        ref_path = work / "ref.json"
        out_path = work / "cmp.json"
        main_path.write_text(json.dumps(_sample_report()), encoding="utf-8")
        ref_path.write_text(json.dumps(_sample_report(kernel="reference")), encoding="utf-8")
        rc = cli_main(["compare", "--main", str(main_path), "--reference", str(ref_path),
                       "--out", str(out_path)])
        self.assertEqual(rc, 0)
        self.assertTrue(load_json(out_path)["match"])

        bad_ref = _sample_report(kernel="reference", duplicate_count=2,
                                 duplicate_set=[3],
                                 duplicate_arrivals=[{"seq": 3, "arrived_at_ms": 9,
                                                      "reason": "already_delivered"}])
        ref_path.write_text(json.dumps(bad_ref), encoding="utf-8")
        rc = cli_main(["compare", "--main", str(main_path), "--reference", str(ref_path)])
        self.assertEqual(rc, 2)


class CliEndToEndTests(unittest.TestCase):
    def test_generate_run_reference_compare_via_cli(self) -> None:
        work = temp_dir()
        cfg, _records, _events, _truth = generate_in(work, seed=2026, num_packets=30,
                                                     window_w=8, timeout_ms=100)
        cfg_path = write_config_file(work, cfg)
        rc = cli_main(["generate", "--config", str(cfg_path), "--root", str(work)])
        self.assertEqual(rc, 0)
        rc = cli_main(["run", "--config", str(cfg_path), "--root", str(work),
                       "--fresh", "--report", str(work / "cli_main.json")])
        self.assertEqual(rc, 0)
        rc = cli_main(["reference", "--config", str(cfg_path), "--root", str(work),
                       "--report", str(work / "cli_ref.json")])
        self.assertEqual(rc, 0)
        rc = cli_main(["compare", "--main", str(work / "cli_main.json"),
                       "--reference", str(work / "cli_ref.json"),
                       "--out", str(work / "cli_cmp.json"),
                       "--truth", cfg["paths"]["truth"]])
        self.assertEqual(rc, 0)
        self.assertTrue(load_json(work / "cli_cmp.json")["match"])

    def test_verify_restart_cli_hermetic(self) -> None:
        work = temp_dir()
        cfg = {
            "schema": "rescue-config/v1",
            "session_id": "CLI-VERIFY",
            "seed": 555,
            "num_packets": 40,
            "start_seq": 5000,
            "send_interval_ms": 40,
            "base_delay_ms": 10,
            "jitter_ms": 6,
            "loss_rate": 0.18,
            "reorder_depth": 4,
            "dup_rate": 0.12,
            "dup_delay_ms": 60,
            "window_w": 14,
            "timeout_ms": 180,
            "max_timeouts": 3,
            "restart_cutoff_ms": 1000,
            "paths": {},
        }
        cfg_path = write_config_file(work, cfg)
        verify_work = work / "verify"
        rc = cli_main(["verify-restart", "--config", str(cfg_path),
                       "--work-dir", str(verify_work),
                       "--report", str(work / "verify_result.json")])
        self.assertEqual(rc, 0)
        result = load_json(work / "verify_result.json")
        self.assertTrue(result["ok"], msg=result["failures"])
        self.assertTrue(result["comparisons"]["resume_vs_reference"]["match"])
        self.assertTrue(result["comparisons"]["sqlite_resume_vs_fresh"])


if __name__ == "__main__":
    unittest.main()
