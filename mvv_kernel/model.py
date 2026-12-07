"""Core data types shared by the kernel.

The schedule position is the authoritative ordering of individual operations.
A transaction timestamp is the submission timestamp used for version labels,
audit output, and rollback priority. Keeping the two concepts separate is what
allows the kernel to represent interleavings where a transaction that submitted
later wrote an object before an earlier transaction read it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Iterable, Mapping


class Role(IntEnum):
    """Approval roles ordered from least to most important."""

    RECORDER = 1
    PROJECT_MANAGER = 2
    FINANCE_APPROVER = 3
    PROJECT_APPROVER = 4
    DATA_ADMIN = 5
    CHIEF_APPROVER = 6


ROLE_ALIASES: dict[str, str] = {
    "RECORDER": "RECORDER",
    "成果录入员": "RECORDER",
    "PROJECT_MANAGER": "PROJECT_MANAGER",
    "项目管理员": "PROJECT_MANAGER",
    "FINANCE_APPROVER": "FINANCE_APPROVER",
    "经费审批员": "FINANCE_APPROVER",
    "PROJECT_APPROVER": "PROJECT_APPROVER",
    "项目审批员": "PROJECT_APPROVER",
    "DATA_ADMIN": "DATA_ADMIN",
    "数据管理员": "DATA_ADMIN",
    "CHIEF_APPROVER": "CHIEF_APPROVER",
    "主管审批员": "CHIEF_APPROVER",
}


def normalize_role(role: str | int | Role) -> Role:
    if isinstance(role, Role):
        return role
    if isinstance(role, int):
        try:
            return Role(role)
        except ValueError as exc:
            raise ValueError(f"unknown role level: {role}") from exc
    text = str(role).strip()
    canonical = ROLE_ALIASES.get(text, ROLE_ALIASES.get(text.upper(), text.upper()))
    try:
        return Role[canonical]
    except KeyError as exc:
        raise ValueError(f"unknown approval role: {role!r}") from exc


def infer_object_type(object_key: str) -> str:
    key = object_key.upper()
    if key.startswith(("APP", "APPLICATION", "PROJECT")):
        return "APPLICATION"
    if key.startswith(("BUD", "BUDGET", "SUBJECT")):
        return "BUDGET_SUBJECT"
    if key.startswith(("OUT", "OUTPUT", "RESULT", "ACHIEVEMENT")):
        return "OUTPUT_RECORD"
    return "OTHER"


@dataclass(frozen=True, slots=True)
class Operation:
    tx_id: str
    timestamp: int
    role: str
    application_id: str
    op_type: str
    object_key: str
    tx_op_index: int
    schedule_index: int
    object_type: str
    value: Any = None

    def to_dict(self) -> dict[str, Any]:
        result = {
            "schedule_index": self.schedule_index,
            "tx_op_index": self.tx_op_index,
            "tx_id": self.tx_id,
            "timestamp": self.timestamp,
            "role": self.role,
            "application_id": self.application_id,
            "type": self.op_type,
            "object_key": self.object_key,
            "object_type": self.object_type,
        }
        if self.value is not None:
            result["value"] = self.value
        return result


@dataclass(frozen=True, slots=True)
class Transaction:
    tx_id: str
    timestamp: int
    role: str
    application_id: str
    operations: tuple[Operation, ...]

    @property
    def role_level(self) -> int:
        return int(normalize_role(self.role))

    @property
    def operation_count(self) -> int:
        return len(self.operations)

    def _ordered_unique(self, op_type: str) -> tuple[str, ...]:
        seen: set[str] = set()
        ordered: list[str] = []
        for operation in self.operations:
            if operation.op_type == op_type and operation.object_key not in seen:
                ordered.append(operation.object_key)
                seen.add(operation.object_key)
        return tuple(ordered)

    @property
    def read_set(self) -> tuple[str, ...]:
        return self._ordered_unique("READ")

    @property
    def write_set(self) -> tuple[str, ...]:
        return self._ordered_unique("WRITE")

    @property
    def accessed_set(self) -> tuple[str, ...]:
        seen: set[str] = set()
        ordered: list[str] = []
        for operation in self.operations:
            if operation.object_key not in seen:
                seen.add(operation.object_key)
                ordered.append(operation.object_key)
        return tuple(ordered)

    def merged_accesses(self) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for operation in self.operations:
            entry = merged.setdefault(
                operation.object_key,
                {
                    "object_key": operation.object_key,
                    "object_type": operation.object_type,
                    "first_access_op_index": operation.tx_op_index,
                    "first_access_type": operation.op_type,
                    "read_op_indices": [],
                    "write_op_indices": [],
                },
            )
            target = "read_op_indices" if operation.op_type == "READ" else "write_op_indices"
            entry[target].append(operation.tx_op_index)
        return list(merged.values())

    def to_normalized_dict(self) -> dict[str, Any]:
        return {
            "tx_id": self.tx_id,
            "timestamp": self.timestamp,
            "role": self.role,
            "role_level": self.role_level,
            "application_id": self.application_id,
            "operation_count": self.operation_count,
            "read_count": sum(op.op_type == "READ" for op in self.operations),
            "write_count": sum(op.op_type == "WRITE" for op in self.operations),
            "read_set": list(self.read_set),
            "write_set": list(self.write_set),
            "access_order": list(self.accessed_set),
            "merged_accesses": self.merged_accesses(),
            "operations": [operation.to_dict() for operation in self.operations],
        }


@dataclass(frozen=True, slots=True)
class Schedule:
    schedule_id: str
    transactions: tuple[Transaction, ...]
    operation_order: tuple[Operation, ...]
    seed: int | None = None
    scenario: str | None = None
    notes: tuple[str, ...] = ()

    @property
    def tx_by_id(self) -> dict[str, Transaction]:
        return {transaction.tx_id: transaction for transaction in self.transactions}

    @property
    def application_ids(self) -> tuple[str, ...]:
        return tuple(sorted({tx.application_id for tx in self.transactions}))


@dataclass(frozen=True, slots=True)
class Sample:
    schedule: Schedule
    truth: Mapping[str, Any]
    definition: Mapping[str, Any] = field(default_factory=dict)


def canonical_order(transactions: Iterable[Transaction]) -> tuple[Transaction, ...]:
    return tuple(sorted(transactions, key=lambda tx: (tx.timestamp, tx.tx_id)))
