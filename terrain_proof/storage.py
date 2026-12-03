"""按稿件标识持久化审校报告，识别内容变化并保留历史版本。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


def content_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass
class StoreResult:
    manuscript_id: str
    base_dir: Path
    latest_path: Path
    history_dir: Path
    action: str
    version: int
    changed: bool

    def to_dict(self) -> dict:
        return {
            "manuscript_id": self.manuscript_id,
            "base_dir": str(self.base_dir),
            "latest_path": str(self.latest_path),
            "history_dir": str(self.history_dir),
            "action": self.action,
            "version": self.version,
            "content_changed": self.changed,
        }


class ReportStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    def _manuscript_dir(self, manuscript_id: str) -> Path:
        safe = "".join(ch for ch in manuscript_id if ch.isalnum() or ch in "._-")
        if not safe:
            safe = "unknown"
        return self.root / safe

    def save_report(self, manuscript_id: str, report: dict) -> StoreResult:
        base = self._manuscript_dir(manuscript_id)
        history = base / "history"
        history.mkdir(parents=True, exist_ok=True)
        latest_path = base / "latest.json"
        digest = report["content_hash"]
        payload = dict(report)

        if latest_path.exists():
            previous = json.loads(latest_path.read_text(encoding="utf-8"))
            if previous.get("content_hash") == digest:
                return StoreResult(
                    manuscript_id, base, latest_path, history,
                    action="unchanged", version=previous["version"], changed=False,
                )
            next_version = previous["version"] + 1
            archived = history / f"v{previous['version']}.json"
            archived.write_text(
                json.dumps(previous, ensure_ascii=False, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            action = "updated"
        else:
            next_version = 1
            action = "created"

        payload["version"] = next_version
        latest_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )
        return StoreResult(
            manuscript_id, base, latest_path, history,
            action=action, version=next_version,
            changed=action != "unchanged",
        )

    def load_latest(self, manuscript_id: str) -> dict | None:
        latest_path = self._manuscript_dir(manuscript_id) / "latest.json"
        if not latest_path.exists():
            return None
        return json.loads(latest_path.read_text(encoding="utf-8"))

    def list_versions(self, manuscript_id: str) -> list[dict]:
        base = self._manuscript_dir(manuscript_id)
        versions: list[dict] = []
        latest = self.load_latest(manuscript_id)
        if latest is not None:
            versions.append({
                "version": latest["version"],
                "content_hash": latest["content_hash"],
                "path": str(base / "latest.json"),
                "current": True,
            })
        history = base / "history"
        if history.exists():
            for path in sorted(history.glob("v*.json"),
                               key=lambda item: int(item.stem[1:])):
                data = json.loads(path.read_text(encoding="utf-8"))
                versions.append({
                    "version": data["version"],
                    "content_hash": data["content_hash"],
                    "path": str(path),
                    "current": False,
                })
        versions.sort(key=lambda item: item["version"])
        return versions
