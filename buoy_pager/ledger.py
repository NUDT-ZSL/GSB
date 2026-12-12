from __future__ import annotations

import json
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .util import atomic_write_bytes, read_jsonl, sha256_bytes


LEDGER_NAMES = (
    "request_plans",
    "lifecycle",
    "cursor_updates",
    "delivery_attempts",
    "acknowledgements",
    "shard_summaries",
    "connection_ledger",
    "resume_points",
    "drop_decisions",
    "quota_events",
    "retention_timeline",
    "abandonments",
    "request_accounts",
    "occupancy_snapshots",
    "latency_samples",
)


@dataclass
class RunPaths:
    root: Path

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.ledgers = self.root / "ledgers"
        self.results = self.root / "results"
        self.trace = self.root / "trace"
        self.snapshot_dir = self.root / "snapshot"
        for directory in (self.ledgers, self.results, self.trace, self.snapshot_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def ledger_path(self, name: str) -> Path:
        if name not in LEDGER_NAMES:
            raise KeyError(f"unknown ledger {name}")
        return self.ledgers / f"{name}.jsonl"

    def shard_dir(self, request_id: str) -> Path:
        path = self.results / request_id / "shards"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def shard_path(self, request_id: str, shard_index: int) -> Path:
        return self.shard_dir(request_id) / f"shard-{int(shard_index):05d}.jsonl"

    def request_trace_path(self, request_id: str) -> Path:
        return self.trace / f"{request_id}.json"


class LedgerWriter:
    def __init__(self, paths: RunPaths):
        self.paths = paths
        self._lock = threading.RLock()
        self._handles: dict[str, Any] = {}

    def _handle(self, name: str):
        if name not in self._handles:
            self._handles[name] = self.paths.ledger_path(name).open("a", encoding="utf-8", buffering=1)
        return self._handles[name]

    def append(self, name: str, row: dict[str, Any]) -> None:
        with self._lock:
            handle = self._handle(name)
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")

    def append_many(self, name: str, rows: list[dict[str, Any]]) -> None:
        with self._lock:
            handle = self._handle(name)
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"), default=str) + "\n")

    def close(self) -> None:
        with self._lock:
            for handle in self._handles.values():
                handle.flush()
                handle.close()
            self._handles.clear()

    def __enter__(self) -> "LedgerWriter":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()


class ShardArtifactStore:
    def __init__(self, paths: RunPaths):
        self.paths = paths

    def write_shard(self, request_id: str, shard_index: int, payload: bytes) -> Path:
        path = self.paths.shard_path(request_id, shard_index)
        atomic_write_bytes(path, payload, fsync=False)
        return path

    def read_shard(self, request_id: str, shard_index: int) -> bytes:
        return self.paths.shard_path(request_id, shard_index).read_bytes()

    def exists(self, request_id: str, shard_index: int) -> bool:
        return self.paths.shard_path(request_id, shard_index).exists()

    @staticmethod
    def digest(payload: bytes) -> str:
        return sha256_bytes(payload)


def load_ledger(run_root: str | Path, name: str) -> list[dict[str, Any]]:
    return read_jsonl(RunPaths(Path(run_root)).ledger_path(name))


def load_shard_records(run_root: str | Path, request_id: str, shard_index: int) -> list[dict[str, Any]]:
    path = RunPaths(Path(run_root)).shard_path(request_id, shard_index)
    return read_jsonl(path)
