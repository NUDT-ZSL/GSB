from __future__ import annotations

import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from coldchain_link.common import D
from coldchain_link.generator import generate_samples
from coldchain_link.loader import load_inputs
from coldchain_link.pipeline import execute_pipeline
from coldchain_link.queueing import PriorityShapeQueue, QueuedEvent
from coldchain_link.storage import query_events, query_table
from coldchain_link.token_bucket import TokenBucket
from coldchain_link.verification import verify_sample

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"


def make_config(version: str, rate: str = "2.000", burst: str = "6.000", effective: str = "0.000"):
    from coldchain_link.model import LinkConfigVersion

    return LinkConfigVersion.from_dict(
        {
            "config_version": version,
            "effective_at": effective,
            "token_refill_rate": rate,
            "burst_capacity": burst,
            "window_seconds": "10.000",
            "queue_capacity": 12,
            "one_way_delay_seconds": "1.500",
            "freshness_seconds": "16.000",
        }
    )


class TokenBucketTests(unittest.TestCase):
    def test_decimal_refill_consume_and_config_change_preserves_tokens(self) -> None:
        first = make_config("A", rate="1.000", burst="3.000")
        second = make_config("B", rate="2.000", burst="5.000", effective="2.000")
        bucket = TokenBucket([first, second])
        self.assertEqual(bucket.tokens, Decimal("3.000"))

        before, after = bucket.consume(Decimal("1"))
        self.assertEqual((before, after), (Decimal("3.000"), Decimal("2.000")))
        bucket.roll_to(Decimal("1.000"))
        self.assertEqual(bucket.tokens, Decimal("3.000"))

        changes: list[dict] = []
        bucket.roll_to(Decimal("2.000"), on_change=changes.append)
        self.assertEqual(len(changes), 1)
        self.assertEqual(changes[0]["old_config_version"], "A")
        self.assertEqual(changes[0]["new_config_version"], "B")
        self.assertEqual(D(changes[0]["tokens_preserved"]), Decimal("3.000"))
        self.assertEqual(bucket.config.config_version, "B")
        self.assertEqual(bucket.tokens, Decimal("3.000"))

        bucket.roll_to(Decimal("2.500"))
        self.assertEqual(bucket.tokens, Decimal("4.000"))
        _, remaining = bucket.consume(Decimal("1.000"))
        self.assertEqual(remaining, Decimal("3.000"))
        self.assertIsInstance(remaining, Decimal)

    def test_capacity_decrease_retains_excess_until_consumed(self) -> None:
        first = make_config("A", burst="6.000")
        second = make_config("B", rate="1.000", burst="2.000", effective="1.000")
        bucket = TokenBucket([first, second])
        bucket.consume(Decimal("1"))
        bucket.roll_to(Decimal("1.000"))
        self.assertEqual(bucket.tokens, Decimal("6.000"))
        bucket.roll_to(Decimal("1.000"))
        self.assertEqual(bucket.config.config_version, "B")
        self.assertEqual(bucket.tokens, Decimal("6.000"))
        for _ in range(4):
            bucket.consume(Decimal("1"))
        bucket.roll_to(Decimal("2.000"))
        self.assertEqual(bucket.tokens, Decimal("2.000"))


class QueueOrderTests(unittest.TestCase):
    def make_item(self, seq: int, priority: str, collected: str, deadline: str = "99.000") -> QueuedEvent:
        from coldchain_link.model import CargoEvent

        rank = {"HIGH": 1, "MEDIUM": 2, "LOW": 3}[priority]
        event = CargoEvent(
            event_id=f"EVT-{seq}",
            cargo_key=f"KEY-{seq}",
            cabin_id="C01",
            sequence_no=seq,
            collected_at=D(collected),
            sent_at=D("1.000"),
            priority=priority,
            priority_rank=rank,
            input_index=seq,
            token_cost=Decimal("1"),
        )
        return QueuedEvent(event=event, deadline_at=D(deadline), enqueued_at=D("1.000"), config_version="A")

    def test_dequeue_order_priority_collection_sequence(self) -> None:
        queue = PriorityShapeQueue()
        queue.push(self.make_item(30, "LOW", "0.300"))
        queue.push(self.make_item(10, "HIGH", "0.900"))
        queue.push(self.make_item(20, "HIGH", "0.100"))
        queue.push(self.make_item(21, "HIGH", "0.100"))
        order = [queue.pop_head().event.sequence_no for _ in range(4)]
        self.assertEqual(order, [20, 21, 10, 30])

    def test_victim_prefers_low_priority_oldest_then_expired_worst(self) -> None:
        queue = PriorityShapeQueue()
        queue.push(self.make_item(1, "HIGH", "0.100", deadline="100"))
        queue.push(self.make_item(2, "LOW", "0.500", deadline="100"))
        queue.push(self.make_item(3, "LOW", "0.200", deadline="100"))
        victim = queue.victim(D("5.000"))
        self.assertEqual(victim.event.sequence_no, 3)

        queue.remove("EVT-3")
        queue.push(self.make_item(4, "LOW", "0.900", deadline="4.000"))
        victim = queue.victim(D("5.000"))
        self.assertEqual(victim.event.sequence_no, 4)


class SampleEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.bundle = load_inputs(SAMPLES)

    def test_fixed_sample_accepts_and_rejects_expected_records(self) -> None:
        self.assertEqual(self.bundle.raw_event_count, 91)
        self.assertEqual(len(self.bundle.events), 86)
        self.assertEqual(
            [item.event_id for item in self.bundle.rejections],
            ["EVT-9001", "EVT-9002", "EVT-DUP-107", "EVT-9003", "EVT-9004"],
        )
        self.assertIn("C99", self.bundle.cabin_distribution_received)

    def test_pipeline_counts_and_sqlite_readback(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coldchain-test-") as temp:
            db = Path(temp) / "test.db"
            output = Path(temp) / "out"
            pipeline = execute_pipeline(SAMPLES, output, db, run_id="UNIT-TEST-RUN")
            result = pipeline["result"]
            self.assertTrue(result["conservation_ok"])
            self.assertEqual(result["counts"], {"accepted": 86, "sent": 63, "dropped": 19, "timeout": 4, "unresolved": 0})
            self.assertEqual([d["event_id"] for d in result["drop_records"] if d["reason_code"] == "queue_full"], [
                "EVT-0111", "EVT-0112", "EVT-0113", "EVT-0114", "EVT-0115", "EVT-0116", "EVT-0117", "EVT-0118",
                "EVT-0407", "EVT-0408", "EVT-0409", "EVT-0410", "EVT-0809", "EVT-0810",
            ])
            self.assertEqual([t["event_id"] for t in result["timeout_records"]], ["EVT-0811", "EVT-0812", "EVT-0813", "EVT-0814"])

            db_drops = query_table(db, "drop_records", run_id="UNIT-TEST-RUN")
            db_timeouts = query_table(db, "timeout_records", run_id="UNIT-TEST-RUN")
            self.assertEqual([row["event_id"] for row in db_drops], [d["event_id"] for d in result["drop_records"]])
            self.assertEqual([row["event_id"] for row in db_timeouts], ["EVT-0811", "EVT-0812", "EVT-0813", "EVT-0814"])

            explained = query_events(db, run_id="UNIT-TEST-RUN", event_id="EVT-0811")
            self.assertEqual(len(explained), 1)
            self.assertEqual(explained[0]["final_status"], "TIMEOUT")
            self.assertEqual(explained[0]["timeout_id"], "TO-0001")
            c01_w03 = query_events(db, run_id="UNIT-TEST-RUN", cabin_id="C01", window_id="W03")
            self.assertIn("EVT-0811", [row["event_id"] for row in c01_w03])

    def test_verification_report_passes_without_replay(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coldchain-verify-test-") as temp:
            report = verify_sample(
                SAMPLES,
                Path(temp) / "out",
                Path(temp) / "verify.db",
                regenerate_replay=False,
            )
            self.assertEqual(report["status"], "PASS", report["mismatches"])
            self.assertEqual(report["passed_count"], report["check_count"])

    def test_generator_seed_reproducible_to_temp_dir(self) -> None:
        with tempfile.TemporaryDirectory(prefix="coldchain-gen-a-") as a, tempfile.TemporaryDirectory(prefix="coldchain-gen-b-") as b:
            first = generate_samples(a, seed=20261208)
            second = generate_samples(b, seed=20261208)
            for name in first:
                self.assertEqual(first[name].read_bytes(), second[name].read_bytes(), name)


if __name__ == "__main__":
    unittest.main()
