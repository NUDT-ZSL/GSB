"""统一场景模型：区块、月相参数与场景本体。"""

from dataclasses import dataclass, field

ASPECTS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW", "FLAT")
GROUND_TYPES = ("MEADOW", "SHRUB", "PATH", "WATER", "ROCK")

# 八邻域方位表（光照遮挡来源定位用）
DIRECTIONS = (
    ("N", 0, -1),
    ("NE", 1, -1),
    ("E", 1, 0),
    ("SE", 1, 1),
    ("S", 0, 1),
    ("SW", -1, 1),
    ("W", -1, 0),
    ("NW", -1, -1),
)

# 四邻域（通行连通用）
NEIGHBORS4 = ((0, -1), (1, 0), (0, 1), (-1, 0))


@dataclass
class Block:
    block_id: str
    x: int
    y: int
    aspect: str
    density: float
    ground_type: str


@dataclass
class MonthParam:
    month: int
    growth_rate: float
    sun_altitudes: list  # None 表示该月缺失太阳高度角序列


@dataclass
class Scene:
    scene_id: str
    seed: int
    width: int
    height: int
    blocks: dict                 # block_id -> Block
    cell_index: dict             # (x, y) -> block_id
    entrances: dict              # entrance_id -> block_id
    spots: dict                  # spot_id -> block_id
    rules: dict
    months: list = field(default_factory=list)  # list[MonthParam]，按 month 升序

    def block_at(self, x, y):
        bid = self.cell_index.get((x, y))
        return self.blocks[bid] if bid is not None else None

    def neighbors4(self, block):
        for dx, dy in NEIGHBORS4:
            nb = self.block_at(block.x + dx, block.y + dy)
            if nb is not None:
                yield nb
