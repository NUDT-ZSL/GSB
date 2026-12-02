"""逐月植被生长与遮蔽推进。

冠层覆盖度: canopy = min(1, canopy + density * growth_rate)，逐月可复算。
冠层超过阈值的可通行带转为遮蔽态并抬高通行代价。
"""

from .errors import KernelError
from .rules import cell_cost, is_occluded, is_passable


def initial_canopy(scene):
    return {bid: scene.blocks[bid].density for bid in sorted(scene.blocks)}


def advance_month(scene, canopy, month_param):
    """推进一个月，返回 (新冠层, 新增遮蔽带清单, 通行代价变化量清单)。"""
    if month_param is None or month_param.growth_rate is None:
        raise KernelError(
            "E_SEASON",
            "缺少月相植被生长参数，无法推进",
            {"field": "growth_rate"},
        )
    rules = scene.rules
    new_canopy = {}
    occluded_now = []
    cost_changes = []
    for bid in sorted(scene.blocks):
        block = scene.blocks[bid]
        before = canopy[bid]
        after = min(1.0, before + block.density * month_param.growth_rate)
        new_canopy[bid] = after
        if not is_passable(block, rules):
            continue
        was = is_occluded(block, {bid: before}, rules)
        now = is_occluded(block, {bid: after}, rules)
        if now and not was:
            occluded_now.append(bid)
            cost_changes.append({
                "block": bid,
                "from": cell_cost(block, {bid: before}, rules),
                "to": cell_cost(block, {bid: after}, rules),
            })
    return new_canopy, occluded_now, cost_changes
