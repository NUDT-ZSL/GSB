from __future__ import annotations

import re
from typing import Any


ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]*$")
STATION_STATUSES = {"available", "maintenance", "failed"}


class ValidationFailure(ValueError):
    """Raised when a whole input batch must be rejected."""

    def __init__(self, summary: dict[str, Any]):
        self.summary = summary
        super().__init__("input validation failed")


def _error(
    scope: str,
    code: str,
    message: str,
    value: Any = None,
) -> dict[str, Any]:
    item: dict[str, Any] = {"scope": scope, "code": code, "message": message}
    if value is not None:
        item["value"] = value
    return item


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_id(value: Any) -> bool:
    return isinstance(value, str) and bool(ID_RE.match(value))


def _list_payload(payload: Any, key: str, errors: list[dict[str, Any]], scope: str) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict) and isinstance(payload.get(key), list):
        return payload[key]
    errors.append(
        _error(
            scope,
            "invalid_payload",
            f"expected a JSON list or an object containing a '{key}' list",
        )
    )
    return []


def infer_dishes_payload(stations_payload: Any, orders_payload: Any) -> dict[str, Any]:
    """Build a minimal dish catalog when only stations and orders are supplied."""

    dish_ids: set[str] = set()
    station_rows = (
        stations_payload.get("stations", [])
        if isinstance(stations_payload, dict)
        else stations_payload
    )
    order_rows = (
        orders_payload.get("orders", []) if isinstance(orders_payload, dict) else orders_payload
    )
    if isinstance(station_rows, list):
        for station in station_rows:
            if not isinstance(station, dict):
                continue
            station_dishes = station.get("dishes", station.get("dish_ids", []))
            if isinstance(station_dishes, list):
                dish_ids.update(
                    dish_id for dish_id in station_dishes if isinstance(dish_id, str)
                )
    if isinstance(order_rows, list):
        for order in order_rows:
            if not isinstance(order, dict):
                continue
            items = order.get("items", order.get("dishes", []))
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, str):
                        dish_ids.add(item)
                    elif isinstance(item, dict):
                        dish_id = item.get("dish_id", item.get("id"))
                        if isinstance(dish_id, str):
                            dish_ids.add(dish_id)
    return {
        "dishes": [
            {"dish_id": dish_id, "name": dish_id, "work_units": 1}
            for dish_id in sorted(dish_ids)
        ]
    }


def _validate_dishes(payload: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]], list[str]]:
    errors: list[dict[str, Any]] = []
    rows = _list_payload(payload, "dishes", errors, "dishes")
    dishes: dict[str, dict[str, Any]] = {}
    order_ids: list[str] = []

    if not rows:
        errors.append(_error("dishes", "empty", "at least one dish is required"))
        return dishes, errors, order_ids

    for index, row in enumerate(rows):
        scope = f"dishes[{index}]"
        if not isinstance(row, dict):
            errors.append(_error(scope, "invalid_type", "dish entry must be an object", row))
            continue
        dish_id = row.get("dish_id")
        if not _is_id(dish_id):
            errors.append(
                _error(
                    f"{scope}.dish_id",
                    "invalid_format",
                    "dish_id must be a non-empty identifier",
                    dish_id,
                )
            )
            dish_id = None
        elif dish_id in dishes:
            errors.append(
                _error(f"{scope}.dish_id", "duplicate_id", f"duplicate dish_id '{dish_id}'", dish_id)
            )
        name = row.get("name", dish_id)
        if not isinstance(name, str) or not name.strip():
            errors.append(
                _error(f"{scope}.name", "invalid_format", "name must be a non-empty string", name)
            )
        work_units = row.get("work_units", 1)
        if not _is_int(work_units) or work_units < 1:
            errors.append(
                _error(
                    f"{scope}.work_units",
                    "invalid_format",
                    "work_units must be a positive integer",
                    work_units,
                )
            )
        if dish_id is not None and dish_id not in dishes and isinstance(name, str) and isinstance(work_units, int):
            dishes[dish_id] = {
                "dish_id": dish_id,
                "name": name.strip(),
                "work_units": work_units,
            }
            order_ids.append(dish_id)

    if not dishes and rows:
        errors.append(_error("dishes", "empty_valid_entries", "no valid dish entries"))

    return dishes, errors, order_ids


def _validate_stations(
    payload: Any,
    dishes: dict[str, dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    rows = _list_payload(payload, "stations", errors, "stations")
    stations: dict[str, dict[str, Any]] = {}

    if not rows:
        errors.append(_error("stations", "empty", "at least one station is required"))
        return stations, errors

    for index, row in enumerate(rows):
        scope = f"stations[{index}]"
        if not isinstance(row, dict):
            errors.append(_error(scope, "invalid_type", "station entry must be an object", row))
            continue

        station_id = row.get("station_id")
        if not _is_id(station_id):
            errors.append(
                _error(
                    f"{scope}.station_id",
                    "invalid_format",
                    "station_id must be a non-empty identifier",
                    station_id,
                )
            )
            station_id = None
        elif station_id in stations:
            errors.append(
                _error(
                    f"{scope}.station_id",
                    "duplicate_id",
                    f"duplicate station_id '{station_id}'",
                    station_id,
                )
            )

        station_type = row.get("type")
        if not isinstance(station_type, str) or not station_type.strip():
            errors.append(
                _error(
                    f"{scope}.type",
                    "invalid_format",
                    "type must be a non-empty string",
                    station_type,
                )
            )

        capacity = row.get("capacity")
        if not _is_int(capacity) or capacity < 1:
            errors.append(
                _error(
                    f"{scope}.capacity",
                    "invalid_format",
                    "capacity must be a positive integer (work units per time slot)",
                    capacity,
                )
            )

        status = row.get("status")
        if status not in STATION_STATUSES:
            errors.append(
                _error(
                    f"{scope}.status",
                    "invalid_format",
                    f"status must be one of {sorted(STATION_STATUSES)}",
                    status,
                )
            )

        dish_ids = row.get("dishes", row.get("dish_ids"))
        valid_dish_ids: list[str] = []
        if not isinstance(dish_ids, list) or not dish_ids:
            errors.append(
                _error(
                    f"{scope}.dishes",
                    "invalid_format",
                    "dishes must be a non-empty list of dish ids",
                    dish_ids,
                )
            )
        else:
            seen: set[str] = set()
            for dish_index, dish_id in enumerate(dish_ids):
                dish_scope = f"{scope}.dishes[{dish_index}]"
                if not _is_id(dish_id):
                    errors.append(
                        _error(
                            dish_scope,
                            "invalid_format",
                            "dish id must be a non-empty identifier",
                            dish_id,
                        )
                    )
                    continue
                if dish_id in seen:
                    errors.append(
                        _error(
                            dish_scope,
                            "duplicate_reference",
                            f"duplicate dish reference '{dish_id}'",
                            dish_id,
                        )
                    )
                    continue
                seen.add(dish_id)
                if dish_id not in dishes:
                    errors.append(
                        _error(
                            dish_scope,
                            "unknown_dish",
                            f"station references unknown dish '{dish_id}'",
                            dish_id,
                        )
                    )
                    continue
                valid_dish_ids.append(dish_id)

        if (
            station_id is not None
            and station_id not in stations
            and isinstance(station_type, str)
            and isinstance(capacity, int)
            and status in STATION_STATUSES
            and valid_dish_ids
        ):
            stations[station_id] = {
                "station_id": station_id,
                "type": station_type.strip(),
                "dishes": valid_dish_ids,
                "capacity": capacity,
                "status": status,
            }

    if not stations and rows:
        errors.append(_error("stations", "empty_valid_entries", "no valid station entries"))

    return stations, errors


def _order_items(raw_order: dict[str, Any], scope: str, errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    raw_items = raw_order.get("items")
    if raw_items is None and "dishes" in raw_order:
        raw_items = raw_order.get("dishes")
    if not isinstance(raw_items, list) or not raw_items:
        errors.append(
            _error(
                f"{scope}.items",
                "invalid_format",
                "items must be a non-empty list",
                raw_items,
            )
        )
        return []

    items: list[dict[str, Any]] = []
    seen_dishes: set[str] = set()
    for item_index, item in enumerate(raw_items):
        item_scope = f"{scope}.items[{item_index}]"
        if isinstance(item, str):
            item = {"dish_id": item, "quantity": 1}
        if not isinstance(item, dict):
            errors.append(_error(item_scope, "invalid_type", "item must be an object", item))
            continue
        dish_id = item.get("dish_id", item.get("id"))
        if not _is_id(dish_id):
            errors.append(
                _error(
                    f"{item_scope}.dish_id",
                    "invalid_format",
                    "dish_id must be a non-empty identifier",
                    dish_id,
                )
            )
            continue
        if dish_id in seen_dishes:
            errors.append(
                _error(
                    f"{item_scope}.dish_id",
                    "duplicate_dish",
                    f"duplicate dish '{dish_id}' in one order",
                    dish_id,
                )
            )
            continue
        seen_dishes.add(dish_id)
        quantity = item.get("quantity", 1)
        if not _is_int(quantity) or quantity < 1:
            errors.append(
                _error(
                    f"{item_scope}.quantity",
                    "invalid_format",
                    "quantity must be a positive integer",
                    quantity,
                )
            )
            continue
        items.append({"dish_id": dish_id, "quantity": quantity})
    return items


def validate_order(
    raw_order: Any,
    scope: str,
    dishes: dict[str, dict[str, Any]],
    stations: dict[str, dict[str, Any]],
    existing_order_ids: set[str] | None = None,
    require_available_station: bool = True,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    if not isinstance(raw_order, dict):
        return None, [_error(scope, "invalid_type", "order must be an object", raw_order)]

    order_id = raw_order.get("order_id")
    if not _is_id(order_id):
        errors.append(
            _error(
                f"{scope}.order_id",
                "invalid_format",
                "order_id must be a non-empty identifier",
                order_id,
            )
        )
        order_id = None
    elif existing_order_ids is not None and order_id in existing_order_ids:
        errors.append(
            _error(f"{scope}.order_id", "duplicate_id", f"order_id '{order_id}' already exists", order_id)
        )

    placed_at = raw_order.get("placed_at")
    if not _is_int(placed_at) or placed_at < 0:
        errors.append(
            _error(
                f"{scope}.placed_at",
                "invalid_format",
                "placed_at must be a non-negative integer time slot",
                placed_at,
            )
        )
        placed_at = None

    priority = raw_order.get("priority")
    if not _is_int(priority) or priority < 0:
        errors.append(
            _error(
                f"{scope}.priority",
                "invalid_format",
                "priority must be a non-negative integer",
                priority,
            )
        )
        priority = None

    promised_at = raw_order.get("promised_at")
    if not _is_int(promised_at) or promised_at < 0:
        errors.append(
            _error(
                f"{scope}.promised_at",
                "invalid_format",
                "promised_at must be a non-negative integer time slot",
                promised_at,
            )
        )
        promised_at = None
    elif placed_at is not None and promised_at < placed_at:
        errors.append(
            _error(
                f"{scope}.promised_at",
                "invalid_range",
                "promised_at must not be earlier than placed_at",
                promised_at,
            )
        )

    items = _order_items(raw_order, scope, errors)
    if "station_id" in raw_order:
        referenced_station = raw_order.get("station_id")
        if not isinstance(referenced_station, str) or referenced_station not in stations:
            errors.append(
                _error(
                    f"{scope}.station_id",
                    "unknown_station",
                    f"order references unknown station '{referenced_station}'",
                    referenced_station,
                )
            )
    for item_index, item in enumerate(items):
        dish_id = item["dish_id"]
        if dish_id not in dishes:
            errors.append(
                _error(
                    f"{scope}.items[{item_index}].dish_id",
                    "unknown_dish",
                    f"order references unknown dish '{dish_id}'",
                    dish_id,
                )
            )
            continue
        compatible = [
            station for station in stations.values() if dish_id in station["dishes"]
        ]
        if not compatible:
            errors.append(
                _error(
                    f"{scope}.items[{item_index}].dish_id",
                    "dish_unservable",
                    f"no station can produce dish '{dish_id}'",
                    dish_id,
                )
            )
        elif require_available_station and not any(
            station["status"] == "available" for station in compatible
        ):
            errors.append(
                _error(
                    f"{scope}.items[{item_index}].dish_id",
                    "no_available_station",
                    f"no currently available station can produce dish '{dish_id}'",
                    dish_id,
                )
            )

    if errors:
        return None, errors
    assert order_id is not None and placed_at is not None and priority is not None and promised_at is not None
    return {
        "order_id": order_id,
        "placed_at": placed_at,
        "priority": priority,
        "promised_at": promised_at,
        "items": items,
    }, []


def validate_dataset(
    dishes_payload: Any,
    stations_payload: Any,
    orders_payload: Any,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Validate and normalize all sample inputs as one atomic batch."""

    if dishes_payload is None:
        dishes_payload = infer_dishes_payload(stations_payload, orders_payload)
    dishes, dish_errors, _ = _validate_dishes(dishes_payload)
    stations, station_errors = _validate_stations(stations_payload, dishes)
    errors = dish_errors + station_errors

    order_rows = _list_payload(orders_payload, "orders", errors, "orders")
    orders: dict[str, dict[str, Any]] = {}
    order_ids: set[str] = set()
    order_item_count = 0

    if not order_rows:
        errors.append(_error("orders", "empty", "at least one order is required"))
    else:
        for index, row in enumerate(order_rows):
            order, order_errors = validate_order(
                row,
                f"orders[{index}]",
                dishes,
                stations,
                existing_order_ids=order_ids,
            )
            errors.extend(order_errors)
            if order is not None:
                orders[order["order_id"]] = order
                order_ids.add(order["order_id"])
                order_item_count += len(order["items"])

    summary: dict[str, Any] = {
        "valid": not errors,
        "counts": {
            "dishes": len(dishes),
            "stations": len(stations),
            "orders": len(orders),
            "order_items": order_item_count,
        },
        "errors": errors,
        "error_count": len(errors),
    }

    if errors:
        return None, summary

    dataset = {
        "dishes": list(dishes.values()),
        "stations": list(stations.values()),
        "orders": list(orders.values()),
    }
    return dataset, summary


def validate_event(
    payload: Any,
    dataset: dict[str, Any] | None,
    current_time: int,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Validate a failure or insertion event without mutating the dataset."""

    errors: list[dict[str, Any]] = []
    if not isinstance(payload, dict):
        return None, [_error("event", "invalid_type", "event must be an object", payload)]

    raw_type = payload.get("type", payload.get("event_type"))
    if raw_type in (
        "station_failure",
        "failure",
        "station_down",
        "station_fault",
        "equipment_failure",
    ):
        kind = "station_failure"
    elif raw_type in (
        "order_insert",
        "insert",
        "order_insertion",
        "insertion",
        "insert_order",
    ):
        kind = "order_insert"
    else:
        errors.append(
            _error(
                "event.type",
                "invalid_format",
                "type must be 'station_failure' or 'order_insert'",
                raw_type,
            )
        )
        kind = ""

    at = payload.get("at", payload.get("event_time", current_time))
    if not _is_int(at) or at < 0:
        errors.append(
            _error("event.at", "invalid_format", "at must be a non-negative integer time slot", at)
        )
        at = current_time

    event_id = payload.get("event_id")
    if event_id is not None and (not isinstance(event_id, str) or not event_id.strip()):
        errors.append(
            _error("event.event_id", "invalid_format", "event_id must be a non-empty string", event_id)
        )
        event_id = None

    if dataset is None:
        errors.append(_error("event", "no_dataset", "load a valid sample before submitting events"))
        return None, errors

    dishes = {dish["dish_id"]: dish for dish in dataset["dishes"]}
    stations = {station["station_id"]: station for station in dataset["stations"]}

    normalized: dict[str, Any] = {
        "event_id": event_id.strip() if isinstance(event_id, str) else None,
        "type": kind,
        "at": at,
    }

    if kind == "station_failure":
        station_id = payload.get("station_id", payload.get("station"))
        if not isinstance(station_id, str) or station_id not in stations:
            errors.append(
                _error(
                    "event.station_id",
                    "unknown_station",
                    f"station '{station_id}' does not exist",
                    station_id,
                )
            )
        else:
            normalized["station_id"] = station_id

    elif kind == "order_insert":
        raw_order = payload.get("order")
        if raw_order is None:
            raw_order = {
                key: payload[key]
                for key in ("order_id", "placed_at", "priority", "promised_at", "items")
                if key in payload
            }
        order, order_errors = validate_order(
            raw_order,
            "event.order",
            dishes,
            stations,
            existing_order_ids={o["order_id"] for o in dataset["orders"]},
            require_available_station=False,
        )
        errors.extend(order_errors)
        if order is not None:
            normalized["order"] = order

    if errors:
        return None, errors
    return normalized, []
