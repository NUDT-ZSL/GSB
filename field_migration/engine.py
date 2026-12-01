"""Migration execution, event-aware recalculation, and checkpoint resume."""

from __future__ import annotations

import copy
import os
from pathlib import Path
from typing import Any

from .bandwidth import available_bandwidth
from .errors import MigrationError
from .io import read_json, write_json
from .model import (
    chunk_by_id,
    digest,
    profile_for_node,
)
from .payload import iter_payload, payload_sha256
from .priority import effective_terminals, urgency_for_chunk
from .validation import validate_scenario


STATE_VERSION = 1
TRANSFER_BLOCK_BYTES = 256 * 1024


def _verify_plan_integrity(plan: dict[str, Any], scenario_digest: str) -> str:
    if not isinstance(plan, dict):
        raise MigrationError("FM-2002", "迁移计划必须是对象")
    if plan.get("scenario_digest") != scenario_digest:
        raise MigrationError(
            "FM-2002",
            "迁移计划与当前场景摘要不一致，拒绝执行",
            details={
                "plan_scenario_digest": plan.get("scenario_digest"),
                "actual_scenario_digest": scenario_digest,
            },
        )
    stored = plan.get("plan_fingerprint")
    body = dict(plan)
    body.pop("plan_fingerprint", None)
    actual = digest(body)
    if stored != actual:
        raise MigrationError(
            "FM-2002",
            "迁移计划内容校验失败，可能已被改写",
            details={"stored": stored, "actual": actual},
        )
    return str(stored)


def _initial_state(
    scenario: dict[str, Any],
    plan: dict[str, Any],
    scenario_digest: str,
) -> dict[str, Any]:
    chunks = chunk_by_id(scenario)
    chunk_states: dict[str, Any] = {}
    for batch in plan.get("batches", []):
        for chunk_id in batch["chunk_ids"]:
            if chunk_id in chunk_states:
                raise MigrationError(
                    "FM-2002", f"迁移计划重复安排分片 {chunk_id}"
                )
            chunk = chunks.get(chunk_id)
            if chunk is None:
                raise MigrationError(
                    "FM-2002", f"迁移计划引用了不存在的分片 {chunk_id}"
                )
            chunk_states[chunk_id] = {
                "chunk_id": chunk_id,
                "source_node_id": chunk["node_id"],
                "target_node_id": batch["target_node_id"],
                "size_bytes": int(chunk["size_bytes"]),
                "confirmed_bytes": 0,
                "checksum_expected": chunk["checksum"],
                "checksum_status": "pending",
                "completed": False,
                "attempts": 0,
                "wire_bytes": 0,
                "retransmitted_confirmed_bytes": 0,
                "last_batch_id": None,
                "failure_reason": None,
                "retry_required": False,
            }
    terminal_states = effective_terminals(scenario)
    return {
        "schema_version": STATE_VERSION,
        "scenario_digest": scenario_digest,
        "plan_fingerprint": plan.get("plan_fingerprint"),
        "status": "not_started",
        "chunks": chunk_states,
        "completed_chunks": [],
        "failed_chunks": [],
        "terminal_states": terminal_states,
        "node_upload_adjustments_bps": {},
        "events_applied": [],
        "revisions": [],
        "candidate_recalculations": [],
        "batch_runtime": {},
        "corruptions_consumed": [],
        "transferred_total_bytes": 0,
        "resumed_total_bytes": 0,
        "simulated_elapsed_seconds": 0.0,
        "last_run": {},
    }


def load_state(path: str | os.PathLike[str]) -> dict[str, Any]:
    state = read_json(path)
    if not isinstance(state, dict):
        raise MigrationError("FM-2001", "断点状态必须是 JSON 对象")
    if state.get("schema_version") != STATE_VERSION:
        raise MigrationError(
            "FM-2001",
            "断点状态版本不兼容",
            details={"expected": STATE_VERSION, "actual": state.get("schema_version")},
        )
    return state


def _validate_state_compatibility(
    state: dict[str, Any], scenario_digest: str, plan_fingerprint: str
) -> None:
    if state.get("scenario_digest") != scenario_digest:
        raise MigrationError(
            "FM-2001",
            "断点状态与当前场景不匹配",
            details={
                "state_scenario_digest": state.get("scenario_digest"),
                "actual_scenario_digest": scenario_digest,
            },
        )
    if state.get("plan_fingerprint") != plan_fingerprint:
        raise MigrationError(
            "FM-2001",
            "断点状态与当前迁移计划不匹配",
            details={
                "state_plan_fingerprint": state.get("plan_fingerprint"),
                "actual_plan_fingerprint": plan_fingerprint,
            },
        )


def _append_unique(values: list[Any], value: Any) -> None:
    if value not in values:
        values.append(value)


def _event_affected_nodes(
    event: dict[str, Any],
    scenario: dict[str, Any],
) -> set[str]:
    affected: set[str] = set()
    node_id = event.get("node_id")
    if isinstance(node_id, str):
        affected.add(node_id)
    terminal_id = event.get("terminal_id")
    if terminal_id:
        for chunk in scenario["chunks"]:
            if chunk.get("terminal_id") == terminal_id:
                affected.add(chunk["node_id"])
    return affected


def _derive_event_delta(event: dict[str, Any]) -> int:
    raw = event.get("upload_usage_delta_bps")
    if isinstance(raw, int) and not isinstance(raw, bool):
        return raw
    return 0


def _apply_events_for_batch(
    *,
    scenario: dict[str, Any],
    plan: dict[str, Any],
    state: dict[str, Any],
    sequence: int,
) -> None:
    applied = state.setdefault("events_applied", [])
    applied_indices = {int(item["event_index"]) for item in applied}
    events = scenario.get("events", [])
    for event_index, event in enumerate(events):
        if event_index in applied_indices:
            continue
        at_batch = int(event.get("at_batch", 0))
        if at_batch == 0 or at_batch > sequence:
            continue
        affected = _event_affected_nodes(event, scenario)
        event_type = event.get("type")
        terminal_id = event.get("terminal_id")
        terminal_states = state.setdefault("terminal_states", {})
        terminals_before = copy.deepcopy(terminal_states)
        if event_type == "terminal_added" and terminal_id:
            terminal = terminal_states.setdefault(
                terminal_id,
                {"id": terminal_id, "is_new": True, "failed": False},
            )
            terminal["is_new"] = True
            terminal["added_at_batch"] = at_batch
        elif event_type == "terminal_failed" and terminal_id:
            terminal = terminal_states.setdefault(
                terminal_id,
                {"id": terminal_id, "is_new": False, "failed": True},
            )
            terminal["failed"] = True
            terminal["failed_at_batch"] = at_batch

        delta = _derive_event_delta(event)
        adjustments = state.setdefault("node_upload_adjustments_bps", {})
        for node_id in affected:
            adjustments[node_id] = int(adjustments.get(node_id, 0)) + delta

        recalculations: list[dict[str, Any]] = []
        chunks = chunk_by_id(scenario)
        planned_ids = {
            chunk_id
            for batch in plan.get("batches", [])
            if int(batch.get("sequence", 0)) >= sequence
            for chunk_id in batch["chunk_ids"]
        }
        for chunk_id in sorted(planned_ids):
            chunk = chunks[chunk_id]
            if chunk["node_id"] not in affected and chunk.get("terminal_id") != terminal_id:
                continue
            before = urgency_for_chunk(
                chunk,
                terminals_before.get(chunk.get("terminal_id")),
            )
            current = urgency_for_chunk(
                chunk,
                state.get("terminal_states", {}).get(chunk.get("terminal_id")),
            )
            recalculations.append(
                {
                    "chunk_id": chunk_id,
                    "terminal_id": chunk.get("terminal_id"),
                    "previous_urgency_score": before["urgency_score"],
                    "previous_urgency_level": before["urgency_level"],
                    "urgency_score": current["urgency_score"],
                    "urgency_level": current["urgency_level"],
                    "changed": (
                        before["urgency_score"] != current["urgency_score"]
                    ),
                    "reasons": current["reasons"],
                }
            )
        recalculations.sort(
            key=lambda item: (-float(item["urgency_score"]), str(item["chunk_id"]))
        )

        revisions: list[dict[str, Any]] = []
        for batch in plan.get("batches", []):
            if int(batch.get("sequence", 0)) < sequence:
                continue
            source_id = batch["source_node_id"]
            if source_id not in affected:
                continue
            runtime = state.setdefault("batch_runtime", {}).setdefault(
                batch["id"],
                {
                    "batch_id": batch["id"],
                    "original_migration_limit_bps": batch["migration_limit_bps"],
                    "original_upload_usage_bps": batch["upload_usage_bps"],
                    "revision_ids": [],
                },
            )
            effective_upload = max(
                0,
                int(batch["upload_usage_bps"])
                + int(state.get("node_upload_adjustments_bps", {}).get(source_id, 0)),
            )
            effective_limit = available_bandwidth(
                int(batch["uplink_limit_bps"]),
                effective_upload,
                float(
                    profile_for_node(scenario, source_id)["migration_reserve_ratio"]
                ),
            )
            old_limit = int(
                runtime.get("migration_limit_bps", batch["migration_limit_bps"])
            )
            runtime.update(
                {
                    "upload_usage_bps": effective_upload,
                    "available_bps": effective_limit["available_bps"],
                    "migration_limit_bps": effective_limit["migration_limit_bps"],
                    "combined_occupied_bps": effective_limit["combined_occupied_bps"],
                    "headroom_bps": effective_limit["headroom_bps"],
                    "zero_bandwidth": effective_limit["zero_bandwidth"],
                    "conclusion": effective_limit["conclusion"],
                    "revised": True,
                    "revision_reason": f"第 {sequence} 批前事件重算节点 {source_id} 的限速",
                }
            )
            revision_id = f"R{len(state.setdefault('revisions', [])) + 1:04d}"
            _append_unique(runtime["revision_ids"], revision_id)
            revisions.append(
                {
                    "batch_id": batch["id"],
                    "source_node_id": source_id,
                    "old_migration_limit_bps": old_limit,
                    "new_migration_limit_bps": effective_limit["migration_limit_bps"],
                }
            )
        revision_record = {
            "event_index": event_index,
            "event": event,
            "applied_before_batch": sequence,
            "affected_nodes": sorted(affected),
            "upload_usage_delta_bps": delta,
            "batch_limit_revisions": revisions,
            "candidate_recalculations": recalculations,
            "candidate_order_after_event": [
                item["chunk_id"] for item in recalculations
            ],
            "unaffected_batches_preserved": True,
        }
        state.setdefault("revisions", []).append(revision_record)
        state.setdefault("candidate_recalculations", []).extend(recalculations)
        applied.append(
            {
                "event_index": event_index,
                "at_batch": at_batch,
                "applied_before_batch": sequence,
                "type": event_type,
                "affected_nodes": sorted(affected),
            }
        )


def _effective_batch(
    scenario: dict[str, Any],
    plan_batch: dict[str, Any],
    state: dict[str, Any],
) -> dict[str, Any]:
    runtime = state.get("batch_runtime", {}).get(plan_batch["id"])
    if not runtime:
        result = dict(plan_batch)
        result["revised"] = False
        result["original_migration_limit_bps"] = plan_batch["migration_limit_bps"]
        result["original_upload_usage_bps"] = plan_batch["upload_usage_bps"]
        return result
    result = dict(plan_batch)
    for key in (
        "upload_usage_bps",
        "available_bps",
        "migration_limit_bps",
        "combined_occupied_bps",
        "headroom_bps",
        "zero_bandwidth",
        "conclusion",
    ):
        if key in runtime:
            result[key] = runtime[key]
    result["revised"] = True
    result["original_migration_limit_bps"] = runtime.get(
        "original_migration_limit_bps", plan_batch["migration_limit_bps"]
    )
    result["original_upload_usage_bps"] = runtime.get(
        "original_upload_usage_bps", plan_batch["upload_usage_bps"]
    )
    result["limit_check"] = {
        "upload_usage_bps": result["upload_usage_bps"],
        "migration_limit_bps": result["migration_limit_bps"],
        "sum_bps": result["upload_usage_bps"] + result["migration_limit_bps"],
        "uplink_limit_bps": result["uplink_limit_bps"],
        "within_limit": (
            result["upload_usage_bps"] + result["migration_limit_bps"]
            <= result["uplink_limit_bps"]
        ),
    }
    return result


def _checksum_valid(
    scenario: dict[str, Any],
    state: dict[str, Any],
    chunk: dict[str, Any],
    corrupt_chunk: str | None,
) -> tuple[bool, str, bool]:
    consumed = state.setdefault("corruptions_consumed", [])
    injected = (
        corrupt_chunk == chunk["id"]
        and chunk["id"] not in consumed
    )
    if injected:
        consumed.append(chunk["id"])
    actual = payload_sha256(chunk)
    if not injected and actual == chunk["sha256"]:
        return True, actual, injected
    return False, actual, injected


def _run_transfer(
    *,
    scenario: dict[str, Any],
    plan: dict[str, Any],
    state: dict[str, Any],
    state_path: str,
    mode: str,
    interrupt_after_bytes: int | None,
    corrupt_chunk: str | None,
) -> dict[str, Any]:
    if interrupt_after_bytes is not None and interrupt_after_bytes < 0:
        raise MigrationError("FM-2009", "--interrupt-after-bytes 不能为负数")
    chunks = chunk_by_id(scenario)
    run_start_total = int(state.get("transferred_total_bytes", 0))
    initial_confirmed = sum(
        int(item.get("confirmed_bytes", 0))
        for item in state["chunks"].values()
        if not item.get("completed")
    )
    interrupted = False
    run_new_bytes = 0
    skipped_completed = 0
    checksum_failures = 0
    batch_effects: list[dict[str, Any]] = []
    state["status"] = "running"

    for plan_batch in plan.get("batches", []):
        sequence = int(plan_batch["sequence"])
        if interrupted:
            break
        _apply_events_for_batch(
            scenario=scenario,
            plan=plan,
            state=state,
            sequence=sequence,
        )
        batch = _effective_batch(scenario, plan_batch, state)
        if int(batch["migration_limit_bps"]) == 0:
            runtime = state.setdefault("batch_runtime", {}).setdefault(
                batch["id"], {}
            )
            runtime["status"] = "skipped_zero_bandwidth"
            runtime["reason_code"] = "ZERO_AVAILABLE_BANDWIDTH"
            runtime["reason"] = batch["conclusion"]
            batch_effects.append(
                {
                    "batch_id": batch["id"],
                    "status": "skipped_zero_bandwidth",
                    "reason_code": "ZERO_AVAILABLE_BANDWIDTH",
                    "migration_limit_bps": 0,
                }
            )
            write_json(state_path, state)
            continue

        transferred_batch = 0
        skipped_batch = 0
        for chunk_id in batch["chunk_ids"]:
            chunk_state = state["chunks"][chunk_id]
            if chunk_state.get("completed"):
                skipped_completed += 1
                skipped_batch += 1
                continue
            chunk = chunks[chunk_id]
            size = int(chunk["size_bytes"])
            confirmed = int(chunk_state.get("confirmed_bytes", 0))
            chunk_state["attempts"] = int(chunk_state.get("attempts", 0)) + 1
            chunk_state["last_batch_id"] = batch["id"]
            chunk_state["checksum_status"] = "pending"
            chunk_state["failure_reason"] = None
            if confirmed:
                state["resumed_total_bytes"] = int(
                    state.get("resumed_total_bytes", 0)
                ) + confirmed
            for block in iter_payload(chunk, confirmed):
                if interrupted:
                    break
                length = len(block)
                if interrupt_after_bytes is not None:
                    remaining_budget = interrupt_after_bytes - run_new_bytes
                    if remaining_budget <= 0:
                        interrupted = True
                        break
                    length = min(length, remaining_budget)
                written = length
                chunk_state["confirmed_bytes"] = int(
                    chunk_state.get("confirmed_bytes", 0)
                ) + written
                chunk_state["wire_bytes"] = int(
                    chunk_state.get("wire_bytes", 0)
                ) + written
                state["transferred_total_bytes"] = int(
                    state.get("transferred_total_bytes", 0)
                ) + written
                run_new_bytes += written
                transferred_batch += written
                rate = int(batch["migration_limit_bps"])
                if rate > 0:
                    state["simulated_elapsed_seconds"] = round(
                        float(state.get("simulated_elapsed_seconds", 0.0))
                        + written * 8.0 / float(rate),
                        6,
                    )
                runtime = state.setdefault("batch_runtime", {}).setdefault(
                    batch["id"], {}
                )
                runtime["transferred_bytes"] = int(
                    runtime.get("transferred_bytes", 0)
                ) + written
                runtime["status"] = "in_progress"
                write_json(state_path, state)
                if int(chunk_state["confirmed_bytes"]) >= size:
                    break
            if interrupted:
                runtime = state.setdefault("batch_runtime", {}).setdefault(
                    batch["id"], {}
                )
                runtime["status"] = "interrupted"
                runtime["reason_code"] = "INTERRUPTED_PARTIAL"
                break
            if int(chunk_state["confirmed_bytes"]) < size:
                # This only occurs if a real payload file is shorter than its
                # declared size. Treat it as a resumable failure.
                chunk_state["checksum_status"] = "pending"
                chunk_state["failure_reason"] = "payload_short_read"
                chunk_state["retry_required"] = True
                state.setdefault("failed_chunks", [])
                write_json(state_path, state)
                continue

            valid, actual, injected = _checksum_valid(
                scenario, state, chunk, corrupt_chunk
            )
            chunk_state["checksum_actual"] = f"sha256:{actual}"
            if valid:
                chunk_state["checksum_status"] = "verified"
                chunk_state["completed"] = True
                chunk_state["failure_reason"] = None
                chunk_state["retry_required"] = False
                _append_unique(state.setdefault("completed_chunks", []), chunk_id)
                if chunk_id in state.get("failed_chunks", []):
                    state["failed_chunks"].remove(chunk_id)
            else:
                checksum_failures += 1
                chunk_state["checksum_status"] = "mismatch"
                chunk_state["completed"] = False
                chunk_state["confirmed_bytes"] = 0
                chunk_state["failure_reason"] = "checksum_mismatch"
                chunk_state["retry_required"] = True
                chunk_state["corruption_injected"] = injected
                _append_unique(state.setdefault("failed_chunks", []), chunk_id)
            write_json(state_path, state)

        runtime = state.setdefault("batch_runtime", {}).setdefault(batch["id"], {})
        runtime["transferred_bytes"] = int(runtime.get("transferred_bytes", 0))
        if interrupted:
            batch_status = "interrupted"
        elif any(
            state["chunks"][chunk_id].get("checksum_status") == "mismatch"
            for chunk_id in batch["chunk_ids"]
        ):
            batch_status = "checksum_failed"
        else:
            all_done = all(
                state["chunks"][chunk_id].get("completed")
                for chunk_id in batch["chunk_ids"]
            )
            batch_status = "completed" if all_done else "incomplete"
        runtime["status"] = batch_status
        batch_effects.append(
            {
                "batch_id": batch["id"],
                "status": batch_status,
                "transferred_bytes": int(runtime.get("transferred_bytes", 0)),
                "skipped_completed_chunks": skipped_batch,
                "migration_limit_bps": int(batch["migration_limit_bps"]),
                "upload_usage_bps": int(batch["upload_usage_bps"]),
                "revised": bool(batch.get("revised")),
            }
        )
        write_json(state_path, state)

    completed = set(state.get("completed_chunks", []))
    planned_ids = {
        chunk_id for batch in plan.get("batches", []) for chunk_id in batch["chunk_ids"]
    }
    remaining = sorted(planned_ids - completed)
    if not remaining:
        state["status"] = "complete"
        interrupted = False
    elif interrupted:
        state["status"] = "interrupted"
    elif remaining and checksum_failures:
        state["status"] = "checksum_failed"
    elif remaining:
        state["status"] = "incomplete"
    else:
        state["status"] = "complete"

    state["last_run"] = {
        "mode": mode,
        "status": state["status"],
        "transferred_new_bytes": run_new_bytes,
        "transferred_total_bytes": int(state.get("transferred_total_bytes", 0)),
        "resumed_from_confirmed_bytes": initial_confirmed,
        "skipped_completed_chunks": skipped_completed,
        "checksum_failures": checksum_failures,
        "interrupted": interrupted,
        "remaining_planned_chunks": len(remaining),
    }
    write_json(state_path, state)
    return {
        "ok": state["status"] in {"complete", "incomplete", "interrupted", "checksum_failed"},
        "status": state["status"],
        "mode": mode,
        "summary": dict(state["last_run"]),
        "events_applied": state.get("events_applied", []),
        "revisions": state.get("revisions", []),
        "candidate_recalculations": state.get("candidate_recalculations", []),
        "unaffected_batches_preserved": True,
        "state": state,
        "batch_effects": batch_effects,
        "batches": [
            _effective_batch(scenario, batch, state)
            for batch in plan.get("batches", [])
        ],
        "chunks": [
            state["chunks"][chunk_id]
            for chunk_id in sorted(state.get("chunks", {}))
        ],
    }


def _execute(
    *,
    scenario: dict[str, Any],
    plan: dict[str, Any],
    state_path: str,
    mode: str,
    interrupt_after_bytes: int | None = None,
    corrupt_chunk: str | None = None,
    require_existing_state: bool = False,
) -> dict[str, Any]:
    normalized = validate_scenario(scenario)
    scenario_hash = digest(normalized)
    plan_hash = _verify_plan_integrity(plan, scenario_hash)
    path = Path(state_path)
    if path.exists():
        state = load_state(path)
        _validate_state_compatibility(state, scenario_hash, plan_hash)
    elif require_existing_state:
        raise MigrationError(
            "FM-2001",
            f"断点状态不存在，无法续传: {state_path}",
            details={"state_path": str(state_path)},
        )
    else:
        state = _initial_state(normalized, plan, scenario_hash)
        state["plan_fingerprint"] = plan_hash
        write_json(path, state)
    if state.get("status") == "complete":
        return {
            "ok": True,
            "status": "complete",
            "mode": mode,
            "summary": dict(state.get("last_run", {})),
            "events_applied": state.get("events_applied", []),
            "revisions": state.get("revisions", []),
            "candidate_recalculations": state.get(
                "candidate_recalculations", []
            ),
            "unaffected_batches_preserved": True,
            "state": state,
            "batch_effects": [],
            "batches": [
                _effective_batch(normalized, batch, state)
                for batch in plan.get("batches", [])
            ],
            "chunks": [
                state["chunks"][chunk_id]
                for chunk_id in sorted(state.get("chunks", {}))
            ],
        }
    return _run_transfer(
        scenario=normalized,
        plan=plan,
        state=state,
        state_path=str(path),
        mode=mode,
        interrupt_after_bytes=interrupt_after_bytes,
        corrupt_chunk=corrupt_chunk,
    )


def execute_plan(
    scenario: dict[str, Any],
    plan: dict[str, Any],
    state_path: str,
    *,
    interrupt_after_bytes: int | None = None,
    corrupt_chunk: str | None = None,
) -> dict[str, Any]:
    return _execute(
        scenario=scenario,
        plan=plan,
        state_path=state_path,
        mode="execute",
        interrupt_after_bytes=interrupt_after_bytes,
        corrupt_chunk=corrupt_chunk,
    )


def resume_plan(
    scenario: dict[str, Any],
    plan: dict[str, Any],
    state_path: str,
    *,
    interrupt_after_bytes: int | None = None,
    corrupt_chunk: str | None = None,
) -> dict[str, Any]:
    return _execute(
        scenario=scenario,
        plan=plan,
        state_path=state_path,
        mode="resume",
        interrupt_after_bytes=interrupt_after_bytes,
        corrupt_chunk=corrupt_chunk,
        require_existing_state=True,
    )

