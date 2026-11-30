from __future__ import annotations

import json
from pathlib import Path
import shutil
import tempfile
import unittest

from gateway.core import AdjudicationCore


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "generated"
FIXED_LOGICAL_TIME = 1_700_000_000


class DeterministicFixtureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="gateway-fixtures-")
        self.root = Path(self.temporary.name)
        config_path = self.root / "fixture_config.json"
        shutil.copyfile(FIXTURES / "fixture_config.json", config_path)
        self.core = AdjudicationCore(
            config_path,
            self.root / "gateway.sqlite3",
            clock=lambda: FIXED_LOGICAL_TIME,
        )

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def load(self, name: str) -> dict:
        return json.loads((FIXTURES / name).read_text(encoding="utf-8"))

    def test_valid_fixture_is_allowed(self) -> None:
        response = self.core.adjudicate(self.load("valid_request.json"))
        self.assertEqual(response["decision"], "ALLOW")
        self.assertTrue(self.core.review_audit(response["audit_id"])["consistent"])

    def test_tampered_fixtures_are_rejected(self) -> None:
        query = self.core.adjudicate(self.load("tampered_query.json"))
        digest = self.core.adjudicate(
            self.load("tampered_body_digest.json")
        )
        self.assertEqual(query["reason_code"], "SIGNATURE_MISMATCH")
        self.assertEqual(digest["reason_code"], "SIGNATURE_MISMATCH")
        self.assertTrue(self.core.review_audit(query["audit_id"])["consistent"])
        self.assertTrue(self.core.review_audit(digest["audit_id"])["consistent"])

    def test_expired_fixture_is_rejected(self) -> None:
        response = self.core.adjudicate(self.load("expired_request.json"))
        self.assertEqual(response["reason_code"], "TIMESTAMP_OUT_OF_WINDOW")

    def test_replay_fixture_is_duplicate_on_second_use(self) -> None:
        replay = self.load("replay_request.json")
        first = self.core.adjudicate(replay)
        second = self.core.adjudicate(replay)
        self.assertEqual(first["decision"], "ALLOW")
        self.assertEqual(second["decision"], "DUPLICATE")
        self.assertEqual(second["reason_code"], "NONCE_REPLAY")
        self.assertTrue(self.core.verify_ledger()["consistent"])


if __name__ == "__main__":
    unittest.main()
