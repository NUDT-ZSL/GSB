"""Tests for the fixed-seed trace generator and send-record validation."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from rescue.config import read_jsonl, validate_send_records
from rescue.generator import generate_dataset

from .support import make_config, temp_dir


class GeneratorTests(unittest.TestCase):
    def test_deterministic_same_seed(self) -> None:
        first = temp_dir()
        second = temp_dir()
        cfg_a = make_config(first, seed=777, num_packets=30)
        cfg_b = make_config(second, seed=777, num_packets=30)
        truth_a = generate_dataset(cfg_a, first / "send.jsonl", first / "events.jsonl",
                                    first / "truth.json")
        truth_b = generate_dataset(cfg_b, second / "send.jsonl", second / "events.jsonl",
                                   second / "truth.json")
        self.assertEqual(
            (first / "send.jsonl").read_bytes(), (second / "send.jsonl").read_bytes()
        )
        self.assertEqual(
            (first / "events.jsonl").read_bytes(), (second / "events.jsonl").read_bytes()
        )
        self.assertEqual(truth_a["lost_seqs"], truth_b["lost_seqs"])
        self.assertEqual(truth_a["duplicate_seqs"], truth_b["duplicate_seqs"])

    def test_different_seed_changes_trace(self) -> None:
        dir_a = temp_dir()
        dir_b = temp_dir()
        cfg_a = make_config(dir_a, seed=1, num_packets=40)
        cfg_b = make_config(dir_b, seed=2, num_packets=40)
        generate_dataset(cfg_a, dir_a / "send.jsonl", dir_a / "events.jsonl")
        generate_dataset(cfg_b, dir_b / "send.jsonl", dir_b / "events.jsonl")
        payloads_a = [row["payload_hex"] for row in read_jsonl(dir_a / "send.jsonl")]
        payloads_b = [row["payload_hex"] for row in read_jsonl(dir_b / "send.jsonl")]
        self.assertNotEqual(payloads_a, payloads_b)

    def test_records_contiguous_and_events_ordered(self) -> None:
        work = temp_dir()
        cfg, records, events, truth = None, None, None, None
        cfg = make_config(work, seed=42, num_packets=50, start_seq=2000,
                         loss_rate=0.2, reorder_depth=5, dup_rate=0.2)
        truth = generate_dataset(cfg, cfg["paths"]["send_log"], cfg["paths"]["events"],
                                 cfg["paths"]["truth"])
        records = read_jsonl(cfg["paths"]["send_log"])
        events = read_jsonl(cfg["paths"]["events"])

        self.assertEqual([row["seq"] for row in records], list(range(2000, 2050)))
        self.assertEqual([row["index"] for row in records], list(range(50)))
        # event ids are dense and arrival timestamps non-decreasing
        self.assertEqual([event["event_id"] for event in events], list(range(1, len(events) + 1)))
        timestamps = [event["arrival_ts_ms"] for event in events]
        self.assertEqual(timestamps, sorted(timestamps))
        # every event references a known seq and matching payload
        payload_by_seq = {row["seq"]: row["payload_hex"] for row in records}
        for event in events:
            self.assertIn(event["seq"], payload_by_seq)
            self.assertEqual(event["payload_hex"], payload_by_seq[event["seq"]])
        # truth sets are consistent with the actual arrival counts
        arrival_counts = truth["arrival_count_by_seq"]
        for seq in truth["lost_seqs"]:
            self.assertNotIn(str(seq), arrival_counts)
        for seq in truth["duplicate_seqs"]:
            self.assertGreaterEqual(arrival_counts[str(seq)], 2)
        self.assertEqual(
            len(events),
            truth["num_network_events"],
        )
        # validation reports no problems on a generated trace
        self.assertEqual(validate_send_records(records), [])

    def test_validate_detects_gap_and_duplicate(self) -> None:
        records = [
            {"seq": 1, "send_ts_ms": 0, "payload_hex": "00"},
            {"seq": 2, "send_ts_ms": 10, "payload_hex": "00"},
            {"seq": 4, "send_ts_ms": 20, "payload_hex": "00"},
            {"seq": 4, "send_ts_ms": 30, "payload_hex": "00"},
        ]
        codes = {diag["code"] for diag in validate_send_records(records)}
        self.assertIn("send_seq_gap", codes)
        self.assertIn("send_seq_duplicate", codes)

    def test_truth_file_is_valid_json(self) -> None:
        work = temp_dir()
        cfg = make_config(work)
        generate_dataset(cfg, cfg["paths"]["send_log"], cfg["paths"]["events"],
                         cfg["paths"]["truth"])
        data = json.loads(Path(cfg["paths"]["truth"]).read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "rescue-truth/v1")
        self.assertEqual(data["seed"], 1234)


if __name__ == "__main__":
    unittest.main()
