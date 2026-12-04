"""Versioned atomic checkpoint files."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from . import CHECKPOINT_VERSION, SCHEMA_VERSION, __version__
from .errors import (
    E_CHECKPOINT_INVALID,
    E_CHECKPOINT_TRUNCATED,
    E_CHECKPOINT_VERSION_MISMATCH,
    BusinessError,
)

REQUIRED_CHECKPOINT_FIELDS = (
    "checkpoint_version",
    "schema_version",
    "run_id",
    "input_fingerprint",
    "last_committed_batch_seq",
    "logical_clock",
)


class CheckpointStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def exists(self) -> bool:
        return self.path.is_file()

    def write(self, data: dict[str, Any]) -> Path:
        payload = {
            "checkpoint_version": CHECKPOINT_VERSION,
            "schema_version": SCHEMA_VERSION,
            "kernel_version": __version__,
            **data,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
            try:
                directory_fd = os.open(str(self.path.parent), os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            except OSError:
                pass
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            raise
        return self.path

    def read(self) -> dict[str, Any]:
        if not self.path.is_file():
            raise BusinessError(E_CHECKPOINT_INVALID, f"检查点不存在: {self.path}", details={"path": str(self.path)})
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise BusinessError(E_CHECKPOINT_TRUNCATED, f"检查点不可读: {exc}", details={"path": str(self.path)}) from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise BusinessError(
                E_CHECKPOINT_TRUNCATED,
                f"检查点已截断或 JSON 损坏: {exc.msg}（行 {exc.lineno}）",
                details={"path": str(self.path), "line": exc.lineno, "column": exc.colno},
            ) from exc
        if not isinstance(data, dict):
            raise BusinessError(E_CHECKPOINT_INVALID, "检查点顶层必须是对象", details={"path": str(self.path)})
        version = data.get("checkpoint_version")
        schema_version = data.get("schema_version")
        if version != CHECKPOINT_VERSION or schema_version != SCHEMA_VERSION:
            raise BusinessError(
                E_CHECKPOINT_VERSION_MISMATCH,
                "检查点版本不匹配，必须整段重算，不能复用旧状态",
                details={
                    "path": str(self.path),
                    "expected_checkpoint_version": CHECKPOINT_VERSION,
                    "actual_checkpoint_version": version,
                    "expected_schema_version": SCHEMA_VERSION,
                    "actual_schema_version": schema_version,
                },
            )
        missing = [field for field in REQUIRED_CHECKPOINT_FIELDS if field not in data]
        if missing:
            raise BusinessError(E_CHECKPOINT_INVALID, "检查点缺少必要字段", details={"path": str(self.path), "missing": missing})
        return data
