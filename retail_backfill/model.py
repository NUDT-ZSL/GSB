"""Dataclasses and small serialization helpers for the backfill kernel."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
        handle.flush()
    tmp.replace(path)


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    tmp = path.with_name(f".{path.name}.tmp")
    with tmp.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n")
            count += 1
        handle.flush()
    tmp.replace(path)
    return count


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    if not path.exists():
        return rows
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError as exc:
                from .errors import E_INPUT_JSON_INVALID, BusinessError

                raise BusinessError(
                    E_INPUT_JSON_INVALID,
                    f"事件序列第 {line_number} 行不是合法 JSON: {exc.msg}",
                    details={"path": str(path), "line": line_number},
                ) from exc
    return rows


def canonical_fingerprint(input_dir: Path, filenames: Iterable[str]) -> str:
    digest = hashlib.sha256()
    for name in sorted(filenames):
        path = input_dir / name
        if not path.exists() or not path.is_file():
            continue
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Shard:
    shard_id: str
    terminal_id: str
    category: str
    bytes: int
    digest: str
    commit_seq: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Terminal:
    terminal_id: str
    name: str
    urgency_weight: int
    last_commit_seq: int
    held_shards: list[str] = field(default_factory=list)
    source_id: str = "CENTRAL"
    online: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Policy:
    read_budget_bytes: int
    batch_bandwidth_bytes: int
    backfill_rate_bytes_per_sec: int
    digest_length: int = 64
    digest_algorithm: str = "sha256"
    logical_batch_seconds: float = 1.0
    max_attempts: int = 5

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class RepairEvent:
    event_seq: int
    logical_time: float
    type: str
    terminal_id: str | None = None
    amount: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class FaultRule:
    shard_id: str
    attempt: int
    outcome: str
    observed_digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class InputBundle:
    root: Path
    seed: int
    shards: list[Shard]
    terminals: list[Terminal]
    policy: Policy
    events: list[RepairEvent]
    faults: list[FaultRule]
    fingerprint: str

    def terminal_map(self) -> dict[str, Terminal]:
        return {terminal.terminal_id: terminal for terminal in self.terminals}

    def shard_map(self) -> dict[str, Shard]:
        return {shard.shard_id: shard for shard in self.shards}
