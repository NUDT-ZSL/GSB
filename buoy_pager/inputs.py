from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .contract import (
    EVENT_ALIASES,
    FIELD_ALIASES,
    REQUEST_ALIASES,
    Threshold,
    QueryRequest,
    alias_get,
    expand_station_scope,
    normalize_event,
    normalize_kinds,
    normalize_record,
    parse_number,
    parse_timestamp,
)
from .util import safe_int

TABLE_SUFFIXES = {".jsonl", ".ndjson", ".json", ".csv", ".tsv", ".txt", ".log"}


def canonical_source_path(source: str | Path, root: str | Path) -> str:
    source_path = Path(source)
    if not source_path.is_absolute():
        source_path = Path.cwd() / source_path
    root_path = Path(root).resolve()
    try:
        return source_path.resolve().relative_to(root_path).as_posix()
    except ValueError:
        return str(source_path)


@dataclass
class InputBundle:
    root: Path
    observation_paths: list[Path]
    threshold_paths: list[Path]
    request_paths: list[Path]
    event_paths: list[Path]
    manifest_path: Path | None = None

    @property
    def has_core_inputs(self) -> bool:
        return bool(self.observation_paths and self.request_paths and self.event_paths)


def _role_score(path: Path) -> tuple[str, int]:
    text = str(path).replace("\\", "/").lower()
    name = path.name.lower()
    score = 0
    role = ""
    if re.search(r"threshold|阈值|门限|参数", text):
        role, score = "threshold", score + 100
    if re.search(r"request|请求|申请|拉取清单", text):
        role, score = "request", score + 100
    if re.search(r"event|事件|消费|流水", text) and not re.search(r"trace", text):
        role, score = "event", score + 100
    if re.search(r"observation|observations|观测|浮标记录|records?/|record_", text):
        role, score = "observation", score + 80
    if re.search(r"station=|site=|buoy=|/station[_-]|站点|浮标", text):
        score += 20
    if re.search(r"date=|\d{4}-\d{2}-\d{2}", text):
        score += 10
    if name in {"records.jsonl", "observations.jsonl", "observation_records.jsonl", "data.jsonl"}:
        role, score = "observation", score + 50
    if name in {"requests.jsonl", "request_list.jsonl", "requests.json"}:
        role, score = "request", score + 50
    if name in {"consumption_events.jsonl", "events.jsonl", "event_stream.jsonl"}:
        role, score = "event", score + 50
    if name in {"channel_thresholds.jsonl", "thresholds.jsonl", "thresholds.csv", "channel_params.csv"}:
        role, score = "threshold", score + 50
    return role, score


def discover_inputs(root: str | Path) -> InputBundle:
    root = Path(root).resolve()
    if not root.exists():
        raise FileNotFoundError(f"input directory does not exist: {root}")
    files = [path for path in root.rglob("*") if path.is_file() and path.suffix.lower() in TABLE_SUFFIXES]
    roles: dict[str, list[tuple[int, Path]]] = {"observation": [], "threshold": [], "request": [], "event": []}
    for path in files:
        if any(part in {".snapshot", "snapshot", "output", "results", "ledgers", "spool", "__pycache__"} for part in path.parts):
            continue
        role, score = _role_score(path)
        if role:
            roles[role].append((score, path))

    preferred = {
        "observation": ["observations", "observation", "records", "观测", "观测记录", "data"],
        "threshold": ["thresholds", "threshold", "params", "parameters", "阈值", "参数"],
        "request": ["requests", "request", "请求"],
        "event": ["events", "event", "消费事件", "事件流"],
    }
    selected: dict[str, list[Path]] = {key: [] for key in roles}
    for role, candidates in roles.items():
        if not candidates:
            continue
        preferred_matches = [
            path for _, path in candidates
            if any(token in str(path).replace("\\", "/").lower() for token in preferred[role])
        ]
        pool = preferred_matches or [path for _, path in candidates]
        selected[role] = sorted(pool, key=lambda p: (str(p), p.name))

    manifest_candidates = list(root.rglob("dataset_manifest.json")) + [root / "manifest.json"]
    manifest_path = next((path for path in manifest_candidates if path.is_file()), None)
    return InputBundle(
        root=root,
        observation_paths=selected["observation"],
        threshold_paths=selected["threshold"],
        request_paths=selected["request"],
        event_paths=selected["event"],
        manifest_path=manifest_path,
    )


def read_table_rows(path: str | Path) -> Iterator[dict[str, Any]]:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".json" or suffix == ".jsonl" or suffix == ".ndjson" or suffix == ".txt" or suffix == ".log":
        text = path.read_text(encoding="utf-8-sig")
        stripped = text.lstrip()
        if suffix == ".json" or (stripped.startswith("[") or stripped.startswith("{")):
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                value = None
            if isinstance(value, list):
                for row in value:
                    if isinstance(row, dict):
                        yield row
                return
            if isinstance(value, dict):
                for key in ("records", "rows", "data", "items", "observations", "requests", "events"):
                    if isinstance(value.get(key), list):
                        for row in value[key]:
                            if isinstance(row, dict):
                                yield row
                        return
                yield value
                return
        for line_number, line in enumerate(text.splitlines(), 1):
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                if "\t" in line or "," in line:
                    dialect = "excel-tab" if "\t" in line else "excel"
                    reader = csv.DictReader([line], dialect=dialect)
                    for row in reader:
                        yield {k: (v.strip() if isinstance(v, str) else v) for k, v in row.items() if k is not None}
                    continue
                raise ValueError(f"cannot parse table row {path}:{line_number}")
            if isinstance(row, dict):
                yield row
        return

    delimiter = "\t" if suffix == ".tsv" else ","
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, delimiter=delimiter)
        for row in reader:
            yield {key: (value.strip() if isinstance(value, str) else value) for key, value in row.items() if key is not None}


def infer_path_context(path: str | Path) -> dict[str, Any]:
    text = str(path).replace("\\", "/")
    context: dict[str, Any] = {}
    station_match = re.search(r"(?:station|site|buoy|station_id|站点|浮标编号|浮标)[=/_\-:：]+([A-Za-z0-9][A-Za-z0-9_-]*)", text, re.IGNORECASE)
    if station_match:
        context["station_id"] = station_match.group(1)
    channel_match = re.search(r"(?:channel|channel_id|parameter|param|通道|参数)[=/_\-:：]+([A-Za-z0-9_][A-Za-z0-9_-]*)", text, re.IGNORECASE)
    if channel_match:
        context["channel"] = channel_match.group(1)
    date_match = re.search(r"(?:date[=/_\-:：]+)?(\d{4})[-_/](\d{1,2})[-_/](\d{1,2})", text)
    if date_match:
        year, month, day = date_match.groups()
        context["date"] = f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
        context["observed_ts"] = parse_timestamp(context["date"])
    return context


def iter_normalized_observations(paths: list[Path]) -> Iterator[dict[str, Any]]:
    line_counter = 0
    for path in sorted(paths, key=lambda p: str(p)):
        context = infer_path_context(path)
        source_line = 0
        for raw in read_table_rows(path):
            source_line += 1
            line_counter += 1
            record = normalize_record(raw, source_file=str(path), source_line=source_line, context=context)
            record["_source_order"] = line_counter
            yield record


def load_thresholds(paths: list[Path]) -> dict[tuple[str, str], Threshold]:
    thresholds: dict[tuple[str, str], Threshold] = {}
    for path in paths:
        for row in read_table_rows(path):
            station = str(alias_get(row, "station_id", FIELD_ALIASES) or "*").strip() or "*"
            channel = str(alias_get(row, "channel", FIELD_ALIASES) or "*").strip() or "*"
            limit_value = alias_get(row, "limit", {
                "limit": {"threshold", "threshold_value", "limit", "value", "threshold_limit", "阈值", "门限", "限值"},
                **FIELD_ALIASES,
            })
            if limit_value in (None, ""):
                upper = alias_get(row, "upper_threshold", {"upper_threshold": {"upper_threshold", "upper_limit", "max_threshold", "upper", "上限", "上限阈值"}})
                lower = alias_get(row, "lower_threshold", {"lower_threshold": {"lower_threshold", "lower_limit", "min_threshold", "lower", "下限", "下限阈值"}})
                if upper not in (None, ""):
                    limit_value, operator = upper, ">"
                elif lower not in (None, ""):
                    limit_value, operator = lower, "<"
                else:
                    continue
            else:
                operator = str(alias_get(row, "operator", {
                    "operator": {"operator", "op", "comparison", "compare", "direction", "rule", "比较符", "运算符", "方向", "判定方向"},
                }) or ">").strip()
            limit = parse_number(limit_value)
            if limit is None:
                continue
            direction = str(alias_get(row, "direction", {"direction": {"direction", "operator", "op", "compare", "比较", "方向"}}) or "").lower()
            if direction in {"low", "lower", "below", "lt", "<", "下限", "低"}:
                operator = "<"
            elif direction in {"high", "upper", "above", "gt", ">", "上限", "高"}:
                operator = ">"
            unit = str(alias_get(row, "unit", {"unit": {"unit", "units", "uom", "单位"}}) or "")
            thresholds[(station, channel)] = Threshold(station, channel, limit, operator, unit)
            if station != "*":
                thresholds.setdefault(("*", channel), Threshold("*", channel, limit, operator, unit))
    return thresholds


def _date_end_exclusive(value: Any) -> int:
    parsed = parse_timestamp(value)
    if parsed is None:
        raise ValueError(f"invalid end time: {value!r}")
    text = str(value).strip()
    if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", text):
        parsed += 24 * 3600 * 1000
    return parsed


def request_from_row(row: dict[str, Any], order: int) -> QueryRequest:
    request_id = str(alias_get(row, "request_id", REQUEST_ALIASES) or f"R{order:04d}")
    start_value = alias_get(row, "start_at", REQUEST_ALIASES)
    end_value = alias_get(row, "end_at", REQUEST_ALIASES)
    start_ts = parse_timestamp(start_value)
    end_ts = _date_end_exclusive(end_value)
    if start_ts is None:
        raise ValueError(f"request {request_id} missing valid start time")
    if end_ts <= start_ts:
        raise ValueError(f"request {request_id} end time must be after start time")
    stations = expand_station_scope(alias_get(row, "station_ids", REQUEST_ALIASES))
    channels_raw = alias_get(row, "channels", REQUEST_ALIASES)
    channels = expand_station_scope(channels_raw) if channels_raw not in (None, "") else None
    page_size = max(1, safe_int(alias_get(row, "page_size", REQUEST_ALIASES), 256))
    memory_bytes = safe_int(alias_get(row, "memory_limit_bytes", REQUEST_ALIASES), 8 * 1024 * 1024)
    mib = alias_get(row, "memory_limit_mib", REQUEST_ALIASES)
    if mib not in (None, ""):
        memory_bytes = max(1, int(float(str(mib)) * 1024 * 1024))
    inflight = max(1, safe_int(alias_get(row, "max_inflight_shards", REQUEST_ALIASES), 4))
    retained_limit = max(inflight, safe_int(alias_get(row, "retained_shard_limit", REQUEST_ALIASES), inflight * 2))
    seed = safe_int(alias_get(row, "seed", REQUEST_ALIASES), 0)
    return QueryRequest(
        request_id=request_id,
        station_ids=stations,
        channels=channels,
        start_ts=start_ts,
        end_ts=end_ts,
        kinds=normalize_kinds(alias_get(row, "kinds", REQUEST_ALIASES)),
        page_size=page_size,
        memory_limit_bytes=memory_bytes,
        max_inflight_shards=inflight,
        retained_shard_limit=retained_limit,
        seed=seed,
        raw=row,
    )


def load_requests(paths: list[Path]) -> list[QueryRequest]:
    requests: list[QueryRequest] = []
    seen: set[str] = set()
    order = 0
    for path in sorted(paths, key=lambda p: str(p)):
        for row in read_table_rows(path):
            order += 1
            request = request_from_row(row, order)
            if request.request_id in seen:
                raise ValueError(f"duplicate request_id: {request.request_id}")
            seen.add(request.request_id)
            requests.append(request)
    if not requests:
        raise ValueError("no analyst requests found")
    return requests


def load_events(paths: list[Path]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    order = 0
    for path in sorted(paths, key=lambda p: str(p)):
        for row in read_table_rows(path):
            order += 1
            events.append(normalize_event(row, order))
    events.sort(key=lambda event: (int(event["logical_time"]), int(event["order"])))
    for index, event in enumerate(events, 1):
        event["order"] = index
    return events


def load_bundle(input_dir: str | Path) -> tuple[InputBundle, dict[tuple[str, str], Threshold], list[QueryRequest], list[dict[str, Any]]]:
    bundle = discover_inputs(input_dir)
    thresholds = load_thresholds(bundle.threshold_paths)
    requests = load_requests(bundle.request_paths)
    events = load_events(bundle.event_paths)
    return bundle, thresholds, requests, events
