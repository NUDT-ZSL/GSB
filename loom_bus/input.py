"""Local-file input adapters and a bounded-memory external sorter."""

from __future__ import annotations

import csv
import gzip
import heapq
import io
import json
import os
import re
import shutil
import struct
import tempfile
from collections.abc import Iterable as AbcIterable, Mapping as AbcMapping
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping, Sequence

from .schema import (
    CanonicalEvent,
    LoomConfig,
    Subscription,
    event_sort_key,
    normalize_event,
    normalize_loom,
    normalize_subscription,
    split_sort_record,
)

_LENGTH = struct.Struct(">I")


def _open_text(path: Path):
    if path.suffix.lower() == ".gz":
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return open(path, "r", encoding="utf-8-sig", newline="")


def iter_objects(path: str | Path) -> Iterator[Mapping[str, Any]]:
    """Yield JSON/CSV objects from one local file.

    The reader is intentionally liberal: ``.jsonl``/``.ndjson`` is streamed,
    a JSON array or a wrapped array is accepted, and CSV/TSV headers become
    ordinary object keys.
    """

    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix in {".csv", ".tsv"}:
        with _open_text(file_path) as handle:
            sample = handle.read(4096)
            handle.seek(0)
            delimiter = "\t" if suffix == ".tsv" else None
            if delimiter is None:
                try:
                    delimiter = csv.Sniffer().sniff(sample, delimiters=",;\t|").delimiter
                except csv.Error:
                    delimiter = ","
            for row in csv.DictReader(handle, delimiter=delimiter):
                yield row
        return

    with _open_text(file_path) as handle:
        first = ""
        while True:
            char = handle.read(1)
            if not char:
                return
            if not char.isspace():
                first = char
                break
        handle.seek(0)
        if first in "[{":
            # A line-delimited file beginning with "{" is the common large
            # input shape.  Detect it before paying for a full array load.
            if suffix not in {".json"}:
                for line_no, line in enumerate(handle, 1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(f"{file_path}:{line_no}: invalid JSON: {exc}") from exc
                    if isinstance(obj, AbcMapping):
                        yield obj
                return
            payload = json.load(handle)
            if isinstance(payload, AbcMapping):
                for key in (
                    "items",
                    "records",
                    "events",
                    "looms",
                    "subscriptions",
                    "terminals",
                    "data",
                ):
                    value = payload.get(key)
                    if isinstance(value, list):
                        for item in value:
                            if isinstance(item, AbcMapping):
                                yield item
                        return
                yield payload
            elif isinstance(payload, list):
                for item in payload:
                    if isinstance(item, AbcMapping):
                        yield item
            else:
                raise ValueError(f"{file_path}: JSON root must be an object or array")
            return

        # Unknown extension with a CSV header is often how workstation
        # exports arrive.  Fall back to a delimiter sniff.
        try:
            dialect = csv.Sniffer().sniff(handle.read(4096), delimiters=",;\t|")
            handle.seek(0)
            for row in csv.DictReader(handle, dialect=dialect):
                yield row
        except csv.Error:
            handle.seek(0)
            for line_no, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"{file_path}:{line_no}: unrecognized input line") from exc
                if isinstance(obj, AbcMapping):
                    yield obj


def _iter_named_json_objects(
    path: str | Path, keys: Sequence[str]
) -> Iterator[Mapping[str, Any]]:
    """Prefer a named top-level array in a combined JSON ledger."""

    file_path = Path(path)
    lower_name = file_path.name.lower()
    if not lower_name.endswith(".json"):
        yield from iter_objects(path)
        return
    with _open_text(file_path) as handle:
        first = ""
        while True:
            char = handle.read(1)
            if not char:
                return
            if not char.isspace():
                first = char
                break
        handle.seek(0)
        if first != "{":
            yield from iter_objects(path)
            return
        payload = json.load(handle)
    if isinstance(payload, AbcMapping):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                for item in value:
                    if isinstance(item, AbcMapping):
                        yield item
                return
    yield from iter_objects(path)


def load_looms(path: str | Path) -> list[LoomConfig]:
    looms: list[LoomConfig] = []
    seen: set[str] = set()
    for obj in _iter_named_json_objects(
        path,
        ("looms", "machines", "ledger", "织机台账", "台账", "items", "records"),
    ):
        loom = normalize_loom(obj)
        if not loom.loom_id or loom.loom_id in seen:
            continue
        seen.add(loom.loom_id)
        looms.append(loom)
    if not looms:
        raise ValueError(f"{path}: no loom records")
    return looms


def load_subscriptions(path: str | Path) -> list[Subscription]:
    subscriptions: list[Subscription] = []
    seen: set[str] = set()
    for obj in _iter_named_json_objects(
        path,
        (
            "subscriptions",
            "terminals",
            "subscribers",
            "workstations",
            "订阅声明",
            "工位终端",
            "items",
            "records",
        ),
    ):
        subscription = normalize_subscription(obj)
        key = subscription.subscription_id
        if key in seen:
            # The same declaration repeated byte-for-byte is an export
            # duplicate, not a second terminal.  A genuinely repeated id with
            # different criteria is kept and evaluated independently.
            if any(
                s.subscription_id == key and s == subscription for s in subscriptions
            ):
                continue
            index = 2
            while f"{key}#{index}" in seen:
                index += 1
            subscription.subscription_id = f"{key}#{index}"
            key = subscription.subscription_id
        seen.add(key)
        subscriptions.append(subscription)
    if not subscriptions:
        raise ValueError(f"{path}: no subscription declarations")
    return subscriptions


def iter_events(paths: Sequence[str | Path]) -> Iterator[CanonicalEvent]:
    for path in paths:
        for obj in iter_objects(path):
            yield normalize_event(obj)


class ExternalSorter:
    """Sort canonical records in bounded memory.

    Records are self-delimiting binary blobs whose leading bytes are
    ``logical_time || NUL-terminated event_id``.  Bytewise sorting therefore
    gives the required logical-time order and a deterministic tie break.
    """

    def __init__(
        self,
        chunk_bytes: int = 64 * 1024 * 1024,
        temp_dir: str | Path | None = None,
        keep_runs: bool = False,
    ) -> None:
        self.chunk_bytes = max(1_048_576, int(chunk_bytes))
        self.temp_dir = Path(temp_dir) if temp_dir else None
        self.keep_runs = keep_runs
        self._buffer: list[bytes] = []
        self._buffer_bytes = 0
        self._runs: list[Path] = []
        self._owned_dir: Path | None = None
        self.input_records = 0
        self.spilled_runs = 0

    def add(self, event: CanonicalEvent) -> None:
        record = event_sort_key(event)
        self._buffer.append(record)
        self._buffer_bytes += len(record) + 49
        self.input_records += 1
        if self._buffer_bytes >= self.chunk_bytes:
            self.spill()

    def spill(self) -> None:
        if not self._buffer:
            return
        self._buffer.sort()
        if self.temp_dir is None:
            self._owned_dir = Path(tempfile.mkdtemp(prefix="loom_bus_sort_"))
            self.temp_dir = self._owned_dir
        else:
            self.temp_dir = Path(self.temp_dir)
            self.temp_dir.mkdir(parents=True, exist_ok=True)
        path = self.temp_dir / f"run-{self.spilled_runs:05d}.bin"
        with open(path, "wb", buffering=1024 * 1024) as handle:
            previous: bytes | None = None
            for record in self._buffer:
                if record == previous:
                    continue
                handle.write(_LENGTH.pack(len(record)))
                handle.write(record)
                previous = record
        self.spilled_runs += 1
        self._runs.append(path)
        self._buffer.clear()
        self._buffer_bytes = 0

    @staticmethod
    def _read_run(path: Path) -> Iterator[bytes]:
        with open(path, "rb", buffering=1024 * 1024) as handle:
            while True:
                header = handle.read(_LENGTH.size)
                if not header:
                    return
                if len(header) != _LENGTH.size:
                    raise ValueError(f"truncated sort run: {path}")
                (length,) = _LENGTH.unpack(header)
                record = handle.read(length)
                if len(record) != length:
                    raise ValueError(f"truncated sort record: {path}")
                yield record

    def __iter__(self) -> Iterator[bytes]:
        if not self._runs:
            self._buffer.sort()
            previous: bytes | None = None
            for record in self._buffer:
                if record == previous:
                    continue
                previous = record
                yield record
            return
        self.spill()
        iterators = [self._read_run(path) for path in self._runs]
        previous = None
        for record in heapq.merge(*iterators):
            if record == previous:
                continue
            previous = record
            yield record

    def close(self) -> None:
        if not self.keep_runs:
            for path in self._runs:
                try:
                    path.unlink()
                except FileNotFoundError:
                    pass
            if self._owned_dir is not None:
                shutil.rmtree(self._owned_dir, ignore_errors=True)
        self._runs.clear()
        self._buffer.clear()
        self._buffer_bytes = 0

    def __enter__(self) -> "ExternalSorter":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def discover_inputs(directory: str | Path) -> tuple[Path, Path, list[Path]]:
    root = Path(directory)
    files = [
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() in {".json", ".jsonl", ".ndjson", ".csv", ".tsv", ".txt", ".gz"}
        and not path.name.startswith(".")
    ]
    loom_patterns = (
        r"loom",
        r"ledger",
        r"machine",
        r"织机",
        r"台账",
        r"机台",
    )
    sub_patterns = (r"subscri", r"terminal", r"station", r"订阅", r"工位", r"终端")
    event_patterns = (r"event", r"stream", r"task", r"fault", r"事件", r"任务", r"故障")

    def matches(path: Path, patterns: Sequence[str]) -> bool:
        value = path.name.lower()
        return any(re.search(pattern, value, re.IGNORECASE) for pattern in patterns)

    loom_files = [path for path in files if matches(path, loom_patterns) and not matches(path, sub_patterns)]
    sub_files = [path for path in files if matches(path, sub_patterns)]
    event_files = [path for path in files if matches(path, event_patterns)]

    # A single combined ledger may contain both loom and subscription arrays.
    if not loom_files or not sub_files:
        for path in files:
            if path in event_files:
                continue
            if path.name.lower().endswith(".json"):
                try:
                    with _open_text(path) as handle:
                        head = handle.read(65536)
                except OSError:
                    head = ""
                if any(
                    marker in head
                    for marker in ('"looms"', '"machines"', '"织机台账"')
                ):
                    loom_files.append(path)
                if any(
                    marker in head
                    for marker in (
                        '"subscriptions"',
                        '"terminals"',
                        '"subscribers"',
                        '"订阅声明"',
                        '"工位终端"',
                    )
                ):
                    sub_files.append(path)
            try:
                first = next(iter_objects(path), None)
            except (ValueError, OSError):
                continue
            if not isinstance(first, AbcMapping):
                continue
            keys = {str(key).lower() for key in first}
            if any(k in keys for k in ("loom_id", "loom", "织机编号", "machine_id")):
                loom_files.append(path)
            if any(k in keys for k in ("subscriber_id", "terminal_id", "工作站", "terminal")):
                sub_files.append(path)

    if not event_files:
        # Any remaining tabular/JSONL file is assumed to be the event stream.
        event_files = [path for path in files if path not in loom_files and path not in sub_files]
    else:
        chunk_like = [
            path
            for path in event_files
            if "chunk" in path.parent.name.lower()
            or re.search(r"-\d{2,}\.(jsonl|ndjson|csv|tsv)$", path.name, re.IGNORECASE)
        ]
        regular = [path for path in event_files if path not in chunk_like]
        if regular and chunk_like:
            # A materialized full stream and its own chunk directory may both
            # exist.  Reading both would duplicate every event.
            event_files = regular
    if not loom_files:
        raise FileNotFoundError(f"{root}: could not discover a loom ledger")
    if not sub_files:
        raise FileNotFoundError(f"{root}: could not discover subscriptions")
    if not event_files:
        raise FileNotFoundError(f"{root}: could not discover event files")
    return loom_files[0], sub_files[0], sorted(event_files)


def read_compact_record(record: bytes) -> tuple[int, tuple[str, ...]]:
    return split_sort_record(record)


def stream_sorted_events(
    paths: Sequence[str | Path],
    chunk_bytes: int,
    temp_dir: str | Path | None = None,
) -> tuple[ExternalSorter, Iterator[CanonicalEvent]]:
    sorter = ExternalSorter(chunk_bytes=chunk_bytes, temp_dir=temp_dir)
    for event in iter_events(paths):
        sorter.add(event)

    def iterator() -> Iterator[CanonicalEvent]:
        for record in sorter:
            timestamp, values = read_compact_record(record)
            yield CanonicalEvent(timestamp, values)

    return sorter, iterator()
