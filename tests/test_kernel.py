from __future__ import annotations

from app.metrics import build_metrics_report
from app.reference import compare_with_reference, run_reference


def _events(result, event_type):
    return [event for event in result.events if event.event_type == event_type]


def test_simultaneous_grant_order_is_weight_then_replica_id(sample_result):
    grants = _events(sample_result, "LEASE_GRANTED")
    tick_four = [event.replica_id for event in grants if event.tick == 4]
    assert tick_four == ["scanner-c-flow-01", "scanner-a-mini-01"]


def test_expiry_eviction_and_requeue_are_audited(sample_result):
    expired = [
        event
        for event in _events(sample_result, "LEASE_EXPIRED")
        if event.replica_id == "scanner-a-long-01"
    ]
    evicted = [
        event
        for event in _events(sample_result, "LEASE_EVICTED")
        if event.replica_id == "scanner-a-long-01"
    ]
    requeue = _events(sample_result, "REQUEUE_INSERTED")[0]
    assert expired[0].tick == 7
    assert evicted[0].tick == 7
    assert evicted[0].payload["freed_time_slices"] == 7
    assert requeue.payload["queue_position"] == 2
    assert requeue.payload["replay_order_match"] is True
    assert requeue.payload["no_duplicate_lease"] is True
    assert requeue.payload["no_replica_loss"] is True
    assert requeue.payload["estimated_next_lease_tick"] == 13
    regrant = [
        event
        for event in _events(sample_result, "LEASE_GRANTED")
        if event.replica_id == "scanner-a-long-01" and event.tick == 18
    ][0]
    assert regrant.payload["regrant_after_evicted_lease_id"] == "L0001"
    assert regrant.payload["eviction_to_regrant_ticks"] == 11


def test_one_slice_short_edge_fills_or_waits_without_split(sample_result):
    decisions = _events(sample_result, "RESIDUAL_FILL_DECISION")
    filled = [event for event in decisions if event.tick == 9][0]
    waited = [event for event in decisions if event.tick == 12][0]
    assert filled.payload["shortfall"] == 1
    assert filled.payload["decision"] == "fill_residual_with_combination"
    assert filled.payload["residual_time_slices_after_fill"] == 0
    assert filled.payload["head_lease_split"] is False
    assert waited.payload["decision"] == "wait_for_next_time_slice"
    assert waited.payload["residual_time_slices_after_fill"] == 4
    assert waited.payload["head_lease_split"] is False


def test_reference_comparison_is_exact(sample_result, lab_inputs):
    config, replicas, devices, events = lab_inputs
    reference = run_reference(config, replicas, devices, events)
    comparison = compare_with_reference(sample_result, reference)
    assert comparison["consistent"] is True
    assert comparison["mismatches"] == []
    assert comparison["code"] == 0


def test_capacity_is_conserved_for_every_tick(sample_result):
    audit = sample_result.capacity_audit
    assert audit["ok"] is True
    assert audit["code"] == 0
    assert audit["max_occupied_time_slices"] <= audit["time_slice_capacity"]
    for row in sample_result.utilization:
        assert row["occupied_time_slices"] <= row["time_slice_capacity"]
        assert row["occupied_memory_mb"] <= row["memory_capacity_mb"]


def test_metrics_can_be_recomputed_from_event_ledger(sample_result, lab_inputs):
    config, replicas, devices, _ = lab_inputs
    report = build_metrics_report(sample_result, config, devices[0], replicas)
    assert report["recomputable_from_event_ledger"] is True
    assert report["recompute_mismatches"] == []
    assert report["long_idle_device_time_slices"][0]["from_tick"] == 22
    assert report["long_backlog_replicas"][0]["replica_id"] == "scanner-a-long-01"

