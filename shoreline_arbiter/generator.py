"""Deterministic fixture and embedded parsed-truth generator."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .util import make_version_id, sha256_text


DEFAULT_SEED = 20261207

ALPHA = ["A1", "A2", "A3", "A4", "A5"]
BETA = ["B1", "B2", "B3", "B4", "B5"]
ALPHA_SHARD = "shard-alpha"
BETA_SHARD = "shard-beta"
SEG_ONE = "SEG-001"
SEG_TWO = "SEG-002"
EPOCH_OLD = "2026-10"
EPOCH_NEW = "2026-11"


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


class FixtureBuilder:
    def __init__(self, seed: int) -> None:
        self.seed = seed
        self.objects: list[dict[str, Any]] = []
        self.records: list[dict[str, Any]] = []
        self.reads: list[dict[str, Any]] = []

    def add_object(
        self,
        segment_id: str,
        epoch_id: str,
        object_key: str,
        shard_id: str,
        object_type: str,
    ) -> None:
        self.objects.append(
            {
                "segment_id": segment_id,
                "epoch_id": epoch_id,
                "object_key": object_key,
                "object_type": object_type,
                "shard_id": shard_id,
            }
        )

    def write_version(
        self,
        *,
        segment_id: str,
        epoch_id: str,
        object_key: str,
        shard_id: str,
        term: int,
        commit_seq: int,
        parent_version: str | None,
        content_digest: str | None,
        tombstone: bool,
        writer: str,
        acknowledgements: list[tuple[str, int]],
        deadline: int,
    ) -> str:
        version_id = make_version_id(
            segment_id,
            epoch_id,
            object_key,
            term,
            commit_seq,
            tombstone,
            content_digest,
            parent_version,
        )
        for replica_id, tick in acknowledgements:
            self.records.append(
                {
                    "replica_id": replica_id,
                    "segment_id": segment_id,
                    "epoch_id": epoch_id,
                    "object_key": object_key,
                    "shard_id": shard_id,
                    "term": term,
                    "commit_seq": commit_seq,
                    "tombstone": tombstone,
                    "content_digest": content_digest,
                    "parent_version": parent_version,
                    "event_index": tick,
                    "ack_deadline": deadline,
                    "writer": writer,
                }
            )
        return version_id


def build_fixture(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    def _digest(label: str) -> str:
        return "sha256:" + sha256_text(
            f"shoreline-object:{seed}:{label}"
        )[:32]

    builder = FixtureBuilder(seed)

    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-PC-001", ALPHA_SHARD, "pointcloud")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-PAN-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_NEW, "IMG-PAN-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-DEL-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-ACK-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-CONFLICT-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-REPAIR-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-RETRY-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-BAD-PARENT-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-BAD-TERM-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-DUP-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_ONE, EPOCH_OLD, "IMG-DUP-001", ALPHA_SHARD, "image")
    builder.add_object(SEG_TWO, EPOCH_NEW, "IMG-S2-001", BETA_SHARD, "image")

    def all_a(tick_start: int) -> list[tuple[str, int]]:
        return [(replica, tick_start + index) for index, replica in enumerate(ALPHA)]

    # Initial term and a normal write.
    a1_v1 = builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-001:v1"),
        tombstone=False,
        writer="A1",
        acknowledgements=[
            ("A1", 1),
            ("A2", 1),
            ("A3", 2),
            ("A4", 2),
            ("A5", 2),
        ],
        deadline=3,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-001",
        shard_id=ALPHA_SHARD,
        term=2,
        commit_seq=2,
        parent_version=a1_v1,
        content_digest=_digest("IMG-001:v2"),
        tombstone=False,
        writer="A2",
        acknowledgements=[("A1", 28), ("A2", 29), ("A3", 30), ("A4", 30)],
        deadline=31,
    )

    # This write is quarantined by two failures and one missing acknowledgement.
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-ACK-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-ACK-001:v1"),
        tombstone=False,
        writer="A1",
        acknowledgements=[("A1", 4), ("A2", 5), ("A3", 5), ("A4", 6)],
        deadline=6,
    )

    # Normal version, unconfirmed tombstone later, plus one lagging replica.
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-PC-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-PC-001:v1"),
        tombstone=False,
        writer="A1",
        acknowledgements=all_a(9),
        deadline=14,
    )
    pc_v1 = make_version_id(
        SEG_ONE,
        EPOCH_OLD,
        "IMG-PC-001",
        1,
        1,
        False,
        _digest("IMG-PC-001:v1"),
        None,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-PC-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=2,
        parent_version=pc_v1,
        content_digest=None,
        tombstone=True,
        writer="A1",
        acknowledgements=[("A1", 23), ("A2", 24), ("A3", 24)],
        deadline=25,
    )

    # A known old epoch of IMG-PAN-001 must not be used as a read fallback.
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-PAN-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-PAN-001:old"),
        tombstone=False,
        writer="A1",
        acknowledgements=all_a(15),
        deadline=20,
    )

    # Confirmed tombstone in the old epoch.
    del_v1 = builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-DEL-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-DEL-001:v1"),
        tombstone=False,
        writer="A1",
        acknowledgements=all_a(9),
        deadline=14,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-DEL-001",
        shard_id=ALPHA_SHARD,
        term=2,
        commit_seq=2,
        parent_version=del_v1,
        content_digest=None,
        tombstone=True,
        writer="A2",
        acknowledgements=[("A1", 34), ("A2", 34), ("A3", 35), ("A4", 36)],
        deadline=37,
    )

    # Conflicting confirmed branches both descend from the same base version.
    conflict_v1 = builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-CONFLICT-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-CONFLICT-001:base"),
        tombstone=False,
        writer="A1",
        acknowledgements=[("A1", 12), ("A2", 12), ("A3", 13)],
        deadline=15,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-CONFLICT-001",
        shard_id=ALPHA_SHARD,
        term=2,
        commit_seq=2,
        parent_version=conflict_v1,
        content_digest=_digest("IMG-CONFLICT-001:branch-a"),
        tombstone=False,
        writer="A2",
        acknowledgements=[("A1", 31), ("A2", 32), ("A3", 33)],
        deadline=34,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-CONFLICT-001",
        shard_id=ALPHA_SHARD,
        term=3,
        commit_seq=3,
        parent_version=conflict_v1,
        content_digest=_digest("IMG-CONFLICT-001:branch-b"),
        tombstone=False,
        writer="A4",
        acknowledgements=[("A1", 39), ("A4", 40), ("A5", 41)],
        deadline=42,
    )

    # G starts with full replication. Its second version is repaired on A5.
    repair_v1 = builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-REPAIR-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-REPAIR-001:v1"),
        tombstone=False,
        writer="A1",
        acknowledgements=all_a(17),
        deadline=22,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-REPAIR-001",
        shard_id=ALPHA_SHARD,
        term=3,
        commit_seq=2,
        parent_version=repair_v1,
        content_digest=_digest("IMG-REPAIR-001:v2"),
        tombstone=False,
        writer="A4",
        acknowledgements=[("A1", 45), ("A2", 46), ("A3", 47), ("A4", 47)],
        deadline=48,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-REPAIR-001",
        shard_id=ALPHA_SHARD,
        term=3,
        commit_seq=2,
        parent_version=repair_v1,
        content_digest=_digest("IMG-REPAIR-001:v2"),
        tombstone=False,
        writer="A4",
        acknowledgements=[("A5", 55)],
        deadline=55,
    )

    retry_v1 = builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-RETRY-001",
        shard_id=ALPHA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-RETRY-001:v1"),
        tombstone=False,
        writer="A1",
        acknowledgements=all_a(9),
        deadline=14,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_OLD,
        object_key="IMG-RETRY-001",
        shard_id=ALPHA_SHARD,
        term=3,
        commit_seq=2,
        parent_version=retry_v1,
        content_digest=_digest("IMG-RETRY-001:v2"),
        tombstone=False,
        writer="A4",
        acknowledgements=[("A1", 50), ("A3", 51), ("A4", 52), ("A5", 52)],
        deadline=53,
    )

    # New-epoch object with the same logical key as the old epoch.
    pan_new_v1 = builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_NEW,
        object_key="IMG-PAN-001",
        shard_id=ALPHA_SHARD,
        term=3,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-PAN-001:new"),
        tombstone=False,
        writer="A4",
        acknowledgements=all_a(44),
        deadline=49,
    )
    builder.write_version(
        segment_id=SEG_ONE,
        epoch_id=EPOCH_NEW,
        object_key="IMG-PAN-001",
        shard_id=ALPHA_SHARD,
        term=3,
        commit_seq=2,
        parent_version=pan_new_v1,
        content_digest=None,
        tombstone=True,
        writer="A4",
        acknowledgements=[("A1", 47), ("A2", 48), ("A3", 48), ("A4", 48), ("A5", 49)],
        deadline=50,
    )

    # Intentional invalid records.
    builder.records.append(
        {
            "replica_id": "A1",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-BAD-PARENT-001",
            "shard_id": ALPHA_SHARD,
            "term": 3,
            "commit_seq": 2,
            "tombstone": False,
            "content_digest": _digest("IMG-BAD-PARENT-001:v2"),
            "parent_version": "v:missing-parent",
            "event_index": 57,
            "ack_deadline": 58,
            "writer": "A4",
        }
    )
    builder.records.append(
        {
            "replica_id": "A1",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-BAD-TERM-001",
            "shard_id": ALPHA_SHARD,
            "term": 2,
            "commit_seq": 1,
            "tombstone": False,
            "content_digest": _digest("IMG-BAD-TERM-001:v1"),
            "parent_version": None,
            "event_index": 56,
            "ack_deadline": 57,
            "writer": "A2",
        }
    )
    builder.records.append(
        {
            "replica_id": "A1",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-DUP-001",
            "shard_id": ALPHA_SHARD,
            "term": 1,
            "commit_seq": 1,
            "tombstone": False,
            "content_digest": _digest("IMG-DUP-001:v1"),
            "parent_version": None,
            "event_index": 10,
            "ack_deadline": 11,
            "writer": "A1",
        }
    )

    # Beta shard: one replica remains down, requiring degraded reads and repair.
    s2_v1 = builder.write_version(
        segment_id=SEG_TWO,
        epoch_id=EPOCH_NEW,
        object_key="IMG-S2-001",
        shard_id=BETA_SHARD,
        term=1,
        commit_seq=1,
        parent_version=None,
        content_digest=_digest("IMG-S2-001:v1"),
        tombstone=False,
        writer="B1",
        acknowledgements=[("B1", 1), ("B2", 2), ("B3", 3), ("B4", 4)],
        deadline=5,
    )
    builder.write_version(
        segment_id=SEG_TWO,
        epoch_id=EPOCH_NEW,
        object_key="IMG-S2-001",
        shard_id=BETA_SHARD,
        term=1,
        commit_seq=2,
        parent_version=s2_v1,
        content_digest=_digest("IMG-S2-001:v2"),
        tombstone=False,
        writer="B1",
        acknowledgements=[("B1", 10), ("B2", 10), ("B3", 11), ("B4", 12)],
        deadline=13,
    )

    events = [
        {
            "kind": "election",
            "event_index": 0,
            "shard_id": ALPHA_SHARD,
            "candidates": [
                {
                    "candidate_id": "A1",
                    "term": 1,
                    "commit_seq": 0,
                    "supporters": ["A1", "A2", "A3"],
                }
            ],
        },
        {
            "kind": "replica_failure",
            "event_index": 3,
            "shard_id": ALPHA_SHARD,
            "replicas": ["A3", "A4"],
        },
        {
            "kind": "replica_recovery",
            "event_index": 8,
            "shard_id": ALPHA_SHARD,
            "replicas": ["A3", "A4"],
        },
        {
            "kind": "replica_failure",
            "event_index": 22,
            "shard_id": ALPHA_SHARD,
            "replicas": ["A3"],
        },
        {
            "kind": "replica_recovery",
            "event_index": 26,
            "shard_id": ALPHA_SHARD,
            "replicas": ["A3"],
        },
        {
            "kind": "election",
            "event_index": 27,
            "shard_id": ALPHA_SHARD,
            "candidates": [
                {
                    "candidate_id": "A2",
                    "term": 2,
                    "commit_seq": 12,
                    "supporters": ["A1", "A2", "A3"],
                },
                {
                    "candidate_id": "A4",
                    "term": 2,
                    "commit_seq": 12,
                    "supporters": ["A2", "A3", "A4"],
                },
            ],
        },
        {
            "kind": "partition",
            "event_index": 30,
            "shard_id": ALPHA_SHARD,
            "groups": [["A1", "A2", "A3"], ["A4", "A5"]],
        },
        {
            "kind": "heal",
            "event_index": 34,
            "shard_id": ALPHA_SHARD,
        },
        {
            "kind": "partition",
            "event_index": 37,
            "shard_id": ALPHA_SHARD,
            "groups": [["A1", "A4", "A5"], ["A2", "A3"]],
        },
        {
            "kind": "election",
            "event_index": 38,
            "shard_id": ALPHA_SHARD,
            "candidates": [
                {
                    "candidate_id": "A4",
                    "term": 3,
                    "commit_seq": 20,
                    "supporters": ["A1", "A4", "A5"],
                }
            ],
        },
        {
            "kind": "heal",
            "event_index": 43,
            "shard_id": ALPHA_SHARD,
        },
        {
            "kind": "replica_failure",
            "event_index": 49,
            "shard_id": ALPHA_SHARD,
            "replicas": ["A2"],
        },
        {
            "kind": "election",
            "event_index": 0,
            "shard_id": BETA_SHARD,
            "candidates": [
                {
                    "candidate_id": "B1",
                    "term": 1,
                    "commit_seq": 0,
                    "supporters": ["B1", "B2", "B3"],
                }
            ],
        },
        {
            "kind": "replica_failure",
            "event_index": 6,
            "shard_id": BETA_SHARD,
            "replicas": ["B5"],
        },
    ]

    builder.reads = [
        {
            "request_id": "read-visible",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-001",
            "target_replica": "A1",
            "at_event": 65,
        },
        {
            "request_id": "read-ack-rejected",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-ACK-001",
            "target_replica": "A1",
            "at_event": 65,
        },
        {
            "request_id": "read-unconfirmed-tombstone",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-PC-001",
            "target_replica": "A1",
            "at_event": 65,
        },
        {
            "request_id": "read-confirmed-tombstone",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-DEL-001",
            "target_replica": "A1",
            "at_event": 65,
        },
        {
            "request_id": "read-tombstone-stale-target",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-DEL-001",
            "target_replica": "A5",
            "at_event": 65,
        },
        {
            "request_id": "read-new-epoch-deleted",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_NEW,
            "object_key": "IMG-PAN-001",
            "target_replica": "A1",
            "at_event": 65,
        },
        {
            "request_id": "read-conflict-winner",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-CONFLICT-001",
            "target_replica": "A2",
            "at_event": 65,
        },
        {
            "request_id": "read-repaired-replica",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-REPAIR-001",
            "target_replica": "A5",
            "at_event": 65,
        },
        {
            "request_id": "read-retry-replica",
            "segment_id": SEG_ONE,
            "epoch_id": EPOCH_OLD,
            "object_key": "IMG-RETRY-001",
            "target_replica": "A2",
            "at_event": 65,
        },
        {
            "request_id": "read-beta-degraded",
            "segment_id": SEG_TWO,
            "epoch_id": EPOCH_NEW,
            "object_key": "IMG-S2-001",
            "target_replica": "B5",
            "at_event": 65,
        },
    ]

    manifest = {
        "schema_version": 1,
        "generator_seed": seed,
        "shards": {
            ALPHA_SHARD: {"replicas": ALPHA},
            BETA_SHARD: {"replicas": BETA},
        },
        "segments": [
            {"segment_id": SEG_ONE, "name": "岸段一", "epochs": [EPOCH_OLD, EPOCH_NEW]},
            {"segment_id": SEG_TWO, "name": "岸段二", "epochs": [EPOCH_NEW]},
        ],
        "objects": builder.objects,
    }
    replica_logs = {"entries": builder.records}
    return {
        "seed": seed,
        "manifest": manifest,
        "replica_logs": replica_logs,
        "events": {"events": events},
        "read_requests": {"requests": builder.reads},
        "truth": build_truth(seed),
    }


def build_truth(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Hand-maintained parsed truth, independent of argv parsing."""

    def _digest(label: str) -> str:
        return "sha256:" + sha256_text(
            f"shoreline-object:{seed}:{label}"
        )[:32]

    return {
        "truth_version": 1,
        "description": (
            "Parsed ground truth for the deterministic sample. Version identities are "
            "checked by status, term, commit_seq and content digest rather than by running "
            "the same resolver."
        ),
        "current_primaries": {
            ALPHA_SHARD: {"term": 3, "primary_id": "A4", "commit_seq": 20},
            BETA_SHARD: {"term": 1, "primary_id": "B1", "commit_seq": 0},
        },
        "visible_versions": {
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-001": {
                "status": "VISIBLE",
                "content_digest": _digest("IMG-001:v2"),
                "term": 2,
                "commit_seq": 2,
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-PC-001": {
                "status": "VISIBLE",
                "content_digest": _digest("IMG-PC-001:v1"),
                "term": 1,
                "commit_seq": 1,
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-DEL-001": {
                "status": "DELETED",
                "term": 2,
                "commit_seq": 2,
                "tombstone": True,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-ACK-001": {
                "status": "NO_CONFIRMED_VERSION",
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-CONFLICT-001": {
                "status": "VISIBLE",
                "content_digest": _digest("IMG-CONFLICT-001:branch-b"),
                "term": 3,
                "commit_seq": 3,
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-REPAIR-001": {
                "status": "VISIBLE",
                "content_digest": _digest("IMG-REPAIR-001:v2"),
                "term": 3,
                "commit_seq": 2,
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-RETRY-001": {
                "status": "VISIBLE",
                "content_digest": _digest("IMG-RETRY-001:v2"),
                "term": 3,
                "commit_seq": 2,
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-PAN-001": {
                "status": "VISIBLE",
                "content_digest": _digest("IMG-PAN-001:old"),
                "term": 1,
                "commit_seq": 1,
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_NEW}|IMG-PAN-001": {
                "status": "DELETED",
                "term": 3,
                "commit_seq": 2,
                "tombstone": True,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-BAD-PARENT-001": {
                "status": "NO_CONFIRMED_VERSION",
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-BAD-TERM-001": {
                "status": "NO_CONFIRMED_VERSION",
                "tombstone": False,
            },
            f"{SEG_ONE}|{EPOCH_OLD}|IMG-DUP-001": {
                "status": "INVALID_OBJECT_REGISTRATION",
                "tombstone": False,
            },
            f"{SEG_TWO}|{EPOCH_NEW}|IMG-S2-001": {
                "status": "VISIBLE",
                "content_digest": _digest("IMG-S2-001:v2"),
                "term": 1,
                "commit_seq": 2,
                "tombstone": False,
            },
        },
        "rejected_writes": [
            {
                "segment_id": SEG_ONE,
                "epoch_id": EPOCH_OLD,
                "object_key": "IMG-ACK-001",
                "term": 1,
                "commit_seq": 1,
            },
            {
                "segment_id": SEG_ONE,
                "epoch_id": EPOCH_OLD,
                "object_key": "IMG-PC-001",
                "term": 1,
                "commit_seq": 2,
            },
        ],
        "conflict_keys": [f"{SEG_ONE}|{EPOCH_OLD}|IMG-CONFLICT-001"],
        "repairs": [
            {
                "shard_id": ALPHA_SHARD,
                "replica_id": "A5",
                "object_key": "IMG-REPAIR-001",
                "status": "REPAIRED",
                "retry_required": False,
                "after_content_digest": _digest("IMG-REPAIR-001:v2"),
            },
            {
                "shard_id": ALPHA_SHARD,
                "replica_id": "A5",
                "object_key": "IMG-001",
                "status": "RETRY_REQUIRED",
                "retry_required": True,
                "after_content_digest": _digest("IMG-001:v2"),
            },
            {
                "shard_id": ALPHA_SHARD,
                "replica_id": "A2",
                "object_key": "IMG-RETRY-001",
                "status": "RETRY_REQUIRED",
                "retry_required": True,
                "after_content_digest": _digest("IMG-RETRY-001:v2"),
            },
            {
                "shard_id": BETA_SHARD,
                "replica_id": "B5",
                "object_key": "IMG-S2-001",
                "status": "RETRY_REQUIRED",
                "retry_required": True,
                "after_content_digest": _digest("IMG-S2-001:v2"),
            },
        ],
        "retry_replica_ids": ["A2", "A3", "A5", "B5"],
        "invalid_records": [
            {
                "record_type": "manifest_registration",
                "replica_id": None,
                "object_key": "IMG-DUP-001",
                "reason": "OBJECT_KEY_DUPLICATE_REGISTRATION",
            },
            {"replica_id": "A1", "object_key": "IMG-BAD-PARENT-001", "reason": "PARENT_VERSION_MISSING"},
            {"replica_id": "A1", "object_key": "IMG-BAD-TERM-001", "reason": "TERM_TOKEN_REGRESSION"},
            {"replica_id": "A1", "object_key": "IMG-DUP-001", "reason": "OBJECT_KEY_DUPLICATE_REGISTRATION"},
        ],
        "reads": [
            {
                "request_id": "read-visible",
                "status": "VISIBLE",
                "deleted": False,
                "objects": {"IMG-001": {"status": "VISIBLE", "deleted": False}},
            },
            {
                "request_id": "read-ack-rejected",
                "status": "VISIBLE_DEGRADED",
                "deleted": False,
                "objects": {"IMG-ACK-001": {"status": "NO_VISIBLE_VERSION", "deleted": False}},
            },
            {
                "request_id": "read-unconfirmed-tombstone",
                "status": "VISIBLE",
                "deleted": False,
                "objects": {"IMG-PC-001": {"status": "VISIBLE", "deleted": False}},
            },
            {
                "request_id": "read-confirmed-tombstone",
                "status": "DELETED",
                "deleted": True,
                "objects": {"IMG-DEL-001": {"status": "DELETED", "deleted": True}},
            },
            {
                "request_id": "read-tombstone-stale-target",
                "status": "DELETED_DEGRADED",
                "deleted": True,
                "objects": {"IMG-DEL-001": {"status": "DELETED", "deleted": True}},
            },
            {
                "request_id": "read-new-epoch-deleted",
                "status": "DELETED",
                "deleted": True,
                "objects": {"IMG-PAN-001": {"status": "DELETED", "deleted": True}},
            },
            {
                "request_id": "read-conflict-winner",
                "status": "VISIBLE_DEGRADED",
                "deleted": False,
                "objects": {"IMG-CONFLICT-001": {"status": "VISIBLE", "deleted": False}},
            },
            {
                "request_id": "read-repaired-replica",
                "status": "VISIBLE",
                "deleted": False,
                "objects": {"IMG-REPAIR-001": {"status": "VISIBLE", "deleted": False}},
            },
            {
                "request_id": "read-retry-replica",
                "status": "VISIBLE_DEGRADED",
                "deleted": False,
                "objects": {"IMG-RETRY-001": {"status": "VISIBLE", "deleted": False}},
            },
            {
                "request_id": "read-beta-degraded",
                "status": "VISIBLE_DEGRADED",
                "deleted": False,
                "objects": {"IMG-S2-001": {"status": "VISIBLE", "deleted": False}},
            },
        ],
    }


def generate_fixture(output_dir: str | Path, seed: int = DEFAULT_SEED) -> dict[str, Path]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    fixture = build_fixture(seed)
    _write_json(output_dir / "manifest.json", fixture["manifest"])
    _write_json(output_dir / "replica_logs.json", fixture["replica_logs"])
    _write_json(output_dir / "events.json", fixture["events"])
    _write_json(output_dir / "read_requests.json", fixture["read_requests"])
    _write_json(output_dir / "truth.json", fixture["truth"])
    return {
        "manifest": output_dir / "manifest.json",
        "replica_logs": output_dir / "replica_logs.json",
        "events": output_dir / "events.json",
        "reads": output_dir / "read_requests.json",
        "truth": output_dir / "truth.json",
    }
