#!/usr/bin/env python3
"""Independent full sequential execution baseline.

This script deliberately does not import the coordinator kernel.  It executes
the same deterministic input linearly from scratch, without checkpoints, and
is used to cross-check final successful resource occupancy and transactional
status.
"""

from __future__ import annotations

import argparse
import copy
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]


def load(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def format_template(template: str, context: dict[str, Any]) -> str:
    class Values(dict):
        def __missing__(self, key: str) -> str:
            return "{" + key + "}"

    return template.format_map(Values(context))


def ordered_steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(workflow["steps"], key=lambda item: (int(item["order"]), str(item["step_id"])))


def step_map(workflow: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {str(step["step_id"]): step for step in workflow["steps"]}


def effects_for(step: dict[str, Any], transaction: dict[str, Any]) -> list[dict[str, Any]]:
    context = dict(transaction["request"])
    context.update(transaction.get("outputs", {}))
    result = []
    for effect in step.get("resource_effects", []):
        resource_id = format_template(str(effect["resource_id"]), context)
        quantity = effect.get("quantity", 1)
        if isinstance(quantity, str):
            quantity = int(format_template(quantity, context))
        result.append(
            {
                "resource_key": f"{effect['resource_type']}:{resource_id}",
                "resource_type": str(effect["resource_type"]),
                "resource_id": resource_id,
                "quantity": int(quantity),
            }
        )
    return result


def add_effects(
    resources: dict[str, dict[str, Any]], transaction_id: str, effects: list[dict[str, Any]]
) -> None:
    for effect in effects:
        key = effect["resource_key"]
        resource = resources.setdefault(
            key,
            {
                "resource_type": effect["resource_type"],
                "resource_id": effect["resource_id"],
                "quantity": 0,
                "holders": {},
            },
        )
        resource["quantity"] += effect["quantity"]
        resource["holders"][transaction_id] = (
            resource["holders"].get(transaction_id, 0) + effect["quantity"]
        )


def release_effects(
    resources: dict[str, dict[str, Any]], transaction_id: str, effects: list[dict[str, Any]]
) -> None:
    for effect in effects:
        resource = resources.get(effect["resource_key"])
        if not resource:
            continue
        current = resource["holders"].get(transaction_id, 0)
        remaining = max(0, current - effect["quantity"])
        if remaining:
            resource["holders"][transaction_id] = remaining
        else:
            resource["holders"].pop(transaction_id, None)
        resource["quantity"] = max(0, resource["quantity"] - effect["quantity"])
        if not resource["holders"] and resource["quantity"] <= 0:
            resources.pop(effect["resource_key"], None)


def ready_steps(
    workflow: dict[str, Any],
    transaction: dict[str, Any],
) -> list[dict[str, Any]]:
    result = []
    for step in ordered_steps(workflow):
        if step["step_id"] in transaction["completed"]:
            continue
        if all(dep in transaction["completed"] for dep in step.get("depends_on", [])):
            result.append(step)
    return result


def holdings_for(resources: dict[str, dict[str, Any]], transaction_id: str) -> dict[str, int]:
    result = {}
    for key, resource in resources.items():
        quantity = resource["holders"].get(transaction_id, 0)
        if quantity:
            result[key] = quantity
    return dict(sorted(result.items()))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--workflow", default=str(ROOT / "data/workflows/campus_lab_booking.json")
    )
    parser.add_argument("--requests", default=str(ROOT / "data/requests.json"))
    parser.add_argument("--events", default=str(ROOT / "data/events.json"))
    parser.add_argument("--edits", default=str(ROOT / "data/edits.json"))
    parser.add_argument("--output", default=str(ROOT / "artifacts/full_benchmark.json"))
    args = parser.parse_args()

    workflow = copy.deepcopy(load(Path(args.workflow)))
    requests = load(Path(args.requests))["requests"]
    events = load(Path(args.events))["events"]
    edits = load(Path(args.edits))["edits"]

    transactions: dict[str, dict[str, Any]] = {}
    for request in sorted(requests, key=lambda item: (item["created_at"], item["transaction_id"])):
        first = ordered_steps(workflow)[0]
        transactions[request["transaction_id"]] = {
            "transaction_id": request["transaction_id"],
            "request": request,
            "department": request["department"],
            "resource_type": request["resource_type"],
            "status": "NEW",
            "current_step_id": None,
            "completed": [],
            "completion_order": [],
            "outputs": {},
            "effects_by_step": {},
            "step_states": {step["step_id"]: "PENDING" for step in workflow["steps"]},
            "next_position": 1,
            "processed_positions": [],
            "compensation_actions": [],
            "compensated_steps": [],
            "forced": None,
        }
        transactions[request["transaction_id"]]["initial_step"] = first["step_id"]

    resources: dict[str, dict[str, Any]] = {}
    ledger: list[dict[str, Any]] = []
    ledger_keys: set[str] = set()
    rejections: list[dict[str, Any]] = []

    def begin(transaction: dict[str, Any]) -> None:
        if transaction["status"] != "NEW":
            return
        transaction["status"] = "RUNNING"
        transaction["current_step_id"] = transaction["initial_step"]
        transaction["step_states"][transaction["current_step_id"]] = "RUNNING"

    def compensate(transaction: dict[str, Any]) -> None:
        transaction["status"] = "COMPENSATING"
        for step_id in reversed(transaction["completed"]):
            step = transaction["step_snapshots"][step_id]
            action = step["compensation"]
            key = f"{transaction['transaction_id']}:{step_id}:{action['action']}"
            if key in ledger_keys:
                transaction["compensation_actions"].append(
                    {
                        "action_name": action["action"],
                        "step_id": step_id,
                        "status": "SKIPPED_DUPLICATE",
                    }
                )
                continue
            effects = transaction["effects_by_step"].get(step_id, [])
            release_effects(resources, transaction["transaction_id"], effects)
            ledger_keys.add(key)
            entry = {
                "transaction_id": transaction["transaction_id"],
                "step_id": step_id,
                "action_name": action["action"],
                "idempotency_key": key,
                "released_resources": effects,
            }
            ledger.append(entry)
            transaction["compensation_actions"].append(
                {
                    "action_name": action["action"],
                    "step_id": step_id,
                    "status": "APPLIED",
                    "idempotency_key": key,
                    "released_resources": effects,
                }
            )
            transaction["compensated_steps"].append(step_id)
            transaction["step_states"][step_id] = "COMPENSATED"
        transaction["status"] = "COMPENSATED"
        transaction["current_step_id"] = None

    def process_event(event: dict[str, Any], steps_now: dict[str, dict[str, Any]]) -> None:
        transaction = transactions.get(str(event.get("transaction_id")))
        if not transaction:
            return
        begin(transaction)
        position = int(event.get("position", 0))
        if position in transaction["processed_positions"]:
            rejections.append(
                {
                    "event_id": event.get("event_id"),
                    "transaction_id": transaction["transaction_id"],
                    "code": "EVENT_POSITION_DUPLICATE",
                }
            )
            return
        if position != transaction["next_position"]:
            rejections.append(
                {
                    "event_id": event.get("event_id"),
                    "transaction_id": transaction["transaction_id"],
                    "code": "EVENT_OUT_OF_ORDER",
                    "expected_position": transaction["next_position"],
                }
            )
            return
        if transaction["status"] != "RUNNING":
            rejections.append(
                {
                    "event_id": event.get("event_id"),
                    "transaction_id": transaction["transaction_id"],
                    "code": "TX_NOT_RUNNING",
                }
            )
            return
        step_id = str(event.get("step_id"))
        if step_id != transaction["current_step_id"]:
            rejections.append(
                {
                    "event_id": event.get("event_id"),
                    "transaction_id": transaction["transaction_id"],
                    "code": "EVENT_STEP_MISMATCH",
                }
            )
            return
        transaction["processed_positions"].append(position)
        transaction["next_position"] = position + 1
        step = steps_now[step_id]
        transaction["step_snapshots"] = transaction.get("step_snapshots", {})
        transaction["step_snapshots"][step_id] = copy.deepcopy(step)

        if event["type"] == "step_result" and event.get("status") == "success":
            output = event.get("output", {})
            transaction["outputs"].update(output)
            transaction["step_states"][step_id] = "SUCCEEDED"
            transaction["completed"].append(step_id)
            transaction["completion_order"].append(step_id)
            effects = effects_for(step, transaction)
            transaction["effects_by_step"][step_id] = effects
            add_effects(resources, transaction["transaction_id"], effects)
            ready = ready_steps(workflow, transaction)
            if not ready:
                transaction["status"] = "SUCCEEDED"
                transaction["current_step_id"] = None
            else:
                transaction["current_step_id"] = ready[0]["step_id"]
                transaction["step_states"][ready[0]["step_id"]] = "RUNNING"
        elif event["type"] == "step_result":
            transaction["step_states"][step_id] = "FAILED"
            compensate(transaction)
        elif event["type"] == "cancel":
            transaction["step_states"][step_id] = "CANCELLED"
            compensate(transaction)
        elif event["type"] == "forced_termination":
            transaction["step_states"][step_id] = "FORCED_TERMINATED"
            transaction["status"] = "NEEDS_REVIEW"
            transaction["forced"] = {
                "reason": event.get("reason"),
                "exit_record": bool(event.get("exit_record", False)),
            }
            transaction["current_step_id"] = None

    timeline: list[dict[str, Any]] = []
    for order, request in enumerate(sorted(requests, key=lambda item: (item["created_at"], item["transaction_id"]))):
        timeline.append(
            {
                "time": request["created_at"],
                "priority": 0,
                "order": order,
                "kind": "request",
                "payload": request,
            }
        )
    for order, edit in enumerate(sorted(edits, key=lambda item: (item["logical_time"], item["edit_id"]))):
        timeline.append(
            {
                "time": edit["logical_time"],
                "priority": 1,
                "order": 1000 + order,
                "kind": "edit",
                "payload": edit,
            }
        )
    for order, event in enumerate(
        sorted(
            events,
            key=lambda item: (
                item["logical_time"],
                item["transaction_id"],
                item["position"],
                item["event_id"],
            ),
        )
    ):
        timeline.append(
            {
                "time": event["logical_time"],
                "priority": 2,
                "order": 2000 + order,
                "kind": "event",
                "payload": event,
            }
        )
    timeline.sort(key=lambda item: (item["time"], item["priority"], item["order"]))

    for item in timeline:
        if item["kind"] == "request":
            begin(transactions[item["payload"]["transaction_id"]])
        elif item["kind"] == "edit":
            edit = item["payload"]
            if edit["op"] == "reorder":
                order_map = {step_id: index for index, step_id in enumerate(edit["new_order"])}
                for step in workflow["steps"]:
                    if step["step_id"] in order_map:
                        step["order"] = order_map[step["step_id"]]
                for step_id, dependencies in edit.get("new_depends_on", {}).items():
                    steps_now = step_map(workflow)
                    if step_id in steps_now:
                        steps_now[step_id]["depends_on"] = list(dependencies)
            elif edit["op"] == "update_timeout":
                steps_now = step_map(workflow)
                if edit["step_id"] in steps_now:
                    steps_now[edit["step_id"]]["timeout_seconds"] = edit["timeout_seconds"]
        else:
            process_event(item["payload"], step_map(workflow))

    for transaction in transactions.values():
        if transaction["status"] in {"NEW", "RUNNING"}:
            transaction["status"] = "HANGING"

    transaction_output = []
    for transaction in sorted(transactions.values(), key=lambda item: item["transaction_id"]):
        transaction_output.append(
            {
                "transaction_id": transaction["transaction_id"],
                "department": transaction["department"],
                "resource_type": transaction["resource_type"],
                "status": transaction["status"],
                "step_states": transaction["step_states"],
                "completion_order": transaction["completion_order"],
                "compensation_actions": transaction["compensation_actions"],
                "resource_holdings": holdings_for(resources, transaction["transaction_id"]),
                "forced_termination": transaction["forced"],
            }
        )
    occupancy = []
    for key, resource in sorted(resources.items()):
        if resource["quantity"] > 0:
            occupancy.append(
                {
                    "resource_key": key,
                    "resource_type": resource["resource_type"],
                    "resource_id": resource["resource_id"],
                    "quantity": resource["quantity"],
                    "holders": dict(sorted(resource["holders"].items())),
                }
            )
    counts: dict[str, int] = defaultdict(int)
    for transaction in transaction_output:
        counts[transaction["status"]] += 1
    payload = {
        "benchmark_kind": "FULL_SEQUENTIAL_INDEPENDENT",
        "checkpoint_independent": True,
        "transaction_count": len(transaction_output),
        "terminal_counts": dict(sorted(counts.items())),
        "transactions": transaction_output,
        "current_resource_occupancy": occupancy,
        "compensation_ledger": ledger,
        "event_rejections": rejections,
    }
    write(Path(args.output), payload)
    print(f"baseline wrote {args.output}: {dict(sorted(counts.items()))}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
