from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import NormalizationError, ValidationIssue
from .models import EventSpec, GpuDevice, JobProfile, NodeProfile
from .units import gpu_model_key, parse_cpu_cores, parse_duration_seconds, parse_priority, parse_size_mb
from .utils import input_fingerprint


@dataclass
class Dataset:
    batch_id: str
    jobs: list[JobProfile]
    nodes: list[NodeProfile]
    events: list[EventSpec]
    issues: list[ValidationIssue] = field(default_factory=list)
    seed: int | None = None
    input_hash: str = ""
    source: str = "inline"


def _first(raw: dict[str, Any], keys: list[str]) -> tuple[Any, str | None]:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key], key
    return None, None


def _size_default_unit(key: str | None, kind: str) -> str:
    if not key:
        return "gb" if kind in {"memory", "storage"} else "mb"
    lowered = key.lower()
    if lowered.endswith("_mb") or lowered in {"mb", "mem_mb", "ram_mb", "memory_mb", "storage_mb", "scratch_mb"}:
        return "mb"
    if lowered.endswith("_kb") or lowered.endswith("_kib"):
        return "kb"
    if lowered.endswith("_tb") or lowered.endswith("_tib"):
        return "tb"
    return "gb"


def _parse_size_field(value: Any, key: str | None, *, kind: str, job_id: str | None = None, node_id: str | None = None) -> float:
    field_name = key or kind
    return parse_size_mb(
        value,
        field_name=field_name,
        job_id=job_id,
        node_id=node_id,
        default_unit=_size_default_unit(key, kind),
    )


def _as_int(value: Any, *, field_name: str, job_id: str | None = None, node_id: str | None = None) -> int:
    if isinstance(value, bool):
        raise NormalizationError("INTEGER_VALUE_INVALID", f"字段 {field_name} 不能是布尔值", job_id=job_id, node_id=node_id, field_name=field_name, value=value)
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        try:
            return int(text)
        except ValueError:
            try:
                return int(float(text))
            except ValueError as exc:
                raise NormalizationError("INTEGER_VALUE_UNPARSEABLE", f"无法解析整数字段 {field_name}: {value!r}", job_id=job_id, node_id=node_id, field_name=field_name, value=value) from exc
    raise NormalizationError("INTEGER_VALUE_UNPARSEABLE", f"无法解析整数字段 {field_name}: {value!r}", job_id=job_id, node_id=node_id, field_name=field_name, value=value)


def _issue(issues: list[ValidationIssue], **kwargs: Any) -> None:
    issues.append(ValidationIssue(**kwargs))


def _parse_job_gpu(raw: dict[str, Any], job_id: str, issues: list[ValidationIssue]) -> tuple[int, list[str], float]:
    count = 0
    models: list[str] = []
    memory_mb = 0.0

    gpu_value, gpu_key = _first(raw, ["gpu", "gpus", "gpu_request", "gpu_requirement"])
    if gpu_value is not None:
        if isinstance(gpu_value, str):
            count = 1
            models.append(gpu_value)
        elif isinstance(gpu_value, dict):
            count = _as_int(gpu_value.get("count", gpu_value.get("num", gpu_value.get("cards", 1))), field_name=f"{gpu_key}.count", job_id=job_id)
            model_value = gpu_value.get("model") or gpu_value.get("type") or gpu_value.get("name")
            if model_value:
                models.append(str(model_value))
            memory_value, memory_key = _first(gpu_value, ["memory_mb", "memory_gb", "gpu_memory_mb", "gpu_memory_gb", "memory", "vram", "gpu_memory"])
            if memory_value is not None:
                memory_mb = _parse_size_field(memory_value, memory_key, kind="gpu_memory", job_id=job_id)
        elif isinstance(gpu_value, list):
            for index, item in enumerate(gpu_value):
                if isinstance(item, str):
                    count += 1
                    models.append(item)
                elif isinstance(item, dict):
                    item_count = _as_int(item.get("count", 1), field_name=f"{gpu_key}[{index}].count", job_id=job_id)
                    count += item_count
                    model_value = item.get("model") or item.get("type") or item.get("name")
                    if model_value:
                        models.append(str(model_value))
                    memory_value, memory_key = _first(item, ["memory_mb", "memory_gb", "memory", "vram"])
                    if memory_value is not None:
                        parsed = _parse_size_field(memory_value, memory_key, kind="gpu_memory", job_id=job_id)
                        if memory_mb == 0:
                            memory_mb = parsed
                        elif abs(parsed - memory_mb) > 1e-6:
                            _issue(
                                issues,
                                code="JOB_GPU_MEMORY_MIXED",
                                severity="warning",
                                message=f"作业 {job_id} 的多个 GPU 声明了不同显存，按首个显式单卡显存匹配",
                                job_id=job_id,
                                field_name="gpu_memory",
                                detail={"parsed_mb": parsed, "first_mb": memory_mb},
                            )
                else:
                    raise NormalizationError("JOB_GPU_DECLARATION_INVALID", f"无法解析 GPU 声明第 {index} 项: {item!r}", job_id=job_id, field_name=gpu_key)
        else:
            raise NormalizationError("JOB_GPU_DECLARATION_INVALID", f"无法解析 GPU 声明: {gpu_value!r}", job_id=job_id, field_name=gpu_key)

    count_value, count_key = _first(raw, ["gpu_count", "gpu_num", "gpu_cards", "gpu_card_count"])
    if count_value is not None:
        count = _as_int(count_value, field_name=count_key or "gpu_count", job_id=job_id)

    model_value, model_key = _first(raw, ["gpu_models", "gpu_model", "gpu_type", "required_gpu_model"])
    if model_value is not None:
        if isinstance(model_value, list):
            for item in model_value:
                if isinstance(item, dict):
                    if item.get("model"):
                        models.append(str(item["model"]))
                    if item.get("count") is not None and count == 0:
                        count = _as_int(item["count"], field_name="gpu_models.count", job_id=job_id)
                    if item.get("memory") is not None and memory_mb == 0:
                        memory_mb = _parse_size_field(item["memory"], "memory", kind="gpu_memory", job_id=job_id)
                else:
                    models.append(str(item))
        elif isinstance(model_value, str):
            models.extend(part.strip() for part in model_value.split(",") if part.strip())
        else:
            raise NormalizationError("JOB_GPU_MODEL_INVALID", f"无法解析 GPU 型号: {model_value!r}", job_id=job_id, field_name=model_key)

    memory_value, memory_key = _first(raw, ["gpu_memory_total_mb", "gpu_memory_total_gb", "gpu_memory_mb", "gpu_memory_gb", "gpu_memory_per_card_mb", "gpu_memory", "gpu_vram", "vram"])
    if memory_value is not None:
        parsed_memory = _parse_size_field(memory_value, memory_key, kind="gpu_memory", job_id=job_id)
        if memory_key and "total" in memory_key.lower() and count > 0:
            parsed_memory /= count
        memory_mb = parsed_memory

    models = list(dict.fromkeys(model for model in models if model))
    if count < 0:
        raise NormalizationError("JOB_GPU_COUNT_INVALID", "GPU 数量不能为负数", job_id=job_id, field_name="gpu_count", value=count)
    if memory_mb < 0:
        raise NormalizationError("JOB_GPU_MEMORY_INVALID", "GPU 显存不能为负数", job_id=job_id, field_name="gpu_memory", value=memory_mb)
    if count == 0 and models:
        count = 1
    return count, models, memory_mb


def normalize_job(raw: Any, index: int, batch_id: str, issues: list[ValidationIssue]) -> JobProfile | None:
    if not isinstance(raw, dict):
        _issue(issues, code="JOB_DECLARATION_INVALID", message=f"第 {index + 1} 条作业声明不是对象: {raw!r}", field_name="jobs", detail={"index": index})
        return None
    fallback_id = f"JOB-{index + 1:04d}"
    job_id = str(raw.get("job_id") or raw.get("id") or raw.get("job") or fallback_id)
    if not raw.get("job_id") and not raw.get("id"):
        _issue(issues, code="JOB_ID_MISSING", severity="warning", message=f"第 {index + 1} 条作业缺少 job_id，使用回退标识 {job_id}", job_id=job_id, field_name="job_id")
    try:
        arrival_value, arrival_key = _first(raw, ["arrival_time", "arrival", "arrived_at", "submitted_at", "arrival_seconds"])
        arrival = parse_duration_seconds(arrival_value if arrival_value is not None else 0, field_name=arrival_key or "arrival_time", job_id=job_id)

        priority = parse_priority(raw.get("priority", raw.get("priority_class", raw.get("priority_level", 50))))

        cpu_value, cpu_key = _first(raw, ["cpu_cores", "cpu_count", "cpu", "cores", "num_cpus", "cpu_request"])
        cpu = parse_cpu_cores(cpu_value if cpu_value is not None else 1, field_name=cpu_key or "cpu_cores", job_id=job_id)
        if cpu <= 0:
            raise NormalizationError("JOB_CPU_INVALID", "CPU 核数必须大于 0", job_id=job_id, field_name=cpu_key or "cpu_cores", value=cpu)

        memory_value, memory_key = _first(raw, ["memory_mb", "mem_mb", "ram_mb", "memory_gb", "mem_gb", "ram_gb", "memory_size", "memory", "mem", "ram"])
        memory_mb = _parse_size_field(memory_value if memory_value is not None else 1024, memory_key, kind="memory", job_id=job_id)
        if memory_mb <= 0:
            raise NormalizationError("JOB_MEMORY_INVALID", "内存需求必须大于 0", job_id=job_id, field_name=memory_key or "memory", value=memory_mb)

        storage_value, storage_key = _first(raw, ["local_storage_mb", "storage_mb", "scratch_mb", "local_scratch_mb", "local_storage_gb", "storage_gb", "scratch_gb", "local_storage", "storage", "scratch", "local_scratch", "disk", "disk_space"])
        storage_mb = _parse_size_field(storage_value if storage_value is not None else 0, storage_key, kind="storage", job_id=job_id)

        duration_value, duration_key = _first(raw, ["duration_seconds", "duration", "runtime", "execution_time", "run_time", "wall_time", "execution_duration"])
        duration = parse_duration_seconds(duration_value if duration_value is not None else 60, field_name=duration_key or "duration_seconds", job_id=job_id)
        if duration <= 0:
            raise NormalizationError("JOB_DURATION_INVALID", "执行时长必须大于 0", job_id=job_id, field_name=duration_key or "duration_seconds", value=duration)

        max_retries = _as_int(raw.get("max_retries", raw.get("retry_limit", raw.get("retries", 0))), field_name="max_retries", job_id=job_id)
        failure_count = _as_int(raw.get("failure_count", raw.get("planned_failures", raw.get("failures", 0))), field_name="failure_count", job_id=job_id)
        if max_retries < 0 or failure_count < 0:
            raise NormalizationError("JOB_RETRY_INVALID", "重试上限与失败次数不能为负数", job_id=job_id, field_name="max_retries/failure_count")

        gpu_count, gpu_models, gpu_memory_mb = _parse_job_gpu(raw, job_id, issues)
        if gpu_memory_mb < 0:
            raise NormalizationError("JOB_GPU_MEMORY_INVALID", "GPU 显存需求不能为负", job_id=job_id, field_name="gpu_memory")

        tags_value = raw.get("tags", raw.get("labels", []))
        tags = [str(tag) for tag in tags_value] if isinstance(tags_value, list) else [str(tags_value)]
        job_batch = str(raw.get("batch_id") or raw.get("experiment_batch_id") or batch_id)
        return JobProfile(
            job_id=job_id,
            batch_id=job_batch,
            arrival_time=arrival,
            priority=priority,
            cpu_cores=cpu,
            memory_mb=memory_mb,
            storage_mb=storage_mb,
            duration_seconds=duration,
            max_retries=max_retries,
            failure_count=failure_count,
            gpu_count=gpu_count,
            gpu_models=gpu_models,
            gpu_memory_mb=gpu_memory_mb,
            name=raw.get("name") or raw.get("job_name"),
            molecule_file=raw.get("molecule_file") or raw.get("structure_file") or raw.get("structure"),
            label_file=raw.get("label_file") or raw.get("annotations_file") or raw.get("property_file"),
            experiment_batch=raw.get("experiment_batch") or raw.get("experiment_batch_config"),
            tags=tags,
            raw=raw,
        )
    except NormalizationError as exc:
        _issue(
            issues,
            code=exc.code,
            message=str(exc),
            job_id=exc.job_id or job_id,
            field_name=exc.field_name,
            detail={"value": exc.value},
        )
        return None


def _add_gpu_type(
    devices: list[GpuDevice],
    node_id: str,
    model: Any,
    count: int,
    memory_value: Any,
    memory_key: str | None,
    issues: list[ValidationIssue],
    explicit_id: str | None = None,
) -> None:
    if count <= 0:
        return
    memory_mb = 0.0
    if memory_value is not None:
        memory_mb = _parse_size_field(memory_value, memory_key, kind="gpu_memory", node_id=node_id)
    if not model:
        _issue(issues, code="NODE_GPU_MODEL_MISSING", severity="error", message=f"节点 {node_id} 存在未声明型号的 GPU", node_id=node_id, field_name="gpu.model")
        model_text = "UNKNOWN_GPU"
    else:
        model_text = str(model)
    if memory_mb <= 0:
        _issue(issues, code="NODE_GPU_MEMORY_MISSING", severity="warning", message=f"节点 {node_id} 的 GPU {model_text} 未声明显存，按 0 MB 参与显式容量校验", node_id=node_id, field_name="gpu.memory")
    for copy_index in range(count):
        if explicit_id:
            gpu_id = explicit_id if count == 1 else f"{explicit_id}-{copy_index + 1:02d}"
        else:
            gpu_id = f"{node_id}-GPU-{len(devices) + 1:02d}"
        devices.append(GpuDevice(gpu_id=gpu_id, model=model_text, memory_mb=memory_mb))


def normalize_node(raw: Any, index: int, issues: list[ValidationIssue]) -> NodeProfile | None:
    if not isinstance(raw, dict):
        _issue(issues, code="NODE_DECLARATION_INVALID", message=f"第 {index + 1} 条节点声明不是对象: {raw!r}", field_name="nodes", detail={"index": index})
        return None
    fallback_id = f"NODE-{index + 1:04d}"
    node_id = str(raw.get("node_id") or raw.get("id") or raw.get("hostname") or raw.get("name") or fallback_id)
    try:
        cpu_value, cpu_key = _first(raw, ["cpu_cores", "cpu_count", "cpu", "cores", "num_cpus"])
        cpu = parse_cpu_cores(cpu_value if cpu_value is not None else 1, field_name=cpu_key or "cpu_cores", node_id=node_id)
        if cpu <= 0:
            raise NormalizationError("NODE_CPU_INVALID", "节点 CPU 核数必须大于 0", node_id=node_id, field_name=cpu_key or "cpu_cores", value=cpu)

        memory_value, memory_key = _first(raw, ["memory_mb", "mem_mb", "ram_mb", "memory_gb", "mem_gb", "ram_gb", "memory_size", "memory", "mem", "ram"])
        memory_mb = _parse_size_field(memory_value if memory_value is not None else 1024, memory_key, kind="memory", node_id=node_id)
        if memory_mb <= 0:
            raise NormalizationError("NODE_MEMORY_INVALID", "节点内存必须大于 0", node_id=node_id, field_name=memory_key or "memory", value=memory_mb)

        storage_value, storage_key = _first(raw, ["local_storage_mb", "storage_mb", "scratch_mb", "local_scratch_mb", "local_storage_gb", "storage_gb", "scratch_gb", "local_storage", "storage", "scratch", "local_scratch", "disk"])
        storage_mb = _parse_size_field(storage_value if storage_value is not None else 0, storage_key, kind="storage", node_id=node_id)

        devices: list[GpuDevice] = []
        gpus_value, gpus_key = _first(raw, ["gpus", "gpu_devices", "gpu_inventory"])
        if isinstance(gpus_value, list):
            for item_index, item in enumerate(gpus_value):
                if isinstance(item, str):
                    _add_gpu_type(devices, node_id, item, 1, None, None, issues)
                elif isinstance(item, dict):
                    count = _as_int(item.get("count", 1), field_name=f"{gpus_key}[{item_index}].count", node_id=node_id)
                    memory_value, memory_key = _first(item, ["memory_mb", "memory_gb", "memory", "vram"])
                    explicit_id = item.get("gpu_id") or item.get("device_id") or item.get("id")
                    _add_gpu_type(devices, node_id, item.get("model") or item.get("type") or item.get("name"), count, memory_value, memory_key, issues, explicit_id=str(explicit_id) if explicit_id else None)
                else:
                    raise NormalizationError("NODE_GPU_DECLARATION_INVALID", f"无法解析 GPU 设备项: {item!r}", node_id=node_id, field_name=f"{gpus_key}[{item_index}]")
        elif gpus_value is not None:
            raise NormalizationError("NODE_GPU_DECLARATION_INVALID", f"GPU 设备清单必须是数组: {gpus_value!r}", node_id=node_id, field_name=gpus_key)

        gpu_models_value, _ = _first(raw, ["gpu_models", "gpu_types"])
        if isinstance(gpu_models_value, list):
            for item_index, item in enumerate(gpu_models_value):
                if isinstance(item, str):
                    _add_gpu_type(devices, node_id, item, 1, None, None, issues)
                elif isinstance(item, dict):
                    count = _as_int(item.get("count", 1), field_name=f"gpu_models[{item_index}].count", node_id=node_id)
                    memory_value, memory_key = _first(item, ["memory_mb", "memory_gb", "memory", "vram"])
                    _add_gpu_type(devices, node_id, item.get("model") or item.get("type") or item.get("name"), count, memory_value, memory_key, issues)

        if not devices:
            gpu_value, _ = _first(raw, ["gpu"])
            if isinstance(gpu_value, dict):
                count = _as_int(gpu_value.get("count", 1), field_name="gpu.count", node_id=node_id)
                memory_value, memory_key = _first(gpu_value, ["memory_mb", "memory_gb", "memory", "vram"])
                _add_gpu_type(devices, node_id, gpu_value.get("model") or gpu_value.get("type") or gpu_value.get("name"), count, memory_value, memory_key, issues)
            elif isinstance(gpu_value, str):
                _add_gpu_type(devices, node_id, gpu_value, 1, None, None, issues)

        count_value, _ = _first(raw, ["gpu_count", "gpu_num", "gpu_cards"])
        model_value, _ = _first(raw, ["gpu_model", "gpu_type"])
        memory_value, memory_key = _first(raw, ["gpu_memory_mb", "gpu_memory_gb", "gpu_memory", "gpu_vram"])
        if count_value is not None or model_value is not None or memory_value is not None:
            count = _as_int(count_value or (1 if model_value else 0), field_name="gpu_count", node_id=node_id)
            _add_gpu_type(devices, node_id, model_value, count, memory_value, memory_key, issues)

        tags_value = raw.get("tags", [])
        tags = [str(tag) for tag in tags_value] if isinstance(tags_value, list) else [str(tags_value)]
        return NodeProfile(node_id=node_id, cpu_cores=cpu, memory_mb=memory_mb, storage_mb=storage_mb, gpu_devices=devices, name=raw.get("name") or raw.get("hostname"), tags=tags, raw=raw)
    except NormalizationError as exc:
        _issue(issues, code=exc.code, message=str(exc), node_id=exc.node_id or node_id, field_name=exc.field_name, detail={"value": exc.value})
        return None


def normalize_events(raw_events: Any, jobs: list[JobProfile], nodes: list[NodeProfile], issues: list[ValidationIssue]) -> list[EventSpec]:
    if raw_events is None:
        return []
    if isinstance(raw_events, dict):
        raw_events = raw_events.get("events", raw_events.get("event_samples", []))
    if not isinstance(raw_events, list):
        _issue(issues, code="EVENT_DECLARATION_INVALID", message="事件样本必须是数组", field_name="events")
        return []
    job_ids = {job.job_id for job in jobs}
    node_ids = {node.node_id for node in nodes}
    aliases = {
        "completion": "job_completion",
        "job_completed": "job_completion",
        "complete": "job_completion",
        "failure": "job_failure",
        "execution_failure": "job_failure",
        "job_fail": "job_failure",
        "preempt": "priority_preempt",
        "preemption": "priority_preempt",
        "priority_jump": "priority_preempt",
        "node_outage": "node_failure",
        "node_down": "node_failure",
        "node_fail": "node_failure",
        "node_recovery": "node_recovery",
    }
    events: list[EventSpec] = []
    for index, raw in enumerate(raw_events):
        if not isinstance(raw, dict):
            _issue(issues, code="EVENT_DECLARATION_INVALID", message=f"第 {index + 1} 条事件不是对象", field_name=f"events[{index}]")
            continue
        event_type = aliases.get(str(raw.get("type", "")).strip().lower(), str(raw.get("type", "")).strip())
        try:
            event_time = parse_duration_seconds(raw.get("time", raw.get("logical_time", 0)), field_name=f"events[{index}].time")
        except NormalizationError as exc:
            _issue(issues, code=exc.code, message=str(exc), field_name=exc.field_name or f"events[{index}].time")
            continue
        job_id = raw.get("job_id") or raw.get("target_job_id")
        node_id = raw.get("node_id") or raw.get("target_node_id")
        if job_id and str(job_id) not in job_ids:
            _issue(issues, code="EVENT_JOB_NOT_FOUND", message=f"事件引用了不存在的作业 {job_id}", job_id=str(job_id), field_name=f"events[{index}].job_id")
            continue
        if node_id and str(node_id) not in node_ids:
            _issue(issues, code="EVENT_NODE_NOT_FOUND", message=f"事件引用了不存在的节点 {node_id}", node_id=str(node_id), field_name=f"events[{index}].node_id")
            continue
        if event_type == "priority_preempt" and not job_id:
            _issue(issues, code="EVENT_MISSING_TARGET", message="高优先级插队事件必须提供 job_id", field_name=f"events[{index}].job_id")
            continue
        if event_type == "node_failure" and not node_id:
            _issue(issues, code="EVENT_MISSING_NODE", message="节点故障事件必须提供 node_id", field_name=f"events[{index}].node_id")
            continue
        priority = None
        if raw.get("priority") is not None:
            try:
                priority = parse_priority(raw.get("priority"))
            except NormalizationError as exc:
                _issue(issues, code=exc.code, message=str(exc), field_name=f"events[{index}].priority")
                continue
        duration = None
        if raw.get("duration") is not None or raw.get("duration_seconds") is not None:
            duration = parse_duration_seconds(raw.get("duration", raw.get("duration_seconds")), field_name=f"events[{index}].duration")
        end_time = None
        if raw.get("end_time") is not None:
            end_time = parse_duration_seconds(raw.get("end_time"), field_name=f"events[{index}].end_time")
        payload = {key: value for key, value in raw.items() if key not in {"type", "time", "job_id", "target_job_id", "node_id", "target_node_id", "priority", "duration", "duration_seconds", "end_time"}}
        events.append(
            EventSpec(
                seq=index,
                time=event_time,
                event_type=event_type,
                job_id=str(job_id) if job_id else None,
                node_id=str(node_id) if node_id else None,
                priority=priority,
                duration_seconds=duration,
                end_time=end_time,
                reason=raw.get("reason") or raw.get("message"),
                payload=payload,
            )
        )
    return sorted(events, key=lambda event: (event.time, event.seq))


def normalize_dataset(payload: Any, *, source: str = "inline") -> Dataset:
    if isinstance(payload, list):
        payload = {"jobs": payload}
    if not isinstance(payload, dict):
        raise NormalizationError("DATASET_DECLARATION_INVALID", "调度输入必须是 JSON 对象或作业数组")

    batch_id = str(payload.get("batch_id") or payload.get("batch") or payload.get("experiment_batch") or "BATCH-DEFAULT")
    seed_value = payload.get("seed")
    if seed_value is None and isinstance(payload.get("generator"), dict):
        seed_value = payload["generator"].get("seed")
    seed = int(seed_value) if seed_value is not None else None

    issues: list[ValidationIssue] = []
    raw_jobs = payload.get("jobs", payload.get("job_list", []))
    raw_nodes = payload.get("nodes", payload.get("node_declarations", []))
    raw_events = payload.get("events", payload.get("event_samples", []))
    if isinstance(raw_jobs, dict):
        raw_jobs = raw_jobs.get("jobs", [])
    if isinstance(raw_nodes, dict):
        raw_nodes = raw_nodes.get("nodes", [])

    jobs: list[JobProfile] = []
    seen_job_ids: set[str] = set()
    for index, raw_job in enumerate(raw_jobs or []):
        job = normalize_job(raw_job, index, batch_id, issues)
        if job is None:
            continue
        if job.job_id in seen_job_ids:
            _issue(issues, code="DUPLICATE_JOB_ID", message=f"作业标识重复: {job.job_id}", job_id=job.job_id, field_name="job_id")
            continue
        seen_job_ids.add(job.job_id)
        jobs.append(job)

    nodes: list[NodeProfile] = []
    seen_node_ids: set[str] = set()
    for index, raw_node in enumerate(raw_nodes or []):
        node = normalize_node(raw_node, index, issues)
        if node is None:
            continue
        if node.node_id in seen_node_ids:
            _issue(issues, code="DUPLICATE_NODE_ID", message=f"节点标识重复: {node.node_id}", node_id=node.node_id, field_name="node_id")
            continue
        seen_node_ids.add(node.node_id)
        nodes.append(node)

    from .capacity import validate_fleet_capacity

    validate_fleet_capacity(jobs, nodes, issues)
    events = normalize_events(raw_events, jobs, nodes, issues)
    return Dataset(
        batch_id=batch_id,
        jobs=jobs,
        nodes=nodes,
        events=events,
        issues=issues,
        seed=seed,
        input_hash=input_fingerprint(payload),
        source=source,
    )


def _read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_dataset(input_dir: str | Path = "input") -> Dataset:
    directory = Path(input_dir)
    if not directory.exists():
        raise FileNotFoundError(f"输入目录不存在: {directory}")

    def find_file(names: list[str]) -> Path | None:
        for name in names:
            path = directory / name
            if path.exists():
                return path
        return None

    jobs_path = find_file(["jobs.json", "job_list.json", "jobs.yaml"])
    nodes_path = find_file(["nodes.json", "node_declarations.json", "nodes.yaml"])
    events_path = find_file(["events.json", "event_samples.json", "events.yaml"])
    manifest_path = find_file(["manifest.json", "dataset_manifest.json"])
    if jobs_path is None or nodes_path is None:
        raise FileNotFoundError(f"输入目录必须包含 jobs.json 与 nodes.json: {directory}")

    jobs_doc = _read_json(jobs_path)
    nodes_doc = _read_json(nodes_path)
    events_doc = _read_json(events_path) if events_path else {"events": []}
    manifest_doc = _read_json(manifest_path) if manifest_path else {}

    raw_jobs = jobs_doc.get("jobs", jobs_doc) if isinstance(jobs_doc, dict) else jobs_doc
    raw_nodes = nodes_doc.get("nodes", nodes_doc) if isinstance(nodes_doc, dict) else nodes_doc
    raw_events = events_doc.get("events", events_doc) if isinstance(events_doc, dict) else events_doc
    batch_id = None
    if isinstance(jobs_doc, dict):
        batch_id = jobs_doc.get("batch_id") or jobs_doc.get("batch")
    if not batch_id and isinstance(manifest_doc, dict):
        batch_id = manifest_doc.get("batch_id")
    seed = None
    if isinstance(manifest_doc, dict):
        seed = manifest_doc.get("seed")
    if seed is None and isinstance(jobs_doc, dict):
        seed = jobs_doc.get("seed") or (jobs_doc.get("generator") or {}).get("seed") if isinstance(jobs_doc.get("generator"), dict) else jobs_doc.get("seed")

    payload = {
        "batch_id": batch_id or "BATCH-FROM-FILE",
        "seed": seed,
        "jobs": raw_jobs,
        "nodes": raw_nodes,
        "events": raw_events,
    }
    dataset = normalize_dataset(payload, source=str(directory.resolve()))
    dataset.input_hash = input_fingerprint({"jobs": jobs_doc, "nodes": nodes_doc, "events": events_doc, "manifest": manifest_doc})
    return dataset
