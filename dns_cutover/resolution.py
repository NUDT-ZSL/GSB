"""终端解析版本映射（业务要求 1）。"""

from __future__ import annotations

from .models import NEW, OLD, events_sorted


def _event_at(project: dict, version: str) -> dict:
    for event in events_sorted(project):
        if event["version"] == version:
            return event
    raise KeyError(f"缺少 {version} 版本解析事件")


def effective_version(project: dict, at_time: int, cached: dict | None) -> str:
    """某终端在某逻辑时刻当前生效的解析版本。

    ``cached`` 为终端缓存描述（含 cache_status/expire_time/cached_version）。
    快照前的历史请求同样按事件时间线与缓存是否仍有效判定。
    """
    new_event = _event_at(project, NEW)
    if cached is None or cached.get("cache_status") in ("missing", "contradiction"):
        return OLD if at_time < new_event["time"] else NEW
    expire_time = cached.get("cache_expire_time", cached.get("expire_time"))
    if expire_time is None or at_time >= expire_time:
        return OLD if at_time < new_event["time"] else NEW
    return cached.get("cached_version", OLD)


def build_resolution_map(project: dict) -> list[dict]:
    """输出终端到解析版本的映射，并独立标注缺失/矛盾/过期状态。"""
    events = events_sorted(project)
    new_event = next(event for event in events if event["version"] == NEW)
    cutover_time = new_event["time"]
    new_ttl = new_event["ttl"]
    snapshot_time = project["meta"]["snapshot_time"]
    mapping: list[dict] = []

    for terminal in project["terminals"]:
        tid = terminal["terminal_id"]
        status = terminal["cache_status"]
        last_resolve = terminal["last_resolve_time"]
        cached_ttl = terminal["cached_ttl"]
        cached_version = terminal["cached_version"]
        issues: list[str] = []

        if status == "missing" or last_resolve is None or cached_ttl is None:
            expire_time = None
            first_new = cutover_time
            issues.append("cache_missing")
            snapshot_version = NEW
        else:
            expire_time = last_resolve + cached_ttl
            if expire_time < last_resolve:
                issues.append("time_contradiction")
            if cached_version == NEW and last_resolve < cutover_time:
                # 新版本事件尚未发布，终端不可能成功解析到 new 版本。
                issues.append("time_contradiction")
            if last_resolve > snapshot_time:
                # 快照时刻之后才发生的解析不可能出现在当前快照缓存中。
                issues.append("time_contradiction")

            if "time_contradiction" in issues:
                first_new = cutover_time
                snapshot_version = NEW
            else:
                first_new = max(cutover_time, expire_time)
                if status == "expired" or expire_time <= snapshot_time:
                    snapshot_version = NEW
                    issues.append("cache_expired")
                elif cached_version == NEW:
                    snapshot_version = NEW
                else:
                    snapshot_version = OLD

        mapping.append(
            {
                "terminal_id": tid,
                "observed_cache_status": status,
                "last_resolve_time": last_resolve,
                "effective_time": terminal.get("effective_time", last_resolve),
                "cached_ttl": cached_ttl,
                "cached_version": cached_version,
                "cache_expire_time": expire_time,
                "cutover_time": cutover_time,
                "first_new_resolution_time": first_new,
                "snapshot_effective_version": snapshot_version,
                "new_record_ttl": new_ttl,
                "issues": issues,
                "flag": issues[0] if issues else "ok",
            }
        )
    return mapping


def cache_descriptors(project: dict, resolution_map: list[dict]) -> dict[str, dict]:
    return {row["terminal_id"]: row for row in resolution_map}
