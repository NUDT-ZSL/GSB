"""固定种子样本生成器与稳定装载器。

规范样本 ``CANONICAL_SEED`` 的每一项几何量都可由 README 中的口径手工
核算；其它种子用确定性的 :class:`random.Random` 扰动生成，同一种子
多次装载得到完全相同的输入。
"""

from __future__ import annotations

import json
import os
import random
from typing import Any, Dict, List

from .models import (
    OP_CUT,
    OP_DYE,
    OP_PERM,
    Operation,
    Project,
    Strand,
    TargetHairdo,
    TargetStrand,
)

CANONICAL_SEED = 20261129
SAMPLE_FILENAME = "sample_input.json"


def canonical_project() -> Project:
    """构造可人工标注核验的 5 束发丝规范样本。"""

    strands = [
        Strand("S1", "刘海", 100, 10, [40, 30, 20], [0, 0], 1),
        Strand("S2", "左侧发", 130, 20, [60, 45, 30], [30, 0], 2),
        Strand("S3", "顶发", 160, 30, [80, 60, 40], [60, 0], 3),
        Strand("S4", "右侧发", 190, 40, [100, 75, 50], [90, 0], 4),
        Strand("S5", "后发", 180, 50, [120, 90, 60], [120, 0], 5),
    ]

    operations = [
        Operation(1, OP_CUT, "S1", cut_amount_mm=40),
        Operation(2, OP_CUT, "S2", cut_amount_mm=10),
        Operation(3, OP_PERM, "S2", target_radius_mm=20),
        Operation(4, OP_DYE, "S1", color=[100, 80, 60]),
        Operation(5, OP_CUT, "S3", cut_amount_mm=10),
        Operation(6, OP_PERM, "S4", target_radius_mm=50),
        Operation(7, OP_DYE, "S3", color=[100, 80, 60]),
        Operation(8, OP_CUT, "S5", cut_amount_mm=30),
        # 第 9 条故意越界，用于演示拒绝执行与业务码，前序快照不受影响。
        Operation(9, OP_CUT, "S5", cut_amount_mm=-5),
    ]

    target_strands = [
        TargetStrand("S1", 60, 10, [100, 80, 60], 5, 2, [5, 5, 5]),
        TargetStrand("S2", 110, 10, [60, 45, 30], 5, 2, [5, 5, 5]),
        TargetStrand("S3", 130, 30, [90, 70, 50], 5, 3, [5, 5, 5]),
        TargetStrand("S4", 190, 50, [100, 75, 50], 10, 5, [8, 8, 8]),
        TargetStrand("S5", 150, 50, [120, 90, 60], 10, 5, [8, 8, 8]),
    ]
    target = TargetHairdo(
        area_tolerance_mm2=50,
        offset_tolerance_mm=2.0,
        strands=target_strands,
    )
    return Project(
        seed=CANONICAL_SEED,
        strands=strands,
        operations=operations,
        target=target,
    )


def generated_project(seed: int) -> Project:
    """非规范种子走确定性随机生成，保证同种子完全一致。"""

    if seed == CANONICAL_SEED:
        return canonical_project()

    rng = random.Random(seed)
    count = 5
    names = ["刘海", "左侧发", "顶发", "右侧发", "后发"]
    strands: List[Strand] = []
    target_strands: List[TargetStrand] = []
    operations: List[Operation] = []
    op_index = 1

    for order in range(1, count + 1):
        strand_id = f"S{order}"
        initial_length = 100 + rng.randrange(0, 100)
        initial_radius = rng.randrange(5, 50)
        initial_color = [rng.randrange(0, 200) for _ in range(3)]
        root_x = (order - 1) * 30
        strand = Strand(
            strand_id,
            names[order - 1],
            initial_length,
            initial_radius,
            initial_color,
            [root_x, 0],
            order,
        )
        strands.append(strand)

        cut_amount = rng.randrange(5, 30)
        target_radius = rng.randrange(5, 50)
        target_color = [rng.randrange(0, 200) for _ in range(3)]
        operations.append(
            Operation(op_index, OP_CUT, strand_id, cut_amount_mm=cut_amount)
        )
        op_index += 1
        operations.append(
            Operation(
                op_index, OP_PERM, strand_id, target_radius_mm=target_radius
            )
        )
        op_index += 1
        operations.append(
            Operation(op_index, OP_DYE, strand_id, color=list(target_color))
        )
        op_index += 1

        target_strands.append(
            TargetStrand(
                strand_id,
                max(0, initial_length - cut_amount),
                target_radius,
                target_color,
                rng.randrange(2, 10),
                rng.randrange(2, 8),
                [rng.randrange(2, 10) for _ in range(3)],
            )
        )

    target = TargetHairdo(
        area_tolerance_mm2=80,
        offset_tolerance_mm=3.0,
        strands=target_strands,
    )
    return Project(seed=seed, strands=strands, operations=operations, target=target)


def generate_project(seed: int = CANONICAL_SEED) -> Project:
    """样本生成入口。"""

    return generated_project(seed)


def save_project(project: Project, path: str) -> None:
    """以稳定字段顺序把样本写入 JSON。"""

    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(project.to_dict(), handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def load_project(path: str) -> Project:
    """从 JSON 装载样本；重复装载同一文件得到完全相同的对象。"""

    with open(path, "r", encoding="utf-8") as handle:
        data: Dict[str, Any] = json.load(handle)
    return Project.from_dict(data)
