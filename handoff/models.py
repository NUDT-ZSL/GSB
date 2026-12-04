"""领域模型与常量定义。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Optional


# ---- 裁决 ----
VERDICT_COMMITTED = "COMMITTED"
VERDICT_ROLLED_BACK = "ROLLED_BACK"
VERDICT_INVALID = "INVALID"

# ---- 阶段 ----
STAGE_BUILD = "BUILD"
STAGE_STAGE = "STAGE"
STAGE_VALIDATE = "VALIDATE"
STAGE_STATE_COMMIT = "STATE_COMMIT"
STAGE_EVENT_PUBLISH = "EVENT_PUBLISH"
STAGE_COMMIT = "COMMIT"
STAGE_RECOVER = "RECOVER"

# ---- 失败注入类型 ----
FAILURE_CRASH = "CRASH"        # 发送终止信号，硬中断
FAILURE_ERROR = "ERROR"        # 抛出异常，进程非零退出
FAILURE_SEQ_GAP = "SEQ_GAP"    # 发布序号跳号（动作仍整体提交）
FAILURE_SEQ_DUP = "SEQ_DUP"    # 发布序号重号（动作仍整体提交）

CRASH_FAILURES = (FAILURE_CRASH, FAILURE_ERROR)
SEQUENCE_FAILURES = (FAILURE_SEQ_GAP, FAILURE_SEQ_DUP)

# ---- 部分提交类型 ----
PARTIAL_STATE_ONLY = "STATE_ONLY"        # 状态已提交、事件未发布
PARTIAL_EVENT_ONLY = "EVENT_ONLY"        # 事件已发布、状态未提交
PARTIAL_STAGING_RESIDUAL = "STAGING_RESIDUAL"

# ---- 修复动作 ----
REPAIR_REPUBLISH_EVENT = "REPUBLISH_EVENT"          # 补发交接事件
REPAIR_ROLLBACK_STATE = "ROLLBACK_STATE"            # 回退状态提交/撤销悬空事件
REPAIR_CLEAR_STAGING = "CLEAR_STAGING"              # 清理暂存残留
REPAIR_RENUMBER = "RENUMBER_SEQUENCE"               # 重排发布序号

EVENT_TYPE_TRANSFER = "SAMPLE_TRANSFER"
EVENT_TYPE_STATE = "CONTAINER_STATE_CHANGE"


@dataclass
class Declaration:
    """单条容器状态变更声明（交接动作的最小组成单元）。"""

    seq: int
    container_id: str
    target_state: str
    barcode: Optional[str] = None
    from_container: Optional[str] = None
    to_container: Optional[str] = None
    event_type: str = EVENT_TYPE_STATE
    dropped: bool = False
    drop_reason: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BuiltAction:
    """归并、去重、校验后的交接动作事务边界。"""

    action_id: str
    declarations: list[Declaration] = field(default_factory=list)
    participant_containers: list[str] = field(default_factory=list)
    valid: bool = True
    invalid_reason: Optional[str] = None

    def surviving(self) -> list[Declaration]:
        return [d for d in self.declarations if not d.dropped]


@dataclass
class Injection:
    action_id: str
    stage: str
    failure_type: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Container:
    container_id: str
    state: str


@dataclass
class Sample:
    barcode: str
    container_id: str

