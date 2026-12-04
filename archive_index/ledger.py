"""检索访问账目持久化（业务要求 7）。

每次检索追加一条 JSONL 记录（append-only，逐行 JSON，fsync 落盘），
字段覆盖：查询主题词、开放年份窗口、命中块标识与偏移长度、读入压缩字节、
解压字节、跳过块数与范围、是否回退及原因、一致性结论与根因诊断。
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

LEDGER_VERSION = 1


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class AccessLedger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._seq = 0
        if self.path.exists():
            with self.path.open("r", encoding="utf-8") as handle:
                self._seq = sum(1 for line in handle if line.strip())

    def append(self, entry: dict[str, Any]) -> dict[str, Any]:
        self._seq += 1
        record = {
            "ledger_version": LEDGER_VERSION,
            "seq": self._seq,
            "recorded_at": utc_now_iso(),
            **entry,
        }
        line = json.dumps(record, ensure_ascii=False, sort_keys=False)
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def __len__(self) -> int:
        return self._seq


def read_ledger(path: str | Path) -> list[dict[str, Any]]:
    ledger_path = Path(path)
    if not ledger_path.exists():
        return []
    entries: list[dict[str, Any]] = []
    with ledger_path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"访问账目第 {line_number} 行不是合法 JSON: {exc}") from exc
    return entries


def iter_ledger(path: str | Path) -> Iterator[dict[str, Any]]:
    yield from read_ledger(path)
