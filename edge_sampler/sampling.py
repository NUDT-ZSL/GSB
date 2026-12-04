"""按最终整数采样率执行确定性等距抽样。"""

from __future__ import annotations

from typing import Any


def stride_sample(ordered_events: list[dict[str, Any]], stride: int) -> list[dict[str, Any]]:
    """每 ``stride`` 个事件保留一条：保留序号 ``i % stride == 0`` 的事件。

    输入需已按 ``(逻辑时刻, 事件标识)`` 稳定排序；同一种子/配置下结果可复算。
    """
    k = max(1, int(stride))
    return [event for index, event in enumerate(ordered_events) if index % k == 0]


def apply_sampling(
    cell_events: dict[str, list[dict[str, Any]]],
    final_strides: dict[str, int],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """对全部单元应用最终采样率，返回落盘保留事件与逐单元抽样台账。"""
    retained_records: list[dict[str, Any]] = []
    sampling_ledger: dict[str, dict[str, Any]] = {}
    for key in sorted(cell_events):
        ordered = cell_events[key]
        stride = int(final_strides.get(key, 1))
        kept = stride_sample(ordered, stride)
        kept_ids = [e["event_id"] for e in kept]
        sampling_ledger[key] = {
            "stride": stride,
            "original_count": len(ordered),
            "kept_count": len(kept),
            "discarded_count": len(ordered) - len(kept),
            "kept_event_ids": kept_ids,
        }
        for event in kept:
            record = {
                "event_id": event["event_id"],
                "site_id": event["site_id"],
                "type": event["type"],
                "ts": event["ts"],
                "error": bool(event.get("error", False)),
                "tier": event.get("tier"),
                "sample_stride": stride,
                "expansion_weight": stride,
            }
            retained_records.append(record)
    retained_records.sort(key=lambda e: (int(e["ts"]), str(e["event_id"])))
    return retained_records, sampling_ledger
