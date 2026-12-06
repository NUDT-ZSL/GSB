"""Scenario schema, loading, and per-request validation."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MEMORY_UNIT = "MiB"
ERROR_REQUEST = "E_REQ"
ERROR_METADATA = "E_META"


class ScenarioError(RuntimeError):
    """Raised when a scenario file violates the fixed input contract."""


@dataclass(frozen=True)
class ModelSpec:
    model_version: str
    base_memory_mib: float
    tile_scale_mib_per_tile: float
    memory_unit: str
    duration_base_s: int
    duration_tile_divisor: int
    degrade_to: str | None
    raw: dict[str, Any]

    def estimate_memory_mib(self, tile_count: int) -> float:
        return self.base_memory_mib + self.tile_scale_mib_per_tile * tile_count

    def default_duration_s(self, tile_count: int) -> int:
        divisor = max(1, self.duration_tile_divisor)
        return self.duration_base_s + max(1, math.ceil(tile_count / divisor))


@dataclass(frozen=True)
class Request:
    request_id: str
    line_number: int
    stream_sequence: int
    arrival_time_s: int
    device_id: str
    model_version: str
    tile_count: int
    priority: int
    reported_memory_mib: float | None
    memory_unit: str | None
    duration_s: int | None
    raw: dict[str, Any]


@dataclass(frozen=True)
class IntakeIssue:
    request_id: str | None
    line_number: int
    stream_sequence: int | None
    error_code: str
    field_path: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "line_number": self.line_number,
            "stream_sequence": self.stream_sequence,
            "error_code": self.error_code,
            "field_path": self.field_path,
            "message": self.message,
        }


@dataclass
class ConfigEvent:
    event_id: str
    time_s: int
    event_type: str
    device_id: str | None
    affected_model_versions: list[str]
    reason: str
    raw: dict[str, Any]


@dataclass
class ScenarioInput:
    scenario_dir: Path
    catalog: dict[str, Any]
    models: dict[str, ModelSpec]
    service_memory_mib: float
    config: dict[str, Any]
    requests: list[Request]
    intake_issues: list[IntakeIssue]
    config_events: list[ConfigEvent]
    raw_request_line_count: int

    @property
    def timeout_s(self) -> int:
        return int(self.config.get("queue_timeout_s", 6))

    @property
    def end_time_s(self) -> int:
        configured = self.config.get("simulation_end_s")
        if configured is not None:
            return int(configured)
        last_request = max((item.arrival_time_s for item in self.requests), default=0)
        last_event = max((item.time_s for item in self.config_events), default=0)
        return max(last_request, last_event) + 12

    @property
    def queue_order_rule(self) -> str:
        return str(
            self.config.get(
                "queue_order_rule",
                "priority DESC; waited_s DESC; enqueue_sequence ASC",
            )
        )


def _is_positive_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def load_model_catalog(path: Path) -> tuple[dict[str, Any], dict[str, ModelSpec], float]:
    try:
        catalog = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ScenarioError(f"无法读取模型显存声明 {path}: {exc}") from exc

    if not isinstance(catalog, dict):
        raise ScenarioError("模型显存声明根节点必须是对象")
    unit = catalog.get("memory_unit")
    if unit != MEMORY_UNIT:
        raise ScenarioError(f"模型声明 memory_unit 必须为 {MEMORY_UNIT}，实际为 {unit!r}")
    capacity = catalog.get("service_memory_mib")
    if not _is_positive_number(capacity) or capacity <= 0:
        raise ScenarioError("service_memory_mib 必须是正数值")

    raw_models = catalog.get("models")
    if not isinstance(raw_models, list) or not raw_models:
        raise ScenarioError("models 必须是非空数组")

    models: dict[str, ModelSpec] = {}
    for index, raw in enumerate(raw_models, start=1):
        if not isinstance(raw, dict):
            raise ScenarioError(f"models[{index}] 必须是对象")
        version = raw.get("model_version")
        if not isinstance(version, str) or not version.strip():
            raise ScenarioError(f"models[{index}].model_version 不能为空")
        version = version.strip()
        if version in models:
            raise ScenarioError(f"模型版本重复: {version}")
        base = raw.get("base_memory_mib")
        scale = raw.get("tile_scale_mib_per_tile")
        if not _is_positive_number(base):
            raise ScenarioError(f"{version}.base_memory_mib 必须是非负有限数值")
        if not _is_positive_number(scale):
            raise ScenarioError(f"{version}.tile_scale_mib_per_tile 必须是非负有限数值")
        model_unit = raw.get("memory_unit", unit)
        if model_unit != MEMORY_UNIT:
            raise ScenarioError(f"{version}.memory_unit 与全局单位不一致: {model_unit!r}")
        duration_base = raw.get("duration_base_s", 1)
        divisor = raw.get("duration_tile_divisor", 16)
        if not isinstance(duration_base, int) or isinstance(duration_base, bool) or duration_base < 0:
            raise ScenarioError(f"{version}.duration_base_s 必须是非负整数")
        if not isinstance(divisor, int) or isinstance(divisor, bool) or divisor <= 0:
            raise ScenarioError(f"{version}.duration_tile_divisor 必须是正整数")
        degrade_to = raw.get("degrade_to")
        if degrade_to is not None and (not isinstance(degrade_to, str) or not degrade_to.strip()):
            raise ScenarioError(f"{version}.degrade_to 必须是非空字符串或 null")
        models[version] = ModelSpec(
            model_version=version,
            base_memory_mib=float(base),
            tile_scale_mib_per_tile=float(scale),
            memory_unit=str(model_unit),
            duration_base_s=int(duration_base),
            duration_tile_divisor=int(divisor),
            degrade_to=degrade_to.strip() if isinstance(degrade_to, str) else None,
            raw=raw,
        )

    for model in models.values():
        if model.degrade_to is not None and model.degrade_to not in models:
            raise ScenarioError(f"{model.model_version}.degrade_to 指向未知模型 {model.degrade_to}")
    return catalog, models, float(capacity)


def load_simulation_config(path: Path) -> dict[str, Any]:
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ScenarioError(f"无法读取裁决配置 {path}: {exc}") from exc
    if not isinstance(config, dict):
        raise ScenarioError("裁决配置根节点必须是对象")
    timeout = config.get("queue_timeout_s", 6)
    if not isinstance(timeout, int) or isinstance(timeout, bool) or timeout <= 0:
        raise ScenarioError("queue_timeout_s 必须是正整数")
    end_time = config.get("simulation_end_s")
    if end_time is not None and (not isinstance(end_time, int) or isinstance(end_time, bool) or end_time < 0):
        raise ScenarioError("simulation_end_s 必须是非负整数")
    return config


def _is_strict_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def parse_requests(
    path: Path,
    models: dict[str, ModelSpec],
) -> tuple[list[Request], list[IntakeIssue], int]:
    requests: list[Request] = []
    issues: list[IntakeIssue] = []
    seen_ids: set[str] = set()
    stream_sequence = 0
    nonblank_lines = 0

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ScenarioError(f"无法读取请求流 {path}: {exc}") from exc

    for line_number, raw_line in enumerate(lines, start=1):
        if not raw_line.strip():
            continue
        nonblank_lines += 1
        stream_sequence += 1

        try:
            record = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            request_id = f"BAD-JSON-L{line_number}"
            issues.append(
                IntakeIssue(
                    request_id=request_id,
                    line_number=line_number,
                    stream_sequence=stream_sequence,
                    error_code=ERROR_REQUEST,
                    field_path="$",
                    message=f"请求不是合法 JSON: {exc.msg} at char {exc.pos}",
                )
            )
            continue

        if not isinstance(record, dict):
            issues.append(
                IntakeIssue(
                    request_id=f"BAD-RECORD-L{line_number}",
                    line_number=line_number,
                    stream_sequence=stream_sequence,
                    error_code=ERROR_REQUEST,
                    field_path="$",
                    message="请求记录根节点必须是 JSON 对象",
                )
            )
            continue

        record_issues: list[IntakeIssue] = []
        request_id_value = record.get("request_id")
        request_id = request_id_value if isinstance(request_id_value, str) and request_id_value.strip() else None
        if request_id is None:
            record_issues.append(
                IntakeIssue(
                    None,
                    line_number,
                    stream_sequence,
                    ERROR_REQUEST,
                    "/request_id",
                    "request_id 必须是非空字符串",
                )
            )
            request_id = f"BAD-ID-L{line_number}"
        elif request_id in seen_ids:
            record_issues.append(
                IntakeIssue(
                    request_id,
                    line_number,
                    stream_sequence,
                    ERROR_REQUEST,
                    "/request_id",
                    "request_id 在请求流中重复",
                )
            )

        arrival_time = record.get("arrival_time_s")
        if not isinstance(arrival_time, int) or isinstance(arrival_time, bool) or arrival_time < 0:
            record_issues.append(
                IntakeIssue(
                    request_id,
                    line_number,
                    stream_sequence,
                    ERROR_REQUEST,
                    "/arrival_time_s",
                    "arrival_time_s 必须是非负整数逻辑时刻",
                )
            )
            arrival_time = 0

        device_id = record.get("device_id")
        if not isinstance(device_id, str) or not device_id.strip():
            record_issues.append(
                IntakeIssue(
                    request_id,
                    line_number,
                    stream_sequence,
                    ERROR_REQUEST,
                    "/device_id",
                    "device_id 必须是非空字符串",
                )
            )
            device_id = ""
        else:
            device_id = device_id.strip()

        tile_count = record.get("tile_count")
        if not _is_strict_positive_int(tile_count):
            record_issues.append(
                IntakeIssue(
                    request_id,
                    line_number,
                    stream_sequence,
                    ERROR_REQUEST,
                    "/tile_count",
                    "tile_count 必须是正整数（不接受 0、负数、字符串或布尔值）",
                )
            )
            tile_count = 0

        model_version = record.get("model_version")
        model_spec: ModelSpec | None = None
        if not isinstance(model_version, str) or not model_version.strip():
            record_issues.append(
                IntakeIssue(
                    request_id,
                    line_number,
                    stream_sequence,
                    ERROR_METADATA,
                    "/model_version",
                    "model_version 必须是非空且可在模型声明中解析的版本",
                )
            )
            model_version = ""
        else:
            model_version = model_version.strip()
            model_spec = models.get(model_version)
            if model_spec is None:
                record_issues.append(
                    IntakeIssue(
                        request_id,
                        line_number,
                        stream_sequence,
                        ERROR_METADATA,
                        "/model_version",
                        f"模型版本 {model_version!r} 未在显存声明中解析到",
                    )
                )

        priority = record.get("priority", 5)
        if not isinstance(priority, int) or isinstance(priority, bool) or not 1 <= priority <= 10:
            record_issues.append(
                IntakeIssue(
                    request_id,
                    line_number,
                    stream_sequence,
                    ERROR_REQUEST,
                    "/priority",
                    "priority 若提供必须是 1 到 10 的整数，数值越大优先级越高",
                )
            )
            priority = 5

        memory_unit = record.get("memory_unit")
        if memory_unit is not None:
            if not isinstance(memory_unit, str) or memory_unit != MEMORY_UNIT:
                record_issues.append(
                    IntakeIssue(
                        request_id,
                        line_number,
                        stream_sequence,
                        ERROR_METADATA,
                        "/memory_unit",
                        f"显存单位必须与模型声明一致为 {MEMORY_UNIT}，实际为 {memory_unit!r}",
                    )
                )
                memory_unit = None

        reported_memory: float | None = None
        for field_path in ("/memory_demand_mib", "/memory_demand"):
            if field_path.lstrip("/") in record:
                raw_value = record[field_path.lstrip("/")]
                if raw_value is None:
                    continue
                if not isinstance(raw_value, (int, float)) or isinstance(raw_value, bool) or not math.isfinite(raw_value) or raw_value < 0:
                    record_issues.append(
                        IntakeIssue(
                            request_id,
                            line_number,
                            stream_sequence,
                            ERROR_REQUEST,
                            field_path,
                            "显存需求字段必须是非负有限数值",
                        )
                    )
                else:
                    reported_memory = float(raw_value)

        duration_s = record.get("inference_duration_s")
        if duration_s is not None:
            if not _is_strict_positive_int(duration_s):
                record_issues.append(
                    IntakeIssue(
                        request_id,
                        line_number,
                        stream_sequence,
                        ERROR_REQUEST,
                        "/inference_duration_s",
                        "inference_duration_s 若提供必须是正整数",
                    )
                )
                duration_s = None

        if record_issues:
            issues.extend(record_issues)
            continue

        assert request_id is not None and model_spec is not None
        seen_ids.add(request_id)
        requests.append(
            Request(
                request_id=request_id,
                line_number=line_number,
                stream_sequence=stream_sequence,
                arrival_time_s=arrival_time,
                device_id=device_id,
                model_version=model_version,
                tile_count=tile_count,
                priority=priority,
                reported_memory_mib=reported_memory,
                memory_unit=memory_unit if isinstance(memory_unit, str) else MEMORY_UNIT,
                duration_s=duration_s,
                raw=record,
            )
        )

    requests.sort(key=lambda item: (item.arrival_time_s, item.stream_sequence))
    return requests, issues, nonblank_lines


def load_config_events(path: Path, models: dict[str, ModelSpec]) -> list[ConfigEvent]:
    if not path.exists():
        return []
    events: list[ConfigEvent] = []
    seen_event_ids: set[str] = set()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise ScenarioError(f"无法读取配置变更事件 {path}: {exc}") from exc

    for line_number, raw_line in enumerate(lines, start=1):
        if not raw_line.strip():
            continue
        try:
            raw = json.loads(raw_line)
        except json.JSONDecodeError as exc:
            raise ScenarioError(f"配置事件第 {line_number} 行不是合法 JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise ScenarioError(f"配置事件第 {line_number} 行必须是对象")
        event_id = raw.get("event_id")
        if not isinstance(event_id, str) or not event_id.strip():
            raise ScenarioError(f"配置事件第 {line_number} 行缺少 event_id")
        event_id = event_id.strip()
        if event_id in seen_event_ids:
            raise ScenarioError(f"配置事件 ID 重复: {event_id}")
        seen_event_ids.add(event_id)
        event_time = raw.get("time_s")
        if not isinstance(event_time, int) or isinstance(event_time, bool) or event_time < 0:
            raise ScenarioError(f"配置事件 {event_id}.time_s 必须是非负整数")
        event_type = raw.get("event_type", "device_config_change")
        if event_type != "device_config_change":
            raise ScenarioError(f"配置事件 {event_id} 的 event_type 不受支持: {event_type}")
        device_id = raw.get("device_id")
        if device_id is not None and (not isinstance(device_id, str) or not device_id.strip()):
            raise ScenarioError(f"配置事件 {event_id}.device_id 必须是非空字符串或 null")
        affected = raw.get("affected_model_versions")
        if not isinstance(affected, list) or not affected or not all(isinstance(item, str) and item.strip() for item in affected):
            raise ScenarioError(f"配置事件 {event_id}.affected_model_versions 必须是非空字符串数组")
        affected_versions = [item.strip() for item in affected]
        unknown = [version for version in affected_versions if version not in models]
        if unknown:
            raise ScenarioError(f"配置事件 {event_id} 引用未知模型: {unknown}")
        reason = raw.get("reason", "")
        if not isinstance(reason, str):
            reason = str(reason)
        events.append(
            ConfigEvent(
                event_id=event_id,
                time_s=event_time,
                event_type=event_type,
                device_id=device_id.strip() if isinstance(device_id, str) else None,
                affected_model_versions=affected_versions,
                reason=reason,
                raw=raw,
            )
        )
    events.sort(key=lambda event: (event.time_s, event.event_id))
    return events


def load_scenario(scenario_dir: str | Path) -> ScenarioInput:
    root = Path(scenario_dir)
    catalog, models, capacity = load_model_catalog(root / "model_declarations.json")
    config = load_simulation_config(root / "simulation_config.json")
    requests, issues, line_count = parse_requests(root / "requests.jsonl", models)
    events = load_config_events(root / "config_events.jsonl", models)
    return ScenarioInput(
        scenario_dir=root,
        catalog=catalog,
        models=models,
        service_memory_mib=capacity,
        config=config,
        requests=requests,
        intake_issues=issues,
        config_events=events,
        raw_request_line_count=line_count,
    )


def json_ready(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(item) for item in value]
    if isinstance(value, float) and math.isfinite(value):
        return value
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    return str(value)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(json_ready(value), ensure_ascii=False, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(json_ready(row), ensure_ascii=False, sort_keys=False) + "\n")
