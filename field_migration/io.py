"""Input loading and deterministic output helpers."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from .errors import MigrationError


def read_json(path: str | os.PathLike[str]) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise MigrationError(
            "FM-1009",
            f"输入文件不存在: {path}",
            details={"path": str(path)},
        ) from exc
    except json.JSONDecodeError as exc:
        raise MigrationError(
            "FM-1009",
            f"输入文件不是合法 JSON: {path}",
            details={
                "path": str(path),
                "line": exc.lineno,
                "column": exc.colno,
                "reason": exc.msg,
            },
        ) from exc
    except OSError as exc:
        raise MigrationError(
            "FM-1009",
            f"无法读取输入文件: {path}",
            details={"path": str(path), "reason": str(exc)},
        ) from exc


def write_json(path: str | os.PathLike[str], value: Any) -> None:
    target = Path(path)
    if target.parent:
        target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{target.name}.",
        suffix=".tmp",
        dir=str(target.parent or Path(".")),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except Exception:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def unwrap_list(document: Any, key: str) -> list[Any]:
    if isinstance(document, list):
        return document
    if isinstance(document, dict):
        value = document.get(key)
        if isinstance(value, list):
            return value
    return []


def load_scenario(
    *,
    scenario_path: str | None = None,
    chunks_path: str | None = None,
    nodes_path: str | None = None,
    terminals_path: str | None = None,
    bandwidth_path: str | None = None,
    events_path: str | None = None,
) -> dict[str, Any]:
    """Load either one scenario document or split input files."""

    if scenario_path:
        document = read_json(scenario_path)
        if not isinstance(document, dict):
            raise MigrationError("FM-1009", "scenario.json 顶层必须是对象")
        loaded = dict(document)
        loaded["_terminals_provided"] = isinstance(document.get("terminals"), list)
        loaded.setdefault("_source_paths", {"scenario": str(scenario_path)})
        return loaded

    if not chunks_path or not nodes_path:
        raise MigrationError(
            "FM-1009",
            "必须提供 --scenario，或同时提供 --chunks 与 --nodes",
        )
    chunks_doc = read_json(chunks_path)
    nodes_doc = read_json(nodes_path)
    scenario: dict[str, Any] = {
        "schema_version": 1,
        "chunks": unwrap_list(chunks_doc, "chunks"),
        "nodes": unwrap_list(nodes_doc, "nodes"),
        "_source_paths": {
            "chunks": str(chunks_path),
            "nodes": str(nodes_path),
        },
    }
    if isinstance(chunks_doc, dict):
        for key in (
            "timeline_start",
            "metadata",
            "schema_version",
            "seed",
            "description",
        ):
            if key in chunks_doc:
                scenario[key] = chunks_doc[key]

    if terminals_path:
        scenario["terminals"] = unwrap_list(read_json(terminals_path), "terminals")
        scenario["_source_paths"]["terminals"] = str(terminals_path)
        scenario["_terminals_provided"] = True
    else:
        scenario["terminals"] = []
        scenario["_terminals_provided"] = False

    if bandwidth_path:
        bandwidth = read_json(bandwidth_path)
        if isinstance(bandwidth, list):
            bandwidth = {"upload_usage_bps": bandwidth}
        if not isinstance(bandwidth, dict):
            raise MigrationError("FM-1008", "带宽配置必须是对象或采样数组")
        scenario["bandwidth"] = dict(bandwidth)
        scenario["_source_paths"]["bandwidth"] = str(bandwidth_path)
    else:
        scenario["bandwidth"] = {}

    if events_path:
        scenario["events"] = unwrap_list(read_json(events_path), "events")
        scenario["_source_paths"]["events"] = str(events_path)
    else:
        scenario["events"] = []
    return scenario

