"""通行带定义与通行代价规则。

布局生成、连通求解、诊断视图共用这一套定义，保证判定口径一致。
"""

DEFAULT_RULES = {
    "passable_ground_types": ["MEADOW", "SHRUB", "PATH"],
    "forbidden_ground_types": ["WATER", "ROCK"],
    "forbidden_aspects": [],
    "canopy_threshold": 0.6,
    "base_cost": 1.0,
    "occluded_cost_multiplier": 5.0,
    "max_traversable_cost": 3.0,
    "light_threshold": 0.3,
    "long_shade_months": 2,
    "shade_canopy_factor": 90.0,
}


def merge_rules(raw):
    rules = dict(DEFAULT_RULES)
    if raw:
        rules.update(raw)
    return rules


def is_forbidden(block, rules):
    """禁建带：禁建地被类型或禁建坡向。"""
    if block.ground_type in rules["forbidden_ground_types"]:
        return True
    if block.aspect in rules["forbidden_aspects"]:
        return True
    return False


def is_passable(block, rules):
    """可通行带：非禁建且地被类型在可通行表中。"""
    if is_forbidden(block, rules):
        return False
    return block.ground_type in rules["passable_ground_types"]


def is_occluded(block, canopy, rules):
    return canopy[block.block_id] > rules["canopy_threshold"]


def cell_cost(block, canopy, rules):
    if is_occluded(block, canopy, rules):
        return rules["base_cost"] * rules["occluded_cost_multiplier"]
    return rules["base_cost"]


def edge_cost(block_a, block_b, canopy, rules):
    """边的当月通行代价：取两端区块代价的较大者。"""
    return max(cell_cost(block_a, canopy, rules), cell_cost(block_b, canopy, rules))


def edge_traversable(block_a, block_b, canopy, rules):
    """可通行边上的边是否可通行：两端均可通行且代价未超过上限。"""
    if not (is_passable(block_a, rules) and is_passable(block_b, rules)):
        return False
    return edge_cost(block_a, block_b, canopy, rules) <= rules["max_traversable_cost"]
