"""Parsers for JSON, JSONL, and pipe-delimited approval operation batches."""

from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from .model import Operation, Schedule, Transaction, infer_object_type, normalize_role


class ParseError(ValueError):
    pass


def _operation_type(value: str) -> str:
    text = str(value).strip().upper()
    if text in {"R", "READ", "GET", "SELECT"}:
        return "READ"
    if text in {"W", "WRITE", "PUT", "UPDATE", "INSERT"}:
        return "WRITE"
    raise ParseError(f"unsupported operation type: {value!r}")


def _schedule_id(transactions: Iterable[Transaction], operation_order: Iterable[Operation]) -> str:
    payload = {
        "transactions": [tx.to_normalized_dict() for tx in sorted(transactions, key=lambda t: t.tx_id)],
        "operation_order": [op.to_dict() for op in operation_order],
    }
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _tx_metadata(raw: Mapping[str, Any], default_role: str = "RECORDER") -> tuple[str, int, str, str]:
    tx_id = str(raw.get("tx_id", raw.get("transaction_id", raw.get("tx", ""))).strip())
    if not tx_id:
        raise ParseError("transaction id is required")
    if "timestamp" not in raw and "ts" not in raw:
        raise ParseError(f"timestamp is required for transaction {tx_id}")
    try:
        timestamp = int(raw.get("timestamp", raw.get("ts")))
    except (TypeError, ValueError) as exc:
        raise ParseError(f"timestamp must be an integer for transaction {tx_id}") from exc
    role = str(raw.get("role", default_role))
    normalize_role(role)
    application_id = str(
        raw.get("application_id", raw.get("project_id", raw.get("app_id", "APPLICATION-UNSPECIFIED")))
    )
    return tx_id, timestamp, role, application_id


def _build_from_raw(
    raw_transactions: Iterable[Mapping[str, Any]],
    raw_schedule: Iterable[Any] | None,
    *,
    schedule_id_seed: str | None = None,
) -> Schedule:
    tx_data: dict[str, tuple[str, int, str, str]] = {}
    tx_ops: dict[str, list[dict[str, Any]]] = {}
    for raw in raw_transactions:
        tx_id, timestamp, role, application_id = _tx_metadata(raw)
        if tx_id in tx_data:
            raise ParseError(f"duplicate transaction {tx_id}")
        tx_data[tx_id] = (timestamp, role, application_id, tx_id)
        raw_ops = raw.get("operations", raw.get("ops", []))
        if not isinstance(raw_ops, list) or not raw_ops:
            raise ParseError(f"transaction {tx_id} must contain a non-empty operations list")
        normalized_ops: list[dict[str, Any]] = []
        for op in raw_ops:
            if not isinstance(op, Mapping):
                raise ParseError(f"operation of {tx_id} must be an object")
            op_type = _operation_type(op.get("type", op.get("op_type", op.get("operation", ""))))
            object_key = str(op.get("object_key", op.get("key", op.get("object", ""))).strip())
            if not object_key:
                raise ParseError(f"object key is required in transaction {tx_id}")
            normalized_ops.append(
                {
                    "type": op_type,
                    "object_key": object_key,
                    "value": op.get("value"),
                    "object_type": op.get("object_type") or infer_object_type(object_key),
                }
            )
        tx_data[tx_id] = (timestamp, role, application_id, tx_id)
        tx_ops[tx_id] = normalized_ops

    tx_order = sorted(tx_data, key=lambda tid: (tx_data[tid][0], tid))
    if raw_schedule is None:
        operation_refs: list[tuple[str, int]] = []
        for tx_id in tx_order:
            operation_refs.extend((tx_id, index) for index in range(1, len(tx_ops[tx_id]) + 1))
    else:
        operation_refs = [_parse_operation_ref(ref) for ref in raw_schedule]

    expected = {(tx_id, index) for tx_id in tx_ops for index in range(1, len(tx_ops[tx_id]) + 1)}
    actual = set(operation_refs)
    if len(actual) != len(operation_refs):
        raise ParseError("schedule contains duplicate operation references")
    missing = expected - actual
    extra = actual - expected
    if missing or extra:
        raise ParseError(
            f"schedule must reference every operation exactly once; missing={sorted(missing)}, extra={sorted(extra)}"
        )
    if len(operation_refs) > 1:
        seen_logical: set[tuple[str, str]] = set()
        for ref in operation_refs:
            tx_id, tx_op_index = ref
            if tx_id not in tx_ops or tx_op_index < 1 or tx_op_index > len(tx_ops[tx_id]):
                raise ParseError(f"invalid operation reference {tx_id}:{tx_op_index}")
            logical = (tx_id, tx_ops[tx_id][tx_op_index - 1]["object_key"] + "\x00" + tx_ops[tx_id][tx_op_index - 1]["type"])
            # Keeping this variable makes malformed duplicate schedule checks explicit.
            seen_logical.add(logical)

    schedule_index_for: dict[tuple[str, int], int] = {}
    for schedule_index, ref in enumerate(operation_refs, start=1):
        schedule_index_for[ref] = schedule_index

    transactions: list[Transaction] = []
    for tx_id in tx_order:
        timestamp, role, application_id, _ = tx_data[tx_id]
        operations: list[Operation] = []
        for tx_op_index, op in enumerate(tx_ops[tx_id], start=1):
            operations.append(
                Operation(
                    tx_id=tx_id,
                    timestamp=timestamp,
                    role=role,
                    application_id=application_id,
                    op_type=op["type"],
                    object_key=op["object_key"],
                    tx_op_index=tx_op_index,
                    schedule_index=schedule_index_for[(tx_id, tx_op_index)],
                    object_type=op["object_type"],
                    value=op["value"],
                )
            )
        transaction = Transaction(
            tx_id=tx_id,
            timestamp=timestamp,
            role=role,
            application_id=application_id,
            operations=tuple(operations),
        )
        transactions.append(transaction)
    operation_order = tuple(
        sorted(
            (operation for tx in transactions for operation in tx.operations),
            key=lambda operation: operation.schedule_index,
        )
    )
    return Schedule(
        schedule_id=_schedule_id(transactions, operation_order),
        transactions=tuple(transactions),
        operation_order=operation_order,
        notes=(f"input-seed={schedule_id_seed}",) if schedule_id_seed else (),
    )


def _parse_operation_ref(ref: Any) -> tuple[str, int]:
    if isinstance(ref, Mapping):
        tx_id = str(ref.get("tx_id", ref.get("transaction_id", ref.get("tx", ""))).strip())
        try:
            tx_op_index = int(ref.get("tx_op_index", ref.get("op_index", ref.get("operation_index")))
            )
        except (TypeError, ValueError) as exc:
            raise ParseError(f"invalid schedule reference: {ref!r}") from exc
        return tx_id, tx_op_index
    text = str(ref).strip()
    for separator in (":", "#"):
        if separator in text:
            tx_id, index_text = text.rsplit(separator, 1)
            try:
                return tx_id.strip(), int(index_text)
            except ValueError as exc:
                raise ParseError(f"invalid schedule reference: {ref!r}") from exc
    raise ParseError(f"invalid schedule reference: {ref!r}")


def _from_flat_operations(rows: list[dict[str, Any]]) -> Schedule:
    grouped: dict[str, list[dict[str, Any]]] = {}
    metadata: dict[str, tuple[str, int, str, str]] = {}
    operation_refs_by_sequence: list[tuple[int, str, int]] = []
    local_indices: dict[str, int] = {}
    for seq, row in enumerate(rows, start=1):
        tx_id, timestamp, role, application_id = _tx_metadata(row)
        candidate = (timestamp, role, application_id, tx_id)
        if tx_id in metadata and metadata[tx_id] != candidate:
            raise ParseError(f"inconsistent metadata for transaction {tx_id}")
        metadata[tx_id] = candidate
        local_indices[tx_id] = local_indices.get(tx_id, 0) + 1
        operation_refs_by_sequence.append((seq, tx_id, local_indices[tx_id]))
        grouped.setdefault(tx_id, []).append(
            {
                "type": _operation_type(row.get("type", row.get("op_type", row.get("operation", "")))),
                "object_key": str(row.get("object_key", row.get("key", row.get("object", ""))).strip()),
                "value": row.get("value"),
                "object_type": row.get("object_type") or infer_object_type(
                    str(row.get("object_key", row.get("key", row.get("object", ""))).strip())
                ),
                "_schedule_index": seq,
            }
        )
    tx_order = sorted(metadata, key=lambda tid: (metadata[tid][0], tid))
    schedule_refs = [
        f"{tx_id}:{tx_op_index}"
        for _, tx_id, tx_op_index in sorted(operation_refs_by_sequence)
    ]
    raw_transactions = []
    for tx_id in tx_order:
        timestamp, role, application_id, _ = metadata[tx_id]
        raw_transactions.append(
            {
                "tx_id": tx_id,
                "timestamp": timestamp,
                "role": role,
                "application_id": application_id,
                "operations": grouped[tx_id],
            }
        )
    schedule = _build_from_raw(raw_transactions, raw_schedule=schedule_refs)
    if len(rows) != len(schedule.operation_order):
        raise ParseError("flat operation sequence does not match parsed schedule")
    return schedule


def _parse_delimited(text: str) -> Schedule:
    rows: list[dict[str, Any]] = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "|" in line:
            parts = [part.strip() for part in line.split("|")]
        elif "," in line:
            reader = csv.reader(io.StringIO(line))
            parts = next(reader)
        else:
            parts = line.split()
        if len(parts) < 4:
            raise ParseError(f"line {line_number}: expected at least tx, timestamp, type, object")
        if len(parts) >= 6:
            tx_id, timestamp, role, application_id, op_type, object_key = parts[:6]
        elif len(parts) == 5:
            tx_id, timestamp, role, op_type, object_key = parts
            application_id = "APPLICATION-UNSPECIFIED"
        else:
            tx_id, timestamp, op_type, object_key = parts[:4]
            role = "RECORDER"
            application_id = "APPLICATION-UNSPECIFIED"
        rows.append(
            {
                "tx_id": tx_id,
                "timestamp": timestamp,
                "role": role,
                "application_id": application_id,
                "type": op_type,
                "object_key": object_key,
            }
        )
    return _from_flat_operations(rows)


def parse_operations(source: str | bytes | Mapping[str, Any] | Iterable[Mapping[str, Any]]) -> Schedule:
    """Parse a JSON document, JSONL stream, delimited operation stream, or Python object."""

    if isinstance(source, Mapping):
        if "transactions" in source:
            return _build_from_raw(source["transactions"], source.get("schedule"))
        return _from_flat_operations([dict(source)])

    if not isinstance(source, (str, bytes)):
        rows = [dict(row) for row in source]
        if all("operations" in row or "ops" in row for row in rows):
            return _build_from_raw(rows, None)
        return _from_flat_operations(rows)

    text = source.decode("utf-8") if isinstance(source, bytes) else source
    stripped = text.strip()
    if not stripped:
        raise ParseError("empty input")
    path = Path(stripped)
    if "\n" not in stripped and path.exists() and path.is_file():
        return parse_operations(path.read_text(encoding="utf-8"))

    try:
        document = json.loads(stripped)
    except json.JSONDecodeError:
        document = None
    if isinstance(document, Mapping):
        if "transactions" in document:
            return _build_from_raw(document["transactions"], document.get("schedule"))
        if any(key in document for key in ("tx_id", "transaction_id", "op_type", "operations")):
            if "operations" in document or "ops" in document:
                return _build_from_raw([document], None)
            return _from_flat_operations([document])
        raise ParseError("JSON object must contain transactions or operation fields")
    if isinstance(document, list):
        if not document:
            raise ParseError("empty JSON array")
        if all(isinstance(row, Mapping) and ("operations" in row or "ops" in row) for row in document):
            return _build_from_raw(document, None)
        if all(isinstance(row, Mapping) for row in document):
            return _from_flat_operations(document)
        raise ParseError("JSON array items must be objects")

    jsonl_rows: list[dict[str, Any]] = []
    for line_number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            jsonl_rows = []
            break
        if not isinstance(row, Mapping):
            jsonl_rows = []
            break
        jsonl_rows.append(dict(row))
    if jsonl_rows:
        if all("operations" in row or "ops" in row for row in jsonl_rows):
            return _build_from_raw(jsonl_rows, None)
        return _from_flat_operations(jsonl_rows)

    return _parse_delimited(text)
