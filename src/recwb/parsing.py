"""三类输入的解析与逐条校验。

校验内容：
- 技能点标识在资源目录标注与练习记录之间的一致性（以 skill_registry 为准）
- 步骤标识归属校验
- 时间戳可解析性与样本边界
- 同一主体（学员）在文件顺序中的时间倒序
- 曝光引用资源是否存在于目录

任何不通过的记录都进入隔离清单并附带业务错误码，不参与后续计算。
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .errors import make_quarantine
from .timeutil import parse_ts

PRACTICE_FIELDS = [
    "record_id", "student_id", "skill_id", "timestamp",
    "completed_steps", "missing_steps", "duration_min",
    "instructor_id", "workstation",
]
RESOURCE_FIELDS = [
    "resource_id", "title", "resource_type", "difficulty", "duration_min",
    "skill_tags", "skill_weights", "covers_steps", "quality_score",
]
EXPOSURE_FIELDS = [
    "event_id", "resource_id", "student_id", "timestamp",
    "event_type", "watch_seconds",
]


def read_csv_dicts(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        return [dict(row) for row in csv.DictReader(handle)]


def load_registry(data_dir: str | Path) -> dict[str, Any]:
    path = Path(data_dir) / "skill_registry.json"
    if not path.exists():
        raise FileNotFoundError(f"缺少技能注册表: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def load_json_optional(data_dir: str | Path, name: str) -> dict[str, Any] | None:
    path = Path(data_dir) / name
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _split_ids(value: Any) -> list[str]:
    if value is None:
        return []
    return [item.strip() for item in str(value).split(";") if item.strip()]


def validate_dataset(data_dir: str | Path, config: Any) -> dict[str, Any]:
    """解析并校验整个样本目录，返回有效数据与隔离清单。"""
    data_path = Path(data_dir)
    registry = load_registry(data_path)
    meta = load_json_optional(data_path, "dataset_meta.json") or {}

    skills: list[dict[str, Any]] = registry["skills"]
    skill_ids = {skill["skill_id"] for skill in skills}
    skill_steps: dict[str, set[str]] = {
        skill["skill_id"]: {step["step_id"] for step in skill["steps"]}
        for skill in skills
    }
    step_owners: dict[str, set[str]] = {}
    for skill in skills:
        for step in skill["steps"]:
            step_owners.setdefault(step["step_id"], set()).add(skill["skill_id"])

    window_start = parse_ts(meta.get("window_start") or registry.get("window_start") or config.window_start)
    window_end = parse_ts(meta.get("window_end") or registry.get("window_end") or config.window_end)

    quarantine: list[dict[str, Any]] = []
    file_stats: dict[str, dict[str, int]] = {}

    # ---- 资源目录先行解析（曝光校验依赖资源集合） -----------------------
    resource_rows = read_csv_dicts(data_path / "resource_catalog.csv")
    resources: list[dict[str, Any]] = []
    seen_resource_ids: set[str] = set()
    catalog_valid = 0
    for row_number, raw in enumerate(resource_rows, start=1):
        rid = (raw.get("resource_id") or "").strip()
        source = "resource_catalog.csv"
        if not rid or not (raw.get("title") or "").strip() or not (raw.get("skill_tags") or "").strip():
            quarantine.append(make_quarantine(
                "E1001", source, row_number, raw, "resource_id/title/skill_tags 缺失", rid))
            continue
        if rid in seen_resource_ids:
            quarantine.append(make_quarantine(
                "E1001", source, row_number, raw, f"资源ID重复: {rid}", rid))
            continue
        try:
            difficulty = float((raw.get("difficulty") or "0").strip())
            quality = float((raw.get("quality_score") or "0").strip())
        except ValueError:
            quarantine.append(make_quarantine(
                "E1001", source, row_number, raw, "difficulty/quality_score 不是数值", rid))
            continue
        tags = _split_ids(raw.get("skill_tags"))
        weights = _split_ids(raw.get("skill_weights"))
        links: dict[str, float] = {}
        unknown_skill: str | None = None
        for index, tag in enumerate(tags):
            if tag not in skill_ids:
                unknown_skill = tag
                break
            try:
                strength = float(weights[index]) if index < len(weights) else 1.0
            except ValueError:
                strength = 1.0
            links[tag] = min(1.0, max(0.0, strength))
        if unknown_skill is not None:
            quarantine.append(make_quarantine(
                "E2001", source, row_number, raw,
                f"资源标注了技能注册表中不存在的技能点: {unknown_skill}", rid))
            continue
        covers = _split_ids(raw.get("covers_steps"))
        unknown_step = next(
            (step for step in covers
             if step not in step_owners or not (step_owners[step] & set(tags))),
            None,
        )
        if unknown_step is not None:
            quarantine.append(make_quarantine(
                "E2002", source, row_number, raw,
                f"资源覆盖步骤 {unknown_step} 不属于其标注的技能点 {tags}", rid))
            continue
        seen_resource_ids.add(rid)
        resources.append({
            "resource_id": rid,
            "title": (raw.get("title") or "").strip(),
            "resource_type": (raw.get("resource_type") or "unknown").strip(),
            "difficulty": difficulty,
            "duration_min": int(float(raw.get("duration_min") or 0)),
            "quality_score": quality,
            "links": links,
            "covers_steps": covers,
            "raw": raw,
        })
        catalog_valid += 1
    file_stats["resource_catalog.csv"] = {"rows": len(resource_rows), "valid": catalog_valid}
    resource_ids = set(seen_resource_ids)

    # ---- 练习记录 -------------------------------------------------------
    practice_rows_raw = read_csv_dicts(data_path / "practice_records.csv")
    practices: list[dict[str, Any]] = []
    practice_valid = 0
    last_practice_ts: dict[str, datetime] = {}
    for row_number, raw in enumerate(practice_rows_raw, start=1):
        source = "practice_records.csv"
        record_id = (raw.get("record_id") or "").strip() or f"PR-ROW-{row_number:06d}"
        student_id = (raw.get("student_id") or "").strip()
        skill_id = (raw.get("skill_id") or "").strip()
        ts_text = (raw.get("timestamp") or "").strip()
        if not student_id or not skill_id or not ts_text:
            quarantine.append(make_quarantine(
                "E1001", source, row_number, raw, "student_id/skill_id/timestamp 缺失", record_id))
            continue
        try:
            ts = parse_ts(ts_text)
        except ValueError:
            quarantine.append(make_quarantine(
                "E1002", source, row_number, raw, f"时间戳无法解析: {ts_text}", record_id))
            continue
        if ts < window_start or ts > window_end:
            quarantine.append(make_quarantine(
                "E1003", source, row_number, raw,
                f"时间戳 {ts_text} 超出边界 [{window_start.isoformat()}, {window_end.isoformat()}]",
                record_id))
            continue
        if skill_id not in skill_ids:
            quarantine.append(make_quarantine(
                "E2001", source, row_number, raw,
                f"练习记录引用了资源标注/注册表中不存在的技能点: {skill_id}", record_id))
            continue
        completed = _split_ids(raw.get("completed_steps"))
        missing = _split_ids(raw.get("missing_steps"))
        bad_step = next(
            (step for step in completed + missing if step not in skill_steps[skill_id]),
            None,
        )
        if bad_step is not None:
            quarantine.append(make_quarantine(
                "E2002", source, row_number, raw,
                f"步骤 {bad_step} 不属于技能点 {skill_id}", record_id))
            continue
        previous = last_practice_ts.get(student_id)
        if previous is not None and ts < previous:
            quarantine.append(make_quarantine(
                "E1004", source, row_number, raw,
                f"同一学员文件顺序中时间倒序: {ts_text} 早于上一条 {previous.isoformat()}",
                record_id))
            continue
        last_practice_ts[student_id] = ts
        try:
            duration = int(float(raw.get("duration_min") or 0))
        except ValueError:
            duration = 0
        practices.append({
            "record_id": record_id,
            "student_id": student_id,
            "skill_id": skill_id,
            "ts": ts,
            "timestamp": ts.isoformat(sep="T", timespec="seconds"),
            "completed_steps": completed,
            "missing_steps": missing,
            "duration_min": duration,
            "instructor_id": (raw.get("instructor_id") or "").strip(),
            "workstation": (raw.get("workstation") or "").strip(),
            "source_row": row_number,
        })
        practice_valid += 1
    file_stats["practice_records.csv"] = {"rows": len(practice_rows_raw), "valid": practice_valid}

    # ---- 曝光日志 -------------------------------------------------------
    exposure_rows_raw = read_csv_dicts(data_path / "exposure_logs.csv")
    exposures: list[dict[str, Any]] = []
    exposure_valid = 0
    last_exposure_ts: dict[str, datetime] = {}
    for row_number, raw in enumerate(exposure_rows_raw, start=1):
        source = "exposure_logs.csv"
        event_id = (raw.get("event_id") or "").strip() or f"EV-ROW-{row_number:06d}"
        resource_id = (raw.get("resource_id") or "").strip()
        student_id = (raw.get("student_id") or "").strip()
        ts_text = (raw.get("timestamp") or "").strip()
        if not resource_id or not student_id or not ts_text:
            quarantine.append(make_quarantine(
                "E1001", source, row_number, raw, "resource_id/student_id/timestamp 缺失", event_id))
            continue
        try:
            ts = parse_ts(ts_text)
        except ValueError:
            quarantine.append(make_quarantine(
                "E1002", source, row_number, raw, f"时间戳无法解析: {ts_text}", event_id))
            continue
        if ts < window_start or ts > window_end:
            quarantine.append(make_quarantine(
                "E1003", source, row_number, raw,
                f"时间戳 {ts_text} 超出边界 [{window_start.isoformat()}, {window_end.isoformat()}]",
                event_id))
            continue
        if resource_id not in resource_ids:
            quarantine.append(make_quarantine(
                "E2003", source, row_number, raw,
                f"曝光引用了资源目录中不存在的资源: {resource_id}", event_id))
            continue
        previous = last_exposure_ts.get(student_id)
        if previous is not None and ts < previous:
            quarantine.append(make_quarantine(
                "E1004", source, row_number, raw,
                f"同一学员文件顺序中时间倒序: {ts_text} 早于上一条 {previous.isoformat()}",
                event_id))
            continue
        last_exposure_ts[student_id] = ts
        try:
            watch = int(float(raw.get("watch_seconds") or 0))
        except ValueError:
            watch = 0
        exposures.append({
            "event_id": event_id,
            "resource_id": resource_id,
            "student_id": student_id,
            "ts": ts,
            "timestamp": ts.isoformat(sep="T", timespec="seconds"),
            "event_type": (raw.get("event_type") or "view").strip(),
            "watch_seconds": watch,
            "source_row": row_number,
        })
        exposure_valid += 1
    file_stats["exposure_logs.csv"] = {"rows": len(exposure_rows_raw), "valid": exposure_valid}

    by_code: dict[str, int] = {}
    for entry in quarantine:
        by_code[entry["code"]] = by_code.get(entry["code"], 0) + 1

    report = {
        "data_dir": str(data_path.resolve()),
        "window_start": window_start.isoformat(timespec="seconds"),
        "window_end": window_end.isoformat(timespec="seconds"),
        "files": file_stats,
        "quarantine_total": len(quarantine),
        "quarantine_by_code": dict(sorted(by_code.items())),
        "valid_counts": {
            "skills": len(skills),
            "resources": len(resources),
            "practices": len(practices),
            "exposures": len(exposures),
        },
    }
    return {
        "registry": registry,
        "meta": meta,
        "skills": skills,
        "skill_ids": skill_ids,
        "skill_steps": skill_steps,
        "step_owners": step_owners,
        "resources": resources,
        "resource_by_id": {r["resource_id"]: r for r in resources},
        "practices": practices,
        "exposures": exposures,
        "quarantine": quarantine,
        "report": report,
        "window_start": window_start,
        "window_end": window_end,
    }
