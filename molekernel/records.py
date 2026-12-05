"""本地裁决记录持久化与回查。

逐请求记录采用“一行一条 JSON + 追加写 + fsync”的方式：

- 写入成功的请求在进程异常终止后仍可读回；
- 正在写入的末行若被截断，查询时跳过该不完整行而不是丢掉整份文件；
- 回查不依赖任何进程内状态，只读取记录目录中的本地文件。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .jsonio import write_json

ROUTES_FILE = "routes.jsonl"
FALLBACK_FILE = "fallback_decisions.jsonl"
RESIDENCY_FILE = "residency_plan.json"
LOAD_EVENTS_FILE = "load_events.jsonl"
SUMMARY_FILE = "summary.json"


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class RecordStore:
    """追加型裁决记录存储。"""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def _append(self, filename: str, record: dict[str, Any]) -> dict[str, Any]:
        path = self.directory / filename
        line = json.dumps(record, sort_keys=True, ensure_ascii=False)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def save_residency_plan(self, plan: dict) -> Path:
        return write_json(self.directory / RESIDENCY_FILE, plan)

    def append_load_event(self, event: dict[str, Any]) -> dict[str, Any]:
        return self._append(LOAD_EVENTS_FILE, event)

    def append_route(self, route: dict[str, Any]) -> dict[str, Any]:
        record = dict(route)
        if not record.get("recorded_at"):
            record["recorded_at"] = utc_now()
        return self._append(ROUTES_FILE, record)

    def append_fallback(self, decision: dict[str, Any]) -> dict[str, Any]:
        record = dict(decision)
        if not record.get("recorded_at"):
            record["recorded_at"] = utc_now()
        return self._append(FALLBACK_FILE, record)

    def save_summary(self, summary: dict) -> Path:
        return write_json(self.directory / SUMMARY_FILE, summary)

    @staticmethod
    def _read_jsonl_lenient(path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        records: list[dict[str, Any]] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    # 崩溃导致末行截断时，保留此前已 fsync 的完整记录。
                    records.append(
                        {
                            "_warning": "截断/损坏记录行已跳过",
                            "_file": path.name,
                            "_line": line_number,
                        }
                    )
                    continue
                if isinstance(record, dict):
                    records.append(record)
        return records

    def read_routes(self) -> list[dict[str, Any]]:
        records = self._read_jsonl_lenient(self.directory / ROUTES_FILE)
        return sorted(
            (item for item in records if "_warning" not in item),
            key=lambda item: item.get("seq", 0),
        )

    def read_fallback(self) -> list[dict[str, Any]]:
        return self._read_jsonl_lenient(self.directory / FALLBACK_FILE)

    def read_load_events(self) -> list[dict[str, Any]]:
        return self._read_jsonl_lenient(self.directory / LOAD_EVENTS_FILE)

    def query(
        self,
        request_id: str | None = None,
        version: str | None = None,
        since_seq: int | None = None,
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        """按请求编号、版本号与时间/序号顺序回查路由记录。"""

        results = []
        for record in self.read_routes():
            if request_id and record.get("request_id") != request_id:
                continue
            if version:
                touched = {
                    record.get("declared_version"),
                    record.get("selected_version"),
                    *record.get("fallback_chain", []),
                }
                if version not in touched:
                    continue
            if since_seq is not None and record.get("seq", 0) < since_seq:
                continue
            results.append(record)
        if limit is not None:
            results = results[: int(limit)]
        return results
