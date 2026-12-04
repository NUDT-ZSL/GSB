"""Acceptance-style unit tests using only the standard library."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from inspection_kernel.engine import Kernel
from inspection_kernel.generator import write_bundle
from inspection_kernel.loader import load_bundle
from inspection_kernel.query import (
    QueryError,
    canonical_snapshot_payload,
    comparable_snapshot,
    query_device,
    snapshot,
)
from inspection_kernel.storage import Storage, reset_database
from inspection_kernel.validation import build_timeline


class KernelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.data_dir = Path(cls.temp_dir.name) / "data"
        write_bundle(cls.data_dir, 20261205)
        cls.bundle = load_bundle(cls.data_dir)
        cls.timeline = build_timeline(cls.bundle)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def _fresh_run(self, name: str = "full.db") -> tuple[Storage, dict]:
        path = Path(self.temp_dir.name) / name
        reset_database(path)
        storage = Storage(path)
        kernel = Kernel.create_fresh(storage, self.bundle, self.timeline)
        result = kernel.process()
        return storage, result

    def test_generator_is_deterministic_and_timeline_is_stable(self) -> None:
        second_dir = Path(self.temp_dir.name) / "data2"
        write_bundle(second_dir, 20261205)
        second_bundle = load_bundle(second_dir)
        second_timeline = build_timeline(second_bundle)

        for name in (
            "devices.json",
            "inspection_images.json",
            "status_messages.jsonl",
            "terminal_acks.jsonl",
        ):
            self.assertEqual(
                (self.data_dir / name).read_bytes(),
                (second_dir / name).read_bytes(),
                f"{name} generation was not byte-identical",
            )
        self.assertEqual(self.bundle.fingerprint, second_bundle.fingerprint)
        self.assertEqual(self.timeline.digest, second_timeline.digest)
        first_sequence = [
            (
                event.event_seq,
                event.message_seq,
                event.kind,
                event.logical_time,
                event.device_key,
                event.version,
                event.target_terminal,
                event.terminal_id,
            )
            for event in self.timeline.events
        ]
        second_sequence = [
            (
                event.event_seq,
                event.message_seq,
                event.kind,
                event.logical_time,
                event.device_key,
                event.version,
                event.target_terminal,
                event.terminal_id,
            )
            for event in second_timeline.events
        ]
        self.assertEqual(first_sequence, second_sequence)

    def test_validation_codes_and_same_time_order(self) -> None:
        codes = {item["code"] for item in self.timeline.rejections}
        self.assertIn("E_MSG_FIELD", codes)
        self.assertIn("E_MSG_VERSION", codes)
        self.assertEqual(len(self.timeline.rejections), 8)

        at_one = [
            (event.kind, event.device_key, event.version, event.target_terminal)
            for event in self.timeline.events
            if event.logical_time == 1
        ]
        self.assertEqual(
            at_one,
            [
                ("message", "room-101-ac", 1, "maint-101"),
                ("message", "room-101-ac", 1, "room-101"),
            ],
        )

        at_six = [
            (event.kind, event.device_key, event.version)
            for event in self.timeline.events
            if event.logical_time == 6
        ]
        self.assertEqual(
            at_six,
            [
                ("ack", "room-303-fan", 1),
                ("message", "room-303-fan", 1),
            ],
        )

        at_seven = [
            (event.kind, event.device_key, event.version)
            for event in self.timeline.events
            if event.logical_time == 7
        ]
        self.assertEqual(
            at_seven,
            [
                ("message", "room-404-valve", 0),
                ("message", "room-404-valve", 3),
            ],
        )

    def test_visibility_duplicates_and_stale_suppression(self) -> None:
        storage, result = self._fresh_run("query.db")
        try:
            self.assertEqual(result["status"], "complete")
            ac = query_device(storage, "room-101-ac")
            self.assertEqual(ac["visible_state"]["version"], 3)
            reasons = [item["reason"] for item in ac["suppressed_records"]]
            self.assertIn("DUPLICATE_SAME_LOGICAL_TIME", reasons)
            self.assertIn("DUPLICATE_VERSION", reasons)
            self.assertIn("VERSION_OLDER_THAN_VISIBLE", reasons)
            duplicate = next(
                item
                for item in ac["suppressed_records"]
                if item["reason"] == "DUPLICATE_SAME_LOGICAL_TIME"
            )
            self.assertEqual(duplicate["current_visible_version"], 1)
            self.assertEqual(duplicate["trigger_window_end"], 9)

            valve = query_device(storage, "room-404-valve")
            produced_before = next(
                item
                for item in valve["suppressed_records"]
                if item["reason"] == "PRODUCED_BEFORE_VISIBLE"
            )
            self.assertEqual(produced_before["version"], 4)
            self.assertEqual(produced_before["current_visible_version"], 3)
            self.assertEqual(produced_before["trigger_window_end"], 12)
        finally:
            storage.close()

    def test_unconfirmed_retry_confirmation_and_supersede(self) -> None:
        storage, _ = self._fresh_run("retry.db")
        try:
            fan = query_device(storage, "room-303-fan")
            self.assertEqual(len(fan["pending_resends"]), 1)
            retry = fan["pending_resends"][0]
            self.assertEqual(retry["version"], 2)
            self.assertEqual(retry["target_terminal"], "maint-303")
            self.assertEqual(retry["earliest_send_at"], 20)
            self.assertEqual(retry["remaining_window_seconds"], 4)

            ac_entries = [
                item
                for item in query_device(storage, "room-101-ac")["resend_account"]
                if item["version"] == 3
            ]
            self.assertEqual(len(ac_entries), 1)
            self.assertEqual(ac_entries[0]["status"], "acknowledged")
            self.assertEqual(ac_entries[0]["close_reason"], "TERMINAL_ACKNOWLEDGED")

            light = query_device(storage, "room-202-light")["resend_account"]
            version_two = next(item for item in light if item["version"] == 2)
            self.assertEqual(version_two["status"], "acknowledged")

            valve = query_device(storage, "room-404-valve")
            older_entries = [
                item for item in valve["resend_account"] if item["version"] < 7
            ]
            self.assertTrue(any(item["status"] == "revoked" for item in older_entries))
            self.assertTrue(
                all(
                    item["close_reason"] in {
                        "SUPERSEDED_BY_HIGHER_VERSION",
                        "TERMINAL_ACKNOWLEDGED",
                        "RESEND_WINDOW_EXPIRED",
                    }
                    for item in older_entries
                )
            )
        finally:
            storage.close()

    def test_window_expiry_archives_and_reports_boundary(self) -> None:
        storage, _ = self._fresh_run("archive.db")
        try:
            valve = query_device(storage, "room-404-valve")
            self.assertEqual(
                [item["versions"] for item in valve["archives"]],
                [[2], [3], [5], [6]],
            )
            latest_archive = valve["archives"][-1]
            self.assertEqual(latest_archive["archived_at"], 22)
            self.assertEqual(latest_archive["retained_visible_version"], 7)
            self.assertEqual(latest_archive["resendable_max_version"], 7)
            self.assertEqual(latest_archive["resendable_window_end"], 27)
            self.assertEqual(
                valve["archive_summary"]["resendable_boundary"]["resendable_max_version"],
                7,
            )
            history_rows = storage.rows(
                "SELECT device_key, version, status FROM state_history"
            )
            self.assertEqual(len(history_rows), 5)
            self.assertTrue(all(row["status"] == "current" for row in history_rows))
        finally:
            storage.close()

    def test_query_unknown_key(self) -> None:
        storage, _ = self._fresh_run("unknown.db")
        try:
            with self.assertRaises(QueryError) as context:
                query_device(storage, "room-999-absent")
            self.assertEqual(context.exception.code, "E_KEY_UNKNOWN")
        finally:
            storage.close()

    def test_query_at_interrupted_checkpoint_has_no_future_inference(self) -> None:
        path = Path(self.temp_dir.name) / "partial.db"
        reset_database(path)
        storage = Storage(path)
        try:
            kernel = Kernel.create_fresh(storage, self.bundle, self.timeline)
            interrupted = kernel.process(interrupt_after=1)
            self.assertEqual(interrupted["status"], "interrupted")
            self.assertEqual(interrupted["checkpoint"]["processed_logical_time"], 1)
            ac = query_device(storage, "room-101-ac")
            valve = query_device(storage, "room-404-valve")
            self.assertEqual(ac["processed_through"], 1)
            self.assertEqual(ac["visible_state"]["version"], 1)
            self.assertIsNone(valve["visible_state"])
            self.assertEqual(len(valve["archives"]), 0)
            self.assertEqual(len(ac["pending_resends"]), 1)
        finally:
            storage.close()

    def test_full_replay_and_resume_match_exactly(self) -> None:
        full_path = Path(self.temp_dir.name) / "compare_full.db"
        resumed_path = Path(self.temp_dir.name) / "compare_resume.db"
        reset_database(full_path)
        reset_database(resumed_path)

        full_storage = Storage(full_path)
        full_kernel = Kernel.create_fresh(full_storage, self.bundle, self.timeline)
        full_result = full_kernel.process()
        full_payload = canonical_snapshot_payload(comparable_snapshot(full_storage))
        full_storage.close()

        interrupted_storage = Storage(resumed_path)
        interrupted_kernel = Kernel.create_fresh(
            interrupted_storage, self.bundle, self.timeline
        )
        interrupted = interrupted_kernel.process(interrupt_after=8)
        interrupted_storage.close()
        self.assertEqual(interrupted["status"], "interrupted")
        self.assertEqual(interrupted["checkpoint"]["processed_event_seq"], 8)
        self.assertEqual(interrupted["checkpoint"]["processed_logical_time"], 4)
        self.assertEqual(interrupted["processing"]["next_logical_time"], 4)

        resumed_storage = Storage(resumed_path, create=False)
        resumed_kernel = Kernel.resume(resumed_storage, self.bundle, self.timeline)
        resumed_result = resumed_kernel.process()
        resumed_payload = canonical_snapshot_payload(comparable_snapshot(resumed_storage))
        resumed_storage.close()

        self.assertEqual(full_result["status"], "complete")
        self.assertEqual(resumed_result["status"], "complete")
        self.assertEqual(resumed_result["processing"]["resumed_after_logical_time"], 4)
        self.assertEqual(full_payload, resumed_payload)

    def test_every_checkpoint_resumes_to_the_same_snapshot(self) -> None:
        full_path = Path(self.temp_dir.name) / "all_cutoffs_full.db"
        reset_database(full_path)
        full_storage = Storage(full_path)
        full_kernel = Kernel.create_fresh(full_storage, self.bundle, self.timeline)
        full_kernel.process()
        reference = canonical_snapshot_payload(comparable_snapshot(full_storage))
        full_storage.close()

        for cutoff in range(0, len(self.timeline.events) + 1):
            path = Path(self.temp_dir.name) / f"cutoff_{cutoff}.db"
            reset_database(path)
            storage = Storage(path)
            kernel = Kernel.create_fresh(storage, self.bundle, self.timeline)
            first_result = kernel.process(interrupt_after=cutoff)
            storage.close()
            if first_result["status"] != "complete":
                storage = Storage(path, create=False)
                kernel = Kernel.resume(storage, self.bundle, self.timeline)
                final_result = kernel.process()
                self.assertEqual(final_result["status"], "complete")
                storage.close()
            storage = Storage(path, create=False)
            actual = canonical_snapshot_payload(comparable_snapshot(storage))
            storage.close()
            self.assertEqual(actual, reference, f"cutoff {cutoff} diverged")

    def test_ledger_order_is_monotonic_per_device(self) -> None:
        storage, _ = self._fresh_run("ledger.db")
        try:
            for key in self.bundle.devices:
                ledger = query_device(storage, key)["ledger"]
                logical_times = [item["logical_time"] for item in ledger]
                self.assertEqual(logical_times, sorted(logical_times))
                self.assertTrue(
                    all(item["message_seq"] is not None for item in ledger)
                )
        finally:
            storage.close()


if __name__ == "__main__":
    unittest.main()

