#!/usr/bin/env python3
"""人工构造验收数据（确定性生成，无随机数据）。

生成：
- data/            主实例：15 只轮对、3 工位、6 名人员，含历史记录、
                    缺失严重程度/里程矛盾隔离样本、无承接工位/无资质样本、
                    裂纹产能紧张导致的窗口容量违背样本；
- data/small/      小规模实例：5 只轮对、2 工位，用于穷举最优核对；
- data_v2/         资源变更场景：窗口缩短、关键人员时段收紧、新增制动盘工位，
                    用于持久化差异比较（新增/消失违背、等待时分变化）。

每条描述的事件结构与文案同源，extraction_ground_truth.json 即抽取验收标注。
运行：python tools/generate_data.py
"""
from __future__ import annotations

import csv
import json
import os
from typing import Any

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


WINDOW_DAY = "2026-12-03"
TZ = "+08:00"


def iso(hhmm: str, day: str = WINDOW_DAY) -> str:
    return f"{day}T{hhmm}:00{TZ}"


# ---------------------------------------------------------------------------
# 主实例：轮对轮廓 CSV
# ---------------------------------------------------------------------------
PROFILE_HEADER = [
    "wheel_id", "measured_at", "measure_mileage_km", "rim_thickness_mm",
    "tread_wear_mm", "diameter_left_mm", "diameter_right_mm",
    "diameter_diff_mm", "flat_depth_mm", "remark",
]

PROFILES: list[dict[str, Any]] = [
    {"wheel_id": "W01", "measured_at": "2026-11-25", "measure_mileage_km": 256000,
     "rim_thickness_mm": 25.2, "tread_wear_mm": 2.1, "diameter_left_mm": 842.0,
     "diameter_right_mm": 841.7, "diameter_diff_mm": 0.3, "flat_depth_mm": 0.0,
     "remark": "轮缘厚度低于26.0mm运用限度"},
    {"wheel_id": "W02", "measured_at": "2026-11-25", "measure_mileage_km": 210000,
     "rim_thickness_mm": 30.1, "tread_wear_mm": 6.8, "diameter_left_mm": 840.1,
     "diameter_right_mm": 839.7, "diameter_diff_mm": 0.4, "flat_depth_mm": 0.1,
     "remark": "踏面磨耗超过6.0mm限度"},
    {"wheel_id": "W03", "measured_at": "2026-11-25", "measure_mileage_km": 285000,
     "rim_thickness_mm": 28.6, "tread_wear_mm": 2.4, "diameter_left_mm": 845.0,
     "diameter_right_mm": 843.4, "diameter_diff_mm": 1.6, "flat_depth_mm": 0.0,
     "remark": "轮径差超过1.5mm限度"},
    {"wheel_id": "W04", "measured_at": "2026-11-25", "measure_mileage_km": 190000,
     "rim_thickness_mm": 29.8, "tread_wear_mm": 3.4, "diameter_left_mm": 841.2,
     "diameter_right_mm": 840.7, "diameter_diff_mm": 0.5, "flat_depth_mm": 1.2,
     "remark": "踏面擦伤深度超过0.5mm限度"},
    {"wheel_id": "W05", "measured_at": "2026-11-25", "measure_mileage_km": 238000,
     "rim_thickness_mm": 30.5, "tread_wear_mm": 2.0, "diameter_left_mm": 843.0,
     "diameter_right_mm": 842.8, "diameter_diff_mm": 0.2, "flat_depth_mm": 0.0,
     "remark": "轮辋裂纹探伤发现"},
    {"wheel_id": "W06", "measured_at": "2026-11-25", "measure_mileage_km": 218000,
     "rim_thickness_mm": 26.1, "tread_wear_mm": 5.6, "diameter_left_mm": 840.6,
     "diameter_right_mm": 840.3, "diameter_diff_mm": 0.3, "flat_depth_mm": 0.2,
     "remark": "轮缘与踏面复合磨耗"},
    {"wheel_id": "W07", "measured_at": "2026-11-25", "measure_mileage_km": 168000,
     "rim_thickness_mm": 29.2, "tread_wear_mm": 2.8, "diameter_left_mm": 840.0,
     "diameter_right_mm": 839.1, "diameter_diff_mm": 0.9, "flat_depth_mm": 0.0,
     "remark": "轮径差接近预警值"},
    {"wheel_id": "W08", "measured_at": "2026-11-25", "measure_mileage_km": 280000,
     "rim_thickness_mm": 31.0, "tread_wear_mm": 1.8, "diameter_left_mm": 844.2,
     "diameter_right_mm": 844.1, "diameter_diff_mm": 0.1, "flat_depth_mm": 0.0,
     "remark": "轮辋横向裂纹，高风险"},
    {"wheel_id": "W09", "measured_at": "2026-11-25", "measure_mileage_km": 142000,
     "rim_thickness_mm": 30.0, "tread_wear_mm": 2.2, "diameter_left_mm": 839.8,
     "diameter_right_mm": 839.6, "diameter_diff_mm": 0.2, "flat_depth_mm": 0.6,
     "remark": "踏面扁疤轻度"},
    {"wheel_id": "W10", "measured_at": "2026-11-25", "measure_mileage_km": 210000,
     "rim_thickness_mm": 29.5, "tread_wear_mm": 2.5, "diameter_left_mm": 841.5,
     "diameter_right_mm": 841.2, "diameter_diff_mm": 0.3, "flat_depth_mm": 0.0,
     "remark": "制动盘裂纹，现有工位目录不含该类型"},
    {"wheel_id": "W11", "measured_at": "2026-11-25", "measure_mileage_km": 255000,
     "rim_thickness_mm": 28.9, "tread_wear_mm": 2.3, "diameter_left_mm": 842.6,
     "diameter_right_mm": 842.2, "diameter_diff_mm": 0.4, "flat_depth_mm": 0.0,
     "remark": "车轴轴颈裂纹，缺专项资质人员"},
    {"wheel_id": "W12", "measured_at": "2026-11-25", "measure_mileage_km": 205000,
     "rim_thickness_mm": 30.2, "tread_wear_mm": 2.1, "diameter_left_mm": 840.9,
     "diameter_right_mm": 840.7, "diameter_diff_mm": 0.2, "flat_depth_mm": 0.0,
     "remark": "轮辋裂纹复检"},
    {"wheel_id": "W13", "measured_at": "2026-11-25", "measure_mileage_km": 246000,
     "rim_thickness_mm": 24.8, "tread_wear_mm": 3.0, "diameter_left_mm": 841.8,
     "diameter_right_mm": 841.3, "diameter_diff_mm": 0.5, "flat_depth_mm": 0.1,
     "remark": "描述缺严重程度等级，需人工补录"},
    {"wheel_id": "W14", "measured_at": "2026-11-25", "measure_mileage_km": 205000,
     "rim_thickness_mm": 29.0, "tread_wear_mm": 7.2, "diameter_left_mm": 840.4,
     "diameter_right_mm": 839.8, "diameter_diff_mm": 0.6, "flat_depth_mm": 0.0,
     "remark": "事件里程与里程曲线矛盾，需核对"},
    {"wheel_id": "W15", "measured_at": "2026-11-25", "measure_mileage_km": 180000,
     "rim_thickness_mm": 30.8, "tread_wear_mm": 1.9, "diameter_left_mm": 842.1,
     "diameter_right_mm": 842.0, "diameter_diff_mm": 0.1, "flat_depth_mm": 0.0,
     "remark": "轮辋轻微裂纹"},
]


# ---------------------------------------------------------------------------
# 主实例：运行里程曲线
# ---------------------------------------------------------------------------
CURVE_DATES = ["2025-03-01", "2025-09-01", "2026-03-01", "2026-09-01", "2026-11-20"]
CURVE_MILEAGE: dict[str, list[int]] = {
    "W01": [90000, 140000, 190000, 230000, 256000],
    "W02": [70000, 115000, 155000, 185000, 210000],
    "W03": [120000, 175000, 225000, 260000, 285000],
    "W04": [60000, 105000, 145000, 172000, 190000],
    "W05": [80000, 135000, 175000, 210000, 238000],
    "W06": [75000, 125000, 165000, 195000, 218000],
    "W07": [50000, 95000, 130000, 152000, 168000],
    "W08": [100000, 165000, 215000, 255000, 280000],
    "W09": [40000, 80000, 110000, 130000, 142000],
    "W10": [70000, 120000, 160000, 190000, 210000],
    "W11": [90000, 150000, 200000, 230000, 255000],
    "W12": [65000, 110000, 155000, 185000, 205000],
    "W13": [85000, 140000, 190000, 225000, 246000],
    "W14": [60000, 110000, 150000, 185000, 205000],
    "W15": [55000, 100000, 135000, 160000, 180000],
}


# ---------------------------------------------------------------------------
# 主实例：检修描述记录。每条记录含结构化 events（真值来源）与同源文案。
# event: (type, severity|None, mileage|None, clause_text)
# ---------------------------------------------------------------------------
def rec(record_id: str, wheel_id: str, date: str, phase: str, clauses: list[str],
        events: list[dict[str, Any]], duration_min: int | None = None,
        source: str = "入库检修描述") -> dict[str, Any]:
    item: dict[str, Any] = {
        "record_id": record_id,
        "wheel_id": wheel_id,
        "date": date,
        "phase": phase,
        "source": source,
        "text": "；".join(clauses) + "。",
        "events_truth": events,
    }
    if duration_min is not None:
        item["duration_min"] = duration_min
    return item


def ev(type_id: str, severity: int | None, mileage: int | None) -> dict[str, Any]:
    return {"type": type_id, "severity": severity, "mileage_km": mileage}


def build_main_records() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []

    # ---- 当前入库检测记录（current）----
    records.append(rec("D-CUR-01", "W01", "2026-11-25", "current",
        ["轮缘厚度25.2mm，低于26.0mm运用限度，轮缘磨耗缺陷，严重程度3级，发生里程248000km"],
        [ev("rim_wear", 3, 248000)], duration_min=55))
    records.append(rec("D-CUR-02", "W02", "2026-11-25", "current",
        ["踏面磨耗量6.8mm，超过6.0mm磨耗限度，严重程度2级，发生里程198000km"],
        [ev("tread_wear", 2, 198000)], duration_min=50))
    records.append(rec("D-CUR-03", "W03", "2026-11-25", "current",
        ["同一轮对左右轮径差1.6mm，超过1.5mm限度，轮径差缺陷，严重程度3级，发生里程27.15万公里"],
        [ev("diameter_diff", 3, 271500)], duration_min=60))
    records.append(rec("D-CUR-04", "W04", "2026-11-25", "current",
        ["踏面擦伤深度1.2mm，踏面擦伤缺陷，严重程度2级，发生里程176000km"],
        [ev("tread_flat", 2, 176000)], duration_min=45))
    records.append(rec("D-CUR-05", "W05", "2026-11-25", "current",
        ["轮辋裂纹长18mm，判定为3级缺陷，发生里程223000km"],
        [ev("crack", 3, 223000)], duration_min=110))
    records.append(rec("D-CUR-06", "W06", "2026-11-25", "current",
        ["轮缘厚度26.1mm，轮缘磨耗，严重程度2级，发生里程205000km",
         "踏面磨耗5.6mm，踏面磨耗缺陷，严重程度2级，发生里程205000km"],
        [ev("rim_wear", 2, 205000), ev("tread_wear", 2, 205000)], duration_min=70))
    records.append(rec("D-CUR-07", "W07", "2026-11-25", "current",
        ["轮径偏差0.9mm，未超1.2mm预警值，等级：1级，发生里程15.2万公里"],
        [ev("diameter_diff", 1, 152000)], duration_min=45))
    records.append(rec("D-CUR-08", "W08", "2026-11-25", "current",
        ["轮辋横向裂纹长32mm，裂纹扩展风险高，严重程度4级，发生里程264000km"],
        [ev("crack", 4, 264000)], duration_min=130))
    records.append(rec("D-CUR-09", "W09", "2026-11-25", "current",
        ["踏面扁疤深度0.6mm，轻度扁疤，严重程度1级，发生里程128000km"],
        [ev("tread_flat", 1, 128000)], duration_min=35))
    records.append(rec("D-CUR-10", "W10", "2026-11-25", "current",
        ["制动盘裂纹长14mm，严重程度3级，发生里程199000km"],
        [ev("brake_disc_crack", 3, 199000)], duration_min=95))
    records.append(rec("D-CUR-11", "W11", "2026-11-25", "current",
        ["车轴轴颈裂纹，严重程度3级，发生里程241000km"],
        [ev("axle_crack", 3, 241000)], duration_min=105))
    records.append(rec("D-CUR-12", "W12", "2026-11-25", "current",
        ["轮辋裂纹长12mm，严重程度3级，发生里程188000km"],
        [ev("crack", 3, 188000)], duration_min=100))
    records.append(rec("D-CUR-13", "W13", "2026-11-25", "current",
        ["轮缘厚度24.8mm，低于26.0mm运用限度，轮缘磨耗超限，发生里程230000km，建议立即镟修处理"],
        [ev("rim_wear", None, 230000)], duration_min=50))
    records.append(rec("D-CUR-14", "W14", "2026-11-25", "current",
        ["踏面磨耗7.2mm，超过6.0mm限度，严重程度2级，发生里程986000km"],
        [ev("tread_wear", 2, 986000)], duration_min=50))
    records.append(rec("D-CUR-15", "W15", "2026-11-25", "current",
        ["轮辋裂纹长8mm，严重程度2级，发生里程167000km"],
        [ev("crack", 2, 167000)], duration_min=90))

    # ---- 历史检修记录（history）：用于演化速率与置信度 ----
    history_specs: list[tuple[str, str, str, list[str], list[dict]]] = [
        ("H-W01-1", "W01", "2025-08-12",
         ["上次检修记录：轮缘厚度29.4mm，轮缘磨耗，评定为轻微，发生里程150000km"],
         [ev("rim_wear", 1, 150000)]),
        ("H-W01-2", "W01", "2026-02-18",
         ["轮缘厚度27.8mm，轮缘磨耗，严重程度2级，发生里程205000km"],
         [ev("rim_wear", 2, 205000)]),
        ("H-W01-3", "W01", "2026-09-05",
         ["轮缘厚度26.6mm，轮缘磨耗加重，严重程度3级，发生里程235000km"],
         [ev("rim_wear", 3, 235000)]),
        ("H-W02-1", "W02", "2025-06-10",
         ["踏面磨耗3.1mm，踏面磨耗，评级轻微，发生里程120000km"],
         [ev("tread_wear", 1, 120000)]),
        ("H-W02-2", "W02", "2025-12-08",
         ["踏面磨耗4.6mm，严重程度2级，发生里程160000km"],
         [ev("tread_wear", 2, 160000)]),
        ("H-W02-3", "W02", "2026-08-20",
         ["踏面磨耗5.4mm，严重程度2级，发生里程190000km"],
         [ev("tread_wear", 2, 190000)]),
        ("H-W03-1", "W03", "2026-01-15",
         ["轮径差1.1mm，严重程度2级，发生里程210000km"],
         [ev("diameter_diff", 2, 210000)]),
        ("H-W03-2", "W03", "2026-07-22",
         ["轮径差1.4mm，严重程度3级，发生里程250000km"],
         [ev("diameter_diff", 3, 250000)]),
        ("H-W04-1", "W04", "2026-03-11",
         ["踏面擦伤深度0.3mm，轻微擦伤，严重程度1级，发生里程140000km"],
         [ev("tread_flat", 1, 140000)]),
        ("H-W04-2", "W04", "2026-10-09",
         ["踏面擦伤深度0.9mm，严重程度2级，发生里程170000km"],
         [ev("tread_flat", 2, 170000)]),
        ("H-W05-1", "W05", "2025-11-05",
         ["轮辋裂纹长6mm，严重程度2级，发生里程160000km"],
         [ev("crack", 2, 160000)]),
        ("H-W05-2", "W05", "2026-06-18",
         ["轮辋裂纹长11mm，严重程度3级，发生里程200000km"],
         [ev("crack", 3, 200000)]),
        ("H-W06-1", "W06", "2026-05-14",
         ["轮缘厚度28.2mm，轮缘磨耗，严重程度1级，发生里程170000km"],
         [ev("rim_wear", 1, 170000)]),
        ("H-W08-1", "W08", "2026-02-25",
         ["轮辋裂纹长10mm，严重程度2级，发生里程200000km"],
         [ev("crack", 2, 200000)]),
        ("H-W08-2", "W08", "2026-09-12",
         ["轮辋横向裂纹长24mm，严重程度4级，发生里程250000km"],
         [ev("crack", 4, 250000)]),
        ("H-W12-1", "W12", "2026-04-02",
         ["轮辋裂纹长5mm，严重程度2级，发生里程150000km"],
         [ev("crack", 2, 150000)]),
        ("H-W12-2", "W12", "2026-10-18",
         ["轮辋裂纹长9mm，严重程度3级，发生里程185000km"],
         [ev("crack", 3, 185000)]),
    ]
    for rid, wid, date, clauses, events in history_specs:
        records.append(rec(rid, wid, date, "history", clauses, events, source="历史检修记录"))

    return records


# ---------------------------------------------------------------------------
# 资源配置（v1 基线 / v2 变更）
# ---------------------------------------------------------------------------
CATALOG = {
    "rim_wear": {"label": "轮缘磨耗", "repair_duration_min": 45,
                 "limit_rim_thickness_mm": 26.0, "warn_rim_thickness_mm": 27.0},
    "tread_wear": {"label": "踏面磨耗", "repair_duration_min": 50,
                   "limit_tread_wear_mm": 6.0, "warn_tread_wear_mm": 5.0},
    "diameter_diff": {"label": "轮径差", "repair_duration_min": 60,
                      "limit_diameter_diff_mm": 1.5, "warn_diameter_diff_mm": 1.2},
    "tread_flat": {"label": "踏面擦伤扁疤", "repair_duration_min": 40,
                   "limit_flat_depth_mm": 0.5, "warn_flat_depth_mm": 0.4},
    "crack": {"label": "轮对裂纹", "repair_duration_min": 100},
    "axle_crack": {"label": "车轴裂纹", "repair_duration_min": 105},
    "brake_disc_crack": {"label": "制动盘裂纹", "repair_duration_min": 95},
}


def build_resources(variant: str = "v1") -> dict[str, Any]:
    end_hhmm = "18:00" if variant == "v1" else "17:00"
    p06_end = "18:00" if variant == "v1" else "17:00"
    p03_end = "18:00" if variant == "v1" else "17:00"
    # v1 刻意制造裂纹产能紧张：S2 裂纹资质人员上午窗口 210 分钟（最多 2 只），
    # S3 裂纹资质人员午后窗口 180 分钟（最多 1 只），4 只裂纹作业总工时 430 > 420，
    # 因此恰有 1 只轮对无法排入，产生 window_capacity 违背与最小修正建议。
    p02_end = "11:30" if variant == "v1" else "11:00"
    p04_end = "16:00" if variant == "v1" else "16:30"

    resources: dict[str, Any] = {
        "window": {"start": iso("08:00"), "end": iso(end_hhmm), "timezone": "Asia/Shanghai"},
        "objective": {"switch_cost_same_type": 10.0, "switch_cost_diff_type": 30.0},
        "severity_weights": {"1": 1.0, "2": 2.0, "3": 3.5, "4": 6.0},
        "tendency_gain": 3.0,
        "default_evolution_rate_per_10k": 0.10,
        "safety_critical_types": ["crack", "axle_crack", "brake_disc_crack"],
        "disposition": {
            "review_top_n": 5,
            "risk_score_speed_limit": 300.0,
            "long_wait_min": 180,
        },
        "defect_catalog": CATALOG,
        "stations": [
            {"id": "S1", "name": "轮对镟修工位A",
             "accepts": ["rim_wear", "tread_wear", "diameter_diff", "tread_flat"], "capacity": 1},
            {"id": "S2", "name": "轮对探伤工位B",
             "accepts": ["crack", "tread_flat", "rim_wear"], "capacity": 1},
            {"id": "S3", "name": "轮对综合检修工位C",
             "accepts": ["rim_wear", "tread_wear", "diameter_diff", "tread_flat", "crack", "axle_crack"],
             "capacity": 1},
        ],
        "personnel": [
            {"id": "P01", "name": "孙志强", "station_ids": ["S1"],
             "qualifies_types": ["rim_wear", "tread_wear", "diameter_diff", "tread_flat"],
             "available": [{"start": iso("08:00"), "end": iso("12:00")}]},
            {"id": "P06", "name": "周敏", "station_ids": ["S1"],
             "qualifies_types": ["rim_wear", "tread_wear", "diameter_diff", "tread_flat"],
             "available": [{"start": iso("13:00"), "end": iso(p06_end)}]},
            {"id": "P02", "name": "李建国", "station_ids": ["S2"],
             "qualifies_types": ["crack", "tread_flat"],
             "available": [{"start": iso("08:00"), "end": iso(p02_end)}]},
            {"id": "P03", "name": "王秀兰", "station_ids": ["S2"],
             "qualifies_types": ["tread_flat", "rim_wear"],
             "available": [{"start": iso("13:00"), "end": iso(p03_end)}]},
            {"id": "P04", "name": "钱卫东", "station_ids": ["S3"],
             "qualifies_types": ["crack"],
             "available": [{"start": iso("13:00"), "end": iso(p04_end)}]},
            {"id": "P05", "name": "赵桂兰", "station_ids": ["S3"],
             "qualifies_types": ["rim_wear", "tread_wear", "diameter_diff", "tread_flat"],
             "available": [{"start": iso("08:00"), "end": iso(end_hhmm)}]},
        ],
    }
    if variant == "v2":
        # 变更 1：新增制动盘专用工位与资质人员 -> W10 的 station_capability 违背消失。
        resources["stations"].append(
            {"id": "S4", "name": "制动盘专用工位D", "accepts": ["brake_disc_crack"], "capacity": 1}
        )
        resources["personnel"].append(
            {"id": "P07", "name": "陈勇", "station_ids": ["S4"],
             "qualifies_types": ["brake_disc_crack"],
             "available": [{"start": iso("09:00"), "end": iso("16:00")}]}
        )
        # 变更 2：S3 综合工位调整探伤范围，不再承接车轴裂纹（axle_crack），
        # 且本就无 axle_crack 资质人员 -> W11 由 personnel_qualification 转为
        # station_capability，差异报告中表现为旧违背消失、新违背出现。
        for station in resources["stations"]:
            if station["id"] == "S3":
                station["accepts"] = [t for t in station["accepts"] if t != "axle_crack"]
    return resources


# ---------------------------------------------------------------------------
# 小规模穷举实例 data/small
# ---------------------------------------------------------------------------
SMALL_PROFILES = [
    {"wheel_id": "S01", "measured_at": "2026-12-01", "measure_mileage_km": 100000,
     "rim_thickness_mm": 28.0, "tread_wear_mm": 2.0, "diameter_left_mm": 840.0,
     "diameter_right_mm": 839.8, "diameter_diff_mm": 0.2, "flat_depth_mm": 0.0, "remark": ""},
    {"wheel_id": "S02", "measured_at": "2026-12-01", "measure_mileage_km": 110000,
     "rim_thickness_mm": 30.0, "tread_wear_mm": 4.2, "diameter_left_mm": 841.0,
     "diameter_right_mm": 840.7, "diameter_diff_mm": 0.3, "flat_depth_mm": 0.0, "remark": ""},
    {"wheel_id": "S03", "measured_at": "2026-12-01", "measure_mileage_km": 90000,
     "rim_thickness_mm": 30.5, "tread_wear_mm": 2.2, "diameter_left_mm": 839.5,
     "diameter_right_mm": 839.3, "diameter_diff_mm": 0.2, "flat_depth_mm": 0.0, "remark": ""},
    {"wheel_id": "S04", "measured_at": "2026-12-01", "measure_mileage_km": 120000,
     "rim_thickness_mm": 29.0, "tread_wear_mm": 2.4, "diameter_left_mm": 845.0,
     "diameter_right_mm": 844.0, "diameter_diff_mm": 1.0, "flat_depth_mm": 0.0, "remark": ""},
    {"wheel_id": "S05", "measured_at": "2026-12-01", "measure_mileage_km": 130000,
     "rim_thickness_mm": 31.0, "tread_wear_mm": 5.0, "diameter_left_mm": 842.0,
     "diameter_right_mm": 841.6, "diameter_diff_mm": 0.4, "flat_depth_mm": 0.0, "remark": ""},
]

SMALL_CURVE = {
    "S01": [("2026-06-01", 80000), ("2026-12-01", 100000)],
    "S02": [("2026-06-01", 90000), ("2026-12-01", 110000)],
    "S03": [("2026-06-01", 70000), ("2026-12-01", 90000)],
    "S04": [("2026-06-01", 95000), ("2026-12-01", 120000)],
    "S05": [("2026-06-01", 100000), ("2026-12-01", 130000)],
}


def build_small_records() -> list[dict[str, Any]]:
    return [
        rec("D-SM-01", "S01", "2026-12-01", "current",
            ["小实例轮对S01：轮缘厚度28.0mm，轮缘磨耗，严重程度3级，发生里程100000km"],
            [ev("rim_wear", 3, 100000)], duration_min=40),
        rec("D-SM-02", "S02", "2026-12-01", "current",
            ["S02：踏面磨耗4.2mm，严重程度2级，发生里程110000km"],
            [ev("tread_wear", 2, 110000)], duration_min=50),
        rec("D-SM-03", "S03", "2026-12-01", "current",
            ["S03：轮缘厚度30.5mm，轮缘磨耗轻微，严重程度1级，发生里程90000km"],
            [ev("rim_wear", 1, 90000)], duration_min=30),
        rec("D-SM-04", "S04", "2026-12-01", "current",
            ["S04：轮径差1.0mm，轮径差，严重程度3级，发生里程120000km"],
            [ev("diameter_diff", 3, 120000)], duration_min=60),
        rec("D-SM-05", "S05", "2026-12-01", "current",
            ["S05：踏面磨耗5.0mm，严重程度4级，发生里程130000km"],
            [ev("tread_wear", 4, 130000)], duration_min=45),
    ]


def build_small_resources() -> dict[str, Any]:
    return {
        "window": {"start": "2026-12-04T08:00:00+08:00", "end": "2026-12-04T12:00:00+08:00",
                   "timezone": "Asia/Shanghai"},
        "objective": {"switch_cost_same_type": 10.0, "switch_cost_diff_type": 30.0},
        "severity_weights": {"1": 1.0, "2": 2.0, "3": 3.5, "4": 6.0},
        "tendency_gain": 3.0,
        "default_evolution_rate_per_10k": 0.10,
        "safety_critical_types": ["crack", "axle_crack", "brake_disc_crack"],
        "disposition": {"review_top_n": 3, "risk_score_speed_limit": 100.0, "long_wait_min": 120},
        "defect_catalog": CATALOG,
        "stations": [
            {"id": "SA", "name": "小实例镟修工位A",
             "accepts": ["rim_wear", "tread_wear"], "capacity": 1},
            {"id": "SB", "name": "小实例综合工位B",
             "accepts": ["rim_wear", "tread_wear", "diameter_diff"], "capacity": 1},
        ],
        "personnel": [
            {"id": "PA1", "name": "赵工", "station_ids": ["SA"],
             "qualifies_types": ["rim_wear", "tread_wear"],
             "available": [{"start": "2026-12-04T08:00:00+08:00",
                           "end": "2026-12-04T12:00:00+08:00"}]},
            {"id": "PB1", "name": "钱工", "station_ids": ["SB"],
             "qualifies_types": ["rim_wear", "tread_wear", "diameter_diff"],
             "available": [{"start": "2026-12-04T08:00:00+08:00",
                           "end": "2026-12-04T12:00:00+08:00"}]},
        ],
    }


# ---------------------------------------------------------------------------
# 写盘
# ---------------------------------------------------------------------------
def _write_csv(path: str, header: list[str], rows: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=header)
        writer.writeheader()
        for row in rows:
            writer.writerow({key: row.get(key, "") for key in header})


def _write_jsonl(path: str, records: list[dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)


def ground_truth_from_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "version": 1,
        "note": "人工构造缺陷抽取标注；事件匹配键为 (record_id,type,severity,mileage_km)",
        "records": [
            {"record_id": r["record_id"], "wheel_id": r["wheel_id"], "phase": r["phase"],
             "events": r["events_truth"]}
            for r in records
        ],
    }


def write_main_dataset(target_dir: str, variant: str = "v1") -> None:
    """写主实例（variant=v1 基线 / v2 资源变更）。"""
    os.makedirs(target_dir, exist_ok=True)
    _write_csv(os.path.join(target_dir, "wheel_profiles.csv"), PROFILE_HEADER, PROFILES)

    curve_rows = []
    for wid, miles in CURVE_MILEAGE.items():
        for date, km in zip(CURVE_DATES, miles):
            curve_rows.append({"wheel_id": wid, "date": date, "cumulative_mileage_km": km})
    _write_csv(
        os.path.join(target_dir, "mileage_curve.csv"),
        ["wheel_id", "date", "cumulative_mileage_km"], curve_rows,
    )

    records = build_main_records()
    _write_jsonl(os.path.join(target_dir, "maintenance_descriptions.jsonl"), records)
    _write_json(os.path.join(target_dir, "resources.json"), build_resources(variant))
    _write_json(
        os.path.join(target_dir, "extraction_ground_truth.json"),
        ground_truth_from_records(records),
    )


def write_small_dataset(target_dir: str) -> None:
    os.makedirs(target_dir, exist_ok=True)
    _write_csv(os.path.join(target_dir, "wheel_profiles.csv"), PROFILE_HEADER, SMALL_PROFILES)
    curve_rows = [
        {"wheel_id": wid, "date": date, "cumulative_mileage_km": km}
        for wid, points in SMALL_CURVE.items() for date, km in points
    ]
    _write_csv(
        os.path.join(target_dir, "mileage_curve.csv"),
        ["wheel_id", "date", "cumulative_mileage_km"], curve_rows,
    )
    records = build_small_records()
    _write_jsonl(os.path.join(target_dir, "maintenance_descriptions.jsonl"), records)
    _write_json(os.path.join(target_dir, "resources.json"), build_small_resources())
    _write_json(
        os.path.join(target_dir, "extraction_ground_truth.json"),
        ground_truth_from_records(records),
    )


def generate_all(repo_root: str = ROOT) -> None:
    write_main_dataset(os.path.join(repo_root, "data"), variant="v1")
    write_small_dataset(os.path.join(repo_root, "data", "small"))
    write_main_dataset(os.path.join(repo_root, "data_v2"), variant="v2")
    print("数据生成完成：data/、data/small/、data_v2/")


if __name__ == "__main__":
    generate_all()
