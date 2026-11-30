"""span 与用印事件的数据模型、校验与规范化."""

from .errors import BadJsonError, EmptyBatchError, InvalidEventError, InvalidSpanError

SPAN_REQUIRED = ("trace_id", "span_id", "service", "operation", "start_ms", "end_ms", "status")
SPAN_STATUSES = {"OK", "ERROR", "TIMEOUT", "CANCELLED"}

EVENT_REQUIRED = ("event_id", "trace_id", "request_id", "ts_ms", "action")


def _is_number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validate_span(raw, index=None):
    """校验单条 span, 返回规范化 dict; 非法则抛 InvalidSpanError."""
    where = "span[%d]" % index if index is not None else "span"
    if not isinstance(raw, dict):
        raise InvalidSpanError("%s 不是对象" % where)
    for field in SPAN_REQUIRED:
        if field not in raw:
            raise InvalidSpanError("%s 缺少字段 %s" % (where, field), detail={"field": field})
    span = {
        "trace_id": str(raw["trace_id"]),
        "span_id": str(raw["span_id"]),
        "parent_id": raw.get("parent_id"),
        "service": str(raw["service"]),
        "operation": str(raw["operation"]),
        "call_id": str(raw["call_id"]) if raw.get("call_id") is not None else None,
        "start_ms": raw["start_ms"],
        "end_ms": raw["end_ms"],
        "status": str(raw["status"]).upper(),
    }
    if span["parent_id"] is not None:
        span["parent_id"] = str(span["parent_id"])
    if not span["trace_id"] or not span["span_id"]:
        raise InvalidSpanError("%s trace_id/span_id 为空" % where)
    if not _is_number(span["start_ms"]) or not _is_number(span["end_ms"]):
        raise InvalidSpanError("%s 起止时间不是数值" % where)
    span["start_ms"] = float(span["start_ms"])
    span["end_ms"] = float(span["end_ms"])
    if span["status"] not in SPAN_STATUSES:
        raise InvalidSpanError(
            "%s 非法状态 %s" % (where, span["status"]), detail={"status": span["status"]}
        )
    return span


def validate_event(raw, index=None):
    """校验单条用印事件, 返回规范化 dict; 非法则抛 InvalidEventError."""
    where = "seal_event[%d]" % index if index is not None else "seal_event"
    if not isinstance(raw, dict):
        raise InvalidEventError("%s 不是对象" % where)
    for field in EVENT_REQUIRED:
        if field not in raw:
            raise InvalidEventError("%s 缺少字段 %s" % (where, field), detail={"field": field})
    event = {
        "event_id": str(raw["event_id"]),
        "trace_id": str(raw["trace_id"]),
        "request_id": str(raw["request_id"]),
        "ts_ms": raw["ts_ms"],
        "action": str(raw["action"]),
    }
    if not _is_number(event["ts_ms"]):
        raise InvalidEventError("%s ts_ms 不是数值" % where)
    event["ts_ms"] = float(event["ts_ms"])
    return event


def parse_batch(text):
    """解析批次 JSON 文本, 返回 (spans, events, retract_span_ids, batch_id)."""
    import json

    try:
        payload = json.loads(text)
    except ValueError as exc:
        raise BadJsonError("批次不是合法 JSON: %s" % exc)
    if not isinstance(payload, dict):
        raise BadJsonError("批次顶层必须是对象")
    raw_spans = payload.get("spans", [])
    raw_events = payload.get("seal_events", [])
    if not isinstance(raw_spans, list) or not isinstance(raw_events, list):
        raise BadJsonError("spans / seal_events 必须是数组")
    spans = [validate_span(s, i) for i, s in enumerate(raw_spans)]
    events = [validate_event(e, i) for i, e in enumerate(raw_events)]
    retract = payload.get("retract_span_ids", [])
    if not isinstance(retract, list):
        raise BadJsonError("retract_span_ids 必须是数组")
    retract = [str(x) for x in retract]
    batch_id = str(payload.get("batch_id") or "batch")
    if not spans and not events and not retract:
        raise EmptyBatchError("批次不含任何 span / 用印事件 / 撤回指令")
    return spans, events, retract, batch_id


def build_call_index(spans):
    """业务要求1: 以服务为单位的调用标识索引 {service: {call_id: [span_id]}}."""
    index = {}
    for span in spans:
        if span.get("call_id") is None:
            continue
        index.setdefault(span["service"], {}).setdefault(span["call_id"], []).append(span["span_id"])
    return index


def group_by_trace(spans):
    """业务要求1: 按 trace 标识把 span 划分为待重建的调用链分组."""
    groups = {}
    for span in spans:
        groups.setdefault(span["trace_id"], []).append(span)
    return groups
