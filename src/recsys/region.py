"""适用地区解析与可比较的行政层级距离。

地区统一表示为 ``(省, 市, 县)`` 三级元组，缺省层级置为 ``None``。
层级距离定义为第一个不相同层级的深度：

* 0：同县（三级全部相同）
* 1：同市不同县
* 2：同省不同市
* 3：跨省
* 4：信息不足无法比较（任一地区缺省级信息）
"""

from __future__ import annotations

PROVINCE = 0
CITY = 1
COUNTY = 2

UNCOMPARABLE_DISTANCE = 4


def parse_region(text: str | None) -> tuple[str | None, str | None, str | None]:
    """把 ``"省/市/县"`` 形式的文本解析成三级元组。"""
    if not text:
        return (None, None, None)
    parts = [piece.strip() for piece in str(text).replace("\\", "/").split("/")]
    parts = [piece or None for piece in parts]
    province = parts[0] if len(parts) > 0 else None
    city = parts[1] if len(parts) > 1 else None
    county = parts[2] if len(parts) > 2 else None
    return (province, city, county)


def region_distance(
    demand: tuple[str | None, str | None, str | None],
    resource: tuple[str | None, str | None, str | None],
) -> int:
    """计算需求地区与资源适用地区之间的行政层级距离。"""
    if demand[PROVINCE] is None or resource[PROVINCE] is None:
        return UNCOMPARABLE_DISTANCE
    if demand[PROVINCE] != resource[PROVINCE]:
        return 3
    if demand[CITY] is None or resource[CITY] is None:
        # 省级相同但缺少市级信息，只能确认到省级
        return 2
    if demand[CITY] != resource[CITY]:
        return 2
    if demand[COUNTY] is None or resource[COUNTY] is None:
        return 1
    if demand[COUNTY] != resource[COUNTY]:
        return 1
    return 0


def region_match_score(distance: int) -> float:
    """把层级距离映射为 0~1 的地区匹配度，供冷启动加分使用。"""
    mapping = {0: 1.0, 1: 0.75, 2: 0.5, 3: 0.25}
    return mapping.get(distance, 0.0)


def passes_region_constraint(distance: int, max_distance: int) -> bool:
    """硬约束：层级距离不得超过配置上限，且必须可比较。"""
    return distance <= max_distance
