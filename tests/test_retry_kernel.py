from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import generate_samples
import retry_kernel


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "sample_data"


def by_type(records: list[dict], record_type: str) -> list[dict]:
    return [record for record in records if record["record_type"] == record_type]


class SamplePipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = retry_kernel.run_files(
            SAMPLE / "requests.jsonl",
            SAMPLE / "proxy_logs.jsonl",
            SAMPLE / "failure_events.jsonl",
            SAMPLE / "retry_policy.json",
        )
        cls.decisions = {
            record["request_id"]: record
            for record in by_type(cls.result.records, "request_decision")
        }
        cls.comparisons = {
            record["request_id"]: record
            for record in by_type(cls.result.records, "baseline_comparison")
        }
        cls.reviews = {
            record["request_id"]: record
            for record in by_type(cls.result.records, "manual_review")
        }
        cls.attributions = {
            record["event_id"]: record
            for record in by_type(cls.result.records, "fault_attribution")
        }

    def test_idempotency_rules_and_basis(self) -> None:
        self.assertTrue(self.decisions["req-001"]["idempotent"])
        self.assertTrue(self.decisions["req-002"]["idempotent"])
        self.assertTrue(self.decisions["req-004"]["idempotent"])
        self.assertTrue(self.decisions["req-005"]["idempotent"])
        self.assertTrue(self.decisions["req-007"]["idempotent"])
        self.assertFalse(self.decisions["req-003"]["idempotent"])
        self.assertFalse(self.decisions["req-012"]["idempotent"])

        req003 = self.decisions["req-003"]["idempotency_basis"]
        self.assertTrue(req003["body_digest_present"])
        self.assertTrue(req003["idempotency_key_present"])
        self.assertFalse(req003["idempotency_key_matches_body_digest"])

        req012 = self.decisions["req-012"]["idempotency_basis"]
        self.assertFalse(req012["method_semantics_allowed"])
        self.assertTrue(req012["body_digest_present"])

        req005 = self.decisions["req-005"]["idempotency_basis"]
        self.assertTrue(req005["method_semantics_allowed"])
        self.assertEqual(req005["method_semantics_source"], "request")

    def test_partial_execution_rules_and_byte_evidence(self) -> None:
        req003 = self.decisions["req-003"]["partial_execution_basis"]
        self.assertTrue(req003["bytes_incomplete"])
        self.assertEqual(req003["sent_bytes"], 1_024)
        self.assertEqual(req003["body_total_bytes"], 4_096)

        req004 = self.decisions["req-004"]["partial_execution_basis"]
        self.assertTrue(req004["bytes_incomplete"])
        self.assertTrue(req004["headers_incomplete_after_interrupt"])
        self.assertEqual(req004["sent_bytes"], 2_048)
        self.assertEqual(req004["body_total_bytes"], 8_192)

        req007 = self.decisions["req-007"]["partial_execution_basis"]
        self.assertFalse(req007["bytes_incomplete"])
        self.assertTrue(req007["headers_incomplete_after_interrupt"])
        self.assertGreater(req007["response_header_bytes"], 0)
        self.assertEqual(req007["sent_bytes"], req007["body_total_bytes"])

        self.assertFalse(self.decisions["req-002"]["partially_executed"])
        self.assertFalse(self.decisions["req-011"]["partially_executed"])

    def test_retry_limit_and_attempt_sequence(self) -> None:
        attempts = by_type(self.result.records, "retry_attempt")
        req005 = [
            record for record in attempts if record["request_id"] == "req-005"
        ]
        req006 = [
            record for record in attempts if record["request_id"] == "req-006"
        ]
        self.assertEqual([record["attempt"] for record in req005], [0, 1, 2])
        self.assertEqual(
            [record["outcome"] for record in req005],
            ["failure", "failure", "success"],
        )
        self.assertEqual([record["attempt"] for record in req006], [0, 1, 2, 3])
        self.assertEqual(
            self.decisions["req-006"]["review_reason_codes"],
            ["retry_limit_reached"],
        )
        self.assertEqual(self.decisions["req-006"]["final_status"], "failure")

    def test_persistent_fault_and_retry_events_are_not_double_counted(self) -> None:
        self.assertEqual(self.attributions["evt-013"]["classification"], "persistent")
        self.assertEqual(self.attributions["evt-013"]["failure_sequence"], 3)
        self.assertFalse(self.attributions["evt-012"]["counted_for_threshold"])
        self.assertTrue(self.attributions["evt-012"]["retry_suppressed_as_duplicate"])
        self.assertEqual(self.decisions["req-009"]["fault_classification"], "persistent")
        self.assertFalse(self.decisions["req-009"]["retry_allowed"])

    def test_half_open_window_boundary(self) -> None:
        before = self.attributions["evt-017"]
        boundary = self.attributions["evt-018"]
        after = self.attributions["evt-019"]
        persistent = self.attributions["evt-020"]
        self.assertEqual(before["window_index"], 0)
        self.assertEqual(boundary["window_index"], 1)
        self.assertEqual(before["window_end_epoch_ms"], boundary["window_start_epoch_ms"])
        self.assertEqual(attributions_timestamp(boundary), boundary["window_start_epoch_ms"])
        self.assertEqual(after["window_index"], 1)
        self.assertEqual(persistent["classification"], "persistent")
        self.assertEqual(persistent["threshold_basis_event_ids"], ["evt-018", "evt-019", "evt-020"])

    def test_baseline_difference_scope(self) -> None:
        diff = next(
            record
            for record in by_type(self.result.records, "retry_difference_summary")
        )
        self.assertEqual(
            diff["retry_to_success_request_ids"],
            [
                "req-002",
                "req-005",
                "req-008",
                "req-011",
                "req-013",
                "req-014",
                "req-015",
            ],
        )
        self.assertEqual(diff["still_failed_request_ids"], ["req-006"])
        self.assertEqual(
            diff["retry_prohibited_request_ids"],
            ["req-003", "req-004", "req-007", "req-009", "req-012", "req-016"],
        )
        self.assertTrue(
            all(
                comparison["difference_allowed"]
                for comparison in self.comparisons.values()
            )
        )
        consistency = next(
            record
            for record in by_type(self.result.records, "baseline_consistency")
        )
        self.assertTrue(consistency["consistent"])
        self.assertEqual(consistency["conflict_request_ids"], [])

    def test_manual_review_reason_order_and_evidence(self) -> None:
        self.assertEqual(
            [item["reason_code"] for item in self.reviews["req-003"]["reasons"]],
            ["non_idempotent", "suspected_partial_execution"],
        )
        self.assertEqual(
            [item["reason_label"] for item in self.reviews["req-003"]["reasons"]],
            ["非幂等", "疑似部分执行"],
        )
        self.assertEqual(
            set(self.reviews),
            {
                "req-003",
                "req-004",
                "req-006",
                "req-007",
                "req-009",
                "req-012",
                "req-016",
            },
        )
        for review in self.reviews.values():
            self.assertTrue(review["evidence_log_ids"])
            self.assertTrue(review["reasons"])
            order = [
                retry_kernel.REASON_ORDER.index(item["reason_code"])
                for item in review["reasons"]
            ]
            self.assertEqual(order, sorted(order))

    def test_summary_totals_and_consistency(self) -> None:
        summaries = by_type(self.result.records, "summary")
        total = next(
            record
            for record in summaries
            if record["dimension"] == "total" and record["key"] == "total"
        )
        self.assertEqual(total["request_count"], 15)
        self.assertEqual(total["retryable_count"], 8)
        self.assertEqual(total["non_retryable_count"], 6)
        self.assertEqual(total["initial_success_count"], 1)
        self.assertEqual(total["transient_count"], 12)
        self.assertEqual(total["persistent_count"], 2)
        self.assertEqual(total["retry_success_count"], 7)
        self.assertEqual(total["final_failure_count"], 7)
        self.assertEqual(
            total["retryable_count"]
            + total["non_retryable_count"]
            + total["initial_success_count"],
            total["request_count"],
        )
        consistency = next(
            record
            for record in by_type(self.result.records, "summary_consistency")
        )
        self.assertTrue(consistency["consistent"])
        self.assertEqual(consistency["differences"], [])

    def test_response_field_order_is_fixed(self) -> None:
        expected = [
            "record_type",
            "request_id",
            "sequence",
            "method",
            "artifact_url",
            "body_sha256",
            "idempotency_key",
            "body_total_bytes",
            "idempotent",
            "idempotency_basis",
            "partially_executed",
            "partial_execution_basis",
            "initial_log_id",
            "initial_outcome",
            "initial_status_code",
            "terminal_attempt",
            "terminal_log_id",
            "last_failure_event_id",
            "last_failure_event_type",
            "fault_classification",
            "fault_event_ids",
            "retry_eligible",
            "retry_allowed",
            "retry_attempt_count",
            "retry_denial_reasons",
            "review_reason_codes",
            "final_status",
            "evidence_log_ids",
            "evidence_event_ids",
        ]
        self.assertEqual(
            list(by_type(self.result.records, "request_decision")[0]),
            expected,
        )
        for record_type in (
            "run_metadata",
            "fault_attribution",
            "retry_attempt",
            "baseline_comparison",
            "manual_review",
            "summary",
            "summary_consistency",
            "baseline_consistency",
        ):
            signatures = {
                tuple(record)
                for record in by_type(self.result.records, record_type)
            }
            self.assertEqual(len(signatures), 1, record_type)


def attributions_timestamp(record: dict) -> int:
    return record["timestamp_epoch_ms"]


class DeterminismTest(unittest.TestCase):
    def test_sample_generator_is_reproducible(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory)
            generate_samples.write_sample(output)
            for name in (
                "requests.jsonl",
                "proxy_logs.jsonl",
                "failure_events.jsonl",
                "retry_policy.json",
            ):
                self.assertEqual(
                    (output / name).read_bytes(),
                    (SAMPLE / name).read_bytes(),
                    name,
                )

    def test_repeated_runs_are_byte_identical(self) -> None:
        first = retry_kernel.run_files(
            SAMPLE / "requests.jsonl",
            SAMPLE / "proxy_logs.jsonl",
            SAMPLE / "failure_events.jsonl",
            SAMPLE / "retry_policy.json",
        )
        second = retry_kernel.run_files(
            SAMPLE / "requests.jsonl",
            SAMPLE / "proxy_logs.jsonl",
            SAMPLE / "failure_events.jsonl",
            SAMPLE / "retry_policy.json",
        )
        first_bytes = retry_kernel.serialize_records(first.records)
        second_bytes = retry_kernel.serialize_records(second.records)
        self.assertEqual(first_bytes, second_bytes)
        for line in first_bytes.decode("utf-8").splitlines():
            self.assertIsInstance(json.loads(line), dict)
        self.assertEqual(first_bytes, (ROOT / "result.jsonl").read_bytes())

    def test_cli_file_and_stdout_outputs_match(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "result.jsonl"
            exit_code = retry_kernel.main(["--output", str(output)])
            self.assertEqual(exit_code, 0)
            self.assertEqual(
                output.read_bytes(),
                retry_kernel.serialize_records(
                    retry_kernel.run_files(
                        SAMPLE / "requests.jsonl",
                        SAMPLE / "proxy_logs.jsonl",
                        SAMPLE / "failure_events.jsonl",
                        SAMPLE / "retry_policy.json",
                    ).records
                ),
            )


class EventReclassificationTest(unittest.TestCase):
    def test_retry_type_is_reclassified_without_extra_threshold_count(self) -> None:
        requests = [
            {
                "request_id": "r1",
                "sequence": 1,
                "method": "GET",
                "artifact_url": "https://repo.example/a",
                "body_total_bytes": 0,
            }
        ]
        logs = [
            {
                "log_id": "l1",
                "request_id": "r1",
                "attempt": 0,
                "outcome": "failure",
                "event_id": "e1",
                "response_headers_complete": False,
                "connection_interrupted": True,
            },
            {
                "log_id": "l2",
                "request_id": "r1",
                "attempt": 1,
                "outcome": "failure",
                "status_code": 500,
                "event_id": "e2",
                "response_headers_complete": True,
            },
        ]
        events = [
            {
                "event_id": "e1",
                "request_id": "r1",
                "attempt": 0,
                "artifact_url": "https://repo.example/a",
                "event_type": "connection_reset",
                "timestamp_ms": 1_000,
            },
            {
                "event_id": "e2",
                "request_id": "r1",
                "attempt": 1,
                "artifact_url": "https://repo.example/a",
                "event_type": "http_500",
                "timestamp_ms": 2_000,
            },
        ]
        policy = {
            "max_retries": 3,
            "failure_window_seconds": 300,
            "persistent_failure_threshold": 3,
            "window_origin_epoch_ms": 0,
        }
        result = retry_kernel.build_pipeline(requests, logs, events, policy)
        decision = by_type(result.records, "request_decision")[0]
        attrs = {
            record["event_id"]: record
            for record in by_type(result.records, "fault_attribution")
        }
        self.assertEqual(attrs["e1"]["classification"], "transient")
        self.assertEqual(attrs["e2"]["classification"], "persistent")
        self.assertEqual(attrs["e2"]["classification_basis"], "event_type_persistent")
        self.assertFalse(attrs["e2"]["counted_for_threshold"])
        self.assertEqual(attrs["e2"]["window_failure_count"], 1)
        self.assertEqual(decision["retry_attempt_count"], 1)
        self.assertEqual(decision["fault_classification"], "persistent")
        self.assertEqual(
            decision["review_reason_codes"], ["persistent_failure"]
        )

    def test_initial_success_on_non_idempotent_request_is_not_a_conflict(self) -> None:
        requests = [
            {
                "request_id": "r1",
                "sequence": 1,
                "method": "POST",
                "artifact_url": "https://repo.example/a",
                "body_total_bytes": 0,
            }
        ]
        logs = [
            {
                "log_id": "l1",
                "request_id": "r1",
                "attempt": 0,
                "outcome": "success",
                "status_code": 200,
                "response_headers_complete": True,
            }
        ]
        result = retry_kernel.build_pipeline(
            requests,
            logs,
            [],
            {
                "max_retries": 3,
                "failure_window_seconds": 300,
                "persistent_failure_threshold": 3,
            },
        )
        comparison = by_type(result.records, "baseline_comparison")[0]
        consistency = by_type(result.records, "baseline_consistency")[0]
        self.assertFalse(comparison["conflict"])
        self.assertEqual(comparison["difference_category"], "unchanged_success")
        self.assertTrue(consistency["consistent"])


if __name__ == "__main__":
    unittest.main()
