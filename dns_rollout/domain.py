"""Domain constants and semantic classification helpers."""

from __future__ import annotations

from typing import Any


BATCH_EVENT_TYPES = ("created", "ready", "probe_failed", "terminated")

EVENT_TYPE_ALIASES: dict[str, str] = {
    "created": "created",
    "create": "created",
    "creation": "created",
    "instance_created": "created",
    "创建": "created",
    "已创建": "created",
    "新建": "created",
    "ready": "ready",
    "readied": "ready",
    "readiness_ready": "ready",
    "ready_probe_passed": "ready",
    "就绪": "ready",
    "就绪通过": "ready",
    "探测通过": "ready",
    "probe_succeeded": "ready",
    "probe_success": "ready",
    "probe_failed": "probe_failed",
    "probe_failure": "probe_failed",
    "readiness_probe_failed": "probe_failed",
    "readiness_probe_failure": "probe_failed",
    "probe_fail": "probe_failed",
    "探测失败": "probe_failed",
    "就绪探测失败": "probe_failed",
    "就绪失败": "probe_failed",
    "terminated": "terminated",
    "terminate": "terminated",
    "termination": "terminated",
    "stopped": "terminated",
    "instance_terminated": "terminated",
    "终止": "terminated",
    "已终止": "terminated",
    "销毁": "terminated",
}

SEVERITY_SCORES = {
    "critical": 1.0,
    "crit": 1.0,
    "严重": 1.0,
    "critical_error": 1.0,
    "high": 0.8,
    "warning": 0.6,
    "warn": 0.6,
    "警告": 0.6,
    "medium": 0.6,
    "info": 0.4,
    "information": 0.4,
    "提示": 0.4,
    "low": 0.3,
}

SEVERITY_ALIASES = {
    "critical": "critical",
    "crit": "critical",
    "严重": "critical",
    "critical_error": "critical",
    "p0": "critical",
    "high": "high",
    "严重警告": "high",
    "p1": "high",
    "warning": "warning",
    "warn": "warning",
    "警告": "warning",
    "medium": "warning",
    "p2": "warning",
    "info": "info",
    "information": "info",
    "提示": "info",
    "low": "info",
    "p3": "info",
}

RESOLUTION_ERROR_MARKERS = (
    "resolution_error",
    "resolution_failure",
    "resolution_failed",
    "dns_resolution",
    "dns_name",
    "dns_nxdomain",
    "dns_servfail",
    "dns_timeout",
    "dns_query",
    "domain_resolution",
    "解析错误",
    "域名解析错误",
    "dns解析",
    "解析失败",
)


def normalize_event_type(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    if text in BATCH_EVENT_TYPES:
        return text
    return EVENT_TYPE_ALIASES.get(text.replace("-", "_").replace(" ", "_"))


def normalize_severity(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip().lower()
    if not text:
        return None
    return SEVERITY_ALIASES.get(text.replace("-", "_").replace(" ", "_"))


def is_resolution_error_alert(alert: dict[str, Any]) -> bool:
    category = str(alert.get("category") or "").strip().lower()
    alert_type = str(alert.get("alert_type") or alert.get("type") or "").strip().lower()
    if category in {"resolution_error", "dns_resolution_error", "解析错误", "域名解析错误"}:
        return True
    haystack = f"{category} {alert_type}"
    return any(marker in haystack for marker in RESOLUTION_ERROR_MARKERS)


DECISION_LABELS = {
    "proceed": "继续推进",
    "hold": "保持观察",
    "rollback": "回滚",
}
