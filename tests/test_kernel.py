"""Standard-library unit and integration tests for the deletion kernel."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from legal_deletion import errors
from legal_deletion.generator import generate, generate_to_directory
from legal_deletion.kernel import query_history, run_kernel
from legal_deletion.model import build_index
from legal_deletion.protection import classify_inbound
from legal_deletion.reclamation import reclaim_batch
from legal_deletion.reference import adjudicate, compare
from legal_deletion.storage import (
    connect,
    fetch_tombstones,
    initialize_schema,
    persist_index,
    refresh_current_visibility,
)
from legal_deletion.protection import process_request
from legal_deletion.traversal import walk


def _version(object_id: str, number: int, *, current: bool = False) -> dict:
    return {
        "object_id": object_id,
        "version_id": f"VER-{object_id}-V{number}",
        "version_no": number,
        "content": f"{object_id} version {number}",
        "is_current": current,
    }


class ChainBuildTests(unittest.TestCase):
    def test_gap_rejects_chain_with_integer_code(self) -> None:
        index = build_index(
            {
                "versions": [
                    _version("DOC-1", 1),
                    _version("DOC-1", 3, current=True),
                ]
            },
            [],
            [],
        )
        self.assertNotIn("DOC-1", index["chains"])
        self.assertIn(errors.CHAIN_GAP, index["rejected_objects"]["DOC-1"]["error_codes"])
        self.assertIsInstance(index["errors"][0]["code"], int)

    def test_dangling_reference_rejects_known_endpoint_object(self) -> None:
        index = build_index(
            {
                "objects": [
                    {
                        "object_id": "DOC-1",
                        "versions": [_version("DOC-1", 1, current=True)],
                    },
                    {
                        "object_id": "DOC-2",
                        "versions": [_version("DOC-2", 1, current=True)],
                    },
                ]
            },
            [
                {
                    "reference_id": "REF-BAD",
                    "source": "VER-DOC-2-V1",
                    "target": "VER-NOT-FOUND-V1",
                    "kind": "snapshot",
                }
            ],
            [],
        )
        self.assertNotIn("DOC-2", index["chains"])
        self.assertIn(
            errors.DANGLING_REFERENCE,
            index["rejected_objects"]["DOC-2"]["error_codes"],
        )

    def test_multiple_current_versions_are_rejected(self) -> None:
        index = build_index(
            {
                "objects": [
                    {
                        "object_id": "DOC-1",
                        "current_version_id": ["VER-DOC-1-V1", "VER-DOC-1-V2"],
                        "versions": [
                            _version("DOC-1", 1),
                            _version("DOC-1", 2),
                        ],
                    }
                ]
            },
            [],
            [],
        )
        self.assertNotIn("DOC-1", index["chains"])
        self.assertIn(
            errors.MULTIPLE_CURRENT,
            index["rejected_objects"]["DOC-1"]["error_codes"],
        )


class ProtectionTests(unittest.TestCase):
    def test_snapshot_takes_priority_and_lists_both_sources(self) -> None:
        classification = classify_inbound(
            [
                {
                    "reference_id": "REF-1",
                    "source_version_id": "VER-A",
                    "target_version_id": "VER-T",
                    "kind": "snapshot",
                    "category": "snapshot",
                    "actor_id": None,
                    "context": "",
                },
                {
                    "reference_id": "REF-2",
                    "source_version_id": "VER-B",
                    "target_version_id": "VER-T",
                    "kind": "bookmark",
                    "category": "collaborator",
                    "actor_id": "COL-1",
                    "context": "",
                },
            ]
        )
        self.assertEqual(classification["decision"], "protected_snapshot")
        self.assertEqual(classification["protected_ref_ids"], ["REF-1", "REF-2"])
        self.assertEqual(
            classification["protected_sources"], ["VER-A", "VER-B"]
        )

    def test_reference_implementation_matches_generated_sample(self) -> None:
        sample = generate()
        independent = adjudicate(
            sample["version_objects"],
            sample["reference_adjacency"],
            sample["deletion_requests"],
        )
        self.assertTrue(
            compare(
                independent,
                sample["protected_truth"],
            )["consistent"]
        )


class ReclamationTests(unittest.TestCase):
    def _tombstone_sample(self) -> dict:
        objects = []
        for object_id in ("DOC-A", "DOC-B"):
            objects.append(
                {
                    "object_id": object_id,
                    "versions": [
                        _version(object_id, 1),
                        _version(object_id, 2, current=True),
                    ],
                }
            )
        requests = [
            {
                "request_id": f"DEL-{number:02d}",
                "target_version_id": f"VER-{object_id}-V1",
                "requested_at": 1,
            }
            for number, object_id in ((1, "DOC-A"), (2, "DOC-B"))
        ]
        return {
            "versions": {"objects": objects},
            "references": [],
            "requests": {"requests": requests},
        }

    def test_same_logical_time_does_not_reprocess_reclaimed_version(self) -> None:
        sample = self._tombstone_sample()
        index = build_index(sample["versions"], sample["references"], sample["requests"])
        connection = connect(":memory:")
        initialize_schema(connection, reset=True)
        persist_index(
            connection,
            index,
            input_digest="test",
            retention=1,
            batch_size=1,
        )
        for request in sample["requests"]["requests"]:
            connection.execute("BEGIN IMMEDIATE")
            process_request(
                connection,
                request["request_id"],
                logical_time=1,
                retention=1,
            )
            connection.commit()
        first = reclaim_batch(connection, logical_time=2, batch_limit=1)
        second = reclaim_batch(connection, logical_time=2, batch_limit=1)
        third = reclaim_batch(connection, logical_time=2, batch_limit=1)
        self.assertEqual(first["released_objects"], 1)
        self.assertEqual(second["released_objects"], 1)
        self.assertEqual(third["released_objects"], 0)
        self.assertEqual(
            len({first["reclaimed_versions"][0], second["reclaimed_versions"][0]}), 2
        )
        self.assertEqual(fetch_tombstones(connection, active_only=True), [])
        reclaimed = connection.execute(
            "SELECT version_id FROM versions WHERE state = 'reclaimed'"
        ).fetchall()
        self.assertEqual(len(reclaimed), 2)
        connection.close()

    def test_tombstone_hides_content_and_reclaimed_walk_returns_missing(self) -> None:
        sample = self._tombstone_sample()
        index = build_index(sample["versions"], sample["references"], sample["requests"])
        connection = connect(":memory:")
        initialize_schema(connection, reset=True)
        persist_index(
            connection,
            index,
            input_digest="test",
            retention=1,
            batch_size=1,
        )
        connection.execute("BEGIN IMMEDIATE")
        process_request(
            connection,
            "DEL-01",
            logical_time=1,
            retention=1,
        )
        connection.commit()
        tombstone_walk = walk(connection, "VER-DOC-A-V1")
        self.assertTrue(tombstone_walk["nodes"][0]["missing"])
        self.assertIsNone(tombstone_walk["nodes"][0]["content"])
        reclaim_batch(connection, logical_time=2, batch_limit=1)
        reclaimed_walk = walk(connection, "VER-DOC-A-V1")
        self.assertTrue(reclaimed_walk["nodes"][0]["missing"])
        self.assertEqual(
            reclaimed_walk["nodes"][0]["reason"], "physically_reclaimed"
        )
        self.assertIsNone(reclaimed_walk["nodes"][0]["chain_prev_version_id"])
        self.assertIsNone(reclaimed_walk["nodes"][0]["chain_next_version_id"])
        connection.close()


class EndToEndTests(unittest.TestCase):
    def test_generator_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            generate_to_directory(first, seed=7)
            generate_to_directory(second, seed=7)
            for name in (
                "version_objects.json",
                "reference_adjacency.json",
                "deletion_requests.json",
                "protected_truth.json",
                "manifest.json",
            ):
                self.assertEqual(
                    (Path(first) / name).read_text(encoding="utf-8"),
                    (Path(second) / name).read_text(encoding="utf-8"),
                )

    def test_full_run_reclaim_verify_query_and_resume(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            data = Path(root) / "data"
            output = Path(root) / "output"
            generate_to_directory(data, seed=11)
            summary = run_kernel(data, output)
            self.assertTrue(summary["adjudication_comparison_consistent"])
            self.assertTrue(summary["verification"]["consistent"])
            self.assertGreater(summary["reclamation"]["released_objects"], 0)
            self.assertTrue((output / "ledger.sqlite").exists())
            self.assertTrue((output / "verification_report.json").exists())

            connection = connect(output / "ledger.sqlite")
            try:
                request_query = query_history(
                    connection, request_id="DEL-000005"
                )
                self.assertEqual(len(request_query["requests"]), 1)
                self.assertEqual(len(request_query["reclamation_batches"]), 1)
                self.assertEqual(len(request_query["visibility_snapshots"]), 1)
                object_query = query_history(
                    connection, object_id="LAW-005", logical_time=17
                )
                self.assertIsNotNone(object_query["object"])
                self.assertEqual(len(object_query["reclamation_batches"]), 1)
                self.assertEqual(
                    object_query["reclamation_batches"][0]["items"][0]["object_id"],
                    "LAW-005",
                )
                active = fetch_tombstones(connection, active_only=True)
                self.assertEqual(active, [])
            finally:
                connection.close()

            resumed = run_kernel(data, output, resume=True)
            self.assertTrue(resumed["verification"]["consistent"])
            self.assertEqual(
                resumed["requests_skipped_as_already_processed"], 12
            )


if __name__ == "__main__":
    unittest.main()

