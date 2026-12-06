from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from shoreline_arbiter.engine import run_arbitration
from shoreline_arbiter.generator import DEFAULT_SEED, generate_fixture
from shoreline_arbiter.util import make_version_id


class ArbiterSampleTests(unittest.TestCase):
    def _prepare(self) -> tuple[tempfile.TemporaryDirectory, dict, Path, dict]:
        temporary = tempfile.TemporaryDirectory()
        root = Path(temporary.name)
        input_dir = root / "input"
        result_dir = root / "result"
        paths = generate_fixture(input_dir, DEFAULT_SEED)
        report = run_arbitration(
            paths["manifest"],
            paths["replica_logs"],
            paths["events"],
            paths["reads"],
            result_dir,
            result_dir / "state.json",
            paths["truth"],
        )
        return temporary, paths, result_dir, report

    def test_embedded_truth_and_repeatability(self) -> None:
        temporary, paths, result_dir, first = self._prepare()
        self.addCleanup(temporary.cleanup)
        self.assertTrue(first["truth_check"]["passed"])
        self.assertEqual(first["run_summary"]["invalid_record_count"], 4)
        self.assertEqual(first["run_summary"]["rejected_write_count"], 2)
        self.assertEqual(
            first["primary_arbitration"]["shards"]["shard-alpha"]["current_primary"][
                "primary_id"
            ],
            "A4",
        )
        first_result_text = (result_dir / "arbitration_result.json").read_text(
            encoding="utf-8"
        )

        second = run_arbitration(
            paths["manifest"],
            paths["replica_logs"],
            paths["events"],
            paths["reads"],
            result_dir,
            result_dir / "state.json",
            paths["truth"],
        )
        self.assertTrue(second["truth_check"]["passed"])
        self.assertEqual(first["result_fingerprint"], second["result_fingerprint"])
        self.assertEqual(
            first_result_text,
            (result_dir / "arbitration_result.json").read_text(encoding="utf-8"),
        )
        recovery = json.loads(
            (result_dir / "state_recovery.json").read_text(encoding="utf-8")
        )
        self.assertTrue(recovery["reused"])

    def test_state_version_mismatch_invalidates_whole_state(self) -> None:
        temporary, paths, result_dir, _ = self._prepare()
        self.addCleanup(temporary.cleanup)
        state_path = result_dir / "state.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["appointments"][0]["appointment_version_id"] = "appt-tampered"
        state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

        report = run_arbitration(
            paths["manifest"],
            paths["replica_logs"],
            paths["events"],
            paths["reads"],
            result_dir,
            state_path,
            paths["truth"],
        )
        recovery = json.loads(
            (result_dir / "state_recovery.json").read_text(encoding="utf-8")
        )
        self.assertTrue(recovery["invalidated"])
        self.assertFalse(recovery["reused"])
        self.assertIn(
            "APPOINTMENT_VERSION_MISMATCH:shard-alpha:T1",
            recovery["invalid_reasons"],
        )
        self.assertTrue(report["truth_check"]["passed"])

    def test_other_fixed_seed_regenerates_matching_truth(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            paths = generate_fixture(root / "input", 12345)
            report = run_arbitration(
                paths["manifest"],
                paths["replica_logs"],
                paths["events"],
                paths["reads"],
                root / "result",
                truth_path=paths["truth"],
            )
            self.assertTrue(report["truth_check"]["passed"])

    def test_tombstone_quorum_and_read_fallback(self) -> None:
        temporary, _, _, report = self._prepare()
        self.addCleanup(temporary.cleanup)
        visibility = {
            item["object_key"] + "@" + item["epoch_id"]: item
            for item in report["visibility"]
        }
        self.assertTrue(visibility["IMG-PC-001@2026-10"]["tombstone_effective"] is False)
        self.assertEqual(visibility["IMG-PC-001@2026-10"]["status"], "VISIBLE")
        pc_a1_view = next(
            view
            for view in visibility["IMG-PC-001@2026-10"]["replica_views"]
            if view["replica_id"] == "A1"
        )
        self.assertEqual(pc_a1_view["status"], "CURRENT")
        self.assertTrue(pc_a1_view["latest_physical_tombstone"])
        self.assertEqual(
            pc_a1_view["visible_version_id"],
            visibility["IMG-PC-001@2026-10"]["visible_version"]["version_id"],
        )
        self.assertTrue(visibility["IMG-DEL-001@2026-10"]["tombstone_effective"])
        self.assertIsNone(visibility["IMG-DEL-001@2026-10"]["visible_version"])

        read_by_id = {item["request_id"]: item for item in report["reads"]}
        stale_tombstone_read = read_by_id["read-tombstone-stale-target"]
        self.assertEqual(stale_tombstone_read["status"], "DELETED_DEGRADED")
        self.assertTrue(stale_tombstone_read["no_older_epoch_fallback"])
        self.assertEqual(stale_tombstone_read["objects"][0]["status"], "DELETED")

    def test_quorum_fault_exclusion_and_repair_conflict(self) -> None:
        temporary, _, _, report = self._prepare()
        self.addCleanup(temporary.cleanup)
        ack_candidate = next(
            item
            for item in report["write_confirmations"]
            if item["object_key"] == "IMG-ACK-001"
        )
        self.assertEqual(ack_candidate["confirmed_replicas"], ["A1", "A2"])
        self.assertFalse(ack_candidate["accepted"])
        self.assertEqual(ack_candidate["rejection_reason"], "QUORUM_NOT_MET")
        self.assertTrue(
            any(
                item["objects"][0]["status"] == "NO_VISIBLE_VERSION"
                for item in report["reads"]
                if item["request_id"] == "read-ack-rejected"
            )
        )

        repair_index = {
            (item["replica_id"], item["object_key"]): item
            for item in report["repairs"]["items"]
        }
        self.assertEqual(
            repair_index[("A5", "IMG-REPAIR-001")]["status"], "REPAIRED"
        )
        self.assertTrue(
            repair_index[("A5", "IMG-REPAIR-001")]["repaired_at_tick"] >= 55
        )
        self.assertEqual(
            repair_index[("A2", "IMG-CONFLICT-001")]["resolution"],
            "PRIMARY_VERSION_WINS",
        )
        conflict = report["repairs"]["conflicts"][0]
        self.assertFalse(conflict["silent_overwrite"])
        self.assertEqual(conflict["object_key"], "IMG-CONFLICT-001")
        self.assertEqual(
            len(
                {
                    evidence["version_id"]
                    for evidence in conflict["partition_evidence"]
                }
            ),
            2,
        )
        self.assertIn("A2", report["repairs"]["retry_replica_ids"])
        self.assertIn("B5", report["repairs"]["retry_replica_ids"])


class ConflictPrimaryWinsTests(unittest.TestCase):
    def test_conflicting_primary_branch_wins_even_with_lower_commit_seq(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            replicas = ["R1", "R2", "R3", "R4", "R5"]
            manifest = {
                "shards": {"s1": {"replicas": replicas}},
                "objects": [
                    {
                        "segment_id": "SEG",
                        "epoch_id": "E1",
                        "object_key": "OBJ",
                        "shard_id": "s1",
                    }
                ],
            }
            events = {
                "events": [
                    {
                        "kind": "election",
                        "event_index": 0,
                        "shard_id": "s1",
                        "candidates": [
                            {
                                "candidate_id": "R1",
                                "term": 1,
                                "commit_seq": 0,
                                "supporters": ["R1", "R2", "R3"],
                            }
                        ],
                    },
                    {
                        "kind": "partition",
                        "event_index": 5,
                        "shard_id": "s1",
                        "groups": [["R1"], ["R2", "R3", "R4", "R5"]],
                    },
                    {
                        "kind": "election",
                        "event_index": 5,
                        "shard_id": "s1",
                        "candidates": [
                            {
                                "candidate_id": "R2",
                                "term": 2,
                                "commit_seq": 1,
                                "supporters": ["R2", "R3", "R4"],
                            }
                        ],
                    },
                ]
            }
            base_version_id = make_version_id(
                "SEG", "E1", "OBJ", 1, 1, False, "sha256:base", None
            )
            logs = {
                "entries": [
                    {
                        "replica_id": replica,
                        "segment_id": "SEG",
                        "epoch_id": "E1",
                        "object_key": "OBJ",
                        "shard_id": "s1",
                        "term": 1,
                        "commit_seq": 1,
                        "content_digest": "sha256:base",
                        "writer": "R1",
                        "event_index": tick,
                        "ack_deadline": 2,
                    }
                    for replica, tick in [("R1", 0), ("R2", 1), ("R3", 1)]
                ]
                + [
                    {
                        "replica_id": replica,
                        "segment_id": "SEG",
                        "epoch_id": "E1",
                        "object_key": "OBJ",
                        "shard_id": "s1",
                        "term": 1,
                        "commit_seq": 100,
                        "content_digest": "sha256:old-primary",
                        "parent_version": base_version_id,
                        "writer": "R1",
                        "event_index": tick,
                        "ack_deadline": 4,
                    }
                    for replica, tick in [("R1", 1), ("R2", 2), ("R3", 3)]
                ]
                + [
                    {
                        "replica_id": replica,
                        "segment_id": "SEG",
                        "epoch_id": "E1",
                        "object_key": "OBJ",
                        "shard_id": "s1",
                        "term": 2,
                        "commit_seq": 2,
                        "content_digest": "sha256:current-primary",
                        "parent_version": base_version_id,
                        "writer": "R2",
                        "event_index": tick,
                        "ack_deadline": 9,
                    }
                    for replica, tick in [
                        ("R2", 6),
                        ("R3", 7),
                        ("R4", 8),
                        ("R5", 8),
                    ]
                ]
            }
            reads = {
                "requests": [
                    {
                        "request_id": "r",
                        "segment_id": "SEG",
                        "epoch_id": "E1",
                        "object_key": "OBJ",
                        "target_replica": "R2",
                        "at_event": 10,
                    }
                ]
            }
            for name, value in [
                ("manifest.json", manifest),
                ("logs.json", logs),
                ("events.json", events),
                ("reads.json", reads),
            ]:
                (root / name).write_text(json.dumps(value), encoding="utf-8")

            report = run_arbitration(
                root / "manifest.json",
                root / "logs.json",
                root / "events.json",
                root / "reads.json",
                root / "result",
            )

            self.assertEqual(
                report["primary_arbitration"]["shards"]["s1"]["current_primary"][
                    "primary_id"
                ],
                "R2",
            )
            visible = report["visibility"][0]["visible_version"]
            self.assertEqual(visible["commit_seq"], 2)
            self.assertEqual(visible["content_digest"], "sha256:current-primary")
            self.assertEqual(
                report["visibility"][0]["conflict_primary_winner"],
                visible["version_id"],
            )
            self.assertEqual(report["repairs"]["conflicts"][0]["winner_version_id"], visible["version_id"])
            self.assertEqual(report["reads"][0]["objects"][0]["status"], "VISIBLE")


if __name__ == "__main__":
    unittest.main()
