from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .model import (
    Config,
    ConfigError,
    InputError,
    LoadedInputs,
    Phase,
    Request,
    RollbackSpec,
    Version,
    version_alias_index,
)


REQUEST_ID_FIELDS = (
    "request_id",
    "requestid",
    "req_id",
    "reqid",
    "id",
    "请求标识",
    "请求id",
    "请求编号",
)
ARRIVAL_FIELDS = (
    "arrival_tick",
    "arrival_time",
    "arrival",
    "logical_arrival_tick",
    "arrival_logical_time",
    "tick",
    "logical_time",
    "time",
    "到达时刻",
    "逻辑到达时刻",
    "逻辑时刻",
)
CLASS_FIELDS = ("class_id", "classid", "class", "class_name", "cohort", "班级", "班级标识")
DURATION_FIELDS = (
    "video_duration",
    "video_duration_seconds",
    "duration_seconds",
    "duration",
    "视频时长",
)
PRIORITY_FIELDS = ("priority", "priority_level", "优先级", "优先级等级")
REQUEST_VERSION_FIELDS = (
    "requested_version",
    "request_version",
    "model_version",
    "version_id",
    "version",
    "版本",
)

VERSION_ID_FIELDS = (
    "version_id",
    "versionid",
    "model_version",
    "version",
    "name",
    "id",
    "版本标识",
    "版本",
)
VERSION_MEMORY_FIELDS = (
    "peak_memory_mib",
    "memory_mib",
    "peak_rss_mib",
    "rss_mib",
    "footprint_mib",
    "peak_memory_mb",
    "memory_mb",
    "peak_memory_gib",
    "memory_gib",
    "peak_memory_bytes",
    "memory_bytes",
    "peak_memory",
    "memory",
    "单次评分峰值内存占用",
    "峰值内存",
)
VERSION_INIT_FIELDS = (
    "init_ticks",
    "initialization_ticks",
    "initialization_time",
    "init_time",
    "warmup_ticks",
    "load_ticks",
    "load_time_ticks",
    "初始化占用逻辑时刻数",
    "初始化时刻数",
)
VERSION_ALIAS_FIELDS = (
    "aliases",
    "alias",
    "version_aliases",
    "version_alias",
    "model_aliases",
    "别名",
    "版本别名",
)

MEMORY_LIMIT_FIELDS = (
    "memory_limit_mib",
    "process_memory_limit_mib",
    "memory_cap_mib",
    "memory_limit_mb",
    "process_memory_limit_mb",
    "memory_limit_gib",
    "process_memory_limit_gib",
    "memory_limit_bytes",
    "process_memory_limit_bytes",
    "memory_limit",
    "process_memory_limit",
    "memory_cap",
    "max_memory_mib",
    "memory_budget_mib",
    "rss_limit_mib",
    "process_rss_limit_mib",
    "limit_mib",
    "进程内存上限",
    "进程内存上限声明",
    "内存上限",
)
PHASE_FIELDS = (
    "phases",
    "stages",
    "rollout",
    "rollout_stages",
    "rollout_phases",
    "phase_list",
    "阶段",
    "阶段列表",
    "各阶段",
    "切流阶段",
)
ROLLBACK_FIELDS = (
    "rollbacks",
    "rollback_events",
    "fallbacks",
    "回退",
    "回退列表",
    "回退记录",
)


def _norm_key(value: Any) -> str:
    text = str(value).strip().casefold()
    text = re.sub(r"[\s_\-:/]+", "", text)
    return text


_NORMALIZED_FIELD_CACHE: dict[tuple[str, ...], dict[str, str]] = {}


def _field_index(names: Sequence[str]) -> dict[str, str]:
    key = tuple(names)
    cached = _NORMALIZED_FIELD_CACHE.get(key)
    if cached is not None:
        return cached
    result: dict[str, str] = {}
    for name in names:
        result[_norm_key(name)] = name
    _NORMALIZED_FIELD_CACHE[key] = result
    return result


def pick(mapping: Mapping[str, Any], names: Sequence[str]) -> tuple[Any, str | None]:
    if not isinstance(mapping, Mapping):
        return None, None
    normalized = {_norm_key(key): key for key in mapping}
    for name in names:
        actual = normalized.get(_norm_key(name))
        if actual is not None:
            return mapping[actual], str(actual)
    return None, None


def _as_float(value: Any, field_name: str) -> float:
    if isinstance(value, bool):
        raise InputError(f"{field_name} must be numeric, got boolean")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        result = float(value)
    else:
        text = str(value).strip()
        if not text:
            raise InputError(f"{field_name} is empty")
        match = re.search(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", text)
        if not match:
            raise InputError(f"{field_name} is not numeric: {value!r}")
        result = float(match.group(0))
    if not math.isfinite(result):
        raise InputError(f"{field_name} must be finite")
    return result


_UNIT_RE = re.compile(r"([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*([a-zA-Z]+)?")


def _memory_to_mib(value: Any, field_name: str = "") -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        unit = ""
    else:
        text = str(value).strip()
        match = _UNIT_RE.search(text)
        if not match:
            raise InputError(f"{field_name or 'memory'} is not a memory quantity: {value!r}")
        number = float(match.group(1))
        unit = (match.group(2) or "").casefold()
    key = _norm_key(field_name)
    if unit in {"b", "byte", "bytes"} or "bytes" in key:
        number /= 1024.0 * 1024.0
    elif unit in {"kib", "kb"} or "kib" in key or "kilobyte" in key:
        number /= 1024.0
    elif unit in {"gib", "gb"} or "gib" in key or "gigabyte" in key:
        number *= 1024.0
    if not math.isfinite(number) or number < 0:
        raise InputError(f"{field_name or 'memory'} must be finite and non-negative")
    return number


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    return str(value).strip().casefold() in {"1", "true", "yes", "y", "on", "是", "启用"}


def read_any(path: str | Path) -> tuple[Any, str]:
    path = Path(path)
    if not path.exists():
        raise InputError(f"input file does not exist: {path}")
    suffix = path.suffix.casefold()
    if suffix == ".csv":
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle)), "csv"
    if suffix in {".jsonl", ".ndjson"}:
        records: list[Any] = []
        with path.open("r", encoding="utf-8-sig") as handle:
            for line_no, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise InputError(f"{path}:{line_no}: invalid JSON: {exc}") from exc
        return records, "jsonl"
    if suffix == ".json":
        try:
            with path.open("r", encoding="utf-8-sig") as handle:
                return json.load(handle), "json"
        except json.JSONDecodeError as exc:
            raise InputError(f"{path}: invalid JSON: {exc}") from exc
    # A few local workflows use extensionless JSON/JSONL files.
    text = path.read_text(encoding="utf-8-sig")
    try:
        return json.loads(text), "json"
    except json.JSONDecodeError:
        records = []
        for line_no, line in enumerate(text.splitlines(), 1):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise InputError(f"{path}:{line_no}: unsupported input format") from exc
        return records, "jsonl"


def _unwrap_records(
    doc: Any,
    preferred_keys: Sequence[str],
    *,
    id_field: str = "version_id",
) -> list[Any]:
    if isinstance(doc, list):
        return doc
    if isinstance(doc, Mapping):
        for key in preferred_keys:
            actual = next((k for k in doc if _norm_key(k) == _norm_key(key)), None)
            if actual is not None and isinstance(doc[actual], list):
                return list(doc[actual])
            if actual is not None and isinstance(doc[actual], Mapping):
                mapping = doc[actual]
                result = []
                for item_key, item_value in mapping.items():
                    if not isinstance(item_value, Mapping):
                        raise InputError(
                            f"record {item_key!r} under {actual!r} is not an object"
                        )
                    item = dict(item_value)
                    first_key = next(iter(item), None)
                    if first_key is None or _norm_key(first_key) not in {
                        _norm_key(name) for name in VERSION_ID_FIELDS
                    }:
                        item.setdefault(id_field, item_key)
                    result.append(item)
                return result
        for value in doc.values():
            if isinstance(value, list) and value and isinstance(value[0], Mapping):
                return list(value)
        if all(isinstance(value, Mapping) for value in doc.values()):
            result = []
            for key, value in doc.items():
                item = dict(value)
                first_key = next(iter(item), None)
                if first_key is None or _norm_key(first_key) not in {
                    _norm_key(name) for name in VERSION_ID_FIELDS
                }:
                    item.setdefault(id_field, key)
                result.append(item)
            return result
    raise InputError("expected a record list or an object containing one")


def detect_kind(doc: Any) -> str | None:
    if isinstance(doc, list):
        if not doc:
            return None
        first = doc[0]
        if not isinstance(first, Mapping):
            return None
        if pick(first, REQUEST_ID_FIELDS)[1] and pick(first, ARRIVAL_FIELDS)[1]:
            return "requests"
        if pick(first, VERSION_ID_FIELDS)[1] and pick(first, VERSION_MEMORY_FIELDS)[1]:
            return "versions"
        return None
    if not isinstance(doc, Mapping):
        return None
    if any(_norm_key(k) in {_norm_key(v) for v in PHASE_FIELDS} for k in doc):
        return "config"
    if any(_norm_key(k) in {_norm_key(v) for v in MEMORY_LIMIT_FIELDS} for k in doc):
        return "config"
    for key, value in doc.items():
        normalized = _norm_key(key)
        if normalized in {_norm_key(v) for v in PHASE_FIELDS} and isinstance(value, list):
            return "config"
        if normalized in {_norm_key(v) for v in ROLLBACK_FIELDS} and isinstance(value, list):
            return "config"
        if normalized in {_norm_key(v) for v in REQUEST_ID_FIELDS} and isinstance(value, list):
            return "requests"
        if normalized in {_norm_key(v) for v in VERSION_ID_FIELDS} and isinstance(value, list):
            return "versions"
    return None


def _extract_bundle(doc: Mapping[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in doc.items():
        normalized = _norm_key(key)
        if normalized in {
            "requests",
            "requeststream",
            "requestlist",
            "scoringrequests",
            "requestrecords",
            "评分请求流",
        } and isinstance(value, list):
            result["requests"] = value
        elif normalized in {
            "versions",
            "versionmanifest",
            "versionlist",
            "modelversions",
            "版本清单",
        } and isinstance(value, (list, Mapping)):
            result["versions"] = value
        elif normalized in {
            *(_norm_key(v) for v in PHASE_FIELDS + ROLLBACK_FIELDS + MEMORY_LIMIT_FIELDS),
            "config",
            "rollout",
            "rolloutconfig",
            "switch",
            "switchconfig",
            "切流配置",
        }:
            result.setdefault("config", {})[key] = value
    # Preserve the whole object as config when it includes rollout keys.
    if result.get("config"):
        result["config"] = dict(doc)
    return result


def _parse_aliases(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        return tuple(part.strip() for part in re.split(r"[,;|]", value) if part.strip())
    if isinstance(value, Iterable):
        return tuple(str(part).strip() for part in value if str(part).strip())
    return (str(value).strip(),)


def parse_versions(doc: Any) -> list[Version]:
    records = _unwrap_records(doc, VERSION_ID_FIELDS, id_field="version_id")
    versions: list[Version] = []
    seen: set[str] = set()
    for source_index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raise InputError(f"version record {source_index} is not an object")
        raw_id, id_field = pick(record, VERSION_ID_FIELDS)
        if raw_id is None or not str(raw_id).strip():
            raise InputError(f"version record {source_index} has no version id")
        version_id = str(raw_id).strip()
        if version_id in seen:
            raise ConfigError(f"duplicate version id {version_id!r}")
        seen.add(version_id)
        raw_memory, memory_field = pick(record, VERSION_MEMORY_FIELDS)
        if raw_memory is None:
            raise InputError(f"version {version_id!r} has no peak memory declaration")
        memory_mib = _memory_to_mib(raw_memory, memory_field or "")
        raw_init, init_field = pick(record, VERSION_INIT_FIELDS)
        init_ticks = 0.0 if raw_init is None else _as_float(raw_init, init_field or "init_ticks")
        if init_ticks < 0:
            raise ConfigError(f"version {version_id!r} has negative init ticks")
        aliases = _parse_aliases(pick(record, VERSION_ALIAS_FIELDS)[0])
        versions.append(
            Version(
                version_id=version_id,
                memory_mib=memory_mib,
                init_ticks=init_ticks,
                aliases=aliases,
                source_index=source_index,
            )
        )
    if not versions:
        raise InputError("version manifest is empty")
    version_alias_index(versions)
    return versions


def _resolve_version(raw: Any, aliases: Mapping[str, str], context: str) -> str:
    key = str(raw).strip().casefold()
    resolved = aliases.get(key)
    if resolved is None:
        raise ConfigError(f"{context}: version {raw!r} is not present in the manifest")
    return resolved


def _parse_ratio_value(value: Any) -> float:
    if isinstance(value, str) and value.strip().endswith("%"):
        return _as_float(value, "ratio") / 100.0
    return _as_float(value, "ratio")


def _normalize_targets(raw: Any, aliases: Mapping[str, str], context: str) -> dict[str, float]:
    targets: dict[str, float] = {}
    if raw is None:
        return targets
    if isinstance(raw, Mapping):
        iterable = raw.items()
    elif isinstance(raw, list):
        items: list[tuple[Any, Any]] = []
        for item in raw:
            if isinstance(item, Mapping):
                version, _ = pick(item, VERSION_ID_FIELDS + ("target_version", "to_version"))
                ratio, _ = pick(item, ("ratio", "target_ratio", "weight", "proportion", "比例"))
                if version is None or ratio is None:
                    raise ConfigError(f"{context}: target entry needs version and ratio")
                items.append((version, ratio))
            else:
                items.append((item, 1.0))
        iterable = items
    else:
        raise ConfigError(f"{context}: target ratios must be an object or list")
    for raw_version, raw_weight in iterable:
        version = _resolve_version(raw_version, aliases, context)
        weight = _parse_ratio_value(raw_weight)
        if weight < 0:
            raise ConfigError(f"{context}: negative target ratio")
        targets[version] = targets.get(version, 0.0) + weight
    total = sum(targets.values())
    if total <= 0:
        raise ConfigError(f"{context}: target ratios sum to zero")
    normalized = {version: weight / total for version, weight in targets.items() if weight > 0}
    return normalized


def _parse_class_targets(
    raw: Any, aliases: Mapping[str, str], context: str
) -> dict[str, dict[str, float]]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ConfigError(f"{context}: class targets must be an object")
    result: dict[str, dict[str, float]] = {}
    for class_id, target in raw.items():
        normalized_class = str(class_id).strip()
        if isinstance(target, str):
            version = _resolve_version(target, aliases, context)
            result[normalized_class] = {version: 1.0}
        else:
            targets = _normalize_targets(target, aliases, f"{context}[{class_id}]")
            if targets:
                result[normalized_class] = targets
    return result


def parse_config(
    doc: Any,
    versions: list[Version],
    memory_doc: Any | None = None,
    max_tick: float | None = None,
) -> Config:
    if (
        isinstance(doc, list)
        and len(doc) == 1
        and isinstance(doc[0], Mapping)
        and pick(doc[0], PHASE_FIELDS)[0] is not None
    ):
        doc = doc[0]
    if isinstance(doc, list):
        doc = {"phases": doc}
    if not isinstance(doc, Mapping):
        raise ConfigError("config must be a JSON object")
    # Accept an outer rollout/switch wrapper while retaining top-level
    # declarations as the higher-precedence values.
    flattened: dict[Any, Any] = {}
    for wrapper_name in (
        "config",
        "rollout",
        "switch",
        "switch_config",
        "rollout_config",
        "process",
        "runtime",
        "service",
        "切流配置",
    ):
        wrapper = next(
            (value for key, value in doc.items() if _norm_key(key) == _norm_key(wrapper_name)),
            None,
        )
        if isinstance(wrapper, Mapping):
            flattened.update(wrapper)
    flattened.update(doc)
    doc = flattened
    aliases = version_alias_index(versions)

    memory_docs: list[Mapping[str, Any]] = [doc]
    if memory_doc is not None:
        if isinstance(memory_doc, Mapping):
            memory_docs.append(memory_doc)
        elif isinstance(memory_doc, list) and memory_doc and isinstance(memory_doc[0], Mapping):
            memory_docs.append(memory_doc[0])

    memory_limit: float | None = None
    memory_field_used: str | None = None
    for candidate in memory_docs:
        raw_memory, field_name = pick(candidate, MEMORY_LIMIT_FIELDS)
        if raw_memory is not None:
            memory_limit = _memory_to_mib(raw_memory, field_name or "")
            memory_field_used = field_name
            break
    if memory_limit is None:
        raise ConfigError("config has no process memory limit")
    if memory_limit <= 0:
        raise ConfigError("process memory limit must be positive")

    raw_phases, _ = pick(doc, PHASE_FIELDS)
    if raw_phases is None:
        raise ConfigError("config has no phases")
    if isinstance(raw_phases, Mapping):
        phase_records = []
        for phase_id, value in raw_phases.items():
            item = dict(value) if isinstance(value, Mapping) else {"target_ratios": value}
            item.setdefault("phase_id", phase_id)
            phase_records.append(item)
    elif isinstance(raw_phases, list):
        phase_records = list(raw_phases)
    else:
        raise ConfigError("phases must be a list or object")
    if not phase_records:
        raise ConfigError("phase list is empty")

    default_class_targets = _parse_class_targets(
        pick(
            doc,
            (
                "class_targets",
                "class_ratios",
                "class_versions",
                "per_class_targets",
                "classes",
                "按班级比例",
                "班级目标比例",
            ),
        )[0],
        aliases,
        "class_targets",
    )
    default_targets_raw = pick(doc, ("default_targets", "initial_target_ratios"))[0]

    phases: list[Phase] = []
    for index, record in enumerate(phase_records):
        if not isinstance(record, Mapping):
            raise ConfigError(f"phase record {index} is not an object")
        raw_phase_id, _ = pick(record, ("phase_id", "id", "name", "阶段标识", "阶段"))
        phase_id = str(raw_phase_id).strip() if raw_phase_id is not None else f"phase_{index}"
        raw_start, start_field = pick(
            record, ("start_tick", "start", "from_tick", "begin_tick", "开始时刻", "阶段起始逻辑时刻")
        )
        raw_end, end_field = pick(
            record, ("end_tick", "end", "to_tick", "finish_tick", "结束时刻", "阶段结束逻辑时刻")
        )
        raw_range, range_field = pick(
            record,
            (
                "tick_range",
                "phase_range",
                "time_range",
                "逻辑时刻区间",
                "起止逻辑时刻",
                "阶段起止逻辑时刻",
            ),
        )
        if raw_range is not None and isinstance(raw_range, (list, tuple)) and len(raw_range) == 2:
            if raw_start is None:
                raw_start = raw_range[0]
                start_field = range_field
            if raw_end is None:
                raw_end = raw_range[1]
                end_field = range_field
        if raw_start is None:
            raise ConfigError(f"phase {phase_id!r} has no start tick")
        start_tick = _as_float(raw_start, start_field or "start_tick")
        end_tick = None if raw_end is None else _as_float(raw_end, end_field or "end_tick")

        targets_raw = pick(
            record,
            (
                "target_ratios",
                "targets",
                "ratios",
                "ratio",
                "traffic_split",
                "version_ratios",
                "目标比例",
                "版本比例",
                "阶段目标比例",
                "各阶段目标比例",
            ),
        )[0]
        if targets_raw is None:
            targets_raw = default_targets_raw
        implicit_class_targets: dict[str, dict[str, float]] = {}
        if isinstance(targets_raw, Mapping) and targets_raw and all(
            isinstance(value, Mapping) for value in targets_raw.values()
        ):
            implicit_class_targets = _parse_class_targets(
                targets_raw, aliases, f"phase {phase_id!r} implicit class_targets"
            )
            targets_raw = None
        targets = _normalize_targets(targets_raw, aliases, f"phase {phase_id!r}")

        class_targets_raw = pick(
            record,
            (
                "class_targets",
                "class_ratios",
                "class_versions",
                "per_class_targets",
                "classes",
                "按班级比例",
                "班级目标比例",
            ),
        )[0]
        class_targets = implicit_class_targets or (
            _parse_class_targets(class_targets_raw, aliases, f"phase {phase_id!r} class_targets")
            if class_targets_raw is not None
            else dict(default_class_targets)
        )
        if not targets and not class_targets:
            raise ConfigError(f"phase {phase_id!r} has no usable target ratios")

        raw_window_start, ws_field = pick(
            record,
            ("window_start", "switch_window_start", "transition_start", "切换窗口开始"),
        )
        raw_window_end, we_field = pick(
            record,
            ("window_end", "switch_window_end", "transition_end", "切换窗口结束"),
        )
        raw_window_ticks, wt_field = pick(
            record,
            ("window_ticks", "switch_window_ticks", "transition_ticks", "切换窗口时长"),
        )
        raw_window_range, wr_field = pick(
            record,
            ("window_range", "switch_window", "切换窗口起止", "切换窗口区间"),
        )
        if (
            raw_window_range is not None
            and isinstance(raw_window_range, (list, tuple))
            and len(raw_window_range) == 2
        ):
            if raw_window_start is None:
                raw_window_start = raw_window_range[0]
                ws_field = wr_field
            if raw_window_end is None:
                raw_window_end = raw_window_range[1]
                we_field = wr_field
        window_start = start_tick if raw_window_start is None else _as_float(raw_window_start, ws_field or "")
        if raw_window_end is not None:
            window_end = _as_float(raw_window_end, we_field or "")
            declared = True
        elif raw_window_ticks is not None:
            window_end = window_start + _as_float(raw_window_ticks, wt_field or "")
            declared = True
        else:
            window_end = None
            declared = False

        phases.append(
            Phase(
                phase_id=phase_id,
                start_tick=start_tick,
                end_tick=float("inf") if end_tick is None else end_tick,
                targets=targets,
                class_targets=class_targets,
                window_start=window_start,
                window_end=window_end,
                window_declared=declared,
                source_index=index,
            )
        )

    phases.sort(key=lambda phase: (phase.start_tick, phase.source_index))
    if len({phase.phase_id for phase in phases}) != len(phases):
        raise ConfigError("phase ids must be unique")
    for index, phase in enumerate(phases):
        if index + 1 < len(phases):
            next_start = phases[index + 1].start_tick
            if math.isinf(phase.end_tick):
                phase = Phase(
                    **{
                        **phase.__dict__,
                        "end_tick": next_start,
                    }
                )
                phases[index] = phase
            if phase.end_tick > next_start:
                raise ConfigError(
                    f"phase {phase.phase_id!r} ends after next phase starts"
                )
        elif math.isinf(phase.end_tick):
            end = (max_tick + 1.0) if max_tick is not None else phase.start_tick + 1.0
            phases[index] = Phase(**{**phase.__dict__, "end_tick": max(end, phase.start_tick + 1.0)})
        if phase.end_tick <= phase.start_tick:
            raise ConfigError(f"phase {phase.phase_id!r} has an empty time range")
        if phase.effective_window_start < phase.start_tick:
            raise ConfigError(f"phase {phase.phase_id!r} window starts before phase")
        if phase.effective_window_end < phase.effective_window_start:
            raise ConfigError(f"phase {phase.phase_id!r} window ends before it starts")
    if max_tick is not None and phases and phases[-1].end_tick <= max_tick:
        phases[-1] = Phase(
            **{
                **phases[-1].__dict__,
                "end_tick": max_tick + 1.0,
            }
        )

    versions_by_id = {version.version_id: version for version in versions}
    # Fill omitted windows with the largest initialization delay of newly needed versions.
    for index, phase in enumerate(phases):
        if phase.window_declared:
            phase = Phase(
                **{
                    **phase.__dict__,
                    "window_end": min(phase.effective_window_end, phase.end_tick),
                }
            )
            phases[index] = phase
            continue
        previous_needed = set() if index == 0 else set(phases[index - 1].required_versions())
        new_versions = set(phase.required_versions()) - previous_needed
        delay = max(
            (versions_by_id[version].init_ticks for version in new_versions if version in versions_by_id),
            default=0.0,
        )
        phases[index] = Phase(
            **{
                **phase.__dict__,
                "window_end": min(phase.start_tick + delay, phase.end_tick),
            }
        )

    raw_rollbacks, _ = pick(doc, ROLLBACK_FIELDS)
    rollbacks: list[RollbackSpec] = []
    if raw_rollbacks is None:
        raw_rollbacks = []
    if isinstance(raw_rollbacks, Mapping):
        raw_rollbacks = [
            {**dict(value), "rollback_id": key} if isinstance(value, Mapping) else {"target_version": value, "rollback_id": key}
            for key, value in raw_rollbacks.items()
        ]
    if not isinstance(raw_rollbacks, list):
        raise ConfigError("rollbacks must be a list or object")
    for index, record in enumerate(raw_rollbacks):
        if not isinstance(record, Mapping):
            raise ConfigError(f"rollback record {index} is not an object")
        rollback_id_raw, _ = pick(record, ("rollback_id", "id", "name", "回退标识"))
        rollback_id = str(rollback_id_raw) if rollback_id_raw is not None else f"rollback_{index}"
        target_raw, _ = pick(
            record,
            ("target_version", "rollback_target", "fallback_version", "to_version", "target", "回退目标版本"),
        )
        if target_raw is None:
            raise ConfigError(f"rollback {rollback_id!r} has no target version")
        target = _resolve_version(target_raw, aliases, f"rollback {rollback_id!r}")
        source_raw, _ = pick(record, ("source_versions", "from_versions", "rolled_back_versions", "被回退版本"))
        if source_raw is None:
            source_versions: tuple[str, ...] = ()
        elif isinstance(source_raw, str):
            source_versions = tuple(
                _resolve_version(value.strip(), aliases, f"rollback {rollback_id!r}")
                for value in re.split(r"[,;|]", source_raw)
                if value.strip()
            )
        else:
            source_versions = tuple(
                _resolve_version(value, aliases, f"rollback {rollback_id!r}") for value in source_raw
            )
        raw_effective, eff_field = pick(
            record, ("effective_tick", "at_tick", "trigger_tick", "activate_tick", "回退生效逻辑时刻")
        )
        effective = None if raw_effective is None else _as_float(raw_effective, eff_field or "")
        raw_check, check_field = pick(record, ("check_tick", "evaluate_tick", "检查时刻"))
        check = None if raw_check is None else _as_float(raw_check, check_field or "")
        raw_triggered, _ = pick(record, ("triggered", "enabled", "active", "是否触发"))
        condition = pick(record, ("condition", "trigger_condition", "when", "回退条件"))[0]
        rollbacks.append(
            RollbackSpec(
                rollback_id=rollback_id,
                target_version=target,
                source_versions=source_versions,
                effective_tick=effective,
                check_tick=check,
                condition=condition,
                triggered=None if raw_triggered is None else _as_bool(raw_triggered),
                source_index=index,
            )
        )
    rollbacks.sort(
        key=lambda item: (
            item.effective_tick if item.effective_tick is not None else float("inf"),
            item.source_index,
        )
    )

    raw_initial, _ = pick(
        doc, ("initial_version", "baseline_version", "old_version", "current_version", "初始版本")
    )
    initial_version = (
        _resolve_version(raw_initial, aliases, "initial_version") if raw_initial is not None else None
    )
    raw_average_rate, _ = pick(
        doc, ("average_rate", "mean_arrival_rate", "baseline_rate", "平均到达速率")
    )
    average_rate = (
        None if raw_average_rate is None else _as_float(raw_average_rate, "average_rate")
    )
    metadata = {
        "memory_limit_field": memory_field_used,
        "initial_version": initial_version,
    }
    return Config(
        memory_limit_mib=memory_limit,
        phases=tuple(phases),
        rollbacks=tuple(rollbacks),
        initial_version=initial_version,
        average_rate=average_rate,
        metadata=metadata,
    )


def parse_requests(doc: Any) -> list[Request]:
    records = _unwrap_records(doc, REQUEST_ID_FIELDS, id_field="request_id")
    requests: list[Request] = []
    for source_index, record in enumerate(records):
        if not isinstance(record, Mapping):
            raw_id = f"__invalid_{source_index}"
            requests.append(
                Request(raw_id, float("inf"), "__default__", 0.0, 0.0, source_index, validation_error="invalid_request_record")
            )
            continue
        raw_id, _ = pick(record, REQUEST_ID_FIELDS)
        request_id = str(raw_id).strip() if raw_id is not None else f"__invalid_{source_index}"
        validation_error: str | None = None
        if raw_id is None or not request_id:
            validation_error = "missing_request_id"
        raw_tick, tick_field = pick(record, ARRIVAL_FIELDS)
        try:
            tick = _as_float(raw_tick, tick_field or "arrival_tick") if raw_tick is not None else float("inf")
        except InputError:
            tick = float("inf")
            validation_error = validation_error or "invalid_arrival_tick"
        if raw_tick is None:
            validation_error = validation_error or "missing_arrival_tick"
        raw_class, _ = pick(record, CLASS_FIELDS)
        class_id = str(raw_class).strip() if raw_class is not None and str(raw_class).strip() else "__default__"
        raw_duration, duration_field = pick(record, DURATION_FIELDS)
        try:
            duration = (
                _as_float(raw_duration, duration_field or "video_duration")
                if raw_duration is not None
                else 0.0
            )
        except InputError:
            duration = 0.0
            validation_error = validation_error or "invalid_video_duration"
        if duration < 0:
            validation_error = validation_error or "invalid_video_duration"
        raw_priority, priority_field = pick(record, PRIORITY_FIELDS)
        try:
            priority = (
                _as_float(raw_priority, priority_field or "priority")
                if raw_priority is not None
                else 0.0
            )
        except InputError:
            priority = 0.0
            validation_error = validation_error or "invalid_priority"
        raw_version, _ = pick(record, REQUEST_VERSION_FIELDS)
        requested_version = None if raw_version is None else str(raw_version).strip()
        requests.append(
            Request(
                request_id=request_id,
                tick=tick,
                class_id=class_id,
                duration=duration,
                priority=priority,
                source_index=source_index,
                requested_version=requested_version,
                validation_error=validation_error,
            )
        )
    if not requests:
        raise InputError("request stream is empty")
    return requests


def _scan_files(directory: Path) -> list[Path]:
    extensions = {".json", ".jsonl", ".ndjson", ".csv"}
    paths = [
        path
        for path in directory.iterdir()
        if path.is_file() and path.suffix.casefold() in extensions
    ]

    def priority(path: Path) -> tuple[int, str]:
        stem = path.stem.casefold()
        if "config" in stem or "rollout" in stem or "phase" in stem or "switch" in stem:
            return (0, path.name)
        if "request" in stem or "version" in stem or "manifest" in stem or "memory" in stem:
            return (1, path.name)
        return (2, path.name)

    return sorted(paths, key=priority)


def discover_inputs(directory: str | Path) -> LoadedInputs:
    directory = Path(directory)
    if not directory.exists():
        raise InputError(f"input directory does not exist: {directory}")
    request_doc: Any | None = None
    version_doc: Any | None = None
    config_doc: Any | None = None
    memory_doc: Any | None = None
    sources: dict[str, str] = {}
    for path in _scan_files(directory):
        doc, _ = read_any(path)
        stem = path.stem.casefold()
        kind = detect_kind(doc)
        if isinstance(doc, Mapping):
            bundle = _extract_bundle(doc)
            if bundle.get("requests") is not None and request_doc is None:
                request_doc = bundle["requests"]
                sources["requests"] = str(path)
            if bundle.get("versions") is not None and version_doc is None:
                version_doc = bundle["versions"]
                sources["versions"] = str(path)
            bundle_config_is_runtime = bool(
                bundle.get("requests") is not None
                or bundle.get("versions") is not None
                or pick(doc, PHASE_FIELDS)[0] is not None
                or pick(doc, ROLLBACK_FIELDS)[0] is not None
            )
            if (
                bundle.get("config") is not None
                and bundle_config_is_runtime
                and config_doc is None
            ):
                config_doc = bundle["config"]
                sources["config"] = str(path)
        hinted = False
        if "request" in stem or stem in {"stream", "requests"}:
            kind = "requests"
            hinted = True
        elif "version" in stem or "manifest" in stem:
            kind = "versions"
            hinted = True
        elif "config" in stem or "rollout" in stem or "phase" in stem:
            kind = "config"
            hinted = True
        elif "memory" in stem:
            kind = "memory"
            hinted = True
        if (
            kind == "config"
            and isinstance(doc, Mapping)
            and pick(doc, MEMORY_LIMIT_FIELDS)[0] is not None
            and pick(doc, PHASE_FIELDS)[0] is None
        ):
            kind = "memory"
        if isinstance(doc, Mapping) and kind == "config":
            bundle = _extract_bundle(doc)
            request_doc = request_doc or bundle.get("requests")
            version_doc = version_doc or bundle.get("versions")
        if kind == "requests" and (hinted or request_doc is None):
            request_doc = doc
            sources["requests"] = str(path)
        elif kind == "versions" and (hinted or version_doc is None):
            version_doc = doc
            sources["versions"] = str(path)
        elif kind == "config" and (hinted or config_doc is None):
            config_doc = doc
            sources["config"] = str(path)
        elif kind == "memory" and (hinted or memory_doc is None):
            memory_doc = doc
            sources["memory"] = str(path)
    if request_doc is None or version_doc is None or config_doc is None:
        raise InputError(
            "could not discover all inputs in directory; provide requests, versions, and config"
        )
    return load_from_documents(request_doc, version_doc, config_doc, memory_doc, sources)


def load_from_documents(
    request_doc: Any,
    version_doc: Any,
    config_doc: Any,
    memory_doc: Any | None = None,
    sources: dict[str, str] | None = None,
) -> LoadedInputs:
    versions = parse_versions(version_doc)
    requests = parse_requests(request_doc)
    finite_ticks = [request.tick for request in requests if math.isfinite(request.tick)]
    max_tick = max(finite_ticks) if finite_ticks else None
    config = parse_config(config_doc, versions, memory_doc=memory_doc, max_tick=max_tick)
    # Resolve request aliases once and reject unknown explicit version references.
    alias_index = version_alias_index(versions)
    checked: list[Request] = []
    for request in requests:
        validation_error = request.validation_error
        if request.requested_version:
            resolved = alias_index.get(request.requested_version.strip().casefold())
            if resolved is None:
                validation_error = validation_error or "unknown_requested_version"
        checked.append(
            Request(
                request_id=request.request_id,
                tick=request.tick,
                class_id=request.class_id,
                duration=request.duration,
                priority=request.priority,
                source_index=request.source_index,
                requested_version=request.requested_version,
                validation_error=validation_error,
            )
        )
    return LoadedInputs(
        requests=checked,
        versions=versions,
        config=config,
        sources=sources or {},
    )


def load_inputs(
    requests_path: str | Path | None = None,
    versions_path: str | Path | None = None,
    config_path: str | Path | None = None,
    memory_path: str | Path | None = None,
    input_dir: str | Path | None = None,
) -> LoadedInputs:
    if input_dir is not None and requests_path is None and versions_path is None and config_path is None:
        return discover_inputs(input_dir)
    if requests_path is None or versions_path is None or config_path is None:
        # Fall back to a bundle document when a single explicit file is supplied.
        explicit = [p for p in (requests_path, versions_path, config_path) if p is not None]
        if len(explicit) == 1:
            doc, _ = read_any(explicit[0])
            if isinstance(doc, Mapping):
                bundle = _extract_bundle(doc)
                if bundle.get("requests") and bundle.get("versions") and bundle.get("config"):
                    return load_from_documents(
                        bundle["requests"],
                        bundle["versions"],
                        bundle["config"],
                        read_any(memory_path)[0] if memory_path is not None else None,
                        {"bundle": str(explicit[0])},
                    )
        raise InputError("requests, versions, and config paths are all required")
    request_doc, _ = read_any(requests_path)
    version_doc, _ = read_any(versions_path)
    config_doc, _ = read_any(config_path)
    memory_doc = read_any(memory_path)[0] if memory_path is not None else None
    return load_from_documents(
        request_doc,
        version_doc,
        config_doc,
        memory_doc,
        {
            "requests": str(requests_path),
            "versions": str(versions_path),
            "config": str(config_path),
            **({"memory": str(memory_path)} if memory_path is not None else {}),
        },
    )

