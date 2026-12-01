"""班次锚点分组与来源时钟偏差的稳健估计。

仅使用同一班次（shift_id）内同一锚点（anchor_id）被基准来源与各来源同时
记录的观测对：候选偏差 ``d = t_source - t_base``（整数毫秒）。对每个来源的
候选集合取中位数作为点估计，再用 MAD + 残差地板剔除离群锚点；锚点不足或
内点过少的来源标记 ``UNCALIBRATED``，不强行给出偏差。
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional

from .catalog import MIN_ANCHORS, MAD_K, OUTLIER_FLOOR_MS, REFERENCE_SOURCE


def median_int(values: List[int]) -> int:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) // 2


def build_anchor_groups(events: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """按 ``(shift_id, anchor_id)`` 聚合锚点观测。

    返回 ``group_key -> {shift_id, anchor_id, observations: {source_id: obs}}``。
    同一来源对同一锚点若有多条记录，保留全部（估计时按观测展开）。
    """
    groups: Dict[str, Dict[str, Any]] = {}
    for event in events:
        if not event.get("is_anchor") or not event.get("anchor_id"):
            continue
        if event.get("raw_time_ms") is None or not event.get("source_id"):
            continue
        key = f"{event.get('shift_id')}::{event['anchor_id']}"
        group = groups.setdefault(key, {
            "group_key": key,
            "shift_id": event.get("shift_id"),
            "anchor_id": event["anchor_id"],
            "observations": [],
        })
        group["observations"].append({
            "source_id": event["source_id"],
            "raw_time_ms": event["raw_time_ms"],
            "event_uid": event["uid"],
            "record_id": event["record_id"],
            "source_file": event["source_file"],
            "line": event["line"],
        })
    return groups


def compute_source_deltas(groups: Dict[str, Dict[str, Any]],
                         reference_source: str = REFERENCE_SOURCE
                         ) -> Dict[str, List[Dict[str, Any]]]:
    """对每个来源收集相对基准的锚点偏差候选（仅同班同锚点配对）。"""
    deltas: Dict[str, List[Dict[str, Any]]] = {}
    for group in groups.values():
        base_obs = [o for o in group["observations"] if o["source_id"] == reference_source]
        if not base_obs:
            continue
        base = base_obs[0]
        for obs in group["observations"]:
            sid = obs["source_id"]
            if sid == reference_source:
                continue
            deltas.setdefault(sid, []).append({
                "anchor_id": group["anchor_id"],
                "shift_id": group["shift_id"],
                "delta_ms": int(obs["raw_time_ms"] - base["raw_time_ms"]),
                "source_raw_ms": obs["raw_time_ms"],
                "base_raw_ms": base["raw_time_ms"],
                "source_event_uid": obs["event_uid"],
                "source_record_id": obs["record_id"],
                "source_file": obs["source_file"],
                "source_line": obs["line"],
                "base_record_id": base["record_id"],
            })
    # 基准自身偏差恒为 0，给出一条标定记录。
    deltas.setdefault(reference_source, [])
    return deltas


def robust_offset(delta_rows: List[Dict[str, Any]], catalog: Dict[str, Any]) -> Dict[str, Any]:
    """对单个来源做稳健偏差估计与离群锚点剔除。"""
    min_anchors = int(catalog.get("min_anchors", MIN_ANCHORS))
    floor = int(catalog.get("outlier_floor_ms", OUTLIER_FLOOR_MS))
    mad_k = float(catalog.get("mad_k", MAD_K))

    source_id = delta_rows[0].get("source_id") if delta_rows else None
    # delta_rows 由调用方按来源传入；source_id 可能不在行内，由 estimate_biases 补。
    values = [row["delta_ms"] for row in delta_rows]
    total = len(values)
    base_record = {
        "source_id": source_id,
        "status": "UNCALIBRATED",
        "offset_ms": None,
        "estimator": "median+MAD",
        "anchor_count_total": total,
        "anchor_count_used": 0,
        "anchor_ids": [],
        "rejected_outliers": [],
        "evidence_interval_ms": None,
        "median_delta_ms": None,
        "mad_ms": None,
        "reject_threshold_ms": floor,
        "reason": None,
    }
    if total < min_anchors:
        base_record["reason"] = f"锚点不足: {total} < {min_anchors}"
        base_record["anchor_ids"] = [r["anchor_id"] for r in delta_rows]
        return base_record

    median = median_int(values)
    abs_dev = sorted(abs(v - median) for v in values)
    mad = median_int(abs_dev) if abs_dev else 0
    threshold = max(floor, int(round(mad_k * 1.4826 * mad)))

    kept_rows: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for row in delta_rows:
        residual = int(row["delta_ms"] - median)
        if abs(residual) > threshold:
            rejected.append({
                "anchor_id": row["anchor_id"],
                "shift_id": row["shift_id"],
                "delta_ms": row["delta_ms"],
                "residual_ms": residual,
                "source_record_id": row["source_record_id"],
                "source_file": row["source_file"],
                "source_line": row["source_line"],
            })
        else:
            kept_rows.append(row)

    if len(kept_rows) < min_anchors:
        base_record.update({
            "reason": f"离群剔除后内点不足: {len(kept_rows)} < {min_anchors}",
            "anchor_ids": [r["anchor_id"] for r in delta_rows],
            "rejected_outliers": rejected,
            "median_delta_ms": median,
            "mad_ms": mad,
            "reject_threshold_ms": threshold,
        })
        return base_record

    kept_values = [r["delta_ms"] for r in kept_rows]
    offset = median_int(kept_values)
    base_record.update({
        "status": "CALIBRATED",
        "offset_ms": offset,
        "anchor_count_used": len(kept_rows),
        "anchor_ids": [r["anchor_id"] for r in kept_rows],
        "rejected_outliers": rejected,
        "evidence_interval_ms": [min(kept_values), max(kept_values)],
        "median_delta_ms": median,
        "mad_ms": mad,
        "reject_threshold_ms": threshold,
        "reason": None if not rejected else "已剔除离群锚点",
    })
    return base_record


def estimate_biases(events: List[Dict[str, Any]], catalog: Dict[str, Any],
                    known_sources: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    """估计全部来源的偏差记录（含仅出现事件、无锚点的来源）。"""
    groups = build_anchor_groups(events)
    deltas = compute_source_deltas(groups, catalog.get("reference_source", REFERENCE_SOURCE))

    source_ids = set(deltas.keys())
    for event in events:
        if event.get("source_id"):
            source_ids.add(event["source_id"])
    for sid in known_sources or []:
        source_ids.add(sid)

    records: Dict[str, Dict[str, Any]] = {}
    for sid in sorted(source_ids):
        rows = deltas.get(sid, [])
        if sid == catalog.get("reference_source", REFERENCE_SOURCE):
            records[sid] = {
                "source_id": sid,
                "status": "CALIBRATED",
                "offset_ms": 0,
                "estimator": "reference_clock",
                "anchor_count_total": len(groups),
                "anchor_count_used": len(groups),
                "anchor_ids": sorted(g["anchor_id"] for g in groups.values()),
                "rejected_outliers": [],
                "evidence_interval_ms": [0, 0],
                "median_delta_ms": 0,
                "mad_ms": 0,
                "reject_threshold_ms": 0,
                "reason": "基准时钟，偏差定义为 0",
            }
            continue
        record = robust_offset(rows, catalog)
        record["source_id"] = sid
        records[sid] = record
    return records


def anchor_fingerprint(events: List[Dict[str, Any]], source_id: str) -> str:
    """来源锚点观测集合指纹：用于增量时判断该来源是否需要重新估计。"""
    from .io_utils import sha256_text

    parts = []
    for event in sorted(events, key=lambda e: (e.get("anchor_id") or "", e["uid"])):
        if event.get("source_id") == source_id and event.get("is_anchor") \
                and event.get("anchor_id") and event.get("raw_time_ms") is not None:
            parts.append(f"{event['anchor_id']}@{event['raw_time_ms']}@{event['record_id']}")
    return sha256_text(";".join(parts))
