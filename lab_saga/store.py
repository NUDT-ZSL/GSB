from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Iterable

from .model import write_json


class FileStore:
    """Small crash-safe JSON store.

    State snapshots are atomically replaced.  Checkpoints are immutable files
    named by their position identity.  An fsynced JSONL journal records state
    transitions and compensation idempotency keys.
    """

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.state_path = self.root / "state.json"
        self.checkpoint_dir = self.root / "checkpoints"
        self.journal_path = self.root / "journal.jsonl"

    def create(self) -> None:
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
        self.root.mkdir(parents=True, exist_ok=True)

    def exists(self) -> bool:
        return self.state_path.exists()

    def save_state(self, state: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        write_json(self.state_path, state)

    def load_state(self) -> dict[str, Any]:
        with self.state_path.open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def save_checkpoint(self, checkpoint: dict[str, Any]) -> None:
        transaction_id = str(checkpoint["transaction_id"])
        directory = self.checkpoint_dir / transaction_id
        directory.mkdir(parents=True, exist_ok=True)
        filename = f"{checkpoint['checkpoint_id']}.json"
        write_json(directory / filename, checkpoint)

    def append_journal(self, record: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self.journal_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())

    def read_journal(self) -> list[dict[str, Any]]:
        if not self.journal_path.exists():
            return []
        records: list[dict[str, Any]] = []
        with self.journal_path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return records

    def iter_checkpoints(self) -> Iterable[dict[str, Any]]:
        if not self.checkpoint_dir.exists():
            return []
        checkpoints: list[dict[str, Any]] = []
        for path in sorted(self.checkpoint_dir.glob("*/*.json")):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    checkpoints.append(json.load(handle))
            except (OSError, json.JSONDecodeError):
                continue
        return checkpoints

    def checkpoints_for(self, transaction_id: str) -> list[dict[str, Any]]:
        directory = self.checkpoint_dir / transaction_id
        if not directory.exists():
            return []
        result: list[dict[str, Any]] = []
        for path in sorted(directory.glob("*.json")):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    result.append(json.load(handle))
            except (OSError, json.JSONDecodeError):
                continue
        result.sort(key=lambda item: int(item.get("checkpoint_seq", 0)))
        return result
