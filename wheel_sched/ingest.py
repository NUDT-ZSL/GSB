"""输入读取与优化输入表构建。

读取 data/ 下：
- wheel_profiles.csv      轮对轮廓测量；
- maintenance_descriptions.jsonl  检修描述（含 current/history 记录）；
- mileage_curve.csv       运行里程曲线；
- resources.json          窗口、工位、人员时段资质、目录与成本参数。

输出每个轮对的优化输入行；缺失严重程度或里程矛盾的轮对/记录进入隔离清单，
不进入优化作业集合，但仍出现在输入表与违规清单中，绝不静默丢弃。
"""
from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, field
from typing import Any, Optional

from .extract import DefectEvent, extract_records
from .model import ResourceModel, WheelJob, load_resource_model

MILEAGE_TOLERANCE_KM = 2000


@dataclass
class QuarantineRow:
    record_id: str
    wheel_id: str
    reason_code: str
    reason_detail: str
    raw_text: str
    extracted: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "wheel_id": self.wheel_id,
            "reason_code": self.reason_code,
            "reason_detail": self.reason_detail,
            "raw_text": self.raw_text,
            "extracted_json": json.dumps(self.extracted, ensure_ascii=False),
        }


@dataclass
class WheelInputRow:
    wheel_id: str
    record_ids: list[str]
    primary_type: Optional[str]
    type_label: Optional[str]
    severity: Optional[int]
    severity_coef: Optional[float]
    defect_types: tuple[str, ...]
    duration_min: Optional[int]
    duration_source: str
    profile: dict[str, Optional[float]]
    profile_alert: bool
    curve_max_mileage: Optional[int]
    measure_mileage: Optional[int]
    anomaly_codes: list[str]
    anomaly_detail: list[str]
    status: str  # ready / quarantined
    current_event_count: int
    history_event_count: int
    raw_texts: list[str]

    def to_input_dict(self, res: ResourceModel) -> dict[str, Any]:
        return {
            "wheel_id": self.wheel_id,
            "record_ids": ";".join(self.record_ids),
            "primary_defect_type": self.primary_type or "",
            "primary_defect_label": self.type_label or "",
            "severity_level": self.severity if self.severity is not None else "",
            "severity_coef": self.severity_coef if self.severity_coef is not None else "",
            "defect_types": ";".join(self.defect_types),
            "duration_min": self.duration_min if self.duration_min is not None else "",
            "duration_source": self.duration_source,
            "rim_thickness_mm": self.profile.get("rim_thickness_mm", ""),
            "tread_wear_mm": self.profile.get("tread_wear_mm", ""),
            "diameter_diff_mm": self.profile.get("diameter_diff_mm", ""),
            "flat_depth_mm": self.profile.get("flat_depth_mm", ""),
            "profile_alert": int(self.profile_alert),
            "curve_max_mileage_km": self.curve_max_mileage if self.curve_max_mileage is not None else "",
            "measure_mileage_km": self.measure_mileage if self.measure_mileage is not None else "",
            "current_event_count": self.current_event_count,
            "history_event_count": self.history_event_count,
            "anomaly_codes": ";".join(self.anomaly_codes),
            "anomaly_detail": " | ".join(self.anomaly_detail),
            "status": self.status,
        }


def read_csv_dicts(path: str) -> list[dict[str, str]]:
    with open(path, "r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def load_jsonl(path: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    with open(path, "r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"JSONL 第 {line_no} 行解析失败: {exc}") from exc
    return records


def load_json(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_profiles(path: str) -> dict[str, dict[str, Any]]:
    profiles: dict[str, dict[str, Any]] = {}
    for row in read_csv_dicts(path):
        wid = row.get("wheel_id", "").strip()
        if not wid:
            continue
        parsed: dict[str, Any] = {"raw": row}
        for key in (
            "rim_thickness_mm",
            "tread_wear_mm",
            "diameter_left_mm",
            "diameter_right_mm",
            "diameter_diff_mm",
            "flat_depth_mm",
            "measure_mileage_km",
        ):
            value = (row.get(key) or "").strip()
            parsed[key] = float(value) if value else None
        parsed["measured_at"] = (row.get("measured_at") or "").strip()
        parsed["remark"] = (row.get("remark") or "").strip()
        profiles[wid] = parsed
    return profiles


def load_mileage_curve(path: str) -> dict[str, list[dict[str, Any]]]:
    curve: dict[str, list[dict[str, Any]]] = {}
    for row in read_csv_dicts(path):
        wid = row.get("wheel_id", "").strip()
        if not wid:
            continue
        km_raw = (row.get("cumulative_mileage_km") or row.get("mileage_km") or "").strip()
        curve.setdefault(wid, []).append(
            {
                "date": (row.get("date") or "").strip(),
                "km": int(float(km_raw)) if km_raw else None,
            }
        )
    for points in curve.values():
        points.sort(key=lambda p: (p["date"], p["km"] or 0))
    return curve


def _profile_with_limits(profile: Optional[dict[str, Any]], catalog: dict[str, Any]) -> tuple[dict[str, Optional[float]], bool]:
    """把轮廓测量值与目录阈值组装为带限度键的 profile，并给出告警标志。"""
    out: dict[str, Optional[float]] = {}
    alert = False
    if not profile:
        return out, alert
    metric_map = {
        "rim_wear": ("rim_thickness_mm", "limit_rim_thickness_mm", "warn_rim_thickness_mm", "below"),
        "tread_wear": ("tread_wear_mm", "limit_tread_wear_mm", "warn_tread_wear_mm", "above"),
        "diameter_diff": ("diameter_diff_mm", "limit_diameter_diff_mm", "warn_diameter_diff_mm", "above"),
        "tread_flat": ("flat_depth_mm", "limit_flat_depth_mm", "warn_flat_depth_mm", "above"),
    }
    for type_id, (metric, limit_key, warn_key, direction) in metric_map.items():
        spec = catalog.get(type_id, {}) or {}
        value = profile.get(metric)
        out[metric] = value
        limit_value = spec.get(limit_key)
        warn_value = spec.get(warn_key)
        if limit_value is not None:
            out[limit_key] = float(limit_value)
        if value is None:
            continue
        if warn_value is not None:
            if direction == "below" and value <= float(warn_value):
                alert = True
            if direction == "above" and value >= float(warn_value):
                alert = True
        if limit_value is not None:
            if direction == "below" and value <= float(limit_value):
                alert = True
            if direction == "above" and value >= float(limit_value):
                alert = True
    out["measure_mileage_km"] = profile.get("measure_mileage_km")
    return out, alert


def _duration_for_job(
    current_records: list[dict[str, Any]],
    primary_type: str,
    severity: int,
    extra_types: int,
    res: ResourceModel,
) -> tuple[int, str]:
    explicit = 0
    has_explicit = False
    for record in current_records:
        value = record.get("duration_min")
        if value is not None:
            explicit += int(value)
            has_explicit = True
    if has_explicit:
        return explicit, "description_duration_min"
    base = int((res.catalog.get(primary_type, {}) or {}).get("repair_duration_min", 60))
    formula = base + 10 * max(0, severity - 1) + 15 * max(0, extra_types)
    return formula, "catalog_formula"


def build_wheel_inputs(
    records: list[dict[str, Any]],
    events: list[DefectEvent],
    profiles: dict[str, dict[str, Any]],
    curve: dict[str, list[dict[str, Any]]],
    res: ResourceModel,
) -> tuple[list[WheelInputRow], list[QuarantineRow], dict[str, WheelJob]]:
    """聚合到轮对粒度，执行异常隔离并构建就绪作业。"""
    records_by_id = {str(r.get("record_id")): r for r in records}
    wheel_ids = sorted(
        {str(r.get("wheel_id")) for r in records if r.get("wheel_id")}
        | set(profiles.keys())
        | set(curve.keys())
    )

    events_by_wheel: dict[str, list[DefectEvent]] = {}
    for event in events:
        events_by_wheel.setdefault(event.wheel_id, []).append(event)

    input_rows: list[WheelInputRow] = []
    quarantine: list[QuarantineRow] = []
    jobs: dict[str, WheelJob] = {}

    for wid in wheel_ids:
        wheel_events = events_by_wheel.get(wid, [])
        current_events = [e for e in wheel_events if e.phase == "current"]
        history_events = [e for e in wheel_events if e.phase == "history"]
        current_record_ids = sorted({str(r.get("record_id")) for r in records if str(r.get("wheel_id")) == wid and str(r.get("phase", "current")) == "current"})
        # 一条记录可能含多个事件，工时按记录去重后累加，避免重复计算。
        current_records = [
            records_by_id[rid] for rid in current_record_ids if rid in records_by_id
        ]
        # 若某条 current 记录没有抽出事件（纯叙述），仍纳入文本留存。
        raw_texts = [str(records_by_id[rid].get("text", "")) for rid in current_record_ids if rid in records_by_id]

        profile_raw = profiles.get(wid)
        profile, profile_alert = _profile_with_limits(profile_raw, res.catalog)
        curve_points = curve.get(wid, [])
        curve_max = max((p["km"] for p in curve_points if p["km"] is not None), default=None)
        measure_mileage = profile_raw.get("measure_mileage_km") if profile_raw else None

        anomaly_codes: list[str] = []
        anomaly_detail: list[str] = []

        for event in current_events:
            if event.severity is None:
                code = "missing_severity"
                detail = f"记录 {event.record_id} 的 {event.type_label} 事件缺少严重程度等级"
                if code not in anomaly_codes:
                    anomaly_codes.append(code)
                    anomaly_detail.append(detail)
                quarantine.append(
                    QuarantineRow(
                        record_id=event.record_id,
                        wheel_id=wid,
                        reason_code=code,
                        reason_detail=detail,
                        raw_text=event.snippet,
                        extracted=[event.to_dict()],
                    )
                )
            if event.mileage_km is None:
                code = "missing_mileage"
                detail = f"记录 {event.record_id} 的 {event.type_label} 事件缺少发生里程"
                if code not in anomaly_codes:
                    anomaly_codes.append(code)
                    anomaly_detail.append(detail)
                quarantine.append(
                    QuarantineRow(
                        record_id=event.record_id,
                        wheel_id=wid,
                        reason_code=code,
                        reason_detail=detail,
                        raw_text=event.snippet,
                        extracted=[event.to_dict()],
                    )
                )
            if event.mileage_km is not None and curve_max is not None:
                if event.mileage_km > curve_max + MILEAGE_TOLERANCE_KM:
                    code = "mileage_contradiction"
                    detail = (
                        f"记录 {event.record_id} 的 {event.type_label} 发生里程 "
                        f"{event.mileage_km} km 超出里程曲线最大累计 {curve_max} km"
                        f"（容差 {MILEAGE_TOLERANCE_KM} km）"
                    )
                    if code not in anomaly_codes:
                        anomaly_codes.append(code)
                        anomaly_detail.append(detail)
                    quarantine.append(
                        QuarantineRow(
                            record_id=event.record_id,
                            wheel_id=wid,
                            reason_code=code,
                            reason_detail=detail,
                            raw_text=event.snippet,
                            extracted=[event.to_dict()],
                        )
                    )

        if not current_events:
            anomaly_codes.append("no_current_defect_event")
            anomaly_detail.append("当前检修描述未抽取到任何缺陷事件")

        # 主缺陷选择：严重程度最高，次之轮廓超限幅度，再次里程。
        valid_current = [e for e in current_events if e.severity is not None]
        primary: Optional[DefectEvent] = None
        if valid_current:
            def deviation(event: DefectEvent) -> float:
                metric_spec = {
                    "rim_wear": ("rim_thickness_mm", "below"),
                    "tread_wear": ("tread_wear_mm", "above"),
                    "diameter_diff": ("diameter_diff_mm", "above"),
                    "tread_flat": ("flat_depth_mm", "above"),
                }.get(event.defect_type)
                if not metric_spec or not profile_raw:
                    return 0.0
                metric, direction = metric_spec
                value = profile_raw.get(metric)
                if value is None:
                    return 0.0
                spec = res.catalog.get(event.defect_type, {}) or {}
                if direction == "below":
                    limit = spec.get("limit_rim_thickness_mm")
                    return max(0.0, float(limit or 0) - float(value)) if limit else 0.0
                limit_key = {
                    "tread_wear": "limit_tread_wear_mm",
                    "diameter_diff": "limit_diameter_diff_mm",
                    "tread_flat": "limit_flat_depth_mm",
                }[event.defect_type]
                limit = spec.get(limit_key)
                return max(0.0, float(value) - float(limit)) if limit else 0.0

            primary = max(
                valid_current,
                key=lambda e: (int(e.severity), deviation(e), e.mileage_km or 0),
            )

        severity = int(primary.severity) if primary and primary.severity is not None else None
        severity_coef = float(res.severity_weights.get(severity, 1.0)) if severity is not None else None
        defect_types = tuple(
            dict.fromkeys(e.defect_type for e in valid_current)
        ) or tuple(dict.fromkeys(e.defect_type for e in current_events))

        duration_min: Optional[int] = None
        duration_source = ""
        if primary is not None and severity is not None:
            duration_min, duration_source = _duration_for_job(
                current_records,
                primary.defect_type,
                severity,
                max(0, len(defect_types) - 1),
                res,
            )

        status = "quarantined" if anomaly_codes else "ready"
        row = WheelInputRow(
            wheel_id=wid,
            record_ids=current_record_ids,
            primary_type=primary.defect_type if primary else None,
            type_label=primary.type_label if primary else None,
            severity=severity,
            severity_coef=severity_coef,
            defect_types=defect_types,
            duration_min=duration_min,
            duration_source=duration_source,
            profile=profile,
            profile_alert=profile_alert,
            curve_max_mileage=curve_max,
            measure_mileage=float(measure_mileage) if measure_mileage is not None else None,
            anomaly_codes=anomaly_codes,
            anomaly_detail=anomaly_detail,
            status=status,
            current_event_count=len(current_events),
            history_event_count=len(history_events),
            raw_texts=raw_texts,
        )
        input_rows.append(row)

        if status == "ready" and primary is not None and duration_min is not None:
            jobs[wid] = WheelJob(
                wheel_id=wid,
                record_id=primary.record_id,
                defect_types=defect_types,
                primary_type=primary.defect_type,
                severity=severity or 1,
                severity_coef=severity_coef or 1.0,
                duration_min=duration_min,
                evolution_rate=0.0,
                evolution_weight=1.0,
                confidence="high",
                priority_weight=(severity_coef or 1.0),
                profile=profile,
                profile_alert=profile_alert,
                curve_max_mileage=curve_max,
            )

    input_rows.sort(key=lambda r: r.wheel_id)
    quarantine.sort(key=lambda q: (q.wheel_id, q.reason_code, q.record_id))
    return input_rows, quarantine, jobs


def load_dataset(data_dir: str) -> dict[str, Any]:
    """加载一个数据目录的全部原始输入。"""
    profiles_path = os.path.join(data_dir, "wheel_profiles.csv")
    desc_path = os.path.join(data_dir, "maintenance_descriptions.jsonl")
    curve_path = os.path.join(data_dir, "mileage_curve.csv")
    resources_path = os.path.join(data_dir, "resources.json")

    records = load_jsonl(desc_path)
    events = extract_records(records)
    resources_dict = load_json(resources_path)
    res = load_resource_model(resources_dict)
    profiles = load_profiles(profiles_path) if os.path.exists(profiles_path) else {}
    curve = load_mileage_curve(curve_path) if os.path.exists(curve_path) else {}
    ground_truth_path = os.path.join(data_dir, "extraction_ground_truth.json")
    ground_truth = load_json(ground_truth_path) if os.path.exists(ground_truth_path) else None
    return {
        "data_dir": data_dir,
        "records": records,
        "events": events,
        "resources_dict": resources_dict,
        "res": res,
        "profiles": profiles,
        "curve": curve,
        "ground_truth": ground_truth,
    }
