"""CSV loaders with deterministic normalization and load-error evidence."""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

from .models import (
    Account,
    AccountInventory,
    LoadError,
    NormalizedRequest,
    VisibilityRule,
    WhitelistRule,
)


DEFAULT_TIMEZONE = timezone(timedelta(hours=8))
_BUSINESS_TIMEZONE = DEFAULT_TIMEZONE
_EQUIPMENT_SPLIT = re.compile(r"[;,|]")

_FIELD_ALIASES: Mapping[str, tuple[str, ...]] = {
    "request_id": ("request_id", "id", "request_ref", "请求标识", "请求编号"),
    "source_team": (
        "source_team",
        "team",
        "request_team",
        "requesting_team",
        "班组",
        "来源班组",
    ),
    "target_team": (
        "target_team",
        "destination_team",
        "receiving_team",
        "目标班组",
        "目标团队",
    ),
    "equipment_id": (
        "equipment_id",
        "equipment_no",
        "device_id",
        "equipment",
        "设备编号",
        "设备号",
    ),
    "topic": ("topic", "topic_id", "topic_name", "话题标识", "话题", "主题"),
    "request_time": (
        "request_time",
        "timestamp",
        "event_time",
        "requested_at",
        "请求时刻",
        "请求时间",
    ),
    "operation": ("operation", "action", "request_type", "操作", "请求类型"),
    "record_type": ("record_type", "event_type", "记录类型"),
    "account_id": ("account_id", "account", "shadow_account", "账号", "影子账号"),
    "channel_name": (
        "channel_name",
        "channel",
        "shadow_channel",
        "通道名",
        "影子通道",
    ),
    "connected": ("connected", "is_connected", "bind_status", "连接状态", "绑定状态"),
    "rule_id": ("rule_id", "id", "matrix_id", "whitelist_id", "规则编号"),
    "allowed": ("allowed", "allow", "permitted", "是否允许", "允许"),
    "rule_team": ("team", "source_team", "班组", "来源班组"),
    "whitelist_source_team": (
        "source_team",
        "from_team",
        "source",
        "来源班组",
    ),
    "whitelist_target_team": (
        "target_team",
        "to_team",
        "target",
        "目标班组",
    ),
    "topic_pattern": ("topic", "topic_pattern", "话题标识", "话题", "主题"),
}

_TRUE_VALUES = {"1", "true", "yes", "y", "on", "allow", "allowed", "允许", "是", "已连接"}
_FALSE_VALUES = {
    "0",
    "false",
    "no",
    "n",
    "off",
    "deny",
    "denied",
    "not_allowed",
    "拒绝",
    "否",
    "未连接",
    "未绑定",
}


@dataclass(frozen=True)
class RequestLoadResult:
    requests: tuple[NormalizedRequest, ...]
    errors: tuple[LoadError, ...]


def _canonical_text(value: str) -> str:
    return value.strip()


def _canonical_id(value: str) -> str:
    return value.strip().upper()


def _row_get(
    row: Mapping[str, Optional[str]],
    canonical: str,
    *,
    default: str = "",
) -> str:
    for alias in _FIELD_ALIASES[canonical]:
        if alias in row:
            value = row.get(alias)
            return "" if value is None else str(value).strip()
    return default


def _column_present(reader: csv.DictReader, canonical: str) -> bool:
    fieldnames = reader.fieldnames or ()
    return any(alias in fieldnames for alias in _FIELD_ALIASES[canonical])


def _parse_bool(value: str, *, default: bool) -> bool:
    text = value.strip().lower()
    if not text:
        return default
    if text in _TRUE_VALUES:
        return True
    if text in _FALSE_VALUES:
        return False
    raise ValueError(f"无法解析布尔值: {value!r}")


def _parse_time(value: str) -> datetime:
    text = value.strip()
    if not text:
        raise ValueError("请求时刻为空")
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        try:
            parsed = datetime.fromtimestamp(float(text), tz=timezone.utc)
        except (ValueError, OverflowError, OSError) as exc:
            raise ValueError(f"请求时刻格式无效: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_BUSINESS_TIMEZONE)
    return parsed


def _normalize_time(value: str) -> tuple[str, datetime]:
    parsed = _parse_time(value)
    return parsed.isoformat(timespec="seconds"), parsed.astimezone(timezone.utc)


def _canonical_operation(value: str, record_type: str) -> tuple[str, bool, bool]:
    operation = value.strip().lower()
    record = record_type.strip().lower()
    if not operation:
        if record in {"subscription", "subscribe", "订阅"}:
            operation = "subscribe"
        elif record in {"event", "write", "dispatch", "保障事件", "写入"}:
            operation = "write"
        elif record in {"both", "subscription+write", "subscribe+write"}:
            operation = "both"
    if operation in {"subscribe", "subscription", "sub", "订阅"}:
        return "subscribe", True, False
    if operation in {"write", "event", "dispatch", "publish", "写入", "保障事件", "分发"}:
        return "write", False, True
    if operation in {"both", "subscribe+write", "subscription+write", "订阅+写入"}:
        return "both", True, True
    raise ValueError(f"操作类型未知: {value!r}")


def _normalize_record_type(record_type: str, operation: str) -> str:
    value = record_type.strip().lower()
    if value in {"subscription", "subscribe", "订阅"}:
        return "subscription"
    if value in {"event", "write", "dispatch", "保障事件", "写入", "分发"}:
        return "event"
    if operation == "subscribe":
        return "subscription"
    if operation == "write":
        return "event"
    return "mixed"


def _parse_response_row(
    row: Mapping[str, Optional[str]],
    *,
    source_file: str,
    source_line: int,
    request_id: str,
    team: str,
    inventory: AccountInventory,
) -> tuple[Optional[dict], Optional[tuple[str, str, str]]]:
    if not request_id:
        return None, ("request_id", "请求标识为空", "")

    if not team:
        return None, ("source_team", "班组未知", team)
    if not inventory.team_exists(team):
        return None, ("source_team", "班组未知", team)

    equipment_id = _canonical_id(_row_get(row, "equipment_id"))
    if not equipment_id:
        return None, ("equipment_id", "设备编号不在账号清单内", equipment_id)
    if inventory.account_for_equipment(team, equipment_id) is None:
        return None, ("equipment_id", "设备编号不在账号清单内", equipment_id)

    topic = _canonical_text(_row_get(row, "topic"))
    if not topic:
        return None, ("topic", "话题标识为空", topic)

    raw_time = _row_get(row, "request_time")
    try:
        request_time, parsed_time = _normalize_time(raw_time)
    except ValueError as exc:
        return None, ("request_time", str(exc), raw_time)

    raw_operation = _row_get(row, "operation")
    raw_record_type = _row_get(row, "record_type")
    try:
        operation, wants_subscription, wants_write = _canonical_operation(
            raw_operation, raw_record_type
        )
    except ValueError as exc:
        return None, ("operation", str(exc), raw_operation or raw_record_type)

    target_team = _canonical_id(_row_get(row, "target_team")) or team
    record_type = _normalize_record_type(raw_record_type, operation)
    return (
        {
            "request_id": request_id,
            "source_file": source_file,
            "source_line": source_line,
            "record_type": record_type,
            "source_team": team,
            "target_team": target_team,
            "equipment_id": equipment_id,
            "topic": topic,
            "request_time": request_time,
            "parsed_time": parsed_time,
            "operation": operation,
            "wants_subscription": wants_subscription,
            "wants_write": wants_write,
        },
        None,
    )


def load_accounts(path: str | Path) -> AccountInventory:
    csv_path = Path(path)
    if not csv_path.is_file():
        raise FileNotFoundError(f"影子账号清单不存在: {csv_path}")

    grouped: dict[tuple[str, str, str], dict] = {}
    team_order: list[str] = []
    channel_by_team: dict[str, str] = {}

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = ("source_team", "equipment_id")
        for canonical in required:
            if not _column_present(reader, canonical):
                raise ValueError(f"账号清单缺少字段: {canonical}")
        for row in reader:
            line_no = reader.line_num
            team = _canonical_id(_row_get(row, "source_team"))
            equipment_value = _row_get(row, "equipment_id")
            equipment_ids = tuple(
                item for item in (_canonical_id(part) for part in _EQUIPMENT_SPLIT.split(equipment_value)) if item
            )
            account_id = _canonical_text(_row_get(row, "account_id"))
            if not account_id:
                account_id = f"ACCT-{team}-{line_no}"
            channel_name = _canonical_text(_row_get(row, "channel_name"))
            if not channel_name:
                channel_name = f"shadow:{team}"
            connected = _parse_bool(_row_get(row, "connected"), default=True)
            if not team or not equipment_ids or not channel_name:
                raise ValueError(f"账号清单第 {line_no} 行缺少班组/设备/通道")

            if team not in team_order:
                team_order.append(team)
            previous_channel = channel_by_team.setdefault(team, channel_name)
            if previous_channel != channel_name:
                raise ValueError(
                    f"班组 {team} 配置了多个影子通道: {previous_channel}, {channel_name}"
                )

            key = (team, account_id, channel_name)
            entry = grouped.setdefault(
                key,
                {
                    "equipment_ids": [],
                    "connected": connected,
                    "source_file": csv_path.name,
                    "source_line": line_no,
                },
            )
            if entry["connected"] != connected:
                raise ValueError(f"账号 {account_id} 的连接状态前后不一致")
            for equipment_id in equipment_ids:
                if equipment_id not in entry["equipment_ids"]:
                    entry["equipment_ids"].append(equipment_id)

    accounts: list[Account] = []
    account_index: dict[tuple[str, str], Account] = {}
    for (team, account_id, channel_name), entry in grouped.items():
        account = Account(
            account_id=account_id,
            team=team,
            channel_name=channel_name,
            equipment_ids=tuple(entry["equipment_ids"]),
            connected=bool(entry["connected"]),
            source_file=entry["source_file"],
            source_line=entry["source_line"],
        )
        accounts.append(account)
        for equipment_id in account.equipment_ids:
            index_key = (team, equipment_id)
            if index_key in account_index:
                raise ValueError(f"设备编号 {equipment_id} 在班组 {team} 下绑定了多个账号")
            account_index[index_key] = account

    return AccountInventory(
        teams=tuple(team_order),
        accounts=tuple(accounts),
        channel_by_team=dict(channel_by_team),
        account_index=dict(account_index),
    )


def load_visibility_matrix(path: str | Path) -> tuple[VisibilityRule, ...]:
    csv_path = Path(path)
    if not csv_path.is_file():
        raise FileNotFoundError(f"班组可见性矩阵不存在: {csv_path}")

    rules: list[VisibilityRule] = []
    seen_ids: set[str] = set()
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for canonical in ("rule_team", "topic_pattern"):
            if not _column_present(reader, canonical):
                raise ValueError(f"可见性矩阵缺少字段: {canonical}")
        for row in reader:
            line_no = reader.line_num
            rule_id = _canonical_text(_row_get(row, "rule_id"))
            if not rule_id:
                rule_id = f"VIS-{line_no:04d}"
            if rule_id in seen_ids:
                raise ValueError(f"可见性矩阵规则编号重复: {rule_id}")
            seen_ids.add(rule_id)
            team = _canonical_id(_row_get(row, "rule_team"))
            topic = _canonical_text(_row_get(row, "topic_pattern"))
            if not team or not topic:
                raise ValueError(f"可见性矩阵第 {line_no} 行缺少班组或话题")
            try:
                allowed = _parse_bool(_row_get(row, "allowed"), default=True)
            except ValueError as exc:
                raise ValueError(f"可见性矩阵第 {line_no} 行: {exc}") from exc
            rules.append(
                VisibilityRule(
                    rule_id=rule_id,
                    team=team,
                    topic_pattern=topic,
                    allowed=allowed,
                    source_file=csv_path.name,
                    source_line=line_no,
                    ordinal=len(rules),
                )
            )
    return tuple(rules)


def load_write_whitelist(path: str | Path) -> tuple[WhitelistRule, ...]:
    csv_path = Path(path)
    if not csv_path.is_file():
        raise FileNotFoundError(f"跨班组写入白名单不存在: {csv_path}")

    rules: list[WhitelistRule] = []
    seen_ids: set[str] = set()
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        for canonical in ("whitelist_source_team", "whitelist_target_team", "topic_pattern"):
            if not _column_present(reader, canonical):
                raise ValueError(f"写入白名单缺少字段: {canonical}")
        for row in reader:
            line_no = reader.line_num
            rule_id = _canonical_text(_row_get(row, "rule_id"))
            if not rule_id:
                rule_id = f"WL-{line_no:04d}"
            if rule_id in seen_ids:
                raise ValueError(f"写入白名单规则编号重复: {rule_id}")
            seen_ids.add(rule_id)
            source_team = _canonical_id(_row_get(row, "whitelist_source_team"))
            target_team = _canonical_id(_row_get(row, "whitelist_target_team"))
            topic = _canonical_text(_row_get(row, "topic_pattern"))
            if not source_team or not target_team or not topic:
                raise ValueError(f"写入白名单第 {line_no} 行缺少来源班组/目标班组/话题")
            try:
                allowed = _parse_bool(_row_get(row, "allowed"), default=True)
            except ValueError as exc:
                raise ValueError(f"写入白名单第 {line_no} 行: {exc}") from exc
            rules.append(
                WhitelistRule(
                    rule_id=rule_id,
                    source_team=source_team,
                    target_team=target_team,
                    topic_pattern=topic,
                    allowed=allowed,
                    source_file=csv_path.name,
                    source_line=line_no,
                    ordinal=len(rules),
                )
            )
    return tuple(rules)


def _as_path_list(paths: str | Path | Sequence[str | Path]) -> tuple[Path, ...]:
    if isinstance(paths, (str, Path)):
        return (Path(paths),)
    return tuple(Path(path) for path in paths)


def load_requests(
    paths: str | Path | Sequence[str | Path],
    inventory: AccountInventory,
) -> RequestLoadResult:
    """Load request CSVs in configured order.

    A row is rejected at its first invalid field. Valid rows keep their original
    relative order and receive a compact 1-based sequence number used by every
    downstream artefact.
    """

    csv_paths = _as_path_list(paths)
    requests: list[NormalizedRequest] = []
    errors: list[LoadError] = []
    seen_request_ids: set[str] = set()
    last_valid_time: Optional[datetime] = None

    def add_error(
        *,
        source_file: str,
        source_line: int,
        request_id: str,
        team: str,
        field: str,
        reason: str,
        raw_value: str,
    ) -> None:
        errors.append(
            LoadError(
                error_seq=len(errors) + 1,
                source_file=source_file,
                source_line=source_line,
                request_id=request_id,
                team=team or "UNKNOWN",
                field=field,
                reason=reason,
                raw_value=raw_value,
            )
        )

    for csv_path in csv_paths:
        if not csv_path.is_file():
            raise FileNotFoundError(f"保障请求清单不存在: {csv_path}")
        with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            for canonical in ("request_id", "source_team", "equipment_id", "topic", "request_time"):
                if not _column_present(reader, canonical):
                    raise ValueError(f"请求清单 {csv_path.name} 缺少字段: {canonical}")

            for row in reader:
                line_no = reader.line_num
                request_id = _canonical_text(_row_get(row, "request_id"))
                team = _canonical_id(_row_get(row, "source_team"))
                parsed, error = _parse_response_row(
                    row,
                    source_file=csv_path.name,
                    source_line=line_no,
                    request_id=request_id,
                    team=team,
                    inventory=inventory,
                )
                if error is not None:
                    field, reason, raw_value = error
                    add_error(
                        source_file=csv_path.name,
                        source_line=line_no,
                        request_id=request_id,
                        team=team,
                        field=field,
                        reason=reason,
                        raw_value=raw_value,
                    )
                    continue

                assert parsed is not None
                if request_id in seen_request_ids:
                    add_error(
                        source_file=csv_path.name,
                        source_line=line_no,
                        request_id=request_id,
                        team=team,
                        field="request_id",
                        reason="请求标识重复",
                        raw_value=request_id,
                    )
                    continue

                if last_valid_time is not None and parsed["parsed_time"] < last_valid_time:
                    add_error(
                        source_file=csv_path.name,
                        source_line=line_no,
                        request_id=request_id,
                        team=team,
                        field="request_time",
                        reason="请求时刻非单调",
                        raw_value=parsed["request_time"],
                    )
                    continue

                seen_request_ids.add(request_id)
                last_valid_time = parsed["parsed_time"]
                labels = {
                    key: str(value).strip()
                    for key, value in row.items()
                    if key
                    and value is not None
                    and (key.lower().startswith("expected_") or key.lower() == "scenario")
                }
                requests.append(
                    NormalizedRequest(
                        request_id=parsed["request_id"],
                        sequence=len(requests) + 1,
                        source_file=parsed["source_file"],
                        source_line=parsed["source_line"],
                        record_type=parsed["record_type"],
                        source_team=parsed["source_team"],
                        target_team=parsed["target_team"],
                        equipment_id=parsed["equipment_id"],
                        topic=parsed["topic"],
                        request_time=parsed["request_time"],
                        operation=parsed["operation"],
                        wants_subscription=parsed["wants_subscription"],
                        wants_write=parsed["wants_write"],
                        labels=labels,
                    )
                )

    return RequestLoadResult(requests=tuple(requests), errors=tuple(errors))
