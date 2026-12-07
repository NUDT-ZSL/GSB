"""需求 3：保留窗口过期会话判定与受阻分片标注。

过期是纯时间判定：会话最后活动时刻 + 适用保留窗口 <= 告警评估时刻 as_of
即超过保留窗口。适用窗口取命中该会话的、显式声明 ``retention_hours`` 的
启用策略中的最大值（最保守），否则用 capacity.default_retention_hours。

过期会话若任一分片已在保护闭包（对象引用或策略保护）内，则该会话不能整体
判为可回收，``disposition=blocked_by_protection`` 并列出受阻分片；
其余会话 ``disposition=eligible_for_reclaim``。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .catalog import Catalog
from .closure import Protection, selector_matches_session
from .timeutil import add_hours, format_time, parse_time


@dataclass
class ExpiredSession:
    session_id: str
    station_id: str | None
    last_active_at: str
    first_active_at: str
    window_hours: float
    retention_deadline: str
    as_of: str
    expired: bool
    expiry_basis: str
    window_source: list[str]
    disposition: str  # eligible_for_reclaim | blocked_by_protection | within_window
    blocked: bool
    blocked_shards: list[dict[str, Any]] = field(default_factory=list)
    shard_count: int = 0
    total_bytes: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "station_id": self.station_id,
            "last_active_at": self.last_active_at,
            "first_active_at": self.first_active_at,
            "window_hours": self.window_hours,
            "retention_deadline": self.retention_deadline,
            "as_of": self.as_of,
            "expired": self.expired,
            "expiry_basis": self.expiry_basis,
            "window_source": self.window_source,
            "disposition": self.disposition,
            "blocked": self.blocked,
            "blocked_shards": self.blocked_shards,
            "shard_count": self.shard_count,
            "total_bytes": self.total_bytes,
        }


@dataclass
class ExpiryResult:
    as_of: Any
    default_window_hours: float
    sessions: dict[str, ExpiredSession]
    expired_session_ids: list[str]
    blocked_session_ids: list[str]

    def expired_set(self) -> set[str]:
        return set(self.expired_session_ids)

    def to_dict(self) -> dict[str, Any]:
        expired = [self.sessions[sid] for sid in self.expired_session_ids]
        return {
            "schema": "heat-reclaim/expiry/v1",
            "as_of": format_time(self.as_of),
            "default_retention_hours": self.default_window_hours,
            "expired_session_count": len(expired),
            "blocked_session_count": len(self.blocked_session_ids),
            "expired_sessions": [s.to_dict() for s in expired],
            "all_sessions": [
                self.sessions[sid].to_dict()
                for sid in sorted(self.sessions)
            ],
        }


def resolve_window(
    session, policies_doc: dict[str, Any], default_hours: float
) -> tuple[float, list[str]]:
    """返回会话适用保留窗口（小时）与依据来源（策略 id@version）。"""
    candidates: list[tuple[float, str]] = []
    for rule in policies_doc.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        if rule.get("enabled", True) is False:
            continue
        hours = rule.get("retention_hours")
        if hours is None:
            continue
        matched, _via = selector_matches_session(rule.get("selector") or {}, session)
        if matched:
            candidates.append(
                (float(hours), f"{rule.get('policy_id')}@{rule.get('version')}")
            )
    if candidates:
        # 多个保留窗口同时适用时取最长（对回收最保守）。
        hours, source = max(candidates, key=lambda item: item[0])
        sources = sorted({src for _, src in candidates if _ == hours})
        return hours, sources
    return float(default_hours), ["capacity.default_retention_hours"]


def evaluate_expiry(
    catalog: Catalog,
    policies_doc: dict[str, Any],
    capacity_doc: dict[str, Any],
    protection: Protection,
) -> ExpiryResult:
    as_of = parse_time(capacity_doc["as_of"])
    default_hours = float(capacity_doc.get("default_retention_hours", 720))
    result_sessions: dict[str, ExpiredSession] = {}
    expired_ids: list[str] = []
    blocked_ids: list[str] = []

    for session_id in sorted(catalog.sessions):
        session = catalog.sessions[session_id]
        last_active = session.last_active_at
        window_hours, window_source = resolve_window(session, policies_doc, default_hours)
        deadline = add_hours(last_active, window_hours)
        # 约定：保留窗口在截止时刻届满，as_of >= deadline 即判定超过窗口。
        expired = as_of >= deadline

        blocked_shards: list[dict[str, Any]] = []
        if expired:
            for shard in session.ordered_shards():
                sources = protection.sources_of(shard.shard_id)
                if sources:
                    blocked_shards.append(
                        {
                            "shard_id": shard.shard_id,
                            "shard_index": shard.shard_index,
                            "bytes": shard.bytes,
                            "last_active_at": format_time(shard.last_active_at),
                            "protection_sources": sources,
                        }
                    )
            if blocked_shards:
                disposition = "blocked_by_protection"
                blocked = True
                blocked_ids.append(session_id)
            else:
                disposition = "eligible_for_reclaim"
                blocked = False
            expired_ids.append(session_id)
        else:
            disposition = "within_window"
            blocked = False

        basis = (
            f"最后活动 {format_time(last_active)} + 保留窗口 {window_hours:g}h"
            f"（依据 {', '.join(window_source)}）= 保留截止 {format_time(deadline)}；"
            f"告警评估时刻 {format_time(as_of)} "
            f"{'>=' if expired else '<'} 截止时刻 → "
            f"{'超过保留窗口' if expired else '仍在保留窗口内'}"
        )
        result_sessions[session_id] = ExpiredSession(
            session_id=session_id,
            station_id=session.station_id,
            last_active_at=format_time(last_active),
            first_active_at=format_time(session.first_active_at),
            window_hours=window_hours,
            retention_deadline=format_time(deadline),
            as_of=format_time(as_of),
            expired=expired,
            expiry_basis=basis,
            window_source=window_source,
            disposition=disposition,
            blocked=blocked,
            blocked_shards=blocked_shards,
            shard_count=session.shard_count,
            total_bytes=session.total_bytes,
        )

    # 过期会话按最后活动由旧到新输出。
    expired_ids.sort(key=lambda sid: (result_sessions[sid].last_active_at, sid))
    blocked_ids.sort(key=lambda sid: (result_sessions[sid].last_active_at, sid))
    return ExpiryResult(
        as_of=as_of,
        default_window_hours=default_hours,
        sessions=result_sessions,
        expired_session_ids=expired_ids,
        blocked_session_ids=blocked_ids,
    )
