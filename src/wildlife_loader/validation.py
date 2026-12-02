from __future__ import annotations

from typing import Any

from . import codes
from .errors import FieldError, ValidationError
from .model import BatchRequest, CaseInput, MemoryLease, ReleaseEvent, Shard


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _require_object(value: Any, path: str, errors: list[FieldError], code: int) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        errors.append(FieldError(path, code, f"{path} 必须是 JSON 对象", value))
        return None
    return value


def _nonempty_string(value: Any, path: str, errors: list[FieldError], code: int) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(FieldError(path, code, f"{path} 必须是非空字符串", value))
        return None
    return value


def find_dependency_cycles(shards: list[Shard]) -> list[list[str]]:
    by_id = {shard.shard_id: shard for shard in shards}
    color: dict[str, int] = {shard.shard_id: 0 for shard in shards}
    cycles: list[list[str]] = []
    seen_cycles: set[tuple[str, ...]] = set()

    def dfs(node: str, stack: list[str]) -> None:
        color[node] = 1
        stack.append(node)
        for dep in sorted(by_id[node].dependencies):
            if dep not in by_id:
                continue
            if color[dep] == 0:
                dfs(dep, stack)
            elif color[dep] == 1:
                start = stack.index(dep)
                cycle = stack[start:] + [dep]
                key = tuple(cycle[:-1])
                if key not in seen_cycles:
                    seen_cycles.add(key)
                    cycles.append(cycle)
        stack.pop()
        color[node] = 2

    for shard in sorted(shards, key=lambda item: item.shard_id):
        if color[shard.shard_id] == 0:
            dfs(shard.shard_id, [])
    return cycles


def parse_case(data: Any) -> CaseInput:
    errors: list[FieldError] = []
    root = _require_object(data, "$", errors, codes.BUSINESS_FIELD_TYPE)
    if root is None:
        raise ValidationError("输入不是有效的用例对象", errors, codes.BUSINESS_MANIFEST_INVALID)

    seed_value = root.get("seed")
    seed: int | None = None
    if seed_value is not None:
        if _is_int(seed_value):
            seed = seed_value
        else:
            errors.append(FieldError("seed", codes.BUSINESS_FIELD_TYPE, "seed 必须是整数", seed_value))

    schema_value = root.get("schema", "wildlife-loader/case/v1")
    if not isinstance(schema_value, str) or not schema_value.strip():
        errors.append(FieldError("schema", codes.BUSINESS_FIELD_TYPE, "schema 必须是非空字符串", schema_value))
        schema_value = "wildlife-loader/case/v1"

    lease_raw = _require_object(root.get("memory_lease"), "memory_lease", errors, codes.BUSINESS_INVALID_LEASE)
    lease = _parse_lease(lease_raw, errors) if lease_raw is not None else _default_lease(errors)

    shards_raw = root.get("shards")
    if not isinstance(shards_raw, list) or not shards_raw:
        errors.append(
            FieldError(
                "shards",
                codes.BUSINESS_MANIFEST_INVALID,
                "shards 必须是非空数组，每项描述一个模型分片",
                shards_raw,
            )
        )
        shards: tuple[Shard, ...] = ()
    else:
        shards = tuple(_parse_shards(shards_raw, errors))

    requests_raw = root.get("requests")
    if not isinstance(requests_raw, list):
        errors.append(
            FieldError("requests", codes.BUSINESS_INVALID_REQUEST, "requests 必须是数组", requests_raw)
        )
        requests: tuple[BatchRequest, ...] = ()
    else:
        requests = tuple(_parse_requests(requests_raw, lease, errors))

    if shards:
        _validate_references_and_graph(shards, errors)

    injection_raw = root.get("injection", {})
    if injection_raw is None:
        injection: dict[str, Any] = {}
    elif isinstance(injection_raw, dict):
        injection = dict(injection_raw)
    else:
        errors.append(FieldError("injection", codes.BUSINESS_FIELD_TYPE, "injection 必须是对象", injection_raw))
        injection = {}

    if errors:
        primary = errors[0].code if errors else codes.BUSINESS_MANIFEST_INVALID
        raise ValidationError(
            f"输入校验失败，共 {len(errors)} 个字段问题；内核未进入装载",
            errors,
            primary,
        )

    return CaseInput(
        seed=seed,
        schema=schema_value,
        lease=lease,
        shards=shards,
        requests=requests,
        injection=injection,
        raw=root,
    )


def _default_lease(errors: list[FieldError]) -> MemoryLease:
    errors.append(FieldError("memory_lease", codes.BUSINESS_INVALID_LEASE, "缺少 memory_lease 显存租约声明"))
    return MemoryLease(0, 0, "wildlife-v1-old", 1, 1, 0, "full_gpu", 0, ())


def _parse_lease(raw: dict[str, Any], errors: list[FieldError]) -> MemoryLease:
    capacity = raw.get("capacity_bytes")
    old_bytes = raw.get("old_version_bytes")
    if not _is_int(capacity) or capacity < 0:
        errors.append(FieldError("memory_lease.capacity_bytes", codes.BUSINESS_INVALID_LEASE, "capacity_bytes 必须是非负整数", capacity))
        capacity = 0
    if not _is_int(old_bytes) or old_bytes < 0:
        errors.append(FieldError("memory_lease.old_version_bytes", codes.BUSINESS_INVALID_LEASE, "old_version_bytes 必须是非负整数", old_bytes))
        old_bytes = 0

    old_id = raw.get("old_version_id", "wildlife-v1-old")
    if not isinstance(old_id, str) or not old_id.strip():
        errors.append(FieldError("memory_lease.old_version_id", codes.BUSINESS_INVALID_LEASE, "old_version_id 必须是非空字符串", old_id))
        old_id = "wildlife-v1-old"

    load_rate = raw.get("load_bytes_per_tick", 2 * 1024 * 1024)
    if not _is_int(load_rate) or load_rate <= 0:
        errors.append(FieldError("memory_lease.load_bytes_per_tick", codes.BUSINESS_INVALID_LEASE, "load_bytes_per_tick 必须是正整数", load_rate))
        load_rate = 2 * 1024 * 1024

    photos_rate = raw.get("inference_photos_per_tick", 4)
    if not _is_int(photos_rate) or photos_rate <= 0:
        errors.append(FieldError("memory_lease.inference_photos_per_tick", codes.BUSINESS_INVALID_LEASE, "inference_photos_per_tick 必须是正整数", photos_rate))
        photos_rate = 4

    workspace_per_photo = raw.get("workspace_bytes_per_photo", 128 * 1024)
    if not _is_int(workspace_per_photo) or workspace_per_photo < 0:
        errors.append(FieldError("memory_lease.workspace_bytes_per_photo", codes.BUSINESS_INVALID_LEASE, "workspace_bytes_per_photo 必须是非负整数", workspace_per_photo))
        workspace_per_photo = 128 * 1024

    scope = raw.get("accounting_scope", "full_gpu")
    if scope not in ("full_gpu", "shadow_lease"):
        errors.append(FieldError("memory_lease.accounting_scope", codes.BUSINESS_INVALID_LEASE, "accounting_scope 只能是 full_gpu 或 shadow_lease", scope))
        scope = "full_gpu"

    transient = raw.get("preexisting_transient_bytes", 0)
    if not _is_int(transient) or transient < 0:
        errors.append(FieldError("memory_lease.preexisting_transient_bytes", codes.BUSINESS_INVALID_LEASE, "preexisting_transient_bytes 必须是非负整数", transient))
        transient = 0

    releases: list[ReleaseEvent] = []
    release_raw = raw.get("release_events", [])
    if not isinstance(release_raw, list):
        errors.append(FieldError("memory_lease.release_events", codes.BUSINESS_INVALID_LEASE, "release_events 必须是数组", release_raw))
    else:
        for index, event_raw in enumerate(release_raw):
            path = f"memory_lease.release_events[{index}]"
            if not isinstance(event_raw, dict):
                errors.append(FieldError(path, codes.BUSINESS_INVALID_LEASE, f"{path} 必须是对象", event_raw))
                continue
            event_time = event_raw.get("time")
            event_bytes = event_raw.get("bytes")
            reason = event_raw.get("reason", "memory release")
            if not _is_int(event_time) or event_time < 0:
                errors.append(FieldError(f"{path}.time", codes.BUSINESS_INVALID_LEASE, "释放时刻 time 必须是非负整数", event_time))
                event_time = 0
            if not _is_int(event_bytes) or event_bytes <= 0:
                errors.append(FieldError(f"{path}.bytes", codes.BUSINESS_INVALID_LEASE, "释放字节 bytes 必须是正整数", event_bytes))
                event_bytes = 1
            if not isinstance(reason, str):
                errors.append(FieldError(f"{path}.reason", codes.BUSINESS_INVALID_LEASE, "reason 必须是字符串", reason))
                reason = "memory release"
            releases.append(ReleaseEvent(event_time, event_bytes, reason))
    releases.sort(key=lambda item: (item.time, item.bytes, item.reason))

    return MemoryLease(
        capacity_bytes=capacity,
        old_version_bytes=old_bytes,
        old_version_id=old_id,
        load_bytes_per_tick=load_rate,
        inference_photos_per_tick=photos_rate,
        workspace_bytes_per_photo=workspace_per_photo,
        accounting_scope=scope,
        preexisting_transient_bytes=transient,
        release_events=tuple(releases),
    )


def _parse_shards(raw_list: list[Any], errors: list[FieldError]) -> list[Shard]:
    shards: list[Shard] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_list):
        path = f"shards[{index}]"
        obj = _require_object(item, path, errors, codes.BUSINESS_MANIFEST_INVALID)
        if obj is None:
            continue
        shard_id = _nonempty_string(obj.get("shard_id"), f"{path}.shard_id", errors, codes.BUSINESS_FIELD_TYPE)
        tensor = _nonempty_string(obj.get("tensor"), f"{path}.tensor", errors, codes.BUSINESS_FIELD_TYPE)
        version_id = obj.get("version_id", "wildlife-v2-new")
        if not isinstance(version_id, str) or not version_id.strip():
            errors.append(FieldError(f"{path}.version_id", codes.BUSINESS_FIELD_TYPE, "version_id 必须是非空字符串", version_id))
            version_id = "wildlife-v2-new"

        size = obj.get("size_bytes")
        if not _is_int(size):
            errors.append(FieldError(f"{path}.size_bytes", codes.BUSINESS_NEGATIVE_SIZE, "size_bytes 必须是整数", size))
            size = 0
        elif size < 0:
            errors.append(FieldError(f"{path}.size_bytes", codes.BUSINESS_NEGATIVE_SIZE, f"分片 {shard_id or path} 的 size_bytes 不能为负: {size}", size))
            size = 0

        deps_raw = obj.get("dependencies", [])
        dependencies: list[str] = []
        if deps_raw is None:
            deps_raw = []
        if not isinstance(deps_raw, list):
            errors.append(FieldError(f"{path}.dependencies", codes.BUSINESS_FIELD_TYPE, "dependencies 必须是分片标识数组", deps_raw))
        else:
            for dep_index, dep in enumerate(deps_raw):
                dep_path = f"{path}.dependencies[{dep_index}]"
                if not isinstance(dep, str) or not dep.strip():
                    errors.append(FieldError(dep_path, codes.BUSINESS_FIELD_TYPE, "依赖前驱分片标识必须是非空字符串", dep))
                else:
                    dependencies.append(dep)
        dependencies = list(dict.fromkeys(dependencies))

        if shard_id is not None:
            if shard_id in seen_ids:
                errors.append(FieldError(f"{path}.shard_id", codes.BUSINESS_DUPLICATE_ID, f"分片标识重复: {shard_id}", shard_id))
            seen_ids.add(shard_id)
        if shard_id is not None and tensor is not None:
            shards.append(
                Shard(
                    shard_id=shard_id,
                    size_bytes=size,
                    dependencies=tuple(dependencies),
                    tensor=tensor,
                    version_id=version_id,
                )
            )
    return shards


def _parse_requests(raw_list: list[Any], lease: MemoryLease, errors: list[FieldError]) -> list[BatchRequest]:
    requests: list[BatchRequest] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(raw_list):
        path = f"requests[{index}]"
        obj = _require_object(item, path, errors, codes.BUSINESS_INVALID_REQUEST)
        if obj is None:
            continue
        batch_id = _nonempty_string(obj.get("batch_id"), f"{path}.batch_id", errors, codes.BUSINESS_INVALID_REQUEST)
        arrival = obj.get("arrival_time")
        max_latency = obj.get("max_latency_ticks")
        if not _is_int(arrival) or arrival < 0:
            errors.append(FieldError(f"{path}.arrival_time", codes.BUSINESS_INVALID_REQUEST, "arrival_time 必须是非负整数", arrival))
            arrival = 0
        if not _is_int(max_latency) or max_latency <= 0:
            errors.append(FieldError(f"{path}.max_latency_ticks", codes.BUSINESS_INVALID_REQUEST, "max_latency_ticks 必须是正整数", max_latency))
            max_latency = 1

        photo_count = obj.get("photo_count", 1)
        if not _is_int(photo_count) or photo_count < 0:
            errors.append(FieldError(f"{path}.photo_count", codes.BUSINESS_INVALID_REQUEST, "photo_count 必须是非负整数", photo_count))
            photo_count = 1

        workspace = obj.get("workspace_bytes")
        if workspace is None:
            workspace = photo_count * lease.workspace_bytes_per_photo
        elif not _is_int(workspace) or workspace < 0:
            errors.append(FieldError(f"{path}.workspace_bytes", codes.BUSINESS_INVALID_REQUEST, "workspace_bytes 必须是非负整数", workspace))
            workspace = photo_count * lease.workspace_bytes_per_photo

        if batch_id is not None:
            if batch_id in seen_ids:
                errors.append(FieldError(f"{path}.batch_id", codes.BUSINESS_DUPLICATE_ID, f"批号重复: {batch_id}", batch_id))
            seen_ids.add(batch_id)
        if batch_id is not None:
            requests.append(
                BatchRequest(
                    batch_id=batch_id,
                    arrival_time=arrival,
                    max_latency_ticks=max_latency,
                    photo_count=photo_count,
                    workspace_bytes=workspace,
                )
            )
    return requests


def _validate_references_and_graph(shards: tuple[Shard, ...] | list[Shard], errors: list[FieldError]) -> None:
    by_id = {shard.shard_id: shard for shard in shards}
    index_by_id = {shard.shard_id: index for index, shard in enumerate(shards)}
    for shard in shards:
        for dep in shard.dependencies:
            if dep not in by_id:
                errors.append(
                    FieldError(
                        f"shards[{index_by_id[shard.shard_id]}].dependencies",
                        codes.BUSINESS_MISSING_DEPENDENCY,
                        f"分片 {shard.shard_id} 依赖的前驱分片 {dep} 不存在",
                        dep,
                    )
                )

    cycles = find_dependency_cycles(list(shards))
    for cycle in cycles:
        cycle_text = " -> ".join(cycle)
        for node in cycle[:-1]:
            if node in index_by_id:
                errors.append(
                    FieldError(
                        f"shards[{index_by_id[node]}].dependencies",
                        codes.BUSINESS_DEPENDENCY_CYCLE,
                        f"分片依赖成环: {cycle_text}",
                        {"cycle": cycle},
                    )
                )


def topological_order(shards: tuple[Shard, ...] | list[Shard]) -> list[str]:
    """Unique greedy topological order: size desc, then ID asc in ready set."""
    by_id = {shard.shard_id: shard for shard in shards}
    indegree = {shard.shard_id: len(set(shard.dependencies)) for shard in shards}
    dependents: dict[str, list[str]] = {shard.shard_id: [] for shard in shards}
    for shard in shards:
        for dep in set(shard.dependencies):
            if dep in dependents:
                dependents[dep].append(shard.shard_id)

    ready = [shard.shard_id for shard in shards if indegree[shard.shard_id] == 0]
    order: list[str] = []
    while ready:
        ready.sort(key=lambda sid: (-by_id[sid].size_bytes, sid))
        current = ready.pop(0)
        order.append(current)
        for dependent in sorted(dependents[current]):
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    return order
