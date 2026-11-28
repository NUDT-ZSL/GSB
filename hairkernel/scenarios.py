"""围绕规范样本派生的演示场景。

主规范样本保留故意偏差以展示参数区间反解；本模块把相关操作替换为
目标参数，得到一份从初始状态继续执行即可达标的前瞻场景。
"""

from __future__ import annotations

from dataclasses import replace

from .models import OP_CUT, OP_DYE, OP_PERM, Project
from .samplegen import canonical_project


def reachable_project() -> Project:
    """所有有效操作都落在目标容差内的可达样本。"""

    project = canonical_project()
    corrected = []
    for operation in project.operations:
        if operation.kind == OP_CUT and operation.strand_id == "S2":
            corrected.append(replace(operation, cut_amount_mm=20))
        elif operation.kind == OP_PERM and operation.strand_id == "S2":
            corrected.append(replace(operation, target_radius_mm=10))
        elif operation.kind == OP_CUT and operation.strand_id == "S3":
            corrected.append(replace(operation, cut_amount_mm=30))
        elif operation.kind == OP_DYE and operation.strand_id == "S3":
            corrected.append(replace(operation, color=[90, 70, 50]))
        elif operation.kind == OP_CUT and operation.strand_id == "S5":
            # 去掉用于越界演示的非法指令，保证该场景的剩余操作全部有效。
            if operation.cut_amount_mm < 0:
                continue
            corrected.append(operation)
        else:
            corrected.append(operation)

    # 重新编号，保证操作序号连续且与列表位置一致。
    reindexed = [replace(operation, index=index) for index, operation in enumerate(corrected, 1)]
    return replace(project, operations=reindexed)
