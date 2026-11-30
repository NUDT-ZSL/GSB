from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
from typing import Any, Iterator

from .util import canonical_json, utc_now


class Ledger:
    """Append-only, process-safe JSONL batch ledger."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path = self.path.with_name(f".{self.path.name}.lock")

    def append(self, event_type: str, **fields: Any) -> dict[str, Any]:
        event = dict(fields)
        event["event_type"] = event_type
        event.setdefault("recorded_at", utc_now())
        line = canonical_json(event) + "\n"
        data = line.encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o644)
        try:
            with self.lock_path.open("a+", encoding="utf-8") as lock_handle:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
                try:
                    written = os.write(fd, data)
                    if written != len(data):
                        raise OSError(
                            f"账本写入不完整: expected={len(data)} actual={written}"
                        )
                finally:
                    fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
        finally:
            os.close(fd)
        return event

    def sync(self) -> None:
        """Flush completed foreground writes during graceful shutdown/finalization."""
        if not self.path.exists():
            return
        fd = os.open(self.path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def __iter__(self) -> Iterator[dict[str, Any]]:
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_SH)
            try:
                for line in handle:
                    if not line.strip():
                        continue
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(value, dict):
                        yield value
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def events(self, event_type: str | None = None) -> list[dict[str, Any]]:
        return [
            event
            for event in self
            if event_type is None or event.get("event_type") == event_type
        ]

    def latest_service_state(self, service: str) -> dict[str, Any] | None:
        latest: dict[str, Any] | None = None
        for event in self:
            if event.get("event_type") == "service_state" and event.get("service") == service:
                latest = event.get("state")
        return latest

    def latest_states(self, service: str) -> dict[str, dict[str, Any]]:
        states: dict[str, dict[str, Any]] = {}
        for event in self:
            if event.get("event_type") == "service_state" and event.get("service") == service:
                state = event.get("state")
                if isinstance(state, dict) and state.get("batch_id"):
                    states[str(state["batch_id"])] = state
        return states

    def completed_instance_ids(self, batch_id: str) -> set[str]:
        completed: set[str] = set()
        for event in self:
            if (
                event.get("event_type") == "request_completed"
                and event.get("batch_id") == batch_id
                and event.get("ok")
            ):
                instance_id = event.get("instance_id")
                if isinstance(instance_id, str):
                    completed.add(instance_id)
        return completed
