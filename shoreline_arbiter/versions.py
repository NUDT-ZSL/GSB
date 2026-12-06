"""Candidate version assembly, quorum confirmation and tombstone resolution."""

from __future__ import annotations

from typing import Any

from .availability import AvailabilityTimeline
def _object_key(obj: dict[str, Any]) -> tuple[str, str, str]:
    return obj["segment_id"], obj["epoch_id"], obj["object_key"]


def build_candidates(
    records: list[dict[str, Any]],
    shard_specs: dict[str, dict[str, Any]],
    primaries: dict[str, Any],
    timeline: AvailabilityTimeline,
) -> list[dict[str, Any]]:
    """Build candidate versions and calculate their quorum acknowledgements."""

    grouped_records: dict[str, list[dict[str, Any]]] = {}
    for record in records:
        if record["_valid"] and record["_version_id"]:
            grouped_records.setdefault(record["_version_id"], []).append(record)

    candidates: list[dict[str, Any]] = []
    for version_id, version_records in sorted(grouped_records.items()):
        first = version_records[0]
        shard_id = first["shard_id"]
        spec = shard_specs.get(shard_id)
        if not spec:
            continue
        sources = sorted({record["replica_id"] for record in version_records})
        explicit_writers = sorted(
            {record["writer_id"] for record in version_records if record["writer_id"]}
        )
        explicit_deadlines = [
            record["ack_deadline"]
            for record in version_records
            if record["ack_deadline"] is not None
        ]
        if explicit_deadlines:
            deadline = min(explicit_deadlines)
        else:
            deadline = max(record["event_index"] for record in version_records)

        shard_primaries = primaries["shards"].get(shard_id, {})
        legal_primary = shard_primaries.get("primary_by_term", {}).get(first["term"])
        legal = legal_primary is not None
        if legal:
            if explicit_writers:
                legal = legal_primary in explicit_writers
            else:
                legal = legal_primary in sources

        confirmed: list[str] = []
        exclusions: dict[str, str] = {}
        records_by_replica: dict[str, list[dict[str, Any]]] = {}
        for record in version_records:
            records_by_replica.setdefault(record["replica_id"], []).append(record)

        for replica_id in spec["replicas"]:
            replica_records = records_by_replica.get(replica_id)
            if not replica_records:
                exclusions[replica_id] = "NO_REPLICA_RECORD"
                continue
            if not legal:
                exclusions[replica_id] = "WRITE_NOT_FROM_LEGAL_PRIMARY"
                continue
            counted = False
            saw_late = False
            saw_unavailable = False
            saw_partitioned = False
            for record in replica_records:
                tick = record["event_index"]
                if tick > deadline:
                    saw_late = True
                    continue
                if not timeline.is_operational(replica_id, tick, shard_id):
                    saw_unavailable = True
                    continue
                if not timeline.can_communicate(
                    legal_primary, replica_id, tick, shard_id
                ):
                    saw_partitioned = True
                    continue
                counted = True
                break
            if counted:
                confirmed.append(replica_id)
            elif saw_late:
                exclusions[replica_id] = "LATE_RECEIPT"
            elif saw_unavailable:
                exclusions[replica_id] = "REPLICA_UNAVAILABLE_AT_RECEIPT"
            elif saw_partitioned:
                exclusions[replica_id] = "PARTITIONED_FROM_PRIMARY_AT_RECEIPT"
            else:
                exclusions[replica_id] = "NO_QUALIFYING_RECEIPT"

        quorum_met = len(confirmed) >= spec["quorum"]
        accepted = bool(legal and quorum_met)
        if not legal:
            rejection_reason = "NO_LEGAL_PRIMARY_FOR_TERM"
        elif not quorum_met:
            rejection_reason = "QUORUM_NOT_MET"
        else:
            rejection_reason = None

        candidates.append(
            {
                "version_id": version_id,
                "segment_id": first["segment_id"],
                "epoch_id": first["epoch_id"],
                "object_key": first["object_key"],
                "shard_id": shard_id,
                "term": first["term"],
                "commit_seq": first["commit_seq"],
                "tombstone": bool(first["tombstone"]),
                "content_digest": None if first["tombstone"] else first["content_digest"],
                "parent_version": first["parent_version"],
                "source_replicas": sources,
                "source_record_ids": [
                    record["_input_index"] for record in version_records
                ],
                "writers": explicit_writers,
                "legal_primary": legal_primary,
                "legal_primary_write": bool(legal),
                "ack_deadline": deadline,
                "received_at": {
                    replica: min(
                        record["event_index"]
                        for record in records_by_replica.get(replica, [])
                    )
                    for replica in records_by_replica
                },
                "confirmed_replicas": sorted(confirmed),
                "unconfirmed_replicas": [
                    {"replica_id": replica, "reason": exclusions[replica]}
                    for replica in spec["replicas"]
                    if replica not in confirmed
                ],
                "confirmed_count": len(confirmed),
                "quorum": spec["quorum"],
                "quorum_met": quorum_met,
                "accepted": accepted,
                "rejection_reason": rejection_reason,
            }
        )

    candidates.sort(
        key=lambda item: (
            item["segment_id"],
            item["epoch_id"],
            item["object_key"],
            item["term"],
            item["commit_seq"],
            item["version_id"],
        )
    )
    return candidates


def _winner_sort_key(candidate: dict[str, Any]) -> tuple[Any, ...]:
    # At equal commit_seq, a live value wins over a tombstone; this enforces the
    # strict "tombstone commit_seq must be greater than covered write" rule.
    return (
        candidate["commit_seq"],
        0 if candidate["tombstone"] else 1,
        candidate["term"],
        candidate["content_digest"] or "",
        candidate["version_id"],
    )


def _is_ancestor(
    ancestor_id: str,
    descendant_id: str,
    by_version: dict[str, dict[str, Any]],
) -> bool:
    current = descendant_id
    seen = set()
    while current and current not in seen:
        if current == ancestor_id:
            return True
        seen.add(current)
        candidate = by_version.get(current)
        if not candidate:
            return False
        current = candidate.get("parent_version")
    return False


def divergent_accepted_groups(
    candidates: list[dict[str, Any]],
) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    """Find quorum-confirmed branches that are neither ancestor nor descendant."""

    accepted_by_key: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for candidate in candidates:
        if candidate["accepted"]:
            accepted_by_key.setdefault(
                (
                    candidate["segment_id"],
                    candidate["epoch_id"],
                    candidate["object_key"],
                ),
                [],
            ).append(candidate)

    divergent_groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for key, group in accepted_by_key.items():
        if len(group) < 2:
            continue
        by_version = {candidate["version_id"]: candidate for candidate in group}
        divergent = []
        for left_index, left in enumerate(group):
            for right in group[left_index + 1 :]:
                if left["version_id"] == right["version_id"]:
                    continue
                if _is_ancestor(left["version_id"], right["version_id"], by_version):
                    continue
                if _is_ancestor(right["version_id"], left["version_id"], by_version):
                    continue
                if (left["content_digest"], left["tombstone"]) == (
                    right["content_digest"],
                    right["tombstone"],
                ):
                    continue
                divergent.extend([left, right])
        if divergent:
            divergent_groups[key] = list(
                {candidate["version_id"]: candidate for candidate in divergent}.values()
            )
    return divergent_groups


def resolve_object_visibility(
    obj: dict[str, Any],
    candidates: list[dict[str, Any]],
    shard_specs: dict[str, dict[str, Any]],
    forced_winner_version_id: str | None = None,
) -> dict[str, Any]:
    key_candidates = [
        candidate
        for candidate in candidates
        if (
            candidate["segment_id"],
            candidate["epoch_id"],
            candidate["object_key"],
        )
        == _object_key(obj)
    ]
    accepted = [candidate for candidate in key_candidates if candidate["accepted"]]
    forced_winner = next(
        (
            candidate
            for candidate in accepted
            if candidate["version_id"] == forced_winner_version_id
        ),
        None,
    )
    winner = max(accepted, key=_winner_sort_key) if accepted else None
    forced_applied = False
    if forced_winner is not None:
        if not forced_winner["tombstone"]:
            winner = forced_winner
            forced_applied = True
        else:
            highest_live_seq = max(
                (
                    candidate["commit_seq"]
                    for candidate in accepted
                    if not candidate["tombstone"]
                ),
                default=0,
            )
            if forced_winner["commit_seq"] > highest_live_seq:
                winner = forced_winner
                forced_applied = True

    effective_tombstone = None
    covered = []
    visible = None
    state = "NO_CONFIRMED_VERSION"
    if winner and winner["tombstone"]:
        effective_tombstone = winner
        covered = [
            candidate
            for candidate in accepted
            if not candidate["tombstone"]
            and candidate["commit_seq"] < winner["commit_seq"]
        ]
        visible = None
        state = "DELETED"
    elif winner:
        visible = winner
        state = "VISIBLE"

    evicted: list[dict[str, Any]] = []
    for candidate in key_candidates:
        if candidate is winner:
            continue
        if not candidate["accepted"]:
            reason = candidate["rejection_reason"] or "UNCONFIRMED_WRITE"
        elif effective_tombstone and not candidate["tombstone"] and (
            candidate["commit_seq"] < effective_tombstone["commit_seq"]
        ):
            reason = "TOMBSTONE_COVERED"
        elif forced_applied and candidate["commit_seq"] >= winner["commit_seq"]:
            reason = "CONFLICT_PRIMARY_VERSION_WON"
        elif winner and candidate["commit_seq"] < winner["commit_seq"]:
            reason = "LOWER_COMMIT_SEQ"
        else:
            reason = "TIE_BREAK_SEQUENCE"
        evicted.append(
            {
                "version_id": candidate["version_id"],
                "term": candidate["term"],
                "commit_seq": candidate["commit_seq"],
                "tombstone": candidate["tombstone"],
                "content_digest": candidate["content_digest"],
                "source_replicas": candidate["source_replicas"],
                "confirmed_replicas": candidate["confirmed_replicas"],
                "reason": reason,
            }
        )

    spec = shard_specs.get(obj["shard_id"], {})
    replicas = spec.get("replicas", [])
    replica_views = []
    for replica_id in replicas:
        physical = [
            candidate
            for candidate in key_candidates
            if replica_id in candidate["source_replicas"]
        ]
        local = max(physical, key=_winner_sort_key) if physical else None
        committed_local = [
            candidate for candidate in physical if candidate["accepted"]
        ]
        local_committed = (
            max(committed_local, key=_winner_sort_key) if committed_local else None
        )
        holds_winner = bool(
            winner and replica_id in winner["source_replicas"]
        )
        holds_tombstone = bool(
            effective_tombstone
            and replica_id in effective_tombstone["source_replicas"]
        )
        if local is None:
            replica_state = "NOT_PRESENT"
            local_version_id = None
            local_digest = None
            local_tombstone = False
            visible_version_id = None
        else:
            local_version_id = local["version_id"]
            local_digest = local["content_digest"]
            local_tombstone = local["tombstone"]
            if effective_tombstone:
                replica_state = "DELETED"
                visible_version_id = None
            elif holds_winner:
                replica_state = "CURRENT"
                visible_version_id = winner["version_id"]
            elif local_committed is not None:
                replica_state = "STALE"
                visible_version_id = local_committed["version_id"]
            else:
                replica_state = "UNCONFIRMED_LOCAL_WRITE"
                visible_version_id = None

        replica_views.append(
            {
                "replica_id": replica_id,
                "status": replica_state,
                "visible_version_id": visible_version_id,
                "local_version_id": local_version_id,
                "local_content_digest": local_digest,
                "local_tombstone": local_tombstone,
                "latest_physical_version_id": local_version_id,
                "latest_physical_content_digest": local_digest,
                "latest_physical_tombstone": local_tombstone,
                "holds_global_baseline": (
                    holds_tombstone if effective_tombstone else holds_winner
                ),
                "matches_global": (
                    holds_tombstone if effective_tombstone else holds_winner
                ),
            }
        )

    result = {
        "segment_id": obj["segment_id"],
        "epoch_id": obj["epoch_id"],
        "object_key": obj["object_key"],
        "shard_id": obj["shard_id"],
        "status": state,
        "visible_version": visible,
        "effective_tombstone": effective_tombstone,
        "tombstone_effective": bool(effective_tombstone),
        "covered_versions": [
            {
                "version_id": candidate["version_id"],
                "commit_seq": candidate["commit_seq"],
                "content_digest": candidate["content_digest"],
            }
            for candidate in covered
        ],
        "candidates": key_candidates,
        "evicted_versions": evicted,
        "replica_views": replica_views,
        "explanation": (
            "tombstone commit_seq is greater than the covered write and reached quorum"
            if effective_tombstone
            else (
                "highest quorum-confirmed live value"
                if visible
                else "no quorum-confirmed visible version"
            )
        ),
        "conflict_primary_winner": (
            winner["version_id"] if forced_applied and winner else None
        ),
        "deletion_explanation": (
            (
                f"{obj['object_key']} in {obj['segment_id']}/{obj['epoch_id']} is deleted by "
                f"confirmed tombstone {effective_tombstone['version_id']}; reads must not "
                "fall back to an older epoch."
            )
            if effective_tombstone
            else None
        ),
    }
    return result


def resolve_all_visibility(
    manifest: dict[str, Any],
    records: list[dict[str, Any]],
    shard_specs: dict[str, dict[str, Any]],
    primaries: dict[str, Any],
    timeline: AvailabilityTimeline,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    candidates = build_candidates(records, shard_specs, primaries, timeline)
    divergent_groups = divergent_accepted_groups(candidates)
    forced_winners: dict[tuple[str, str, str], str] = {}
    for key, group in divergent_groups.items():
        shard_id = group[0]["shard_id"]
        current = primaries["shards"].get(shard_id, {}).get("current_primary")
        if not current:
            continue
        primary_branch = [
            candidate
            for candidate in group
            if candidate["legal_primary"] == current["primary_id"]
        ]
        if primary_branch:
            forced_winners[key] = max(
                primary_branch, key=_winner_sort_key
            )["version_id"]
    objects: list[dict[str, Any]] = []
    emitted_invalid_keys: set[tuple[str, str, str]] = set()
    for obj in sorted(
        manifest["objects"],
        key=lambda item: (
            item["segment_id"],
            item["epoch_id"],
            item["object_key"],
            item["_index"],
        ),
    ):
        if obj["_invalid_reasons"]:
            key = _object_key(obj)
            if key in emitted_invalid_keys:
                continue
            emitted_invalid_keys.add(key)
            objects.append(
                {
                    "segment_id": obj["segment_id"],
                    "epoch_id": obj["epoch_id"],
                    "object_key": obj["object_key"],
                    "shard_id": obj["shard_id"],
                    "status": "INVALID_OBJECT_REGISTRATION",
                    "visible_version": None,
                    "candidates": [],
                    "evicted_versions": [],
                    "replica_views": [],
                    "invalid_reasons": obj["_invalid_reasons"],
                    "registration_indexes": sorted(
                        entry["_index"]
                        for entry in manifest["objects"]
                        if _object_key(entry) == key
                    ),
                }
            )
            continue
        objects.append(
            resolve_object_visibility(
                obj,
                candidates,
                shard_specs,
                forced_winners.get(_object_key(obj)),
            )
        )

    write_confirmations = []
    rejected_writes = []
    for candidate in candidates:
        record = {
            "version_id": candidate["version_id"],
            "segment_id": candidate["segment_id"],
            "epoch_id": candidate["epoch_id"],
            "object_key": candidate["object_key"],
            "shard_id": candidate["shard_id"],
            "term": candidate["term"],
            "commit_seq": candidate["commit_seq"],
            "tombstone": candidate["tombstone"],
            "legal_primary": candidate["legal_primary"],
            "legal_primary_write": candidate["legal_primary_write"],
            "ack_deadline": candidate["ack_deadline"],
            "confirmed_replicas": candidate["confirmed_replicas"],
            "confirmed_count": candidate["confirmed_count"],
            "unconfirmed_replicas": candidate["unconfirmed_replicas"],
            "quorum": candidate["quorum"],
            "accepted": candidate["accepted"],
            "rejection_reason": candidate["rejection_reason"],
        }
        write_confirmations.append(record)
        if not candidate["accepted"]:
            rejected_writes.append(record)

    return candidates, objects, write_confirmations, rejected_writes
