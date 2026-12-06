"""Load and normalize manifest, replica logs, events and read requests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .util import (
    ERROR_KEY_INVALID,
    as_bool,
    as_int,
    digest_of,
    first_value,
    make_version_id,
    majority_size,
)


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_json_or_jsonl(path: str | Path) -> Any:
    text = Path(path).read_text(encoding="utf-8").strip()
    if not text:
        return []
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        records = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path}:{line_number}: invalid JSONL: {exc}") from exc
        return records


def _normalize_object(raw: dict[str, Any], index: int) -> dict[str, Any]:
    segment_id = str(first_value(raw, "segment_id", "segment", default="")).strip()
    epoch_id = str(first_value(raw, "epoch_id", "epoch", "period", default="")).strip()
    object_key = str(first_value(raw, "object_key", "key", "object_id", default="")).strip()
    shard_id = str(first_value(raw, "shard_id", "shard", "partition_id", default="")).strip()
    replicas = first_value(raw, "replicas", "replica_ids", default=None)
    if isinstance(replicas, dict):
        replicas = list(replicas)
    if replicas is not None:
        replicas = [str(item).strip() for item in replicas]
    return {
        "_index": index,
        "_raw": raw,
        "segment_id": segment_id,
        "epoch_id": epoch_id,
        "object_key": object_key,
        "object_type": str(first_value(raw, "object_type", "type", default="object")),
        "shard_id": shard_id,
        "replicas": replicas,
        "content_digest": first_value(raw, "content_digest", "digest", default=None),
        "_invalid_reasons": [],
    }


def parse_manifest(document: Any) -> dict[str, Any]:
    if isinstance(document, list):
        raw_objects = document
        root: dict[str, Any] = {}
    elif isinstance(document, dict):
        root = document
        raw_objects = first_value(root, "objects", "object_manifest", "items", default=[])
        if isinstance(raw_objects, dict):
            raw_objects = list(raw_objects.values())
    else:
        raise ValueError("manifest must be a JSON object or a list of objects")

    objects = [_normalize_object(raw, index) for index, raw in enumerate(raw_objects)]
    by_key: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for obj in objects:
        key = (obj["segment_id"], obj["epoch_id"], obj["object_key"])
        by_key.setdefault(key, []).append(obj)

    for key, entries in by_key.items():
        if len(entries) > 1:
            indexes = [entry["_index"] for entry in entries]
            for entry in entries:
                entry["_invalid_reasons"].append(
                    {
                        "code": ERROR_KEY_INVALID,
                        "reason": "OBJECT_KEY_DUPLICATE_REGISTRATION",
                        "detail": "the same segment/epoch/object_key is registered more than once",
                        "record_indexes": indexes,
                    }
                )

    object_index: dict[tuple[str, str, str], dict[str, Any]] = {}
    for key, entries in by_key.items():
        object_index[key] = entries[0] if len(entries) == 1 else None

    segments = first_value(root, "segments", "survey_segments", default=[])
    if isinstance(segments, dict):
        segments = list(segments.values())
    shards = first_value(root, "shards", "shard_specs", "partitions", default={})
    return {
        "schema_version": as_int(first_value(root, "schema_version", default=1), 1),
        "raw": root,
        "objects": objects,
        "object_index": object_index,
        "duplicate_keys": {
            key for key, entries in by_key.items() if len(entries) > 1
        },
        "segments": segments or [],
        "shards": shards or {},
    }


def parse_replica_logs(document: Any) -> list[dict[str, Any]]:
    """Normalize several convenient JSON/JSONL layouts into one record list."""

    raw_records: list[tuple[dict[str, Any], str | None]] = []

    def add_records(items: Any, default_replica: str | None = None) -> None:
        if items is None:
            return
        if isinstance(items, dict):
            items = list(items.values())
        if not isinstance(items, list):
            raise ValueError("replica log entries must be an array")
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("each replica log entry must be an object")
            raw_records.append((item, default_replica))

    if isinstance(document, list):
        add_records(document)
    elif isinstance(document, dict):
        if "entries" in document or "logs" in document or "writes" in document:
            add_records(first_value(document, "entries", "logs", "writes", default=[]))
        else:
            for replica_id, entries in document.items():
                if isinstance(entries, (list, dict)):
                    add_records(entries, str(replica_id))
                elif isinstance(entries, dict) and "entries" in entries:
                    add_records(entries["entries"], str(replica_id))
    else:
        raise ValueError("replica logs must be a JSON object or array")

    records: list[dict[str, Any]] = []
    for input_index, (raw, default_replica) in enumerate(raw_records):
        replica_id = str(
            first_value(raw, "replica_id", "replica", "node_id", default=default_replica or "")
        ).strip()
        segment_id = str(first_value(raw, "segment_id", "segment", default="")).strip()
        epoch_id = str(first_value(raw, "epoch_id", "epoch", "period", default="")).strip()
        object_key = str(first_value(raw, "object_key", "key", "object_id", default="")).strip()
        shard_id = str(first_value(raw, "shard_id", "shard", "partition_id", default="")).strip()
        term = as_int(first_value(raw, "term", "term_token", "term_id", default=None), None)
        commit_seq = as_int(
            first_value(raw, "commit_seq", "commit_index", "sequence", "seq", default=None),
            None,
        )
        tombstone = as_bool(
            first_value(raw, "tombstone", "is_tombstone", "deleted", default=False),
            False,
        )
        content_digest = first_value(
            raw, "content_digest", "digest", "checksum", default=None
        )
        if tombstone:
            content_digest = None
        parent_version = first_value(
            raw, "parent_version", "parent_version_id", "parent", default=None
        )
        event_index = as_int(
            first_value(raw, "event_index", "logical_time", "tick", "time", default=None),
            None,
        )
        ack_deadline = as_int(
            first_value(raw, "ack_deadline", "deadline", "ack_by", default=None),
            None,
        )
        writer_id = first_value(
            raw, "writer", "primary_id", "writer_replica", "written_by", default=None
        )
        if writer_id is not None:
            writer_id = str(writer_id).strip()

        if event_index is None:
            event_index = input_index
        if ack_deadline is None and "ack_deadline" in raw:
            ack_deadline = as_int(raw.get("ack_deadline"), None)

        record = {
            "_input_index": input_index,
            "_raw": raw,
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
            "event_index": event_index,
            "ack_deadline": ack_deadline,
            "writer_id": writer_id,
            "_valid": True,
            "_invalid_reasons": [],
            "_version_id": None,
        }
        records.append(record)
    return records


def _event_kind(raw: dict[str, Any]) -> str:
    kind = str(
        first_value(raw, "kind", "type", "event_type", "event", default="")
    ).strip().lower()
    aliases = {
        "failure": "replica_failure",
        "replica_failed": "replica_failure",
        "replica_down": "replica_failure",
        "node_failure": "replica_failure",
        "recovery": "replica_recovery",
        "replica_recovered": "replica_recovery",
        "replica_up": "replica_recovery",
        "network_partition": "partition",
        "network_split": "partition",
        "split": "partition",
        "partition_recovery": "heal",
        "network_heal": "heal",
        "partition_healed": "heal",
        "leader_election": "election",
        "primary_election": "election",
    }
    return aliases.get(kind, kind)


def parse_events(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, list):
        raw_events = document
    elif isinstance(document, dict):
        raw_events = first_value(document, "events", "event_sequence", "items", default=[])
    else:
        raise ValueError("events must be a JSON object or array")
    if isinstance(raw_events, dict):
        raw_events = list(raw_events.values())

    events: list[dict[str, Any]] = []
    for input_index, raw in enumerate(raw_events):
        if not isinstance(raw, dict):
            raise ValueError("each event must be an object")
        kind = _event_kind(raw)
        event_index = as_int(
            first_value(raw, "event_index", "logical_time", "tick", "time", default=None),
            input_index,
        )
        shard_id = first_value(raw, "shard_id", "shard", "partition_id", default=None)
        if shard_id is not None:
            shard_id = str(shard_id)
        replicas = first_value(raw, "replicas", "replica_ids", default=None)
        if replicas is not None and not isinstance(replicas, list):
            replicas = [replicas]
        replicas = [str(item) for item in (replicas or [])]
        replica_id = first_value(raw, "replica_id", "replica", "node_id", default=None)
        if replica_id is not None and str(replica_id) not in replicas:
            replicas.append(str(replica_id))
        groups = first_value(raw, "groups", "sides", "partitions", default=None)
        if groups is None and kind == "partition":
            group_a = first_value(raw, "group_a", "side_a", default=None)
            group_b = first_value(raw, "group_b", "side_b", default=None)
            if group_a is not None or group_b is not None:
                groups = [group_a or [], group_b or []]
        if isinstance(groups, list):
            groups = [[str(item) for item in group] for group in groups if isinstance(group, list)]

        candidates_raw = first_value(raw, "candidates", "candidate_primaries", default=None)
        candidates: list[dict[str, Any]] = []
        if kind == "election":
            if candidates_raw is None:
                candidate_raw = dict(raw)
                candidate_raw["_event_index"] = event_index
                candidate_raw["_input_index"] = input_index
                candidates.append(candidate_raw)
            elif isinstance(candidates_raw, list):
                for candidate_index, candidate in enumerate(candidates_raw):
                    if not isinstance(candidate, dict):
                        continue
                    expanded = dict(candidate)
                    expanded.setdefault("term", raw.get("term"))
                    expanded.setdefault("shard_id", raw.get("shard_id", shard_id))
                    expanded.setdefault(
                        "event_index",
                        first_value(candidate, "event_index", default=event_index),
                    )
                    expanded["_event_index"] = event_index
                    expanded["_input_index"] = input_index
                    expanded["_candidate_index"] = candidate_index
                    candidates.append(expanded)

        event = {
            "_input_index": input_index,
            "kind": kind,
            "event_index": event_index,
            "shard_id": shard_id,
            "replica_ids": replicas,
            "groups": groups,
            "candidates": candidates,
            "raw": raw,
        }
        events.append(event)
    return events


def parse_reads(document: Any) -> list[dict[str, Any]]:
    if isinstance(document, list):
        raw_requests = document
    elif isinstance(document, dict):
        raw_requests = first_value(document, "requests", "reads", "items", default=[])
    else:
        raise ValueError("read requests must be a JSON object or array")
    if isinstance(raw_requests, dict):
        raw_requests = list(raw_requests.values())

    requests = []
    for index, raw in enumerate(raw_requests):
        if not isinstance(raw, dict):
            raise ValueError("each read request must be an object")
        target = first_value(raw, "target_replica", "replica_id", "replica", default=None)
        request = {
            "_index": index,
            "request_id": str(
                first_value(raw, "request_id", "id", default=f"read-{index + 1:04d}")
            ),
            "segment_id": str(
                first_value(raw, "segment_id", "segment", default="")
            ).strip(),
            "epoch_id": str(
                first_value(raw, "epoch_id", "epoch", "period", default="")
            ).strip(),
            "target_replica": None if target is None else str(target),
            "object_key": first_value(raw, "object_key", "key", default=None),
            "at_event": as_int(
                first_value(raw, "at_event", "event_index", "logical_time", "tick", default=None),
                None,
            ),
            "raw": raw,
        }
        if request["object_key"] is not None:
            request["object_key"] = str(request["object_key"])
        requests.append(request)
    return requests


def build_shard_specs(
    manifest: dict[str, Any],
    records: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Infer and merge replica membership for every shard."""

    replica_sets: dict[str, list[str]] = {}
    declared: dict[str, list[str]] = {}

    def add(shard: str, replicas: Iterable[Any], authoritative: bool = False) -> None:
        if not shard:
            return
        bucket = declared if authoritative else replica_sets
        bucket.setdefault(shard, [])
        for item in replicas:
            replica = str(item).strip()
            if replica and replica not in bucket[shard]:
                bucket[shard].append(replica)

    raw_shards = manifest.get("shards") or {}
    if isinstance(raw_shards, dict):
        for shard_id, spec in raw_shards.items():
            replicas = spec
            if isinstance(spec, dict):
                replicas = first_value(spec, "replicas", "replica_ids", default=[])
            add(str(shard_id), replicas or [], authoritative=True)
    elif isinstance(raw_shards, list):
        for spec in raw_shards:
            if not isinstance(spec, dict):
                continue
            shard_id = first_value(spec, "shard_id", "shard", "id", default="")
            replicas = first_value(spec, "replicas", "replica_ids", default=[])
            add(str(shard_id), replicas, authoritative=True)

    for obj in manifest["objects"]:
        if obj.get("replicas"):
            add(obj["shard_id"], obj["replicas"], authoritative=True)

    for record in records:
        if record["shard_id"] and record["replica_id"]:
            add(record["shard_id"], [record["replica_id"]])

    for event in events:
        if event["kind"] != "election":
            continue
        shard_id = str(event.get("shard_id") or "")
        for candidate in event["candidates"]:
            candidate_shard = str(candidate.get("shard_id") or shard_id)
            candidate_id = first_value(
                candidate, "candidate_id", "candidate", "primary_id", "replica_id", default=None
            )
            if candidate_id is not None:
                add(candidate_shard, [candidate_id])
            supporters = first_value(
                candidate, "supporters", "votes", "support", default=[]
            )
            if isinstance(supporters, (str, int)):
                supporters = [supporters]
            add(candidate_shard, supporters or [])

    all_shards = sorted(set(declared) | set(replica_sets))
    specs: dict[str, dict[str, Any]] = {}
    for shard_id in all_shards:
        members = declared.get(shard_id, [])
        if not members:
            members = replica_sets.get(shard_id, [])
        members = sorted(members)
        specs[shard_id] = {
            "shard_id": shard_id,
            "replicas": members,
            "replica_count": len(members),
            "quorum": majority_size(len(members)),
            "declared_replica_count": len(declared.get(shard_id, [])),
        }
    return specs


def attach_version_ids(records: list[dict[str, Any]]) -> None:
    for record in records:
        if all(
            record[field] is not None
            for field in ("term", "commit_seq")
        ) and record["segment_id"] and record["epoch_id"] and record["object_key"]:
            record["_version_id"] = make_version_id(
                record["segment_id"],
                record["epoch_id"],
                record["object_key"],
                record["term"],
                record["commit_seq"],
                record["tombstone"],
                record["content_digest"],
                record["parent_version"],
            )


def validate_inputs(
    manifest: dict[str, Any],
    records: list[dict[str, Any]],
    shard_specs: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Apply E_KEY_INVALID checks and return (valid records, invalid records)."""

    attach_version_ids(records)

    invalid: list[dict[str, Any]] = []

    def reject(record: dict[str, Any], reason: str, detail: str) -> None:
        if not record["_valid"]:
            record["_invalid_reasons"].append(
                {"code": ERROR_KEY_INVALID, "reason": reason, "detail": detail}
            )
            return
        record["_valid"] = False
        record["_invalid_reasons"].append(
            {"code": ERROR_KEY_INVALID, "reason": reason, "detail": detail}
        )
        invalid.append(record)

    for record in records:
        if not record["replica_id"]:
            reject(record, "MISSING_REPLICA_ID", "replica_id is required")
            continue
        if not (record["segment_id"] and record["epoch_id"] and record["object_key"]):
            reject(record, "MISSING_OBJECT_IDENTITY", "segment_id/epoch_id/object_key required")
            continue
        if record["term"] is None or record["term"] < 1:
            reject(record, "INVALID_TERM_TOKEN", "term token must be a positive integer")
            continue
        if record["commit_seq"] is None or record["commit_seq"] < 1:
            reject(record, "INVALID_COMMIT_SEQ", "commit_seq must be a positive integer")
            continue

        key = (record["segment_id"], record["epoch_id"], record["object_key"])
        if key in manifest.get("duplicate_keys", set()):
            reject(
                record,
                "OBJECT_KEY_DUPLICATE_REGISTRATION",
                "object key has multiple manifest registrations",
            )
            continue
        obj = manifest["object_index"].get(key)
        if obj is None:
            reject(record, "OBJECT_KEY_NOT_REGISTERED", "object key is not registered")
            continue
        if obj["_invalid_reasons"]:
            reject(record, "OBJECT_KEY_DUPLICATE_REGISTRATION", "object key registration is invalid")
            continue
        if not record["shard_id"]:
            record["shard_id"] = obj["shard_id"]
        if obj["shard_id"] and record["shard_id"] != obj["shard_id"]:
            reject(
                record,
                "SHARD_MISMATCH",
                f"record shard {record['shard_id']} does not match manifest shard {obj['shard_id']}",
            )
            continue
        spec = shard_specs.get(record["shard_id"])
        if not spec or not spec["replicas"]:
            reject(record, "UNKNOWN_SHARD", "shard has no replica membership")
            continue
        if record["replica_id"] not in spec["replicas"]:
            reject(
                record,
                "UNKNOWN_REPLICA",
                f"replica {record['replica_id']} is not a member of {record['shard_id']}",
            )
            continue
        if record["writer_id"] is not None and record["writer_id"] not in spec["replicas"]:
            reject(record, "UNKNOWN_WRITER", "write origin is not a replica in this shard")
            continue

    # A term token is nondecreasing within one replica's log for one shard.
    by_replica_shard: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in records:
        if record["_valid"]:
            by_replica_shard.setdefault(
                (record["replica_id"], record["shard_id"]), []
            ).append(record)
    for (replica_id, shard_id), ordered in by_replica_shard.items():
        ordered.sort(key=lambda item: (item["event_index"], item["_input_index"]))
        highest_term = 0
        for record in ordered:
            if record["term"] < highest_term:
                reject(
                    record,
                    "TERM_TOKEN_REGRESSION",
                    f"{replica_id}/{shard_id}: term {record['term']} follows term {highest_term}",
                )
            else:
                highest_term = record["term"]

    # Parent references must name an existing, same-object, strictly older version.
    identities: dict[tuple[str, str, str], set[str]] = {}
    for record in records:
        if record["_version_id"]:
            identities.setdefault(
                (record["segment_id"], record["epoch_id"], record["object_key"]), set()
            ).add(record["_version_id"])

    def parent_targets(record: dict[str, Any]) -> list[dict[str, Any]]:
        parent = record["parent_version"]
        if not parent:
            return []
        key = (record["segment_id"], record["epoch_id"], record["object_key"])
        return [
            candidate
            for candidate in records
            if candidate["_version_id"] == parent
            and (candidate["segment_id"], candidate["epoch_id"], candidate["object_key"]) == key
        ]

    for record in records:
        if not record["_valid"] or not record["parent_version"]:
            continue
        targets = parent_targets(record)
        key = (record["segment_id"], record["epoch_id"], record["object_key"])
        if key not in identities or record["parent_version"] not in identities[key]:
            reject(
                record,
                "PARENT_VERSION_MISSING",
                f"parent version {record['parent_version']} is absent from the write sequence",
            )
            continue
        older_targets = [
            target
            for target in targets
            if target["commit_seq"] < record["commit_seq"]
            and target["term"] <= record["term"]
        ]
        if not older_targets:
            reject(
                record,
                "PARENT_VERSION_ORDER_INVALID",
                "parent version must have a lower commit_seq and no newer term",
            )

    # If the only copies of a parent are rejected, children of that parent are invalid too.
    changed = True
    while changed:
        changed = False
        valid_version_ids = {
            record["_version_id"] for record in records if record["_valid"] and record["_version_id"]
        }
        for record in records:
            if not record["_valid"] or not record["parent_version"]:
                continue
            if record["parent_version"] not in valid_version_ids:
                reject(
                    record,
                    "PARENT_VERSION_INVALID",
                    "parent version has no valid copy in the complete write sequence",
                )
                changed = True

    valid_records = [record for record in records if record["_valid"]]
    return valid_records, invalid


def input_fingerprint(
    manifest_document: Any,
    log_document: Any,
    event_document: Any,
    read_document: Any,
) -> str:
    return digest_of(
        {
            "manifest": manifest_document,
            "replica_logs": log_document,
            "events": event_document,
            "reads": read_document,
        }
    )
