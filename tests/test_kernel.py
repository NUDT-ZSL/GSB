from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from buoy_pager.contract import normalize_event, normalize_record
from buoy_pager.generator import generate_dataset
from buoy_pager.pipeline import run_pipeline
from buoy_pager.verifier import verify_run

TEST_TMP_DIR = Path(__file__).resolve().parents[1] / ".tmp"
TEST_TMP_DIR.mkdir(parents=True, exist_ok=True)
tempfile.tempdir = str(TEST_TMP_DIR)


class ContractTest(unittest.TestCase):
    def test_null_and_alias_normalization(self) -> None:
        record = normalize_record({
            "record_id": "X1",
            "station": "ST01",
            "channel_code": "WT",
            "observed_at": "2026-10-01 00:03:09",
            "reading_value": "",
            "validity_flag": None,
        }, source_file="records.jsonl", source_line=7)
        self.assertIsNone(record["reading"])
        self.assertIsNone(record["validity"])
        self.assertEqual(record["observed_at"], "2026-10-01T00:03:09Z")

    def test_event_alias_mapping(self) -> None:
        event = normalize_event({"event_id": "E1", "逻辑时刻": 3, "请求编号": "R1", "事件类型": "连接中断"}, 1)
        self.assertEqual(event["type"], "DISCONNECT")
        self.assertEqual(event["logical_time"], 3)
        self.assertEqual(event["request_id"], "R1")


class GeneratedEndToEndTest(unittest.TestCase):
    def test_smoke_standard_run_is_exact_and_accounted(self) -> None:
        with tempfile.TemporaryDirectory(prefix="buoy-pager-test-") as tmp:
            root = Path(tmp)
            data_dir = root / "dataset"
            run_dir = root / "run-standard"
            manifest = generate_dataset("smoke", data_dir, seed=20261212)
            self.assertGreaterEqual(manifest["scenario"]["events"], 100)
            summary = run_pipeline(data_dir, run_dir, profile="standard", clean=True)
            result = verify_run(run_dir, data_dir)
            self.assertTrue(result["pass"], msg="\n".join(result["problems"][:20]))
            content = result["checks"]["content"]
            self.assertEqual(content["record_mismatches"], 0)
            self.assertEqual(content["missing_records"], 0)
            self.assertEqual(content["duplicate_records"], 0)
            self.assertEqual(content["null_misclassified_missing"], 0)
            cursor = result["checks"]["cursor_resend"]
            self.assertEqual(cursor["resend_set_problems"], 0)
            self.assertEqual(cursor["resend_missing_shards"], 0)
            drops = result["checks"]["drops"]
            self.assertEqual(drops["unjustified_drops"], 0)
            self.assertEqual(drops["missing_reissue"], 0)
            abandonment = result["checks"]["abandonment_occupancy"]
            self.assertEqual(abandonment["count_mismatches"], 0)
            self.assertEqual(abandonment["residual_abandoned_accounts"], 0)
            self.assertEqual(abandonment["subsequent_requests_affected"], 0)
            self.assertLessEqual(summary["resources"]["peak_rss_mib"], 384.0)
            self.assertLessEqual(summary["latency"]["p95_ms"], 800.0)


if __name__ == "__main__":
    unittest.main()
