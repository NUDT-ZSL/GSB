from __future__ import annotations

from app.config import LabConfig
from app.models import DeviceSpec, ReplicaSpec
from app.reference import compare_with_reference, run_reference
from app.state_machine import run_kernel


def _config() -> LabConfig:
    return LabConfig(
        ledger_version="multi-evict-v1",
        event_stream_path="inline",
        database_path="inline",
        simulation_end_tick=12,
        priority_retention_factor=10.0,
        priority_wait_factor=1.0,
        eviction_retention_factor=10.0,
        eviction_wait_factor=0.5,
        residual_fill_enabled=True,
        residual_fill_short_by_one_only=True,
        residual_fill_max_candidates=12,
        eviction_cooldown_ticks=0,
        idle_utilization_ratio=0.2,
        idle_min_consecutive_ticks=2,
        backlog_wait_ticks=2,
        default_limit=500,
    )


def test_only_enough_overdue_leases_are_evicted_for_next_waiter():
    replicas = [
        ReplicaSpec("a", "g-a", 4000, 5, 1.0),
        ReplicaSpec("b", "g-b", 3000, 5, 2.0),
        ReplicaSpec("c", "g-c", 8000, 8, 9.0),
    ]
    devices = [DeviceSpec("gpu", 10, 10000)]
    stream = {
        "seed": 7,
        "events": [
            {"event_id": "e1", "tick": 0, "type": "request", "replica_id": "a"},
            {"event_id": "e2", "tick": 0, "type": "request", "replica_id": "b"},
            {"event_id": "e3", "tick": 1, "type": "request", "replica_id": "c"},
            {"event_id": "e4", "tick": 8, "type": "complete", "replica_id": "a"},
            {"event_id": "e5", "tick": 8, "type": "complete", "replica_id": "b"},
            {"event_id": "e6", "tick": 12, "type": "complete", "replica_id": "c"},
        ],
    }
    result = run_kernel(_config(), replicas, devices, stream)
    decisions = [
        event
        for event in result.events
        if event.event_type == "EVICTION_DECISION" and event.tick == 5
    ]
    assert len(decisions) == 1
    selected = decisions[0].payload["selected_replicas"]
    assert selected == ["a", "b"]
    assert decisions[0].payload["next_waiter_needed_slices"] == 8
    evicted = {
        event.replica_id
        for event in result.events
        if event.event_type == "LEASE_EVICTED"
    }
    assert evicted == {"a", "b"}
    assert result.capacity_audit["ok"] is True
    comparison = compare_with_reference(
        result, run_reference(_config(), replicas, devices, stream)
    )
    assert comparison["consistent"] is True

