from __future__ import annotations

import base64
import csv
import io
import json
import math
import re
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .models import (
    Artifact,
    NormalizedInputs,
    ParseRequest,
    Replica,
    ReplicaEvent,
)


_MISSING = object()


def norm_key(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower())


def _get(record: dict[str, Any], aliases: Iterable[str], default: Any = _MISSING) -> Any:
    if not isinstance(record, dict):
        return None if default is _MISSING else default
    normalized = {norm_key(k): v for k, v in record.items()}
    for alias in aliases:
        key = norm_key(alias)
        if key in normalized:
            return normalized[key]
        if alias in record:
            return record[alias]
    value = default
    return None if value is _MISSING else value


def _as_float(value: Any, default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, (int, float)):
        if math.isfinite(float(value)):
            return float(value)
        return default
    text = str(value).strip().replace(",", "")
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        parsed = _parse_datetime(text)
        return parsed if parsed is not None else default


def _as_int(value: Any, default: int = 0) -> int:
    number = _as_float(value, float(default))
    try:
        return int(round(number))
    except (ValueError, OverflowError):
        return default


def _as_bool(value: Any, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "y", "ok", "pass", "passed", "success", "successful", "valid", "ready"}:
        return True
    if text in {"0", "false", "no", "n", "fail", "failed", "invalid", "error", "missing", "rejected"}:
        return False
    return default


_SIZE_RE = re.compile(r"^\s*([0-9]+(?:\.[0-9]+)?)\s*([kmgtpe]?i?b?)?\s*$", re.I)


def parse_size_bytes(value: Any, default: int = 0) -> int:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        return max(0, int(round(float(value))))
    text = str(value).strip().replace(",", "")
    match = _SIZE_RE.match(text)
    if not match:
        return default
    number = float(match.group(1))
    suffix = (match.group(2) or "").lower()
    factors = {
        "": 1,
        "b": 1,
        "k": 1000,
        "kb": 1000,
        "kib": 1024,
        "m": 1000**2,
        "mb": 1000**2,
        "mib": 1024**2,
        "g": 1000**3,
        "gb": 1000**3,
        "gib": 1024**3,
        "t": 1000**4,
        "tb": 1000**4,
        "tib": 1024**4,
    }
    return max(0, int(round(number * factors.get(suffix, 1))))


def _size_with_field(value: Any, field_name: str, default: int = 0) -> int:
    if value is None or value == "":
        return default
    parsed = parse_size_bytes(value, default)
    if isinstance(value, (int, float)):
        field = norm_key(field_name)
        number = float(value)
        if field.endswith("kib") or field.endswith("kb") or field.endswith("kilobytes"):
            return max(0, int(round(number * 1024)))
        if field.endswith("mib") or field.endswith("mb") or field.endswith("megabytes"):
            return max(0, int(round(number * 1024**2)))
        if field.endswith("gib") or field.endswith("gb") or field.endswith("gigabytes"):
            return max(0, int(round(number * 1024**3)))
        if field.endswith("tib") or field.endswith("tb") or field.endswith("terabytes"):
            return max(0, int(round(number * 1024**4)))
    return parsed


def parse_mb(value: Any, field_name: str = "", default: float = 0.0) -> float:
    if value is None or value == "":
        return default
    if isinstance(value, (int, float)):
        number = float(value)
    else:
        text = str(value).strip().replace(",", "")
        match = _SIZE_RE.match(text)
        if not match:
            try:
                number = float(text)
            except ValueError:
                return default
        else:
            number = float(match.group(1))
            suffix = (match.group(2) or "").lower()
            if suffix in {"b", "kb", "kib", "k", "m", "mb", "mib"}:
                if suffix in {"b"}:
                    return number / (1024**2)
                if suffix in {"k", "kb", "kib"}:
                    return number / 1024
                return number
            if suffix in {"g", "gb", "gib"}:
                return number * 1024
            if suffix in {"t", "tb", "tib"}:
                return number * 1024**2
    field = norm_key(field_name)
    if field.endswith(("bytes", "byte")):
        return number / (1024**2)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if field.endswith(("gib", "gb", "gigabytes")):
            return number * 1024
        if field.endswith(("tib", "tb", "terabytes")):
            return number * 1024**2
        if field.endswith(("kib", "kb", "kilobytes")):
            return number / 1024
    return number


def _parse_datetime(text: str) -> float | None:
    candidate = text.strip()
    if not candidate:
        return None
    if candidate.endswith("Z"):
        candidate = candidate[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(candidate)
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%H:%M:%S"):
            try:
                dt = datetime.strptime(candidate, fmt)
                if fmt == "%H:%M:%S":
                    now = datetime.now(timezone.utc)
                    dt = dt.replace(year=now.year, month=now.month, day=now.day, tzinfo=timezone.utc)
                break
            except ValueError:
                continue
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _canonical_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value).strip()


def _normalize_records(records: list[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for item in records:
        if isinstance(item, dict):
            nested = None
            for key in (
                "record", "data", "payload", "fields", "request", "event", "replica",
                "artifact",
            ):
                if isinstance(item.get(key), dict) and len(item) <= 3:
                    nested = item[key]
                    break
            result.append(dict(nested or item))
        else:
            result.append({"value": item})
    return result


def _flatten_json_records(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, list):
        return _normalize_records(value)
    if not isinstance(value, dict):
        return []
    for key in ("records", "items", "rows", "data"):
        nested = value.get(key)
        if isinstance(nested, list):
            return _normalize_records(nested)
    return _normalize_records([value])


_WRAPPER_NAMES = {
    "replicas": ("replicas", "replica_list", "replicaList", "service_replicas", "workers", "instances", "副本", "副本清单"),
    "artifacts": ("artifacts", "artifact_list", "artifactList", "models", "model_artifacts", "versions", "制品", "制品声明", "模型制品"),
    "requests": ("requests", "request_stream", "requestStream", "fragments", "segments", "inspections", "巡检片段", "请求流"),
    "events": ("events", "event_stream", "eventStream", "replica_events", "swaps", "换版事件", "事件"),
}


def _extract_wrapper(value: Any) -> dict[str, list[dict[str, Any]]] | None:
    if not isinstance(value, dict):
        return None
    normalized = {norm_key(k): k for k in value}
    found: dict[str, list[dict[str, Any]]] = {}
    for kind, aliases in _WRAPPER_NAMES.items():
        for alias in aliases:
            actual_key = normalized.get(norm_key(alias))
            if actual_key is not None:
                nested = value[actual_key]
                if isinstance(nested, list):
                    found[kind] = _flatten_json_records(nested)
                    break
                if isinstance(nested, dict):
                    records = _flatten_json_records(nested)
                    if records:
                        found[kind] = records
                        break
    if found:
        return found
    files = value.get("files")
    if isinstance(files, dict):
        return {"files": [{"name": k, "content": v} for k, v in files.items()]}
    if isinstance(files, list):
        return {"files": _normalize_records(files)}
    return None


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "gb18030"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def _detect_structured_text(text: str) -> Any:
    stripped = text.lstrip()
    if not stripped:
        return None
    if stripped[0] in "[{":
        try:
            return json.loads(stripped)
        except json.JSONDecodeError:
            pass
    lines = [line for line in stripped.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if lines and all(line.lstrip().startswith(("{", "[")) for line in lines[: min(5, len(lines))]):
        records: list[Any] = []
        for line in lines:
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                return None
        return records
    return None


def _split_table_line(line: str, delimiter: str | None) -> list[str]:
    if delimiter == "whitespace":
        return re.split(r"\s+", line.strip())
    reader = csv.reader(io.StringIO(line), delimiter=delimiter or ",")
    return next(reader)


def _parse_table(text: str) -> list[dict[str, Any]]:
    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if not lines:
        return []
    candidates: list[tuple[int, str | None]] = []
    for delimiter in (",", "\t", "|", ";", "whitespace"):
        try:
            header = _split_table_line(lines[0], delimiter)
        except csv.Error:
            continue
        if len(header) > 1:
            candidates.append((len(header), delimiter))
    if not candidates:
        return [{"value": line.strip()} for line in lines]
    width, delimiter = max(candidates, key=lambda item: item[0])
    first = _split_table_line(lines[0], delimiter)
    known = {
        "id", "requestid", "replicaid", "artifactid", "segmentid", "segment", "eventtype",
        "arrival", "arrivaltime", "timestamp", "deadline", "sizebytes", "bytes",
        "vrambudgetmb", "maxconcurrency", "checksum", "shards", "swaps", "events",
    }
    header_looks_real = any(norm_key(item) in known for item in first)
    start = 1 if header_looks_real else 0
    if header_looks_real:
        header = [str(item).strip() for item in first]
    else:
        header = [f"column_{index + 1}" for index in range(width)]
    records: list[dict[str, Any]] = []
    for line in lines[start:]:
        try:
            values = _split_table_line(line, delimiter)
        except csv.Error:
            continue
        if len(values) == 1 and width > 1:
            values = re.split(r"\s+", values[0])
        record = {header[i]: values[i] if i < len(values) else "" for i in range(width)}
        records.append(record)
    return records


def _kind_from_name(name: str) -> str | None:
    normalized = norm_key(Path(name).stem)
    if any(token in normalized for token in ("request", "fragment", "inspection", "segmentstream", "巡检片段", "请求流", "片段")):
        return "requests"
    if any(token in normalized for token in ("event", "swap", "rollout", "readiness", "retry", "recycle", "ready", "换版", "事件")):
        return "events"
    if any(token in normalized for token in ("artifact", "model", "version", "checkpoint", "制品", "模型")):
        return "artifacts"
    if any(token in normalized for token in ("replica", "worker", "instance", "pool", "副本")):
        return "replicas"
    return None


def _kind_from_records(records: list[dict[str, Any]]) -> str:
    if not records:
        return "unknown"
    keys = {norm_key(key) for record in records[: min(20, len(records))] for key in record}
    scores = {
        "requests": sum(key in keys for key in (
            "requestid", "segmentid", "segment", "terminalid", "terminal", "arrival", "arrivaltime",
            "deadline", "deadlines", "fragmentsize", "fragmentbytes", "inspections",
        )),
        "events": sum(key in keys for key in (
            "eventtype", "event", "eventtime", "swapstart", "swapend", "oldartifact", "newartifact",
            "fromartifact", "toartifact", "retry", "reclaim", "outcome", "action",
        )),
        "artifacts": sum(key in keys for key in (
            "artifactid", "artifact", "modelsize", "sizebytes", "loadtime", "loadtimep50", "shards",
            "shardcount", "checksum", "sha256", "digest", "vrammb", "residentvrammb",
        )),
        "replicas": sum(key in keys for key in (
            "replicaid", "replica", "vrambudgetmb", "vrambudget", "maxconcurrency", "concurrency",
            "resourcepool", "pool",
        )),
    }
    return max(scores, key=scores.get) if max(scores.values()) > 0 else "unknown"


def _records_from_blob(name: str, data: bytes) -> tuple[str, list[dict[str, Any]]]:
    if zipfile.is_zipfile(io.BytesIO(data)):
        records: list[dict[str, Any]] = []
        kind = _kind_from_name(name) or "unknown"
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            for member in archive.infolist():
                if member.is_dir():
                    continue
                member_kind, member_records = _records_from_blob(member.filename, archive.read(member))
                kind = member_kind if member_kind != "unknown" else kind
                records.extend(member_records)
        return kind, records

    text = _decode_text(data)
    structured = _detect_structured_text(text)
    if structured is not None:
        wrapper = _extract_wrapper(structured)
        if wrapper and len(wrapper) == 1 and "files" not in wrapper:
            kind, records = next(iter(wrapper.items()))
            explicit_kind = _kind_from_name(name)
            return explicit_kind or kind, records
        if wrapper and "files" in wrapper:
            raise ValueError(f"{name}: nested file wrapper is not supported inside a structured file")
        records = _flatten_json_records(structured)
    else:
        records = _parse_table(text)
    kind = _kind_from_name(name) or _kind_from_records(records)
    return kind, records


def parse_uploaded_files(files: list[tuple[str, bytes]]) -> NormalizedInputs:
    buckets: dict[str, list[dict[str, Any]]] = {
        "replicas": [], "artifacts": [], "requests": [], "events": [],
    }
    source_files: list[str] = []
    warnings: list[str] = []
    for name, data in files:
        if not zipfile.is_zipfile(io.BytesIO(data)):
            structured = _detect_structured_text(_decode_text(data))
            wrapper = _extract_wrapper(structured)
            if wrapper and "files" not in wrapper and len(wrapper) > 1:
                for wrapper_kind, wrapper_records in wrapper.items():
                    if wrapper_kind in buckets:
                        buckets[wrapper_kind].extend(wrapper_records)
                source_files.append(name)
                continue
        kind, records = _records_from_blob(name, data)
        if kind == "unknown":
            for record in records:
                record_kind = _kind_from_records([record])
                if record_kind != "unknown":
                    buckets[record_kind].append(record)
        elif kind in buckets:
            buckets[kind].extend(records)
        else:
            warnings.append(f"{name}: ignored {len(records)} unrecognized records")
        source_files.append(name)
    return normalize_records(buckets, warnings, source_files)


def parse_submission_object(payload: Any) -> NormalizedInputs:
    wrapper = _extract_wrapper(payload)
    warnings: list[str] = []
    if wrapper and "files" in wrapper:
        files: list[tuple[str, bytes]] = []
        for index, item in enumerate(wrapper["files"]):
            if not isinstance(item, dict):
                continue
            name = str(_get(item, ("name", "filename", "path"), f"input-{index + 1}.json"))
            content = _get(item, ("content", "text", "data", "body"), "")
            if isinstance(content, str) and _get(item, ("encoding",), "") == "base64":
                raw = base64.b64decode(content)
            elif isinstance(content, str):
                raw = content.encode("utf-8")
            elif isinstance(content, bytes):
                raw = content
            else:
                raw = json.dumps(content, ensure_ascii=False).encode("utf-8")
            files.append((name, raw))
        return parse_uploaded_files(files)

    buckets: dict[str, list[dict[str, Any]]] = {
        "replicas": [], "artifacts": [], "requests": [], "events": [],
    }
    if wrapper:
        for kind, records in wrapper.items():
            if kind in buckets:
                buckets[kind].extend(records)
    else:
        if isinstance(payload, list):
            records = _normalize_records(payload)
            kind = _kind_from_records(records)
            if kind not in buckets:
                raise ValueError("cannot determine record type; include filename hints or wrapper keys")
            buckets[kind].extend(records)
        elif isinstance(payload, dict):
            kind = _kind_from_records([payload])
            if kind not in buckets:
                raise ValueError("cannot determine record type; expected replicas/artifacts/requests/events")
            buckets[kind].append(dict(payload))
        else:
            raise ValueError("unsupported JSON submission")
    return normalize_records(buckets, warnings, [])


def load_paths(paths: list[str] | dict[str, str]) -> NormalizedInputs:
    if isinstance(paths, dict):
        items = list(paths.items())
    else:
        items = [(Path(path).name, path) for path in paths]
    files: list[tuple[str, bytes]] = []
    for name, path in items:
        files.append((name, Path(path).read_bytes()))
    return parse_uploaded_files(files)


def _normalize_replica(record: dict[str, Any], index: int) -> Replica:
    replica_id = _canonical_text(_get(record, (
        "replica_id", "replicaId", "replica", "id", "worker_id", "instance_id", "副本标识", "副本ID",
    ), f"replica-{index + 1}"))
    budget_raw = _get(record, (
        "vram_budget_mb", "vramBudgetMb", "vram_budget", "memory_budget_mb", "memoryBudgetMb",
        "resident_vram_budget_mb", "gpu_memory_mb", "vram_budget_gb", "resident_vram_budget_gb",
        "gpu_memory_gb", "vram_budget_mib", "gpu_vram_budget_mb", "memory_limit_mb",
        "显存预算", "常驻显存预算",
    ), 0)
    budget_field = ""
    for key in record:
        if "budget" in norm_key(key) or "vram" in norm_key(key):
            budget_field = key
            break
    budget_mb = parse_mb(budget_raw, budget_field, 0.0)
    if budget_mb <= 0:
        budget_bytes = _get(record, ("vram_budget_bytes", "memory_budget_bytes", "显存预算字节"), 0)
        budget_mb = parse_size_bytes(budget_bytes) / (1024**2)
    return Replica(
        replica_id=replica_id,
        resource_pool=_canonical_text(_get(record, (
            "resource_pool", "resourcePool", "pool", "pool_id", "pool_name", "资源池",
        ), "default")),
        vram_budget_mb=max(0.0, budget_mb),
        max_concurrency=max(1, _as_int(_get(record, (
            "max_concurrency", "maxConcurrency", "concurrency", "capacity",
            "max_parallel_requests", "max_inflight", "concurrency_limit", "request_capacity",
            "可承载并发数", "并发数",
        ), 1), 1)),
    )


def _checksum_values(record: dict[str, Any]) -> tuple[str, str]:
    expected_raw = _get(record, (
        "checksum_expected", "expected_checksum", "expected_digest", "sha256_expected",
        "digest_expected", "declared_checksum", "sha256", "digest", "checksum",
        "校验摘要", "期望校验摘要",
    ), "")
    actual_raw = _get(record, (
        "checksum_actual", "actual_checksum", "actual_digest", "sha256_actual",
        "digest_actual", "loaded_checksum", "observed_checksum", "received_checksum",
        "实际校验摘要",
    ), "")
    if isinstance(expected_raw, dict):
        actual_raw = actual_raw or _get(expected_raw, ("actual", "loaded", "observed"), "")
        expected_raw = _get(expected_raw, ("expected", "declared", "value", "sha256", "digest"), "")
    expected = _canonical_text(expected_raw)
    actual = _canonical_text(actual_raw)
    if not actual and expected and "->" in expected:
        left, right = expected.split("->", 1)
        expected, actual = left.strip(), right.strip()
    return expected, actual


def _shard_values(record: dict[str, Any]) -> tuple[int, int]:
    expected_raw = _get(record, (
        "expected_shards", "shards_expected", "shard_count", "expected_shard_count",
        "shards_total", "total_shards",
        "num_shards", "shards",
        "分片数", "总分片数",
    ), 0)
    available_raw = _get(record, (
        "available_shards", "shards_available", "loaded_shards", "shards_loaded",
        "received_shards", "shards_received", "present_shards", "shards_present",
        "actual_shards", "shards",
        "已加载分片", "可用分片",
    ), _MISSING)
    expected = 0
    if isinstance(expected_raw, (list, tuple, set, dict)):
        expected = len(expected_raw)
    else:
        expected = _as_int(expected_raw, 0)
    if available_raw is _MISSING:
        available = expected
    elif isinstance(available_raw, (list, tuple, set)):
        available = len(available_raw)
    else:
        available = _as_int(available_raw, expected)
    return max(0, expected), max(0, available)


def _normalize_artifact(record: dict[str, Any], index: int) -> Artifact:
    artifact_id = _canonical_text(_get(record, (
        "artifact_id", "artifactId", "artifact", "model_id", "modelId", "id", "制品标识", "制品ID",
    ), f"artifact-{index + 1}"))
    version = _canonical_text(_get(record, (
        "version", "artifact_version", "model_version", "release", "tag", "版本", "制品版本",
    ), artifact_id))
    size_field = ""
    for key in record:
        nk = norm_key(key)
        if "size" in nk or "bytes" in nk:
            size_field = key
            break
    size_raw = _get(record, (
        "size_bytes", "sizeBytes", "model_bytes", "artifact_bytes", "artifact_size_bytes",
        "file_bytes", "byte_size", "bytes", "file_size", "size",
        "字节规模", "字节数",
    ), 0)
    size_bytes = _size_with_field(size_raw, size_field)
    if size_bytes == 0:
        size_mb_raw = _get(record, ("size_mb", "model_size_mb", "制品大小MB"), None)
        if size_mb_raw is not None:
            size_bytes = int(parse_mb(size_mb_raw, size_field) * 1024**2)
    vram_aliases = (
        "vram_mb", "resident_vram_mb", "gpu_memory_mb", "memory_footprint_mb", "footprint_mb",
        "resident_memory_mb", "model_memory_mb", "vram_gb", "resident_vram_gb",
        "常驻显存", "常驻显存MB",
    )
    vram_raw = _get(record, vram_aliases, None)
    vram_field = "vram_mb"
    if vram_raw is not None:
        normalized = {norm_key(key): key for key in record}
        for alias in vram_aliases:
            if norm_key(alias) in normalized:
                vram_field = normalized[norm_key(alias)]
                break
    if vram_raw is None:
        vram_mb = size_bytes / (1024**2) if size_bytes else 0.0
    else:
        vram_mb = parse_mb(vram_raw, vram_field)
    p50_raw = _get(record, (
        "load_time_p50_ms", "load_p50_ms", "load_time_ms", "load_time",
        "load_time_p50_s", "load_p50_s", "load_time_seconds", "加载耗时P50",
    ), 0.0)
    p95_raw = _get(record, (
        "load_time_p95_ms", "load_p95_ms", "load_time_tail_ms",
        "load_time_p95_s", "load_p95_s", "加载耗时P95",
    ), p50_raw)
    p50 = _as_float(p50_raw, 0.0)
    p95 = _as_float(p95_raw, p50)
    p50_field = next((
        key for key in record
        if "load" in norm_key(key) and ("p50" in norm_key(key) or norm_key(key).endswith("loadtime"))
    ), "")
    seconds_unit = norm_key(_get(record, ("load_time_unit",), "")) in {
        "s", "second", "seconds", "秒",
    }
    if norm_key(p50_field).endswith(("s", "seconds")) or p50_field.endswith("_s"):
        seconds_unit = True
    if seconds_unit:
        p50 *= 1000
        p95 *= 1000
    expected, available = _shard_values(record)
    checksum_expected, checksum_actual = _checksum_values(record)

    serviceable = True
    reason_code = ""
    reason_detail = ""
    explicit_valid = _get(record, ("serviceable", "valid", "available", "可承接"), _MISSING)
    state = _canonical_text(_get(record, ("state", "status", "状态"), "")).lower()
    if explicit_valid is not _MISSING and not _as_bool(explicit_valid, True):
        serviceable = False
        reason_code = "ARTIFACT_NOT_SERVICEABLE"
        reason_detail = f"declaration marks artifact invalid ({state or 'invalid'})"
    elif state in {"failed", "invalid", "rejected", "missing", "unavailable", "broken"}:
        serviceable = False
        reason_code = "ARTIFACT_NOT_SERVICEABLE"
        reason_detail = f"declaration state is {state}"
    if serviceable and expected and available < expected:
        serviceable = False
        reason_code = "ARTIFACT_SHARDS_MISSING"
        reason_detail = f"available shards {available}/{expected}"
    if serviceable and checksum_expected and checksum_actual:
        if checksum_expected.lower() != checksum_actual.lower():
            serviceable = False
            reason_code = "ARTIFACT_CHECKSUM_MISMATCH"
            reason_detail = "expected checksum differs from loaded checksum"
    checksum_ok = _get(record, ("checksum_ok", "checksum_match", "校验通过"), _MISSING)
    if checksum_ok is _MISSING:
        checksum_ok = _get(record, (
            "checksum_valid", "digest_valid", "digest_match", "sha256_valid", "integrity_ok",
        ), _MISSING)
    if serviceable and checksum_ok is not _MISSING and not _as_bool(checksum_ok, True):
        serviceable = False
        reason_code = "ARTIFACT_CHECKSUM_MISMATCH"
        reason_detail = "checksum verification failed"
    shards_ok = _get(record, (
        "shards_ok", "shards_complete", "shard_integrity_ok", "all_shards_loaded",
    ), _MISSING)
    if serviceable and shards_ok is not _MISSING and not _as_bool(shards_ok, True):
        serviceable = False
        reason_code = "ARTIFACT_SHARDS_MISSING"
        reason_detail = "artifact declaration reports incomplete shards"

    initial = _as_bool(_get(record, ("initial", "is_initial", "is_active", "current", "初始版本"), False))
    rank_raw = _get(record, ("rank", "order", "generation", "sequence"), None)
    rank = _as_int(rank_raw, index) if rank_raw is not None else index
    return Artifact(
        artifact_id=artifact_id,
        version=version,
        size_bytes=size_bytes,
        vram_mb=max(0.0, vram_mb),
        load_p50_ms=max(0.0, p50),
        load_p95_ms=max(0.0, p95),
        expected_shards=expected,
        available_shards=available,
        checksum_expected=checksum_expected,
        checksum_actual=checksum_actual,
        serviceable=serviceable,
        reason_code=reason_code,
        reason_detail=reason_detail,
        initial=initial,
        rank=rank,
        raw=dict(record),
    )


_DEADLINE_DURATION_ALIASES = (
    "deadline_s", "sla_s", "timeout_s", "deadline_seconds", "max_latency_s", "期限秒", "调用方期限",
)
_DEADLINE_AT_ALIASES = (
    "deadline_at", "deadline_time", "deadline_timestamp", "expires_at", "due_at", "期限时刻",
)


def _normalize_request(record: dict[str, Any], index: int) -> ParseRequest:
    request_id = _canonical_text(_get(record, (
        "request_id", "requestId", "request", "id", "fragment_id", "片段标识", "请求标识", "请求ID",
    ), f"request-{index + 1}"))
    segment_id = _canonical_text(_get(record, (
        "segment_id", "segmentId", "segment", "segment_code", "section_id", "section",
        "area_id", "area", "zone_id", "zone",
        "区段", "区段标识",
    ), "unknown-segment"))
    terminal_id = _canonical_text(_get(record, (
        "terminal_id", "terminalId", "terminal", "terminal_code", "device_id", "device",
        "camera_id", "终端", "终端标识",
    ), "unknown-terminal"))
    arrival = _as_float(_get(record, (
        "arrival", "arrival_time", "arrival_s", "arrival_ts", "arrived_at", "arrive_at",
        "timestamp", "ts", "logical_time", "logical_ts", "time", "到达时刻", "到达时间",
    ), index / 10.0))
    request_size_field = ""
    for key in record:
        normalized = norm_key(key)
        if "size" in normalized or "bytes" in normalized or "字节" in str(key):
            request_size_field = key
            break
    size_bytes = _size_with_field(_get(record, (
        "size_bytes", "sizeBytes", "fragment_size_bytes", "fragment_bytes", "bytes",
        "fragment_size", "fragment_size_mb", "size_mb", "byte_size", "size",
        "片段字节数", "片段大小",
    ), 0), request_size_field)
    duration_raw = _get(record, _DEADLINE_DURATION_ALIASES, _MISSING)
    at_raw = _get(record, _DEADLINE_AT_ALIASES, _MISSING)
    generic = _get(record, ("deadline", "sla"), _MISSING)
    if at_raw is not _MISSING:
        deadline_at = _as_float(at_raw, arrival + 5.0)
        deadline_s = max(0.0, deadline_at - arrival)
    elif duration_raw is not _MISSING:
        deadline_s = max(0.0, _as_float(duration_raw, 5.0))
        deadline_at = arrival + deadline_s
    elif generic is not _MISSING:
        raw = _as_float(generic, 5.0)
        if raw > arrival and (raw - arrival) < 86400 * 30:
            deadline_at = raw
            deadline_s = max(0.0, deadline_at - arrival)
        else:
            deadline_s = max(0.0, raw)
            deadline_at = arrival + deadline_s
    else:
        deadline_s = 5.0
        deadline_at = arrival + deadline_s
    conclusion = _canonical_text(_get(record, (
        "conclusion", "defect_class", "defect_category", "verdict", "label", "结论", "缺陷类别",
    ), ""))
    old_conclusion = _canonical_text(_get(record, (
        "old_conclusion", "legacy_conclusion", "version_old_conclusion", "旧版结论",
    ), ""))
    new_conclusion = _canonical_text(_get(record, (
        "new_conclusion", "candidate_conclusion", "version_new_conclusion", "新版结论",
    ), ""))
    return ParseRequest(
        request_id=request_id,
        segment_id=segment_id,
        terminal_id=terminal_id,
        size_bytes=max(0, size_bytes),
        arrival_s=arrival,
        deadline_s=deadline_s,
        deadline_at_s=deadline_at,
        source_index=index,
        conclusion=conclusion,
        old_conclusion=old_conclusion,
        new_conclusion=new_conclusion,
        raw=dict(record),
    )


_START_TYPES = {"swapstart", "start", "rolloutstart", "loading", "loadstart", "loadingstart", "开始", "换版开始"}
_END_TYPES = {
    "swapend", "swapcomplete", "deployend", "loaded", "loadend", "ready", "activate", "activated",
    "success", "succeeded", "complete", "completed", "换版结束", "就绪", "加载完成",
}
_RECLAIM_TYPES = {
    "reclaim", "reclaimed", "recycle", "recycled", "unload", "unloaded", "retire", "retired",
    "exit", "exited", "stop", "stopped", "drain", "drained", "回收", "退出",
}
_FAIL_TYPES = {
    "failure", "failed", "fail", "error", "loaderror", "reject", "rejected", "invalid", "失败", "异常",
}
_RETRY_TYPES = {"retry", "retrying", "retrystart", "重试"}
_SWAP_TYPES = {"swap", "rollout", "deploy", "replacement", "replace", "换版"}


def _normalize_event(record: dict[str, Any], index: int) -> ReplicaEvent | None:
    replica_id = _canonical_text(_get(record, (
        "replica_id", "replicaId", "replica", "worker_id", "instance_id", "实例标识",
        "副本标识", "副本ID",
    ), ""))
    raw_type = _canonical_text(_get(record, (
        "event_type", "eventType", "type", "event", "action", "kind", "事件类型", "动作",
    ), "")).lower()
    event_type = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", raw_type)
    if not event_type:
        if _get(record, ("done_at", "end_time", "completed_at"), None) is not None:
            event_type = "swapend"
        elif _get(record, ("start_time", "started_at"), None) is not None:
            event_type = "swapstart"
    time_raw = _get(record, (
        "time", "timestamp", "event_time", "logical_time", "at", "when", "ready_at",
        "activated_at", "reclaimed_at", "failed_at", "时刻", "事件时刻",
    ), None)
    start_raw = _get(record, (
        "start", "start_time", "started_at", "swap_start", "load_start", "换版开始", "开始时刻",
    ), None)
    end_raw = _get(record, (
        "end", "end_time", "completed_at", "done_at", "swap_end", "ready_at", "activated_at",
        "换版结束", "结束时刻", "就绪时刻",
    ), None)
    time_s = _as_float(time_raw, _as_float(start_raw, index / 10.0))
    start_s = _as_float(start_raw, time_s) if start_raw is not None else None
    end_s = _as_float(end_raw, time_s) if end_raw is not None else None
    if end_s is None and event_type in _SWAP_TYPES and _get(record, ("duration_s", "duration"), None) is not None:
        duration = _as_float(_get(record, ("duration_s", "duration")), 0.0)
        end_s = _as_float(start_raw, time_s) + duration
        time_s = end_s
    old_id = _canonical_text(_get(record, (
        "old_artifact_id", "from_artifact_id", "from_artifact", "old_artifact", "previous_artifact",
        "old_version", "from_version", "current_artifact", "current_version",
        "old_model", "from_model", "source_artifact",
        "旧制品", "旧版本",
    ), ""))
    new_id = _canonical_text(_get(record, (
        "new_artifact_id", "to_artifact_id", "to_artifact", "new_artifact", "target_artifact",
        "new_version", "to_version", "target_version", "deployed_artifact",
        "new_model", "to_model", "destination_artifact",
        "artifact_id", "artifact", "version", "新制品", "新版本", "制品标识",
    ), ""))
    if replica_id and not new_id and event_type in (_START_TYPES | _END_TYPES) and norm_key(_get(record, ("model",), "")):
        new_id = _canonical_text(_get(record, ("model",), ""))
    status = _canonical_text(_get(record, ("status", "result", "outcome", "状态", "结果"), "")).lower()
    reason = _canonical_text(_get(record, (
        "reason", "reason_code", "error", "error_code", "message", "业务原因码", "原因",
    ), ""))
    event_type = _classify_event_type(event_type, raw_type)
    return ReplicaEvent(
        replica_id=replica_id,
        event_type=event_type,
        time_s=time_s,
        start_s=start_s,
        end_s=end_s,
        old_artifact_id=old_id,
        new_artifact_id=new_id,
        artifact_id=new_id,
        status=status,
        reason=reason,
        raw=dict(record),
    )


def _classify_event_type(event_type: str, raw_type: str) -> str:
    normalized = norm_key(raw_type or event_type)
    if not normalized:
        return event_type
    if "retry" in normalized or "重试" in normalized:
        if any(word in normalized for word in (
            "fail", "error", "reject", "invalid", "失败", "异常",
        )):
            return "failed"
        if any(word in normalized for word in (
            "success", "ready", "activate", "complete", "ok", "成功", "就绪",
        )):
            return "ready"
        return "retry"
    if any(word in normalized for word in (
        "reclaim", "recycle", "unload", "retire", "exit", "drain", "回收", "退出",
    )):
        return "reclaim"
    if any(word in normalized for word in (
        "fail", "error", "reject", "invalid", "corrupt", "失败", "异常",
    )):
        return "failed"
    if "ready" in normalized or "activate" in normalized or "就绪" in normalized:
        return "ready"
    if any(word in normalized for word in (
        "swapend", "rolloutend", "deployend", "loadend", "complete", "finished",
    )):
        return "swapend"
    if any(word in normalized for word in (
        "swapstart", "rolloutstart", "deploystart", "loadstart", "loading", "开始",
    )):
        return "swapstart"
    if any(word in normalized for word in ("swap", "rollout", "deploy", "replace", "换版")):
        return "swap"
    return event_type


def _dedupe_requests(requests: list[ParseRequest]) -> tuple[list[ParseRequest], int]:
    seen: set[str] = set()
    result: list[ParseRequest] = []
    duplicates = 0
    for request in requests:
        if request.request_id in seen:
            duplicates += 1
            continue
        seen.add(request.request_id)
        result.append(request)
    return result, duplicates


def _expand_event_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    expanded: list[dict[str, Any]] = []
    for record in records:
        nested: list[Any] | None = None
        nested_key = ""
        normalized = {norm_key(key): key for key in record}
        for key in ("events", "event_list", "swaps", "transitions"):
            actual = normalized.get(norm_key(key))
            if actual is not None and isinstance(record[actual], list):
                nested = record[actual]
                nested_key = actual
                break
        if nested is None:
            expanded.append(record)
            continue
        defaults = {
            key: value
            for key, value in record.items()
            if key != nested_key and not isinstance(value, (list, dict))
        }
        for event in nested:
            if isinstance(event, dict):
                expanded.append({**defaults, **event})
    return expanded


def _expand_request_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    expanded: list[dict[str, Any]] = []
    for record in records:
        nested: list[Any] | None = None
        nested_key = ""
        normalized = {norm_key(key): key for key in record}
        for key in ("requests", "fragments", "inspections", "pieces"):
            actual = normalized.get(norm_key(key))
            if actual is not None and isinstance(record[actual], list):
                nested = record[actual]
                nested_key = actual
                break
        if nested is None:
            expanded.append(record)
            continue
        defaults = {
            key: value
            for key, value in record.items()
            if key != nested_key and not isinstance(value, (list, dict))
        }
        for request in nested:
            if isinstance(request, dict):
                expanded.append({**defaults, **request})
    return expanded


def normalize_records(
    buckets: dict[str, list[dict[str, Any]]],
    warnings: list[str] | None = None,
    source_files: list[str] | None = None,
) -> NormalizedInputs:
    warnings = list(warnings or [])
    replicas = [_normalize_replica(record, i) for i, record in enumerate(buckets.get("replicas", []))]
    artifacts = [_normalize_artifact(record, i) for i, record in enumerate(buckets.get("artifacts", []))]
    request_records = _expand_request_records(buckets.get("requests", []))
    requests = [
        _normalize_request(record, i)
        for i, record in enumerate(request_records)
    ]
    events: list[ReplicaEvent] = []
    event_records = _expand_event_records(buckets.get("events", []))
    for i, record in enumerate(event_records):
        event = _normalize_event(record, i)
        if event is not None:
            events.append(event)

    if not replicas:
        replicas = [Replica(f"replica-{i + 1}", "default", 0.0, 1) for i in range(3)]
        warnings.append("replica list missing; synthesized 3 replicas")
    replica_ids = {replica.replica_id for replica in replicas}
    for event in events:
        if event.replica_id and event.replica_id not in replica_ids:
            replicas.append(Replica(event.replica_id, "discovered", 0.0, 1))
            replica_ids.add(event.replica_id)
            warnings.append(f"replica {event.replica_id} discovered from events")
    if not artifacts:
        warnings.append("artifact declarations missing")
    artifact_refs: dict[str, str] = {}
    for artifact in artifacts:
        artifact_refs.setdefault(artifact.artifact_id, artifact.artifact_id)
        artifact_refs.setdefault(artifact.version, artifact.artifact_id)
    for event in events:
        if event.old_artifact_id:
            event.old_artifact_id = artifact_refs.get(
                event.old_artifact_id, event.old_artifact_id
            )
        if event.new_artifact_id:
            event.new_artifact_id = artifact_refs.get(
                event.new_artifact_id, event.new_artifact_id
            )
            event.artifact_id = event.new_artifact_id
    artifact_ids = {artifact.artifact_id for artifact in artifacts}
    for event in events:
        for artifact_id in (event.old_artifact_id, event.new_artifact_id):
            if artifact_id and artifact_id not in artifact_ids:
                artifacts.append(Artifact(
                    artifact_id=artifact_id,
                    version=artifact_id,
                    rank=len(artifacts),
                    raw={"artifact_id": artifact_id, "discovered_from_event": True},
                ))
                artifact_ids.add(artifact_id)
                warnings.append(f"artifact {artifact_id} discovered from events")
    if not requests:
        raise ValueError("request stream is empty")
    requests, duplicate_count = _dedupe_requests(requests)
    if duplicate_count:
        warnings.append(f"ignored {duplicate_count} duplicate request_id records")
    requests.sort(key=lambda item: (item.arrival_s, item.source_index))
    events.sort(key=lambda item: (item.time_s, item.replica_id))

    artifacts.sort(key=lambda item: (item.rank, item.artifact_id))
    for index, artifact in enumerate(artifacts):
        if artifact.rank == index:
            continue
    return NormalizedInputs(
        replicas=replicas,
        artifacts=artifacts,
        requests=requests,
        events=events,
        warnings=warnings,
        duplicate_request_ids=duplicate_count,
        source_files=list(source_files or []),
    )
