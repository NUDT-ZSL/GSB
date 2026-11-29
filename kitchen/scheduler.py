from __future__ import annotations

import copy
from typing import Any, Iterable


class SchedulingError(RuntimeError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


def order_sort_key(order: dict[str, Any]) -> tuple[Any, ...]:
    return (
        -int(order["priority"]),
        int(order["promised_at"]),
        int(order["placed_at"]),
        str(order["order_id"]),
    )


def chunk_quantities(quantity: int, capacity: int, work_units: int) -> list[int]:
    """Split portions into batches that occupy at most one nominal production slot."""

    portions_per_slot = max(1, capacity // work_units)
    chunks: list[int] = []
    remaining = quantity
    while remaining > 0:
        chunk = min(portions_per_slot, remaining)
        chunks.append(chunk)
        remaining -= chunk
    return chunks


def chunk_duration(quantity: int, capacity: int, work_units: int) -> int:
    return max(1, (quantity * work_units + capacity - 1) // capacity)


def _timeline_entry(batch: dict[str, Any]) -> dict[str, Any]:
    return {
        "batch_id": batch["batch_id"],
        "order_id": batch["order_id"],
        "dish_id": batch["dish_id"],
        "start": batch["start"],
        "end": batch["end"],
        "duration": batch["duration"],
    }


def build_timelines(
    batches: Iterable[dict[str, Any]],
    station_ids: Iterable[str],
) -> dict[str, list[dict[str, Any]]]:
    timelines: dict[str, list[dict[str, Any]]] = {station_id: [] for station_id in station_ids}
    for batch in sorted(
        batches,
        key=lambda item: (
            int(item["start"]),
            int(item.get("dispatch_seq", 0)),
            str(item["batch_id"]),
        ),
    ):
        timelines.setdefault(batch["station_id"], []).append(_timeline_entry(batch))
    return timelines


def schedule_order_batches(
    *,
    dataset: dict[str, Any],
    station_status: dict[str, str],
    preserved_batches: list[dict[str, Any]],
    orders_to_schedule: list[dict[str, Any]],
    dispatch_seq_start: int,
    allow_blocked: bool = False,
    blocked_orders: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    """Append batches for the selected orders after the preserved station work.

    List scheduling is deliberate: orders are processed in the documented global
    order and every new batch is appended after the current station tail.  This
    makes the schedule a deterministic function of the active order set and
    station status, which is what lets the local and full replans agree.
    """

    dishes = {dish["dish_id"]: dish for dish in dataset["dishes"]}
    stations = {station["station_id"]: station for station in dataset["stations"]}
    station_ids = list(stations)
    timelines = build_timelines(preserved_batches, station_ids)

    preserved_by_order_dish: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for batch in preserved_batches:
        key = (batch["order_id"], batch["dish_id"])
        preserved_by_order_dish.setdefault(key, []).append(batch)

    new_batches: list[dict[str, Any]] = []
    dispatch_seq = dispatch_seq_start

    for order in sorted(orders_to_schedule, key=order_sort_key):
        order_id = order["order_id"]
        missing: list[dict[str, Any]] = []
        for item in sorted(order["items"], key=lambda entry: entry["dish_id"]):
            dish_id = item["dish_id"]
            already_made = sum(
                int(batch["quantity"])
                for batch in preserved_by_order_dish.get((order_id, dish_id), [])
            )
            if int(item["quantity"]) - already_made <= 0:
                continue
            compatible_available = [
                station_id
                for station_id, station in stations.items()
                if station_status.get(station_id, station["status"]) == "available"
                and dish_id in station["dishes"]
            ]
            if not compatible_available:
                missing.append(
                    {
                        "dish_id": dish_id,
                        "quantity": int(item["quantity"]) - already_made,
                    }
                )
        if missing:
            if not allow_blocked:
                first = missing[0]
                raise SchedulingError(
                    f"no available station can produce dish '{first['dish_id']}' for order '{order_id}'",
                    {
                        "order_id": order_id,
                        "dish_id": first["dish_id"],
                        "missing_items": missing,
                        "available_stations": [
                            sid
                            for sid, status in station_status.items()
                            if status == "available"
                        ],
                    },
                )
            if blocked_orders is not None:
                blocked_orders.append(
                    {
                        "order_id": order_id,
                        "reason": "no_available_station",
                        "missing_items": missing,
                    }
                )
            continue

        for item in sorted(order["items"], key=lambda entry: entry["dish_id"]):
            dish_id = item["dish_id"]
            dish = dishes[dish_id]
            prior = preserved_by_order_dish.get((order_id, dish_id), [])
            already_made = sum(int(batch["quantity"]) for batch in prior)
            remaining_quantity = int(item["quantity"]) - already_made
            if remaining_quantity <= 0:
                continue

            candidates: list[tuple[int, str, dict[str, Any], list[int]]] = []
            for station_id, station in stations.items():
                if station_status.get(station_id, station["status"]) != "available":
                    continue
                if dish_id not in station["dishes"]:
                    continue
                chunks = chunk_quantities(remaining_quantity, station["capacity"], dish["work_units"])
                total_duration = sum(
                    chunk_duration(chunk, station["capacity"], dish["work_units"]) for chunk in chunks
                )
                timeline = timelines.get(station_id, [])
                free_at = max((entry["end"] for entry in timeline), default=0)
                candidates.append((free_at + total_duration, station_id, station, chunks))

            if not candidates:
                raise SchedulingError(
                    f"no available station can produce dish '{dish_id}' for order '{order_id}'",
                    {
                        "order_id": order_id,
                        "dish_id": dish_id,
                        "quantity": remaining_quantity,
                        "available_stations": [
                            sid
                            for sid, status in station_status.items()
                            if status == "available"
                        ],
                    },
                )

            _, station_id, station, chunks = min(candidates, key=lambda item: (item[0], item[1]))
            timeline = timelines[station_id]
            free_at = max((entry["end"] for entry in timeline), default=0)
            chunk_index = len(prior)

            for chunk in chunks:
                duration = chunk_duration(chunk, station["capacity"], dish["work_units"])
                batch_id = f"{order_id}:{dish_id}:{chunk_index}"
                batch = {
                    "batch_id": batch_id,
                    "order_id": order_id,
                    "dish_id": dish_id,
                    "quantity": chunk,
                    "station_id": station_id,
                    "start": free_at,
                    "end": free_at + duration,
                    "duration": duration,
                    "dispatch_seq": dispatch_seq,
                    "status": "dispatched",
                    "chunk_index": chunk_index,
                    "timeline_before": copy.deepcopy(timeline),
                }
                timeline.append(_timeline_entry(batch))
                new_batches.append(batch)
                free_at += duration
                dispatch_seq += 1
                chunk_index += 1

    return new_batches, timelines


def build_plan(
    *,
    dataset: dict[str, Any],
    station_status: dict[str, str],
    batches: list[dict[str, Any]],
    version: int,
    event_time: int,
    blocked_orders: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    order_rows: list[dict[str, Any]] = []
    batches_by_order: dict[str, list[dict[str, Any]]] = {}
    for batch in batches:
        batches_by_order.setdefault(batch["order_id"], []).append(copy.deepcopy(batch))

    order_lookup = {order["order_id"]: order for order in dataset["orders"]}
    for order in sorted(order_lookup.values(), key=order_sort_key):
        order_batches = sorted(
            batches_by_order.get(order["order_id"], []),
            key=lambda item: (
                int(item["start"]),
                int(item.get("dispatch_seq", 0)),
                str(item["batch_id"]),
            ),
        )
        completion = max((batch["end"] for batch in order_batches), default=None)
        promised_at = int(order["promised_at"])
        delay = max(0, completion - promised_at) if completion is not None else 0
        order_rows.append(
            {
                **copy.deepcopy(order),
                "batches": order_batches,
                "batch_count": len(order_batches),
                "predicted_completion": completion,
                "on_time": completion is not None and completion <= promised_at,
                "delay": delay,
            }
        )

    station_rows: dict[str, dict[str, Any]] = {}
    for station in dataset["stations"]:
        station_id = station["station_id"]
        timeline = build_timelines(
            [batch for batch in batches if batch["station_id"] == station_id],
            [station_id],
        )[station_id]
        busy_slots = sum(entry["duration"] for entry in timeline)
        horizon = max((entry["end"] for entry in timeline), default=0)
        station_rows[station_id] = {
            "station_id": station_id,
            "type": station["type"],
            "capacity": station["capacity"],
            "dishes": list(station["dishes"]),
            "status": station_status.get(station_id, station["status"]),
            "timeline": timeline,
            "busy_slots": busy_slots,
            "horizon": horizon,
            "utilization": round(busy_slots / horizon, 4) if horizon else 0.0,
        }

    makespan = max((batch["end"] for batch in batches), default=0)
    late_orders = [row["order_id"] for row in order_rows if not row["on_time"]]
    blocked = copy.deepcopy(blocked_orders or [])
    return {
        "version": version,
        "event_time": event_time,
        "orders": order_rows,
        "stations": station_rows,
        "summary": {
            "order_count": len(order_rows),
            "batch_count": len(batches),
            "makespan": makespan,
            "late_order_count": len(late_orders),
            "late_orders": late_orders,
            "on_time_order_count": len(order_rows) - len(late_orders),
            "total_quantity": sum(int(batch["quantity"]) for batch in batches),
            "blocked_order_count": len(blocked),
            "blocked_orders": blocked,
        },
        "blocked_orders": blocked,
    }


def build_full_replan(
    *,
    dataset: dict[str, Any],
    station_status: dict[str, str],
    completed_batches: list[dict[str, Any]],
    version: int,
    event_time: int,
) -> dict[str, Any]:
    preserved = [copy.deepcopy(batch) for batch in completed_batches]
    next_seq = max((batch.get("dispatch_seq", 0) for batch in preserved), default=0) + 1
    blocked: list[dict[str, Any]] = []
    new_batches, _ = schedule_order_batches(
        dataset=dataset,
        station_status=station_status,
        preserved_batches=preserved,
        orders_to_schedule=list(dataset["orders"]),
        dispatch_seq_start=next_seq,
        allow_blocked=True,
        blocked_orders=blocked,
    )
    return build_plan(
        dataset=dataset,
        station_status=station_status,
        batches=preserved + new_batches,
        version=version,
        event_time=event_time,
        blocked_orders=blocked,
    )


def plan_batches(plan: dict[str, Any]) -> list[dict[str, Any]]:
    return [batch for order in plan["orders"] for batch in order["batches"]]


def public_batch(batch: dict[str, Any]) -> dict[str, Any]:
    return {
        key: copy.deepcopy(value)
        for key, value in batch.items()
        if key != "timeline_before"
    }


def public_plan(plan: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(plan)
    for order in result["orders"]:
        order["batches"] = [public_batch(batch) for batch in order["batches"]]
    return result


def diff_plans(
    old_plan: dict[str, Any],
    new_plan: dict[str, Any],
) -> dict[str, Any]:
    old_batches = {batch["batch_id"]: batch for batch in plan_batches(old_plan)}
    new_batches = {batch["batch_id"]: batch for batch in plan_batches(new_plan)}
    old_ids = set(old_batches)
    new_ids = set(new_batches)

    added = [public_batch(new_batches[batch_id]) for batch_id in sorted(new_ids - old_ids)]
    deleted = [public_batch(old_batches[batch_id]) for batch_id in sorted(old_ids - new_ids)]
    adjusted: list[dict[str, Any]] = []
    unchanged = 0
    for batch_id in sorted(old_ids & new_ids):
        before = old_batches[batch_id]
        after = new_batches[batch_id]
        comparable_fields = ("dish_id", "quantity", "station_id", "start", "end", "duration")
        if any(before.get(field) != after.get(field) for field in comparable_fields):
            adjusted.append(
                {
                    "batch_id": batch_id,
                    "order_id": after["order_id"],
                    "before": public_batch(before),
                    "after": public_batch(after),
                }
            )
        else:
            unchanged += 1

    return {
        "added_batches": added,
        "deleted_batches": deleted,
        "adjusted_batches": adjusted,
        "counts": {
            "added": len(added),
            "deleted": len(deleted),
            "adjusted": len(adjusted),
            "unchanged": unchanged,
        },
    }


def _order_batch_signature(order_row: dict[str, Any]) -> list[dict[str, Any]]:
    signatures = [
        {
            "batch_id": batch["batch_id"],
            "dish_id": batch["dish_id"],
            "quantity": batch["quantity"],
            "station_id": batch["station_id"],
            "start": batch["start"],
            "end": batch["end"],
            "duration": batch["duration"],
        }
        for batch in order_row["batches"]
    ]
    return sorted(
        signatures,
        key=lambda item: (item["start"], item["station_id"], item["batch_id"]),
    )


def reconcile_plans(
    local_plan: dict[str, Any],
    full_plan: dict[str, Any],
    event_id: str | None = None,
) -> dict[str, Any]:
    local_orders = {order["order_id"]: order for order in local_plan["orders"]}
    full_orders = {order["order_id"]: order for order in full_plan["orders"]}
    order_ids = sorted(set(local_orders) | set(full_orders))
    divergent: list[str] = []
    first_divergence: dict[str, Any] | None = None

    for order_id in order_ids:
        local_order = local_orders.get(order_id)
        full_order = full_orders.get(order_id)
        local_sig = _order_batch_signature(local_order) if local_order else []
        full_sig = _order_batch_signature(full_order) if full_order else []
        same = local_sig == full_sig
        if same:
            continue
        divergent.append(order_id)
        if first_divergence is None:
            if local_order is None:
                reason = "missing_from_local_plan"
            elif full_order is None:
                reason = "missing_from_full_plan"
            else:
                reason = "batch_sequence_or_timing_mismatch"
            first_divergence = {
                "order_id": order_id,
                "reason": reason,
                "local": {
                    "predicted_completion": local_order.get("predicted_completion") if local_order else None,
                    "batches": local_sig,
                },
                "full": {
                    "predicted_completion": full_order.get("predicted_completion") if full_order else None,
                    "batches": full_sig,
                },
            }

    return {
        "event_id": event_id,
        "consistent": not divergent,
        "orders_checked": len(order_ids),
        "divergent_order_count": len(divergent),
        "divergent_orders": divergent,
        "first_divergence": first_divergence,
        "local_summary": local_plan["summary"],
        "full_summary": full_plan["summary"],
    }


def rollback_verification(
    *,
    batches_before: list[dict[str, Any]],
    removed_batches: list[dict[str, Any]],
    station_ids: Iterable[str],
) -> list[dict[str, Any]]:
    """Check that releasing batches restores each station's prior timeline."""

    removed_ids = {batch["batch_id"] for batch in removed_batches}
    removed_by_station: dict[str, list[dict[str, Any]]] = {}
    for batch in removed_batches:
        removed_by_station.setdefault(batch["station_id"], []).append(batch)

    checks: list[dict[str, Any]] = []
    for station_id in sorted(set(station_ids) | set(removed_by_station)):
        removed_here = removed_by_station.get(station_id, [])
        if not removed_here:
            continue
        earliest = min(removed_here, key=lambda batch: (batch["dispatch_seq"], batch["batch_id"]))
        expected_timeline = copy.deepcopy(earliest.get("timeline_before", []))
        actual_timeline = build_timelines(
            [
                batch
                for batch in batches_before
                if batch["station_id"] == station_id and batch["batch_id"] not in removed_ids
            ],
            [station_id],
        )[station_id]

        def normalized(entries: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
            return sorted(
                (entry["start"], entry["end"], entry["batch_id"])
                for entry in entries
            )

        expected = normalized(expected_timeline)
        actual = normalized(actual_timeline)
        checks.append(
            {
                "station_id": station_id,
                "earliest_rolled_back_batch": earliest["batch_id"],
                "released_batch_count": len(removed_here),
                "expected_timeline": expected_timeline,
                "actual_timeline": actual_timeline,
                "slot_fingerprint_expected": expected,
                "slot_fingerprint_actual": actual,
                "match": expected == actual,
            }
        )
    return checks


def station_capacity_assessment(
    *,
    dataset: dict[str, Any],
    station_status: dict[str, str],
    plan: dict[str, Any],
    order: dict[str, Any],
    from_time: int,
) -> list[dict[str, Any]]:
    """Estimate free work capacity of compatible stations up to the promise."""

    dishes = {dish["dish_id"]: dish for dish in dataset["dishes"]}
    horizon = max(int(order["promised_at"]), from_time)
    assessment: list[dict[str, Any]] = []
    for station in dataset["stations"]:
        station_id = station["station_id"]
        status = station_status.get(station_id, station["status"])
        if status != "available":
            continue
        compatible_items = [item for item in order["items"] if item["dish_id"] in station["dishes"]]
        if not compatible_items:
            continue
        required_work = sum(
            int(item["quantity"]) * dishes[item["dish_id"]]["work_units"]
            for item in compatible_items
        )
        timeline = plan["stations"].get(station_id, {}).get("timeline", [])
        occupied_work = 0
        for entry in timeline:
            overlap_start = max(from_time, entry["start"])
            overlap_end = min(horizon, entry["end"])
            if overlap_end > overlap_start:
                occupied_work += (overlap_end - overlap_start) * station["capacity"]
        available_work = max(0, (horizon - from_time) * station["capacity"] - occupied_work)
        utilization = (
            required_work / available_work if available_work > 0 else float("inf") if required_work > 0 else 0.0
        )
        assessment.append(
            {
                "station_id": station_id,
                "type": station["type"],
                "status": status,
                "capacity_per_slot": station["capacity"],
                "horizon": horizon,
                "occupied_work": occupied_work,
                "available_work": available_work,
                "required_work": required_work,
                "utilization": round(utilization, 4) if utilization != float("inf") else "inf",
                "fits": available_work >= required_work,
            }
        )
    assessment.sort(
        key=lambda row: (
            -(row["required_work"] / row["available_work"] if row["available_work"] > 0 else (1e18 if row["required_work"] > 0 else 0)),
            row["station_id"],
        )
    )
    return assessment
