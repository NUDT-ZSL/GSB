from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from .util import atomic_write_text, pretty_json, safe_name


SCHEMA_VERSION = "admission-gate-evidence/v1"


class EvidenceStore:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def write(self, ci_commit: str, evidence: dict[str, Any]) -> dict[str, Any]:
        safe = safe_name(ci_commit)
        canonical = self.root / f"{safe}.gate.json"
        archive = (
            self.root
            / ".runs"
            / safe
            / f"{time.time_ns():020d}.json"
        )
        content = pretty_json(evidence)
        atomic_write_text(archive, content)
        atomic_write_text(canonical, content)
        return {
            "archive": archive.as_posix(),
            "canonical": canonical.as_posix(),
        }

    def find(self, ci_commit: str) -> list[dict[str, Any]]:
        matches: list[dict[str, Any]] = []
        if not self.root.exists():
            return matches
        for path in self.root.rglob("*.json"):
            try:
                stat = path.stat()
                data = __import__("json").loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            if not isinstance(data, dict):
                continue
            if str(data.get("ci_commit", "")) != ci_commit:
                continue
            matches.append(
                {
                    "evidence": data,
                    "mtime_ns": stat.st_mtime_ns,
                    "path": path.as_posix(),
                }
            )
        matches.sort(
            key=lambda item: (
                int(item["mtime_ns"]),
                os.path.getsize(item["path"]) if os.path.exists(item["path"]) else 0,
                item["path"],
            ),
            reverse=True,
        )
        return matches

    def latest(self, ci_commit: str) -> dict[str, Any] | None:
        matches = self.find(ci_commit)
        return matches[0] if matches else None

