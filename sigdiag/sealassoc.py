"""业务要求5: 用印事件到调用链 span 节点的关联.

关联依据: 请求标识 (request_id == span.call_id) + 时间邻近度
(事件时间戳落在 span 校正后区间内距离为 0, 否则取到区间的距离).
置信度 = max(0, 1 - distance_ms / ASSOC_WINDOW_MS).
同一事件匹配到多个候选节点时输出歧义记录, 不强行绑定.
"""

ASSOC_WINDOW_MS = 500.0
SEAL_SERVICE = "seal"


def _distance_to_interval(ts, start, end):
    if start <= ts <= end:
        return 0.0
    return min(abs(ts - start), abs(ts - end))


def associate_events(events, corrected_spans, seal_service=SEAL_SERVICE, event_offset_ms=0.0):
    """返回每条用印事件的关联结果列表.

    用印事件按印章服务本地时钟打点, 关联前用该服务偏移校正:
    corrected_ts = ts_ms - event_offset_ms.
    """
    results = []
    for event in sorted(events, key=lambda e: (e["trace_id"], e["event_id"])):
        ts = event["ts_ms"] - event_offset_ms
        candidates = []
        for span in corrected_spans:
            if span["trace_id"] != event["trace_id"]:
                continue
            if span["service"] != seal_service:
                continue
            if span.get("call_id") is None or span["call_id"] != event["request_id"]:
                continue
            dist = _distance_to_interval(ts, span["start_ms"], span["end_ms"])
            confidence = max(0.0, 1.0 - dist / ASSOC_WINDOW_MS)
            if confidence > 0.0:
                candidates.append(
                    {
                        "span_id": span["span_id"],
                        "distance_ms": dist,
                        "confidence": round(confidence, 6),
                    }
                )
        record = {
            "event_id": event["event_id"],
            "trace_id": event["trace_id"],
            "request_id": event["request_id"],
            "action": event["action"],
            "ts_ms": event["ts_ms"],
            "corrected_ts_ms": ts,
            "span_id": None,
            "confidence": 0.0,
            "ambiguous": False,
            "candidates": candidates,
            "reason": None,
        }
        if not candidates:
            record["reason"] = "NO_MATCH: 无请求标识匹配且时间邻近的用印 span"
        elif len(candidates) == 1:
            record["span_id"] = candidates[0]["span_id"]
            record["confidence"] = candidates[0]["confidence"]
            record["reason"] = "UNIQUE_MATCH: 请求标识匹配且时间邻近"
        else:
            record["ambiguous"] = True
            record["reason"] = "AMBIGUOUS: 多个节点同时匹配, 保留歧义记录不强行绑定"
        results.append(record)
    return results
