#!/usr/bin/env python3
"""Independent idempotent compensation reference.

The reference determines each failed/aborted transaction's completed steps,
applies its allocations, then runs the reverse compensation path twice.  A
second pass must be a no-op.  Forced terminations are never assumed complete;
they are reported as needing manual reconciliation.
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


def steps_ordered(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(workflow["steps"], key=lambda item: (int(item["order"]), item["step_id"]))


def step_dict(workflow: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {step["step_id"]: step for step in workflow["steps"]}


def materialize(step: dict[str, Any], request: dict[str, Any], outputs: dict[str, Any]) -> list[dict[str, Any]]:
    context = dict(request)
    context.update(outputs)
    result = []
    for effect in step.get("resource_effects", []):
        resource_id = format_template(str(effect["resource_id"]), context)
        quantity = effect.get("quantity", 1)
        if isinstance(quantity, str):
            quantity = int(format_template(quantity, context))
        result.append(
            {
                "resource_key": f"{effect['resource_type']}:{resource_id}",
                "resource_type": effect["resource_type"],
                "resource_id": resource_id,
                "quantity": int(quantity),
            }
        )
    return result


def ready_step(workflow: dict[str, Any], completed: list[str]) -> dict[str, Any] | None:
    for step in steps_ordered(workflow):
        if step["step_id"] in completed:
            continue
        if all(dependency in completed for dependency in step.get("depends_on", [])):
            return step
    return None


def apply_edit(workflow: dict[str, Any], edit: dict[str, Any]) -> None:
    lookup = step_dict(workflow)
    if edit["op"] == "update_timeout" and edit["step_id"] in lookup:
        lookup[edit["step_id"]]["timeout_seconds"] = edit["timeout_seconds"]
    elif edit["op"] == "reorder":
        order_map = {step_id: index for index, step_id in enumerate(edit["new_order"])}
        for step in workflow["steps"]:
            if step["step_id"] in order_map:
                step["order"] = order_map[step["step_id"]]
        for step_id, dependencies in edit.get("new_depends_on", {}).items():
            if step_id in lookup:
                lookup[step_id]["depends_on"] = list(dependencies)


def determine_paths(
    workflow_path: Path, requests_path: Path, events_path: Path, edits_path: Path
) -> dict[str, dict[str, Any]]:
    workflow = copy.deepcopy(load(workflow_path))
    requests = load(requests_path)["requests"]
    events = load(events_path)["events"]
    edits = load(edits_path)["edits"]
    request_by_tx = {item["transaction_id"]: item for item in requests}
    state: dict[str, dict[str, Any]] = {}
    for request in requests:
        first = steps_ordered(workflow)[0]
        state[request["transaction_id"]] = {
            "request": request,
            "status": "RUNNING",
            "current": first["step_id"],
            "completed": [],
            "outputs": {},
            "effects": [],
            "effects_by_step": {},
            "next_position": 1,
            "processed_positions": [],
            "terminal": None,
            "step_snapshots": {},
        }

    timeline: list[dict[str, Any]] = []
    for order, edit in enumerate(sorted(edits, key=lambda item: (item["logical_time"], item["edit_id"]))):
        timeline.append((edit["logical_time"], 1, order, "edit", edit))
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
        timeline.append((event["logical_time"], 2, order, "event", event))
    timeline.sort(key=lambda item: (item[0], item[1], item[2]))
    current_workflow = workflow
    for _, _, _, kind, payload in timeline:
        if kind == "edit":
            apply_edit(current_workflow, payload)
            continue
        event = payload
        transaction = state.get(event["transaction_id"])
        if transaction is None or transaction["terminal"]:
            continue
        position = int(event["position"])
        if position in transaction["processed_positions"] or position != transaction["next_position"]:
            continue
        if event["step_id"] != transaction["current"]:
            continue
        transaction["processed_positions"].append(position)
        transaction["next_position"] = position + 1
        step = step_dict(current_workflow).get(event["step_id"])
        if not step:
            continue
        transaction["step_snapshots"][step["step_id"]] = copy.deepcopy(step)
        if event["type"] == "step_result" and event.get("status") == "success":
            output = event.get("output", {})
            transaction["outputs"].update(output)
            transaction["completed"].append(step["step_id"])
            step_effects = materialize(
                step, request_by_tx[event["transaction_id"]], transaction["outputs"]
            )
            transaction["effects"].extend(step_effects)
            transaction["effects_by_step"][step["step_id"]] = step_effects
            next_step = ready_step(current_workflow, transaction["completed"])
            if next_step:
                transaction["current"] = next_step["step_id"]
            else:
                transaction["terminal"] = "SUCCEEDED"
                transaction["status"] = "SUCCEEDED"
        elif event["type"] == "step_result":
            transaction["terminal"] = "FAILURE"
            transaction["status"] = "COMPENSATION_REQUIRED"
        elif event["type"] == "cancel":
            transaction["terminal"] = "CANCEL"
            transaction["status"] = "COMPENSATION_REQUIRED"
        elif event["type"] == "forced_termination":
            transaction["terminal"] = "FORCED_TERMINATION"
            transaction["status"] = "NEEDS_REVIEW"
    return state


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--workflow", default=str(ROOT / "data/workflows/campus_lab_booking.json")
    )
    parser.add_argument("--requests", default=str(ROOT / "data/requests.json"))
    parser.add_argument("--events", default=str(ROOT / "data/events.json"))
    parser.add_argument("--edits", default=str(ROOT / "data/edits.json"))
    parser.add_argument(
        "--output", default=str(ROOT / "artifacts/idempotent_reference.json")
    )
    args = parser.parse_args()

    state = determine_paths(
        Path(args.workflow), Path(args.requests), Path(args.events), Path(args.edits)
    )
    reference_transactions = []
    for transaction_id, transaction in sorted(state.items()):
        if transaction["status"] == "SUCCEEDED":
            continue
        if transaction["terminal"] == "FORCED_TERMINATION":
            reference_transactions.append(
                {
                    "transaction_id": transaction_id,
                    "reference_status": "NEEDS_REVIEW",
                    "reason": "forced termination has no trusted exit record",
                    "assumed_compensated": False,
                    "unreleased_effects": transaction["effects"],
                    "expected_resource_holdings": {
                        effect["resource_key"]: effect["quantity"]
                        for effect in transaction["effects"]
                    },
                    "compensation_actions": [],
                    "idempotent_retry_verified": False,
                }
            )
            continue

        resources: dict[str, int] = defaultdict(int)
        for effect in transaction["effects"]:
            resources[effect["resource_key"]] += effect["quantity"]
        ledger_keys: set[str] = set()
        action_order: list[dict[str, Any]] = []
        duplicate_skips = 0
        for attempt in range(2):
            for step_id in reversed(transaction["completed"]):
                step = transaction["step_snapshots"][step_id]
                action = step["compensation"]
                key = f"{transaction_id}:{step_id}:{action['action']}"
                if key in ledger_keys:
                    duplicate_skips += 1
                    continue
                ledger_keys.add(key)
                for effect in transaction["effects_by_step"].get(step_id, []):
                    resources[effect["resource_key"]] = max(
                        0,
                        resources[effect["resource_key"]] - effect["quantity"],
                    )
                if attempt == 0:
                    action_order.append(
                        {
                            "sequence": len(action_order) + 1,
                            "step_id": step_id,
                            "action_name": action["action"],
                            "idempotency_key": key,
                            "status": "APPLIED",
                        }
                    )

        expected_holdings = {key: value for key, value in resources.items() if value}
        reference_transactions.append(
            {
                "transaction_id": transaction_id,
                "reference_status": "COMPENSATED",
                "terminal_reason": transaction["terminal"],
                "assumed_compensated": True,
                "compensation_actions": action_order,
                "duplicate_skips_on_retry": duplicate_skips,
                "idempotent_retry_verified": duplicate_skips == len(action_order),
                "expected_resource_holdings": expected_holdings,
                "released_effect_keys": sorted(ledger_keys),
            }
        )
    payload = {
        "reference_kind": "IDEMPOTENT_COMPENSATION_INDEPENDENT",
        "kernel_independent": True,
        "transaction_count": len(reference_transactions),
        "compensated_count": sum(
            1 for item in reference_transactions if item["reference_status"] == "COMPENSATED"
        ),
        "needs_review_count": sum(
            1 for item in reference_transactions if item["reference_status"] == "NEEDS_REVIEW"
        ),
        "transactions": reference_transactions,
    }
    write(Path(args.output), payload)
    print(
        f"reference wrote {args.output}: "
        f"{payload['compensated_count']} compensated, {payload['needs_review_count']} needs review"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
