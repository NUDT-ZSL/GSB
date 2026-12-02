from __future__ import annotations

import sqlite3
from pathlib import Path

from spectral_orchestrator.allocator import assert_quota_safe
from spectral_orchestrator.engine import OrchestratorEngine


def _device_used(state: dict, device_id: str) -> int:
    return sum(
        int(member["gpu_quota_mb"])
        for member in state["members"].values()
        if member["status"] == "assigned" and member["device_id"] == device_id
    )


def test_event_advance_reorg_continuity_and_report(
    generated_inputs: Path,
    tmp_path: Path,
) -> None:
    engine = OrchestratorEngine(generated_inputs, tmp_path / "state.db")
    try:
        assert len(engine.state["members"]) == 34
        assert engine.state["stats"]["samples_consumed_total"] == 0
        assert engine.assignments_view()["waiting_members"]
        assert_quota_safe(engine.state["members"], engine.state["devices"])

        previous_cursor = 0
        observed_failure_events = 0
        for _ in range(len(engine.inputs.events)):
            before = {
                "members": {
                    member_id: {
                        "status": member["status"],
                        "device_id": member["device_id"],
                    }
                    for member_id, member in engine.state["members"].items()
                },
                "cursor": int(engine.state["cursor"]),
            }
            response = engine.advance()
            event = engine.inputs.events[response["sequence"] - 1]
            assert response["sequence"] == response["advance_sequence"]
            assert response["checkpoint"]["version"] == response["sequence"]
            assert (
                response["checkpoint"]["checksum"]
                == response["checkpoint"]["checksum"].lower()
            )
            assert response["training"]["position_start"] == before["cursor"]
            assert (
                response["training"]["position_end_exclusive"]
                == before["cursor"] + response["training"]["samples_consumed"]
            )
            assert_quota_safe(
                engine.state["members"],
                engine.state["devices"],
            )

            if event.event_type == "device_failure":
                observed_failure_events += 1
                expected_removed = [
                    member_id
                    for member_id, member in before["members"].items()
                    if member["status"] == "assigned"
                    and member["device_id"] == event.device_id
                ]
                assert sorted(expected_removed) == response["removed_members"]
                for member_id in response["removed_members"]:
                    member = engine.state["members"][member_id]
                    assert member["status"] == "failed"
                    assert member["device_id"] is None
                    assert member_id not in response["assignments"]
                    assert member_id not in response["waiting_members"]

            for device in engine.state["devices"].values():
                if device["online"]:
                    assert (
                        _device_used(engine.state, device["device_id"])
                        <= device["gpu_capacity_mb"]
                    )
            for member_id, device_id in response["assignments"].items():
                member = engine.state["members"][member_id]
                device = engine.state["devices"][device_id]
                assert member["instrument_type"] == device["instrument_type"]
            previous_cursor = response["training"]["position_end_exclusive"]

        assert observed_failure_events >= 2
        failure_device_ids = [
            event.device_id
            for event in engine.inputs.events
            if event.event_type == "device_failure"
        ]
        assert len(failure_device_ids) != len(set(failure_device_ids))

        report = engine.report()
        verify = report["verification"]
        assert verify["all_passed"]
        events = report["events"]
        recomputed_steps = sum(
            event["training"]["member_steps"] for event in events
        )
        recomputed_samples = sum(
            event["training"]["samples_consumed"] for event in events
        )
        assert recomputed_steps == report["stats"]["effective_training_steps"]
        assert recomputed_samples == report["stats"]["samples_consumed_total"]
        assert recomputed_samples == engine.state["cursor"]

        for member in engine.state["members"].values():
            if member["status"] != "failed":
                assert member["status"] in {"assigned", "waiting"}
    finally:
        engine.close()


def test_checkpoint_projections_are_written(
    generated_inputs: Path,
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "state.db"
    engine = OrchestratorEngine(generated_inputs, db_path)
    try:
        engine.advance()
        engine.advance()
        latest = engine.state["checkpoint_version"]
        connection = sqlite3.connect(db_path)
        try:
            checkpoint_count = connection.execute(
                "SELECT COUNT(*) FROM checkpoints"
            ).fetchone()[0]
            assert checkpoint_count == latest + 1
            assert connection.execute(
                "SELECT COUNT(*) FROM checkpoint_members WHERE checkpoint_id = ?",
                (engine.state["_checkpoint"]["checkpoint_id"],),
            ).fetchone()[0] == len(engine.state["members"])
            range_count = connection.execute(
                "SELECT COUNT(*) FROM checkpoint_sample_ranges WHERE checkpoint_id = ?",
                (engine.state["_checkpoint"]["checkpoint_id"],),
            ).fetchone()[0]
            expected_ranges = sum(
                len(member["consumed_intervals"])
                for member in engine.state["members"].values()
            )
            assert range_count == expected_ranges
            assert connection.execute(
                "SELECT COUNT(*) FROM checkpoint_devices WHERE checkpoint_id = ?",
                (engine.state["_checkpoint"]["checkpoint_id"],),
            ).fetchone()[0] == len(engine.state["devices"])
            stats = connection.execute(
                """
                SELECT cursor_position, samples_consumed_total
                FROM checkpoint_stats
                WHERE checkpoint_id = ?
                """,
                (engine.state["_checkpoint"]["checkpoint_id"],),
            ).fetchone()
            assert stats[0] == engine.state["cursor"]
            assert stats[1] == engine.state["stats"]["samples_consumed_total"]
        finally:
            connection.close()
    finally:
        engine.close()

