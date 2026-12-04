"""固定种子回放使用的水轮机监测配置目录。

``scripts/generate_manifest.py`` 据此写出 ``data/manifest.json``，
``rvs.seed`` 据此生成并发更新序列，二者同源，保证回放基线固定。
"""

from __future__ import annotations

import copy
from typing import Any

from . import DEFAULT_SEED

TERMINALS = ("terminal-A", "terminal-B", "terminal-C", "terminal-D")

# 各终端在冲突后是否自动执行“重新拉取 -> 重试”协议。
# terminal-D 代表“半小时前加载后不再刷新”的终端，用于保留未重试冲突序列。
TERMINAL_RETRY_POLICY: dict[str, bool] = {
    "terminal-A": True,
    "terminal-B": True,
    "terminal-C": True,
    "terminal-D": False,
}


def _param(value: float, unit: str, label: str) -> dict[str, Any]:
    return {"value": value, "unit": unit, "label": label}


CATALOG: list[dict[str, Any]] = [
    {
        "objectId": "TURBINE-HL-01",
        "name": "1号水轮机（混流式 HL260）",
        "resourceVersion": 1,
        "monitoringParameters": {
            "vibrationThreshold": _param(4.5, "mm/s", "振动报警阈值"),
            "vibrationTripThreshold": _param(7.1, "mm/s", "振动跳闸阈值"),
            "bearingTemperatureThreshold": _param(65.0, "°C", "轴承温度报警阈值"),
            "pressureThreshold": _param(2.4, "MPa", "蜗壳压力报警阈值"),
            "nominalSpeed": _param(375.0, "r/min", "额定转速"),
        },
    },
    {
        "objectId": "TURBINE-HL-02",
        "name": "2号水轮机（混流式 HL320）",
        "resourceVersion": 1,
        "monitoringParameters": {
            "vibrationThreshold": _param(4.8, "mm/s", "振动报警阈值"),
            "vibrationTripThreshold": _param(7.6, "mm/s", "振动跳闸阈值"),
            "bearingTemperatureThreshold": _param(68.0, "°C", "轴承温度报警阈值"),
            "pressureThreshold": _param(2.6, "MPa", "蜗壳压力报警阈值"),
            "nominalSpeed": _param(300.0, "r/min", "额定转速"),
        },
    },
    {
        "objectId": "TURBINE-ZZ-03",
        "name": "3号水轮机（轴流式 ZZ500）",
        "resourceVersion": 1,
        "monitoringParameters": {
            "vibrationThreshold": _param(5.2, "mm/s", "振动报警阈值"),
            "vibrationTripThreshold": _param(8.0, "mm/s", "振动跳闸阈值"),
            "bearingTemperatureThreshold": _param(70.0, "°C", "轴承温度报警阈值"),
            "pressureThreshold": _param(1.8, "MPa", "蜗壳压力报警阈值"),
            "nominalSpeed": _param(214.0, "r/min", "额定转速"),
        },
    },
]

MANIFEST_DOCUMENT: dict[str, Any] = {
    "schemaVersion": 1,
    "manifestId": "hydro-turbine-monitor-baseline",
    "seed": DEFAULT_SEED,
    "description": "水电站检修平台水轮机监测配置初始清单（固定种子回放基线）",
    "objects": CATALOG,
}


def catalog_objects() -> list[dict[str, Any]]:
    """返回目录对象的深拷贝，避免调用方污染常量。"""
    return copy.deepcopy(CATALOG)


def object_name(object_id: str) -> str:
    for item in CATALOG:
        if item["objectId"] == object_id:
            return str(item["name"])
    return object_id


def base_parameters(object_id: str) -> dict[str, Any]:
    for item in CATALOG:
        if item["objectId"] == object_id:
            return copy.deepcopy(item["monitoringParameters"])
    raise KeyError(object_id)
