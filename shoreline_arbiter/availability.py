"""Logical-time replay of replica failures and network partitions."""

from __future__ import annotations

from typing import Any


class AvailabilityTimeline:
    def __init__(self, events: list[dict[str, Any]]):
        self.events = sorted(
            events, key=lambda event: (event["event_index"], event["_input_index"])
        )
        self.last_event_index = max(
            (event["event_index"] for event in self.events), default=0
        )

    def _state_at(
        self,
        tick: int,
        order_limit: int | None = None,
        shard_id: str | None = None,
    ) -> dict[str, Any]:
        failed: set[str] = set()
        failed_by_shard: dict[str, set[str]] = {}
        partitions: dict[str, list[list[str]]] = {}
        for event in self.events:
            if event["event_index"] > tick:
                break
            if order_limit is not None and event["_input_index"] > order_limit:
                break
            kind = event["kind"]
            affected_shard = event.get("shard_id")
            if shard_id is not None and affected_shard not in (None, shard_id):
                continue
            replicas = event.get("replica_ids") or []
            if kind == "replica_failure":
                if affected_shard:
                    failed_by_shard.setdefault(affected_shard, set()).update(replicas)
                else:
                    failed.update(replicas)
            elif kind == "replica_recovery":
                if affected_shard:
                    failed_by_shard.setdefault(affected_shard, set()).difference_update(replicas)
                else:
                    failed.difference_update(replicas)
                    for scoped in failed_by_shard.values():
                        scoped.difference_update(replicas)
            elif kind == "partition":
                if affected_shard:
                    partitions[affected_shard] = event.get("groups") or []
                else:
                    for shard in (shard_id,) if shard_id else ():
                        partitions[shard] = event.get("groups") or []
            elif kind == "heal":
                if affected_shard:
                    partitions.pop(affected_shard, None)
                elif shard_id is None:
                    partitions.clear()
                else:
                    partitions.pop(shard_id, None)
        return {
            "failed": failed,
            "failed_by_shard": failed_by_shard,
            "partitions": partitions,
        }

    def is_operational(
        self,
        replica_id: str,
        tick: int,
        shard_id: str | None = None,
        order_limit: int | None = None,
    ) -> bool:
        state = self._state_at(tick, order_limit, shard_id)
        if replica_id in state["failed"]:
            return False
        if shard_id and replica_id in state["failed_by_shard"].get(shard_id, set()):
            return False
        return True

    def is_partitioned(
        self,
        replica_id: str,
        tick: int,
        shard_id: str,
        order_limit: int | None = None,
    ) -> bool:
        state = self._state_at(tick, order_limit, shard_id)
        return shard_id in state["partitions"]

    def can_communicate(
        self,
        source_id: str,
        target_id: str,
        tick: int,
        shard_id: str,
        order_limit: int | None = None,
    ) -> bool:
        if source_id == target_id:
            return self.is_operational(source_id, tick, shard_id, order_limit)
        if not self.is_operational(source_id, tick, shard_id, order_limit):
            return False
        if not self.is_operational(target_id, tick, shard_id, order_limit):
            return False
        state = self._state_at(tick, order_limit, shard_id)
        groups = state["partitions"].get(shard_id)
        if not groups:
            return True
        source_group = next(
            (index for index, group in enumerate(groups) if source_id in group),
            None,
        )
        target_group = next(
            (index for index, group in enumerate(groups) if target_id in group),
            None,
        )
        return source_group is not None and source_group == target_group

    def partition_groups_at(self, tick: int, shard_id: str) -> list[list[str]] | None:
        return self._state_at(tick, None, shard_id)["partitions"].get(shard_id)

    def failure_state_at(self, tick: int, shard_id: str) -> dict[str, Any]:
        state = self._state_at(tick, None, shard_id)
        return {
            "failed": sorted(state["failed"]),
            "failed_in_shard": sorted(state["failed_by_shard"].get(shard_id, set())),
            "partition_groups": state["partitions"].get(shard_id),
        }

    def latest_recovery_tick(self, shard_id: str, replica_id: str) -> int:
        last = 0
        for event in self.events:
            if event["kind"] not in {"replica_recovery", "heal"}:
                continue
            if event.get("shard_id") not in (None, shard_id):
                continue
            if event["kind"] == "heal" or replica_id in (event.get("replica_ids") or []):
                last = max(last, event["event_index"])
        return last


def election_support_at(
    timeline: AvailabilityTimeline,
    shard_id: str,
    candidate_id: str,
    supporters: list[str],
    tick: int,
    event_order: int,
) -> tuple[list[str], list[str]]:
    """Return (healthy supporters, supporters excluded by fault/partition)."""

    healthy: list[str] = []
    excluded: list[str] = []
    for supporter in sorted(set(supporters)):
        if timeline.can_communicate(candidate_id, supporter, tick, shard_id, event_order):
            healthy.append(supporter)
        else:
            excluded.append(supporter)
    return healthy, excluded

