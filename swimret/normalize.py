"""片段元数据装载与归一。

输入：生成器落盘的 ``swim_clips.json``（或同构元数据文件）。
输出：逐条片段的字段来源清单、原值->归一值转换痕迹、缺失登记，
以及全局 E_FIELD 错误账目（无法识别泳姿 / 负数计时等）。
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Optional

from .vocab import (
    FIELD_SOURCE_KEYS,
    MISSING_MARKER_KEYS,
    alias_key,
    canonical_segment,
    find_source_key,
    norm_text,
    parse_cycle,
    parse_rate,
    parse_seconds,
    parse_turn_marker,
    normalize_stroke,
    stroke_display,
)

# 缺失标记里可能出现的字段名 -> 内部字段
MISSING_FIELD_ALIASES = {
    "stroke": "stroke", "stroke_label": "stroke", "stroke_type": "stroke", "swim_style": "stroke",
    "泳姿": "stroke", "泳姿标签": "stroke", "style": "stroke",
    "cycle": "cycle", "cycle_no": "cycle", "cycle_index": "cycle", "action_cycle": "cycle",
    "周期": "cycle", "动作周期编号": "cycle",
    "split": "split", "split_times": "split", "splits": "split", "seg_times": "split",
    "分段计时": "split", "分段时间": "split",
    "cadence": "cadence", "stroke_rate": "cadence", "cadence_spm": "cadence",
    "stroke_frequency": "cadence", "rate_spm": "cadence", "划频": "cadence",
    "turn": "turn", "turn_flag": "turn", "turn_marker": "turn", "has_turn": "turn",
    "转身标记": "turn", "转身": "turn",
}


class FieldLoadError(Exception):
    """装载阶段出现 E_FIELD 错误。"""

    def __init__(self, report: dict[str, Any]):
        self.report = report
        codes = "; ".join(
            f"{e['code']} clip={e['clip_id']} field={e['field']}" for e in report.get("errors", [])
        )
        super().__init__(f"E_FIELD: {codes}")


def load_raw_document(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    doc = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(doc, list):
        doc = {"clips": doc}
    if not isinstance(doc, dict) or "clips" not in doc:
        raise ValueError(f"元数据文件缺少 clips 数组: {path}")
    return doc


def _as_missing_declarations(record: dict[str, Any]) -> set[str]:
    declared: set[str] = set()
    for key in MISSING_MARKER_KEYS:
        if key not in record:
            continue
        value = record[key]
        if value is None:
            continue
        if isinstance(value, str):
            tokens = [t for t in str(value).replace("，", ",").replace("；", ",").split(",") if t.strip()]
        elif isinstance(value, (list, tuple)):
            tokens = [str(t) for t in value]
        else:
            tokens = [str(value)]
        for token in tokens:
            internal = MISSING_FIELD_ALIASES.get(token.strip()) or MISSING_FIELD_ALIASES.get(alias_key(token))
            if internal:
                declared.add(internal)
    return declared


def _parse_split_structure(raw_split: Any) -> tuple[dict[str, float], list[dict[str, Any]], Optional[str]]:
    """把多种分段计时形态归一为 {segment_key: seconds}，并返回逐段痕迹与致命错误。"""
    values: dict[str, float] = {}
    traces: list[dict[str, Any]] = []
    fatal: Optional[dict[str, Any]] = None

    def consume(seg_raw: Any, time_raw: Any, location: str) -> None:
        nonlocal fatal
        seg_key = canonical_segment(seg_raw) if seg_raw is not None else f"SEG{len(values) + 1}"
        seconds = parse_seconds(time_raw)
        if seconds is None:
            fatal = {"field": "split_times", "reason": "unparseable_split_time",
                     "raw_segment": seg_raw, "raw_value": time_raw, "location": location}
            return
        if seconds < 0:
            fatal = {"field": "split_times", "reason": "negative_timing",
                     "raw_segment": seg_raw, "raw_value": time_raw, "normalized_seconds": seconds,
                     "location": location}
            return
        values[seg_key] = round(seconds, 3)
        traces.append({
            "field": "split", "segment": seg_key, "raw_segment": seg_raw,
            "raw_value": time_raw, "to": round(seconds, 3),
            "rule": f"parse_seconds+canonical_segment({seg_raw!r}->{seg_key})",
        })

    if isinstance(raw_split, dict):
        for seg_raw, time_raw in raw_split.items():
            if time_raw is None or norm_text(time_raw) in {"", "缺失", "未知", "NA", "N/A"}:
                traces.append({"field": "split", "segment": canonical_segment(seg_raw),
                               "raw_segment": seg_raw, "raw_value": time_raw, "to": None,
                               "rule": "missing_segment_value"})
                continue
            consume(seg_raw, time_raw, f"split_times[{seg_raw!r}]")
    elif isinstance(raw_split, list):
        for index, item in enumerate(raw_split):
            if isinstance(item, dict):
                seg_raw = next(
                    (item[k] for k in ("seg", "segment", "label", "name", "区间", "分段", "segment_label")
                     if k in item),
                    f"S{index + 1}",
                )
                time_raw = next(
                    (item[k] for k in ("time_s", "seconds", "time", "sec", "seconds_s", "计时", "时间", "value")
                     if k in item),
                    None,
                )
                if time_raw is None or norm_text(time_raw) in {"", "缺失", "未知", "NA", "N/A"}:
                    traces.append({"field": "split", "segment": canonical_segment(seg_raw),
                                   "raw_segment": seg_raw, "raw_value": time_raw, "to": None,
                                   "rule": "missing_segment_value"})
                    continue
                consume(seg_raw, time_raw, f"splits[{index}]")
            elif isinstance(item, (int, float, str)):
                consume(f"S{index + 1}", item, f"splits[{index}]")
    elif isinstance(raw_split, (int, float, str)):
        consume("S1", raw_split, "split")
    return values, traces, fatal


def normalize_clip(record: dict[str, Any], index: int, source_file: str) -> dict[str, Any]:
    clip_id = str(record.get("clip_id") or record.get("id") or f"CLIP_INDEX_{index + 1:03d}")
    sources: dict[str, Any] = {}
    traces: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    declared_missing = _as_missing_declarations(record)

    def source_entry(field: str) -> tuple[Optional[str], Any]:
        key = find_source_key(record, field)
        return key, (record[key] if key is not None else None)

    # --- 泳姿 ---
    stroke_key, stroke_raw = source_entry("stroke")
    sources["stroke"] = {
        "raw_key": stroke_key,
        "raw_path": f"clips[{index}].{stroke_key}" if stroke_key else None,
        "present": stroke_key is not None and stroke_raw is not None and norm_text(stroke_raw) != "",
        "source_file": source_file,
    }
    stroke_canonical: Optional[str] = None
    stroke_is_missing_token = stroke_raw is None or norm_text(stroke_raw) in {"", "缺失", "未知", "NA", "N/A"}
    if "stroke" in declared_missing or (stroke_key is not None and stroke_is_missing_token):
        missing.append({"field": "stroke", "reason": "declared_missing_marker" if "stroke" in declared_missing
                        else "null_or_blank_value", "raw_key": stroke_key})
    elif stroke_key is None:
        missing.append({"field": "stroke", "reason": "key_absent", "raw_key": None})
    else:
        stroke_canonical = normalize_stroke(stroke_raw)
        if stroke_canonical is None:
            errors.append({
                "code": "E_FIELD", "clip_id": clip_id, "field": "stroke_label",
                "raw_key": stroke_key, "raw_value": stroke_raw,
                "reason": "unrecognized_stroke_label",
                "message": f"片段 {clip_id} 的泳姿标签 {stroke_raw!r} 无法识别",
            })
        else:
            traces.append({
                "field": "stroke", "raw_key": stroke_key, "raw_value": stroke_raw,
                "from": norm_text(stroke_raw), "to": stroke_canonical,
                "to_zh": stroke_display(stroke_canonical),
                "rule": f"alias_map[{alias_key(stroke_raw)!r}]->{stroke_canonical}",
            })

    # --- 周期 ---
    cycle_key, cycle_raw = source_entry("cycle")
    sources["cycle"] = {
        "raw_key": cycle_key,
        "raw_path": f"clips[{index}].{cycle_key}" if cycle_key else None,
        "present": cycle_key is not None and cycle_raw is not None and norm_text(cycle_raw) != "",
        "source_file": source_file,
    }
    cycle_value: Optional[int] = None
    if "cycle" in declared_missing or (cycle_key is not None and (cycle_raw is None or norm_text(cycle_raw) == "")):
        missing.append({"field": "cycle", "reason": "declared_missing_marker" if "cycle" in declared_missing
                        else "null_or_blank_value", "raw_key": cycle_key})
    elif cycle_key is None:
        missing.append({"field": "cycle", "reason": "key_absent", "raw_key": None})
    else:
        cycle_value = parse_cycle(cycle_raw)
        if cycle_value is None:
            errors.append({
                "code": "E_FIELD", "clip_id": clip_id, "field": "cycle_no",
                "raw_key": cycle_key, "raw_value": cycle_raw,
                "reason": "unparseable_cycle_number",
                "message": f"片段 {clip_id} 的动作周期编号 {cycle_raw!r} 无法解析",
            })
        else:
            traces.append({
                "field": "cycle", "raw_key": cycle_key, "raw_value": cycle_raw,
                "from": norm_text(cycle_raw), "to": cycle_value,
                "rule": "parse_cycle_phrase",
            })

    # --- 分段计时 ---
    split_key, split_raw = source_entry("split")
    sources["split"] = {
        "raw_key": split_key,
        "raw_path": f"clips[{index}].{split_key}" if split_key else None,
        "present": split_key is not None and split_raw is not None,
        "source_file": source_file,
    }
    splits: dict[str, float] = {}
    if "split" in declared_missing or split_key is None or split_raw is None or split_raw == {} or split_raw == []:
        reason = "declared_missing_marker" if "split" in declared_missing else (
            "key_absent" if split_key is None else "empty_split_measurements")
        missing.append({"field": "split", "reason": reason, "raw_key": split_key})
    else:
        splits, split_traces, split_fatal = _parse_split_structure(split_raw)
        traces.extend(split_traces)
        if split_fatal is not None:
            errors.append({"code": "E_FIELD", "clip_id": clip_id, **split_fatal,
                           "message": f"片段 {clip_id} 的分段计时存在非法值: {split_fatal['reason']}"})
        if not splits and not split_fatal:
            missing.append({"field": "split", "reason": "no_measured_intervals", "raw_key": split_key})

    # --- 划频 ---
    cadence_key, cadence_raw = source_entry("cadence")
    sources["cadence"] = {
        "raw_key": cadence_key,
        "raw_path": f"clips[{index}].{cadence_key}" if cadence_key else None,
        "present": cadence_key is not None and cadence_raw is not None and norm_text(cadence_raw) != "",
        "source_file": source_file,
    }
    cadence_value: Optional[float] = None
    cadence_missing_token = cadence_raw is None or norm_text(cadence_raw) in {"", "缺失", "未知", "NA", "N/A"}
    if "cadence" in declared_missing or (cadence_key is not None and cadence_missing_token):
        missing.append({"field": "cadence", "reason": "declared_missing_marker" if "cadence" in declared_missing
                        else "null_or_missing_token", "raw_key": cadence_key})
    elif cadence_key is None:
        missing.append({"field": "cadence", "reason": "key_absent", "raw_key": None})
    else:
        cadence_value = parse_rate(cadence_raw)
        if cadence_value is None:
            missing.append({"field": "cadence", "reason": "unparseable_rate_as_missing",
                            "raw_key": cadence_key, "raw_value": cadence_raw})
        elif cadence_value < 0:
            errors.append({
                "code": "E_FIELD", "clip_id": clip_id, "field": "stroke_rate",
                "raw_key": cadence_key, "raw_value": cadence_raw,
                "reason": "negative_rate", "normalized_value": cadence_value,
                "message": f"片段 {clip_id} 的划频为负数 {cadence_value}",
            })
        else:
            traces.append({
                "field": "cadence", "raw_key": cadence_key, "raw_value": cadence_raw,
                "from": norm_text(cadence_raw), "to": round(cadence_value, 3),
                "rule": "parse_rate_spm",
            })

    # --- 转身标记 ---
    turn_key, turn_raw = source_entry("turn")
    sources["turn"] = {
        "raw_key": turn_key,
        "raw_path": f"clips[{index}].{turn_key}" if turn_key else None,
        "present": turn_key is not None and turn_raw is not None and norm_text(turn_raw) != "",
        "source_file": source_file,
    }
    turn_value: Optional[bool] = None
    if "turn" in declared_missing:
        turn_value = None
        missing.append({"field": "turn", "reason": "declared_missing_marker", "raw_key": turn_key})
    elif turn_key is None:
        missing.append({"field": "turn", "reason": "key_absent", "raw_key": None})
    else:
        turn_value, rule = parse_turn_marker(turn_raw)
        if turn_value is None:
            missing.append({"field": "turn", "reason": "unrecognized_or_blank_turn_marker",
                            "raw_key": turn_key, "raw_value": turn_raw, "rule": rule})
        else:
            traces.append({
                "field": "turn", "raw_key": turn_key, "raw_value": turn_raw,
                "from": norm_text(turn_raw), "to": turn_value, "rule": rule,
            })

    record = {
        "clip_id": clip_id,
        "raw_index": index,
        "stroke": stroke_canonical,
        "stroke_zh": stroke_display(stroke_canonical),
        "cycle": cycle_value,
        "splits": splits,
        "cadence": cadence_value,
        "turn": turn_value,
        "missing_fields": sorted({m["field"] for m in missing}),
    }
    return {
        "clip_id": clip_id,
        "raw_index": index,
        "sources": sources,
        "traces": traces,
        "missing": missing,
        "issues": errors,
        "normalized": record,
    }


def normalize_document(doc: dict[str, Any], source_name: str = "swim_clips.json") -> dict[str, Any]:
    raw_clips = doc.get("clips", []) if isinstance(doc, dict) else []
    clip_reports = [normalize_clip(record, index, source_name)
                    for index, record in enumerate(raw_clips)]
    errors: list[dict[str, Any]] = []
    for report in clip_reports:
        errors.extend(report["issues"])

    coverage = {
        "stroke": sum(1 for r in clip_reports if r["normalized"]["stroke"] is not None),
        "cycle": sum(1 for r in clip_reports if r["normalized"]["cycle"] is not None),
        "split_any": sum(1 for r in clip_reports if r["normalized"]["splits"]),
        "cadence": sum(1 for r in clip_reports if r["normalized"]["cadence"] is not None),
        "turn": sum(1 for r in clip_reports if r["normalized"]["turn"] is not None),
    }
    segment_coverage: dict[str, int] = {}
    for report in clip_reports:
        for seg in report["normalized"]["splits"]:
            segment_coverage[seg] = segment_coverage.get(seg, 0) + 1
    coverage["split_segments"] = dict(sorted(segment_coverage.items()))
    total = len(clip_reports)
    coverage["total_clips"] = total
    coverage["ratios"] = {
        key: (round(coverage[key] / total, 6) if total and isinstance(coverage[key], int) else None)
        for key in ("stroke", "cycle", "split_any", "cadence", "turn")
    }
    return {
        "source_file": source_name,
        "seed": doc.get("seed") if isinstance(doc, dict) else None,
        "clip_count": total,
        "accepted_count": total - len({e["clip_id"] for e in errors}),
        "error_count": len(errors),
        "status": "E_FIELD" if errors else "ok",
        "errors": errors,
        "field_coverage": coverage,
        "clips": clip_reports,
        "records": [r["normalized"] for r in clip_reports],
    }


def normalize_file(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    doc = load_raw_document(path)
    return normalize_document(doc, source_name=path.name)


def error_envelope(report: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": "E_FIELD",
            "message": "片段元数据归一失败，存在无法识别标签或非法计时",
            "error_count": report["error_count"],
            "errors": report["errors"],
        },
    }
