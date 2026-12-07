"""Small deterministic helpers used by every kernel module.

Everything here is standard library only and every random/hashed value is
derived from explicit integer seeds so repeated runs reproduce byte-for-byte
the same JSON artifacts.
"""

from __future__ import annotations

import hashlib
import json
import random
from pathlib import Path
from typing import Any, Iterable

DEFAULT_SEED = 20261208


class KernelError(Exception):
    """Base class for kernel business errors."""


class ShardConfigError(KernelError):
    """A shard/placement configuration was rejected with a business code."""

    def __init__(self, code: str, message: str, offenders: list[dict[str, Any]] | None = None):
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.message = message
        self.offenders = offenders or []

    def to_dict(self) -> dict[str, Any]:
        return {"ok": False, "code": self.code, "message": self.message,
                "offenders": self.offenders}


class LedgerDuplicateError(KernelError):
    """Raised when a sample is claimed into two different optimizer steps."""

    def __init__(self, event_id: str, existing_step: int, new_step: int):
        super().__init__(
            f"[{BizCode.E_LEDGER_DUPLICATE_SAMPLE}] sample {event_id} already "
            f"bound to step {existing_step}; refuse claim into step {new_step}"
        )
        self.code = BizCode.E_LEDGER_DUPLICATE_SAMPLE
        self.event_id = event_id
        self.existing_step = existing_step
        self.new_step = new_step


class BizCode:
    """Stable business codes emitted by the kernel and audits."""

    OK = "OK"
    E_UNKNOWN_PARAM = "E_SHARD_UNKNOWN_PARAM"
    E_RANGE_OOB = "E_SHARD_RANGE_OUT_OF_BOUNDS"
    E_INDEX_NOT_CLOSED = "E_SHARD_INDEX_NOT_CLOSED"
    E_SLICE_OVERLAP = "E_SHARD_SLICE_OVERLAP"
    E_SLICE_EMPTY = "E_SHARD_SLICE_EMPTY"
    E_TP_SIZE_MISMATCH = "E_SHARD_TP_SIZE_MISMATCH"
    E_PLACEMENT_NODE_UNKNOWN = "E_PLACEMENT_NODE_UNKNOWN"
    E_PLACEMENT_MISSING = "E_PLACEMENT_MISSING"
    E_PLACEMENT_DUPLICATE = "E_PLACEMENT_DUPLICATE"
    E_LEDGER_DUPLICATE_SAMPLE = "E_LEDGER_DUPLICATE_SAMPLE"
    E_CKPT_MISSING = "E_CHECKPOINT_MISSING"
    E_CKPT_POSITION_BEYOND = "E_CHECKPOINT_POSITION_BEYOND_CONSUMED"
    E_CKPT_POSITION_DISORDER = "E_CHECKPOINT_POSITION_DISORDER"
    E_CKPT_CHECKSUM = "E_CHECKPOINT_CHECKSUM_MISMATCH"
    E_CKPT_GROUP_MEMBERS = "E_CHECKPOINT_GROUP_MEMBERS_MISSING"
    E_RECOVERY_BLOCKED = "E_RECOVERY_SHARD_BLOCKED"


def stable_int(*parts: Any) -> int:
    """Deterministic 64-bit integer derived from arbitrary hashable parts."""
    digest = hashlib.sha256()
    for part in parts:
        digest.update(str(part).encode("utf-8"))
        digest.update(b"\x1f")
    return int.from_bytes(digest.digest()[:8], "big")


def det_rng(*parts: Any) -> random.Random:
    """A ``random.Random`` seeded from a stable content-derived integer."""
    return random.Random(stable_int(*parts))


def canonical_json(obj: Any) -> str:
    """Canonical JSON string used for checksums and deterministic hashing."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def ensure_dir(path: str | Path) -> Path:
    target = Path(path)
    target.mkdir(parents=True, exist_ok=True)
    return target


def dump_json(path: str | Path, obj: Any) -> Path:
    """Write pretty JSON with a trailing newline; dict order is preserved."""
    target = Path(path)
    ensure_dir(target.parent)
    with open(target, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False))
        handle.write("\n")
    return target


def load_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_jsonl(path: str | Path, rows: Iterable[dict[str, Any]]) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    with open(target, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False))
            handle.write("\n")
    return target


def append_jsonl(path: str | Path, row: dict[str, Any]) -> None:
    target = Path(path)
    ensure_dir(target.parent)
    with open(target, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False))
        handle.write("\n")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    target = Path(path)
    if not target.exists():
        return []
    rows: list[dict[str, Any]] = []
    with open(target, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def data_hash(obj: Any) -> str:
    """Short sha256 fingerprint of a JSON-serializable object."""
    return sha256_text(canonical_json(obj))[:16]
