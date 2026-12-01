"""事件码目录、别名表、作业先后约束与来源登记。

目录是“作业约束声明”的载体：生成器把 :func:`default_catalog` 写入
``data/catalog.json``，内核运行时优先读取数据目录中的 catalog，缺失时回退到
本模块内置目录，保证内核可独立运行。
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List

SEED = 20261202

# 统一整数毫秒时基的参考起点（仅用于让样本时刻为整齐的绝对毫秒值）。
TIME_BASE_MS = 1_800_000_000_000

# 基准时钟来源（调度终端，偏差恒为 0）。
REFERENCE_SOURCE = "BASE_DISPATCH"

# 每个来源至少需要的同班锚点观测数；不足则标记 UNCALIBRATED。
MIN_ANCHORS = 3
# MAD 离群剔除的残差地板（毫秒），避免 MAD=0 时误删正常锚点。
OUTLIER_FLOOR_MS = 2000
# 稳健 z 分数倍数：|d-med| > max(FLOOR, K * 1.4826 * MAD) 判为离群。
MAD_K = 5.0

# 相位代表时刻的聚合策略。
PHASE_REP_POLICY = {
    "ON_BLOCK": "min",
    "START": "min",
    "REMOVE": "max",
    "END": "max",
    "OFF_BLOCK": "max",
    "ANCHOR": "median",
    "META": "median",
}

# 规范事件码 -> (逻辑作业类型, 里程碑相位, 中文标签, 归属班组)。
CANONICAL_CODES: Dict[str, Dict[str, str]] = {
    "SHIFT_SYNC": {"node": "ANCHOR", "phase": "ANCHOR", "label": "班次锚点对时", "team": "调度"},
    "CONSTRAINT_DECL": {"node": "DECL", "phase": "META", "label": "作业约束声明", "team": "调度"},
    "STAND_ON_BLOCK": {"node": "STAND", "phase": "ON_BLOCK", "label": "机位挡轮挡/航空器到位", "team": "机位"},
    "STAND_OFF_BLOCK": {"node": "STAND", "phase": "OFF_BLOCK", "label": "撤轮挡/航空器离位", "team": "机位"},
    "FUEL_START": {"node": "FUEL", "phase": "START", "label": "加油开始", "team": "加油"},
    "FUEL_COMPLETE": {"node": "FUEL", "phase": "END", "label": "加油完成", "team": "加油"},
    "CATER_START": {"node": "CATER", "phase": "START", "label": "配餐作业开始", "team": "配餐"},
    "CATER_REMOVE": {"node": "CATER", "phase": "REMOVE", "label": "配餐撤车", "team": "配餐"},
    "CLEAN_START": {"node": "CLEAN", "phase": "START", "label": "保洁开始", "team": "保洁"},
    "CLEAN_COMPLETE": {"node": "CLEAN", "phase": "END", "label": "保洁完成", "team": "保洁"},
    "TOW_START": {"node": "TOW", "phase": "START", "label": "牵引开始", "team": "牵引"},
    "TOW_COMPLETE": {"node": "TOW", "phase": "END", "label": "牵引完成", "team": "牵引"},
    # 车辆轨迹片段中的进出机位事件，作业对象由 vehicle_role 决定。
    "VEHICLE_ENTER": {"node": "__ROLE__", "phase": "START", "label": "保障车进入机位", "team": "车辆"},
    "VEHICLE_EXIT": {"node": "__ROLE__", "phase": "END", "label": "保障车离开机位", "team": "车辆"},
}

# 同一逻辑作业对象内部的生命周期先后（开始/到位 -> 完成/撤车/离位）。
LIFECYCLE_CONSTRAINTS: List[Dict[str, str]] = [
    {"id": "L-STAND", "node": "STAND", "from_phase": "ON_BLOCK", "to_phase": "OFF_BLOCK",
     "desc": "航空器到位后才允许离位"},
    {"id": "L-FUEL", "node": "FUEL", "from_phase": "START", "to_phase": "END",
     "desc": "加油开始早于加油完成"},
    {"id": "L-CATER", "node": "CATER", "from_phase": "START", "to_phase": "REMOVE",
     "desc": "配餐开始早于配餐撤车"},
    {"id": "L-CLEAN", "node": "CLEAN", "from_phase": "START", "to_phase": "END",
     "desc": "保洁开始早于保洁完成"},
    {"id": "L-TOW", "node": "TOW", "from_phase": "START", "to_phase": "END",
     "desc": "牵引开始早于牵引完成"},
]

# 跨班组作业先后约束（SOP 偏序声明）。
SOP_CONSTRAINTS: List[Dict[str, str]] = [
    {"id": "K01", "from_node": "STAND", "from_phase": "ON_BLOCK",
     "to_node": "FUEL", "to_phase": "START", "desc": "机位到位后才能开始加油"},
    {"id": "K02", "from_node": "STAND", "from_phase": "ON_BLOCK",
     "to_node": "CATER", "to_phase": "START", "desc": "机位到位后才能开始配餐"},
    {"id": "K03", "from_node": "STAND", "from_phase": "ON_BLOCK",
     "to_node": "CLEAN", "to_phase": "START", "desc": "机位到位后才能开始保洁"},
    {"id": "K04", "from_node": "FUEL", "from_phase": "END",
     "to_node": "TOW", "to_phase": "START", "desc": "加油完成后才能开始牵引"},
    {"id": "K05", "from_node": "CATER", "from_phase": "REMOVE",
     "to_node": "TOW", "to_phase": "START", "desc": "配餐撤车后才能开始牵引"},
    {"id": "K06", "from_node": "CLEAN", "from_phase": "END",
     "to_node": "TOW", "to_phase": "START", "desc": "保洁完成后才能开始牵引"},
    {"id": "K07", "from_node": "TOW", "from_phase": "END",
     "to_node": "STAND", "to_phase": "OFF_BLOCK", "desc": "牵引完成后才允许撤轮挡离位"},
]

# 事件码别名："*" 为全局别名，其余按来源时钟标识命名空间覆盖。
CODE_ALIASES: Dict[str, Dict[str, str]] = {
    "*": {
        "FUEL_DONE": "FUEL_COMPLETE",
        "FUEL_BEGIN": "FUEL_START",
        "CATER_DONE": "CATER_REMOVE",
        "CATER_TRUCK_OUT": "CATER_REMOVE",
        "TOW_BEGIN": "TOW_START",
        "CLEAN_DONE": "CLEAN_COMPLETE",
        "STAND_BLOCK_SET": "STAND_ON_BLOCK",
        "STAND_BLOCK_REMOVE": "STAND_OFF_BLOCK",
        "SYNC_PULSE": "SHIFT_SYNC",
        "加油完成": "FUEL_COMPLETE",
        "加油开始": "FUEL_START",
        "配餐撤车": "CATER_REMOVE",
        "牵引开始": "TOW_START",
        "保洁完成": "CLEAN_COMPLETE",
    },
    "TERM_FUEL_A": {
        "FUEL_FINISHED_A": "FUEL_COMPLETE",
    },
}

# 作业对象别名 -> 规范作业对象（与 node 类型同名），用于重复/拆分登记归并。
OBJECT_ALIASES: Dict[str, str] = {
    "FUEL": "FUEL",
    "FUEL_T1": "FUEL",
    "FUEL_T2": "FUEL",
    "FUEL_TRUCK_07": "FUEL",
    "加油作业": "FUEL",
    "CATER": "CATER",
    "CATER_TRUCK_03": "CATER",
    "配餐作业": "CATER",
    "CLEAN": "CLEAN",
    "CLEAN_TEAM_D": "CLEAN",
    "保洁作业": "CLEAN",
    "TOW": "TOW",
    "TOW_TRACTOR_02": "TOW",
    "牵引作业": "TOW",
    "STAND": "STAND",
    "STAND_SENSOR_01": "STAND",
    "机位作业": "STAND",
}

# 来源时钟登记（仅用于展示与校验；未登记来源仍会被保留并参与计算）。
SOURCE_REGISTRY: Dict[str, Dict[str, str]] = {
    "BASE_DISPATCH": {"label": "调度基准终端", "kind": "dispatch", "team": "调度", "true_offset_ms": "0"},
    "TERM_FUEL_A": {"label": "加油一班手持终端", "kind": "team_terminal", "team": "加油"},
    "TRUCK_FUEL_07": {"label": "加油车车载终端", "kind": "vehicle_terminal", "team": "加油"},
    "TERM_CATER_B": {"label": "配餐一班终端", "kind": "team_terminal", "team": "配餐"},
    "TRUCK_CATER_03": {"label": "配餐车轨迹终端", "kind": "vehicle_terminal", "team": "配餐"},
    "TERM_TOW_C": {"label": "牵引班组终端", "kind": "team_terminal", "team": "牵引"},
    "TRUCK_TOW_02": {"label": "牵引车车载轨迹终端", "kind": "vehicle_terminal", "team": "牵引"},
    "TERM_CLEAN_D": {"label": "保洁班组终端", "kind": "team_terminal", "team": "保洁"},
    "STAND_SENSOR_01": {"label": "机位状态传感器", "kind": "stand_sensor", "team": "机位"},
    "TERM_CATER_W": {"label": "配餐二班备用终端", "kind": "team_terminal", "team": "配餐"},
    "TERM_TOW_G": {"label": "牵引备用终端", "kind": "team_terminal", "team": "牵引"},
}


def default_catalog() -> Dict[str, Any]:
    """返回内置目录的深拷贝（可直接序列化到 data/catalog.json）。"""
    return {
        "schema": "gsb-catalog/1",
        "seed": SEED,
        "reference_source": REFERENCE_SOURCE,
        "min_anchors": MIN_ANCHORS,
        "outlier_floor_ms": OUTLIER_FLOOR_MS,
        "mad_k": MAD_K,
        "canonical_codes": CANONICAL_CODES,
        "lifecycle_constraints": LIFECYCLE_CONSTRAINTS,
        "sop_constraints": SOP_CONSTRAINTS,
        "code_aliases": CODE_ALIASES,
        "object_aliases": OBJECT_ALIASES,
        "source_registry": SOURCE_REGISTRY,
    }


def load_catalog(data_dir: str) -> Dict[str, Any]:
    """优先读取 ``<data_dir>/catalog.json``，否则使用内置目录。"""
    path = os.path.join(data_dir, "catalog.json")
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as handle:
            catalog = json.load(handle)
        merged = default_catalog()
        merged.update(catalog)
        return merged
    return default_catalog()


def resolve_code(source_id: str, raw_code: str, catalog: Dict[str, Any]):
    """把来源原始事件码解析为规范码。

    返回 ``(canonical_code|None, via_alias: bool, category|None)``。
    无法解析时 category 为 ``UNKNOWN_EVENT_CODE``。
    """
    codes = catalog["canonical_codes"]
    aliases = catalog.get("code_aliases", {})
    if raw_code in codes:
        return raw_code, False, None
    source_aliases = dict(aliases.get("*", {}))
    source_aliases.update(aliases.get(source_id, {}))
    mapped = source_aliases.get(raw_code)
    if mapped in codes:
        return mapped, True, None
    return None, False, "UNKNOWN_EVENT_CODE"


def resolve_object(raw_object: str, catalog: Dict[str, Any]):
    """把作业对象别名解析为规范对象 token。

    返回 ``(canonical_object|None, via_alias: bool, category|None)``。
    """
    aliases = catalog.get("object_aliases", {})
    if raw_object in aliases:
        canonical = aliases[raw_object]
        return canonical, raw_object != canonical, None
    if raw_object in CANONICAL_CODES and raw_object in {
        "FUEL", "CATER", "CLEAN", "TOW", "STAND"
    }:
        return raw_object, False, None
    return None, False, "ALIAS_UNRESOLVED"
