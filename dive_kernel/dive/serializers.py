"""把内部调用模型序列化为三个 schema 版本的工程文件。

三个版本共用同一份内部模型，仅字段命名、时间单位与重试标志形态不同，
从而保证适配后的跨版本一致性可被严格比对。
"""

from .model import HOPS

HOP_NAMES = list(HOPS)

V1_EVENT_NAMES = {
    "arrive": "arrive",
    "complete": "complete",
    "fail": "fail",
    "disconnect": "disconnect",
    "retry": "retry",
    "timeout": "timeout",
}
V2_EVENT_NAMES = {
    "arrive": "ARRIVAL",
    "complete": "DONE",
    "fail": "FAILURE",
    "disconnect": "DISCONNECTED",
    "retry": "RETRY_REQUEST",
    "timeout": "TIMED_OUT",
}
V3_EVENT_NAMES = {
    "arrive": "evt.arrive",
    "complete": "evt.complete",
    "fail": "evt.fail",
    "disconnect": "evt.disconnect",
    "retry": "evt.retry",
    "timeout": "evt.timeout",
}


def serialize_v1(specs):
    records = []
    for spec in specs:
        records.append({
            "call_id": spec.call_id,
            "start_time_ms": spec.start_time,
            "retry_budget": spec.retry_budget,
            "hop_ratios": list(spec.ratios),
            "timeout_ms": spec.timeout_ms,
            "events": [
                {
                    "call_id": event.call_id,
                    "logical_time": event.logical_time,
                    "event_type": V1_EVENT_NAMES[event.event_type],
                    "hop": HOP_NAMES[event.hop - 1],
                    "is_retry": event.retry_flag,
                }
                for event in spec.events
            ],
        })
    return {"schema_version": "1.0", "records": records}


def serialize_v2(specs):
    records = []
    for spec in specs:
        records.append({
            "callId": spec.call_id,
            "startTimeSec": spec.start_time // 1000,
            "retryBudget": spec.retry_budget,
            "hopRatioList": list(spec.ratios),
            "timeoutSec": spec.timeout_ms // 1000,
            "eventList": [
                {
                    "callId": event.call_id,
                    "logicalTimeSec": event.logical_time // 1000,
                    "eventType": V2_EVENT_NAMES[event.event_type],
                    "hopName": HOP_NAMES[event.hop - 1],
                    "retryReason": _v2_reason(event),
                }
                for event in spec.events
            ],
        })
    return {"schema_version": "2.0", "records": records}


def serialize_v3(specs):
    records = []
    for spec in specs:
        records.append({
            "call-id": spec.call_id,
            "start-time": spec.start_time,
            "retry-budget": spec.retry_budget,
            "hop-ratios": list(spec.ratios),
            "timeout": spec.timeout_ms,
            "time-unit": "ms",
            "event-seq": [
                {
                    "call-id": event.call_id,
                    "logical-time": event.logical_time,
                    "event-kind": V3_EVENT_NAMES[event.event_type],
                    "hop": HOP_NAMES[event.hop - 1],
                    "retry-flag": event.retry_flag,
                    "retry-code": _v3_code(event),
                }
                for event in spec.events
            ],
        })
    return {"schema_version": "3.0", "records": records}


def _v2_reason(event):
    if event.retry_flag:
        if event.reason in ("transient", "retryable", "network_flap"):
            return event.reason
        return "retryable"
    if event.event_type == "fail":
        return "permanent"
    return "none"


def _v3_code(event):
    if event.retry_flag:
        mapping = {"transient": "R1", "retryable": "R2", "network_flap": "R3"}
        return mapping.get(event.reason, "R1")
    return "N0"


SERIALIZERS = {
    "1.0": serialize_v1,
    "2.0": serialize_v2,
    "3.0": serialize_v3,
}
