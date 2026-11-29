"""Independent reference simulator.

This module deliberately imports nothing from ``prelab_staging``.  It is a
second implementation used by acceptance tests to recompute the fixture from
the raw JSON/JSONL files.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any


def _arg(part: dict[str, Any], defaults: dict[str, Any], name: str, fallback: Any) -> Any:
    value = part.get(name)
    if value is not None:
        return value
    value = defaults.get(name)
    if value is not None:
        return value
    return fallback


def load_reference(data_dir: str | Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    root = Path(data_dir)
    bundle = json.loads((root / "policies.json").read_text(encoding="utf-8"))
    policies: dict[str, dict[str, Any]] = {}
    for raw in bundle["policies"]:
        timeout = raw.get("timeout") or {}
        capacity = raw.get("capacity") or {}
        defaults = raw.get("defaults") or {}
        default_timeout = defaults.get("timeout") or {}
        default_capacity = defaults.get("capacity") or {}
        value = _arg(timeout, default_timeout, "value", 60)
        unit = _arg(timeout, default_timeout, "unit", "logical_second")
        seconds = Decimal(str(value))
        if str(unit).lower() in {"logical_minute", "minute", "minutes", "m", "min"}:
            seconds *= 60
        mode_value = str(
            _arg(
                capacity,
                default_capacity,
                "count_mode",
                "active_only",
            )
        ).lower()
        mode = (
            "INCLUDE_EVICTED"
            if mode_value in {"include_evicted", "include-evicted", "all"}
            else "ACTIVE_ONLY"
        )
        priority_value = str(
            _arg(
                capacity,
                default_capacity,
                "eviction_priority",
                "oldest_first",
            )
        ).lower()
        if priority_value.startswith("latest"):
            priority = "LATEST_FIRST"
        elif priority_value.startswith("expiring"):
            priority = "EXPIRING_FIRST"
        else:
            priority = "OLDEST_FIRST"
        policies[raw["policy_id"]] = {
            "policy_id": raw["policy_id"],
            "department": raw["department"],
            "timeout": int(seconds),
            "limit": int(
                _arg(capacity, default_capacity, "limit", 5)
            ),
            "mode": mode,
            "priority": priority,
        }

    messages: list[dict[str, Any]] = []
    for line in (root / "messages.jsonl").read_text(encoding="utf-8").splitlines():
        if line.strip():
            messages.append(json.loads(line))
    messages.sort(
        key=lambda event: (
            event["logical_time"],
            event["sequence"],
            event["event_id"],
        )
    )
    for event in messages:
        if event["type"] == "application":
            event["kind"] = "APPLICATION"
            event["reservation_present"] = bool(
                event.get("reservation_no")
            )
        else:
            event["kind"] = "COMPLETION"
    config = {
        "policies": policies,
        "initial": dict(bundle["initial_policies"]),
        "switches": sorted(
            bundle.get("switches", []),
            key=lambda item: (
                item["logical_time"],
                item.get("sequence", 0),
                item["switch_id"],
            ),
        ),
    }
    return config, messages


def simulate_reference(data_dir: str | Path) -> dict[str, Any]:
    config, messages = load_reference(data_dir)
    policies = config["policies"]
    by_time: dict[int, dict[str, list[dict[str, Any]]]] = {}
    for switch in config["switches"]:
        by_time.setdefault(switch["logical_time"], {"switches": [], "messages": []})[
            "switches"
        ].append(switch)
    for event in messages:
        by_time.setdefault(event["logical_time"], {"switches": [], "messages": []})[
            "messages"
        ].append(event)

    batches: dict[str, dict[str, Any]] = {}
    batch_sequence = 0

    def make_batch(policy: dict[str, Any], at: int) -> dict[str, Any]:
        nonlocal batch_sequence
        batch_sequence += 1
        batch_id = f"PB-{batch_sequence:06d}"
        batches[batch_id] = {
            "batch_id": batch_id,
            "department": policy["department"],
            "policy_id": policy["policy_id"],
            "assigned": 0,
            "carried": 0,
            "active": 0,
            "watermark": 0,
            "promoted": 0,
            "timeout": 0,
            "capacity": 0,
        }
        return batches[batch_id]

    buckets: dict[str, dict[str, Any]] = {}
    batch_by_department: dict[str, str] = {}
    for department in sorted(config["initial"]):
        policy = policies[config["initial"][department]]
        batch = make_batch(policy, 0)
        batch_by_department[department] = batch["batch_id"]
        buckets[department] = {
            "department": department,
            "policy": policy,
            "batch": batch["batch_id"],
            "active": {},
            "evicted": [],
        }

    items: dict[str, dict[str, Any]] = {}
    ready: list[dict[str, Any]] = []
    fills: list[dict[str, Any]] = []
    boundaries: list[dict[str, Any]] = []
    switch_changes: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []

    def decision(kind: str, at: int, key: str, **extra: Any) -> None:
        decisions.append({"kind": kind, "at": at, "message_key": key, **extra})

    def bump(batch_id: str, delta: int) -> None:
        batch = batches[batch_id]
        batch["active"] += delta
        batch["watermark"] = max(batch["watermark"], batch["active"])

    def occupancy(bucket: dict[str, Any]) -> int:
        if bucket["policy"]["mode"] == "INCLUDE_EVICTED":
            return len(bucket["active"]) + len(bucket["evicted"])
        return len(bucket["active"])

    def slot_for(bucket: dict[str, Any]) -> int | None:
        used = {item["slot"] for item in bucket["active"].values()}
        for key in bucket["evicted"]:
            item = items[key]
            if item["retained"] and item["slot"] is not None:
                used.add(item["slot"])
        for slot in range(1, bucket["policy"]["limit"] + 1):
            if slot not in used:
                return slot
        return None

    def priority(item: dict[str, Any], mode: str) -> tuple[Any, ...]:
        if mode == "LATEST_FIRST":
            return (-item["staged"], -item["sequence"], item["key"])
        if mode == "EXPIRING_FIRST":
            return (item["deadline"], item["staged"], item["sequence"], item["key"])
        return (item["staged"], item["sequence"], item["key"])

    def cap_evict(bucket: dict[str, Any], item: dict[str, Any], at: int) -> None:
        was_active = item["key"] in bucket["active"]
        if was_active:
            del bucket["active"][item["key"]]
            bump(item["batch"], -1)
        item["status"] = "CAPACITY_EVICTED"
        item["retained"] = (
            was_active and bucket["policy"]["mode"] == "INCLUDE_EVICTED"
        )
        bucket["evicted"].append(item["key"])
        batches[item["batch"]]["capacity"] += 1
        decision("CAPACITY_EVICTED", at, item["key"])

    def timeout_evict(bucket: dict[str, Any], item: dict[str, Any], at: int) -> None:
        del bucket["active"][item["key"]]
        item["status"] = "TIMEOUT_EVICTED"
        item["retained"] = bucket["policy"]["mode"] == "INCLUDE_EVICTED"
        bucket["evicted"].append(item["key"])
        bump(item["batch"], -1)
        batches[item["batch"]]["timeout"] += 1
        decision("TIMEOUT_EVICTED", at, item["key"])

    def add_ready(
        event: dict[str, Any], reason: str, at: int, item: dict[str, Any] | None = None
    ) -> None:
        if item is None:
            key = event.get("message_key") or event["application_no"]
            application_no = event["application_no"]
            department = event["department"]
            original_time = event["logical_time"]
            original_sequence = event["sequence"]
        else:
            key = item["key"]
            application_no = item["application_no"]
            department = item["department"]
            original_time = item["original_time"]
            original_sequence = item["sequence"]
        ready.append(
            {
                "key": key,
                "application_no": application_no,
                "department": department,
                "original_time": original_time,
                "sequence": original_sequence,
                "reason": reason,
                "ready_at": at,
            }
        )
        ready.sort(key=lambda entry: (entry["original_time"], entry["sequence"], entry["key"]))
        for position, entry in enumerate(ready, start=1):
            entry["position"] = position

    for at in sorted(by_time):
        group = by_time[at]
        for switch in sorted(
            group["switches"],
            key=lambda item: (item.get("sequence", 0), item["switch_id"]),
        ):
            bucket = buckets[switch["department"]]
            old_policy = bucket["policy"]
            new_policy = policies[switch["policy_id"]]
            old_batch_id = bucket["batch"]
            new_batch_record = make_batch(new_policy, at)
            new_batch_record["carried"] = len(bucket["active"])
            for key in sorted(
                bucket["active"],
                key=lambda item_key: (
                    items[item_key]["staged"],
                    items[item_key]["sequence"],
                ),
            ):
                item = items[key]
                elapsed = at - item["staged"]
                old_expired = elapsed > old_policy["timeout"]
                new_expired = elapsed > new_policy["timeout"]
                if old_expired and new_expired:
                    change = "EXPIRED_TO_EXPIRED"
                elif old_expired:
                    change = "EXPIRED_TO_KEPT"
                elif new_expired:
                    change = "KEPT_TO_EXPIRED"
                else:
                    change = "KEPT_TO_KEPT"
                switch_changes.append(
                    {
                        "switch_id": switch["switch_id"],
                        "key": key,
                        "change": change,
                    }
                )
            for item in bucket["active"].values():
                bump(old_batch_id, -1)
                item["batch"] = new_batch_record["batch_id"]
                item["policy"] = new_policy["policy_id"]
                item["timeout"] = new_policy["timeout"]
                item["deadline"] = item["staged"] + new_policy["timeout"]
                bump(new_batch_record["batch_id"], 1)
            bucket["policy"] = new_policy
            bucket["batch"] = new_batch_record["batch_id"]
            if new_policy["mode"] == "ACTIVE_ONLY":
                for key in bucket["evicted"]:
                    items[key]["retained"] = False
            while len(bucket["active"]) > new_policy["limit"]:
                victim = min(
                    bucket["active"].values(),
                    key=lambda item: priority(item, new_policy["priority"]),
                )
                cap_evict(bucket, victim, at)

        for department in sorted(buckets):
            bucket = buckets[department]
            for key in sorted(
                list(bucket["active"]),
                key=lambda item_key: (
                    items[item_key]["deadline"],
                    items[item_key]["staged"],
                ),
            ):
                item = items[key]
                elapsed = at - item["staged"]
                if elapsed > item["timeout"]:
                    timeout_evict(bucket, item, at)
                elif elapsed == item["timeout"]:
                    boundaries.append(
                        {
                            "at": at,
                            "key": key,
                            "verdict": "KEPT_AT_EXACT_BOUNDARY",
                        }
                    )

        for event in sorted(
            group["messages"],
            key=lambda item: (item["sequence"], item["event_id"]),
        ):
            if event["kind"] == "APPLICATION":
                key = event.get("message_key") or event["application_no"]
                if event["reservation_present"]:
                    add_ready(event, "RESERVATION_PRESENT_AT_ARRIVAL", at)
                    decision("PUBLISHED_IMMEDIATE", at, key)
                    continue
                bucket = buckets[event["department"]]
                policy = bucket["policy"]
                batch_id = bucket["batch"]
                item = {
                    "key": key,
                    "application_no": event["application_no"],
                    "department": event["department"],
                    "original_time": event["logical_time"],
                    "sequence": event["sequence"],
                    "staged": at,
                    "slot": None,
                    "batch": batch_id,
                    "policy": policy["policy_id"],
                    "timeout": policy["timeout"],
                    "deadline": at + policy["timeout"],
                    "status": "PENDING",
                    "retained": False,
                }
                items[key] = item
                batches[batch_id]["assigned"] += 1
                current = occupancy(bucket)
                if current + 1 > policy["limit"]:
                    if policy["mode"] == "INCLUDE_EVICTED":
                        cap_evict(bucket, item, at)
                        continue
                    victim = min(
                        list(bucket["active"].values()) + [item],
                        key=lambda candidate: priority(
                            candidate, policy["priority"]
                        ),
                    )
                    if victim is item:
                        cap_evict(bucket, item, at)
                        continue
                    cap_evict(bucket, victim, at)
                slot = slot_for(bucket)
                if slot is None:
                    cap_evict(bucket, item, at)
                    continue
                item["slot"] = slot
                item["status"] = "STAGED"
                bucket["active"][key] = item
                bump(batch_id, 1)
                decision("STAGED", at, key)
                continue

            key = event["message_key"]
            owner = None
            for department in sorted(buckets):
                if key in buckets[department]["active"]:
                    owner = buckets[department]
                    break
            before = [
                (entry["position"], entry["key"]) for entry in ready
            ]
            if owner is None:
                fills.append(
                    {
                        "at": at,
                        "key": key,
                        "matched": False,
                        "unchanged": before
                        == [(entry["position"], entry["key"]) for entry in ready],
                    }
                )
                decision("COMPLETION_UNMATCHED", at, key)
                continue
            item = owner["active"].pop(key)
            item["status"] = "PROMOTED"
            item["retained"] = False
            bump(item["batch"], -1)
            batches[item["batch"]]["promoted"] += 1
            add_ready(event, "RESERVATION_COMPLETED", at, item)
            fills.append({"at": at, "key": key, "matched": True})
            decision("PROMOTED", at, key)

    outcomes: dict[str, str] = {}
    for key, item in items.items():
        outcomes[key] = item["status"]
    for entry in ready:
        if entry["reason"] == "RESERVATION_PRESENT_AT_ARRIVAL":
            outcomes[entry["key"]] = "PUBLISHED_IMMEDIATE"
    return {
        "outcomes": outcomes,
        "publication_keys": [entry["key"] for entry in ready],
        "publication_positions": [entry["position"] for entry in ready],
        "boundaries": boundaries,
        "switch_changes": switch_changes,
        "batches": batches,
        "fills": fills,
        "decisions": decisions,
        "slots": {key: item["slot"] for key, item in items.items()},
    }
