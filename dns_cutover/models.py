"""工程数据模型常量、规范化与基础校验。

工程在内存中以 dict 表示、可直接 JSON 序列化；本模块只提供常量与
访问/校验函数，避免在仿真过程中出现隐式字段漂移。
"""

from __future__ import annotations

from typing import Any

OLD = "old"
NEW = "new"
PROTOCOLS = ("TCP", "QUIC")


class ProjectError(ValueError):
    """工程结构或时刻约束不合法。"""


def require_keys(obj: dict, keys: tuple[str, ...], where: str) -> None:
    missing = [key for key in keys if key not in obj]
    if missing:
        raise ProjectError(f"{where} 缺少字段: {', '.join(missing)}")


def as_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ProjectError(f"字段 {field} 必须为整数, 实际为 {value!r}")
    return value


def validate_project(project: dict) -> dict:
    """轻量结构校验，返回原工程（dict 不变），不做任何业务裁决。"""
    require_keys(
        project,
        ("project_id", "meta", "domain", "resolution_events", "backends",
         "terminals", "requests", "drain"),
        "project",
    )
    meta = project["meta"]
    require_keys(meta, ("snapshot_time", "cutover_time", "request_start"), "meta")
    for key in ("snapshot_time", "cutover_time", "request_start"):
        as_int(meta[key], f"meta.{key}")
    if not project["backends"]:
        raise ProjectError("backends 不能为空")
    backend_ids = set()
    for backend in project["backends"]:
        require_keys(backend, ("backend_id", "version", "ip", "protocol", "weight"), "backend")
        if backend["backend_id"] in backend_ids:
            raise ProjectError(f"后端标识重复: {backend['backend_id']}")
        backend_ids.add(backend["backend_id"])
        as_int(backend["weight"], f"backends.{backend['backend_id']}.weight")
    events = project["resolution_events"]
    if not events:
        raise ProjectError("resolution_events 至少需要一条变更事件")
    for event in events:
        require_keys(event, ("event_id", "time", "domain", "version", "ttl", "backend_ids"), "event")
        as_int(event["time"], f"events.{event['event_id']}.time")
        as_int(event["ttl"], f"events.{event['event_id']}.ttl")
        unknown = [bid for bid in event["backend_ids"] if bid not in backend_ids]
        if unknown:
            raise ProjectError(f"事件 {event['event_id']} 引用未知后端: {unknown}")
    for terminal in project["terminals"]:
        require_keys(
            terminal,
            ("terminal_id", "cache_status", "last_resolve_time", "effective_time",
             "cached_ttl", "cached_version", "pool"),
            "terminal",
        )
        cache = terminal["cache_status"]
        if cache not in ("fresh", "expired", "missing", "contradiction"):
            raise ProjectError(f"终端 {terminal['terminal_id']} 缓存状态非法: {cache}")
    for request in project["requests"]:
        require_keys(request, ("request_id", "terminal_id", "arrival_time", "protocol", "duration"), "request")
    drain = project["drain"]
    require_keys(drain, ("start_time", "step_seconds", "timeout_seconds", "max_idle_hold", "weight_schedule"), "drain")
    if project["domain"] != events[0]["domain"]:
        raise ProjectError("domain 与首条解析事件域名不一致")
    return project


def backends_by_id(project: dict) -> dict[str, dict]:
    return {backend["backend_id"]: backend for backend in project["backends"]}


def events_sorted(project: dict) -> list[dict]:
    return sorted(project["resolution_events"], key=lambda event: (event["time"], event["event_id"]))
