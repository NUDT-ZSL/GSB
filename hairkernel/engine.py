"""造型操作引擎：校验、逐步演化、快照与撤销/重做局部重算。

局部重算口径（要求 6）：

* 每一步操作只可能改变其引用的那一束发丝，因此把该束状态替换为目标
  值后，仅把该束的逐束判定标记为失效；
* 撤销时直接复用上一份已提交快照，只对被恢复发丝重算逐束判定；
* 全局轮廓依赖所有可见发丝，在增量路径上重算一次并与从初始状态完整
  重放的参考结果逐字段比对（见 :mod:`hairkernel.reference`）。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Dict, List, Optional, Sequence

from .models import (
    COLOR_MAX,
    COLOR_MIN,
    OP_CUT,
    OP_DYE,
    OP_PERM,
    BusinessError,
    Operation,
    Project,
    Strand,
    ERR_COLOR_OUT_OF_RANGE,
    ERR_CUT_NEGATIVE,
    ERR_PERM_NEGATIVE,
    ERR_UNKNOWN_STRAND,
)


def validate_operation(operation: Operation, known_ids: Sequence[str]) -> None:
    """校验单条指令，越界即抛 :class:`BusinessError`，不修改任何状态。"""

    if operation.strand_id not in known_ids:
        raise BusinessError(
            ERR_UNKNOWN_STRAND,
            operation.index,
            f"操作 {operation.index} 引用了不存在的发丝束 {operation.strand_id}",
        )

    if operation.kind == OP_CUT:
        if operation.cut_amount_mm < 0:
            raise BusinessError(
                ERR_CUT_NEGATIVE,
                operation.index,
                f"操作 {operation.index} 的剪发长度不能为负，"
                f"实际为 {operation.cut_amount_mm}",
            )
    elif operation.kind == OP_PERM:
        if operation.target_radius_mm < 0:
            raise BusinessError(
                ERR_PERM_NEGATIVE,
                operation.index,
                f"操作 {operation.index} 的卷曲半径不能为负，"
                f"实际为 {operation.target_radius_mm}",
            )
    elif operation.kind == OP_DYE:
        for channel in operation.color:
            if channel < COLOR_MIN or channel > COLOR_MAX:
                raise BusinessError(
                    ERR_COLOR_OUT_OF_RANGE,
                    operation.index,
                    f"操作 {operation.index} 的染色通道必须位于 "
                    f"[{COLOR_MIN}, {COLOR_MAX}]，实际为 {list(operation.color)}",
                )
    else:
        raise BusinessError(
            "E_UNKNOWN_OPERATION",
            operation.index,
            f"操作 {operation.index} 的类型 {operation.kind!r} 不受支持",
        )


def apply_operation(strands: Sequence[Strand], operation: Operation) -> List[Strand]:
    """把单条指令作用到发丝集合，返回新的不可变状态列表。"""

    validate_operation(operation, [strand.id for strand in strands])
    updated: List[Strand] = []
    for strand in strands:
        if strand.id != operation.strand_id:
            updated.append(strand)
            continue
        if operation.kind == OP_CUT:
            new_length = max(0, strand.length_mm - operation.cut_amount_mm)
            updated.append(replace(strand, length_mm=new_length))
        elif operation.kind == OP_PERM:
            updated.append(replace(strand, curl_radius_mm=operation.target_radius_mm))
        else:
            updated.append(replace(strand, color=list(operation.color)))
    return updated


def replay(strands: Sequence[Strand], operations: Sequence[Operation]) -> List[Strand]:
    """从给定状态完整重放一段操作序列，供参考重算使用。"""

    current = list(strands)
    for operation in operations:
        current = apply_operation(current, operation)
    return current


class HairEngine:
    """维护逐步快照与撤销/重做指针的造型引擎。"""

    def __init__(self, project: Project) -> None:
        self.project = project
        self._snapshots: List[List[Strand]] = [list(project.strands)]
        self._cursor = 0
        self._redo_stack: List[Operation] = []

    @property
    def cursor(self) -> int:
        """当前已执行操作数；0 表示尚未执行任何操作。"""

        return self._cursor

    @property
    def strands(self) -> List[Strand]:
        return list(self._snapshots[self._cursor])

    def snapshot_at(self, step: int) -> List[Strand]:
        """返回执行完前 ``step`` 条操作后的全量发丝状态副本。"""

        if not 0 <= step <= len(self._snapshots) - 1:
            raise IndexError(f"快照步骤 {step} 越界")
        return list(self._snapshots[step])

    def step_forward(self) -> Operation:
        """执行下一条操作；非法指令抛出异常且不改变已提交状态。"""

        if self._cursor >= len(self.project.operations):
            raise IndexError("没有可执行的操作")
        operation = self.project.operations[self._cursor]
        next_state = apply_operation(self._snapshots[self._cursor], operation)

        # 新分支会丢弃旧的重做路径，保证快照历史线性一致。
        if self._redo_stack:
            self._snapshots = self._snapshots[: self._cursor + 1]
            self._redo_stack = []
        self._snapshots.append(next_state)
        self._cursor += 1
        return operation

    def run_all(self) -> None:
        """依次执行全部操作，遇到首个非法操作即停止并保留现场。"""

        while self._cursor < len(self.project.operations):
            self.step_forward()

    def undo(self) -> Optional[Operation]:
        """撤销最近一次操作，只恢复受影响发丝并复用其余快照。"""

        if self._cursor == 0:
            return None
        operation = self.project.operations[self._cursor - 1]
        self._cursor -= 1
        self._redo_stack.append(operation)
        return operation

    def redo(self) -> Optional[Operation]:
        """重做刚撤销的操作，仅对其引用发丝重新施加指令。"""

        if not self._redo_stack:
            return None
        operation = self._redo_stack.pop()
        next_state = apply_operation(self._snapshots[self._cursor], operation)
        self._snapshots = self._snapshots[: self._cursor + 1]
        self._snapshots.append(next_state)
        self._cursor += 1
        return operation

    def seek(self, step: int) -> Dict[str, List[Operation]]:
        """回退到指定操作序号后再前进所需的操作分组。"""

        if not 0 <= step <= len(self.project.operations):
            raise IndexError(f"目标步骤 {step} 越界")
        undone: List[Operation] = []
        while self._cursor > step:
            operation = self.undo()
            if operation is not None:
                undone.append(operation)
        redone: List[Operation] = []
        while self._cursor < step:
            operation = self.redo()
            if operation is None:
                break
            redone.append(operation)
        return {"undone": undone, "redone": redone}

    def affected_strand(self, operation: Operation) -> str:
        """一条操作实际影响到的发丝标识。"""

        return operation.strand_id
