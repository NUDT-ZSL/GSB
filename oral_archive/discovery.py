"""File-role discovery and expiry configuration loading."""

from __future__ import annotations
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .contract import Clock, as_int, field_value, normalize_key, parse_time_ms, read_json


ROLE_TOKENS: dict[str, tuple[str, ...]] = {
    "sessions": (
        "session", "sessions", "catalog", "directory", "会话", "目录", "清单",
    ),
    "shards": (
        "shard", "shards", "chunk", "chunks", "part", "parts", "block",
        "write_event", "event_stream", "events", "分片", "事件流", "写入事件",
    ),
    "requests": (
        "request", "requests", "merge", "commit", "abort", "cancel",
        "请求", "合并", "放弃", "提交",
    ),
    "config": (
        "config", "configuration", "expiry", "ttl", "timeout", "policy",
        "配置", "过期", "时限",
    ),
    "existing": (
        "existing", "finished", "completed", "object_summary", "objects_summary",
        "既有", "成品", "摘要",
    ),
}

CANONICAL_NAMES: dict[str, tuple[str, ...]] = {
    "sessions": ("sessions.jsonl", "session_catalog.jsonl", "sessions.json", "session_directory.json"),
    "shards": ("shard_events.jsonl", "shard_write_events.jsonl", "shard_events.json", "shards.jsonl"),
    "requests": ("requests.jsonl", "merge_abort_requests.jsonl", "requests.json", "request_sequence.jsonl"),
    "config": ("expiry_config.json", "config.json", "expiry.json", "policy.json"),
    "existing": ("existing_objects.jsonl", "existing_objects.json", "finished_objects.jsonl", "object_summary.json"),
}

OUTPUT_NAME_MARKERS = (
    "decision_ledger", "composition_shards", "reclaimed_shards",
    "dispositions", "accounting_by_shard", "terminal_session_index",
    "terminal_views", "attribution_summary", "verification_report",
    "run_manifest", "run_metrics", "acceptance_report",
)


@dataclass(frozen=True)
class InputPaths:
    sessions: Path
    shards: Path
    requests: Path | None = None
    config: Path | None = None
    existing: Path | None = None
    input_dir: Path | None = None

    def as_dict(self) -> dict[str, str]:
        return {
            "input_dir": str(self.input_dir) if self.input_dir else None,
            "sessions": str(self.sessions),
            "shards": str(self.shards),
            "requests": str(self.requests) if self.requests else None,
            "config": str(self.config) if self.config else None,
            "existing": str(self.existing) if self.existing else None,
        }


def _role_score(path: Path, role: str) -> int:
    name = path.name.lower()
    stem = path.stem.lower()
    score = 0
    for canonical in CANONICAL_NAMES[role]:
        if name == canonical or stem == Path(canonical).stem:
            score += 100
    tokens = ROLE_TOKENS[role]
    for token in tokens:
        if token.lower() in name:
            score += 20 if token.isascii() else 30
    if path.suffix.lower() in (".jsonl", ".ndjson", ".csv", ".tsv"):
        score += 3
    elif path.suffix.lower() == ".json":
        score += 1
    return score


def discover_inputs(input_dir: str | Path) -> InputPaths:
    root = Path(input_dir)
    if not root.exists():
        raise FileNotFoundError(f"input directory does not exist: {root}")

    files = [
        path for path in root.rglob("*")
        if path.is_file() and not any(part.startswith(".") for part in path.relative_to(root).parts)
        and path.suffix.lower() in {".json", ".jsonl", ".ndjson", ".csv", ".tsv"}
        and not any(marker in path.name.lower() for marker in OUTPUT_NAME_MARKERS)
    ]
    best: dict[str, tuple[int, Path]] = {}
    for path in files:
        for role in ROLE_TOKENS:
            score = _role_score(path, role)
            if score <= 0:
                continue
            current = best.get(role)
            if current is None or score > current[0] or (score == current[0] and len(str(path)) < len(str(current[1]))):
                best[role] = (score, path)

    if "sessions" not in best or "shards" not in best:
        raise FileNotFoundError(
            f"could not discover session catalog and shard stream under {root}; "
            "pass --sessions and --shards explicitly"
        )

    return InputPaths(
        sessions=best["sessions"][1],
        shards=best["shards"][1],
        requests=best.get("requests", (0, None))[1] if "requests" in best else None,
        config=best.get("config", (0, None))[1] if "config" in best else None,
        existing=best.get("existing", (0, None))[1] if "existing" in best else None,
        input_dir=root,
    )


def resolve_paths(
    input_dir: str | Path | None,
    sessions: str | Path | None,
    shards: str | Path | None,
    requests: str | Path | None,
    config: str | Path | None,
    existing: str | Path | None,
) -> InputPaths:
    if input_dir and not (sessions and shards):
        discovered = discover_inputs(input_dir)
        return InputPaths(
            sessions=Path(sessions) if sessions else discovered.sessions,
            shards=Path(shards) if shards else discovered.shards,
            requests=Path(requests) if requests else discovered.requests,
            config=Path(config) if config else discovered.config,
            existing=Path(existing) if existing else discovered.existing,
            input_dir=Path(input_dir),
        )
    if not sessions or not shards:
        raise ValueError("either --input-dir or both --sessions and --shards are required")
    root = Path(input_dir) if input_dir else Path(sessions).parent
    return InputPaths(
        sessions=Path(sessions),
        shards=Path(shards),
        requests=Path(requests) if requests else None,
        config=Path(config) if config else None,
        existing=Path(existing) if existing else None,
        input_dir=root,
    )


def _flatten(data: Any, prefix: str = "") -> dict[str, Any]:
    result: dict[str, Any] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            name = f"{prefix}.{key}" if prefix else str(key)
            result[normalize_key(name)] = value
            result.update(_flatten(value, name))
    return result


TIMEOUT_KEYS = (
    "idle_timeout_seconds", "expiry_seconds", "expire_after_seconds",
    "reclaim_timeout_seconds", "expiration_seconds", "ttl_seconds",
    "timeout_seconds", "idle_timeout_ms", "expiry_ms", "ttl_ms",
    "idle_timeout", "expiry", "expire_after", "ttl", "timeout",
    "过期时限秒", "过期时间秒", "过期时限", "过期时间",
)
CUTOFF_KEYS = (
    "cutoff_time", "sweep_time", "batch_time", "cleanup_time", "evaluation_time",
    "as_of", "asof", "now", "current_time", "decision_time",
    "清理时刻", "批量时刻", "截止时刻", "当前逻辑时刻",
)


def load_clock(config_path: str | Path | None) -> tuple[Clock, dict[str, Any]]:
    raw_config: dict[str, Any] = {}
    if config_path and Path(config_path).exists():
        loaded = read_json(config_path)
        if isinstance(loaded, dict):
            raw_config = loaded
        elif isinstance(loaded, list):
            raw_config = {"policies": loaded}

    flat = _flatten(raw_config)
    time_unit = field_value(raw_config, ("time_unit", "timestamp_unit", "time_base", "时间单位"))
    if isinstance(time_unit, str):
        unit_text = time_unit.lower()
        if "milli" in unit_text or unit_text in ("ms", "毫秒"):
            time_unit = "milliseconds"
        elif "second" in unit_text or unit_text in ("s", "秒"):
            time_unit = "seconds"
        elif "tick" in unit_text or unit_text in ("ticks", "逻辑刻度"):
            time_unit = "ticks"

    timeout_value = None
    timeout_key = None
    for key in TIMEOUT_KEYS:
        value = flat.get(normalize_key(key))
        if value is not None and value != "":
            timeout_value = value
            timeout_key = key
            break

    timeout_ms = None
    if timeout_value is not None:
        key_text = normalize_key(timeout_key or "")
        if "ms" in key_text or "milli" in key_text or normalize_key(time_unit or "") == "milliseconds":
            timeout_ms = parse_time_ms(timeout_value, "milliseconds")
        elif "second" in key_text or "秒" in (timeout_key or "") or time_unit == "seconds":
            timeout_ms = parse_time_ms(timeout_value, "seconds")
        else:
            timeout_ms = parse_time_ms(timeout_value, time_unit if isinstance(time_unit, str) else None)

    cutoff_value = None
    cutoff_key = None
    for key in CUTOFF_KEYS:
        value = flat.get(normalize_key(key))
        if value is not None and value != "":
            cutoff_value = value
            cutoff_key = key
            break
    cutoff_ms = parse_time_ms(cutoff_value, time_unit if isinstance(time_unit, str) else None)

    boundary = field_value(raw_config, ("expiry_boundary", "boundary", "comparison", "过期边界"))
    boundary_text = str(boundary).lower() if boundary is not None else "gte"
    if boundary_text in (">", "gt", "strict_greater", "大于"):
        boundary = "gt"
    else:
        boundary = "gte"

    shard_start = as_int(field_value(raw_config, ("shard_start", "first_shard_number", "起始分片号")), None)
    return Clock(
        time_unit=time_unit if isinstance(time_unit, str) else None,
        timeout_ms=timeout_ms,
        cutoff_ms=cutoff_ms,
        boundary=boundary,
    ), {
        "config_path": str(config_path) if config_path else None,
        "raw": raw_config,
        "timeout_key": timeout_key,
        "timeout_value": timeout_value,
        "timeout_ms": timeout_ms,
        "cutoff_key": cutoff_key,
        "cutoff_value": cutoff_value,
        "cutoff_ms": cutoff_ms,
        "boundary": boundary,
        "shard_start": shard_start,
        "time_unit": time_unit,
    }


def write_json(path: Path, value: Any, *, indent: bool = True) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2 if indent else None, sort_keys=True)
        handle.write("\n")
