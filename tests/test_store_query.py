from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from adjudicator.engine import adjudicate
from adjudicator.generator import generate_dataset
from adjudicator.parser import load_json, parse_documents
from adjudicator.query import query_catalog
from adjudicator.store import SnapshotStore, verify_snapshot_integrity, write_result


class SnapshotAndQueryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        generate_dataset(self.root / "data")
        registrations = load_json(self.root / "data" / "registrations.json")
        renewals = load_json(self.root / "data" / "renewals.json")
        self.parsed = parse_documents(
            registrations,
            renewals,
            default_grace_seconds=registrations["default_grace_seconds"],
        )
        self.result = adjudicate(self.parsed)
        self.db = self.root / "directory.db"
        write_result(self.db, self.result, reset=True)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_exact_versions_are_immutable_and_never_replaced(self) -> None:
        first = self.result["snapshots"][0]
        last = self.result["snapshots"][-1]
        with SnapshotStore(self.db) as store:
            early = store.snapshot_at(first["directory_version"])
            late = store.snapshot_at(last["directory_version"])
            self.assertEqual(early["logical_time"], first["logical_time"])
            self.assertEqual(late["logical_time"], last["logical_time"])
            self.assertNotEqual(
                early["entries"]["museum-archive"]["source_lease_state"],
                late["entries"]["museum-archive"]["source_lease_state"],
            )
            self.assertIsNone(store.snapshot_at(999_999))
            versions = store.versions_for_org("isolated-auction-house")
            self.assertEqual(len(versions), len(set(versions)))
            self.assertEqual(
                store.isolation_rows(versions[-1], "isolated-auction-house"),
                last["directory"]["isolated-auction-house"]["isolation"],
            )

    def test_fallback_provenance_is_stored_with_snapshot_version(self) -> None:
        fallback_version = next(
            snapshot["directory_version"]
            for snapshot in self.result["snapshots"]
            if snapshot["directory"]["isolated-auction-house"]["route_kind"] == "fallback"
        )
        with SnapshotStore(self.db) as store:
            snapshot = store.snapshot_at(
                fallback_version, org_id="isolated-auction-house"
            )
            fallback = store.fallback_row(
                fallback_version, "isolated-auction-house"
            )
            isolation = store.isolation_rows(
                fallback_version, "isolated-auction-house"
            )
        self.assertEqual(snapshot["entry"]["route_kind"], "fallback")
        self.assertEqual(fallback["source_instance_id"], "isolated-catalog-v2")
        self.assertEqual(fallback["source_version"], 2)
        self.assertTrue(fallback["judged_at"])
        self.assertEqual({item["reason"] for item in isolation}, {"lease_expired"})

    def test_query_matches_generator_truth(self) -> None:
        query_document = load_json(self.root / "data" / "queries.json")
        for expected in query_document["queries"]:
            actual = query_catalog(
                self.db,
                expected["query_start"],
                expected["query_end"],
                expected["directory_version"],
            )
            self.assertEqual(actual["hit"], expected["expected_hit"], expected["name"])
            routed = actual.get("routed_entry") or {}
            self.assertEqual(routed.get("instance_id"), expected["expected_instance_id"])
            if not expected["expected_hit"]:
                self.assertTrue(actual["missing_coverage"])
                self.assertTrue(
                    all(item["gaps"] for item in actual["missing_coverage"])
                )

    def test_query_at_missing_version_does_not_fall_back(self) -> None:
        actual = query_catalog(self.db, "2016-01-01", "2017-12-31", 999_999)
        self.assertEqual(actual["status"], "invalid_directory_version")
        self.assertFalse(actual["hit"])
        self.assertIn("不会回退", actual["message"])

    def test_snapshot_integrity(self) -> None:
        with SnapshotStore(self.db) as store:
            self.assertEqual(verify_snapshot_integrity(store), [])

    def test_reappending_same_versions_does_not_overwrite_history(self) -> None:
        with self.assertRaises(Exception):
            write_result(self.db, self.result, reset=False)
        with SnapshotStore(self.db) as store:
            self.assertIsNotNone(store.snapshot_at(1))
            self.assertEqual(verify_snapshot_integrity(store), [])


if __name__ == "__main__":
    unittest.main()
