from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LoadIssue:
    code: str
    message: str
    field_path: str
    conn_id: str | None = None
    stream_id: str | None = None
    artifact_id: str | None = None
    severity: str = "error"

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "severity": self.severity,
            "conn_id": self.conn_id,
            "stream_id": self.stream_id,
            "artifact_id": self.artifact_id,
            "field_path": self.field_path,
            "message": self.message,
        }

    def render(self) -> str:
        owner = []
        if self.conn_id is not None:
            owner.append(f"conn_id={self.conn_id}")
        if self.stream_id is not None:
            owner.append(f"stream_id={self.stream_id}")
        if self.artifact_id is not None:
            owner.append(f"artifact_id={self.artifact_id}")
        owner_text = f" [{', '.join(owner)}]" if owner else ""
        return f"{self.code}{owner_text} {self.field_path}: {self.message}"


class LoadError(Exception):
    def __init__(self, issues: list[LoadIssue]):
        self.issues = issues
        super().__init__(f"装载失败，共 {len(issues)} 个错误")

    def render(self) -> str:
        return "装载错误:\n" + "\n".join(f"- {issue.render()}" for issue in self.issues)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error_type": "LoadError",
            "issue_count": len(self.issues),
            "issues": [issue.to_dict() for issue in self.issues],
        }


class ReferenceMismatch(Exception):
    def __init__(self, report: dict[str, Any]):
        self.report = report
        first = report.get("first_mismatch") or {}
        super().__init__(
            f"参考状态机不一致: {first.get('connection_id')} / "
            f"{first.get('stream_id') or first.get('migration_id')} / "
            f"{first.get('field_path')}"
        )


class PipelineCrash(Exception):
    pass
