from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

from .errors import InputError
from .jsonio import canonical_sha256


EVENT_TYPES = {
    "report",
    "borrow_apply",
    "borrow_return",
    "recovery",
    "settle",
}


def require_int(
    value: Any,
    field_name: str,
    *,
    minimum: int | None = None,
) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InputError(f"{field_name} must be an integer")
    if minimum is not None and value < minimum:
        raise InputError(f"{field_name} must be >= {minimum}")
    return value


def require_text(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value:
        raise InputError(f"{field_name} must be a non-empty string")
    return value


@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    base_quota: int
    borrow_limit: int
    guarantee_min: int
    order: int


@dataclass(frozen=True)
class Cycle:
    cycle_id: str
    start_at: int
    end_at: int
    order: int


@dataclass(frozen=True)
class DeviceGroup:
    group_id: str
    tenant_id: str
    channel_id: str
    channel_capacity: int
    unit_name: str
    units_per_message: int
    order: int


@dataclass(frozen=True)
class Event:
    input_order: int
    event_seq: int | str
    at: int
    event_type: str
    cycle_id: str
    raw: dict[str, Any] = field(repr=False)


@dataclass
class Scenario:
    scenario_id: str
    max_lease: int
    tenants: dict[str, Tenant]
    tenant_order: list[str]
    cycles: list[Cycle]
    cycle_by_id: dict[str, Cycle]
    device_groups: dict[str, DeviceGroup]
    group_order: list[str]
    events: list[Event]
    raw: dict[str, Any]
    input_sha256: str

    def tenant_for_cycle(self, tenant_id: str, cycle_id: str) -> Tenant:
        if tenant_id not in self.tenants:
            raise InputError(f"unknown tenant: {tenant_id}")
        if cycle_id not in self.cycle_by_id:
            raise InputError(f"unknown cycle: {cycle_id}")
        return self.tenants[tenant_id]

    def cycle_for_event(self, event: Event) -> Cycle:
        return self.cycle_by_id[event.cycle_id]


def _parse_tenant(value: Any, order: int) -> Tenant:
    if not isinstance(value, dict):
        raise InputError("tenant entries must be objects")
    tenant_id = require_text(value.get("tenant_id"), "tenant.tenant_id")
    base_quota = require_int(
        value.get("base_quota"), f"tenant[{tenant_id}].base_quota", minimum=0
    )
    borrow_limit = require_int(
        value.get("borrow_limit"),
        f"tenant[{tenant_id}].borrow_limit",
        minimum=0,
    )
    guarantee_min = require_int(
        value.get("guarantee_min"),
        f"tenant[{tenant_id}].guarantee_min",
        minimum=0,
    )
    return Tenant(
        tenant_id=tenant_id,
        base_quota=base_quota,
        borrow_limit=borrow_limit,
        guarantee_min=guarantee_min,
        order=order,
    )


def _parse_cycle(value: Any, order: int) -> Cycle:
    if not isinstance(value, dict):
        raise InputError("cycle entries must be objects")
    cycle_id = require_text(value.get("cycle_id"), "cycle.cycle_id")
    start_at = require_int(
        value.get("start_at"), f"cycle[{cycle_id}].start_at", minimum=0
    )
    end_at = require_int(value.get("end_at"), f"cycle[{cycle_id}].end_at")
    if end_at <= start_at:
        raise InputError(f"cycle[{cycle_id}] must end after it starts")
    return Cycle(
        cycle_id=cycle_id,
        start_at=start_at,
        end_at=end_at,
        order=order,
    )


def _parse_device_group(
    value: Any,
    order: int,
    tenants: dict[str, Tenant],
) -> DeviceGroup:
    if not isinstance(value, dict):
        raise InputError("device_groups entries must be objects")
    group_id = require_text(value.get("group_id"), "device_group.group_id")
    tenant_id = require_text(
        value.get("tenant_id"), f"device_group[{group_id}].tenant_id"
    )
    if tenant_id not in tenants:
        raise InputError(f"device_group[{group_id}] references unknown tenant")
    channel_id = require_text(
        value.get("channel_id"), f"device_group[{group_id}].channel_id"
    )
    channel_capacity = require_int(
        value.get("channel_capacity", 0),
        f"device_group[{group_id}].channel_capacity",
        minimum=0,
    )
    unit = value.get("unit")
    if not isinstance(unit, dict):
        raise InputError(f"device_group[{group_id}].unit must be an object")
    unit_name = require_text(unit.get("name"), f"device_group[{group_id}].unit.name")
    units_per_message = require_int(
        unit.get("units_per_message"),
        f"device_group[{group_id}].unit.units_per_message",
        minimum=1,
    )
    return DeviceGroup(
        group_id=group_id,
        tenant_id=tenant_id,
        channel_id=channel_id,
        channel_capacity=channel_capacity,
        unit_name=unit_name,
        units_per_message=units_per_message,
        order=order,
    )


def _resolve_cycle(
    raw_event: dict[str, Any],
    at: int,
    event_type: str,
    cycles: list[Cycle],
    cycle_by_id: dict[str, Cycle],
) -> str:
    explicit = raw_event.get("cycle_id")
    if explicit is not None:
        cycle_id = require_text(explicit, "event.cycle_id")
        if cycle_id not in cycle_by_id:
            raise InputError(f"event references unknown cycle: {cycle_id}")
        cycle = cycle_by_id[cycle_id]
        if event_type == "settle":
            if at != cycle.end_at:
                raise InputError(
                    f"settle event must occur at cycle end {cycle.end_at}"
                )
        elif not (cycle.start_at <= at < cycle.end_at):
            raise InputError(
                f"event at {at} is outside explicit cycle {cycle_id}"
            )
        return cycle_id

    if event_type == "settle":
        candidates = [cycle for cycle in cycles if cycle.end_at == at]
        if len(candidates) != 1:
            raise InputError("settle event requires an unambiguous cycle_id")
        return candidates[0].cycle_id

    candidates = [
        cycle for cycle in cycles if cycle.start_at <= at < cycle.end_at
    ]
    if len(candidates) != 1:
        raise InputError(f"event at {at} does not belong to exactly one cycle")
    return candidates[0].cycle_id


def _parse_event(
    value: Any,
    input_order: int,
    tenants: dict[str, Tenant],
    groups: dict[str, DeviceGroup],
    cycles: list[Cycle],
    cycle_by_id: dict[str, Cycle],
) -> Event:
    if not isinstance(value, dict):
        raise InputError("events entries must be objects")
    event_type = require_text(value.get("type"), "event.type")
    if event_type not in EVENT_TYPES:
        raise InputError(f"unsupported event type: {event_type}")
    at = require_int(value.get("at"), f"event[{input_order}].at", minimum=0)
    raw_seq = value.get("seq", input_order)
    event_seq = require_int(raw_seq, f"event[{input_order}].seq", minimum=1)
    cycle_id = _resolve_cycle(value, at, event_type, cycles, cycle_by_id)

    if event_type == "report":
        group_id = require_text(value.get("group_id"), "report.group_id")
        if group_id not in groups:
            raise InputError(f"report references unknown device group: {group_id}")
        require_int(value.get("messages"), "report.messages", minimum=0)
    elif event_type == "borrow_apply":
        lender_id = require_text(value.get("lender_id"), "borrow_apply.lender_id")
        borrower_id = require_text(
            value.get("borrower_id"), "borrow_apply.borrower_id"
        )
        if lender_id not in tenants or borrower_id not in tenants:
            raise InputError("borrow_apply references an unknown tenant")
        amount = require_int(
            value.get("amount"), "borrow_apply.amount", minimum=1
        )
        guarantee_return = require_int(
            value.get("guarantee_return", amount),
            "borrow_apply.guarantee_return",
            minimum=1,
        )
        start_at = require_int(
            value.get("start_at", at), "borrow_apply.start_at", minimum=0
        )
        end_at = require_int(
            value.get("end_at"), "borrow_apply.end_at", minimum=0
        )
        if end_at <= start_at:
            raise InputError("borrow_apply.end_at must be after start_at")
        if start_at < at:
            raise InputError("borrow_apply cannot start before its request")
        require_int(value.get("priority", 0), "borrow_apply.priority")
    elif event_type == "borrow_return":
        require_text(value.get("loan_id"), "borrow_return.loan_id")
        amount = value.get("amount")
        if amount is not None:
            require_int(amount, "borrow_return.amount", minimum=1)
    elif event_type == "recovery":
        lender_id = require_text(value.get("lender_id"), "recovery.lender_id")
        if lender_id not in tenants:
            raise InputError("recovery references an unknown lender")
        amount = value.get("amount")
        if amount is not None:
            require_int(amount, "recovery.amount", minimum=1)
    elif event_type == "settle":
        tenant_id = value.get("tenant_id")
        if tenant_id is not None:
            tenant_id = require_text(tenant_id, "settle.tenant_id")
            if tenant_id not in tenants:
                raise InputError("settle references an unknown tenant")

    return Event(
        input_order=input_order,
        event_seq=event_seq,
        at=at,
        event_type=event_type,
        cycle_id=cycle_id,
        raw=copy.deepcopy(value),
    )


def load_scenario(raw: Any) -> Scenario:
    if not isinstance(raw, dict):
        raise InputError("scenario root must be an object")
    if raw.get("schema_version") != 1:
        raise InputError("only schema_version 1 is supported")
    scenario_id = require_text(raw.get("scenario_id"), "scenario_id")
    max_lease = require_int(raw.get("max_lease"), "max_lease", minimum=1)

    tenant_entries = raw.get("tenants")
    if not isinstance(tenant_entries, list) or not tenant_entries:
        raise InputError("tenants must be a non-empty list")
    tenants: dict[str, Tenant] = {}
    tenant_order: list[str] = []
    for index, entry in enumerate(tenant_entries):
        tenant = _parse_tenant(entry, index)
        if tenant.tenant_id in tenants:
            raise InputError(f"duplicate tenant_id: {tenant.tenant_id}")
        tenants[tenant.tenant_id] = tenant
        tenant_order.append(tenant.tenant_id)

    cycle_entries = raw.get("cycles")
    if not isinstance(cycle_entries, list) or not cycle_entries:
        raise InputError("cycles must be a non-empty list")
    cycles: list[Cycle] = []
    cycle_by_id: dict[str, Cycle] = {}
    for index, entry in enumerate(cycle_entries):
        cycle = _parse_cycle(entry, index)
        if cycle.cycle_id in cycle_by_id:
            raise InputError(f"duplicate cycle_id: {cycle.cycle_id}")
        cycle_by_id[cycle.cycle_id] = cycle
        cycles.append(cycle)
    ordered_cycles = sorted(cycles, key=lambda cycle: (cycle.start_at, cycle.order))
    for previous, current in zip(ordered_cycles, ordered_cycles[1:]):
        if current.start_at < previous.end_at:
            raise InputError(
                f"cycles {previous.cycle_id} and {current.cycle_id} overlap"
            )
    cycles = ordered_cycles

    group_entries = raw.get("device_groups")
    if not isinstance(group_entries, list) or not group_entries:
        raise InputError("device_groups must be a non-empty list")
    groups: dict[str, DeviceGroup] = {}
    group_order: list[str] = []
    for index, entry in enumerate(group_entries):
        group = _parse_device_group(entry, index, tenants)
        if group.group_id in groups:
            raise InputError(f"duplicate group_id: {group.group_id}")
        groups[group.group_id] = group
        group_order.append(group.group_id)

    event_entries = raw.get("events")
    if not isinstance(event_entries, list):
        raise InputError("events must be a list")
    parsed_events = [
        _parse_event(
            entry,
            index,
            tenants,
            groups,
            cycles,
            cycle_by_id,
        )
        for index, entry in enumerate(event_entries)
    ]
    parsed_events.sort(key=lambda event: (event.at, event.input_order))

    return Scenario(
        scenario_id=scenario_id,
        max_lease=max_lease,
        tenants=tenants,
        tenant_order=tenant_order,
        cycles=cycles,
        cycle_by_id=cycle_by_id,
        device_groups=groups,
        group_order=group_order,
        events=parsed_events,
        raw=copy.deepcopy(raw),
        input_sha256=canonical_sha256(raw),
    )
