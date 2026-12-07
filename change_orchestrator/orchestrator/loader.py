"""输入清单加载与统一变更表归一化（业务要求 1）。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .dependency import ServiceDependencyGraph
from .models import Change, FieldIssue, InvalidApplication, WindowSpec
from .resources import ResourceRegistry


def load_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def parse_window(window_doc: dict[str, Any], source_file: str = "window.json") -> WindowSpec:
    window_id = str(window_doc.get("window_id") or window_doc.get("id") or "WINDOW").strip()
    start_iso = str(window_doc.get("start") or window_doc.get("start_at")
                    or window_doc.get("start_iso") or "")
    minutes = int(window_doc.get("window_minutes")
                  or window_doc.get("length_minutes")
                  or window_doc.get("minutes") or 0)
    rules = dict(window_doc.get("rules") or {})
    # 业务规则默认值：同服务变更互斥；窗口级结构冲突即裁决（复盘教训）；
    # 批容量按批内串行累计时长做保守口径。
    rules.setdefault("same_service_mutex", True)
    rules.setdefault("conflict_scope", "window")
    rules.setdefault("require_time_overlap", False)
    rules.setdefault("capacity_accounting", "serial_sum")
    rules.setdefault("batch_capacity_minutes", minutes)
    return WindowSpec(window_id=window_id, start_iso=start_iso, minutes=minutes,
                      rules=rules, source=source_file)


def parse_iso_datetime(value: str, window_tz: timezone | None = None) -> datetime:
    text = value.strip().replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=window_tz or timezone(timedelta(hours=8)))
    return dt


def window_start_datetime(window: WindowSpec) -> datetime | None:
    if not window.start_iso:
        return None
    return parse_iso_datetime(window.start_iso)


def extract_change_records(changes_doc: Any) -> list[dict[str, Any]]:
    """支持顶层列表或 {"changes": [...]} / {"requests": [...]} 两种清单形态。"""
    if isinstance(changes_doc, list):
        return [r for r in changes_doc if isinstance(r, dict)]
    if isinstance(changes_doc, dict):
        for key in ("changes", "requests", "items", "applications"):
            items = changes_doc.get(key)
            if isinstance(items, list):
                return [r for r in items if isinstance(r, dict)]
    return []


def _as_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, bool):
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def normalize_changes(
    records: list[dict[str, Any]],
    window: WindowSpec,
    service_graph: ServiceDependencyGraph,
    source_file: str = "changes.json",
) -> tuple[list[Change], list[InvalidApplication]]:
    """把原始申请归一为 Change；硬错误记录到 issues 并归入无效清单。"""
    valid: list[Change] = []
    invalid: list[InvalidApplication] = []
    window_start = window_start_datetime(window)
    known_ids = {
        str(r.get("change_id") or r.get("id") or "").strip()
        for r in records if r.get("change_id") or r.get("id")
    }

    for index, raw in enumerate(records):
        loc = f"{source_file}:changes[{index}]"
        raw_id = raw.get("change_id") or raw.get("id")
        change_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else ""
        issues: list[FieldIssue] = []
        sources: dict[str, str] = {}

        def src(field_name: str, sub: str = "") -> str:
            return f"{loc}.{field_name}{sub}"

        if not change_id:
            issues.append(FieldIssue(
                "missing_change_id", "change_id",
                "申请缺少 change_id 字段，无法建立统一变更表标识",
                source=loc, value=raw_id))
            ref = f"changes[{index}]"
            invalid.append(InvalidApplication(ref=ref, change_id=None, index=index,
                                              issues=issues, raw=raw))
            continue
        sources["change_id"] = src("change_id")

        team = str(raw.get("team") or raw.get("owner_team") or raw.get("team_id") or "").strip()
        if not team:
            issues.append(FieldIssue("missing_field", "team", "缺少归属团队 team 字段",
                                    source=src("team")))
        sources["team"] = src("team")

        title = str(raw.get("title") or raw.get("name") or "").strip()
        change_type = str(raw.get("change_type") or raw.get("type") or "").strip()
        if not change_type:
            issues.append(FieldIssue("missing_field", "change_type",
                                    "缺少变更类型 change_type 字段",
                                    source=src("change_type")))
        sources["change_type"] = src("change_type")

        # 受影响服务：支持单值 service_id 或列表 affected_services/services
        services_raw = raw.get("affected_services") or raw.get("services")
        affected: list[str] = []
        if isinstance(services_raw, list):
            affected = [str(s).strip() for s in services_raw if str(s).strip()]
        single = raw.get("service_id") or raw.get("service")
        if single is not None and str(single).strip():
            affected.insert(0, str(single).strip())
        # 去重保序
        seen_svc: set[str] = set()
        affected = [s for s in affected if not (s in seen_svc or seen_svc.add(s))]
        if not affected:
            issues.append(FieldIssue("missing_field", "service_id",
                                    "缺少受影响服务 service_id 字段",
                                    source=src("service_id")))
        else:
            sources["affected_services"] = src("service_id")
            for svc in affected:
                if not service_graph.is_known_service(svc):
                    issues.append(FieldIssue(
                        "unknown_service", "service_id",
                        f"引用的服务 {svc!r} 不在服务依赖登记表/服务目录中",
                        source=src("service_id"), value=svc))

        duration = _as_int(raw.get("duration_minutes")
                            if raw.get("duration_minutes") is not None
                            else raw.get("duration"))
        if duration is None or duration <= 0:
            issues.append(FieldIssue("invalid_duration", "duration_minutes",
                                    "变更时长 duration_minutes 缺失或不是正整数",
                                    source=src("duration_minutes"),
                                    value=raw.get("duration_minutes")))
        sources["duration_minutes"] = src("duration_minutes")

        # 计划窗口：优先 offset_minutes（相对窗口起点的分钟偏移），
        # 其次 planned_start/start_at ISO 时间。
        start_minute: int | None = None
        offset_raw = raw.get("offset_minutes")
        if offset_raw is not None and str(offset_raw).strip() != "":
            offset = _as_int(offset_raw)
            if offset is None:
                issues.append(FieldIssue("invalid_time", "offset_minutes",
                                        "offset_minutes 不是整数分钟",
                                        source=src("offset_minutes"), value=offset_raw))
            else:
                start_minute = offset
                sources["planned_start_minute"] = src("offset_minutes")
        else:
            start_iso = raw.get("planned_start") or raw.get("start_at") or raw.get("start")
            if start_iso is None or str(start_iso).strip() == "":
                issues.append(FieldIssue("missing_field", "planned_start",
                                        "缺少计划开始时间（offset_minutes 或 planned_start）",
                                        source=src("planned_start")))
            elif window_start is None:
                issues.append(FieldIssue("window_missing_start", "window.start",
                                        "窗口未配置 start，无法换算计划时间",
                                        source=window.source))
            else:
                try:
                    planned_dt = parse_iso_datetime(str(start_iso), window_start.tzinfo)
                    delta = planned_dt - window_start
                    start_minute = int(round(delta.total_seconds() / 60))
                    sources["planned_start_minute"] = src("planned_start")
                except (ValueError, OverflowError) as exc:
                    issues.append(FieldIssue("invalid_time", "planned_start",
                                            f"计划时间无法解析: {exc}",
                                            source=src("planned_start"), value=start_iso))

        end_minute: int | None = None
        explicit_end = _as_int(raw.get("planned_end_minute"))
        if start_minute is not None:
            if explicit_end is not None:
                # 申报计划时段结束点；执行时长 duration_minutes 单独用于批次容量
                end_minute = explicit_end
                sources["planned_end_minute"] = src("planned_end_minute")
            elif duration is not None and duration > 0:
                end_minute = start_minute + duration
                sources["planned_end_minute"] = src("duration_minutes")
            if end_minute is not None and (
                    start_minute < 0 or end_minute > window.minutes
                    or end_minute < start_minute):
                issues.append(FieldIssue(
                    "outside_window", "planned_end",
                    f"计划区间 [{start_minute}, {end_minute}) 分钟越出窗口长度 "
                    f"{window.minutes} 分钟",
                    source=sources.get("planned_start_minute", loc),
                    value={"start_minute": start_minute,
                           "end_minute": end_minute,
                           "window_minutes": window.minutes}))

        resources_raw = raw.get("shared_resources") or raw.get("resources") or []
        shared_resources: list[str] = []
        if isinstance(resources_raw, list):
            for item in resources_raw:
                if isinstance(item, str):
                    shared_resources.append(item.strip())
                elif isinstance(item, dict) and item.get("resource_id"):
                    shared_resources.append(str(item["resource_id"]).strip())
        shared_resources = [r for r in shared_resources if r]
        sources["shared_resources"] = src("shared_resources")

        order_after_raw = raw.get("order_after") or raw.get("prerequisites") or []
        order_after: list[str] = []
        if isinstance(order_after_raw, list):
            order_after = [str(x).strip() for x in order_after_raw if str(x).strip()]
        sources["order_after"] = src("order_after")
        for target in order_after:
            if target not in known_ids:
                issues.append(FieldIssue(
                    "unknown_order_dependency", "order_after",
                    f"order_after 引用的变更 {target!r} 不在变更请求清单中",
                    source=src("order_after"), value=target))

        change = Change(
            change_id=change_id,
            window_id=window.window_id,
            team=team,
            title=title,
            change_type=change_type,
            affected_services=affected,
            planned_start_minute=start_minute,
            duration_minutes=duration,
            planned_end_minute=end_minute,
            shared_resources=shared_resources,
            order_after=order_after,
            valid=not issues,
            issues=issues,
            sources=sources,
            raw=raw,
        )
        if issues:
            invalid.append(InvalidApplication(
                ref=change_id, change_id=change_id, index=index,
                issues=issues, raw=raw))
        else:
            valid.append(change)
    return valid, invalid


def load_window_dir(window_dir: str | Path) -> dict[str, Any]:
    """加载一个窗口目录下的四份标准输入。"""
    directory = Path(window_dir)
    window_doc = load_json(directory / "window.json")
    changes_doc = load_json(directory / "changes.json")
    deps_doc = load_json(directory / "dependencies.json")
    resources_doc = load_json(directory / "resources.json")
    window = parse_window(window_doc)
    service_graph = ServiceDependencyGraph(deps_doc, "dependencies.json")
    resource_registry = ResourceRegistry(resources_doc, "resources.json")
    records = extract_change_records(changes_doc)
    changes, invalid = normalize_changes(records, window, service_graph)
    return {
        "dir": directory,
        "window": window,
        "window_doc": window_doc,
        "changes_doc": changes_doc,
        "records": records,
        "dependencies_doc": deps_doc,
        "resources_doc": resources_doc,
        "service_graph": service_graph,
        "resource_registry": resource_registry,
        "changes": changes,
        "invalid": invalid,
    }
