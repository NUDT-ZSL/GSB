"""Record validation, rejection lists and distribution statistics."""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from .timeutils import parse_logical_time


LEGAL_DIRECTIONS = ("uplink", "downlink")
LEGAL_ROPE_EVENTS = ("release", "tighten")


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _finite_number(value: Any, *, minimum: float | None = None) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    number = float(value)
    if not math.isfinite(number):
        return False
    return minimum is None or number >= minimum


def _rejection(record: dict[str, Any] | None, codes: list[str], reasons: list[str]) -> dict[str, Any]:
    record = record or {}
    return {
        "record_id": record.get("record_id") or record.get("event_id") or f"line-{record.get('_line_number', 'unknown')}",
        "line_number": record.get("_line_number"),
        "business_key": record.get("business_key"),
        "link_id": record.get("link_id"),
        "cycle_id": record.get("cycle_id"),
        "stage": record.get("_stage", "validation"),
        "reason_code": codes[0] if codes else "invalid_record",
        "reason_codes": codes,
        "reason": "；".join(reasons),
    }


def _distribution(records: list[dict[str, Any]], field: str) -> dict[str, int]:
    return dict(sorted(Counter(str(record.get(field) or "missing") for record in records).items()))


def _direction_source_distribution(records: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    matrix: dict[str, Counter] = {}
    for record in records:
        direction = str(record.get("direction") or "missing")
        source = str(record.get("source_id") or "missing")
        matrix.setdefault(direction, Counter())[source] += 1
    return {
        direction: dict(sorted(sources.items()))
        for direction, sources in sorted(matrix.items())
    }


def validate_probe_records(
    records: list[dict[str, Any]],
    parse_errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate probe records and return accepted records plus rejection list."""
    rejections: list[dict[str, Any]] = []
    valid_records: list[dict[str, Any]] = []
    seen_record_ids: set[str] = set()
    max_source_seq: dict[str, int] = {}

    for parse_error in parse_errors or []:
        rejections.append(
            {
                "record_id": f"line-{parse_error.get('line_number', 'unknown')}",
                "line_number": parse_error.get("line_number"),
                "business_key": None,
                "link_id": None,
                "cycle_id": None,
                "stage": "json_parse",
                "reason_code": parse_error.get("reason_code", "invalid_json"),
                "reason_codes": [parse_error.get("reason_code", "invalid_json")],
                "reason": parse_error.get("reason", "JSON 解析失败"),
            }
        )

    for record in records:
        codes: list[str] = []
        reasons: list[str] = []
        record_id = record.get("record_id")
        if not isinstance(record_id, str) or not record_id.strip():
            codes.append("missing_record_id")
            reasons.append("缺少 record_id")
        elif record_id in seen_record_ids:
            codes.append("duplicate_record_id")
            reasons.append(f"record_id 重复: {record_id}")
        else:
            seen_record_ids.add(record_id)

        business_key = record.get("business_key")
        if not isinstance(business_key, str) or not business_key.strip():
            codes.append("missing_business_key")
            reasons.append("缺少业务键 business_key")
        else:
            parts = business_key.split("|")
            if len(parts) != 3:
                codes.append("invalid_business_key")
                reasons.append("business_key 必须为 link_id|cycle_id|direction")
            else:
                key_link, key_cycle, key_direction = parts
                if key_link != record.get("link_id"):
                    codes.append("business_key_link_mismatch")
                    reasons.append("business_key 中的 link_id 与记录字段不一致")
                if key_cycle != record.get("cycle_id"):
                    codes.append("business_key_cycle_mismatch")
                    reasons.append("business_key 中的 cycle_id 与记录字段不一致")
                if key_direction != record.get("direction"):
                    codes.append("business_key_direction_mismatch")
                    reasons.append("business_key 中的 direction 与记录字段不一致")

        if parse_logical_time(record.get("logical_time")) is None:
            codes.append("missing_or_invalid_logical_time")
            reasons.append("逻辑时刻缺失或无法解析")

        direction = record.get("direction")
        if direction not in LEGAL_DIRECTIONS:
            codes.append("illegal_direction")
            reasons.append(f"方向标识非法: {direction!r}，仅允许 uplink/downlink")

        source_id = record.get("source_id")
        if not isinstance(source_id, str) or not source_id.strip():
            codes.append("missing_source_id")
            reasons.append("缺少来源标识 source_id")

        source_seq = record.get("source_seq")
        if not _positive_int(source_seq):
            codes.append("invalid_source_seq")
            reasons.append("来源序号 source_seq 必须为正整数")
        elif isinstance(source_id, str) and source_id.strip():
            previous_max = max_source_seq.get(source_id)
            if previous_max is not None and int(source_seq) <= previous_max:
                codes.append("source_seq_non_increasing")
                reasons.append(
                    f"来源序号非递增: source={source_id}, seq={source_seq}, 已见最大序号={previous_max}"
                )
            max_source_seq[source_id] = max(previous_max or 0, int(source_seq))

        cycle_index = record.get("cycle_index")
        if not _positive_int(cycle_index):
            codes.append("invalid_cycle_index")
            reasons.append("cycle_index 必须为正整数")
        elif isinstance(record.get("cycle_id"), str) and record["cycle_id"] != f"C{int(cycle_index):04d}":
            codes.append("cycle_id_index_mismatch")
            reasons.append("cycle_id 与 cycle_index 不一致")

        for metric, minimum in (
            ("latency_ms", 0.0),
            ("jitter_ms", 0.0),
            ("loss_rate", 0.0),
        ):
            value = record.get(metric)
            if not _finite_number(value, minimum=minimum):
                codes.append(f"invalid_{metric}")
                reasons.append(f"指标 {metric} 不是合法非负数值")
        if isinstance(record.get("loss_rate"), (int, float)) and not (
            0.0 <= float(record["loss_rate"]) <= 1.0
        ):
            codes.append("invalid_loss_rate")
            reasons.append("loss_rate 必须位于 [0,1]")

        packet_count = record.get("packet_count")
        lost_packets = record.get("lost_packets")
        if _positive_int(packet_count):
            if not _positive_int(lost_packets) and lost_packets != 0:
                codes.append("invalid_lost_packets")
                reasons.append("lost_packets 必须为非负整数")
            elif isinstance(lost_packets, int) and not isinstance(lost_packets, bool):
                if lost_packets > int(packet_count):
                    codes.append("lost_packets_exceeds_packet_count")
                    reasons.append("lost_packets 不能大于 packet_count")

        if codes:
            record["_stage"] = "probe_validation"
            rejections.append(_rejection(record, codes, reasons))
        else:
            valid_records.append(record)

    return {
        "received_total": len(records) + len(parse_errors or []),
        "structurally_valid_total": len(valid_records),
        "rejected_total": len(rejections),
        "rejections": rejections,
        "valid_records": valid_records,
        "received_distribution": {
            "by_direction": _distribution(records, "direction"),
            "by_source": _distribution(records, "source_id"),
            "by_direction_source": _direction_source_distribution(records),
        },
        "accepted_distribution": {
            "by_direction": _distribution(valid_records, "direction"),
            "by_source": _distribution(valid_records, "source_id"),
            "by_direction_source": _direction_source_distribution(valid_records),
        },
        "rejection_reason_counts": dict(
            sorted(Counter(code for rejection in rejections for code in rejection["reason_codes"]).items())
        ),
    }


def validate_series_records(
    records: list[dict[str, Any]],
    *,
    kind: str,
    allowed_event_types: tuple[str, ...] | None = None,
    parse_errors: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate tide or rope-event records."""
    rejections: list[dict[str, Any]] = []
    valid_records: list[dict[str, Any]] = []
    max_source_seq: dict[str, int] = {}

    for parse_error in parse_errors or []:
        rejections.append(
            {
                "record_id": f"line-{parse_error.get('line_number', 'unknown')}",
                "line_number": parse_error.get("line_number"),
                "stage": "json_parse",
                "reason_code": parse_error.get("reason_code", "invalid_json"),
                "reason_codes": [parse_error.get("reason_code", "invalid_json")],
                "reason": parse_error.get("reason", "JSON 解析失败"),
            }
        )

    for record in records:
        codes: list[str] = []
        reasons: list[str] = []
        record_id = record.get("record_id") or record.get("event_id")
        if not isinstance(record_id, str) or not record_id.strip():
            codes.append("missing_record_id")
            reasons.append("缺少记录标识")
        if not isinstance(record.get("link_id"), str) or not record["link_id"]:
            codes.append("missing_link_id")
            reasons.append("缺少 link_id")
        if parse_logical_time(record.get("logical_time")) is None:
            codes.append("missing_or_invalid_logical_time")
            reasons.append("逻辑时刻缺失或无法解析")
        source_id = record.get("source_id")
        if not isinstance(source_id, str) or not source_id.strip():
            codes.append("missing_source_id")
            reasons.append("缺少 source_id")
        source_seq = record.get("source_seq")
        if not _positive_int(source_seq):
            codes.append("invalid_source_seq")
            reasons.append("source_seq 必须为正整数")
        elif isinstance(source_id, str):
            previous_max = max_source_seq.get(source_id)
            if previous_max is not None and int(source_seq) <= previous_max:
                codes.append("source_seq_non_increasing")
                reasons.append("来源序号非递增")
            max_source_seq[source_id] = max(previous_max or 0, int(source_seq))
        if not _positive_int(record.get("cycle_index")):
            codes.append("invalid_cycle_index")
            reasons.append("cycle_index 必须为正整数")

        if kind == "tide":
            if not _finite_number(record.get("tide_height_m")):
                codes.append("invalid_tide_height")
                reasons.append("tide_height_m 不是合法数值")
        elif kind == "rope_events":
            event_type = record.get("event_type")
            allowed = allowed_event_types or LEGAL_ROPE_EVENTS
            if event_type not in allowed:
                codes.append("illegal_event_type")
                reasons.append(f"缆绳事件类型非法: {event_type!r}，允许 {', '.join(allowed)}")
            if not isinstance(record.get("rope_id"), str) or not record["rope_id"]:
                codes.append("missing_rope_id")
                reasons.append("缺少 rope_id")

        if codes:
            record["_stage"] = f"{kind}_validation"
            rejections.append(_rejection(record, codes, reasons))
        else:
            valid_records.append(record)

    return {
        "kind": kind,
        "received_total": len(records) + len(parse_errors or []),
        "valid_total": len(valid_records),
        "rejected_total": len(rejections),
        "rejections": rejections,
        "valid_records": valid_records,
        "distribution": {
            "by_link": _distribution(records, "link_id"),
            "by_source": _distribution(records, "source_id"),
            "by_event_type": _distribution(records, "event_type") if kind == "rope_events" else {},
        },
        "rejection_reason_counts": dict(
            sorted(Counter(code for rejection in rejections for code in rejection["reason_codes"]).items())
        ),
    }
