"""用来源偏差把各来源事件时刻归一为统一整数毫秒时基。

归一公式（偏差定义为“来源本地钟相对基准的超前量”）::

    normalized_ms = raw_time_ms - offset_ms

同一来源使用同一常数偏移，因此其事件的原始先后关系在归一后必然保持；
本模块仍显式校验该不变量并输出每来源检查结果。归一结果按来源分文件落盘，
偏差更新时只需重算受影响来源。
"""

from __future__ import annotations
import os
from typing import Any, Dict, List, Tuple

from .io_utils import ensure_dir, write_jsonl


def effective_offset_map(bias_records: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    offsets: Dict[str, int] = {}
    for sid, record in bias_records.items():
        offset = record.get("offset_ms")
        if record.get("status") == "CALIBRATED" and isinstance(offset, int):
            offsets[sid] = offset
    return offsets


def normalize_events(events: List[Dict[str, Any]],
                      bias_records: Dict[str, Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """返回带归一时刻的事件列表与每来源顺序不变量检查。"""
    offsets = effective_offset_map(bias_records)
    enriched: List[Dict[str, Any]] = []
    by_source: Dict[str, List[Dict[str, Any]]] = {}

    for event in events:
        item = dict(event)
        sid = event.get("source_id")
        raw = event.get("raw_time_ms")
        offset = offsets.get(sid) if sid else None
        if raw is None:
            item["offset_applied_ms"] = None
            item["normalized_ms"] = None
            item["normalization_status"] = "BAD_RAW_TIME"
        elif offset is None:
            item["offset_applied_ms"] = None
            item["normalized_ms"] = None
            item["normalization_status"] = "UNCALIBRATED_SOURCE"
        else:
            item["offset_applied_ms"] = int(offset)
            item["normalized_ms"] = int(raw) - int(offset)
            item["normalization_status"] = "OK"
        enriched.append(item)
        if sid:
            by_source.setdefault(sid, []).append(item)

    checks: List[Dict[str, Any]] = []
    for sid in sorted(by_source):
        rows = [e for e in by_source[sid] if e.get("raw_time_ms") is not None]
        ordered_raw = sorted(rows, key=lambda e: (e["raw_time_ms"], e["uid"]))
        order_preserved = True
        inversions = []
        prev_norm = None
        prev_uid = None
        for event in ordered_raw:
            norm = event.get("normalized_ms")
            if norm is None:
                continue
            if prev_norm is not None and norm < prev_norm:
                order_preserved = False
                inversions.append({"before_event": prev_uid, "after_event": event["uid"],
                                   "before_norm": prev_norm, "after_norm": norm})
            prev_norm = norm
            prev_uid = event["uid"]
        bias = bias_records.get(sid, {})
        checks.append({
            "source_id": sid,
            "source_label": next((e.get("source_label") for e in rows if e.get("source_label")), sid),
            "calibration_status": bias.get("status", "UNKNOWN"),
            "offset_ms": bias.get("offset_ms"),
            "event_count": len(rows),
            "order_preserved": order_preserved,
            "order_inversions": inversions,
        })
    return enriched, checks


def write_normalization_outputs(out_dir: str,
                                events: List[Dict[str, Any]]) -> Dict[str, int]:
    """写合并对照表与按来源分文件；返回各文件行数。"""
    norm_dir = ensure_dir(os.path.join(out_dir, "normalized_by_source"))
    ordered = sorted(events, key=lambda e: (e.get("source_file") or "", e.get("line") or 0,
                                            e["uid"]))
    combined = os.path.join(out_dir, "normalized_events.jsonl")
    counts = {"normalized_events.jsonl": write_jsonl(combined, ordered)}
    by_source: Dict[str, List[Dict[str, Any]]] = {}
    for event in events:
        sid = event.get("source_id") or "_NO_SOURCE"
        by_source.setdefault(sid, []).append(event)
    for sid in sorted(by_source):
        rows = sorted(by_source[sid], key=lambda e: (e.get("raw_time_ms") is None,
                                                     e.get("raw_time_ms") or 0, e["uid"]))
        safe = sid.replace("/", "_")
        counts[f"normalized_by_source/{safe}.jsonl"] = write_jsonl(
            os.path.join(norm_dir, f"{safe}.jsonl"), rows)
    return counts


def before_after_table(events: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """归一前后时刻对照（精简视图，供报告/证据链复用）。"""
    table = []
    for event in sorted(events, key=lambda e: e["uid"]):
        table.append({
            "event_uid": event["uid"],
            "record_id": event["record_id"],
            "source_id": event.get("source_id"),
            "source_file": event["source_file"],
            "line": event["line"],
            "flight_no": event.get("flight_no"),
            "node_type": event.get("node_type"),
            "phase": event.get("phase"),
            "event_code": event.get("canonical_code") or event.get("code_raw"),
            "raw_time_ms": event.get("raw_time_ms"),
            "offset_applied_ms": event.get("offset_applied_ms"),
            "normalized_ms": event.get("normalized_ms"),
            "normalization_status": event.get("normalization_status"),
        })
    return table
