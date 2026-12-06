"""Independent full-replay simulator and trace comparator.

This module intentionally does not import ``haptic_map.engine``.  It reads the
same scenario files and implements a separate, compact event loop so that a
shared implementation mistake is less likely to make both sides agree.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

EPS = 1e-8
CATEGORIES = {"CAPACITY_INSUFFICIENT", "THRESHOLD_TOO_STRICT", "CONFIG_RECLAIMED"}


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def number_equal(left: Any, right: Any) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)) and not isinstance(left, bool) and not isinstance(right, bool):
        return abs(float(left) - float(right)) <= 1e-7
    return left == right


class IndependentReplay:
    def __init__(self, scenario_dir: str | Path) -> None:
        self.root = Path(scenario_dir)
        catalog = load_json(self.root / "model_declarations.json")
        self.config = load_json(self.root / "simulation_config.json")
        self.capacity = float(catalog["service_memory_mib"])
        self.unit = catalog.get("memory_unit", "MiB")
        self.models: dict[str, dict[str, Any]] = {}
        for model in catalog["models"]:
            self.models[model["model_version"]] = model

        self.timeout_s = int(self.config.get("queue_timeout_s", 6))
        self.end_time_s = int(self.config.get("simulation_end_s", 48))
        self.queue_rule = str(
            self.config.get("queue_order_rule", "priority DESC; waited_s DESC; enqueue_sequence ASC")
        )

        self.requests = self._load_requests()
        self.events = self._load_config_events()
        self.arrival_order = {row["request_id"]: index + 1 for index, row in enumerate(self.requests)}

        self.balances = {version: 0.0 for version in self.models}
        self.active: dict[str, dict[str, Any]] = {}
        self.queue: list[dict[str, Any]] = []
        self.decisions: list[dict[str, Any]] = []
        self.ledger: list[dict[str, Any]] = []
        self.ticks: list[dict[str, Any]] = []
        self.config_impacts: list[dict[str, Any]] = []
        self.decision_seq = 0
        self.ledger_seq = 0
        self.queue_seq = 0
        self.peak = 0.0
        self.peak_time = 0

    def _load_requests(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        request_path = self.root / "requests.jsonl"
        for line_number, line in enumerate(request_path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(record, dict):
                continue
            try:
                request_id = str(record["request_id"])
                arrival_raw = record["arrival_time_s"]
                if not isinstance(arrival_raw, int) or isinstance(arrival_raw, bool) or arrival_raw < 0:
                    continue
                arrival_time = arrival_raw
                device_id = str(record["device_id"])
                model_version = str(record["model_version"])
                tile_raw = record["tile_count"]
                if not isinstance(tile_raw, int) or isinstance(tile_raw, bool) or tile_raw <= 0:
                    continue
                tile_count = tile_raw
                priority_raw = record.get("priority", 5)
                if not isinstance(priority_raw, int) or isinstance(priority_raw, bool) or not 1 <= priority_raw <= 10:
                    priority = 5
                else:
                    priority = priority_raw
                memory_unit = record.get("memory_unit", "MiB")
                if memory_unit != "MiB":
                    continue
                for memory_field in ("memory_demand_mib", "memory_demand"):
                    if memory_field in record and record[memory_field] is not None:
                        memory_value = record[memory_field]
                        if (
                            not isinstance(memory_value, (int, float))
                            or isinstance(memory_value, bool)
                            or not math.isfinite(memory_value)
                            or memory_value < 0
                        ):
                            raise ValueError("invalid memory field")
                duration_raw = record.get("inference_duration_s")
                if duration_raw is not None and (
                    not isinstance(duration_raw, int) or isinstance(duration_raw, bool) or duration_raw <= 0
                ):
                    continue
                if not request_id.strip() or not device_id.strip():
                    continue
            except (KeyError, TypeError, ValueError):
                continue
            if model_version not in self.models or tile_count <= 0:
                continue
            rows.append(
                {
                    "request_id": request_id,
                    "line_number": line_number,
                    "arrival_time_s": arrival_time,
                    "device_id": device_id,
                    "model_version": model_version,
                    "tile_count": tile_count,
                    "priority": priority,
                    "duration_s": record.get("inference_duration_s"),
                }
            )
        rows.sort(key=lambda row: (row["arrival_time_s"], row["line_number"]))
        return rows

    def _load_config_events(self) -> list[dict[str, Any]]:
        events = []
        for record in read_jsonl(self.root / "config_events.jsonl"):
            if not isinstance(record, dict):
                continue
            versions = [str(item) for item in record.get("affected_model_versions", [])]
            if any(version not in self.models for version in versions):
                continue
            events.append(
                {
                    "event_id": str(record["event_id"]),
                    "time_s": int(record["time_s"]),
                    "device_id": record.get("device_id"),
                    "affected_model_versions": versions,
                    "reason": str(record.get("reason", "")),
                }
            )
        events.sort(key=lambda event: (event["time_s"], event["event_id"]))
        return events

    def required_mib(self, request: dict[str, Any]) -> float:
        model = self.models[request["model_version"]]
        return float(model["base_memory_mib"] + model["tile_scale_mib_per_tile"] * request["tile_count"])

    def duration_s(self, request: dict[str, Any]) -> int:
        explicit = request.get("duration_s")
        if isinstance(explicit, int) and not isinstance(explicit, bool) and explicit > 0:
            return explicit
        model = self.models[request["model_version"]]
        divisor = max(1, int(model.get("duration_tile_divisor", 16)))
        return int(model.get("duration_base_s", 1)) + max(1, math.ceil(request["tile_count"] / divisor))

    def total(self) -> float:
        return sum(self.balances.values())

    def free(self) -> float:
        return self.capacity - self.total()

    def add_ledger(
        self,
        now: int,
        operation: str,
        model_version: str,
        amount: float,
        request_id: str | None = None,
        event_id: str | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        before_model = self.balances[model_version]
        before_total = self.total()
        if operation == "RESERVE":
            delta = abs(amount)
        elif operation in {"RELEASE_COMPLETION", "RELEASE_CONFIG_RECLAIM"}:
            delta = -abs(amount)
        else:
            delta = 0.0
        after_model = before_model + delta
        if abs(after_model) < EPS:
            after_model = 0.0
        self.balances[model_version] = after_model
        after_total = self.total()
        self.ledger_seq += 1
        entry = {
            "ledger_seq": self.ledger_seq,
            "time_s": now,
            "operation": operation,
            "model_version": model_version,
            "request_id": request_id,
            "config_event_id": event_id,
            "amount_mib": abs(amount),
            "signed_change_mib": delta,
            "balance_before_model_mib": before_model,
            "balance_after_model_mib": after_model,
            "balance_before_total_mib": before_total,
            "balance_after_total_mib": after_total,
            "reason": reason,
        }
        self.ledger.append(entry)
        if after_total > self.peak + EPS:
            self.peak = after_total
            self.peak_time = now
        return entry

    def add_decision(
        self,
        now: int,
        request: dict[str, Any] | None,
        action: str,
        reason_code: str,
        required: float = 0.0,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        self.decision_seq += 1
        event = {
            "decision_seq": self.decision_seq,
            "time_s": now,
            "action": action,
            "reason_code": reason_code,
            "request_id": request["request_id"] if request else None,
            "arrival_order": self.arrival_order.get(request["request_id"]) if request else None,
            "model_version": request["model_version"] if request else None,
            "tile_count": request["tile_count"] if request else None,
            "priority": request["priority"] if request else None,
            "required_memory_mib": required,
            "balance_after_model_mib": self.balances.get(request["model_version"], 0.0) if request else None,
            "balance_after_total_mib": self.total(),
            "free_after_mib": self.free(),
        }
        if extra:
            event.update(extra)
        self.decisions.append(event)
        return event

    def rank_key(self, entry: dict[str, Any], now: int) -> tuple[int, int, int]:
        request = entry["request"]
        return (
            -int(request["priority"]),
            -(now - int(entry["enqueued_at_s"])),
            int(entry["enqueue_sequence"]),
        )

    def complete(self, now: int) -> None:
        due = [item for item in self.active.values() if item["finish_time_s"] <= now]
        due.sort(key=lambda item: (item["finish_time_s"], item["arrival_order"], item["request"]["request_id"]))
        for reservation in due:
            request = reservation["request"]
            self.active.pop(request["request_id"], None)
            ledger = self.add_ledger(
                now,
                "RELEASE_COMPLETION",
                request["model_version"],
                reservation["required_memory_mib"],
                request["request_id"],
                reason="independent replay completion",
            )
            self.add_decision(
                now,
                request,
                "COMPLETE",
                "INFERENCE_COMPLETED",
                reservation["required_memory_mib"],
                {"ledger_seq": ledger["ledger_seq"]},
            )

    def config_change(self, now: int) -> None:
        for event in self.events:
            if event["time_s"] != now:
                continue
            before_total = self.total()
            impact: dict[str, Any] = {
                "event_id": event["event_id"],
                "time_s": now,
                "device_id": event["device_id"],
                "affected_model_versions": event["affected_model_versions"],
                "affected_active_requests": [],
                "reclaimed_queue_requests": [],
                "released_memory_mib": 0.0,
            }

            def matches(request: dict[str, Any]) -> bool:
                return request["model_version"] in event["affected_model_versions"] and (
                    event["device_id"] is None or request["device_id"] == event["device_id"]
                )

            active_matches = [item for item in self.active.values() if matches(item["request"])]
            active_matches.sort(key=lambda item: (item["arrival_order"], item["request"]["request_id"]))
            for reservation in active_matches:
                request = reservation["request"]
                self.active.pop(request["request_id"], None)
                ledger = self.add_ledger(
                    now,
                    "RELEASE_CONFIG_RECLAIM",
                    request["model_version"],
                    reservation["required_memory_mib"],
                    request["request_id"],
                    event["event_id"],
                    reason="independent replay config reclaim",
                )
                impact["affected_active_requests"].append(
                    {"request_id": request["request_id"], "released_memory_mib": reservation["required_memory_mib"]}
                )
                impact["released_memory_mib"] += reservation["required_memory_mib"]
                self.add_decision(
                    now,
                    request,
                    "REJECT_CONFIG_ACTIVE",
                    "CONFIG_CHANGE_RESERVATION_RECLAIM",
                    reservation["required_memory_mib"],
                    {"config_event_id": event["event_id"], "ledger_seq": ledger["ledger_seq"]},
                )

            queue_matches = [entry for entry in self.queue if matches(entry["request"])]
            queue_matches.sort(key=lambda entry: (entry["enqueue_sequence"], entry["request"]["request_id"]))
            for entry in queue_matches:
                request = entry["request"]
                self.queue.remove(entry)
                self.add_ledger(
                    now,
                    "QUEUE_SLOT_RECLAIM",
                    request["model_version"],
                    0.0,
                    request["request_id"],
                    event["event_id"],
                    reason="independent replay queue slot reclaim",
                )
                impact["reclaimed_queue_requests"].append({"request_id": request["request_id"]})
                self.add_decision(
                    now,
                    request,
                    "REJECT_CONFIG_QUEUE",
                    "CONFIG_CHANGE_QUEUE_SLOT_RECLAIM",
                    entry["required_memory_mib"],
                    {"config_event_id": event["event_id"]},
                )

            impact["ledger_before_total_mib"] = before_total
            impact["ledger_after_total_mib"] = self.total()
            self.config_impacts.append(impact)

    def timeout(self, now: int) -> None:
        for entry in list(self.queue):
            waited = now - entry["enqueued_at_s"]
            if waited < self.timeout_s:
                continue
            self.queue.remove(entry)
            request = entry["request"]
            required = entry["required_memory_mib"]
            category = "THRESHOLD_TOO_STRICT" if self.free() + EPS >= required else "CAPACITY_INSUFFICIENT"
            reason = (
                "QUEUE_TIMEOUT_THRESHOLD_POLICY"
                if category == "THRESHOLD_TOO_STRICT"
                else "QUEUE_TIMEOUT_CAPACITY"
            )
            self.add_decision(
                now,
                request,
                "REJECT_TIMEOUT",
                reason,
                required,
                {"timeout_category": category, "waited_s": waited, "threshold_s": self.timeout_s},
            )

    def dispatch(self, now: int) -> None:
        if not self.queue:
            return
        ranked = sorted(self.queue, key=lambda entry: self.rank_key(entry, now))
        ranks = {entry["request"]["request_id"]: index + 1 for index, entry in enumerate(ranked)}
        for entry in ranked:
            if entry not in self.queue:
                continue
            request = entry["request"]
            required = entry["required_memory_mib"]
            if required > self.free() + EPS:
                continue
            self.queue.remove(entry)
            finish = now + self.duration_s(request)
            reservation = {
                "request": request,
                "required_memory_mib": required,
                "admitted_at_s": now,
                "finish_time_s": finish,
                "arrival_order": self.arrival_order[request["request_id"]],
            }
            self.active[request["request_id"]] = reservation
            ledger = self.add_ledger(
                now,
                "RESERVE",
                request["model_version"],
                required,
                request["request_id"],
                reason="independent replay queue promotion",
            )
            self.add_decision(
                now,
                request,
                "PROMOTE_QUEUE",
                "QUEUE_DISPATCH_ADMIT",
                required,
                {
                    "waited_s": now - entry["enqueued_at_s"],
                    "queue_rank": ranks[request["request_id"]],
                    "ledger_seq": ledger["ledger_seq"],
                },
            )

    def arrivals(self, now: int) -> None:
        group = [row for row in self.requests if row["arrival_time_s"] == now]
        for same_time_order, request in enumerate(group, start=1):
            required = self.required_mib(request)
            free_before = self.free()
            request["same_time_order"] = same_time_order
            if required > self.capacity + EPS:
                self.add_decision(
                    now,
                    request,
                    "REJECT_OVERSIZED",
                    "REJECT_REQUEST_EXCEEDS_SERVICE_CAPACITY",
                    required,
                )
            elif required <= free_before + EPS:
                finish = now + self.duration_s(request)
                self.active[request["request_id"]] = {
                    "request": request,
                    "required_memory_mib": required,
                    "admitted_at_s": now,
                    "finish_time_s": finish,
                    "arrival_order": self.arrival_order[request["request_id"]],
                }
                ledger = self.add_ledger(
                    now,
                    "RESERVE",
                    request["model_version"],
                    required,
                    request["request_id"],
                    reason="independent replay arrival admission",
                )
                self.add_decision(
                    now,
                    request,
                    "ADMIT_ARRIVAL",
                    "ADMIT_SUFFICIENT_FREE_MEMORY",
                    required,
                    {"finish_time_s": finish, "ledger_seq": ledger["ledger_seq"]},
                )
            else:
                self.queue_seq += 1
                self.queue.append(
                    {
                        "request": request,
                        "required_memory_mib": required,
                        "enqueued_at_s": now,
                        "enqueue_sequence": self.queue_seq,
                    }
                )
                self.add_decision(
                    now,
                    request,
                    "QUEUE_ARRIVAL",
                    "QUEUE_INSUFFICIENT_FREE_MEMORY",
                    required,
                    {"enqueue_sequence": self.queue_seq, "free_before_mib": free_before},
                )

    def snapshot(self, now: int) -> None:
        ranked = sorted(self.queue, key=lambda entry: self.rank_key(entry, now))
        queue_snapshot = []
        for rank, entry in enumerate(ranked, start=1):
            request = entry["request"]
            queue_snapshot.append(
                {
                    "queue_rank": rank,
                    "request_id": request["request_id"],
                    "device_id": request["device_id"],
                    "model_version": request["model_version"],
                    "tile_count": request["tile_count"],
                    "priority": request["priority"],
                    "required_memory_mib": entry["required_memory_mib"],
                    "enqueued_at_s": entry["enqueued_at_s"],
                    "observed_at_s": now,
                    "waited_s": now - entry["enqueued_at_s"],
                    "enqueue_sequence": entry["enqueue_sequence"],
                }
            )
        active_ids = sorted(self.active.values(), key=lambda item: (item["arrival_order"], item["request"]["request_id"]))
        total = self.total()
        self.ticks.append(
            {
                "time_s": now,
                "model_reserved_mib": dict(self.balances),
                "global_reserved_mib": total,
                "service_capacity_mib": self.capacity,
                "global_free_mib": self.capacity - total,
                "active_request_ids": [item["request"]["request_id"] for item in active_ids],
                "queue_snapshot": queue_snapshot,
            }
        )

    def run(self) -> dict[str, Any]:
        for now in range(0, self.end_time_s + 1):
            self.complete(now)
            self.config_change(now)
            self.timeout(now)
            self.dispatch(now)
            self.arrivals(now)
            self.snapshot(now)
        return {
            "schema_version": "1.0",
            "engine": "haptic_map.replay.IndependentReplay",
            "seed": self.config.get("seed"),
            "memory_unit": self.unit,
            "service_capacity_mib": self.capacity,
            "queue_timeout_s": self.timeout_s,
            "queue_order_rule": self.queue_rule,
            "logical_times": list(range(0, self.end_time_s + 1)),
            "decision_sequence": self.decisions,
            "ledger": self.ledger,
            "ticks": self.ticks,
            "config_impacts": self.config_impacts,
            "peak_global_reserved_mib": self.peak,
            "peak_global_time_s": self.peak_time,
            "final_model_balances_mib": dict(self.balances),
            "final_total_reserved_mib": self.total(),
        }


def simulate_scenario(scenario_dir: str | Path) -> dict[str, Any]:
    return IndependentReplay(scenario_dir).run()


def _make_difference(
    *,
    check: str,
    logical_time_s: int | None,
    request_id: str | None,
    field_path: str,
    main_value: Any,
    replay_value: Any,
) -> dict[str, Any]:
    return {
        "check": check,
        "logical_time_s": logical_time_s,
        "request_id": request_id,
        "field_path": field_path,
        "main_value": main_value,
        "replay_value": replay_value,
        "message": "主程序与独立重放结果不一致",
    }


def compare_traces(main_trace: dict[str, Any], replay_trace: dict[str, Any]) -> dict[str, Any]:
    first_difference: dict[str, Any] | None = None
    compared_ticks = 0
    compared_decisions = 0
    compared_ledger = 0

    def consider(diff: dict[str, Any]) -> None:
        nonlocal first_difference
        if first_difference is None or (diff.get("logical_time_s") is not None and (
            first_difference.get("logical_time_s") is None
            or diff["logical_time_s"] < first_difference["logical_time_s"]
        )):
            first_difference = diff

    main_ticks = main_trace.get("ticks", [])
    replay_ticks = replay_trace.get("ticks", [])
    if len(main_ticks) != len(replay_ticks):
        consider(
            _make_difference(
                check="tick_count",
                logical_time_s=None,
                request_id=None,
                field_path="ticks.length",
                main_value=len(main_ticks),
                replay_value=len(replay_ticks),
            )
        )

    for main_tick, replay_tick in zip(main_ticks, replay_ticks):
        compared_ticks += 1
        now = main_tick.get("time_s")
        if main_tick.get("time_s") != replay_tick.get("time_s"):
            consider(_make_difference(check="tick_time", logical_time_s=now, request_id=None, field_path="time_s", main_value=main_tick.get("time_s"), replay_value=replay_tick.get("time_s")))
            continue
        for field_path in ("service_capacity_mib", "global_reserved_mib", "global_free_mib"):
            if not number_equal(main_tick.get(field_path), replay_tick.get(field_path)):
                consider(_make_difference(check="tick_balance", logical_time_s=now, request_id=None, field_path=f"tick.{field_path}", main_value=main_tick.get(field_path), replay_value=replay_tick.get(field_path)))
        main_models = main_tick.get("model_reserved_mib", {})
        replay_models = replay_tick.get("model_reserved_mib", {})
        for version, main_balance in main_models.items():
            replay_balance = replay_models.get(version)
            if not number_equal(main_balance, replay_balance):
                consider(_make_difference(check="model_ledger", logical_time_s=now, request_id=None, field_path=f"tick.model_reserved_mib.{version}", main_value=main_balance, replay_value=replay_balance))
        if main_tick.get("active_request_ids") != replay_tick.get("active_request_ids"):
            consider(_make_difference(check="active_requests", logical_time_s=now, request_id=None, field_path="tick.active_request_ids", main_value=main_tick.get("active_request_ids"), replay_value=replay_tick.get("active_request_ids")))
        main_queue = [item["request_id"] for item in main_tick.get("queue_snapshot", [])]
        replay_queue = [item["request_id"] for item in replay_tick.get("queue_snapshot", [])]
        if main_queue != replay_queue:
            missing = next((request_id for request_id in main_queue if request_id not in replay_queue), main_queue[0] if main_queue else None)
            consider(_make_difference(check="queue_order", logical_time_s=now, request_id=missing, field_path="tick.queue_snapshot[*].request_id", main_value=main_queue, replay_value=replay_queue))
        for main_item, replay_item in zip(main_tick.get("queue_snapshot", []), replay_tick.get("queue_snapshot", [])):
            for field_path in ("queue_rank", "priority", "required_memory_mib", "enqueued_at_s", "waited_s", "enqueue_sequence"):
                if not number_equal(main_item.get(field_path), replay_item.get(field_path)):
                    consider(_make_difference(check="queue_entry", logical_time_s=now, request_id=main_item.get("request_id"), field_path=f"queue_snapshot.{field_path}", main_value=main_item.get(field_path), replay_value=replay_item.get(field_path)))

    main_decisions = main_trace.get("decision_sequence", [])
    replay_decisions = replay_trace.get("decision_sequence", [])
    if len(main_decisions) != len(replay_decisions):
        consider(_make_difference(check="decision_count", logical_time_s=None, request_id=None, field_path="decision_sequence.length", main_value=len(main_decisions), replay_value=len(replay_decisions)))
    decision_keys = [
        "decision_seq",
        "time_s",
        "action",
        "reason_code",
        "request_id",
        "arrival_order",
        "model_version",
        "tile_count",
        "priority",
        "required_memory_mib",
        "balance_after_model_mib",
        "balance_after_total_mib",
        "free_after_mib",
    ]
    for main_event, replay_event in zip(main_decisions, replay_decisions):
        compared_decisions += 1
        now = main_event.get("time_s")
        request_id = main_event.get("request_id")
        for key in decision_keys:
            if not number_equal(main_event.get(key), replay_event.get(key)):
                consider(_make_difference(check="decision_sequence", logical_time_s=now, request_id=request_id, field_path=f"decision_sequence.{key}", main_value=main_event.get(key), replay_value=replay_event.get(key)))

    main_ledger = main_trace.get("ledger", [])
    replay_ledger = replay_trace.get("ledger", [])
    if len(main_ledger) != len(replay_ledger):
        consider(_make_difference(check="ledger_count", logical_time_s=None, request_id=None, field_path="ledger.length", main_value=len(main_ledger), replay_value=len(replay_ledger)))
    ledger_keys = [
        "ledger_seq",
        "time_s",
        "operation",
        "model_version",
        "request_id",
        "config_event_id",
        "amount_mib",
        "signed_change_mib",
        "balance_after_model_mib",
        "balance_after_total_mib",
    ]
    for main_entry, replay_entry in zip(main_ledger, replay_ledger):
        compared_ledger += 1
        for key in ledger_keys:
            if not number_equal(main_entry.get(key), replay_entry.get(key)):
                consider(_make_difference(check="ledger_entry", logical_time_s=main_entry.get("time_s"), request_id=main_entry.get("request_id"), field_path=f"ledger.{key}", main_value=main_entry.get(key), replay_value=replay_entry.get(key)))

    match = first_difference is None
    return {
        "match": match,
        "comparator": "haptic_map.replay.compare_traces",
        "compared_ticks": compared_ticks,
        "compared_decision_events": compared_decisions,
        "compared_ledger_entries": compared_ledger,
        "first_difference": first_difference,
        "status": "PASS" if match else "FAIL",
        "message": "逐逻辑时刻准入序列、队列顺序、逐版本账本与全量 ledger 全部一致" if match else "发现首个差异，详见 first_difference",
    }


def cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="独立全量重放模拟器与逐时刻核对")
    parser.add_argument("--scenario", required=True, type=Path)
    parser.add_argument("--trace", type=Path, default=None, help="主程序 adjudication_trace.json")
    parser.add_argument("--output", type=Path, default=Path("outputs/replay_comparison.json"))
    parser.add_argument("--replay-trace", type=Path, default=None)
    args = parser.parse_args(argv)

    replay_trace = simulate_scenario(args.scenario)
    replay_trace_path = args.replay_trace or (args.output.parent / "replay_trace.json")
    replay_trace_path.parent.mkdir(parents=True, exist_ok=True)
    replay_trace_path.write_text(json.dumps(replay_trace, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    comparison: dict[str, Any]
    if args.trace is not None and args.trace.exists():
        main_trace = load_json(args.trace)
        comparison = compare_traces(main_trace, replay_trace)
    else:
        comparison = {
            "match": None,
            "status": "REPLAY_ONLY",
            "message": "未提供主轨迹；已写出独立重放轨迹",
            "replay_trace": str(replay_trace_path),
        }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(comparison, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(comparison, ensure_ascii=False, indent=2))
    return 0 if comparison.get("match") is True else 1 if comparison.get("match") is False else 0


if __name__ == "__main__":
    raise SystemExit(cli_main())
