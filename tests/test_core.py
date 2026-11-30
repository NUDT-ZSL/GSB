from __future__ import annotations

import hashlib
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
import threading

from tests.helpers import GatewayHarness


class CoreAdjudicationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = GatewayHarness()
        self.core = self.harness.core

    def tearDown(self) -> None:
        self.harness.close()

    def test_allow_and_audit_review(self) -> None:
        response = self.core.adjudicate(self.harness.envelope("nonce-allow"))
        self.assertEqual(response["decision"], "ALLOW")
        self.assertTrue(response["allowed"])
        self.assertTrue(response["checks"]["signature_valid"])
        self.assertTrue(response["checks"]["window_valid"])
        self.assertTrue(response["checks"]["nonce_unique"])
        review = self.core.review_audit(response["audit_id"])
        self.assertTrue(review["consistent"])
        self.assertEqual(review["stored"]["final_decision"], "ALLOW")

    def test_tampered_query_is_signature_mismatch(self) -> None:
        valid = self.harness.envelope("nonce-tampered-query")
        valid["query"] = "ward_id=W-03&record_id=MR-9999&extra=1"
        response = self.core.adjudicate(valid)
        self.assertEqual(response["decision"], "REJECT")
        self.assertEqual(response["reason_code"], "SIGNATURE_MISMATCH")
        review = self.core.review_audit(response["audit_id"])
        self.assertTrue(review["consistent"])

    def test_tampered_body_digest_is_signature_mismatch(self) -> None:
        valid = self.harness.envelope("nonce-tampered-body")
        valid["body_sha256"] = hashlib.sha256(b"replaced").hexdigest()
        response = self.core.adjudicate(valid)
        self.assertEqual(response["reason_code"], "SIGNATURE_MISMATCH")

    def test_unknown_key_and_signature_mismatch_are_distinct(self) -> None:
        unknown = self.harness.envelope(
            "nonce-unknown-key", key_id="unknown-key"
        )
        response = self.core.adjudicate(unknown)
        self.assertEqual(response["reason_code"], "UNKNOWN_KEY_ID")
        audit = self.core.get_audit(response["audit_id"])
        payload = audit["payload"]
        self.assertEqual(payload["reason_code"], "UNKNOWN_KEY_ID")
        self.assertFalse(payload["signature_valid"])
        self.assertNotIn(self.harness.secret, str(audit))

        wrong = self.harness.envelope(
            "nonce-wrong-signature", secret="wrong-secret"
        )
        other = self.core.adjudicate(wrong)
        self.assertEqual(other["reason_code"], "SIGNATURE_MISMATCH")
        self.assertNotEqual(
            other["reason_code"], response["reason_code"]
        )
        self.assertTrue(
            self.core.review_audit(response["audit_id"])["consistent"]
        )
        self.assertTrue(self.core.verify_ledger()["consistent"])

    def test_malformed_request_is_audited_and_reviewable(self) -> None:
        response = self.core.adjudicate({})
        self.assertEqual(response["decision"], "REJECT")
        self.assertEqual(response["reason_code"], "INVALID_REQUEST")
        self.assertFalse(response["checks"]["canonical_valid"])
        self.assertTrue(
            self.core.review_audit(response["audit_id"])["consistent"]
        )

    def test_expired_request_is_rejected(self) -> None:
        response = self.core.adjudicate(
            self.harness.envelope(
                "nonce-expired", timestamp=self.harness.now - 31
            )
        )
        self.assertEqual(response["reason_code"], "TIMESTAMP_OUT_OF_WINDOW")
        self.assertEqual(response["checks"]["window_reason"], "TOO_OLD")

    def test_future_request_is_rejected(self) -> None:
        response = self.core.adjudicate(
            self.harness.envelope(
                "nonce-future", timestamp=self.harness.now + 31
            )
        )
        self.assertEqual(response["reason_code"], "TIMESTAMP_OUT_OF_WINDOW")
        self.assertEqual(response["checks"]["window_reason"], "TOO_NEW")

    def test_duplicate_nonce_is_duplicate_not_internal_error(self) -> None:
        first = self.core.adjudicate(self.harness.envelope("nonce-replay"))
        second = self.core.adjudicate(self.harness.envelope("nonce-replay"))
        self.assertEqual(first["decision"], "ALLOW")
        self.assertEqual(second["decision"], "DUPLICATE")
        self.assertEqual(second["reason_code"], "NONCE_REPLAY")
        self.assertFalse(second["allowed"])
        self.assertEqual(
            second["checks"]["competition_result"], "REPLAY_EXISTING"
        )
        self.assertEqual(
            self.core.review_audit(second["audit_id"])["consistent"], True
        )

    def test_nonce_window_boundary_is_inclusive(self) -> None:
        first = self.core.adjudicate(self.harness.envelope("nonce-boundary"))
        self.harness.now += 30
        second = self.core.adjudicate(
            self.harness.envelope("nonce-boundary", timestamp=self.harness.now)
        )
        self.assertEqual(first["decision"], "ALLOW")
        self.assertEqual(second["decision"], "DUPLICATE")

    def test_same_nonce_different_key_is_independent(self) -> None:
        self.harness.write_config(
            window=30,
            keys={self.harness.key_id: self.harness.secret, "key-02": "secret-02"},
        )
        first = self.core.adjudicate(self.harness.envelope("nonce-shared"))
        second = self.core.adjudicate(
            self.harness.envelope(
                "nonce-shared", key_id="key-02", secret="secret-02"
            )
        )
        self.assertEqual(first["decision"], "ALLOW")
        self.assertEqual(second["decision"], "ALLOW")

    def test_concurrent_same_nonce_has_one_winner(self) -> None:
        envelope = self.harness.envelope("nonce-thread-race")
        workers = 24
        barrier = threading.Barrier(workers)

        def submit() -> dict:
            barrier.wait()
            return self.core.adjudicate(envelope)

        with ThreadPoolExecutor(max_workers=workers) as executor:
            results = list(executor.map(lambda _: submit(), range(workers)))
        self.assertEqual(
            sum(result["decision"] == "ALLOW" for result in results), 1
        )
        self.assertEqual(
            sum(result["decision"] == "DUPLICATE" for result in results),
            workers - 1,
        )
        self.assertEqual(
            len({result["audit_id"] for result in results}), workers
        )
        self.assertTrue(self.core.verify_ledger()["consistent"])

    def test_audit_ledger_rejects_update_and_delete(self) -> None:
        response = self.core.adjudicate(self.harness.envelope("nonce-immutable"))
        connection = sqlite3.connect(self.harness.db_path)
        try:
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute(
                    "UPDATE audit_ledger SET reason_code = 'TAMPERED' "
                    "WHERE audit_id = ?",
                    (response["audit_id"],),
                )
            connection.rollback()
            with self.assertRaises(sqlite3.DatabaseError):
                connection.execute(
                    "DELETE FROM audit_ledger WHERE audit_id = ?",
                    (response["audit_id"],),
                )
        finally:
            connection.close()


class WindowReloadTests(unittest.TestCase):
    def setUp(self) -> None:
        self.harness = GatewayHarness(window=60, now=1_700_000_000)
        self.core = self.harness.core

    def tearDown(self) -> None:
        self.harness.close()

    def test_window_is_reloaded_and_audit_fallback_survives_cleanup(self) -> None:
        accepted_old = self.core.adjudicate(
            self.harness.envelope("nonce-window-a", timestamp=1_700_000_000)
        )
        self.assertEqual(accepted_old["decision"], "ALLOW")

        self.harness.write_config(window=5)
        self.harness.now = 1_700_000_020
        accepted_new = self.core.adjudicate(
            self.harness.envelope("nonce-window-b", timestamp=1_700_000_020)
        )
        self.assertEqual(accepted_new["decision"], "ALLOW")

        # The old nonce row was eligible for cleanup under the 5 second
        # window. Expanding back to 60 seconds must still find it in the
        # immutable audit ledger and reject the replay.
        self.harness.write_config(window=60)
        self.harness.now = 1_700_000_025
        replay = self.core.adjudicate(
            self.harness.envelope("nonce-window-a", timestamp=1_700_000_025)
        )
        self.assertEqual(replay["decision"], "DUPLICATE")
        self.assertEqual(
            replay["checks"]["competition_result"], "REPLAY_EXISTING"
        )
        self.assertTrue(self.core.verify_ledger()["consistent"])

    def test_shrunk_window_releases_old_nonce_after_new_ttl(self) -> None:
        self.core.adjudicate(
            self.harness.envelope("nonce-shrink-a", timestamp=1_700_000_000)
        )
        self.harness.write_config(window=5)
        self.harness.now = 1_700_000_010
        reuse = self.core.adjudicate(
            self.harness.envelope("nonce-shrink-a", timestamp=1_700_000_010)
        )
        self.assertEqual(reuse["decision"], "ALLOW")

    def test_broken_config_falls_back_to_last_known_good(self) -> None:
        self.core.adjudicate(self.harness.envelope("nonce-config-good"))
        self.harness.write_config(raw_text='{"time_window_seconds": nope}')
        response = self.core.adjudicate(
            self.harness.envelope("nonce-config-recovered")
        )
        self.assertEqual(response["decision"], "ALLOW")
        self.assertEqual(
            response["checks"]["config_status"],
            "RECOVERED_LAST_KNOWN_GOOD",
        )

    def test_initial_invalid_config_rejects_without_crashing(self) -> None:
        self.harness.write_config(raw_text='{"time_window_seconds": 0}')
        broken = GatewayHarness(now=1_700_000_000)
        try:
            broken.write_config(raw_text='{"time_window_seconds": 0}')
            response = broken.core.adjudicate(
                broken.envelope("nonce-bad-config")
            )
            self.assertEqual(response["decision"], "REJECT")
            self.assertEqual(response["reason_code"], "CONFIG_INVALID")
        finally:
            broken.close()


if __name__ == "__main__":
    unittest.main()
