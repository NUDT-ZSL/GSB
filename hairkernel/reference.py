"""独立的全量重算参考实现。

该模块刻意不复用 :class:`hairkernel.engine.HairEngine` 的快照与撤销逻辑，
而是从初始状态按操作完整重放，再走同一套判定函数，作为撤销/重做
“逐字段一致”的对照基线。
"""

from __future__ import annotations

from typing import Any, Dict, List

from .engine import replay
from .matching import full_evaluation
from .models import Project, Strand


def state_at(project: Project, step: int) -> List[Strand]:
    """从初始状态完整重放前 ``step`` 条操作得到状态。"""

    if not 0 <= step <= len(project.operations):
        raise IndexError(f"参考重算步骤 {step} 越界")
    return replay(list(project.strands), project.operations[:step])


def evaluation_at(project: Project, step: int) -> Dict[str, Any]:
    """全量重放到指定步骤并完成逐束、轮廓与归因判定。"""

    strands = state_at(project, step)
    return {
        "step": step,
        "strands": [strand.to_dict() for strand in strands],
        "evaluation": full_evaluation(project, strands),
    }


def diff_values(left: Any, right: Any, path: str = "$") -> List[str]:
    """递归比较两个 JSON 兼容值，返回所有不一致字段路径。"""

    differences: List[str] = []
    if isinstance(left, dict) or isinstance(right, dict):
        if not isinstance(left, dict) or not isinstance(right, dict):
            return [path]
        left_keys = list(left.keys())
        right_keys = list(right.keys())
        if left_keys != right_keys:
            differences.append(f"{path}.<keys>")
        for key in left_keys:
            if key in right:
                differences.extend(
                    diff_values(left[key], right[key], f"{path}.{key}")
                )
        return differences

    if isinstance(left, list) or isinstance(right, list):
        if not isinstance(left, list) or not isinstance(right, list):
            return [path]
        if len(left) != len(right):
            differences.append(f"{path}.<length>")
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            differences.extend(
                diff_values(left_item, right_item, f"{path}[{index}]")
            )
        return differences

    if left != right:
        differences.append(path)
    return differences
