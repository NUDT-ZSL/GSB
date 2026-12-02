from __future__ import annotations

from typing import Any


def allocate_members(
    members: dict[str, dict[str, Any]],
    devices: dict[str, dict[str, Any]],
) -> tuple[dict[str, str], list[str]]:
    candidates = sorted(
        (
            member
            for member in members.values()
            if member["status"] in {"assigned", "waiting"}
        ),
        key=lambda item: (-int(item["gpu_quota_mb"]), item["member_id"]),
    )
    remaining = {
        device_id: int(device["gpu_capacity_mb"])
        for device_id, device in devices.items()
        if bool(device["online"])
    }
    assignments: dict[str, str] = {}
    waiting: list[str] = []

    for member in candidates:
        member_type = member["instrument_type"]
        quota = int(member["gpu_quota_mb"])
        compatible = [
            (remaining[device_id], device_id)
            for device_id, device in devices.items()
            if device_id in remaining
            and device["instrument_type"] == member_type
            and remaining[device_id] >= quota
        ]
        if not compatible:
            waiting.append(member["member_id"])
            continue
        leftover, device_id = min(compatible, key=lambda item: (item[0] - quota, item[1]))
        assignments[member["member_id"]] = device_id
        remaining[device_id] = leftover - quota

    for member in members.values():
        if member["status"] == "failed":
            member["device_id"] = None

    for member_id, device_id in assignments.items():
        members[member_id]["status"] = "assigned"
        members[member_id]["device_id"] = device_id
    for member_id in waiting:
        members[member_id]["status"] = "waiting"
        members[member_id]["device_id"] = None
    return assignments, sorted(waiting)


def device_usage(
    members: dict[str, dict[str, Any]],
    devices: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    usage: list[dict[str, Any]] = []
    for device_id, device in sorted(devices.items()):
        mounted = [
            member
            for member in members.values()
            if member["status"] == "assigned" and member["device_id"] == device_id
        ]
        used = sum(int(member["gpu_quota_mb"]) for member in mounted)
        capacity = int(device["gpu_capacity_mb"])
        usage.append(
            {
                "device_id": device_id,
                "instrument_type": device["instrument_type"],
                "online": bool(device["online"]),
                "gpu_capacity_mb": capacity,
                "used_quota_mb": used,
                "remaining_quota_mb": capacity - used,
                "member_ids": sorted(member["member_id"] for member in mounted),
            }
        )
    return usage


def assert_quota_safe(
    members: dict[str, dict[str, Any]],
    devices: dict[str, dict[str, Any]],
) -> None:
    for member in members.values():
        if member["status"] == "assigned":
            device = devices.get(member["device_id"])
            if device is None:
                raise ValueError(f"assigned member {member['member_id']} has no device")
            if not bool(device["online"]):
                raise ValueError(f"assigned member {member['member_id']} is on an offline device")
            if device["instrument_type"] != member["instrument_type"]:
                raise ValueError(f"assigned member {member['member_id']} has a type mismatch")
        elif member["status"] == "waiting":
            if member["device_id"] is not None:
                raise ValueError(f"waiting member {member['member_id']} has a device")
        elif member["status"] == "failed":
            if member["device_id"] is not None:
                raise ValueError(f"failed member {member['member_id']} has a device")
        else:
            raise ValueError(f"member {member['member_id']} has an invalid status")

    for device_id, device in devices.items():
        if not bool(device["online"]):
            continue
        used = sum(
            int(member["gpu_quota_mb"])
            for member in members.values()
            if member["status"] == "assigned" and member["device_id"] == device_id
        )
        if used > int(device["gpu_capacity_mb"]):
            raise ValueError(f"device {device_id} quota exceeded: {used}")

