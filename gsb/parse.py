"""三类来源文件解析：保障任务记录 / 车辆轨迹片段 / 机位状态事件。

解析原则：任何坏行、未知事件码、缺失主体标识、别名无法解析的记录都保留为
占位事件并登记 :class:`Anomaly`（含文件与行号），绝不静默丢弃。
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional, Tuple

from .catalog import SOURCE_REGISTRY, resolve_code, resolve_object
from .io_utils import read_jsonl_lines, sha256_file, stable_id

# 批次目录内的三类来源文件及其来源类型。
BATCH_FILES: Dict[str, str] = {
    "task_records.jsonl": "task",
    "vehicle_tracks.jsonl": "track",
    "stand_events.jsonl": "stand",
}

TRACK_EXIT_PHASE = {"FUEL": "END", "CATER": "REMOVE", "CLEAN": "END",
                    "TOW": "END", "STAND": "OFF_BLOCK"}
RESERVED_OBJECTS = {"ANCHOR", "DECL"}


class BatchInput:
    def __init__(self, batch_id: str, batch_dir: str,
                 files: Optional[List[Tuple[str, str, str]]] = None):
        self.batch_id = batch_id
        self.batch_dir = batch_dir
        # [(file_name, kind, abs_path)]
        self.files = files or []


def collect_batch_inputs(data_path: str) -> List[BatchInput]:
    """支持三种输入形态：

    1. ``<data>`` 目录下含若干 ``batch_*`` 子目录（整批重跑）；
    2. 单个批次目录（内含三类文件，增量追加）；
    3. 直接指向某个 JSONL 文件所在目录且文件名匹配三类来源。
    """
    data_path = os.path.abspath(data_path)
    if not os.path.isdir(data_path):
        raise FileNotFoundError(f"输入目录不存在: {data_path}")

    batch_dirs: List[str] = []
    sub = sorted(
        name for name in os.listdir(data_path)
        if os.path.isdir(os.path.join(data_path, name))
        and any(os.path.isfile(os.path.join(data_path, name, f)) for f in BATCH_FILES)
    )
    if sub:
        batch_dirs = [os.path.join(data_path, name) for name in sub]
        ids = sub
    elif any(os.path.isfile(os.path.join(data_path, f)) for f in BATCH_FILES):
        batch_dirs = [data_path]
        ids = [os.path.basename(data_path)]
    else:
        raise FileNotFoundError(
            f"在 {data_path} 下未找到 batch_* 批次目录或三类来源文件")

    inputs: List[BatchInput] = []
    for batch_id, batch_dir in zip(ids, batch_dirs):
        files = []
        for fname, kind in BATCH_FILES.items():
            path = os.path.join(batch_dir, fname)
            if os.path.isfile(path):
                files.append((fname, kind, path))
        inputs.append(BatchInput(batch_id, batch_dir, files))
    return inputs


def _anomaly(category: str, batch_id: str, fname: str, lineno: int,
             record_id: Optional[str], message: str,
             raw_excerpt: str = "", source_id: Optional[str] = None) -> Dict[str, Any]:
    return {
        "anomaly_id": stable_id("ANM", batch_id, fname, lineno, category, record_id or ""),
        "category": category,
        "batch_id": batch_id,
        "source_file": f"{batch_id}/{fname}",
        "file_name": fname,
        "line": lineno,
        "record_id": record_id,
        "source_id": source_id,
        "message": message,
        "raw_excerpt": raw_excerpt[:160],
    }


def _source_meta(source_id: Optional[str]) -> Dict[str, str]:
    if not source_id:
        return {"label": "<缺失来源标识>", "kind": "unknown", "team": "未知"}
    meta = SOURCE_REGISTRY.get(source_id)
    if meta:
        return {"label": meta["label"], "kind": meta["kind"], "team": meta["team"]}
    return {"label": source_id, "kind": "unregistered", "team": "未知"}


def _parse_points(points: Any) -> Tuple[int, Optional[str]]:
    if not isinstance(points, list) or not points:
        return 0, None
    count = 0
    prev_t: Optional[int] = None
    for point in points:
        if not isinstance(point, dict) or not isinstance(point.get("t_ms"), int):
            continue
        count += 1
        if prev_t is not None and point["t_ms"] < prev_t:
            return count, "TRACK_POINTS_OUT_OF_ORDER"
        prev_t = point["t_ms"]
    return count, None


def parse_batch(batch: BatchInput, catalog: Dict[str, Any]) -> Dict[str, Any]:
    """解析一个批次的三类文件，返回 events / anomalies / decls / file_stats。"""
    events: List[Dict[str, Any]] = []
    anomalies: List[Dict[str, Any]] = []
    decls: List[Dict[str, Any]] = []
    file_stats: Dict[str, Any] = {}

    for fname, kind, path in batch.files:
        stats = {"file": f"{batch.batch_id}/{fname}", "sha256": sha256_file(path),
                 "lines": 0, "json_records": 0, "malformed": 0}
        for lineno, raw_line in read_jsonl_lines(path):
            stats["lines"] += 1
            stripped = raw_line.strip()
            if not stripped:
                continue
            try:
                record = json_loads(stripped)
            except Exception as exc:  # 坏 JSON 行：登记占位异常并继续
                stats["malformed"] += 1
                anomalies.append(_anomaly(
                    "MALFORMED_JSON", batch.batch_id, fname, lineno, None,
                    f"JSON 解析失败: {exc}", raw_excerpt=stripped))
                continue
            if not isinstance(record, dict):
                stats["malformed"] += 1
                anomalies.append(_anomaly(
                    "MALFORMED_JSON", batch.batch_id, fname, lineno, None,
                    "记录不是 JSON 对象", raw_excerpt=stripped))
                continue
            stats["json_records"] += 1
            event, record_anomalies, record_decls = _normalize_record(
                record, kind, fname, lineno, batch.batch_id, catalog)
            anomalies.extend(record_anomalies)
            events.append(event)
            decls.extend(record_decls)
        file_stats[fname] = stats

    return {"batch_id": batch.batch_id, "events": events, "anomalies": anomalies,
            "decls": decls, "file_stats": file_stats}


def json_loads(text: str) -> Any:
    import json

    return json.loads(text)


def _as_int_ms(value: Any) -> Tuple[Optional[int], Optional[str]]:
    if isinstance(value, bool):
        return None, "BAD_TIMESTAMP"
    if isinstance(value, int):
        return value, None
    if isinstance(value, float) and value.is_integer():
        return int(value), None
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip()), None
    return None, "BAD_TIMESTAMP"


def _normalize_record(record: Dict[str, Any], kind: str, fname: str, lineno: int,
                       batch_id: str, catalog: Dict[str, Any]):
    anomalies: List[Dict[str, Any]] = []
    decls: List[Dict[str, Any]] = []

    record_id = record.get("record_id") or record.get("event_id") or record.get("fragment_id")
    if not record_id or not isinstance(record_id, str):
        record_id = f"MISSING-ID-{fname}-{lineno}"
        anomalies.append(_anomaly("MISSING_RECORD_ID", batch_id, fname, lineno, None,
                                  "缺少 record_id/event_id/fragment_id 标识"))

    source_id = record.get("source_id")
    if source_id is not None:
        source_id = str(source_id).strip() or None
    if not source_id:
        source_id = None
        anomalies.append(_anomaly("MISSING_SUBJECT_ID", batch_id, fname, lineno, record_id,
                                  "记录缺少来源时钟标识 source_id（主体标识缺失）",
                                  raw_excerpt=str(record)[:160]))

    raw_code = record.get("event_code")
    if raw_code is None or (isinstance(raw_code, str) and not raw_code.strip()):
        raw_code = None
        anomalies.append(_anomaly("MISSING_EVENT_CODE", batch_id, fname, lineno, record_id,
                                  "记录缺少事件码 event_code", source_id=source_id))

    raw_time, ts_category = _as_int_ms(record.get("event_time_ms"))
    if ts_category:
        anomalies.append(_anomaly(ts_category, batch_id, fname, lineno, record_id,
                                  f"事件时刻不是整数毫秒: {record.get('event_time_ms')!r}",
                                  source_id=source_id))

    canonical_code, code_via_alias, code_category = (None, False, None)
    node_type = phase = None
    if raw_code is not None:
        canonical_code, code_via_alias, code_category = resolve_code(
            source_id or "", str(raw_code), catalog)
        if code_category:
            anomalies.append(_anomaly(code_category, batch_id, fname, lineno, record_id,
                                      f"未知事件码 {raw_code!r}，保留占位不参与建图",
                                      source_id=source_id))
        elif canonical_code:
            info = catalog["canonical_codes"][canonical_code]
            node_type = info["node"]
            phase = info["phase"]
            if node_type == "__ROLE__":
                role = record.get("vehicle_role") or _source_meta(source_id)["team"]
                node_type = str(role)
                if canonical_code == "VEHICLE_EXIT":
                    phase = TRACK_EXIT_PHASE.get(node_type, "END")

    object_raw = record.get("work_object")
    object_key = None
    object_resolved = False
    if object_raw is not None and str(object_raw).strip():
        object_raw = str(object_raw).strip()
        if object_raw in RESERVED_OBJECTS:
            object_key = object_raw
            object_resolved = True
        else:
            object_key, obj_via_alias, obj_category = resolve_object(object_raw, catalog)
            object_resolved = object_key is not None
            if obj_category:
                anomalies.append(_anomaly(obj_category, batch_id, fname, lineno, record_id,
                                          f"作业对象别名 {object_raw!r} 无法解析，保留占位",
                                          source_id=source_id))
    else:
        anomalies.append(_anomaly("MISSING_WORK_OBJECT", batch_id, fname, lineno, record_id,
                                  "记录缺少作业对象 work_object", source_id=source_id))

    points_count, points_issue = _parse_points(record.get("points"))
    if points_issue:
        anomalies.append(_anomaly(points_issue, batch_id, fname, lineno, record_id,
                                  "轨迹点时间戳非单调", source_id=source_id))

    meta = _source_meta(source_id)
    is_anchor = bool(record.get("anchor_id")) or canonical_code == "SHIFT_SYNC"
    is_meta = canonical_code == "CONSTRAINT_DECL"
    placeholder = bool(
        code_category or (object_raw is not None and not object_resolved
                          and object_raw not in RESERVED_OBJECTS)
        or ts_category)

    event = {
        "uid": stable_id("EVT", batch_id, record_id, fname, lineno),
        "record_id": record_id,
        "batch_id": batch_id,
        "source_file": f"{batch_id}/{fname}",
        "file_name": fname,
        "line": lineno,
        "source_id": source_id,
        "source_label": meta["label"],
        "source_kind": meta["kind"],
        "source_team": meta["team"],
        "channel_kind": kind,
        "shift_id": record.get("shift_id"),
        "flight_no": record.get("flight_no"),
        "stand_id": record.get("stand_id"),
        "object_raw": object_raw,
        "object_key": object_key,
        "object_resolved": object_resolved,
        "code_raw": raw_code,
        "canonical_code": canonical_code,
        "code_via_alias": bool(code_via_alias),
        "node_type": node_type,
        "phase": phase,
        "raw_time_ms": raw_time,
        "anchor_id": record.get("anchor_id"),
        "is_anchor": is_anchor,
        "is_meta": is_meta,
        "placeholder": placeholder,
        "anomaly_categories": [a["category"] for a in anomalies
                               if a["record_id"] == record_id or a["line"] == lineno],
        "vehicle_id": record.get("vehicle_id"),
        "vehicle_role": record.get("vehicle_role"),
        "point_count": points_count,
        "note": record.get("note"),
    }

    if is_meta and isinstance(record.get("declarations"), list):
        for index, decl in enumerate(record["declarations"]):
            if not isinstance(decl, dict):
                continue
            decls.append({
                "decl_id": decl.get("id") or f"{record_id}:DECL-{index + 1}",
                "batch_id": batch_id,
                "source_file": event["source_file"],
                "line": lineno,
                "record_id": record_id,
                "flight_no": record.get("flight_no"),
                "source_id": source_id,
                "from_node": decl.get("from_node"),
                "from_phase": decl.get("from_phase"),
                "to_node": decl.get("to_node"),
                "to_phase": decl.get("to_phase"),
                "desc": decl.get("desc", ""),
            })
    return event, anomalies, decls


def dedup_events(events: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[str]]:
    """按 record_id 去重（跨批次重投/整批与增量合并），保留首次出现。"""
    seen = set()
    kept: List[Dict[str, Any]] = []
    duplicates: List[str] = []
    for event in events:
        rid = event["record_id"]
        if rid in seen:
            duplicates.append(rid)
            continue
        seen.add(rid)
        kept.append(event)
    return kept, sorted(set(duplicates))


def dedup_anomalies(anomalies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    kept = []
    for item in sorted(anomalies, key=lambda a: (a["source_file"], a["line"], a["category"])):
        key = item["anomaly_id"]
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)
    return kept


def dedup_decls(decls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen = set()
    kept = []
    for decl in decls:
        key = (decl["flight_no"], decl["from_node"], decl["from_phase"],
               decl["to_node"], decl["to_phase"], decl["decl_id"])
        if key in seen:
            continue
        seen.add(key)
        kept.append(decl)
    return kept
