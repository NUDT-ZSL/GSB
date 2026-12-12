from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from .util import safe_int


MISSING_TOKENS = {"", "null", "none", "nan", "na", "n/a", "<na>", "缺测", "空", "未知", "unknown"}
VALID_TRUE = {"1", "true", "yes", "y", "valid", "ok", "normal", "有效", "正常", "可用"}
VALID_FALSE = {"0", "false", "no", "n", "invalid", "bad", "error", "无效", "异常", "不可用"}

OVER_LIMIT = "over_limit"
MISSING = "missing"
DETAIL_KINDS = {OVER_LIMIT, MISSING, "all", "both", "over", "exceed"}

EVENT_TYPES = {
    "START": {"start", "start_request", "request_start", "begin", "pull_start", "拉取", "开始拉取", "启动请求", "请求开始"},
    "PULL": {"pull", "fetch", "next", "pull_next", "request_page", "get_shard", "拉取分片", "取片", "继续拉取", "拉取下一片"},
    "ACK": {"ack", "acknowledge", "confirm", "confirmed", "ack_shard", "确认", "确认片", "签收"},
    "PAUSE": {"pause", "paused", "pause_request", "暂停", "暂停拉取"},
    "RESUME": {"resume", "continue", "resume_request", "恢复", "恢复拉取", "继续"},
    "DISCONNECT": {"disconnect", "connection_lost", "link_down", "link_loss", "network_down", "中断", "连接中断", "断连", "链路中断"},
    "RECONNECT": {"reconnect", "connection_restored", "link_up", "network_up", "重连", "重新连接", "连接恢复"},
    "QUOTA": {"quota_tighten", "quota", "quota_change", "memory_quota", "resource_quota", "配额收紧", "配额调整", "内存收紧", "配额变更"},
    "DROP": {"drop", "drop_shard", "discard", "discard_shard", "evict", "evict_shard", "drop_slice", "丢弃", "丢弃分片", "淘汰分片"},
    "ABANDON": {"abandon", "cancel", "abort", "give_up", "放弃", "取消请求", "放弃请求"},
}

FIELD_ALIASES: dict[str, set[str]] = {
    "record_id": {"record_id", "recordid", "id", "observation_id", "obs_id", "report_id", "记录编号", "记录id", "观测编号"},
    "station_id": {"station_id", "stationid", "station", "site_id", "siteid", "site", "buoy_id", "buoyid", "station_code", "站点编号", "站点", "浮标编号", "浮标号", "台站编号"},
    "channel": {"channel", "channel_code", "parameter", "param", "metric", "metric_code", "sensor", "channel_name", "通道", "通道编号", "参数", "参数代码", "指标", "要素"},
    "observed_at": {"observed_at", "observation_time", "obs_time", "event_time", "report_time", "timestamp", "time", "datetime", "date_time", "观测时间", "上报时间", "时刻", "时间"},
    "reading": {"reading", "value", "reading_value", "measurement", "measured_value", "raw_value", "data_value", "读数", "测量值", "观测值", "数值"},
    "validity": {"validity", "valid_flag", "is_valid", "valid", "validity_flag", "quality_flag", "quality", "status_flag", "有效性标记", "有效性", "有效标记", "质量标记"},
    "source_file": {"source_file", "source", "file", "path", "来源文件", "源文件"},
    "source_line": {"source_line", "line_number", "line", "行号"},
}

REQUEST_ALIASES: dict[str, set[str]] = {
    "request_id": {"request_id", "requestid", "id", "req_id", "reqid", "pull_id", "请求编号", "请求id", "请求号"},
    "station_ids": {"station_ids", "station_id", "stations", "station_scope", "site_ids", "sites", "station_list", "站点", "站点范围", "站点列表"},
    "channels": {"channels", "channel_ids", "channel_list", "channel_scope", "parameters", "params", "通道", "通道范围", "通道列表", "参数列表"},
    "start_at": {"start_at", "start_time", "time_start", "begin_at", "start_date", "date_from", "from_date", "开始时间", "起始时间", "开始日期", "起始日期", "时段开始"},
    "end_at": {"end_at", "end_time", "time_end", "finish_at", "end_date", "date_to", "to_date", "结束时间", "截止时间", "结束日期", "截止日期", "时段结束"},
    "kinds": {"kinds", "detail_types", "detail_type", "result_types", "result_type", "categories", "category", "明细类型", "结果类型", "类型"},
    "page_size": {"page_size", "shard_size", "batch_size", "records_per_shard", "page_records", "shard_records", "分片大小", "每片记录数", "分批大小", "片大小"},
    "memory_limit_bytes": {"memory_limit_bytes", "memory_bytes", "memory_budget_bytes", "memory_limit", "memory_budget", "max_memory_bytes", "内存上限字节", "内存预算字节", "内存上限", "内存预算"},
    "memory_limit_mib": {"memory_limit_mib", "memory_mib", "memory_capacity_mib", "内存上限mib", "内存上限兆"},
    "max_inflight_shards": {"max_inflight_shards", "inflight_shards", "max_unacked_shards", "unacked_shard_limit", "in_flight_shards", "并发片数", "未确认片上限", "在途片数"},
    "retained_shard_limit": {"retained_shard_limit", "memory_shard_limit", "max_retained_shards", "retained_count_limit", "memory_unacked_shard_limit", "内存片数上限", "保留片数上限", "留在内存片数上限"},
    "seed": {"seed", "random_seed", "种子"},
}

EVENT_ALIASES: dict[str, set[str]] = {
    "event_id": {"event_id", "eventid", "id", "event_no", "事件编号"},
    "logical_time": {"logical_time", "logical_tick", "logical_seq", "seq", "sequence", "sequence_no", "tick", "order", "逻辑时刻", "逻辑序号", "序号"},
    "request_id": {"request_id", "requestid", "req_id", "请求编号", "请求id"},
    "type": {"type", "event_type", "action", "kind", "event", "事件类型", "动作"},
    "shard_index": {"shard_index", "shard_no", "shard_id", "shard", "index", "shard_sequence", "片序", "分片序号", "片号"},
    "ack_through": {"ack_through", "confirmed_through", "ack_index", "through", "ack_to", "确认到", "水位"},
    "ack_indices": {"ack_indices", "acked_indices", "确认片列表"},
    "max_shards": {"max_shards", "limit", "count", "batch_shards", "max_count", "最大片数", "本次片数"},
    "reason": {"reason", "reason_text", "message", "说明", "原因", "依据说明"},
    "reason_code": {"reason_code", "code", "error_code", "裁决码", "原因码"},
    "basis": {"basis", "decision_basis", "evidence", "依据", "裁决依据"},
    "decision_id": {"decision_id", "decision", "ruling_id", "裁决编号", "裁决id"},
    "rule_id": {"rule_id", "policy_id", "rule", "规则编号", "策略编号"},
    "memory_limit_bytes": {"memory_limit_bytes", "retained_byte_limit", "memory_limit", "memory_budget", "新内存上限", "内存上限"},
    "global_memory_limit_bytes": {"global_memory_limit_bytes", "global_memory_limit", "total_memory_limit", "全局内存上限"},
    "scope": {"scope", "target_scope", "范围"},
    "epoch": {"epoch", "connection_epoch", "connection_generation", "连接代次"},
    "cumulative": {"cumulative", "is_cumulative", "累计确认"},
}


def _norm_key(key: str) -> str:
    return re.sub(r"[\s\-\[\]（）()]+", "_", str(key).strip().lower()).strip("_")


def alias_get(row: dict[str, Any], field: str, aliases: dict[str, set[str]] = FIELD_ALIASES, default: Any = None) -> Any:
    if field in row and row[field] not in (None, ""):
        return row[field]
    normalized = {_norm_key(str(k)): v for k, v in row.items()}
    candidates = {_norm_key(name) for name in aliases.get(field, {field})}
    for candidate in sorted(candidates):
        if candidate in normalized and normalized[candidate] not in (None, ""):
            return normalized[candidate]
    for key, value in sorted(row.items(), key=lambda item: str(item[0])):
        if _norm_key(str(key)) in candidates and value not in (None, ""):
            return value
    return default


def is_missing_token(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:
        return True
    return str(value).strip().lower() in MISSING_TOKENS


def parse_timestamp(value: Any) -> int | None:
    """Parse common ISO/date/epoch timestamps into UTC milliseconds."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        number = float(value)
        if number > 10_000_000_000:  # milliseconds
            return int(number)
        if number > 100_000_000:  # seconds
            return int(number * 1000)
        return int(number * 1000)
    text = str(value).strip()
    if re.fullmatch(r"\d{13}", text):
        return int(text)
    if re.fullmatch(r"\d{10}", text):
        return int(text) * 1000
    cleaned = text.replace("Z", "+00:00").replace(" ", "T")
    try:
        parsed = datetime.fromisoformat(cleaned)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.astimezone(timezone.utc).timestamp() * 1000)
    except ValueError:
        pass
    for pattern, fmt in [
        ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M:%S"),
        ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S"),
        ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M:%S"),
        ("%Y-%m-%d", "%Y-%m-%d"),
        ("%Y/%m/%d", "%Y/%m/%d"),
    ]:
        try:
            parsed = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return int(parsed.timestamp() * 1000)
        except ValueError:
            continue
    match = re.search(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", text)
    if match:
        parsed = datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    return None


def format_timestamp(epoch_ms: int | None) -> str:
    if epoch_ms is None:
        return ""
    return datetime.fromtimestamp(epoch_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_number(value: Any) -> float | None:
    if is_missing_token(value):
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value).strip().replace(",", "")
    match = re.search(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?", text)
    if not match:
        return None
    try:
        return float(match.group(0))
    except ValueError:
        return None


def validity_state(value: Any) -> str:
    if is_missing_token(value):
        return "empty"
    text = str(value).strip().lower()
    if text in VALID_TRUE:
        return "valid"
    if text in VALID_FALSE:
        return "invalid"
    return "marked"


def normalize_record(raw: dict[str, Any], source_file: str = "", source_line: int = 0, context: dict[str, Any] | None = None) -> dict[str, Any]:
    context = context or {}
    station = alias_get(raw, "station_id", FIELD_ALIASES) or context.get("station_id") or ""
    channel = alias_get(raw, "channel", FIELD_ALIASES) or context.get("channel") or ""
    observed_raw = alias_get(raw, "observed_at", FIELD_ALIASES)
    observed_ts = parse_timestamp(observed_raw)
    if observed_ts is None and context.get("observed_ts") is not None:
        observed_ts = int(context["observed_ts"])
    if observed_ts is None and context.get("date"):
        observed_ts = parse_timestamp(context["date"])
    reading_raw = alias_get(raw, "reading", FIELD_ALIASES)
    validity_raw = alias_get(raw, "validity", FIELD_ALIASES)
    reading = parse_number(reading_raw)
    validity_text = None if is_missing_token(validity_raw) else str(validity_raw).strip()
    record_id = str(alias_get(raw, "record_id", FIELD_ALIASES) or "").strip()
    if not record_id:
        record_id = f"R{abs(hash((str(source_file), source_line, station, channel, observed_ts, str(reading_raw), str(validity_raw)))) % 10**12:012d}"
    return {
        "record_id": record_id,
        "station_id": str(station),
        "channel": str(channel),
        "observed_at": format_timestamp(observed_ts),
        "observed_ts": observed_ts if observed_ts is not None else 0,
        "reading": reading,
        "reading_text": None if is_missing_token(reading_raw) else str(reading_raw).strip(),
        "validity": validity_text,
        "validity_text": validity_text,
        "validity_state": validity_state(validity_raw),
        "source_file": str(alias_get(raw, "source_file", FIELD_ALIASES) or source_file),
        "source_line": int(alias_get(raw, "source_line", FIELD_ALIASES) or source_line or 0),
    }


def normalize_event(raw: dict[str, Any], order: int) -> dict[str, Any]:
    raw_type = str(alias_get(raw, "type", EVENT_ALIASES, "") or "").strip().lower()
    event_type = "UNKNOWN"
    for canonical, aliases in EVENT_TYPES.items():
        if raw_type == canonical.lower() or raw_type in {a.lower() for a in aliases}:
            event_type = canonical
            break
    logical_value = alias_get(raw, "logical_time", EVENT_ALIASES, order)
    logical_time = int(parse_number(logical_value) if isinstance(logical_value, str) and not re.fullmatch(r"\d+", str(logical_value)) else safe_int(logical_value, order))
    event = {
        "event_id": str(alias_get(raw, "event_id", EVENT_ALIASES) or f"E{order:06d}"),
        "order": order,
        "logical_time": logical_time,
        "request_id": str(alias_get(raw, "request_id", EVENT_ALIASES) or ""),
        "type": event_type,
        "shard_index": alias_get(raw, "shard_index", EVENT_ALIASES),
        "ack_through": alias_get(raw, "ack_through", EVENT_ALIASES),
        "ack_indices": alias_get(raw, "ack_indices", EVENT_ALIASES),
        "max_shards": alias_get(raw, "max_shards", EVENT_ALIASES),
        "reason": alias_get(raw, "reason", EVENT_ALIASES),
        "reason_code": alias_get(raw, "reason_code", EVENT_ALIASES),
        "basis": alias_get(raw, "basis", EVENT_ALIASES),
        "decision_id": alias_get(raw, "decision_id", EVENT_ALIASES),
        "rule_id": alias_get(raw, "rule_id", EVENT_ALIASES),
        "memory_limit_bytes": alias_get(raw, "memory_limit_bytes", EVENT_ALIASES),
        "global_memory_limit_bytes": alias_get(raw, "global_memory_limit_bytes", EVENT_ALIASES),
        "scope": alias_get(raw, "scope", EVENT_ALIASES),
        "epoch": alias_get(raw, "epoch", EVENT_ALIASES),
        "cumulative": alias_get(raw, "cumulative", EVENT_ALIASES, True),
        "raw": raw,
    }
    for key in ("shard_index", "ack_through", "max_shards", "memory_limit_bytes", "global_memory_limit_bytes", "epoch"):
        value = event[key]
        if value is not None and value != "":
            event[key] = safe_int(value, 0)
        else:
            event[key] = None
    if isinstance(event["ack_indices"], str):
        event["ack_indices"] = [safe_int(part) for part in re.split(r"[,\s;]+", event["ack_indices"]) if part]
    elif isinstance(event["ack_indices"], (list, tuple)):
        event["ack_indices"] = [safe_int(item) for item in event["ack_indices"]]
    else:
        event["ack_indices"] = None
    if isinstance(event["cumulative"], str):
        event["cumulative"] = event["cumulative"].strip().lower() not in {"false", "0", "no", "否"}
    return event


def normalize_kinds(value: Any) -> list[str]:
    if value is None or value == "":
        return [OVER_LIMIT, MISSING]
    if isinstance(value, (list, tuple, set)):
        items = [str(item).strip().lower() for item in value]
    else:
        items = [part.strip().lower() for part in re.split(r"[,，;；\s/]+", str(value)) if part.strip()]
    result: list[str] = []
    for item in items:
        if item in {"all", "both", "全部", "超标与缺测", "明细"}:
            return [OVER_LIMIT, MISSING]
        if item in {"over", "over_limit", "exceed", "exceedance", "超标", "超限"}:
            if OVER_LIMIT not in result:
                result.append(OVER_LIMIT)
        elif item in {"missing", "miss", "null", "gap", "缺测", "缺失", "空值"}:
            if MISSING not in result:
                result.append(MISSING)
    return result or [OVER_LIMIT, MISSING]


def expand_station_scope(value: Any) -> list[str] | None:
    if value is None or value == "" or value == "all" or value == "*" or value == "全部":
        return None
    if isinstance(value, (list, tuple, set)):
        values = [str(item).strip() for item in value if str(item).strip()]
        if any(item.lower() in {"all", "*", "全部"} for item in values):
            return None
    else:
        text = str(value).strip()
        values = [part.strip() for part in re.split(r"[,，;；\s]+", text) if part.strip()]
        if any(item.lower() in {"all", "*", "全部"} for item in values):
            return None
    expanded: list[str] = []
    range_pattern = re.compile(r"^([A-Za-z_]+?)(\d+)\s*[-~到至]\s*([A-Za-z_]+?)(\d+)$")
    for item in values:
        match = range_pattern.match(item)
        if match and match.group(1) == match.group(3):
            prefix, start_text, _, end_text = match.groups()
            width = max(len(start_text), len(end_text))
            start, end = int(start_text), int(end_text)
            if 0 <= start <= end <= 10000 and end - start <= 500:
                expanded.extend(f"{prefix}{number:0{width}d}" for number in range(start, end + 1))
                continue
        expanded.append(item)
    return expanded


@dataclass(frozen=True)
class Threshold:
    station_id: str
    channel: str
    limit: float
    operator: str = ">"
    unit: str = ""

    def matches(self, reading: float) -> bool:
        if self.operator in {">", "gt", "greater", "high", "upper", "above"}:
            return reading > self.limit
        if self.operator in {">=", "gte", "ge", "greater_equal"}:
            return reading >= self.limit
        if self.operator in {"<", "lt", "less", "low", "lower", "below"}:
            return reading < self.limit
        if self.operator in {"<=", "lte", "le", "less_equal"}:
            return reading <= self.limit
        if self.operator in {"!=", "ne", "not_equal"}:
            return reading != self.limit
        if self.operator in {"=", "==", "eq", "equal"}:
            return reading == self.limit
        return reading > self.limit


@dataclass
class QueryRequest:
    request_id: str
    station_ids: list[str] | None
    channels: list[str] | None
    start_ts: int
    end_ts: int
    kinds: list[str] = field(default_factory=lambda: [OVER_LIMIT, MISSING])
    page_size: int = 256
    memory_limit_bytes: int = 8 * 1024 * 1024
    max_inflight_shards: int = 4
    retained_shard_limit: int = 8
    seed: int = 0
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def cap_sum_component(self) -> int:
        return max(1, int(self.memory_limit_bytes))


def compare_value(reading: float, threshold: Threshold) -> bool:
    return threshold.matches(reading)
