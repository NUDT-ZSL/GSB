from __future__ import annotations

import copy
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from .model import (
    WorkflowModel,
    load_json_list,
    load_workflow,
    normalize_workflow,
    read_json,
    validate_workflow,
)
from .store import FileStore

TERMINAL_STATUSES = {"SUCCEEDED", "COMPENSATED", "NEEDS_REVIEW"}
HANGING_STATUSES = {"NEW", "RUNNING", "COMPENSATING", "NEEDS_REVIEW"}


class SimulatedCrash(RuntimeError):
    def __init__(self, transaction_id: str, applied_compensations: int):
        self.transaction_id = transaction_id
        self.applied_compensations = applied_compensations
        super().__init__(
            f"simulated process interruption while compensating {transaction_id} "
            f"after {applied_compensations} action(s)"
        )


def _safe_format(template: str, context: dict[str, Any]) -> str:
    class Values(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template.format_map(Values(context))


def _transaction_holdings(resources: dict[str, Any], transaction_id: str) -> dict[str, int]:
    holdings: dict[str, int] = {}
    for key, resource in resources.items():
        quantity = int(resource.get("holders", {}).get(transaction_id, 0))
        if quantity:
            holdings[key] = quantity
    return dict(sorted(holdings.items()))


def _resource_view(resource: dict[str, Any]) -> dict[str, Any]:
    return {
        "resource_key": resource["resource_key"],
        "resource_type": resource["resource_type"],
        "resource_id": resource["resource_id"],
        "quantity": int(resource.get("quantity", 0)),
        "holders": dict(sorted(resource.get("holders", {}).items())),
    }


class Engine:
    def __init__(self, store: FileStore, state: dict[str, Any]):
        self.store = store
        self.state = state
        self.workflow = normalize_workflow(state["workflow"])

    # ------------------------------------------------------------------
    # Construction and persistence
    # ------------------------------------------------------------------
    @classmethod
    def create(
        cls,
        store_path: str | Path,
        workflow_path: str | Path,
        requests_path: str | Path,
        events_path: str | Path,
        edits_path: str | Path,
        crash_policy: dict[str, Any] | None = None,
    ) -> "Engine":
        workflow = load_workflow(workflow_path, validate=True)
        requests = load_json_list(requests_path, "requests")
        events = load_json_list(events_path, "events")
        edits = load_json_list(edits_path, "edits")
        requests.sort(key=lambda item: (int(item.get("created_at", 0)), str(item.get("transaction_id", ""))))
        events.sort(
            key=lambda item: (
                int(item.get("logical_time", 0)),
                str(item.get("transaction_id", "")),
                int(item.get("position", 0)),
                str(item.get("event_id", "")),
            )
        )
        edits.sort(key=lambda item: (int(item.get("logical_time", 0)), str(item.get("edit_id", ""))))

        timeline: list[dict[str, Any]] = []
        order = 0
        for request in requests:
            timeline.append(
                {
                    "kind": "request",
                    "logical_time": int(request.get("created_at", 0)),
                    "priority": 0,
                    "order": order,
                    "payload": request,
                }
            )
            order += 1
        for edit in edits:
            timeline.append(
                {
                    "kind": "edit",
                    "logical_time": int(edit.get("logical_time", 0)),
                    "priority": 1,
                    "order": order,
                    "payload": edit,
                }
            )
            order += 1
        for event in events:
            timeline.append(
                {
                    "kind": "event",
                    "logical_time": int(event.get("logical_time", 0)),
                    "priority": 2,
                    "order": order,
                    "payload": event,
                }
            )
            order += 1
        timeline.sort(
            key=lambda item: (
                int(item["logical_time"]),
                int(item["priority"]),
                int(item["order"]),
            )
        )

        transactions: dict[str, Any] = {}
        for request in requests:
            transaction_id = str(request.get("transaction_id", ""))
            step_states = {step.step_id: "PENDING" for step in workflow.steps}
            step_history = {step.step_id: ["PENDING"] for step in workflow.steps}
            step_runtime = {
                step.step_id: {
                    "started_at": None,
                    "finished_at": None,
                    "timeout_ms": step.timeout_ms,
                    "deadline_at": None,
                }
                for step in workflow.steps
            }
            transactions[transaction_id] = {
                "transaction_id": transaction_id,
                "request_id": request.get("request_id"),
                "request": request,
                "department": request.get("department"),
                "resource_type": request.get("resource_type"),
                "status": "NEW",
                "created_at": int(request.get("created_at", 0)),
                "started_at": None,
                "finished_at": None,
                "last_logical_time": int(request.get("created_at", 0)),
                "workflow_version": workflow.version,
                "current_step_id": None,
                "step_states": step_states,
                "step_history": step_history,
                "step_runtime": step_runtime,
                "completed_steps": [],
                "completion_order": [],
                "outputs": {},
                "effects_by_step": {},
                "checkpoint_ids": [],
                "latest_checkpoint_id": None,
                "latest_checkpoint_version": None,
                "compensation_trigger": None,
                "compensation_actions": [],
                "compensation_skips": [],
                "compensated_steps": [],
                "abort": None,
                "forced_termination": None,
                "error": None,
                "processed_event_count": 0,
            }

        state: dict[str, Any] = {
            "schema_version": 1,
            "kernel_version": "1.0.0",
            "workflow": workflow.to_public_dict(),
            "workflow_history": [
                {
                    "version": workflow.version,
                    "source": "initial_load",
                    "step_order": [step.step_id for step in workflow.steps],
                }
            ],
            "requests": requests,
            "source_events": events,
            "source_edits": edits,
            "timeline": timeline,
            "timeline_index": 0,
            "checkpoint_seq": 0,
            "journal_seq": 0,
            "transactions": transactions,
            "resources": {},
            "compensation_ledger": [],
            "processed_event_ids": [],
            "processed_positions": {},
            "next_event_position": {},
            "rejected_events": [],
            "edits_applied": [],
            "edits_rejected": [],
            "runtime": {
                "status": "READY",
                "exit_record": "NONE",
                "crash_policy": crash_policy,
                "simulated_crash": None,
            },
            "recovery": {
                "resumed": False,
                "resumed_transactions": [],
                "version_changes": [],
                "checkpoint_reconciliation": [],
            },
        }
        for transaction_id in transactions:
            state["processed_positions"][transaction_id] = []
            state["next_event_position"][transaction_id] = 1

        store = FileStore(store_path)
        store.create()
        engine = cls(store, state)
        engine._journal("RUN_INITIALIZED", None, {"workflow_version": workflow.version})
        store.save_state(state)
        return engine

    @classmethod
    def load(cls, store_path: str | Path) -> "Engine":
        store = FileStore(store_path)
        if not store.exists():
            raise FileNotFoundError(f"持久化状态不存在: {store.state_path}")
        state = store.load_state()
        engine = cls(store, state)
        engine._reconcile_compensation_checkpoints()
        return engine

    def _journal(self, kind: str, logical_time: int | None, payload: dict[str, Any] | None = None) -> None:
        self.state["journal_seq"] = int(self.state.get("journal_seq", 0)) + 1
        record = {
            "seq": self.state["journal_seq"],
            "kind": kind,
            "logical_time": logical_time,
            "payload": payload or {},
        }
        self.store.append_journal(record)

    def _save(self) -> None:
        self.store.save_state(self.state)

    # ------------------------------------------------------------------
    # Checkpoints and resource ledger
    # ------------------------------------------------------------------
    def _next_checkpoint_identity(self, transaction_id: str, step_id: str | None, kind: str) -> dict[str, Any]:
        self.state["checkpoint_seq"] = int(self.state.get("checkpoint_seq", 0)) + 1
        sequence = int(self.state["checkpoint_seq"])
        checkpoint_id = f"CP-{transaction_id}-{sequence:05d}"
        position = len(self.state["transactions"][transaction_id]["completed_steps"])
        step_label = step_id or "terminal"
        position_id = (
            f"{transaction_id}@v{self.workflow.version}#p{position}:"
            f"{step_label}:{kind.lower()}"
        )
        return {
            "checkpoint_seq": sequence,
            "checkpoint_id": checkpoint_id,
            "position_id": position_id,
            "position": position,
        }

    def _global_resource_snapshot(self, resource_types: set[str] | None = None) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for key, resource in sorted(self.state["resources"].items()):
            if resource_types and resource["resource_type"] not in resource_types:
                continue
            if int(resource.get("quantity", 0)) <= 0:
                continue
            result.append(_resource_view(resource))
        return result

    def _scoped_resource_snapshot(self, keys: Iterable[str]) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for key in sorted(set(keys)):
            resource = self.state["resources"].get(key)
            if resource:
                result.append(_resource_view(resource))
            else:
                resource_type, _, resource_id = key.partition(":")
                result.append(
                    {
                        "resource_key": key,
                        "resource_type": resource_type,
                        "resource_id": resource_id,
                        "quantity": 0,
                        "holders": {},
                    }
                )
        return result

    def _make_checkpoint(
        self,
        transaction: dict[str, Any],
        identity: dict[str, Any],
        kind: str,
        logical_time: int,
        *,
        step_id: str | None = None,
        event_id: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        transaction_id = transaction["transaction_id"]
        checkpoint = {
            "checkpoint_id": identity["checkpoint_id"],
            "checkpoint_seq": identity["checkpoint_seq"],
            "position_id": identity["position_id"],
            "transaction_id": transaction_id,
            "workflow_id": self.workflow.workflow_id,
            "workflow_version": self.workflow.version,
            "checkpoint_kind": kind,
            "position": identity["position"],
            "completed_step_position": len(transaction["completed_steps"]),
            "step_id": step_id,
            "event_id": event_id,
            "logical_time": logical_time,
            "transaction_status": transaction["status"],
            "step_states": copy.deepcopy(transaction["step_states"]),
            "completed_steps": list(transaction["completed_steps"]),
            "completion_order": list(transaction["completion_order"]),
            "tx_resource_holdings": _transaction_holdings(
                self.state["resources"], transaction_id
            ),
            "global_resource_occupancy": self._global_resource_snapshot(),
            "device_access_occupancy": self._global_resource_snapshot({"DEVICE", "DOOR"}),
            "compensation_count": len(transaction["compensation_actions"]),
            "latest_compensation_action": (
                transaction["compensation_actions"][-1]["action_name"]
                if transaction["compensation_actions"]
                else None
            ),
            "abort": copy.deepcopy(transaction.get("abort")),
            "forced_termination": copy.deepcopy(transaction.get("forced_termination")),
        }
        if extra:
            checkpoint.update(extra)
        transaction["checkpoint_ids"].append(identity["checkpoint_id"])
        transaction["latest_checkpoint_id"] = identity["checkpoint_id"]
        transaction["latest_checkpoint_version"] = self.workflow.version
        self.store.save_checkpoint(checkpoint)
        self._journal(
            "CHECKPOINT_SAVED",
            logical_time,
            {
                "checkpoint_id": identity["checkpoint_id"],
                "position_id": identity["position_id"],
                "transaction_id": transaction_id,
                "kind": kind,
                "workflow_version": self.workflow.version,
            },
        )
        return checkpoint

    def _checkpoint(
        self,
        transaction: dict[str, Any],
        kind: str,
        logical_time: int,
        *,
        step_id: str | None = None,
        event_id: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        identity = self._next_checkpoint_identity(transaction["transaction_id"], step_id, kind)
        return self._make_checkpoint(
            transaction,
            identity,
            kind,
            logical_time,
            step_id=step_id,
            event_id=event_id,
            extra=extra,
        )

    def _materialize_effects(
        self, transaction: dict[str, Any], step_id: str, output: dict[str, Any]
    ) -> list[dict[str, Any]]:
        step = self.workflow.step_map()[step_id]
        context = dict(transaction["request"])
        context.update(transaction.get("outputs", {}))
        context.update(output)
        materialized: list[dict[str, Any]] = []
        for effect in step.resource_effects:
            resource_id = _safe_format(effect.resource_id, context)
            raw_quantity = effect.quantity
            if isinstance(raw_quantity, str):
                quantity_text = _safe_format(raw_quantity, context)
                quantity = int(quantity_text)
            else:
                quantity = int(raw_quantity)
            if quantity <= 0:
                continue
            resource_key = f"{effect.resource_type}:{resource_id}"
            materialized.append(
                {
                    "resource_key": resource_key,
                    "resource_type": effect.resource_type,
                    "resource_id": resource_id,
                    "quantity": quantity,
                }
            )
        return materialized

    def _apply_effects(self, transaction: dict[str, Any], step_id: str, output: dict[str, Any]) -> list[dict[str, Any]]:
        materialized = self._materialize_effects(transaction, step_id, output)
        transaction["effects_by_step"][step_id] = copy.deepcopy(materialized)
        for effect in materialized:
            key = effect["resource_key"]
            resource = self.state["resources"].setdefault(
                key,
                {
                    "resource_key": key,
                    "resource_type": effect["resource_type"],
                    "resource_id": effect["resource_id"],
                    "quantity": 0,
                    "holders": {},
                },
            )
            transaction_id = transaction["transaction_id"]
            resource["holders"][transaction_id] = (
                int(resource["holders"].get(transaction_id, 0)) + int(effect["quantity"])
            )
            resource["quantity"] = int(resource.get("quantity", 0)) + int(effect["quantity"])
        return materialized

    def _release_effects(self, transaction_id: str, released: list[dict[str, Any]]) -> None:
        for effect in released:
            key = effect["resource_key"]
            resource = self.state["resources"].get(key)
            if not resource:
                continue
            current = int(resource.get("holders", {}).get(transaction_id, 0))
            release_quantity = int(effect["quantity"])
            remaining = max(0, current - release_quantity)
            if remaining:
                resource["holders"][transaction_id] = remaining
            else:
                resource["holders"].pop(transaction_id, None)
            resource["quantity"] = max(0, int(resource.get("quantity", 0)) - release_quantity)
            if not resource["holders"] and int(resource.get("quantity", 0)) <= 0:
                self.state["resources"].pop(key, None)

    # ------------------------------------------------------------------
    # Transaction state machine
    # ------------------------------------------------------------------
    def _transition_step(self, transaction: dict[str, Any], step_id: str, status: str) -> None:
        transaction["step_states"][step_id] = status
        transaction["step_history"].setdefault(step_id, []).append(status)

    def _ready_steps(self, transaction: dict[str, Any]) -> list[Any]:
        ready = []
        for step in self.workflow.steps:
            if transaction["step_states"].get(step.step_id) != "PENDING":
                continue
            if all(
                transaction["step_states"].get(dependency) == "SUCCEEDED"
                for dependency in step.depends_on
            ):
                ready.append(step)
        ready.sort(key=lambda item: (item.order, item.step_id))
        return ready

    def _start_step(
        self,
        transaction: dict[str, Any],
        step: Any,
        logical_time: int,
        checkpoint_kind: str = "STEP_START",
        extra: dict[str, Any] | None = None,
    ) -> None:
        transaction["current_step_id"] = step.step_id
        transaction["step_states"][step.step_id] = "RUNNING"
        transaction["step_history"].setdefault(step.step_id, []).append("RUNNING")
        runtime = transaction["step_runtime"][step.step_id]
        runtime["started_at"] = logical_time
        runtime["finished_at"] = None
        runtime["timeout_ms"] = step.timeout_ms
        runtime["deadline_at"] = logical_time + step.timeout_ms
        transaction["last_logical_time"] = logical_time
        self._checkpoint(
            transaction,
            checkpoint_kind,
            logical_time,
            step_id=step.step_id,
            extra=extra,
        )

    def _start_transaction(self, transaction: dict[str, Any], logical_time: int) -> None:
        if transaction["status"] != "NEW":
            return
        transaction["status"] = "RUNNING"
        transaction["started_at"] = logical_time
        transaction["last_logical_time"] = logical_time
        ready = self._ready_steps(transaction)
        if not ready:
            transaction["status"] = "NEEDS_REVIEW"
            transaction["error"] = "no_ready_initial_step"
            self._checkpoint(transaction, "TX_START_FAILED", logical_time)
            return
        self._start_step(transaction, ready[0], logical_time, checkpoint_kind="TX_START")
        self._journal(
            "TX_STARTED",
            logical_time,
            {
                "transaction_id": transaction["transaction_id"],
                "step_id": ready[0].step_id,
                "workflow_version": self.workflow.version,
            },
        )

    def _advance_after_success(self, transaction: dict[str, Any], logical_time: int) -> None:
        if all(
            transaction["step_states"].get(step.step_id) == "SUCCEEDED"
            for step in self.workflow.steps
        ):
            transaction["status"] = "SUCCEEDED"
            transaction["current_step_id"] = None
            transaction["finished_at"] = logical_time
            self._checkpoint(transaction, "TX_TERMINAL", logical_time)
            self._journal(
                "TX_TERMINAL",
                logical_time,
                {"transaction_id": transaction["transaction_id"], "status": "SUCCEEDED"},
            )
            return
        ready = self._ready_steps(transaction)
        if ready:
            self._start_step(transaction, ready[0], logical_time, checkpoint_kind="STEP_START")
            return
        transaction["status"] = "NEEDS_REVIEW"
        transaction["error"] = "no_runnable_step_after_success"
        transaction["current_step_id"] = None
        self._checkpoint(transaction, "STATE_INCONSISTENT", logical_time)

    def _reject_event(self, event: dict[str, Any], code: str, message: str, expected: Any = None) -> None:
        record = {
            "event_id": event.get("event_id"),
            "transaction_id": event.get("transaction_id"),
            "logical_time": event.get("logical_time"),
            "position": event.get("position"),
            "step_id": event.get("step_id"),
            "code": code,
            "message": message,
            "expected_position": expected,
            "decision": "REJECTED",
        }
        self.state["rejected_events"].append(record)
        self._journal("EVENT_REJECTED", int(event.get("logical_time", 0) or 0), record)

    def _validate_event(self, event: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None, str | None]:
        transaction_id = str(event.get("transaction_id", ""))
        transaction = self.state["transactions"].get(transaction_id)
        event_id = str(event.get("event_id", ""))
        if not event_id:
            return None, "EVENT_ID_MISSING", "事件缺少 event_id"
        if transaction is None:
            return None, "UNKNOWN_TRANSACTION", f"未知事务 {transaction_id}"
        if event_id in self.state["processed_event_ids"]:
            return transaction, "DUPLICATE_EVENT_ID", f"事件 {event_id} 已处理"
        try:
            position = int(event.get("position"))
        except (TypeError, ValueError):
            return transaction, "EVENT_POSITION_INVALID", "position 必须是整数"
        if position in self.state["processed_positions"].get(transaction_id, []):
            return transaction, "EVENT_POSITION_DUPLICATE", f"事务位次 {position} 已处理"
        expected = int(self.state["next_event_position"].get(transaction_id, 1))
        if position != expected:
            return (
                transaction,
                "EVENT_OUT_OF_ORDER",
                f"事务位次 {position} 乱序到达，期望 {expected}",
            )
        if transaction["status"] != "RUNNING":
            return transaction, "TX_NOT_RUNNING", f"事务状态 {transaction['status']} 不接受步骤事件"
        event_type = str(event.get("type", ""))
        if event_type not in {"step_result", "cancel", "forced_termination"}:
            return transaction, "UNKNOWN_EVENT_TYPE", f"未知事件类型 {event_type}"
        if event_type == "step_result" and event.get("status") not in {"success", "failure"}:
            return transaction, "INVALID_STEP_RESULT", "step_result.status 必须为 success/failure"
        if event_type == "cancel" and event.get("cancel_mode") != "graceful":
            return (
                transaction,
                "INVALID_CANCEL_MODE",
                "可补偿取消必须声明 cancel_mode=graceful",
            )
        step_id = str(event.get("step_id", ""))
        if step_id != transaction["current_step_id"]:
            return (
                transaction,
                "EVENT_STEP_MISMATCH",
                f"事件步骤 {step_id} 与当前步骤 {transaction['current_step_id']} 不一致",
            )
        return transaction, None, None

    def _handle_event(self, event: dict[str, Any], logical_time: int) -> None:
        transaction, code, message = self._validate_event(event)
        if code or transaction is None:
            expected = self.state["next_event_position"].get(str(event.get("transaction_id")), 1)
            self._reject_event(event, str(code), str(message), expected)
            return
        transaction_id = transaction["transaction_id"]
        event_id = str(event["event_id"])
        position = int(event["position"])
        self.state["processed_event_ids"].append(event_id)
        self.state["processed_positions"][transaction_id].append(position)
        self.state["next_event_position"][transaction_id] = position + 1
        transaction["processed_event_count"] = int(transaction.get("processed_event_count", 0)) + 1
        transaction["last_logical_time"] = logical_time
        self._journal(
            "EVENT_ACCEPTED",
            logical_time,
            {
                "event_id": event_id,
                "transaction_id": transaction_id,
                "position": position,
                "type": event.get("type"),
                "step_id": event.get("step_id"),
            },
        )

        event_type = event["type"]
        step_id = str(event["step_id"])
        if event_type == "step_result":
            runtime = transaction["step_runtime"][step_id]
            runtime["finished_at"] = logical_time
            if event.get("status") == "success":
                output = event.get("output")
                if not isinstance(output, dict):
                    output = {}
                transaction["outputs"].update(output)
                self._transition_step(transaction, step_id, "SUCCEEDED")
                transaction["completed_steps"].append(step_id)
                transaction["completion_order"].append(step_id)
                materialized = self._apply_effects(transaction, step_id, output)
                self._checkpoint(
                    transaction,
                    "STEP_SUCCESS",
                    logical_time,
                    step_id=step_id,
                    event_id=event_id,
                    extra={"applied_resource_effects": materialized},
                )
                self._advance_after_success(transaction, logical_time)
            else:
                self._transition_step(transaction, step_id, "FAILED")
                transaction["error"] = {
                    "reason": event.get("reason", "step_failure"),
                    "step_id": step_id,
                    "event_id": event_id,
                    "logical_time": logical_time,
                }
                self._checkpoint(
                    transaction,
                    "STEP_FAILURE",
                    logical_time,
                    step_id=step_id,
                    event_id=event_id,
                )
                self._trigger_compensation(
                    transaction,
                    logical_time,
                    {
                        "kind": "STEP_FAILURE",
                        "step_id": step_id,
                        "event_id": event_id,
                        "reason": event.get("reason"),
                    },
                )
        elif event_type == "cancel":
            self._transition_step(transaction, step_id, "CANCELLED")
            cancel_kind = (
                "TIMEOUT_CANCEL"
                if event.get("reason") == "timeout"
                else "GRACEFUL_CANCEL"
            )
            transaction["abort"] = {
                "kind": cancel_kind,
                "reason": event.get("reason", "cancelled"),
                "step_id": step_id,
                "boundary": "CURRENT_STEP_BOUNDARY",
                "event_id": event_id,
                "logical_time": logical_time,
                "exit_record": True,
            }
            transaction["step_runtime"][step_id]["finished_at"] = logical_time
            self._checkpoint(
                transaction,
                "ABORT_POINT",
                logical_time,
                step_id=step_id,
                event_id=event_id,
            )
            self._journal(
                "CANCEL_ACCEPTED",
                logical_time,
                {
                    "transaction_id": transaction_id,
                    "reason": event.get("reason"),
                    "abort_point": transaction["abort"],
                },
            )
            self._trigger_compensation(
                transaction,
                logical_time,
                {
                    "kind": cancel_kind,
                    "step_id": step_id,
                    "event_id": event_id,
                    "reason": event.get("reason"),
                },
            )
        elif event_type == "forced_termination":
            transaction["forced_termination"] = {
                "kind": "FORCED_TERMINATION",
                "reason": event.get("reason", "forced_termination"),
                "step_id": step_id,
                "event_id": event_id,
                "logical_time": logical_time,
                "exit_record": bool(event.get("exit_record", False)),
                "reconstruction": "CHECKPOINT_AND_LEDGER_ONLY",
            }
            self._transition_step(transaction, step_id, "FORCED_TERMINATED")
            transaction["step_runtime"][step_id]["finished_at"] = logical_time
            transaction["status"] = "NEEDS_REVIEW"
            transaction["current_step_id"] = None
            transaction["finished_at"] = logical_time
            self._checkpoint(
                transaction,
                "FORCED_TERMINATION",
                logical_time,
                step_id=step_id,
                event_id=event_id,
            )
            self._rebuild_forced_transaction(transaction)
            self._journal(
                "FORCED_TERMINATION_RECORDED",
                logical_time,
                {
                    "transaction_id": transaction_id,
                    "exit_record": transaction["forced_termination"]["exit_record"],
                    "needs_review": True,
                    "checkpoint_id": transaction["latest_checkpoint_id"],
                },
            )

    def _trigger_compensation(
        self, transaction: dict[str, Any], logical_time: int, trigger: dict[str, Any]
    ) -> None:
        transaction["status"] = "COMPENSATING"
        transaction["compensation_trigger"] = trigger
        transaction["current_step_id"] = None
        self._journal(
            "COMPENSATION_STARTED",
            logical_time,
            {
                "transaction_id": transaction["transaction_id"],
                "trigger": trigger,
                "completed_steps": list(transaction["completed_steps"]),
            },
        )
        self._save()
        self._finish_compensation(transaction, logical_time)

    def _ledger_keys(self) -> set[str]:
        return {
            str(entry.get("idempotency_key"))
            for entry in self.state.get("compensation_ledger", [])
        }

    def _compensation_count(self, transaction: dict[str, Any]) -> int:
        return sum(
            1
            for action in transaction.get("compensation_actions", [])
            if action.get("status") == "APPLIED"
        )

    def _maybe_simulated_crash(self, transaction: dict[str, Any], logical_time: int) -> None:
        policy = self.state.get("runtime", {}).get("crash_policy")
        if not policy:
            return
        if str(policy.get("tx_id")) != transaction["transaction_id"]:
            return
        threshold = int(policy.get("after_compensations", 1))
        applied = self._compensation_count(transaction)
        if applied < threshold:
            return
        self.state["runtime"]["simulated_crash"] = {
            "transaction_id": transaction["transaction_id"],
            "after_compensations": applied,
            "logical_time": logical_time,
        }
        self.state["runtime"]["exit_record"] = "SIMULATED_ABRUPT_EXIT"
        self._journal(
            "SIMULATED_CRASH",
            logical_time,
            self.state["runtime"]["simulated_crash"],
        )
        self._save()
        raise SimulatedCrash(transaction["transaction_id"], applied)

    def _finish_compensation(self, transaction: dict[str, Any], logical_time: int) -> None:
        transaction_id = transaction["transaction_id"]
        already = self._ledger_keys()
        for step_id in reversed(list(transaction["completed_steps"])):
            step = self.workflow.step_map().get(step_id)
            if step is None:
                continue
            action = step.compensation
            idempotency_key = f"{transaction_id}:{step_id}:{action.action}"
            if idempotency_key in already:
                skip = {
                    "action_name": action.action,
                    "step_id": step_id,
                    "idempotency_key": idempotency_key,
                    "reason": "ALREADY_IN_LEDGER",
                }
                transaction["compensation_skips"].append(skip)
                self._journal("COMPENSATION_SKIPPED", logical_time, skip)
                if step_id not in transaction["compensated_steps"]:
                    transaction["compensated_steps"].append(step_id)
                if transaction["step_states"].get(step_id) == "SUCCEEDED":
                    self._transition_step(transaction, step_id, "COMPENSATED")
                continue

            released = copy.deepcopy(transaction.get("effects_by_step", {}).get(step_id, []))
            released_keys = [item["resource_key"] for item in released]
            scope_before = self._scoped_resource_snapshot(released_keys)
            device_access_before = self._global_resource_snapshot({"DEVICE", "DOOR"})
            self._release_effects(transaction_id, released)
            scope_after = self._scoped_resource_snapshot(released_keys)
            device_access_after = self._global_resource_snapshot({"DEVICE", "DOOR"})
            self._transition_step(transaction, step_id, "COMPENSATED")
            if step_id not in transaction["compensated_steps"]:
                transaction["compensated_steps"].append(step_id)

            identity = self._next_checkpoint_identity(transaction_id, step_id, "COMPENSATION")
            ledger_id = f"CMP-{len(self.state['compensation_ledger']) + 1:05d}"
            ledger_entry = {
                "ledger_id": ledger_id,
                "idempotency_key": idempotency_key,
                "transaction_id": transaction_id,
                "step_id": step_id,
                "action_name": action.action,
                "service": action.service,
                "status": "APPLIED",
                "logical_time": logical_time,
                "checkpoint_id": identity["checkpoint_id"],
                "position_id": identity["position_id"],
                "released_resources": released,
                "resource_scope_before": scope_before,
                "resource_scope_after": scope_after,
                "device_access_before": device_access_before,
                "device_access_after": device_access_after,
                "duplicate_attempts_prevented": 0,
            }
            action_record = {
                "sequence": len(transaction["compensation_actions"]) + 1,
                "action_name": action.action,
                "step_id": step_id,
                "service": action.service,
                "status": "APPLIED",
                "idempotency_key": idempotency_key,
                "ledger_id": ledger_id,
                "checkpoint_id": identity["checkpoint_id"],
                "position_id": identity["position_id"],
                "logical_time": logical_time,
                "released_resources": released,
                "resource_scope_before": scope_before,
                "resource_scope_after": scope_after,
                "device_access_before": device_access_before,
                "device_access_after": device_access_after,
            }
            transaction["compensation_actions"].append(action_record)
            self.state["compensation_ledger"].append(ledger_entry)
            already.add(idempotency_key)
            transaction["last_logical_time"] = logical_time
            self._make_checkpoint(
                transaction,
                identity,
                "COMPENSATION",
                logical_time,
                step_id=step_id,
                extra={
                    "compensation_entry": ledger_entry,
                    "resource_scope_before": scope_before,
                    "resource_scope_after": scope_after,
                    "device_access_before": device_access_before,
                    "device_access_after": device_access_after,
                },
            )
            self._journal("COMPENSATION_APPLIED", logical_time, ledger_entry)
            self._save()
            self._maybe_simulated_crash(transaction, logical_time)

        transaction["status"] = "COMPENSATED"
        transaction["current_step_id"] = None
        transaction["finished_at"] = logical_time
        self._checkpoint(transaction, "TX_TERMINAL", logical_time)
        self._journal(
            "TX_TERMINAL",
            logical_time,
            {
                "transaction_id": transaction_id,
                "status": "COMPENSATED",
                "compensated_steps": list(transaction["compensated_steps"]),
            },
        )
        self._save()

    def _timeout_transaction(self, transaction: dict[str, Any], logical_time: int) -> None:
        step_id = transaction["current_step_id"]
        if not step_id:
            return
        self._transition_step(transaction, step_id, "CANCELLED")
        transaction["step_runtime"][step_id]["finished_at"] = logical_time
        transaction["abort"] = {
            "kind": "TIMEOUT_CANCEL",
            "reason": "deadline_exceeded",
            "step_id": step_id,
            "boundary": "CURRENT_STEP_BOUNDARY",
            "logical_time": logical_time,
            "deadline_at": transaction["step_runtime"][step_id].get("deadline_at"),
            "exit_record": True,
        }
        self._checkpoint(transaction, "TIMEOUT_ABORT_POINT", logical_time, step_id=step_id)
        self._journal(
            "TIMEOUT_CANCEL",
            logical_time,
            {
                "transaction_id": transaction["transaction_id"],
                "step_id": step_id,
                "deadline_at": transaction["step_runtime"][step_id].get("deadline_at"),
            },
        )
        self._trigger_compensation(
            transaction,
            logical_time,
            {
                "kind": "TIMEOUT_CANCEL",
                "step_id": step_id,
                "reason": "deadline_exceeded",
            },
        )

    def _expire_timeouts(self, now: int) -> None:
        while True:
            expired = []
            for transaction in self.state["transactions"].values():
                if transaction["status"] != "RUNNING" or not transaction["current_step_id"]:
                    continue
                deadline = transaction["step_runtime"][transaction["current_step_id"]].get(
                    "deadline_at"
                )
                if deadline is not None and int(deadline) <= now:
                    expired.append((int(deadline), transaction["transaction_id"], transaction))
            if not expired:
                return
            expired.sort(key=lambda item: (item[0], item[1]))
            deadline, _, transaction = expired[0]
            self._timeout_transaction(transaction, deadline)
            self._save()

    # ------------------------------------------------------------------
    # Local workflow edits and incremental continuation
    # ------------------------------------------------------------------
    def _dependent_steps(self, changed: set[str]) -> set[str]:
        dependents: dict[str, list[str]] = defaultdict(list)
        for step in self.workflow.steps:
            for dependency in step.depends_on:
                dependents[dependency].append(step.step_id)
        result = set(changed)
        queue = list(changed)
        while queue:
            node = queue.pop(0)
            for dependent in dependents.get(node, []):
                if dependent not in result:
                    result.add(dependent)
                    queue.append(dependent)
        return result

    def _tx_snapshot(self, transaction: dict[str, Any]) -> dict[str, Any]:
        return {
            "transaction_id": transaction["transaction_id"],
            "status": transaction["status"],
            "current_step_id": transaction["current_step_id"],
            "step_states": copy.deepcopy(transaction["step_states"]),
            "latest_checkpoint_id": transaction["latest_checkpoint_id"],
            "workflow_version": transaction["workflow_version"],
            "resource_holdings": _transaction_holdings(
                self.state["resources"], transaction["transaction_id"]
            ),
        }

    def _apply_edit(self, edit: dict[str, Any], logical_time: int) -> None:
        edit_id = str(edit.get("edit_id", ""))
        old_workflow = self.workflow
        candidate = copy.deepcopy(self.state["workflow"])
        candidate["version"] = old_workflow.version + 1
        changed_ids: set[str] = set()
        op = str(edit.get("op", ""))
        raw_steps = candidate.get("steps", [])
        raw_by_id = {str(step.get("step_id")): step for step in raw_steps}

        if op == "update_timeout":
            step_id = str(edit.get("step_id", ""))
            step = raw_by_id.get(step_id)
            if step is None:
                self.state["edits_rejected"].append(
                    {
                        "edit_id": edit_id,
                        "logical_time": logical_time,
                        "code": "EDIT_UNKNOWN_STEP",
                        "step_id": step_id,
                    }
                )
                self._journal("EDIT_REJECTED", logical_time, self.state["edits_rejected"][-1])
                return
            if step.get("timeout_seconds") != edit.get("timeout_seconds"):
                step["timeout_seconds"] = edit.get("timeout_seconds")
                changed_ids.add(step_id)
        elif op == "reorder":
            new_order = edit.get("new_order")
            if (
                not isinstance(new_order, list)
                or len(new_order) != len(raw_by_id)
                or set(map(str, new_order)) != set(raw_by_id)
            ):
                self.state["edits_rejected"].append(
                    {
                        "edit_id": edit_id,
                        "logical_time": logical_time,
                        "code": "EDIT_INVALID_ORDER",
                        "details": "new_order 必须完整包含所有步骤且不重复",
                    }
                )
                self._journal("EDIT_REJECTED", logical_time, self.state["edits_rejected"][-1])
                return
            order_map = {str(step_id): index for index, step_id in enumerate(new_order)}
            old_order = {step.step_id: step.order for step in old_workflow.steps}
            for step_id, index in order_map.items():
                raw_by_id[step_id]["order"] = index
                if old_order.get(step_id) != index:
                    changed_ids.add(step_id)
            new_depends_on = edit.get("new_depends_on", {})
            if not isinstance(new_depends_on, dict):
                new_depends_on = {}
            for step_id, dependencies in new_depends_on.items():
                step = raw_by_id.get(str(step_id))
                if step is None:
                    continue
                previous = [str(item) for item in step.get("depends_on", [])]
                updated = [str(item) for item in dependencies]
                if previous != updated:
                    step["depends_on"] = updated
                    changed_ids.add(str(step_id))
        elif op == "update_dependencies":
            new_depends_on = edit.get("new_depends_on", {})
            if not isinstance(new_depends_on, dict):
                new_depends_on = {}
            for step_id, dependencies in new_depends_on.items():
                step = raw_by_id.get(str(step_id))
                if step is None:
                    continue
                previous = [str(item) for item in step.get("depends_on", [])]
                updated = [str(item) for item in dependencies]
                if previous != updated:
                    step["depends_on"] = updated
                    changed_ids.add(str(step_id))
        else:
            self.state["edits_rejected"].append(
                {
                    "edit_id": edit_id,
                    "logical_time": logical_time,
                    "code": "EDIT_UNSUPPORTED_OP",
                    "op": op,
                }
            )
            self._journal("EDIT_REJECTED", logical_time, self.state["edits_rejected"][-1])
            return

        issues = validate_workflow(candidate)
        if issues:
            record = {
                "edit_id": edit_id,
                "logical_time": logical_time,
                "code": "EDIT_WORKFLOW_INVALID",
                "errors": issues,
            }
            self.state["edits_rejected"].append(record)
            self._journal("EDIT_REJECTED", logical_time, record)
            return

        new_workflow = normalize_workflow(candidate)
        old_positions = {step.step_id: index for index, step in enumerate(old_workflow.steps)}
        new_positions = {step.step_id: index for index, step in enumerate(new_workflow.steps)}
        affected_step_ids = self._dependent_steps(changed_ids)
        positions = [
            new_positions[step_id]
            for step_id in affected_step_ids
            if step_id in new_positions
        ] + [
            old_positions[step_id]
            for step_id in affected_step_ids
            if step_id in old_positions
        ]
        affected_range = [min(positions), max(positions)] if positions else []
        before_snapshots = {
            transaction_id: self._tx_snapshot(transaction)
            for transaction_id, transaction in self.state["transactions"].items()
        }
        self.state["workflow"] = new_workflow.to_public_dict()
        self.workflow = new_workflow
        self.state["workflow_history"].append(
            {
                "version": new_workflow.version,
                "source": "edit",
                "edit_id": edit_id,
                "op": op,
                "step_order": [step.step_id for step in new_workflow.steps],
                "changed_step_ids": sorted(changed_ids),
                "affected_step_ids": sorted(affected_step_ids),
                "logical_time": logical_time,
            }
        )

        affected_transactions: list[dict[str, Any]] = []
        unaffected_transactions: list[dict[str, Any]] = []
        new_step_map = new_workflow.step_map()
        for transaction_id, transaction in self.state["transactions"].items():
            before = before_snapshots[transaction_id]
            if transaction["status"] != "RUNNING":
                unaffected_transactions.append(
                    {
                        "transaction_id": transaction_id,
                        "status": transaction["status"],
                        "reason": "NOT_RUNNING",
                        "state_unchanged": True,
                    }
                )
                continue
            relevant_steps = [
                step_id
                for step_id in affected_step_ids
                if transaction["step_states"].get(step_id) in {"PENDING", "RUNNING"}
            ]
            if not relevant_steps:
                unaffected_transactions.append(
                    {
                        "transaction_id": transaction_id,
                        "status": transaction["status"],
                        "reason": "NO_PENDING_STEP_IN_INTERVAL",
                        "state_unchanged": True,
                    }
                )
                continue
            old_version = transaction["workflow_version"]
            resume_from = transaction["latest_checkpoint_id"]
            transaction["workflow_version"] = new_workflow.version
            current_step_id = transaction["current_step_id"]
            action = "RESUME_AT_NEXT_READY_STEP"
            if current_step_id and current_step_id in new_step_map:
                action = "CONTINUE_CURRENT_STEP"
                runtime = transaction["step_runtime"][current_step_id]
                if runtime.get("started_at") is not None:
                    runtime["timeout_ms"] = new_step_map[current_step_id].timeout_ms
                    runtime["deadline_at"] = int(runtime["started_at"]) + int(runtime["timeout_ms"])
            checkpoint = self._checkpoint(
                transaction,
                "EDIT_RESUME",
                logical_time,
                step_id=current_step_id,
                extra={
                    "edit_id": edit_id,
                    "edit_op": op,
                    "version_changed_from": old_version,
                    "version_changed_to": new_workflow.version,
                    "resume_from_checkpoint": resume_from,
                    "affected_step_range": affected_range,
                    "affected_step_ids": sorted(affected_step_ids),
                    "incremental_action": action,
                },
            )
            affected_transactions.append(
                {
                    "transaction_id": transaction_id,
                    "before_status": before["status"],
                    "after_status": transaction["status"],
                    "previous_workflow_version": old_version,
                    "workflow_version": new_workflow.version,
                    "resume_from_checkpoint": resume_from,
                    "resume_checkpoint": checkpoint["checkpoint_id"],
                    "position_id": checkpoint["position_id"],
                    "current_step_id": current_step_id,
                    "affected_steps": sorted(relevant_steps),
                    "incremental_action": action,
                    "completed_steps_preserved": list(transaction["completed_steps"]),
                }
            )

        for item in unaffected_transactions:
            transaction = self.state["transactions"][item["transaction_id"]]
            after = self._tx_snapshot(transaction)
            before = before_snapshots[item["transaction_id"]]
            item["state_unchanged"] = before == after
            item["before_status"] = before["status"]
            item["after_status"] = after["status"]

        edit_result = {
            "edit_id": edit_id,
            "op": op,
            "logical_time": logical_time,
            "version_from": old_workflow.version,
            "version_to": new_workflow.version,
            "changed_step_ids": sorted(changed_ids),
            "affected_step_ids": sorted(affected_step_ids),
            "affected_step_range": affected_range,
            "affected_status": "AFFECTED" if affected_transactions else "NO_ACTIVE_INTERVAL",
            "affected_transactions": affected_transactions,
            "unaffected_transactions": unaffected_transactions,
            "outside_interval_unchanged": all(
                item.get("state_unchanged") for item in unaffected_transactions
            ),
        }
        self.state["edits_applied"].append(edit_result)
        self._journal("EDIT_APPLIED", logical_time, edit_result)
        self._save()

    # ------------------------------------------------------------------
    # Recovery and run loop
    # ------------------------------------------------------------------
    def _reconcile_compensation_checkpoints(self) -> None:
        existing = self._ledger_keys()
        reconciled: list[dict[str, Any]] = []
        for checkpoint in self.store.iter_checkpoints():
            entry = checkpoint.get("compensation_entry")
            if not isinstance(entry, dict):
                continue
            key = str(entry.get("idempotency_key"))
            if not key or key in existing:
                continue
            transaction_id = str(entry.get("transaction_id"))
            transaction = self.state["transactions"].get(transaction_id)
            if transaction is None:
                continue
            self._release_effects(transaction_id, entry.get("released_resources", []))
            self.state["compensation_ledger"].append(entry)
            transaction["compensation_actions"].append(
                {
                    "sequence": len(transaction["compensation_actions"]) + 1,
                    "action_name": entry.get("action_name"),
                    "step_id": entry.get("step_id"),
                    "service": entry.get("service"),
                    "status": "RECONCILED_FROM_CHECKPOINT",
                    "idempotency_key": key,
                    "ledger_id": entry.get("ledger_id"),
                    "checkpoint_id": entry.get("checkpoint_id"),
                    "position_id": entry.get("position_id"),
                    "logical_time": entry.get("logical_time"),
                    "released_resources": entry.get("released_resources", []),
                    "resource_scope_before": entry.get("resource_scope_before", []),
                    "resource_scope_after": entry.get("resource_scope_after", []),
                    "device_access_before": entry.get("device_access_before", []),
                    "device_access_after": entry.get("device_access_after", []),
                }
            )
            step_id = str(entry.get("step_id"))
            if step_id not in transaction["compensated_steps"]:
                transaction["compensated_steps"].append(step_id)
            if transaction["step_states"].get(step_id) == "SUCCEEDED":
                self._transition_step(transaction, step_id, "COMPENSATED")
            transaction["latest_checkpoint_id"] = checkpoint.get("checkpoint_id")
            transaction["latest_checkpoint_version"] = checkpoint.get("workflow_version")
            existing.add(key)
            reconciled.append(
                {
                    "transaction_id": transaction_id,
                    "idempotency_key": key,
                    "checkpoint_id": checkpoint.get("checkpoint_id"),
                    "position_id": checkpoint.get("position_id"),
                }
            )
        if reconciled:
            self.state["recovery"]["checkpoint_reconciliation"].extend(reconciled)
            self._journal("CHECKPOINT_RECONCILIATION", None, {"items": reconciled})
            self._save()

    def _checkpoint_derived_holdings(self, transaction_id: str) -> dict[str, int]:
        holdings: dict[str, int] = defaultdict(int)
        for checkpoint in self.store.checkpoints_for(transaction_id):
            if checkpoint.get("checkpoint_kind") != "STEP_SUCCESS":
                continue
            for effect in checkpoint.get("applied_resource_effects", []):
                holdings[str(effect["resource_key"])] += int(effect.get("quantity", 0))
        for entry in self.state.get("compensation_ledger", []):
            if str(entry.get("transaction_id")) != transaction_id:
                continue
            for effect in entry.get("released_resources", []):
                key = str(effect["resource_key"])
                holdings[key] = max(0, holdings.get(key, 0) - int(effect.get("quantity", 0)))
        return {key: value for key, value in sorted(holdings.items()) if value}

    def _replace_transaction_holdings(
        self, transaction_id: str, expected: dict[str, int]
    ) -> None:
        for resource in list(self.state["resources"].values()):
            current = int(resource.get("holders", {}).get(transaction_id, 0))
            if not current:
                continue
            resource["holders"].pop(transaction_id, None)
            resource["quantity"] = max(0, int(resource.get("quantity", 0)) - current)
            if not resource["holders"] and int(resource.get("quantity", 0)) <= 0:
                self.state["resources"].pop(resource["resource_key"], None)
        for key, quantity in expected.items():
            resource = self.state["resources"].get(key)
            if resource is None:
                resource_type, _, resource_id = key.partition(":")
                resource = {
                    "resource_key": key,
                    "resource_type": resource_type,
                    "resource_id": resource_id,
                    "quantity": 0,
                    "holders": {},
                }
                self.state["resources"][key] = resource
            resource["holders"][transaction_id] = int(quantity)
            resource["quantity"] = int(resource.get("quantity", 0)) + int(quantity)

    def _rebuild_forced_transaction(self, transaction: dict[str, Any]) -> None:
        transaction_id = transaction["transaction_id"]
        actual = _transaction_holdings(self.state["resources"], transaction_id)
        expected = self._checkpoint_derived_holdings(transaction_id)
        rebuilt = actual != expected
        if rebuilt:
            self._replace_transaction_holdings(transaction_id, expected)
        record = {
            "transaction_id": transaction_id,
            "mode": "CHECKPOINT_AND_LEDGER_RECONSTRUCTION",
            "latest_checkpoint_id": transaction.get("latest_checkpoint_id"),
            "state_holdings_before_rebuild": actual,
            "checkpoint_derived_holdings": expected,
            "rebuilt": rebuilt,
            "needs_review": True,
        }
        previous = self.state["recovery"].get("forced_reconstructions", [])
        self.state["recovery"]["forced_reconstructions"] = [
            item
            for item in previous
            if item.get("transaction_id") != transaction_id
        ]
        transaction.setdefault("forced_termination", {})[
            "reconstructed_from_checkpoint"
        ] = record
        transaction["forced_termination"]["reconstructed_from"] = transaction.get(
            "latest_checkpoint_id"
        )
        self.state["recovery"].setdefault("forced_reconstructions", []).append(record)

    def resume(self) -> dict[str, Any]:
        runtime = self.state.get("runtime", {})
        if runtime.get("status") == "COMPLETED":
            return self.result()
        runtime["exit_record"] = "GRACEFUL_RESUME"
        runtime["crash_policy"] = None
        self.state["recovery"]["resumed"] = True
        for transaction in sorted(
            self.state["transactions"].values(), key=lambda item: item["transaction_id"]
        ):
            latest_checkpoint_version = transaction.get("latest_checkpoint_version")
            version_changed = (
                latest_checkpoint_version is not None
                and int(latest_checkpoint_version) != int(self.workflow.version)
            )
            if version_changed:
                self.state["recovery"]["version_changes"].append(
                    {
                        "transaction_id": transaction["transaction_id"],
                        "latest_checkpoint_id": transaction.get("latest_checkpoint_id"),
                        "latest_checkpoint_version": latest_checkpoint_version,
                        "current_workflow_version": self.workflow.version,
                    }
                )
            if transaction["status"] == "COMPENSATING":
                entry = {
                    "transaction_id": transaction["transaction_id"],
                    "resume_from_checkpoint": transaction.get("latest_checkpoint_id"),
                    "resume_position_id": None,
                    "version_changed": version_changed,
                    "already_compensated_steps": list(transaction["compensated_steps"]),
                    "recovered_mode": "CONTINUE_COMPENSATION",
                }
                checkpoints = self.store.checkpoints_for(transaction["transaction_id"])
                if checkpoints:
                    entry["resume_position_id"] = checkpoints[-1].get("position_id")
                    entry["latest_checkpoint_version"] = checkpoints[-1].get("workflow_version")
                self.state["recovery"]["resumed_transactions"].append(entry)
                self._finish_compensation(
                    transaction, int(transaction.get("last_logical_time", 0))
                )
            elif transaction["status"] == "NEEDS_REVIEW":
                if transaction.get("forced_termination"):
                    self._rebuild_forced_transaction(transaction)
        self._journal("RUN_RESUMED", None, {"recovery": self.state["recovery"]})
        self._save()
        return self.run(resumed=True)

    def run(self, resumed: bool = False) -> dict[str, Any]:
        runtime = self.state.setdefault("runtime", {})
        if runtime.get("status") == "COMPLETED":
            return self.result()
        runtime["status"] = "RUNNING"
        if not resumed:
            self._journal("RUN_STARTED", None, {"workflow_version": self.workflow.version})
        while int(self.state["timeline_index"]) < len(self.state["timeline"]):
            index = int(self.state["timeline_index"])
            item = self.state["timeline"][index]
            logical_time = int(item["logical_time"])
            self._expire_timeouts(logical_time)
            self.state["timeline_index"] = index + 1
            kind = item["kind"]
            if kind == "request":
                transaction_id = str(item["payload"].get("transaction_id"))
                transaction = self.state["transactions"].get(transaction_id)
                if transaction:
                    self._start_transaction(transaction, logical_time)
            elif kind == "edit":
                self._apply_edit(item["payload"], logical_time)
            elif kind == "event":
                self._handle_event(item["payload"], logical_time)
            self._save()

        self._expire_remaining_timeouts()
        runtime["status"] = "COMPLETED"
        runtime["exit_record"] = "GRACEFUL_EXIT"
        self._journal("RUN_COMPLETED", None, {"terminal_counts": self._terminal_counts()})
        self._save()
        return self.result()

    def _expire_remaining_timeouts(self) -> None:
        while True:
            pending = []
            for transaction in self.state["transactions"].values():
                if transaction["status"] != "RUNNING" or not transaction["current_step_id"]:
                    continue
                deadline = transaction["step_runtime"][transaction["current_step_id"]].get(
                    "deadline_at"
                )
                if deadline is not None:
                    pending.append((int(deadline), transaction["transaction_id"], transaction))
            if not pending:
                return
            pending.sort(key=lambda item: (item[0], item[1]))
            deadline, _, transaction = pending[0]
            self._timeout_transaction(transaction, deadline)
            self._save()

    # ------------------------------------------------------------------
    # Result projection
    # ------------------------------------------------------------------
    def _terminal_counts(self) -> dict[str, int]:
        counts = {
            "SUCCEEDED": 0,
            "COMPENSATED": 0,
            "NEEDS_REVIEW": 0,
            "RUNNING": 0,
            "COMPENSATING": 0,
            "NEW": 0,
        }
        for transaction in self.state["transactions"].values():
            counts[transaction["status"]] = counts.get(transaction["status"], 0) + 1
        return counts

    def _aggregations(self) -> dict[str, Any]:
        def group_stats(transactions: list[dict[str, Any]]) -> dict[str, Any]:
            total = len(transactions)
            succeeded = sum(1 for item in transactions if item["status"] == "SUCCEEDED")
            compensated = sum(1 for item in transactions if item["status"] == "COMPENSATED")
            needs_review = sum(1 for item in transactions if item["status"] == "NEEDS_REVIEW")
            hanging = sum(1 for item in transactions if item["status"] in HANGING_STATUSES)
            failed_path = compensated + needs_review
            return {
                "total": total,
                "succeeded": succeeded,
                "compensated": compensated,
                "needs_review": needs_review,
                "hanging": hanging,
                "success_rate": round(succeeded / total, 4) if total else 0.0,
                "compensation_rate": round(compensated / total, 4) if total else 0.0,
                "failed_path_compensation_rate": (
                    round(compensated / failed_path, 4) if failed_path else 0.0
                ),
            }

        transactions = list(self.state["transactions"].values())
        by_department: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_resource_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
        by_combined: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for transaction in transactions:
            department = str(transaction.get("department"))
            resource_type = str(transaction.get("resource_type"))
            by_department[department].append(transaction)
            by_resource_type[resource_type].append(transaction)
            by_combined[(department, resource_type)].append(transaction)

        return {
            "overall": group_stats(transactions),
            "by_department": [
                {"department": key, **group_stats(value)}
                for key, value in sorted(by_department.items())
            ],
            "by_resource_type": [
                {"resource_type": key, **group_stats(value)}
                for key, value in sorted(by_resource_type.items())
            ],
            "by_department_resource_type": [
                {
                    "department": key[0],
                    "resource_type": key[1],
                    **group_stats(value),
                }
                for key, value in sorted(by_combined.items())
            ],
        }

    def result(self) -> dict[str, Any]:
        transactions_result: list[dict[str, Any]] = []
        for transaction in sorted(
            self.state["transactions"].values(), key=lambda item: item["transaction_id"]
        ):
            step_sequence = []
            for step in self.workflow.steps:
                runtime = transaction["step_runtime"].get(step.step_id, {})
                step_sequence.append(
                    {
                        "order": step.order,
                        "step_id": step.step_id,
                        "name": step.name,
                        "status": transaction["step_states"].get(step.step_id, "UNKNOWN"),
                        "history": transaction["step_history"].get(step.step_id, []),
                        "started_at": runtime.get("started_at"),
                        "finished_at": runtime.get("finished_at"),
                        "timeout_ms": runtime.get("timeout_ms"),
                        "deadline_at": runtime.get("deadline_at"),
                        "compensation_action": step.compensation.action,
                        "depends_on": list(step.depends_on),
                    }
                )
            transactions_result.append(
                {
                    "transaction_id": transaction["transaction_id"],
                    "request_id": transaction["request_id"],
                    "department": transaction["department"],
                    "resource_type": transaction["resource_type"],
                    "request": transaction["request"],
                    "status": transaction["status"],
                    "workflow_version": transaction["workflow_version"],
                    "started_at": transaction["started_at"],
                    "finished_at": transaction["finished_at"],
                    "current_step_id": transaction["current_step_id"],
                    "step_sequence": step_sequence,
                    "step_states": dict(transaction["step_states"]),
                    "completed_steps": list(transaction["completed_steps"]),
                    "completion_order": list(transaction["completion_order"]),
                    "compensated_steps": list(transaction["compensated_steps"]),
                    "compensation_actions": copy.deepcopy(transaction["compensation_actions"]),
                    "compensation_skips": copy.deepcopy(transaction["compensation_skips"]),
                    "resource_holdings": _transaction_holdings(
                        self.state["resources"], transaction["transaction_id"]
                    ),
                    "latest_checkpoint_id": transaction["latest_checkpoint_id"],
                    "latest_checkpoint_version": transaction["latest_checkpoint_version"],
                    "checkpoint_ids": list(transaction["checkpoint_ids"]),
                    "forced_termination": copy.deepcopy(transaction["forced_termination"]),
                    "abort": copy.deepcopy(transaction["abort"]),
                    "error": copy.deepcopy(transaction["error"]),
                }
            )
        occupancy = self._global_resource_snapshot()
        by_type: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"quantity": 0, "resource_count": 0, "holders": []}
        )
        for resource in occupancy:
            bucket = by_type[resource["resource_type"]]
            bucket["quantity"] += int(resource["quantity"])
            bucket["resource_count"] += 1
            bucket["holders"].extend(resource["holders"].keys())
        for bucket in by_type.values():
            bucket["holders"] = sorted(set(bucket["holders"]))

        return {
            "schema_version": 1,
            "workflow_id": self.workflow.workflow_id,
            "workflow_version": self.workflow.version,
            "workflow_history": copy.deepcopy(self.state["workflow_history"]),
            "normalized_workflow": self.workflow.to_public_dict(),
            "runtime": copy.deepcopy(self.state["runtime"]),
            "terminal_counts": self._terminal_counts(),
            "transactions": transactions_result,
            "current_resource_occupancy": occupancy,
            "current_resource_occupancy_by_type": dict(sorted(by_type.items())),
            "compensation_ledger": copy.deepcopy(self.state["compensation_ledger"]),
            "edits": copy.deepcopy(self.state["edits_applied"]),
            "edits_rejected": copy.deepcopy(self.state["edits_rejected"]),
            "event_rejections": copy.deepcopy(self.state["rejected_events"]),
            "event_summary": {
                "source_event_count": len(self.state["source_events"]),
                "processed_event_count": len(self.state["processed_event_ids"]),
                "rejected_event_count": len(self.state["rejected_events"]),
            },
            "aggregations": self._aggregations(),
            "recovery": copy.deepcopy(self.state["recovery"]),
            "persistence": {
                "store_path": str(self.store.root),
                "state_path": str(self.store.state_path),
                "checkpoint_dir": str(self.store.checkpoint_dir),
                "journal_path": str(self.store.journal_path),
                "checkpoint_file_count": len(list(self.store.iter_checkpoints())),
                "journal_record_count": len(self.store.read_journal()),
            },
        }
