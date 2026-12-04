"""Kernel vs independent reference equivalence and exact protocol scenarios."""
from __future__ import annotations

import unittest

from rescue.compare import compare_reports, cross_check_truth

from .support import (
    generate_in,
    make_records_and_events,
    run_main_full,
    run_ref_full,
    temp_dir,
)


class GeneratedTraceEquivalenceTests(unittest.TestCase):
    def test_default_like_config_matches_reference_and_truth(self) -> None:
        work = temp_dir()
        cfg, records, events, truth = generate_in(
            work, seed=20261205, num_packets=80, start_seq=1001,
            send_interval_ms=40, base_delay_ms=12, jitter_ms=8,
            loss_rate=0.18, reorder_depth=4, dup_rate=0.10, dup_delay_ms=70,
            window_w=16, timeout_ms=200, max_timeouts=3,
        )
        main_report = run_main_full(cfg, records, events)
        ref_report = run_ref_full(cfg, records, events)
        result = compare_reports(main_report, ref_report)
        self.assertTrue(result["match"], msg=result["mismatches"][:5])
        truth_check = cross_check_truth(main_report, truth)
        self.assertTrue(truth_check["all_passed"], msg=truth_check["discrepancies"])
        # Expected headline numbers for the locked fixed seed.
        self.assertEqual(main_report["delivered_count"], 66)
        self.assertEqual(main_report["unrecoverable_set"], truth["lost_seqs"])
        self.assertEqual(main_report["duplicate_set"], truth["duplicate_seqs"])
        self.assertEqual(main_report["retrans_request_total"], 3 * len(truth["lost_seqs"]))

    def test_many_seeds_and_param_sets_agree(self) -> None:
        param_sets = [
            dict(seed=1, loss_rate=0.0, reorder_depth=0, dup_rate=0.0,
                 window_w=4, timeout_ms=50, max_timeouts=2),
            dict(seed=2, loss_rate=0.35, reorder_depth=6, dup_rate=0.3,
                 window_w=10, timeout_ms=80, max_timeouts=2),
            dict(seed=3, loss_rate=0.5, reorder_depth=2, dup_rate=0.0,
                 window_w=3, timeout_ms=30, max_timeouts=4),
            dict(seed=42, loss_rate=0.05, reorder_depth=8, dup_rate=0.25,
                 window_w=12, timeout_ms=100, max_timeouts=3),
            dict(seed=999, loss_rate=0.9, reorder_depth=1, dup_rate=0.5,
                 window_w=2, timeout_ms=20, max_timeouts=2),
        ]
        for overrides in param_sets:
            with self.subTest(overrides=overrides):
                work = temp_dir()
                cfg, records, events, _truth = generate_in(work, num_packets=40, **overrides)
                main_report = run_main_full(cfg, records, events)
                ref_report = run_ref_full(cfg, records, events)
                result = compare_reports(main_report, ref_report)
                self.assertTrue(
                    result["match"],
                    msg=f"params={overrides} mismatches={result['mismatches'][:5]}",
                )
                # Every seq ends in exactly one final status.
                delivered = set(main_report["delivered_sorted"])
                unrec = set(main_report["unrecoverable_set"])
                self.assertEqual(len(delivered | unrec), len(records))
                self.assertTrue(delivered.isdisjoint(unrec))


class HandcraftedScenarioTests(unittest.TestCase):
    def _run_both(self, cfg, records, events):
        main_report = run_main_full(cfg, records, events, db_path=temp_dir() / "h.db")
        ref_report = run_ref_full(cfg, records, events)
        comparison = compare_reports(main_report, ref_report)
        self.assertTrue(comparison["match"], msg=comparison["mismatches"][:8])
        return main_report, ref_report

    def test_perfect_in_order_delivery(self) -> None:
        cfg = {
            "window_w": 8, "timeout_ms": 50, "max_timeouts": 2,
            "seed": 1, "session_id": "HAND",
        }
        events = [
            {"seq": 100, "arrival_ts_ms": 5},
            {"seq": 101, "arrival_ts_ms": 105},
            {"seq": 102, "arrival_ts_ms": 205},
            {"seq": 103, "arrival_ts_ms": 305},
            {"seq": 104, "arrival_ts_ms": 405},
        ]
        records, events = make_records_and_events(range(100, 105), events,
                                                  send_ts={s: (s - 100) * 100 for s in range(100, 105)})
        report, _ = self._run_both(cfg, records, events)
        self.assertEqual(report["delivered_sorted"], [100, 101, 102, 103, 104])
        self.assertEqual(report["completeness"], 1.0)
        self.assertEqual(report["duplicate_count"], 0)
        self.assertEqual(report["ooo_count"], 0)
        self.assertEqual(report["unrecoverable_set"], [])
        self.assertEqual(report["retrans_request_total"], 0)

    def test_reorder_duplicates_and_timeout_then_recovery(self) -> None:
        # W=4, RTO=100, max=3; all hand records have send_ts=0 so the first
        # deadlines of the initial window are all t=100.
        cfg = {"window_w": 4, "timeout_ms": 100, "max_timeouts": 3,
               "seed": 2, "session_id": "HAND"}
        events = [
            {"seq": 2, "arrival_ts_ms": 20},    # out-of-order buffered
            {"seq": 1, "arrival_ts_ms": 30},    # delivers 1 then cascades 2
            {"seq": 2, "arrival_ts_ms": 40},    # duplicate of delivered 2
            {"seq": 3, "arrival_ts_ms": 50},    # delivers 3
            {"seq": 3, "arrival_ts_ms": 60},    # duplicate of delivered 3
            {"seq": 5, "arrival_ts_ms": 70},    # out-of-order buffered
            {"seq": 5, "arrival_ts_ms": 80},    # duplicate of buffered 5
            {"seq": 4, "arrival_ts_ms": 150},   # head gap; timers for 4 and 6 fire
            {"seq": 6, "arrival_ts_ms": 250},   # 6 timed out once at 230 then arrives
        ]
        records, events = make_records_and_events(range(1, 7), events)
        report, _ = self._run_both(cfg, records, events)

        self.assertEqual(report["delivered_sorted"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(report["completeness"], 1.0)
        self.assertEqual(report["duplicate_count"], 3)
        self.assertEqual(report["duplicate_set"], [2, 3, 5])
        self.assertEqual(
            [(d["seq"], d["reason"]) for d in report["duplicate_arrivals"]],
            [(2, "already_delivered"), (3, "already_delivered"), (5, "already_buffered")],
        )
        self.assertEqual(report["ooo_count"], 2)
        self.assertEqual(
            [(e["seq"], e["gap"]) for e in report["ooo_events"]],
            [(2, 1), (5, 1)],
        )
        self.assertEqual(report["unrecoverable_set"], [])
        # Timeout firings: seq4 once at 100; seq6 at 130 (count1) and 230 (count2).
        self.assertEqual(
            [(t["seq"], t["fired_at_ms"], t["timeout_count"])
             for t in report["timeout_events"]],
            [(4, 100, 1), (6, 130, 1), (6, 230, 2)],
        )
        self.assertEqual(report["retrans_request_total"], 3)
        # Every request is cleared once its seq arrives; nothing pending at end.
        self.assertEqual(report["pending_requests"], [])

    def test_max_timeouts_marks_unrecoverable_and_skips(self) -> None:
        cfg = {"window_w": 2, "timeout_ms": 10, "max_timeouts": 2,
               "seed": 3, "session_id": "HAND"}
        events = [{"seq": 1, "arrival_ts_ms": 5}]
        records, events = make_records_and_events(range(1, 5), events)
        report, _ = self._run_both(cfg, records, events)

        self.assertEqual(report["delivered_sorted"], [1])
        self.assertEqual(report["completeness"], 0.25)
        self.assertEqual(report["unrecoverable_set"], [2, 3, 4])
        self.assertEqual(report["retrans_request_total"], 6)
        by_seq = {row["seq"]: row for row in report["unrecoverable_records"]}
        self.assertEqual(by_seq[2]["last_timeout_ms"], 20)
        self.assertEqual(by_seq[2]["timeout_count"], 2)
        self.assertEqual(by_seq[3]["last_timeout_ms"], 25)
        self.assertEqual(by_seq[4]["last_timeout_ms"], 40)
        # The expected pointer walked past every skipped seq to the session end.
        self.assertEqual(report["final_expected_seq"], 5)

    def test_out_of_range_and_beyond_window_are_diagnosed(self) -> None:
        # Session spans seq 1..10; after seq 1 is delivered expected=2 and the
        # W=4 window top is 5, so seq 10 is in-range but beyond the window.
        cfg = {"window_w": 4, "timeout_ms": 100, "max_timeouts": 2,
               "seed": 4, "session_id": "HAND"}
        events = [
            {"seq": 99, "arrival_ts_ms": 10},   # outside session range
            {"seq": 1, "arrival_ts_ms": 20},    # in order
            {"seq": 10, "arrival_ts_ms": 30},   # beyond window top (expected=2, top=5)
        ]
        records, events = make_records_and_events(range(1, 11), events)
        report, _ = self._run_both(cfg, records, events)
        kinds = {(d["kind"], d["seq"]) for d in report["diagnostics"]}
        self.assertIn(("seq_out_of_range", 99), kinds)
        self.assertIn(("beyond_window", 10), kinds)
        self.assertEqual(report["counters"]["out_of_range"], 1)
        self.assertEqual(report["counters"]["beyond_window"], 1)
        # The rejected datagrams never enter delivery; the drain then resolves
        # every remaining session seq via the timeout/unrecoverable path.
        self.assertEqual(report["delivered_sorted"], [1])
        self.assertEqual(report["final_expected_seq"], 11)

    def test_late_arrival_after_unrecoverable_does_not_roll_back(self) -> None:
        # W=2 RTO=10 max=2: seq2 exhausts at t=20 and is skipped; a late copy
        # of seq2 at t=25 is recorded as late-after-unrecoverable.
        cfg = {"window_w": 2, "timeout_ms": 10, "max_timeouts": 2,
               "seed": 5, "session_id": "HAND"}
        events = [
            {"seq": 1, "arrival_ts_ms": 5},
            {"seq": 2, "arrival_ts_ms": 25},
        ]
        records, events = make_records_and_events(range(1, 3), events)
        report, _ = self._run_both(cfg, records, events)
        self.assertEqual(report["delivered_sorted"], [1])
        self.assertEqual(report["unrecoverable_set"], [2])
        self.assertEqual(report["counters"]["late_unrecoverable"], 1)
        self.assertTrue(any(d["kind"] == "late_after_unrecoverable" and d["seq"] == 2
                            for d in report["diagnostics"]))


if __name__ == "__main__":
    unittest.main()
