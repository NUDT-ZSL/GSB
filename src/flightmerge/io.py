"""Local telemetry readers/writers.

The compact NPZ format keeps the largest supported input comfortably inside the
memory budget by avoiding millions of Python scalar objects.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .types import FEATURE_DIM, InputError, SegmentTransaction, SparseStep, normalize_steps


NPZ_FORMAT = "flightmerge.telemetry.v1"
JSON_FORMAT = "flightmerge.telemetry-json.v1"


def _require_array(data: np.lib.npyio.NpzFile, name: str) -> np.ndarray:
    if name not in data.files:
        raise InputError(f"telemetry NPZ is missing array {name!r}")
    return np.asarray(data[name])


def load_transactions(path: str | os.PathLike[str], feature_dim: int = FEATURE_DIM) -> list[SegmentTransaction]:
    path = Path(path)
    if not path.exists():
        raise InputError(f"telemetry file does not exist: {path}")
    if path.suffix == ".json":
        return _load_json(path, feature_dim)
    if path.suffix in (".npz", ".npy"):
        return _load_npz(path, feature_dim)
    raise InputError(f"unsupported telemetry format: {path.suffix}")


def _load_json(path: Path, feature_dim: int) -> list[SegmentTransaction]:
    with path.open("r", encoding="utf-8") as handle:
        payload = json.load(handle)
    if isinstance(payload, dict):
        if payload.get("format") not in (None, JSON_FORMAT):
            raise InputError(f"unsupported JSON telemetry format: {payload.get('format')}")
        records = payload.get("transactions")
    else:
        records = payload
    if not isinstance(records, list):
        raise InputError("JSON telemetry must contain a transactions list")

    transactions: list[SegmentTransaction] = []
    for index, record in enumerate(records):
        try:
            steps = normalize_steps(record.get("steps", []))
            txn = SegmentTransaction(
                transaction_id=str(record["transaction_id"]),
                segment_id=str(record["segment_id"]),
                task_card_id=str(record["task_card_id"]),
                report_seq=int(record["report_seq"]),
                arrival_seq=int(record["arrival_seq"]),
                label=int(record["label"]),
                steps=steps,
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise InputError(f"invalid JSON transaction at index {index}: {exc}") from exc
        _validate_feature_bounds(txn, feature_dim)
        transactions.append(txn)
    return transactions


def _load_npz(path: Path, feature_dim: int) -> list[SegmentTransaction]:
    try:
        data = np.load(path, allow_pickle=False)
    except ValueError as exc:
        raise InputError(f"invalid NPZ telemetry: {exc}") from exc
    with data:
        transaction_ids = _require_array(data, "transaction_id")
        segment_ids = _require_array(data, "segment_id")
        task_card_ids = _require_array(data, "task_card_id")
        report_seqs = _require_array(data, "report_seq")
        arrival_seqs = _require_array(data, "arrival_seq")
        labels = _require_array(data, "label")
        n_steps = _require_array(data, "n_steps")
        step_transaction = _require_array(data, "step_transaction")
        step_n_entries = _require_array(data, "step_n_entries")
        features = _require_array(data, "feature")
        values = _require_array(data, "value")
        valid = _require_array(data, "valid")

        count = len(transaction_ids)
        if not all(
            len(array) == count
            for array in (segment_ids, task_card_ids, report_seqs, arrival_seqs, labels, n_steps)
        ):
            raise InputError("transaction metadata arrays must have equal length")
        if int(np.sum(n_steps, dtype=np.int64)) != len(step_transaction):
            raise InputError("n_steps does not match step_transaction length")
        if len(step_n_entries) != len(step_transaction):
            raise InputError("step_n_entries must match step_transaction")
        if len(features) != int(np.sum(step_n_entries, dtype=np.int64)):
            raise InputError("entry arrays do not match step_n_entries")
        if len(values) != len(features) or len(valid) != len(features):
            raise InputError("feature, value, and valid arrays must have equal length")
        if int(np.max(features, initial=-1)) >= feature_dim or int(np.min(features, initial=0)) < 0:
            raise InputError(f"feature indices must be in [0, {feature_dim})")
        if not np.all(np.isfinite(values)):
            raise InputError("feature values must be finite")

        step_offsets = np.concatenate(([0], np.cumsum(step_n_entries, dtype=np.int64)))
        transaction_step_offsets = np.concatenate(([0], np.cumsum(n_steps, dtype=np.int64)))
        transactions: list[SegmentTransaction] = []
        for txn_index in range(count):
            step_start = int(transaction_step_offsets[txn_index])
            step_stop = int(transaction_step_offsets[txn_index + 1])
            if np.any(step_transaction[step_start:step_stop] != txn_index):
                raise InputError("steps must be contiguous and ordered by transaction")
            steps: list[SparseStep] = []
            for step_index in range(step_start, step_stop):
                entry_start = int(step_offsets[step_index])
                entry_stop = int(step_offsets[step_index + 1])
                index_slice = features[entry_start:entry_stop].astype(np.int64, copy=False)
                if index_slice.size > 1 and np.any(index_slice[1:] < index_slice[:-1]):
                    raise InputError("feature indices within a step must be sorted")
                steps.append(
                    SparseStep(
                        indices=index_slice,
                        values=values[entry_start:entry_stop],
                        valid=valid[entry_start:entry_stop].astype(bool, copy=False),
                    )
                )
            transactions.append(
                SegmentTransaction(
                    transaction_id=str(transaction_ids[txn_index]),
                    segment_id=str(segment_ids[txn_index]),
                    task_card_id=str(task_card_ids[txn_index]),
                    report_seq=int(report_seqs[txn_index]),
                    arrival_seq=int(arrival_seqs[txn_index]),
                    label=int(labels[txn_index]),
                    steps=tuple(steps),
                )
            )
    return transactions


def _validate_feature_bounds(transaction: SegmentTransaction, feature_dim: int) -> None:
    for step in transaction.steps:
        if step.indices.size and int(step.indices[-1]) >= feature_dim:
            raise InputError(f"feature index outside [0, {feature_dim}) for {transaction.transaction_id}")


def save_transactions_npz(
    path: str | os.PathLike[str],
    transactions: Iterable[SegmentTransaction],
    feature_dim: int = FEATURE_DIM,
) -> None:
    transactions = list(transactions)
    if not transactions:
        raise InputError("cannot write an empty telemetry file")

    transaction_id = np.asarray([txn.transaction_id for txn in transactions], dtype=str)
    segment_id = np.asarray([txn.segment_id for txn in transactions], dtype=str)
    task_card_id = np.asarray([txn.task_card_id for txn in transactions], dtype=str)
    report_seq = np.asarray([txn.report_seq for txn in transactions], dtype=np.int64)
    arrival_seq = np.asarray([txn.arrival_seq for txn in transactions], dtype=np.int64)
    label = np.asarray([txn.label for txn in transactions], dtype=np.int8)
    n_steps = np.asarray([txn.step_count for txn in transactions], dtype=np.int16)

    step_transaction: list[int] = []
    step_n_entries: list[int] = []
    features: list[np.ndarray] = []
    values: list[np.ndarray] = []
    valid: list[np.ndarray] = []
    for txn_index, txn in enumerate(transactions):
        for step in txn.steps:
            if step.indices.size and int(step.indices[-1]) >= feature_dim:
                raise InputError(f"feature index outside [0, {feature_dim})")
            step_transaction.append(txn_index)
            step_n_entries.append(step.indices.size)
            features.append(step.indices.astype(np.int32, copy=False))
            values.append(step.values.astype(np.float64, copy=False))
            valid.append(step.valid.astype(np.uint8, copy=False))

    flat_features = np.concatenate(features) if features else np.empty(0, dtype=np.int32)
    flat_values = np.concatenate(values) if values else np.empty(0, dtype=np.float64)
    flat_valid = np.concatenate(valid) if valid else np.empty(0, dtype=np.uint8)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(
        path,
        format=np.asarray(NPZ_FORMAT),
        feature_dim=np.asarray(feature_dim, dtype=np.int64),
        transaction_id=transaction_id,
        segment_id=segment_id,
        task_card_id=task_card_id,
        report_seq=report_seq,
        arrival_seq=arrival_seq,
        label=label,
        n_steps=n_steps,
        step_transaction=np.asarray(step_transaction, dtype=np.int32),
        step_n_entries=np.asarray(step_n_entries, dtype=np.int32),
        feature=flat_features,
        value=flat_values,
        valid=flat_valid,
    )


def atomic_write_json(path: str | os.PathLike[str], payload: Any, *, sort_keys: bool = True) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=sort_keys, allow_nan=False, separators=(",", ":"))
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    finally:
        try:
            os.unlink(handle.name)
        except FileNotFoundError:
            pass


def atomic_write_jsonl(path: str | os.PathLike[str], records: Iterable[dict[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=str(path.parent),
        prefix=f".{path.name}.",
        suffix=".tmp",
        delete=False,
    )
    try:
        with handle:
            for record in records:
                json.dump(record, handle, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
                handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(handle.name, path)
    finally:
        try:
            os.unlink(handle.name)
        except FileNotFoundError:
            pass

