from __future__ import annotations

import json
import resource
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator


OBJECT_ALIASES: dict[str, set[str]] = {
    "evaluation_dimension": {
        "evaluation_dimension",
        "evaluation-dimension",
        "evaluationdimension",
        "dimension",
        "dimensions",
        "eval_dimension",
        "评测维度表",
        "评测维度",
        "维度表",
    },
    "submission_batch": {
        "submission_batch",
        "submission-batch",
        "submissionbatch",
        "submission",
        "submissions",
        "submission_records",
        "submit_batch",
        "提交批表",
        "提交批",
        "提交表",
        "提交记录",
        "提交记录清单",
    },
    "processing_queue": {
        "processing_queue",
        "processing-queue",
        "processingqueue",
        "queue",
        "queues",
        "queue_entries",
        "处理队列",
        "处理队列表",
        "队列",
        "队列条目",
        "处理队列条目",
    },
    "audio_annotation": {
        "audio_annotation",
        "audio-annotation",
        "audio_annotations",
        "annotation",
        "annotations",
        "音频标注表",
        "音频标注",
    },
}

OBJECT_TABLES: dict[str, str] = {
    "evaluation_dimension": "dimension_record",
    "submission_batch": "submission_record",
    "processing_queue": "queue_entry",
    "audio_annotation": "audio_annotation",
}

ROLE_HINTS: dict[str, tuple[str, ...]] = {
    "changes": ("结构变更流水", "schema_change", "schema_changes", "change_stream", "changes", "change", "ddl"),
    "generations": ("代次发布时刻", "代次发布", "generation", "generations", "release", "releases"),
    "queries": ("查询请求清单", "查询请求", "query_request", "query_requests", "queries", "query"),
    "submissions": ("提交记录", "提交批记录", "submission_record", "submission_records", "submissions", "submission_batch"),
    "queues": ("处理队列条目", "处理队列", "queue_entry", "queue_entries", "queues", "queue"),
    "dimensions": ("评测维度记录", "维度记录", "dimension_record", "dimension_records", "dimensions", "evaluation_dimension"),
    "initial_catalog": ("初始对象目录", "初始目录", "initial_catalog", "base_catalog", "catalog_initial", "schema_initial"),
    "truth": ("生成真值", "真值", "ground_truth", "truth", "expected"),
}


def normalize_key(value: Any) -> str:
    text = str(value or "").strip().lower()
    if text and all(char.isalnum() or char == "_" for char in text):
        return text
    for char in (" ", "-", "/", "\\", ".", "（", "）", "(", ")"):
        text = text.replace(char, "_")
    while "__" in text:
        text = text.replace("__", "_")
    return text.strip("_")


CANONICAL_OBJECT_LOOKUP: dict[str, str] = {}
for _canonical, _aliases in OBJECT_ALIASES.items():
    CANONICAL_OBJECT_LOOKUP[normalize_key(_canonical)] = _canonical
    for _alias in _aliases:
        CANONICAL_OBJECT_LOOKUP[normalize_key(_alias)] = _canonical
        CANONICAL_OBJECT_LOOKUP[str(_alias).strip()] = _canonical


def canonical_object(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return CANONICAL_OBJECT_LOOKUP.get(text) or CANONICAL_OBJECT_LOOKUP.get(normalize_key(text))


def first_present(record: dict[str, Any], keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]
    return default


def parse_logic_time(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip()
    if text.lstrip("-").isdigit():
        return int(text)
    iso = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(iso)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    except ValueError:
        digits = "".join(ch for ch in text if ch.isdigit())
        return int(digits) if digits else None


def pick(record: dict[str, Any], keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]
    normalized = {normalize_key(k): v for k, v in record.items()}
    for key in keys:
        normalized_key = normalize_key(key)
        if normalized_key in normalized and normalized[normalized_key] is not None:
            return normalized[normalized_key]
    return default


def read_json_records(path: str | Path) -> Iterator[dict[str, Any]]:
    file_path = Path(path)
    suffix = file_path.suffix.lower()
    if suffix == ".jsonl" or suffix == ".ndjson" or suffix == ".txt":
        with file_path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"invalid JSONL at {file_path}:{line_number}: {exc}") from exc
                if isinstance(value, dict):
                    yield value
                else:
                    yield {"_record": value, "_source_line": line_number}
        return

    value = json.loads(file_path.read_text(encoding="utf-8"))
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                yield item
        return
    if isinstance(value, dict):
        for key in ("records", "items", "rows", "changes", "generations", "queries", "submissions", "queue_entries", "dimensions"):
            candidate = value.get(key)
            if isinstance(candidate, list):
                for item in candidate:
                    if isinstance(item, dict):
                        yield item
                return
        yield value


def write_jsonl(path: str | Path, records: Iterable[dict[str, Any]]) -> int:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with file_path.open("w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
            count += 1
    return count


def write_json(path: str | Path, value: Any) -> None:
    file_path = Path(path)
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def read_json(path: str | Path, default: Any = None) -> Any:
    file_path = Path(path)
    if not file_path.exists():
        return default
    return json.loads(file_path.read_text(encoding="utf-8"))


def discover_inputs(input_dir: str | Path) -> dict[str, Path]:
    root = Path(input_dir)
    discovered: dict[str, Path] = {}
    candidates: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if path.suffix.lower() not in {".json", ".jsonl", ".ndjson", ".txt"}:
            continue
        if any(part in {".git", "__pycache__", ".tmp"} for part in path.parts):
            continue
        candidates.append(path)

    for role, hints in ROLE_HINTS.items():
        best: Path | None = None
        best_rank = 10_000
        for path in candidates:
            name = normalize_key(path.stem)
            for rank, hint in enumerate(hints):
                normalized_hint = normalize_key(hint)
                if name == normalized_hint or name.startswith(normalized_hint + "_") or normalized_hint in name:
                    if rank < best_rank:
                        best = path
                        best_rank = rank
                    break
        if best is not None:
            discovered[role] = best
    return discovered


def peak_rss_mib() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0, 2)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def quote_identifier(name: str) -> str:
    if not name or not all(ch.isalnum() or ch == "_" for ch in name):
        raise ValueError(f"unsafe identifier: {name!r}")
    return '"' + name.replace('"', '""') + '"'
