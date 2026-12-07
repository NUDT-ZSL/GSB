"""Reconstruct per-object multi-version chains from an interleaved schedule."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .model import Operation, Schedule, Transaction


def build_version_chains(
    schedule: Schedule,
    active_tx_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Build version chains and the read bindings used by the dependency graph.

    A version is created at the first WRITE of a (transaction, object) pair.  Repeated
    writes by that transaction are merged into the same version, as required by the
    normalized transaction model.  Visibility is anchored to schedule positions:
    a read binds to the version whose write occurred immediately before that read.
    Timestamp intervals are also exposed for auditing, but schedule intervals are
    authoritative when concurrent operations interleave out of timestamp order.
    """

    active = set(active_tx_ids) if active_tx_ids is not None else set(schedule.tx_by_id)
    operations = [op for op in schedule.operation_order if op.tx_id in active]

    writers_by_object: dict[str, dict[str, dict[str, Any]]] = defaultdict(dict)
    for operation in operations:
        if operation.op_type != "WRITE":
            continue
        writer = writers_by_object[operation.object_key].get(operation.tx_id)
        if writer is None:
            writer = {
                "writer_tx": operation.tx_id,
                "timestamp": operation.timestamp,
                "role": operation.role,
                "application_id": operation.application_id,
                "first_write_schedule_index": operation.schedule_index,
                "first_write_tx_op_index": operation.tx_op_index,
                "write_schedule_indices": [],
                "write_tx_op_indices": [],
                "object_type": operation.object_type,
            }
            writers_by_object[operation.object_key][operation.tx_id] = writer
        writer["write_schedule_indices"].append(operation.schedule_index)
        writer["write_tx_op_indices"].append(operation.tx_op_index)

    chains: dict[str, dict[str, Any]] = {}
    for object_key in sorted(writers_by_object):
        writers = sorted(
            writers_by_object[object_key].values(),
            key=lambda item: (item["first_write_schedule_index"], item["timestamp"], item["writer_tx"]),
        )
        versions: list[dict[str, Any]] = []
        for version_no, writer in enumerate(writers, start=1):
            next_writer = writers[version_no] if version_no < len(writers) else None
            versions.append(
                {
                    "version_no": version_no,
                    "writer_tx": writer["writer_tx"],
                    "timestamp": writer["timestamp"],
                    "role": writer["role"],
                    "application_id": writer["application_id"],
                    "object_type": writer["object_type"],
                    "first_write_schedule_index": writer["first_write_schedule_index"],
                    "first_write_tx_op_index": writer["first_write_tx_op_index"],
                    "write_schedule_indices": writer["write_schedule_indices"],
                    "write_tx_op_indices": writer["write_tx_op_indices"],
                    "write_op_count": len(writer["write_schedule_indices"]),
                    "visible_interval": {
                        "schedule": {
                            "from_inclusive": writer["first_write_schedule_index"],
                            "to_exclusive": (
                                next_writer["first_write_schedule_index"] if next_writer else None
                            ),
                        },
                        "timestamp_label": {
                            "from_inclusive": writer["timestamp"],
                            "to_exclusive": next_writer["timestamp"] if next_writer else None,
                        },
                    },
                    "visible_from": f"{writer['timestamp']}@{writer['writer_tx']}",
                    "visible_until": (
                        f"{next_writer['timestamp']}@{next_writer['writer_tx']}" if next_writer else None
                    ),
                }
            )
        timestamp_order = sorted(
            versions,
            key=lambda version: (version["timestamp"], version["writer_tx"]),
        )
        chains[object_key] = {
            "object_key": object_key,
            "object_type": versions[0]["object_type"],
            "versions": versions,
            "timestamp_ordered_version_nos": [version["version_no"] for version in timestamp_order],
        }

    first_reads: dict[tuple[str, str], Operation] = {}
    for operation in operations:
        if operation.op_type != "READ":
            continue
        first_reads.setdefault((operation.tx_id, operation.object_key), operation)

    visibility_rows: list[dict[str, Any]] = []
    read_bindings: dict[tuple[str, str], dict[str, Any]] = {}
    for (tx_id, object_key), read_op in sorted(
        first_reads.items(),
        key=lambda item: (item[0][0], item[0][1], item[1].schedule_index),
    ):
        chain = chains.get(object_key)
        visible_version: dict[str, Any] | None = None
        if chain is not None:
            for version in chain["versions"]:
                if version["first_write_schedule_index"] <= read_op.schedule_index:
                    visible_version = version
                else:
                    break
        if visible_version is None:
            binding = {
                "object_key": object_key,
                "object_type": read_op.object_type,
                "tx_id": tx_id,
                "timestamp": read_op.timestamp,
                "role": read_op.role,
                "first_read_schedule_index": read_op.schedule_index,
                "first_read_tx_op_index": read_op.tx_op_index,
                "version_no": 0,
                "writer_tx": None,
                "writer_timestamp": None,
                "base_version": True,
                "visible_interval": {
                    "schedule": {"from_inclusive": None, "to_exclusive": (
                        chain["versions"][0]["first_write_schedule_index"] if chain else None
                    )},
                    "timestamp_label": {"from_inclusive": None, "to_exclusive": (
                        chain["versions"][0]["timestamp"] if chain else None
                    )},
                },
            }
        else:
            binding = {
                "object_key": object_key,
                "object_type": read_op.object_type,
                "tx_id": tx_id,
                "timestamp": read_op.timestamp,
                "role": read_op.role,
                "first_read_schedule_index": read_op.schedule_index,
                "first_read_tx_op_index": read_op.tx_op_index,
                "version_no": visible_version["version_no"],
                "writer_tx": visible_version["writer_tx"],
                "writer_timestamp": visible_version["timestamp"],
                "base_version": False,
                "visible_interval": visible_version["visible_interval"],
            }
        visibility_rows.append(binding)
        read_bindings[(tx_id, object_key)] = binding

    return {
        "version_chains": chains,
        "visibility_table": visibility_rows,
        "read_bindings": read_bindings,
    }


def visible_version_at_timestamp(
    chain: dict[str, Any],
    timestamp: int,
) -> int:
    """Return a deterministic timestamp-oriented lookup for audit inspection.

    The dependency graph uses actual first-read schedule positions.  This helper
    answers the separate question "which chain version has the greatest write
    timestamp not after the supplied timestamp?" and is useful when replaying
    historical evidence.
    """

    visible = 0
    for version in sorted(chain["versions"], key=lambda item: (item["timestamp"], item["writer_tx"])):
        if version["timestamp"] <= timestamp:
            visible = version["version_no"]
        else:
            break
    return visible
