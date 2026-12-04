from __future__ import annotations

import contextlib
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from motion_adjudicator.cli import main
from motion_adjudicator.config import validate_config
from motion_adjudicator.errors import ConfigError
from motion_adjudicator.receiver import ReceiverStream, receive_data


class DeterministicCaseTests(unittest.TestCase):
    def test_same_parameters_generate_byte_identical_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            first = Path(tmp) / "case-a"
            second = Path(tmp) / "case-b"
            self.assertEqual(0, main(["generate", "--output-dir", str(first), "--seed", "20261205"]))
            self.assertEqual(0, main(["generate", "--output-dir", str(second), "--seed", "20261205"]))
            for filename in ("events.jsonl", "injection_config.json", "link_truth.jsonl", "generation_manifest.json"):
                self.assertEqual((first / filename).read_bytes(), (second / filename).read_bytes(), filename)

    def test_full_pipeline_covers_required_branches_and_verifies_truth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            case_dir = Path(tmp) / "demo"
            db_path = Path(tmp) / "verdict.db"
            self.assertEqual(0, main(["generate", "--output-dir", str(case_dir)]))
            self.assertEqual(0, main(["adjudicate", "--case-dir", str(case_dir), "--db", str(db_path)]))
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                exit_code = main(["attribute", "--case-dir", str(case_dir), "--db", str(db_path)])
            self.assertEqual(0, exit_code, stderr.getvalue())

            attribution = json.loads((case_dir / "reports" / "attribution.json").read_text(encoding="utf-8"))
            self.assertTrue(attribution["verification_passed"])
            self.assertTrue(all(check["passed"] for check in attribution["verification"]))

            conn = sqlite3.connect(db_path)
            conn.row_factory = sqlite3.Row
            outcome = {
                (row["device_id"], row["device_seq"]): dict(row)
                for row in conn.execute("SELECT * FROM segment_outcomes")
            }

            rto_short = outcome[("DEV-RTO", 1)]
            self.assertEqual("acked", rto_short["status"])
            self.assertEqual("timeout_retransmit", rto_short["trigger_basis"])
            self.assertEqual(1, rto_short["retransmit_count"])
            self.assertEqual(1, rto_short["duplicate_arrival_count"])

            ack_loss = outcome[("DEV-ACK", 1)]
            self.assertEqual("acked", ack_loss["status"])
            self.assertEqual(1, ack_loss["retransmit_count"])

            recovered = outcome[("DEV-LOSS", 1)]
            self.assertEqual("acked", recovered["status"])
            self.assertEqual(3, recovered["retransmit_count"])
            self.assertEqual(3, recovered["timeout_count"])

            fast = outcome[("DEV-REORD", 1)]
            self.assertEqual("acked", fast["status"])
            self.assertEqual("fast_retransmit", fast["trigger_basis"])
            self.assertEqual(1, fast["fast_retrans_count"])

            oow_segment = outcome[("DEV-REORD", 5)]
            self.assertEqual("acked", oow_segment["status"])
            self.assertEqual(1, oow_segment["out_of_window_count"])
            self.assertEqual("timeout_retransmit", oow_segment["trigger_basis"])

            dead = outcome[("DEV-DEAD", 1)]
            self.assertEqual("abandoned", dead["status"])
            self.assertEqual("abandoned", dead["trigger_basis"])
            self.assertEqual(4, dead["retransmit_count"])

            summary = dict(conn.execute("SELECT * FROM meta").fetchall())
            self.assertEqual("20261205", summary["seed"])
            self.assertEqual(48, conn.execute("SELECT COUNT(*) FROM receiver_deliveries").fetchone()[0])
            self.assertEqual(12, conn.execute("SELECT COUNT(*) FROM sequence_comparison WHERE delivered_to_ledger=0").fetchone()[0])
            self.assertEqual([], conn.execute(
                "SELECT event_id FROM receiver_deliveries GROUP BY event_id HAVING COUNT(*) > 1"
            ).fetchall())

            roots = {
                (row["device_id"], row["device_seq"], row["anomaly_type"]): row["root_cause_code"]
                for row in conn.execute("SELECT * FROM attribution_findings")
            }
            self.assertIn(("DEV-RTO", 1, "retransmission_trigger"), roots)
            self.assertEqual(
                "rto_too_short_pseudo_retransmit",
                roots[("DEV-RTO", 1, "retransmission_trigger")],
            )
            self.assertEqual(
                "ack_loss_pseudo_timeout",
                roots[("DEV-ACK", 1, "retransmission_trigger")],
            )
            self.assertEqual(
                "reorder_within_window_fast_retrans",
                roots[("DEV-REORD", 1, "retransmission_trigger")],
            )
            self.assertEqual(
                "reorder_out_of_window",
                roots[("DEV-REORD", 5, "out_of_window")],
            )
            conn.close()


class ReceiverWindowTests(unittest.TestCase):
    def test_dedup_reorder_buffer_and_out_of_window(self) -> None:
        config = {"reorder_window": 3}
        result = {
            "deliveries": [], "duplicates": [], "out_of_window": [],
            "receiver_events": [],
        }
        stream = ReceiverStream("DEV-T", "SEG-T", 3)

        def event(seq: int) -> dict:
            return {"event_id": f"E{seq}", "send_seq": seq, "device_id": "DEV-T",
                    "device_seq": seq, "segment_id": "SEG-T", "payload_bytes": 10}

        ack2 = receive_data(stream, event(2), 0, 10, config, result)
        ack3 = receive_data(stream, event(3), 0, 20, config, result)
        ack4 = receive_data(stream, event(4), 0, 30, config, result)
        self.assertEqual("duplicate_gap", ack2["ack_kind"])
        self.assertEqual("out_of_order_gap", ack2["dup_reason"])
        self.assertEqual("duplicate_gap", ack3["ack_kind"])
        self.assertEqual("reorder_out_of_window", ack4["dup_reason"])
        self.assertEqual(1, len(result["out_of_window"]))

        ack1 = receive_data(stream, event(1), 0, 40, config, result)
        self.assertEqual("cumulative_new", ack1["ack_kind"])
        self.assertEqual([1, 2, 3], ack1["acked_device_seqs"])
        self.assertEqual(3, len(result["deliveries"]))

        duplicate = receive_data(stream, event(1), 1, 50, config, result)
        self.assertEqual("duplicate_after_delivery", duplicate["ack_kind"])
        self.assertEqual(1, len(result["duplicates"]))
        self.assertEqual(3, len(result["deliveries"]))


class ConfigValidationTests(unittest.TestCase):
    def test_inverted_rto_bounds_raise_e_config(self) -> None:
        config = {
            "seed": 1, "device_count": 1, "events_per_device": 1,
            "send_interval_ms": 4, "payload_min_bytes": 1, "payload_max_bytes": 2,
            "base_latency_ms": 1, "latency_jitter_ms": 0, "loss_rate": 0.1,
            "reorder_depth": 1, "ack_loss_rate": 0.1, "reorder_window": 2,
            "rto_initial_ms": 24, "rto_min_ms": 100, "rto_max_ms": 20,
            "backoff_factor": 2.0, "fast_retransmit_threshold": 3,
            "max_retransmissions": 4,
            "segments": [{"segment_id": "S1", "device_ids": ["D1"]}],
        }
        with self.assertRaises(ConfigError) as ctx:
            validate_config(config)
        self.assertEqual("E_CONFIG", ctx.exception.code)

    def test_missing_key_raises_e_config(self) -> None:
        with self.assertRaises(ConfigError) as ctx:
            validate_config({"seed": 1})
        self.assertEqual("E_CONFIG", ctx.exception.code)

    def test_cli_reports_e_config_exit_code(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            case_dir = Path(tmp) / "bad-case"
            case_dir.mkdir()
            bad_config = {
                "seed": 1, "device_count": 1, "events_per_device": 1,
                "send_interval_ms": 4, "payload_min_bytes": 1, "payload_max_bytes": 2,
                "base_latency_ms": 1, "latency_jitter_ms": 0, "loss_rate": 0.1,
                "reorder_depth": 1, "ack_loss_rate": 0.1, "reorder_window": 2,
                "rto_initial_ms": 24, "rto_min_ms": 100, "rto_max_ms": 20,
                "backoff_factor": 2.0, "fast_retransmit_threshold": 3,
                "max_retransmissions": 4,
                "segments": [{"segment_id": "S1", "device_ids": ["D1"]}],
            }
            (case_dir / "injection_config.json").write_text(json.dumps(bad_config), encoding="utf-8")
            stderr = io.StringIO()
            with contextlib.redirect_stderr(stderr):
                code = main(["adjudicate", "--case-dir", str(case_dir), "--db", str(Path(tmp) / "x.db")])
            self.assertEqual(2, code)
            self.assertIn("E_CONFIG", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()
