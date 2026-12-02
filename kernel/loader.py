"""场景装载器：读取 JSON 场景文件并构建带区块编号索引的统一场景模型。

非法输入一律抛 E_INPUT，details 携带涉事区块编号与字段名。
"""

import json

from .errors import KernelError
from .model import ASPECTS, GROUND_TYPES, Block, MonthParam, Scene
from .rules import merge_rules


def _fail(block_id, field_name, message):
    raise KernelError(
        "E_INPUT",
        "场景输入非法: %s" % message,
        {"block": block_id, "field": field_name},
    )


def _require(cond, block_id, field_name, message):
    if not cond:
        _fail(block_id, field_name, message)


def load_scene(path):
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return parse_scene(raw)


def parse_scene(raw):
    grid = raw.get("grid") or {}
    width = grid.get("width")
    height = grid.get("height")
    _require(isinstance(width, int) and width > 0, "-", "grid.width", "网格宽度必须为正整数")
    _require(isinstance(height, int) and height > 0, "-", "grid.height", "网格高度必须为正整数")

    blocks = {}
    cell_index = {}
    for entry in raw.get("blocks") or []:
        bid = entry.get("id")
        _require(isinstance(bid, str) and bid, "-", "id", "区块编号缺失或非法")
        _require(bid not in blocks, bid, "id", "区块编号重复")
        x, y = entry.get("x"), entry.get("y")
        _require(isinstance(x, int) and 0 <= x < width, bid, "x", "区块 x 坐标越界")
        _require(isinstance(y, int) and 0 <= y < height, bid, "y", "区块 y 坐标越界")
        _require((x, y) not in cell_index, bid, "x,y", "区块坐标与其他区块重叠")
        aspect = entry.get("aspect")
        _require(aspect in ASPECTS, bid, "aspect", "坡向枚举非法: %r" % (aspect,))
        density = entry.get("vegetation_density")
        _require(
            isinstance(density, (int, float)) and not isinstance(density, bool)
            and 0.0 <= float(density) <= 1.0,
            bid, "vegetation_density", "植被密度须落在 [0,1]",
        )
        ground = entry.get("ground_type")
        _require(ground in GROUND_TYPES, bid, "ground_type", "地被类型非法: %r" % (ground,))
        block = Block(bid, x, y, aspect, float(density), ground)
        blocks[bid] = block
        cell_index[(x, y)] = bid

    entrances = _parse_pois(raw.get("entrances"), blocks, "entrance")
    spots = _parse_pois(raw.get("spots"), blocks, "spot")

    months = []
    seen_months = set()
    for entry in raw.get("months") or []:
        month = entry.get("month")
        _require(isinstance(month, int), "-", "month", "月相编号缺失或非法")
        _require(month not in seen_months, "-", "month", "月相编号重复: %s" % month)
        seen_months.add(month)
        rate = entry.get("growth_rate")
        _require(
            isinstance(rate, (int, float)) and not isinstance(rate, bool) and rate > 0,
            "-", "growth_rate", "月 %s 生长率非正或缺失" % month,
        )
        alts = entry.get("sun_altitudes")
        if alts is not None:
            ok = isinstance(alts, list) and alts and all(
                isinstance(a, (int, float)) and not isinstance(a, bool) for a in alts
            )
            _require(ok, "-", "sun_altitudes", "月 %s 太阳高度角序列非法" % month)
            alts = [float(a) for a in alts]
        months.append(MonthParam(month, float(rate), alts))
    _require(months, "-", "months", "月相参数序列不能为空")
    months.sort(key=lambda m: m.month)

    return Scene(
        scene_id=raw.get("scene_id", "scene"),
        seed=int(raw.get("seed", 0)),
        width=width,
        height=height,
        blocks=blocks,
        cell_index=cell_index,
        entrances=entrances,
        spots=spots,
        rules=merge_rules(raw.get("rules")),
        months=months,
    )


def _parse_pois(entries, blocks, kind):
    result = {}
    for entry in entries or []:
        pid = entry.get("id")
        _require(isinstance(pid, str) and pid, "-", "id", "%s 编号缺失" % kind)
        _require(pid not in result, pid, "id", "%s 编号重复" % kind)
        bid = entry.get("block")
        _require(bid in blocks, pid, "block", "%s 引用了不存在的区块 %r" % (kind, bid))
        result[pid] = bid
    _require(result or kind != "entrance", "-", "entrances", "至少需要一个入口")
    return result
