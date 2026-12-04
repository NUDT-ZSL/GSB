"""核心业务与验收回归测试。"""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from rescue_tunnel.engine import run_engine, split_payload
from rescue_tunnel.ipv6 import normalize_ipv6_prefix
from rescue_tunnel.loader import load_engineering
from rescue_tunnel.matcher import detect_conflicts, find_longest_prefix
from rescue_tunnel.model import (
    DIAG_FRAGMENT_OVER_CAPACITY,
    DIAG_POLICY_CONFLICT,
    DIAG_PREFIX_NO_MATCH,
    DIAG_RETRY_LIMIT,
    DIAG_SUSTAINED_DEGRADATION,
)
from rescue_tunnel.sample_generator import generate_sample, write_sample
from rescue_tunnel.storage import (
    audit_accounting,
    fetch_request_detail,
    initialize_database,
    query_accounting,
)


class SystemTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.engineering_path = cls.root / "engineering.json"
        cls.truth_path = cls.root / "truth.json"
        write_sample(cls.engineering_path, cls.truth_path)
        cls.data = load_engineering(cls.engineering_path)
        cls.run_output = run_engine(cls.data)
        cls.db_path = initialize_database(
            cls.root / "run.sqlite3", cls.data, cls.run_output
        )
        cls.result_by_id = {
            result.request_id: result for result in cls.run_output.results
        }

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_fixed_seed_is_reproducible(self) -> None:
        first_engineering, first_truth = generate_sample()
        second_engineering, second_truth = generate_sample()
        self.assertEqual(first_engineering, second_engineering)
        self.assertEqual(first_truth, second_truth)

    def test_ipv6_host_bits_are_cleared(self) -> None:
        normalized = normalize_ipv6_prefix(
            "2001:db8:0001:ffff:ffff::/48"
        )
        self.assertEqual(
            normalized.normalized,
            "2001:0db8:0001:0000:0000:0000:0000:0000/48",
        )
        self.assertEqual(normalized.prefix_length, 48)
        self.assertTrue(normalized.host_bits_cleared)

    def test_load_errors_isolate_terminals(self) -> None:
        self.assertEqual(
            self.data.excluded_terminals, {"T-MAL", "T-BAD", "T-INV"}
        )
        error_pairs = {
            (error.terminal_id, error.field_path)
            for error in self.data.load_errors
        }
        self.assertIn(("T-MAL", "terminals[13].ipv6"), error_pairs)
        self.assertIn(
            ("T-BAD", "policies[11].ingress_gateway_id"), error_pairs
        )
        self.assertIn(("T-INV", "link_events[5].at_us"), error_pairs)
        self.assertFalse(
            any(
                request.terminal_id in {"T-MAL", "T-BAD", "T-INV"}
                for request in self.data.requests
            )
        )

    def test_equal_length_prefix_winner_is_explicit(self) -> None:
        request = next(
            item
            for item in self.data.requests
            if item.request_id == "Q-EQUAL-01"
        )
        match = find_longest_prefix(request, self.data.policies)
        self.assertEqual(match.winner.policy_id, "P-RED-EQUAL")
        self.assertEqual(
            {item["policy_id"] for item in match.same_length_candidates},
            {"P-RED-EQUAL", "P-BLU-EQUAL"},
        )
        self.assertIn("优先级降序", match.rationale)
        self.assertIn("策略序号升序", match.rationale)

    def test_blackhole_and_no_match(self) -> None:
        blackhole = self.result_by_id["Q-BLACKHOLE-01"]
        self.assertEqual(blackhole.matched_policy_id, "P-BLACKHOLE")
        self.assertIsNone(blackhole.next_hop)
        self.assertEqual(blackhole.diagnosis, DIAG_PREFIX_NO_MATCH)
        no_match = self.result_by_id["Q-NOMATCH-01"]
        self.assertIsNone(no_match.matched_policy_id)
        self.assertEqual(no_match.diagnosis, DIAG_PREFIX_NO_MATCH)

    def test_conflict_detection_and_request_rejection(self) -> None:
        conflicts = detect_conflicts(self.data.policies)
        self.assertEqual({item.relay_id for item in conflicts}, {"R-C1"})
        conflict = conflicts[0]
        self.assertEqual(
            {conflict.source_a["policy_id"], conflict.source_b["policy_id"]},
            {"P-RED-CONFLICT", "P-BLU-CONFLICT"},
        )
        for request_id in ("Q-CONFLICT-01", "Q-CONFLICT-02"):
            result = self.result_by_id[request_id]
            self.assertEqual(result.status, "rejected")
            self.assertEqual(result.diagnosis, DIAG_POLICY_CONFLICT)
            self.assertTrue(result.conflict_sources)
            self.assertEqual(
                result.suggestion["suggested_relays"], ["R-ALT-C"]
            )

    def test_fragment_capacity_and_split_plan(self) -> None:
        result = self.result_by_id["Q-FRAG-01"]
        self.assertTrue(result.needs_split)
        self.assertEqual(result.fragment_count, 7)
        self.assertEqual(result.max_fragments, 4)
        self.assertEqual(result.diagnosis, DIAG_FRAGMENT_OVER_CAPACITY)
        self.assertEqual(
            split_payload(2600, 1376), [1300, 1300]
        )
        success = self.result_by_id["Q-NORMAL-02"]
        self.assertEqual(success.fragment_payloads, [1300, 1300])
        self.assertEqual(success.success_fragments, 2)
        self.assertEqual(success.transferred_bytes, 2600)

    def test_delay_components_reconcile(self) -> None:
        for result in self.run_output.results:
            self.assertEqual(
                result.total_us,
                result.queue_us
                + result.encapsulation_us
                + result.hop_transmission_us
                + result.retrans_wait_us,
                result.request_id,
            )
            self.assertEqual(
                result.component_sum_us, result.total_us, result.request_id
            )
            self.assertEqual(
                result.hop_transmission_us,
                sum(hop["latency_us"] for hop in result.per_hop),
                result.request_id,
            )
            self.assertEqual(
                result.retrans_wait_us,
                sum(hop["outage_wait_us"] for hop in result.per_hop),
                result.request_id,
            )
        self.assertGreater(self.result_by_id["Q-QUEUE-01"].queue_us, 0)

    def test_outage_retry_and_sustained_degradation(self) -> None:
        retry = self.result_by_id["Q-RETRY-01"]
        self.assertEqual(retry.status, "failed")
        self.assertEqual(retry.diagnosis, DIAG_RETRY_LIMIT)
        self.assertEqual(retry.retransmissions, 2)
        self.assertEqual(retry.retry_limit, 1)
        self.assertEqual(
            retry.last_failure_hop["link_id"], "L-E1-E2"
        )
        self.assertEqual(
            retry.suggestion["suggested_relays"], ["R-ALT-E"]
        )
        degraded = self.result_by_id["Q-DEGRADE-01"]
        self.assertEqual(degraded.status, "timeout")
        self.assertEqual(degraded.diagnosis, DIAG_SUSTAINED_DEGRADATION)
        self.assertTrue(degraded.timed_out)
        self.assertEqual(
            degraded.suggestion["suggested_relays"], ["R-ALT-D"]
        )

    def test_sqlite_accounting_and_audit(self) -> None:
        connection = sqlite3.connect(self.db_path)
        try:
            audit = audit_accounting(connection)
            self.assertEqual(audit["status"], "ok")
            self.assertEqual(audit["bad_request_ids"], [])
            filtered = query_accounting(
                connection,
                terminal_id="T-R02",
                material_type="影像",
                from_us=1000,
                to_us=2000,
            )
            self.assertEqual(len(filtered["groups"]), 1)
            group = filtered["groups"][0]
            self.assertEqual(group["request_count"], 1)
            self.assertEqual(group["success_fragments"], 2)
            self.assertEqual(group["transferred_bytes"], 2600)
            detail = fetch_request_detail(connection, "Q-RETRY-01")
            self.assertEqual(detail["status"], "failed")
            self.assertEqual(len(detail["hops"]), 3)
        finally:
            connection.close()

    def test_audit_reports_bad_request_ids(self) -> None:
        corrupted = self.root / "corrupted.sqlite3"
        shutil.copyfile(self.db_path, corrupted)
        connection = sqlite3.connect(corrupted)
        try:
            connection.execute(
                """
                UPDATE requests
                SET total_us = total_us + 1
                WHERE request_id = 'Q-NORMAL-01'
                """
            )
            connection.commit()
            audit = audit_accounting(connection)
            self.assertEqual(audit["status"], "mismatch")
            self.assertIn("Q-NORMAL-01", audit["bad_request_ids"])
        finally:
            connection.close()

    def test_independent_verifier(self) -> None:
        import verify

        report = verify.verify(
            self.engineering_path,
            self.truth_path,
            self.db_path,
            self.root / "verification.json",
        )
        self.assertEqual(report["status"], "ok")
        self.assertGreater(report["check_count"], 200)
        self.assertEqual(report["failure_count"], 0)


if __name__ == "__main__":
    unittest.main()
