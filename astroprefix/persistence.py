"""Version-aware persistence for prefix-training configuration records."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import read_json, results_dir, sha256_json, write_json


def record_fingerprint(record: dict[str, Any]) -> str:
    payload = {
        key: value
        for key, value in record.items()
        if key not in ("record_sha256", "last_seen_utc")
    }
    return sha256_json(payload)


class ConfigStore:
    def __init__(self, config_id: str, workspace: Path | None = None):
        self.config_id = config_id
        root = results_dir(workspace) / "configs" / config_id
        self.directory = root
        self.record_path = root / "record.json"
        self.history_path = root / "version_history.jsonl"
        self.history_dir = root / "history"

    def load_record(self) -> dict[str, Any] | None:
        if not self.record_path.exists():
            return None
        record = read_json(self.record_path)
        expected = record_fingerprint(record)
        if record.get("record_sha256") != expected:
            raise RuntimeError(
                f"Configuration record {self.config_id} failed checksum validation"
            )
        return record

    def _append_history(self, event: dict[str, Any]) -> None:
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        with self.history_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True))
            handle.write("\n")

    def _archive(self, record: dict[str, Any], reason: str) -> str:
        fingerprint = record["record_sha256"]
        target = self.history_dir / fingerprint
        if self.directory.exists() and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(
                self.directory,
                target,
                ignore=shutil.ignore_patterns("history"),
            )
        self._append_history(
            {
                "event": "superseded",
                "at_utc": datetime.now(timezone.utc).isoformat(),
                "config_id": self.config_id,
                "previous_record_sha256": fingerprint,
                "previous_input_signature": record.get("input_signature"),
                "archived_at": str(target.relative_to(self.directory)),
                "reason": reason,
            }
        )
        return fingerprint

    def prepare_write(
        self,
        input_signature: str,
        force: bool,
    ) -> int:
        existing = self.load_record()
        if existing is None:
            return 1
        if not force and existing.get("input_signature") == input_signature:
            raise FileExistsError("record is reusable")
        reason = (
            "forced regeneration"
            if force and existing.get("input_signature") == input_signature
            else "input signature changed"
        )
        previous_fingerprint = self._archive(existing, reason)
        self._append_history(
            {
                "event": "version_change",
                "at_utc": datetime.now(timezone.utc).isoformat(),
                "config_id": self.config_id,
                "previous_record_sha256": previous_fingerprint,
                "previous_input_signature": existing.get("input_signature"),
                "new_input_signature": input_signature,
                "reason": reason,
            }
        )
        return int(existing.get("record_version", 1)) + 1

    def write_record(self, record: dict[str, Any]) -> dict[str, Any]:
        payload = dict(record)
        payload.pop("record_sha256", None)
        payload["record_sha256"] = record_fingerprint(payload)
        payload["last_seen_utc"] = datetime.now(timezone.utc).isoformat()
        write_json(self.record_path, payload)
        return payload

    def artifact_path(self, relative_name: str) -> Path:
        path = self.directory / relative_name
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def existing_artifacts(self) -> bool:
        required = (
            "final_checkpoint.pt",
            "rounds.pt",
            "metrics.json",
            "comparison_row.json",
        )
        return all((self.directory / name).exists() for name in required)

